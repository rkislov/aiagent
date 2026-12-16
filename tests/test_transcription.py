from fastapi.testclient import TestClient

from superagent.web.app import create_app
from deploy.prepare_audio import valid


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
