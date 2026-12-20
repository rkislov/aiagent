import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from threading import Barrier, Event

import httpx
import pytest
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.core.budgets import BudgetExceeded, estimate_tokens, snapshot
from superagent.core.contract_team import ContractTeam, ContractTeamSelection
from superagent.core.operations import run_history
from superagent.core.providers.factory import make_provider
from superagent.integrations.office_files import OfficeFiles
from superagent.web.app import create_app
from test_auth import login
from test_providers import responses_sse, sse, transport

MODEL = 'openai:gpt-4o-mini'
TASK = [{'role': 'user', 'content': 'Сверь суммы'}]


def answer(text='Ответ', total=140):
    usage = {'total_tokens': total} if total is not None else None
    return httpx.Response(200, text=responses_sse(text, usage))


def chat_answer(text='Ответ', total=140):
    """OpenAI-compatible endpoints retain the Chat Completions wire format."""
    items = [{'choices': [{'delta': {'content': text}}]}]
    if total is not None:
        items.append({'choices': [], 'usage': {'total_tokens': total}})
    return httpx.Response(200, text=sse(items))


def test_admin_ceiling_and_personal_limits_do_not_leak_or_override(platform, monkeypatch):
    auth = Auth(platform.root)
    for name in ('admin', 'alice'):
        auth.create(name, name + '-long-password', bootstrap=name == 'admin')
    with auth.connect() as db:
        uid = db.execute("SELECT id FROM users WHERE username='alice'").fetchone()[0]
    auth.service({'id':uid}).operations.record_usage(MODEL, (60, 40, 100))
    path = f'/api/users/{uid}/budget'
    app = create_app(platform)
    with ExitStack() as stack:
        admin, user = [stack.enter_context(TestClient(app, base_url='http://localhost')) for _ in range(2)]
        assert user.get('/api/budgets').status_code == 401
        login(admin, 'admin', 'admin-long-password')
        login(user, 'alice', 'alice-long-password')
        assert user.get(path).status_code == user.put(path, json={'ceiling': 0}).status_code == 403
        assert admin.put(path, json={'ceiling': 100}).json() == {'ceiling': 100, 'used': 100}
        assert admin.get('/api/budgets').json()['user']['used'] == 0
        assert admin.get('/api/users/'+'e'*32+'/budget').status_code == 404
        for invalid in ({'ceiling': 0}, {'run': True}, {'user': -1}, {'user': 1_000_000_001}):
            assert user.put('/api/budgets', json=invalid).status_code == 422
        assert user.put('/api/budgets', json={'project': 5000}).status_code == 400
        project = admin.post('/api/projects', json={'title': 'A'}).json()['id']
        assert user.put('/api/budgets', json={'project_id': project,'project': 1}).status_code == 404
        status = user.put('/api/budgets', json={'user': 50000, 'run': 1000}).json()
        assert status['ceiling'] == 100 and status['user']['remaining'] == 0
        transport(monkeypatch, lambda req: pytest.fail('A blocked request reached the provider'))
        result = user.post('/api/temporary-chat', json={'model': MODEL, 'messages': ['Новый вопрос']})
        assert result.status_code == 409 and 'бюджете' in result.json()['detail']
        assert admin.put(path, json={'ceiling': 0}).is_success
        assert user.get('/api/budgets').json()['user']['remaining'] == 49900


def test_project_budget_is_server_enforced_across_chats_and_utc_reset(platform, monkeypatch):
    calls = []

    def handle(request):
        calls.append(json.loads(request.content))
        return answer(total=10000)

    transport(monkeypatch, handle)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        project = client.post('/api/projects', json={'title': 'Квартал'}).json()
        limits = {'project_id': project['id'], 'project': 10000}
        assert client.put('/api/budgets', json=limits).json()['project']['remaining'] == 10000
        assert client.put('/api/budgets', json={'user': 100000}).is_success
        request = dict(conversation=True, message='Проверить', model=MODEL)
        scope = dict(project_id=project['id'], project_revision=project['revision'])
        for _ in range(2):
            assert client.post('/api/chat', json={**request, **scope}).is_success
        assert len(calls) == 1
        data = client.get('/api/budgets?project_id=' + project['id']).json()
        assert data['project']['remaining'] == data['project']['reserved'] == 0
        assert data['project']['used'] == data['user']['used'] == 10000
        assert client.post('/api/chat', json=request).is_success
        assert len(calls) == 2
        assert client.get('/api/budgets').json()['user']['used'] == 20000
        monkeypatch.setattr('superagent.core.operations.now', lambda: datetime(2099, 1, 1, tzinfo=timezone.utc))
        fresh = client.get('/api/budgets?project_id=' + project['id']).json()
        assert fresh['project']['remaining'] == 10000 and fresh['user']['used'] == 0


