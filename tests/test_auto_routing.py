"""Automatic routing through the web endpoints, with no external model calls."""
import threading
import time

import pytest
from pydantic import SecretStr

from superagent.auth import Auth
from superagent.core import chat_jobs
from superagent.core.budgets import estimate_tokens
from superagent.core.model_timings import read_timings
from superagent.core.providers import factory
from superagent.gateway.config import ProviderConfig
from superagent.web import temporary
from test_background_jobs import block_until_shutdown, launch, result, web
from test_media_web_schedules import picture
from test_user_admin_sharing import enroll


CHEAP = 'openai:gpt-4o-mini'
FAST = 'openai:gpt-4.1'
STRONG = 'openai:gpt-5.4'
INACTIVE = 'openai:gpt-4o'


@pytest.fixture
def calls(platform, monkeypatch):
    models = {
        'gpt-4o-mini': dict(quality='light', speed_ms=500, input_usd=.1, output_usd=.2, vision=False),
        'gpt-4.1': dict(quality='standard', speed_ms=70, input_usd=1, output_usd=2, vision=True, trusted=True),
        'gpt-5.4': dict(quality='advanced', speed_ms=900, input_usd=5, output_usd=10, vision=False),
        'gpt-4o': dict(enabled=False, quality='advanced', speed_ms=1, input_usd=0, output_usd=0),
    }
    endpoint = ProviderConfig(models=[*models, 'text-embedding-3-small', 'whisper-1'],
                              api_key_env=None, api_key=SecretStr('secret-key'),
                              routing=models)
    platform.config.providers = {'openai': endpoint, 'demo': platform.config.providers['demo']}
    seen = []

    def fake_provider(name, provider, model_id, config):
        class FakeModel:
            reasoning = None

            def chat(self, messages, tools):
                seen.append(dict(model=f'{name}:{model_id}', messages=messages.copy(),
                                 tools=tools, reasoning=self.reasoning))
                return dict(role='assistant', content='OK')

        return FakeModel()

    monkeypatch.setattr(factory, 'configured_provider', fake_provider)
    return seen


def test_priorities_receipt_history_and_manual_selection(platform, calls):
    with web(platform) as client:
        for priority, model in [('speed', FAST), ('cost', CHEAP), ('quality', STRONG), ('balanced', STRONG)]:
            task = 'Проанализируй договор и проверь риски' if priority == 'balanced' else 'Привет'
            run = launch(client, message=task, routing={} if priority == 'balanced' else dict(priority=priority))
            receipt = run['routing']
            assert receipt['model'] == model and receipt['priority'] == priority
            assert receipt['complexity'] == ('complex' if priority == 'balanced' else 'simple')
            assert receipt['candidate_count'] == 3 and not receipt['trusted_only']
            assert task not in str(receipt) and 'secret-key' not in str(receipt)
            done = result(client, run)['events'][-1]
            assert done['type'] == 'done' and done['routing'] == receipt
            history = client.get('/api/conversations/' + run['session_id']).json()
            assert history[-1]['role'] == 'assistant' and history[-1]['_routing'] == receipt
            assert calls[-1]['model'] == model

        # Opting a model out of the automatic pool must not disable explicit selection.
        manual = launch(client, model=INACTIVE, session_id=run['session_id'])
        done = result(client, manual)['events'][-1]
        assert done['type'] == 'done' and not manual.get('routing') and not done.get('routing')
        assert calls[-1]['model'] == INACTIVE
        assert '_routing' not in str(calls[-1]['messages'])
        assert len(calls) == 5


def test_agent_override_preserves_agent_and_its_permissions(platform, calls):
    agent = platform.registry.agents['office_assistant']
    agent.model = CHEAP
    before = agent.model_dump()
    with web(platform) as client:
        auto = launch(client, agent=agent.name, routing=dict(priority='quality'))
        assert result(client, auto)['events'][-1]['type'] == 'done'
        regular = launch(client, agent=agent.name)
        assert result(client, regular)['events'][-1]['type'] == 'done'
        assert [c['model'] for c in calls] == [STRONG, CHEAP]
        assert agent.instructions.strip() in calls[0]['messages'][0]['content']
        assert calls[0]['tools'] and calls[0]['tools'] == calls[1]['tools']
        assert platform.registry.agents[agent.name].model_dump() == before
        rows = client.get('/api/operations/runs').json()['runs']
        assert {r['model'] for r in rows if r['agent'] == agent.name} == {STRONG, CHEAP}


