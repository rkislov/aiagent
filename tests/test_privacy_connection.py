import json

import pytest
from fastapi.testclient import TestClient
from superagent.auth import Auth
from superagent.core.budgets import BudgetExceeded
from superagent.core.cancellation import RunCancelled
from superagent.core.providers.base import ProviderError
from superagent.gateway.config import Config, ProviderConfig
from superagent.web.app import create_app
from test_user_admin_sharing import enroll


ORG = '[[AIA-012345ABCDEF-ORG-1]]'
SITE = '[[AIA-012345ABCDEF-INTERNAL-2]]'
RESTORE = '/api/privacy/restore'


@pytest.mark.parametrize('kind,base,model', [
    ('openai', 'https://api.openai.com/v1', 'chat'),
    ('ollama', 'http://localhost.example.com', 'model'),
    ('ollama', 'http://127.0.0.1:11434/path', 'model'),
    ('ollama', 'http://127.0.0.1:11434', 'model:cloud'),
    ('ollama', 'http://localhost:11434', ''),
])
def test_rejects_unlisted_or_invalid_redactor(kind, base, model):
    with pytest.raises(ValueError):
        ProviderConfig(type=kind, base_url=base, privacy_model=model)


def test_one_privacy_connection():
    config = dict(type='ollama', base_url='http://localhost:11434', privacy_model='local:1')
    with pytest.raises(ValueError):
        Config(providers={'first': config, 'second': config})


def test_privacy_connection_shared_without_credentials(platform):
    auth = Auth(platform.root)
    _, owner, _ = enroll(auth, 'owner')
    _, member, _ = enroll(auth, 'member')
    with TestClient(create_app(platform), base_url='http://localhost') as client:
        assert client.get('/api/privacy/model').status_code == 401
        client.cookies.set('session', owner)
        assert not client.get('/api/privacy/model').json()['localModel']
        settings = client.get('/api/settings').json()
        settings['providers']['ollama'].update(privacy_model='llama3.1:8b', api_key='server-only')
        assert client.put('/api/settings', json=settings).status_code == 200
        assert client.get('/api/settings').json()['providers']['ollama']['privacy_model'] == 'llama3.1:8b'
        client.cookies.set('session', member)
        result = client.get('/api/privacy/model')
        assert result.headers['cache-control'] == 'no-store'
        assert result.json() == {'localAddress': 'http://127.0.0.1:11434', 'localModel': 'llama3.1:8b'}
        assert client.put('/api/settings', json=settings).status_code == 403
        client.cookies.set('session', owner)
        settings['providers']['ollama']['privacy_model'] = None
        assert client.put('/api/settings', json=settings).status_code == 200
        client.cookies.set('session', member)
        assert client.get('/api/privacy/model').json()['localModel'] is None


@pytest.mark.parametrize('kind,base,model', [
    ('openai', 'https://api.openai.com/v1', 'gpt-4o-mini'),
    ('openai', 'https://llm.example.com/v1?secret=hidden', 'my-model'),
    ('anthropic', 'https://api.anthropic.com', 'claude-test'),
    ('ollama', 'http://intranet:11434', 'llama3.1:8b'),
    ('ollama', 'http://localhost:11434', 'llama3.1:8b'),
])
def test_server_redaction_pinned_to_admin_connection(platform, monkeypatch, kind, base, model):
    auth = Auth(platform.root)
    _, owner, _ = enroll(auth, 'owner')
    _, member, _ = enroll(auth, 'member')
    calls = []

    def chat(self, messages, tools):
        calls.append((self.base_url, self.api_key, self.model, messages, tools))
        if messages[-1]['content'].startswith('{'):
            data = json.loads(messages[-1]['content'])
            text = data['text']
            for entry in data['entries']:
                text = text.replace(entry['token'], entry['value'])
            return {'content': json.dumps({'text': text})}
        return {'content': '```json\n{"entities":[{"kind":"ORG","value":"Восход"}]}\n```'}

    monkeypatch.setattr('superagent.core.providers.openai.OpenAIProvider.chat', chat)
    with TestClient(create_app(platform), base_url='http://localhost') as client:
        assert client.post(RESTORE, json={}).status_code == 401
        client.cookies.set('session', owner)
        cfg = dict(type=kind, base_url=base, models=[model], privacy_model=model,
                   privacy_server=True, api_key='admin-only')
        assert client.put('/api/settings', json={'providers': {'corp':cfg}}).status_code == 200
        client.cookies.set('session', member)
        override = dict(type='openai', base_url='https://other.invalid', models=[model], api_key='member-key')
        assert client.put('/api/settings', json={'providers':{'corp':override}}).status_code == 200
        result = client.get('/api/privacy/model')
        assert 'hidden' not in result.text and 'admin-only' not in result.text
        target = result.json()
        assert target['model'] == model and target['origin'] == base.split('/v1')[0]
        block = {'connection':target['connection'], 'text':'Проверить Восход'}
        assert client.post('/api/privacy/redact', json={**block, 'model':'corp:another'}).status_code == 422
        assert client.post('/api/privacy/redact', json={**block, 'connection':'a'*64}).status_code == 409
        response = client.post('/api/privacy/redact', json=block)
        assert response.status_code == 200, response.text
        assert response.headers['cache-control'] == 'no-store'
        assert response.json() == {'entities':[{'kind':'ORG','value':'Восход'}]}
        assert len(calls) == 1
        assert calls[0][:3] == (base,'admin-only',model)
        assert calls[0][3][-1] == {'role':'user','content':block['text']}
        assert calls[0][4] == []
        url = 'https://private.invalid/' + 'a' * 410
        fragment = {'text': f'**{ORG}**\n[{ORG}]({SITE})',
                    'entries': [{'token': ORG, 'value': 'Восход'}, {'token': SITE, 'value': url}]}
        restore = dict(connection=target['connection'], **fragment)
        response = client.post(RESTORE, json=restore)
        assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
        assert response.json() == {'text': f'**Восход**\n[Восход]({url})'}
        assert len(calls) == 2 and calls[1][:3] == calls[0][:3]
        assert calls[1][4] == [] and json.loads(calls[1][3][-1]['content']) == fragment
        assert client.get('/api/conversations').json() == []
        assert 'Восход' not in client.get('/api/audit').text
        client.cookies.set('session', owner)
        cfg['base_url'] = 'https://changed.example.com'
        assert client.put('/api/settings', json={'providers': {'corp':cfg}}).status_code == 200
        client.cookies.set('session', member)
        assert client.post('/api/privacy/redact', json=block).status_code == 409
        assert client.post(RESTORE, json=restore).status_code == 409
        assert len(calls) == 2


