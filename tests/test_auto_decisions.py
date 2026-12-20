"""Model and reasoning decisions in a chat turn, using local fake providers."""
import time

import pytest

from superagent.gateway.config import ProviderConfig
from superagent.web import background
from test_auto_routing import CHEAP, STRONG, calls
from test_background_jobs import launch, result, web
from test_media_web_schedules import picture
from test_model_failover import script


MARKER = 'SYNTHETIC_5812'


def check_decision(receipt, model, priority, complexity, mode, effort):
    assert (receipt['model'], receipt['priority'], receipt['complexity']) == (model, priority, complexity)
    assert (receipt['effort_mode'], receipt['effort']) == (mode, effort)
    for field in ('reason', 'task_reason', 'effort_reason'):
        assert isinstance(receipt[field], str) and receipt[field].strip()
    assert MARKER not in str(receipt) and 'secret-key' not in str(receipt)


@pytest.mark.parametrize('routing,choice,priority,mode,effort', [
    ({'priority': 'quality'}, 'auto', 'quality', 'auto', 'high'),
    ({'priority': 'cost'}, 'none', 'cost', 'manual', 'none'),
    (None, 'auto', 'manual', 'auto', 'high'),
])
def test_decision_is_available_at_admission_during_run_and_in_history(
        platform, calls, routing, choice, priority, mode, effort):
    with web(platform) as client:
        run = launch(client, model=STRONG, routing=routing, reasoning=choice,
                     message=f'Сверь договор и приложения {MARKER}')
        receipt = run['routing']
        check_decision(receipt, STRONG, priority, 'complex', mode, effort)
        events = result(client, run)['events']
        session, = [e for e in events if e['type'] == 'session']
        assert events[-1]['type'] == 'done' and session['routing'] == events[-1]['routing'] == receipt
        history = client.get('/api/conversations/' + run['session_id']).json()
        assert history[-1]['_routing'] == receipt
        assert background.terminal(platform, run['run_id'])['routing'] == receipt
        assert calls[-1]['reasoning'] == effort and calls[-1]['model'] == STRONG

        # A manual follow-up must neither inherit nor forward the previous decision.
        follow = launch(client, model=STRONG, session_id=run['session_id'], reasoning='low')
        done = result(client, follow)['events'][-1]
        assert done['type'] == 'done' and not follow.get('routing') and not done.get('routing')
        assert calls[-1]['reasoning'] == 'low'
        for field in ('_routing', 'task_reason', 'effort_reason', receipt['task_reason'], receipt['effort_reason']):
            assert field not in str(calls[-1]['messages'])


def test_pinned_agent_remains_the_model_source_with_automatic_effort(platform, calls):
    agent = platform.registry.agents['office_assistant']
    agent.model = STRONG
    with web(platform) as client:
        run = launch(client, agent=agent.name, model=CHEAP, message='Напиши письмо', reasoning='auto')
        done = result(client, run)['events'][-1]
        assert done['type'] == 'done'
        check_decision(done['routing'], STRONG, 'manual', 'standard', 'auto', 'medium')
        assert calls[-1]['model'] == STRONG and calls[-1]['reasoning'] == 'medium'
        history = client.get('/api/conversations/' + run['session_id']).json()
        assert history[-1]['_model'] == STRONG and history[-1]['_routing'] == done['routing']


@pytest.mark.parametrize('name,choice,mode,effort', [
    ('chat-latest', 'auto', 'fixed', 'medium'),
    ('gpt-4o-mini', 'auto', 'unsupported', None),
    ('gpt-5.4', None, 'default', None),
])
def test_auto_distinguishes_fixed_unsupported_and_unknown_effort(platform, calls, name, choice, mode, effort):
    platform.config.providers['openai'].models = [name]
    with web(platform) as client:
        run = launch(client, message='Привет', routing={}, reasoning=choice)
        done = result(client, run)['events'][-1]
        assert done['type'] == 'done'
        check_decision(done['routing'], 'openai:' + name, 'balanced', 'simple', mode, effort)
        assert calls[-1]['reasoning'] is None


def test_task_reason_changes_when_attachments_change_the_decision(platform, calls):
    platform.config.providers['openai'].routing['gpt-5.4'].vision = True
    with web(platform) as client:
        reasons = []
        for count, complexity, level in [(0, 'simple', 'none'), (1, 'standard', 'medium'), (2, 'complex', 'high')]:
            run = launch(client, message=MARKER, images=[picture()] * count,
                         routing={'priority': 'quality'}, reasoning='auto')
            receipt = result(client, run)['events'][-1]['routing']
            check_decision(receipt, STRONG, 'quality', complexity, 'auto', level)
            assert calls[-1]['reasoning'] == level and 'base64' not in str(receipt)
            reasons.append(receipt['task_reason'])
        assert len(set(reasons)) == 3


@pytest.mark.parametrize('routing', [None, {'priority': 'balanced'}])
def test_temporary_chat_explains_deepseek_level_for_latest_task(platform, calls, routing):
    model = 'ds:deepseek-flash'
    platform.config.providers = {'ds': ProviderConfig(
        base_url='https://api.deepseek.com', models=['deepseek-flash'], api_key_env=None, api_key='secret-key')}
    with web(platform) as client:
        response = client.post('/api/temporary-chat', json=dict(
            model=model, messages=['Проверь договор', 'ОК', f'Напиши письмо {MARKER}'],
            reasoning='auto', routing=routing))
        assert response.is_success and response.headers['cache-control'] == 'no-store'
        check_decision(response.json()['routing'], model, 'balanced' if routing else 'manual',
                       'standard', 'auto', 'low')
        assert calls[-1]['reasoning'] == 'low' and client.get('/api/conversations').json() == []


def test_private_decision_contains_no_masked_content_or_saved_chat(platform, calls):
    with web(platform) as client:
        response = client.post('/api/privacy/runs', json=dict(
            model=STRONG, message=f'Проверь договор {MARKER} [[AIA-1]]', reasoning='auto'))
        assert response.status_code == 202
        run = response.json()
        check_decision(run['routing'], STRONG, 'manual', 'complex', 'auto', 'high')
        assert '[[AIA-1]]' not in str(run['routing'])
        events = []
        for _ in range(80):
            batch = client.get('/api/chat/runs/' + run['run_id']).json()
            events.extend(batch['events'])
            if batch['done']:
                break
            time.sleep(.02)
        assert batch['done'] and events[-1]['type'] == 'done' and events[-1]['routing'] == run['routing']
        assert calls[-1]['reasoning'] == 'high' and client.get('/api/conversations').json() == []


def test_failover_replaces_the_level_along_with_the_model(platform, script):
    platform.config.providers['openai'].models = ['gpt-5.4', 'gpt-6.3-astra']
    attempts = script(TimeoutError(MARKER))
    with web(platform) as client:
        run = launch(client, message='Привет', routing={'priority': 'cost'}, reasoning='auto')
        check_decision(run['routing'], STRONG, 'cost', 'simple', 'auto', 'none')
        events = result(client, run)['events']
        switched, = [e['routing'] for e in events if e['type'] == 'model_switch']
        check_decision(switched, 'openai:gpt-6.3-astra', 'cost', 'simple', 'auto', 'low')
        assert events[-1]['type'] == 'done' and events[-1]['routing'] == switched
        assert [a['reasoning'] for a in attempts] == ['none', 'low']
        history = client.get('/api/conversations/' + run['session_id']).json()
        assert history[-1]['_routing'] == switched
