import imaplib
from contextlib import nullcontext
from types import SimpleNamespace

from caldav.lib.error import AuthorizationError
from dns import name as dns_name
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.web.app import create_app
from superagent.web.pim_setup import discover_server
from test_auth import login


def test_discovery_uses_secure_service_records_and_caldav_path(monkeypatch):
    def srv(host, port, priority=0):
        return SimpleNamespace(target=dns_name.from_text(host), port=port, priority=priority, weight=1)

    def records(name, kind):
        return {
            ('_imap._tcp.example.org.', 'SRV'): [srv('backup.example.org.', 223, 5), srv('mail.example.org.', 143)],
            ('_caldavs._tcp.example.org.', 'SRV'): [srv('calendar.example.org.', 8443)],
            ('_caldavs._tcp.example.org.', 'TXT'): [SimpleNamespace(strings=[b'path=/remote.php/dav/'])],
        }.get((name, kind), [])

    monkeypatch.setattr('superagent.web.pim_setup._dns_records', records)
    assert discover_server('imap', 'EXAMPLE.org') == {'host': 'mail.example.org', 'port': 143, 'security': 'starttls'}
    assert discover_server('caldav', 'example.org') == {'url': 'https://calendar.example.org:8443/remote.php/dav/'}
    assert discover_server('imap', 'unknown.example') == {}


def test_imap_setup_verifies_read_only_before_saving_in_current_account(platform, monkeypatch):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    calls = []

    def login_mail(username, password):
        calls.append(username)
        if password != 'valid-application-password':
            raise imaplib.IMAP4.error(password)

    def open_folder(name, *, readonly):
        calls.append((name, readonly))
        return 'OK', []

    mailbox = SimpleNamespace(login=login_mail, select=open_folder)
    monkeypatch.setattr('imaplib.IMAP4_SSL', lambda host, port, **kwargs: nullcontext(mailbox))
    app = create_app(platform)
    settings_path = '/api/connections/settings'
    with TestClient(app, base_url='http://localhost') as owner, TestClient(app, base_url='http://localhost') as member:
        login(owner, 'owner', 'long-owner-password')
        login(member, 'member', 'long-member-password')
        assert member.put(settings_path + '/imap', json={'host': 'prior.example', 'folders': ['Prior']}).is_success
        initial = member.get(settings_path).json()
        data = {'host': 'mail.example', 'port': 993, 'security': 'tls', 'username': 'person@example',
                'password': 'rejected-application-password'}
        path = '/api/connections/setup/imap'
        failure = member.post(path, json=data)
        assert failure.status_code == 400
        assert 'IMAP отклонил вход' in failure.text
        assert data['password'] not in failure.text
        assert member.get(settings_path).json() == initial
        data['password'] = 'valid-application-password'
        success = member.post(path, json=data)
        assert success.is_success
        saved = success.json()['settings']
        assert saved['enabled'] and saved['password_present']
        assert saved['host'] == data['host'] and saved['folders'] == ['INBOX']
        assert data['password'] not in success.text
        assert calls == ['person@example', 'person@example', ('"INBOX"', True)]
        assert not owner.get(settings_path).json()['connections']['imap']['enabled']
        audit = member.get('/api/audit/overview').text
        assert 'IMAP отклонил вход' in audit and 'valid-application-password' not in audit


def test_calendar_setup_uses_tls_checks_access_and_preserves_filters(platform, monkeypatch):
    cfg = platform.config.connections.caldav
    cfg.url, cfg.username, cfg.calendars = 'https://calendar.example', 'owner@example', ['Work']
    cal = SimpleNamespace(name='Work', url='https://calendar.example/work')
    private = SimpleNamespace(name='Personal', url='https://calendar.example/private')

    def open_client(**kwargs):
        assert kwargs['ssl_verify_cert'] is True
        if kwargs['password'] == 'denied-password':
            raise AuthorizationError('upstream response contains denied-password')
        return nullcontext(SimpleNamespace(principal=lambda: SimpleNamespace(calendars=lambda: [cal, private])))

    monkeypatch.setattr('caldav.DAVClient', open_client)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        path = '/api/connections/setup/caldav'
        payload = {'url': 'http://calendar.example', 'username': cfg.username, 'password': 'denied-password'}
        assert 'HTTPS' in client.post(path, json=payload).json()['detail']
        payload['url'] = cfg.url
        denied = client.post(path, json=payload)
        assert denied.status_code == 400 and 'CalDAV отклонил вход' in denied.text
        assert 'denied-password' not in denied.text and not platform.config.connections.caldav.enabled
        payload['password'] = 'test-application-password'
        result = client.post(path, json=payload)
        assert result.is_success
        assert result.json()['calendar_count'] == 1
        assert result.json()['settings']['calendars'] == ['Work']
