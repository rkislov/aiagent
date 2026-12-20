import json
import threading

import httpx
import pytest

from superagent.core.cancellation import RunCancelled
from superagent.core.providers.anthropic import AnthropicProvider, anthropic_messages
from superagent.core.providers.base import ProviderError, failover_reason
from superagent.core.providers.connection import cancel_model_requests
from superagent.core.providers.ollama import OllamaProvider
from superagent.core.providers.openai import OpenAIProvider


def transport(monkeypatch, handler):
    sync_client, async_client = httpx.Client, httpx.AsyncClient
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: sync_client(transport=httpx.MockTransport(handler), **kwargs))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: async_client(transport=httpx.MockTransport(handler), **kwargs))


def sse(items):
    return "\n\n".join("data: " + json.dumps(item) for item in items) + "\n\ndata: [DONE]\n\n"


def responses_sse(text='', usage=None, calls=(), *, status='completed'):
    """Responses streams finish with an output snapshot, without a [DONE] sentinel."""
    events, output = [], []
    if text:
        events.append(dict(type='response.output_text.delta', output_index=0, item_id='msg_0',
                           content_index=0, delta=text))
        output.append(dict(type='message', id='msg_0', role='assistant', status=status,
                           content=[dict(type='output_text', text=text, annotations=[])]))
    output.extend(calls)
    for i, item in enumerate(output):
        events.append(dict(type='response.output_item.done', output_index=i, item=item))
    response = dict(status=status, output=output)
    if usage is not None:
        response['usage'] = usage
    if status == 'incomplete':
        response['incomplete_details'] = {'reason': 'max_output_tokens'}
    events.append(dict(type='response.' + status, response=response))
    return ''.join(f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n" for event in events)


def test_openai_streaming_tool_fragments(monkeypatch):
    def handle(request):
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer private"
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, text=sse([
            {"choices": [{"delta": {"content": "Привет"}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_a", "function": {"name": "echo", "arguments": '{"text":'}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": '"hello"}'}}]}}]},
        ]))
    transport(monkeypatch, handle)
    events = list(OpenAIProvider("model", "https://example.test/v1", "private").stream([], []))
    assert events[0] == {"type": "delta", "text": "Привет"}
    assert json.loads(events[-1]["message"]["tool_calls"][0]["function"]["arguments"]) == {"text": "hello"}


@pytest.mark.parametrize('cancellable', [False, True])
@pytest.mark.parametrize('sep', ['\n', '\r', '\r\n'])
@pytest.mark.parametrize('official', [False, True])
def test_openai_unicode_in_sse_text_and_tool_args_survives_byte_boundaries(monkeypatch, cancellable, sep, official):
    text = 'До\u0085сейчас\u2028после\u2029финал'
    args = json.dumps({'title':text, 'other':'первая\vвторая'}, ensure_ascii=False)
    call = {'index':0, 'id':'a', 'function':{'name':'presentation_create', 'arguments':args[:10]}}
    tail = {'index':0, 'function':{'arguments':args[10:]}}

    def packet(**delta):
        return 'data: ' + json.dumps({'choices':[{'delta':delta}]}, ensure_ascii=False)

    raw = sep.join(['\ufeff: ping', 'event: message', packet(content=text), '',
                    packet(tool_calls=[call]), packet(tool_calls=[tail]), '',
                    'data: {"choices": [],', 'data: "usage":{"total_tokens":12}}', '',
                    'data: [DONE]', '', 'data: invalid', '']).encode()
    if official:
        item = dict(type='function_call', id='fc_1', name='presentation_create', call_id='a', arguments=args)
        wire = responses_sse(text, {'total_tokens': 12}, [item])
        wire = wire.replace('"usage":', '\ndata: "usage":')
        raw = ('\ufeff: ping\n' + wire).replace('\n', sep).encode()

    class Pieces(httpx.SyncByteStream, httpx.AsyncByteStream):
        def __iter__(self):
            for byte in raw:
                yield bytes([byte])

        async def __aiter__(self):
            for part in self:
                yield part

    requests, usage = [], []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, stream=Pieces())

    transport(monkeypatch, handle)
    provider = OpenAIProvider('chat-latest', 'https://api.openai.com/v1' if official else 'https://proxy.invalid/v1',
                              usage_sink=lambda model, counts: usage.append(counts))
    with cancel_model_requests(threading.Event() if cancellable else None):
        events = list(provider.stream([], []))
    assert len(requests) == 1
    assert len(usage) == 1 and usage[0][-1] == 12
    assert events[0] == {'type':'delta', 'text':text}
    message = events[-1]['message']
    assert message['content'] == text
    assert message['tool_calls'][0]['function']['arguments'] == args


