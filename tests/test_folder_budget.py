import io
import json
import threading

import httpx
import pytest
from docx import Document
from pydantic import SecretStr

from superagent.core import folder_reviews
from superagent.core.budgets import BudgetExceeded, snapshot
from superagent.core.operations import run_history
from superagent.integrations.smart_folders import SmartFolders
from test_providers import sse, transport


class LimitedModel:
    def __init__(self, allowed, folder, file_id):
        self.allowed = allowed
        self.calls = 0
        self.payload = {'folder_id': folder, 'file_id': file_id, 'task': 'Проверь сроки'}

    def chat(self, messages, tools):
        if tools:
            assert not any(item['role'] == 'tool' for item in messages)
            return {'role': 'assistant', 'tool_calls': [{
                'id': 'read', 'type': 'function',
                'function': {'name': 'folder_analyze', 'arguments': json.dumps(self.payload)},
            }]}
        self.calls += 1
        if self.calls > self.allowed:
            raise BudgetExceeded('Достигнут лимит токенов.')
        data = json.loads(messages[-1]['content'])
        if 'fragments' in data:
            citation = data['fragments'][0]['citation']
            return {'content': f'Вывод {data["part"]} {citation}'}
        return {'content': 'Сводка первой группы'}


def test_long_partial_report_keeps_material_from_each_completed_section():
    reports = [f'Часть {index}. ' + 'x' * 3900 for index in range(1, 16)]
    notice, text = folder_reviews.partial_findings(reports, 15, 16, 'Достигнут лимит токенов.')
    assert 'сокращён' in notice and len(text) <= folder_reviews.MODEL_REPORT_LIMIT
    assert all(f'Часть {index}.' in text for index in range(1, 16))


@pytest.mark.parametrize('allowed, reviewed', [(2, 2), (6, 5)])
def test_folder_analysis_retains_completed_parts_when_budget_stops_work(platform, monkeypatch, allowed, reviewed):
    monkeypatch.setattr(folder_reviews, 'CHUNK_BUDGET', 1)
    folders = SmartFolders(platform.root)
    folder = folders.save('Проверка')['id']
    file_id = folders.store.save('Поставка.txt', b'One\nTwo\nThree\nFour\nFive')['id']
    folders.add(folder, [file_id])
    model = LimitedModel(allowed, folder, file_id)
    events = list(platform.runner.run_conversation('Проверь сроки', 'demo:office', provider=model,
                                                   folders=[folder], confirm=lambda _: True))
    output, = [event['output'] for event in events if event['type'] == 'skill_result']
    done = events[-1]
    assert done['type'] == 'done' and done['partial_detail'] == output['budget_stop']
    assert done['content'].count('лимит токенов') == 1 and 'не завершён' in done['content']
    assert output['report'] in done['content']
    assert platform.runner.conversation_memory().load(done['session_id'])[-1]['content'] == done['content']
    assert model.calls == allowed + 1
    assert (output['parts_reviewed'], output['parts_total']) == (reviewed, 5)
    assert 'Сводка первой группы' not in output['report']
    for part in range(1, reviewed + 1):
        assert f'Вывод {part}' in output['report']
        assert f'/?source={file_id}&fragment={part}' in output['report']


@pytest.mark.parametrize('allowed', [0, 1, 3])
def test_auto_review_saves_partial_word_and_chat_only_if_findings_exist(platform, monkeypatch, allowed):
    monkeypatch.setattr(folder_reviews, 'CHUNK_BUDGET', 1)
    calls = []

    def handle(request):
        data = json.loads(json.loads(request.content)['messages'][-1]['content'])
        calls.append(data['part'])
        answer = f'Вывод {data["part"]} {data["fragments"][0]["citation"]}'
        return httpx.Response(200, text=sse([
            {'choices': [{'delta': {'content': answer}}]},
            {'choices': [], 'usage': {'total_tokens': 10_000}},
        ]))

    transport(monkeypatch, handle)
    snapshot(platform.operations, changes={'user': max(1, allowed * 10_000)})
    platform.config.providers['openai'].api_key = SecretStr('test-api-key')
    folders = SmartFolders(platform.root)
    folder = folders.save('Договоры')['id']
    ref = 'openai:gpt-4o-mini'
    folders.set_review_rule(folder, 'office_assistant', ref, folder_reviews.review_model(platform.config, ref), True)
    file_id = folders.store.save('Поставка.txt', b'One\nTwo\nThree')['id']
    folders.add(folder, [file_id])
    folder_reviews.execute_review(platform, threading.Event())
    run, = run_history([('owner', 'owner', platform.operations.path, True)])['runs']
    assert calls == list(range(1, allowed + 1))
    assert (run['calls'], run['total_tokens']) == (allowed, allowed * 10_000)
    assert 'бюджет' in run['detail']
    history = platform.runner.conversation_memory().load(run['session_id'])
    if not allowed:
        assert run['status'] == 'error' and not run['files']
        assert [row['role'] for row in history] == ['user']
        return
    assert run['status'] == 'partial'
    report, = run['files']
    _, raw = folders.store.read(report['id'])
    word = '\n'.join(p.text for p in Document(io.BytesIO(raw)).paragraphs)
    chat = history[-1]['content']
    assert f'/api/files/{report["id"]}/download' in chat
    assert f'/?source={file_id}&fragment={allowed}' in chat
    for text in (word, chat):
        assert 'бюджет' in text and 'не завершён' in text
        assert f'{allowed} из 3' in text
        assert f'Вывод {allowed}' in text
