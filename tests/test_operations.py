import json
from contextlib import ExitStack, closing
from datetime import datetime, timedelta, timezone

import httpx
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.core.operations import run_history, token_usage, usage_summary
from superagent.core.providers.anthropic import AnthropicProvider
from superagent.core.providers.ollama import OllamaProvider
from superagent.core.providers.openai import OpenAIProvider
from superagent.web.app import create_app
from test_auth import login
from test_providers import sse, transport


def test_token_usage_is_saved_for_every_model_turn(platform, monkeypatch):
    platform.config.providers['openai'].base_url = 'https://model.example'
    replies = iter([
        [{'choices': [{'delta': {'content': 'Первый ответ'}}]},
         {'choices': [], 'usage': {'prompt_tokens': 90, 'completion_tokens': 10, 'total_tokens': 100}}],
        [{'choices': [{'delta': {'content': 'Второй ответ'}}]}],
    ])

    def handle(request):
        assert json.loads(request.content)['stream_options'] == {'include_usage': True}
        return httpx.Response(200, text=sse(next(replies)))

    transport(monkeypatch, handle)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        for i in range(2):
            assert client.post('/api/chat', json={'conversation': True, 'model': 'openai:gpt-4o-mini',
                                                 'message': f'Вопрос {i}'}).status_code == 200
        summary = client.get('/api/operations/tokens').json()
        assert summary['totals'] == {'input_tokens': 90, 'output_tokens': 10, 'total_tokens': 100,
                                     'calls': 2, 'unreported': 1}
        assert summary['models'] == [{'name': 'openai:gpt-4o-mini', **summary['totals']}]
        assert len(summary['series']) == 30
        assert summary['series'][-1]['total_tokens'] == 100
        assert client.get('/api/operations/tokens?model=ollama:other').json()['totals']['total_tokens'] == 0
        data = client.get('/api/operations/runs').json()
        assert [(row['status'], row['total_tokens'], row['unreported']) for row in data['runs']] == [
            ('done', 0, 1), ('done', 100, 0)
        ]
        assert [row['title'] for row in data['runs']] == ['Вопрос 1', 'Вопрос 0']


def test_openai_compatible_fallback_and_provider_counts(monkeypatch):
    captured = []
    sink = lambda model, counts: captured.append((model, counts))
    bodies = []

    def respond(request):
        body = json.loads(request.content)
        bodies.append(body)
        if 'stream_options' in body:
            return httpx.Response(400)
        return httpx.Response(200, text=sse([{'choices': [{'delta': {'content': 'ok'}}]}]))

    with monkeypatch.context() as patch:
        transport(patch, respond)
        assert OpenAIProvider('proxy', 'https://model.example', usage_sink=sink).chat([], [])['content'] == 'ok'
    assert len(bodies) == 2 and 'stream_options' not in bodies[-1]
    assert captured == [('proxy', None)]

    replies = iter([
        httpx.Response(200, text=sse([
            {'type': 'message_start', 'message': {'usage': {'input_tokens': 80, 'cache_read_input_tokens': 20, 'output_tokens': 2}}},
            {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': 'ok'}},
            {'type': 'message_delta', 'usage': {'output_tokens': 8}},
            {'type': 'message_stop'},
        ])),
        httpx.Response(200, text=json.dumps({'message': {'content': 'ok'}, 'done': True,
                                           'prompt_eval_count': 17, 'eval_count': 4}) + '\n'),
    ])
    transport(monkeypatch, lambda _: next(replies))
    for provider in [AnthropicProvider('claude', 'https://model.example', 'fake', usage_sink=sink),
                     OllamaProvider('local', 'http://localhost', usage_sink=sink)]:
        assert provider.chat([], [])['content'] == 'ok'
    assert captured[1:] == [('claude', (100, 8, 108)), ('local', (17, 4, 21))]
    assert token_usage({'prompt_tokens': 11, 'total_tokens': 11}) == (11, 0, 11)
    assert token_usage({'total_tokens': 11}) == (0, 0, 11)
    assert token_usage({'prompt_tokens': True, 'completion_tokens': -1}) is None


def test_run_view_tracks_waiting_and_keeps_outputs_private(platform):
    store = platform.operations
    path = store.path
    sources = [('alice', 'alice', path, True)]
    file_id = 'e' * 32

    def events():
        yield {'type': 'confirmation', 'id': 'unused', 'skill': 'office_redline'}
        store.record_usage('openai:m1', (75, 25, 100))
        yield {'type': 'team_progress', 'members': [{'role': 'coordinator', 'agent': 'lawyer_rf', 'stage': 'synthesizing'}]}
        yield {'type': 'skill_result', 'skill': 'office_redline', 'status': 'ok',
               'output': {'file': {'id': file_id, 'name': 'Договор.docx', 'extension': 'docx'}, 'files': 42}}
        yield {'type': 'done', 'message_id': 3, 'word_report': True}

    with closing(store.observe(events(), agent='lawyer_rf', model='openai:m1', session_id='a' * 32,
                               conversation=True, source='chat', redact=str, cancelled=None)) as run:
        assert next(run)['type'] == 'confirmation'
        assert run_history(sources)['runs'][0]['status'] == 'waiting'
        assert next(run)['type'] == 'team_progress'
        assert run_history(sources)['runs'][0]['status'] == 'running'
        list(run)

    row = run_history(sources)['runs'][0]
    assert (row['total_tokens'], row['status'], row['message_id']) == (100, 'done', 3)
    assert row['files'][0]['id'] == file_id
    aggregate, = run_history([('alice', 'alice', path, False)])['runs']
    assert aggregate['files'] == [] and aggregate['session_id'] is None and aggregate['message_id'] is None
    assert row['team'][0]['stage'] == 'synthesizing'


def test_usage_periods_and_admin_access(platform):
    auth = Auth(platform.root)
    for name in ('admin', 'alice', 'bobby'):
        auth.create(name, name + '-long-password', bootstrap=name == 'admin')
    with auth.connect() as db:
        ids = dict(db.execute('SELECT username,id FROM users'))
    alice = auth.service({'id': ids['alice']})
    alice.operations.record_usage('openai:primary', (12, 4, 16))
    auth.service({'id': ids['bobby']}).operations.record_usage('openai:primary', (8, 4, 12))
    with closing(alice.operations.connect()) as db, db:
        earlier = (datetime.now(timezone.utc).date() - timedelta(days=100)).isoformat()
        db.execute('INSERT INTO token_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                   (earlier, 'ollama:older', '', 20, 10, 30, 1, 0))
    data = [('alice', 'alice', alice.operations.path, True)]
    assert usage_summary(data, '90d')['totals']['total_tokens'] == 16
    assert usage_summary(data, 'all')['totals']['total_tokens'] == 46

    app = create_app(platform)
    with ExitStack() as stack:
        admin, personal, unauthorized = [stack.enter_context(TestClient(app, base_url='http://localhost')) for _ in range(3)]
        for client, name in ((admin, 'admin'), (personal, 'alice')):
            login(client, name, name + '-long-password')
        path = '/api/operations/tokens'
        assert unauthorized.get(path).status_code == 401
        assert personal.get(path + '?scope=all').status_code == 403
        assert personal.get('/api/operations/runs?scope=all').status_code == 403
        assert personal.get(path).json()['totals']['total_tokens'] == 16
        summary = admin.get(path + '?scope=all').json()
        assert summary['totals']['total_tokens'] == 28
        assert [(row['name'], row['total_tokens']) for row in summary['users']] == [('alice', 16), ('bobby', 12)]
        assert admin.get(path + '?scope=all&account=bobby').json()['totals']['total_tokens'] == 12
