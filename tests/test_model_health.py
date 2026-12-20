"""The health database holds provider facts only, never prompts or API secrets."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from superagent.core import model_health as health
from superagent.core.budgets import BudgetExceeded
from superagent.core.cancellation import RunCancelled
from superagent.core.providers.base import ProviderError, failover_attempt
from superagent.core.providers.factory import make_provider
from superagent.gateway.config import Config, ProviderConfig
from test_providers import responses_sse, sse, transport

REF = 'test:private-model'


@pytest.fixture
def config(tmp_path):
    cfg = Config()
    cfg._health_root = tmp_path
    cfg.providers['test'] = ProviderConfig(models=['private-model'], base_url='https://private-host.invalid/v1',
                                            api_key_env=None, api_key='private-key',
                                            routing={'private-model': {'input_usd': 2, 'output_usd': 6}})
    return cfg


def summary(config):
    return health.snapshot(config, {REF: config.providers['test']})[REF]


@pytest.mark.parametrize('kind', ('openai', 'anthropic', 'ollama'))
def test_real_adapters_capture_each_attempt_once_without_its_contents(config, monkeypatch, kind):
    endpoint = config.providers['test']
    endpoint.type = kind
    usage = dict(input_tokens=42, output_tokens=7)
    bodies = {
        'openai': sse([{'choices': [{'delta': {'content': 'private-result'}}]}, {'usage': usage}]),
        'ollama': json.dumps(dict(message=dict(content='private-result'), done=True,
                                  prompt_eval_count=42, eval_count=7)),
        'anthropic': sse([dict(type='content_block_delta', delta=dict(type='text_delta', text='private-result')),
                          dict(type='message_delta', usage=usage), dict(type='message_stop')]),
    }
    responses = iter([httpx.Response(503, headers={'request-id': 'private-request'}, text='private-error'),
                      httpx.Response(200, text=bodies[kind])])
    transport(monkeypatch, lambda _: next(responses))
    client = make_provider(REF, config)
    messages = [dict(role='user', content='private-prompt')]
    with failover_attempt(), pytest.raises(ProviderError):
        client.chat(messages, [])
    assert client.chat(messages, [])['content'] == 'private-result'
    row = summary(config)
    assert (row['attempts'], row['successes'], row['errors'], row['transient_errors']) == (2, 1, 1, 1)
    assert row['usage_samples'] == row['cost_samples'] == 1
    assert row['input_tokens'] == 42 and row['output_tokens'] == 7 and row['total_tokens'] == 49
    assert row['cost_usd'] == pytest.approx((42 * 2 + 7 * 6) / 1e6)
    assert row['avg_ms'] >= 1 and row['p95_ms'] >= 1
    assert '503' in row['last_error'] and row['last_attempt_at'] and row['last_error_at']
    assert 'private-' not in json.dumps(row)
    assert b'private-' not in (config._health_root / 'data/model_health.db').read_bytes()


@pytest.mark.parametrize('usage,prices,tokens,cost', [
    ({}, (1, 2), None, None),
    ({'total_tokens': 17}, (1, 2), 17, None),
    ({'input_tokens': 2, 'output_tokens': 3}, None, 5, None),
    ({'input_tokens': 2, 'output_tokens': 3}, (0, 0), 5, 0),
    ({'input_tokens': 0, 'output_tokens': 0}, (1, 2), 0, 0),
])
def test_missing_prices_and_usage_are_not_zero(config, monkeypatch, usage, prices, tokens, cost):
    endpoint = config.providers['test']
    if prices is None:
        endpoint.routing.clear()
    else:
        rule = endpoint.routing['private-model']
        rule.input_usd, rule.output_usd = prices
    transport(monkeypatch, lambda _: httpx.Response(
        200, text=sse([{'choices': [{'delta': {'content': 'ok'}}], 'usage': usage}])))
    list(make_provider(REF, config).stream([], []))
    row = summary(config)
    assert row['total_tokens'] == tokens
    assert row['cost_usd'] == cost
    assert row['usage_samples'] == int(tokens is not None)
    assert row['cost_samples'] == int(cost is not None)
    assert row['input_tokens'] == usage.get('input_tokens')


def test_public_tariff_and_binding_frozen_at_dispatch(config, monkeypatch):
    ref = 'test:gpt-4o-mini'
    endpoint = config.providers['test'] = ProviderConfig(models=['gpt-4o-mini'], api_key_env=None)
    original = endpoint.model_copy(deep=True)
    client = make_provider(ref, config)
    endpoint.base_url = 'https://other.invalid'
    def answer(request):
        assert str(request.url) == 'https://api.openai.com/v1/responses'
        return httpx.Response(200, text=responses_sse('ok', dict(input_tokens=10, output_tokens=5)))

    transport(monkeypatch, answer)
    client.chat([], [])
    assert health.snapshot(config, {ref: endpoint})[ref]['attempts'] == 0
    row = health.snapshot(config, {ref: original})[ref]
    assert row['cost_usd'] == pytest.approx(4.5e-6)


def test_pause_after_consecutive_transient_errors_only_reset_expiry_and_manual_success(config, monkeypatch):
    now = 1_800_000_000
    monkeypatch.setattr(health, 'time', SimpleNamespace(time=lambda: now))
    endpoint = config.providers['test']
    target = health.binding(config, REF, endpoint)

    def paused():
        return health.paused_models(config, {REF: endpoint})

    def timeout():
        health.record(target, 500, None, None, httpx.ReadTimeout('private-error'))

    for exc in (RunCancelled(), BudgetExceeded('secret')):
        health.record(target, 10, None, None, exc)
    assert not paused() and summary(config)['attempts'] == 0
    timeout()
    timeout()
    health.record(target, 3, None, None, ProviderError('secret', status=403))
    assert '403' in summary(config)['last_error']
    timeout()
    timeout()
    assert not paused()
    now += health.WINDOW + 1
    timeout()
    assert not paused()
    timeout()
    timeout()
    assert paused() == {REF}
    assert datetime.fromisoformat(summary(config)['paused_until']).timestamp() == now + health.PAUSE
    now += health.PAUSE
    assert not paused()
    timeout()
    assert not paused()
    timeout()
    timeout()
    assert paused() == {REF}
    attempts = summary(config)['attempts']
    health.reset_pause(config, REF, endpoint)
    assert not paused() and summary(config)['attempts'] == attempts
    timeout()
    assert not paused()
    timeout()
    timeout()
    assert paused()
    transport(monkeypatch, lambda _: httpx.Response(200, text=sse([{'choices': [{'delta': {'content': 'ok'}}]}])))
    assert make_provider(REF, config).chat([], [])['content'] == 'ok'
    assert not paused() and summary(config)['paused_until'] is None


def test_mixed_usage_history_latency_and_retention(config, monkeypatch):
    now = int(datetime(2026, 12, 9, 23, 59, tzinfo=timezone.utc).timestamp())
    monkeypatch.setattr(health, 'time', SimpleNamespace(time=lambda: now))
    target = health.binding(config, REF, config.providers['test'])
    health.record(target, 45, (1, 2, 3), (10, 10))
    now += 60
    for latency in range(1, 21):
        health.record(target, latency, (2, 1, 3), (1, 2))
    now += 6 * health.DAY
    health.record(target, 32, None, None)
    row = summary(config)
    assert (row['attempts'], row['usage_samples'], row['cost_samples']) == (21, 20, 20)
    assert row['cost_usd'] == pytest.approx(.00008)
    days = row['history']
    assert len(days) == 7 and days[0]['day'] == '2026-12-10' and days[-1]['day'] == '2026-12-16'
    assert days[0]['p95_ms'] == 19 and days[-1]['avg_ms'] == 32
    assert days[1]['attempts'] == 0 and days[1]['p95_ms'] is None
    assert days[-1]['cost_usd'] is None and days[-1]['total_tokens'] is None
    with closing(sqlite3.connect(target[0])) as db:
        assert db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0] == 21


def test_shared_statistics_exclude_users_personal_key_and_different_tls(config):
    shared = config.providers['test']
    target = health.binding(config, REF, shared)
    for _ in range(3):
        health.record(target, 10, None, None, TimeoutError())
    config._health_owner = 'personal-user'
    config._model_pool = {'test': shared}
    assert health.paused_models(config, {REF: shared}) == {REF}
    own = shared.model_copy(deep=True)
    assert not health.paused_models(config, {REF: own})
    health.reset_pause(config, REF, own)
    assert health.paused_models(config, {REF: shared}) == {REF}
    config._health_owner = None
    own.verify_tls = False
    assert not health.paused_models(config, {REF: own})


def test_concurrent_workers_update_streak_atomically(config):
    target = health.binding(config, REF, config.providers['test'])
    with ThreadPoolExecutor(max_workers=3) as executor:
        list(executor.map(lambda _: health.record(target, 4, None, None, TimeoutError()), range(3)))
    assert summary(config)['attempts'] == 3 and summary(config)['paused_until']


def test_unavailable_health_database_does_not_break_calls(config, monkeypatch):
    data = config._health_root / 'data'
    data.mkdir()
    (data / 'model_health.db').write_bytes(b'invalid sqlite')
    transport(monkeypatch, lambda _: httpx.Response(200, text=sse([{'choices': [{'delta': {'content': 'ok'}}]}])))
    assert make_provider(REF, config).chat([], [])['content'] == 'ok'
    assert summary(config)['attempts'] == 0
    assert not health.paused_models(config, {REF: config.providers['test']})
