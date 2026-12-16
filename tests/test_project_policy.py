"""Reusing an old conversation must preserve its present project restrictions."""
import json

import httpx
import pytest

from superagent.auth import Auth
from test_background_jobs import launch, result, web
from test_providers import sse, transport
from test_user_admin_sharing import enroll

POLICY = '/api/model-center/policy'
SUMMARY = '/api/dialog-history/summary'
ATTACH = '/api/dialog-history/attach'
REUSE = '/api/reuse-answer'


@pytest.fixture
def history(platform, monkeypatch):
    _, admin, _ = enroll(Auth(platform.root), 'owner')
    calls = []

    def handle(request):
        body = json.loads(request.content)
        calls.append(body['model'])
        return httpx.Response(200, text=sse([{'choices': [{'delta': {'content': '{"text":"Готово"}'}}]}]))

    with web(platform, authenticated=True) as client:
        transport(monkeypatch, handle)
        client.cookies.set('session', admin)
        endpoint = dict(type='openai', base_url='https://test.invalid/v1', api_key='key',
                        models=['allowed', 'other'], routing={'allowed': {'trusted': True}})
        assert client.put('/api/settings', json={'providers': {'corp': endpoint}}).is_success
        project = client.post('/api/projects', json={'title': 'Проект'}).json()
        run = launch(client, model='corp:allowed', message='Закрытое обсуждение', project_id=project['id'],
                     project_revision=project['revision'])
        answer = result(client, run)['events'][-1]
        assert answer['type'] == 'done' and calls == ['allowed']
        calls.clear()
        source = dict(session_id=run['session_id'], message_id=answer['message_id'])
        yield client, project['id'], source, calls


@pytest.mark.parametrize('mode', ['normal', 'masked', 'local'])
def test_history_checks_source_project_policy_before_sending_text(history, mode):
    client, project_id, source, calls = history
    grant = dict(scope='project', target=project_id, mode=mode, models=['corp:allowed'])
    assert client.put(POLICY, json=grant).is_success
    for path, extra in ((SUMMARY, {}), (REUSE, {'kind': 'rule'})):
        rejected = client.post(path, json={**source, **extra, 'model': 'corp:other'})
        assert rejected.status_code == 403 and 'Закрытое обсуждение' not in rejected.text
        assert calls == []
        reply = client.post(path, json={**source, **extra, 'model': 'corp:allowed'})
        if mode == 'normal':
            assert reply.is_success and calls == ['allowed']
            calls.clear()
        else:
            assert reply.status_code == 403 and calls == []
    attach = dict(session_id=source['session_id'], new_session_id='a' * 32, summary='Краткая сводка')
    assert client.post(ATTACH, json=attach).status_code == 403
    assert all(row['id'] != attach['new_session_id'] for row in client.get('/api/conversations').json())


def test_attach_is_available_when_the_destination_has_the_same_rules(history):
    client, project_id, source, _ = history
    grant = dict(mode='normal', models=['corp:allowed'])
    assert client.put(POLICY, json=dict(grant, scope='project', target=project_id)).is_success
    assert client.put(POLICY, json=dict(grant, scope='all', target='all')).is_success
    attach = dict(session_id=source['session_id'], new_session_id='b' * 32, summary='Краткая сводка')
    assert client.post(ATTACH, json=attach).status_code == 201
