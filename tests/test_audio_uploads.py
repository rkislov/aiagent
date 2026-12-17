"""Browser recording uploads, private retry handles and the worker's range protocol."""

from concurrent.futures import ThreadPoolExecutor
import json
import sys
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.web import audio_cache, audio_uploads, transcription
from superagent.web.app import create_app
from test_user_admin_sharing import enroll


API = '/api/transcription'
AUDIO = b'private recording'
WORKER = """
import json, sys
model, seek, size = sys.argv[1:]
assert seek == '--seek'
size = int(size)

def emit(**event):
    print(json.dumps(event), flush=True)

def read(offset, length):
    emit(phase='read', offset=offset, length=length)
    return sys.stdin.buffer.read(length)

# Seek back from a trailing index. For multi-chunk fixtures the first range
# crosses the boundary between the last two uploaded chunks.
tail = read(size - 9, 9)
head = read(0, 8)
assert tail == b'recording' and head in (b'private ', b'unclear ')
if model == 'base' and head == b'unclear ':
    emit(phase='error', code='no_speech', details='sensitive diagnostics')
else:
    emit(phase='speech', seconds=1, total=1, percent=100,
         text='sensitive transcript ' + model, filename='private.wav')
    emit(phase='done')
"""


@pytest.fixture
def worker(monkeypatch):
    def command(variant):
        assert variant in ('base', 'small')
        return [sys.executable, '-IB', '-c', WORKER, variant]

    monkeypatch.setattr(transcription, 'worker_command', command)


@pytest.fixture
def web(platform, worker):
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as client:
        yield client


def start(web, size=len(AUDIO), model='base'):
    response = web.post(API + '/start', json={'size': size, 'model': model})
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    assert response.json()['chunk'] == audio_cache.CHUNK_SIZE
    return response.json()['id']


def chunk(web, key, data=AUDIO, offset=0, **headers):
    return web.post(API + '/chunk', content=data, headers={
        'Content-Type': 'application/octet-stream',
        'X-Recording-Id': key,
        'X-Recording-Offset': str(offset),
        **headers,
    })


def recognize(web, key, model='base'):
    return web.post(API + '/recognize', json={'id': key, 'model': model})


def release(web, key):
    return web.post(API + '/release', json={'id': key})


def stream(response):
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    assert response.headers['content-type'].startswith('application/x-ndjson')
    return [json.loads(line) for line in response.iter_lines() if line.strip()]


def test_retry_uses_the_same_recording_and_keeps_private_data_out_of_audit(web, platform):
    key = start(web)
    assert chunk(web, key, **{'X-Office-Filename': 'private.wav'}).json() == {'offset': len(AUDIO)}
    for model in ('base', 'small'):
        assert stream(recognize(web, key, model)) == [
            {'phase': 'preparing'},
            {'phase': 'speech', 'seconds': 1, 'total': 1, 'percent': 100, 'text': 'sensitive transcript ' + model},
            {'phase': 'done'},
        ]
    assert web.get('/api/files').json() == []
    for url in (API + '/chunk', API + '/recognize', API + '/' + key, '/api/files/' + key + '/download'):
        response = web.get(url, headers={'X-Recording-Id': key})
        assert response.status_code in (400, 404, 405, 422)
        assert AUDIO not in response.content
    assert release(web, key).status_code == release(web, key).status_code == 204
    assert recognize(web, key).status_code == chunk(web, key).status_code == 410
    events = web.get('/api/audit?skill=audio_server').json()
    assert [row['output']['stage'] for row in reversed(events)] == [
        'upload', 'preparing', 'speech', 'done', 'preparing', 'speech', 'done',
    ]
    for log in (json.dumps(events), (platform.root / 'data/audit.log').read_text()):
        assert all(secret not in log for secret in (key, AUDIO.decode(), 'private.wav', 'sensitive transcript'))


def test_no_speech_still_allows_retry(web):
    key = start(web)
    assert chunk(web, key, b'unclear recording').is_success
    assert stream(recognize(web, key))[-1] == {'phase': 'error', 'code': 'no_speech'}
    result = stream(recognize(web, key, 'small'))
    assert result[1]['text'] == 'sensitive transcript small' and result[-1]['phase'] == 'done'


