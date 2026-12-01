import io
import json
import shutil
import time
from xml.etree import ElementTree

import pytest
from docx import Document
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.integrations.office_files import OfficeFiles
from superagent.web.app import create_app
from test_passkeys_api import ORIGIN
from test_user_admin_sharing import enroll


def test_word_manifest_uses_trusted_https_origin_and_narrows_frame_exception(platform):
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        manifest = client.get('/word/manifest.xml')
        assert manifest.is_success
        xml = ElementTree.fromstring(manifest.content)
        assert xml.find('.//{*}Host').attrib['Name'] == 'Document'
        assert xml.find('.//{*}SourceLocation').attrib['DefaultValue'] == ORIGIN + '/word/panel'
        icon = xml.find('.//{*}IconUrl').attrib['DefaultValue']
        assert icon == ORIGIN + '/static/word-icon32.png'
        assert client.get(icon).headers['content-type'] == 'image/png'
        assert 'attachment' in manifest.headers['content-disposition']
        panel = client.get('/word/panel')
        assert panel.is_success
        assert 'officeapis.public.onecdn.static.microsoft' in panel.headers['content-security-policy']
        assert 'x-frame-options' not in panel.headers
        assert client.get('/').headers['x-frame-options'] == 'DENY'


def review_provider(messages, tools):
    assert {tool['function']['name'] for tool in tools} == {'office_read', 'office_redline'}
    attached = json.loads(messages[-1]['content'].splitlines()[-1])[0]
    return {
        'role': 'assistant', 'tool_calls': [{
            'id': 'redline', 'type': 'function', 'function': {
                'name': 'office_redline', 'arguments': json.dumps({
                    'file_id': attached['file_id'], 'name': 'Правки.docx',
                    'edits': [{'old': 'пять дней', 'new': 'семь рабочих дней',
                               'path': 'paragraph/1', 'comment': 'Уточнён срок.'}],
                }),
            },
        }],
    }


@pytest.mark.parametrize('selection', [True, False])
def test_word_review_requires_scope_and_bound_approval_and_downloads_native_changes(platform, monkeypatch, selection):
    auth = Auth(platform.root)
    user, owner_session, codes = enroll(auth, 'word_owner')
    outsider, outsider_session, outsider_codes = enroll(auth, 'word_outsider')
    owner_root = auth.service(user).root
    store = OfficeFiles(owner_root)
    (owner_root / 'agents/office_assistant.yaml').write_bytes((platform.root / 'agents/office_assistant.yaml').read_bytes())
    shutil.copytree(platform.root / 'skills', owner_root / 'skills', dirs_exist_ok=True)

    class Provider:
        def chat(self, messages, tools):
            if messages[-1]['role'] == 'tool':
                return {'role': 'assistant', 'content': 'Рецензирование завершено.'}
            return review_provider(messages, tools)

    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: Provider())
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        def issue(session, code, word):
            client.cookies.set('session', session, domain='localhost.local')
            response = client.post('/api/access-tokens', json={
                'label': 'Test', 'password': 'very-long-password', 'code': code, 'can_run': True, 'word': word,
            })
            assert response.is_success, response.text
            return {'Authorization': 'Bearer ' + response.json()['token']}

        headers = issue(owner_session, codes[0], True)
        same_owner = issue(owner_session, codes[1], True)
        read_token = issue(owner_session, codes[2], False)
        foreign = issue(outsider_session, outsider_codes[0], True)
        files = '/api/v1/word/files'
        assert client.get('/api/v1/word/agents').status_code == 401
        assert client.get('/api/v1/word/agents', headers=read_token).status_code == 403
        assert client.get('/api/v1/word/agents', headers=foreign).json()['agents'] == []
        assert client.get('/api/v1/word/agents', headers=headers).json()['agents'][0]['id'] == 'office_assistant'

        if selection:
            path = files + '/selection'
            payload = {'json': {'text': 'Срок поставки — пять дней.\rВторая строка.'}}
        else:
            doc = Document()
            doc.add_paragraph('Срок поставки — пять дней.', style='List Number')
            buffer = io.BytesIO()
            doc.save(buffer)
            path = files
            payload = {'content': buffer.getvalue()}
            headers.update({'Content-Type': 'application/octet-stream', 'X-Office-Filename': 'Contract.docx'})
        uploaded = client.post(path, headers=headers, **payload)
        assert uploaded.status_code == 201, uploaded.text
        headers.pop('Content-Type', None)
        source = uploaded.json()['id']
        assert client.get(f'{files}/{source}/download', headers=foreign).status_code == 400
        assert client.get(f'{files}/{source}/download', headers=read_token).status_code == 403
        if selection:
            saved = Document(io.BytesIO(store.read(source)[1]))
            assert [p.text for p in saved.paragraphs] == ['Срок поставки — пять дней.', 'Вторая строка.']

        runs = '/api/v1/word/runs'
        draft = {'agent': 'office_assistant', 'file_id': source, 'message': 'Уточни срок и сохрани правки'}
        assert client.post(runs, headers=read_token, json=draft).status_code == 403
        assert client.post(runs, headers=foreign, json=draft).status_code == 400
        run = client.post(runs, headers=headers, json=draft)
        assert run.status_code == 202, run.text
        run_id = run.json()['run_id']
        events = []

        def poll(until):
            for _ in range(100):
                result = client.get('/api/v1/runs/' + run_id, headers=headers).json()
                events.extend(result['events'])
                if until(result):
                    return
                time.sleep(.015)
            pytest.fail(str(events))

        poll(lambda _: any(event['type'] == 'confirmation' for event in events))
        confirmation = next(event for event in events if event['type'] == 'confirmation')
        assert confirmation['skill'] == 'office_redline'
        route = f"{runs}/{run_id}/confirmations/{confirmation['id']}"
        assert len(store.list()) == 1
        for credential in (same_owner, foreign):
            assert client.post(route, json={'approved': True}, headers=credential).status_code == 404
        assert client.post(route, json={'approved': True}, headers=read_token).status_code == 403
        assert client.post(route, json={'approved': True}, headers=headers).is_success
        poll(lambda result: result['done'])

        output = next(event['output']['file'] for event in events if event['type'] == 'skill_result')
        assert output['source'] == source and len(store.list()) == 2
        result = client.get(f"{files}/{output['id']}/download", headers=headers)
        assert result.is_success
        reviewed = Document(io.BytesIO(result.content))
        assert reviewed.paragraphs[0]._p.xpath('./w:ins') and reviewed.paragraphs[0]._p.xpath('./w:del')
        assert list(reviewed.comments)[0].text == 'Уточнён срок.'
        if not selection:
            assert reviewed.paragraphs[0].style.name == 'List Number'
