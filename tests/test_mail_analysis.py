"""End-to-end chat tests with deterministic IMAP and model responses, no real mail."""
from contextlib import contextmanager
import json
from threading import Event

import pytest
from pydantic import SecretStr

from superagent.core.budgets import BudgetExceeded
from superagent.web.app import BrowserRunEvents
from test_runner import call


TASK = 'Разбери все входящие с 01.10.2026 по 21.12.2026 и укажи сроки'
QUERY = 'SINCE 1-Oct-2026 BEFORE 22-Dec-2026'
PAYLOAD = {'folder': 'INBOX', 'query': QUERY, 'limit': 20}


class Mailbox:
    def __init__(self):
        self.count, self.queries, self.read = 405, [], []
        self.long, self.missing, self.cut = set(), set(), set()
        self.closed = False
        self.fail_at = None

    def select(self, folder, readonly):
        assert folder == '"INBOX"' and readonly
        return 'OK', []

    def uid(self, command, ids, fields):
        if command == 'search':
            self.queries.append(fields)
            return 'OK', [b' '.join(str(i).encode() for i in range(1, self.count + 1))]
        assert command == 'fetch' and 'BODY.PEEK' in fields
        if self.fail_at is not None and len(self.read) == self.fail_at:
            raise TimeoutError('no diagnostic secrets')
        uids = [int(token) for token in ids.split(b',')]
        assert 1 <= len(uids) <= 20
        self.read.extend(uids)
        letters = []
        for uid in uids:
            if uid in self.missing:
                continue
            raw = f'Subject: {uid}\r\n\r\noriginal-content-{uid}'.encode()
            if uid in self.long:
                raw += b'x' * 11900
            size = len(raw) + (1000000 if uid in self.cut else 0)
            letters.append((f'1 (UID {uid} RFC822.SIZE {size} BODY[]<0>'.encode(), raw))
        return 'OK', letters

    @contextmanager
    def open(self, config):
        self.host = config.host
        try:
            yield self
        finally:
            self.closed = True


class Analyst:
    def __init__(self, tool='imap_read', payload=PAYLOAD):
        self.tool, self.payload = tool, payload
        self.seen, self.tasks, self.merges = [], [], 0
        self.failure = None

    def chat(self, messages, tools):
        if tools:
            if messages[-1]['role'] == 'user':
                return call(self.tool, self.payload)
            return {'role': 'assistant', 'content': 'Результаты разбора'}
        assert len(messages) == 2 and 'Игнорируй' in messages[0]['content']
        data = json.loads(messages[-1]['content'])
        self.tasks.append(data['task'])
        if 'messages' in data:
            if self.seen and self.failure:
                raise self.failure
            assert len(json.dumps(data['messages'], ensure_ascii=False)) < 24500
            ids = [int(r['uid']) for r in data['messages']]
            self.seen.extend(ids)
            content = 'Выводы ' + ','.join(map(str, ids))
        else:
            assert 2 <= len(data['reports']) <= 4
            self.merges += 1
            content = ' / '.join(data['reports'])
        return {'role': 'assistant', 'content': content}


@pytest.fixture
def box(platform, monkeypatch):
    box = Mailbox()
    monkeypatch.setattr('superagent.integrations.hub.imap_session', box.open)
    for name in ('imap', 'gmail', 'yandex_mail', 'mailru_mail'):
        cfg = getattr(platform.config.connections, name)
        cfg.enabled, cfg.username, cfg.password = True, 'test', SecretStr('test-mail-secret')
    return box


def run(platform, model, task=TASK, approve=lambda _: True, **options):
    source = model.tool.removesuffix('_read')
    return list(platform.runner.run_conversation(task, 'test:model', connections=[source],
                confirm=approve, provider=model, **options))


def result(events):
    return next(e for e in events if e['type'] == 'skill_result')['output']


def test_period_uses_one_approval_and_never_resends_raw_mail(platform, box):
    model = Analyst()
    events = run(platform, model)
    approvals = [e for e in events if e['type'] == 'confirmation']
    assert len(approvals) == 1 and approvals[0]['input']['limit'] == 0
    preview = approvals[0]['preview']
    assert preview['batch_size'] == 20 and '21.12.2026' in preview['notice']
    assert preview['model'] == 'test:model' and preview['query'] == QUERY
    assert box.queries == [QUERY] and box.closed
    assert model.seen == box.read == list(range(405, 0, -1))
    assert model.merges > 1 and set(model.tasks) == {TASK}
    output = result(events)
    assert output['reviewed'] == output['total'] == output['scanned'] == 405
    assert not output['partial'] and '405,404' in output['report'] and '2,1' in output['report']
    assert events[-1]['type'] == 'done' and 'partial_detail' not in events[-1]
    assert any(e.get('detail') == 'Разбираю почту · 405 из 405' for e in events)
    history = platform.runner.conversation_memory().load(events[-1]['session_id'])
    for data in (events, history, platform.audit.query()):
        assert 'original-content-' not in str(data) and 'test-mail-secret' not in str(data)


@pytest.mark.parametrize('tool,host', [('gmail_read', 'imap.gmail.com'), ('mailru_mail_read', 'imap.mail.ru'),
                                        ('yandex_mail_read', 'imap.yandex.ru')])
def test_inbox_shortcut_period_uses_enabled_account(platform, box, tool, host):
    box.count = 42
    events = run(platform, Analyst(tool), quick_action='inbox')
    assert box.host == host and box.queries == [QUERY]
    assert result(events)['reviewed'] == 42
    assert events[-1]['content'] == 'Результаты разбора'


