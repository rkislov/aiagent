import pytest
from fastapi.testclient import TestClient
from superagent.auth import Auth
from superagent.gateway.config import Config, ProviderConfig
from superagent.web.app import create_app
from test_user_admin_sharing import enroll


@pytest.mark.parametrize('kind,base,model', [
    ('openai', 'https://api.openai.com/v1', 'chat'),
    ('ollama', 'http://localhost.example.com', 'model'),
    ('ollama', 'http://127.0.0.1:11434/path', 'model'),
    ('ollama', 'http://127.0.0.1:11434', 'model:cloud'),
    ('ollama', 'http://localhost:11434', ''),
])
def test_redaction_requires_local_ollama(kind, base, model):
    with pytest.raises(ValueError):
        ProviderConfig(type=kind, base_url=base, privacy_model=model)


def test_one_privacy_connection():
    config = dict(type='ollama', base_url='http://localhost:11434', privacy_model='local:1')
    with pytest.raises(ValueError):
        Config(providers={'first': config, 'second': config})


def test_privacy_connection_shared_without_credentials(platform):
    auth = Auth(platform.root)
    _, owner, _ = enroll(auth, 'owner')
    _, member, _ = enroll(auth, 'member')
    with TestClient(create_app(platform), base_url='http://localhost') as client:
        assert client.get('/api/privacy/model').status_code == 401
        client.cookies.set('session', owner)
        assert not client.get('/api/privacy/model').json()['localModel']
        settings = client.get('/api/settings').json()
        settings['providers']['ollama'].update(privacy_model='llama3.1:8b', api_key='server-only')
        assert client.put('/api/settings', json=settings).status_code == 200
        assert client.get('/api/settings').json()['providers']['ollama']['privacy_model'] == 'llama3.1:8b'
        client.cookies.set('session', member)
        result = client.get('/api/privacy/model')
        assert result.headers['cache-control'] == 'no-store'
        assert result.json() == {'localAddress': 'http://127.0.0.1:11434', 'localModel': 'llama3.1:8b'}
        assert client.put('/api/settings', json=settings).status_code == 403
        client.cookies.set('session', owner)
        settings['providers']['ollama']['privacy_model'] = None
        assert client.put('/api/settings', json=settings).status_code == 200
        client.cookies.set('session', member)
        assert client.get('/api/privacy/model').json()['localModel'] is None
