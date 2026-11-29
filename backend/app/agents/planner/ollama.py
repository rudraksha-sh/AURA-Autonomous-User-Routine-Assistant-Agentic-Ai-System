"""Loopback-only Ollama JSON and structured chat transport."""
import asyncio
from dataclasses import dataclass
import json
import re
from threading import BoundedSemaphore
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit

import httpx
from langchain_core.messages import BaseMessage, convert_to_openai_messages


ErrorCode = Literal["invalid_config", "unavailable", "timeout", "model_missing", "busy", "invalid_output"]
MAX_WIRE_BYTES = 262144
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}(?::[A-Za-z0-9_.-]{1,40})?")
_SLOT = BoundedSemaphore(1)


class LocalAIError(Exception):
    def __init__(self, code: ErrorCode):
        self.code = code
        super().__init__(code)


def local_origin(value: str) -> str:
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment or not parsed.port
                or any(ord(char) <= 32 or ord(char) >= 127 for char in value)):
            raise ValueError
        return f"http://{'[::1]' if parsed.hostname == '::1' else '127.0.0.1'}:{parsed.port}"
    except (TypeError, ValueError):
        raise LocalAIError("invalid_config") from None


def model_name(value):
    return (isinstance(value, str) and _MODEL.fullmatch(value) is not None
            and "cloud" not in value.casefold())


@dataclass(frozen=True)
class Completion:
    content: str
    latency_ms: int
    input_tokens: int | None
    output_tokens: int | None


def _counter(data, name):
    value = data.get(name)
    return value if type(value) is int and 0 <= value <= 100000 else None


class OllamaClient:
    def __init__(self, config):
        self.config = config
        self.origin = local_origin(config.ollama_url)
        self.model = config.ollama_model
        if not model_name(self.model):
            raise LocalAIError("invalid_config")
        if ":" not in self.model:
            self.model += ":latest"

    async def _receive(self, method, path, body, timeout):
        async with asyncio.timeout(timeout):
            async with httpx.AsyncClient(
                trust_env=False, follow_redirects=False,
                timeout=httpx.Timeout(timeout, connect=min(timeout, self.config.ollama_connect_seconds)),
                headers={"Accept-Encoding": "identity"},
            ) as client:
                async with client.stream(method, self.origin + path, json=body) as response:
                    if response.status_code == 404 and path == "/api/chat":
                        raise LocalAIError("model_missing")
                    if response.status_code != 200:
                        raise LocalAIError("unavailable")
                    if response.headers.get("Content-Encoding", "identity") != "identity":
                        raise LocalAIError("invalid_output")
                    data = bytearray()
                    async for chunk in response.aiter_raw():
                        data.extend(chunk)
                        if len(data) > MAX_WIRE_BYTES:
                            raise LocalAIError("invalid_output")
                    return data

    def _request(self, method, path, *, body=None, timeout=3):
        try:
            return asyncio.run(self._receive(method, path, body, timeout))
        except (TimeoutError, httpx.TimeoutException):
            raise LocalAIError("timeout") from None
        except httpx.HTTPError:
            raise LocalAIError("unavailable") from None

    def models(self, *, timeout=3):
        try:
            payload = json.loads(self._request("GET", "/api/tags", timeout=timeout))
            models = payload["models"]
            if not isinstance(models, list):
                raise ValueError
            return sorted({item["name"] for item in models[:256] if isinstance(item, dict)
                           and model_name(item.get("name")) and type(item.get("size")) is int and item["size"] > 0
                           and not item.get("remote_host") and not item.get("remote_model")})
        except (ValueError, TypeError, KeyError):
            raise LocalAIError("invalid_output") from None

    def complete(self, messages: list[BaseMessage], schema: dict, *, timeout=None):
        if not _SLOT.acquire(blocking=False):
            raise LocalAIError("busy")
        started = monotonic()
        try:
            limit = min(timeout or self.config.ollama_inference_seconds, self.config.ollama_inference_seconds)
            if self.model not in self.models(timeout=min(limit, 3)):
                raise LocalAIError("model_missing")
            remaining = limit - (monotonic() - started)
            if remaining <= 0:
                raise LocalAIError("timeout")
            body = {
                "model": self.model, "messages": convert_to_openai_messages(messages), "format": schema,
                "stream": self.config.ollama_stream, "keep_alive": "2m",
                "options": {"temperature": 0, "num_ctx": self.config.ollama_context_tokens,
                            "num_predict": self.config.ollama_output_tokens},
            }
            raw = self._request("POST", "/api/chat", body=body, timeout=remaining)
            frames = raw.splitlines() if body["stream"] else [raw]
            content = []
            final = {}
            for frame in frames:
                result = json.loads(frame)
                if not isinstance(result, dict) or final.get("done") or result.get("error"):
                    raise ValueError
                message = result["message"]
                text = message["content"]
                if (not isinstance(text, str) or message.get("role") != "assistant"
                        or message.get("tool_calls") or result.get("model") != self.model):
                    raise ValueError
                content.append(text)
                final = result
            if final.get("done") is not True or final.get("done_reason") == "length" or not "".join(content).strip():
                raise ValueError
            return Completion("".join(content), round((monotonic() - started) * 1000),
                              _counter(final, "prompt_eval_count"), _counter(final, "eval_count"))
        except (ValueError, TypeError, KeyError):
            raise LocalAIError("invalid_output") from None
        finally:
            _SLOT.release()
