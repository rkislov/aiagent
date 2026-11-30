import io
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.gateway.agent_templates import security_auditor
from superagent.gateway.config import ShodanConfig
from superagent.integrations import shodan_inventory
from superagent.web.app import create_app
from test_runner import Scripted, call
from test_user_admin_sharing import enroll


INVENTORY = {'1.0.0.1': [443, 8443], '1.1.1.1': [443]}
TEST_KEY = 'test-key-not-a-live-credential'


def setup_connection(monkeypatch):
    requests = []

    class Connection:
        def __init__(self, host, *, timeout):
            assert host == 'api.shodan.io'

        def request(self, method, target, *, headers):
            request = urlsplit(target)
            assert method == 'GET'
            assert parse_qs(request.query) == {'key': [TEST_KEY], 'minify': ['true']}
            assert request.path.startswith('/shodan/host/')
            self.ip = request.path.removeprefix('/shodan/host/')
            requests.append(self.ip)

        def getresponse(self):
            response = io.BytesIO(json.dumps({
                'ports': [443, 80, 80], 'last_update': '2026-11-30T12:00:00',
                'hostnames': ['ignored.example'], 'data': ['ignored banner'],
            }).encode())
            response.status = 200 if self.ip == '1.0.0.1' else 404
            return response

        def close(self):
            pass

    monkeypatch.setattr(shodan_inventory, 'HTTPSConnection', Connection)
    return requests


def test_shodan_connection_is_personal_and_uses_only_saved_scope(platform, monkeypatch):
    requests = setup_connection(monkeypatch)
    auth = Auth(platform.root)
    _, owner, _ = enroll(auth, 'owner')
    _, other, _ = enroll(auth, 'member')
    with TestClient(create_app(platform), base_url='http://localhost') as client:
        path = '/api/connections/settings'
        route = '/api/connections/shodan_check/test'
        client.cookies.set('session', owner)
        settings = client.get(path).json()
        settings['connections']['shodan'].update(enabled=True, api_key=TEST_KEY, inventory=INVENTORY)
        saved = client.put(path, json=settings)
        assert saved.status_code == 200 and TEST_KEY not in saved.text
        assert saved.json()['connections']['shodan']['api_key_present']
        assert client.put(path, json=saved.json()).status_code == 200
        assert client.post(route, json={'ip': '9.9.9.9'}).status_code == 400
        assert requests == []
        result = client.post(route, json={})
        assert result.status_code == 200
        assert requests == list(INVENTORY)
        assert result.json()['shodan']['assets'] == [
            {'ip': '1.0.0.1', 'status': 'observed', 'last_update': '2026-11-30T12:00:00',
             'unexpected_ports': [80], 'expected_observed': [443], 'expected_not_observed': [8443]},
            {'ip': '1.1.1.1', 'status': 'not_indexed'},
        ]
        assert TEST_KEY not in result.text
        client.cookies.set('session', other)
        assert not client.get(path).json()['connections']['shodan']['api_key_present']
        assert client.post(route, json={}).status_code == 400
        assert requests == list(INVENTORY)


@pytest.mark.parametrize(('web', 'action', 'expected'), [
    (False, 'approve', 0), (True, 'deny', 0), (True, 'edit', 0), (True, 'approve', 2),
])
def test_agent_requests_only_the_confirmed_inventory(platform, monkeypatch, web, action, expected):
    requests = setup_connection(monkeypatch)
    platform.config.connections.shodan = ShodanConfig(enabled=True, api_key=TEST_KEY, inventory=INVENTORY)
    agent = security_auditor('demo:office')
    platform.registry.save_agent(agent)
    provider = Scripted([call('shodan_check', {}), {'role': 'assistant', 'content': 'done'}])

    def confirm(approval):
        assert requests == []
        assert approval['preview']['input'] == {'inventory': INVENTORY}
        assert TEST_KEY not in str(approval)
        if action == 'edit':
            platform.config.connections.shodan = ShodanConfig(enabled=True, api_key=TEST_KEY, inventory={'9.9.9.9': [443]})
        return action != 'deny'

    events = list(platform.runner.run(agent.name, 'Проверь мои IP', provider=provider, confirm=confirm, web_enabled=web))
    assert len(requests) == expected
    result = next(item for item in events if item['type'] == 'skill_result')
    assert (result['status'] == 'ok') is bool(expected)


@pytest.mark.parametrize('address', ['https://example.test', '1.0.0.0/24', '10.0.0.1', '224.0.0.1'])
def test_shodan_inventory_rejects_ranges_urls_and_non_public_targets(address):
    with pytest.raises(ValueError, match='публичные IP'):
        ShodanConfig(inventory={address: [443]})
