"""Passkey confirmations for administrator actions in the account directory."""

import pytest
from fastapi.testclient import TestClient
from webauthn.helpers import bytes_to_base64url

from superagent.auth import Auth
from superagent.web.app import create_app
from test_admin_password_key import OLD_PASSWORD, register, use_session
from test_passkeys_api import KEY, ORIGIN, authentication
from test_user_admin_sharing import enroll


OPTIONS = '/api/users/manage/passkey/options'
VERIFY = '/api/users/manage/passkey/verify'


def sign(client, signer, draft, **kwargs):
    response = client.post(OPTIONS, json=draft)
    assert response.is_success, response.text
    options = response.json()
    assert options['userVerification'] == 'required'
    assert [item['id'] for item in options['allowCredentials']] == [bytes_to_base64url(KEY)]
    return authentication(signer, options, None, **kwargs)


@pytest.mark.parametrize('action', ['block', 'unblock', 'promote', 'demote', 'revoke_sessions', 'reset_2fa'])
def test_admin_key_applies_account_action_once_and_revokes_target_sessions(platform, action):
    auth = Auth(platform.root)
    owner, session, codes = enroll(auth, 'owner')
    member, prior, backups = enroll(auth, 'member')
    uid = member['id']
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        if action == 'reset_2fa':
            use_session(client, prior)
            register(client, backups[0], b'member-key')
        with auth.connect() as db:
            db.execute('UPDATE users SET disabled=?,admin=? WHERE id=?', (action == 'unblock', action == 'demote', uid))
        use_session(client, session)
        signer = register(client, codes[0])
        draft = {'username': 'member', 'action': action}
        proof = {'draft': draft, 'credential': sign(client, signer, draft)}
        response = client.post(VERIFY, json=proof)
        assert response.is_success and response.json() == {'ok': True}
        assert client.post(VERIFY, json=proof).status_code == 403
        assert auth.user(session)['admin']
        assert auth.user(prior) is None
        event = 'two_factor_reset' if action == 'reset_2fa' else 'admin_' + action
        with auth.connect() as db:
            assert db.execute('SELECT disabled,admin,enrolled FROM users WHERE id=?', (uid,)).fetchone() == (
                action == 'block', action == 'promote', action != 'reset_2fa')
            assert not db.execute('SELECT 1 FROM sessions WHERE user=?', (uid,)).fetchone()
            assert db.execute('SELECT actor, target FROM security_events WHERE action=?', (event,)).fetchall() == [
                (owner['id'], uid)]
            if action == 'reset_2fa':
                assert not db.execute('SELECT 1 FROM recovery WHERE user=?', (uid,)).fetchone()
                assert db.execute('SELECT user FROM passkeys').fetchall() == [(owner['id'],)]


def test_verified_admin_action_is_bound_to_operation_target_session_and_current_role(platform):
    auth = Auth(platform.root)
    owner, session, codes = enroll(auth, 'owner')
    member, prior, backups = enroll(auth, 'member')
    auth.create('another', OLD_PASSWORD)
    second, _ = auth.verify(auth.login('owner', OLD_PASSWORD)['challenge'], codes[1])
    draft = {'username': 'member', 'action': 'block'}
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        use_session(client, prior)
        foreign = register(client, backups[0], b'member-key')
        use_session(client, session)
        signer = register(client, codes[0])

        def denied(credential, **changes):
            proof = {'draft': {**draft, **changes}, 'credential': credential}
            assert client.post(VERIFY, json=proof).status_code == 403

        denied(sign(client, foreign, draft, key_id=b'member-key'))
        denied(sign(client, signer, draft, verified=False))
        denied(sign(client, signer, draft), action='promote')
        denied(sign(client, signer, draft), username='another')
        login = client.post('/api/auth/passkey/options', json={}).json()
        denied(authentication(signer, login, owner['id']))
        signed = sign(client, signer, draft)
        use_session(client, second)
        denied(signed)
        use_session(client, session)
        signed = sign(client, signer, draft)
        with auth.connect() as db:
            db.execute('UPDATE users SET admin=0 WHERE id=?', (owner['id'],))
        denied(signed)
        assert auth.user(prior)['id'] == member['id']
        with auth.connect() as db:
            assert not db.execute("SELECT 1 FROM security_events WHERE action LIKE 'admin_%'").fetchone()


def test_key_requires_authorized_actor_and_preserves_self_protection(platform):
    auth = Auth(platform.root)
    _, session, codes = enroll(auth, 'owner')
    _, prior, _ = enroll(auth, 'member')
    draft = {'username': 'member', 'action': 'promote'}
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        for token, status in [(None, 401), (prior, 403)]:
            if token:
                use_session(client, token)
            assert client.post(OPTIONS, json=draft).status_code == status
            assert client.post(VERIFY, json={'draft': draft, 'credential': {}}).status_code == status
        use_session(client, session)
        assert client.post(OPTIONS, json=draft).status_code == 400  # No administrator key.
        signer = register(client, codes[0])
        assert client.post(OPTIONS, json={**draft, 'action': 'reset_password'}).status_code == 422
        for action in ['demote', 'block', 'reset_2fa']:
            own = {'username': 'owner', 'action': action}
            assert client.post(OPTIONS, json=own).status_code in (400, 403)
        assert auth.user(session)['admin']
        own = {'username': 'owner', 'action': 'revoke_sessions'}
        assert client.post(VERIFY, json={'draft': own, 'credential': sign(client, signer, own)}).is_success
        assert auth.user(session) is None
        assert auth.user(prior)['username'] == 'member'
