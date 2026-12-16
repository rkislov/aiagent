import copy
import json
from uuid import uuid4

import httpx

from superagent.core.operations import token_usage
from .base import ProviderError, check_response, stream_error
from .connection import model_connection
from .openai import OpenAIProvider


class OllamaProvider(OpenAIProvider):
    def _stream(self, messages, tools, max_output=None):
        messages = copy.deepcopy(messages)
        for message in messages:
            message["content"] = message.get("content") or ""
            if isinstance(message["content"], list):
                parts = message["content"]
                message["content"] = "\n".join(p["text"] for p in parts if p["type"] == "text")
                message["images"] = [p["image_url"]["url"].split(",", 1)[1] for p in parts if p["type"] == "image_url"]
            for call in message.get("tool_calls", []):
                if isinstance(call["function"]["arguments"], str):
                    call["function"]["arguments"] = json.loads(call["function"]["arguments"])
        content, calls, counts = "", [], None
        truncated = False
        try:
            with model_connection(self.timeout, verify_tls=self.verify_tls) as client:
                body = {"model": self.model, "messages": messages, "stream": True}
                if max_output:
                    body["options"] = {"num_predict": max_output}
                if self.reasoning is not None:
                    body["think"] = self.reasoning
                if tools:
                    body["tools"] = tools
                with client.stream("POST", f"{self.base_url}/api/chat", json=body) as response:
                    check_response(response)
                    for line in response.iter_lines():
                        if not line:
                            continue
                        data = json.loads(line)
                        if data.get("error"):
                            raise stream_error("Ollama reported a streaming error", data["error"])
                        if data.get("done"):
                            truncated = data.get("done_reason") == "length"
                            counts = token_usage({"input_tokens": data.get("prompt_eval_count"),
                                                  "output_tokens": data.get("eval_count")})
                        message = data.get("message", {})
                        if message.get("content"):
                            content += message["content"]
                            yield {"type": "delta", "text": message["content"]}
                        for item in message.get("tool_calls", []):
                            fn = item["function"]
                            calls.append({"id": f"call_{uuid4().hex}", "type": "function", "function": {
                                "name": fn["name"], "arguments": json.dumps(fn["arguments"]) if isinstance(fn["arguments"], dict) else fn["arguments"]}})
        except httpx.HTTPError as exc:
            raise ProviderError("Cannot reach Ollama; check that the server is running and the model is installed") from exc
        yield {"type": "usage", "counts": counts}
        if not content and not calls:
            raise ProviderError("Ollama returned an empty response")
        message = {"role": "assistant", "content": content or None}
        if calls:
            message["tool_calls"] = calls
        event = {"type": "message", "message": message}
        if max_output and truncated:
            event["truncated"] = True
        yield event
