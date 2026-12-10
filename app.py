import json
import os
import threading
import time

import anthropic
from flask import Flask, Response, current_app, jsonify, request, send_from_directory, stream_with_context

from config import (
    DEFAULT_MODEL,
    MAX_HISTORY,
    MAX_MESSAGE_CHARS,
    MAX_RATE_LIMIT_KEYS,
    MAX_REQUEST_BYTES,
    MAX_SESSIONS,
    MAX_TOKENS,
    MODEL,
    RATE_LIMIT_MAX_REQUESTS,
    RATE_LIMIT_WINDOW_SECONDS,
    SESSION_ID_RE,
    SESSION_TTL_SECONDS,
    SYSTEM_PROMPT,
    parse_bool_env as _parse_bool_env,
    parse_port_env as _parse_port_env,
)
from stores import SessionStore, SlidingWindowRateLimiter


def _build_anthropic_client(api_key: str | None = None):
    """Create an Anthropic client if an API key is available, otherwise return None."""
    resolved_key = (
        api_key if api_key is not None else os.environ.get("ANTHROPIC_API_KEY", "")
    ).strip()
    if not resolved_key:
        return None
    return anthropic.Anthropic(
        api_key=resolved_key,
        timeout=20.0,
        max_retries=2,
    )


client = _build_anthropic_client()
client_lock = threading.Lock()
session_store = SessionStore(
    max_history=MAX_HISTORY,
    max_sessions=MAX_SESSIONS,
    ttl_seconds=SESSION_TTL_SECONDS,
)
rate_limiter = SlidingWindowRateLimiter(
    max_requests=RATE_LIMIT_MAX_REQUESTS,
    window_seconds=RATE_LIMIT_WINDOW_SECONDS,
    max_keys=MAX_RATE_LIMIT_KEYS,
)
histories = session_store.histories
session_last_access = session_store.last_access
rate_limit_buckets = rate_limiter.buckets


def _get_anthropic_client():
    """Return an explicitly injected client, module client, or lazily initialized client."""
    injected = current_app.config.get("ANTHROPIC_CLIENT")
    if injected is not None:
        return injected

    global client
    if client is not None:
        return client

    with client_lock:
        if client is None:
            client = _build_anthropic_client()
        return client


