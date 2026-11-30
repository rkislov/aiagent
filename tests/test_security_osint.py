import json

import httpx
import pytest

from superagent.gateway.agent_templates import security_auditor
from superagent.integrations import security_osint
from test_runner import Scripted, call


ADVISORIES = {'mode': 'advisories', 'data': {'ecosystem': 'PyPI', 'package': 'jinja2', 'version': '3.1.4'}}


@pytest.mark.parametrize(('web_enabled', 'approved', 'expected_calls'), [(False, True, 0), (True, False, 0), (True, True, 1)])
def test_advisories_use_only_osv_with_web_and_approval(platform, monkeypatch, web_enabled, approved, expected_calls):
    requests = []

    def respond(request):
        assert request.method == 'POST' and str(request.url) == security_osint.OSV_QUERY_URL
        assert json.loads(request.content) == {'package': {'ecosystem': 'PyPI', 'name': 'jinja2'}, 'version': '3.1.4'}
        requests.append(request)
        return httpx.Response(200, json={
            'vulns': [{'id': 'TEST-2026-1', 'summary': 'Example advisory', 'details': 'Untrusted body'},
                      {'id': 'TEST-2026-2', 'withdrawn': '2026-11-30'}],
            'next_page_token': 'another-page',
        })

    http_client = httpx.Client
    monkeypatch.setattr(security_osint.httpx, 'Client', lambda **options: http_client(
        transport=httpx.MockTransport(respond), **options,
    ))
    agent = security_auditor('demo:office')
    platform.registry.save_agent(agent)

    def confirm(approval):
        assert not requests
        assert approval['preview']['api_url'] == security_osint.OSV_QUERY_URL
        return approved

    provider = Scripted([call('security_osint', ADVISORIES), {'role': 'assistant', 'content': 'done'}])
    events = list(platform.runner.run(agent.name, 'Проверь бюллетени', provider=provider, confirm=confirm, web_enabled=web_enabled))
    assert len(requests) == expected_calls
    result = next(event for event in events if event['type'] == 'skill_result')
    if expected_calls:
        summary = result['output']['osint']
        assert summary['advisories'] == [{
            'id': 'TEST-2026-1', 'summary': 'Example advisory', 'url': 'https://osv.dev/vulnerability/TEST-2026-1',
        }]
        assert summary['incomplete'] is True
    else:
        assert 'error' in result['output']


def test_shodan_inventory_comparison_ignores_addresses_outside_scope(platform, monkeypatch):
    def unexpected_network(**options):
        pytest.fail('Offline inventory comparison opened an HTTP client')

    monkeypatch.setattr(security_osint.httpx, 'Client', unexpected_network)
    data = {'inventory': {'192.0.2.1': ['tcp/443', 'udp/53']}, 'observations': [
        {'ip_str': '192.0.2.1', 'port': 443, 'transport': 'tcp'},
        {'ip_str': '192.0.2.1', 'port': 80, 'transport': 'tcp'},
        {'ip_str': '192.0.2.2', 'port': 80, 'transport': 'tcp'},
    ]}
    result = platform.runner.builtins.run('security_osint', {'mode': 'exposure', 'data': data})['osint']
    assert result['assets'] == [{
        'ip': '192.0.2.1', 'expected_observed': ['tcp/443'], 'unexpected_observed': ['tcp/80'],
        'expected_not_observed': ['udp/53'],
    }]
    assert result['outside_inventory_ignored'] == 1

    with pytest.raises(ValueError, match='только ip_str'):
        platform.runner.builtins.run('security_osint', {'mode': 'exposure', 'data': {
            **data, 'observations': [{**data['observations'][0], 'data': 'raw banner'}],
        }})
