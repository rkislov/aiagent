"""Exchange skills, permissions and approval boundaries with simulated mailboxes."""
from copy import deepcopy
from threading import Event
from time import monotonic

import pytest
from fastapi.testclient import TestClient

from superagent.channels import mattermost_confirmation
from superagent.core.chat_connections import tools_for
from superagent.gateway.chat_guides import STARTERS
from superagent.gateway.config import ExchangeOnlineConfig, ExchangeServerConfig
from superagent.gateway.models import Agent
from superagent.integrations import cloud_sources, exchange, exchange_ews
from superagent.schedules import Schedule, Store, execute_due
from superagent.web.app import create_app
from test_runner import Scripted, call


SERVER, ONLINE = 'exchange_server', 'exchange_online'
DRAFT = {'to': ['to@example.invalid'], 'cc': ['copy@example.invalid'],
         'subject': 'Итоги', 'body': 'Добрый день!\nСпасибо за встречу.'}
EVENT = {'subject': 'Обсуждение', 'body': 'План', 'location': 'Офис', 'calendar': '',
         'start': '2026-12-21T11:00:00+03:00', 'end': '2026-12-21T11:30:00+03:00'}
WRITES = {'create_draft': DRAFT, 'create_event': EVENT}
READS = {'inbox': {'unread': True, 'limit': 5}, 'message': {'message_id': 'mail-id'},
         'calendars': {'limit': 5}, 'calendar': {'calendar': 'calendar-id', 'limit': 5,
                                                'start': EVENT['start'], 'end': EVENT['end']},
         'contacts': {'offset': 0, 'limit': 5}}


def tools(source, write=True):
    return {f'{source}_{action}' for action in (READS | WRITES if write else READS)}


@pytest.fixture
def reads(monkeypatch):
    received = []

    def read(cfg, root, action, payload):
        received.append((cfg, action, payload))
        if action == 'message':
            return {'message': {'id': 'mail-id'}}
        key = {'inbox': 'messages', 'calendars': 'calendars', 'calendar': 'events', 'contacts': 'contacts'}[action]
        return {key: []}

    monkeypatch.setattr(cloud_sources, 'run_exchange', read)
    return received


@pytest.fixture
def writes(platform, monkeypatch, reads):
    cfg = platform.config.connections
    cfg.exchange_server = ExchangeServerConfig(enabled=True, username=r'EXAMPLE\person',
                                                password='mock-password', url='https://exchange.invalid')
    cfg.exchange_online = ExchangeOnlineConfig(enabled=True, client_id='12345678-9abc-4def-8012-3456789abcde',
                                                client_secret='mock-secret', refresh_token='mock-refresh')
    calls = []

    def save(source, action, payload):
        calls.append((source, action, payload))
        return 'saved-id'

    monkeypatch.setattr(exchange_ews, 'create_ews_item', lambda cfg, a, p: save(SERVER, a, p))
    monkeypatch.setattr(exchange, 'create_graph_item', lambda cfg, root, a, p: save(ONLINE, a, p))
    return calls


class Chat(Scripted):
    def __init__(self, *calls):
        super().__init__([*calls, {'role': 'assistant', 'content': 'Готово'}])

    def chat(self, messages, tools):
        self.system = messages[0]['content']
        self.remaining = {f['name']: f['parameters']['properties'] for t in tools
                          if (f := t['function'])['name'].startswith('exchange_')}
        if not hasattr(self, 'schemas'):
            self.schemas = self.remaining
            self.exchange = set(self.schemas)
        return super().chat(messages, tools)


def one_scope(events, first_skill):
    approval, = [e for e in events if e['type'] == 'confirmation']
    assert approval['skill'] == 'exchange_access'
    assert approval['exchange_scope']['first_skill'] == first_skill
    assert 'mock-' not in str(approval)
    return approval


def defaults(approval, source, expected):
    account, = [a for a in approval['exchange_scope']['accounts'] if a['source'] == source]
    assert account['service'] and 'account' in account and 'server' in account
    assert {a['name'] for a in account['actions']} == expected
    assert all(a['title'] and type(a['selected']) is bool for a in account['actions'])
    return {a['name'] for a in account['actions'] if a['selected']}


def statuses(events):
    return [e['status'] for e in events if e['type'] == 'skill_result']


