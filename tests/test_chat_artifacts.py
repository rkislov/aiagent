from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from fastapi.testclient import TestClient

from superagent.web.app import create_app
from test_auth import login
from test_conversations_poll import Recorder


CHAT = '/api/conversations/work'
PATH = CHAT + '/artifacts'
OTHER = '/api/conversations/other/artifacts'


def draft(mid, **extra):
    return dict(message_id=mid, kind='markdown', title='Заметки', content='# Договор\n') | extra


def seed(platform):
    memory = platform.runner.conversation_memory()
    memory.ensure('work', '__conversation__', 'Проверка договора')
    memory.append('work', {'role': 'user', 'content': 'Проанализируй'})
    mid = memory.append('work', {'role': 'assistant', 'content': '# Договор\n'})
    return memory, mid


def test_version_and_restore_leave_transcript_untouched(platform):
    memory, mid = seed(platform)
    original = memory.load('work')
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        assert client.get(PATH).json() == []
        created = client.post(PATH, json=draft(mid, title='  Заметки '))
        assert created.status_code == 201, created.text
        first = created.json()
        item = PATH + '/' + first['id']
        assert first['version'] == 1 and first['title'] == 'Заметки'
        assert first['versions'] == [dict(version=1, title='Заметки', created=first['created'])]
        assert client.get(item).json() == first
        another = client.post(PATH, json=draft(mid, kind='table', content='x,y\n1,2')).json()
        assert another['id'] != first['id']
        before = dict(title=first['title'], content=first['content'])
        assert client.put(item, json=dict(base_version=1, **before)).json() == first
        revised = dict(base_version=1, title='Выводы', content='  Изменение\n')
        second = client.put(item, json=revised).json()
        assert second['version'] == 2 and second['content'] == revised['content']
        assert second['created'] == first['created'] and second['updated'] == second['versions'][0]['created']
        old = client.get(item + '?version=1').json()
        assert old == {**first, 'versions': second['versions']}
        assert client.get(item + '?version=3').status_code == 404
        rows = client.get(PATH)
        assert 'no-store' in rows.headers['cache-control']
        assert 'no-store' in client.get(item).headers['cache-control']
        assert rows.json() == [{k: v for k, v in entry.items() if k not in ('content', 'versions')}
                               for entry in (second, another)]
        assert client.put(item, json=revised).status_code == 409
        assert client.request('DELETE', item + '?base_version=1', json={}).status_code == 409
        restored = client.put(item, json=dict(base_version=2, **before)).json()
        assert restored['content'] == first['content']
        assert [v['version'] for v in restored['versions']] == [3, 2, 1]
        assert client.request('DELETE', item + '?base_version=3', json={}).status_code == 204
        assert client.get(item + '?version=1').status_code == 404
        assert [row['id'] for row in client.get(PATH).json()] == [another['id']]
        assert memory.load('work') == original
        assert not any('Изменение' in str(row) for row in client.get('/api/audit').json())


def test_source_and_session_scope_and_input_validation(platform):
    memory, mid = seed(platform)
    memory.ensure('other', '__conversation__', 'Другой')
    memory.ensure('legacy', 'office_assistant', 'Старый')
    old = memory.append('legacy', dict(role='assistant', content='Другой агент'))
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        for message in (dict(role='user', content='Задача'), dict(role='tool', content='result'),
                        dict(role='assistant', content='\t'), dict(role='assistant', content=None),
                        dict(role='assistant', content='working', tool_calls=[{'id': 'x'}])):
            assert client.post(PATH, json=draft(memory.append('work', message))).status_code == 404
        for extra in (dict(title=' '), dict(content='\t'), dict(content='a'*100_001),
                      dict(kind='svg'), dict(message_id=True), dict(session_id='other')):
            assert client.post(PATH, json=draft(mid, **extra)).status_code == 422
        assert client.post('/api/conversations/legacy/artifacts', json=draft(old)).status_code == 404
        assert client.post(OTHER, json=draft(mid)).status_code == 404
        payload = '<script>alert(1)</script>'
        key = client.post(PATH, json=draft(mid, kind='html', content=payload)).json()['id']
        preview = client.get(PATH + '/' + key)
        assert preview.headers['content-type'] == 'application/json' and preview.json()['content'] == payload
        assert client.get(OTHER).json() == []
        other = OTHER + '/' + key
        assert client.get(other).status_code == 404
        assert client.put(other, json=dict(title='x', content='y', base_version=1)).status_code == 404
        assert client.request('DELETE', other + '?base_version=1', json={}).status_code == 404


