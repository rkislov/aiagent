import io
import json
import threading
import time
from contextlib import ExitStack
from zipfile import ZipFile

from fastapi.testclient import TestClient
from superagent.audit.transcription import record as record_transcription
from superagent.auth import Auth
from superagent.client_tokens import issue_token
from superagent.integrations.office_files import MAX_FILE, MAX_FILE_MIB
from superagent.web.app import create_app
from test_auth import login


def eventually(read, predicate):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        value = read()
        if predicate(value):
            return value
        time.sleep(.02)
    raise AssertionError('Expected state did not become visible')


def test_admin_audit_and_pending_approval_are_scoped_to_the_right_people(platform, monkeypatch):
    started = threading.Event()
    release_model = threading.Event()
    executed = []

    class Provider:
        def chat(self, messages, tools):
            if any(message['role'] == 'tool' for message in messages):
                return {'role': 'assistant', 'content': 'Личный результат выполнения'}
            started.set()
            assert release_model.wait(5)
            return {
                'role': 'assistant', 'content': None,
                'tool_calls': [{'id': 'read', 'type': 'function', 'function': {
                    'name': 'office_read', 'arguments': json.dumps({'file_id': 'a' * 32, 'offset': 0, 'limit': 20}),
                }}],
            }

    def fake_skill(self, name, payload):
        executed.append((name, payload))
        return {'result': 'Закрытые данные документа'}

    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *args: Provider())
    monkeypatch.setattr('superagent.integrations.hub.Hub.run', fake_skill)
    auth = Auth(platform.root)
    auth.create('admin', 'admin-long-password', bootstrap=True)
    auth.create('alice', 'alice-long-password')
    auth.create('bobby', 'bobby-long-password')
    app = create_app(platform)
    with ExitStack() as stack:
        admin, alice, bob = [stack.enter_context(TestClient(app, base_url='http://localhost')) for _ in range(3)]
        login(admin, 'admin', 'admin-long-password')
        login(alice, 'alice', 'alice-long-password')
        login(bob, 'bobby', 'bobby-long-password')

        connection_view = alice.get('/api/connections/settings').json()
        assert set(connection_view) == {'connections', 'channels'}
        assert alice.put('/api/connections/settings', json=connection_view).status_code == 200
        assert alice.put('/api/connections/settings', json={'providers': {}}).status_code == 400

        assert alice.get('/api/audit/overview?scope=all').status_code == 403
        assert admin.get('/api/audit/overview?scope=all').json()['accounts'] == ['admin', 'alice', 'bobby']
        response = alice.post('/api/chat', json={'conversation': True, 'model': 'demo:office',
                                                 'message': 'Прочитай личный документ', 'transport': 'poll'})
        assert response.status_code == 200
        run_id = response.json()['run_id']
        try:
            assert started.wait(4)
            view = admin.get('/api/audit/overview?scope=all').json()
            assert [(row['user'], row['stage']) for row in view['active']] == [('alice', 'model')]
            assert bob.get('/api/audit/overview').json()['active'] == []
        finally:
            release_model.set()
        approvals = eventually(lambda: alice.get('/api/confirmations').json(), bool)
        approval, = approvals
        assert approval['skill'] == 'office_read'
        assert admin.get('/api/audit/overview?scope=all').json()['active'][0]['stage'] == 'confirmation'
        assert admin.get('/api/confirmations').json() == []
        assert bob.get('/api/confirmations').json() == []
        action = '/api/confirmations/' + approval['id']
        assert admin.post(action, json={'approved': True}).status_code == 404
        assert bob.post(action, json={'approved': True}).status_code == 404
        assert not executed

        # A different page with the same session can discover and approve the request.
        refreshed = TestClient(app, base_url='http://localhost', cookies=alice.cookies)
        try:
            assert refreshed.get('/api/confirmations').json()[0]['id'] == approval['id']
            assert refreshed.post(action, json={'approved': True}).status_code == 200
            assert refreshed.get('/api/confirmations').json() == []
        finally:
            refreshed.close()
        events = []
        def poll():
            response = alice.get('/api/chat/runs/' + run_id).json()
            events.extend(response['events'])
            return response
        eventually(poll, lambda response: response['done'])
        assert len(executed) == 1
        assert any(event['type'] == 'confirmation_result' and event['approved'] for event in events)

        reply = next(event for event in events if event['type'] == 'done')
        session_path = '/api/conversations/' + reply['session_id']
        feedback = session_path + f"/messages/{reply['message_id']}/feedback"
        assert bob.put(feedback, json={'rating': 'bad'}).status_code == 404
        assert admin.put(feedback, json={'rating': 'bad'}).status_code == 404
        assert alice.put(feedback, json={'rating': 'good'}).json() == {'rating': 'good'}
        saved = alice.get(session_path).json()[-1]
        assert saved['_message_id'] == reply['message_id'] and saved['_feedback'] == 'good'
        assert alice.put(feedback, json={'rating': 'bad'}).json() == {'rating': 'bad'}
        assert alice.put(feedback, json={'rating': None}).json() == {'rating': None}
        assert alice.get(session_path).json()[-1]['_feedback'] is None

        overview = admin.get('/api/audit/overview?scope=all&account=alice').json()
        assert overview['active'] == []
        assert {entry['user'] for entry in overview['events']} == {'alice'}
        assert all(not (entry.keys() & {'input', 'output', 'session_id'}) for entry in overview['events'])
        model_row = next(entry for entry in overview['events'] if entry['kind'] == 'model')
        path = f"/api/audit/request?account=alice&event_id={model_row['id']}"
        assert admin.get(path).json() == {'text': 'Прочитай личный документ'}
        assert bob.get(path).status_code == 403
        assert bob.get('/api/audit/overview').json()['events'] == []
        assert alice.get('/api/audit/overview').json()['events']


