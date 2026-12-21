import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading

import pytest

from deploy import model_download, prepare_audio, prepare_transcription


DATA = bytes(range(256)) * 1024
DIGEST = hashlib.sha256(DATA).hexdigest()
CUT = 71003


@pytest.fixture
def mirror(monkeypatch):
    actions = []
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.headers.get('Range'))
            action = actions.pop(0)
            start = int(requests[-1][6:-1]) if requests[-1] else 0
            if isinstance(action, int):
                self.send_error(action)
                return
            if action in ('resume', 'wrong', 'capped'):
                end = min(start + 65536, len(DATA)) if action == 'capped' else len(DATA)
                self.send_response(206)
                self.send_header('Content-Range', f'bytes {start + (action == "wrong")}-{end-1}/{len(DATA)}')
                body = DATA[start:end]
            else:
                self.send_response(200)
                body = DATA if action != 'corrupt' else b'corrupt'
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body[:CUT] if action == 'disconnect' else body)

    monkeypatch.setattr(model_download.time, 'sleep', lambda seconds: None)
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02})
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}/', actions, requests
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize('reply', ['resume', 'ignore_range', 'capped'])
def test_automatic_resume_and_repeat_install(tmp_path, mirror, reply):
    url, actions, requests = mirror
    actions.extend([503, 'disconnect', reply, 'resume'])
    for _ in range(2):
        prepare_transcription.prepare_model(tmp_path, 'small', url, {'model.bin': DIGEST})
    assert requests[:3] == [None, None, f'bytes={CUT}-']
    if reply == 'capped':
        assert requests[-1] == f'bytes={CUT + 65536}-'
    else:
        assert len(requests) == 3
    assert (tmp_path / 'small/model.bin').read_bytes() == DATA
    assert not list(tmp_path.rglob('*.part'))


def test_resumes_after_restart_and_rejects_bad_range(tmp_path, mirror):
    url, actions, requests = mirror
    path = tmp_path / 'asset.onnx'
    actions.extend(['disconnect', 'wrong', 'resume'])
    with pytest.raises(RuntimeError):
        model_download.download(url, path, DIGEST, attempts=1)
    assert not path.exists()
    model_download.download(url, path, DIGEST)
    assert requests == [None, f'bytes={CUT}-', f'bytes={CUT}-']
    assert path.read_bytes() == DATA


def test_stale_range_and_corrupt_file(tmp_path, mirror):
    url, actions, requests = mirror
    path = tmp_path / 'model.bin'
    path.write_bytes(b'old version')
    actions.extend(['disconnect', 416, 'corrupt', 'complete'])
    with pytest.raises(RuntimeError, match='SHA-256'):
        model_download.download(url, path, DIGEST, attempts=3)
    assert path.read_bytes() == b'old version'
    model_download.download(url, path, DIGEST)
    assert requests == [None, f'bytes={CUT}-', None, None]
    assert path.read_bytes() == DATA


def test_permanent_error_is_not_retried(tmp_path, mirror):
    url, actions, requests = mirror
    actions.append(404)
    with pytest.raises(RuntimeError, match='HTTP 404'):
        model_download.download(url, tmp_path / 'model.bin', DIGEST)
    assert requests == [None]


def test_browser_restart_reuses_verified_assets(tmp_path, mirror, monkeypatch):
    url, actions, requests = mirror
    dest = tmp_path / 'static/speech-v1'
    dest.mkdir(parents=True)
    (dest / 'runtime.js').write_bytes(DATA)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(prepare_audio, 'DEST', dest)
    monkeypatch.setattr(prepare_audio, 'DIST', {'runtime.js': DIGEST})
    monkeypatch.setattr(prepare_audio, 'MODEL', url)
    monkeypatch.setattr(prepare_audio, 'WEIGHTS', {'config.json': DIGEST, 'onnx/weights.onnx': DIGEST})
    actions.extend(['complete', 'disconnect', 503, 503, 503, 503, 'resume'])
    with pytest.raises(RuntimeError, match='503'):
        prepare_audio.prepare()
    assert not list(dest.parent.rglob('*.part'))
    assert not (dest / 'model').exists()
    prepare_audio.prepare()
    prepare_audio.prepare()
    assert (dest / 'model/onnx/weights.onnx').read_bytes() == DATA
    assert (dest / 'model/config.json').read_bytes() == DATA
    assert requests == [None, None] + [f'bytes={CUT}-'] * 5


def test_completed_partial_is_published_offline(tmp_path, mirror):
    url, _, requests = mirror
    cache = tmp_path / '.downloads'
    cache.mkdir()
    (cache / f'model.bin.{DIGEST}.part').write_bytes(DATA)
    model_download.download(url, tmp_path / 'model.bin', DIGEST)
    assert (tmp_path / 'model.bin').read_bytes() == DATA
    assert not requests
