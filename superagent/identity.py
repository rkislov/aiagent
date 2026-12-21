"""Corporate sign-in configuration. Only the server handles service credentials."""
import base64
import hashlib
import json
import logging
import os
import re
import ssl
from typing import Literal
from urllib.parse import urlsplit, urlencode

import httpx
import jwt
from cryptography.fernet import Fernet
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from .directory_auth import Directory, DirectoryConfig, DirectoryError

CALLBACK = '/auth/keycloak/callback'


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool = False
    ca_pem: str = Field(default='', max_length=100000)
    secret: SecretStr = Field(default=SecretStr(''), max_length=4096)

    def public(self):
        return {**self.model_dump(exclude={'secret'}), 'has_secret': bool(self.secret.get_secret_value())}

    def tls(self):
        context = ssl.create_default_context()
        if self.ca_pem:
            if 'PRIVATE KEY' in self.ca_pem:
                raise ValueError('Укажите только сертификаты CA без закрытого ключа')
            try:
                context.load_verify_locations(cadata=self.ca_pem)
            except (ValueError, ssl.SSLError):
                raise ValueError('Проверьте сертификаты CA в формате PEM') from None
        return context


class Ldap(Settings):
    type: Literal['ad','samba-ad','freeipa'] = 'ad'
    id: str = Field(default='company-directory', pattern=r'^[a-z][a-z0-9_-]{1,39}$')
    url: str = Field(default='', max_length=512)
    base_dn: str = Field(default='', max_length=1024)
    bind_dn: str = Field(default='', max_length=1024)
    access_group_dn: str = Field(default='', max_length=1024)

    def destination(self):
        return self.type, self.url, self.bind_dn, self.ca_pem

    def build(self):
        self.tls()
        if not self.bind_dn.strip() or not self.base_dn.strip() or not self.secret.get_secret_value():
            raise ValueError('Укажите базовый DN, служебную учётную запись и пароль')
        config = DirectoryConfig(id=self.id, type=self.type, url=self.url, ca_file='', bind_password_file='',
                                 bind_dn=self.bind_dn, base_dn=self.base_dn, access_group_dn=self.access_group_dn or None)
        try:
            return Directory(config, bind_password=self.secret.get_secret_value(), ca_pem=self.ca_pem)
        except (ValueError, OSError):
            raise ValueError('Проверьте адрес LDAPS, порт и сертификат каталога') from None


class Keycloak(Settings):
    issuer: str = Field(default='', max_length=512)
    client_id: str = Field(default='', max_length=256)
    group: str = Field(default='', max_length=512)

    @property
    def provider(self):
        return 'keycloak:' + hashlib.sha256(self.issuer.encode()).hexdigest()

    def destination(self):
        return self.issuer, self.client_id, self.ca_pem

    def build(self):
        url = urlsplit(self.issuer)
        if (url.scheme != 'https' or not url.hostname or url.username is not None or url.query or url.fragment
                or not re.fullmatch(r'(?:/[\w.-]+)*/realms/[\w.-]+', url.path)
                or any(segment in ('.','..') for segment in url.path.split('/')) or '\\' in self.issuer
                or not self.client_id.strip() or not self.secret.get_secret_value()):
            raise ValueError('Нужны HTTPS-адрес realm, Client ID и секрет клиента Keycloak')
        self.tls()
        return self

    def _request(self, path, data=None):
        try:
            with httpx.Client(timeout=8, verify=self.tls(), follow_redirects=False) as client:
                response = client.request('POST' if data else 'GET', self.issuer + path, data=data)
                response.raise_for_status()
                result = response.json()
                if not isinstance(result, dict):
                    raise ValueError()
                return result
        except (httpx.HTTPError, ValueError, OSError):
            raise ValueError('Keycloak не ответил или отклонил запрос. Проверьте адрес, TLS и клиент.') from None

    def check(self):
        info = self._request('/.well-known/openid-configuration')
        for field, path in [('issuer',''), ('authorization_endpoint','/protocol/openid-connect/auth'),
                            ('token_endpoint','/protocol/openid-connect/token'), ('jwks_uri','/protocol/openid-connect/certs')]:
            if info.get(field) != self.issuer + path:
                raise ValueError('Параметры realm не совпадают с адресами Keycloak')
        if not self.keys():
            raise ValueError('Не найдены ключи подписи RS256')

    def keys(self):
        return [k for k in self._request('/protocol/openid-connect/certs').get('keys') or []
                if isinstance(k,dict) and k.get('kty')=='RSA' and k.get('use','sig')=='sig'
                and k.get('alg','RS256')=='RS256' and k.get('kid')]

    def authorize(self, origin, state, nonce, verifier):
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        return self.issuer + '/protocol/openid-connect/auth?' + urlencode(dict(
            client_id=self.client_id, redirect_uri=origin+CALLBACK, response_type='code', response_mode='fragment',
            scope='openid profile', state=state, nonce=nonce, code_challenge_method='S256', code_challenge=challenge))

    def exchange(self, origin, code, nonce, verifier):
        tokens = self._request('/protocol/openid-connect/token', dict(grant_type='authorization_code',
            client_id=self.client_id, client_secret=self.secret.get_secret_value(), code=code,
            redirect_uri=origin+CALLBACK, code_verifier=verifier))
        try:
            encoded = tokens['id_token']
            kid = jwt.get_unverified_header(encoded)['kid']
            key, = [k for k in self.keys() if k['kid']==kid]
            claims = jwt.decode(encoded, jwt.PyJWK.from_dict(key, algorithm='RS256').key,
                algorithms=['RS256'], issuer=self.issuer, audience=self.client_id,
                options={'require':['exp','iat','iss','aud','sub','nonce','azp']})
            if (claims['nonce'] != nonce or claims['azp'] != self.client_id or not claims['sub']
                    or len(claims['sub']) > 255):
                raise ValueError()
        except (KeyError, TypeError, ValueError, jwt.PyJWTError, OverflowError):
            raise ValueError('Keycloak не подтвердил личность. Начните вход заново.') from None
        if self.group and (not isinstance(claims.get('groups'), list) or self.group not in claims['groups']):
            raise PermissionError('Вход разрешён только участникам выбранной группы Keycloak')
        return claims


