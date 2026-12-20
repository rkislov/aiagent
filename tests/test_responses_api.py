"""Public OpenAI uses stateless Responses. All network traffic here is simulated."""
import json

import httpx
import pytest

from superagent.core.budgets import BudgetExceeded, estimate_tokens, snapshot
from superagent.core.providers.base import ProviderError, failover_reason
from superagent.core.providers.factory import make_provider
from superagent.core.providers.openai import OpenAIProvider
from test_providers import responses_sse, sse, transport

OPENAI = 'https://api.openai.com/v1'
TASK = [{'role': 'user', 'content': 'Сверь два документа'}]
TOOLS = [dict(type='function', function=dict(
    name='office_read', description='Чтение документа',
    parameters=dict(type='object', properties={'file_id': {'type': 'string'}}, required=['file_id'])))]
CALLS = [dict(type='function_call', id=f'fc_{i}', call_id=f'call_{i}', name='office_read',
              arguments=json.dumps({'file_id': i}), status='completed') for i in ('a', 'b')]
REASONING = dict(type='reasoning', id='rs_1', summary=[], encrypted_content='opaque-private-state')
USAGE = dict(input_tokens=68, output_tokens=32, output_tokens_details={'reasoning_tokens': 24}, total_tokens=100)


def test_reasoning_with_tools_streams_once_and_replays_opaque_state_only_within_the_turn(monkeypatch):
    usage, requests = [], []
    commentary = dict(type='message', id='msg_1', role='assistant', phase='commentary', status='completed',
                      content=[dict(type='output_text', text='Читаю', annotations=[])])
    events = [
        dict(type='response.output_item.done', output_index=0, item=REASONING),
        dict(type='response.output_text.delta', output_index=1, item_id='msg_1', content_index=0, delta='Чи'),
        dict(type='response.output_text.delta', output_index=1, item_id='msg_1', content_index=0, delta='таю'),
        dict(type='response.output_item.done', output_index=1, item=commentary),
    ]
    for i, call in enumerate(CALLS, 2):
        events.append(dict(type='response.output_item.added', output_index=i,
                           item={**call, 'arguments': '', 'status': 'in_progress'}))
        for delta in (call['arguments'][:6], call['arguments'][6:]):
            events.append(dict(type='response.function_call_arguments.delta', output_index=i,
                               item_id=call['id'], delta=delta))
        events.append(dict(type='response.function_call_arguments.done', output_index=i,
                           item_id=call['id'], arguments=call['arguments']))
        events.append(dict(type='response.output_item.done', output_index=i, item=call))
    events.append(dict(type='response.completed', response=dict(
        id='resp_1', status='completed', output=[REASONING, commentary, *CALLS], usage=USAGE)))

    def handle(request):
        assert request.url == OPENAI + '/responses' and request.method == 'POST'
        assert request.headers['authorization'] == 'Bearer test-key'
        body = json.loads(request.content)
        assert body['stream'] is True and body['store'] is False
        assert 'previous_response_id' not in body and 'stream_options' not in body
        assert 'messages' not in body and 'reasoning_effort' not in body
        assert body['tools'] == [dict(type='function', strict=False, **TOOLS[0]['function'])]
        requests.append(body)
        if len(requests) == 1:
            return httpx.Response(200, text=sse(events))
        return httpx.Response(200, text=responses_sse('Готово', USAGE))

    transport(monkeypatch, handle)
    provider = OpenAIProvider('gpt-5.4', OPENAI, 'test-key', usage_sink=lambda *args: usage.append(args))
    provider.reasoning = 'high'
    result = list(provider.stream(TASK, TOOLS))
    assert requests[0]['reasoning'] == {'effort': 'high'}
    assert 'reasoning.encrypted_content' in requests[0]['include']
    assert [event['text'] for event in result if event['type'] == 'delta'] == ['Чи', 'таю']
    assistant = result[-1]['message']
    assert assistant == dict(role='assistant', content='Читаю', tool_calls=[
        dict(type='function', id=call['call_id'], function=dict(name=call['name'], arguments=call['arguments']))
        for call in CALLS])
    assert REASONING['encrypted_content'] not in str(result)

    # A new provider can reconstruct ordinary history, never another provider's hidden state.
    replies = [dict(role='tool', name='office_read', tool_call_id=call['call_id'], content='result-' + call['id'])
               for call in reversed(CALLS)]
    followup = [*TASK, assistant, *replies]
    other = OpenAIProvider('gpt-5.5', OPENAI, 'test-key')
    assert other.chat(followup, TOOLS)['content'] == 'Готово'
    assert REASONING['encrypted_content'] not in str(requests[1])
    assert [item['call_id'] for item in requests[1]['input'] if item.get('type') == 'function_call'] == [
        'call_a', 'call_b']
    assert provider.chat(followup, TOOLS)['content'] == 'Готово'
    replay = requests[2]['input']
    assert [item.get('type') for item in replay[1:]] == [
        'reasoning', 'message', 'function_call', 'function_call', 'function_call_output', 'function_call_output']
    assert replay[1]['encrypted_content'] == REASONING['encrypted_content'] and replay[2]['phase'] == 'commentary'
    assert [(item['call_id'], item['output']) for item in replay[-2:]] == [
        ('call_b', 'result-fc_b'), ('call_a', 'result-fc_a')]
    assert requests[2]['reasoning'] == {'effort': 'high'}
    assert usage == [('gpt-5.4', (68, 32, 100))] * 2
    assert provider.chat([*followup, dict(role='assistant', content='Готово'), *TASK], TOOLS)['content'] == 'Готово'
    assert REASONING['encrypted_content'] not in str(requests[3])


