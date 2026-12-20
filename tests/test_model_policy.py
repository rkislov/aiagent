"""Model policy checks use real users, settings, router, provider clients and a fake transport."""
import time

import pytest

from superagent.auth import Auth
from superagent.core.model_policy import PolicyDenied
from superagent.core.providers.factory import make_provider
from superagent.core.providers.openai import OpenAIProvider
from superagent.core.providers.ollama import OllamaProvider
from superagent.user_groups import GroupDraft
from test_background_jobs import web
from test_user_admin_sharing import enroll


RULE = '/api/model-center/policy'
LOCAL, CLOUD = 'office:qwen3:8b', 'cloud:alpha'


@pytest.fixture
def accounts(platform, monkeypatch):
    auth = Auth(platform.root)
    owner, admin, _ = enroll(auth, 'owner')
    member, user, _ = enroll(auth, 'member')
    calls = []

    def streaming(self, messages, tools, max_output=None):
        calls.append(self.model)
        answer = '{"entities":[]}' if self.model == 'redactor' else 'OK'
        yield dict(type='message', message=dict(role='assistant', content=answer))

    for adapter in (OllamaProvider, OpenAIProvider):
        monkeypatch.setattr(adapter, '_stream', streaming)

    with web(platform, authenticated=True) as client:
        client.cookies.set('session', admin)
        trusted = dict(trusted=True)
        setup = client.put('/api/settings', json={'providers': {
            'cloud': dict(type='openai', base_url='https://cloud.invalid/v1', api_key='dummy',
                          models=['alpha','beta','redactor'], privacy_model='redactor', routing={'alpha':trusted}),
            'office': dict(type='ollama',base_url='http://127.0.0.1:11434',
                           models=['qwen3:8b','model:cloud'],routing={'qwen3:8b':trusted,'model:cloud':trusted}),
        }})
        assert setup.is_success, setup.text
        yield client, auth, owner, member, admin, user, calls


def rule(c, target, mode='normal', models=None, scope='user'):
    response = c.put(RULE,json=dict(scope=scope,target=target,mode=mode,models=models))
    assert response.is_success, response.text


def private(c, **payload):
    run = c.post('/api/privacy/runs', json={'message':'test','model':CLOUD,**payload})
    assert run.status_code == 202, run.text
    events = []
    for _ in range(150):
        batch = c.get('/api/chat/runs/' + run.json()['run_id']).json()
        events.extend(batch['events'])
        if batch['done']:
            return events[-1]
        time.sleep(.02)
    raise AssertionError('timeout')


def test_intersection_membership_and_dispatch(accounts):
    c, auth, owner, member, admin, user, calls = accounts
    group = auth.groups.save(owner['id'],GroupDraft(name='team',members=[member['id']]))
    original = make_provider(CLOUD, auth.service(member).config)
    rule(c,'all',models=[CLOUD, LOCAL], scope='all')
    rule(c,member['id'],models=[CLOUD,'cloud:beta'])
    rule(c,group,models=[LOCAL],scope='group')
    with pytest.raises(PolicyDenied):
        original.chat([],[])
    c.cookies.set('session',user)
    assert c.get('/api/workspace').json()['models'] == []
    assert c.request('DELETE',RULE,json=dict(scope='all',target='all')).status_code == 403
    response = c.put(RULE,json=dict(scope='user',target=member['id'],mode='normal',models=None))
    assert response.status_code == 403
    assert c.post('/api/chat',json=dict(conversation=True,model=CLOUD,message='test')).status_code == 403
    assert not calls
    auth.groups.delete(owner['id'],group)
    assert c.get('/api/workspace').json()['models'] == [CLOUD]
    c.cookies.set('session',admin)
    assert all(p['target']!=group for p in c.get('/api/model-center').json()['policies'])
    assert c.request('DELETE',RULE,json=dict(scope='user',target=member['id'])).is_success
    assert set(c.get('/api/workspace').json()['models']) == {CLOUD,LOCAL}