TYPES = {'ldap': Ldap, 'keycloak': Keycloak}


class Identity:
    def __init__(self, auth, db):
        self.auth = auth
        self.managed = bool(os.getenv('AIAGENT_LDAP_CONFIG'))
        self.settings = {kind: model() for kind,model in TYPES.items()}
        self.keycloak = None
        db.execute('CREATE TABLE IF NOT EXISTS identity_settings(kind TEXT PRIMARY KEY, config TEXT NOT NULL)')
        for kind, raw in db.execute('SELECT kind,config FROM identity_settings'):
            if kind == 'ldap' and self.managed:
                continue
            try:
                encrypted = self.cipher().decrypt(raw.encode())
                data = json.loads(encrypted)
                if data.pop('kind') != kind:
                    raise ValueError('Не совпадает тип подключения')
                config = TYPES[kind].model_validate(data)
                self.activate(kind, config, config.build() if config.enabled else None)
            except Exception:
                logging.getLogger(__name__).error('Cannot load corporate sign-in settings for %s',kind)

    def cipher(self, *, create=False):
        path = self.auth.db.with_name('identity.key')
        # Creation runs under the same immediate transaction as the first settings write.
        if create and not path.exists():
            with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'wb') as out:
                out.write(Fernet.generate_key())
                out.flush()
                os.fsync(out.fileno())
        if os.name == 'posix' and path.stat().st_mode & 0o077:
            raise ValueError('Файл identity.key должен быть доступен только владельцу')
        return Fernet(path.read_bytes())

    def activate(self, kind, config, provider):
        self.settings[kind] = config
        if kind == 'ldap':
            self.auth.directory = provider
            with self.auth._directory_lock:
                self.auth._directory_checks.clear()
        else:
            self.keycloak = provider

    def update(self, kind, draft, actor, test=False):
        if kind not in TYPES or (kind=='ldap' and self.managed):
            raise ValueError('Настройки LDAP задаёт оператор через AIAGENT_LDAP_CONFIG')
        old = self.settings[kind]
        try:
            config = TYPES[kind].model_validate(draft)
        except ValidationError:
            raise ValueError('Проверьте поля и идентификатор подключения') from None
        if not config.secret.get_secret_value() and old.destination()==config.destination():
            config.secret = old.secret
        if config.ca_pem:
            config.tls()
        provider = config.build() if test or config.enabled else None
        if provider:
            provider.check()
        if test:
            return {'ok': True}
        auth = self.auth
        with auth.lock:
            if old is not self.settings[kind]:
                raise ValueError('Настройки изменились. Обновите страницу.')
            with auth.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                auth.groups.require_admin(db, actor)
                payload = config.model_dump(exclude={'secret'})
                payload['secret'] = config.secret.get_secret_value()
                payload['kind'] = kind
                try:
                    encrypted = self.cipher(create=True).encrypt(json.dumps(payload).encode())
                except (ValueError, OSError):
                    raise ValueError('Не удалось сохранить подключение. Проверьте data/identity.key и права на него.') from None
                db.execute('INSERT OR REPLACE INTO identity_settings VALUES(?,?)',(kind,encrypted.decode()))
                # Invalidate outstanding sessions, access tokens and approvals for this provider only.
                users = db.execute("SELECT user_id FROM directory_users WHERE (provider LIKE 'keycloak:%')=?",
                                   (int(kind=='keycloak'),)).fetchall()
                for uid, in users:
                    db.execute('DELETE FROM sessions WHERE user=?',(uid,))
                    auth.revoke_client_access(db, uid)
                if kind=='keycloak':
                    db.execute("DELETE FROM passkey_challenges WHERE purpose='oidc'")
                auth.security_event(db,actor,actor,kind+('_enabled' if config.enabled else '_disabled'))
            self.activate(kind, config, provider)
        return config.public()
