import json
import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.client_tokens import issue_token
from superagent.gateway.agent_templates import software_developer
from superagent.gateway.models import Agent
from superagent.web.app import create_app
from superagent.web.chat_drafts import DraftStore
from test_conversations_poll import Recorder
from test_passkeys_api import ORIGIN
from test_user_admin_sharing import enroll


CLAIM = '/api/chat/drafts/claim'
MAIL = {
    'agent': 'reviewer', 'message': 'Уточни срок ответа.',
    'mail': {
        'subject': 'Договор № 351', 'sender': 'sender@example.org', 'body': 'Нужен ответ до среды.',
        'attachments': [{'name': 'Поставка.docx', 'size': 3456}], 'truncated': True,
    },
}


def bearer(token):
    return {'Authorization': 'Bearer ' + token}


@pytest.fixture
def drafts(platform, monkeypatch):
    auth = Auth(platform.root)
    owner, session, _ = enroll(auth, 'owner')
    root = auth.service(owner).root
    (root / 'config.yaml').write_text('providers:\n  local:\n    type: ollama\n    models: [review]\n')
    auth.service(owner).registry.save_agent(Agent(name='reviewer', model='local:review', instructions='Review the input.'))
    with auth.connect() as db:
        tokens = {source: issue_token(auth, db, owner['id'], source, False, 1, **{source: True})
                  for source in ('word', 'outlook', 'vscode')}
        tokens['api'] = issue_token(auth, db, owner['id'], 'API', True, 1)

    provider = Mock(side_effect=AssertionError('A draft must not call a model'))
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', provider)
    monkeypatch.setattr('superagent.web.outlook_addin.make_provider', provider)
    with TestClient(create_app(platform), base_url=ORIGIN, follow_redirects=False) as client:
        client.cookies.set('session', session, domain='localhost.local')
        yield client, tokens, root
        provider.assert_not_called()


def create_draft(client, source, headers, payload):
    response = client.post(f'/api/v1/{source}/drafts', headers=headers, json=payload)
    assert response.status_code == 201, response.text
    assert 'no-store' in response.headers['cache-control']
    assert 'location' not in response.headers
    draft_id = response.json()['draft_id']
    assert re.fullmatch('[a-f0-9]{32}', draft_id)
    assert response.json() == {'draft_id': draft_id, 'expires_in': 600}
    return {'draft_id': draft_id}


def claim(client, ticket):
    response = client.post(CLAIM, json=ticket)
    assert response.status_code == 200, response.text
    assert 'no-store' in response.headers['cache-control']
    assert 'location' not in response.headers
    assert client.post(CLAIM, json=ticket).status_code == 404
    assert client.get('/api/conversations').json() == []
    assert client.get('/api/chat/continuations').json() == []
    return response.json()


def test_word_draft_reuses_the_selection_and_rechecks_file_access(drafts):
    client, tokens, _ = drafts
    pair = client.post('/api/v1/word/pair', headers=bearer(tokens['word']['word_connection']), json={})
    headers = bearer(pair.json()['session'])
    selection = client.post('/api/v1/word/files/selection', headers=headers, json={'text': 'Условия договора.'})
    file = selection.json()
    payload = {'agent': 'reviewer', 'message': 'Проверь договор.', 'file_id': file['id']}
    ticket = create_draft(client, 'word', headers, payload)
    assert claim(client, ticket) == {
        'source': 'word', 'agent': 'reviewer', 'model': 'local:review', 'message': payload['message'],
        'files': [{key: file[key] for key in ('id', 'name', 'url', 'size', 'extension')}],
        'context': '', 'developer_template': False,
    }

    disconnected = create_draft(client, 'word', headers, payload)
    assert client.post('/api/v1/word/disconnect', headers=headers, json={}).is_success
    assert client.post(CLAIM, json=disconnected).status_code == 404
    headers = bearer(tokens['word']['token'])
    ticket = create_draft(client, 'word', headers, payload)
    assert client.put('/api/file-library/' + file['id'], json={'trashed': True}).status_code == 204
    assert client.post(CLAIM, json=ticket).status_code in (404, 409)


