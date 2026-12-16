"""Draft trials can ask the model for its next step, never perform the action."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from superagent.core.budgets import estimate_tokens
from superagent.web.app import create_app
from test_auth import login
from test_providers import sse, transport


PREVIEW = '/api/studio/preview'
RUN = '/api/studio/run'
MODEL = 'openai:gpt-4o-mini'
GUIDE = {'name': 'private-review', 'description': 'Проверка', 'instructions': 'secret-guide', 'always-apply': True}


def draft(**options):
    agent = dict(name='draft_writer', model=MODEL, instructions='secret-instructions')
    return dict(agent={**agent, **options}, message='secret-question', max_output=512)


@pytest.fixture
def outbound(monkeypatch):
    requests, responses = [], []

    def handle(request):
        requests.append(json.loads(request.content))
        if not responses:
            pytest.fail('Unexpected outbound request')
        return responses.pop(0)

    transport(monkeypatch, handle)
    return requests, responses


@pytest.fixture
def client(platform, outbound):
    provider = platform.config.providers['openai']
    provider.api_key_env = None
    provider.api_key = SecretStr('studio-test-key')
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as web:
        yield web


def preview(client, payload):
    response = client.post(PREVIEW, json=payload)
    assert response.is_success, response.text
    assert 'no-store' in response.headers['cache-control']
    return response.json()


def run(client, payload, plan):
    response = client.post(RUN, json={**payload, 'fingerprint': plan['fingerprint']})
    assert response.is_success, response.text
    assert 'no-store' in response.headers['cache-control']
    return response.json()


def test_trial_meters_one_model_turn_without_dispatch_or_persistence(client, platform, monkeypatch, outbound):
    payload = draft(skills=['office_create'], guides=[GUIDE['name']])
    assert client.put('/api/guides/' + GUIDE['name'], json=GUIDE).is_success
    plan = preview(client, payload)
    assert not plan['demo']
    assert {'office_create', GUIDE['name']} <= {p['name'] for p in plan['permissions']}
    assert client.get('/api/budgets').json()['user']['used'] == 0
    assert client.get('/api/operations/runs').json()['runs'] == []
    assert 'studio-test-key' not in str(plan)

    def never_execute(*_args, **_kwargs):
        pytest.fail('A trial must not invoke even an auto-approved tool')

    monkeypatch.setattr(platform.runner.builtins, 'run', never_execute)
    monkeypatch.setattr(platform.runner.executor, 'run', never_execute)
    requests, responses = outbound
    calls = [{'index': i, 'id': f'call_{i}', 'function': {'name': name, 'arguments': '{"text":"secret-argument"}'}}
             for i, name in enumerate(('office_create', 'save_report'))]
    responses.append(httpx.Response(200, text=sse([
        {'choices': [{'delta': {'content': 'secret-answer', 'tool_calls': calls}}]},
        {'usage': {'prompt_tokens': 90, 'completion_tokens': 30, 'total_tokens': 120}},
    ])))
    result = run(client, payload, plan)
    body, = requests
    assert body['max_completion_tokens'] == payload['max_output']
    assert payload['agent']['instructions'] in body['messages'][0]['content']
    assert GUIDE['instructions'] in body['messages'][0]['content']
    assert body['messages'][-1]['content'] == payload['message']
    names = {t['function']['name'] for t in body['tools']}
    assert 'office_create' in names and 'save_report' not in names
    estimate = plan['estimate']
    assert estimate['input_tokens'] == estimate_tokens((body['messages'], body['tools']))
    assert estimate['output_tokens'] == 512
    assert estimate['total_tokens'] == estimate['input_tokens'] + 512
    assert result['answer'] == 'secret-answer'
    assert {c['name']: c['available'] for c in result['calls']} == {'office_create': True, 'save_report': False}
    assert 'secret-argument' not in str(result)
    usage = result['usage']
    assert not usage['estimated']
    assert (usage['input_tokens'], usage['output_tokens'], usage['total_tokens']) == (90, 30, 120)
    budget = client.get('/api/budgets').json()['user']
    assert budget['used'] == 120 and budget['reserved'] == 0
    assert client.get('/api/files').json() == []
    assert client.get('/api/conversations').json() == []
    assert 'draft_writer' not in {a['name'] for a in client.get('/api/workspace').json()['agents']}
    row, = client.get('/api/operations/runs').json()['runs']
    assert row['calls'] == 1 and row['total_tokens'] == 120
    audit = client.get('/api/audit').json()
    assert audit and 'secret-' not in str((row, audit))


def test_missing_usage_is_estimated_and_charged_once(client, outbound):
    payload = draft()
    plan = preview(client, payload)
    events = [{'choices': [{'delta': {'content': 'Ответ без статистики'}}]}]
    _, responses = outbound
    responses.append(httpx.Response(200, text=sse(events)))
    usage = run(client, payload, plan)['usage']
    assert usage['estimated'] and usage['output_tokens'] > 0
    assert usage['input_tokens'] == plan['estimate']['input_tokens']
    assert usage['total_tokens'] == usage['input_tokens'] + usage['output_tokens']
    budget = client.get('/api/budgets').json()['user']
    assert budget['used'] == budget['estimated'] == usage['total_tokens']
    assert budget['reserved'] == 0


def test_trial_caps_output_to_budget_and_preserves_a_reported_total_only(client, outbound):
    payload = draft()
    limit = preview(client, payload)['estimate']['input_tokens'] + 64
    assert client.put('/api/budgets', json={'user': limit}).is_success
    plan = preview(client, payload)
    assert plan['remaining'] == plan['estimate']['total_tokens'] == limit
    assert plan['estimate']['output_tokens'] == 64
    requests, responses = outbound
    responses.append(httpx.Response(200, text=sse([
        {'choices': [{'delta': {'content': 'Результат'}}]}, {'usage': {'total_tokens': 94}}
    ])))
    usage = run(client, payload, plan)['usage']
    body, = requests
    assert body['max_completion_tokens'] == 64
    assert usage['total_tokens'] == 94 and not usage['estimated']
    assert usage['input_tokens'] is usage['output_tokens'] is None


def test_provider_failure_never_echoes_request_in_response_or_history(client, monkeypatch):
    payload = draft()
    plan = preview(client, payload)

    def fail(_provider, messages, _tools):
        raise RuntimeError('Model diagnostic: ' + messages[-1]['content'])

    monkeypatch.setattr('superagent.core.providers.openai.OpenAIProvider.chat', fail)
    failed = client.post(RUN, json={**payload, 'fingerprint': plan['fingerprint']})
    assert failed.status_code == 502
    records = [client.get(path).json() for path in ('/api/operations/runs', '/api/audit')]
    assert payload['message'] not in str((failed.json(), records))


def test_changed_draft_or_guide_requires_a_fresh_preview(client):
    payload = draft(guides=[GUIDE['name']])
    path = '/api/guides/' + GUIDE['name']
    assert client.put(path, json=GUIDE).is_success
    plan = preview(client, payload)
    request = {**payload, 'fingerprint': plan['fingerprint']}
    for changed in ({'message': 'Другая задача'}, {'max_output': 1024},
                    {'agent': {**payload['agent'], 'skills': ['save_report']}}):
        assert client.post(RUN, json={**request, **changed}).status_code == 409
    assert client.put(path, json={**GUIDE, 'instructions': 'Новая инструкция'}).is_success
    assert client.post(RUN, json=request).status_code == 409
    assert client.get('/api/budgets').json()['user']['used'] == 0


@pytest.mark.parametrize('scope', ['user', 'run'])
def test_budget_rechecked_at_launch_even_after_successful_preview(client, scope):
    payload = draft()
    plan = preview(client, payload)
    assert client.put('/api/budgets', json={scope: 1}).is_success
    failed = client.post(RUN, json={**payload, 'fingerprint': plan['fingerprint']})
    assert failed.status_code == 409
    budget = client.get('/api/budgets').json()['user']
    assert budget['used'] == budget['reserved'] == 0


def test_increased_budget_cannot_silently_increase_the_quoted_output_limit(client):
    payload = draft()
    limit = preview(client, payload)['estimate']['input_tokens'] + 64
    assert client.put('/api/budgets', json={'user': limit}).is_success
    plan = preview(client, payload)
    assert plan['estimate']['output_tokens'] == 64
    assert client.put('/api/budgets', json={'user': 0}).is_success
    assert client.post(RUN, json={**payload, 'fingerprint': plan['fingerprint']}).status_code == 409
    assert preview(client, payload)['estimate']['output_tokens'] == payload['max_output']


def test_direct_rate_does_not_apply_to_a_proxy_and_quote_is_bound_to_the_endpoint(client, platform):
    payload = draft()
    direct = preview(client, payload)
    assert direct['rate'] == {'input': 0.15, 'output': 0.6, 'currency': 'USD'}
    platform.config.providers['openai'].base_url = 'https://api.openai.com.proxy.example/v1'
    assert preview(client, payload)['rate'] is None
    assert client.post(RUN, json={**payload, 'fingerprint': direct['fingerprint']}).status_code == 409


def test_missing_key_allows_estimate_but_does_not_transmit_draft(client, platform, outbound):
    platform.config.providers['openai'].api_key = None
    payload = draft()
    plan = preview(client, payload)
    assert plan['missing_key'] and plan['estimate']['input_tokens']
    assert client.post(RUN, json={**payload, 'fingerprint': plan['fingerprint']}).status_code == 409
    assert not outbound[0]


def test_offline_demo_only_proposes_saving_the_report(client, platform):
    payload = draft(model='demo:office', skills=['save_report'])
    payload['message'] = 'Сохрани отчёт'
    plan = preview(client, payload)
    assert plan['demo']
    tested = run(client, payload, plan)
    assert tested['demo'] and tested['usage']['total_tokens'] == 0
    assert [c['name'] for c in tested['calls']] == ['save_report']
    assert not (platform.root / 'data/workspace/report.txt').exists()
    assert client.get('/api/budgets').json()['user']['used'] == 0


def test_draft_keeps_published_agent_and_private_guide_isolated(platform, outbound):
    app = create_app(platform)
    with TestClient(app, base_url='http://localhost') as alice, TestClient(app, base_url='http://localhost') as bob:
        assert alice.post('/api/auth/setup', json={'username': 'alice', 'password': 'alice-long-password'}).is_success
        login(alice, 'alice', 'alice-long-password')
        assert alice.post('/api/users', json={'username': 'bob', 'password': 'bob-long-password'}).is_success
        payload = draft(model='demo:office', instructions='Опубликованная инструкция')
        path = '/api/agents/draft_writer'
        assert alice.put(path, json=payload['agent']).is_success
        shared = alice.post('/api/shared-agents', json={'name': 'draft_writer', 'expected': 1})
        assert shared.is_success
        assert alice.put('/api/guides/' + GUIDE['name'], json=GUIDE).is_success
        trial = draft(model='demo:office', guides=[GUIDE['name']])
        plan = preview(alice, trial)
        assert run(alice, trial, plan)['answer']
        versions = alice.get(path + '/versions').json()
        assert versions['current'] == 1 and versions['definition']['instructions'] == payload['agent']['instructions']
        assert alice.get('/api/sessions/draft_writer').json() == []
        request = {**trial, 'fingerprint': plan['fingerprint']}
        assert bob.post(PREVIEW, json=trial).status_code == bob.post(RUN, json=request).status_code == 401
        login(bob, 'bob', 'bob-long-password')
        public, = bob.get('/api/shared-agents').json()
        assert public['version'] == 1 and public['agent']['instructions'] == payload['agent']['instructions']
        for endpoint, body in ((PREVIEW, trial), (RUN, request)):
            denied = bob.post(endpoint, json=body)
            assert denied.status_code == 400 and GUIDE['instructions'] not in denied.text
        assert bob.get('/api/operations/runs').json()['runs'] == []


def test_trial_cancellation_is_owner_scoped_and_audited(platform, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from uuid import uuid4

    from superagent.core.providers.connection import wait_to_retry

    entered = Event()

    def delayed(_provider, messages, tools):
        entered.set()
        wait_to_retry(5)
        return {'content': 'delayed'}

    monkeypatch.setattr('superagent.core.providers.demo.DemoProvider.chat', delayed)
    app = create_app(platform)
    with TestClient(app, base_url='http://localhost') as alice, TestClient(app, base_url='http://localhost') as bob:
        assert alice.post('/api/auth/setup', json={'username': 'alice', 'password': 'alice-long-password'}).is_success
        login(alice, 'alice', 'alice-long-password')
        assert alice.post('/api/users', json={'username': 'bob', 'password': 'bob-long-password'}).is_success
        login(bob, 'bob', 'bob-long-password')
        payload = draft(model='demo:office')
        key = str(uuid4())
        request = dict(payload, fingerprint=preview(alice, payload)['fingerprint'], request_id=key)
        path = f'{RUN}/{key}/cancel'
        with ThreadPoolExecutor() as pool:
            future = pool.submit(alice.post, RUN, json=request)
            assert entered.wait(2)
            assert bob.post(path, json={}).json()['stopping'] is False
            assert alice.post(RUN, json=request).status_code == 409
            assert alice.post(path, json={}).json()['stopping']
            assert future.result(timeout=2).status_code == 409
        assert not alice.post(path, json={}).json()['stopping']
        row, = alice.get('/api/operations/runs').json()['runs']
        assert row['status'] == 'cancelled'
        assert 'secret-' not in str(row)


@pytest.mark.parametrize('model,price,peak', [
    ('deepseek:deepseek-flash', 0.30, True), ('anthropic:claude-sonnet-4-5', 3, False),
    ('ollama:qwen3:8b', None, False),
])
def test_direct_rate_reference_and_local_unknown_rate(client, model, price, peak):
    result = preview(client, draft(model=model))
    assert result['peak_rate'] is peak
    assert (result['rate'] or {}).get('input') == price


COMPARE = '/api/studio/compare/preview'
SECOND = 'openai:gpt-4.1'


def test_compare_quotes_same_task_caps_per_trial_checks_monthly_total(client, platform, outbound):
    platform.config.providers['openai'].models.append('gpt-4.1')
    payload = draft(skills=['office_create'])
    initial = preview(client, payload)
    cap = initial['estimate']['input_tokens'] + 100
    models = [MODEL, SECOND, 'demo:office']
    assert client.put('/api/budgets', json={'run': cap, 'user': 2 * cap - 1}).is_success
    response = client.post(COMPARE, json={**payload, 'models': models})
    assert response.is_success and 'no-store' in response.headers['cache-control']
    quote = response.json()
    assert [plan['model'] for plan in quote['plans']] == models
    assert [plan['estimate']['output_tokens'] for plan in quote['plans'][:2]] == [100, 100]
    assert quote['total_tokens'] == 2 * cap
    assert quote['monthly_remaining'] == 2 * cap - 1 and quote['over_budget']
    assert 'office_create' in quote['tools']
    assert 'secret-' not in str(quote)
    assert 'studio-test-key' not in str(quote)
    assert client.put('/api/budgets', json={'run': cap, 'user': 2 * cap}).is_success
    allowed = client.post(COMPARE, json={**payload, 'models': models}).json()
    assert allowed['monthly_remaining'] == allowed['total_tokens'] == 2 * cap
    assert not allowed['over_budget']
    assert outbound[0] == []


def test_compare_quotes_are_bound_to_each_model_and_survive_partial_failure(client, platform, outbound):
    platform.config.providers['openai'].models.append('gpt-4.1')
    payload = draft()
    first, second = client.post(COMPARE, json={**payload, 'models': [MODEL, SECOND]}).json()['plans']
    assert first['fingerprint'] != second['fingerprint']
    assert first['rate'] != second['rate']
    assert client.post(RUN, json={**payload, 'fingerprint': second['fingerprint']}).status_code == 409
    requests, responses = outbound
    assert not requests
    responses.extend([httpx.Response(401, text='secret-key'),
                      httpx.Response(200, text=sse([
                          {'choices': [{'delta': {'content': 'Результат'}}]},
                          {'usage': {'prompt_tokens': 100, 'completion_tokens': 31, 'total_tokens': 131}},
                      ]))])
    failure = client.post(RUN, json={**payload, 'fingerprint': first['fingerprint']})
    assert failure.status_code == 502 and 'secret-key' not in failure.text
    result = run(client, draft(model=SECOND), second)
    assert result['answer'] == 'Результат' and result['duration_ms'] > 0
    assert result['usage']['total_tokens'] == 131
    assert len(requests) == 2
    for field in ('messages', 'tools', 'max_completion_tokens'):
        assert requests[0].get(field) == requests[1].get(field)
    assert client.get('/api/conversations').json() == []


@pytest.mark.parametrize('models', [
    [MODEL], [MODEL, MODEL], [MODEL, 'bad name'], [MODEL, 'unknown:model'],
    ['demo:office', MODEL], [MODEL, SECOND, 'demo:office', 'test:a', 'test:b'],
])
def test_compare_rejects_invalid_candidates(client, models, outbound):
    assert client.post(COMPARE, json={**draft(), 'models': models}).status_code in (400, 422)
    assert not outbound[0]
