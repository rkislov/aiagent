from datetime import datetime
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree

from fastapi.testclient import TestClient
import httpx
import pytest

from superagent.core.chat_connections import inbox_call, tools_for
from superagent.gateway.config import ExchangeOnlineConfig, ExchangeServerConfig
from superagent.integrations import exchange, exchange_ews
from superagent.web.app import create_app


CLIENT_ID = '12345678-9abc-4def-8012-3456789abcde'
ONLINE_SETTINGS = '/api/connections/settings/exchange_online'


def test_microsoft_exchange_sign_in_read_scopes_and_check(platform, monkeypatch):
    def transport(request):
        if request.url.host == 'login.microsoftonline.com':
            fields = parse_qs(request.content.decode())
            assert fields['client_secret'] == ['test-client-secret']
            assert fields['scope'][0] == exchange.SCOPE
            if fields['grant_type'] == ['authorization_code']:
                assert fields['code_verifier'] and fields['code'] == ['test-code']
                assert fields['redirect_uri'] == ['http://localhost/exchange/callback']
            else:
                assert fields['refresh_token'] == ['test-refresh-token']
            return httpx.Response(200, json={'access_token': 'test-access-token', 'scope': exchange.SCOPE,
                                            'refresh_token': 'test-refresh-token', 'expires_in': 3600})
        assert request.url.host == 'graph.microsoft.com'
        assert request.headers['Authorization'] == 'Bearer test-access-token'
        assert request.method == 'GET'
        if request.url.path.endswith('/contacts'):
            assert request.url.params['$skip'] == '0'
            return httpx.Response(403, json={'error': {'message': 'sensitive upstream message'}})
        if request.url.path.endswith('/calendarView'):
            assert datetime.fromisoformat(request.url.params['startDateTime']).utcoffset().total_seconds() == 0
        return httpx.Response(200, json={'value': [{'id': 'private-record'}]})

    factory = lambda **kwargs: httpx.Client(transport=httpx.MockTransport(transport), **kwargs)
    monkeypatch.setattr(exchange, 'httpx', SimpleNamespace(Client=factory))
    monkeypatch.setattr('superagent.web.exchange.httpx', SimpleNamespace(Client=factory, RequestError=httpx.RequestError))
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        saved = client.put(ONLINE_SETTINGS, json={'client_id': CLIENT_ID, 'client_secret': 'test-client-secret'})
        assert saved.is_success and saved.json()['client_secret_present']
        assert 'test-client-secret' not in saved.text
        authorize = client.post('/api/exchange/authorize', json={}, headers={'Cookie': 'session=start-browser'}).json()
        query = parse_qs(urlsplit(authorize['url']).query)
        assert query['code_challenge_method'] == ['S256'] and query['response_mode'] == ['fragment']
        callback = client.get('/exchange/callback', follow_redirects=False)
        assert callback.headers['Location'] == '/?cloud=exchange'
        draft = {'code': 'test-code', 'state': query['state'][0]}
        assert client.post('/api/exchange/complete', json=draft, headers={'Cookie': 'session=other-browser'}).status_code == 400
        complete = client.post('/api/exchange/complete', json=draft, headers={'Cookie': 'session=start-browser'})
        assert complete.is_success and complete.json()['enabled'], complete.text
        assert 'test-refresh-token' not in complete.text
        assert client.post('/api/exchange/complete', json=draft, headers={'Cookie': 'session=start-browser'}).status_code == 400
        result = client.post('/api/exchange/exchange_online/check', json={})
        assert result.is_success
        assert result.json()['checks']['inbox']['ok'] and result.json()['checks']['calendar']['ok']
        assert not result.json()['checks']['contacts']['ok'] and '403' in result.text
        assert 'private-record' not in result.text and 'sensitive upstream' not in result.text
        available = client.get('/api/workspace').json()['chat_connections']
        online = next(item for item in available if item['id'] == 'exchange_online')
        assert online['enabled'] and online['inbox'] and len(online['tools']) == 5
        reset = client.put(ONLINE_SETTINGS, json={'tenant_id': 'abcdef01-2345-4678-9012-abcdef012345'})
        assert reset.json()['enabled'] is False and reset.json()['refresh_token_present'] is False


