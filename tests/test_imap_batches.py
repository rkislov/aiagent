"""Simulate imaplib responses only. No configured account or network is used."""
import imaplib
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest
from pydantic import SecretStr

from superagent.core.cancellation import RunCancelled
from superagent.gateway.config import IMAPConfig
from superagent.integrations import hub
from superagent.integrations.imap_batches import imap_batches


REQUEST = {'folder': 'INBOX', 'query': 'SINCE 01-Dec-2026', 'limit': 0}


@pytest.fixture
def mailbox(monkeypatch):
    cfg = IMAPConfig(enabled=True, host='mail.example', username='test', password=SecretStr('fake'))
    box = MagicMock()
    box.select.return_value = 'OK', []
    session = MagicMock()
    session.return_value.__enter__.return_value = box
    monkeypatch.setattr(hub, 'imap_session', session)
    return cfg, box, session


def _search(count):
    return 'OK', [b' '.join(str(i).encode('ascii') for i in range(1, count + 1))]


def _letters(ids):
    # Reordering, split metadata and changing sequence numbers are normal for UID FETCH.
    parts = []
    for seq, uid in enumerate(reversed(ids), 1):
        raw = f'Subject: message {uid}\r\n\r\nBody {uid}'.encode()
        info = f'UID {uid} RFC822.SIZE {len(raw)}'.encode()
        body = f'BODY[]<0> {{{len(raw)}}}'.encode()
        if seq % 2:
            parts.extend([(b'1 (' + info + b' ' + body, raw), b')'])
        else:
            parts.extend([(b'2 (' + body, raw), b' ' + info + b')'])
    return 'OK', parts


def test_single_search_yields_every_uid_once_in_readonly_pages(mailbox):
    cfg, box, session = mailbox
    found = _search(104)[1][0]
    uids = list(range(104, 0, -1))
    fetches = []

    def respond(command, ids, fields):
        if command == 'search':
            return 'OK', [b'10 1 101', found, b'20 7']
        assert command == 'fetch' and 'BODY.PEEK[]<0.131072>' in fields
        assert 'UID' in fields and 'RFC822.SIZE' in fields
        batch = [int(token) for token in ids.split(b',')]
        fetches.append(batch)
        return _letters(batch)

    box.uid.side_effect = respond
    batches = list(imap_batches(cfg, REQUEST, lambda: False))
    assert fetches == [uids[start:start+20] for start in range(0, 104, 20)]
    assert [b['scanned'] for b in batches] == [20, 40, 60, 80, 100, 104]
    assert all(b['total'] == b['selected'] == 104 and b['failed'] == b['shortened'] == 0 for b in batches)
    assert [(int(m['uid']), m['subject']) for b in batches for m in b['messages']] == [
        (uid, f'message {uid}') for uid in uids]
    session.assert_called_once_with(cfg)
    session.return_value.__exit__.assert_called_once()
    box.select.assert_called_once_with('"INBOX"', readonly=True)
    assert box.uid.call_args_list[0] == call('search', None, REQUEST['query'])
    assert box.uid.call_count == len(fetches) + 1
    box.store.assert_not_called()


@pytest.mark.parametrize('rows', [[None], [b''], []])
def test_empty_search_yields_zero_counters_without_fetch(mailbox, rows):
    cfg, box, _ = mailbox
    box.uid.return_value = 'OK', rows
    assert list(imap_batches(cfg, REQUEST)) == [
        dict(messages=[], total=0, selected=0, scanned=0, failed=0, shortened=0)
    ]
    box.uid.assert_called_once_with('search', None, REQUEST['query'])