@pytest.mark.parametrize('official', [False, True])
def test_multimodal_responses_preserve_compatible_hosts(monkeypatch, official):
    image = 'data:image/png;base64,AAAA'
    messages = [dict(role='system', content='Сверь данные'), dict(role='user', content=[
        dict(type='text', text='Что на схеме?'), dict(type='image_url', image_url={'url': image})])]
    host = OPENAI if official else 'https://api.openai.com.proxy.example/v1'

    def handle(request):
        body = json.loads(request.content)
        if not official:
            assert request.url == host + '/chat/completions'
            assert body['messages'] == messages and body['tools'] == TOOLS
            assert body['reasoning_effort'] == 'none' and 'input' not in body
            return httpx.Response(200, text=sse([{'choices': [{'delta': {'content': 'Схема'}}]}]))
        assert request.url == host + '/responses'
        assert body['reasoning'] == {'effort': 'none'}
        assert body['input'][0]['content'] == messages[0]['content']
        text, photo = body['input'][1]['content']
        assert text == dict(type='input_text', text='Что на схеме?')
        assert photo['type'] == 'input_image' and photo['image_url'] == image
        return httpx.Response(200, text=responses_sse('Схема'))

    transport(monkeypatch, handle)
    provider = OpenAIProvider('gpt-5.4', host)
    provider.reasoning = False
    assert provider.chat(messages, TOOLS)['content'] == 'Схема'
    assert messages[-1]['content'][-1]['type'] == 'image_url' and 'function' in TOOLS[0]


