import base64

import httpx
import pytest
from fastapi.testclient import TestClient

from superagent.web.app import create_app
from test_integrations import mock_http
from test_work_tools import connection


@pytest.mark.parametrize('edition', ['cloud', 'server'])
def test_release_catalogs_use_project_versions_and_configured_connection(platform, monkeypatch, edition):
    for service in ('jira', 'redmine', 'confluence'):
        cfg = connection(platform, service)
        cfg.url = f'https://{service}.example'
    platform.config.connections.jira.edition = edition
    platform.config.connections.confluence.edition = edition

    def handler(request):
        assert request.method == 'GET'
        assert request.headers['Authorization'] == 'Basic ' + base64.b64encode(b'reader:private-token').decode()
        host, path, params = request.url.host, request.url.path, request.url.params
        if host == 'jira.example':
            projects = [{'id': '11', 'key': 'APP', 'name': 'Приложение'}]
            versions = [{'id': '10001', 'name': '2.1'}]
            if edition == 'server':
                assert path in ('/rest/api/2/project', '/rest/api/2/project/APP/versions')
                return httpx.Response(200, json=versions if path.endswith('/versions') else projects)
            if path.endswith('/version'):
                assert path == '/rest/api/3/project/APP/version'
                return httpx.Response(200, json={'values': versions, 'isLast': True})
            assert path == '/rest/api/3/project/search'
            if params['startAt'] == '0':
                return httpx.Response(200, json={'values': projects, 'isLast': False})
            assert params['startAt'] == '1'
            return httpx.Response(200, json={'values': [{'id': '12', 'key': 'WEB', 'name': 'Сайт'}], 'isLast': True})
        if host == 'redmine.example':
            if path.endswith('/versions.json'):
                assert path == '/projects/product/versions.json'
                return httpx.Response(200, json={'versions': [{'id': 42, 'name': 'Поставка 2.1'}]})
            assert path == '/projects.json'
            if params['offset'] == '0':
                return httpx.Response(200, json={'projects': [{'id': 4, 'identifier': 'product', 'name': 'Продукт'}], 'total_count': 2})
            assert params['offset'] == '1'
            return httpx.Response(200, json={'projects': [{'id': 5, 'identifier': 'wiki', 'name': 'База'}], 'total_count': 2})

        assert host == 'confluence.example'
        if edition == 'cloud':
            assert path == '/wiki/api/v2/spaces'
            first = not params.get('cursor')
            if not first:
                assert params['cursor'] == 'opaque+value'
            next_link = 'https://other.example/irrelevant?cursor=opaque%2Bvalue' if first else ''
        else:
            assert path == '/rest/api/space'
            first = params['start'] == '0'
            next_link = '/rest/api/space?start=1' if first else ''
        item = {'id': '7', 'key': 'TEAM', 'name': 'Документация'} if first else {'id': '8', 'key': 'OPS', 'name': 'Эксплуатация'}
        return httpx.Response(200, json={'results': [item], '_links': {'next': next_link}})

    mock_http(monkeypatch, handler)
    root = '/api/releases/options/'
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as client:
        jira = client.get(root + 'jira').json()
        assert jira['options'][0]['value'] == 'APP'
        if edition == 'cloud':
            assert client.get(root + 'jira', params={'cursor': jira['next_cursor']}).json()['options'][0]['value'] == 'WEB'
        assert client.get(root + 'jira', params={'project': 'APP'}).json()['options'][0]['value'] == '10001'
        redmine = client.get(root + 'redmine').json()
        assert redmine['options'][0]['name'] == 'Продукт'
        assert client.get(root + 'redmine', params={'cursor': redmine['next_cursor']}).json()['options'][0]['value'] == 'wiki'
        assert client.get(root + 'redmine', params={'project': 'product'}).json()['options'][0]['value'] == '42'
        spaces = client.get(root + 'confluence')
        assert spaces.headers['Cache-Control'] == 'private, no-store'
        assert spaces.json()['options'][0]['value'] == ('7' if edition == 'cloud' else 'TEAM')
        next_page = client.get(root + 'confluence', params={'cursor': spaces.json()['next_cursor']}).json()
        assert next_page['options'][0]['name'] == 'Эксплуатация'
        assert next_page['next_cursor'] == ''
        assert client.get(root + 'jira', params={'project': '../other'}).status_code == 400


