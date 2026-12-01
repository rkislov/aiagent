"""Personal, revocable credentials for the client API and MCP."""

import re
import secrets
import time
from uuid import uuid4


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS client_tokens(
        id TEXT PRIMARY KEY, digest TEXT NOT NULL UNIQUE, user TEXT NOT NULL,
        label TEXT NOT NULL, can_run INTEGER NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
        word INTEGER NOT NULL DEFAULT 0
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS client_tokens_user ON client_tokens(user)')
    if 'word' not in {row[1] for row in db.execute('PRAGMA table_info(client_tokens)')}:
        db.execute('ALTER TABLE client_tokens ADD COLUMN word INTEGER NOT NULL DEFAULT 0')


def list_tokens(auth, uid):
    fields = ('id', 'label', 'can_run', 'created', 'expires', 'word')
    with auth.connect() as db:
        rows = db.execute('SELECT id,label,can_run,created,expires,word FROM client_tokens WHERE user=? ORDER BY created DESC', (uid,)).fetchall()
    return [{**dict(zip(fields, row)), 'can_run': bool(row[2]), 'word': bool(row[5])} for row in rows]


def issue_token(auth, uid, session, password, code, label, can_run, days, *, word=False):
    token = 'aia_' + secrets.token_urlsafe(32)
    token_id = uuid4().hex
    now = time.time()
    expires = now + days * 86_400
    with auth.verified_action(uid, session, password, code) as db:
        db.execute('DELETE FROM client_tokens WHERE user=? AND expires<=?', (uid, now))
        if db.execute('SELECT count(*) FROM client_tokens WHERE user=?', (uid,)).fetchone()[0] >= 20:
            raise ValueError('Можно создать до 20 активных токенов')
        db.execute('INSERT INTO client_tokens(id,digest,user,label,can_run,created,expires,word) VALUES(?,?,?,?,?,?,?,?)',
                   (token_id, auth.digest(token), uid, label, int(can_run or word), now, expires, int(word)))
        auth.security_event(db, uid, uid, 'client_token_created')
    return {'id': token_id, 'token': token, 'expires': expires}


def revoke_token(auth, uid, token_id):
    with auth.connect() as db:
        if not db.execute('DELETE FROM client_tokens WHERE user=? AND id=?', (uid, token_id)).rowcount:
            raise ValueError('Токен не найден')
        auth.security_event(db, uid, uid, 'client_token_revoked')


def token_user(auth, token):
    if not token or not re.fullmatch(r'aia_[A-Za-z0-9_-]{43}', token):
        return None
    with auth.connect() as db:
        row = db.execute('''SELECT u.id,u.username,u.admin,t.id,t.can_run,t.word FROM client_tokens t
            JOIN users u ON u.id=t.user
            WHERE t.digest=? AND t.expires>? AND u.disabled=0 AND u.enrolled=1''',
            (auth.digest(token), time.time())).fetchone()
    return dict(zip(('id', 'username', 'admin', 'token_id', 'can_run', 'word'), row)) if row else None
