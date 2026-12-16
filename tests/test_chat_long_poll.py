"""Cursor-based browser polling can wait without blocking other clients."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import threading
import time

import anyio
import pytest
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.core.chat_jobs import ChatJob
from superagent.web.app import BrowserRunEvents, create_app
from test_auth import login


def start(client):
    response = client.post('/api/chat', json={'conversation': True, 'message': 'Hello', 'transport': 'poll'})
    assert response.is_success, response.text
    return '/api/chat/runs/' + response.json()['run_id']


def test_wait_only_on_empty_cursor(platform, monkeypatch):
    entered, release = threading.Event(), threading.Event()

    class Model:
        def chat(self, messages, tools):
            entered.set()
            assert release.wait(10)
            return {'role': 'assistant', 'content': 'answer'}

    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: Model())
    monkeypatch.setattr('superagent.web.background.terminal', lambda *_: pytest.fail('unexpected DB lookup'))
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        path = start(client)
        try:
            assert entered.wait(5)
            before = time.monotonic()
            batch = client.get(path, params={'after': 0, 'wait_ms': 4000}).json()
            assert batch['events'] and not batch['done']
            cursor = batch['cursor']
            empty = {'events': [], 'cursor': cursor, 'done': False, 'gap': False}
            assert client.get(path, params={'after': cursor}).json() == empty
            assert client.get(path, params={'after': -1, 'wait_ms': 4000}).json()['events'][0]['type'] == 'snapshot'
            assert client.get(path, params={'after': cursor + 1, 'wait_ms': 4000}).status_code == 400
            assert client.get(path, params={'after': -2, 'wait_ms': 4000}).status_code == 404
            assert time.monotonic() - before < 2
            for invalid in (-1, 4001):
                assert client.get(path, params={'after': cursor, 'wait_ms': invalid}).status_code == 422
            before = time.monotonic()
            response = client.get(path, params={'after': cursor, 'wait_ms': 80})
            assert .06 <= time.monotonic() - before < 2
            assert response.headers['cache-control'] == 'no-store'
            assert response.json() == empty
            # A legacy consumer still drains its queue immediately, ignoring wait_ms.
            before = time.monotonic()
            assert client.get(path).json()['events'] == batch['events']
            assert client.get(path, params={'wait_ms': 4000}).json() == {'events': [], 'done': False}
            assert time.monotonic() - before < 2
        finally:
            release.set()


def test_tabs_wake_on_first_delta_and_durable_finish(platform, monkeypatch):
    entered, release, delta, answer = (threading.Event() for _ in range(4))
    committing, commit = threading.Event(), threading.Event()
    streams = []
    original_put = BrowserRunEvents.put
    original_finish = ChatJob.finish

    class Model:
        def stream(self, messages, tools):
            entered.set()
            assert release.wait(12)
            yield {'type': 'delta', 'text': 'A'}
            delta.set()
            assert answer.wait(12)
            yield {'type': 'message', 'message': {'role': 'assistant', 'content': 'A'}}

    def observe(self, *args, **kwargs):
        if not streams:
            streams.append(self)
        return original_put(self, *args, **kwargs)

    def delay_commit(self, *args, **kwargs):
        committing.set()
        assert commit.wait(12)
        return original_finish(self, *args, **kwargs)

    def wait_for_tabs(count):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            with streams[0]._wait_lock:
                if len(streams[0]._waiters) == count:
                    return
            time.sleep(.005)
        pytest.fail('tabs did not subscribe concurrently')

    async def limit_workers():
        anyio.to_thread.current_default_thread_limiter().total_tokens = 1

    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: Model())
    monkeypatch.setattr(BrowserRunEvents, 'put', observe)
    monkeypatch.setattr(ChatJob, 'finish', delay_commit)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client, \
            ThreadPoolExecutor(max_workers=2) as tabs:
        path = start(client)

        def poll(after):
            return client.get(path, params={'after': after, 'wait_ms': 4000}).json()

        try:
            assert entered.wait(5)
            client.portal.call(limit_workers)
            cursor = client.get(path + '?after=0').json()['cursor']
            first, second = tabs.submit(poll, cursor), tabs.submit(poll, cursor)
            wait_for_tabs(2)
            # Even with one worker available a regular request is still serviced.
            assert client.get(path, params={'after': cursor}).json()['events'] == []
            release.set()
            assert delta.wait(2)
            batch = first.result(timeout=2)
            assert second.result(timeout=2) == batch
            assert not batch['done'] and batch['events'][0]['text'] == 'A'
            answer.set()
            assert committing.wait(3)
            terminal = poll(batch['cursor'])
            assert not terminal['done'] and terminal['events'][-1]['type'] == 'done'
            last = tabs.submit(poll, terminal['cursor'])
            wait_for_tabs(1)
            commit.set()
            final = last.result(timeout=2)
            assert final['done'] and not final['events']
            assert tabs.submit(poll, final['cursor']).result(timeout=2) == final
        finally:
            release.set()
            answer.set()
            commit.set()


def test_cancelled_and_timed_out_waiters_are_removed():
    async def exercise():
        stream = BrowserRunEvents()
        done = threading.Event()
        await stream.wait_for_event(0, done, .01)
        assert not stream._waiters
        task = asyncio.create_task(stream.wait_for_event(0, done, 4))
        await asyncio.sleep(0)
        assert stream._waiters
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not stream._waiters
    asyncio.run(exercise())


def test_wait_requires_run_owner_and_resume(platform, monkeypatch):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    app = create_app(platform)
    with TestClient(app, base_url='http://localhost') as owner, TestClient(app, base_url='http://localhost') as other:
        login(owner, 'owner', 'long-owner-password')
        login(other, 'member', 'long-member-password')
        path = start(owner)
        monkeypatch.setattr(BrowserRunEvents, 'wait_for_event', lambda *_: pytest.fail('unauthorised wait'))
        assert other.get(path + '?after=0&wait_ms=4000').status_code == 404
        masked = owner.post('/api/privacy/runs', json={'model': 'demo:office', 'message': '[[AIA-0123456789AB-PERSON-1]]'})
        assert masked.is_success, masked.text
        private = '/api/chat/runs/' + masked.json()['run_id']
        assert owner.get(private + '?after=0&wait_ms=4000').status_code == 404
