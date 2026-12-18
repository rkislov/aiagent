from fastapi.testclient import TestClient

from superagent.web.app import create_app


def test_private_assets_are_local_and_wasm_only_enabled_on_the_workers(platform):
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        for name in ('ocr.js', 'legacy.mjs', 'pdf.mjs', 'pdf.worker.mjs', 'heif.js',
                     'tesseract-core-lstm.js', 'tesseract-core-lstm.wasm', 'rus.bin', 'eng.bin', 'pdf-data.zip'):
            asset = client.get('/static/private-v1/' + name)
            assert asset.status_code == 200 and len(asset.content) > 1024, name
            if name.endswith(('.mjs', '.js')):
                assert 'javascript' in asset.headers['content-type'], name
            policy = asset.headers['content-security-policy']
            assert "connect-src 'self'" in policy
            assert "'unsafe-eval'" not in policy
            assert ('wasm-unsafe-eval' in policy) == (name in ('ocr.js', 'pdf.worker.mjs'))
        assert 'wasm-unsafe-eval' not in client.get('/').headers['content-security-policy']
        renderer = client.get('/static/private-v1/powerpoint.mjs?v=4')
        assert renderer.status_code == 200 and len(renderer.content) > 1024
        assert 'javascript' in renderer.headers['content-type']
        assert renderer.headers['content-security-policy'] == "default-src 'none'; connect-src 'none'"
