import asyncio
import copy
import json
import threading
import time
import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from superagent.web.app import create_app
from superagent.core.conversations import import_agent_history
from superagent.integrations.office import OFFICE_TOOLS
from superagent.integrations.schedule_tools import SCHEDULE_TOOLS
CHAT_UTILITIES=SCHEDULE_TOOLS|OFFICE_TOOLS|{'dialog_search','image_generate','presentation_create'}


class Recorder:
    def __init__(self):self.calls=[]
    def chat(self,messages,tools):
        self.calls.append((copy.deepcopy(messages),copy.deepcopy(tools)))
        return {'role':'assistant','content':'ready'}


def test_attach_detach_preserves_history_and_removes_tools(platform):
    provider=Recorder()
    events=list(platform.runner.run_conversation('Remember secret-context-123','demo:office',provider=provider))
    session=events[0]['session_id']
    assert {t['function']['name'] for t in provider.calls[-1][1]}==CHAT_UTILITIES
    list(platform.runner.run_conversation('Use that context','demo:office',attached_agent='office_assistant',session_id=session,provider=provider))
    assert 'secret-context-123' in json.dumps(provider.calls[-1][0])
    assert 'email_filter' in {t['function']['name'] for t in provider.calls[-1][1]}
    list(platform.runner.run_conversation('Continue without agent','demo:office',session_id=session,provider=provider))
    assert {t['function']['name'] for t in provider.calls[-1][1]}==CHAT_UTILITIES
    assert 'Use that context' in json.dumps(provider.calls[-1][0])
    assert not any(k.startswith('_') for m in provider.calls[-1][0] for k in m)
    history=platform.runner.conversation_memory().load(session)
    assert [m['_speaker'] for m in history if m['role']=='assistant']==['plain_chat','office_assistant','plain_chat']
    assert len(platform.runner.conversation_memory().sessions('__conversation__'))==1
    assert platform.runner.memory(platform.registry.agents['office_assistant']).sessions('office_assistant')==[]


def test_legacy_conversation_can_be_continued_without_agent(platform):
    provider=Recorder()
    events=list(platform.runner.run('office_assistant','legacy-context',provider=provider))
    old_id=events[0]['session_id']
    new_id=import_agent_history(platform,'office_assistant',old_id)
    list(platform.runner.run_conversation('continue','demo:office',session_id=new_id,provider=provider))
    assert 'legacy-context' in json.dumps(provider.calls[-1][0])
    assert len(platform.runner.memory(platform.registry.agents['office_assistant']).load(old_id))==2
    assert len(platform.runner.conversation_memory().load(new_id))==4


def test_poll_delivers_confirmation_before_action_is_approved(platform,monkeypatch):
    class Provider:
        def chat(self,messages,tools):
            if any(m['role']=='tool' for m in messages):return {'role':'assistant','content':'declined'}
            return {'role':'assistant','content':None,'tool_calls':[{'id':'call_test','type':'function','function':{'name':'imap_read','arguments':json.dumps({'folder':'INBOX','query':'ALL','limit':1})}}]}
    agent=platform.registry.agents['office_assistant'];agent.skills=['imap_read'];agent.confirmation_required=[]
    monkeypatch.setattr('superagent.core.agent_loop.make_provider',lambda *a:Provider())
    # create_app does not re-scan this registry during the request.
    with TestClient(create_app(platform,authentication=False),base_url="http://localhost") as client:
        response=client.post('/api/chat',json={'agent':agent.name,'message':'read mail','transport':'poll'})
        assert response.status_code==200,response.text
        run=response.json()['run_id'];events=[]
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            data=client.get('/api/chat/runs/'+run).json();events+=data['events']
            if any(e['type']=='confirmation' for e in events):break
            time.sleep(.01)
        approval=next(e for e in events if e['type']=='confirmation')
        assert client.post('/api/confirmations/'+approval['id'],json={'approved':False}).status_code==200
        while time.monotonic()<deadline:
            data=client.get('/api/chat/runs/'+run).json();events+=data['events']
            if data['done']:break
            time.sleep(.01)
        assert any(e['type']=='done' and e['content']=='declined' for e in events)
        assert any(e['type']=='skill_result' and e['status']=='denied' for e in events)


