"""Administrator password resets confirmed with a browser passkey."""
import time

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from webauthn.helpers import bytes_to_base64url

from superagent.auth import Auth
from superagent.web.app import create_app
from test_passkeys_api import KEY, ORIGIN, authentication, registration
from test_user_admin_sharing import enroll


OPTIONS = '/api/users/reset-password/passkey/options'
VERIFY = '/api/users/reset-password/passkey/verify'
OLD_PASSWORD = 'very-long-password'
DRAFT = {'username': 'member', 'new_password': 'replacement-password-987'}


def use_session(client, token):
    client.cookies.set('session', token, domain='localhost.local')


def register(client, code, key_id=KEY):
    signer = ec.generate_private_key(ec.SECP256R1())
    options = client.post('/api/passkeys/options', json={
        'label': 'Test device', 'password': OLD_PASSWORD, 'code': code,
    })
    assert options.is_success
    credential = registration(signer, options.json(), key_id)
    assert client.post('/api/passkeys/verify', json={'credential': credential}).is_success
    return signer


def options(client):
    response = client.post(OPTIONS, json=DRAFT)
    assert response.is_success, response.text
    assert DRAFT['new_password'] not in response.text
    result = response.json()
    assert result['userVerification'] == 'required'
    assert [item['id'] for item in result['allowCredentials']] == [bytes_to_base64url(KEY)]
    return result


def test_reset_by_key_revokes_access_but_keeps_second_factor(platform):
    auth = Auth(platform.root)
    owner, session, codes = enroll(auth, 'owner')
    member, prior_session, backups = enroll(auth, 'member')
    uid = member['id']
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        use_session(client, prior_session)
        register(client, backups[0], b'member-key')
        issued = client.post('/api/access-tokens', json={
            'label': 'Test token', 'password': OLD_PASSWORD, 'code': backups[1],
        })
        assert issued.is_success
        token = {'Authorization': 'Bearer ' + issued.json()['token']}
        assert client.get('/api/v1/models', headers=token).status_code == 200
        use_session(client, session)
        signer = register(client, codes[0])

        with auth.connect() as db:
            db.executemany('INSERT INTO attempts VALUES(?, ?)', [
                (key, time.time()) for key in ['member'] * 5 + ['owner', 'totp:' + uid]
            ])
            old_factor = db.execute('SELECT totp, enrolled, last_step FROM users WHERE id=?', (uid,)).fetchone()
        with pytest.raises(ValueError, match='Слишком много попыток'):
            auth.login('member', OLD_PASSWORD)

        signed = authentication(signer, options(client), None)
        assert DRAFT['new_password'].encode() not in auth.db.read_bytes()
        proof = {'draft': DRAFT, 'credential': signed}
        response = client.post(VERIFY, json=proof)
        assert response.is_success and response.json() == {'ok': True}
        assert client.post(VERIFY, json=proof).status_code == 403
        assert auth.user(prior_session) is None
        assert client.get('/api/v1/models', headers=token).status_code == 401
        assert auth.user(session)['admin']
        assert DRAFT['new_password'] not in client.get('/api/audit').text
        assert DRAFT['new_password'].encode() not in auth.db.read_bytes()
        with auth.connect() as db:
            assert db.execute('SELECT key FROM attempts ORDER BY key').fetchall() == [('owner',), ('totp:' + uid,)]
            assert db.execute('SELECT user FROM passkeys').fetchall() == [(owner['id'],)]
            assert db.execute('SELECT totp, enrolled, last_step FROM users WHERE id=?', (uid,)).fetchone() == old_factor
            assert db.execute("SELECT actor, target FROM security_events WHERE action='admin_reset_password'").fetchall() == [
                (owner['id'], uid)]
        with pytest.raises(ValueError):
            auth.login('member', OLD_PASSWORD)
        challenge = auth.login('member', DRAFT['new_password'])
        assert challenge['enroll'] is False
        next_session, _ = auth.verify(challenge['challenge'], backups[2])
        assert auth.user(next_session)['id'] == uid


