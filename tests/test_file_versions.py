import io
import zipfile

from fastapi.testclient import TestClient
from PIL import Image

from superagent.auth import Auth
from superagent.integrations.office_files import OfficeFiles
from superagent.web.app import create_app
from test_auth import login
from test_result_preview import contract, edit


def route(file):
    return '/api/files/' + file['id'] + '/versions'


def versions(client, file):
    response = client.get(route(file))
    assert response.status_code == 200, response.text
    assert 'no-store' in response.headers['cache-control']
    return response.json()['versions']


def save(client, file, change=edit):
    response = client.post(route(file), json=change)
    assert response.status_code == 201, response.text
    assert 'no-store' in response.headers['cache-control']
    copy = response.json()['file']
    assert copy['manual'] and copy['original'] == file['id']
    assert copy['extension'] == 'docx'
    assert copy['url'] == '/api/files/' + copy['id'] + '/download'
    return copy


def test_manual_versions_are_private_and_keep_native_edits(platform):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    app = create_app(platform)
    with TestClient(app, base_url='http://localhost') as a, TestClient(app, base_url='http://localhost') as b:
        login(a, 'owner', 'long-owner-password')
        login(b, 'member', 'long-member-password')
        data = contract()
        source = b.post('/api/files', content=data, headers={'Content-Type':'application/octet-stream',
                        'X-Office-Filename': 'a' * 175 + '.DOCX'}).json()
        first = save(b, source)
        second = save(b, first, dict(path='table/1/1/1', old='Номер', new='Код'))
        assert 0 < len(first['name']) <= 180 and first['name'].endswith('.docx')
        assert len(second['name']) <= 180
        assert b.get(source['url']).content == data
        assert a.get('/api/file-library').json() == []
        for f in (source, first, second):
            assert a.get(route(f)).status_code == 404
            assert a.post(route(f), json=edit).status_code == 404
            assert a.get(f['url']).status_code in (400, 404)
            history = versions(b, f)
            assert history == [{k:v for k,v in obj.items() if k != 'url'} for obj in [second, first]] + [
                {**{k: source[k] for k in ('id', 'name', 'extension', 'size', 'created')},
                 'original': None, 'manual': False}]
        for i, f in enumerate((first, second), 1):
            with zipfile.ZipFile(io.BytesIO(b.get(f['url']).content)) as doc:
                xml = doc.read('word/document.xml')
                assert xml.count(b'<w:ins ') >= i and xml.count(b'<w:del ') >= i
        catalog = {item['id']: item for item in b.get('/api/file-library').json()}
        assert not catalog[source['id']]['manual']
        for original, copy in ((source, first), (first, second)):
            item = catalog[copy['id']]
            assert item['author'] == 'member'
            assert item['result'] and item['manual']
            assert item['original'] == original['id']


def test_versions_follow_real_file_sources_through_branches_and_trash(platform):
    store = OfficeFiles(platform.root)
    data = contract()
    source = store.save('doc.docx', data)
    agent = store.save('agent.docx', data, source['id'])
    related = store.save('agent.pdf', b'%PDF-1.6\n%%EOF', agent['id'])
    store.save('doc.docx', data)  # matching name and hash alone are not lineage
    store.save('extra.docx', data, 'folder_review:' + source['id'])
    # An ancestor can fall outside the 100-row recent upload list.
    for index in range(101):
        store.save(f'notes-{index}.txt', b'other')
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as c:
        manual = save(c, agent)
        sibling = save(c, source)
        history = versions(c, manual)
        assert [x['id'] for x in history] == [sibling['id'], manual['id'], related['id'], agent['id'], source['id']]
        assert history[2]['original'] == agent['id'] and not history[2]['manual']
        assert history[3]['original'] == source['id'] and not history[3]['manual']
        trash = '/api/file-library/' + agent['id']
        assert c.put(trash, json={'trashed': True}).status_code == 204
        assert c.get(route(agent)).status_code == 404
        assert c.post(route(agent), json=edit).status_code == 404
        remaining = versions(c, related)
        assert [x['id'] for x in remaining] == [sibling['id'], manual['id'], related['id'], source['id']]
        assert remaining[1]['original'] is None and remaining[2]['original'] is None
        assert c.put(trash, json={'trashed': False}).status_code == 204
        assert versions(c, source) == history
        store.path(agent['id']).unlink()
        assert c.get(route(agent)).status_code == 404
        assert c.post(route(agent), json=edit).status_code == 404
        assert versions(c, sibling) == remaining


def test_invalid_edits_leave_no_saved_copy_and_download_stays_transient(platform, monkeypatch):
    store = OfficeFiles(platform.root)
    source = store.save('original.docx', contract())
    text = store.save('notes.txt', b'other')
    image = io.BytesIO()
    Image.new('RGB', (16, 16)).save(image, 'PNG')
    photo = store.save('image.png', image.getvalue())
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as c:
        assert c.get('/api/files/invalid/versions').status_code == 422
        assert c.get(route(photo)).status_code == 404
        assert c.post(route(text), json=edit).status_code == 400
        assert c.post(route(source), json={**edit, 'original': text['id']}).status_code == 422
        for patch in [{'old': 'missing'}, {'new': edit['old']}, {'path': 'paragraph/10'}]:
            assert c.post(route(source), json={**edit, **patch}).status_code == 400
        download = c.post('/api/files/' + source['id'] + '/revision', json=edit)
        assert download.status_code == 200 and download.content.startswith(b'PK')
        assert len(versions(c, source)) == 1
        manual = save(c, source)
        assert c.post(route(manual), json={**edit, 'old': 'Срок'}).status_code == 400
        before = set(store.directory.glob('*.docx'))
        monkeypatch.setattr('superagent.integrations.office_files.MAX_STORAGE_BYTES', 1)
        assert c.post(route(source), json=edit).status_code == 400
        assert len(versions(c, source)) == 2
        assert set(store.directory.glob('*.docx')) == before
