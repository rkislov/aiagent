"""Exercise the streaming API with an isolated Python worker, without a speech model."""
from concurrent.futures import ThreadPoolExecutor
import json
import sys
import time

import pytest
from fastapi.testclient import TestClient

from deploy.prepare_audio import valid
from superagent.auth import Auth
from superagent.web import transcription
from superagent.web.app import create_app
from test_user_admin_sharing import enroll


def test_whisper_is_isolated_from_page(platform):
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        page = client.get('/')
        policy = page.headers['Content-Security-Policy']
        assert 'wasm-unsafe-eval' not in policy
        assert "media-src 'self' blob:" in policy
        worker = client.get('/static/transcribe.worker.mjs?v=1')
        assert worker.status_code == 200
        assert "script-src 'self' 'wasm-unsafe-eval'" in worker.headers['Content-Security-Policy']
        assert "connect-src 'self'" in worker.headers['Content-Security-Policy']
        assert "wasm-unsafe-eval" not in client.get('/static/app.js').headers['Content-Security-Policy']


def test_audio_install_checks_integrity(tmp_path):
    import hashlib

    destination = tmp_path / 'model.onnx'
    expected = hashlib.sha256(b'weights').hexdigest()
    assert not valid(destination, expected)
    destination.write_bytes(b'weights')
    assert valid(destination, expected)
    destination.write_bytes(b'wrong')
    assert not valid(destination, expected)


URL = '/api/transcription'
EVENTS = URL + '/events'
AUDIO = {'Content-Type': 'application/octet-stream'}
RECORDING = b'private recording'
WORKER = """
import json, sys
data = sys.stdin.buffer.read()
if data == b'private recording':
    for i, text in enumerate(('Private', 'transcript'), 1):
        print(json.dumps(dict(phase='speech', percent=i*50, seconds=i, total=2, text=text,
                              filename='private.wav')), flush=True)
    print(json.dumps(dict(phase='done')))
elif data == b'silence':
    print(json.dumps(dict(phase='error', code='no_speech', error='private details')))
elif data == b'unknown':
    print(json.dumps(dict(phase='error', code='private details')))
elif data == b'crash':
    raise RuntimeError('private traceback')
else:
    print('private malformed worker output')
"""


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.setattr(transcription, 'worker_command', lambda: [sys.executable, '-I', '-c', WORKER])


@pytest.fixture
def client(platform, worker):
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as web:
        yield web


def stream(response):
    assert response.status_code == 200
    assert response.headers['content-type'].startswith('application/x-ndjson')
    assert response.headers['cache-control'] == 'no-store'
    assert response.headers['x-accel-buffering'] == 'no'
    return [json.loads(line) for line in response.iter_lines() if line.strip()]


def test_authenticated_transcription_is_scoped_and_excludes_private_data(platform, worker):
    auth = Auth(platform.root)
    _, admin_token, _ = enroll(auth, 'admin')
    alice, token, _ = enroll(auth, 'alice')
    with TestClient(create_app(platform), base_url='https://localhost') as web:
        assert web.post(URL, headers=AUDIO, content=RECORDING).status_code == 401
        assert web.post(EVENTS, json={'stage': 'model'}).status_code == 401
        web.cookies.set('session', token, domain='localhost.local')
        assert web.post(URL, headers={**AUDIO, 'Origin': 'https://other.invalid'}, content=RECORDING).status_code == 403
        response = web.post(URL, headers={**AUDIO, 'X-Office-Filename': 'private.wav'}, content=RECORDING)
        assert stream(response) == [
            {'phase': 'preparing'},
            {'phase': 'speech', 'percent': 50, 'seconds': 1, 'total': 2, 'text': 'Private'},
            {'phase': 'speech', 'percent': 100, 'seconds': 2, 'total': 2, 'text': 'transcript'},
            {'phase': 'done'},
        ]
        assert web.get('/api/files').json() == []
        audit = web.get('/api/audit?skill=audio_server').json()
        assert [row['output'] for row in reversed(audit)] == [
            {'stage': stage} for stage in ('upload', 'preparing', 'speech', 'done')]
        assert all(row['status'] == 'ok' and row['user'] == 'alice' and row['input'] is None for row in audit)
        assert web.get('/api/audit/overview?scope=all').status_code == 403
        web.cookies.set('session', admin_token, domain='localhost.local')
        assert web.get('/api/audit?agent=transcription').json() == []
        projected = web.get('/api/audit/overview?scope=all&account=alice&skill=audio_server').json()['events']
        assert [r['transcription_stage'] for r in projected] == ['done', 'speech', 'preparing', 'upload']
        log = (platform.root / 'data/users' / alice['id'] / 'data/audit.log').read_text()
        for value in ('private recording', 'private.wav', 'Private', '"transcript"'):
            assert value not in log and value not in json.dumps([audit, projected])


