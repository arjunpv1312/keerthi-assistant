"""Local LLM provider using Ollama."""

import os

import requests


class ProviderError(Exception):
    """A user-safe message about why the local model could not answer."""


def ollama_chat_completion(
    system: str,
    messages: list[dict],
    max_tokens: int = 300,
    tools: list[dict] | None = None,
) -> dict:
    """Send a conversation to Ollama and return its text and function calls.

    messages: list of {"role": "user" | "assistant", "content": str}, oldest first.
    Raises ProviderError with a message that is safe to show to the user.
    """
    base_url = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
    model = os.getenv("OLLAMA_MODEL", "llama3.2")
    timeout = float(os.getenv("OLLAMA_TIMEOUT", "120"))

    payload = {
        "model": model,
        "stream": False,
        "messages": [{"role": "system", "content": system}, *messages],
        "options": {"num_predict": max_tokens},
    }
    if tools:
        payload["tools"] = tools

    try:
        response = requests.post(
            f"{base_url}/api/chat",
            json=payload,
            timeout=(5, timeout),
        )
    except requests.Timeout as exc:
        raise ProviderError("Ollama took too long to reply. Try a shorter message.") from exc
    except requests.ConnectionError as exc:
        raise ProviderError("Ollama isn't running. Start it and try again.") from exc

    if response.status_code == 404:
        raise ProviderError(f"Model '{model}' isn't installed. Run: ollama pull {model}")
    if not response.ok:
        raise ProviderError(f"Ollama returned an error (HTTP {response.status_code}).")

    try:
        data = response.json()
    except ValueError as exc:
        raise ProviderError("Ollama sent a reply I couldn't read.") from exc

    message = data.get("message") or {}
    text = (message.get("content") or "").strip()
    tool_calls = message.get("tool_calls") or []
    if not text and not tool_calls:
        raise ProviderError("Ollama returned an empty reply. Try again.")
    return {"content": text, "tool_calls": tool_calls}


def ollama_chat(system: str, messages: list[dict], max_tokens: int = 300) -> str:
    """Send a conversation without tools and return its reply text."""
    return ollama_chat_completion(system, messages, max_tokens)["content"]
