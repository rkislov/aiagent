import json

from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.integrations.smart_folders import SmartFolders
from superagent.web.app import create_app
from test_auth import login


def test_reuse_answer_is_a_private_editable_draft(platform, monkeypatch):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    with auth.connect() as db:
        uid, = db.execute("SELECT id FROM users WHERE username='owner'").fetchone()
    memory = auth.service({'id': uid}).runner.conversation_memory()
    memory.ensure('contract', '__conversation__', 'Проверка договора')
    memory.append('contract', {'role': 'user', 'content': 'Проанализируй договор с позиции покупателя.'
                  '\n\nПрикреплённые файлы (для чтения используй office_read):\nсекретный-id-файла'})
    memory.append('contract', {'role': 'tool', 'name': 'office_read', 'content': '{"value": "текст договора"}'})
    memory.append('contract', {'role': 'tool', 'name': 'office_redline', 'content': '{"error": "фрагмент не найден"}'})
    message_id = memory.append('contract', {'role': 'assistant', 'content': 'Готов анализ договора.'})

    class Model:
        def chat(self, messages, tools):
            assert not tools
            assert json.loads(messages[-1]['content']) == {
                'request': 'Проанализируй договор с позиции покупателя.',
                'answer': 'Готов анализ договора.',
                'skills': ['office_read'],
            }
            return {'content': '```json\n{"title":"Проверить договор","category":"Документы","prompt":"Проверь приложенный договор."}\n```'}

    monkeypatch.setattr('superagent.web.reuse.make_provider', lambda model, config: Model())
    app = create_app(platform)
    with TestClient(app, base_url='http://localhost') as owner, TestClient(app, base_url='http://localhost') as member:
        login(owner, 'owner', 'long-owner-password')
        login(member, 'member', 'long-member-password')
        source = {'kind': 'action', 'model': 'demo:office', 'session_id': 'contract', 'message_id': message_id}
        assert member.post('/api/reuse-answer', json=source).status_code == 404
        initial = owner.get('/api/quick-actions').json()
        response = owner.post('/api/reuse-answer', json=source)
        assert response.is_success
        assert owner.get('/api/quick-actions').json() == initial
        saved = owner.post('/api/quick-actions', json={**response.json(), 'mode': 'draft'})
        assert saved.status_code == 201
        assert saved.json()['actions'][-1]['title'] == 'Проверить договор'
        assert member.get('/api/quick-actions').json() == initial
        rule = owner.post('/api/memory/rules', json={'text': 'Учитывай интересы покупателя'}).json()
        assert member.get('/api/memory/rules').json() == []
        path = '/api/memory/rules/' + rule['id']
        headers = {'Content-Type': 'application/json'}
        assert member.delete(path, headers=headers).status_code == 404
        assert owner.delete(path, headers=headers).status_code == 204
        assert owner.get('/api/memory/rules').json() == []


def test_rules_reach_only_their_selected_scope_and_can_be_disabled(platform):
    folder = SmartFolders(platform.root).save('Договоры')

    class Model:
        def chat(self, messages, tools):
            self.instructions = messages[0]['content']
            return {'role': 'assistant', 'content': 'Готово'}

    def run(session_id, agent=None, folders=None):
        model = Model()
        events = list(platform.runner.run_conversation('Проверь документ', 'demo:office', attached_agent=agent,
                      session_id=session_id, provider=model, folders=folders))
        return model.instructions, events[-1].get('memory_rules', [])

    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        personal = 'Указывай источники выводов'
        specific = 'Оформи правки покупателя в DOCX'
        folder_rule = 'Сравни редакции по пунктам'
        rules = '/api/memory/rules'
        assert client.post(rules, json={'text': personal}).status_code == 201
        scoped = client.post(rules, json={'text': specific, 'scope': 'agent', 'target': 'office_assistant'})
        assert scoped.status_code == 201
        assert client.post(rules, json={'text': folder_rule, 'scope': 'folder', 'target': folder['id']}).status_code == 201
        assert client.post(rules, json={'text': folder_rule, 'scope': 'folder', 'target': 'missing-folder'}).status_code == 400
        instructions, applied = run('ordinary')
        assert applied == [personal] and personal in instructions
        assert specific not in instructions and folder_rule not in instructions
        instructions, applied = run('scoped', 'office_assistant', [folder['id']])
        assert set(applied) == {personal, specific, folder_rule}
        assert all(text in instructions for text in applied)
        settings = client.put('/api/conversations/scoped/settings', json={'memory_enabled': False})
        assert settings.json()['memory_enabled'] is False
        assert run('scoped', 'office_assistant')[1] == []
        row = scoped.json()
        rule_id = row.pop('id')
        assert client.put(rules + '/' + rule_id, json={**row, 'enabled': False}).is_success
        assert run('new-scoped', 'office_assistant')[1] == [personal]


def test_project_rule_provenance_and_single_request_exclusion(platform, monkeypatch):
    from test_conversations_poll import Recorder
    recorder = Recorder()
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: recorder)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        project = client.post('/api/projects', json={'title': 'Договоры'}).json()
        rules = '/api/memory/rules'
        draft = dict(text='Покажи сроки в таблице', scope='project', target=project['id'])
        assert client.post(rules, json={**draft, 'target': 'a' * 32}).status_code == 404
        rule = client.post(rules, json=draft).json()
        personal = client.post(rules, json={'text': 'Пиши кратко'}).json()
        ordinary = dict(message='Тест', conversation=True, session_id='ordinary')
        chat = dict(ordinary, session_id='projectchat', project_id=project['id'], project_revision=project['revision'])

        def send(body):
            response = client.post('/api/chat', json=body)
            assert response.is_success, response.text
            return recorder.calls[-1][0]

        assert rule['text'] not in send(ordinary)[0]['content']
        assert rule['text'] in send(chat)[0]['content']
        history = client.get('/api/conversations/projectchat').json()
        assert history[-1]['_memory_rules'] == [rule['text'], personal['text']]
        assert history[-1]['_memory_rule_sources'][0] == dict(
            id=rule['id'], scope='project', target=project['id'], label=project['title'])
        messages = send(dict(chat, excluded_rules=[rule['id']]))
        assert rule['text'] not in str(messages) and rule['id'] not in str(messages)
        assert personal['text'] in messages[0]['content']
        assert rule['text'] in send(chat)[0]['content']
        assert rule['text'] not in send(dict(chat, memory_enabled=False))[0]['content']
        assert client.post('/api/chat', json=dict(chat, excluded_rules=['bad'])).status_code == 422
        assert client.get(rules).json() == [personal, rule]
