import hashlib
import json
import time

import cbor2
import pyotp
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from webauthn.helpers import bytes_to_base64url

from superagent.auth import Auth
from superagent.web.app import create_app
from test_user_admin_sharing import enroll


ORIGIN = 'https://localhost'
KEY = b'unit-test-public-key-identifier'


def new_proof(auth, user):
    with auth.connect() as db:
        secret, step = db.execute('SELECT totp,last_step FROM users WHERE id=?', (user['id'],)).fetchone()
    return {'password': 'very-long-password', 'code': pyotp.TOTP(secret).at((step + 1) * 30)}


def client_data(operation, options, origin=ORIGIN):
    return json.dumps({'type': operation, 'challenge': options['challenge'], 'origin': origin}).encode()


def auth_data(flags, count):
    return hashlib.sha256(b'localhost').digest() + bytes([flags]) + count.to_bytes(4, 'big')


def registration(private, options, key_id=KEY):
    key = private.public_key().public_numbers()
    cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: key.x.to_bytes(32, 'big'), -3: key.y.to_bytes(32, 'big')})
    data = auth_data(0x45, 0) + bytes(16) + len(key_id).to_bytes(2, 'big') + key_id + cose
    attestation = cbor2.dumps({'fmt': 'none', 'authData': data, 'attStmt': {}})
    identifier = bytes_to_base64url(key_id)
    return {'type': 'public-key', 'id': identifier, 'rawId': identifier, 'response': {
        'clientDataJSON': bytes_to_base64url(client_data('webauthn.create', options)),
        'attestationObject': bytes_to_base64url(attestation),
    }}


