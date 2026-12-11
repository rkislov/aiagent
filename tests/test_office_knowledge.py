import base64
import io
import json
import zipfile
from urllib.parse import quote

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from fastapi.testclient import TestClient
from superagent.integrations.office import create_bytes,edit_bytes,extract,run_office
from superagent.integrations.office_files import MAX_FILE,OfficeFileError,OfficeFiles,check_package
from superagent.integrations.knowledge import Knowledge
from superagent.web.app import create_app


@pytest.mark.parametrize('extension,content,changes,expected',[
 ('docx',{'title':'Договор','blocks':[{'type':'paragraph','text':'Цена 100 рублей'},{'type':'table','rows':[['Предмет','Сумма'],['Услуга',100]]}]},{'replace':[{'old':'100','new':'150'}]},'150'),
 ('xlsx',{'sheets':[{'name':'Смета','rows':[['Статья','Сумма'],['Услуга',100],['Итого','=SUM(B2:B2)']]}]},{'cells':[{'sheet':'Смета','cell':'B2','value':150}]},150),
 ('pptx',{'slides':[{'title':'Отчёт','text':['Доход 100 рублей'],'notes':'Для обсуждения'}]},{'replace':[{'old':'100','new':'150'}]},'150'),
])
def test_office_create_edit_compare_keeps_source(platform,extension,content,changes,expected):
 original=run_office(platform.root,'office_create',{'format':extension,'name':'Исходник.'+extension,'content':content})['file']
 edited=run_office(platform.root,'office_edit',{'file_id':original['id'],'name':'Изменённый.'+extension,'changes':changes})['file']
 assert edited['source']==original['id'] and edited['id']!=original['id']
 result=run_office(platform.root,'office_compare',{'file_id':original['id'],'other_id':edited['id']})
 assert not result['equal'] and result['total_changes']>0 and not result['truncated']
 assert any(str(expected) in str(e['after']) for e in result['changes'])
 assert run_office(platform.root,'office_compare',{'file_id':original['id'],'other_id':original['id']})['equal']
 assert OfficeFiles(platform.root).read(original['id'])[1]!=OfficeFiles(platform.root).read(edited['id'])[1]


@pytest.mark.parametrize('agent', [None, 'lawyer_rf'])
def test_chat_creates_new_office_file_without_confirming_but_confirms_edits(platform, agent):
    if agent:
        # Existing personal agents may still contain this entry from the old template.
        platform.registry.agents[agent].confirmation_required.append('office_create')

    class Provider:
        def chat(self, messages, tools):
            last = messages[-1]
            if last['role'] != 'tool':
                skill = 'office_create'
                payload = {'format': 'docx', 'name': 'Отчёт.docx',
                           'content': {'blocks': [{'type': 'paragraph', 'text': 'Первый отчёт'}]}}
            elif last['name'] == 'office_create':
                skill = 'office_edit'
                file = json.loads(last['content'])['file']
                payload = {'file_id': file['id'], 'name': file['name'],
                           'changes': {'replace': [{'old': 'Первый', 'new': 'Второй'}]}}
            else:
                return {'role': 'assistant', 'content': 'Отчёт готов.'}
            return {'role': 'assistant', 'tool_calls': [{
                'id': skill, 'type': 'function',
                'function': {'name': skill, 'arguments': json.dumps(payload)},
            }]}

    approvals = []

    def deny(approval):
        approvals.append(approval['skill'])
        return False

    events = list(platform.runner.run_conversation('Создай отчёт в Word', 'demo:office',
                                                   attached_agent=agent, provider=Provider(), confirm=deny))
    assert approvals == ['office_edit']
    outcomes = [event for event in events if event['type'] == 'skill_result']
    assert [(event['skill'], event['status']) for event in outcomes] == [('office_create', 'ok'), ('office_edit', 'denied')]
    file = outcomes[0]['output']['file']
    assert len(OfficeFiles(platform.root).list()) == 1
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        response = client.get(file['url'])
        assert response.is_success, response.text
        paragraph = Document(io.BytesIO(response.content)).paragraphs[0]
        assert paragraph.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY
        assert paragraph.runs[0]._r.xpath('./w:tab')
        assert extract('docx', response.content)[0]['value'] == 'Первый отчёт'


