from fastapi.testclient import TestClient
from superagent.auth import Auth
from superagent.web.app import create_app
from test_auth import login
from test_conversations_poll import Recorder


def test_team_projects_guides_and_revocation(platform, monkeypatch):
    recorder = Recorder()
    monkeypatch.setattr('superagent.core.agent_loop.make_provider',lambda *_: recorder)
    auth = Auth(platform.root)
    auth.create('admin','testing-long-password',bootstrap=True)
    auth.create('member','testing-long-password')
    with auth.connect() as db:
        ids = dict(db.execute('SELECT username,id FROM users'))
    app = create_app(platform)
    def client():
        return TestClient(app,base_url='http://localhost',headers={'Content-Type':'application/json'})
    with client() as a, client() as b:
        login(a,'admin','testing-long-password')
        login(b,'member','testing-long-password')
        group = dict(name='Договоры',members=[ids['member']])
        gid = a.post('/api/user-groups',json=group).json()['id']
        folder = a.post('/api/smart-folders',json={'name':'Личное'}).json()['id']
        project = a.post('/api/projects',json=dict(title='Проект',instructions='team-task',folders=[folder])).json()
        path = '/api/team/projects/'+project['id']
        grant = dict(version=project['revision'],group_ids=[gid])
        assert b.put(path,json=grant).status_code==404
        assert a.put(path,json=grant).is_success
        assert a.put(path,json=grant).status_code==409
        shared, = b.get('/api/projects').json()
        assert shared['author']=='admin' and shared['folders']==[] and shared['agent'] is None
        assert folder not in str(shared)
        assert b.delete('/api/projects/'+shared['id'],params={'revision':shared['revision']}).status_code==404
        chat = dict(message='проверка',session_id='groupchat',conversation=True,
                    project_id=shared['id'], project_revision=shared['revision'])
        assert b.post('/api/chat',json=chat).is_success
        assert 'team-task' in recorder.calls[-1][0][0]['content']
        assert a.get('/api/projects').json()[0]['dialogs']==[]
        assert b.get('/api/projects').json()[0]['dialogs'][0]['id']=='groupchat'
        assert b.get('/api/file-library').is_success
        guide = dict(name='report',description='Анализ',instructions='team-report',**{'always-apply':True})
        assert a.put('/api/guides/report',json=guide).is_success
        grant.update(version='1')
        assert a.put('/api/team/guides/report',json=grant).is_success
        g, = b.get('/api/team/guides').json()['shared']
        name = 'team_'+g['id']
        assert b.get('/api/guides/'+name+'/versions').status_code==404
        agent = dict(name='reviewer',model='demo:office',instructions='Проверяй',guides=[name],skills=[])
        saved = b.put('/api/agents/reviewer',json=agent)
        assert saved.is_success,saved.text
        check = dict(conversation=True,agent='reviewer',message='проверь')
        assert b.post('/api/chat',json=check).is_success
        assert 'team-report' in recorder.calls[-1][0][0]['content']
        assert a.put('/api/user-groups/'+gid,json=dict(group,members=[])).is_success
        assert not b.get('/api/team/guides').json()['shared']
        assert not b.get('/api/projects').json()
        assert b.post('/api/chat',json=chat).status_code==404
        assert not b.post('/api/chat',json=check).is_success
        assert b.get('/api/conversations/groupchat').is_success
        assert b.post('/api/chat',json=dict(message='проверка',session_id='groupchat',conversation=True)).is_success
        assert 'team-task' not in recorder.calls[-1][0][0]['content']