def test_hard_filters_and_no_fallback(platform, calls):
    with web(platform) as client:
        for options, model in [({'images': [picture()]}, FAST), ({'reasoning': True}, STRONG)]:
            run = launch(client, routing=dict(priority='cost'), **options)
            assert run['routing']['model'] == model
            assert result(client, run)['events'][-1]['type'] == 'done'
        assert calls[-1]['reasoning'] is True
        assert [c['model'] for c in calls] == [FAST, STRONG]

        def rejected(**options):
            payload = dict(conversation=True, message='not dispatched', transport='poll',
                           routing=dict(trusted_only=True))
            response = client.post('/api/chat', json={**payload, **options})
            assert response.status_code in (400, 409), response.text

        rejected(reasoning=True)
        endpoint = platform.config.providers['openai']
        endpoint.routing['gpt-4.1'].trusted = False
        rejected()
        endpoint.api_key = None
        rejected(routing={})
        del platform.config.providers['openai']
        rejected(routing={})
        assert len(calls) == len(client.get('/api/operations/runs').json()['runs']) == 2


def test_private_route_forces_trust_and_stays_out_of_history(platform, calls):
    marker = '[[AIA-0123456789AB-PERSON-1]]'
    payload = dict(model=CHEAP, message=marker, routing=dict(priority='cost', trusted_only=False))
    with web(platform) as client:
        response = client.post('/api/privacy/runs', json=payload)
        assert response.status_code == 202, response.text
        run = response.json()
        assert run['routing']['trusted_only'] and run['routing']['model'] == FAST
        assert response.headers['cache-control'] == 'no-store'
        path = '/api/chat/runs/' + run['run_id']
        assert client.get(path + '?after=0').status_code == 404
        events = []
        for _ in range(80):
            batch = client.get(path).json()
            events.extend(batch['events'])
            if batch['done']:
                break
            time.sleep(.02)
        assert batch['done'] and events[-1]['type'] == 'done'
        call, = calls
        assert call['model'] == FAST and not call['tools'] and call['messages'][-1]['content'] == marker
        platform.config.providers['openai'].routing['gpt-4.1'].trusted = False
        assert client.post('/api/privacy/runs', json=payload).status_code in (400, 409)
        assert len(calls) == 1
        assert client.get('/api/conversations').json() == []
        with chat_jobs.connection(platform.operations.path) as db:
            assert db.execute('select count(*) from chat_jobs').fetchone()[0] == 0
        for path in ('/api/operations/runs', '/api/audit'):
            assert marker not in client.get(path).text


def test_temporary_chat_routes_on_latest_task_and_keeps_no_history(platform, calls):
    marker = 'TEMPORARY_SECRET_89713'
    messages = ['Проанализируй договор', 'ОК', marker]
    path = '/api/temporary-chat'
    payload = dict(messages=messages, model=CHEAP, routing=dict(priority='cost'))
    with web(platform) as client:
        for masked, model in ((False, CHEAP), (True, FAST)):
            response = client.post(path, json=dict(payload, masked=masked))
            assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
            receipt = response.json()['routing']
            assert receipt['model'] == model and receipt['trusted_only'] is masked
            assert receipt['complexity'] == 'simple' and receipt['input_tokens'] == estimate_tokens(calls[-1]['messages'])
            assert marker not in response.text and response.json()['text'] == 'OK'
            assert calls[-1]['model'] == model and not calls[-1]['tools']
            assert [m['content'] for m in calls[-1]['messages'][1:]] == messages
        assert FAST in client.get('/api/audit').text
        platform.config.providers['openai'].routing['gpt-4.1'].trusted = False
        assert client.post(path, json=dict(payload, masked=True)).status_code == 400
        assert client.post(path, json=dict(payload, masked='false')).status_code == 422
        assert len(calls) == 2
        assert client.get('/api/conversations').json() == []
        assert client.get('/api/operations/runs').json()['runs'] == []
        assert read_timings(platform.root, platform.config, [FAST, CHEAP]) == {}
        for file in (platform.root / 'data').rglob('*'):
            if file.is_file():
                assert marker.encode() not in file.read_bytes()


