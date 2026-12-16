"""Admin dashboard, individual probes and automatic routing share real provider measurements."""
import json

import httpx
import pytest

from superagent.auth import Auth
from test_background_jobs import launch, result, web
from test_providers import sse, transport
from test_user_admin_sharing import enroll

BASE = '/api/model-center'
FIRST = 'corp:alpha'
SECOND = 'corp:beta'


@pytest.fixture
def center(platform, monkeypatch):
    auth = Auth(platform.root)
    _, admin, _ = enroll(auth, 'owner')
    _, member, _ = enroll(auth, 'member')
    provider = dict(type='openai', base_url='https://private-host.invalid/v1', api_key='private-api-key',
                    models=['alpha', 'beta'], routing={
                        'alpha': dict(input_usd=1, output_usd=2, trusted=True),
                        'beta': dict(input_usd=8, output_usd=9),
                    })
    requests = []
    failures = set()

    def handle(request):
        body = json.loads(request.content)
        if body['messages'] == [{'role': 'user', 'content': 'Reply OK'}]:
            assert request.extensions['timeout']['read'] <= 30
        requests.append(body)
        if body['model'] in failures:
            return httpx.Response(429, text='private-upstream-error', headers={'request-id': 'private-id'})
        return httpx.Response(200, text=sse([
            {'choices': [{'delta': {'content': 'private-output'}}]},
            {'usage': {'prompt_tokens': 11, 'completion_tokens': 5}},
        ]))

    with web(platform, authenticated=True) as client:
        transport(monkeypatch, handle)
        client.cookies.set('session', admin)
        saved = client.put('/api/settings', json={'providers': {'corp': provider}})
        assert saved.is_success, saved.text
        yield client, admin, member, requests, failures


def overview(client):
    response = client.get(BASE)
    assert response.status_code == 200 and 'no-store' in response.headers['cache-control']
    assert 'private-' not in response.text
    return {row['model']: row for row in response.json()['models']}


def auto_chat(client):
    run = launch(client, message='private-prompt', routing={'priority': 'cost'})
    end = result(client, run)['events'][-1]
    assert end['type'] == 'done' and end['content'] == 'private-output'
    return end['routing']


def test_health_controls_require_admin_and_probe_returns_no_content(center):
    client, admin, member, requests, failures = center
    for token, status in ((None, 401), (member, 403)):
        client.cookies.clear()
        if token:
            client.cookies.set('session', token)
        assert client.get(BASE).status_code == status
        for action in ('test', 'reset'):
            assert client.post(f'{BASE}/{action}', json={'model': FIRST}).status_code == status
    assert requests == []
    client.cookies.set('session', admin)
    assert client.post(BASE + '/test', json={'model': 'corp:hidden'}).status_code == 404
    assert overview(client)[FIRST]['cost_usd'] is None
    probe = client.post(BASE + '/test', json={'model': FIRST})
    assert probe.json()['ok'] and 'private-' not in probe.text
    assert len(requests) == 1 and requests[0]['model'] == 'alpha'
    assert requests[0]['messages'] == [{'role': 'user', 'content': 'Reply OK'}]
    assert requests[0]['max_tokens'] == 64 and not requests[0].get('tools')
    first = overview(client)[FIRST]
    assert first['successes'] == 1 and first['errors'] == 0
    assert first['total_tokens'] == 16 and first['cost_usd'] == pytest.approx(21e-6)
    assert len(first['history']) == 7 and first['history'][-1]['attempts'] == 1
    failures.add('alpha')
    rejected = client.post(BASE + '/test', json={'model': FIRST})
    assert not rejected.json()['ok'] and '429' in rejected.json()['error']
    assert 'private-' not in rejected.text and len(requests) == 2
    assert overview(client)[FIRST]['transient_errors'] == 1


@pytest.mark.parametrize('action', ['reset', 'test'])
def test_three_real_failovers_pause_shared_model_until_admin_recovery(center, action):
    client, admin, member, requests, failures = center
    client.cookies.set('session', member)
    failures.add('alpha')
    for _ in range(3):
        receipt = auto_chat(client)
        assert receipt['model'] == SECOND and receipt['switches'][0]['from'] == FIRST
    assert [r['model'] for r in requests] == ['alpha', 'beta'] * 3
    failures.clear()
    paused = auto_chat(client)
    assert paused['model'] == SECOND and not paused['switches'] and paused['candidate_count'] == 1
    assert len(requests) == 7
    client.cookies.set('session', admin)
    metrics = overview(client)
    first = metrics[FIRST]
    assert first['errors'] == first['transient_errors'] == first['attempts'] == 3
    assert '429' in first['last_error'] and first['paused_until']
    assert first['total_tokens'] is None and first['cost_usd'] is None
    assert metrics[SECOND]['successes'] == 4 and metrics[SECOND]['total_tokens'] == 64
    response = client.post(f'{BASE}/{action}', json={'model': FIRST})
    assert response.json()['ok'] and 'private-' not in response.text
    first = overview(client)[FIRST]
    assert first['paused_until'] is None and first['errors'] == 3
    assert first['attempts'] == 3 + int(action == 'test')
    client.cookies.set('session', member)
    restored = auto_chat(client)
    assert restored['model'] == FIRST and not restored['switches'] and restored['candidate_count'] == 2
    assert requests[-1]['model'] == 'alpha'


def test_pause_never_relaxes_trust_and_allows_explicit_model_selection(center):
    client, _, member, requests, failures = center
    failures.add('alpha')
    for _ in range(3):
        assert not client.post(BASE + '/test', json={'model': FIRST}).json()['ok']
    client.cookies.set('session', member)
    failures.clear()
    rejected = client.post('/api/chat', json={'conversation': True, 'message': 'private-prompt',
                                               'routing': {'trusted_only': True}})
    assert rejected.status_code == 400 and 'паузе' in rejected.text
    assert len(requests) == 3
    manual = launch(client, model=FIRST)
    assert result(client, manual)['events'][-1]['type'] == 'done'
    assert [r['model'] for r in requests] == ['alpha'] * 4
    assert auto_chat(client)['model'] == FIRST
