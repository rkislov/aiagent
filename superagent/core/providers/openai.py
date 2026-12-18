from __future__ import annotations

import json
import time
from codecs import BOM_UTF8
from contextlib import closing
from itertools import chain
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from superagent.core import model_health
from superagent.core.budgets import estimate_tokens, model_call
from superagent.core.model_calls import completed_message
from superagent.core.operations import capture_usage, token_usage
from .base import TRANSIENT_STATUSES, ProviderError, check_response, retry_same_model, stream_error, stream_with_usage
from .connection import check_stream_cancelled, model_connection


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

    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        with closing(self.stream(messages, tools)) as events:
            result = next(event for event in events if event["type"] == "message")
            return completed_message(result)

    def stream(self, messages: list[dict], tools: list[dict]):
        if self.check_policy:
            self.check_policy()
        with model_call(self.budget_operations, (messages, tools), output_limit=self.output_limit,
                        rates=self.rates) as ticket:
            yield from self._metered(messages, tools, ticket)

    def _metered(self, messages, tools, ticket):
        recorded = False
        counts = None
        output_bytes = 0
        started = time.monotonic()
        try:
            with closing(self._stream(messages, tools, ticket.max_output if ticket else None)) as events:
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
                        recorded = True
                        model_health.record(self.health, (time.monotonic() - started) * 1000, counts, self.rates)
                        capture_usage(self.usage_sink, self.model_ref, counts)
                    paused = time.monotonic()
                    yield event
                    # Ignore time spent delivering deltas to a slow client.
                    started += time.monotonic() - paused
        except Exception as exc:
            if ticket and isinstance(exc, ProviderError) and exc.status and not output_bytes:
                ticket.rejected = True
            if not recorded:
                model_health.record(self.health, (time.monotonic() - started) * 1000, counts, self.rates, exc)
            raise
        finally:
            if not recorded:
                capture_usage(self.usage_sink, self.model_ref, counts)

    def _stream(self, messages: list[dict], tools: list[dict], max_output=None):
        body = {"model": self.model, "messages": messages, "stream": True}
        if max_output:
            key = 'max_completion_tokens' if urlsplit(self.base_url).hostname == 'api.openai.com' else 'max_tokens'
            body[key] = max_output
        if self.reasoning is not None:
            body["reasoning_effort"] = "medium" if self.reasoning else "none"
        hostname = urlsplit(self.base_url).hostname
        if hostname == 'api.deepseek.com':
            # Tool turns use the non-thinking mode; no hidden reasoning needs replaying.
            body['thinking'] = {'type': 'disabled'}
        if tools:
            body["tools"] = tools
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        url = f"{self.base_url}/chat/completions"
        # chat-latest can fail when opening the stream while its JSON response still works.
        use_json_on_500 = retry_same_model() and hostname == "api.openai.com" and self.model == "chat-latest"
        retry_statuses = TRANSIENT_STATUSES - {500} if use_json_on_500 else TRANSIENT_STATUSES
        content, calls, counts = "", {}, None
        truncated = False
        try:
            with model_connection(self.timeout, verify_tls=self.verify_tls) as client:
                try:
                    with stream_with_usage(client, url, body=body, headers=headers, retry_statuses=retry_statuses,
                                           include_usage=self.usage_sink is not None) as response:
                        for data in _sse_events(response):
                            if "error" in data:
                                raise stream_error("Provider reported a streaming error", data["error"])
                            counts = token_usage(data.get("usage")) or counts
                            for choice in data.get("choices", [])[:1]:
                                truncated |= choice.get("finish_reason") == "length"
                                delta = choice.get("delta", {})
                                if delta.get("content"):
                                    content += delta["content"]
                                    yield {"type": "delta", "text": delta["content"]}
                                for part in delta.get("tool_calls", []):
                                    call = calls.setdefault(part["index"], {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                                    call["id"] += part.get("id", "")
                                    for field in ("name", "arguments"):
                                        call["function"][field] += part.get("function", {}).get(field, "")
                except ProviderError as exc:
                    if not use_json_on_500 or exc.status != 500:
                        raise
                    response = client.post(url, json={**body, "stream": False}, headers=headers)
                    check_response(response)
                    try:
                        data = response.json()
                        counts = token_usage(data.get("usage"))
                        truncated = data["choices"][0].get("finish_reason") == "length"
                        result = data["choices"][0]["message"]
                        content = result.get("content") or ""
                        for index, call in enumerate(result.get("tool_calls") or []):
                            calls[index] = {
                                "id": call.get("id"),
                                "type": "function",
                                "function": {key: call["function"][key] for key in ("name", "arguments")},
                            }
                    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as invalid:
                        raise ProviderError("Model returned an invalid response") from invalid
                    if content:
                        yield {"type": "delta", "text": content}
        except httpx.HTTPError as exc:
            raise ProviderError("Could not reach model API or streaming request timed out") from exc
        yield {"type": "usage", "counts": counts}
        for call in calls.values():
            call["id"] = call["id"] or f"call_{uuid4().hex}"
        message = {"role": "assistant", "content": content or None}
        if calls:
            message["tool_calls"] = [calls[key] for key in sorted(calls)]
        if not content and not calls:
            raise ProviderError("Model returned an empty response")
        event = {"type": "message", "message": message}
        if max_output and truncated:
            event["truncated"] = True
        yield event
