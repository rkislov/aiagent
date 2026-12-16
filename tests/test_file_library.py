from contextlib import closing
import io

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from superagent.auth import Auth
from superagent.integrations.smart_folders import SmartFolders
from superagent.integrations.office_files import OfficeFiles
from superagent.web.app import create_app
from test_auth import login
from test_conversations_poll import Recorder
from test_result_preview import contract, edit

LIB = '/api/file-library'


def client(platform):
    return TestClient(create_app(platform, authentication=False), base_url='http://localhost')


def move(c, key, trash=True):
    return c.put(LIB+'/'+key, json={'trashed':trash})


def test_library_is_private_and_revokes_routes(platform):
    auth = Auth(platform.root)
    auth.create('owner','long-owner-password',bootstrap=True)
    auth.create('member','long-member-password')
    app = create_app(platform)
    with TestClient(app,base_url='http://localhost') as a, TestClient(app,base_url='http://localhost') as b:
        login(a,'owner','long-owner-password')
        login(b,'member','long-member-password')
        payload = contract()
        file = b.post('/api/files', content=payload, headers={'Content-Type':'application/octet-stream',
                      'X-Office-Filename':'test.docx'}).json()
        key = file['id']
        path = '/api/files/'+key
        assert a.get(LIB).json()==[]
        assert move(a,key).status_code==404
        assert b.get(LIB).json()[0]['author']=='member'
        assert move(b,key).status_code==204
        assert move(b,key).status_code==204
        assert b.get('/api/files').json()==[]
        for suffix in ('download','result','fragments/1','pdf'):
            assert b.get(path+'/'+suffix).status_code in (400,404)
        assert b.post(path+'/revision',json=edit).status_code==400
        assert b.post('/api/chat',json=dict(conversation=True, files=[key],message='Открой')).status_code==400
        assert b.get(LIB).json()[0]['trashed']
        assert move(a,key,False).status_code==404
        assert move(b,key,False).status_code==204
        assert b.get(file['url']).content==payload


def test_restore_folders_without_new_reviews(platform,monkeypatch):
    monkeypatch.setattr('superagent.core.folder_reviews.FolderReviewWorker.loop',lambda self:None)
    folders = SmartFolders(platform.root)
    a,b = [folders.save(n)['id'] for n in ('Поставка','Приложения')]
    key = folders.store.save('input.txt',b'hello')['id']
    folders.set_review_rule(a,'office_assistant','demo:office','local',True)
    for folder in (a,b):
        folders.add(folder,[key])
    with client(platform) as c:
        project = c.post('/api/projects',json=dict(title='Тест', folders=[a])).json()
        item, = c.get(LIB).json()
        assert item['projects'][0]['id']==project['id']
        assert len(item['folders'])==2
        assert move(c,key).status_code==204
        assert folders.documents(a)['files']==[]
        with pytest.raises(ValueError):
            folders.add(a,[key])
        folders.delete(b)
        assert move(c,key,False).status_code==204
        assert folders.documents(a)['files'][0]['id']==key
        with closing(folders.store.connect()) as db:
            assert [r[0] for r in db.execute('SELECT status FROM folder_review_jobs')]==['cancelled']


def test_run_links_and_project(platform,monkeypatch):
    monkeypatch.setattr('superagent.core.agent_loop.make_provider',lambda *_:Recorder())
    store = OfficeFiles(platform.root)
    source = store.save('input.txt',b'original')
    with client(platform) as c:
        project = c.post('/api/projects',json=dict(title='Поставка')).json()
        chat = dict(conversation=True,session_id='example1',message='hello',files=[source['id']],
                    project_id=project['id'], project_revision=project['revision'])
        assert c.post('/api/chat',json=chat).is_success
        def generate():
            file = store.save('new.docx',contract())
            yield dict(type='skill_result',status='ok',skill='office_create',output={'file':file})
            yield dict(type='done')
        list(platform.operations.observe(generate(),agent='office_assistant',model='demo:office',session_id='example1',
             conversation=True,source='chat',redact=str,cancelled=None,title='Правки'))
        result, original = c.get(LIB).json()
        assert result['author']=='office_assistant' and result['result']
        assert original['id']==source['id'] and not original['result']
        for item in (result,original):
            assert item['runs'][0]['status']=='done'
            assert item['dialogs'][0]['id']=='example1'
            assert item['projects'][0]['title']=='Поставка'


