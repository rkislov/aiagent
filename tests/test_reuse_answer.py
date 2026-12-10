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
