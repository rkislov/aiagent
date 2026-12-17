"""Questions use the selected folder and one model call, without chat history."""
import json
import threading

import pytest

from superagent.auth import Auth
from superagent.core.folder_context import execute_index
from superagent.core.model_policy import Policy
from superagent.gateway.config import ModelRoutingSettings
from superagent.integrations import folder_index
from superagent.integrations.smart_folders import SmartFolders
from test_background_jobs import web
from test_user_admin_sharing import enroll


MODEL = 'ollama:folder-test'
QUESTION = {'question': 'Когда поставка QSECRET?', 'model': MODEL}
TEXT = 'Поставка DOCSECRET назначена на 19 мая.'


@pytest.fixture
def folder(platform):
    platform.config.providers['ollama'].models = ['folder-test']
    folders = SmartFolders(platform.root)
    target = folders.save('Поставка')['id']
    document = folders.store.save('delivery.txt', TEXT.encode())
    folders.add(target, [document['id']])
    return folders, target, document


@pytest.mark.parametrize('indexed', [False, True])
def test_folder_answer_has_verifiable_source_and_metadata_only_audit(platform, folder, monkeypatch, indexed):
    folders, target, document = folder
    other = folders.save('Другая поставка')['id']
    private = folders.store.save('private.txt', b'OUTSIDESECRET')
    folders.add(other, [private['id']])
    calls = []
    if indexed:
        platform.config.embeddings.enabled = True
        monkeypatch.setattr(folder_index, 'embed', lambda config, chunks, **kw: [[1., 0.] for _ in chunks])
        folders.configure_index(target, platform.config, True)
        assert execute_index(platform, threading.Event())

    class Model:
        def chat(self, messages, tools):
            calls.append((messages, tools))
            return {'content': 'ANSWERSECRET 19 мая [[D1]]. Спорный факт [[D999]].'}

    monkeypatch.setattr('superagent.web.smart_folders.make_provider', lambda *_: Model())
    with web(platform) as client:
        response = client.post(f'/api/smart-folders/{target}/ask', json=QUESTION)
        assert response.is_success, response.text
        assert 'no-store' in response.headers['cache-control']
        (messages, tools), = calls
        assert not tools
        prompt = json.dumps(messages, ensure_ascii=False)
        assert all(value in prompt for value in ('QSECRET', 'DOCSECRET', '[[D1]]'))
        assert 'OUTSIDESECRET' not in prompt and private['id'] not in prompt
        data = response.json()
        assert data['total'] == 1 and not data['partial'] and data['semantic'] is indexed
        source, = data['sources']
        assert source['name'] == document['name'] and 'DOCSECRET' in source['excerpt']
        assert source['url'] == f"/?source={document['id']}&fragment=1"
        assert source['cited'] and 'ANSWERSECRET' in data['answer']
        assert data['answer'].count('/?source=') == 1 and source['url'] in data['answer']
        assert '[[D999]]' not in data['answer'] and 'не подтверждён' in data['answer']
        assert client.get(f"/api/files/{document['id']}/fragments/1").json()['text'] == TEXT
        assert client.get('/api/conversations').json() == []
        audit = platform.audit.query(agent='folder_question')
        assert audit and 'SECRET' not in json.dumps(audit)


def test_link_opens_the_complete_source_window(platform, folder, monkeypatch):
    folders, target, original = folder
    folders.remove(target, original['id'])
    doc = folders.store.save('terms.txt', 'Основные условия\nСрок поставки — 30 дней.'.encode())
    folders.add(target, [doc['id']])

    class Model:
        def chat(self, messages, tools):
            return {'content': 'Срок поставки составляет 30 дней [[D1]].'}

    monkeypatch.setattr('superagent.web.smart_folders.make_provider', lambda *_: Model())
    with web(platform) as client:
        response = client.post(f'/api/smart-folders/{target}/ask', json=QUESTION).json()
        assert f"/?source={doc['id']}&fragment=1&end=2" in response['answer']
        path = f"/api/files/{doc['id']}/fragments/"
        assert '30 дней' in client.get(path + '1?end=2').json()['text']
        assert '30 дней' not in client.get(path + '1').json()['text']
        for suffix in ('2?end=1', '1?end=3', '1?end=20001'):
            assert client.get(path + suffix).status_code == 404