def test_local_event_allowlist_rejects_sensitive_or_malformed_data(client, platform):
    for body in (None, [], {'stage': ['model']}, {'stage': 'upload'}, {'stage': 'reading', 'name': 'private.wav'},
                 {'stage': 'done', 'text': 'private transcript'}, {'stage': 'speech', 'code': 'failed'},
                 {'stage': 'error'}, {'stage': 'error', 'code': ['busy']}, {'stage': 'error', 'code': 'secret'}):
        response = client.post(EVENTS, content=json.dumps(body), headers={'Content-Type': 'application/json'})
        assert response.status_code == 400
    for data, status in ((b'\xff', 400), (b'{}' + 255 * b' ', 413)):
        assert client.post(EVENTS, headers={'Content-Type': 'application/json'}, content=data).status_code == status
    assert platform.audit.query() == []
    for event in ({'stage': 'model'}, {'stage': 'error', 'code': 'decode'}, {'stage': 'cancelled'},
                  {'stage': 'error', 'code': 'network'}):
        response = client.post(EVENTS, json=event)
        assert response.status_code == 204 and response.headers['cache-control'] == 'no-store'
    rows = platform.audit.query(agent='transcription')
    assert [(r['skill'], r['status']) for r in reversed(rows)] == [
        ('audio_local', 'ok'), ('audio_local', 'error'), ('audio_local', 'cancelled'), ('audio_server', 'error')]
    assert all(r['input'] is None and r['kind'] == 'transcription' for r in rows)


def test_transcription_enforces_size_type_and_availability(client, monkeypatch):
    monkeypatch.setattr(transcription, 'MAX_BYTES', len(RECORDING))
    for headers, body, status, code in (
        ({'Content-Type': 'audio/wav'}, RECORDING, 415, 'invalid_audio'),
        (AUDIO, b'', 400, 'invalid_audio'),
        ({**AUDIO, 'Content-Length': str(len(RECORDING) + 1)}, b'a', 413, 'too_large'),
        (AUDIO, iter([RECORDING, b'!']), 413, 'too_large'),
    ):
        response = client.post(URL, headers=headers, content=body)
        assert response.status_code == status and response.json() == {'code': code}
    assert stream(client.post(URL, headers=AUDIO, content=RECORDING))[-1] == {'phase': 'done'}
    monkeypatch.setattr(transcription, 'worker_command', lambda: None)
    response = client.post(URL, headers=AUDIO, content=RECORDING)
    assert response.status_code == 503 and response.json() == {'code': 'unavailable'}


def test_worker_failures_return_only_safe_error_codes(client, platform, monkeypatch):
    for recording, code in ((b'silence', 'no_speech'), (b'unknown', 'failed'), (b'crash', 'failed'),
                            (b'malformed', 'failed'), (b'timeout', 'timeout')):
        if code == 'timeout':
            monkeypatch.setattr(transcription, 'WORKER_TIMEOUT', 0)
        assert stream(client.post(URL, headers=AUDIO, content=recording)) == [
            {'phase': 'preparing'}, {'phase': 'error', 'code': code}]
        event = platform.audit.query(limit=1)[0]
        assert event['status'] == 'error' and event['output'] == {'stage': 'error', 'code': code}
        assert platform.audit.active() == []
    assert 'private' not in (platform.root / 'data/audit.log').read_text()


def test_concurrent_transcription_is_rejected_then_slot_is_released(client, monkeypatch, tmp_path):
    ready, release = tmp_path / 'ready', tmp_path / 'release'
    wait = """
import sys, time
from pathlib import Path
Path(sys.argv[1]).touch()
deadline = time.monotonic() + 10
while not Path(sys.argv[2]).exists() and time.monotonic() < deadline:
    time.sleep(.02)
"""
    monkeypatch.setattr(transcription, 'worker_command',
                        lambda: [sys.executable, '-I', '-c', wait + WORKER, ready, release])
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(client.post, URL, headers=AUDIO, content=RECORDING)
        try:
            deadline = time.monotonic() + 5
            while not ready.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            assert ready.exists()
            busy = client.post(URL, headers=AUDIO, content=RECORDING)
            assert busy.status_code == 429 and busy.json() == {'code': 'busy'}
        finally:
            release.touch()
        assert stream(first.result(timeout=5))[-1] == {'phase': 'done'}
    assert stream(client.post(URL, headers=AUDIO, content=RECORDING))[-1] == {'phase': 'done'}
