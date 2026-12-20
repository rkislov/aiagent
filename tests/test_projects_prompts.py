from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.web.app import create_app
from test_auth import login
from test_conversations_poll import Recorder


def test_project_instructions_scoped_and_chat_preserved(platform, monkeypatch):
    recorder = Recorder()
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: recorder)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost', headers={'Content-Type':'application/json'}) as client:
        folder = client.post('/api/smart-folders', json={'name':'Приложения'}).json()['id']
        config = dict(title='Поставка', instructions='TEST_BUYER_ROLE', folders=[folder], agent='office_assistant')
        project = client.post('/api/projects', json=config).json()
        path = '/api/projects/' + project['id']
        chat = dict(conversation=True, message='проверка', session_id='example1', agent=project['agent'],
                    project_id=project['id'], project_revision=project['revision'])
        assert client.post('/api/chat', json=chat).is_success
        assert 'TEST_BUYER_ROLE' in recorder.calls[-1][0][0]['content']
        assert 'TEST_BUYER_ROLE' not in platform.registry.agents['office_assistant'].instructions
        assert client.get('/api/projects').json()[0]['dialogs'][0]['id'] == 'example1'
        settings = client.get('/api/conversations/example1/settings').json()
        assert settings['project']['current_agent'] == 'office_assistant'
        assert settings['smart_folders'] == [folder]
        bare = dict(conversation=True, message='другая задача', session_id='example1')
        assert client.post('/api/chat', json=bare).status_code == 409
        assert client.post('/api/chat', json={**bare,'session_id':'ordinary'}).is_success
        assert 'TEST_BUYER_ROLE' not in recorder.calls[-1][0][0]['content']
        assert client.post('/api/chat', json={**chat, 'session_id':'ordinary'}).status_code == 409
        update = dict(config, revision=project['revision'], folders=[], instructions='NEW_PROJECT_ROLE')
        saved = client.put(path, json=update).json()
        assert client.put(path, json=update).status_code == 409
        assert client.post('/api/chat', json=chat).status_code == 409
        chat.update(project_revision=saved['revision'], agent=None)
        assert client.post('/api/chat', json={**chat,'smart_folders':[folder]}).status_code == 400
        assert client.post('/api/chat', json=chat).is_success
        assert 'NEW_PROJECT_ROLE' in recorder.calls[-1][0][0]['content']
        assert 'dialog_search' not in [t['function']['name'] for t in recorder.calls[-1][1]]
        assert client.delete(path, params={'revision':saved['revision']}).is_success
        assert client.get('/api/projects').json() == []
        assert client.get('/api/conversations/example1').json()
        assert client.get('/api/smart-folders').json()[0]['id'] == folder
        assert client.post('/api/chat', json=bare).is_success
        assert 'NEW_PROJECT_ROLE' not in recorder.calls[-1][0][0]['content']


def test_project_and_prompt_scope(platform):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    app = create_app(platform)
    with TestClient(app, base_url='http://localhost', headers={'Content-Type':'application/json'}) as a, TestClient(app, base_url='http://localhost', headers={'Content-Type':'application/json'}) as b:
        login(a, 'owner', 'long-owner-password')
        login(b, 'member', 'long-member-password')
        folder = a.post('/api/smart-folders', json={'name':'Работа'}).json()['id']
        config = dict(title='Owner', folders=[folder])
        project = a.post('/api/projects',json=config).json()
        assert b.get('/api/projects').json() == []
        assert b.post('/api/projects',json=config).status_code == 400
        assert b.post('/api/chat',json=dict(conversation=True,message='test',project_id=project['id'],
                                             project_revision=project['revision'])).status_code == 404
        draft = dict(title='Договор', text='Проверь {{документ}}', command='/Договор')
        first = a.post('/api/prompts', json=draft).json()
        assert first['command'] == 'договор'
        assert a.post('/api/prompts', json=dict(draft,command='договор')).status_code == 409
        path = '/api/prompts/'+first['id']
        assert b.get('/api/prompts').json() == []
        assert b.get(path+'/versions').status_code == 404
        assert b.delete(path+'?version=1').status_code == 404
        assert b.post('/api/prompts', json=draft).is_success
        changed = dict(draft, version=1, text='Сверь {{документ}}')
        assert a.put(path,json=changed).json()['version'] == 2
        assert a.put(path,json=changed).status_code == 409
        assert a.get('/api/prompts').json()[0]['text'] == changed['text']
        assert a.get(path+'/versions').json()[1] == first
        assert a.delete(path+'?version=1').status_code == 409
        assert a.delete(path+'?version=2').is_success
        assert a.get(path+'/versions').status_code == 404