def test_office_cannot_access_another_root_and_rejects_active_content(platform,tmp_path):
 data=create_bytes('docx',{'blocks':[{'type':'paragraph','text':'Личный договор'}]})
 owner=OfficeFiles(platform.root);file=owner.save('Договор.docx',data)
 other=OfficeFiles(tmp_path/'other')
 with pytest.raises(ValueError):other.read(file['id'])
 with pytest.raises(ValueError):owner.read('../config.yaml')
 with pytest.raises(ValueError):owner.save('../bad.docx',data)
 with pytest.raises(ValueError):owner.save('bad.xlsx',data)
 bad=io.BytesIO()
 with zipfile.ZipFile(io.BytesIO(data)) as source,zipfile.ZipFile(bad,'w') as target:
  for item in source.infolist():target.writestr(item,source.read(item))
  target.writestr('word/vbaProject.bin',b'macro')
 with pytest.raises(ValueError):check_package(bad.getvalue(),'docx')
 with pytest.raises(ValueError):create_bytes('xlsx',{'sheets':[{'name':'Лист','rows':[['=WEBSERVICE("https://evil.example")']]}]})


def test_word_replacement_preserves_runs_and_replaces_all_matches():
 from docx import Document
 from superagent.integrations.office import replace_text
 d=Document();p=d.add_paragraph();p.add_run('При').bold=True;p.add_run('вет мир, Привет мир')
 assert replace_text(p,'Привет','Приветствую')==2
 assert p.text=='Приветствую мир, Приветствую мир' and p.runs[0].bold


@pytest.mark.parametrize(('kind', 'address', 'error'), [
    ('hyperlink', 'consultantplus://example/document', None),
    ('hyperlink', 'HTTPS://example.test/document', None),
    ('hyperlink', 'file:///local/document.docx', 'Документ содержит гиперссылку с неподдерживаемым протоколом'),
    ('hyperlink', 'javascript:void(0)', 'Документ содержит гиперссылку с неподдерживаемым протоколом'),
    ('attachedTemplate', 'consultantplus://example/document', 'Документ содержит внешние подключения'),
    ('image', 'https://example.test/document.png', 'Документ содержит внешние подключения'),
])
def test_office_external_relationships(kind, address, error):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as package:
        package.writestr('[Content_Types].xml', '<Types/>')
        package.writestr('word/document.xml', '<document/>')
        package.writestr('word/_rels/document.xml.rels', (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" TargetMode="External" '
            f'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/{kind}" '
            f'Target="{address}"/></Relationships>'
        ))
    if error:
        with pytest.raises(OfficeFileError, match=error):
            check_package(buffer.getvalue(), 'docx')
    else:
        check_package(buffer.getvalue(), 'docx')


def test_upload_download_and_chat_rejects_missing_attachment(platform):
 data=create_bytes('xlsx',{'sheets':[{'name':'Лист','rows':[['Тест',42]]}]})
 with TestClient(create_app(platform,authentication=False),base_url='http://localhost') as c:
  response=c.post('/api/files',json={'name':'Тест.xlsx','data':base64.b64encode(data).decode()})
  assert response.status_code==200
  file=response.json();assert c.get(file['url']).content==data
  assert c.get('/api/files/'+'a'*32+'/download').status_code==400
  assert c.post('/api/chat',json={'conversation':True,'message':'read','files':['a'*32]}).status_code==400


