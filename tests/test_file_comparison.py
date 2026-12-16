import io
from urllib.parse import quote
from zipfile import ZipFile

from docx import Document
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.web.app import create_app
from test_auth import login


def upload(client, name, text):
    if name.endswith('.docx'):
        document = Document()
        document.add_paragraph(text)
        stream = io.BytesIO()
        document.save(stream)
        data = stream.getvalue()
    else:
        data = text.encode()
    response = client.post('/api/files', content=data, headers={'Content-Type': 'application/octet-stream',
                                                              'X-Office-Filename': quote(name)})
    assert response.status_code in (200, 201), response.text
    return response.json()['id']


def test_compare_route_is_user_scoped_and_respects_trash(platform):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    app = create_app(platform)
    with TestClient(app, base_url='http://localhost') as a, TestClient(app, base_url='http://localhost') as b:
        listing = '/api/file-library/documents'
        assert a.get(listing).status_code == 401
        login(a, 'owner', 'long-owner-password')
        login(b, 'member', 'long-member-password')
        left = upload(a, 'draft.docx', 'Срок поставки 10 дней.')
        right = upload(a, 'draft.docx', 'Срок поставки 15 дней.')
        other = upload(b, 'personal.docx', 'Личная запись')
        files = a.get(listing)
        assert 'no-store' in files.headers['cache-control']
        assert [f['id'] for f in files.json()['files']] == [right, left]
        assert set(files.json()['files'][0]) == {'id', 'name', 'extension', 'size', 'created'}
        route = f'/api/files/{left}/compare'
        body = {'other_id': right}
        compare = a.post(route, json=body)
        assert compare.status_code == 200 and 'no-store' in compare.headers['cache-control']
        assert compare.json()['counts']['replace'] == 1
        word = a.post(route+'/word', json=body)
        assert word.status_code == 200 and 'no-store' in word.headers['cache-control']
        with ZipFile(io.BytesIO(word.content)) as archive:
            xml = archive.read('word/document.xml')
            assert b'<w:ins ' in xml and b'<w:del ' in xml
        # Export is a download, not a new unrelated file in the user's library.
        assert a.get(listing).json() == files.json()
        for path in (route, route+'/word'):
            assert a.post(path, json={'other_id': left}).status_code == 400
            assert a.post(path, json={'other_id': '../other'}).status_code == 422
            assert a.post(path, json={'other_id': other}).status_code == 404
            assert b.post(path, json=body).status_code == 404
        assert a.put('/api/file-library/'+right, json={'trashed': True}).status_code == 204
        assert [f['id'] for f in a.get(listing).json()['files']] == [left]
        assert a.post(route, json=body).status_code == 404
        assert a.post(route+'/word', json=body).status_code == 404


def test_compare_text_picker_and_word_restrictions(platform):
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        before = upload(client, 'before.txt', 'Обновлённый текст.')
        after = upload(client, 'after.docx', 'Обновлённый текст.')
        route = f'/api/files/{before}/compare'
        body = {'other_id': after}
        assert not any(client.post(route, json=body).json()['counts'].values())
        assert client.post(route+'/word', json=body).status_code == 400


def test_compare_saved_version_uses_final_text_without_double_redline(platform):
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        original = upload(client, 'original.docx', 'Срок поставки 10 дней.')
        revised = upload(client, 'revised.docx', 'Срок поставки 15 дней.')
        version = client.post(f'/api/files/{original}/versions', json={
            'path': 'paragraph/1', 'old': '10', 'new': '15',
        })
        assert version.status_code == 201, version.text
        body = {'other_id': version.json()['file']['id']}
        route = f'/api/files/{original}/compare'
        result = client.post(route, json=body).json()
        assert result['tracked'] and result['counts']['replace'] == 1
        assert not any(client.post(f'/api/files/{revised}/compare', json=body).json()['counts'].values())
        assert client.post(route+'/word', json=body).status_code == 400
