"""Offline checks for approved Exchange Online drafts and appointments."""
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
import httpx
import pytest

from superagent.gateway.config import ExchangeOnlineConfig
from superagent.integrations import exchange
from superagent.web.app import create_app

CLIENT_ID = '12345678-9abc-4def-8012-3456789abcde'
DRAFT = {'to': ['to@example.com'], 'cc': ['cc@example.com'], 'subject': 'Смета', 'body': 'Текст <письма>'}
EVENT = {'subject': 'План', 'body': 'Одно событие', 'location': 'Зал', 'calendar': '',
         'start': '2026-12-21T11:00:00+03:00', 'end': '2026-12-21T11:30:00+03:00'}


def config(allow_writes=True):
    return ExchangeOnlineConfig(enabled=True, client_id=CLIENT_ID, client_secret='test-secret',
                                refresh_token='test-refresh', allow_writes=allow_writes)


def mock_graph(monkeypatch, transport):
    def factory(**kwargs):
        assert not kwargs['trust_env'] and not kwargs['follow_redirects']
        return httpx.Client(transport=httpx.MockTransport(transport), **kwargs)

    mock = SimpleNamespace(Client=factory, RequestError=httpx.RequestError)
    monkeypatch.setattr(exchange, 'httpx', mock)
    monkeypatch.setattr('superagent.web.exchange.httpx', mock)


def test_graph_opt_in_authorization_callback_requires_write_scopes(platform, monkeypatch):
    scopes = 'Mail.ReadWrite Calendars.ReadWrite Contacts.Read'
    grant = {'refresh_token': 'test-grant', 'scope': exchange.SCOPE}

    def transport(request):
        assert request.url.host == 'login.microsoftonline.com'
        assert parse_qs(request.content.decode())['scope'] == [exchange.microsoft_scope(True)]
        return httpx.Response(200, json=grant)

    mock_graph(monkeypatch, transport)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        url = '/api/connections/settings/exchange_online'
        saved = client.put(url, json={'client_id': CLIENT_ID, 'client_secret': 'test-secret', 'allow_writes': True})
        assert saved.is_success and saved.json()['allow_writes']

        def complete():
            start = client.post('/api/exchange/authorize', json={})
            params = parse_qs(urlsplit(start.json()['url']).query)
            assert set(params['scope'][0].split()) == {'offline_access', *('https://graph.microsoft.com/' + p for p in scopes.split())}
            return client.post('/api/exchange/complete', json={'code': 'code', 'state': params['state'][0]})

        assert complete().status_code == 400
        assert not platform.config.connections.exchange_online.enabled
        grant['scope'] = scopes
        reply = complete()
        assert reply.is_success and reply.json()['enabled'] and reply.json()['refresh_token_present']
        assert 'test-grant' not in reply.text
        disabled = client.put(url, json={'allow_writes': False}).json()
        assert not disabled['enabled'] and not disabled['refresh_token_present'] and disabled['client_secret_present']


def test_graph_opt_in_cache_and_verified_unsent_draft(platform, monkeypatch):
    scopes = []
    writes = []

    def transport(request):
        if request.url.host == 'login.microsoftonline.com':
            fields = parse_qs(request.content.decode())
            assert fields['refresh_token'] == ['test-refresh']
            scopes.append(fields['scope'][0])
            return httpx.Response(200, json={'access_token': f'access-{len(scopes)}', 'expires_in': 3600,
                                             'refresh_token': 'rotated', 'scope': scopes[-1]})
        assert request.url.host == 'graph.microsoft.com'
        if request.method == 'GET':
            assert request.headers['Authorization'] == 'Bearer access-1'
            return httpx.Response(200, json={'value': []})
        assert request.method == 'POST' and request.url.path == '/v1.0/me/messages'
        assert request.headers['Authorization'] == 'Bearer access-2'
        writes.append(json.loads(request.content))
        return httpx.Response(201, json={'id': 'draft=', 'isDraft': True, 'body': 'private'})

    mock_graph(monkeypatch, transport)
    exchange.run_exchange(config(False), platform.root, 'inbox', {'limit': 1, 'unread': False})
    platform.config.connections.exchange_online = config()
    plan = platform.runner.builtins.prepare_write('exchange_online_create_draft', DRAFT)
    with pytest.raises(PermissionError):
        plan.execute()
    assert not writes
    result = plan.execute(confirmed=True)
    assert result['id'] == 'draft=' and result['saved'] and not result['sent']
    with pytest.raises(PermissionError):
        plan.execute(confirmed=True)
    assert scopes == [exchange.SCOPE, exchange.microsoft_scope(True)]
    assert writes == [{'subject': DRAFT['subject'], 'body': {'contentType': 'text', 'content': DRAFT['body']},
                       'toRecipients': [{'emailAddress': {'address': DRAFT['to'][0]}}],
                       'ccRecipients': [{'emailAddress': {'address': DRAFT['cc'][0]}}]}]


