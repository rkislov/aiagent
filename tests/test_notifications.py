import re
import time

from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.notifications import SmtpConfig, send_mail
from superagent.web.app import create_app
from test_auth import login


def test_smtp_starts_tls_before_login(monkeypatch):
    steps = []

    class Client:
        def __init__(self, host, port, **kwargs):
            steps.append((host, port))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def starttls(self, *, context):
            assert context.check_hostname
            steps.append('tls')

        def login(self, username, password):
            steps.append((username, password))

        def send_message(self, message):
            steps.append((str(message['To']), message.get_content().strip()))

    monkeypatch.setattr('smtplib.SMTP', Client)
    config = SmtpConfig(host='smtp.example.org', port=587, security='starttls', username='relay',
                        password='example-secret', sender='agent@example.org')
    send_mail(config, 'member@example.org', 'Проверка', 'Уведомление')
    assert steps == [('smtp.example.org', 587), 'tls', ('relay', 'example-secret'), ('member@example.org', 'Уведомление')]


def test_shared_relay_and_private_verified_approval_notifications(platform, monkeypatch):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    verification, notifications = [], []

    def fake_send(config, address, subject, body):
        assert config.password.get_secret_value() == 'fake-relay-secret'
        verification.append((address, subject, body))

    def fake_background(config, address, subject, body):
        assert config.host == 'smtp.example.org'
        notifications.append((address, subject, body))

    monkeypatch.setattr('superagent.web.notifications.send_mail', fake_send)
    monkeypatch.setattr('superagent.notifications.send_mail', fake_background)
    app = create_app(platform)
    route = '/api/notifications'
    with TestClient(app, base_url='http://localhost') as owner, TestClient(app, base_url='http://localhost') as member:
        login(owner, 'owner', 'long-owner-password')
        login(member, 'member', 'long-member-password')
        assert member.get(route + '/smtp').status_code == 403
        data = {'host': 'smtp.example.org', 'enabled': True, 'sender': 'robot@example.org',
                'username': 'robot@example.org', 'password': 'fake-relay-secret'}
        response = owner.put(route + '/smtp', json=data)
        assert response.is_success and response.json()['password_present']
        assert data['password'] not in response.text
        assert owner.post(route + '/smtp/test', json={}).json()['recipient'] == 'robot@example.org'
        assert member.put(route, json={'approvals': True, 'schedules': True}).status_code == 400
        assert member.post(route + '/address', json={'address': 'member@example.org'}).is_success
        code = re.search(r'\b(\d{6})\b', verification[-1][2])[1]
        assert member.post(route + '/address/verify', json={'code': code}).is_success
        assert member.put(route, json={'approvals': True, 'schedules': False}).is_success
        assert owner.get(route).json()['address'] == ''
        assert member.put('/api/connections/settings/imap', json={'enabled': True, 'host': 'mail.example.org', 'username': 'member'}).is_success
        run = member.post('/api/chat', json={'conversation': True, 'transport': 'poll', 'message': 'Private task', 'quick_action': 'inbox'}).json()['run_id']
        for _ in range(75):
            if notifications:
                break
            time.sleep(.02)
        assert len(notifications) == 1 and notifications[0][0] == 'member@example.org'
        assert 'подтверждение' in notifications[0][1] and 'Private task' not in notifications[0][2]
        assert member.post('/api/chat/runs/' + run + '/cancel', json={}).is_success