def test_outlook_draft_keeps_mail_separate_and_rechecks_agent_access(drafts):
    client, tokens, root = drafts
    headers = bearer(tokens['outlook']['token'])
    catalog = '/api/v1/outlook/agents'
    assert client.get(catalog, headers=bearer(tokens['api']['token'])).status_code == 403
    agents = client.get(catalog, headers=headers).json()['agents']
    assert {'id': 'reviewer', 'name': 'reviewer', 'model': 'local:review'} in agents
    ticket = create_draft(client, 'outlook', headers, MAIL)
    draft = claim(client, ticket)
    context = draft.pop('context')
    assert draft == {'source': 'outlook', 'agent': 'reviewer', 'model': 'local:review',
                     'message': MAIL['message'], 'files': [], 'developer_template': False}
    mail = MAIL['mail']
    for text in (mail['subject'], mail['sender'], mail['body'], mail['attachments'][0]['name'], '3456'):
        assert text in context

    ticket = create_draft(client, 'outlook', headers, MAIL)
    (root / 'agents/reviewer.yaml').unlink()
    assert client.post(CLAIM, json=ticket).status_code in (404, 409)


def test_vscode_draft_preserves_the_selection_and_line_number(drafts):
    client, tokens, _ = drafts
    headers = bearer(tokens['vscode']['token'])
    selection = {'agent': 'reviewer', 'mode': 'review', 'instruction': 'Check addition', 'filename': 'calc.py',
                 'language': 'python', 'code': 'x = a - b', 'start_line': 37}
    draft = claim(client, create_draft(client, 'vscode', headers, selection))
    context = draft.pop('context')
    assert draft == {'source': 'vscode', 'agent': 'reviewer', 'model': 'local:review',
                     'message': selection['instruction'], 'files': [], 'developer_template': False}
    assert selection['filename'] in context and selection['code'] in context and '37' in context


def test_vscode_project_uses_the_builtin_developer_only_after_explicit_send(drafts, monkeypatch):
    client, tokens, _ = drafts
    headers = bearer(tokens['vscode']['token'])
    files = [
        {'id': 'f1', 'path': 'src/calc.py', 'language': 'python', 'code': 'def calc(x): return x'},
        {'id': 'f2', 'path': 'tests/test_calc.py', 'language': 'python', 'code': 'assert calc(x=2) == 2'},
    ]
    project = {'agent': 'software_developer', 'mode': 'project_edit', 'instruction': 'Rename argument', 'files': files}
    draft = claim(client, create_draft(client, 'vscode', headers, project))
    assert draft['agent'] == 'software_developer' and draft['developer_template'] is True
    assert draft['message'] == project['instruction'] and draft['model'] == 'local:review'
    for file in files:
        assert file['path'] in draft['context'] and file['code'] in draft['context']

    recorder = Recorder()
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: recorder)
    message = 'Explain before renaming.\n\n' + draft['context']
    response = client.post('/api/chat', json={
        'conversation': True, 'agent': draft['agent'], 'developer_template': draft['developer_template'],
        'model': draft['model'], 'message': message,
    })
    assert response.status_code == 200, response.text
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
    assert events[-1]['type'] == 'done' and events[-1]['content'] == 'ready', events
    (messages, _), = recorder.calls
    assert software_developer().instructions in messages[0]['content']
    assert messages[-1]['content'] == message


def test_draft_creation_requires_the_matching_integration_scope(drafts):
    client, tokens, _ = drafts
    for source, payload in (
        ('word', {'agent': 'reviewer', 'file_id': 'a' * 32, 'message': 'Review'}),
        ('outlook', MAIL),
        ('vscode', {'agent': 'reviewer', 'mode': 'edit', 'instruction': 'Edit', 'filename': 'x.py',
                    'language': 'python', 'code': 'x = 1', 'start_line': 1}),
    ):
        path = f'/api/v1/{source}/drafts'
        assert client.post(path, json=payload).status_code == 401
        assert client.post(path, headers=bearer(tokens['api']['token']), json=payload).status_code == 403


