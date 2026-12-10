import io
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from datetime import datetime, timezone

import httpx
import pytest
from docx import Document
from fastapi.testclient import TestClient
from pydantic import SecretStr

from superagent.auth import Auth
from superagent.core import folder_reviews
from superagent.gateway.models import Agent
from superagent.integrations import folder_review_queue
from superagent.integrations.office_files import OfficeFiles
from superagent.integrations.smart_folders import SmartFolders
from superagent.web.app import create_app
from test_auth import login
from test_providers import sse


def upload_word(client, name, *paragraphs):
    document = Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    buffer = io.BytesIO()
    document.save(buffer)
    response = client.post('/api/files', content=buffer.getvalue(), headers={
        'Content-Type': 'application/octet-stream', 'X-Office-Filename': name,
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_folder_rule_runs_real_word_report_and_keeps_context_private(platform, monkeypatch):
    monkeypatch.setattr(folder_reviews.FolderReviewWorker, 'loop', lambda self: None)
    auth = Auth(platform.root)
    for name in ('admin', 'alice', 'bobby'):
        auth.create(name, name + '-long-password', bootstrap=name == 'admin')
    with closing(auth.connect()) as db:
        alice_id, = db.execute("SELECT id FROM users WHERE username='alice'").fetchone()
    monkeypatch.setattr('superagent.auth.Auth', lambda root: auth)

    with ExitStack() as stack:
        app = create_app(platform)
        admin, alice, bob = [stack.enter_context(TestClient(app, base_url='http://localhost')) for _ in range(3)]
        for client, name in ((admin, 'admin'), (alice, 'alice'), (bob, 'bobby')):
            login(client, name, name + '-long-password')
        tenant = auth.service({'id': alice_id})
        tenant.config.providers['openai'].api_key = SecretStr('test-api-key')
        tenant.registry.save_agent(Agent(name='office_assistant', model='openai:gpt-4o-mini',
                                         instructions='Отмечай все спорные сроки.'))

        folder_id = alice.post('/api/smart-folders', json={'name': 'Проверка поставки'}).json()['id']
        route = f'/api/smart-folders/{folder_id}'
        existing = upload_word(alice, 'Old.docx', 'Старый договор не обрабатывается.')
        assert alice.post(route + '/files', json={'files': [existing['id']]}).status_code == 200
        assert alice.get(route + '/review').json() == {'rule': None}

        draft = {'enabled': True, 'agent': 'office_assistant', 'model': 'openai:gpt-4o-mini'}
        assert alice.put(route + '/review', json={**draft, 'model': 'demo:office'}).status_code == 400
        assert alice.put(route + '/review', json=draft).json()['rule'] == draft
        assert bob.get(route + '/review').status_code == 400
        assert alice.get('/api/operations/runs').json()['runs'] == []
        document = upload_word(alice, 'Contract.docx', '1. Поставка выполняется за 30 дней.', '2. Оставить замечание к сроку.')
        assert alice.post(route + '/files', json={'files': [document['id'], document['id']]}).status_code == 200
        assert alice.post(route + '/files', json={'files': [document['id']]}).status_code == 200
        queued, = alice.get('/api/operations/runs').json()['runs']
        assert queued['status'] == 'queued' and queued['session_id'] is None
        assert bob.get('/api/operations/runs').json()['runs'] == []
        admin_queue, = admin.get('/api/operations/runs?scope=all').json()['runs']
        assert admin_queue['status'] == 'queued' and admin_queue['title'] == ''

        def model_api(request):
            body = json.loads(request.content)
            assert 'Отмечай все спорные сроки.' in body['messages'][0]['content']
            assert 'tools' not in body
            payload = json.loads(body['messages'][1]['content'])
            assert '30 дней' in payload['fragments'][0]['text']
            assert 'Старый договор' not in request.content.decode()
            assert body['stream_options']['include_usage'] is True
            return httpx.Response(200, text=sse([
                {'choices': [{'delta': {'content': '# Риски\n\nУточнить сроки поставки [[D1]].'}}]},
                {'choices': [], 'usage': {'prompt_tokens': 90, 'completion_tokens': 15, 'total_tokens': 105}},
            ]))

        original = httpx.Client
        with monkeypatch.context() as patch:
            patch.setattr(httpx, 'Client', lambda **kwargs: original(transport=httpx.MockTransport(model_api), **kwargs))
            folder_reviews.execute_review(tenant, threading.Event())
            folder_reviews.execute_review(tenant, threading.Event())

        done, = alice.get('/api/operations/runs').json()['runs']
        assert (done['id'], done['status'], done['total_tokens']) == (queued['id'], 'done', 105)
        result, = done['files']
        url = f"/api/files/{result['id']}/download"
        report = alice.get(url)
        assert report.status_code == 200
        text = '\n'.join(p.text for p in Document(io.BytesIO(report.content)).paragraphs)
        assert 'Уточнить сроки поставки' in text and 'абзац 1' in text
        assert bob.get(url).status_code != 200
        assert admin.get(url).status_code != 200
        assert admin.get('/api/operations/runs?scope=all').json()['runs'][0]['files'] == []
        assert len(alice.get(route + '/files').json()['files']) == 2


def test_atomic_membership_and_single_claim_with_pause_and_content_dedup(platform):
    folders = SmartFolders(platform.root)
    office = OfficeFiles(platform.root)
    folder = folders.save('Поставки')['id']
    folders.set_review_rule(folder, 'office_assistant', 'openai:gpt-4o-mini', 'endpoint', True)
    source = office.save('Одно.txt', 'Одинаковое содержимое'.encode())
    duplicate = office.save('Два.txt', 'Одинаковое содержимое'.encode())
    with pytest.raises(ValueError, match='Файл не найден'):
        folders.add(folder, [source['id'], 'a' * 32])
    assert folders.documents(folder)['files'] == []
    assert folder_review_queue.claim(office) is None

    folders.add(folder, [source['id'], duplicate['id']])
    folders.remove(folder, source['id'])
    assert folder_review_queue.claim(office) is None

    folders.remove(folder, duplicate['id'])
    folders.add(folder, [source['id'], duplicate['id']])
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = list(pool.map(lambda _: folder_review_queue.claim(office), range(2)))
    job, = [job for job in (a, b) if job]
    assert job['file'] == source['id']
    folder_review_queue.finish(office, job['id'], 'done', '')
    folders.remove(folder, source['id'])
    folders.add(folder, [source['id']])
    assert folder_review_queue.claim(office) is None

    next_file = office.save('Три.txt', b'new')
    folders.add(folder, [next_file['id']])
    assert folders.pause_review_rule(folder)['enabled'] is False
    assert folder_review_queue.claim(office) is None
    folders.set_review_rule(folder, 'office_assistant', 'openai:gpt-4o-mini', 'endpoint', True)
    assert folder_review_queue.claim(office) is None


def test_review_does_not_send_document_if_provider_changed(platform):
    folders = SmartFolders(platform.root)
    folder = folders.save('Новые договоры')['id']
    folders.set_review_rule(folder, 'office_assistant', 'openai:gpt-4o-mini', 'old-endpoint', True)
    platform.config.providers['openai'].api_key = SecretStr('test-api-key')
    document = OfficeFiles(platform.root).save('Контракт.txt', b'Sample fake contract')
    folders.add(folder, [document['id']])
    folder_reviews.execute_review(platform, threading.Event())
    from superagent.core.operations import run_history
    result, = run_history([('owner', 'owner', platform.operations.path, True)])['runs']
    assert result['status'] == 'error'
    assert 'Адрес провайдера модели изменился' in result['detail']
    assert result['files'] == []