def test_exchange_full_browser_turn_one_decision(platform, writes, reads, monkeypatch):
    chat = Chat(*(call(f'{SERVER}_{action}', payload) for action, payload in (READS | WRITES).items()))
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: chat)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        start = client.post('/api/chat', json={'conversation': True, 'model': 'demo:office',
                            'message': 'Разбери почту, проверь расписание и контакты, сохрани черновик и встречу.',
                            'connections': [SERVER], 'transport': 'poll'})
        assert start.is_success, start.text
        path = '/api/chat/runs/' + start.json()['run_id']
        deadline = monotonic() + 8
        events = []
        cursor = 0
        while monotonic() < deadline:
            batch = client.get(path, params={'after': cursor, 'wait_ms': 500}).json()
            cursor = batch['cursor']
            events.extend(batch['events'])
            for event in batch['events']:
                assert event['type'] != 'error', event
                if event['type'] == 'confirmation':
                    assert not reads and not writes
                    assert event['skill'] == 'exchange_access'
                    assert client.get('/api/confirmations').json() == [event]
                    result = client.post('/api/confirmations/' + event['id'],
                                         json={'approved': True, 'exchange_tools': sorted(tools(SERVER))})
                    assert result.is_success, result.text
            if batch['done']:
                break
        assert batch['done'] and client.get('/api/confirmations').json() == []
        one_scope(events, 'exchange_server_inbox')
        assert statuses(events) == ['ok'] * 7
        assert [action for _, action, _ in reads] == list(READS)
        assert [action for _, action, _ in writes] == list(WRITES)
        entry, = platform.audit.query(skill='exchange_access')
        assert entry['output'] == {'allowed': sorted(tools(SERVER))}


def test_stop_after_exchange_approval_prevents_write(platform, writes):
    stop = Event()
    events = []
    for event in platform.runner.run_conversation('Черновик', 'demo:office', connections=[SERVER],
            provider=Chat(call('exchange_server_create_draft', DRAFT)), confirm=lambda _: True, cancelled=stop):
        events.append(event)
        if event['type'] == 'skill_start':
            stop.set()
    assert statuses(events) == ['cancelled']
    assert not writes


def turn(platform, *calls, decision=True, **kwargs):
    kwargs.setdefault('connections', [SERVER])
    kwargs.setdefault('confirm', lambda _: decision)
    return list(platform.runner.run_conversation('Обработай', 'demo:office', provider=Chat(*calls), **kwargs))


@pytest.mark.parametrize('source', [SERVER, ONLINE])
@pytest.mark.parametrize('action', list(WRITES))
@pytest.mark.parametrize('decision', [False, None, {'approved': True}, True])
def test_exchange_approval(platform, writes, source, action, decision):
    platform.config.connections.exchange_online.allow_writes = True
    name = f'{source}_{action}'
    payload = WRITES[action]
    chat = Chat(call(name, payload))
    before = []

    def confirm(approval):
        before.append(list(writes))
        return decision

    events = list(platform.runner.run_conversation('Сохрани', 'demo:office', connections=[source],
                                                   provider=chat, confirm=confirm))
    assert chat.exchange == tools(source)
    assert before == [[]]
    approval = one_scope(events, name)
    assert approval['input'] == payload
    assert defaults(approval, source, tools(source)) == tools(source, write=False) | {name}
    preview = approval['preview']
    assert preview['notice'] and preview['service']
    expected = dict(payload)
    if action == 'create_event':
        expected['calendar'] = 'Основной календарь'
    assert expected.items() <= preview.items()
    if source == SERVER:
        assert preview['server'] == platform.config.connections.exchange_server.url
        assert preview['account'] == platform.config.connections.exchange_server.username
    result, = [e for e in events if e['type'] == 'skill_result']
    assert platform.audit.query(skill=name)[0]['status'] == result['status']
    if decision is True:
        assert result['status'] == 'ok'
        assert writes == [(source, action, payload)]
        output = result['output']
        assert output['id'] == 'saved-id' and output['saved'] is True
        assert output['sent' if action == 'create_draft' else 'invitations_sent'] is False
    else:
        assert result['status'] == 'denied' and not writes