def test_only_owner_session_can_claim_and_revoking_the_source_invalidates_pending_drafts(drafts, platform):
    client, tokens, _ = drafts
    credential = tokens['outlook']
    headers = bearer(credential['token'])
    ticket = create_draft(client, 'outlook', headers, MAIL)
    owner_session = client.cookies.get('session')
    client.cookies.clear()
    assert client.post(CLAIM, headers=headers, json=ticket).status_code == 401
    _, outsider_session, _ = enroll(Auth(platform.root), 'outsider')
    client.cookies.set('session', outsider_session, domain='localhost.local')
    foreign = client.post(CLAIM, json=ticket)
    missing = client.post(CLAIM, json={'draft_id': '0' * 32})
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()
    client.cookies.set('session', owner_session, domain='localhost.local')
    assert claim(client, ticket)['message'] == MAIL['message']

    ticket = create_draft(client, 'outlook', headers, MAIL)
    assert client.request('DELETE', '/api/access-tokens/' + credential['id'], json={}).is_success
    assert client.post(CLAIM, json=ticket).status_code == 404


def store_draft(store):
    response = store.put({'id': 'owner', 'token_id': 'token'}, 'outlook', 'reviewer', 'Review')
    return json.loads(response.body)['draft_id']


def test_draft_store_expires_after_ten_minutes(monkeypatch):
    clock = Mock()
    monkeypatch.setattr('superagent.web.chat_drafts.time', clock)
    store = DraftStore()
    clock.monotonic.return_value = 100
    first, second = store_draft(store), store_draft(store)
    clock.monotonic.return_value = 699
    assert store.take(first, 'owner').message == 'Review'
    clock.monotonic.return_value = 700
    with pytest.raises(HTTPException) as error:
        store.take(second, 'owner')
    assert error.value.status_code == 404


def test_only_one_concurrent_claim_succeeds():
    store = DraftStore()
    draft_id = store_draft(store)
    ready = Barrier(2)

    def take():
        ready.wait(timeout=5)
        try:
            return store.take(draft_id, 'owner').message
        except HTTPException as error:
            return error.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(take) for _ in range(2)]
        assert {result.result() for result in results} == {'Review', 404}


def test_vscode_never_substitutes_a_different_developer_on_claim(drafts):
    client, tokens, root = drafts
    headers = bearer(tokens['vscode']['token'])
    selection = {'agent': 'software_developer', 'mode': 'review', 'instruction': 'Review code',
                 'filename': 'calc.py', 'language': 'python', 'code': 'x = a - b', 'start_line': 1}
    ticket = create_draft(client, 'vscode', headers, selection)
    personal = root / 'agents/software_developer.yaml'
    personal.write_text('name: software_developer\nmodel: demo:office\ninstructions: Personal instructions\n')
    assert client.post(CLAIM, json=ticket).status_code in (404, 409)
    catalog = client.get('/api/v1/vscode/agents', headers=headers).json()['agents']
    assert all(agent['id'] != 'software_developer' for agent in catalog)
    assert client.post('/api/v1/vscode/drafts', headers=headers, json=selection).status_code == 404


def test_word_draft_rechecks_physical_file(drafts):
    from superagent.integrations.office_files import OfficeFiles
    client, tokens, root = drafts
    headers = bearer(tokens['word']['token'])
    selection = client.post('/api/v1/word/files/selection', headers=headers, json={'text': 'Условия договора.'})
    file_id = selection.json()['id']
    payload = {'agent': 'reviewer', 'message': 'Проверь договор.', 'file_id': file_id}
    ticket = create_draft(client, 'word', headers, payload)
    OfficeFiles(root).path(file_id).unlink()
    assert client.post(CLAIM, json=ticket).status_code == 404
