"""Exchange decisions are scoped to one pending browser confirmation."""
import threading
import time

import pytest
from fastapi.testclient import TestClient

from superagent.web.app import create_app


INBOX = 'exchange_server_inbox'
DRAFT = 'exchange_server_create_draft'
ONLINE = 'exchange_online_contacts'
SCOPE = {
    'first_skill': INBOX,
    'accounts': [
        {'source': 'exchange_server', 'service': 'Exchange Server', 'account': r'EXAMPLE\user',
         'server': 'https://exchange.invalid', 'actions': [
             {'name': INBOX, 'title': 'Входящие', 'selected': True},
             {'name': DRAFT, 'title': 'Черновики', 'selected': False},
         ]},
        {'source': 'exchange_online', 'service': 'Microsoft 365', 'account': '', 'server': '', 'actions': [
            {'name': ONLINE, 'title': 'Контакты', 'selected': True},
        ]},
    ],
}


def poll(client, path, kind):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        reply = client.get(path).json()
        for event in reply['events']:
            assert event['type'] != 'error', event
            if event['type'] == kind:
                return event
        if reply['done']:
            break
        time.sleep(.01)
    pytest.fail(f'Missing {kind}')


@pytest.mark.parametrize('skill,decision,expected', [
    ('exchange_access', {'approved': True, 'exchange_tools': [DRAFT, ONLINE]}, frozenset({DRAFT, ONLINE})),
    ('exchange_access', {'approved': True}, True),
    ('exchange_access', {'approved': False}, False),
    ('imap_read', {'approved': True}, True),
])
def test_exchange_approval_selection(platform, monkeypatch, skill, decision, expected):
    received = []
    returned = threading.Event()

    def synthetic_runner(*args, confirm, **kwargs):
        event = {'type': 'confirmation', 'id': 'test-approval', 'skill': skill, 'input': {}}
        if skill == 'exchange_access':
            event['exchange_scope'] = SCOPE
        yield event
        received.append(confirm(event))
        returned.set()
        yield {'type': 'done', 'content': 'ok'}

    monkeypatch.setattr(platform.runner, 'run_conversation', synthetic_runner)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        start = client.post('/api/chat', json={'conversation': True, 'model': 'demo:office',
                                               'message': 'Запрос', 'transport': 'poll'})
        assert start.is_success, start.text
        run = '/api/chat/runs/' + start.json()['run_id']
        card = poll(client, run, 'confirmation')
        endpoint = '/api/confirmations/' + card['id']
        if 'exchange_tools' in decision:
            assert card['exchange_scope'] == SCOPE
            for names in (None, [], [INBOX, INBOX], [INBOX, 'exchange_server_contacts'], ['imap_read']):
                assert client.post(endpoint, json={'approved': True, 'exchange_tools': names}).status_code == 400
            assert client.post(endpoint, json={'approved': False, 'exchange_tools': [INBOX]}).status_code == 400
        if skill == 'imap_read':
            assert client.post(endpoint, json={'approved': True, 'exchange_tools': [INBOX]}).status_code == 400
        assert client.get('/api/confirmations').json() == [card]
        assert client.post(endpoint, json=decision).is_success
        assert client.post(endpoint, json=decision).status_code == 404
        assert returned.wait(4)
        result = poll(client, run, 'confirmation_result')
        assert result['approved'] is decision['approved']
        if 'exchange_tools' in decision:
            assert result['exchange_tools'] == sorted(expected)
            assert type(received[0]) is frozenset
        else:
            assert 'exchange_tools' not in result
        assert received == [expected]