@pytest.mark.parametrize('source', [SERVER, ONLINE])
def test_exchange_read_actions(platform, writes, reads, source):
    chat = Chat(*(call(f'{source}_{action}', payload) for action, payload in READS.items()))
    events = list(platform.runner.run_conversation('Прочитай', 'demo:office', connections=[source],
                                                   provider=chat, confirm=lambda _: True))
    assert chat.exchange == tools(source, write=source == SERVER)
    approval = one_scope(events, f'{source}_inbox')
    assert approval['input'] == READS['inbox']
    assert defaults(approval, source, chat.exchange) == tools(source, write=False)
    account, = approval['exchange_scope']['accounts']
    if source == SERVER:
        assert account['server'] == platform.config.connections.exchange_server.url
        assert account['account'] == platform.config.connections.exchange_server.username
    assert statuses(events) == ['ok'] * len(READS)
    assert reads == [(getattr(platform.config.connections, source), k, v) for k, v in READS.items()]
    assert not writes


@pytest.mark.parametrize('decision', [False, None, {'approved': True}, frozenset(),
                                      frozenset({'exchange_server_inbox', 'exchange_online_inbox'})])
def test_exchange_refusal_covers_retries_and_other_actions(platform, writes, reads, decision):
    events = turn(platform, call('exchange_server_inbox', READS['inbox']),
                  call('exchange_server_inbox', READS['inbox']), call('exchange_server_contacts', READS['contacts']),
                  call('exchange_server_create_draft', DRAFT), decision=decision)
    one_scope(events, 'exchange_server_inbox')
    assert statuses(events) == ['denied'] * 4
    assert not reads and not writes


def test_exchange_authorization_ends_after_one_message(platform, writes, reads):
    for decision in (True, False, True):
        events = turn(platform, call('exchange_server_inbox', READS['inbox']),
                      call('exchange_server_message', READS['message']), session_id='same-chat', decision=decision)
        one_scope(events, 'exchange_server_inbox')
        assert statuses(events) == ['ok' if decision else 'denied'] * 2
    assert [action for _, action, _ in reads] == ['inbox', 'message'] * 2
    assert not writes


def test_exchange_first_batch_defaults_exclude_later_writes(platform, writes, reads):
    batch = call('exchange_server_inbox', READS['inbox'])
    draft, = call('exchange_server_create_draft', DRAFT)['tool_calls']
    batch['tool_calls'].append({**draft, 'id': 'batch_2'})
    events = turn(platform, batch, call('exchange_server_create_event', EVENT))
    approval = one_scope(events, 'exchange_server_inbox')
    assert defaults(approval, SERVER, tools(SERVER)) == tools(SERVER, write=False) | {'exchange_server_create_draft'}
    assert statuses(events) == ['ok', 'ok', 'denied']
    assert len(reads) == 1 and writes == [(SERVER, 'create_draft', DRAFT)]


def test_exchange_planned_writes_only_suggest_first_approval_defaults(platform, writes, reads):
    chat = Chat(call('exchange_server_inbox', READS['inbox'] | {'planned_writes': ['create_draft']}),
                call('exchange_server_contacts', READS['contacts'] | {'planned_writes': ['create_event']}),
                call('exchange_server_create_draft', DRAFT), call('exchange_server_create_event', EVENT))
    events = list(platform.runner.run_conversation('Подготовь черновик', 'demo:office', provider=chat,
                                                   connections=[SERVER, ONLINE], confirm=lambda _: True))
    approval = one_scope(events, 'exchange_server_inbox')
    planned = chat.schemas['exchange_server_inbox']['planned_writes']
    assert set(planned['items']['enum']) == set(WRITES)
    assert 'planned_writes' not in chat.schemas['exchange_online_inbox']
    assert 'planned_writes' not in chat.schemas['exchange_server_create_draft']
    assert set(chat.remaining) == tools(SERVER, write=False) | {'exchange_server_create_draft'}
    assert 'planned_writes' not in chat.remaining['exchange_server_inbox']
    assert defaults(approval, SERVER, tools(SERVER)) == tools(SERVER, write=False) | {'exchange_server_create_draft'}
    assert approval['input'] == READS['inbox']
    assert statuses(events) == ['ok', 'ok', 'ok', 'denied']
    assert [payload for _, _, payload in reads] == [READS['inbox'], READS['contacts']]
    assert writes == [(SERVER, 'create_draft', DRAFT)]


@pytest.mark.parametrize('source, planned', [(ONLINE, ['create_draft']), (SERVER, ['send']), (SERVER, 'create_event')])
def test_exchange_rejects_unavailable_or_invalid_write_plan(platform, writes, reads, source, planned):
    events = turn(platform, call(f'{source}_inbox', READS['inbox'] | {'planned_writes': planned}),
                  connections=[source])
    assert statuses(events) == ['error']
    assert not any(e['type'] == 'confirmation' for e in events)
    assert not reads and not writes


