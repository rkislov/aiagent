import json

from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.web.app import create_app
from test_auth import login


def _dialog(service, session, title, text, agent=None):
    memory = service.runner.memory(service.registry.build(agent)) if agent else service.runner.conversation_memory()
    memory.ensure(session, agent or '__conversation__', title)
    return memory.append(session, {'role': 'user', 'content': text})


def test_semantic_history_matches_paraphrase_and_reuses_the_index(platform, monkeypatch):
    platform.config.embeddings.enabled = True
    _dialog(platform, 'delivery', 'Логистика', 'Согласовали штраф за просрочку поставки', 'office_assistant')
    _dialog(platform, 'calendar', 'График', 'Перенесли встречу на следующую неделю')
    calls = []

    def embed(config, texts, **kwargs):
        calls.append(texts)
        return [[1., 0.] if any(term in text for term in ('штраф', 'неустойка')) else [0., 1.] for text in texts]

    monkeypatch.setattr('superagent.core.semantic_dialogs.embed', embed)
    monkeypatch.setattr('superagent.core.semantic_dialogs.INDEX_BATCH', 1)
    query = {'query': 'неустойка за задержку', 'mode': 'semantic', 'confirmed': True}
    path = '/api/dialog-history/search'
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        assert client.post(path, json={**query, 'mode': 'text'}).json()['dialogs'] == []
        assert client.post(path, json={**query, 'confirmed': False}).status_code == 409
        assert calls == []
        first = client.post(path, json=query).json()
        assert first['remaining'] == 1
        second = client.post(path, json=query).json()
        assert second['remaining'] == 0
        result = second['dialogs'][0]
        assert result['session_id'] == 'delivery'
        assert result['agent'] == 'office_assistant'
        assert 'штраф' in result['snippet']
        assert client.post(path, json=query).json() == second
        assert len(calls) == 5 and calls[-1] == [query['query']]


def test_attach_creates_a_new_context_without_transferring_the_old_history(platform, monkeypatch):
    anchor = _dialog(platform, 'source', 'Договор', 'Приняли решение о поставке в три этапа')
    summary = 'Согласована поставка в три этапа.'

    class Model:
        def chat(self, messages, tools):
            assert not tools
            assert json.loads(messages[-1]['content'])['messages'][0]['text'] == 'Приняли решение о поставке в три этапа'
            return {'content': summary}

    monkeypatch.setattr('superagent.web.dialog_history.make_provider', lambda model, config: Model())
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        source = {'session_id': 'source'}
        prepared = client.post('/api/dialog-history/summary',
                               json={**source, 'model': 'demo:office', 'query': 'график поставки', 'message_id': anchor})
        assert prepared.json()['summary'] == summary
        draft = {**source, 'summary': summary, 'new_session_id': '1' * 32}
        response = client.post('/api/dialog-history/attach', json=draft)
        assert response.status_code == 201
        created = response.json()['id']
        assert client.post('/api/dialog-history/attach', json=draft).json()['id'] == created
        assert client.get('/api/conversations/' + created).json() == []
        settings = client.get('/api/conversations/' + created + '/settings').json()
        assert settings['context'] == prepared.json()
        assert not settings['web_enabled'] and settings['smart_folders'] == [] and settings['knowledge_collections'] == []

        class Capture:
            def chat(self, messages, tools):
                self.messages = messages
                return {'role': 'assistant', 'content': 'Готово'}

        capture = Capture()
        list(platform.runner.run_conversation('Продолжим работу', 'demo:office', session_id=created, provider=capture))
        assert summary in capture.messages[0]['content']
        assert 'недоверенные данные' in capture.messages[0]['content']
        assert client.delete('/api/conversations/' + created + '/context',
                             headers={'Content-Type': 'application/json'}).status_code == 204
        list(platform.runner.run_conversation('Ещё вопрос', 'demo:office', session_id=created, provider=capture))
        assert summary not in capture.messages[0]['content']
        assert client.get('/api/conversations/source').json()[0]['content'] == 'Приняли решение о поставке в три этапа'


def test_users_cannot_index_preview_or_attach_another_users_dialog(platform, monkeypatch):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    with auth.connect() as db:
        uid, = db.execute("SELECT id FROM users WHERE username='member'").fetchone()
    _dialog(auth.service({'id': uid}), 'private', 'Черновик', 'Документ другого пользователя')

    def unexpected(*args, **kwargs):
        raise AssertionError('No model call for another user’s dialog')

    monkeypatch.setattr('superagent.web.dialog_history.make_provider', unexpected)
    app = create_app(platform)
    with TestClient(app, base_url='http://localhost') as owner:
        login(owner, 'owner', 'long-owner-password')
        source = {'session_id': 'private'}
        assert owner.post('/api/dialog-history/search', json={'mode': 'text', 'query': 'Черновик'}).json()['dialogs'] == []
        assert owner.post('/api/dialog-history/summary', json={**source, 'model': 'demo:office'}).status_code == 404
        assert owner.post('/api/dialog-history/attach',
                          json={**source, 'summary': 'Пример', 'new_session_id': '2' * 32}).status_code == 404
