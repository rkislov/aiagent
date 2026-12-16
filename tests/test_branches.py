from threading import Event

from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.web.app import create_app
from test_auth import login
from test_conversations_poll import Recorder


FORK = '/api/dialog-history/fork'
CHILD = 'a' * 32
PATH = '/api/conversations/' + CHILD


def fork(mid, **extra):
    return dict(session_id='original', message_id=mid, new_session_id=CHILD, title='Вариант Б') | extra


def test_fork_copies_only_text_and_compares_independent_replies(platform):
    mem = platform.runner.conversation_memory()
    mem.ensure('original', '__conversation__', 'Вариант А')
    mem.web('original', True)
    mem.append('original', dict(role='system', content='hidden'))
    uid = mem.append('original', dict(role='user', _connections=['mail'], _team_steps=['internal'],
                     content=[dict(type='text', text='Вопрос\n\nПрикреплённые файлы (для чтения используй office_read):\nfile'),
                              dict(type='image_url', image_url={'url':'data:image/png;base64,private'})]))
    tool = mem.append('original', dict(role='assistant', content='working', tool_calls=[{'id':'x'}]))
    mem.append('original', dict(role='tool', content='{"approved": true}'))
    answer = mem.append('original', dict(role='assistant', content='Ответ А', _feedback='good',
                                         _speaker='office_assistant', _files=['result.docx']))
    mem.append('original', dict(role='user', content='Позже'))
    later = mem.append('original', dict(role='assistant', content='Продолжение'))
    before = mem.load('original')
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        for mid in (tool, later + 1):
            assert client.post(FORK, json=fork(mid)).status_code == 404
        assert mem.load(CHILD) == []
        created = client.post(FORK, json=fork(answer))
        assert created.status_code == 201, created.text
        assert client.post(FORK, json=fork(answer)).json() == created.json()
        assert client.post(FORK, json=fork(uid)).status_code == 409
        rows = client.get(PATH).json()
        assert rows[0].pop('_message_id') != uid
        boundary = rows[1].pop('_message_id')
        assert rows == [dict(role='user', content='Вопрос', _connections=[]),
                        dict(role='assistant', content='Ответ А', _speaker='office_assistant')]
        source = client.get('/api/conversations/original/settings').json()
        assert source['branches']['children'][0]['id'] == CHILD
        assert source['web_enabled']
        settings = client.get(PATH+'/settings').json()
        assert settings['branches']['parent']['boundary'] == boundary
        assert not any(settings[k] for k in ('web_enabled','memory_enabled','smart_folders','knowledge_collections','context'))
        assert client.get(PATH+'/compare').json()['branch'] == []
        mem.append(CHILD, dict(role='user', content='А если иначе?'))
        other = mem.append(CHILD, dict(role='assistant', content='Ответ Б'))
        assert client.get(PATH+'/compare').json() == {
            'original':[dict(id=answer,text='Ответ А'), dict(id=later,text='Продолжение')],
            'branch':[dict(id=other,text='Ответ Б')]}
        assert mem.load('original') == before


def test_user_anchor_project_and_subbranch(platform, monkeypatch):
    recorder = Recorder()
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: recorder)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        folder = client.post('/api/smart-folders', json={'name':'Папка'}).json()['id']
        project = client.post('/api/projects', json=dict(title='Тест', folders=[folder],agent='office_assistant')).json()
        chat = dict(conversation=True, project_id=project['id'], project_revision=project['revision'])
        assert client.post('/api/chat',json=dict(**chat, message='Вопрос',session_id='original',agent='office_assistant')).is_success
        rows = client.get('/api/conversations/original').json()
        mid = rows[0]['_message_id']
        assert client.post(FORK, json=fork(mid)).is_success
        assert len(recorder.calls) == 1
        settings = client.get(PATH+'/settings').json()
        assert settings['project']['current_agent'] is None and settings['project']['id'] == project['id']
        assert settings['smart_folders'] == []
        assert len(client.get(PATH).json()) == 1
        assert client.post('/api/chat',json=dict(**chat,message='Другой вариант',session_id=CHILD)).is_success
        messages = client.get(PATH).json()
        assert messages[1]['_connections'] == []
        assert client.get(PATH+'/settings').json()['smart_folders'] == []
        assert client.get(PATH+'/compare').json()['original'][0]['id'] == rows[-1]['_message_id']
        assert client.post(FORK,json=fork(messages[-1]['_message_id'],session_id=CHILD,new_session_id='b'*32)).is_success
        assert client.get(PATH+'/settings').json()['branches']['children'][0]['id']=='b'*32


def test_agent_archive(platform):
    agent = 'office_assistant'
    mem = platform.runner.memory(platform.registry.build(agent))
    mem.ensure('original', agent, 'Архив')
    mid = mem.append('original', dict(role='user',content='Текст'))
    mem.append('original', dict(role='assistant',content='Ответ'))
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        assert client.put('/api/dialog-history/archive',json=dict(session_id='original',agent=agent,archived=True)).is_success
        assert client.post(FORK,json=fork(mid,agent=agent)).is_success
        parent = client.get(PATH+'/settings').json()['branches']['parent']
        assert parent['agent'] == agent and parent['archived_at']
        assert client.get('/api/sessions/office_assistant/original/memory').json()['branches']['children'][0]['id']==CHILD
        assert client.get(PATH+'/compare').json()['original'][0]['text']=='Ответ'


def test_workspace_isolation(platform, monkeypatch):
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: Recorder())
    auth = Auth(platform.root)
    auth.create('owner','long-owner-password',bootstrap=True)
    auth.create('member','long-member-password')
    app = create_app(platform)
    with TestClient(app,base_url='http://localhost') as a, TestClient(app,base_url='http://localhost') as b:
        login(a,'owner','long-owner-password')
        login(b,'member','long-member-password')
        assert a.post('/api/chat',json=dict(conversation=True,session_id='original',message='Личное')).is_success
        mid = a.get('/api/conversations/original').json()[0]['_message_id']
        assert a.post(FORK,json=fork(mid)).is_success
        assert b.post(FORK,json=fork(mid)).status_code == 404
        assert b.get(PATH+'/compare').status_code == 404


def test_busy_source(platform, monkeypatch):
    started, release = Event(), Event()

    class Slow:
        def stream(self, messages, tools):
            started.set()
            assert release.wait(5)
            yield dict(type='message', message=dict(role='assistant',content='Готово'))

    monkeypatch.setattr('superagent.core.agent_loop.make_provider',lambda *_:Slow())
    with TestClient(create_app(platform, authentication=False),base_url='http://localhost') as client:
        try:
            assert client.post('/api/chat',json=dict(conversation=True,session_id='original',message='Тест',transport='poll')).is_success
            assert started.wait(3)
            assert client.post(FORK,json=fork(1)).status_code == 409
        finally:
            release.set()