def test_reasoning_switch_forwards_explicit_values_only(platform, monkeypatch):
    import httpx
    import json
    from superagent.gateway.config import ProviderConfig
    from test_providers import transport, responses_sse
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        if request.url.path.endswith('/api/chat'):
            return httpx.Response(200, json={'message': {'content': 'ok'}, 'done': True})
        assert request.url.path == '/v1/responses'
        return httpx.Response(200, text=responses_sse('ok'))

    transport(monkeypatch, handler)
    platform.config.providers['local'] = ProviderConfig(type='ollama',base_url='http://localhost:11434',models=['qwen3:8b'])
    platform.config.providers['remote'] = ProviderConfig(type='openai',models=['gpt-5.4','gpt-4o'])
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        supported = client.get('/api/workspace').json()['reasoning_models']
        assert 'local:qwen3:8b' in supported and 'remote:gpt-5.4' in supported
        draft = dict(message='test', conversation=True)
        for ref, key, on, off in [('local:qwen3:8b','think',True,False),
                                  ('remote:gpt-5.4','reasoning',{'effort':'medium'},{'effort':'none'})]:
            for choice, expected in [(True,on),(False,off),(None,None)]:
                count = len(requests)
                result = client.post('/api/chat', json=dict(draft,model=ref,reasoning=choice))
                assert result.is_success and len(requests) == count+1, result.text
                assert requests[-1].get(key) == expected
        assert client.post('/api/chat',json=dict(draft,model='remote:gpt-4o',reasoning=True)).status_code == 400


def test_shared_prompt_is_a_snapshot_with_revocable_access(platform):
    auth = Auth(platform.root)
    for name in ('admin', 'author', 'reader'):
        auth.create(name, 'long-test-password', bootstrap=name == 'admin')
    with auth.connect() as db:
        ids = dict(db.execute('SELECT username,id FROM users'))
    app = create_app(platform)
    def client():
        return TestClient(app, base_url='http://localhost', headers={'Content-Type': 'application/json'})

    with client() as admin, client() as author, client() as reader:
        for c, name in ((admin, 'admin'), (author, 'author'), (reader, 'reader')):
            login(c, name, 'long-test-password')
        group = dict(name='Юристы', members=[ids['reader'], ids['author']])
        gid = admin.post('/api/user-groups', json=group).json()['id']
        other = admin.post('/api/user-groups', json={'name':'Отдел продаж'}).json()['id']
        path = '/api/prompt-sharing'
        assert author.get(path).json()['groups'] == [{'id':gid,'name':'Юристы'}]
        data = dict(title='Отзыв', text='Изучи {{материалы}}', pinned=True)
        key = author.post('/api/prompts', json=data).json()['id']
        prompt = '/api/prompts/' + key
        share = prompt + '/sharing'
        access = path + '/' + key
        grant = dict(version=1, group_ids=[gid])
        assert author.put(share, json=dict(grant, group_ids=[other])).status_code == 403
        assert reader.put(share, json=grant).status_code == 404
        first = author.put(share, json=grant).json()
        assert reader.get(access).json()['revision'] == first['revision']
        assert admin.get(path).json()['shared'] == []
        assert reader.get(prompt+'/versions').status_code == 404
        edit = dict(data, text='Личный черновик', version=1)
        assert reader.put(prompt, json=edit).status_code == 404
        assert author.put(prompt, json=edit).is_success
        row, = reader.get(path).json()['shared']
        assert row['text'] == data['text'] and row['author'] == 'author' and not row['pinned']
        assert author.put(share, json=first).status_code == 409
        assert author.put(share, json=dict(grant, version=2)).status_code == 409
        second = author.put(share, json=dict(first, version=2)).json()
        assert second['revision'] != first['revision']
        assert reader.get(path).json()['shared'][0]['text'] == edit['text']
        assert admin.put('/api/user-groups/'+gid, json=dict(group, members=[ids['author']])).is_success
        assert reader.get(path).json()['shared'] == []
        assert reader.get(access).status_code == 404
        assert admin.put('/api/user-groups/'+gid, json=group).is_success
        assert author.put(share, json=dict(second, group_ids=[])).is_success
        assert reader.get(access).status_code == 404
        assert author.put(share, json=dict(grant, version=2)).is_success
        assert author.delete(prompt+'?version=2').is_success
        assert reader.get(access).status_code == 404