@pytest.mark.parametrize('damaged', [
    b'data: {"choices": ["sensitive',
    b'data: {"choices": ["sensitive\xff"]}\n\n',
    b'data: {"choices": ["sensitive\vtext"]}\r\n\r\n',
    b'data: {"choices":\ndata: ["sensitive"\n\n',
    b'data: ["sensitive"]\n\n',
])
def test_openai_rejects_bad_sse_without_partial_tool_calls_or_retries(monkeypatch, damaged):
    calls = []

    def handle(request):
        calls.append(request)
        valid = b'data: {"type":"response.output_item.added","output_index":0,"item":{"id":"fc_a","type":"function_call","call_id":"call_a","name":"x","arguments":""}}\n\n'
        return httpx.Response(200, content=valid + damaged)

    transport(monkeypatch, handle)
    with pytest.raises(ProviderError, match='фрагмент ответа модели') as error:
        OpenAIProvider('chat-latest', 'https://api.openai.com/v1').chat([], [])
    assert len(calls) == 1 and failover_reason(error.value) is None
    assert 'sensitive' not in str(error.value)


def test_openai_cancellation_between_events_in_same_chunk(monkeypatch):
    packets = sse([{'choices':[{'delta':{'content':v}}]} for v in ['первый', 'второй']])
    transport(monkeypatch, lambda request: httpx.Response(200, text=packets))
    stop = threading.Event()
    with cancel_model_requests(stop):
        events = OpenAIProvider('chat', 'https://test.invalid').stream([], [])
        assert next(events) == {'type':'delta', 'text':'первый'}
        stop.set()
        with pytest.raises(RunCancelled):
            next(events)


def test_openai_sse_limit_per_event_not_whole_stream(monkeypatch):
    monkeypatch.setattr('superagent.core.providers.openai._MAX_EVENT_BYTES', 80)
    packets = sse([{'choices':[{'delta':{'content': 'ok'}}]}] * 5)
    responses = iter([packets, 'data: ' + 'x'*90, 'data: {"choices":\n' + 'data:  \n'*50 + '\n'])
    transport(monkeypatch, lambda request: httpx.Response(200, text=next(responses)))
    provider = OpenAIProvider('chat', 'https://test.invalid')
    assert provider.chat([], [])['content'] == 'ok'*5
    for _ in range(2):
        with pytest.raises(ProviderError, match='большой фрагмент'):
            provider.chat([], [])


def test_anthropic_translation_and_stream(monkeypatch):
    messages = [{"role": "system", "content": "instructions"}, {"role": "user", "content": "hello"},
                {"role": "assistant", "content": None, "tool_calls": [{"id": "t", "function": {"name": "echo", "arguments": '{"text":"ok"}'}}]},
                {"role": "tool", "tool_call_id": "t", "content": '{"result":"ok"}'}]
    assert anthropic_messages(messages)[-1]["content"][0]["type"] == "tool_result"
    def handle(request):
        body = json.loads(request.content)
        assert body["system"] == "instructions"
        assert request.headers["x-api-key"] == "private"
        return httpx.Response(200, text='data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Ready"}}\n\ndata: {"type":"message_stop"}\n\n')
    transport(monkeypatch, handle)
    assert AnthropicProvider("model", "https://example.test", "private").chat(messages, [])["content"] == "Ready"


def test_ollama_tool_arguments(monkeypatch):
    transport(monkeypatch, lambda request: httpx.Response(200, text=json.dumps({"message": {"tool_calls": [{"function": {"name": "echo", "arguments": {"text": "hello"}}}]}, "done": True}) + "\n"))
    result = OllamaProvider("model", "http://localhost:11434").chat([], [])
    assert json.loads(result["tool_calls"][0]["function"]["arguments"]) == {"text": "hello"}


def test_remote_errors_do_not_echo_secrets(monkeypatch):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(401, text="your private key is private")

    transport(monkeypatch, handle)
    with pytest.raises(ProviderError) as error:
        OpenAIProvider("model", "https://example.test", "private").chat([], [])
    assert "private" not in str(error.value)
    assert error.value.status == 401 and len(calls) == 1