@pytest.mark.parametrize('calendar, path', [('', '/calendar/events'), ('id+=/', '/calendars/id%2B%3D%2F/events')])
def test_graph_event_uses_selected_calendar_utc_and_no_invites(calendar, path, monkeypatch):
    def transport(request):
        if request.url.host == 'login.microsoftonline.com':
            return httpx.Response(200, json={'access_token': 'test-access', 'scope': exchange.microsoft_scope(True)})
        assert request.method == 'POST' and str(request.url) == exchange.GRAPH + path
        assert json.loads(request.content) == {
            'subject': EVENT['subject'], 'body': {'contentType': 'text', 'content': EVENT['body']},
            'start': {'dateTime': '2026-12-21T08:00:00', 'timeZone': 'UTC'},
            'end': {'dateTime': '2026-12-21T08:30:00', 'timeZone': 'UTC'},
            'location': {'displayName': EVENT['location']},
        }
        return httpx.Response(201, json={'id': 'event='})

    mock_graph(monkeypatch, transport)
    assert exchange.create_graph_item(config(), None, 'create_event', {**EVENT, 'calendar': calendar}) == 'event='


def test_graph_no_write_without_permission_or_for_unknown_action(monkeypatch):
    calls = []

    def transport(request):
        calls.append(request.url.host)
        return httpx.Response(200, json={'access_token': 'partial', 'scope': 'Calendars.ReadWrite Contacts.Read Mail.Read'})

    mock_graph(monkeypatch, transport)
    with pytest.raises(ValueError, match='Разрешите'):
        exchange.create_graph_item(config(False), None, 'create_draft', DRAFT)
    with pytest.raises(ValueError, match='операция'):
        exchange.create_graph_item(config(), None, 'send', DRAFT)
    with pytest.raises(ValueError, match='идентификатор'):
        exchange.create_graph_item(config(), None, 'create_event', {**EVENT, 'calendar': '../events'})
    with pytest.raises(ValueError, match='часовым поясом'):
        exchange.create_graph_item(config(), None, 'create_event', {**EVENT, 'start': '2026-12-21T11:00'})
    assert calls == []
    with pytest.raises(ValueError, match='разрешения'):
        exchange.create_graph_item(config(), None, 'create_draft', DRAFT)
    assert calls == ['login.microsoftonline.com']


def test_graph_token_refresh_failure_precedes_post(monkeypatch):
    def transport(request):
        assert request.url.host == 'login.microsoftonline.com'
        raise httpx.ConnectTimeout('private')

    mock_graph(monkeypatch, transport)
    with pytest.raises(exchange.ExchangeConnectionError, match='обновлении доступа'):
        exchange.create_graph_item(config(), None, 'create_draft', DRAFT)


@pytest.mark.parametrize('status, body, expected', [
    (403, {'error': 'private'}, '403'), (500, {'error': 'private'}, 'перед повтором'),
    (201, {'id': 'item', 'isDraft': False}, 'перед повтором'), (201, {}, 'перед повтором'),
    (None, {}, 'перед повтором'),
])
def test_graph_never_retries_or_returns_server_content(monkeypatch, status, body, expected):
    calls = []

    def transport(request):
        if request.url.host == 'login.microsoftonline.com':
            return httpx.Response(200, json={'access_token': 'test-access', 'scope': exchange.microsoft_scope(True)})
        calls.append(request.method)
        if not status:
            raise httpx.ReadTimeout('private')
        return httpx.Response(status, json=body)

    mock_graph(monkeypatch, transport)
    with pytest.raises(ValueError, match=expected) as exc:
        exchange.create_graph_item(config(), None, 'create_draft', DRAFT)
    assert 'private' not in str(exc.value) and calls == ['POST']
