from __future__ import annotations

import re
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from typing import Protocol

import httpx


class ModelProvider(Protocol):
    def chat(self, messages: list[dict], tools: list[dict]) -> dict: ...
    def stream(self, messages: list[dict], tools: list[dict]) -> Iterator[dict]: ...


class ProviderError(RuntimeError):
    def __init__(self, message, *, status=None, request_id=None):
        super().__init__(message)
        self.status = status
        self.request_id = request_id


TRANSIENT_STATUSES = {500, 502, 503, 504, 529}


def check_response(response: httpx.Response):
    if response.is_error:
        status = response.status_code
        request_id = response.headers.get('x-request-id') or response.headers.get('request-id')
        if not request_id or not re.fullmatch(r'[A-Za-z0-9._-]{1,128}', request_id):
            request_id = None
        if status >= 500:
            message = f'Сервис модели вернул HTTP {status}. Повторите запрос позже.'
        else:
            hints = {400: 'Проверьте параметры запроса и возможности модели.',
                     401: 'Проверьте API-ключ.', 403: 'Проверьте права доступа к модели.',
                     404: 'Проверьте адрес API и имя модели.', 429: 'Проверьте лимиты и баланс API.'}
            message = f'API модели отклонил запрос (HTTP {status}). {hints.get(status, "Проверьте настройки подключения.")}'
        raise ProviderError(message, status=status, request_id=request_id)


@contextmanager
def stream_model_response(client, url, *, body, headers, retry_statuses=TRANSIENT_STATUSES):
    # Retry a rejected request once, before the stream is handed to the caller.
    for attempt in range(2):
        with client.stream('POST', url, json=body, headers=headers) as response:
            retry_after = response.headers.get('retry-after', '1')
            if attempt or response.status_code not in retry_statuses or retry_after not in ('0', '1', '2', '3'):
                check_response(response)
                yield response
                return
        time.sleep(max(1, int(retry_after)))


@contextmanager
def stream_with_usage(client, url, *, body, headers, retry_statuses, include_usage):
    options = dict(headers=headers, retry_statuses=retry_statuses)
    with ExitStack() as stack:
        if include_usage:
            try:
                response = stack.enter_context(stream_model_response(
                    client, url, body={**body, 'stream_options': {'include_usage': True}}, **options))
            except ProviderError as exc:
                if exc.status not in (400, 422):
                    raise
            else:
                yield response
                return
        yield stack.enter_context(stream_model_response(client, url, body=body, **options))
