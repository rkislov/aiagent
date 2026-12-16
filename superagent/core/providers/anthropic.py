import json
from uuid import uuid4

import httpx

from superagent.core.operations import token_count, token_usage
from .base import ProviderError, stream_error, stream_model_response
from .connection import model_connection
from .openai import OpenAIProvider


def anthropic_messages(messages):
    result = []
    for message in messages:
        if message["role"] == "system":
            continue
        if message["role"] == "tool":
            role = "user"
            blocks = [{"type": "tool_result", "tool_use_id": message["tool_call_id"], "content": message["content"]}]
        else:
            role = message["role"]
            blocks = [{"type": "text", "text": message["content"]}] if message.get("content") else []
            if isinstance(message.get("content"), list):
                blocks = []
                for part in message["content"]:
                    if part["type"] == "text":
                        blocks.append(part)
                    elif part["type"] == "image_url":
                        header, data = part["image_url"]["url"].split(",", 1)
                        blocks.append({"type": "image", "source": {"type": "base64", "media_type": header[5:].split(";")[0], "data": data}})
            for call in message.get("tool_calls", []):
                blocks.append({"type": "tool_use", "id": call["id"], "name": call["function"]["name"], "input": json.loads(call["function"]["arguments"])})
        if result and result[-1]["role"] == role:
            result[-1]["content"].extend(blocks)
        else:
            result.append({"role": role, "content": blocks})
    return result


class AnthropicProvider(OpenAIProvider):
    def _stream(self, messages, tools, max_output=None):
        if not self.api_key:
            raise ProviderError("Set ANTHROPIC_API_KEY or configure an API key")
        body = {"model": self.model, "max_tokens": max_output or 4096, "stream": True,
                "system": "\n".join(m["content"] for m in messages if m["role"] == "system"),
                "messages": anthropic_messages(messages)}
        if tools:
            body["tools"] = [{"name": t["function"]["name"], "description": t["function"]["description"], "input_schema": t["function"]["parameters"]} for t in tools]
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}
        content, calls, usage = "", {}, {}
        finished = False
        truncated = False
        try:
            with model_connection(self.timeout, verify_tls=self.verify_tls) as client:
                with stream_model_response(client, f"{self.base_url}/v1/messages", body=body, headers=headers) as response:
                    for line in response.iter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = json.loads(line[5:])
                        if data["type"] == "error":
                            raise stream_error("Anthropic reported a streaming error", data.get("error"))
                        if data["type"] == "message_start":
                            usage.update(data["message"].get("usage") or {})
                        elif data["type"] == "message_delta":
                            truncated = (data.get("delta") or {}).get("stop_reason") == "max_tokens"
                            usage.update(data.get("usage") or {})
                        elif data["type"] == "message_stop":
                            finished = True
                            break
                        if data["type"] == "content_block_start" and data["content_block"]["type"] == "tool_use":
                            block = data["content_block"]
                            calls[data["index"]] = {"id": block.get("id") or f"call_{uuid4().hex}", "type": "function", "function": {"name": block["name"], "arguments": ""}}
                        if data["type"] == "content_block_delta":
                            delta = data["delta"]
                            if delta["type"] == "text_delta":
                                content += delta["text"]
                                yield {"type": "delta", "text": delta["text"]}
                            elif delta["type"] == "input_json_delta":
                                calls[data["index"]]["function"]["arguments"] += delta["partial_json"]
        except httpx.HTTPError as exc:
            raise ProviderError("Cannot reach Anthropic API or request timed out") from exc
        incoming = token_count(usage.get("input_tokens"))
        if incoming is not None:
            usage["input_tokens"] = incoming + sum(token_count(usage.get(field)) or 0
                                                   for field in ("cache_creation_input_tokens", "cache_read_input_tokens"))
        yield {"type": "usage", "counts": token_usage(usage) if finished else None}
        message = {"role": "assistant", "content": content or None}
        if calls:
            for call in calls.values():
                call["function"]["arguments"] = call["function"]["arguments"] or "{}"
            message["tool_calls"] = list(calls.values())
        if not content and not calls:
            raise ProviderError("Anthropic returned an empty response")
        event = {"type": "message", "message": message}
        if max_output and truncated:
            event["truncated"] = True
        yield event
