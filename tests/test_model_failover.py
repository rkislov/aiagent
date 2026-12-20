"""Model handoffs through real web routes and SQLite stores. No external traffic."""
import json
import threading
import time

import httpx
import pytest

from superagent.core.budgets import BudgetExceeded
from superagent.core.model_timings import read_timings
from superagent.core.providers import factory
from superagent.core.providers.base import ProviderError
from superagent.gateway.config import ModelRoutingSettings
from test_auto_routing import CHEAP, FAST, STRONG, calls
from test_background_jobs import block_until_shutdown, launch, result, web
from test_media_web_schedules import picture

COST = {'priority': 'cost'}
SECRET = 'sensitive-upstream-detail'


@pytest.fixture
def script(calls, monkeypatch):
    """Reuse the routing catalog, recording each attempt even if it fails."""
    configured = factory.configured_provider

    def install(*outcomes, stream=False, prefix=''):
        actions = iter(outcomes)

        def make(*args, **kwargs):
            model = configured(*args, **kwargs)
            record = model.chat

            def send(messages, tools):
                ok = record(messages, tools)
                action = next(actions, ok)
                if callable(action):
                    action = action()
                if isinstance(action, Exception):
                    raise action
                return action

            def generate(messages, tools):
                if prefix:
                    yield {'type': 'delta', 'text': prefix}
                answer = send(messages, tools)
                yield {'type': 'delta', 'text': answer['content']}
                yield {'type': 'message', 'message': answer}

            model.chat = send
            if stream:
                model.stream = generate
            return model

        monkeypatch.setattr(factory, 'configured_provider', make)
        return calls

    return install


def test_switches_update_receipt_execution_and_history_without_replaying_user(platform, script):
    attempts = script(ProviderError(SECRET, status=503), httpx.ReadTimeout(SECRET), stream=True)
    with web(platform) as client:
        run = launch(client, routing=COST, agent='office_assistant')
        events = result(client, run)['events']
        assert [c['model'] for c in attempts] == [CHEAP, FAST, STRONG]
        assert all(c['messages'] == attempts[0]['messages'] and c['tools'] == attempts[0]['tools']
                   for c in attempts)
        assert run['routing']['model'] == CHEAP
        switches = [e['routing'] for e in events if e['type'] == 'model_switch']
        assert [s['model'] for s in switches] == [FAST, STRONG]
        assert len(switches[0]['switches']) == 1
        assert events[-1]['type'] == 'done' and events[-1]['content'] == 'OK'
        receipt = events[-1]['routing']
        assert receipt['model'] == STRONG and receipt['priority'] == 'cost'
        assert [(s['from'], s['to']) for s in receipt['switches']] == [(CHEAP, FAST), (FAST, STRONG)]
        assert all(s['reason'] for s in receipt['switches'])
        assert SECRET not in str(events)
        history = client.get('/api/conversations/' + run['session_id']).json()
        assert [m['role'] for m in history] == ['user', 'assistant']
        assert history[-1]['_routing'] == receipt and history[-1]['_model'] == STRONG
        row, = client.get('/api/operations/runs').json()['runs']
        assert row['model'] == STRONG and row['status'] == 'done'
        assert set(read_timings(platform.root, platform.config, [CHEAP, FAST, STRONG])) == {STRONG}


def test_endpoint_alias_is_not_a_backup(platform, script):
    platform.config.providers['replica'] = platform.config.providers['openai'].model_copy(deep=True)
    attempts = script(TimeoutError('offline'))
    with web(platform) as client:
        run = launch(client, routing=COST)
        events = result(client, run)['events']
        assert [c['model'] for c in attempts] == [CHEAP, FAST]
        assert events[-1]['type'] == 'done'


def test_two_fallback_limit_with_more_eligible_models(platform, script):
    endpoint = platform.config.providers['openai']
    endpoint.models.append('other')
    endpoint.routing['other'] = ModelRoutingSettings(input_usd=99, output_usd=99)
    attempts = script(*(ProviderError('unavailable', status=429) for _ in range(3)))
    with web(platform) as client:
        run = launch(client, routing=COST)
        assert run['routing']['candidate_count'] == 4
        events = result(client, run)['events']
        assert events[-1]['type'] == 'error'
        assert [c['model'] for c in attempts] == [CHEAP, FAST, STRONG]
        assert sum(e['type'] == 'model_switch' for e in events) == 2


