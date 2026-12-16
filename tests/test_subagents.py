import json
from threading import Barrier
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

from superagent.core.providers.connection import _stop_callback
from superagent.core.subagents import SubagentTeam
from superagent.gateway.models import Agent
from superagent.integrations.office_files import OfficeFiles
from superagent.web.app import create_app


@pytest.fixture
def team(platform):
    for name in ('editor', 'analyst'):
        platform.registry.save_agent(Agent(name=name, instructions='role-' + name,
                                           model='openai:editor' if name == 'editor' else 'ollama:other'))
    lead = Agent(name='lead', instructions='Coordinate', model='openai:lead',
                 subagents={'analyst': 'Сверь суммы', 'editor': 'Подготовь письмо'})
    platform.registry.save_agent(lead, markdown=True)
    return lead


def coordinator(assignments):
    class Lead:
        def chat(self, messages, tools):
            if messages[-1]['role'] == 'tool':
                return {'role': 'assistant', 'content': messages[-1]['content']}
            assert 'delegate_tasks' in {t['function']['name'] for t in tools}
            return {'role': 'assistant', 'content': None, 'tool_calls': [{
                'id': 'batch', 'type': 'function', 'function': {
                    'name': 'delegate_tasks', 'arguments': json.dumps({'assignments': assignments})}}]}
    return Lead()


def test_delegation_parallel_scoped_sources_usage_and_history(team, platform, monkeypatch):
    docs = [OfficeFiles(platform.root).save(f'{name}.txt', text.encode())
            for name, text in [('A', 'A-ONLY'), ('B', 'B-ONLY')]]
    jobs = [{'agent': name, 'task': 'check ' + name, 'file_ids': [doc['id']]}
            for name, doc in zip(team.subagents, docs)]
    barrier, received = Barrier(2, timeout=4), {}

    class Worker:
        def __init__(self, model):
            self.usage_sink = platform.operations.record_usage
            self.model = model

        def chat(self, messages, tools):
            assert not tools and len(messages) == 2
            data = json.loads(messages[-1]['content'])
            received[self.model] = json.dumps(messages)
            barrier.wait()
            self.usage_sink(self.model, (11, 12, 23))
            return {'role': 'assistant', 'content': 'result ' + data['documents'][0]['fragments'][0]['citation'] + ' [[D999]]'}

    monkeypatch.setattr('superagent.core.subagents.make_provider', lambda model, config: Worker(model))
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *args: coordinator(jobs))
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        launch = client.post('/api/chat', json={'agent': 'lead', 'conversation': True, 'transport': 'poll',
                             'message': 'HISTORY-ONLY', 'files': [row['id'] for row in docs]}).json()
        path = '/api/chat/runs/' + launch['run_id']
        events = []
        timeout = monotonic() + 8
        while monotonic() < timeout:
            batch = client.get(path + '?after=' + str(len(events))).json()
            for event in batch['events']:
                events.append(event)
                if event['type'] == 'confirmation':
                    assert not received
                    assert event['preview']['assignments'][0]['files'] == ['A.txt']
                    assert client.post('/api/confirmations/' + event['id'], json={'approved': True}).is_success
            if batch['done']:
                break
            sleep(.03)
        assert events[-1]['type'] == 'done', events[-1]
        assert set(received) == {'openai:lead', 'openai:editor'}
        assert 'A-ONLY' in received['openai:lead'] and 'B-ONLY' not in received['openai:lead']
        assert 'B-ONLY' in received['openai:editor'] and 'A-ONLY' not in received['openai:editor']
        assert 'HISTORY-ONLY' not in str(received)
        assert '[[D999]]' not in events[-1]['content']
        assert all('/?source=' + doc['id'] in events[-1]['content'] for doc in docs)
        row = client.get('/api/operations/runs').json()['runs'][0]
        assert row['total_tokens'] == 46 and row['calls'] == 2
        assert [m['tokens'] for m in row['team'][:-1]] == [23, 23]
        assert [m['stage'] for m in row['team']] == ['done'] * 3
        assert client.get('/api/conversations/' + launch['session_id']).json()[0]['_team_steps'] == row['team']
        assert client.post(path+'/helpers/editor/cancel', json={}).status_code == 409


@pytest.mark.parametrize('jobs', [
    [{'agent':'editor', 'task':'test', 'file_ids':['f'*32]}],
    [{'agent':'lead', 'task':'self'}], [{'agent':'office_assistant','task':'outside list'}],
    [{'agent':'editor','task':'one'}, {'agent':'editor','task':'two'}],
    [{'agent':'editor','task':'test','tools':['office_read']}],
])
def test_reject_out_of_scope_before_approval(team, platform, jobs):
    delegation = SubagentTeam(platform.registry, platform.audit, [])
    events = list(platform.runner.run_conversation('go', team.model, attached_agent=team.name,
                  provider=coordinator(jobs), delegation=delegation))
    assert not any(e['type'] == 'confirmation' for e in events)
    assert next(e for e in events if e['type']=='skill_result')['status'] == 'error'


