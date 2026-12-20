from __future__ import annotations

import json
import re
import time
from codecs import BOM_UTF8
from contextlib import closing
from itertools import chain
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from superagent.core import model_health
from superagent.core.budgets import BudgetExceeded, estimate_tokens, model_call
from superagent.core.model_calls import completed_message
from superagent.core.operations import capture_usage, token_usage
from . import responses
from .base import (TRANSIENT_STATUSES, ProviderError, check_response, retry_same_model, stream_error,
                   stream_model_response, stream_with_usage)
from .connection import check_stream_cancelled, model_connection
from .deepseek import DeepSeekTurn


# These web-search models have a dedicated Chat Completions integration.
_SEARCH_MODEL = re.compile(r'(?:gpt-5-search-api|gpt-4o(?:-mini)?-search-preview)(?:-\d{4}-\d{2}-\d{2})?')
_MAX_EVENT_BYTES = 8 * 1024 * 1024  # One SSE event, not the entire reply.
_INVALID_EVENT = 'Не удалось прочитать фрагмент ответа модели. Поток данных повреждён или оборван.'


def _sse_lines(chunks):
    # HTTPX iter_lines() splits on Unicode separators (including U+2028) even
    # inside JSON strings. bytes.splitlines only recognises CR, LF and CRLF.
    pending = bytearray()
    trailing_cr = False
    first = True
    for chunk in chunks:
        if not chunk:
            continue
        if trailing_cr:
            chunk = chunk.removeprefix(b'\n')
        trailing_cr = chunk.endswith(b'\r')
        for part in chunk.splitlines(keepends=True):
            check_stream_cancelled()
            if len(pending) + len(part) > _MAX_EVENT_BYTES:
                raise ProviderError('Слишком большой фрагмент ответа модели.')
            pending.extend(part)
            if part.endswith((b'\r', b'\n')):
                line = bytes(pending).rstrip(b'\r\n')
                pending.clear()
                yield line.removeprefix(BOM_UTF8) if first else line
                first = False
    if pending:
        yield bytes(pending).removeprefix(BOM_UTF8) if first else bytes(pending)


def _sse_events(response):
    pending = bytearray()
    for line in chain(_sse_lines(response.iter_bytes()), (b'',)):
        if line.startswith(b'data:'):
            value = line[5:].removeprefix(b' ')
            if pending:
                if len(pending) + len(value) + 1 > _MAX_EVENT_BYTES:
                    raise ProviderError('Слишком большой фрагмент ответа модели.')
                pending.extend(b'\n')
                pending.extend(value)
                continue
            if value.strip(b' \t') == b'[DONE]':
                return
        elif not line and pending:
            value = pending
        else:
            continue
        # Some compatible endpoints omit blank lines between complete packets.
        # Only wait for further data fields if the first line needs continuation.
        try:
            data = json.loads(value.decode('utf-8'))
        except (ValueError, RecursionError):
            if line:
                pending.extend(value)
                continue
            raise ProviderError(_INVALID_EVENT) from None
        if not isinstance(data, dict):
            raise ProviderError(_INVALID_EVENT)
        pending.clear()
        yield data


