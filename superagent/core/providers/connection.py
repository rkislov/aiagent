import asyncio
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Callable, Iterator

import httpx

from ..cancellation import until_stopped


_stop_callback = ContextVar('model_stop_callback', default=None)


@contextmanager
def cancel_model_requests(cancelled):
    token = _stop_callback.set(cancelled.is_set if cancelled is not None else None)
    try:
        yield
    finally:
        _stop_callback.reset(token)


@dataclass(frozen=True)
class _StreamingResponse:
    status_code: int
    headers: httpx.Headers
    is_error: bool
    iter_lines: Callable[[], Iterator[str]]


class _CancellableClient:
    """Keep the provider parsers synchronous while their network waits can be stopped."""

    def __init__(self, client, loop, stopped):
        self.client, self.loop, self.stopped = client, loop, stopped

    def _wait(self, operation):
        return self.loop.run(until_stopped(operation, self.stopped))

    @contextmanager
    def stream(self, method, url, **kwargs):
        request = self.client.build_request(method, url, **kwargs)
        response = self._wait(lambda: self.client.send(request, stream=True))
        lines = response.aiter_lines()

        async def next_line():
            return await anext(lines)

        def iter_lines():
            while True:
                try:
                    yield self._wait(next_line)
                except StopAsyncIteration:
                    return

        try:
            yield _StreamingResponse(response.status_code, response.headers, response.is_error, iter_lines)
        finally:
            try:
                self.loop.run(lines.aclose())
            finally:
                self.loop.run(response.aclose())

    def post(self, url, **kwargs):
        return self._wait(lambda: self.client.post(url, **kwargs))


@contextmanager
def model_connection(timeout, *, verify_tls=True):
    stopped = _stop_callback.get()
    options = dict(timeout=timeout, trust_env=False, verify=verify_tls, follow_redirects=False)
    if stopped is None:
        with httpx.Client(**options) as client:
            yield client
        return
    with asyncio.Runner() as loop:
        client = httpx.AsyncClient(**options)
        try:
            yield _CancellableClient(client, loop, stopped)
        finally:
            loop.run(client.aclose())


def wait_to_retry(seconds):
    stopped = _stop_callback.get()
    if stopped is None:
        time.sleep(seconds)
    else:
        asyncio.run(until_stopped(lambda: asyncio.sleep(seconds), stopped))