@pytest.mark.parametrize('kind', ['draft', 'event'])
def test_exchange_selected_guide_includes_requested_action_after_read(platform, writes, reads, kind):
    action = 'create_' + kind
    name = f'{SERVER}_{action}'
    events = turn(platform, call('exchange_server_contacts', READS['contacts']), call(name, WRITES[action]),
                  selected_guides=['starter:exchange-' + kind])
    approval = one_scope(events, 'exchange_server_contacts')
    assert defaults(approval, SERVER, tools(SERVER)) == tools(SERVER, write=False) | {name}
    assert statuses(events) == ['ok', 'ok']
    assert len(reads) == 1 and writes == [(SERVER, action, WRITES[action])]


@pytest.mark.parametrize('action', list(WRITES))
def test_exchange_same_write_only_saved_once(platform, writes, action):
    name = f'{SERVER}_{action}'
    payload = WRITES[action]
    events = turn(platform, call(name, payload), call(name, dict(reversed(payload.items()))),
                  call(name, payload | {'subject': 'Другая тема'}))
    one_scope(events, name)
    assert statuses(events)[0] == 'ok'
    assert writes == [(SERVER, action, payload), (SERVER, action, payload | {'subject': 'Другая тема'})]


def test_exchange_no_automatic_duplicate_after_uncertain_write(platform, writes, monkeypatch):
    def timeout(cfg, action, payload):
        writes.append((SERVER, action, payload))
        raise TimeoutError('No confirmation from Exchange')

    monkeypatch.setattr(exchange_ews, 'create_ews_item', timeout)
    events = turn(platform, call('exchange_server_create_event', EVENT), call('exchange_server_create_event', EVENT))
    one_scope(events, 'exchange_server_create_event')
    assert statuses(events) == ['error', 'denied']
    assert writes == [(SERVER, 'create_event', EVENT)]


@pytest.mark.parametrize('explicit', [True, False])
def test_exchange_action_selection_is_scoped_to_account(platform, writes, reads, explicit):
    decision = frozenset({'exchange_server_inbox', 'exchange_online_contacts',
                          'exchange_server_create_event'}) if explicit else True
    events = turn(platform, call('exchange_server_inbox', READS['inbox']),
                  call('exchange_server_contacts', READS['contacts']), call('exchange_online_contacts', READS['contacts']),
                  call('exchange_server_create_event', EVENT), connections=[SERVER, ONLINE], decision=decision)
    approval = one_scope(events, 'exchange_server_inbox')
    assert defaults(approval, SERVER, tools(SERVER)) == tools(SERVER, write=False)
    assert defaults(approval, ONLINE, tools(ONLINE, write=False)) == set()
    assert statuses(events) == (['ok', 'denied', 'ok', 'ok'] if explicit else ['ok', 'ok', 'denied', 'denied'])
    expected = platform.config.connections.exchange_online if explicit else platform.config.connections.exchange_server
    assert reads == [(platform.config.connections.exchange_server, 'inbox', READS['inbox']),
                     (expected, 'contacts', READS['contacts'])]
    assert writes == ([(SERVER, 'create_event', EVENT)] if explicit else [])


def test_exchange_scope_never_includes_ungranted_agent_actions(platform, writes, reads):
    platform.registry.save_agent(Agent(name='reader', instructions='Читай', model='demo:office',
                                       skills=['exchange_server_inbox']))
    events = turn(platform, call('exchange_server_inbox', READS['inbox']),
                  call('exchange_server_create_event', EVENT), attached_agent='reader',
                  selected_guides=['starter:exchange-event'])
    approval = one_scope(events, 'exchange_server_inbox')
    assert defaults(approval, SERVER, {'exchange_server_inbox'}) == {'exchange_server_inbox'}
    assert statuses(events) == ['ok', 'error']
    assert len(reads) == 1 and not writes