class OpenAIProvider:
    reasoning = None
    output_limit = None
    check_policy = None

    def __init__(self, model: str, base_url: str, api_key: str = "", timeout: float = 120, *,
                 usage_sink=None, model_ref=None, verify_tls=True, budget_operations=None,
                 rates=None, health=None):
        self.budget_operations = budget_operations
        self.rates, self.health = rates, health
        self.model, self.base_url, self.api_key, self.timeout = model, base_url.rstrip("/"), api_key, timeout
        self.usage_sink, self.model_ref = usage_sink, model_ref or model
        self.verify_tls = verify_tls
        self._response_turns = {}
        self._deepseek_turns = {}

    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        with closing(self.stream(messages, tools)) as events:
            result = next(event for event in events if event["type"] == "message")
            return completed_message(result)

    def stream(self, messages: list[dict], tools: list[dict]):
        if self.check_policy:
            self.check_policy()
        deepseek = None
        # Anthropic and Ollama share the metering code but use different wire formats.
        if type(self) is OpenAIProvider and urlsplit(self.base_url).hostname == 'api.deepseek.com':
            deepseek = DeepSeekTurn(self.model, self.reasoning, messages, tools,
                                    self._deepseek_turns.setdefault(self.model, {}))
            messages = deepseek.messages
        with model_call(self.budget_operations, (messages, tools), output_limit=self.output_limit,
                        rates=self.rates) as ticket:
            limit = ticket.max_output if ticket else self.output_limit
            source = (self._stream(messages, tools, limit, deepseek=deepseek) if deepseek
                      else self._stream(messages, tools, limit))
            yield from self._metered(source, ticket, deepseek)

    def _metered(self, source, ticket, deepseek):
        recorded = False
        counts = None
        output_bytes = 0
        started = time.monotonic()
        try:
            with closing(source) as events:
                for event in events:
                    if event["type"] == "usage":
                        counts = event["counts"]
                        continue
                    if ticket and event["type"] == "delta":
                        output_bytes += len(event["text"].encode())
                        ticket.output = (output_bytes + 2) // 3
                    if event["type"] == "message":
                        if ticket and counts is None:
                            ticket.output = estimate_tokens(event["message"])
                            if deepseek:
                                ticket.output += (deepseek.reasoning_bytes + 2) // 3
                        recorded = True
                        model_health.record(self.health, (time.monotonic() - started) * 1000, counts, self.rates)
                        capture_usage(self.usage_sink, self.model_ref, counts)
                    paused = time.monotonic()
                    yield event
                    # Ignore time spent delivering deltas to a slow client.
                    started += time.monotonic() - paused
        except Exception as exc:
            if (ticket and not output_bytes and isinstance(exc, ProviderError)
                    and (exc.status or isinstance(exc, BudgetExceeded))):
                ticket.rejected = True
            if not recorded:
                model_health.record(self.health, (time.monotonic() - started) * 1000, counts, self.rates, exc)
            raise
        finally:
            if not recorded:
                if ticket and deepseek and counts is None:
                    ticket.output += (deepseek.reasoning_bytes + 2) // 3
                capture_usage(self.usage_sink, self.model_ref, counts)

    def _stream(self, messages: list[dict], tools: list[dict], max_output=None, *, deepseek=None):
        hostname = urlsplit(self.base_url).hostname
        if hostname == 'api.openai.com' and not _SEARCH_MODEL.fullmatch(self.model):
            yield from self._responses(messages, tools, max_output)
            return
        body = {"model": self.model, "messages": messages, "stream": True}
        if max_output:
            key = 'max_completion_tokens' if hostname == 'api.openai.com' else 'max_tokens'
            body[key] = max_output
        if deepseek:
            body.update(deepseek.options)
        elif self.reasoning is not None:
            body["reasoning_effort"] = "medium" if self.reasoning else "none"
        if tools:
            body["tools"] = tools
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        url = f"{self.base_url}/chat/completions"
        content, calls, counts = "", {}, None
        truncated = False
        try:
            with model_connection(self.timeout, verify_tls=self.verify_tls) as client:
                with stream_with_usage(client, url, body=body, headers=headers, retry_statuses=TRANSIENT_STATUSES,
                                       include_usage=self.usage_sink is not None) as response:
                    for data in _sse_events(response):
                        if "error" in data:
                            raise stream_error("Provider reported a streaming error", data["error"])
                        counts = token_usage(data.get("usage")) or counts
                        for choice in data.get("choices", [])[:1]:
                            truncated |= choice.get("finish_reason") == "length"
                            delta = choice.get("delta", {})
                            if deepseek and delta.get('reasoning_content'):
                                deepseek.consume(delta['reasoning_content'])
                            if delta.get("content"):
                                content += delta["content"]
                                yield {"type": "delta", "text": delta["content"]}
                            for part in delta.get("tool_calls") or []:
                                call = calls.setdefault(part["index"], {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                                call["id"] += part.get("id") or ""
                                for field in ("name", "arguments"):
                                    call["function"][field] += (part.get("function") or {}).get(field) or ""
        except httpx.HTTPError as exc:
            raise ProviderError("Could not reach model API or streaming request timed out") from exc
        yield {"type": "usage", "counts": counts}
        if deepseek and truncated:
            # A reasoning-only reply can exhaust the output budget before any
            # public text arrives. Never dispatch a partial function call.
            calls.clear()
        for call in calls.values():
            call["id"] = call["id"] or f"call_{uuid4().hex}"
        message = {"role": "assistant", "content": content or None}
        if calls:
            message["tool_calls"] = [calls[key] for key in sorted(calls)]
        if deepseek:
            deepseek.finish(message)
        if not content and not calls and not (deepseek and truncated):
            raise ProviderError("Model returned an empty response")
        event = {"type": "message", "message": message}
        if (max_output or deepseek) and truncated:
            event["truncated"] = True
        yield event

    def _responses(self, messages, tools, max_output):
        from .capabilities import resolve_reasoning

        if max_output is not None and max_output < 16:
            raise BudgetExceeded('Для ответа OpenAI нужно не менее 16 выходных токенов. Проверьте лимиты.')
        effort = resolve_reasoning(self.model, self.reasoning, messages)
        turns = self._response_turns.setdefault(self.model, {})
        body = responses.request(self.model, messages, tools, max_output, effort, turns)
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        url = f"{self.base_url}/responses"
        # Preserve the non-streaming retry for chat-latest, only if the
        # streaming request was rejected before a single event was read.
        fallback = self.model == 'chat-latest' and retry_same_model()
        retry_statuses = TRANSIENT_STATUSES - {500} if fallback else TRANSIENT_STATUSES
        try:
            with model_connection(self.timeout, verify_tls=self.verify_tls) as client:
                try:
                    with stream_model_response(client, url, body=body, headers=headers,
                                               retry_statuses=retry_statuses) as response:
                        yield from responses.events(_sse_events(response), turns, body['input'])
                except ProviderError as exc:
                    if not fallback or exc.status != 500:
                        raise
                    response = client.post(url, json={**body, 'stream': False}, headers=headers)
                    check_response(response)
                    try:
                        data = response.json()
                    except (ValueError, RecursionError):
                        raise ProviderError('Модель вернула некорректный ответ.') from None
                    yield from responses.events([{'type': 'response.completed', 'response': data}], turns, body['input'])
        except httpx.HTTPError as exc:
            raise ProviderError("Could not reach model API or streaming request timed out") from exc