@pytest.mark.parametrize('mode',['local','masked'])
def test_workspace_and_plain_chat_when_privacy_is_forced(accounts,mode):
    c, _, _, member, _, user, calls = accounts
    rule(c,member['id'],mode)
    c.cookies.set('session',user)
    state = c.get('/api/workspace')
    assert state.status_code == 200, state.text
    data = state.json()
    assert data['model_policy']['mode'] == mode
    assert LOCAL in data['models'] and ('cloud:beta' not in data['models'])
    assert c.post('/api/chat',json=dict(conversation=True,model=CLOUD,message='test')).status_code == 403
    base = dict(model=CLOUD,messages=['test'])
    assert c.post('/api/temporary-chat',json=base).status_code == 403
    assert not calls
    if mode == 'local':
        assert data['models'] == [LOCAL]
        assert c.get('/api/privacy/model').status_code == 403
        assert c.post('/api/privacy/runs',json=dict(model=CLOUD,message='test',local_only=True)).status_code == 403
        assert c.post('/api/temporary-chat',json=dict(**base,masked=True)).status_code == 403
        assert private(c,routing={},local_only=True)['type']=='done'
        assert c.post('/api/temporary-chat',json=dict(**base,masked=True,local_only=True,routing={})).is_success
        assert calls == ['qwen3:8b','qwen3:8b']
    else:
        assert c.get('/api/privacy/model').json()['model'] == 'redactor'
        assert private(c,message='test@example.org')['type'] == 'error'
        assert not calls
        assert private(c)['type'] == 'done'
        assert c.post('/api/temporary-chat',json=dict(**base,masked=True)).is_success
        assert calls == ['redactor','alpha','redactor','alpha']


def test_project_scoped_permissions(accounts):
    c, _, _, _, _, _, calls = accounts
    project = c.post('/api/projects',json={'title':'Contracts'}).json()['id']
    connection = c.get('/api/privacy/model').json()['connection']
    rule(c,project,'local',scope='project')
    state = c.get('/api/workspace').json()['model_policy']
    assert state['mode']=='normal' and state['projects'][project]==dict(mode='local',models=[LOCAL])
    assert c.get('/api/privacy/model',params={'project_id':project}).status_code==403
    token = '[[AIA-0123456789AB-PERSON-1]]'
    restore = dict(connection=connection, project_id=project, text=token,
                   entries=[dict(token=token, value='private')])
    assert c.post('/api/privacy/restore', json=restore).status_code == 403
    assert c.post('/api/chat',json=dict(project_id=project,model=CLOUD,conversation=True,message='test')).status_code==403
    assert private(c,project_id=project,local_only=True,routing={})['type']=='done'
    assert calls == ['qwen3:8b']


def test_changed_endpoint_cannot_inherit_grant(accounts):
    c, _, owner, _, _, _, calls = accounts
    rule(c,owner['id'],models=[CLOUD])
    settings = c.get('/api/settings').json()
    cloud = settings['providers']['cloud']
    cloud.update(routing={},base_url='https://other.invalid/v1',api_key='other')
    assert c.put('/api/settings',json={'providers':{'cloud':cloud}}).is_success
    assert c.get('/api/workspace').json()['models'] == []
    assert c.post('/api/temporary-chat',json=dict(model=CLOUD,messages=['test'])).status_code==403
    assert not calls


def test_publication_inherits_project_privacy(accounts):
    c, auth, owner, member, admin, user, calls = accounts
    group = auth.groups.save(owner['id'], GroupDraft(name='team', members=[member['id']]))
    project = c.post('/api/projects', json={'title':'Contracts'}).json()
    path = '/api/team/projects/'+project['id']
    published = c.put(path, json=dict(version=project['revision'],group_ids=[group]))
    assert published.is_success
    rule(c,project['id'],'local',scope='project')
    c.cookies.set('session',user)
    shared, = c.get('/api/projects').json()
    state = c.get('/api/workspace').json()['model_policy']
    assert shared['id'] != project['id'] and state['projects'][shared['id']]['mode'] == 'local'
    assert project['id'] not in str(state)
    assert c.post('/api/chat',json=dict(conversation=True,project_id=shared['id'],
                  project_revision=shared['revision'],model=CLOUD,message='test')).status_code==403
    assert not calls