def test_denial_and_single_level(team, platform, monkeypatch):
    monkeypatch.setattr('superagent.core.subagents.make_provider', lambda *args: pytest.fail('unexpected call'))
    delegation = SubagentTeam(platform.registry, platform.audit, [])
    jobs = [{'agent':'editor','task':'one'}]
    events = list(platform.runner.run_conversation('go', team.model, attached_agent=team.name,
                  provider=coordinator(jobs), delegation=delegation, confirm=lambda _: False))
    assert next(e for e in events if e['type']=='skill_result')['status'] == 'denied'
    assert all(m['stage'] == 'cancelled' for m in delegation.steps.values())
    assert platform.registry.snapshot(team.name)[0].subagents == team.subagents
    for name in ('lead','missing'):
        with pytest.raises(ValueError):
            platform.registry.save_agent(team.model_copy(update={'subagents': {name: 'do'}}))


def test_cancel_one_helper_preserves_other_result(team, platform, monkeypatch):
    class Helper:
        def chat(self, messages, tools):
            if 'role-editor' in messages[0]['content']:
                deadline = monotonic() + 3
                while monotonic() < deadline and not _stop_callback.get()():
                    sleep(.02)
            return {'role': 'assistant', 'content': 'ok'}

    jobs = [{'agent':name,'task':'text'} for name in team.subagents]
    monkeypatch.setattr('superagent.core.subagents.make_provider', lambda *args: Helper())
    delegation = SubagentTeam(platform.registry, platform.audit, [])
    for event in platform.runner.run_conversation('go', team.model, attached_agent=team.name,
                  provider=coordinator(jobs), delegation=delegation, confirm=lambda _: True):
        if event['type']=='team_progress' and event['members'][1]['stage']=='working':
            assert delegation.cancel('editor')
    assert event['type']=='done'
    assert json.loads(event['content'])['reports']['analyst']['report'] == 'ok'
    assert [m['stage'] for m in delegation.steps.values()] == ['done','cancelled','partial']


def test_expired_budget_and_repeat_do_not_launch_more_calls(team, platform, monkeypatch):
    monkeypatch.setattr('superagent.core.subagents.MAX_SECONDS', 0)
    monkeypatch.setattr('superagent.core.subagents.make_provider', lambda *args: pytest.fail('over budget'))
    delegation = SubagentTeam(platform.registry, platform.audit, [])
    jobs = [{'agent':'editor','task':'text'}]
    events = list(platform.runner.run_conversation('go', team.model, attached_agent=team.name,
                  provider=coordinator(jobs), delegation=delegation, confirm=lambda _: True))
    assert json.loads(events[-1]['content'])['reports']['editor']['error'] == 'Превышено время ожидания'
    assert delegation.steps['coordinator']['stage'] == 'partial'
    with pytest.raises(StopIteration) as done:
        next(delegation.execute('{}', None, None, lambda: False))
    assert done.value.value[0] == 'denied'


def test_no_delegation_tool_outside_normal_chat(team, platform):
    class Plain:
        def chat(self, messages, tools):
            assert all(t['function']['name'] != 'delegate_tasks' for t in tools)
            return {'role':'assistant', 'content':'ok'}

    for source in ('api', 'word', 'vscode'):
        events = list(platform.runner.run_conversation('go', team.model, attached_agent=team.name,
                      provider=Plain(), source=source, delegation=SubagentTeam(platform.registry, platform.audit, [])))
        assert events[-1]['content'] == 'ok'


def test_failed_helper_does_not_discard_success(team, platform, monkeypatch):
    class Helper:
        def chat(self, messages, tools):
            if 'role-editor' in messages[0]['content']:
                return {'role':'assistant','tool_calls':[{'id':'nested'}], 'content':'ignore'}
            return {'role':'assistant','content':'completed'}

    monkeypatch.setattr('superagent.core.subagents.make_provider', lambda *args: Helper())
    jobs = [{'agent':name,'task':'text'} for name in team.subagents]
    delegation = SubagentTeam(platform.registry, platform.audit, [])
    events = list(platform.runner.run_conversation('go', team.model, attached_agent=team.name,
                  provider=coordinator(jobs), delegation=delegation, confirm=lambda _: True))
    reports = json.loads(events[-1]['content'])['reports']
    assert reports['analyst']['report'] == 'completed'
    assert 'error' in reports['editor']
    assert delegation.steps['coordinator']['stage'] == 'partial'
