import json
from threading import Barrier, Event
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

from superagent.core.contract_team import ContractTeam, ContractTeamSelection
from superagent.core.providers.base import ProviderError
from superagent.integrations.office_files import OfficeFiles
from superagent.web.app import create_app


MODEL = 'openai:gpt-4o-mini'


@pytest.fixture
def documents(platform):
    store = OfficeFiles(platform.root)
    return [
        store.save('Договор.txt', 'Поставка в течение 10 дней. Приложение 1 определяет количество.'.encode()),
        store.save('Приложение 1.txt', 'Спецификация: 30 единиц. Поставка в течение 20 дней.'.encode()),
    ]


def _selection(documents, **roles):
    return ContractTeamSelection(contract_file_id=documents[0]['id'], **roles)


def test_team_runs_two_roles_in_parallel_and_saves_progress(platform, documents, monkeypatch):
    reviewer = platform.registry.build('office_assistant').model_copy(update={'model': MODEL})
    platform.registry.save_agent(reviewer)
    barrier = Barrier(2, timeout=3)
    consulted = {}

    class Specialist:
        def chat(self, messages, tools):
            assert tools == []
            material = json.loads(messages[-1]['content'])
            names = [doc['name'] for doc in material['documents']]
            if messages[0]['content'].startswith('Проверь основной договор'):
                consulted['contract'] = names
                assert len(names) == 1
                reference = material['documents'][0]['fragments'][0]['citation']
                answer = f'Договор устанавливает срок в 10 дней. {reference}'
            else:
                consulted['annexes'] = names
                assert len(names) == 2
                reference = material['documents'][1]['fragments'][0]['citation']
                answer = f'В приложении указан другой срок. {reference}'
            barrier.wait()
            return {'role': 'assistant', 'content': answer}

    class Coordinator:
        def chat(self, messages, tools):
            assert any('срок в 10 дней' in item['content'] and 'другой срок' in item['content'] for item in messages)
            return {'role': 'assistant', 'content': 'Сроки расходятся. [[D1]] [[D2]]'}

    monkeypatch.setattr('superagent.core.contract_team.make_provider', lambda model, config: Specialist())
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda model, config: Coordinator())
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        draft = {'conversation': True, 'model': MODEL, 'message': 'Проверь договор и приложение',
                 'files': [row['id'] for row in documents], 'transport': 'poll',
                 'contract_team': _selection(documents, contract_agent=reviewer.name).model_dump()}
        started = client.post('/api/chat', json=draft)
        assert started.is_success
        path = '/api/chat/runs/' + started.json()['run_id']
        events = []
        deadline = monotonic() + 8
        while monotonic() < deadline:
            response = client.get(path).json()
            for event in response['events']:
                events.append(event)
                if event['type'] == 'confirmation':
                    assert event['skill'] == 'contract_team'
                    assert not consulted
                    assert client.post('/api/confirmations/' + event['id'], json={'approved': True}).is_success
            if response['done']:
                break
            sleep(.025)
        assert consulted == {'contract': ['Договор.txt'], 'annexes': ['Договор.txt', 'Приложение 1.txt']}
        updates = [event['members'] for event in events if event['type'] == 'team_progress']
        assert any([member['stage'] for member in row] == ['reviewing', 'reviewing', 'collecting'] for row in updates)
        assert [member['stage'] for member in updates[-1]] == ['done', 'done', 'done']
        done = next(event for event in events if event['type'] == 'done')
        assert all(f'/?source={row["id"]}&fragment=1' in done['content'] for row in documents)
        history = client.get('/api/conversations/' + done['session_id']).json()
        assert history[0]['_team_steps'] == updates[-1]
        assert [message['role'] for message in history] == ['user', 'assistant']


def test_contract_team_keeps_successful_review_when_a_specialist_fails(platform, documents, monkeypatch):
    class Specialist:
        def chat(self, messages, tools):
            if messages[0]['content'].startswith('Сверь'):
                raise ProviderError('Модель временно недоступна', status=500, request_id='req_test')
            return {'role': 'assistant', 'content': 'Проверен срок поставки'}

    class Coordinator:
        def chat(self, messages, tools):
            assert any('Модель временно недоступна' in item['content'] and 'Проверен срок поставки' in item['content']
                       for item in messages)
            return {'role': 'assistant', 'content': 'Проверен договор. Сверка приложений оказалась недоступна.'}

    monkeypatch.setattr('superagent.core.contract_team.make_provider', lambda model, config: Specialist())
    team = ContractTeam(_selection(documents), documents, platform.registry, platform.audit, 'plain_chat', MODEL, MODEL)
    events = list(platform.runner.run_conversation('Проверь договор', MODEL, contract_team=team,
                                                  confirm=lambda _: True, provider=Coordinator()))
    assert events[-1]['type'] == 'done'
    assert [member['stage'] for member in events[-2]['members']] == ['done', 'error', 'partial']
    failed = platform.audit.query(status='error')[0]
    assert failed['agent'] == 'appendix_reviewer' and failed['output']['request_id'] == 'req_test'


def test_team_denial_and_cancellation_stop_before_document_reads(platform, documents, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail('A document was read before consent')

    monkeypatch.setattr(OfficeFiles, 'open', unexpected)
    selection = _selection(documents)
    team = ContractTeam(selection, documents, platform.registry, platform.audit, 'plain_chat', MODEL, MODEL)
    events = list(platform.runner.run_conversation('Проверь договор', MODEL, contract_team=team, confirm=lambda _: False))
    assert [member['stage'] for member in events[-2]['members']] == ['cancelled'] * 3

    stop = Event()
    team = ContractTeam(selection, documents, platform.registry, platform.audit, 'plain_chat', MODEL, MODEL)
    runner = platform.runner.run_conversation('Проверь договор', MODEL, contract_team=team, cancelled=stop)
    session = next(runner)['session_id']
    assert next(runner)['type'] == 'team_progress'
    assert next(runner)['type'] == 'confirmation'
    stop.set()
    runner.close()
    history = platform.runner.conversation_memory().load(session)
    assert [member['stage'] for member in history[0]['_team_steps']] == ['cancelled'] * 3