def test_reservations_atomic_across_parallel_requests_and_cancel(platform, monkeypatch):
    ops = platform.operations
    snapshot(ops, changes={'user': 2000})
    started, release = Event(), Event()

    def handle(request):
        body = json.loads(request.content)
        assert list(v for k,v in body.items() if k in ('max_tokens','max_completion_tokens','max_output_tokens')) == [
            2000 - estimate_tokens((TASK, []))]
        started.set()
        assert release.wait(5)
        return answer()

    transport(monkeypatch, handle)
    client = make_provider(MODEL, platform.config)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(client.chat, TASK, [])
        try:
            assert started.wait(3)
            assert snapshot(ops)['user']['reserved'] == 2000
            with pytest.raises(BudgetExceeded):
                client.chat(TASK, [])
        finally:
            release.set()
        assert future.result()['content'] == 'Ответ'
    assert snapshot(ops)['user']['remaining'] == 1860
    monkeypatch.undo()
    transport(monkeypatch, lambda request: answer(total=None))
    with closing(client.stream(TASK, [])) as stream:
        assert next(stream)['type'] == 'delta'
    state = snapshot(ops)['user']
    assert state['reserved'] == 0 < state['estimated'] == state['used'] - 140
    assert client.chat(TASK, [])['content'] == 'Ответ'
    assert snapshot(ops)['user']['estimated'] > state['estimated']
    with closing(ops.connect()) as db:
        assert db.execute('SELECT SUM(total_tokens), SUM(unreported) FROM token_usage').fetchone() == (140, 2)


def test_contract_team_shares_run_and_preserves_reports_on_exhaustion(platform, monkeypatch):
    store = OfficeFiles(platform.root)
    files = [store.save(name + '.txt', b'Example') for name in ('A','B')]
    team = ContractTeam(ContractTeamSelection(contract_file_id=files[0]['id']), files, platform.registry,
                        platform.audit, 'plain_chat', MODEL, MODEL)
    snapshot(platform.operations, changes={'run': 20000})
    barrier = Barrier(2, timeout=4)
    calls = []

    def handle(request):
        messages = json.loads(request.content)['input']
        calls.append(messages)
        assert len(calls) <= 2
        barrier.wait()
        return answer('Проверено ' + ('приложение' if 'Сверь упоминания' in messages[0]['content'] else 'условие'),
                      total=10000)

    transport(monkeypatch, handle)
    events = list(platform.runner.run_conversation('Проверка', MODEL, contract_team=team,
                                                   confirm=lambda _: True, session_id='review'))
    done = events[-1]
    assert len(calls) == 2 and done['type'] == 'done'
    assert 'бюджете команды' in done['partial_detail']
    assert 'Проверено условие' in done['content'] and 'Проверено приложение' in done['content']
    assert platform.runner.conversation_memory().load('review')[-1]['content'] == done['content']
    row, = run_history([('owner','owner',platform.operations.path,True)])['runs']
    assert row['status'] == 'partial' and row['calls'] == 2 and row['total_tokens'] == 20000
    assert row['team'][-1]['stage'] == 'partial'
    monkeypatch.undo()
    transport(monkeypatch, lambda request: answer())
    assert list(platform.runner.run_conversation('Снова', MODEL))[-1]['content'] == 'Ответ'


