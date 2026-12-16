"""A transport error may permit switching models only when it is temporary."""
import json
import ssl
import threading
from contextlib import nullcontext

import httpx
import pytest

from superagent.core.budgets import BudgetExceeded
from superagent.core.cancellation import RunCancelled
from superagent.core.providers.anthropic import AnthropicProvider
from superagent.core.providers.base import ProviderError, failover_attempt, failover_reason
from superagent.core.providers.connection import cancel_model_requests
from superagent.core.providers.ollama import OllamaProvider
from superagent.core.providers.openai import OpenAIProvider
from test_providers import sse, transport


@pytest.mark.parametrize('status', (408, 429, 500, 502, 503, 504, 529))
def test_public_reason_is_safe_and_does_not_expose_provider_details(status):
    error = ProviderError('secret server error', status=status, request_id='secret-id')
    reason = failover_reason(error)
    assert 'secret' not in reason and str(status) in reason


@pytest.mark.parametrize('status', (None, 400, 401, 403, 404, 413, 422, 501, 505))
def test_other_statuses_do_not_enable_failover(status):
    assert failover_reason(ProviderError('timeout 500', status=status)) is None


def test_only_known_transport_failures_are_retryable():
    for error in (TimeoutError(), ConnectionResetError(), httpx.ReadError('secret'),
                  httpx.ConnectError('secret'), httpx.RemoteProtocolError('secret')):
        assert failover_reason(error) and 'secret' not in failover_reason(error)
    for error in (ValueError('network'), RuntimeError('timeout'), RunCancelled(), PermissionError(),
                  httpx.LocalProtocolError('secret'), httpx.ProxyError('secret'),
                  BudgetExceeded('secret', status=429), ssl.SSLError('secret')):
        assert failover_reason(error) is None


def test_closed_stream_before_first_token_is_a_transport_failure(monkeypatch):
    class ClosedStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
            raise httpx.RemoteProtocolError('secret')

    transport(monkeypatch, lambda request: httpx.Response(200, stream=ClosedStream()))
    with failover_attempt(), pytest.raises(ProviderError) as error:
        OpenAIProvider('chat', 'https://test.invalid').chat([], [])
    assert 'secret' not in failover_reason(error.value)


@pytest.mark.parametrize('adapter', (OpenAIProvider, OllamaProvider, AnthropicProvider))
@pytest.mark.parametrize('cancellable', (False, True))
def test_wrapped_timeouts_and_tls_are_distinct(monkeypatch, adapter, cancellable):
    provider = adapter('test', 'https://test.invalid', 'secret')
    tls = False

    def handle(request):
        if not tls:
            raise httpx.ReadTimeout('secret')
        try:
            raise ssl.SSLCertVerificationError('secret')
        except ssl.SSLError as exc:
            raise httpx.ConnectError('secret') from exc

    transport(monkeypatch, handle)
    with cancel_model_requests(threading.Event()) if cancellable else nullcontext():
        with failover_attempt(), pytest.raises(ProviderError) as timeout:
            provider.chat([], [])
        assert 'время' in failover_reason(timeout.value)
        tls = True
        with failover_attempt(), pytest.raises(ProviderError) as denied:
            provider.chat([], [])
        assert failover_reason(denied.value) is None


@pytest.mark.parametrize('adapter,model,status', [
    (OpenAIProvider, 'small', 503), (OpenAIProvider, 'chat-latest', 500), (AnthropicProvider, 'chat', 529),
])
def test_failover_preempts_same_model_retries_without_changing_manual_mode(monkeypatch, adapter, model, status):
    calls, delays = [], []

    def handle(request):
        calls.append(json.loads(request.content)['stream'])
        return httpx.Response(status, text='secret')

    transport(monkeypatch, handle)
    monkeypatch.setattr('superagent.core.providers.base.wait_to_retry', delays.append)
    provider = adapter(model, 'https://api.openai.com/v1', 'secret')
    with pytest.raises(ProviderError) as error, failover_attempt():
        provider.chat([], [])
    assert calls == [True] and not delays
    assert str(status) in failover_reason(error.value)
    with pytest.raises(ProviderError):
        provider.chat([], [])
    assert calls == [True, True, model != 'chat-latest']


@pytest.mark.parametrize('status', [400, 422])
def test_usage_negotiation_is_not_a_model_switch(monkeypatch, status):
    calls = []

    def handle(request):
        usage = 'stream_options' in json.loads(request.content)
        calls.append(usage)
        if usage:
            return httpx.Response(status)
        return httpx.Response(200, text=sse([{'choices':[{'delta':{'content':'ok'}}]}]))

    transport(monkeypatch, handle)
    provider = OpenAIProvider('chat', 'https://test.invalid', usage_sink=lambda *args: None)
    with failover_attempt():
        assert provider.chat([], [])['content'] == 'ok'
    assert calls == [True, False]


@pytest.mark.parametrize('adapter', (OpenAIProvider, OllamaProvider, AnthropicProvider))
def test_typed_stream_error_respects_access_denial(monkeypatch, adapter):
    code = 'overloaded_error'

    def handle(request):
        data = {'type':'error', 'error':{'type':code, 'message':'secret'}}
        return httpx.Response(200, text=json.dumps(data) if adapter is OllamaProvider else sse([data]))

    transport(monkeypatch, handle)
    provider = adapter('chat', 'https://test.invalid', 'secret')
    with failover_attempt(), pytest.raises(ProviderError) as transient:
        provider.chat([], [])
    assert 'secret' not in failover_reason(transient.value)
    code = 'permission_error'
    with failover_attempt(), pytest.raises(ProviderError) as denied:
        provider.chat([], [])
    assert failover_reason(denied.value) is None
