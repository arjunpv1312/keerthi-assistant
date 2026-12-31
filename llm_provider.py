"""Local LLM provider using Ollama."""

import json
import os
from collections.abc import Iterator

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
    model = os.getenv("OLLAMA_MODEL", "llama3.2").strip() or "llama3.2"
    timeout = float(os.getenv("OLLAMA_TIMEOUT", "120"))
    keep_alive = os.getenv("OLLAMA_KEEP_ALIVE", "10m")

    payload = {
        "model": model,
        "stream": False,
        "keep_alive": keep_alive,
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


def ollama_chat_stream(
    system: str,
    messages: list[dict],
    max_tokens: int = 300,
) -> Iterator[dict[str, str]]:
    """Open Ollama's streaming response and yield text deltas then a final event."""
    base_url = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
    model = os.getenv("OLLAMA_MODEL", "llama3.2").strip() or "llama3.2"
    timeout = float(os.getenv("OLLAMA_TIMEOUT", "120"))
    keep_alive = os.getenv("OLLAMA_KEEP_ALIVE", "10m")
    payload = {
        "model": model,
        "stream": True,
        "keep_alive": keep_alive,
        "messages": [{"role": "system", "content": system}, *messages],
        "options": {"num_predict": max_tokens},
    }

    try:
        response = requests.post(
            f"{base_url}/api/chat",
            json=payload,
            timeout=(5, timeout),
            stream=True,
        )
    except requests.Timeout as exc:
        raise ProviderError("Ollama took too long to reply. Try a shorter message.") from exc
    except requests.ConnectionError as exc:
        raise ProviderError("Ollama isn't running. Start it and try again.") from exc

    if response.status_code == 404:
        response.close()
        raise ProviderError(f"Model '{model}' isn't installed. Run: ollama pull {model}")
    if not response.ok:
        status_code = response.status_code
        response.close()
        raise ProviderError(f"Ollama returned an error (HTTP {status_code}).")

    def read_events():
        content_parts = []
        try:
            for line in response.iter_lines(decode_unicode=True):
                if not line:
                    continue
                if isinstance(line, bytes):
                    line = line.decode("utf-8")
                try:
                    chunk = json.loads(line)
                except ValueError as exc:
                    raise ProviderError("Ollama sent a reply I couldn't read.") from exc
                if chunk.get("error"):
                    raise ProviderError("Ollama couldn't finish the reply. Try again.")
                message = chunk.get("message") or {}
                text = message.get("content") or ""
                if text:
                    content_parts.append(text)
                    yield {"type": "delta", "text": text}
                if chunk.get("done"):
                    reply = "".join(content_parts).strip()
                    if not reply:
                        raise ProviderError("Ollama returned an empty reply. Try again.")
                    yield {"type": "done", "content": reply}
                    return
            raise ProviderError("Ollama ended the response before it was complete.")
        except requests.Timeout as exc:
            raise ProviderError("Ollama took too long to reply. Try a shorter message.") from exc
        except requests.ConnectionError as exc:
            raise ProviderError("Ollama connection was interrupted. Try again.") from exc
        finally:
            response.close()

    return read_events()


def ollama_chat(system: str, messages: list[dict], max_tokens: int = 300) -> str:
    """Send a conversation without tools and return its reply text."""
    return ollama_chat_completion(system, messages, max_tokens)["content"]