def test_another_user_or_even_another_login_cannot_use_or_drop_recording(platform, worker):
    auth = Auth(platform.root)
    _, admin, _ = enroll(auth, 'admin')
    _, alice, codes = enroll(auth, 'alice')
    next_login = auth.login('alice', 'very-long-password')
    second, _ = auth.verify(next_login['challenge'], codes[0])
    with TestClient(create_app(platform), base_url='https://localhost') as client:
        assert client.post(API + '/start', json={'size': 1, 'model': 'base'}).status_code == 401
        client.cookies.set('session', alice, domain='localhost.local')
        key = start(client)
        assert chunk(client, key, Origin='https://other.invalid').status_code == 403
        assert chunk(client, key).is_success
        for token in (admin, second):
            client.cookies.set('session', token, domain='localhost.local')
            assert chunk(client, key).status_code == 410
            response = recognize(client, key)
            assert response.status_code == 410 and response.json() == {'code': 'expired'}
            assert release(client, key).status_code == 204
        client.cookies.set('session', alice, domain='localhost.local')
        assert stream(recognize(client, key))[-1]['phase'] == 'done'
        assert client.post('/api/auth/logout', json={}).is_success
        assert chunk(client, key).status_code == 401
        assert recognize(client, key).status_code == release(client, key).status_code == 401


def test_invalid_requests_and_incomplete_uploads_are_recoverable(web):
    for size in (0, -1, 2**53, True, '123'):
        assert web.post(API + '/start', json={'size': size, 'model': 'base'}).status_code == 422
    assert web.post(API + '/start', json={'size': 20, 'model': '../other'}).status_code == 422
    key = start(web)
    assert recognize(web, key, 'untrusted').status_code == 422
    assert recognize(web, key).status_code == 409
    assert chunk(web, key, **{'Content-Type': 'text/plain'}).status_code == 415
    assert chunk(web, key, AUDIO[:-1]).status_code == 400
    assert chunk(web, key, AUDIO + b'!').status_code == 413
    assert chunk(web, key, offset=1).json() == {'code': 'incomplete', 'offset': 0}
    assert chunk(web, key).is_success
    duplicate = chunk(web, key)
    assert duplicate.status_code == 409 and duplicate.json()['offset'] == len(AUDIO)
    assert stream(recognize(web, key))[-1]['phase'] == 'done'
    assert release(web, start(web, 5 * 1024**3)).status_code == 204


def test_multiple_chunks_and_retry_after_storage_pressure(web, monkeypatch):
    free = SimpleNamespace(free=0)
    monkeypatch.setattr(audio_cache.shutil, 'disk_usage', lambda path: free)
    n = audio_cache.CHUNK_SIZE
    first = b'private '.ljust(n - 3, b'.') + b'rec'
    key = start(web, n + 6, 'small')
    response = chunk(web, key, first)
    assert response.status_code == 507 and response.json() == {'code': 'capacity'}
    free.free = 2 * 1024**3
    assert chunk(web, key, first).json() == {'offset': n}
    assert recognize(web, key).status_code == 409
    assert chunk(web, key, b'ording', offset=n).json() == {'offset': n + 6}
    assert stream(recognize(web, key, 'small'))[-1]['phase'] == 'done'


def test_idle_expiry_closes_recording_without_another_request(web, monkeypatch):
    key = start(web)
    closed = threading.Event()
    close = audio_cache.Recording.close

    def observe(data):
        close(data)
        closed.set()

    monkeypatch.setattr(audio_cache.Recording, 'close', observe)
    monkeypatch.setattr(audio_uploads, 'RETRY_SECONDS', .05)
    assert chunk(web, key).is_success
    assert closed.wait(3)
    assert recognize(web, key).status_code == 410


def test_release_during_read_cancels_worker_and_unblocks_other_jobs(web, monkeypatch):
    key = start(web)
    assert chunk(web, key).is_success
    reading, resume = threading.Event(), threading.Event()
    read_at = audio_cache.Recording.read_at

    def paused(data, offset, length):
        reading.set()
        assert resume.wait(10)
        return read_at(data, offset, length)

    monkeypatch.setattr(audio_cache.Recording, 'read_at', paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(recognize, web, key)
        try:
            assert reading.wait(5)
            assert recognize(web, key, 'small').status_code == 429
            assert release(web, key).status_code == 204
            assert recognize(web, key).status_code == 410
        finally:
            resume.set()
        assert stream(result.result(timeout=5))[-1] == {'phase': 'error', 'code': 'cancelled'}
    next_key = start(web)
    assert chunk(web, next_key).is_success
    assert stream(recognize(web, next_key))[-1]['phase'] == 'done'
