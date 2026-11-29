"""Ollama wire-format and loopback controls. No network calls."""
import json

import httpx
from langchain_core.messages import HumanMessage
import pytest

from app.agents.planner import ollama
from app.core.config import settings


@pytest.mark.parametrize("url", ["http://localhost:11434", "http://127.0.0.1:9000/", "http://[::1]:11434"])
def test_loopback_origin(url):
    assert "localhost" not in ollama.local_origin(url)


@pytest.mark.parametrize("url", [
    "https://localhost:11434", "http://192.168.1.5:11434", "http://127.0.0.1.evil.test:80",
    "http://a@127.0.0.1:11434", "http://127.0.0.1:11434/api", "http://127.0.0.1:11434/?x=1",
])
def test_nonlocal_or_nonorigin_urls_rejected(url):
    with pytest.raises(ollama.LocalAIError, match="invalid_config"):
        ollama.local_origin(url)


@pytest.mark.parametrize("stream", [False, True])
def test_local_chat_structure_and_catalog(monkeypatch, stream):
    monkeypatch.setattr(settings, "ollama_stream", stream)
    seen = []

    def serve(request):
        seen.append(request.url.path)
        assert request.url.host == "127.0.0.1"
        if request.method == "GET":
            body = json.dumps({"models": [{"name": settings.ollama_model, "size": 123},
                                          {"name": "other:cloud", "size": 5},
                                          {"name": "named:latest", "size": 5, "remote_host": "outside"}]}).encode()
        else:
            payload = json.loads(request.content)
            assert payload["format"] == {"type": "object"}
            assert payload["options"]["num_ctx"] == settings.ollama_context_tokens
            assert payload["stream"] == stream and "tools" not in payload
            data = {"model": settings.ollama_model, "message": {"role": "assistant", "content": "{}"},
                    "done": True, "eval_count": 2, "prompt_eval_count": 10}
            if stream:
                data["message"]["content"] = "}"
                beginning = {**data, "message": {"role": "assistant", "content": "{"}, "done": False}
                body = (json.dumps(beginning) + "\n" + json.dumps(data) + "\n").encode()
            else:
                body = json.dumps(data).encode()
        return httpx.Response(200, stream=httpx.ByteStream(body))

    client = httpx.AsyncClient

    def local_client(**options):
        assert options["trust_env"] is False and options["follow_redirects"] is False
        return client(transport=httpx.MockTransport(serve), **options)

    monkeypatch.setattr(ollama.httpx, "AsyncClient", local_client)
    provider = ollama.OllamaClient(settings)
    assert provider.models() == [settings.ollama_model]
    reply = provider.complete([HumanMessage(content="fixture")], {"type": "object"})
    assert (reply.content, reply.input_tokens, reply.output_tokens) == ("{}", 10, 2)
    assert seen == ["/api/tags", "/api/tags", "/api/chat"]


def test_missing_model_never_posts(monkeypatch):
    provider = ollama.OllamaClient(settings)
    monkeypatch.setattr(provider, "models", lambda **_kwargs: [])
    monkeypatch.setattr(provider, "_request", lambda *_args, **_kw: pytest.fail("Chat must not be called"))
    with pytest.raises(ollama.LocalAIError, match="model_missing"):
        provider.complete([HumanMessage(content="fixture")], {})



def test_total_deadline_cancels_stalled_transport(monkeypatch):
    import asyncio

    client = httpx.AsyncClient

    async def stopped(_request):
        await asyncio.sleep(10)
        raise AssertionError("The deadline should cancel the request.")

    monkeypatch.setattr(ollama.httpx, "AsyncClient", lambda **options:
                        client(transport=httpx.MockTransport(stopped), **options))
    with pytest.raises(ollama.LocalAIError, match="timeout"):
        ollama.OllamaClient(settings).models(timeout=0.01)