@pytest.mark.parametrize('edition,space', [('cloud', '7'), ('server', 'TEAM')])
def test_parent_page_options_are_paginated_inside_the_chosen_space(platform, monkeypatch, edition, space):
    cfg = connection(platform, 'confluence', edition=edition)
    cfg.url = 'https://service.example/confluence' if edition == 'server' else 'https://service.example/wiki'
    requests = []

    def handler(request):
        requests.append(request)
        assert request.method == 'GET' and request.url.host == 'service.example'
        if edition == 'cloud':
            assert request.url.path == '/wiki/api/v2/spaces/7/pages'
            assert request.url.params['status'] == 'current'
            if request.url.params.get('cursor') == 'after':
                return httpx.Response(200, json={'results': [{'id': 14, 'title': 'Новые релизы'}]})
            paging = {'_links': {'next': 'https://other.example/wiki/api/v2/spaces/9/pages?cursor=after'}}
        else:
            assert request.url.path == '/confluence/rest/api/space/TEAM/content/page'
            assert request.url.params['depth'] == 'all'
            if request.url.params['start'] == '50':
                return httpx.Response(200, json={'results': [{'id': 14, 'title': 'Новые релизы'}]})
            assert request.url.params['start'] == '0'
            paging = {'next': '/rest/api/space/TEAM/content/page?start=50'}
        return httpx.Response(200, json={**paging, 'results': [{'id': 12, 'title': 'Релизы', 'status': 'current'},
                                                            {'id': 13, 'title': 'Архив', 'status': 'archived'}]})

    mock_http(monkeypatch, handler)
    route = '/api/releases/options/confluence/pages'
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as client:
        result = client.get(route, params={'space': space})
        assert result.headers['Cache-Control'] == 'private, no-store'
        first = result.json()
        assert [(option['value'], option['name']) for option in first['options']] == [('12', 'Релизы')]
        second = client.get(route, params={'space': space, 'cursor': first['next_cursor']}).json()
        assert [(option['value'], option['name']) for option in second['options']] == [('14', 'Новые релизы')]
        assert second['next_cursor'] == ''
        assert client.get(route, params={'space': '..'}).status_code == 400
        assert len(requests) == 2


@pytest.mark.parametrize('edition,space', [('cloud', '7'), ('server', 'TEAM')])
def test_parent_page_search_queries_titles_across_the_chosen_space(platform, monkeypatch, edition, space):
    cfg = connection(platform, 'confluence', edition=edition)
    cfg.url = 'https://service.example/confluence' if edition == 'server' else 'https://service.example/wiki'
    searches = []

    def handler(request):
        assert request.method == 'GET' and request.url.host == 'service.example'
        if request.url.path == '/wiki/api/v2/spaces/7':
            assert edition == 'cloud'
            return httpx.Response(200, json={'id': '7', 'key': 'TEAM', 'status': 'current'})
        assert request.url.path == ('/wiki' if edition == 'cloud' else '/confluence') + '/rest/api/search'
        searches.append(request)
        params = request.url.params
        assert params['cql'] == 'type = page AND space = "TEAM" AND title ~ "архив*" AND title ~ "рел*"'
        if (edition == 'cloud' and params.get('cursor') == 'after') or (edition == 'server' and params['start'] == '50'):
            return httpx.Response(200, json={'results': [{'content': {'id': '21', 'title': 'Архив релизов за ноябрь'}}]})
        next_query = 'cursor=after' if edition == 'cloud' else 'start=50'
        return httpx.Response(200, json={
            'results': [{'content': {'id': '20', 'title': 'Архив релизов', 'type': 'page'}},
                        {'content': {'id': '22', 'title': 'Старый архив релизов', 'status': 'archived'}}],
            '_links': {'next': 'https://other.example/search?' + next_query},
        })

    mock_http(monkeypatch, handler)
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as client:
        url = '/api/releases/options/confluence/pages'
        params = {'space': space, 'q': 'Архив рел'}
        first = client.get(url, params=params).json()
        assert [(option['value'], option['name']) for option in first['options']] == [('20', 'Архив релизов')]
        second = client.get(url, params={**params, 'cursor': first['next_cursor']}).json()
        assert [option['value'] for option in second['options']] == ['21']
        assert second['next_cursor'] == ''
        assert client.get(url, params={'space': space, 'q': '*?'}).json() == {'options': [], 'next_cursor': ''}
        assert len(searches) == 2


