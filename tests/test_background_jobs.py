"""Integration tests with real SQLite stores and restarted FastAPI lifespans."""
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.core import chat_jobs
from superagent.core.cancellation import RunCancelled
from superagent.core.providers.connection import _stop_callback
from superagent.web.app import create_app
from test_auth import login


def web(platform, authenticated=False):
    return TestClient(create_app(platform, authentication=authenticated), base_url='http://localhost')


def launch(client, **options):
    r = client.post('/api/chat', json={'conversation':True,'message':'only once','transport':'poll',**options})
    assert r.is_success, r.text
    return r.json()


def result(client, run, after=0):
    path = '/api/chat/runs/' + run['run_id']
    for _ in range(250):
        response = client.get(path, params={'after':after})
        assert response.status_code == 200, response.text
        batch = response.json()
        if batch['done']:
            return batch
        time.sleep(.02)
    raise AssertionError('turn did not finish')


def block_until_shutdown(entered):
    entered.set()
    callback = _stop_callback.get()
    for _ in range(500):
        if callback():
            raise RunCancelled()
        time.sleep(.01)
    raise AssertionError('not cancelled')


@pytest.mark.parametrize('with_file',[False,True])
def test_restore_incomplete_generation_without_second_user_turn_or_second_file(platform, monkeypatch, with_file):
    entered = threading.Event()
    calls = []

    class Model:
        def chat(self, messages, tools):
            calls.append([m['role'] for m in messages])
            if with_file and len(calls)==1:
                return {'role':'assistant','tool_calls':[{'id':'one','type':'function','function':{
                    'name':'office_create','arguments':json.dumps({'format':'docx','name':'Отчёт.docx',
                                'content':{'blocks':[{'type':'paragraph','text':'Итоги'}]}})}}]}
            if len(calls)==1+with_file:
                block_until_shutdown(entered)
            if with_file:
                assert not tools and 'tool' in calls[-1]
            return {'role':'assistant','content':'Завершено'}

    monkeypatch.setattr('superagent.core.agent_loop.make_provider',lambda *_:Model())
    with web(platform) as c:
        run = launch(c,word_report=True)
        assert entered.wait(12)
        cursor = c.get('/api/chat/runs/'+run['run_id']+'?after=0').json()['cursor']
        if not with_file:
            assert c.post('/api/chat/runs/'+run['run_id']+'/clarify',json={'text':'Сделай кратко'}).is_success
        with chat_jobs.connection(platform.operations.path) as db:
            row = db.execute('select * from chat_jobs').fetchone()
            assert row['state']=='model' and 'only once' not in row['request']
    with web(platform) as c:
        batch = result(c, run, cursor)
        assert batch['gap'] and batch['events'][-1].get('content')=='Завершено',batch
        data = c.get('/api/conversations/'+run['session_id']).json()
        assert sum(m['role']=='user' and m['content']=='only once' for m in data)==1
        assert sum(m['role']=='user' and 'Сделай кратко' in m['content'] for m in data)==int(not with_file)
        assert sum(m['role']=='tool' for m in data)==int(with_file)
        assert calls[-1].count('user')==1+int(not with_file)
        assert len(c.get('/api/files').json())==int(with_file)
    with web(platform) as c:
        entry, = c.get('/api/chat/continuations').json()
        assert entry['done'] and entry['outcome']=='done'
        assert entry['finished']>=entry['started'] and entry['run_id']==run['run_id']
        assert len(entry['files'])==int(with_file)
        assert entry['word_report'] is not with_file
        assert result(c, run, 123)['events'][-1]['content']=='Завершено'
        assert c.post('/api/chat/runs/'+run['run_id']+'/seen',json={}).is_success
        with chat_jobs.connection(platform.operations.path) as db:
            assert tuple(db.execute('select request,session_hash,seen from chat_jobs').fetchone())==(None,None,1)
            assert db.execute('select count(*) from runs').fetchone()[0]==1
    with web(platform) as c:
        assert c.get('/api/chat/continuations').json()==[]
    assert len(calls)==2+with_file


def test_queue_waits_cancels_and_cannot_repeat_after_restart(platform,monkeypatch):
    release = threading.Event()
    calls = []
    class Model:
        def chat(self,messages,tools):
            calls.append(messages[-1]['content'])
            assert release.wait(10)
            return {'role':'assistant','content':'result'}
    monkeypatch.setattr('superagent.core.agent_loop.make_provider',lambda *_:Model())
    with web(platform) as c:
        try:
            active=[launch(c, message=str(i)) for i in range(4)]
            fifth=launch(c, message='cancel this')
            last=launch(c,message='six')
            assert sum(r['phase']=='queued' for r in c.get('/api/chat/continuations').json())==2
            assert sum(r['status']=='queued' for r in c.get('/api/operations/runs').json()['runs'])==2
            assert c.post('/api/chat/runs/'+fifth['run_id']+'/cancel',json={}).is_success
            assert result(c, fifth)['events'][-1]['type']=='cancelled'
        finally:
            release.set()
        for item in [*active,last]:
            assert result(c,item)['events'][-1]['type']=='done'
    with web(platform) as c:
        assert len(c.get('/api/chat/continuations').json())==6
    assert sorted(calls)==['0','1','2','3','six']


