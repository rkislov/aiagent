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