@pytest.mark.parametrize('field, value', [('enabled', False), ('username', 'new-person')])
def test_exchange_connection_change_voids_remaining_actions(platform, writes, reads, field, value):
    chat = Chat(call('exchange_server_inbox', READS['inbox']), call('exchange_server_contacts', READS['contacts']),
                call('exchange_server_create_event', EVENT))
    events = []
    for event in platform.runner.run_conversation('Обработай', 'demo:office', provider=chat, connections=[SERVER],
                                                  confirm=lambda _: frozenset(tools(SERVER))):
        events.append(event)
        if event['type'] == 'skill_result' and event['skill'] == 'exchange_server_inbox':
            setattr(platform.config.connections.exchange_server, field, value)
    one_scope(events, 'exchange_server_inbox')
    assert statuses(events)[0] == 'ok' and 'ok' not in statuses(events)[1:]
    assert len(reads) == 1 and not writes


def test_exchange_connection_changed_during_confirmation_blocks_first_read(platform, writes, reads):
    def switch(_):
        platform.config.connections.exchange_server.username = 'new-person'
        return True

    events = turn(platform, call('exchange_server_inbox', READS['inbox']),
                  call('exchange_server_message', READS['message']), confirm=switch)
    one_scope(events, 'exchange_server_inbox')
    assert 'ok' not in statuses(events)
    assert not reads and not writes


def test_exchange_nonchat_retains_individual_approvals(platform, writes, reads):
    events = turn(platform, call('exchange_server_inbox', READS['inbox']),
                  call('exchange_server_create_draft', DRAFT), source='api')
    approvals = [e for e in events if e['type'] == 'confirmation']
    assert [e['skill'] for e in approvals] == ['exchange_server_inbox', 'exchange_server_create_draft']
    assert not any('exchange_scope' in e for e in approvals)
    assert statuses(events) == ['ok', 'ok']
    assert len(reads) == 1 and writes == [(SERVER, 'create_draft', DRAFT)]


def test_exchange_write_requires_one_immutable_plan(platform, writes):
    hub = platform.runner.builtins
    platform.config.connections.exchange_online.allow_writes = True
    for source in (SERVER, ONLINE):
        for action, payload in WRITES.items():
            name = f'{source}_{action}'
            with pytest.raises(PermissionError):
                hub.run(name, payload)
            with pytest.raises(PermissionError):
                cloud_sources.run_cloud(hub, name, payload)
    draft = deepcopy(DRAFT)
    plan = hub.prepare_write('exchange_server_create_draft', draft)
    plan.preview['to'].clear()
    draft['cc'].clear()
    for decision in (False, None, {'approved': True}):
        with pytest.raises(PermissionError):
            plan.execute(confirmed=decision)
    assert not writes
    plan.execute(confirmed=True)
    with pytest.raises(PermissionError):
        plan.execute(confirmed=True)
    assert writes == [(SERVER, 'create_draft', DRAFT)]


def test_exchange_rejects_stale_connection(platform, writes):
    plan = platform.runner.builtins.prepare_write('exchange_server_create_event', EVENT)
    platform.config.connections.exchange_server.username = 'other'
    with pytest.raises(ValueError, match='изменилось'):
        plan.execute(confirmed=True)
    with pytest.raises(PermissionError):
        plan.execute(confirmed=True)
    assert not writes


def test_exchange_test_routes_and_channel_cannot_write(platform, writes):
    platform.config.connections.exchange_online.allow_writes = True
    confirm = mattermost_confirmation(None, '', None, {}, set(), Event(), 0)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        for source in (SERVER, ONLINE):
            for action, payload in WRITES.items():
                name = f'{source}_{action}'
                assert confirm({'skill': name}) is False
                assert client.post(f'/api/connections/{name}/test', json=payload).status_code == 400
                draft = {'name': name, 'metadata': '', 'code': '', 'input': payload, 'confirmed': True}
                response = client.post('/api/skills/test', json=draft)
                assert response.status_code == 400 and 'подтверждения' in response.text
    assert not writes


def test_exchange_schedule_read_grant_cannot_save_drafts_or_events(platform, writes, monkeypatch):
    chat = Chat(*(call(f'{SERVER}_{k}', v) for k, v in WRITES.items()))
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: chat)
    store = Store(platform.root)
    job = store.save(Schedule(name='План', message='План', connections=[SERVER], allow_reads=True))
    with store.connect() as db:
        db.execute('UPDATE jobs SET next_run=0 WHERE id=?', (job,))
    execute_due(platform, Event())
    assert store.list()[0]['status'] == 'needs_confirmation'
    for action in WRITES:
        assert platform.audit.query(skill=f'{SERVER}_{action}')[0]['status'] == 'denied'
    assert not writes