def test_temporary_cancel_before_dispatch_never_sends_prompt(platform, calls, monkeypatch):
    async def cancel(generate, cancelled, *args):
        cancelled.set()
        return generate()

    monkeypatch.setattr(temporary, 'run_one_shot', cancel)
    with web(platform) as client:
        payload = dict(messages=['private'], model=CHEAP, masked=True, routing={})
        response = client.post('/api/temporary-chat', json=payload)
        assert response.status_code == 409 and not calls


def test_member_key_cannot_inherit_shared_connection_trust(platform, calls):
    auth = Auth(platform.root)
    _, owner, _ = enroll(auth, 'owner')
    _, member, _ = enroll(auth, 'member')
    provider = dict(type='openai', base_url='https://corp.invalid/v1', models=['alpha'])
    shared = dict(provider, api_key='server-key', routing={'alpha': dict(trusted=True)})
    personal = dict(provider, api_key='personal-key')
    model = 'corp:alpha'
    with web(platform, authenticated=True) as client:
        client.cookies.set('session', owner)
        assert client.put('/api/settings', json={'providers': {'corp': shared}}).is_success
        client.cookies.set('session', member)
        run = launch(client, routing=dict(trusted_only=True))
        assert run['routing']['model'] == model and run['routing']['trusted']
        assert result(client, run)['events'][-1]['type'] == 'done'

        assert client.put('/api/settings', json={'providers': {'corp': shared}}).status_code == 403
        assert client.put('/api/settings', json={'providers': {'corp': personal}}).is_success
        available = client.get('/api/workspace').json()['auto_models']
        assert not next(item['trusted'] for item in available if item['model'] == model)
        payload = dict(model=model, message='not dispatched', routing=dict(trusted_only=True))
        assert client.post('/api/chat', json=dict(payload, conversation=True)).status_code == 400
        assert client.post('/api/privacy/runs', json=payload).status_code == 400
        temporary = dict(model=model, messages=['private'], masked=True, routing={})
        assert client.post('/api/temporary-chat', json=temporary).status_code == 400
        assert len(calls) == 1


@pytest.mark.parametrize('revoke', [False, True])
def test_recovery_pins_model_and_rechecks_trust(platform, calls, monkeypatch, revoke):
    entered = threading.Event()
    configured = factory.configured_provider

    def blocking(*args, **kwargs):
        model = configured(*args, **kwargs)
        chat = model.chat

        def once(messages, tools):
            answer = chat(messages, tools)
            if len(calls) == 1:
                block_until_shutdown(entered)
            return answer

        model.chat = once
        return model

    monkeypatch.setattr(factory, 'configured_provider', blocking)
    with web(platform) as client:
        run = launch(client, routing=dict(priority='speed', trusted_only=True))
        assert run['routing']['model'] == FAST and entered.wait(5)
    settings = platform.config.providers['openai'].routing
    settings['gpt-4o-mini'].trusted = True
    settings['gpt-4o-mini'].speed_ms = 1
    settings['gpt-4.1'].trusted = not revoke
    with web(platform) as client:
        final = result(client, run)['events'][-1]
        assert final['type'] == ('error' if revoke else 'done')
        assert [c['model'] for c in calls] == ([FAST] if revoke else [FAST, FAST])


def test_auto_skips_unverified_loopback_example_until_explicitly_configured(platform, calls):
    endpoint = ProviderConfig(type='ollama', base_url='http://localhost:11434',
                              api_key_env=None, models=['qwen3:8b'])
    platform.config.providers = {'ollama': endpoint}
    with web(platform) as client:
        assert client.get('/api/workspace').json()['auto_models'] == []
        assert client.post('/api/chat', json=dict(conversation=True, message='test', routing={})).status_code == 400
        assert not calls
        from superagent.gateway.config import ModelRoutingSettings
        endpoint.routing['qwen3:8b'] = ModelRoutingSettings(enabled=True)
        assert client.get('/api/workspace').json()['auto_models'][0]['model'] == 'ollama:qwen3:8b'
        assert launch(client, routing={})['routing']['model'] == 'ollama:qwen3:8b'