def test_graph_refresh_rotation_is_local_and_tools_page_contacts(platform, monkeypatch):
    refreshes = []
    config = ExchangeOnlineConfig(enabled=True, client_id=CLIENT_ID, client_secret='secret', refresh_token='original')
    platform.config.connections.exchange_online = config

    def transport(request):
        if request.url.host == 'login.microsoftonline.com':
            token = parse_qs(request.content.decode())['refresh_token'][0]
            refreshes.append(token)
            return httpx.Response(200, json={'access_token': 'access', 'scope': exchange.SCOPE,
                                             'refresh_token': token + '-rotated', 'expires_in': 0})
        if request.url.path.endswith('/id='):
            assert request.headers['Prefer'] == 'outlook.body-content-type="text"'
            return httpx.Response(200, json={'id': 'id=', 'body': {'content': 'One message'}})
        assert request.url.path.endswith('/contacts') and request.url.params['$skip'] == '10'
        return httpx.Response(200, json={'value': [{'id': 'c1', 'displayName': 'Contact'}], '@odata.nextLink': 'https://other.invalid'})

    monkeypatch.setattr(exchange, 'httpx', SimpleNamespace(
        Client=lambda **kwargs: httpx.Client(transport=httpx.MockTransport(transport), **kwargs),
    ))
    results = platform.runner.builtins.run('exchange_online_contacts', {'limit': 1, 'offset': 10})
    assert results['contacts'][0]['displayName'] == 'Contact' and results['next_offset'] == 11
    results = platform.runner.builtins.run('exchange_online_message', {'message_id': 'id='})
    assert results['message']['body'] == 'One message'
    assert refreshes == ['original', 'original-rotated']
    cache = platform.root / 'exchange-online-token.json'
    assert cache.stat().st_mode & 0o777 == 0o600
    assert json.loads(cache.read_text())['refresh_token'] == 'original-rotated-rotated'
    assert inbox_call(platform.config, tools_for(platform.config, ['exchange_online'])) == (
        'exchange_online_inbox', {'unread': False, 'limit': 10},
    )


