from fastapi.testclient import TestClient

from superagent.web.app import create_app
from test_auth import login


def test_revisions_restore_validation_and_run(platform):
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        path = '/api/agents/editor'
        guide_path = '/api/guides/check'
        guide = {'name':'check', 'description':'При проверке', 'instructions':'Сверь даты.', 'always-apply':True}
        agent = dict(name='editor', model='demo:office', instructions='Первый вариант', guides=['check'])
        assert client.put(guide_path, json=guide).is_success
        assert client.put(path+'?markdown=true', json=agent).is_success
        assert client.put(path+'?expected=1', json=agent).is_success
        old = client.get(path+'/versions').json()
        assert old['current'] == 1
        assert client.put(path+'?expected=1', json={**agent, 'instructions':'Новая инструкция'}).is_success
        assert client.put(path+'?expected=1', json=agent).status_code == 409
        assert client.put(path+'?expected=2', json={**agent, 'skills':['missing']}).status_code == 400
        assert client.put(guide_path+'?expected=1', json={**guide,'instructions':'Сверь ссылки.'}).is_success
        assert client.get(guide_path+'/versions?number=1').json()['definition'] == guide
        assert client.post('/api/chat', json=dict(conversation=True, agent='editor', message='Проверить')).is_success
        assert client.put(path+'?expected=2', json=old['definition']).is_success
        latest = client.get(path+'/versions').json()
        assert latest['definition'] == old['definition']
        assert [v['number'] for v in latest['versions']] == [3,2,1]
        assert client.get(path+'/versions?number=2').json()['definition']['instructions']=='Новая инструкция'
        assert client.get(path+'/versions?number=4').status_code == 400
        assert client.get('/api/operations/runs').json()['runs'][0]['versions'] == {'agent':2,'guides':{'check':2}}


def test_published_version_stays_pinned_and_history_is_private(platform):
    app=create_app(platform)
    with TestClient(app,base_url='http://localhost') as a, TestClient(app,base_url='http://localhost') as b:
        a.post('/api/auth/setup',json={'username':'alice','password':'alice-long-password'})
        login(a,'alice','alice-long-password')
        a.post('/api/users',json={'username':'bob','password':'bob-long-password'})
        login(b,'bob','bob-long-password')
        agent=dict(name='custom_editor',model='demo:office',instructions='one')
        path='/api/agents/custom_editor'
        assert a.put(path,json=agent).is_success
        assert a.get(path+'/versions').json()['versions'][0]['author']=='alice'
        publication=dict(name=agent['name'],expected=1)
        shared=a.post('/api/shared-agents',json=publication).json()['id']
        assert a.put(path,json={**agent,'instructions':'private change'}).is_success
        assert a.post('/api/shared-agents',json=publication).status_code==409
        assert b.get(path+'/versions').status_code==404
        assert b.get('/api/agents/'+shared+'/versions').status_code==404
        public=b.get('/api/shared-agents').json()[0]
        assert public['version']==1 and public['agent']['instructions']=='one'
        assert b.post('/api/chat',json=dict(conversation=True, agent=shared,message='Тест')).is_success
        assert b.get('/api/operations/runs').json()['runs'][0]['versions']=={'agent':1}
        assert a.post('/api/shared-agents',json={**publication,'expected':2}).json()['id']==shared
        assert b.get('/api/shared-agents').json()[0]['version']==2


def test_versions_on_existing_yaml_and_loaded_guide_snapshot(platform):
    from superagent.gateway.markdown import Guide
    from superagent.gateway.models import Agent
    from superagent.core.guide_tools import prepare_guides

    registry = platform.registry
    original = registry.build('office_assistant').instructions
    updated = registry.build('office_assistant').model_copy(update={'instructions': 'New version'})
    registry.save_agent(updated)
    first = registry.versions('agents', 'office_assistant', 1)
    assert first['definition']['instructions'] == original
    assert first['current'] == 2 and first['versions'][1]['author'] == 'Из файла'
    guide = Guide.model_validate({'name':'test-guide','description':'Для проверки','instructions':'A'})
    registry.save_guide(guide)
    registry.save_agent(Agent(name='demo_writer',model='demo:office',instructions='Test',guides=['test-guide']))
    agent, snapshot, versions = registry.snapshot('demo_writer')
    registry.save_guide(guide.model_copy(update={'instructions':'B'}))
    assert versions['guides']['test-guide'] == 1
    _, selectable = prepare_guides(registry, agent, [], allow_load=True, snapshot=snapshot)
    assert selectable['test-guide'].instructions == 'A'
    assert registry.snapshot('demo_writer')[2]['guides']['test-guide'] == 2
