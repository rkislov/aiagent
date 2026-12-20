"""DeepSeek Chat Completions state, limited to a single provider and tool chain."""

from copy import deepcopy

from .base import ProviderError
from .capabilities import resolve_reasoning


class DeepSeekTurn:
    def __init__(self, model, choice, messages, tools, turns):
        effort = resolve_reasoning(model, choice, messages)
        enabled = effort not in (None, 'none')
        self.options = {'thinking': {'type': 'enabled' if enabled else 'disabled'}}
        if enabled:
            self.options['reasoning_effort'] = effort
        self.reasoning_bytes = 0
        self.messages = messages
        self.turns = turns
        self.chunks = [] if enabled and tools else None
        self.replayed = []
        if self.chunks is None:
            return

        # DeepSeek requires reasoning_content on assistant messages when tools
        # are supplied. For prior history or synthetic calls we have no state.
        # Copy into the outgoing payload only, before reserving its token budget.
        last_user = max((i for i, msg in enumerate(messages) if msg['role'] == 'user'), default=-1)
        self.task = messages[last_user] if last_user >= 0 else None
        self.messages = list(messages)
        for i, msg in enumerate(messages):
            if msg['role'] != 'assistant':
                continue
            state = ''
            if i > last_user and (calls := msg.get('tool_calls')):
                key = calls[0]['id']
                saved = turns.get(key)
                if saved and saved[0] == self.task and saved[1] == msg:
                    state = saved[2]
                    self.replayed.append(key)
            self.messages[i] = {**msg, 'reasoning_content': state}

    def consume(self, chunk):
        if not isinstance(chunk, str):
            raise ProviderError('Модель вернула некорректный ответ.')
        self.reasoning_bytes += len(chunk.encode())
        if self.chunks is not None:
            self.chunks.append(chunk)

    def finish(self, message):
        if self.chunks is None:
            return
        if calls := message.get('tool_calls'):
            self.turns[calls[0]['id']] = (self.task, deepcopy(message), ''.join(self.chunks))
        else:
            # Nested requests may share this adapter with a pending outer call.
            for key in self.replayed:
                self.turns.pop(key, None)