def test_fork_has_independent_artifacts(platform):
    _, mid = seed(platform)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        parent = client.post(PATH, json=draft(mid, content='Закрытая редакция')).json()
        fork = dict(session_id='work', message_id=mid, new_session_id='a' * 32, title='Альтернатива')
        assert client.post('/api/dialog-history/fork', json=fork).status_code == 201
        child = '/api/conversations/' + fork['new_session_id']
        copied = client.get(child).json()[-1]
        assert copied['content'] == '# Договор\n'
        assert client.get(child + '/artifacts').json() == []
        assert client.get(child + '/artifacts/' + parent['id']).status_code == 404
        created = client.post(child + '/artifacts', json=draft(copied['_message_id']))
        assert created.status_code == 201 and created.json()['id'] != parent['id']
        assert client.get(PATH + '/' + parent['id']).json() == parent


def test_concurrent_updates_and_source_deletion(platform):
    memory, mid = seed(platform)
    last = memory.append('work', dict(role='assistant', content='Второй ответ'))
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        key = client.post(PATH, json=draft(mid)).json()['id']
        other = client.post(PATH, json=draft(last)).json()['id']
        item = PATH + '/' + key
        with ThreadPoolExecutor(max_workers=2) as pool:
            updates = [pool.submit(client.put, item, json=dict(base_version=1, title='Правка', content=text))
                       for text in ('первый', 'второй')]
            assert sorted(result.result().status_code for result in updates) == [200, 409]
        assert len(client.get(item).json()['versions']) == 2
        with closing(memory.connect()) as db, db:
            db.execute('DELETE FROM messages WHERE id=?', (mid,))
            assert db.execute('SELECT id FROM artifact_versions').fetchall() == [(other,)]
        assert client.get(item).status_code == 404
        with closing(memory.connect()) as db, db:
            db.execute("DELETE FROM sessions WHERE id='work'")
            assert db.execute('SELECT id FROM artifact_versions').fetchall() == []
        assert client.get(PATH).json() == []


def test_artifacts_belong_to_authenticated_workspace(platform, monkeypatch):
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: Recorder())
    with TestClient(create_app(platform), base_url='http://localhost') as client:
        assert client.get(PATH).status_code == 401
        assert client.post(PATH, json=draft(1)).status_code == 401
        owner = dict(username='owner', password='long-owner-password')
        alice = dict(username='alice', password='long-alice-password')
        assert client.post('/api/auth/setup', json=owner).is_success
        login(client, **owner)
        assert client.post('/api/users', json=alice).is_success
        chat = dict(conversation=True, session_id='work', message='Тест')
        assert client.post('/api/chat', json=chat).is_success
        mid = client.get(CHAT).json()[-1]['_message_id']
        key = client.post(PATH, json=draft(mid)).json()['id']
        assert client.post('/api/auth/logout', json={}).is_success
        login(client, **alice)
        assert client.post(PATH, json=draft(mid)).status_code == 404
        assert client.post('/api/chat', json=chat).is_success
        assert client.get(PATH).json() == []
        assert client.get(PATH + '/' + key).status_code == 404
        assert client.request('DELETE', PATH + '/' + key + '?base_version=1', json={}).status_code == 404


def test_diagram_versions_keep_coordinates_and_source(platform):
    _, mid = seed(platform)
    source = '{"nodes":[{"id":"a","label":"API","x":22,"y":18}],"edges":[]}'
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        assert client.post(PATH, json=draft(mid, kind='diagram', block_index=64, content=source)).status_code == 422
        created = client.post(PATH, json=draft(mid, kind='diagram', block_index=22, content=source))
        assert created.json()['block_index'] == 22
        assert created.status_code == 201, created.text
        item = PATH + '/' + created.json()['id']
        moved = source.replace('"x":22', '"x":84')
        updated = client.put(item, json=dict(title='Схема', content=moved, base_version=1))
        assert updated.json()['version'] == 2
        assert client.get(item).json()['content'] == moved
        assert client.get(item + '?version=1').json()['content'] == source
        assert client.get(PATH).json()[0]['kind'] == 'diagram'