def test_office_upload_failures_show_safe_reasons_in_owner_and_admin_audit(platform):
    auth = Auth(platform.root)
    auth.create('admin', 'admin-long-password', bootstrap=True)
    auth.create('alice', 'alice-long-password')
    auth.create('bobby', 'bobby-long-password')
    app = create_app(platform)
    web = '/api/files'
    word = '/api/v1/word/files'
    headers = {'Content-Type': 'application/octet-stream', 'X-Office-Filename': 'private-name.docx'}
    invalid = b'private document content'
    buffer = io.BytesIO()
    with ZipFile(buffer, 'w') as archive:
        archive.writestr('[Content_Types].xml', '<Types/>')
        archive.writestr('word/document.xml', '<document/>')
        archive.writestr('word/_rels/document.xml.rels', '<Relationships>'
                         '<Relationship TargetMode="External" Target="https://private.example/document"/>'
                         '</Relationships>')

    with ExitStack() as stack:
        admin, alice, bob, guest = [stack.enter_context(TestClient(app, base_url='http://localhost')) for _ in range(4)]
        login(admin, 'admin', 'admin-long-password')
        login(alice, 'alice', 'alice-long-password')
        login(bob, 'bobby', 'bobby-long-password')
        with auth.connect() as db:
            uid, = db.execute("SELECT id FROM users WHERE username='alice'").fetchone()
            token = issue_token(auth, db, uid, 'Word', False, 1, word=True)['token']
        word_headers = {**headers, 'Authorization': f'Bearer {token}'}
        assert guest.post(web, headers=headers, content=invalid).status_code == 401
        assert guest.post(word, headers=headers, content=invalid).status_code == 401

        rejected = [
            (alice.post(web, headers=headers, content=invalid), 400, 'Повреждённый Office-документ', 'web'),
            (alice.post(web, headers={**headers, 'Content-Length': str(MAX_FILE + 1)}, content=b''),
             413, f'Документ превышает лимит загрузки. Загружайте файлы до {MAX_FILE_MIB} МиБ.', 'web'),
            (guest.post(word, headers=word_headers, content=buffer.getvalue()),
             400, 'Документ содержит внешние подключения', 'word'),
            (alice.post(web, json={'name': 'private-name.docx', 'data': 'invalid'}), 400,
             'Нужны имя файла и содержимое base64', 'web'),
        ]
        for response, code, reason, _ in rejected:
            assert response.status_code == code, response.text
            assert response.json() == {'detail': reason}
        assert alice.get('/api/files').json() == []
        assert bob.get('/api/audit/overview').json()['events'] == []
        assert alice.get('/api/audit/overview?scope=all').status_code == 403
        expected = [(code, reason, channel) for _, code, reason, channel in reversed(rejected)]
        local = alice.get('/api/audit/overview?status=error').json()['events']
        assert all(row['kind'] == 'office_upload' and row['user'] == 'alice' and row['input'] is None for row in local)
        assert [(row['output']['http_status'], row['output']['error'], row['output']['channel']) for row in local] == expected

        report = admin.get('/api/audit/overview?scope=all&account=alice&status=error')
        rows = report.json()['events']
        assert [(row['upload_error'], row['upload_channel']) for row in rows] == [(reason, channel)
                                                                               for _, reason, channel in expected]
        assert all(row['account'] == 'alice' and 'input' not in row and 'output' not in row for row in rows)
        for secret in ('private-name', 'private document content', 'private.example', token):
            assert secret not in report.text
            assert secret not in json.dumps(local)


def test_transcription_overview_filters_and_projects_only_known_metadata(platform):
    auth = Auth(platform.root)
    auth.create('admin', 'admin-long-password', bootstrap=True)
    auth.create('alice', 'alice-long-password')
    with auth.connect() as db:
        uid, = db.execute("SELECT id FROM users WHERE username='alice'").fetchone()
    with ExitStack() as stack:
        service = auth.service({'id': uid})
        stack.callback(service.close)
        record_transcription(service.audit, server=False, stage='model')
        record_transcription(service.audit, server=True, stage='error', code='no_speech', duration_ms=3100)
        app = create_app(platform)
        admin, alice = [stack.enter_context(TestClient(app, base_url='http://localhost')) for _ in range(2)]
        login(admin, 'admin', 'admin-long-password')
        login(alice, 'alice', 'alice-long-password')
        path = '/api/audit/overview?agent=transcription'
        assert admin.get(path).json()['events'] == []
        assert alice.get(path + '&scope=all').status_code == 403
        local, = alice.get(path + '&skill=audio_local').json()['events']
        assert local['input'] is None and local['output'] == {'stage': 'model'}

        report = path + '&scope=all&account=alice&skill=audio_server&status=error'
        event, = admin.get(report).json()['events']
        assert event['user'] == event['account'] == 'alice'
        assert event['transcription_stage'] == 'error' and event['transcription_code'] == 'no_speech'
        assert event['duration_ms'] == 3100
        assert not event.keys() & {'input', 'output', 'session_id'}
        assert admin.get(f"/api/audit/request?account=alice&event_id={event['id']}").status_code == 404

        # A malformed or historical payload must not leak content even under a known field name.
        service.audit.record(agent='transcription', kind='transcription', skill='audio_server', status='error',
                             output={'stage': 'private.wav', 'code': 'private text', 'error': 'private message'})
        response = admin.get(report)
        invalid, _ = response.json()['events']
        assert invalid['transcription_stage'] is None and invalid['transcription_code'] is None
        assert 'private' not in response.text
