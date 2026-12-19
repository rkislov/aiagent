"""Exchange skills, permissions and approval boundaries with simulated mailboxes."""
from copy import deepcopy
from threading import Event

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
def writes(platform, monkeypatch):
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
    monkeypatch.setattr(cloud_sources, 'run_exchange', lambda *args: pytest.fail('Unexpected mailbox read'))
    return calls


class Chat(Scripted):
    def __init__(self, *calls):
        super().__init__([*calls, {'role': 'assistant', 'content': 'Готово'}])

    def chat(self, messages, tools):
        self.system = messages[0]['content']
        self.exchange = {t['function']['name'] for t in tools if t['function']['name'].startswith('exchange_')}
        return super().chat(messages, tools)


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
    approval, = [e for e in events if e['type'] == 'confirmation']
    assert approval['skill'] == name
    preview = approval['preview']
    assert preview['notice'] and preview['service']
    expected = dict(payload)
    if action == 'create_event':
        expected['calendar'] = 'Основной календарь'
    assert expected.items() <= preview.items()
    if source == SERVER:
        assert preview['server'] == platform.config.connections.exchange_server.url
        assert preview['account'] == platform.config.connections.exchange_server.username
    assert 'mock-' not in str(approval)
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
def test_exchange_read_actions(platform, writes, source, monkeypatch):
    received = []

    def read(cfg, root, action, payload):
        received.append((cfg, action, payload))
        if action == 'message':
            return {'message': {'id': 'mail-id'}}
        key = {'inbox': 'messages', 'calendars': 'calendars', 'calendar': 'events', 'contacts': 'contacts'}[action]
        return {key: []}

    monkeypatch.setattr(cloud_sources, 'run_exchange', read)
    chat = Chat(*(call(f'{source}_{action}', payload) for action, payload in READS.items()))
    events = list(platform.runner.run_conversation('Прочитай', 'demo:office', connections=[source],
                                                   provider=chat, confirm=lambda _: True))
    assert chat.exchange == tools(source, write=source == SERVER)
    assert [e['status'] for e in events if e['type'] == 'skill_result'] == ['ok'] * len(READS)
    assert received == [(getattr(platform.config.connections, source), k, v) for k, v in READS.items()]
    assert not writes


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
