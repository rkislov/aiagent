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


def registration(private, options):
    key = private.public_key().public_numbers()
    cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: key.x.to_bytes(32, 'big'), -3: key.y.to_bytes(32, 'big')})
    data = auth_data(0x45, 0) + bytes(16) + len(KEY).to_bytes(2, 'big') + KEY + cose
    attestation = cbor2.dumps({'fmt': 'none', 'authData': data, 'attStmt': {}})
    identifier = bytes_to_base64url(KEY)
    return {'type': 'public-key', 'id': identifier, 'rawId': identifier, 'response': {
        'clientDataJSON': bytes_to_base64url(client_data('webauthn.create', options)),
        'attestationObject': bytes_to_base64url(attestation),
    }}


def authentication(private, options, uid, *, verified=True):
    data = auth_data(0x05 if verified else 0x01, 1)
    client = client_data('webauthn.get', options)
    signature = private.sign(data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
    identifier = bytes_to_base64url(KEY)
    return {'type': 'public-key', 'id': identifier, 'rawId': identifier, 'response': {
        'clientDataJSON': bytes_to_base64url(client),
        'authenticatorData': bytes_to_base64url(data),
        'signature': bytes_to_base64url(signature),
        'userHandle': bytes_to_base64url(bytes.fromhex(uid)),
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
