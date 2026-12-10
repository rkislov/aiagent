from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
import httpx

from superagent.integrations import cloud_sources
from superagent.web import google_cloud
from superagent.web.app import create_app


def test_cloud_source_names_and_configuration_do_not_expose_secrets(platform, monkeypatch):
    seen = []

    def imap(self, config, payload):
        seen.append((config.host, payload['folder'], config.port))
        return {'messages': []}

    monkeypatch.setattr('superagent.integrations.hub.Hub.imap_read', imap)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        root = '/api/connections/settings'
        assert set(cloud_sources.SOURCES) <= client.get(root).json()['connections'].keys()
        for name in ('gmail', 'yandex_mail', 'mailru_mail'):
            response = client.put(root + '/' + name, json={'enabled': True, 'username': 'person@example.test',
                                  'password': 'app-password', 'host': 'untrusted.example.test'})
            assert response.is_success and response.json()['password_present']
            assert 'app-password' not in response.text
            assert client.post(root + '/' + name + '/check', json={}).is_success
        assert seen == [(host, 'INBOX', 993) for host in ('imap.gmail.com', 'imap.yandex.ru', 'imap.mail.ru')]
        assert {'gmail_read', 'yandex_mail_read', 'mailru_mail_read'} <= {
            tool for row in client.get('/api/workspace').json()['chat_connections'] if row['enabled'] for tool in row['tools']
        }


def test_google_oauth_roundtrip_uses_pkce_and_persists_only_private_refresh_token(platform, monkeypatch):
    def token(request):
        form = parse_qs(request.content.decode())
        assert form['grant_type'] == ['authorization_code']
        assert form['code'] == ['test-code'] and form['code_verifier']
        assert request.url == cloud_sources.GOOGLE_TOKEN_URL
        return httpx.Response(200, json={'refresh_token': 'private-refresh', 'scope': google_cloud.GOOGLE_SCOPES['google_drive']})

    monkeypatch.setattr(google_cloud, 'httpx', SimpleNamespace(
        Client=lambda **kw: httpx.Client(transport=httpx.MockTransport(token), **kw), HTTPError=httpx.HTTPError,
    ))
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        assert client.put('/api/connections/settings/google_drive', json={'client_id': 'example-client', 'client_secret': 'private-client'}).is_success
        auth = client.post('/api/cloud-services/google/google_drive/authorize', json={}).json()
        query = parse_qs(urlsplit(auth['url']).query)
        assert query['code_challenge_method'] == ['S256'] and query['access_type'] == ['offline']
        state = query['state'][0]
        redirect = client.get('/google-workspace/callback', params={'code': 'test-code', 'state': state}, follow_redirects=False)
        assert redirect.status_code == 303 and redirect.headers['Location'].startswith('/?cloud=google#')
        answer = client.post('/api/cloud-services/google/complete', json={'code': 'test-code', 'state': state})
        assert answer.is_success and answer.json()['settings']['enabled']
        assert 'private-refresh' not in answer.text and 'private-client' not in answer.text
        assert platform.config.connections.google_drive.key() == 'private-refresh'
        assert not platform.config.connections.google_calendar.enabled
        assert client.post('/api/cloud-services/google/complete', json={'code': 'test-code', 'state': state}).status_code == 400


def test_webdav_lists_and_imports_files_only_from_configured_host(platform, monkeypatch):
    from superagent.gateway.config import PasswordConnection

    platform.config.connections.yandex_disk = PasswordConnection(enabled=True, username='owner', password='app-key')
    seen = []
    def transport(request):
        seen.append((request.method, request.url.host))
        if request.method == 'PROPFIND':
            return httpx.Response(207, text='''<multistatus xmlns="DAV:">
              <response><href>/</href></response>
              <response><href>/Report.txt</href><propstat><prop><resourcetype/></prop></propstat></response>
              <response><href>https://unrelated.example/Ignore.txt</href></response>
            </multistatus>''')
        return httpx.Response(200, content=b'Test file')

    monkeypatch.setattr(cloud_sources, 'httpx', SimpleNamespace(
        Client=lambda **kw: httpx.Client(transport=httpx.MockTransport(transport), **kw), BasicAuth=httpx.BasicAuth,
    ))
    result = platform.runner.builtins.run('yandex_disk_list', {'path': '', 'limit': 10})
    assert [row['path'] for row in result['files']] == ['/Report.txt']
    saved = platform.runner.builtins.run('yandex_disk_import', {'path': '/Report.txt'})['file']
    assert saved['name'] == 'Report.txt' and saved['source'] == 'Яндекс Диск'
    assert seen == [('PROPFIND', 'webdav.yandex.ru'), ('GET', 'webdav.yandex.ru')]