@pytest.mark.parametrize('options,model,error', [
    ({'model': CHEAP}, CHEAP, TimeoutError()),
    ({'routing': dict(COST, failover=False)}, CHEAP, ProviderError('offline', status=503)),
    ({'routing': COST}, CHEAP, ProviderError('bad input', status=400)),
    ({'routing': COST}, CHEAP, ProviderError('unauthorized', status=401)),
    ({'routing': COST}, CHEAP, ProviderError('denied', status=403)),
    ({'routing': COST}, CHEAP, BudgetExceeded('budget exhausted')),
    ({'routing': COST, 'reasoning': True}, STRONG, TimeoutError()),
    ({'routing': COST, 'images': [picture()]}, FAST, TimeoutError()),
    ({'routing': dict(COST, trusted_only=True)}, FAST, TimeoutError()),
])
def test_no_handoff_for_disallowed_requests_or_ineligible_models(platform, script, options, model, error):
    attempts = script(error)
    with web(platform) as client:
        events = result(client, launch(client, **options))['events']
        assert [c['model'] for c in attempts] == [model]
        assert all(e['type'] != 'model_switch' for e in events)


def test_partial_stream_is_not_replayed(platform, script):
    attempts = script(httpx.ReadTimeout('interrupted'), stream=True, prefix='Начало ответа')
    with web(platform) as client:
        events = result(client, launch(client, routing=COST))['events']
        assert [e['text'] for e in events if e['type'] == 'delta'] == ['Начало ответа']
        assert events[-1]['type'] == 'error' and len(attempts) == 1
        assert all(e['type'] != 'model_switch' for e in events)


def test_temporary_chat_does_not_retry_after_hidden_partial_output(platform, script):
    attempts = script(httpx.ReadTimeout(SECRET), stream=True, prefix='Начало ответа')
    with web(platform) as client:
        response = client.post('/api/temporary-chat', json={'model': CHEAP, 'messages': ['Test'], 'routing': COST})
        assert response.status_code == 502 and SECRET not in response.text
        assert [c['model'] for c in attempts] == [CHEAP]


@pytest.mark.parametrize('switch_first', [False, True])
def test_tool_execution_closes_handoff_window(platform, script, switch_first):
    call = {'id': 'schedule', 'type': 'function', 'function': {'name': 'schedule_list', 'arguments': '{}'}}
    opening = [ProviderError('unavailable', status=503)] if switch_first else []
    attempts = script(*opening, {'role': 'assistant', 'tool_calls': [call]}, httpx.ReadTimeout('interrupted'))
    with web(platform) as client:
        events = result(client, launch(client, routing=COST))['events']
        assert [e['status'] for e in events if e['type'] == 'skill_result'] == ['ok']
        expected = [CHEAP, FAST, FAST] if switch_first else [CHEAP, CHEAP]
        assert [c['model'] for c in attempts] == expected
        assert sum(e['type'] == 'model_switch' for e in events) == int(switch_first)


def test_tool_results_not_sent_to_revoked_backup(platform, script):
    rule = platform.config.providers['openai'].routing['gpt-5.4']
    rule.trusted = True

    def request_tool_and_revoke():
        rule.trusted = False
        call = {'id': 'schedule', 'type': 'function', 'function': {'name': 'schedule_list', 'arguments': '{}'}}
        return {'role': 'assistant', 'tool_calls': [call]}

    attempts = script(TimeoutError(), request_tool_and_revoke)
    with web(platform) as client:
        run = launch(client, routing=dict(COST, trusted_only=True))
        events = result(client, run)['events']
        assert any(e['type'] == 'skill_result' for e in events)
        assert events[-1]['type'] == 'error' and 'изменились' in events[-1]['error']
        assert [c['model'] for c in attempts] == [FAST, STRONG]