def test_plain_chat_api_and_connection_examples(platform):
    with TestClient(create_app(platform,authentication=False),base_url="http://localhost") as client:
        example=client.get('/api/connection-examples').json()['imap_read']
        assert example=={'folder':'INBOX','query':'ALL','limit':5}
        r=client.post('/api/chat',json={'conversation':True,'model':'demo:office','message':'hello'})
        assert r.status_code==200 and '"type": "done"' in r.text
        chats=client.get('/api/conversations').json()
        assert len(chats)==1 and chats[0]['scope']=='conversation'
        history=client.get('/api/conversations/'+chats[0]['id']).json()
        assert history[0]['content']=='hello'
        assert history[1]['_speaker']=='plain_chat'


def test_unpolled_run_finishes_and_rejects_duplicate_send(platform, monkeypatch):
    gate = threading.Event()
    result = 'а' * 600

    class Provider:
        def stream(self, messages, tools):
            assert gate.wait(5)
            for letter in result:
                yield {'type': 'delta', 'text': letter}
            yield {'type': 'message', 'message': {'role': 'assistant', 'content': result}}

    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *args: Provider())
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        draft = {'conversation': True, 'model': 'demo:office', 'message': 'first', 'transport': 'poll'}
        first = client.post('/api/chat', json=draft)
        assert first.status_code == 200
        session = first.json()['session_id']
        try:
            duplicate = client.post('/api/chat', json={**draft, 'session_id': session, 'message': 'duplicate'})
            assert duplicate.status_code == 409
        finally:
            gate.set()

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            history = client.get('/api/conversations/' + session).json()
            if any(message['role'] == 'assistant' for message in history):
                break
            time.sleep(.02)
        assert [message['content'] for message in history] == ['first', result]
        run = first.json()['run_id']
        while time.monotonic() < deadline:
            batch = client.get('/api/chat/runs/' + run).json()
            if any(event['type'] == 'done' and event['content'] == result for event in batch['events']):
                break
            time.sleep(.02)
        else:
            raise AssertionError('Run did not deliver the complete answer')


def test_cancel_closes_image_request_and_releases_dialog(platform, monkeypatch):
    started = threading.Event()
    closed = threading.Event()

    async def stalled_request(request):
        assert request.url.path.endswith('/images/generations')
        started.set()
        try:
            await asyncio.Future()
        finally:
            closed.set()

    http_client = httpx.AsyncClient
    monkeypatch.setattr('superagent.integrations.model_media.httpx.AsyncClient', lambda **kwargs:
                        http_client(transport=httpx.MockTransport(stalled_request), **kwargs))
    platform.config.providers['openai'].base_url = 'http://localhost:9000/v1'

    class Model:
        def chat(self, messages, tools):
            if messages[-1]['content'] == 'next':
                return {'role': 'assistant', 'content': 'dialog is available'}
            return {'role': 'assistant', 'content': None, 'tool_calls': [{
                'id': 'image', 'type': 'function', 'function': {
                    'name': 'image_generate',
                    'arguments': json.dumps({'prompt': 'test', 'size': '1024x1024'}),
                },
            }]}

    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *args: Model())
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as client:
        draft = {'conversation': True, 'model': 'openai:vision', 'message': 'draw', 'transport': 'poll'}
        first = client.post('/api/chat', json=draft)
        assert first.is_success
        run = '/api/chat/runs/' + first.json()['run_id']
        session = first.json()['session_id']
        assert started.wait(3)
        assert client.post(run + '/cancel', json={}).is_success
        assert closed.wait(2)
        deadline = time.monotonic() + 3
        events = []
        while time.monotonic() < deadline:
            batch = client.get(run).json()
            events.extend(batch['events'])
            if batch['done']:
                break
            time.sleep(.02)
        else:
            raise AssertionError('Cancellation did not complete')
        assert events[-1] == {'type': 'cancelled'}
        assert not list((platform.root / 'data/images').glob('*.png'))
        response = client.post('/api/chat', json={**draft, 'session_id': session, 'message': 'next', 'transport': 'stream'})
        assert response.is_success and 'dialog is available' in response.text


