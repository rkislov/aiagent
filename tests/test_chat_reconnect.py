import threading
import time

from fastapi.testclient import TestClient

from superagent.web.app import create_app
from superagent.auth import Auth
from test_auth import login


def test_replay_survives_slow_tabs_and_only_runs_once(platform,monkeypatch):
    started, release = threading.Event(), threading.Event()
    calls = []
    text = 'п' * 620

    class Model:
        def stream(self, messages, tools):
            calls.append(1)
            for letter in text:
                yield {'type': 'delta', 'text': letter}
            started.set()
            assert release.wait(5)
            yield {'type': 'message', 'message': {'role':'assistant', 'content':text}}

    monkeypatch.setattr('superagent.core.agent_loop.make_provider',lambda *_:Model())
    with TestClient(create_app(platform,authentication=False),base_url='http://localhost') as client:
        launch = client.post('/api/chat',json={'conversation':True,'message':'long','transport':'poll'}).json()
        path = '/api/chat/runs/'+launch['run_id']
        try:
            assert started.wait(3)
            row, = client.get('/api/chat/continuations').json()
            assert row['id']==launch['session_id'] and not row['done'] and row['phase']=='writing'
            first = client.get(path+'?after=0').json()
            assert first['gap'] and first['events'] == client.get(path+'?after=-1').json()['events']
            assert first['events'][0]['type']=='snapshot' and first['events'][0]['text']==text
            assert client.post(path+'/seen',json={}).status_code==409
            cursor = first['cursor']
            assert client.get(path+'?after='+str(cursor)).json()['events']==[]
        finally:
            release.set()
        for _ in range(100):
            batch=client.get(path+'?after='+str(cursor)).json()
            if batch['done']:
                break
            time.sleep(.02)
        assert batch['done'] and batch['events'][-1]['content']==text
        assert client.get(path+'?after='+str(cursor)).json()==batch
        assert client.get('/api/chat/continuations').json()[0]['outcome']=='done'
        assert client.post(path+'/seen',json={}).is_success
        assert not client.get('/api/chat/continuations').json()
        assert client.get(path+'?after=-1').json()['events'][-1]['content']==text
        assert calls==[1]


def test_continuations_are_personal_and_skip_private_workflows(platform):
    auth=Auth(platform.root)
    auth.create('owner','long-owner-password',bootstrap=True)
    auth.create('member','long-member-password')
    app=create_app(platform)
    with TestClient(app,base_url='http://localhost') as a, TestClient(app,base_url='http://localhost') as b:
        login(a,'owner','long-owner-password')
        login(b,'member','long-member-password')
        launch=a.post('/api/chat',json={'conversation':True,'message':'my request','transport':'poll'}).json()
        path='/api/chat/runs/'+launch['run_id']
        assert b.get('/api/chat/continuations').json()==[]
        assert b.get(path+'?after=-1').status_code==404
        assert b.post(path+'/seen',json={}).status_code==404
        assert b.post(path+'/helpers/editor/cancel',json={}).status_code==404
        masked=a.post('/api/privacy/runs',json={'model':'demo:office','message':'[[AIA-0123456789AB-PERSON-1]]'})
        assert masked.is_success, masked.text
        private='/api/chat/runs/'+masked.json()['run_id']
        assert a.get(private+'?after=0').status_code==404
        rows=a.get('/api/chat/continuations').json()
        assert [row['run_id'] for row in rows]==[launch['run_id']]
        assert 'my request' not in str(rows)


def test_word_file_survives_reconnection_without_tool_replay(platform,monkeypatch):
    import io
    import json
    from docx import Document

    class Model:
        def chat(self,messages,tools):
            if messages[-1]['role']=='tool':
                return {'role':'assistant','content':'Отчёт готов'}
            payload={'format':'docx','name':'Сводка.docx','content':{'blocks':[{'type':'paragraph','text':'Итоги работы'}]}}
            return {'role':'assistant','tool_calls':[{'id':'make','type':'function',
                     'function':{'name':'office_create','arguments':json.dumps(payload)}}]}

    monkeypatch.setattr('superagent.core.agent_loop.make_provider',lambda *_:Model())
    with TestClient(create_app(platform,authentication=False),base_url='http://localhost') as client:
        launch=client.post('/api/chat',json={'conversation':True,'message':'Создай Word','transport':'poll'}).json()
        path='/api/chat/runs/'+launch['run_id']
        for _ in range(150):
            row,=client.get('/api/chat/continuations').json()
            if row['done']:
                break
            time.sleep(.02)
        assert row['outcome']=='done'
        for _ in range(2):
            assert client.get(path+'?after=-1').json()['events'][0]['type']=='done'
            history=client.get('/api/conversations/'+row['id']).json()
            tool,=[m for m in history if m['role']=='tool' and m['name']=='office_create']
            url=json.loads(tool['content'])['file']['url']
            assert Document(io.BytesIO(client.get(url).content)).paragraphs[0].text.strip()=='Итоги работы'
        assert len(client.get('/api/files').json())==1
