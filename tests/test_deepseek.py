"""DeepSeek Chat Completions requests and private tool state, using a mock transport."""
import json

import httpx
import pytest

from superagent.core.budgets import BudgetExceeded, estimate_tokens, snapshot
from superagent.core.providers.openai import OpenAIProvider
from test_providers import sse, transport

BASE = 'https://api.deepseek.com'
TASK = [{'role': 'user', 'content': 'Сверь два документа'}]
TOOLS = [dict(type='function', function=dict(name='schedule_list', parameters={'type': 'object'}))]


def response(*deltas, finish='stop'):
    events = [{'choices': [{'delta': delta}]} for delta in deltas]
    events.append({'choices': [{'delta': {}, 'finish_reason': finish}]})
    events.append({'choices': [], 'usage': dict(prompt_tokens=27, completion_tokens=13,
                                                completion_tokens_details={'reasoning_tokens': 8}, total_tokens=40)})
    return httpx.Response(200, text=sse(events))


def tool_response(number):
    head = dict(index=0, type='function', id=f'call_{number}', function=dict(name='schedule_list', arguments='{'))
    tail = dict(index=0, function=dict(arguments='}'))
    return response(dict(reasoning_content='private-'), dict(reasoning_content=f'state-{number}'),
                    dict(tool_calls=[head]), dict(tool_calls=[tail]), finish='tool_calls')


@pytest.mark.parametrize('model,base', [
    ('deepseek-flash', BASE), ('deepseek-v4-pro', BASE + '/v1'),
    ('deepseek-v4-flash', BASE), ('deepseek-v4-flash-vision-exp', BASE + '/v1'),
])
@pytest.mark.parametrize('choice,task,effort', [
    (None, 'Привет', None), (False, 'Привет', None), (True, 'Привет', 'high'),
    ('none', 'Проверь договор', None), ('low', 'Привет', 'low'),
    ('high', 'Привет', 'high'), ('max', 'Привет', 'max'),
    ('auto', 'Привет', None), ('auto', 'Напиши письмо', 'low'), ('auto', 'Проверь договор', 'high'),
])
def test_effort_on_chat_completions(monkeypatch, model, base, choice, task, effort):
    def handle(request):
        assert request.url == base + '/chat/completions'
        body = json.loads(request.content)
        assert body['model'] == model and body['tools'] == TOOLS
        assert body['thinking'] == {'type': 'enabled' if effort else 'disabled'}
        if effort:
            assert body['reasoning_effort'] == effort
        else:
            assert 'reasoning_effort' not in body
        return response(dict(content='OK'))

    transport(monkeypatch, handle)
    provider = OpenAIProvider(model, base)
    provider.reasoning = choice
    assert provider.chat([dict(role='user', content=task)], TOOLS)['content'] == 'OK'


def test_private_state_is_replayed_only_to_the_same_provider_during_a_tool_chain(monkeypatch):
    requests, usage = [], []

    def handle(request):
        body = json.loads(request.content)
        requests.append(body)
        if request.url.host != 'api.deepseek.com':
            assert 'thinking' not in body
        elif len(requests) <= 2:
            return tool_response(len(requests))
        return response(dict(reasoning_content='private-final'), dict(content='Готово'))

    transport(monkeypatch, handle)
    provider = OpenAIProvider('deepseek-flash', BASE, usage_sink=lambda *args: usage.append(args))
    provider.reasoning = 'low'
    messages = [*TASK]
    for number in (1, 2):
        events = list(provider.stream(messages, TOOLS))
        assert 'private-' not in str(events) and 'reasoning_content' not in str(events)
        assistant = events[-1]['message']
        call, = assistant['tool_calls']
        assert call['function'] == dict(name='schedule_list', arguments='{}')
        messages.extend([assistant, dict(role='tool', tool_call_id=call['id'], content='[]')])

    # A nested task with matching call IDs must not see or consume this chain.
    other_task = [dict(role='user', content='Сводка писем'), *messages[1:]]
    for history, tools in ((other_task, TOOLS), (messages, [])):
        provider.chat(history, tools)
        assert 'private-' not in str(requests[-1])

    for host in (BASE, 'https://api.deepseek.com.proxy.invalid/v1'):
        other = OpenAIProvider('deepseek-flash', host)
        if host == BASE:
            other.reasoning = 'low'
        other.chat(messages, TOOLS)
        assert 'private-' not in str(requests[-1])

    result = list(provider.stream(messages, TOOLS))
    assert result == [dict(type='delta', text='Готово'),
                      dict(type='message', message=dict(role='assistant', content='Готово'))]
    assert 'reasoning_content' not in str(messages)
    replay = requests[-1]['messages']
    assert requests[1]['messages'][1]['reasoning_content'] == 'private-state-1'
    assert [m.get('reasoning_content') for m in replay if m['role'] == 'assistant'] == [
        'private-state-1', 'private-state-2']
    assert usage == [('deepseek-flash', (27, 13, 40))] * 5
    provider.chat([*messages, result[-1]['message'], dict(role='user', content='Следующая задача')], TOOLS)
    assert 'private-' not in str(requests[-1])


def test_agent_keeps_reasoning_out_of_events_history_and_audit(platform, monkeypatch):
    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        return tool_response(1) if len(requests) == 1 else response(dict(content='Готово'))

    transport(monkeypatch, handle)
    provider = OpenAIProvider('deepseek-flash', BASE)
    provider.reasoning = 'high'
    events = list(platform.runner.run_conversation('Покажи расписание', 'deepseek:deepseek-flash',
                                                  provider=provider, session_id='ds'))
    assert [event['status'] for event in events if event['type'] == 'skill_result'] == ['ok']
    assert events[-1]['content'] == 'Готово'
    assert requests[1]['messages'][-2]['reasoning_content'] == 'private-state-1'
    history = platform.runner.conversation_memory().load('ds')
    assert any(msg.get('tool_call_id') == 'call_1' for msg in history)
    assert 'private-state-' not in str((history, events, platform.audit.query()))


def test_missing_usage_still_counts_hidden_output_and_replay_against_budget(platform, monkeypatch):
    private = 'abc' * 300
    call = dict(index=0, type='function', id='call_1', function=dict(name='schedule_list', arguments='{}'))
    packet = dict(choices=[dict(delta=dict(reasoning_content=private, tool_calls=[call]), finish_reason='tool_calls')])
    transport(monkeypatch, lambda _: httpx.Response(200, text=sse([packet])))
    provider = OpenAIProvider('deepseek-flash', BASE, budget_operations=platform.operations)
    provider.reasoning = 'high'
    assistant = provider.chat(TASK, TOOLS)
    used = snapshot(platform.operations)['user']['used']
    assert used >= estimate_tokens((TASK, TOOLS)) + 300
    messages = [*TASK, assistant, dict(role='tool', tool_call_id='call_1', content='[]')]
    # Enough for public messages, insufficient once the replay is included.
    snapshot(platform.operations, changes={'user': used + estimate_tokens((messages, TOOLS)) + 100})
    with pytest.raises(BudgetExceeded):
        provider.chat(messages, TOOLS)


def test_output_limit_does_not_dispatch_a_partial_call(monkeypatch):
    call = dict(index=0, type='function', id='call_1', function=dict(name='schedule_list', arguments='{'))
    transport(monkeypatch, lambda _: response(dict(reasoning_content='private'), dict(tool_calls=[call]), finish='length'))
    provider = OpenAIProvider('deepseek-v4-pro', BASE)
    provider.reasoning = 'max'
    with pytest.raises(BudgetExceeded):
        provider.chat(TASK, TOOLS)