@pytest.mark.parametrize('action, changes', [
    ('create_draft', {'to': ['broken']}), ('create_draft', {'cc': ['user@example.invalid\nBcc: other']}),
    ('create_draft', {'body': ' '}), ('create_draft', {'subject': 'X\r\nY'}), ('create_draft', {'send': True}),
    ('create_event', {'calendar': '../bad'}), ('create_event', {'start': '2026-12-21T11:00:00'}),
    ('create_event', {'end': EVENT['start']}), ('create_event', {'attendees': ['person@example.invalid']}),
])
def test_exchange_rejects_invalid_writes(platform, writes, action, changes):
    with pytest.raises(ValueError):
        platform.runner.builtins.prepare_write(f'{SERVER}_{action}', WRITES[action] | changes)
    assert not writes


@pytest.mark.parametrize('selected, agent, enabled, expected', [
    ([], None, True, set()),
    ([SERVER], 'reader', True, {'exchange_server_inbox'}),
    ([ONLINE], 'writer', True, set()),
    ([SERVER], 'writer', False, set()),
    ([ONLINE], None, True, tools(ONLINE, write=False)),
])
def test_exchange_guide_cannot_grant_access(platform, writes, selected, agent, enabled, expected):
    platform.config.connections.exchange_server.enabled = enabled
    if agent:
        skills = ['exchange_server_inbox' if agent == 'reader' else 'exchange_server_create_draft']
        platform.registry.save_agent(Agent(name=agent, model='demo:office', instructions='Помоги', skills=skills))
    source = ONLINE if selected == [ONLINE] and not agent else SERVER
    if not enabled or source == ONLINE:
        with pytest.raises(ValueError):
            platform.runner.builtins.prepare_write(f'{source}_create_draft', DRAFT)
    guide = 'starter:exchange-draft'
    chat = Chat(call(f'{source}_create_draft', DRAFT))
    events = list(platform.runner.run_conversation('Составь письмо', 'demo:office', attached_agent=agent,
                                                   connections=selected, selected_guides=[guide],
                                                   provider=chat, confirm=lambda _: True))
    assert STARTERS[guide].instructions in chat.system
    assert chat.exchange == expected
    assert not writes and not any(e['type'] == 'confirmation' for e in events)
    assert [e['status'] for e in events if e['type'] == 'skill_result'] == ['error']


def test_exchange_workspace_and_template(platform, writes):
    platform.registry.save_agent(Agent(name='briefing', instructions='План', model='demo:office',
                                       template_id='morning_briefing'))
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        workspace = client.get('/api/workspace').json()
        guides = {g['name']: g for g in workspace['starter_guides'] if g['name'].startswith('starter:exchange-')}
        assert set(guides) == {'starter:exchange-' + n for n in ('mail', 'calendar', 'contacts', 'draft', 'event')}
        for name, guide in guides.items():
            assert guide['builtin'] and 'instructions' not in guide
            preview = client.get('/api/chat/guides/' + name).json()
            assert guide['instruction_hash'] == preview['instruction_hash']
            assert preview['instructions'] == STARTERS[name].instructions
        configured = {c['id']: set(c['tools']) for c in workspace['chat_connections'] if c['enabled']}
        assert configured[SERVER] == tools(SERVER)
        assert configured[ONLINE] == tools(ONLINE, write=False)
        assert set(workspace['exchange_access']['briefing']) == tools(SERVER, write=False) | tools(ONLINE, write=False)
    chat = Chat()
    list(platform.runner.run_conversation('План', 'demo:office', attached_agent='briefing',
                                          connections=[SERVER], provider=chat))
    assert chat.exchange == tools(SERVER, write=False)
    platform.registry.save_agent(Agent(name='briefing', instructions='План', model='demo:office',
                                       template_id='morning_briefing', skills=['exchange_server_create_event']))
    chat = Chat()
    list(platform.runner.run_conversation('План', 'demo:office', attached_agent='briefing',
                                          connections=[SERVER], provider=chat))
    assert chat.exchange == tools(SERVER, write=False) | {'exchange_server_create_event'}
    assert set(tools_for(platform.config, [ONLINE])) == tools(ONLINE, write=False)
    platform.config.connections.exchange_online.allow_writes = True
    assert set(tools_for(platform.config, [ONLINE])) == tools(ONLINE)
    assert not writes
