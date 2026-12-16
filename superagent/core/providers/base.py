from __future__ import annotations

import re
import socket
import ssl
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from typing import Protocol

import httpx

from .connection import wait_to_retry


class ModelProvider(Protocol):
    def chat(self, messages: list[dict], tools: list[dict]) -> dict: ...
    def stream(self, messages: list[dict], tools: list[dict]) -> Iterator[dict]: ...


class ProviderError(RuntimeError):
    def __init__(self, message, *, status=None, request_id=None):
        super().__init__(message)
        self.status = status
        self.request_id = request_id


TRANSIENT_STATUSES = {500, 502, 503, 504, 529}
_failover = ContextVar('model_failover', default=False)


@contextmanager
def failover_attempt():
    """Let the router choose the next model instead of retrying this one."""
    token = _failover.set(True)
    try:
        yield
    finally:
        _failover.reset(token)


def retry_same_model():
    return not _failover.get()


class TransientStreamError(ProviderError):
    """The provider reported temporary failure inside a successful HTTP response."""


def stream_error(message, error):
    # Never copy untrusted error details or treat an SSE error as an HTTP rejection
    # (the latter would release the token reservation for an accepted request).
    if isinstance(error, dict):
        transient = ('server_error', 'overloaded_error', 'rate_limit_error', 'rate_limit_exceeded')
        codes = [error[key] for key in ('code', 'type') if error.get(key) is not None]
        if codes and all(code in transient for code in codes):
            return TransientStreamError(message)
    return ProviderError(message)


def failover_reason(exc: BaseException) -> str | None:
    """Allow only known temporary failures. The caller checks the output boundary."""
    if isinstance(exc, TransientStreamError):
        return 'Временная ошибка потока ответа'
    # Local policy failures such as BudgetExceeded also subclass ProviderError.
    if type(exc) is ProviderError and exc.status is None and exc.__cause__ is not None:
        # Adapters deliberately wrap transport errors in a user-safe ProviderError.
        exc = exc.__cause__
    if type(exc) is ProviderError or isinstance(exc, httpx.HTTPStatusError):
        status = exc.status if type(exc) is ProviderError else exc.response.status_code
        if type(status) is not int:
            return None
        if status == 408:
            return 'Истекло время ожидания (HTTP 408)'
        if status == 429:
            return 'Сервис ограничил запросы (HTTP 429)'
        if status in TRANSIENT_STATUSES:
            return f'Сервис временно недоступен (HTTP {status})'
        return None

    # Both HTTPX and httpcore wrap TLS failures as generic connection errors.
    cause = exc
    for _ in range(8):
        if isinstance(cause, (ssl.SSLError, PermissionError)):
            return None
        cause = cause.__cause__ or cause.__context__
        if cause is None:
            break
    else:
        return None
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return 'Истекло время ожидания ответа'
    if isinstance(exc, (httpx.NetworkError, httpx.RemoteProtocolError, ConnectionError, socket.gaierror)):
        return 'Ошибка соединения с моделью'
    return None


def check_response(response):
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
            if (attempt or not retry_same_model() or response.status_code not in retry_statuses
                    or retry_after not in ('0', '1', '2', '3')):
                check_response(response)
                yield response
                return
        wait_to_retry(max(1, int(retry_after)))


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