def test_no_trusted_backup_explains_stop_in_temporary_chat(platform, script):
    attempts = script(ProviderError(SECRET, status=503))
    with web(platform) as client:
        response = client.post('/api/temporary-chat', json=dict(
            model=CHEAP, messages=['test'], routing=COST, masked=True))
        assert response.status_code == 502 and SECRET not in response.text
        assert 'доверенной модели нет' in response.text
        assert [c['model'] for c in attempts] == [FAST]


def test_stop_during_timeout_does_not_dispatch_another_model(platform, script):
    entered = threading.Event()
    release = threading.Event()

    def timeout():
        entered.set()
        assert release.wait(5)
        return httpx.ReadTimeout('interrupted')

    attempts = script(timeout)
    with web(platform) as client:
        run = launch(client, routing=COST)
        try:
            assert entered.wait(5)
            assert client.post('/api/chat/runs/' + run['run_id'] + '/cancel', json={}).is_success
        finally:
            release.set()
        assert result(client, run)['events'][-1]['type'] == 'cancelled'
        assert len(attempts) == 1


def test_trust_revalidated_between_attempts(platform, script):
    rule = platform.config.providers['openai'].routing['gpt-5.4']
    rule.trusted = True

    def revoke():
        rule.trusted = False
        return ProviderError('unavailable', status=503)

    attempts = script(revoke)
    with web(platform) as client:
        run = launch(client, routing=dict(COST, trusted_only=True))
        assert run['routing']['candidate_count'] == 2
        events = result(client, run)['events']
        assert events[-1]['type'] == 'error'
        assert [c['model'] for c in attempts] == [FAST]


@pytest.mark.parametrize('temporary', [False, True])
def test_masked_requests_handoff_only_to_trusted_models(platform, script, temporary):
    platform.config.providers['openai'].routing['gpt-5.4'].trusted = True
    marker = '[[AIA-0123456789AB-PERSON-1]]'
    attempts = script(ProviderError(SECRET, status=429))
    payload = dict(model=CHEAP, routing=dict(COST, trusted_only=False))
    with web(platform) as client:
        if temporary:
            response = client.post('/api/temporary-chat', json=dict(payload, messages=[marker], masked=True))
            assert response.status_code == 200 and response.json()['text'] == 'OK'
            receipt = response.json()['routing']
        else:
            response = client.post('/api/privacy/runs', json=dict(payload, message=marker))
            assert response.status_code == 202
            path = '/api/chat/runs/' + response.json()['run_id']
            events = []
            for _ in range(80):
                batch = client.get(path).json()
                events.extend(batch['events'])
                if batch['done']:
                    break
                time.sleep(.02)
            assert batch['done'] and events[-1]['type'] == 'done'
            receipt = events[-1]['routing']
            assert SECRET not in str(events)
        assert receipt['model'] == STRONG and receipt['trusted_only'] and receipt['trusted']
        assert receipt['switches'][0]['from'] == FAST
        assert [c['model'] for c in attempts] == [FAST, STRONG]
        assert all(c['messages'][-1]['content'] == marker and not c['tools'] for c in attempts)
        assert not read_timings(platform.root, platform.config, [CHEAP, FAST, STRONG])
        assert client.get('/api/conversations').json() == []
        for path in ('/api/operations/runs', '/api/audit'):
            data = client.get(path).text
            assert marker not in data and SECRET not in data


@pytest.mark.parametrize('upstream_fails_again', [False, True])
def test_restart_pins_last_dispatched_model_without_fresh_attempts(platform, script, upstream_fails_again):
    entered = threading.Event()
    failures = [httpx.ReadTimeout('unavailable')] if upstream_fails_again else []
    attempts = script(ProviderError('unavailable', status=503), lambda: block_until_shutdown(entered),
                      *failures)
    with web(platform) as client:
        run = launch(client, routing=COST)
        assert entered.wait(5)
        assert [c['model'] for c in attempts] == [CHEAP, FAST]

    # Re-ranking now would prefer a new candidate that never saw the task.
    rule = platform.config.providers['openai'].routing['gpt-5.4']
    rule.input_usd = rule.output_usd = 0
    with web(platform) as client:
        final = result(client, run)['events'][-1]
        assert [c['model'] for c in attempts] == [CHEAP, FAST, FAST]
        assert final['type'] == ('error' if upstream_fails_again else 'done')
        history = client.get('/api/conversations/' + run['session_id']).json()
        assert sum(m['role'] == 'user' for m in history) == 1
        if not upstream_fails_again:
            assert history[-1]['_routing']['model'] == FAST
            assert history[-1]['_routing']['switches'][0]['from'] == CHEAP


