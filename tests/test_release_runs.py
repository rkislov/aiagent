import json

import httpx
import pytest
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.releases import ReleaseStore
from superagent.web.app import create_app
from test_integrations import mock_http
from test_user_admin_sharing import enroll
from test_work_tools import connection


LAUNCH = {'name': '2.1', 'jira_project': 'APP', 'jira_version': '2.1',
          'redmine_project': 'product', 'redmine_version': '42'}


@pytest.mark.parametrize('edition,uncertain', [('cloud', False), ('server', False), ('cloud', True)])
def test_release_collects_both_sources_and_publishes_only_the_approved_draft(platform, monkeypatch, edition, uncertain):
    for service in ('jira', 'redmine', 'confluence'):
        connection(platform, service)
    platform.config.connections.confluence.edition = edition
    parented = not uncertain
    requests = []
    writes = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith('/search/jql'):
            assert request.method == 'GET'
            expected = '10001' if edition == 'cloud' else '"2.1"'
            assert f'statusCategory = Done AND fixVersion = {expected}' in request.url.params['jql']
            return httpx.Response(200, json={'issues': [{'id': '5', 'key': 'APP-5', 'fields': {
                'summary': 'Исправлена выгрузка', 'issuetype': {'name': 'Bug'},
            }}]})
        if request.url.path == '/issues.json':
            assert request.method == 'GET'
            assert request.url.params['project_id'] == 'product'
            assert request.url.params['status_id'] == 'closed'
            assert request.url.params['fixed_version_id'] == '42'
            return httpx.Response(200, json={'issues': [{'id': 64, 'subject': 'Добавлен отчёт'}], 'total_count': 1})
        if request.method == 'GET':
            if request.url.path in ('/wiki/api/v2/pages/12', '/rest/api/content/12'):
                return httpx.Response(200, json={'id': '12', 'title': 'Архив релизов', 'status': 'current',
                                               'version': {'number': 2}, 'spaceId': '7', 'space': {'key': 'TEAM'}})
            assert request.url.path == ('/wiki/api/v2/spaces/7' if edition == 'cloud' else '/rest/api/space/TEAM')
            return httpx.Response(200, json={'id': '7', 'key': 'TEAM', 'name': 'Публикации команды', 'status': 'current'})
        assert request.method == 'POST'
        assert request.url.path == ('/wiki/api/v2/pages' if edition == 'cloud' else '/rest/api/content')
        writes.append(json.loads(request.content))
        if uncertain:
            raise httpx.ReadTimeout('Result unavailable')
        return httpx.Response(201, json={'id': '202'})

    mock_http(monkeypatch, handler)
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as client:
        launch = {**LAUNCH, 'jira_version_id': '10001'} if edition == 'cloud' else LAUNCH
        start = client.post('/api/releases', json=launch)
        assert start.status_code == 202 and start.json()['step'] == 'jira'
        path = '/api/releases/' + start.json()['id']
        run = client.get(path).json()
        assert run['step'] == 'draft'
        assert run['sources'] == {'jira': {'count': 1, 'truncated': False}, 'redmine': {'count': 1, 'truncated': False}}
        assert 'browse/APP-5' in run['markdown'] and '/issues/64' in run['markdown']
        assert not writes

        draft = {'revision': run['revision'], 'title': 'Approved release', 'space': '7' if edition == 'cloud' else 'TEAM',
                 'markdown': run['markdown'] + '\n\n## Проверено\n\nПроверен экспорт.', 'parent_id': '12' if parented else ''}
        review = client.post(path + '/preview', json=draft)
        assert review.is_success, review.text
        preview = review.json()['review']
        assert review.json()['step'] == 'review'
        assert 'signature' not in preview and draft['space'] == preview['space']
        assert preview['space_details'] == {'name': 'Публикации команды', 'key': 'TEAM'}
        assert preview['parent_title'] == ('Архив релизов' if parented else '')
        assert not writes
        assert client.post(path + '/publish', json={'preview_id': preview['id'], 'approved': False}).status_code == 400
        assert client.post(path + '/publish', json={'preview_id': preview['id'], 'approved': 'true'}).status_code == 422
        edited = client.post(path + '/edit', json={'preview_id': preview['id']}).json()
        assert edited['step'] == 'draft' and edited['markdown'] == draft['markdown']
        assert client.post(path + '/preview', json=draft).status_code == 409
        assert client.post(path + '/publish', json={'preview_id': preview['id'], 'approved': True}).status_code == 409
        review = client.post(path + '/preview', json={**draft, 'revision': edited['revision']}).json()
        confirm = {'preview_id': review['review']['id'], 'approved': True}
        assert client.post(path + '/publish', json=confirm).json()['step'] == 'publishing'
        assert len(writes) == 1 and len(requests) == (9 if parented else 5)
        submitted = writes[0]
        assert submitted['title'] == draft['title']
        if edition == 'cloud':
            assert submitted.get('parentId', '') == draft['parent_id']
        else:
            assert submitted['ancestors'] == [{'id': '12'}]
        storage = submitted['body'] if edition == 'cloud' else submitted['body']['storage']
        assert all(text in storage['value'] for text in ('Проверен экспорт.', 'browse/APP-5', '/issues/64'))
        final = client.get(path).json()
        if uncertain:
            assert final['step'] == 'verify_publication'
            assert client.post(path + '/publish', json=confirm).status_code == 409
        else:
            assert final['step'] == 'published'
            repeat = client.post(path + '/publish', json=confirm).json()
            assert repeat['result']['url'] == final['result']['url']
            assert final['result']['id'] == '202'
        assert len(writes) == 1
        assert client.get('/api/releases').json()['runs'][0]['step'] == final['step']


def test_release_runs_and_previews_are_isolated_by_user(platform):
    auth = Auth(platform.root)
    owner, owner_session, _ = enroll(auth, 'release_owner')
    _, outsider_session, _ = enroll(auth, 'release_outsider')
    store = ReleaseStore(auth.service(owner).root)
    run = store.create(LAUNCH)
    store.change(run, step='review', review={'id': 'a' * 32, 'server': 'https://service.example', 'space': '7', 'parent_id': ''})
    path = '/api/releases/' + run['id']
    with TestClient(create_app(platform), base_url='https://localhost') as client:
        assert client.get(path).status_code == 401
        assert client.get('/api/releases/options/jira').status_code == 401
        assert client.get('/api/releases/options/confluence/pages', params={'space': '7'}).status_code == 401
        client.cookies.set('session', outsider_session, domain='localhost.local')
        assert client.get('/api/releases').json()['runs'] == []
        assert client.get(path).status_code == 404
        assert client.post(path + '/publish', json={'preview_id': 'a' * 32, 'approved': True}).status_code == 404
        client.cookies.set('session', owner_session, domain='localhost.local')
        assert client.get(path).json()['review']['id'] == 'a' * 32