def test_bad_privacy_reply_is_not_returned_to_chat(platform, monkeypatch):
    platform.config = Config(providers={'test':{'models':['any'], 'privacy_model':'any'}})
    monkeypatch.setattr('superagent.core.providers.openai.OpenAIProvider.chat',
                        lambda *_: {'content':'invalid SECRET'})
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        identifier = client.get('/api/privacy/model').json()['connection']
        response = client.post('/api/privacy/redact', json={'connection':identifier, 'text':'test'})
        assert response.status_code == 502 and 'SECRET' not in response.text


def test_invalid_private_requests_never_echo_data_or_reach_provider(platform, monkeypatch):
    platform.config = Config(providers={'test':{'models':['any'], 'privacy_model':'any'}})
    monkeypatch.setattr('superagent.core.providers.openai.OpenAIProvider.chat',
                        lambda *_: pytest.fail('A rejected request reached the model'))
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        connection = client.get('/api/privacy/model').json()['connection']
        entry = dict(token=ORG, value='SECRET')
        stale = SITE.replace('012345ABCDEF', '111111111111')
        block = dict(text=ORG, entries=[entry], connection=connection)
        for invalid in (
            dict(entries=[]), dict(entries=[entry, entry]),
            dict(entries=[entry, dict(token=SITE, value='unused')]),
            dict(text=ORG + SITE), dict(text=ORG + ' [[AIA-damaged]]'),
            dict(text=ORG + stale, entries=[entry, dict(token=stale, value='wrong-session')]),
            dict(entries=[dict(token=ORG, value=SITE)]),
            dict(text=ORG * 2, entries=[dict(token=ORG, value='SECRET' * 700)]),
            dict(text='SECRET' * 1000), dict(entries=[entry] * 65),
            dict(model='other:override'), dict(project_id='SECRET'),
        ):
            response = client.post(RESTORE, json={**block, **invalid})
            assert response.status_code == 422 and response.headers['cache-control'] == 'no-store'
            assert 'SECRET' not in response.text and ORG not in response.text
        response = client.post('/api/privacy/redact', json={'text':'SECRET'})
        assert response.status_code == 422 and 'SECRET' not in response.text


def test_restore_rejects_changes_and_never_relays_private_errors(platform, monkeypatch):
    platform.config = Config(providers={'test':{'models':['any'], 'privacy_model':'any'}})
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        block = dict(connection=client.get('/api/privacy/model').json()['connection'],
                     text=ORG + '!', entries=[dict(token=ORG, value='SECRET')])
        for result, status in (
            ({'content': 'invalid SECRET'}, 502),
            ({'content': '{"text":"SECRET?"}'}, 502),
            ({'content': '{"text":"other","text":"SECRET!"}'}, 502),
            ({'content': '{"text":"SECRET!","extra":"SECRET"}'}, 502),
            ({'content': '{"text":"SECRET!"}', 'tool_calls': [{'name': 'tool'}]}, 502),
            (ProviderError('SECRET', status=503), 502), (BudgetExceeded('SECRET'), 409),
            (RunCancelled(), 409),
        ):
            def chat(*_):
                if isinstance(result, Exception):
                    raise result
                return result
            monkeypatch.setattr('superagent.core.providers.openai.OpenAIProvider.chat', chat)
            response = client.post(RESTORE, json=block)
            assert response.status_code == status and response.headers['cache-control'] == 'no-store'
            assert 'SECRET' not in response.text and ORG not in response.text