def test_http_rejection_does_not_spend_and_truncated_reply_is_kept(platform, monkeypatch):
    from superagent.core.providers.base import ProviderError
    snapshot(platform.operations, changes={'user': 30000})
    replies = iter([httpx.Response(401), httpx.Response(200, text=responses_sse(
        'Сохрани этот вывод', {'total_tokens': 2300}, status='incomplete'))])
    transport(monkeypatch, lambda req: next(replies))
    with pytest.raises(ProviderError, match='401'):
        make_provider(MODEL, platform.config).chat(TASK, [])
    assert snapshot(platform.operations)['user']['remaining'] == 30000
    events = list(platform.runner.run_conversation('Подготовь документ', MODEL, session_id='cut'))
    assert events[-1]['type'] == 'done' and 'лимита длины' in events[-1]['partial_detail']
    assert 'Сохрани этот вывод' in platform.runner.conversation_memory().load('cut')[-1]['content']
    assert snapshot(platform.operations)['user']['remaining'] == 27700


def test_exhausted_run_never_executes_pending_actions(platform, monkeypatch):
    snapshot(platform.operations, changes={'run': 30000})
    tool = dict(type='function_call', id='fc_0', call_id='action', name='schedule_list', arguments='{}')
    transport(monkeypatch, lambda req: httpx.Response(200, text=responses_sse(
        usage={'total_tokens': 30000}, calls=[tool])))
    monkeypatch.setattr(platform.runner.builtins, 'run', lambda *args: pytest.fail('must not dispatch'))
    events = list(platform.runner.run_conversation('Покажи расписание', MODEL))
    assert next(event['status'] for event in events if event['type']=='skill_result') == 'cancelled'
    assert events[-1]['type'] == 'done' and 'бюджете команды' in events[-1]['partial_detail']


def test_media_and_guest_use_the_owners_ceiling(platform, monkeypatch, tmp_path):
    from pydantic import SecretStr
    from superagent.integrations.model_media import model_post
    from superagent.service import Platform
    snapshot(platform.operations, changes={'ceiling': 2000})
    guest = Platform(tmp_path / 'guest')
    guest.operations.budget_owner = platform.operations
    transport(monkeypatch, lambda req: answer(total=2000))
    assert make_provider(MODEL, guest.config).chat(TASK, [])['content'] == 'Ответ'
    assert snapshot(platform.operations)['user']['remaining'] == 0
    assert snapshot(guest.operations)['user']['used'] == 2000
    platform.config.providers['openai'].api_key = SecretStr('test-api-key')
    with pytest.raises(BudgetExceeded):
        model_post(platform.config, 'openai', '/embeddings', {'model': 'embedding', 'input': ['текст']})
    with pytest.raises(BudgetExceeded):
        make_provider(MODEL, guest.config).chat(TASK, [])
    guest.close()


def priced_answer(incoming=100, outgoing=50):
    return httpx.Response(200, text=responses_sse('Ответ', dict(input_tokens=incoming, output_tokens=outgoing)))


def test_usd_limits_partial_updates_and_authority(platform, monkeypatch):
    auth = Auth(platform.root)
    for name in ('admin', 'alice'):
        auth.create(name, name + '-long-password', bootstrap=name == 'admin')
    with auth.connect() as db:
        uid = db.execute("SELECT id FROM users WHERE username='alice'").fetchone()[0]
    path = f'/api/users/{uid}/budget'
    with TestClient(create_app(platform), base_url='http://localhost') as client:
        login(client, 'admin', 'admin-long-password')
        assert client.put(path, json={'ceiling': 100000}).is_success
        assert client.put(path, json={'ceiling_usd': .1}).json()['ceiling'] == 100000
        assert client.put(path, json={'ceiling': 200000}).json()['ceiling_usd'] == .1
        assert client.get('/api/budgets').json()['usd']['remaining'] is None
        admin = client.cookies.get('session')
        client.cookies.clear()
        login(client, 'alice', 'alice-long-password')
        alice = client.cookies.get('session')
        assert client.put(path, json={'ceiling_usd': 0}).status_code == 403
        for invalid in (True, '10', None, -1, .0000001, 1000001):
            assert client.put('/api/budgets', json={'usd': invalid}).status_code == 422
        assert client.put('/api/budgets', json={'ceiling_usd': 0}).status_code == 422
        assert client.put('/api/budgets', json={'usd': 5}).json()['usd']['remaining'] == .1
        assert client.put('/api/budgets', json={'user': 90000}).json()['usd']['limit'] == 5
        assert client.put('/api/budgets', json={'usd': .01}).json()['usd']['remaining'] == .01
        transport(monkeypatch, lambda request: priced_answer())
        payload = {'model': MODEL, 'messages': ['Вопрос']}
        assert client.post('/api/temporary-chat', json=payload).is_success
        # 100 * 0.15 + 50 * 0.60 microdollars.
        status = client.put('/api/budgets', json={'usd': 0}).json()
        assert status['usd']['used'] == .000045 and status['usd']['remaining'] == .099955
        assert status['user']['used'] == 150
        client.cookies.clear()
        client.cookies.set('session', admin)
        assert client.get(path).json()['used_usd'] == .000045
        assert client.put(path, json={'ceiling_usd': .000045}).is_success
        client.cookies.set('session', alice)
        assert client.post('/api/temporary-chat', json=payload).status_code == 409
        assert client.get('/api/budgets').json()['user']['used'] == 150


