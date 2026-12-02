import json
import time

from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.gateway.models import Agent
from superagent.web.app import create_app
from test_user_admin_sharing import enroll


def test_vscode_code_run_uses_only_sent_code_and_its_own_token(platform, monkeypatch):
    auth = Auth(platform.root)
    owner, session, codes = enroll(auth, 'owner')
    member, _, _ = enroll(auth, 'member')
    root = auth.service(owner).root
    (root / 'config.yaml').write_text('providers:\n  local:\n    type: ollama\n    models: [code]\n')
    local = Agent(name='reviewer', model='local:code', instructions='Review the input.',
                  skills=['office_read', 'web_read'])
    auth.service(owner).registry.save_agent(local)
    auth.service(member).registry.save_agent(local.model_copy(update={'name': 'private_reviewer'}))
    payload = {'agent': 'reviewer', 'mode': 'edit', 'instruction': 'Use addition', 'filename': 'calc.py',
               'language': 'python', 'code': 'x = a - b\n', 'start_line': 3}
    checks = []

    class Model:
        def chat(self, messages, tools):
            checks.append((list(messages), tools))
            if 'files' in json.loads(messages[-1]['content']):
                return {'role': 'assistant', 'content': json.dumps({'summary': 'Rename argument', 'changes': [
                    {'id': 'f1', 'replacement': 'def calculate(total):\n    return total\n'},
                    {'id': 'f2', 'replacement': 'assert calculate(total=2) == 2\n'},
                ]})}
            return {'role': 'assistant', 'content': json.dumps({'summary': 'Use +', 'replacement': 'x = a + b\n'})}

    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda model, config: Model())
    with TestClient(create_app(platform), base_url='https://localhost') as client:
        client.cookies.set('session', session, domain='localhost.local')
        route = '/api/access-tokens'

        def issue(label, code, **scope):
            response = client.post(route, json={'label': label, 'password': 'very-long-password', 'code': code, **scope})
            assert response.is_success, response.text
            return response.json()

        def bearer(token):
            return {'Authorization': 'Bearer ' + token['token']}

        credential = issue('VS Code', codes[0], vscode=True, can_run=True)
        header = bearer(credential)
        other_header = bearer(issue('Another device', codes[1], vscode=True))
        api_header = bearer(issue('Ordinary API', codes[2], can_run=True))
        catalog = '/api/v1/vscode/agents'
        runs = '/api/v1/vscode/runs'
        assert client.get(catalog).status_code == 401
        assert client.get(catalog, headers=api_header).status_code == 403
        assert client.get('/api/v1/agents', headers=header).status_code == 403
        assert client.post('/api/v1/runs', json={'agent': 'reviewer', 'message': 'Code'}, headers=header).status_code == 403
        assert client.post('/mcp', json={}, headers=header).status_code == 403
        rows = client.get(route).json()
        assert any(row['vscode'] and not row['can_run'] for row in rows)
        agents = client.get(catalog, headers=header).json()['agents']
        assert {agent['id'] for agent in agents} == {'software_developer', 'reviewer'}
        assert client.get('/api/agent-templates/software_developer').json()['name'] == 'software_developer'
        assert client.post(runs, json={**payload, 'agent': 'private_reviewer'}, headers=header).status_code == 404
        assert client.post(runs, json={**payload, 'mode': 'terminal'}, headers=header).status_code == 422
        response = client.post(runs, json=payload, headers=header)
        assert response.status_code == 202, response.text
        run = runs + '/' + response.json()['run_id']
        assert client.get(run, headers=other_header).status_code == 404
        events = []
        for _ in range(50):
            batch = client.get(run, headers=header).json()
            events.extend(batch['events'])
            if batch['done']:
                break
            time.sleep(.02)
        assert batch['done']
        assert json.loads(events[-1]['content'])['replacement'] == 'x = a + b\n'
        (messages, tools), = checks
        assert tools == []
        assert len(messages) == 2
        assert 'Review the input.' in messages[0]['content']
        assert 'replacement' in messages[0]['content']
        assert json.loads(messages[1]['content'])['code'] == payload['code']

        files = [
            {'id': 'f1', 'path': 'src/calc.py', 'language': 'python', 'code': 'def calculate(x):\n    return x\n'},
            {'id': 'f2', 'path': 'tests/calc.py', 'language': 'python', 'code': 'assert calculate(x=2) == 2\n'},
        ]
        project = {'agent': 'reviewer', 'mode': 'project_edit', 'instruction': 'Rename argument', 'files': files}
        assert client.post(runs, json={**project, 'files': [files[0], files[0]]}, headers=header).status_code == 422
        large_files = [{**file, 'code': 'x' * 30_001} for file in files]
        assert client.post(runs, json={**project, 'files': large_files}, headers=header).status_code == 422
        project_run = client.post(runs, json=project, headers=header)
        assert project_run.status_code == 202, project_run.text
        project_events = []
        for _ in range(50):
            batch = client.get(runs + '/' + project_run.json()['run_id'], headers=header).json()
            project_events.extend(batch['events'])
            if batch['done']:
                break
            time.sleep(.02)
        assert batch['done']
        assert [change['id'] for change in json.loads(project_events[-1]['content'])['changes']] == ['f1', 'f2']
        project_messages, project_tools = checks[-1]
        assert not project_tools
        assert 'changes' in project_messages[0]['content']
        assert json.loads(project_messages[1]['content'])['files'] == files
        assert client.request('DELETE', route + '/' + credential['id'], json={}).is_success
        assert client.get(catalog, headers=header).status_code == 401
