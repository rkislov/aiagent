from contextlib import nullcontext
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from superagent.auth import Auth
from superagent.integrations.imap_folders import encode_mailbox, parse_folders
from superagent.web.app import create_app
from test_auth import login
from test_conversations_poll import Recorder

SENT = '&BB4EQgQ,BEAEMAQyBDsENQQ9BD0ESwQ1-'


def test_list_skips_containers_and_handles_literals_escapes_and_localized_names():
    assert encode_mailbox('Отправленные') == SENT
    assert parse_folders([
        None, b'', b'() "/" inbox', b'() "/" "INBOX"', b'(\\Noselect) "/" "Parent"',
        b'(\\NonExistent) "/" "Old"', b'(\\Sent \\HasNoChildren) "/" "' + SENT.encode() + b'"',
        b'() "/" "Work/A &- B, \\"Q\\""',
        (b'() NIL {8}', b'My Tasks'), b'() NIL "bad\r\nname"', b'garbage',
    ]) == [
        {'name': 'INBOX', 'role': 'inbox'}, {'name': 'Отправленные', 'role': 'sent'},
        {'name': 'Work/A & B, "Q"', 'role': None}, {'name': 'My Tasks', 'role': None},
    ]


def test_list_is_read_only_uses_own_saved_connection_and_hides_credentials(platform, monkeypatch):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    mailbox = MagicMock()
    mailbox.list.return_value = 'OK', [b'() "/" INBOX', b'(\\Sent) "/" "Sent Items"']
    imap = MagicMock(return_value=nullcontext(mailbox))
    monkeypatch.setattr('imaplib.IMAP4_SSL', imap)
    app = create_app(platform)
    root = '/api/connections/settings'
    path = root + '/imap/folders'
    with TestClient(app, base_url='http://localhost') as owner, TestClient(app, base_url='http://localhost') as member:
        assert owner.post(path, json={}).status_code == 401
        login(owner, 'owner', 'long-owner-password')
        login(member, 'member', 'long-member-password')
        assert member.post(root + '/rss/folders', json={}).status_code == 404
        assert member.put(root + '/imap', json={'enabled': True, 'host': 'mail.example', 'username': 'member',
                                               'password': 'test-secret', 'folders': ['INBOX']}).is_success
        assert owner.post(path, json={}).status_code == 400
        imap.assert_not_called()
        response = member.post(path, json={'host': 'other.example'})
        assert response.headers['cache-control'] == 'no-store'
        assert response.json()['folders'][1] == {'name': 'Sent Items', 'role': 'sent'}
        assert imap.call_args.args == ('mail.example', 993)
        mailbox.login.assert_called_once_with('member', 'test-secret')
        mailbox.list.assert_called_once_with('""', '*')
        mailbox.select.assert_not_called()
        mailbox.uid.assert_not_called()
        assert member.get(root).json()['connections']['imap']['folders'] == ['INBOX']
        mailbox.list.side_effect = RuntimeError('test-secret')
        error = member.post(path, json={})
        assert error.status_code == 400 and 'test-secret' not in error.text
        assert 'test-secret' not in response.text


@pytest.mark.parametrize('name,host', [
    ('imap', 'mail.example'), ('gmail', 'imap.gmail.com'),
    ('yandex_mail', 'imap.yandex.ru'), ('mailru_mail', 'imap.mail.ru'),
])
def test_folder_enum_and_read_access_match_saved_scope(platform, monkeypatch, name, host):
    cfg = getattr(platform.config.connections, name)
    cfg.host, cfg.username, cfg.enabled = 'mail.example', 'member', True
    provider = Recorder()
    tool = name + '_read'
    def offered():
        list(platform.runner.run_conversation('Проверь почту', 'demo:office', provider=provider, connections=[name]))
        schema = next(t['function'] for t in provider.calls[-1][1] if t['function']['name'] == tool)
        return schema['parameters']['properties']['folder']['enum']

    mailbox = MagicMock()
    imap = MagicMock(return_value=nullcontext(mailbox))
    monkeypatch.setattr('imaplib.IMAP4_SSL', imap)
    cfg.password = SecretStr('test-secret')
    request = {'folder': 'Отправленные', 'query': 'ALL', 'limit': 1}
    assert offered() == ['INBOX']
    with pytest.raises(ValueError, match='Нет доступа'):
        platform.runner.builtins.run(tool, request)
    imap.assert_not_called()
    cfg.folders.append('Отправленные')
    assert offered() == ['INBOX', 'Отправленные']
    with pytest.raises(ValueError, match='Некорректный запрос'):
        platform.runner.builtins.run(tool, {**request, 'query': 'ALL\n'})
    mailbox.select.return_value = 'OK', []
    mailbox.uid.return_value = 'OK', [b'']
    assert platform.runner.builtins.run(tool, request) == {'messages': []}
    mailbox.select.assert_called_once_with('"' + SENT + '"', readonly=True)
    assert imap.call_args.args == (host, 993)
    cfg.folders.remove('Отправленные')
    assert offered() == ['INBOX']