def _add_security_headers(response):
    """Apply baseline HTTP security headers and prevent caching of API responses."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; connect-src 'self'; base-uri 'self'; "
        "form-action 'self'; frame-ancestors 'none'",
    )
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    elif request.path == "/":
        response.headers["Cache-Control"] = "no-cache"
    elif request.path.endswith((".js", ".css")):
        response.headers["Cache-Control"] = "public, max-age=300, must-revalidate"
    return response


def _request_too_large(_error):
    """Return JSON error when request body exceeds MAX_CONTENT_LENGTH."""
    return jsonify({"error": "request too large"}), 413


def index():
    return send_from_directory(current_app.static_folder, "index.html")


def health():
    return jsonify({"status": "ok"})


def _parse_chat_payload(data):
    """Validate and extract (message, session_id) or return a (response, status) error."""
    if not isinstance(data, dict):
        return None, (jsonify({"error": "invalid request"}), 400)

    raw_message = data.get("message", "")
    if not isinstance(raw_message, str):
        return None, (jsonify({"error": "message must be a string"}), 400)

    message = raw_message.strip()
    if not message:
        return None, (jsonify({"error": "empty message"}), 400)
    if len(message) > MAX_MESSAGE_CHARS:
        return None, (jsonify({"error": "message too long"}), 400)

    raw_session_id = data.get("session_id")
    if not isinstance(raw_session_id, str):
        return None, (jsonify({"error": "invalid session_id"}), 400)
    session_id = raw_session_id.strip()
    if not SESSION_ID_RE.fullmatch(session_id):
        return None, (jsonify({"error": "invalid session_id"}), 400)

    return (message, session_id), None


def _prepare_chat_request():
    """Run rate limiting, payload validation, and client/history prep for chat handlers."""
    client_key = request.remote_addr or "unknown"
    allowed, retry_after = rate_limiter.check(
        client_key,
        now=time.monotonic(),
        max_requests=RATE_LIMIT_MAX_REQUESTS,
        window_seconds=RATE_LIMIT_WINDOW_SECONDS,
    )
    if not allowed:
        response = jsonify(
            {
                "error": "rate limit exceeded",
                "reply": "Whoa, slow down a bit! Try again in a moment.",
            }
        )
        response.status_code = 429
        response.headers["Retry-After"] = str(retry_after)
        return None, response

    parsed, error_response = _parse_chat_payload(request.get_json(silent=True))
    if error_response is not None:
        return None, error_response
    message, session_id = parsed

    anthropic_client = _get_anthropic_client()
    if anthropic_client is None:
        current_app.logger.error("ANTHROPIC_API_KEY is not configured")
        return None, (
            jsonify(
                {
                    "reply": "Assistant is not configured yet.",
                    "error": "service_unavailable",
                }
            ),
            503,
        )

    model_name = current_app.config.get("ANTHROPIC_MODEL") or MODEL
    request_messages = session_store.get_snapshot(
        session_id,
        message,
        now=time.monotonic(),
        max_history=MAX_HISTORY,
        max_sessions=MAX_SESSIONS,
        ttl_seconds=SESSION_TTL_SECONDS,
    )
    return (session_id, message, anthropic_client, model_name, request_messages), None


def chat():
    prepared, error_response = _prepare_chat_request()
    if error_response is not None:
        return error_response
    session_id, message, anthropic_client, model_name, request_messages = prepared

    try:
        response = anthropic_client.messages.create(
            model=model_name,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            messages=request_messages,
        )
        reply = (
            "".join(
                block.text
                for block in response.content
                if block.type == "text"
            ).strip()
            or "Hmm, not sure what to say."
        )
    except Exception:
        current_app.logger.exception("Claude API call failed")
        return jsonify(
            {
                "reply": "Oops, my brain glitched. Try again?",
                "error": "upstream_error",
            }
        ), 500

    session_store.commit_turn(
        session_id,
        message,
        reply,
        now=time.monotonic(),
        max_history=MAX_HISTORY,
        max_sessions=MAX_SESSIONS,
    )
    return jsonify({"reply": reply})


def _sse_event(payload: dict) -> str:
    """Format a dictionary as an SSE data frame."""
    return f"data: {json.dumps(payload)}\n\n"


def chat_stream():
    """Stream assistant text deltas over Server-Sent Events."""
    prepared, error_response = _prepare_chat_request()
    if error_response is not None:
        return error_response
    session_id, message, anthropic_client, model_name, request_messages = prepared
    logger = current_app.logger

    def generate():
        chunks = []
        try:
            with anthropic_client.messages.stream(
                model=model_name,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                messages=request_messages,
            ) as stream:
                for text_chunk in stream.text_stream:
                    if text_chunk:
                        chunks.append(text_chunk)
                        yield _sse_event({"type": "delta", "text": text_chunk})
        except Exception:
            logger.exception("Claude streaming API call failed")
            yield _sse_event(
                {
                    "type": "error",
                    "error": "upstream_error",
                    "reply": "Oops, my brain glitched. Try again?",
                }
            )
            return

        reply = "".join(chunks).strip() or "Hmm, not sure what to say."
        session_store.commit_turn(
            session_id,
            message,
            reply,
            now=time.monotonic(),
            max_history=MAX_HISTORY,
            max_sessions=MAX_SESSIONS,
        )
        yield _sse_event({"type": "done", "reply": reply})

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"X-Accel-Buffering": "no"},
    )


def create_app(anthropic_client=None, model: str | None = None) -> Flask:
    """Create and configure the Flask application instance."""
    flask_app = Flask(__name__, static_folder="static", static_url_path="")
    flask_app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
    flask_app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 300
    flask_app.config["ANTHROPIC_CLIENT"] = anthropic_client
    flask_app.config["ANTHROPIC_MODEL"] = (
        model.strip() if isinstance(model, str) and model.strip() else None
    )

    flask_app.after_request(_add_security_headers)
    flask_app.register_error_handler(413, _request_too_large)
    flask_app.add_url_rule("/", view_func=index)
    flask_app.add_url_rule("/api/health", view_func=health, methods=["GET"])
    flask_app.add_url_rule("/api/chat", view_func=chat, methods=["POST"])
    flask_app.add_url_rule("/api/chat/stream", view_func=chat_stream, methods=["POST"])
    return flask_app


app = create_app()


if __name__ == "__main__":
    if not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        raise RuntimeError("ANTHROPIC_API_KEY missing in environment or .env")
    app.run(
        host=os.environ.get("HOST", "127.0.0.1"),
        port=_parse_port_env("PORT", default=5000),
        debug=_parse_bool_env("FLASK_DEBUG", default=False),
    )