def test_approval_is_never_replayed(platform, monkeypatch):
    calls = []
    class Model:
        def chat(self,messages,tools):
            calls.append(1)
            return {'role':'assistant','tool_calls':[{'id':'call','type':'function','function':{
                'name':'imap_read','arguments':json.dumps({'folder':'INBOX','query':'ALL','limit':1})}}]}
    monkeypatch.setattr('superagent.core.agent_loop.make_provider',lambda *_:Model())
    with web(platform) as c:
        agent=platform.registry.agents['office_assistant']
        agent.skills=['imap_read']
        agent.confirmation_required=[]
        run=launch(c,agent=agent.name,conversation=False)
        for _ in range(80):
            if c.get('/api/chat/continuations').json()[0]['phase']=='waiting':
                break
            time.sleep(.03)
        else:
            pytest.fail('expected pending confirmation')
    with web(platform) as c:
        row, = c.get('/api/chat/continuations').json()
        assert row['outcome']=='interrupted' and row['done']
        assert result(c,run)['events'][0]['type']=='error'
    assert calls==[1]


@pytest.mark.parametrize('revoke',[False,True])
def test_restart_requires_original_live_login_no_cookie_saved(platform, monkeypatch, revoke):
    auth=Auth(platform.root)
    uid=auth.create('owner','long-owner-password',bootstrap=True)
    entered=threading.Event()
    calls=[]
    class Model:
        def chat(self,messages,tools):
            calls.append(1)
            if len(calls)==1:
                block_until_shutdown(entered)
            return {'role':'assistant','content':'OK'}
    monkeypatch.setattr('superagent.core.agent_loop.make_provider',lambda *_:Model())
    with web(platform,True) as client:
        login(client,'owner','long-owner-password')
        cookie=client.cookies.get('session')
        run=launch(client)
        assert entered.wait(6)
    uid=auth.user(cookie)['id']
    path=platform.root/'data/users'/uid/'data/operations.db'
    with chat_jobs.connection(path) as db:
        row=db.execute('select * from chat_jobs').fetchone()
        assert cookie not in str(tuple(row)) and row['session_hash']==auth.digest(cookie)
    if revoke:
        with auth.connect() as db:
            db.execute('DELETE FROM sessions')
    with web(platform,True) as client:
        if not revoke:
            client.cookies.set('session',cookie)
            assert result(client,run)['events'][-1]['content']=='OK'
        with chat_jobs.connection(path) as db:
            assert db.execute('select state from chat_jobs').fetchone()[0]==('interrupted' if revoke else 'done')
    assert len(calls)==(1 if revoke else 2)


def test_inline_rewrite_rejects_tool_even_if_the_model_ignores_the_prompt(platform,monkeypatch):
    tools_sent=[]
    class Model:
        def chat(self,messages,tools):
            tools_sent.append(tools)
            return {'role':'assistant','tool_calls':[{'id':'one','type':'function','function':{
                'name':'office_create','arguments':json.dumps({'format':'docx','name':'extra.docx',
                                'content':{'blocks':[{'type':'paragraph','text':'Итоги'}]}})}}]}
    monkeypatch.setattr('superagent.core.agent_loop.make_provider',lambda *_:Model())
    with web(platform) as c:
        run=launch(c, editor_rewrite=True)
        assert result(c,run)['events'][-1]['type']=='error'
        assert tools_sent==[[]] and c.get('/api/files').json()==[]


def test_boot_starts_only_pending_job_and_cleans_payload(platform,monkeypatch):
    from uuid import uuid4
    job=chat_jobs.ChatJob(platform.operations.path,uuid4().hex)
    session=uuid4().hex
    resume={'scope':'conversation','id':session,'agent':'plain_chat','started':chat_jobs.now_ms()}
    opts={'transport':'poll','conversation':True,'session_id':session,'message':'only once'}
    job.enqueue(resume,json.dumps(opts),None,queued=True)
    job.handoff()
    calls=[]
    class Model:
        def chat(self,messages,tools):
            calls.append(messages[-1]['content'])
            return {'role':'assistant','content':'ready'}
    monkeypatch.setattr('superagent.core.agent_loop.make_provider',lambda *_:Model())
    with web(platform) as c:
        assert result(c,{'run_id':job.id})['events'][-1]['content']=='ready'
        row, = c.get('/api/operations/runs').json()['runs']
        assert row['title']=='only once' and row['status']=='done'
    with web(platform) as c:
        row, = c.get('/api/chat/continuations').json()
        assert row['outcome']=='done'
    assert calls==['only once']
    with chat_jobs.connection(platform.operations.path) as db:
        assert db.execute('select request from chat_jobs').fetchone()[0] is None


@pytest.mark.parametrize('kind, fence', [('presentation', 'slides'), ('diagram', 'diagram')])
def test_artifact_format_and_revision_use_distinct_prompts(platform,monkeypatch,kind,fence):
    calls=[]
    class Model:
        def chat(self,messages,tools):
            calls.append((messages[0]['content'], tools))
            return {'role':'assistant','content':'# Q1\n---\n# Q2'}
    monkeypatch.setattr('superagent.core.agent_loop.make_provider',lambda *_:Model())
    with web(platform) as client:
        for index in range(2):
            run=launch(client,artifact_kind=kind,editor_rewrite=bool(index))
            reply=result(client,run)['events'][-1]
            assert reply['type']=='done' and reply['artifact_kind']==kind
            saved=client.get('/api/conversations/'+reply['session_id']).json()[-1]
            assert saved['_artifact_kind']==kind
        assert '```'+fence in calls[0][0]
        assert 'полный новый исходник' in calls[1][0] and calls[1][1]==[]
        assert 'одним абзацем' not in calls[1][0]
        for extra in ({'word_report':True},{'conversation':False},{'transport':'stream'},{'artifact_kind':'script'}):
            request={'conversation':True,'message':'task','transport':'poll','artifact_kind':'markdown',**extra}
            assert client.post('/api/chat',json=request).status_code in (400,422)
        assert len(calls)==2