@pytest.mark.parametrize('stall_at', ['headers', 'first_token', 'fallback'])
def test_cancel_closes_model_request_while_thinking(platform, monkeypatch, stall_at):
    from test_providers import responses_sse

    started = threading.Event()
    closed = threading.Event()

    async def stall():
        started.set()
        try:
            await asyncio.Future()
        finally:
            closed.set()

    class StalledStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            await stall()
            yield b''

    async def call_model(request):
        body = json.loads(request.content)
        if body['input'][-1]['content'] == 'next':
            return httpx.Response(200, text=responses_sse('Available'))
        if stall_at == 'first_token':
            return httpx.Response(200, stream=StalledStream())
        if stall_at == 'fallback' and body['stream']:
            return httpx.Response(500)
        await stall()

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kwargs:
                        original(transport=httpx.MockTransport(call_model), **kwargs))
    platform.config.providers['openai'].api_key = SecretStr('local-test-key')
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as client:
        draft = {'conversation': True, 'model': 'openai:chat-latest', 'message': 'think', 'transport': 'poll'}
        first = client.post('/api/chat', json=draft)
        assert first.is_success
        run = '/api/chat/runs/' + first.json()['run_id']
        session = first.json()['session_id']
        assert started.wait(3)
        assert client.post(run + '/cancel', json={}).is_success
        assert closed.wait(2)
        deadline = time.monotonic() + 3
        events = []
        while time.monotonic() < deadline:
            batch = client.get(run).json()
            events.extend(batch['events'])
            if batch['done']:
                break
            time.sleep(.02)
        else:
            raise AssertionError('Cancellation did not complete')
        assert [event['type'] for event in events] == ['session', 'phase', 'cancelled']
        assert [message['role'] for message in client.get('/api/conversations/' + session).json()] == ['user']
        assert any(row['kind'] == 'model' for row in platform.audit.query(status='cancelled'))
        response = client.post('/api/chat', json={**draft, 'session_id': session, 'message': 'next', 'transport': 'stream'})
        assert response.is_success and 'Available' in response.text


def test_poll_and_conversation_history_are_isolated(platform):
    import pyotp
    app=create_app(platform)
    with TestClient(app,base_url='http://localhost') as alice,TestClient(app,base_url='http://localhost') as bob:
        alice.post('/api/auth/setup',json={'username':'alice','password':'alice-long-password'})
        def login(client,name,password):
            data=client.post('/api/auth/login',json={'username':name,'password':password}).json()
            assert client.post('/api/auth/verify',json={'challenge':data['challenge'],'code':pyotp.TOTP(data['secret']).now()}).status_code==200
        login(alice,'alice','alice-long-password')
        assert alice.post('/api/users',json={'username':'bobby','password':'bobby-long-password'}).status_code==200
        login(bob,'bobby','bobby-long-password')
        run=alice.post('/api/chat',json={'conversation':True,'model':'demo:office','message':'private-conversation','transport':'poll'}).json()['run_id']
        assert bob.get('/api/chat/runs/'+run).status_code==404
        assert bob.post('/api/chat/runs/'+run+'/cancel',json={}).status_code==404
        assert bob.post('/api/chat/runs/'+run+'/clarify',json={'text':'not mine'}).status_code==404
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            data=alice.get('/api/chat/runs/'+run).json()
            if data['done']:break
            time.sleep(.01)
        conversations=alice.get('/api/conversations').json();assert len(conversations)==1
        id_=conversations[0]['id']
        assert bob.get('/api/conversations').json()==[]
        assert bob.get('/api/conversations/'+id_).json()==[]
        archive = '/api/dialog-history/archive'
        request = {'session_id': id_, 'archived': True}
        original = alice.get('/api/conversations/' + id_).json()
        assert bob.put(archive, json=request).status_code == 404
        assert alice.put(archive, json=request).status_code == 204
        assert alice.get('/api/conversations').json() == []
        assert bob.get('/api/conversations?archived=true').json() == []
        archived = alice.get('/api/conversations?archived=true').json()
        assert len(archived) == 1 and archived[0]['id'] == id_ and archived[0]['archived_at']
        assert alice.put(archive, json={**request, 'archived': False}).status_code == 204
        assert alice.get('/api/conversations?archived=true').json() == []
        assert alice.get('/api/conversations').json() == conversations
        assert alice.get('/api/conversations/' + id_).json() == original