def test_invalid_folder_questions_never_reach_model(platform, folder, monkeypatch):
    folders, target, _ = folder
    empty = folders.save('Пустая')['id']
    path = f'/api/smart-folders/{target}/ask'
    monkeypatch.setattr('superagent.web.smart_folders.make_provider', lambda *_: pytest.fail('unexpected model call'))
    with web(platform) as client:
        for update in ({'question': '   '}, {'question': 'a' * 4001}, {'files': ['f' * 32]}):
            assert client.post(path, json={**QUESTION, **update}).status_code in (400, 422)
        assert client.post(path, json={**QUESTION, 'model': 'ollama:unknown'}).status_code in (400, 403)
        assert client.post(f'/api/smart-folders/{empty}/ask', json=QUESTION).status_code == 400
        platform.config._policy_lookup = lambda _: Policy(mode='masked')
        assert client.post(path, json=QUESTION).status_code == 403


def test_other_account_cannot_ask_about_a_folder(platform, monkeypatch):
    auth = Auth(platform.root)
    owner, _, _ = enroll(auth, 'owner')
    _, session, _ = enroll(auth, 'member')
    folders = SmartFolders(auth.service(owner).root)
    target = folders.save('Закрытая')['id']
    folders.add(target, [folders.store.save('private.txt', b'PRIVATE')['id']])
    monkeypatch.setattr('superagent.web.smart_folders.make_provider', lambda *_: pytest.fail('unexpected model call'))
    with web(platform, authenticated=True) as client:
        client.cookies.set('session', session)
        response = client.post(f'/api/smart-folders/{target}/ask', json={**QUESTION, 'model': 'ollama:qwen3:8b'})
        assert response.status_code in (400, 404) and 'PRIVATE' not in response.text


def test_local_only_requires_trusted_loopback_and_skips_external_search(platform, folder, monkeypatch):
    _, target, _ = folder
    path = f'/api/smart-folders/{target}/ask'
    draft = {**QUESTION, 'local_only': True}
    endpoint = platform.config.providers['ollama']
    platform.config.embeddings.enabled = True
    monkeypatch.setattr(folder_index, 'search', lambda *_: pytest.fail('unexpected semantic search'))
    monkeypatch.setattr('superagent.web.smart_folders.make_provider', lambda *_: pytest.fail('unexpected model call'))
    with web(platform) as client:
        assert client.post(path, json=draft).status_code == 403
        endpoint.routing['folder-test'] = ModelRoutingSettings(trusted=True)
        endpoint.base_url = 'https://remote.invalid'
        assert client.post(path, json=draft).status_code == 403

        class Local:
            def chat(self, messages, tools):
                return {'content': '19 мая [[D1]].'}

        endpoint.base_url = 'http://127.0.0.1:11434'
        monkeypatch.setattr('superagent.web.smart_folders.make_provider', lambda *_: Local())
        response = client.post(path, json=draft)
        assert response.is_success and not response.json()['semantic']


@pytest.mark.parametrize('remove, status', [(True, 409), (False, 502)])
def test_membership_change_or_provider_failure_exposes_no_text(platform, folder, monkeypatch, remove, status):
    folders, target, document = folder

    class Model:
        def chat(self, messages, tools):
            if not remove:
                raise ValueError('UPSTREAMSECRET')
            folders.remove(target, document['id'])
            return {'content': 'STALESECRET [[D1]]'}

    monkeypatch.setattr('superagent.web.smart_folders.make_provider', lambda *_: Model())
    with web(platform) as client:
        response = client.post(f'/api/smart-folders/{target}/ask', json=QUESTION)
        assert response.status_code == status, response.text
        assert 'SECRET' not in response.text
        assert 'SECRET' not in json.dumps(platform.audit.query())