def test_large_binary_document_can_be_loaded_into_knowledge(platform, monkeypatch):
 from docx import Document
 from PIL import Image

 image=io.BytesIO()
 with Image.new('RGB',(6100,6100),'white') as picture:
  picture.save(image,format='PNG',compress_level=0)
 image.seek(0)
 document=Document()
 document.add_paragraph('Отчёт о проверке')
 document.add_picture(image)
 image.close()
 buffer=io.BytesIO()
 document.save(buffer)
 # Use stored ZIP entries to retain the size of the document's image.
 with zipfile.ZipFile(buffer) as source, io.BytesIO() as stored:
  with zipfile.ZipFile(stored,'w') as target:
   for path in source.namelist():target.writestr(path,source.read(path))
  data=stored.getvalue()
 assert 100 * 1024 * 1024 < len(data) < MAX_FILE

 monkeypatch.setattr('superagent.integrations.knowledge.embed',lambda config,texts:[[1.0,0.0] for _ in texts])
 platform.config.embeddings.enabled=True
 headers={'Content-Type':'application/octet-stream','X-Office-Filename':quote('Отчёт.docx')}
 with TestClient(create_app(platform,authentication=False),base_url='http://localhost') as c:
  response=c.post('/api/files',headers=headers,content=data)
  assert response.status_code==200,response.json()
  file=response.json()
  assert file['name']=='Отчёт.docx' and file['size']==len(data)
  assert c.get(file['url']).content==data
  read=run_office(platform.root,'office_read',{'file_id':file['id'],'offset':0,'limit':10})
  assert read['entries'][0]['value']=='Отчёт о проверке'
  indexed=c.post('/api/knowledge/collections/default/index',json={'file_id':file['id'],'approved':True})
  assert indexed.status_code==200,indexed.json()
  assert indexed.json()['indexed']


def test_binary_upload_size_and_route_boundaries(platform, monkeypatch):
 headers={'Content-Type':'application/octet-stream','X-Office-Filename':'report.docx'}
 with TestClient(create_app(platform,authentication=False),base_url='http://localhost') as c:
  declared=c.post('/api/files',headers={**headers,'Content-Length':str(MAX_FILE+1)},content=b'')
  assert declared.status_code==413
  # Exercise the streaming cap without allocating a full-size body in TestClient.
  monkeypatch.setattr('superagent.web.app.MAX_FILE', 10)
  streamed=c.post('/api/files',headers=headers,content=iter([b'123456', b'78901']))
  assert streamed.status_code==413
  assert c.post('/api/files',headers={**headers,'Origin':'https://other.example'},content=b'').status_code==403
  assert c.post('/api/chat',headers=headers,content=b'').status_code==415
  assert c.get('/api/files').json()==[]


def test_vector_search_reindex_model_scope_and_user_isolation(platform,tmp_path,monkeypatch):
 cfg=platform.config;cfg.embeddings.enabled=True
 def vectors(config,texts):return [[1.,0.] if 'договор' in t.lower() else [0.,1.] for t in texts]
 monkeypatch.setattr('superagent.integrations.knowledge.embed',vectors)
 f=OfficeFiles(platform.root).save('Договор.docx',create_bytes('docx',{'blocks':[{'type':'paragraph','text':'Договор аренды. Цена 100 рублей.'}]}))
 store=Knowledge(platform.root)
 assert store.index(cfg,f['id'])['indexed']
 result=store.search(cfg,'договор',5)
 assert result['matches'][0]['file_id']==f['id'] and result['matches'][0]['score']==1
 assert store.index(cfg,f['id'])['chunks']==store.list()['documents'][0]['chunks']
 other=Knowledge(tmp_path/'other')
 assert other.search(cfg,'договор',5)['matches']==[]
 with pytest.raises(ValueError):other.index(cfg,f['id'])
 cfg.embeddings.model='different-model'
 assert store.search(cfg,'договор',5)['matches']==[]
 assert store.forget(f['id'])['file_preserved'] and OfficeFiles(platform.root).path(f['id']).exists()
