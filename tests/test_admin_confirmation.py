"""Administrative writes use the registered administrator's own key."""
import pytest
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.web.app import create_app
from test_admin_password_key import OLD_PASSWORD, register, use_session
from test_passkeys_api import ORIGIN, authentication
from test_user_admin_sharing import enroll


CONFIRM = '/api/admin/confirm'
HEADER = 'X-Aiagent-Admin-Ticket'


@pytest.fixture
def admin(platform):
    auth = Auth(platform.root)
    owner, session, codes = enroll(auth, 'owner')
    member, user_session, _ = enroll(auth, 'member')
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        use_session(client, session)
        settings = {'providers': {'office': dict(type='ollama', base_url='http://127.0.0.1:11434',
                                                 models=['alpha', 'beta'])}}
        assert client.put('/api/settings', json=settings).is_success
        signer = register(client, codes[0])
        yield client, member['id'], signer, codes, user_session, auth


def challenge(response):
    assert response.status_code == 428, response.text
    assert response.headers['X-Aiagent-Confirm'] == 'admin'
    assert response.headers['Cache-Control'] == 'no-store'
    item = response.json()['confirmation']
    assert item['username'] == 'owner'
    assert item['options']['userVerification'] == 'required'
    return item


def approve(c, key, item):
    proof = dict(binding=item['binding'], credential=authentication(key, item['options'], None))
    result = c.post(CONFIRM, json=proof)
    assert result.is_success, result.text
    assert result.headers['Cache-Control'] == 'no-store'
    assert c.post(CONFIRM, json=proof).status_code == 403
    return {HEADER: result.json()['ticket']}


def test_model_grant_precondition_and_one_time_approval(admin):
    c, uid, signer, _, member_session, _ = admin
    path = f'/api/users/{uid}/models'
    before = c.get(path).json()
    draft = {'models':['office:beta'], 'revision':before['revision']}
    item = challenge(c.put(path, json=draft))
    assert c.get(path).json()['models'] is None
    headers = approve(c, signer, item)
    assert c.put(path, json=draft, headers=headers).is_success
    assert c.put(path, json=draft, headers=headers).status_code == 403
    assert c.get(path).json()['models'] == ['office:beta']
    use_session(c, member_session)
    assert c.get(path).status_code == 403
    assert c.put(path, json=draft).status_code == 403
    assert c.get('/api/workspace').json()['model_policy']['models'] == ['office:beta']


@pytest.mark.parametrize('change', ['body', 'target', 'operation'])
def test_ticket_for_exact_request_only(admin, change):
    c, uid, signer, _, _, _ = admin
    path = f'/api/users/{uid}/budget'
    draft = {'ceiling':123456}
    before = c.get(path).json()
    headers = approve(c, signer, challenge(c.put(path, json=draft)))
    if change == 'body':
        result = c.put(path, json={'ceiling':999999}, headers=headers)
    elif change == 'target':
        other = next(row['id'] for row in c.get('/api/users').json() if row['username']=='owner')
        result = c.put(f'/api/users/{other}/budget', json=draft, headers=headers)
    else:
        result = c.post('/api/user-groups', json={'name':'test'}, headers=headers)
    assert result.status_code == 403
    assert c.put(path, json=draft, headers=headers).status_code == 403
    assert c.get(path).json() == before


def test_password_fallback_after_declined_key_and_no_password_in_challenges(admin):
    c, _, _, codes, _, auth = admin
    draft = {'username':'newbie', 'password':'temporary-user-password'}
    response = c.post('/api/users', json=draft)
    item = challenge(response)
    assert draft['password'] not in response.text
    assert draft['password'].encode() not in auth.db.read_bytes()
    assert c.post(CONFIRM, json={'binding':item['binding'], 'credential':{}}).status_code == 403
    assert all(row['username'] != 'newbie' for row in c.get('/api/users').json())
    invalid = c.post(CONFIRM, json={'binding':'bad', 'password':OLD_PASSWORD})
    assert invalid.status_code == 422 and OLD_PASSWORD not in invalid.text
    fallback = c.post(CONFIRM, json={'binding':item['binding'], 'password':OLD_PASSWORD, 'code':codes[1]})
    assert fallback.is_success
    assert c.post('/api/users', json=draft, headers={HEADER:fallback.json()['ticket']}).is_success
    assert all(secret not in fallback.text for secret in [OLD_PASSWORD, codes[1], draft['password']])


def test_other_admin_mutations_prompt_before_writing(admin):
    c, uid, _, _, _, _ = admin
    challenge(c.put('/api/model-center/policy', json={'scope':'user','target':uid,'mode':'normal','models':None}))
    challenge(c.request('DELETE', '/api/model-center/policy', json={'scope':'user','target':uid}))
    challenge(c.put('/api/settings', json={'providers':{'office':{'routing':{'alpha':{'enabled':True}}}}}))
    challenge(c.put('/api/settings', json={'providers':{}}))
    challenge(c.post('/api/providers/models/save', json={'ticket':'test'}))
    challenge(c.post('/api/notifications/smtp/test', json={}))
    challenge(c.request('DELETE', '/api/user-groups/' + 'a'*32, headers={'content-type':'application/json'}))
    challenge(c.request('DELETE', '/api/shared-agents/' + 'b'*32, headers={'content-type':'application/json'}))
    assert c.get('/api/model-center').json()['policies'] == []


def test_single_approval_for_group_and_models(admin):
    c, uid, signer, _, member_session, _ = admin
    path = '/api/user-groups'
    data = c.get(path + '/model-options').json()
    payload = dict(name='Legal', members=[uid], models=['office:alpha'], revision=data['revision'])
    ticket = approve(c, signer, challenge(c.post(path, json=payload)))
    assert not c.get(path).json()
    assert c.post(path, json=payload, headers=ticket).is_success
    assert c.post(path, json=payload, headers=ticket).status_code == 403
    assert next(u for u in c.get('/api/users').json() if u['id'] == uid)['active_sessions'] == 1
    use_session(c, member_session)
    assert c.get('/api/workspace').json()['models'] == ['office:alpha']
