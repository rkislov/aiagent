"""WebAuthn ceremonies bound to an exact trusted origin."""

import json
import secrets
import sqlite3
import time
from urllib.parse import urlsplit

from webauthn import generate_authentication_options, generate_registration_options
from webauthn import verify_authentication_response, verify_registration_response
from webauthn.helpers import options_to_json, parse_authentication_credential_json
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
    ResidentKeyRequirement, UserVerificationRequirement,
)


COOKIE = 'passkey_challenge'
CEREMONY_TTL = 180
UV = UserVerificationRequirement.REQUIRED


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS passkeys(
        credential BLOB PRIMARY KEY, user TEXT NOT NULL, rp_id TEXT NOT NULL,
        public_key BLOB NOT NULL, sign_count INTEGER NOT NULL, label TEXT NOT NULL,
        created REAL NOT NULL, last_used REAL
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS passkeys_user ON passkeys(user,rp_id)')
    db.execute('''CREATE TABLE IF NOT EXISTS passkey_challenges(
        token TEXT PRIMARY KEY, purpose TEXT NOT NULL, origin TEXT NOT NULL,
        user TEXT, session TEXT, challenge BLOB NOT NULL, label TEXT, expires REAL NOT NULL
    )''')


def relying_party(request, allowed_hosts):
    url = urlsplit(str(request.url))
    hostname = url.hostname
    if hostname not in allowed_hosts or (url.scheme != 'https' and (url.scheme, hostname) != ('http', 'localhost')):
        raise ValueError('Для ключей доступа нужен HTTPS на разрешённом домене или http://localhost')
    default_port = 443 if url.scheme == 'https' else 80
    origin = f'{url.scheme}://{hostname}'
    if url.port is not None and url.port != default_port:
        origin += f':{url.port}'
    return hostname, origin


def list_keys(auth, uid, rp_id):
    with auth.connect() as db:
        rows = db.execute('SELECT hex(credential),label,created,last_used FROM passkeys WHERE user=? AND rp_id=? ORDER BY created',
                          (uid, rp_id)).fetchall()
    return [dict(zip(('id', 'label', 'created', 'last_used'), row)) for row in rows]


def store_challenge(auth, db, purpose, origin, challenge, previous, uid=None, session=None, label=None):
    now = time.time()
    token = secrets.token_urlsafe(32)
    db.execute('DELETE FROM passkey_challenges WHERE expires<=? OR token=?', (now, auth.digest(previous)))
    db.execute('INSERT INTO passkey_challenges VALUES(?,?,?,?,?,?,?,?)',
               (auth.digest(token), purpose, origin, uid, auth.digest(session) if session else None, challenge,
                label, now + CEREMONY_TTL))
    return token


def start_registration(auth, user, session, password, code, label, rp_id, origin, previous):
    with auth.verified_action(user['id'], session, password, code) as db:
        existing = db.execute('SELECT credential FROM passkeys WHERE user=? AND rp_id=?', (user['id'], rp_id)).fetchall()
        if len(existing) >= 20:
            raise ValueError('Можно добавить до 20 ключей доступа на домен')
        options = generate_registration_options(
            rp_id=rp_id, rp_name='aiagent', user_name=user['username'], user_id=bytes.fromhex(user['id']),
            authenticator_selection=AuthenticatorSelectionCriteria(resident_key=ResidentKeyRequirement.REQUIRED,
                                                                   user_verification=UV),
            exclude_credentials=[PublicKeyCredentialDescriptor(id=row[0]) for row in existing],
        )
        token = store_challenge(auth, db, 'register', origin, options.challenge, previous, user['id'], session, label)
    return token, json.loads(options_to_json(options))


def start_authentication(auth, rp_id, origin, previous):
    options = generate_authentication_options(rp_id=rp_id, user_verification=UV)
    with auth.connect() as db:
        token = store_challenge(auth, db, 'login', origin, options.challenge, previous)
    return token, json.loads(options_to_json(options))


def take_challenge(auth, token, purpose, origin, uid=None, session=None):
    with auth.connect() as db:
        row = db.execute('''DELETE FROM passkey_challenges
            WHERE token=? AND purpose=? AND origin=? AND user IS ? AND session IS ? AND expires>?
            RETURNING challenge,label''',
            (auth.digest(token), purpose, origin, uid, auth.digest(session) if session else None, time.time())).fetchone()
    if not row:
        raise ValueError('Запрос ключа доступа истёк. Начните заново.')
    return row


def finish_registration(auth, uid, session, rp_id, origin, token, credential):
    challenge, label = take_challenge(auth, token, 'register', origin, uid, session)
    try:
        result = verify_registration_response(credential=credential, expected_challenge=challenge,
                                             expected_rp_id=rp_id, expected_origin=origin, require_user_verification=True)
    except (WebAuthnException, ValueError, TypeError):
        raise ValueError('Не удалось подтвердить ключ доступа') from None
    try:
        with auth.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            auth.require_session(db, uid, auth.digest(session))
            if db.execute('SELECT count(*) FROM passkeys WHERE user=? AND rp_id=?', (uid, rp_id)).fetchone()[0] >= 20:
                raise ValueError('Можно добавить до 20 ключей доступа на домен')
            db.execute('INSERT INTO passkeys VALUES(?,?,?,?,?,?,?,NULL)',
                       (result.credential_id, uid, rp_id, result.credential_public_key, result.sign_count, label, time.time()))
            auth.security_event(db, uid, uid, 'passkey_registered')
    except sqlite3.IntegrityError:
        raise ValueError('Этот ключ доступа уже зарегистрирован') from None


def finish_authentication(auth, rp_id, origin, token, credential):
    challenge, _ = take_challenge(auth, token, 'login', origin)
    try:
        parsed = parse_authentication_credential_json(credential)
        with auth.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('''SELECT p.user,p.public_key,p.sign_count FROM passkeys p
                JOIN users u ON u.id=p.user WHERE p.credential=? AND p.rp_id=? AND u.disabled=0 AND u.enrolled=1''',
                (parsed.raw_id, rp_id)).fetchone()
            if not row or parsed.response.user_handle != bytes.fromhex(row[0]):
                raise ValueError()
            uid, public_key, sign_count = row
            result = verify_authentication_response(credential=parsed, expected_challenge=challenge, expected_rp_id=rp_id,
                expected_origin=origin, credential_public_key=public_key, credential_current_sign_count=sign_count,
                require_user_verification=True)
            session = secrets.token_urlsafe(32)
            now = time.time()
            db.execute('UPDATE passkeys SET sign_count=?,last_used=? WHERE credential=?',
                       (result.new_sign_count, now, parsed.raw_id))
            db.execute('INSERT INTO sessions VALUES(?,?,?,0)', (auth.digest(session), uid, now + 43_200))
            auth.security_event(db, uid, uid, 'passkey_login')
            return session
    except (WebAuthnException, ValueError, TypeError):
        raise ValueError('Вход по ключу доступа не подтверждён') from None


def remove_key(auth, uid, rp_id, key_id, session):
    with auth.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        auth.require_session(db, uid, auth.digest(session))
        if not db.execute('DELETE FROM passkeys WHERE user=? AND rp_id=? AND hex(credential)=?',
                          (uid, rp_id, key_id.upper())).rowcount:
            raise ValueError('Ключ доступа не найден')
        db.execute('DELETE FROM sessions WHERE user=? AND token<>?', (uid, auth.digest(session)))
        auth.security_event(db, uid, uid, 'passkey_removed')
