import contextvars
import hashlib
import secrets
import shutil
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
import re
import pyotp
import segno
import io
import base64
from argon2 import PasswordHasher
from .directory_auth import DIRECTORY_HASH, Directory, DirectoryError

current_service = contextvars.ContextVar('current_service')


class InvalidPassword(ValueError):
    pass


class InvalidSecondFactor(ValueError):
    pass


class ServiceProxy:
    def __setattr__(self, key, value):
        setattr(current_service.get(), key, value)

    def __getattr__(self, key):
        return getattr(current_service.get(), key)


class Auth:
    def __init__(self, root):
        self.root = root
        (root / 'data').mkdir(exist_ok=True)
        self.db = root / 'data/auth.db'
        self.lock = threading.RLock()
        self.services = {}
        self._pool_signature=None
        self._pool_cache={}
        self._privacy_models=()
        self.hasher = PasswordHasher()
        self.directory = Directory.configured()
        self._directory_checks = {}
        self._directory_lock = threading.Lock()
        from .user_groups import UserGroups
        self.groups = UserGroups(self.connect)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, username TEXT UNIQUE, hash TEXT, totp TEXT, enrolled INTEGER, last_step INTEGER, admin INTEGER)')
            db.execute('CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user TEXT, expires REAL, challenge INTEGER)')
            db.execute('CREATE TABLE IF NOT EXISTS attempts(key TEXT, time REAL)')
            db.execute('CREATE TABLE IF NOT EXISTS recovery(user TEXT, hash TEXT, used INTEGER DEFAULT 0, PRIMARY KEY(user, hash))')
            if 'disabled' not in {row[1] for row in db.execute('PRAGMA table_info(users)')}:
                db.execute('ALTER TABLE users ADD COLUMN disabled INTEGER NOT NULL DEFAULT 0')
            UserGroups.create_tables(db)
            from .team_resources import create_tables as create_team_tables
            from .core.model_policy import create_tables as create_policy_tables
            create_team_tables(db)
            create_policy_tables(db)
            db.execute("""CREATE TABLE IF NOT EXISTS ner_vaults(
                owner TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                revision TEXT NOT NULL, salt BLOB NOT NULL, iv BLOB NOT NULL,
                ciphertext BLOB NOT NULL, updated REAL NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS ner_releases(
                id INTEGER PRIMARY KEY, format INTEGER NOT NULL, created REAL NOT NULL,
                source INTEGER, weights TEXT, summary TEXT NOT NULL)""")
            db.execute('''CREATE TABLE IF NOT EXISTS shared_prompts(
                id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                version INTEGER NOT NULL, revision TEXT NOT NULL, snapshot TEXT NOT NULL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS prompt_audience(
                prompt_id TEXT NOT NULL REFERENCES shared_prompts(id) ON DELETE CASCADE,
                group_id TEXT NOT NULL REFERENCES user_groups(id) ON DELETE CASCADE,
                PRIMARY KEY(prompt_id,group_id))''')
            db.execute('CREATE INDEX IF NOT EXISTS prompts_by_group ON prompt_audience(group_id)')
            db.execute('''CREATE TABLE IF NOT EXISTS directory_users (
                user_id TEXT PRIMARY KEY REFERENCES users(id), provider TEXT NOT NULL, identifier BLOB NOT NULL,
                UNIQUE(provider,identifier))''')
            from . import client_tokens, passkeys
            client_tokens.create_tables(db)
            passkeys.create_tables(db)
            from .identity import Identity
            self.identity = Identity(self, db)
        self.db.chmod(0o600)

    def connect(self):
        db = sqlite3.connect(self.db, timeout=15)
        db.execute('PRAGMA foreign_keys=ON')
        return db

    def create(self, username, password, bootstrap=False):
        if not re.fullmatch('[a-z][a-z0-9_]{2,40}', username) or len(password)<12 or len(password)>256:
            raise ValueError('Логин: 3–41 латинских символа; пароль: 12–256 символов')
        with self.lock, self.connect() as db:
            count = db.execute('SELECT count(*) FROM users').fetchone()[0]
            if bootstrap and count: raise ValueError('Первоначальная настройка уже завершена')
            uid = secrets.token_hex(16)
            try:
                db.execute('INSERT INTO users(id,username,hash,totp,enrolled,last_step,admin) VALUES(?,?,?,?,0,-1,?)',(uid,username,self.hasher.hash(password),pyotp.random_base32(),int(count==0)))
            except sqlite3.IntegrityError:
                raise ValueError('Такой логин уже существует') from None
        return {'username':username}

    def login(self, username, password):
        if not isinstance(username, str) or not isinstance(password, str) or len(username)>256 or not 1<=len(password)<=1024:
            raise InvalidPassword('Неверный логин или пароль')
        corporate = username.lower().startswith('ldap:')
        if corporate:
            username = username.lower()
        now=time.time()
        with self.lock, self.connect() as db:
            db.execute('DELETE FROM attempts WHERE time < ?', (now-900,))
            if db.execute('SELECT count(*) FROM attempts WHERE key=?',(username,)).fetchone()[0]>=5:
                raise ValueError('Слишком много попыток. Повторите через 15 минут')
            db.execute('INSERT INTO attempts VALUES(?,?)',(username,now))
        if corporate:
            row = self.directory_login(username, password)
        else:
            with self.connect() as db:
                row=db.execute('SELECT * FROM users WHERE username=?',(username,)).fetchone()
            try:
                self.hasher.verify(row[2] if row else self.hasher.hash('dummy-password'),password)
                if not row or row[7]: raise ValueError()
            except Exception:
                raise InvalidPassword('Неверный логин или пароль') from None
        return self.login_challenge(row)

    def login_challenge(self, row):
        username = row[1]
        now = time.time()
        token=secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM users WHERE id=? AND hash=? AND totp=? AND disabled=0',(row[0],row[2],row[3])).fetchone():
                raise ValueError('Учётные данные изменились. Повторите вход.')
            db.execute('INSERT INTO sessions VALUES(?,?,?,1)',(self.digest(token),row[0],now+300))
        result={'challenge':token,'enroll':not bool(row[4])}
        if not row[4]:
            result.update(secret=row[3], uri=pyotp.TOTP(row[3]).provisioning_uri(name=username,issuer_name='Superagent'))
            image = io.BytesIO()
            segno.make(result['uri'], micro=False).save(image, kind='png', scale=5, border=4)
            result['qr'] = 'data:image/png;base64,' + base64.b64encode(image.getvalue()).decode()
        return result

    def directory_login(self, username, password):
        login = username.removeprefix('ldap:')
        directory = self.directory
        if not directory or not re.fullmatch(r'[a-z0-9][a-z0-9_.-]{0,63}', login):
            raise ValueError('Неверный логин или пароль')
        with self.connect() as db:
            if not db.execute("SELECT 1 FROM users WHERE admin=1 AND disabled=0 AND hash<>?", (DIRECTORY_HASH,)).fetchone():
                raise ValueError('Сначала настройте локального администратора')
        identifier = directory.authenticate(login, password)
        if not identifier:
            raise ValueError('Неверный логин или пароль')
        with self.lock:
            if directory is not self.directory:
                raise DirectoryError('Настройки каталога изменились. Повторите вход.')
            row = self.corporate_account(username, directory.config.id, identifier)
            with self._directory_lock:
                self._directory_checks[(directory.config.id, identifier)] = (time.monotonic() + 30, True)
            return row

    def corporate_account(self, username, provider, identifier):
        try:
            with self.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                existing = db.execute('SELECT user_id FROM directory_users WHERE provider=? AND identifier=?',
                                      (provider, identifier)).fetchone()
                if existing:
                    uid = existing[0]
                    db.execute('UPDATE users SET username=? WHERE id=? AND disabled=0', (username, uid))
                else:
                    uid = secrets.token_hex(16)
                    db.execute('''INSERT INTO users(id,username,hash,totp,enrolled,last_step,admin)
                        VALUES(?,?,?,?,0,-1,0)''', (uid, username, DIRECTORY_HASH, pyotp.random_base32()))
                    db.execute('INSERT INTO directory_users VALUES(?,?,?)', (uid, provider, identifier))
                    self.security_event(db, uid, uid, 'directory_account_created')
                row = db.execute('SELECT * FROM users WHERE id=? AND disabled=0', (uid,)).fetchone()
        except sqlite3.IntegrityError:
            raise ValueError('Корпоративный логин уже связан с другой учётной записью') from None
        if not row:
            raise ValueError('Неверный логин или пароль')
        return row

    def directory_active(self, db, uid):
        account = db.execute('SELECT provider,identifier FROM directory_users WHERE user_id=?', (uid,)).fetchone()
        if not account:
            return True
        if account[0].startswith('keycloak:'):
            keycloak = self.identity.keycloak
            return bool(keycloak and keycloak.provider == account[0])
        if not self.directory or self.directory.config.id != account[0]:
            return False
        now = time.monotonic()
        with self._directory_lock:
            expires, allowed = self._directory_checks.get(account, (0, False))
        if now < expires:
            return allowed
        try:
            directory = self.directory
            allowed = bool(directory and directory.active(account[1]))
        except DirectoryError:
            allowed = False
        with self._directory_lock:
            if directory is not self.directory:
                return False
            self._directory_checks[account] = (time.monotonic() + (30 if allowed else 5), allowed)
        return allowed

    def account_active(self, db, uid):
        return bool(db.execute('SELECT 1 FROM users WHERE id=? AND disabled=0 AND enrolled=1', (uid,)).fetchone()
                    and self.directory_active(db, uid))

    def new_recovery(self, db, uid):
        codes = []
        for _ in range(10):
            raw = secrets.token_hex(10)
            codes.append('-'.join(raw[i:i+5] for i in range(0,20,5)))
        db.execute('DELETE FROM recovery WHERE user=?', (uid,))
        db.executemany('INSERT INTO recovery(user,hash) VALUES(?,?)', [(uid,self.recovery_hash(uid,c)) for c in codes])
        return codes

    def recovery_hash(self, uid, code):
        return self.digest(uid + ':' + re.sub(r'[-\s]', '', str(code)).lower())

    @staticmethod
    def digest(token): return hashlib.sha256(token.encode()).hexdigest()

    def verify(self, token, code):
        codes = None
        with self.connect() as db:
            challenge = db.execute('SELECT user FROM sessions WHERE token=? AND challenge=1 AND expires>?',
                                   (self.digest(token), time.time())).fetchone()
            if not challenge or not self.directory_active(db, challenge[0]):
                raise ValueError('Запрос входа истёк')
        with self.lock, self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT u.* FROM users u JOIN sessions s ON s.user=u.id WHERE s.token=? AND s.challenge=1 AND s.expires>? AND u.disabled=0',(self.digest(token),time.time())).fetchone()
            if not row: raise ValueError('Запрос входа истёк')
            key='totp:'+row[0]
            if db.execute('SELECT count(*) FROM attempts WHERE key=? AND time>?',(key,time.time()-900)).fetchone()[0]>=5:
                raise ValueError('Слишком много попыток 2FA')
            step=int(time.time()//30)
            digits = re.sub(r'\s', '', str(code))
            matched = None
            if re.fullmatch('[0-9]{6}', digits):
                matched = next((n for n in (step-1, step, step+1) if n > row[5]
                                and secrets.compare_digest(pyotp.TOTP(row[3]).at(n*30), digits)), None)
            recovered = False
            if matched is None and row[4]:
                recovered = db.execute('UPDATE recovery SET used=1 WHERE user=? AND hash=? AND used=0', (row[0], self.recovery_hash(row[0],code))).rowcount == 1
            if matched is None and not recovered:
                db.execute('INSERT INTO attempts VALUES(?,?)',(key,time.time()))
                failed=True
            else:
                failed=False
                db.execute("DELETE FROM attempts WHERE key IN (?,?)", (row[1], key))
                db.execute('UPDATE users SET enrolled=1,last_step=? WHERE id=?',(matched if matched is not None else row[5],row[0]))
                if matched is not None and not db.execute('SELECT 1 FROM recovery WHERE user=?',(row[0],)).fetchone():
                    codes = self.new_recovery(db, row[0])
                db.execute('DELETE FROM sessions WHERE token=?',(self.digest(token),))
                session=secrets.token_urlsafe(32)
                db.execute('INSERT INTO sessions VALUES(?,?,?,0)',(self.digest(session),row[0],time.time()+43200))
        if failed: raise InvalidSecondFactor('Неверный или уже использованный код 2FA')
        return session, codes

    def rotate_recovery(self, uid, password, code):
        # Re-authenticate with both factors; use the same rate limits and replay checks.
        with self.connect() as db:
            row = db.execute('SELECT username FROM users WHERE id=?',(uid,)).fetchone()
        challenge = self.login(row[0], password)
        session, _ = self.verify(challenge['challenge'], code)
        with self.lock, self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM sessions WHERE token=?',(self.digest(session),))
            return self.new_recovery(db, uid)

    def user(self, token):
        if not token: return None
        return self.session_owner(self.digest(token))

    def session_owner(self, digest):
        # Allows a queued job to recheck the original login without persisting its cookie.
        with self.connect() as db:
            row=db.execute('SELECT u.id,u.username,u.admin FROM users u JOIN sessions s ON s.user=u.id WHERE s.token=? AND s.challenge=0 AND s.expires>? AND u.disabled=0',(digest,time.time())).fetchone()
            if row and self.directory_active(db, row[0]):
                return dict(zip(('id','username','admin'),row))
        return None

    def service(self, user):
        from .service import Platform
        with self.lock:
            if user['id'] not in self.services:
                with self.connect() as db:
                    account = db.execute('SELECT username FROM users WHERE id=?', (user['id'],)).fetchone()
                root=self.root/'data/users'/user['id']
                root.mkdir(parents=True,exist_ok=True,mode=0o700)
                (root/'.tenant').touch()
                for folder in ('agents','skills'):
                    (root/folder).mkdir(exist_ok=True)
                from .shared_agents import SharedAgents
                uid = user['id']
                shared = SharedAgents(self.root).scope(lambda: self.groups.memberships(uid))
                self.services[uid] = Platform(root, shared_store=shared, username=account[0] if account else None)
                from .team_resources import TeamResources
                self.services[uid].registry.team = TeamResources(self.connect, uid)
                from .core.model_policy import lookup
                self.services[uid].config._policy_lookup = lambda project_id: lookup(self.connect, uid, project_id)
                self.services[uid].config._health_root = self.root
            from .gateway.config import load_config
            with self.connect() as db:admins=db.execute('SELECT id FROM users WHERE admin=1 AND disabled=0 ORDER BY username').fetchall()
            paths=[self.root/'data/users'/uid/'config.yaml' for (uid,) in admins]
            stamp=tuple((str(path),path.stat().st_mtime_ns,path.stat().st_ino) for path in paths if path.is_file())
            if stamp!=self._pool_signature:
                pool={}
                privacy_models=[]
                for filename,_,_ in stamp:
                    config=load_config(Path(filename).parent)
                    privacy_models.extend(config.privacy_models())
                    for name,cfg in config.providers.items():
                        if cfg.key() or cfg.type=='ollama':pool.setdefault(name,cfg.model_copy(deep=True))
                self._privacy_models=tuple(privacy_models)
                self._pool_cache=pool
                self._pool_signature=stamp
            service=self.services[user['id']]
            service.config._health_owner = None if (user['id'],) in admins else user['id']
            service.config._model_pool=self._pool_cache.copy()
            service.config._shared_privacy_models=self._privacy_models
            for cfg in self._pool_cache.values():
                if cfg.key() and cfg.key() not in service.audit.secrets:service.audit.secrets.append(cfg.key())
            return service

    def reauthenticate(self, uid, password, code):
        with self.connect() as db:
            row = db.execute('SELECT username FROM users WHERE id=?',(uid,)).fetchone()
        challenge = self.login(row[0], password)
        session, _ = self.verify(challenge['challenge'], code)
        return self.digest(session)

    def require_session(self, db, uid, digest):
        if not db.execute('''SELECT 1 FROM sessions s JOIN users u ON u.id=s.user
            WHERE s.user=? AND s.token=? AND s.expires>? AND s.challenge=0 AND u.disabled=0 AND u.enrolled=1''',
            (uid, digest, time.time())).fetchone():
            raise PermissionError('Войдите снова и подтвердите личность')

    @contextmanager
    def verified_action(self, uid, session, password, code):
        with self._password_proof(uid, password, code) as db:
            self.require_session(db, uid, self.digest(session))
            yield db

    @contextmanager
    def _password_proof(self, uid, password, code):
        with self.lock:
            proof = self.reauthenticate(uid, password, code)
            try:
                with self.connect() as db:
                    db.execute('BEGIN IMMEDIATE')
                    self.require_session(db, uid, proof)
                    yield db
            finally:
                with self.connect() as db:
                    db.execute('DELETE FROM sessions WHERE token=?', (proof,))

    @staticmethod
    def revoke_client_access(db, uid, *, passkeys=False):
        db.execute('DELETE FROM client_tokens WHERE user=?', (uid,))
        db.execute('DELETE FROM passkey_challenges WHERE user=?', (uid,))
        if passkeys:
            db.execute('DELETE FROM passkeys WHERE user=?', (uid,))

    def change_password(self, uid, password, code, new_password):
        with self.connect() as db:
            if db.execute('SELECT 1 FROM directory_users WHERE user_id=?', (uid,)).fetchone():
                raise ValueError('Смените пароль в корпоративном каталоге')
        if not isinstance(new_password,str) or not 12 <= len(new_password) <= 256:
            raise ValueError('Новый пароль должен содержать 12–256 символов')
        if new_password == password: raise ValueError('Новый пароль совпадает с текущим')
        with self.lock:
            proof = self.reauthenticate(uid,password,code)
            with self.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                if not db.execute('SELECT 1 FROM sessions WHERE token=? AND user=?',(proof,uid)).fetchone():
                    raise ValueError('Повторите проверку личности')
                db.execute('UPDATE users SET hash=? WHERE id=?',(self.hasher.hash(new_password),uid))
                db.execute('DELETE FROM sessions WHERE user=?',(uid,))
                self.revoke_client_access(db, uid)
                self.security_event(db,uid,uid,'password_changed')

    def security_event(self, db, actor, target, action):
        db.execute('CREATE TABLE IF NOT EXISTS security_events(time REAL, actor TEXT, target TEXT, action TEXT)')
        db.execute('INSERT INTO security_events VALUES(?,?,?,?)',(time.time(),actor,target,action))

    def list_users(self,actor):
        with self.connect() as db:
            if not db.execute('SELECT 1 FROM users WHERE id=? AND admin=1 AND disabled=0',(actor,)).fetchone():raise PermissionError('Только администратор')
            rows = db.execute("""SELECT u.id,u.username,u.admin,u.enrolled,u.disabled,COUNT(s.token)
                FROM users u LEFT JOIN sessions s ON s.user=u.id AND s.challenge=0 AND s.expires>?
                GROUP BY u.id ORDER BY u.username""", (time.time(),))
            fields = ('id', 'username', 'admin', 'enrolled', 'disabled', 'active_sessions')
            return [dict(zip(fields, row)) for row in rows]

    @staticmethod
    def password_reset_target(db, actor, target):
        if not db.execute('SELECT 1 FROM users WHERE id=? AND admin=1 AND disabled=0', (actor,)).fetchone():
            raise PermissionError('Только администратор')
        row = db.execute('''SELECT id, hash=?, EXISTS(SELECT 1 FROM directory_users WHERE user_id=users.id)
                            FROM users WHERE username=?''', (DIRECTORY_HASH, target)).fetchone()
        if not row:
            raise ValueError('Пользователь не найден')
        if row[0] == actor:
            raise ValueError('Свой пароль можно изменить в профиле')
        if row[1] or row[2]:
            raise ValueError('Паролем управляет каталог. Измените его в корпоративном каталоге.')
        return row[0]

    def apply_admin_password_reset(self, db, actor, target, new_password):
        """Only within the write transaction of a verified administrator action."""
        uid = self.password_reset_target(db, actor, target)
        if not isinstance(new_password, str) or not 12 <= len(new_password) <= 256:
            raise ValueError('Пароль должен содержать 12–256 символов')
        db.execute('UPDATE users SET hash=? WHERE id=?', (self.hasher.hash(new_password), uid))
        db.execute('DELETE FROM sessions WHERE user=?', (uid,))
        self.revoke_client_access(db, uid, passkeys=True)
        # A new password invalidates failed attempts against the old password only.
        db.execute('DELETE FROM attempts WHERE key=?', (target,))
        self.security_event(db, actor, uid, 'admin_reset_password')
        return uid

    def manage_user(self,actor,target,action,password,code,*,new_password=None,session=None):
        if action not in ('block','unblock','promote','demote','reset_password','revoke_sessions'):raise ValueError('Неизвестное действие')
        if action=='reset_password' and (not isinstance(new_password,str) or not 12<=len(new_password)<=256):raise ValueError('Пароль должен содержать 12–256 символов')
        with self.lock:
            with self.connect() as db:
                if not db.execute('SELECT 1 FROM users WHERE id=? AND admin=1 AND disabled=0',(actor,)).fetchone():raise PermissionError('Только администратор')
                if action == 'reset_password':
                    self.password_reset_target(db, actor, target)
            if action == 'reset_password':
                try:
                    check = (self.verified_action(actor, session, password, code) if session is not None
                             else self._password_proof(actor, password, code))
                    with check as db:
                        return self.apply_admin_password_reset(db, actor, target, new_password)
                except InvalidPassword:
                    raise ValueError('Неверный пароль администратора. Проверьте поле «Ваш пароль» или используйте ключ доступа.') from None
                except InvalidSecondFactor:
                    raise ValueError('Код администратора неверен или уже использован. Введите новый код 2FA или резервный код.') from None
            check = (self.verified_action(actor, session, password, code) if session is not None
                     else self._password_proof(actor, password, code))
            with check as db:
                return self.apply_user_action(db, actor, target, action)

    def user_action_target(self, db, actor, target, action):
        self.groups.require_admin(db, actor)
        if action not in ('block', 'unblock', 'promote', 'demote', 'reset_2fa', 'revoke_sessions'):
            raise ValueError('Неизвестное действие')
        row = db.execute('SELECT id,admin,disabled,hash FROM users WHERE username=?', (target,)).fetchone()
        if not row:
            raise ValueError('Пользователь не найден')
        uid, admin, disabled, password_hash = row
        if password_hash == DIRECTORY_HASH and action == 'promote':
            raise ValueError('Паролем управляет каталог. Для администрирования используйте локальную учётную запись.')
        if uid == actor and action == 'reset_2fa':
            raise ValueError('Сброс собственной 2FA через администратора запрещён')
        if uid == actor and action in ('block', 'demote'):
            raise ValueError('Блокировка и снятие собственной роли запрещены')
        if admin and not disabled and action in ('block', 'demote'):
            if db.execute('SELECT count(*) FROM users WHERE admin=1 AND disabled=0').fetchone()[0] <= 1:
                raise ValueError('Нельзя отключить последнего администратора')
        return uid

    def apply_user_action(self, db, actor, target, action):
        """Apply within the transaction that verified the administrator's proof."""
        uid = self.user_action_target(db, actor, target, action)
        if action in ('block', 'unblock'):
            db.execute('UPDATE users SET disabled=? WHERE id=?', (int(action == 'block'), uid))
        elif action in ('promote', 'demote'):
            db.execute('UPDATE users SET admin=? WHERE id=?', (int(action == 'promote'), uid))
        elif action == 'reset_2fa':
            db.execute('UPDATE users SET totp=?,enrolled=0,last_step=-1 WHERE id=?', (pyotp.random_base32(), uid))
            db.execute('DELETE FROM recovery WHERE user=?', (uid,))
            db.execute('DELETE FROM attempts WHERE key=?', ('totp:' + uid,))
        db.execute('DELETE FROM sessions WHERE user=?', (uid,))
        if action in ('block', 'revoke_sessions', 'reset_2fa'):
            self.revoke_client_access(db, uid, passkeys=action == 'reset_2fa')
        self.security_event(db, actor, uid, 'two_factor_reset' if action == 'reset_2fa' else 'admin_' + action)
        return uid

    def reset_two_factor(self, actor, target, password, code, *, session=None):
        with self.connect() as db:
            self.user_action_target(db, actor, target, 'reset_2fa')
        check = (self.verified_action(actor, session, password, code) if session is not None
                 else self._password_proof(actor, password, code))
        with check as db:
            return self.apply_user_action(db, actor, target, 'reset_2fa')

    def local_reset(self, username, password=None, *, reset_2fa=False, admin_only=False):
        """Only the local ownership-checked CLI calls this recovery operation."""
        if password is not None and (not isinstance(password,str) or not 12 <= len(password) <= 256):
            raise ValueError('Пароль должен содержать 12–256 символов')
        if password is None and not reset_2fa: raise ValueError('Не задана операция восстановления')
        with self.lock, self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT id,admin,hash FROM users WHERE username=?',(username,)).fetchone()
            if not row or (admin_only and not row[1]): raise ValueError('Администратор не найден')
            if password is not None and row[2] == DIRECTORY_HASH:
                raise ValueError('Смените пароль в корпоративном каталоге')
            uid = row[0]
            if password is not None:
                db.execute('UPDATE users SET hash=? WHERE id=?',(self.hasher.hash(password),uid))
            if reset_2fa:
                db.execute('UPDATE users SET totp=?,enrolled=0,last_step=-1 WHERE id=?',(pyotp.random_base32(),uid))
                db.execute('DELETE FROM recovery WHERE user=?',(uid,))
            db.execute('DELETE FROM sessions WHERE user=?',(uid,))
            self.revoke_client_access(db, uid, passkeys=True)
            db.execute('DELETE FROM attempts WHERE key IN (?,?)',(username,'totp:'+uid))
            import os
            actor = f'cli:uid:{os.geteuid()}'
            if password is not None: self.security_event(db,actor,uid,'cli_admin_password_reset')
            if reset_2fa: self.security_event(db,actor,uid,'cli_two_factor_reset')


class RevocableSessionEvent(threading.Event):
    """Check persisted revocation even when the operator resets via another process."""
    def __init__(self, auth, token, *, external=False, word_device=False):
        super().__init__()
        self.auth, self.token = auth, token
        self.external = external
        self.word_device = word_device

    def is_set(self):
        if not super().is_set():
            try:
                if self.word_device:
                    from .client_tokens import word_device_user
                    user = word_device_user(self.auth, self.token)
                elif self.external:
                    from .client_tokens import token_user
                    user = token_user(self.auth, self.token)
                else:
                    user = self.auth.user(self.token)
                if user is None: self.set()
            except Exception:
                self.set()
        return super().is_set()