def test_pinned_route_is_rejected_if_connection_changes(platform, calls):
    from superagent.web.routing import route_for_task, routed_provider, RoutingPolicy
    route = route_for_task(platform, RoutingPolicy(trusted_only=True), admin=True, task='hello', tokens=5)
    platform.config.providers['openai'].base_url = 'https://changed.invalid/v1'
    with pytest.raises(ValueError, match='изменились'):
        routed_provider(platform.config, route, FAST, True, True)
    assert not calls


def test_real_adapter_receives_one_resolved_id_without_policy_and_enforces_budget(platform, monkeypatch):
    import json
    from test_budgets import chat_answer as answer
    from test_providers import transport

    seen = []
    def respond(request):
        assert request.url.host == 'adapter.invalid'
        seen.append(json.loads(request.content))
        return answer(total=127)

    platform.config.providers = {'custom': ProviderConfig(
        base_url='https://adapter.invalid/v1', api_key_env=None, models=['small', 'large'],
        routing={'small': dict(quality='light', input_usd=.01, output_usd=.02),
                 'large': dict(quality='advanced', input_usd=1, output_usd=2)})}
    transport(monkeypatch, respond)
    with web(platform) as client:
        run = launch(client, model='demo:office', routing={'priority': 'cost'})
        assert result(client, run)['events'][-1]['type'] == 'done'
        assert len(seen) == 1 and seen[0]['model'] == 'small' and 'routing' not in seen[0]
        assert client.get('/api/budgets').json()['user']['used'] == 127
        assert client.put('/api/budgets', json={'user':127}).is_success
        blocked = launch(client, routing={'priority':'quality'})
        final = result(client, blocked)['events'][-1]
        assert len(seen) == 1
        assert 'лимит' in str(final).lower()


def test_reasoning_options_and_auto_effort_across_chat_modes(platform, calls):
    endpoint = platform.config.providers['openai']
    endpoint.models.extend(['gpt-6.3-astra', 'gpt-5.4-nano-2026-03-17', 'gpt-5.5-pro', 'chat-latest'])
    with web(platform) as client:
        workspace = client.get('/api/workspace').json()
        levels = workspace['reasoning_options']
        astra = 'openai:gpt-6.3-astra'
        assert levels[astra] == ['auto', 'low', 'medium', 'high', 'xhigh', 'max']
        assert astra not in workspace['reasoning_models']
        assert levels[STRONG] == levels['openai:gpt-5.4-nano-2026-03-17'] == [
            'auto', 'none', 'low', 'medium', 'high', 'xhigh']
        assert levels['openai:gpt-5.5-pro'] == ['auto', 'medium', 'high', 'xhigh']
        assert 'openai:chat-latest' not in levels and CHEAP not in levels
        assert workspace['reasoning_fixed'] == {'openai:chat-latest': 'medium'}
        assert 'openai:chat-latest' not in workspace['reasoning_models']
        assert all(m['reasoning_options'] == levels.get(m['model'], []) for m in workspace['auto_models'])

        for model, task, choice, effort in [
            (STRONG, 'Привет!', 'auto', 'none'),
            (STRONG, 'Подготовь письмо', 'auto', 'medium'),
            (STRONG, 'Сверь договор и приложения', 'auto', 'high'),
            (STRONG, 'Сверь договор и приложения', 'none', 'none'),
            (astra, 'Привет!', 'auto', 'low'),
            (astra, 'Привет!', 'max', 'max'),
            ('openai:gpt-5.5-pro', 'Кратко', 'auto', 'medium'),
        ]:
            run = launch(client, model=model, reasoning=choice, message=task)
            assert result(client, run)['events'][-1]['type'] == 'done'
            assert calls[-1]['model'] == model and calls[-1]['reasoning'] == effort
            assert calls[-1]['tools']

        count = len(calls)
        for model, choice in [(astra, 'none'), (STRONG, 'max'), (STRONG, 'minimal'),
                              (CHEAP, 'low'), (STRONG, 'off'), (STRONG, 1)]:
            response = client.post('/api/chat', json=dict(conversation=True, model=model, message='hi', reasoning=choice))
            assert response.status_code in (400, 422)
        assert len(calls) == count

        for opts, expected in [({}, 'high'), ({'routing': {'priority':'quality'}}, 'high')]:
            response = client.post('/api/temporary-chat', json=dict(
                model=STRONG, messages=['Проверь договор'], reasoning='auto', **opts))
            assert response.is_success and calls[-1]['reasoning'] == expected and not calls[-1]['tools']
        rejected = client.post('/api/temporary-chat', json=dict(model=astra, messages=['Hi'], reasoning='none'))
        assert rejected.status_code == 400
        private = client.post('/api/privacy/runs', json=dict(
            model=STRONG, message='Проверь договор [[AIA-1]]', reasoning='auto'))
        assert private.status_code == 202
        for _ in range(80):
            if client.get('/api/chat/runs/' + private.json()['run_id']).json()['done']:
                break
            time.sleep(.02)
        assert len(calls) == count + 3 and calls[-1]['reasoning'] == 'high' and not calls[-1]['tools']