def test_usd_concurrent_calls_share_atomic_reservation_and_rates_are_frozen(platform, monkeypatch):
    from superagent.gateway.config import ModelRoutingSettings
    ops = platform.operations
    rule = ModelRoutingSettings(input_usd=1000, output_usd=2000)
    platform.config.providers['openai'].routing['gpt-4o-mini'] = rule
    incoming = estimate_tokens((TASK, []))
    limit = (incoming + 32) / 1000
    snapshot(ops, changes={'usd': limit, 'user': incoming + 100})
    started, release = Event(), Event()

    def handle(request):
        assert json.loads(request.content)['max_output_tokens'] == 16
        started.set()
        assert release.wait(5)
        return priced_answer(5, 2)

    transport(monkeypatch, handle)
    client = make_provider(MODEL, platform.config)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(client.chat, TASK, [])
        try:
            assert started.wait(3)
            state = snapshot(ops)
            assert state['usd']['remaining'] == 0 and state['usd']['reserved'] == limit
            assert state['user']['reserved'] == incoming + 16
            rule.input_usd = rule.output_usd = 1
            with pytest.raises(BudgetExceeded, match='USD'):
                make_provider(MODEL, platform.config).chat(TASK, [])
        finally:
            release.set()
        assert future.result()['content'] == 'Ответ'
    state = snapshot(ops)
    assert state['usd']['used'] == .009 and state['usd']['estimated'] == state['usd']['reserved'] == 0
    assert state['user']['used'] == 7
    monkeypatch.setattr('superagent.core.operations.now', lambda: datetime(2099, 1, 1, tzinfo=timezone.utc))
    assert snapshot(ops)['usd']['remaining'] == limit


def test_usd_unknown_tariffs_fail_closed_including_guest_media_and_explicit_zero_is_valid(platform, monkeypatch, tmp_path):
    from pydantic import SecretStr
    from superagent.gateway.config import ModelRoutingSettings
    from superagent.integrations.model_media import model_post
    from superagent.service import Platform

    calls = []

    def handle(request):
        calls.append(request)
        return priced_answer()

    transport(monkeypatch, handle)
    platform.config.providers['openai'].api_key = SecretStr('test-api-key')
    platform.config.providers['openai'].models.append('custom')
    custom = 'openai:custom'
    make_provider(custom, platform.config).chat(TASK, [])
    assert snapshot(platform.operations, changes={'ceiling_usd': 1})['usd']['unpriced'] == 1
    with pytest.raises(BudgetExceeded, match='тариф'):
        make_provider(custom, platform.config).chat(TASK, [])
    with pytest.raises(BudgetExceeded, match='тариф'):
        model_post(platform.config, 'openai', '/embeddings', {'model': 'embedding', 'input': ['текст']})
    assert len(calls) == 1
    platform.config.providers['openai'].routing['custom'] = ModelRoutingSettings(input_usd=0, output_usd=0)
    make_provider(custom, platform.config).chat(TASK, [])
    assert len(calls) == 2 and snapshot(platform.operations)['usd']['used'] == 0
    with closing(Platform(tmp_path / 'guest')) as guest:
        guest.operations.budget_owner = platform.operations
        with pytest.raises(BudgetExceeded, match='тариф'):
            make_provider(custom, guest.config).chat(TASK, [])
        make_provider(MODEL, guest.config).chat(TASK, [])
        assert snapshot(guest.operations)['usd']['used'] == 0
        assert snapshot(platform.operations)['usd']['used'] == .000045