def test_plain_chat_exposes_enabled_read_connections_only(platform):
    provider=Recorder()
    platform.config.connections.imap.enabled=True
    platform.config.connections.imap.host='mail.example.com'
    platform.config.connections.imap.username='alice'
    platform.config.connections.jira.enabled=True
    platform.config.connections.ssh.enabled=True
    events=list(platform.runner.run_conversation('Check my mail','demo:office',provider=provider))
    offered={t['function']['name'] for t in provider.calls[-1][1]}
    assert {'imap_read','jira_search','jira_issue'}<=offered
    assert not {'ssh_run','jira_create_issue','jira_update_issue','caldav_read','web_search'}&offered
    session=events[0]['session_id']
    list(platform.runner.run_conversation('Disable sources','demo:office',session_id=session,connections=[],provider=provider))
    assert {t['function']['name'] for t in provider.calls[-1][1]}==CHAT_UTILITIES
    assert platform.runner.conversation_memory().load(session)[-2]['_connections']==[]
    list(platform.runner.run_conversation('Mail only','demo:office',connections=['imap'],provider=provider))
    assert {t['function']['name'] for t in provider.calls[-1][1]}=={'imap_read'}|CHAT_UTILITIES


def test_plain_chat_requires_confirmation_before_mail_read(platform,monkeypatch):
    class MailProvider:
        def chat(self,messages,tools):
            if any(m['role']=='tool' for m in messages):return {'role':'assistant','content':'finished'}
            assert any(t['function']['name']=='imap_read' for t in tools)
            return {'role':'assistant','content':None,'tool_calls':[{'id':'mail','type':'function','function':{'name':'imap_read','arguments':'{"folder":"INBOX","query":"ALL","limit":1}'}}]}
    platform.config.connections.imap.enabled=True
    read=[]
    monkeypatch.setattr(platform.runner.builtins,'run',lambda *a:read.append(a) or {'messages':[]})
    list(platform.runner.run_conversation('read','demo:office',provider=MailProvider(),confirm=lambda _:False))
    assert read==[]
    list(platform.runner.run_conversation('read','demo:office',provider=MailProvider(),confirm=lambda _:True))
    assert read[0][0]=='imap_read'


def test_clarify_running_chat_revises_draft_once(platform, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls = []

    class Model:
        def chat(self, messages, tools):
            calls.append(copy.deepcopy(messages))
            if len(calls) == 1:
                entered.set()
                assert release.wait(5)
                return {'role': 'assistant', 'content': 'draft'}
            return {'role': 'assistant', 'content': 'revised'}

    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *args: Model())
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        start = client.post('/api/chat', json={'conversation': True, 'message': 'review', 'transport': 'poll'}).json()
        run = '/api/chat/runs/' + start['run_id']
        try:
            assert start['can_clarify'] and entered.wait(3)
            assert client.post(run + '/clarify', json={'text': '  '}).status_code == 400
            assert client.post(run + '/clarify', json={'text': 'buyer'}).status_code == 200
            assert client.post(run + '/clarify', json={'text': 'again'}).status_code == 409
        finally:
            release.set()
        for _ in range(100):
            batch = client.get(run + '?after=0').json()
            if batch['done']:
                break
            time.sleep(.02)
        assert batch['done']
        assert client.post(run + '/clarify', json={'text': 'late'}).status_code == 409
        assert [e['type'] for e in batch['events']].count('clarification') == 1
        assert batch['events'][-1]['content'] == 'revised'
        assert len(calls) == 2 and calls[1][-1]['role'] == 'user'
        assert calls[1][-1]['content'].endswith('buyer')
        history = client.get('/api/conversations/' + start['session_id']).json()
        assert [m['content'] for m in history] == ['review', calls[1][-1]['content'], 'revised']