def authentication(private, options, uid, *, verified=True, key_id=KEY):
    data = auth_data(0x05 if verified else 0x01, 1)
    client = client_data('webauthn.get', options)
    signature = private.sign(data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
    identifier = bytes_to_base64url(key_id)
    return {'type': 'public-key', 'id': identifier, 'rawId': identifier, 'response': {
        'clientDataJSON': bytes_to_base64url(client),
        'authenticatorData': bytes_to_base64url(data),
        'signature': bytes_to_base64url(signature),
        **({'userHandle': bytes_to_base64url(bytes.fromhex(uid))} if uid is not None else {}),
    }}


def test_passkey_register_login_replay_and_remove(platform):
    auth = Auth(platform.root)
    user, session, _ = enroll(auth, 'owner')
    private = ec.generate_private_key(ec.SECP256R1())
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        client.cookies.set('session', session, domain='localhost.local')
        before = client.post('/api/passkeys/options', json={**new_proof(auth, user), 'label': 'Test device'})
        assert before.is_success, before.text
        response = {'credential': registration(private, before.json())}
        assert client.post('/api/passkeys/verify', json=response).is_success
        assert client.post('/api/passkeys/verify', json=response).status_code == 400
        assert client.get('/api/passkeys').json()[0]['label'] == 'Test device'
        assert client.post('/api/auth/logout', json={}).is_success
        options = client.post('/api/auth/passkey/options', json={}).json()
        credential = authentication(private, options, user['id'], verified=False)
        assert client.post('/api/auth/passkey/verify', json={'credential': credential}).status_code == 400
        options = client.post('/api/auth/passkey/options', json={}).json()
        credential = authentication(private, options, user['id'])
        login = client.post('/api/auth/passkey/verify', json={'credential': credential})
        assert login.is_success, login.text
        assert client.get('/api/auth/state').json()['user']['id'] == user['id']
        assert client.post('/api/auth/passkey/verify', json={'credential': credential}).status_code == 400
        assert client.request('DELETE', '/api/passkeys/' + KEY.hex(), json={}).is_success
        assert client.get('/api/passkeys').json() == []


def test_token_issuance_requires_a_passkey_for_the_draft_or_password_and_2fa(platform):
    auth = Auth(platform.root)
    user, session, codes = enroll(auth, 'owner')
    other, other_session, other_codes = enroll(auth, 'member')
    password = 'very-long-password'
    second_session, _ = auth.verify(auth.login('owner', password)['challenge'], codes[1])
    private = ec.generate_private_key(ec.SECP256R1())
    other_private = ec.generate_private_key(ec.SECP256R1())
    other_key = b'other-users-passkey-identifier'
    route = '/api/access-tokens'
    options_url = route + '/passkey/options'
    verify_url = route + '/passkey/verify'
    draft = {'label': 'Word', 'word': True, 'days': 7}
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        assert client.post(options_url, json=draft).status_code == 401
        client.cookies.set('session', session, domain='localhost.local')
        assert client.post(options_url, json=draft).status_code == 400
        assert client.post(route, json=draft).status_code == 422

        for token, backup, signer, key in [(session, codes[0], private, KEY),
                                            (other_session, other_codes[0], other_private, other_key)]:
            client.cookies.set('session', token, domain='localhost.local')
            options = client.post('/api/passkeys/options', json={'label': 'Key', 'password': password, 'code': backup})
            assert options.is_success, options.text
            assert client.post('/api/passkeys/verify', json={'credential': registration(signer, options.json(), key)}).is_success
        client.cookies.set('session', session, domain='localhost.local')

        def action_options():
            response = client.post(options_url, json=draft)
            assert response.is_success, response.text
            options = response.json()
            assert options['userVerification'] == 'required'
            assert [item['id'] for item in options['allowCredentials']] == [bytes_to_base64url(KEY)]
            return options

        foreign = authentication(other_private, action_options(), other['id'], key_id=other_key)
        assert client.post(verify_url, json={'draft': draft, 'credential': foreign}).status_code == 403
        missing_uv = authentication(private, action_options(), user['id'], verified=False)
        assert client.post(verify_url, json={'draft': draft, 'credential': missing_uv}).status_code == 403
        signed = authentication(private, action_options(), user['id'])
        assert client.post(verify_url, json={'draft': {**draft, 'days': 365}, 'credential': signed}).status_code == 403

        login = client.post('/api/auth/passkey/options', json={}).json()
        signed = authentication(private, login, user['id'])
        assert client.post(verify_url, json={'draft': draft, 'credential': signed}).status_code == 403

        signed = authentication(private, action_options(), None)
        proof = {'draft': draft, 'credential': signed}
        client.cookies.set('session', second_session, domain='localhost.local')
        assert client.post(verify_url, json=proof).status_code == 403
        assert client.get(route).json() == []
        client.cookies.set('session', session, domain='localhost.local')
        issued = client.post(verify_url, json=proof)
        assert issued.is_success, issued.text
        assert issued.json()['word_connection'].startswith('wdp_')
        assert client.post(verify_url, json=proof).status_code == 403
        assert len(client.get(route).json()) == 1

        fallback = {'label': 'MCP', 'username': 'owner', 'password': password, 'code': codes[2]}
        assert client.post(route, json={**fallback, 'username': 'member'}).status_code == 403
        assert client.post(route, json={**fallback, 'code': 'invalid'}).status_code == 400
        assert client.post(route, json=fallback).is_success
        assert client.post(route, json=fallback).status_code == 400
        assert len(client.get(route).json()) == 2


def test_masked_document_run_has_no_tools_or_dialog_history(platform, monkeypatch):
    seen = []

    class Model:
        def chat(self, messages, tools):
            seen.append((messages, tools))
            return {'content': 'Результат [[AIA-0123456789AB-PERSON-1]]'}

    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: Model())
    auth = Auth(platform.root)
    user, session, _ = enroll(auth, 'privacy_owner')
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        client.cookies.set('session', session, domain='localhost.local')
        issued = client.post('/api/access-tokens', json={
            **new_proof(auth, user), 'label': 'Privacy Mac', 'can_run': True,
        })
        assert issued.is_success, issued.text
        headers = {'Authorization': 'Bearer ' + issued.json()['token']}
        payload = {'model': 'demo:office', 'masked_document': True, 'message': 'Проверить [[AIA-0123456789AB-PERSON-1]]'}
        for extra in ({'session_id': 'prior'}, {'web_enabled': True}, {'model': None, 'agent': 'office_assistant'}):
            assert client.post('/api/v1/runs', json={**payload, **extra}, headers=headers).status_code == 422
        launched = client.post('/api/v1/runs', json=payload, headers=headers)
        assert launched.status_code == 202
        run = '/api/v1/runs/' + launched.json()['run_id']
        events = []
        for _ in range(60):
            batch = client.get(run, headers=headers).json()
            events.extend(batch['events'])
            if batch['done']:
                break
            time.sleep(.025)
        assert events[-1] == {'type': 'done', 'content': 'Результат [[AIA-0123456789AB-PERSON-1]]'}
        assert len(seen) == 1
        messages, tools = seen[0]
        assert tools == [] and [m['role'] for m in messages] == ['system', 'user']
        assert messages[-1]['content'] == payload['message']
        assert client.get('/api/conversations').json() == []

        web_payload = {'model': payload['model'], 'message': payload['message']}
        assert client.post('/api/privacy/runs', json={**web_payload, 'agent': 'office_assistant'}).status_code == 422
        launched = client.post('/api/privacy/runs', json=web_payload)
        assert launched.status_code == 202
        run = '/api/chat/runs/' + launched.json()['run_id']
        events = []
        for _ in range(60):
            batch = client.get(run).json()
            events.extend(batch['events'])
            if batch['done']:
                break
            time.sleep(.025)
        assert events[-1] == {'type': 'done', 'content': 'Результат [[AIA-0123456789AB-PERSON-1]]'}
        assert len(seen) == 2 and seen[0] == seen[1]
        assert client.get('/api/conversations').json() == []


