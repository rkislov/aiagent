import json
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
    setting = client.put(path, json={'enabled': True, 'api_key': 'test-garant-secret'}).json()
    assert setting == {'enabled': True, 'api_key_present': True}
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