def test_ews_exchange_real_request_shapes_and_separate_access_checks(platform, monkeypatch):
    payloads = {
        'inbox': '<t:Items><t:Message><t:ItemId Id="m1"/><t:Subject>Mail</t:Subject></t:Message></t:Items>',
        'calendar': '<t:Items><t:CalendarItem><t:ItemId Id="e1"/><t:Subject>Meeting</t:Subject><t:Start>2026-12-11T09:00:00Z</t:Start></t:CalendarItem></t:Items>',
        'contacts': '<t:Items><t:Contact><t:ItemId Id="c1"/><t:DisplayName>Contact</t:DisplayName><t:EmailAddresses><t:Entry Key="EmailAddress1">c@example.com</t:Entry></t:EmailAddresses></t:Contact></t:Items>',
    }
    folders = []

    class Session:
        auth = None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def mount(self, prefix, adapter):
            assert prefix == 'https://'

        def post(self, url, *, data, allow_redirects, headers, **options):
            assert url == 'https://exchange.example.com/EWS/Exchange.asmx'
            assert not allow_redirects and not self.trust_env
            if not data:
                assert self.auth is None and 'Authorization' not in headers
                return _challenge('Negotiate, NTLM')
            assert isinstance(self.auth, exchange_ews.HttpNtlmAuth)
            env = ElementTree.fromstring(data)
            query = env.find('.//m:FindItem', exchange_ews.NS)
            folder = query.find('m:ParentFolderIds/t:DistinguishedFolderId', exchange_ews.NS).get('Id')
            folders.append(folder)
            if folder == 'calendar':
                assert query.find('m:CalendarView', exchange_ews.NS).get('StartDate').endswith('+00:00')
            body = ('<m:RootFolder IncludesLastItemInRange="true">' + payloads[folder] + '</m:RootFolder>')
            response = f'''<m:FindItemResponseMessage xmlns:m="{exchange_ews.MSG}" xmlns:t="{exchange_ews.TYPES}" ResponseClass="Success">
              <m:ResponseCode>NoError</m:ResponseCode>{body}</m:FindItemResponseMessage>'''
            class Reply:
                status_code = 200

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    pass

                def iter_content(self, size):
                    yield ('<root>' + response + '</root>').encode()

            return Reply()

    monkeypatch.setattr(exchange_ews.requests, 'Session', Session)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        path = '/api/connections/settings/exchange_server'
        invalid = client.put(path, json={'url': 'http://exchange.example.com'})
        assert invalid.status_code == 400
        saved = client.put(path, json={'enabled': True, 'url': 'https://exchange.example.com',
                                      'username': 'ACME\\person', 'password': 'test-password'})
        assert saved.is_success and saved.json()['password_present'] and saved.json()['auth_mode'] == 'auto'
        assert 'test-password' not in saved.text
        result = client.post('/api/exchange/exchange_server/check', json={})
        assert result.json() == {'ok': True, 'auth_mode': 'ntlm', 'checks': {name: {'ok': True} for name in payloads}}
        assert platform.audit.query(skill='exchange_check')[0]['output']['auth_mode'] == 'ntlm'
        assert folders == ['inbox', 'calendar', 'contacts']
        rows = platform.runner.builtins.run('exchange_server_contacts', {'limit': 1, 'offset': 0})
        assert rows['contacts'][0]['emailAddresses'] == [{'address': 'c@example.com'}]


def test_exchange_rejects_bad_range_and_ews_entities():
    with pytest.raises(ValueError, match='ISO 8601'):
        exchange.calendar_window({'start': '2026-12-11', 'end': '2026-12-12'})
    with pytest.raises(ValueError, match='некорректный ответ'):
        exchange_ews._parse(b'<!DOCTYPE s [<!ENTITY x SYSTEM "file:///test">]><s>&x;</s>', 'inbox', 'FindItem', {'limit': 1})


def _challenge(value, status=401):
    reply = exchange_ews.requests.Response()
    reply.status_code = status
    reply.headers['WWW-Authenticate'] = value
    reply._content_consumed = True
    return reply


@pytest.mark.parametrize('challenges, mode', [
    ('Negotiate, NTLM', 'ntlm'),
    ('Basic realm="example", nTlM', 'ntlm'),
    ('Negotiate', 'ntlm'),
    ('Basic realm="internal, NTLM, staff"', 'basic'),
    ('bAsIc realm="test", charset="UTF-8"', 'basic'),
])
def test_ews_auto_auth_once_per_session(monkeypatch, challenges, mode):
    from superagent.web.exchange import _checks

    calls = []

    def post(session, url, *, data, headers, **options):
        assert session.verify and not session.trust_env and not options['allow_redirects']
        calls.append(session.auth)
        if not data:
            assert session.auth is None and 'Authorization' not in headers
            return _challenge(challenges)
        auth_type = exchange_ews.HttpNtlmAuth if mode == 'ntlm' else exchange_ews.requests.auth.HTTPBasicAuth
        assert isinstance(session.auth, auth_type)
        return _challenge(challenges)

    monkeypatch.setattr(exchange_ews.requests.Session, 'post', post)
    config = ExchangeServerConfig(enabled=True, url='https://exchange.example.com', username='test', password='pw')
    result = _checks(config, None)
    assert result['auth_mode'] == mode and not result['ok']
    assert len(calls) == 2  # one discovery, one rejection, no downgrade or additional login attempts
    assert all(not row['ok'] and '401' in row['error'] for row in result['checks'].values())


