import json
import threading

from fastapi.testclient import TestClient

from superagent.core.folder_context import execute_index
from superagent.integrations import folder_index
from superagent.integrations.smart_folders import SmartFolders
from superagent.web.app import create_app


def test_folder_index_backfills_updates_and_exposes_a_scoped_graph(platform, monkeypatch):
    folders = SmartFolders(platform.root)
    target = folders.save('Материалы дела')['id']
    other = folders.save('Другая папка')['id']
    first = folders.store.save('договор.txt', ('Дело А45-18405/2025\n' + 'Условия договора\n' * 250 + 'Последнее условие').encode())
    second = folders.store.save('накладная.txt', 'Дело A45-18405/2025\nСведения о доставке'.encode())
    private = folders.store.save('другой.txt', 'Сведения в другой папке'.encode())
    folders.add(target, [first['id']])
    folders.add(other, [private['id']])
    platform.config.embeddings.enabled = True
    inputs = []

    def embed(config, chunks, **kwargs):
        inputs.extend(chunks)
        return [[1., 0.] for _ in chunks]

    monkeypatch.setattr(folder_index, 'embed', embed)
    client = TestClient(create_app(platform, authentication=False), base_url='http://localhost')
    index = f'/api/smart-folders/{target}/index'
    assert client.get(index).json()['files'] == {}
    assert client.put(index, json={'enabled': True}).status_code == 400
    scope = client.get(index).json()['scope_id']
    draft = {'enabled': True, 'scope_id': scope}
    assert client.put(index, json=draft).json()['files'][first['id']]['status'] == 'queued'
    folders.add(target, [second['id']])
    for _ in range(2):
        assert execute_index(platform, threading.Event())
    status = client.get(index).json()
    assert set(status['files']) == {first['id'], second['id']}
    assert all(row['status'] == 'ready' and row['processed'] == row['parts'] for row in status['files'].values())
    assert any('Последнее условие' in chunk for chunk in inputs)
    assert all('другой папке' not in chunk for chunk in inputs)

    graph_url = f'/api/smart-folders/{target}/graph'
    graph = client.get(graph_url).json()
    assert {node.get('file_id') for node in graph['nodes']} == {None, first['id'], second['id']}
    assert [edge['labels'] for edge in graph['edges'] if edge['type'] == 'reference'] == [['А45-18405/2025']]
    found = folder_index.search(folders.store, platform.config, target, 'правила доставки', 2)
    assert {row['file_id'] for row in found['matches']} == {first['id'], second['id']}
    assert any(len(row['context']) > 1 for row in found['matches'])
    folders.remove(target, second['id'])
    assert client.get(graph_url).json()['total_documents'] == 1
    platform.config.embeddings.model = 'different-model'
    assert client.get(index).json()['stale']
    assert not folder_index.search(folders.store, platform.config, target, 'сроки', 1)['matches']
    assert client.put(index, json=draft).status_code == 400


def test_folder_analysis_reads_sequential_batches_with_one_grant(platform):
    folders = SmartFolders(platform.root)
    folder = folders.save('Проверка')['id']
    content = 'Начало договора\n' + 'Обязательства по договору и порядок передачи.\n' * 500 + 'Исключение в последнем абзаце'
    files = [folders.store.save(f'документ-{index}.txt', content.encode())['id'] for index in range(2)]
    folders.add(folder, files)
    seen = []

    class Model:
        def chat(self, messages, tools):
            if not tools:
                data = json.loads(messages[-1]['content'])
                seen.extend(fragment['text'] for fragment in data.get('fragments', []))
                return {'role': 'assistant', 'content': 'Сведения подтверждены [[D1]].'}
            if any(row['role'] == 'tool' for row in messages):
                return {'role': 'assistant', 'content': 'Готово'}
            return {'role': 'assistant', 'tool_calls': [
                {'id': f'file-{index}', 'type': 'function', 'function': {
                    'name': 'folder_analyze', 'arguments': json.dumps({'folder_id': folder, 'file_id': file, 'task': 'Сверь обязательства'})}}
                for index, file in enumerate(files)]}

    events = list(platform.runner.run_conversation('Подготовь возражения', 'demo:office', provider=Model(),
                                                   folders=[folder], confirm=lambda _: True))
    assert len([event for event in events if event['type'] == 'confirmation']) == 1
    results = [event for event in events if event['type'] == 'skill_result']
    assert [event['status'] for event in results] == ['ok', 'ok']
    assert all(event['output']['parts_reviewed'] > 1 and '/?source=' in event['output']['report'] for event in results)
    assert seen.count('Начало договора') == seen.count('Исключение в последнем абзаце') == 2