def test_external_api_is_scoped_and_mcp_uses_the_same_permissions(platform):
    auth = Auth(platform.root)
    user, session, _ = enroll(auth, 'owner')
    other, other_session, _ = enroll(auth, 'member')
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        client.cookies.set('session', session, domain='localhost.local')
        issued = client.post('/api/access-tokens', json={
            **new_proof(auth, user), 'label': 'Client', 'can_run': True,
        })
        assert issued.is_success, issued.text
        token = issued.json()['token']
        header = {'Authorization': 'Bearer ' + token}
        assert token not in client.get('/api/access-tokens').text
        assert client.get('/api/v1/models').status_code == 401
        assert client.get('/api/v1/models', headers=header).json()['models']
        assert client.post('/api/v1/runs', json={'model': 'demo:office', 'message': 'Hello'}, headers=header).status_code == 202
        started = client.post('/api/v1/runs', json={'model': 'demo:office', 'message': 'Another'}, headers=header).json()
        route = '/api/v1/runs/' + started['run_id']
        client.cookies.set('session', other_session, domain='localhost.local')
        other_token = client.post('/api/access-tokens', json={
            **new_proof(auth, other), 'label': 'Read only',
        }).json()['token']
        foreign_header = {'Authorization': 'Bearer ' + other_token}
        assert client.get(route, headers=foreign_header).status_code == 404
        assert client.post('/api/v1/runs', json={'model': 'demo:office', 'message': 'Hello'}, headers=foreign_header).status_code == 403
        assert client.get('/api/workspace', headers=header).json()['current_user']['id'] == other['id']
        for _ in range(50):
            events = client.get(route, headers=header).json()
            if events['done']:
                break
            time.sleep(.02)
        assert events['done']
        headers = {**header, 'Accept': 'application/json, text/event-stream'}
        handshake = client.post('/mcp', headers=headers, json={'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
            'params': {'protocolVersion': '2025-11-25', 'capabilities': {}, 'clientInfo': {'name': 'test', 'version': '1'}}})
        assert handshake.is_success, handshake.text
        headers['MCP-Protocol-Version'] = handshake.json()['result']['protocolVersion']
        tools = client.post('/mcp', headers=headers, json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})
        assert 'run_start' in {row['name'] for row in tools.json()['result']['tools']}, tools.text
        result = client.post('/mcp', headers=headers, json={'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                             'params': {'name': 'run_start', 'arguments': {'model': 'demo:office', 'message': 'MCP'}}})
        assert 'run_id' in result.json()['result'].get('structuredContent', {}), result.text
        modern_headers = {**header, 'Accept': 'application/json, text/event-stream',
                          'MCP-Protocol-Version': '2026-07-28', 'Mcp-Method': 'tools/list'}
        meta = {'io.modelcontextprotocol/protocolVersion': '2026-07-28', 'io.modelcontextprotocol/clientCapabilities': {}}
        modern = client.post('/mcp', headers=modern_headers, json={
            'jsonrpc': '2.0', 'id': 4, 'method': 'tools/list', 'params': {'_meta': meta},
        })
        assert 'models' in {row['name'] for row in modern.json().get('result', {}).get('tools', [])}, modern.text
        modern_headers.update({'Mcp-Method': 'tools/call', 'Mcp-Name': 'run_poll'})
        run_id = result.json()['result']['structuredContent']['run_id']
        modern_poll = client.post('/mcp', headers=modern_headers, json={'jsonrpc': '2.0', 'id': 5, 'method': 'tools/call',
            'params': {'_meta': meta, 'name': 'run_poll', 'arguments': {'run_id': run_id}}})
        assert 'events' in modern_poll.json().get('result', {}).get('structuredContent', {}), modern_poll.text
        client.cookies.set('session', session, domain='localhost.local')
        assert client.request('DELETE', '/api/access-tokens/' + issued.json()['id'], json={}).is_success
        assert client.get('/api/v1/models', headers=header).status_code == 401


def test_private_history_key_is_bound_to_session_action_and_verification(platform):
    auth = Auth(platform.root)
    user, session, _ = enroll(auth, 'owner')
    signer = ec.generate_private_key(ec.SECP256R1())
    path = '/api/passkeys/history'
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        assert client.post(path+'/options', json={'action':'unlock'}).status_code == 401
        client.cookies.set('session', session, domain='localhost.local')
        options = client.post('/api/passkeys/options', json={**new_proof(auth, user), 'label':'History'})
        assert client.post('/api/passkeys/verify', json={'credential':registration(signer,options.json())}).is_success

        def proof(action, verified=True):
            result = client.post(path+'/options', json={'action':action})
            assert result.headers['cache-control'] == 'no-store'
            opts = result.json()
            assert opts['userVerification'] == 'required'
            assert [c['id'] for c in opts['allowCredentials']] == [bytes_to_base64url(KEY)]
            return {'action': action, 'credential':authentication(signer,opts,user['id'],verified=verified)}

        assert client.post(path+'/verify', json=proof('unlock', False)).status_code == 403
        assert client.post(path+'/verify', json={**proof('enable'), 'action':'unlock'}).status_code == 403
        ready = proof('unlock')
        result = client.post(path+'/verify', json=ready)
        assert result.json() == {'user':user['id']}
        assert result.headers['cache-control'] == 'no-store'
        assert client.post(path+'/verify', json=ready).status_code == 403
