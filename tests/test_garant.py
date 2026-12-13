import json
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from superagent.integrations import garant
from superagent.web.app import create_app


def test_garant_settings_search_metadata_and_excerpt(platform, monkeypatch):
    requests = []
    responses = {
        '/v2/search': {'documents': [{'topic': 123, 'name': 'Гражданский кодекс', 'url': 'https://other.invalid/token'}]},
        '/v2/topic/123': {'name': 'Гражданский кодекс', 'status': 'Действующие', 'date': ['30.11.1994']},
        '/v2/snippets': {'snippets': [{'entry': 1, 'relevance': '0.5'}, {'entry': 2, 'relevance': '0.99'}]},
        '/v2/topic/123/entry/2/html': {'title': 'Гражданский кодекс', 'text': '<p>Статья <b>10</b>. Текст.</p><script>hidden</script>'},
    }

    def respond(request):
        assert request.url.host == 'api.garant.ru'
        assert request.headers['authorization'] == 'Bearer test-garant-secret'
        requests.append(request)
        return httpx.Response(200, json=responses[request.url.path])

    fake = SimpleNamespace(HTTPError=httpx.HTTPError,
                           Client=lambda **options: httpx.Client(transport=httpx.MockTransport(respond), **options))
    monkeypatch.setattr(garant, 'httpx', fake)
    client = TestClient(create_app(platform, authentication=False), base_url='http://localhost')
    path = '/api/connections/settings/garant'
    setting = client.put(path, json={'enabled': True, 'auth_mode': 'api', 'api_key': 'test-garant-secret'}).json()
    assert setting == {'enabled': True, 'auth_mode': 'api', 'api_key_present': True, 'browser_login_present': False}
    assert client.post(path + '/check', json={}).json() == {'ok': True, 'sample_count': 1}
    hub = platform.runner.builtins
    search = hub.run('garant_search', {'query': 'ГК РФ', 'limit': 1})
    assert search['results'][0]['url'] == 'https://d.garant.ru/#/document/123'
    assert json.loads(requests[-1].content)['env'] == 'internet'
    assert hub.run('garant_info', {'topic': 123})['status'] == 'Действующие'
    assert hub.run('garant_excerpt', {'topic': 123, 'query': 'статья 10'})['text'] == 'Статья 10. Текст.'
    config = platform.config.connections.garant
    config.api_key = SecretStr('bad\0secret')
    with pytest.raises(ValueError, match='без префикса Bearer'):
        garant.search(config, 'ГК', 1)


def test_garant_browser_uses_only_validated_browser_results(platform, monkeypatch):
    class Model:
        def chat(self, messages, tools):
            output = next((message for message in messages if message['role'] == 'tool'), None)
            if output:
                data = json.loads(output['content'])
                assert data['access'] == 'browser' and data['results'][0]['topic'] == 123
                return {'role': 'assistant', 'content': 'Результаты получены.'}
            assert 'garant_search' in {tool['function']['name'] for tool in tools}
            return {'role': 'assistant', 'tool_calls': [{'id': 'search', 'function': {
                'name': 'garant_search', 'arguments': json.dumps({'query': 'ГК РФ', 'limit': 1})}}]}

    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: Model())
    monkeypatch.setattr(garant, 'search', lambda *_: pytest.fail('A browser connection must not call the REST API'))
    app = create_app(platform, authentication=False)
    with TestClient(app, base_url='http://localhost') as client:
        settings = client.put('/api/connections/settings/garant', json={'enabled': True}).json()
        assert settings['auth_mode'] == 'browser' and not settings['api_key_present']
        launch = client.post('/api/chat', json={'conversation': True, 'message': 'Найди ГК РФ в ГАРАНТе',
                                               'garant_browser': True, 'transport': 'poll'}).json()
        run = '/api/chat/runs/' + launch['run_id']
        deadline = time.monotonic() + 4
        approval = None
        while time.monotonic() < deadline and approval is None:
            approval = next((event for event in client.get(run).json()['events'] if event['type'] == 'confirmation'), None)
            time.sleep(.01)
        assert approval and approval['garant_browser'] == {'action': 'search', 'query': 'ГК РФ', 'limit': 1}
        endpoint = '/api/confirmations/' + approval['id']
        assert client.post(endpoint, json={'approved': True}).status_code == 409
        result = {'kind': 'results', 'documents': [{'url': 'https://other.invalid/#/document/123', 'title': 'Кодекс'}]}
        assert client.post(endpoint + '/garant', json=result).status_code == 400
        result['documents'][0]['url'] = 'https://internet.garant.ru/#%2Fdocument%2F123%2Fentry%2F0%3A1'
        assert client.post(endpoint + '/garant', json=result).status_code == 200
        assert client.post(endpoint + '/garant', json=result).status_code == 404
        events = []
        while time.monotonic() < deadline:
            response = client.get(run).json()
            events.extend(response['events'])
            if response['done']:
                break
            time.sleep(.01)
        assert any(event['type'] == 'done' and event['content'] == 'Результаты получены.' for event in events)


def test_garant_settings_keep_encrypted_login_separate_from_public_settings(platform):
    encrypted = {'key_id': 'a' * 36, 'wrapped_key': 'A' * 342 + '==', 'iv': 'A' * 16, 'ciphertext': 'A' * 24}
    client = TestClient(create_app(platform, authentication=False), base_url='http://localhost')
    settings = '/api/connections/settings/garant'
    login = '/api/connections/garant/browser-login'
    response = client.put(settings, json={'enabled': True, 'browser_login': encrypted})
    assert response.json()['browser_login_present']
    assert 'browser_login' not in response.json()
    assert 'browser_login' not in client.get('/api/settings').json()['connections']['garant']
    result = client.get(login)
    assert result.json() == {'login': encrypted} and result.headers['cache-control'] == 'no-store'
    assert client.put(settings, json={'enabled': False}).status_code == 200
    assert client.get(login).status_code == 409
    assert client.put(settings, json={'enabled': True}).json()['browser_login_present']
    assert client.get(login).json() == {'login': encrypted}
    assert not client.put(settings, json={'browser_login': None}).json()['browser_login_present']
    assert client.get(login).json() == {'login': None}