def test_generated_images_and_paged_text(platform):
    store = OfficeFiles(platform.root)
    data = io.BytesIO()
    Image.new('RGB',(16,16)).save(data,'PNG')
    key = 'b'*32
    path = platform.root/'data/images'/(key+'.png')
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data.getvalue())
    uploaded = store.save('photo.png',data.getvalue())
    text = store.save('data.txt',b'word\n'*100+b'last line')
    with client(platform) as c:
        assert len(c.get(LIB).json())==3
        assert c.get('/api/files/'+text['id']+'/result?page=2').json()['text'].endswith('last line')
        for file_id, url in [(key,'/api/images/'+key),(uploaded['id'],'/api/files/'+uploaded['id']+'/preview')]:
            assert c.get(url).is_success
            assert move(c,file_id).is_success
            assert c.get(url).status_code in (400,404)
            assert move(c,file_id,False).is_success
            assert c.get(url).is_success


def test_incremental_history_attachments_and_no_private_text(platform):
    file = OfficeFiles(platform.root).save('old.txt',b'letter')
    memory = platform.runner.conversation_memory()
    memory.ensure('old', '__conversation__', 'Старый диалог')
    memory.set_archived('old','__conversation__',True)
    with client(platform) as c:
        assert not c.get(LIB).json()[0]['dialogs']
        memory.append('old', {'role':'user','content':'private-message-content\n\nПрикреплённые файлы (для чтения используй office_read):\n'
                       '[{"file_id":"'+file['id']+'","name":"old.txt"}]'})
        for _ in range(2):
            response = c.get(LIB)
            assert 'private-message-content' not in response.text
            dialog, = response.json()[0]['dialogs']
            assert dialog['id']=='old' and dialog['archived_at']


def test_generated_photo_in_chat_and_trash(platform,monkeypatch):
    recorder = Recorder()
    monkeypatch.setattr('superagent.core.agent_loop.make_provider',lambda *_:recorder)
    key = 'f'*32
    path = platform.root/'data/images'/(key+'.png')
    path.parent.mkdir(exist_ok=True)
    Image.new('RGB',(16,16)).save(path)
    with client(platform) as c:
        body = dict(conversation=True,session_id='illustration',model='openai:vision',message='Посмотри',photo_ids=[key])
        result = c.post('/api/chat',json=body)
        assert result.is_success, result.text
        assert recorder.calls and 'image_url' in str(recorder.calls[0][0]), result.text[:900]
        entry, = c.get(LIB).json()
        assert entry['dialogs'][0]['id']=='illustration'
        assert move(c,key).status_code==204
        assert c.post('/api/chat',json=body).status_code==400
        assert len(recorder.calls)==1


def test_trash_excludes_knowledge_matches_and_graph_until_restored(platform,monkeypatch):
    from superagent.integrations.knowledge_graph import graph
    from test_knowledge_contexts import setup_collections
    knowledge,a,b,files = setup_collections(platform,monkeypatch)
    key = files[0]['id']
    with client(platform) as c:
        assert move(c,key).is_success
        assert knowledge.search(platform.config,'контракт',5,[a['id']])['matches']==[]
        assert knowledge.list([a['id']])['documents']==[]
        assert graph(knowledge,a['id'])['total_documents']==0
        assert graph(knowledge,b['id'])['total_documents']==1
        assert move(c,key,False).is_success
        assert knowledge.search(platform.config,'контракт',5,[a['id']])['matches'][0]['file_id']==key