def test_clarification_closes_before_last_step():
    from fastapi import HTTPException
    from superagent.web.app import BrowserRunEvents
    box = BrowserRunEvents(clarify=True)
    box.clarify('last note')
    assert box.take_clarification(last=True) == 'last note'
    with pytest.raises(HTTPException):
        box.clarify('too late')
    with pytest.raises(HTTPException):
        BrowserRunEvents().clarify('disabled')


def test_clarify_at_confirmation_keeps_tool_group_and_decision(platform, monkeypatch):
    from superagent.web.app import BrowserRunEvents
    box = BrowserRunEvents(clarify=True)
    platform.config.connections.imap.enabled = True
    calls = []
    monkeypatch.setattr(platform.runner.builtins, 'run', lambda *args: calls.append(args) or {'messages': []})

    def confirm(_):
        box.clarify('summarize the result')
        return True

    class Model:
        def chat(self, messages, tools):
            if any(m['role'] == 'tool' for m in messages):
                assert [m['role'] for m in messages[-3:]] == ['assistant', 'tool', 'user']
                assert messages[-1]['content'].endswith('summarize the result')
                return {'role': 'assistant', 'content': 'summary'}
            return {'role': 'assistant', 'content': None, 'tool_calls': [{
                'id': 'mail', 'type': 'function', 'function': {
                    'name': 'imap_read', 'arguments': '{"folder":"INBOX","query":"ALL","limit":1}'}}]}

    events = list(platform.runner.run_conversation('read', 'demo:office', provider=Model(),
                  confirm=confirm, take_clarification=box.take_clarification))
    sequence = [e['type'] for e in events]
    assert sequence.index('skill_result') < sequence.index('clarification') < sequence.index('done')
    assert len(calls) == 1 and calls[0][0] == 'imap_read'


def test_recent_history_groups_databases_and_rechecks_agent_access(platform, monkeypatch):
    from superagent.core.memory import Memory

    agent = platform.registry.agents['office_assistant']
    shared = platform.runner.memory(agent)
    shared.ensure('office', agent.name, 'Office')
    shared.ensure('work', 'work_manager', 'Work')
    shared.ensure('unknown', 'unavailable_agent', 'Hidden')
    shared.ensure('past', 'work_manager', 'Archived')
    shared.set_archived('past', 'work_manager', True)
    platform.runner.conversation_memory().ensure('plain', '__conversation__', 'Plain')
    missing = platform.runner.memory_path(platform.registry.agents['lawyer_rf'])
    app = create_app(platform, authentication=False)
    endpoint = next(route.endpoint for route in app.routes if getattr(route, 'path', '') == '/api/conversations')
    calls = []
    original = Memory.sessions_for

    def track(memory, names, **kwargs):
        if memory.path == shared.path:
            calls.append(set(names))
        return original(memory, names, **kwargs)

    monkeypatch.setattr(Memory, 'sessions_for', track)
    monkeypatch.setattr(platform.registry, 'scan', lambda: pytest.fail('must not rescan skills'))
    assert {row['id'] for row in endpoint()} == {'office', 'work', 'plain'}
    assert len(calls) == 1 and {'work_manager', agent.name} <= calls[0]
    assert [row['id'] for row in endpoint(archived=True)] == ['past']
    assert not missing.exists()
    (platform.registry.root / 'agents' / 'work_manager.yaml').unlink()
    assert {row['id'] for row in endpoint()} == {'office', 'plain'}
    assert endpoint(archived=True) == []


def test_history_limits_recent_across_batches_but_keeps_all_archives(platform):
    memory = platform.runner.conversation_memory()
    names = [f'agent_{i}' for i in range(405)]
    with memory.connect() as db:
        db.executemany('INSERT INTO sessions VALUES (?,?,?,?)',
                       [(str(i), name, 'Test', f'{i:03d}') for i, name in enumerate(names)])
        db.executemany('INSERT INTO session_archive VALUES (?,?)', [(str(i), f'{i:03d}') for i in range(125)])
    assert [row['id'] for row in memory.sessions_for(names)] == [str(i) for i in range(404, 304, -1)]
    assert [row['id'] for row in memory.sessions_for(names, archived=True)] == [str(i) for i in range(124, -1, -1)]
