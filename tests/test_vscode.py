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
        assert client.request('DELETE', route + '/' + credential['id'], json={}).is_success
        assert client.get(catalog, headers=header).status_code == 401