def test_local_failure_never_falls_back_to_external_or_cloud_alias(accounts, monkeypatch):
    from superagent.core.providers.base import ProviderError
    c, _, _, member, _, user, calls = accounts
    rule(c, member['id'], 'local')
    c.cookies.set('session', user)

    def outage(self, messages, tools, max_output=None):
        calls.append(self.model)
        raise ProviderError('temporary', status=503)

    monkeypatch.setattr(OllamaProvider, '_stream', outage)
    end = private(c, routing={'failover':True}, local_only=True)
    assert end['type'] == 'error'
    assert calls == ['qwen3:8b']


def test_mandatory_masking_blocks_untrusted_manual_and_unmasked_data(accounts, monkeypatch):
    c, _, _, member, _, user, calls = accounts
    rule(c, member['id'], 'masked')
    c.cookies.set('session', user)
    assert c.post('/api/privacy/runs', json=dict(model='cloud:beta',message='test')).status_code == 403
    assert not calls

    def flagged(self, messages, tools, max_output=None):
        calls.append(self.model)
        text = '{"entities":[{"kind":"ORG","value":"Example Corp"}]}'
        yield dict(type='message', message=dict(role='assistant', content=text))

    monkeypatch.setattr(OpenAIProvider,'_stream', flagged)
    end = private(c, message='Example Corp')
    assert end['type'] == 'error' and 'Example Corp' not in str(end)
    assert calls == ['redactor']


def test_personal_key_does_not_inherit_grant(accounts):
    c, _, _, member, _, user, calls = accounts
    rule(c, member['id'], models=[CLOUD])
    c.cookies.set('session', user)
    assert c.get('/api/workspace').json()['models'] == [CLOUD]
    other = dict(type='openai', base_url='https://cloud.invalid/v1', api_key='personal',models=['alpha'])
    changed = c.put('/api/settings', json={'providers':{'cloud':other}})
    assert changed.is_success, changed.text
    assert c.get('/api/workspace').json()['models'] == []
    assert c.post('/api/chat',json=dict(conversation=True,model=CLOUD,message='test')).status_code == 403
    assert not calls


def test_account_model_editor_limits_and_restores_chat_choices(accounts):
    from superagent.core.providers.pool import configured_chat_models
    from superagent.web.client_api import chat_models

    c, auth, _, member, admin, user, calls = accounts
    path = f"/api/users/{member['id']}/models"
    response = c.get(path)
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    assert 'dummy' not in response.text and 'cloud.invalid' not in response.text
    data = response.json()
    assert data['models'] is None and data['effective'] == {'mode': 'normal', 'models': None}
    assert {CLOUD, LOCAL} <= {m['model'] for m in data['options']}
    assert {CLOUD, LOCAL} <= set(data['eligible'])
    assert c.put(path, json=dict(models=[LOCAL], revision=data['revision'])).is_success
    assert c.put(path, json=dict(models=None, revision=data['revision'])).status_code == 409
    updated = c.get(path).json()
    assert updated['models'] == [LOCAL] and updated['effective']['models'] == [LOCAL]
    assert CLOUD in updated['eligible']
    assert {'scope':'user', 'target':member['id'], 'mode':'normal', 'models':[LOCAL]} in (
        c.get('/api/model-center').json()['policies'])
    c.cookies.set('session', user)
    state = c.get('/api/workspace').json()
    assert state['models'] == [LOCAL]
    assert [row['model'] for row in state['auto_models']] == [LOCAL]
    config = auth.service(member).config
    assert [row['id'] for row in chat_models(config)] == configured_chat_models(config) == [LOCAL]
    assert c.post('/api/chat', json=dict(conversation=True,model=CLOUD,message='test')).status_code == 403
    assert c.post('/api/privacy/runs', json=dict(model=CLOUD,message='test')).status_code == 403
    assert c.post('/api/temporary-chat', json=dict(model=CLOUD,messages=['test'])).status_code == 403
    assert not calls
    assert c.post('/api/temporary-chat', json=dict(model=CLOUD,routing={},messages=['test'])).is_success
    assert calls == ['qwen3:8b']
    c.cookies.set('session', admin)
    assert c.put(path, json=dict(models=None, revision=updated['revision'])).is_success
    assert c.get(path).json()['models'] is None
    c.cookies.set('session', user)
    assert {CLOUD, LOCAL} <= set(c.get('/api/workspace').json()['models'])


