import base64
import io
import json
from urllib.parse import quote

from fastapi.testclient import TestClient
from PIL import Image

from superagent.auth import Auth
from superagent.core.images import validate_images
from superagent.integrations.document_sources import DocumentCitations
from superagent.integrations.office import run_office
from superagent.web.app import create_app
from test_auth import login


def test_photo_upload_preserves_original_and_allows_private_preview_and_folder_read(platform, monkeypatch):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    app = create_app(platform)

    def recognize(tool, args, work, timeout):
        assert tool == 'tesseract' and args[2:] == ['-l', 'rus+eng']
        with Image.open(args[0]) as raster:
            assert raster.format == 'PNG' and raster.size == (48, 64)
        return 'Номер документа 22\n'

    monkeypatch.setattr('superagent.integrations.document_import._run', recognize)
    with TestClient(app, base_url='http://localhost') as owner, TestClient(app, base_url='http://localhost') as member:
        login(owner, 'owner', 'long-owner-password')
        login(member, 'member', 'long-member-password')
        folder = owner.post('/api/smart-folders', json={'name': 'Фото документов'}).json()['id']
        folder_files = f'/api/smart-folders/{folder}/files'
        photos = []
        for extension, image_format, media_type in [
            ('HEIC', 'HEIF', 'image/heic'), ('jpeg', 'JPEG', 'image/jpeg'),
            ('jpg', 'JPEG', 'image/jpeg'), ('png', 'PNG', 'image/png'), ('webp', 'WEBP', 'image/webp'),
        ]:
            with io.BytesIO() as data, Image.new('RGB', (48, 64), 'white') as image:
                image.save(data, image_format)
                original = data.getvalue()
            headers = {'Content-Type': 'application/octet-stream',
                       'X-Office-Filename': quote(f'Фото документа.{extension}')}
            uploaded = owner.post('/api/files', content=original, headers=headers)
            assert uploaded.is_success, uploaded.text
            file = uploaded.json()
            download = owner.get(file['url'])
            assert download.headers['content-type'] == media_type and download.content == original
            preview_path = f'/api/files/{file["id"]}/preview'
            preview = owner.get(preview_path)
            assert preview.headers['content-type'] == 'image/jpeg'
            assert preview.headers['cache-control'] == 'private, no-store'
            inline = 'data:image/jpeg;base64,' + base64.b64encode(preview.content).decode()
            assert validate_images([inline]) == [inline]
            assert member.get(preview_path).status_code == 400
            assert member.get(file['url']).status_code == 400
            photos.append(file['id'])

        assert photos[1] == photos[2]  # The same JPEG was uploaded as .jpeg and .jpg.
        assert owner.post(folder_files, json={'files': photos * 21}).is_success
        assert [f['id'] for f in owner.get(folder_files).json()['files']] == list(dict.fromkeys(photos))
        assert member.get(folder_files).status_code == 400
        with auth.connect() as db:
            user_id, = db.execute("SELECT id FROM users WHERE username='owner'").fetchone()
        root = platform.root / 'data/users' / user_id
        result = run_office(root, 'office_read', {'file_id': photos[0], 'offset': 0, 'limit': 5})
        assert result['entries'] == [{'path': 'image/1', 'value': 'Номер документа 22', 'kind': 'image_ocr'}]
        citations = DocumentCitations([])
        citations.add(result, 0)
        fragment = owner.get(f'/api/files/{photos[0]}/fragments/1')
        assert fragment.is_success and 'распознанный текст' in fragment.text
        assert 'распознанный текст' in citations.resolve('[[D1]]')

        headers['X-Office-Filename'] = 'renamed.heic'
        assert owner.post('/api/files', content=original, headers=headers).status_code == 400


def test_chat_sends_a_full_batch_of_private_photos_in_order(platform, monkeypatch):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    received = []

    class Model:
        def chat(self, messages, tools):
            for part in messages[-1]['content'][1:]:
                header, data = part['image_url']['url'].split(',', 1)
                assert header == 'data:image/jpeg;base64'
                with Image.open(io.BytesIO(base64.b64decode(data))) as image:
                    received.append(image.size)
            return {'role': 'assistant', 'content': 'Фотографии просмотрены.'}

    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *args: Model())
    with TestClient(create_app(platform), base_url='https://localhost') as owner, TestClient(create_app(platform), base_url='https://localhost') as member:
        login(owner, 'owner', 'long-owner-password')
        login(member, 'member', 'long-member-password')
        assert owner.get('/api/workspace').json().get('chat_photo_limit') is None
        sizes = [(40+index, 52) for index in range(16)]
        photo_ids = []
        for index, size in enumerate(sizes):
            with io.BytesIO() as data, Image.new('RGB', size, 'white') as image:
                image.save(data, 'PNG')
                upload = owner.post('/api/files', content=data.getvalue(), headers={
                    'Content-Type': 'application/octet-stream',
                    'X-Office-Filename': f'photo-{index}.png',
                })
            assert upload.is_success
            photo_ids.append(upload.json()['id'])

        draft = {'conversation': True, 'model': 'openai:vision', 'message': 'Проверь фото', 'photo_ids': photo_ids * 2}
        assert member.post('/api/chat', json=draft).status_code == 400
        response = owner.post('/api/chat', json=draft)
        assert response.is_success
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
        assert events[-1]['content'] == 'Фотографии просмотрены.'
        assert received == sizes
        history = owner.get(f"/api/conversations/{events[-1]['session_id']}").json()
        assert len(history[0]['content']) == len(sizes) + 1

        # A combined byte budget is enforced before calling the model. Each
        # individual preview fits here, but the pair is one byte over budget.
        total = sum(len(owner.get(f'/api/files/{key}/preview').content) for key in photo_ids[:2])
        monkeypatch.setattr('superagent.web.app.CHAT_PREVIEWS_MAX_BYTES', total - 1)
        received.clear()
        rejected = owner.post('/api/chat', json={**draft, 'photo_ids': photo_ids[:2]})
        errors = [json.loads(line[6:]) for line in rejected.text.splitlines() if line.startswith('data: ')]
        assert errors[-1]['type'] == 'error' and 'размер превью' in errors[-1]['error']
        assert not received