def test_usd_estimates_unreported_usage_and_releases_rejected_requests(platform, monkeypatch):
    from superagent.core.providers.base import ProviderError
    replies = iter([httpx.Response(401), answer(total=100), answer(total=None)])
    transport(monkeypatch, lambda request: next(replies))
    provider = make_provider(MODEL, platform.config)
    snapshot(platform.operations, changes={'usd': .001})
    with pytest.raises(ProviderError, match='401'):
        provider.chat(TASK, [])
    assert snapshot(platform.operations)['usd']['remaining'] == .001
    provider.chat(TASK, [])
    state = snapshot(platform.operations)['usd']
    assert state['estimated'] == state['used'] == .000060
    with closing(provider.stream(TASK, [])) as stream:
        assert next(stream)['type'] == 'delta'
        amount = snapshot(platform.operations)['usd']['reserved']
    state = snapshot(platform.operations)['usd']
    assert state['estimated'] == state['used'] == pytest.approx(.000060 + amount)
    assert state['reserved'] == 0
    with pytest.raises(BudgetExceeded, match='USD'):
        provider.chat(TASK, [])


@pytest.mark.parametrize('rate,allowed', [(2, True), (100000, False)])
def test_usd_failover_checks_the_new_model_tariff_before_its_first_request(platform, monkeypatch, rate, allowed):
    from superagent.gateway.config import ProviderConfig
    platform.config.providers = {'proxy': ProviderConfig(
        base_url='https://proxy.invalid/v1', api_key_env=None, models=['first', 'second'],
        routing={'first': dict(input_usd=1, output_usd=1), 'second': dict(input_usd=rate, output_usd=rate)})}
    seen = []

    def handle(request):
        seen.append(json.loads(request.content)['model'])
        return httpx.Response(503) if len(seen) == 1 else httpx.Response(200, text=sse([
            {'choices': [{'delta': {'content': 'Ответ'}}]},
            {'choices': [], 'usage': {'prompt_tokens': 100, 'completion_tokens': 50}},
        ]))

    transport(monkeypatch, handle)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        assert client.put('/api/budgets', json={'usd': .01}).is_success
        response = client.post('/api/temporary-chat', json={
            'model': 'proxy:first', 'messages': ['Вопрос'], 'routing': {'priority': 'cost'}})
        assert response.status_code == (200 if allowed else 409)
        assert seen == (['first', 'second'] if allowed else ['first'])
        state = client.get('/api/budgets').json()['usd']
        assert state['reserved'] == 0 and state['used'] == (.0003 if allowed else 0)


def test_usd_migration_preserves_existing_token_reservations_and_settles_expired_spend(tmp_path, monkeypatch):
    import sqlite3
    import time
    from superagent.core.budgets import model_call
    from superagent.core.operations import Operations

    (tmp_path / 'data').mkdir()
    with closing(sqlite3.connect(tmp_path / 'data/operations.db')) as db, db:
        db.execute("""CREATE TABLE budget_reservations (
            id TEXT PRIMARY KEY, run_id TEXT NOT NULL, project TEXT NOT NULL,
            amount INTEGER NOT NULL, expires REAL NOT NULL)""")
        db.execute("INSERT INTO budget_reservations VALUES('old','','',412,?)", (time.time() + 300,))
    ops = Operations(tmp_path)
    state = snapshot(ops, changes={'usd': .01})
    assert state['user']['reserved'] == 412 and state['usd']['reserved'] == 0
    # A worker disappeared after dispatch. Its estimate stays in the initial month.
    past = datetime(datetime.now(timezone.utc).year - 1, 1, 10, tzinfo=timezone.utc)
    with closing(ops.connect()) as db, db:
        db.execute("INSERT INTO budget_reservations VALUES('lost','','',120,?,45000)", (past.timestamp(),))
    before = snapshot(ops)['usd']
    assert before['reserved'] == before['used'] == 0
    with model_call(ops, TASK, rates=(0, 0)) as ticket:
        ticket.rejected = True
    assert snapshot(ops)['usd'] == before
    monkeypatch.setattr('superagent.core.operations.now', lambda: past)
    previous = snapshot(ops)['usd']
    assert previous['used'] == previous['estimated'] == .000045