def test_account_model_editor_preserves_privacy_and_other_restrictions(accounts):
    c, auth, owner, member, admin, user, _ = accounts
    uid = member['id']
    path = f'/api/users/{uid}/models'
    group = auth.groups.save(owner['id'], GroupDraft(name='team', members=[uid]))
    rule(c, 'all', models=[CLOUD, LOCAL, 'cloud:beta'], scope='all')
    rule(c, group, models=[CLOUD, 'cloud:beta'], scope='group')
    rule(c, uid, mode='masked')
    data = c.get(path).json()
    assert data['mode'] == 'masked' and data['eligible'] == [CLOUD]
    assert c.put(path, json=dict(models=[CLOUD, LOCAL],revision=data['revision'])).is_success
    data = c.get(path).json()
    assert data['models'] == [CLOUD, LOCAL]
    assert data['effective'] == {'mode':'masked', 'models':[CLOUD]}
    assert c.put(path, json=dict(models=None, revision=data['revision'])).is_success
    data = c.get(path).json()
    assert data['models'] is None and data['mode'] == 'masked'
    assert data['effective'] == {'mode':'masked', 'models':[CLOUD]}
    c.cookies.set('session', user)
    assert c.get('/api/workspace').json()['models'] == [CLOUD]


def test_account_model_editor_checks_admin_target_and_catalogue(accounts):
    c, _, _, member, admin, user, _ = accounts
    path = f"/api/users/{member['id']}/models"
    revision = c.get(path).json()['revision']
    missing = '/api/users/' + 'a'*32 + '/models'
    assert c.get(missing).status_code == 404
    assert c.put(missing, json=dict(models=None, revision=revision)).status_code == 404
    assert c.put(path, json=dict(models=None, mode='normal', revision=revision)).status_code == 422
    assert c.put(path, json=dict(models=[], revision=revision)).status_code == 422
    assert c.put(path, json=dict(models=['unknown:alpha'], revision=revision)).status_code == 400
    assert c.get(path).json()['revision'] == revision
    c.cookies.set('session', user)
    assert c.get(path).status_code == 403
    assert c.put(path, json=dict(models=[CLOUD], revision=revision)).status_code == 403


def test_account_model_editor_flags_changed_destination_before_grant(accounts):
    c, _, _, member, admin, user, _ = accounts
    path = f"/api/users/{member['id']}/models"
    rule(c, member['id'], models=[CLOUD])
    data = c.get(path).json()
    cloud = c.get('/api/settings').json()['providers']['cloud']
    cloud.update(routing={},base_url='https://other.invalid/v1',api_key='other')
    assert c.put('/api/settings', json={'providers':{'cloud':cloud}}).is_success
    assert c.put(path, json=dict(models=[CLOUD], revision=data['revision'])).status_code == 409
    changed = c.get(path).json()
    assert changed['unavailable'] == [CLOUD]
    assert changed['effective']['models'] == [] and CLOUD in changed['eligible']
    assert c.put(path, json=dict(models=[CLOUD], revision=changed['revision'])).is_success
    assert c.get(path).json()['unavailable'] == []
    c.cookies.set('session', user)
    assert c.get('/api/workspace').json()['models'] == [CLOUD]


