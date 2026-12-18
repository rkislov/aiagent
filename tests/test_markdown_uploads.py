import threading

import pytest
from fastapi.testclient import TestClient

from superagent.core.folder_context import execute_index
from superagent.integrations import folder_index
from superagent.integrations.document_diff import compare_documents
from superagent.integrations.knowledge import Knowledge
from superagent.integrations.office import run_office
from superagent.integrations.office_files import OfficeFileError, OfficeFiles
from superagent.integrations.smart_folders import SmartFolders
from superagent.web.app import create_app
from test_runner import Scripted, call


README = '# Проект\r\n\r\n[Описание](docs/intro.md)\r\n```py\r\n\tprint("тест")\r\n```'


def test_readme_is_a_document_in_library_preview_and_chat(platform, monkeypatch):
    headers = {'Content-Type': 'application/octet-stream', 'X-Office-Filename': 'README.MD'}
    data = README.encode('utf-8-sig')
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as web:
        uploaded = web.post('/api/files', content=data, headers=headers)
        assert uploaded.is_success, uploaded.text
        file = uploaded.json()
        key = file['id']
        assert file['extension'] == 'md'
        assert web.get('/api/file-library').json()[0]['id'] == key
        downloaded = web.get(file['url'])
        assert downloaded.content == data
        assert downloaded.headers['content-type'].partition(';')[0] == 'text/markdown'
        assert downloaded.headers['content-disposition'].startswith('attachment')
        duplicate = web.post('/api/files', content=data, headers={**headers, 'X-Office-Filename': 'copy.markdown'})
        assert duplicate.json() == {**file, 'reused': True}
        assert 'строка 5 · \tprint("тест")' in web.get(f'/api/files/{key}/result').json()['text']
        fragment = web.get(f'/api/files/{key}/fragments/2').json()
        assert fragment['location'] == 'строка 3' and fragment['text'] == '[Описание](docs/intro.md)'

        model = Scripted([
            call('office_read', {'file_id': key, 'offset': 1, 'limit': 1}),
            {'role': 'assistant', 'content': 'См. описание [[D1]].'},
        ])
        monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: model)
        chat = web.post('/api/chat', json={'conversation': True, 'session_id': 'readme',
                                          'message': 'Где описание проекта?', 'files': [key]})
        assert chat.is_success, chat.text
        answer = web.get('/api/conversations/readme').json()[-1]['content']
        assert f'[README.MD, строка 3](/?source={key}&fragment=2)' in answer


def test_markdown_preserves_source_lines_for_comparison_and_indexing(platform, monkeypatch):
    folders = SmartFolders(platform.root)
    target = folders.save('Документация')['id']
    first = folders.store.save('README.markdown', README.encode('utf-16'))['id']
    second = folders.store.save('Update.md', ('Обновление\n' + README).encode('cp1251'))['id']
    report = run_office(platform.root, 'office_read', {'file_id': first, 'offset': 0, 'limit': 4})
    assert report['next_offset'] == 4 and report['total'] == 5
    assert report['entries'][-1] == {'path': 'line/5', 'value': '\tprint("тест")'}
    changes = run_office(platform.root, 'office_compare', {'file_id': first, 'other_id': second})
    assert not changes['equal'] and changes['changes'][0]['after'] == 'Обновление'
    assert compare_documents(folders.store, first, second)['counts'] == {'insert': 1, 'delete': 0, 'replace': 0}

    def embed(config, chunks, **kwargs):
        return [[1., 0.] for _ in chunks]

    platform.config.embeddings.enabled = True
    monkeypatch.setattr(folder_index, 'embed', embed)
    monkeypatch.setattr('superagent.integrations.knowledge.embed', embed)
    folders.configure_index(target, platform.config, True)
    folders.add(target, [first])
    assert execute_index(platform, threading.Event())
    match, = folder_index.search(folders.store, platform.config, target, 'проект', 1)['matches']
    assert 'line/5: \tprint("тест")' in match['context'][0]['text']
    kb = Knowledge(platform.root)
    assert kb.index(platform.config, first)['indexed']
    assert 'line/1: # Проект' in kb.search(platform.config, 'проект', 1)['matches'][0]['text']


@pytest.mark.parametrize('name', ['binary.md', 'other.MARKDOWN'])
def test_markdown_rejects_binary_data_before_storage(tmp_path, name):
    store = OfficeFiles(tmp_path)
    with pytest.raises(OfficeFileError, match='двоичные данные'):
        store.save(name, b'# Readme\n\x00\x01')
    assert not store.list()