def test_reset_proof_bound_to_verified_admin_key_session_action_target_and_password(platform):
    auth = Auth(platform.root)
    owner, session, codes = enroll(auth, 'owner')
    member, other_session, backups = enroll(auth, 'member')
    auth.create('another', OLD_PASSWORD)
    second_session, _ = auth.verify(auth.login('owner', OLD_PASSWORD)['challenge'], codes[1])
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        use_session(client, other_session)
        foreign = register(client, backups[0], b'member-key')
        use_session(client, session)
        signer = register(client, codes[0])

        def denied(credential, draft=DRAFT):
            response = client.post(VERIFY, json={'draft': draft, 'credential': credential})
            assert response.status_code == 403
            assert draft['new_password'] not in response.text

        denied(authentication(foreign, options(client), member['id'], key_id=b'member-key'))
        denied(authentication(signer, options(client), owner['id'], verified=False))
        denied(authentication(signer, options(client), owner['id']), {**DRAFT, 'username': 'another'})
        denied(authentication(signer, options(client), owner['id']), {**DRAFT, 'new_password': 'other-pass-98765'})
        login = client.post('/api/auth/passkey/options', json={}).json()
        denied(authentication(signer, login, owner['id']))
        valid = authentication(signer, options(client), owner['id'])
        use_session(client, second_session)
        denied(valid)
        use_session(client, session)
        valid = authentication(signer, options(client), owner['id'])
        with auth.connect() as db:
            db.execute('UPDATE users SET admin=0 WHERE id=?', (owner['id'],))
        denied(valid)
        assert auth.user(other_session)['id'] == member['id']
        assert auth.login('member', OLD_PASSWORD)['enroll'] is False
        assert auth.login('another', OLD_PASSWORD)['enroll'] is True
        with auth.connect() as db:
            assert not db.execute("SELECT 1 FROM security_events WHERE action='admin_reset_password'").fetchone()


def test_reset_rejects_bad_requests_without_echoing_secrets(platform):
    auth = Auth(platform.root)
    _, session, codes = enroll(auth, 'owner')
    _, other_session, _ = enroll(auth, 'member')
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        proof = {'draft': DRAFT, 'credential': {}}
        for path, body in [(OPTIONS, DRAFT), (VERIFY, proof)]:
            assert client.post(path, json=body).status_code == 401
        use_session(client, other_session)
        for path, body in [(OPTIONS, DRAFT), (VERIFY, proof)]:
            assert client.post(path, json=body).status_code == 403
        use_session(client, session)
        assert client.post(OPTIONS, json=DRAFT).status_code == 400  # No administrator key yet.
        register(client, codes[0])
        assert client.post(OPTIONS, json={**DRAFT, 'username': 'owner'}).status_code in (400, 403)
        for password in ('too-short', 'z' * 257, None, [DRAFT['new_password']]):
            invalid = {**DRAFT, 'new_password': password}
            for path, body in [(OPTIONS, invalid), (VERIFY, {**proof, 'draft': invalid})]:
                response = client.post(path, json=body)
                assert response.status_code in (400, 422)
                assert 'too-short' not in response.text and 'z' * 257 not in response.text
                assert DRAFT['new_password'] not in response.text
        options(client)
        invalid_proof = client.post(VERIFY, json=proof)
        assert invalid_proof.status_code in (400, 403, 422)
        assert DRAFT['new_password'] not in invalid_proof.text
        assert auth.user(other_session) is not None


def test_password_fallback_identifies_failed_step_and_preserves_admin_session(platform):
    auth = Auth(platform.root)
    owner, session, codes = enroll(auth, 'owner')
    member, prior_session, _ = enroll(auth, 'member')
    path = '/api/users/manage'
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        use_session(client, session)
        draft = dict(DRAFT, action='reset_password', password=OLD_PASSWORD)
        denied = client.post(path, json={**draft, 'password':'wrong', 'code':codes[1]})
        assert denied.status_code == 400
        assert 'пароль администратора' in denied.json()['detail']
        assert DRAFT['new_password'] not in denied.text
        bad_code = client.post(path, json={**draft, 'code':'случайный код'})
        assert bad_code.status_code == 400
        assert 'Код администратора' in bad_code.json()['detail']
        assert auth.user(prior_session)['id'] == member['id']
        with auth.connect() as db:
            db.executemany('INSERT INTO attempts VALUES(?,?)', [('member', time.time())]*5)
        response = client.post(path, json={**draft, 'code':codes[1]})
        assert response.is_success
        assert auth.user(prior_session) is None
        assert auth.user(session)['id'] == owner['id']
        assert not auth.login('member', DRAFT['new_password'])['enroll']
