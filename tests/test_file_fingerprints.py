import base64
import hashlib
import io
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from superagent.auth import Auth
from superagent.integrations.office_files import OfficeFileError, OfficeFiles
from superagent.web.app import create_app
from test_auth import login


INDEX = '/api/file-library/fingerprints'


def test_fingerprints_are_private_and_follow_trash(platform):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    app = create_app(platform)
    payload = b'personal file contents'
    headers = {'Content-Type': 'application/octet-stream', 'X-Office-Filename': 'name.txt'}
    with TestClient(app, base_url='https://localhost') as a, TestClient(app, base_url='https://localhost') as b:
        assert a.get(INDEX).status_code == 401
        login(a, 'owner', 'long-owner-password')
        login(b, 'member', 'long-member-password')
        file = b.post('/api/files', content=payload, headers=headers).json()
        assert a.get(INDEX).json() == []
        index = b.get(INDEX)
        assert index.headers['cache-control'] == 'private, no-store'
        assert index.json() == [dict(id=file['id'], name='name.txt', extension='txt',
                                     size=len(payload), sha256=hashlib.sha256(payload).hexdigest())]
        assert b.get('/api/file-library').json()[0]['sha256'] == file['sha256']
        again = b.post('/api/files', content=payload, headers={**headers, 'X-Office-Filename': 'copy.txt'})
        assert again.json() == {**file, 'reused': True}
        legacy = b.post('/api/files', json={'name': 'old.txt', 'data': base64.b64encode(payload).decode()})
        assert legacy.json() == again.json()
        assert a.post('/api/files', content=payload, headers=headers).json()['id'] != file['id']
        assert b.put('/api/file-library/'+file['id'], json={'trashed': True}).is_success
        assert b.get(INDEX).json() == []
        replacement = b.post('/api/files', content=payload, headers=headers).json()
        assert replacement['id'] != file['id']
        assert b.put('/api/file-library/'+file['id'], json={'trashed': False}).is_success
        assert [f['id'] for f in b.get(INDEX).json()] == [replacement['id'], file['id']]


def test_opt_in_reuse_validates_content_and_format(tmp_path):
    store = OfficeFiles(tmp_path)
    file = store.save('one.txt', b'first')
    assert store.save('other.TXT', b'first', reuse=True) == {**file, 'reused': True}
    assert store.save('one.txt', b'other', reuse=True)['id'] != file['id']
    assert store.save('one.csv', b'first', reuse=True)['id'] != file['id']
    with pytest.raises(OfficeFileError):
        store.save('../one.txt', b'first', reuse=True)
    result = store.save('output.txt', b'first', source='editor')
    assert result['id'] != file['id']
    assert store.save('another.txt', b'first', reuse=True)['id'] == result['id']
    image = io.BytesIO()
    Image.new('RGB', (4, 4), 'white').save(image, 'JPEG')
    photo = store.save('photo.jpg', image.getvalue())
    assert store.save_stream('second.jpeg', image, reuse=True)['id'] == photo['id']


def test_batch_metadata_keeps_order_and_rejects_missing_items(tmp_path):
    store = OfficeFiles(tmp_path)
    a = store.save('one.txt', b'first')
    b = store.save('two.txt', b'second')
    assert store.info_many([]) == []
    assert store.info_many([b['id'], a['id']] * 251) == [b, a] * 251
    with pytest.raises(ValueError, match='ID'):
        store.info_many([a['id'], '../file.txt'])
    with store.connect() as db:
        db.execute('INSERT INTO file_trash VALUES (?,?,?)', (b['id'], 1, '[]'))
    with pytest.raises(ValueError, match='пространстве'):
        store.info_many([a['id'], b['id']])
    store.path(a['id']).unlink()
    with pytest.raises(ValueError, match='недоступен'):
        store.info_many([a['id']], require_files=True)


def test_missing_changed_and_linked_copies_are_not_reused(tmp_path):
    store = OfficeFiles(tmp_path)
    for action in ('missing', 'truncated', 'symlink', 'modified'):
        file = store.save('one.txt', b'first')
        path = store.path(file['id'])
        if action == 'missing':
            path.unlink()
        elif action == 'truncated':
            path.write_bytes(b'fi')
        elif action == 'symlink':
            path.unlink()
            path.symlink_to(tmp_path / 'outside')
            (tmp_path / 'outside').write_bytes(b'first')
        else:
            path.write_bytes(b'other')
            os.utime(path, (file['created']+1, file['created']+1))
        assert store.fingerprints() == []
        replacement = store.save('one.txt', b'first', reuse=True)
        assert replacement['id'] != file['id'] and not replacement.get('reused')
        store.path(replacement['id']).unlink()


def test_reuse_before_byte_quota_and_no_file_count_cap(tmp_path, monkeypatch):
    store = OfficeFiles(tmp_path)
    monkeypatch.setattr('superagent.integrations.office_files.MAX_STORAGE_BYTES', 501)
    with store.connect() as db:
        db.executemany('INSERT INTO files VALUES (?,?,?,?,?,?,?)',
                       [(f'{i:032x}', 'older.txt', 'txt', 1, 'a'*64, i, '') for i in range(500)])
    file = store.save('one.txt', b'x', reuse=True)
    assert store.save('copy.txt', b'x', reuse=True)['id'] == file['id']
    with pytest.raises(OfficeFileError, match='объём'):
        store.save('other.txt', b'y', reuse=True)


def test_simultaneous_uploads_share_one_immutable_file(tmp_path):
    store = OfficeFiles(tmp_path)
    barrier = Barrier(6)

    def save(i):
        barrier.wait(timeout=10)
        return store.save(f'file-{i}.txt', b'same', reuse=True)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(save, range(6)))
    assert len({file['id'] for file in results}) == 1
    assert sum(bool(file.get('reused')) for file in results) == 5
    assert len(store.fingerprints()) == len(list(store.directory.glob('*.txt'))) == 1
