import base64
import io
import zipfile

from docx import Document
from fastapi.testclient import TestClient

from superagent.integrations.office_files import OfficeFiles
from superagent.web.app import create_app
from test_auth import login


def contract():
    doc = Document()
    doc.add_paragraph('Срок 10 дней')
    doc.add_paragraph('Срок 10 дней')
    doc.add_table(rows=1, cols=1).cell(0, 0).text = 'Номер договора'
    stream = io.BytesIO()
    doc.save(stream)
    return stream.getvalue()


edit = dict(path='paragraph/2', old='10', new='20')


def test_preview_isolated_native_revision(platform):
    app = create_app(platform)
    with TestClient(app, base_url='http://localhost') as a, TestClient(app, base_url='http://localhost') as b:
        a.post('/api/auth/setup', json={'username':'alice','password':'alice-long-password'})
        login(a, 'alice', 'alice-long-password')
        a.post('/api/users', json={'username':'bob','password':'bob-long-password'})
        login(b, 'bob', 'bob-long-password')
        def upload(data):
            result = a.post('/api/files', content=data, headers={'Content-Type':'application/octet-stream',
                                                               'X-Office-Filename':'test.docx'})
            return '/api/files/' + result.json()['id']
        source = contract()
        path = upload(source)
        assert b.get(path+'/result').status_code == 400
        assert b.post(path+'/revision', json=edit).status_code == 400
        preview = a.get(path+'/result')
        assert 'no-store' in preview.headers['cache-control']
        assert preview.json()['rows'][2]['path'] == 'table/1/1/1'
        for change in [dict(path='paragraph/5'), dict(old='missing'), dict(new='10')]:
            assert a.post(path+'/revision', json={**edit, **change}).status_code == 400
        copy = a.post(path+'/revision', json=edit)
        assert copy.status_code == 200 and 'no-store' in copy.headers['cache-control']
        with zipfile.ZipFile(io.BytesIO(copy.content)) as archive:
            xml = archive.read('word/document.xml')
            assert b'<w:ins ' in xml and b'<w:del ' in xml
        revised = upload(copy.content)
        rows = a.get(revised+'/result').json()['rows']
        assert rows[0]['runs'] == [['text', 'Срок 10 дней']]
        assert ['ins', '20'] in rows[1]['runs'] and ['del', '10'] in rows[1]['runs']
        assert a.post(revised+'/revision', json={**edit, 'old':'Срок'}).status_code == 400
        assert a.get(path+'/download').content == source


def test_preview_renders_one_pdf_page(platform, monkeypatch):
    def run(tool, args, work, timeout):
        if tool == 'pdfinfo':
            return 'Pages: 2'
        assert args[:4] == ['-f', '2', '-l', '2']
        if tool == 'pdftoppm':
            (work / 'page.jpg').write_bytes(b'test page')
        else:
            assert tool == 'pdftotext'
            return '<script>text</script>\f'
    monkeypatch.setattr('superagent.integrations.result_preview._run', run)
    file = OfficeFiles(platform.root).save('two.pdf', b'%PDF-1.6\n%%EOF')
    url = '/api/files/' + file['id'] + '/result'
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as c:
        assert c.get(url+'?page=3').status_code == 400
        data = c.get(url+'?page=2').json()
        assert data['pages'] == 2 and data['text'] == '<script>text</script>'
        assert base64.b64decode(data['jpeg']) == b'test page'
