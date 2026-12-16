import json

from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.integrations.office_files import OfficeFiles
from superagent.integrations.smart_folders import SmartFolders
from superagent.web.app import create_app
from test_auth import login


def test_smart_folders_scope_and_refresh_membership(platform):
    files = OfficeFiles(platform.root)
    first = files.save('first.txt', b'first document')
    added = files.save('new.txt', b'additional document')
    store = SmartFolders(platform.root)
    folder = store.save('Проект')
    other = store.save('Другой проект')
    store.add(folder['id'], [first['id'], first['id']])
    store.add(other['id'], [added['id']])

    class Model:
        seen = []
        target = folder['id']

        def chat(self, messages, tools):
            if messages[-1]['role'] == 'tool':
                self.seen.append(json.loads(messages[-1]['content']))
                return {'role': 'assistant', 'content': 'Готово'}
            assert 'folder_documents' in {tool['function']['name'] for tool in tools}
            assert folder['id'] in messages[0]['content'] and other['id'] not in messages[0]['content']
            return {'role': 'assistant', 'tool_calls': [{'id': 'list-files', 'type': 'function', 'function': {
                'name': 'folder_documents', 'arguments': json.dumps({'folder_id': self.target, 'offset': 0})}}]}

    model = Model()
    start = list(platform.runner.run_conversation('Изучи папку', 'demo:office', provider=model, folders=[folder['id']]))
    assert [row['id'] for row in model.seen[-1]['files']] == [first['id']]
    session = start[0]['session_id']
    store.add(folder['id'], [added['id']])
    list(platform.runner.run_conversation('Посмотри новые файлы', 'demo:office', provider=model, session_id=session))
    assert [row['id'] for row in model.seen[-1]['files']] == [first['id'], added['id']]
    model.target = other['id']
    list(platform.runner.run_conversation('Посмотри документы', 'demo:office', provider=model, session_id=session))
    assert 'не подключена' in model.seen[-1]['error']
    store.delete(folder['id'])
    assert files.info(first['id'])['name'] == 'first.txt'


def test_quick_actions_and_document_folders_are_private(platform):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    app = create_app(platform)
    with TestClient(app, base_url='http://localhost') as owner, TestClient(app, base_url='http://localhost') as member:
        login(owner, 'owner', 'long-owner-password')
        login(member, 'member', 'long-member-password')
        rows = owner.get('/api/quick-actions').json()['actions']
        assert rows[0]['mode'] == 'inbox' and '"messages"' not in rows[0]['prompt']
        assert owner.put('/api/quick-actions', json={'actions': []}).is_success
        assert owner.get('/api/quick-actions').json()['actions'] == []
        assert member.get('/api/quick-actions').json()['actions'] == rows
        folder = owner.post('/api/smart-folders', json={'name': 'Закрытая папка'}).json()['id']
        assert member.get('/api/smart-folders').json() == []
        assert member.get(f'/api/smart-folders/{folder}/files').status_code == 400
        missing = member.post('/api/chat', json={'conversation': True, 'message': 'Анализ', 'smart_folders': [folder]})
        assert missing.status_code == 400


def test_document_action_added_to_existing_quick_actions_without_resetting_them(platform):
    original = {'title': 'Личный запрос', 'description': '', 'mode': 'prompt', 'prompt': 'Мой шаблон'}
    (platform.root / 'data/quick_actions.json').write_text(json.dumps({'actions': [original]}), encoding='utf-8')
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        path = '/api/quick-actions'
        saved, document = client.get(path).json()['actions']
        assert saved == {**original, 'pinned': True, 'category': '', 'agent': None}
        assert document['title'] == 'Проанализировать документ' and document['mode'] == 'draft'
        assert client.put(path, json={'actions': [saved]}).is_success
        assert client.get(path).json()['actions'] == [saved]


def test_quick_actions_catalog_keeps_100_actions_and_rejects_stale_saves(platform):
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        path = '/api/quick-actions'
        original = client.get(path).json()
        actions = [{'title': f'Запрос {i}', 'prompt': f'Шаблон {i}', 'pinned': i < 6} for i in range(100)]
        response = client.put(path, json={'actions': actions, 'revision': original['revision']})
        assert response.is_success and len(response.json()['actions']) == 100
        assert sum(action['pinned'] for action in response.json()['actions']) == 6
        assert client.put(path, json=original).status_code == 409
        assert client.get(path).json()['actions'][-1]['title'] == 'Запрос 99'


def test_quick_action_categories_can_be_shared_or_cleared(platform):
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        path = '/api/quick-actions'
        draft = client.get(path).json()
        draft['actions'][0]['category'] = '  Мои  отчёты '
        draft['actions'][1]['category'] = 'мои отчёты'
        draft['actions'][2]['category'] = ''
        saved = client.put(path, json=draft)
        assert saved.is_success
        assert [row['category'] for row in client.get(path).json()['actions']] == ['Мои отчёты', 'Мои отчёты', '']