def test_account_grants_apply_to_existing_clients_and_addins(accounts):
    from superagent.client_tokens import issue_token
    from superagent.gateway.models import Agent

    c, auth, _, member, _, _, calls = accounts
    uid = member['id']
    registry = auth.service(member).registry
    for name, model in [('first', CLOUD), ('second', LOCAL)]:
        registry.save_agent(Agent(name=name, model=model, instructions='Review the input.'))
    with auth.connect() as db:
        def token(**scopes):
            created = issue_token(auth, db, uid, 'Test', True, 1, **scopes)
            return {'Authorization': 'Bearer ' + created['token']}
        api, outlook, vscode, word = token(), token(outlook=True), token(vscode=True), token(word=True)
    rule(c, uid, models=[LOCAL])
    assert c.get('/api/v1/models', headers=api).json()['models'] == [dict(id=LOCAL, provider='office')]
    assert c.get('/api/v1/outlook/models', headers=outlook).json()['models'] == [LOCAL]
    for route, headers in [('agents', api), ('outlook/agents', outlook), ('word/agents', word), ('vscode/agents', vscode)]:
        agents = c.get('/api/v1/' + route, headers=headers).json()['agents']
        assert {a['model'] for a in agents} == {LOCAL}
    assert c.post('/api/v1/runs', headers=api, json=dict(model=CLOUD,message='test')).status_code == 404
    assert c.post('/api/v1/outlook/analyze', headers=outlook,
                  json=dict(model=CLOUD,body='test',mode='summary')).status_code == 404
    assert not calls
    rule(c, uid, models=[CLOUD])
    assert c.get('/api/v1/outlook/models', headers=outlook).json()['models'] == [CLOUD]


def test_group_editor_combines_membership_models_and_other_grants(accounts):
    c, auth, owner, member, admin, user, _ = accounts
    base = '/api/user-groups'
    uid = member['id']
    catalog = c.get(base + '/model-options').json()
    group = dict(name='Team', members=[uid], models=[LOCAL], revision=catalog['revision'])
    assert c.post(base, json={**group, 'models':['missing:one']}).status_code == 400
    assert not c.get(base).json()
    gid = c.post(base, json=group).json()['id']
    path = base + '/' + gid
    options = base + '/model-options?group_id=' + gid
    def read():
        return c.get(options).json()
    assert c.get(base).json()[0]['model_count'] == 1
    data = read()
    assert data['models'] == [LOCAL] and CLOUD in data['eligible']
    assert data['group']['members'] == [uid]
    c.cookies.set('session', user)
    assert c.get(options).status_code == 403
    assert c.put(path, json=group).status_code == 403
    assert c.get('/api/workspace').json()['models'] == [LOCAL]
    c.cookies.set('session', admin)
    assert c.put(path, json={'name':'new', 'members':[]}).is_success
    assert read()['models'] == [LOCAL]
    assert c.put(path, json={**group, 'revision':data['revision']}).status_code == 409
    assert read()['group']['members'] == []
    assert LOCAL in c.get(f'/api/users/{uid}/models').json()['eligible']
    rule(c, gid, mode='masked', models=[LOCAL], scope='group')
    assert c.put(path, json={**group, 'models':None,'revision':read()['revision']}).is_success
    assert read()['mode'] == 'masked' and read()['models'] is None
    other = auth.groups.save(owner['id'], GroupDraft(name='Other',members=[uid]))
    rule(c, other, models=[CLOUD], scope='group')
    rule(c, uid, models=[LOCAL, CLOUD])
    assert c.put(path, json={**group, 'revision':read()['revision']}).is_success
    assert c.get(f'/api/users/{uid}/models').json()['effective']['models'] == []
    assert c.delete(path, headers={'content-type':'application/json'}).is_success
    assert c.get(options).status_code == 404
    assert c.get(f'/api/users/{uid}/models').json()['effective']['models'] == [CLOUD]