def test_agent_executes_one_tool_and_keeps_reasoning_out_of_logs_and_history(platform, monkeypatch):
    requests = []

    def handle(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            assert any(t['name'] == 'schedule_list' for t in body['tools'])
            call = dict(type='function_call', id='fc_1', call_id='call_1', name='schedule_list', arguments='{}')
            return httpx.Response(200, text=responses_sse(usage=USAGE, calls=[REASONING, call]))
        return httpx.Response(200, text=responses_sse('Проверил расписание.', USAGE))

    transport(monkeypatch, handle)
    model = 'openai:gpt-5.4'
    provider = make_provider(model, platform.config)
    provider.reasoning = 'medium'
    events = list(platform.runner.run_conversation('Покажи расписание', model, provider=provider, session_id='tools'))
    assert [event['status'] for event in events if event['type'] == 'skill_result'] == ['ok']
    assert events[-1]['content'] == 'Проверил расписание.'
    first, second = requests
    assert first['reasoning'] == second['reasoning'] == {'effort': 'medium'}
    assert second['input'][-3]['encrypted_content'] == REASONING['encrypted_content']
    result = second['input'][-1]
    assert result['type'] == 'function_call_output' and result['call_id'] == 'call_1'
    assert json.loads(result['output'])
    history = platform.runner.conversation_memory().load('tools')
    assert any(msg.get('tool_call_id') == 'call_1' for msg in history)
    assert REASONING['encrypted_content'] not in str((history, events, platform.audit.query()))


@pytest.mark.parametrize('end,transient', [
    ([], None),  # clean EOF after a tool call is not a successful Responses terminal event
    ([dict(type='error', message='sensitive', code='invalid_request_error')], False),
    ([dict(type='error', message='sensitive', code='server_error')], True),
    ([dict(type='response.failed', response=dict(status='failed', error={'code': 'server_error', 'message': 'sensitive'}))], True),
    ([dict(type='response.completed', response=dict(status='completed', output=[CALLS[0], CALLS[0]]))], False),
])
def test_failed_or_broken_response_cannot_dispatch_pending_calls(monkeypatch, end, transient):
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(200, text=sse([dict(type='response.output_item.done', output_index=0, item=CALLS[0]), *end]))

    transport(monkeypatch, handle)
    with pytest.raises(ProviderError) as error:
        OpenAIProvider('gpt-5.4', OPENAI).chat(TASK, TOOLS)
    assert 'sensitive' not in str(error.value)
    assert len(seen) == 1
    if transient is not None:
        assert bool(failover_reason(error.value)) is transient


def test_token_limit_never_executes_incomplete_calls_and_still_meters_reasoning(monkeypatch):
    usage = []
    transport(monkeypatch, lambda _: httpx.Response(200, text=responses_sse(
        'Черновик', USAGE, CALLS, status='incomplete')))
    provider = OpenAIProvider('gpt-5.4', OPENAI, usage_sink=lambda *args: usage.append(args))
    result = provider.chat(TASK, TOOLS)
    assert 'Черновик' in result['content'] and 'неполн' in result['content']
    assert 'tool_calls' not in result and usage == [('gpt-5.4', (68, 32, 100))]


def test_responses_too_small_budget_fails_before_network(platform, monkeypatch):
    transport(monkeypatch, lambda _: pytest.fail('A subminimum request must not be sent'))
    snapshot(platform.operations, changes={'user': estimate_tokens((TASK, [])) + 15})
    with pytest.raises(BudgetExceeded):
        make_provider('openai:gpt-4o-mini', platform.config).chat(TASK, [])
    budget = snapshot(platform.operations)['user']
    assert budget['reserved'] == budget['used'] == 0


@pytest.mark.parametrize('model', ['gpt-5-search-api', 'gpt-4o-mini-search-preview-2025-03-11'])
def test_legacy_search_models_keep_their_chat_endpoint(monkeypatch, model):
    def handle(request):
        assert request.url == OPENAI + '/chat/completions'
        assert json.loads(request.content)['messages'] == TASK
        return httpx.Response(200, text=sse([{'choices': [{'delta': {'content': 'Результаты'}}]}]))

    transport(monkeypatch, handle)
    assert OpenAIProvider(model, OPENAI).chat(TASK, [])['content'] == 'Результаты'


def test_nested_mail_analysis_does_not_consume_outer_tool_state(monkeypatch):
    requests = []

    def handle(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            return httpx.Response(200, text=responses_sse(calls=[REASONING, CALLS[0]]))
        return httpx.Response(200, text=responses_sse('OK'))

    transport(monkeypatch, handle)
    provider = OpenAIProvider('gpt-5.4', OPENAI)
    assistant = provider.chat(TASK, TOOLS)
    provider.chat([dict(role='user', content='Сводка партии')], [])
    assert REASONING['encrypted_content'] not in str(requests[1])
    followup = [*TASK, assistant, dict(role='tool', tool_call_id='call_a', content='OK')]
    provider.chat(followup, TOOLS)
    assert REASONING in requests[2]['input']
    assert not provider._response_turns['gpt-5.4']
