"""Public repository inspection never runs code or grants web access by itself."""
import base64

import httpx
import pytest
from fastapi.testclient import TestClient

from superagent.core.chat_connections import agent_tool_names
from superagent.core.studio_permissions import studio_permissions
from superagent.gateway.agent_templates import software_developer
from superagent.integrations.catalog import EXAMPLES
from superagent.integrations.git_repository import git_repository
from superagent.web.app import create_app
from test_runner import Scripted, call


SHA = 'a' * 40
PROJECT = 'https://github.com/org/sample'
ARGS = dict(EXAMPLES['git_repository'], url=PROJECT)


def fake_api(monkeypatch, handler):
    # Patch the synchronous transport, preserving all URL building and HTTP options.
    seen = []

    def request(self, req):
        assert req.method == 'GET'
        assert 'authorization' not in req.headers and 'private-token' not in req.headers
        assert req.url.scheme == 'https' and req.url.host in ('api.github.com', 'gitlab.com')
        seen.append(req.url)
        return handler(req.url)

    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', request)
    return seen


def encoded(data):
    return {'size': len(data), 'encoding': 'base64', 'content': base64.encodebytes(data).decode()}


def test_github_overview_pins_files_and_commits(platform, monkeypatch):
    def respond(url):
        root = '/repos/org/sample/'
        if url.path == root + 'commits':
            assert url.params['sha'] == 'feat/readme'
            return httpx.Response(200, json=[{'sha': SHA, 'commit': {'message': 'Fix\nDetails'}}])
        assert url.params.get('ref') == SHA
        if url.path == root + 'contents':
            return httpx.Response(200, json=[{'type': 'file', 'name': 'README.md'},
                                             {'type': 'dir', 'name': 'src'}])
        assert url.path == root + 'contents/README.md'
        return httpx.Response(200, json=encoded(b'# Readme\nDo not execute this.'))

    seen = fake_api(monkeypatch, respond)
    overview = platform.runner.builtins.run('git_repository', dict(ARGS, url=PROJECT + '.git', ref='feat/readme'))
    assert len(seen) == 3 and overview['untrusted']
    assert overview['commits'][0]['title'] == 'Fix'
    assert overview['entries'][1] == {'type': 'dir', 'name': 'src'}
    assert overview['readme']['url'] == f'{PROJECT}/blob/{SHA}/README.md#L1'
    assert overview['readme']['text'].endswith('Do not execute this.')


def test_gitlab_nested_group_tree_file_history_and_diff(monkeypatch):
    project = 'https://gitlab.com/lab/org/sample'
    content = ('строка\n' * 3000).encode()

    def respond(url):
        prefix = b'/api/v4/projects/lab%2Forg%2Fsample/repository/'
        assert url.raw_path.startswith(prefix)
        if url.path.endswith('/tree'):
            assert url.params['path'] == 'src' and url.params['ref'] == SHA
            return httpx.Response(200, json=[{'type': 'blob', 'name': 'Пример a.md'}])
        if url.path.endswith('/commits'):
            assert url.params['path'] == 'src/Пример a.md' and url.params['ref_name'] == SHA
            return httpx.Response(200, json=[{'id': SHA, 'message': 'docs', 'committed_date': '2026-01-01'}])
        if url.path.endswith('/diff'):
            assert url.path.endswith('/commits/' + SHA + '/diff')
            return httpx.Response(200, json=[{'old_path': 'a', 'new_path': 'b', 'diff': '+abc'}])
        assert b'/files/src%2F' in url.raw_path and b'%20a.md' in url.raw_path
        return httpx.Response(200, json=encoded(content))

    fake_api(monkeypatch, respond)
    scope = dict(url=project, ref=SHA, page=1, path='src')
    tree = git_repository(action='tree', **scope)
    assert tree['entries'] == [dict(type='file', name='Пример a.md')]
    scope['path'] += '/Пример a.md'
    page1 = git_repository(action='file', **scope)
    page2 = git_repository(action='file', **dict(scope, page=page1['next_page']))
    assert page2['next_page'] is None and not page2['truncated']
    assert page1['text'] + page2['text'] == content.decode()
    assert page2['first_line'] == page1['text'].count('\n') + 1
    assert '/-/blob/' + SHA in page2['url']
    log = git_repository(action='commits', **scope)
    assert log['commits'][0]['url'] == project + '/-/commit/' + SHA
    diff = git_repository(action='diff', **dict(scope, path=''))
    assert diff['files'] == [dict(path='b', previous_path='a', patch='+abc', truncated=False)]