def test_rename_and_delete_category_preserve_actions(platform):
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        path = '/api/quick-actions'
        original = client.get(path).json()
        edit = {'category': 'Документы', 'name': 'Почта', 'revision': original['revision']}
        assert client.put(path + '/category', json=edit).status_code == 400
        assert client.get(path).json() == original

        edit['name'] = ' Мои   документы '
        result = client.put(path + '/category', json=edit)
        assert result.is_success
        renamed = result.json()
        assert renamed['category'] == 'Мои документы'
        assert [row['category'] for row in renamed['actions']] == ['Почта', 'Мои документы', 'Мои документы']

        delete = {'category': renamed['category'], 'name': None, 'revision': original['revision']}
        assert client.put(path + '/category', json=delete).status_code == 409
        delete['revision'] = renamed['revision']
        result = client.put(path + '/category', json=delete)
        assert result.is_success
        assert client.get(path).json()['actions'] == [
            row if row['category'] != 'Документы' else {**row, 'category': ''} for row in original['actions']
        ]


def test_quick_inbox_access_comes_from_confirmed_imap(platform, monkeypatch):
    config = platform.config.connections.imap
    config.enabled, config.folders = True, ['Work']
    reads = []

    def imap_read(self, config, payload):
        reads.append(payload)
        return {'messages': [{'subject': 'Письмо из IMAP'}]}

    monkeypatch.setattr('superagent.integrations.hub.Hub.imap_read', imap_read)
    run = platform.runner.run_conversation('Разбор входящих', 'demo:office', quick_action='inbox', confirm=lambda _: False)
    denied = list(run)
    assert not reads and denied[-1]['content'] == 'Чтение почты не было подтверждено.'
    run = platform.runner.run_conversation('Разбор входящих', 'demo:office', quick_action='inbox', confirm=lambda _: True)
    events = list(run)
    assert reads == [{'folder': 'Work', 'query': 'ALL', 'limit': 10}]
    assert any(event.get('output') == {'messages': [{'subject': 'Письмо из IMAP'}]} for event in events)


def test_smart_folder_read_confirmation_is_scoped_to_the_current_request(platform):
    files = OfficeFiles(platform.root)
    first, second, unrelated = [files.save(name + '.txt', name.encode()) for name in ('first', 'second', 'unrelated')]
    store = SmartFolders(platform.root)
    folder = store.save('Проект')
    store.add(folder['id'], [first['id'], second['id']])

    class Reader:
        def chat(self, messages, tools):
            if messages[-1]['role'] == 'tool':
                return {'role': 'assistant', 'content': 'Готово'}
            return {'role': 'assistant', 'tool_calls': [
                {'id': f'read-{i}', 'type': 'function', 'function': {'name': 'office_read',
                   'arguments': json.dumps({'file_id': row['id'], 'limit': 1, 'offset': 0})}}
                for i, row in enumerate((first, second, first, unrelated))
            ]}

    def run(confirm, **options):
        events = list(platform.runner.run_conversation('Прочитай документы', 'demo:office', provider=Reader(),
                                                       folders=[folder['id']], confirm=confirm, **options))
        approvals = [event for event in events if event['type'] == 'confirmation']
        results = [event['status'] for event in events if event['type'] == 'skill_result']
        return events[0]['session_id'], approvals, results

    session, approvals, results = run(lambda event: True)
    assert [event['skill'] for event in approvals] == ['smart_folder_read', 'office_read']
    assert approvals[0]['preview']['folder'] == 'Проект'
    assert approvals[1]['input']['file_id'] == unrelated['id']
    assert results == ['ok', 'ok', 'ok', 'ok']

    _, approvals, results = run(lambda event: event['skill'] != 'smart_folder_read', session_id=session)
    assert [event['skill'] for event in approvals] == ['smart_folder_read', 'office_read']
    assert results == ['denied', 'denied', 'denied', 'ok']

    # Attaching the first file grants only that read. Declining the folder for
    # the sibling also blocks a subsequent read of the attachment in this run.
    _, approvals, results = run(lambda event: event['skill'] != 'smart_folder_read',
                                session_id=session, chat_attachments={first['id']: 'txt'})
    assert [event['skill'] for event in approvals] == ['smart_folder_read', 'office_read']
    assert approvals[0]['input']['folder_id'] == folder['id']
    assert approvals[1]['input']['file_id'] == unrelated['id']
    assert results == ['ok', 'denied', 'denied', 'ok']

    def remove_during_approval(event):
        if event['skill'] == 'smart_folder_read':
            store.remove(folder['id'], first['id'])
        return True

    _, approvals, results = run(remove_during_approval, session_id=session)
    assert [event['skill'] for event in approvals] == ['smart_folder_read', 'office_read', 'office_read']
    assert results == ['denied', 'ok', 'ok', 'ok']
    scopes = platform.audit.query(skill='smart_folder_read')
    assert [item['status'] for item in scopes] == ['ok', 'denied', 'denied', 'ok']