@pytest.mark.parametrize('edition', ['cloud', 'server'])
def test_search_release_projects_versions_and_spaces(platform, monkeypatch, edition):
    for service in ('jira', 'redmine', 'confluence'):
        cfg = connection(platform, service)
        cfg.url = 'https://' + service + '.example'
    platform.config.connections.jira.edition = edition
    platform.config.connections.confluence.edition = edition

    def handler(request):
        assert request.method == 'GET'
        host, path, params = request.url.host, request.url.path, request.url.params
        if host == 'jira.example':
            if edition == 'cloud':
                if path == '/rest/api/3/project/search':
                    assert params['query'] == 'архив'
                    rows = [{'id': '11', 'key': 'APP', 'name': 'Архив проектов'}]
                else:
                    assert path == '/rest/api/3/project/APP/version' and params['query'] == 'зим'
                    rows = [{'id': '10001', 'name': 'Зимняя версия'}]
                return httpx.Response(200, json={'values': rows, 'isLast': True})
            assert 'query' not in params
            if path == '/rest/api/2/project':
                rows = [{'id': '11', 'key': 'APP', 'name': 'Архив проектов'}, {'id': '12', 'key': 'WEB', 'name': 'Сайт'}]
            else:
                assert path == '/rest/api/2/project/APP/versions'
                rows = [{'id': '10001', 'name': 'Зимняя версия'}, {'id': '10002', 'name': 'Весенняя версия'}]
            return httpx.Response(200, json=rows)
        if host == 'redmine.example':
            if path == '/projects/product/versions.json':
                return httpx.Response(200, json={'versions': [{'id': 42, 'name': 'Зимняя версия'}, {'id': 43, 'name': 'Весенняя'}]})
            assert path == '/projects.json'
            project = {'id': 1, 'identifier': 'site', 'name': 'Сайт'} if params['offset'] == '0' else {'id': 2, 'identifier': 'product', 'name': 'Архив продукта'}
            return httpx.Response(200, json={'projects': [project], 'total_count': 2})
        assert host == 'confluence.example'
        assert path == ('/wiki/api/v2/spaces' if edition == 'cloud' else '/rest/api/space')
        return httpx.Response(200, json={'results': [{'id': '7', 'key': 'TEAM', 'name': 'Архив релизов'},
                                                    {'id': '8', 'key': 'WIKI', 'name': 'База знаний'}]})

    mock_http(monkeypatch, handler)
    base = '/api/releases/options/'
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as client:
        for source, params, value in [
            ('jira', {'q': 'архив'}, 'APP'), ('jira', {'q': 'зим', 'project': 'APP'}, '10001'),
            ('redmine', {'q': 'ЗИмняя', 'project': 'product'}, '42'),
            ('confluence', {'q': 'архив'}, '7' if edition == 'cloud' else 'TEAM'),
        ]:
            result = client.get(base + source, params=params).json()
            assert [item['value'] for item in result['options']] == [value]
        params = {'q': 'Архив'}
        first = client.get(base + 'redmine', params=params).json()
        assert first == {'options': [], 'next_cursor': '1'}
        second = client.get(base + 'redmine', params={**params, 'cursor': first['next_cursor']}).json()
        assert [item['value'] for item in second['options']] == ['product']
        assert second['next_cursor'] == ''