@pytest.mark.parametrize('status, challenges', [
    (401, ''), (401, 'Bearer realm="secret"'), (401, 'Digest realm="mail", basic = "secret"'),
    (302, 'Basic'), (403, 'NTLM'), (200, 'Basic'), (503, ''),
])
def test_ews_auto_never_guesses_or_follows_redirects(monkeypatch, status, challenges):
    from superagent.web.exchange import _checks

    def post(session, url, *, data, **options):
        assert not data and not options['allow_redirects'] and session.auth is None
        return _challenge(challenges, status)

    monkeypatch.setattr(exchange_ews.requests.Session, 'post', post)
    result = _checks(ExchangeServerConfig(url='https://exchange.example.com'), None)
    assert not result['ok'] and 'auth_mode' not in result
    assert 'secret' not in str(result) and f'HTTP {status}' in result['checks']['inbox']['error']


def test_ews_manual_mode_preserved_and_access_checks_independent(monkeypatch):
    from superagent.web.exchange import _checks

    def post(session, url, *, data, **options):
        assert data and isinstance(session.auth, exchange_ews.requests.auth.HTTPBasicAuth)
        if b'Id="calendar"' in data:
            return _challenge('', 403)
        response = _challenge('', 200)
        response._content = (f'<root xmlns:m="{exchange_ews.MSG}"><m:FindItemResponseMessage ResponseClass="Success">'
                             '<m:RootFolder/></m:FindItemResponseMessage></root>').encode()
        return response

    monkeypatch.setattr(exchange_ews.requests.Session, 'post', post)
    result = _checks(ExchangeServerConfig(url='https://exchange.example.com', auth_mode='basic'), None)
    assert result['auth_mode'] == 'basic' and not result['ok']
    assert result['checks']['inbox']['ok'] and result['checks']['contacts']['ok']
    assert '403' in result['checks']['calendar']['error']


def test_ews_ntlm_uses_current_certificate_with_both_urllib3_backends(monkeypatch):
    auth = exchange_ews._ExchangeNtlmAuth('test', 'pw')
    monkeypatch.setattr(exchange_ews, '_get_certificate_hash', lambda der: b'binding:' + der)
    for connection in (
        SimpleNamespace(conn_info=SimpleNamespace(certificate_der=b'cert')),
        SimpleNamespace(sock=SimpleNamespace(getpeercert=lambda binary_form: b'cert' if binary_form else None)),
    ):
        reply = SimpleNamespace(raw=SimpleNamespace(connection=connection))
        assert auth.send_cbt and auth._get_server_cert(reply) == b'binding:cert'
    adapter = exchange_ews._EwsAdapter()
    if hasattr(exchange_ews.urllib3, 'HttpVersion'):
        versions = exchange_ews.urllib3.HttpVersion
        assert adapter.poolmanager.connection_pool_kw['disabled_svn'] == {versions.h2, versions.h3}


def test_ews_ntlm_binding_failure_is_audited_once_without_credentials(platform, monkeypatch):
    calls = []

    def send(adapter, request, **options):
        calls.append(request)
        assert 'Authorization' not in request.headers and options['verify']
        reply = _challenge('Negotiate, NTLM')
        reply.raw = SimpleNamespace(connection=None)
        return reply

    monkeypatch.setattr(exchange_ews._EwsAdapter, 'send', send)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        saved = client.put('/api/connections/settings/exchange_server', json={
            'enabled': True, 'url': 'https://exchange.example.com', 'auth_mode': 'ntlm',
            'username': 'person@example.com', 'password': 'test-password',
        })
        assert saved.is_success
        response = client.post('/api/exchange/exchange_server/check', json={})
        assert response.is_success and not response.json()['ok'] and 'TLS' in response.text
        assert len(calls) == 1
        event = platform.audit.query(skill='exchange_check')[0]
        assert event['status'] == 'error' and event['output']['auth_mode'] == 'ntlm'
        for private in ('test-password', 'person@example.com', 'AttributeError'):
            assert private not in response.text and private not in str(event)