def test_model_http_500_retries_once_before_streaming(monkeypatch):
    responses = iter([httpx.Response(500), httpx.Response(200, text=sse([
        {'choices': [{'delta': {'content': 'OK'}}]},
    ]))])
    delays = []
    transport(monkeypatch, lambda request: next(responses))
    monkeypatch.setattr('superagent.core.providers.base.wait_to_retry', delays.append)
    assert OpenAIProvider('model', 'https://example.test', 'private').chat([], [])['content'] == 'OK'
    assert delays == [1]


def test_openai_chat_latest_retries_http_500_with_json(monkeypatch):
    requests = []
    messages = [{"role": "user", "content": "Call echo"}]
    tools = [{"type": "function", "function": {"name": "echo", "parameters": {"type": "object"}}}]
    tool_call = {"id": "call_1", "type": "function", "function": {"name": "echo", "arguments": "{}"}}

    def handle(request):
        assert request.url.path == '/v1/responses'
        body = json.loads(request.content)
        requests.append(body)
        if body["stream"]:
            return httpx.Response(500)
        return httpx.Response(200, json={'status': 'completed', 'output': [
            dict(type='message', role='assistant', content=[dict(type='output_text', text='Готово')]),
            dict(type='function_call', id='fc_1', call_id='call_1', name='echo', arguments='{}'),
        ]})

    transport(monkeypatch, handle)
    provider = OpenAIProvider("chat-latest", "https://api.openai.com/v1", "private")
    assert list(provider.stream(messages, tools)) == [
        {"type": "delta", "text": "Готово"},
        {"type": "message", "message": {"role": "assistant", "content": "Готово", "tool_calls": [tool_call]}},
    ]
    first, fallback = requests
    assert first['stream'] is True and fallback == {**first, 'stream': False}
    assert first['store'] is False and first['model'] == 'chat-latest'
    assert first['input'] == messages
    assert first['tools'] == [dict(type='function', name='echo', parameters={'type': 'object'}, strict=False)]


def test_model_error_audit_retains_reference_and_request_id(platform, monkeypatch):
    responses = iter([httpx.Response(500), httpx.Response(500, headers={'x-request-id': 'req_test-1'}, text='secret response body')])
    transport(monkeypatch, lambda request: next(responses))
    monkeypatch.setattr('superagent.core.providers.base.wait_to_retry', lambda delay: None)
    provider = OpenAIProvider('model', 'https://example.test', 'private')
    model = 'openai:model'
    events = list(platform.runner.run_conversation('Проверка', model, provider=provider))
    assert events[-1] == {'type': 'error', 'error': 'Сервис модели вернул HTTP 500. Повторите запрос позже.'}
    entry = platform.audit.query(status='error')[0]
    assert entry['output'] == {'error': events[-1]['error'], 'model': model, 'http_status': 500, 'request_id': 'req_test-1'}


def test_deepseek_uses_own_endpoint_and_key(monkeypatch):
    from superagent.gateway.config import Config, ProviderConfig
    from superagent.core.providers.factory import make_provider
    config=Config()
    config.providers['deepseek']=ProviderConfig(base_url='https://api.deepseek.com',api_key_env=None,api_key='deepseek-only',models=['deepseek-flash'])
    def handler(request):
        assert str(request.url)=='https://api.deepseek.com/chat/completions'
        assert request.headers['authorization']=='Bearer deepseek-only'
        body=json.loads(request.content)
        assert body['thinking']=={'type':'disabled'}
        assert body['model']=='deepseek-flash'
        assert body['tools'][0]['function']['name']=='echo'
        return httpx.Response(200,text=sse([{'choices':[{'delta':{'content':'OK'}}]}]))
    transport(monkeypatch,handler)
    model=make_provider('deepseek:deepseek-flash',config)
    assert model.chat([{'role':'user','content':'hello'}],[{'type':'function','function':{'name':'echo','parameters':{'type':'object'}}}])['content']=='OK'


def test_provider_presets_are_secret_free(platform):
    from fastapi.testclient import TestClient
    from superagent.web.app import create_app
    with TestClient(create_app(platform,authentication=False),base_url='http://localhost') as client:
        presets=client.get('/api/provider-presets').json()
        assert presets['openai']['config']['base_url']=='https://api.openai.com/v1'
        assert presets['deepseek']['config']['base_url']=='https://api.deepseek.com'
        for preset in presets.values():
            assert not preset['config']['api_key']
            assert preset['config']['api_key_env'] is None