def test_adapter_uses_one_request_per_endpoint_and_charges_success(platform, monkeypatch):
    from superagent.gateway.config import ProviderConfig
    from test_budgets import chat_answer as answer
    from test_providers import transport

    seen = []

    def respond(request):
        body = json.loads(request.content)
        assert 'routing' not in body and 'switches' not in str(body)
        seen.append((request.url.host, body['model']))
        if request.url.host == 'primary.invalid':
            return httpx.Response(503, headers={'Retry-After': '0'})
        return answer(total=127)

    platform.config.providers = {
        name: ProviderConfig(base_url=f'https://{name}.invalid/v1', api_key_env=None, models=[model],
                             routing={model: dict(input_usd=rate, output_usd=rate)})
        for name, model, rate in [('primary', 'first', 1), ('backup', 'second', 2)]}
    transport(monkeypatch, respond)
    with web(platform) as client:
        run = launch(client, routing=COST)
        events = result(client, run)['events']
        assert seen == [('primary.invalid', 'first'), ('backup.invalid', 'second')]
        assert events[-1]['type'] == 'done' and events[-1]['routing']['model'] == 'backup:second'
        assert client.get('/api/budgets').json()['user']['used'] == 127


def test_member_cannot_switch_to_revoked_or_newly_admitted_shared_model(platform, script):
    from superagent.auth import Auth
    from test_user_admin_sharing import enroll

    auth = Auth(platform.root)
    _, owner, _ = enroll(auth, 'owner')
    _, member, _ = enroll(auth, 'member')
    started = threading.Event()
    release = threading.Event()

    def waiting():
        started.set()
        assert release.wait(5)
        return httpx.ReadTimeout('unavailable')

    attempts = script(waiting)
    models = ['first', 'second']
    rules = {name: dict(trusted=True, input_usd=i, output_usd=i) for i, name in enumerate(models, 1)}
    endpoint = dict(type='openai', models=models, routing=rules, base_url='https://corp.invalid/v1',
                    api_key='server-key')
    settings = {'providers': {'shared': endpoint}}
    with web(platform, authenticated=True) as client:
        client.cookies.set('session', owner)
        assert client.put('/api/settings', json=settings).is_success
        client.cookies.set('session', member)
        run = launch(client, routing=dict(COST, trusted_only=True))
        try:
            assert started.wait(5) and run['routing']['fallback_count'] == 1
            client.cookies.set('session', owner)
            rules['second']['trusted'] = False
            models.append('third')
            rules['third'] = {'trusted': True}
            assert client.put('/api/settings', json=settings).is_success
            client.cookies.set('session', member)
        finally:
            release.set()
        assert result(client, run)['events'][-1]['type'] == 'error'
        assert [c['model'] for c in attempts] == ['shared:first']


def test_auto_effort_recomputed_for_backup_and_manual_level_preserved(platform, script):
    endpoint = platform.config.providers['openai']
    endpoint.models = ['gpt-5.4', 'gpt-6.3-astra']
    attempts = script(TimeoutError(), dict(role='assistant', content='OK'), TimeoutError())
    with web(platform) as client:
        run = launch(client, routing=COST, reasoning='auto', message='Привет')
        assert result(client, run)['events'][-1]['type'] == 'done'
        assert [(a['model'], a['reasoning']) for a in attempts] == [
            (STRONG, 'none'), ('openai:gpt-6.3-astra', 'low')]
        run = launch(client, routing=COST, reasoning='none', message='Привет')
        assert result(client, run)['events'][-1]['type'] == 'error'
        assert len(attempts) == 3 and attempts[-1]['model'] == STRONG