@pytest.mark.parametrize('bad', [
    {'url': 'https://example.org/org/repo'}, {'url': 'https://github.com.example.org/org/repo'},
    {'url': 'http://github.com/org/repo'}, {'url': 'file:///tmp/project'},
    {'url': 'https://user:token@github.com/org/repo'}, {'url': PROJECT + '?private_token=secret'},
    {'url': 'https://gitlab.com/g/../repo'}, {'url': 'https://gitlab.com/a/%2e%2e/project'},
    {'url': PROJECT + '/issues'}, {'action': 'push'}, {'path': '/tmp/file'}, {'path': 'src/../file'},
    {'path': 'src/\\x'}, {'ref': '../master'}, {'page': 0}, {'action': 'file', 'path': ''},
])
def test_bad_arguments_are_rejected_before_io(monkeypatch, bad):
    seen = fake_api(monkeypatch, lambda _: pytest.fail('must not fetch'))
    with pytest.raises(ValueError):
        git_repository(**dict(ARGS, **bad))
    assert not seen


@pytest.mark.parametrize('code,headers,reason', [
    (302, {'location': 'https://example.com/'}, '302'), (404, {}, 'публичные'),
    (403, {'x-ratelimit-remaining': '0'}, 'лимит'), (429, {}, 'лимит'), (200, {}, 'неожиданные'),
])
def test_http_errors_do_not_echo_response_or_follow_redirects(monkeypatch, code, headers, reason):
    seen = fake_api(monkeypatch, lambda _: httpx.Response(code, headers=headers, text='upstream data'))
    with pytest.raises(ValueError, match=reason) as error:
        git_repository(**ARGS)
    assert len(seen) == 1 and 'upstream data' not in str(error.value)


def test_limit_large_binary_and_missing_readme(monkeypatch):
    def response(url):
        if url.path.endswith('/commits'):
            return httpx.Response(200, json=[{'sha': SHA, 'commit': {'message': 'test'}}])
        if url.path.endswith('/contents'):
            return httpx.Response(200, json=[{'name': 'readme.md', 'type': 'file'}])
        if url.path.endswith('/huge'):
            return httpx.Response(200, json={'size': 1_048_577, 'encoding': 'none'})
        return httpx.Response(200, json=encoded(b'\x00\x01'))

    fake_api(monkeypatch, response)
    result = git_repository(**ARGS)
    assert result['entries'] and 'warning' in result and 'readme' not in result
    for path in ('huge', 'binary'):
        with pytest.raises(ValueError, match='МиБ'):
            git_repository(**dict(ARGS, action='file', path=path, ref=SHA))


def test_github_partial_diff(monkeypatch):
    fake_api(monkeypatch, lambda _: httpx.Response(200, json={'files': [
        {'filename': 'main.py', 'patch': 'a' * 5000}, {'filename': 'logo.jpg'}]}))
    diff = git_repository(**dict(ARGS, action='diff', ref=SHA))
    assert len(diff['files'][0]['patch']) == 1500 and diff['truncated']
    assert diff['files'][1]['truncated'] and not diff['files'][1]['patch']


def test_tool_discoverable_without_implicitly_enabling_web(platform, monkeypatch):
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as web:
        starter = next(g for g in web.get('/api/workspace').json()['starter_guides']
                       if g['name'] == 'starter:git-repository')
        assert 'Git' in starter['title']
        assert 'git_repository' in web.get('/api/chat/guides/' + starter['name']).json()['instructions']
    developer = software_developer()
    assert 'git_repository' in developer.skills
    permission, = studio_permissions(platform.registry, developer)
    assert permission['approval'] == 'conditional' and 'Git' in permission['title']
    for options in [dict(web_enabled=False), dict(web_enabled=True, word_file='doc'), dict(web_enabled=True, code_mode='review')]:
        assert 'git_repository' not in agent_tool_names(developer, platform.config, **options)[0]


@pytest.mark.parametrize('enabled,required,status', [(True, False, 'ok'), (False, False, 'error'), (True, True, 'denied')])
def test_existing_agent_and_ordinary_chat_enforce_web_permissions(platform, monkeypatch, enabled, required, status):
    calls = []
    monkeypatch.setattr('superagent.integrations.git_repository.git_repository',
                        lambda **p: calls.append(p) or {'repository': PROJECT, 'untrusted': True})
    attached = None
    if required:
        attached = 'office_assistant'
        platform.registry.agents[attached].skills.append('git_repository')
        platform.registry.agents[attached].confirmation_required.append('git_repository')
    model = Scripted([call('git_repository', ARGS), {'role': 'assistant', 'content': 'ok'}])
    events = list(platform.runner.run_conversation('Изучи ' + PROJECT, 'demo:office', attached_agent=attached,
                                                   web_enabled=enabled, provider=model, confirm=lambda _: False))
    result = next(e for e in events if e['type'] == 'skill_result')
    assert result['status'] == status
    assert calls == ([ARGS] if status == 'ok' else [])
    assert any(e['type'] == 'confirmation' for e in events) == required