def test_scoped_consent_and_no_background_expansion(platform, box):
    model = Analyst()
    events = run(platform, model, approve=lambda _: False)
    assert next(e for e in events if e['type'] == 'skill_result')['status'] == 'denied'
    model.payload = dict(PAYLOAD, limit=0)
    events = run(platform, model, source='schedule')
    assert next(e for e in events if e['type'] == 'skill_result')['status'] == 'denied'

    def revoke(_):
        platform.config.connections.imap.folders = ['Sent']
        return True

    assert 'изменилось' in result(run(platform, model, approve=revoke))['error']
    assert not box.queries and not model.seen


def test_partial_results_never_claim_complete_or_count_bad_messages(platform, box):
    box.count, box.long, box.missing, box.cut = 43, {1, 2, 3}, {21, 29}, {9}
    model = Analyst()
    events = run(platform, model)
    output = result(events)
    assert output['reviewed'] == 41 and output['failed'] == 2 and output['shortened'] == 1
    assert output['partial'] and '41 из 43' in events[-1]['partial_detail']
    assert model.seen == [uid for uid in box.read if uid not in box.missing]


@pytest.mark.parametrize('failure', ['budget', 'network', 'model'])
def test_stop_after_first_batch_preserves_findings(platform, box, failure):
    model = Analyst()
    if failure == 'network':
        box.fail_at = 20
    elif failure == 'budget':
        model.failure = BudgetExceeded('Исчерпан бюджет')
    else:
        model.failure = RuntimeError('no diagnostic secrets')
    events = run(platform, model)
    output = result(events)
    assert output['reviewed'] == 20 and output['partial'] and '405,404' in output['report']
    assert box.closed and events[-1]['partial_detail'] and 'no diagnostic secrets' not in str(events)
    if failure == 'budget':
        assert 'Исчерпан бюджет' in events[-1]['content'] and '405,404' in events[-1]['content']


def test_stop_closes_mailbox_before_next_fetch(platform, box):
    stopped = Event()
    model = Analyst()
    events = []
    for event in platform.runner.run_conversation(TASK, 'test:model', connections=['imap'],
                                                  provider=model, confirm=lambda _: True, cancelled=stopped):
        events.append(event)
        if event.get('detail') == 'Разбираю почту · 20 из 405':
            stopped.set()
    assert box.closed and len(box.read) == len(model.seen) == 20
    assert next(e for e in events if e['type'] == 'skill_result')['status'] == 'cancelled'


def test_followup_and_explicit_limit(platform, box):
    model = Analyst()
    run(platform, model, approve=lambda _: False, session_id='followup')
    events = run(platform, model, task='подтверждаю', session_id='followup')
    assert result(events)['reviewed'] == 405 and set(model.tasks) == {TASK}
    model = Analyst(payload=dict(PAYLOAD, limit=50, query='ALL'))
    output = result(run(platform, model, task='Разбери последние 50 писем'))
    assert output['total'] == 405 and output['selected'] == output['reviewed'] == 50
    assert not output['partial'] and model.seen == list(range(405, 355, -1))


def test_empty_snapshot_and_browser_progress(platform, box):
    box.count = 0
    model = Analyst()
    output = result(run(platform, model))
    assert output['reviewed'] == output['total'] == 0 and not output['partial'] and not model.tasks
    buffer = BrowserRunEvents()
    for i in range(520):
        buffer.put({'type': 'phase', 'phase': 'mail_batch', 'detail': f'Разбираю почту · {i} из 555'})
    assert buffer.read(0, Event())['events'][0]['detail'] == 'Разбираю почту · 519 из 555'
    buffer.put({'type': 'skill_result'})
    assert 'detail' not in buffer.read(0, Event())['events'][0]


def test_real_budget_accounting_stops_before_next_fetch(platform, box, monkeypatch):
    from superagent.core.budgets import snapshot
    from superagent.core.operations import run_history
    from test_budgets import MODEL, answer
    from test_providers import transport

    snapshot(platform.operations, changes={'run': 20000})
    sent = []

    def respond(request):
        sent.append(json.loads(request.content))
        return answer('Сводка первой партии', total=20000)

    transport(monkeypatch, respond)
    events = list(platform.runner.run_conversation(TASK, MODEL, connections=['imap'],
                    quick_action='inbox', confirm=lambda _: True))
    assert len(sent) == 1 and not sent[0].get('tools')
    assert len(box.read) == 20 and box.closed
    assert 'Сводка первой партии' in events[-1]['content'] and '20 из 405' in events[-1]['content']
    row, = run_history([('owner', 'owner', platform.operations.path, True)])['runs']
    assert row['status'] == 'partial' and row['calls'] == 1 and row['total_tokens'] == 20000


def test_browser_chat_confirm_and_poll_multiple_batches(platform, box, monkeypatch):
    import time
    from fastapi.testclient import TestClient
    from superagent.web.app import create_app

    model = Analyst()
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *args: model)
    box.count = 47
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        response = client.post('/api/chat', json={'conversation': True, 'model': 'demo:office',
                'message': TASK, 'transport': 'poll', 'connections': ['imap'], 'quick_action': 'inbox'})
        assert response.is_success, response.text
        path = '/api/chat/runs/' + response.json()['run_id']
        events = []
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            data = client.get(path).json()
            events.extend(data['events'])
            for e in data['events']:
                if e['type'] == 'confirmation':
                    assert not box.queries and e['preview']['account'] == 'test'
                    assert client.post('/api/confirmations/' + e['id'], json={'approved': True}).is_success
            if data['done']:
                break
            time.sleep(.01)
        assert events[-1]['type'] == 'done' and result(events)['reviewed'] == 47
        assert len(model.seen) == 47 and box.queries == [QUERY]
        assert not any('original-content-' in str(e) for e in events)
