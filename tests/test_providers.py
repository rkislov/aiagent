import json

import httpx
import pytest

from superagent.core.providers.anthropic import AnthropicProvider, anthropic_messages
from superagent.core.providers.base import ProviderError
from superagent.core.providers.ollama import OllamaProvider
from superagent.core.providers.openai import OpenAIProvider


def transport(monkeypatch, handler):
    sync_client, async_client = httpx.Client, httpx.AsyncClient
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: sync_client(transport=httpx.MockTransport(handler), **kwargs))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: async_client(transport=httpx.MockTransport(handler), **kwargs))


def sse(items):
    return "\n\n".join("data: " + json.dumps(item) for item in items) + "\n\ndata: [DONE]\n\n"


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
        body = json.loads(request.content)
        requests.append(body)
        if body["stream"]:
            return httpx.Response(500)
        return httpx.Response(200, json={"choices": [{"message": {
            "role": "assistant", "content": "Готово", "tool_calls": [tool_call],
        }}]})

    transport(monkeypatch, handle)
    provider = OpenAIProvider("chat-latest", "https://api.openai.com/v1", "private")
    assert list(provider.stream(messages, tools)) == [
        {"type": "delta", "text": "Готово"},
        {"type": "message", "message": {"role": "assistant", "content": "Готово", "tool_calls": [tool_call]}},
    ]
    assert requests == [
        {"model": "chat-latest", "messages": messages, "tools": tools, "stream": stream}
        for stream in (True, False)
    ]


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