def test_lost_and_broken_messages_do_not_hide_following_uids(mailbox):
    cfg, box, _ = mailbox
    html = (b'Subject: News\r\nContent-Type: text/html\r\n\r\n'
            b'<style>private</style><p>First &amp; second</p><script>hidden</script>')
    box.uid.side_effect = [
        _search(27),
        ('NO', [b'No longer available']),
        ('OK', [
            (b'1 (UID 1 RFC822.SIZE 500000 BODY[]<0>', b'Subject: Cut\r\n\r\nPartial'),
            (b'2 (UID 2 BODY[]<0>', b'Subject: Long\r\n\r\n' + b'A' * 12_001),
            (b'3 (UID 3 BODY[]<0>', b'broken message'),
            (b'4 (UID 4 BODY[]<0>', html),
            (b'4 (UID 4 BODY[]<0>', html),
            (b'5 (UID 5 BODY[]<0>', b'Content-Type: text/plain; charset=unknown-test\r\n\r\nA'),
            (b'6 (UID 6 BODY[]<0>', None),
            (b'9 (UID 900 BODY[]<0>', b'Subject: Out of scope\r\n\r\nNew arrival'),
        ]),
    ]
    first, last = imap_batches(cfg, REQUEST)
    assert first['failed'] == first['scanned'] == 20 and first['messages'] == []
    assert last['failed'] == 24 and last['scanned'] == 27 and last['shortened'] == 2
    news, long, cut = last['messages']
    assert news['uid'] == '4' and news['body'] == 'First & second' and not news['shortened']
    assert long['shortened'] and len(long['body']) == 12_000
    assert cut['shortened'] and cut['body'] == 'Partial'


@pytest.mark.parametrize('source', ['imap', 'gmail', 'yandex_mail', 'mailru_mail'])
def test_hub_bounds_direct_reads_and_reports_coverage(platform, mailbox, source):
    cfg, box, session = mailbox
    setattr(platform.config.connections, source, cfg)
    tool = source + '_read'
    for limit in (-1, 0, 101):
        with pytest.raises(ValueError, match='limit'):
            platform.runner.builtins.run(tool, {**REQUEST, 'limit': limit})
    with pytest.raises(RunCancelled):
        platform.runner.builtins.run(tool, {**REQUEST, 'limit': 100}, stopped=lambda: True)
    session.assert_not_called()
    box.uid.side_effect = [_search(105)] + [_letters(range(n, n - 20, -1)) for n in range(105, 5, -20)]
    out = platform.runner.builtins.run(tool, {**REQUEST, 'limit': 100})
    assert [m['uid'] for m in out['messages']] == [str(i) for i in range(105, 5, -1)]
    assert out['truncated'] and out['total'] == 105 and out['selected'] == out['scanned'] == 100
    assert out['failed'] == out['shortened'] == 0


def test_search_over_imaplib_line_limit_requests_smaller_period(mailbox):
    cfg, box, _ = mailbox
    limit = imaplib._MAXLINE
    stream = BytesIO(b'* SEARCH ' + b'123456789 ' * (limit // 10 + 1) + b'\r\n')
    # Older CPython reads from file, 3.14+ uses a per-socket read buffer.
    reader = SimpleNamespace(file=stream, sock=SimpleNamespace(recv=stream.read), _readbuf=[], error=imaplib.IMAP4.error)

    def search(*args):
        return 'OK', [imaplib.IMAP4.readline(reader)]

    box.uid.side_effect = search
    with pytest.raises(ValueError, match='Сузьте период') as error:
        list(imap_batches(cfg, REQUEST))
    assert '123456789' not in str(error.value)
    assert imaplib._MAXLINE == limit
    box.uid.assert_called_once_with('search', None, REQUEST['query'])


def test_cancellation_prevents_further_network_operations(mailbox):
    cfg, box, session = mailbox
    with pytest.raises(RunCancelled):
        list(imap_batches(cfg, REQUEST, lambda: True))
    session.assert_not_called()
    box.uid.side_effect = [_search(21), _letters(range(21, 1, -1))]
    cancelled = False
    batches = imap_batches(cfg, REQUEST, lambda: cancelled)
    assert next(batches)['scanned'] == 20
    cancelled = True
    with pytest.raises(RunCancelled):
        next(batches)
    session.return_value.__exit__.assert_called_once()
    assert box.uid.call_count == 2


def test_stream_validates_access_before_connecting_and_sanitizes_errors(mailbox):
    cfg, box, session = mailbox
    for invalid in ({'folder': 'Private'}, {'query': 'ALL\n'}, {'query': 'a' * 513}, {'limit': -1}):
        with pytest.raises(ValueError):
            list(imap_batches(cfg, {**REQUEST, **invalid}))
    session.assert_not_called()
    box.uid.side_effect = [('OK', [b'1 2 *']), ('NO', [b'sensitive']), _search(1), imaplib.IMAP4.abort('sensitive')]
    for _ in range(3):
        with pytest.raises(ValueError, match='IMAP') as error:
            list(imap_batches(cfg, REQUEST))
        assert 'sensitive' not in str(error.value)
