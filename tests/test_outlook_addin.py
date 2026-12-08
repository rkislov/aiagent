import json
from xml.etree import ElementTree

from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.client_tokens import issue_token
from superagent.web.app import create_app
from test_passkeys_api import ORIGIN
from test_user_admin_sharing import enroll


def test_outlook_manifest_has_read_only_scope_and_panel_can_embed_in_outlook(platform):
    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        response = client.get('/outlook/manifest.xml')
        assert response.is_success
        manifest = ElementTree.fromstring(response.content)
        assert manifest.find('.//{*}Permissions').text == 'ReadItem'
        assert manifest.find('.//{*}SourceLocation').attrib['DefaultValue'] == ORIGIN + '/outlook/panel'
        panel = client.get('/outlook/panel')
        assert 'https://outlook.live.com' in panel.headers['content-security-policy']
        assert 'x-frame-options' not in panel.headers
        assert client.get('/').headers['x-frame-options'] == 'DENY'
        for icon in manifest.findall('.//{*}Image[@DefaultValue]'):
            assert client.get(icon.attrib['DefaultValue']).headers['content-type'] == 'image/png'


def test_outlook_token_limits_analysis_to_supplied_mail_and_can_be_revoked(platform, monkeypatch):
    auth = Auth(platform.root)
    user, session, codes = enroll(auth, 'outlook_user')
    workspace = auth.service(user)
    (workspace.root / 'config.yaml').write_text(
        'providers:\n  local:\n    type: ollama\n    base_url: http://localhost:11434/v1\n    models: [mail-test]\n'
    )
    private = 'Тестовое письмо с содержимым, которое не должно сохраниться в аудите.'

    class Model:
        def chat(self, messages, tools):
            assert tools == []
            assert json.loads(messages[-1]['content'])['body'] == private
            assert 'данные' in messages[0]['content']
            return {'content': 'Согласовать сроки.'}

    monkeypatch.setattr('superagent.web.outlook_addin.make_provider', lambda model, config: Model())

    with TestClient(create_app(platform), base_url=ORIGIN) as client:
        client.cookies.set('session', session, domain='localhost.local')
        issued = client.post('/api/access-tokens', json={
            'label': 'Outlook', 'outlook': True, 'can_run': True,
            'password': 'very-long-password', 'code': codes[0],
        })
        assert issued.is_success, issued.text
        headers = {'Authorization': 'Bearer ' + issued.json()['token']}
        models = '/api/v1/outlook/models'
        analyze = '/api/v1/outlook/analyze'
        assert client.get(models).status_code == 401
        with auth.connect() as db:
            standard = issue_token(auth, db, user['id'], 'API', True, 1)['token']
        assert client.get(models, headers={'Authorization': 'Bearer ' + standard}).status_code == 403
        assert client.get('/api/v1/models', headers=headers).status_code == 403
        assert client.get('/api/v1/word/agents', headers=headers).status_code == 403
        assert client.get(models, headers=headers).json() == {'models': ['local:mail-test']}
        draft = {'model': 'local:mail-test', 'mode': 'triage', 'body': private}
        assert client.post(analyze, json={**draft, 'model': 'local:missing'}, headers=headers).status_code == 404
        assert client.post(analyze, json=draft, headers=headers).json() == {'answer': 'Согласовать сроки.'}
        entry = json.dumps(workspace.audit.query(agent='outlook'), ensure_ascii=False)
        assert 'triage' in entry
        assert private not in entry and 'Согласовать сроки' not in entry
        revoked = client.request('DELETE', '/api/access-tokens/' + issued.json()['id'], json={})
        assert revoked.is_success
        assert client.post(analyze, json=draft, headers=headers).status_code == 401
