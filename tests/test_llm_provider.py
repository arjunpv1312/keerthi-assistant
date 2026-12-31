import pytest

import llm_provider
from llm_provider import ProviderError, ollama_chat


class FakeResponse:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = body or {}

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        return self._body


def test_unreachable_server_gives_friendly_error(monkeypatch):
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:1")

    with pytest.raises(ProviderError, match="isn't running"):
        ollama_chat("system", [{"role": "user", "content": "hi"}])


def test_reads_message_content_and_strips_it(monkeypatch):
    seen = {}

    def fake_post(url, json, timeout):
        seen["url"] = url
        seen["payload"] = json
        return FakeResponse(
            200,
            {"message": {"role": "assistant", "content": "  hi there  "}},
        )

    monkeypatch.setattr(llm_provider.requests, "post", fake_post)

    reply = ollama_chat("be nice", [{"role": "user", "content": "hello"}])

    assert reply == "hi there"
    assert seen["url"].endswith("/api/chat")
    assert seen["payload"]["stream"] is False
    assert seen["payload"]["messages"][0] == {"role": "system", "content": "be nice"}


def test_missing_model_tells_user_how_to_pull(monkeypatch):
    monkeypatch.setattr(
        llm_provider.requests,
        "post",
        lambda url, json, timeout: FakeResponse(
            404,
            {"error": "model not found"},
        ),
    )
    monkeypatch.setenv("OLLAMA_MODEL", "llama3.2")

    with pytest.raises(ProviderError, match="ollama pull llama3.2"):
        ollama_chat("system", [{"role": "user", "content": "hi"}])


def test_empty_reply_is_an_error(monkeypatch):
    monkeypatch.setattr(
        llm_provider.requests,
        "post",
        lambda url, json, timeout: FakeResponse(
            200,
            {"message": {"content": "   "}},
        ),
    )

    with pytest.raises(ProviderError, match="empty reply"):
        ollama_chat("system", [{"role": "user", "content": "hi"}])


def test_ollama_sends_supported_function_tools(monkeypatch):
    seen = {}

    def fake_post(url, json, timeout):
        seen["payload"] = json
        return FakeResponse(200, {"message": {"content": "done"}})

    monkeypatch.setattr(llm_provider.requests, "post", fake_post)
    tools = [
        {
            "type": "function",
            "function": {
                "name": "create_timer",
                "description": "Set a timer",
                "parameters": {"type": "object"},
            },
        }
    ]

    llm_provider.ollama_chat_completion(
        "system",
        [{"role": "user", "content": "timer"}],
        tools=tools,
    )

    assert seen["payload"]["tools"] == tools


def test_ollama_returns_tool_calls_even_without_text(monkeypatch):
    tool_call = {"function": {"name": "create_timer", "arguments": {"label": "break"}}}
    monkeypatch.setattr(
        llm_provider.requests,
        "post",
        lambda url, json, timeout: FakeResponse(
            200,
            {"message": {"content": "", "tool_calls": [tool_call]}},
        ),
    )

    assert llm_provider.ollama_chat_completion("system", []) == {
        "content": "",
        "tool_calls": [tool_call],
    }
