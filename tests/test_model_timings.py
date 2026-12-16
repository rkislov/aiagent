from contextlib import closing
from threading import Event
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from superagent.core import agent_loop, model_timings as timings
from superagent.core.operations import Operations
from superagent.web.app import create_app
from test_providers import sse, transport
from test_studio_test import draft, preview, run


MODEL = 'ollama:qwen3:8b'


def test_stream_and_chat_measure_provider_only(platform, monkeypatch):
    clock = [0.]
    monkeypatch.setattr(agent_loop, 'time', SimpleNamespace(monotonic=lambda: clock[0]))

    def stream(messages, tools):
        clock[0] += .15
        yield dict(type='delta', text='secret-answer')
        clock[0] += .25
        yield dict(type='message', message=dict(role='assistant', content='secret-answer'))

    def chat(messages, tools):
        clock[0] += .6
        return dict(role='assistant', content='secret-answer')

    for model in (SimpleNamespace(stream=stream), SimpleNamespace(chat=chat)):
        for event in platform.runner.run_conversation('secret-text', MODEL, provider=model):
            if event['type'] == 'delta':
                clock[0] += 60
    assert timings.read_timings(platform.root, platform.config, [MODEL]) == {
        MODEL: dict(latency_ms=500, samples=2)}
    with closing(platform.operations.connect()) as db:
        rows = db.execute('SELECT * FROM model_timings ORDER BY rowid').fetchall()
    assert [ms for _, _, ms in rows] == [400, 600]
    assert all(isinstance(scope, bytes) and len(scope) == 32 and type(stamp) is int
               for scope, stamp, _ in rows)


def test_skip_unsuccessful_cancelled_and_private_calls(platform):
    cancelled = Event()
    message = dict(role='assistant', content='part')

    def incomplete(messages, tools):
        yield dict(type='message', message=message, truncated=True)

    def failed(messages, tools):
        raise RuntimeError('unavailable')

    def stop(messages, tools):
        cancelled.set()
        return message

    for model in (SimpleNamespace(stream=incomplete), SimpleNamespace(chat=failed), SimpleNamespace(chat=stop)):
        list(platform.runner.run_conversation('test', MODEL, provider=model, cancelled=cancelled))
    assert cancelled.is_set()
    ok = SimpleNamespace(chat=lambda *_: message)
    list(platform.runner.run_masked_document('[[masked]]', MODEL, Event(), override=ok))
    list(platform.runner.run_conversation('test', MODEL, source='api', provider=ok))
    assert timings.read_timings(platform.root, platform.config, [MODEL]) == {}


def test_isolated_by_workspace_and_exact_effective_endpoint(platform):
    config = platform.config
    other = platform.root / 'other'
    (other / 'data').mkdir(parents=True)
    Operations(other)
    key = timings.timing_key(config, MODEL)
    timings.record_timing(platform.root, key, 100)
    assert timings.read_timings(other, config, [MODEL]) == {}
    assert timings.timing_key(config, 'demo:office') is None
    assert timings.timing_key(config, MODEL, SimpleNamespace(base_url='https://other.test')) is None
    config._model_pool['shared'] = config.providers['ollama']
    assert timings.timing_key(config, 'shared:qwen3:8b') not in (None, key)
    assert timings.read_timings(platform.root, config, [MODEL, 'shared:qwen3:8b']) == {
        MODEL: dict(latency_ms=100, samples=1)}
    config.providers['ollama'].base_url = 'https://other.test'
    assert timings.read_timings(platform.root, config, [MODEL]) == {}


def test_bounded_recent_median_and_soft_failure(platform, monkeypatch):
    root, config = platform.root, platform.config
    stamp = [1000]
    monkeypatch.setattr(timings, 'time', SimpleNamespace(time=lambda: stamp[0]))
    monkeypatch.setattr(timings, '_WINDOW', 3)
    monkeypatch.setattr(timings, '_HISTORY', 4)
    key = timings.timing_key(config, MODEL)
    for ms in (1, 2, 900, 20, 19):
        timings.record_timing(root, key, ms)
    assert timings.read_timings(root, config, [MODEL]) == {MODEL: dict(latency_ms=20, samples=3)}
    with closing(platform.operations.connect()) as db:
        assert db.execute('SELECT count(*) FROM model_timings').fetchone() == (4,)
    stamp[0] += timings._AGE + 1
    assert timings.read_timings(root, config, [MODEL]) == {}
    timings.record_timing(root / 'missing', key, 100)
    assert timings.read_timings(root / 'missing', config, [MODEL]) == {}
    assert not (root / 'missing').exists()


def test_studio_supplies_same_duration_as_comparison(platform, monkeypatch):
    model = 'openai:gpt-4o-mini'
    endpoint = platform.config.providers['openai']
    endpoint.api_key_env = None
    endpoint.api_key = SecretStr('studio-test-key')
    transport(monkeypatch, lambda request: httpx.Response(200, text=sse([
        {'choices': [{'delta': {'content': 'answer'}}]},
    ])))
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        payload = draft(model=model)
        result = run(client, payload, preview(client, payload))
        assert timings.read_timings(platform.root, platform.config, [model]) == {
            model: dict(latency_ms=result['duration_ms'], samples=1)}