def test_deepseek_effort_in_workspace_and_chat(platform, calls):
    models = ['deepseek-flash', 'deepseek-v4-pro']
    platform.config.providers = {
        'ds': ProviderConfig(base_url='https://api.deepseek.com/v1', models=models,
                             api_key_env=None, api_key='example'),
        'proxy': ProviderConfig(base_url='https://proxy.invalid', models=models,
                                api_key_env=None, api_key='example'),
    }
    with web(platform) as client:
        ws = client.get('/api/workspace').json()
        levels = ['auto', 'none', 'low', 'high', 'max']
        assert ws['reasoning_options'] == {f'ds:{model}': levels for model in models}
        assert set(ws['reasoning_models']) == {f'ds:{model}' for model in models}
        for task, choice, effort in [('Привет', 'auto', 'none'), ('Подготовь письмо', 'auto', 'low'),
                                     ('Проверь договор', 'auto', 'high'), ('Привет', 'max', 'max')]:
            run = launch(client, model='ds:deepseek-flash', reasoning=choice, message=task)
            assert result(client, run)['events'][-1]['type'] == 'done'
            assert calls[-1]['reasoning'] == effort and calls[-1]['tools']
        for choice in ['low', 'max', True, False]:
            run = launch(client, message='Привет', routing={'priority': 'cost'}, reasoning=choice)
            assert result(client, run)['events'][-1]['type'] == 'done'
            assert calls[-1]['model'].startswith('ds:') and calls[-1]['reasoning'] == choice
        count = len(calls)
        for choice in ['medium', 'xhigh', 'minimal']:
            rejected = client.post('/api/chat', json=dict(conversation=True, model='ds:deepseek-v4-pro',
                                                           reasoning=choice, message='Привет'))
            assert rejected.status_code == 400
        assert len(calls) == count
        temp = client.post('/api/temporary-chat', json=dict(model='ds:deepseek-v4-pro',
                           messages=['Напиши письмо'], reasoning='auto'))
        assert temp.is_success and calls[-1]['reasoning'] == 'low'


def test_reasoning_is_filtered_before_ranking_without_relaxing_privacy(platform, calls):
    endpoint = platform.config.providers['openai']
    endpoint.models.extend(['gpt-6.3-astra'])
    with web(platform) as client:
        for choice, model, effort in [('auto', CHEAP, None), ('none', STRONG, 'none'),
                                      ('max', 'openai:gpt-6.3-astra', 'max')]:
            run = launch(client, message='Привет', routing={'priority': 'cost'}, reasoning=choice)
            assert result(client, run)['events'][-1]['type'] == 'done'
            assert calls[-1]['model'] == model and calls[-1]['reasoning'] == effort
        rejected = client.post('/api/temporary-chat', json=dict(model=FAST, masked=True,
                               messages=['Hi'], routing={}, reasoning='max'))
        assert rejected.status_code == 400 and len(calls) == 3
