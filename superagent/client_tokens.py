"""Personal, revocable credentials for the client API and MCP."""

import re
import secrets
import time
from uuid import uuid4


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS client_tokens(
        id TEXT PRIMARY KEY, digest TEXT NOT NULL UNIQUE, user TEXT NOT NULL,
        label TEXT NOT NULL, can_run INTEGER NOT NULL, created REAL NOT NULL, expires REAL NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS client_tokens_user ON client_tokens(user)')
    db.execute('CREATE TABLE IF NOT EXISTS word_tokens(id TEXT PRIMARY KEY)')
    db.execute('CREATE TABLE IF NOT EXISTS vscode_tokens(id TEXT PRIMARY KEY)')
    db.execute('CREATE TABLE IF NOT EXISTS outlook_tokens(id TEXT PRIMARY KEY)')
    db.execute('''CREATE TRIGGER IF NOT EXISTS client_tokens_delete_vscode AFTER DELETE ON client_tokens
        BEGIN DELETE FROM vscode_tokens WHERE id=OLD.id; END''')
    db.execute('''CREATE TRIGGER IF NOT EXISTS client_tokens_delete_outlook AFTER DELETE ON client_tokens
        BEGIN DELETE FROM outlook_tokens WHERE id=OLD.id; END''')
    db.execute('''CREATE TABLE IF NOT EXISTS word_devices(
        digest TEXT PRIMARY KEY, token_id TEXT NOT NULL, expires REAL NOT NULL, paired INTEGER NOT NULL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS word_devices_token ON word_devices(token_id)')
    db.execute('''CREATE TRIGGER IF NOT EXISTS client_tokens_delete_word AFTER DELETE ON client_tokens
        BEGIN DELETE FROM word_tokens WHERE id=OLD.id; END''')
    db.execute('''CREATE TRIGGER IF NOT EXISTS word_tokens_delete_devices AFTER DELETE ON word_tokens
        BEGIN DELETE FROM word_devices WHERE token_id=OLD.id; END''')


def list_tokens(auth, uid):
    with auth.connect() as db:
        rows = db.execute('''SELECT t.id,t.label,t.can_run,t.created,t.expires,
            w.id IS NOT NULL,v.id IS NOT NULL,o.id IS NOT NULL
            FROM client_tokens t LEFT JOIN word_tokens w ON w.id=t.id LEFT JOIN vscode_tokens v ON v.id=t.id
            LEFT JOIN outlook_tokens o ON o.id=t.id
            WHERE t.user=? ORDER BY t.created DESC''', (uid,)).fetchall()
    return [{'id': id_, 'label': label, 'can_run': bool(run), 'created': created, 'expires': expires,
             'word': bool(word), 'vscode': bool(vscode), 'outlook': bool(outlook)}
            for id_, label, run, created, expires, word, vscode, outlook in rows]


def issue_token(auth, db, uid, label, can_run, days, *, word=False, vscode=False, outlook=False):
    if sum((word, vscode, outlook)) > 1:
        raise ValueError('Выберите один тип подключения')
    token = 'aia_' + secrets.token_urlsafe(32)
    token_id = uuid4().hex
    now = time.time()
    expires = now + days * 86_400
    result = {'id': token_id, 'token': token, 'expires': expires}
    db.execute('DELETE FROM client_tokens WHERE user=? AND expires<=?', (uid, now))
    if db.execute('SELECT count(*) FROM client_tokens WHERE user=?', (uid,)).fetchone()[0] >= 20:
        raise ValueError('Можно создать до 20 активных токенов')
    db.execute('INSERT INTO client_tokens VALUES(?,?,?,?,?,?,?)',
               (token_id, auth.digest(token), uid, label, int((can_run or word) and not (vscode or outlook)), now, expires))
    if vscode:
        db.execute('INSERT INTO vscode_tokens VALUES(?)', (token_id,))
    if outlook:
        db.execute('INSERT INTO outlook_tokens VALUES(?)', (token_id,))
    if word:
        db.execute('INSERT INTO word_tokens VALUES(?)', (token_id,))
        pairing = 'wdp_' + secrets.token_urlsafe(32)
        db.execute('INSERT INTO word_devices VALUES(?,?,?,0)', (auth.digest(pairing), token_id, now + 600))
        result.update(word_connection=pairing, word_connection_expires=now + 600)
    auth.security_event(db, uid, uid, 'client_token_created')
    return result


def revoke_token(auth, uid, token_id):
    with auth.connect() as db:
        if not db.execute('DELETE FROM client_tokens WHERE user=? AND id=?', (uid, token_id)).rowcount:
            raise ValueError('Токен не найден')
        auth.security_event(db, uid, uid, 'client_token_revoked')


def token_user(auth, token):
    if not token or not re.fullmatch(r'aia_[A-Za-z0-9_-]{43}', token):
        return None
    with auth.connect() as db:
        row = db.execute('''SELECT u.id,u.username,u.admin,t.id,t.can_run,
            w.id IS NOT NULL,v.id IS NOT NULL,o.id IS NOT NULL FROM client_tokens t
            JOIN users u ON u.id=t.user
            LEFT JOIN word_tokens w ON w.id=t.id
            LEFT JOIN vscode_tokens v ON v.id=t.id
            LEFT JOIN outlook_tokens o ON o.id=t.id
            WHERE t.digest=? AND t.expires>? AND u.disabled=0 AND u.enrolled=1''',
            (auth.digest(token), time.time())).fetchone()
        if row and auth.directory_active(db, row[0]):
            return dict(zip(('id', 'username', 'admin', 'token_id', 'can_run', 'word', 'vscode', 'outlook'), row))
    return None


def word_device_user(auth, credential):
    if not credential or not re.fullmatch(r'wds_[A-Za-z0-9_-]{43}', credential):
        return None
    now = time.time()
    with auth.connect() as db:
        row = db.execute('''SELECT u.id,u.username,u.admin,t.id,t.can_run,d.digest
            FROM word_devices d JOIN word_tokens w ON w.id=d.token_id
            JOIN client_tokens t ON t.id=w.id JOIN users u ON u.id=t.user
            WHERE d.digest=? AND d.paired=1 AND d.expires>? AND t.expires>? AND u.disabled=0 AND u.enrolled=1''',
            (auth.digest(credential), now, now)).fetchone()
        if row and auth.directory_active(db, row[0]):
            return {**dict(zip(('id', 'username', 'admin', 'token_id', 'can_run', 'word_device'), row)), 'word': True}
    return None


def pair_word_device(auth, credential):
    if not re.fullmatch(r'(?:wdp|aia)_[A-Za-z0-9_-]{43}', credential):
        return None
    now = time.time()
    digest = auth.digest(credential)
    session = 'wds_' + secrets.token_urlsafe(32)
    with auth.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if credential.startswith('wdp_'):
            row = db.execute('''SELECT t.id,t.expires,u.id FROM word_devices d
                JOIN word_tokens w ON w.id=d.token_id JOIN client_tokens t ON t.id=w.id JOIN users u ON u.id=t.user
                WHERE d.digest=? AND d.paired=0 AND d.expires>? AND t.expires>? AND u.disabled=0 AND u.enrolled=1''',
                (digest, now, now)).fetchone()
        else:
            row = db.execute('''SELECT t.id,t.expires,u.id FROM client_tokens t JOIN word_tokens w ON w.id=t.id
                JOIN users u ON u.id=t.user WHERE t.digest=? AND t.expires>? AND u.disabled=0 AND u.enrolled=1''',
                (digest, now)).fetchone()
        if not row or not auth.directory_active(db, row[2]):
            return None
        token_id, token_expiry, _ = row
        expiry = min(token_expiry, now + 30 * 86_400)
        db.execute('DELETE FROM word_devices WHERE token_id=? AND (expires<=? OR digest=?)', (token_id, now, digest))
        db.execute('INSERT INTO word_devices VALUES(?,?,?,1)', (auth.digest(session), token_id, expiry))
    return {'session': session, 'expires': expiry}


def disconnect_word_device(auth, digest):
    with auth.connect() as db:
        db.execute('DELETE FROM word_devices WHERE digest=? AND paired=1', (digest,))
