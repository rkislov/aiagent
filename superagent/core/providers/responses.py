"""Translate agent messages to stateless OpenAI Responses items and back."""

from __future__ import annotations

from copy import deepcopy

from superagent.core.operations import token_usage

from .base import ProviderError, stream_error


_INVALID = 'Модель вернула некорректный ответ.'
_STREAM_ERROR = 'Сервис модели прервал формирование ответа.'


def _content(parts):
    if isinstance(parts, str):
        return parts
    result = []
    for part in parts:
        if part['type'] == 'text':
            result.append({'type': 'input_text', 'text': part['text']})
        elif part['type'] == 'image_url':
            image = part['image_url']
            result.append({'type': 'input_image', 'image_url': image['url'], 'detail': image.get('detail', 'auto')})
        else:
            raise ProviderError('Модель не поддерживает этот тип вложения.')
    return result


def _input(messages, turns):
    # Replay native output (including phase and encrypted reasoning) only inside
    # the current turn. No provider-only fields enter public messages or storage.
    last_user = max((i for i, msg in enumerate(messages) if msg['role'] == 'user'), default=-1)
    for index, msg in enumerate(messages):
        role = msg['role']
        content = msg.get('content')
        if role == 'tool':
            yield {'type': 'function_call_output', 'call_id': msg['tool_call_id'], 'output': content}
            continue
        calls = msg.get('tool_calls') or []
        if calls and index > last_user:
            saved = turns.get(calls[0]['id'])
            if saved and saved[0] == msg:
                yield from saved[1]
                continue
        if content is not None and (content or not calls):
            yield {'role': role, 'content': _content(content)}
        for call in calls:
            fn = call['function']
            yield {'type': 'function_call', 'call_id': call['id'],
                   'name': fn['name'], 'arguments': fn['arguments']}


def request(model, messages, tools, max_output, effort, turns):
    body = {'model': model, 'input': list(_input(messages, turns)), 'store': False, 'stream': True}
    if max_output:
        body['max_output_tokens'] = max_output
    if effort:
        body['reasoning'] = {'effort': effort}
    if tools:
        # Keep optional arguments optional as they are in the agent schemas.
        body['tools'] = [{'type': 'function', 'strict': False, **tool['function']} for tool in tools]
        if model.startswith(('gpt-5', 'gpt-6', 'o1', 'o3', 'o4')):
            body['include'] = ['reasoning.encrypted_content']
    return body


def _message(output, truncated):
    text, calls, seen = [], [], set()
    for item in output:
        if not isinstance(item, dict):
            raise ProviderError(_INVALID)
        if item.get('type') == 'message':
            if not isinstance(item.get('content'), list):
                raise ProviderError(_INVALID)
            for part in item['content']:
                if not isinstance(part, dict):
                    raise ProviderError(_INVALID)
                if part.get('type') in ('output_text', 'refusal'):
                    value = part.get('text') if part['type'] == 'output_text' else part.get('refusal')
                    if not isinstance(value, str):
                        raise ProviderError(_INVALID)
                    text.append(value)
        elif item.get('type') == 'function_call' and not truncated:
            call_id, name, args = item.get('call_id'), item.get('name'), item.get('arguments')
            if (not all(isinstance(s, str) and s for s in (call_id, name, args)) or call_id in seen
                    or item.get('status') not in (None, 'completed')):
                raise ProviderError(_INVALID)
            seen.add(call_id)
            calls.append({'id': call_id, 'type': 'function', 'function': {'name': name, 'arguments': args}})
    message = {'role': 'assistant', 'content': ''.join(text) or None}
    if calls:
        message['tool_calls'] = calls
    return message


def events(packets, turns, inputs):
    # Text deltas are provisional. Never dispatch even a finished function
    # until the *whole* response succeeds, including all parallel calls.
    done, chunks = {}, []
    for packet in packets:
        kind = packet.get('type')
        if kind == 'error' or packet.get('error'):
            # The top-level type is the event name, not the error category.
            raise stream_error(_STREAM_ERROR, packet.get('error') or {'code': packet.get('code')})
        if kind in ('response.output_text.delta', 'response.refusal.delta'):
            delta = packet.get('delta')
            if not isinstance(delta, str):
                raise ProviderError(_INVALID)
            if delta:
                chunks.append(delta)
                yield {'type': 'delta', 'text': delta}
        elif kind == 'response.output_item.done':
            index = packet.get('output_index')
            if type(index) is not int or index < 0:
                raise ProviderError(_INVALID)
            done[index] = packet.get('item')
        elif kind in ('response.completed', 'response.incomplete', 'response.failed', 'response.cancelled'):
            response = packet.get('response')
            if not isinstance(response, dict):
                raise ProviderError(_INVALID)
            yield {'type': 'usage', 'counts': token_usage(response.get('usage'))}
            status = response.get('status', kind.removeprefix('response.'))
            if response.get('error') or kind == 'response.failed' or status == 'failed':
                raise stream_error(_STREAM_ERROR, response.get('error'))
            truncated = status == 'incomplete' or kind == 'response.incomplete'
            if truncated:
                details = response.get('incomplete_details')
                if not isinstance(details, dict) or details.get('reason') != 'max_output_tokens':
                    raise ProviderError('Модель прервала ответ до завершения.')
            elif kind != 'response.completed' or status != 'completed':
                raise ProviderError(_STREAM_ERROR)
            output = response.get('output', [done[i] for i in sorted(done)])
            if not isinstance(output, list):
                raise ProviderError(_INVALID)
            message = _message(output, truncated)
            streamed = ''.join(chunks)
            content = message['content'] or streamed
            if content and content.startswith(streamed) and len(content) > len(streamed):
                yield {'type': 'delta', 'text': content[len(streamed):]}
            message['content'] = content or None
            if calls := message.get('tool_calls'):
                turns[calls[0]['id']] = (deepcopy(message), output)
            else:
                # Only release the chain that just completed. An inner call
                # (e.g. analyzing a mail batch) can share the outer adapter.
                for item in inputs:
                    if item.get('type') == 'function_call':
                        turns.pop(item['call_id'], None)
                if not content and not truncated:
                    raise ProviderError('Модель вернула пустой ответ.')
            event = {'type': 'message', 'message': message}
            if truncated:
                event['truncated'] = True
            yield event
            return
    raise ProviderError('Поток ответа модели оборван до завершения.')
