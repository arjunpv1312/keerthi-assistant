import atexit
import json
import math
import os
import threading
import time

import anthropic
from flask import Flask, Response, current_app, jsonify, request, send_from_directory, stream_with_context
from werkzeug.middleware.proxy_fix import ProxyFix

from config import (
    DB_PATH,
    DEFAULT_MODEL,
    EMAIL_DRAFT_TTL_SECONDS,
    MAX_DRAFT_CONFIRM_ATTEMPTS,
    MAX_EMAIL_DRAFTS_PER_SESSION,
    MAX_HISTORY,
    MAX_MESSAGE_CHARS,
    MAX_RATE_LIMIT_KEYS,
    MAX_REQUEST_BYTES,
    MAX_SESSIONS,
    MAX_TIMER_DELAY_SECONDS,
    MAX_TIMER_LABEL_CHARS,
    MAX_TIMERS_PER_SESSION,
    MAX_TOKENS,
    MAX_TOOL_TIMERS_PER_TURN,
    MODEL,
    RATE_LIMIT_MAX_REQUESTS,
    RATE_LIMIT_WINDOW_SECONDS,
    READ_RATE_LIMIT_MAX_REQUESTS,
    READ_RATE_LIMIT_WINDOW_SECONDS,
    RETENTION_PURGE_SECONDS,
    SESSION_ID_RE,
    SESSION_TTL_SECONDS,
    SYSTEM_PROMPT,
    TIMER_CHECK_INTERVAL_SECONDS,
    TRUST_PROXY_HOPS,
    parse_bool_env as _parse_bool_env,
    parse_port_env as _parse_port_env,
)
from db import SQLiteStore, TimerWatcher
from email_service import (
    EMAIL_TOOL_SCHEMA,
    EmailNotConfiguredError,
    generate_confirm_token,
    hash_confirm_token,
    send_smtp_email,
    validate_email_fields,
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
db_store = SQLiteStore(DB_PATH)
atexit.register(db_store.close)
session_store = SessionStore(
    max_history=MAX_HISTORY,
    max_sessions=MAX_SESSIONS,
    ttl_seconds=SESSION_TTL_SECONDS,
    db_store=db_store,
)
rate_limiter = SlidingWindowRateLimiter(
    max_requests=RATE_LIMIT_MAX_REQUESTS,
    window_seconds=RATE_LIMIT_WINDOW_SECONDS,
    max_keys=MAX_RATE_LIMIT_KEYS,
)
read_rate_limiter = SlidingWindowRateLimiter(
    max_requests=READ_RATE_LIMIT_MAX_REQUESTS,
    window_seconds=READ_RATE_LIMIT_WINDOW_SECONDS,
    max_keys=MAX_RATE_LIMIT_KEYS,
)
histories = session_store.histories
session_last_access = session_store.last_access
rate_limit_buckets = rate_limiter.buckets


def _get_stores():
    """Return active (db_store, session_store) for the current Flask app."""
    active_db = current_app.config.get("DB_STORE") or db_store
    active_sessions = current_app.config.get("SESSION_STORE") or session_store
    return active_db, active_sessions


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


def _not_found(_error):
    """Return JSON error for unknown API endpoints."""
    if request.path.startswith("/api/"):
        return jsonify({"error": "not found"}), 404
    return "Not Found", 404


def _method_not_allowed(_error):
    """Return JSON error for unsupported HTTP methods on API routes."""
    if request.path.startswith("/api/"):
        return jsonify({"error": "method not allowed"}), 405
    return "Method Not Allowed", 405


def _internal_server_error(error):
    """Return sanitized JSON error on unhandled API exceptions."""
    current_app.logger.exception("Unhandled server error: %s", type(error).__name__)
    if request.path.startswith("/api/"):
        return jsonify({"error": "internal_error"}), 500
    return "Internal Server Error", 500


def index():
    return send_from_directory(current_app.static_folder, "index.html")


def health():
    return jsonify({"status": "ok"})


def _validate_session_id(raw_session_id):
    """Validate and normalize session_id, returning (session_id, error_response)."""
    if not isinstance(raw_session_id, str):
        return None, (jsonify({"error": "invalid session_id"}), 400)
    session_id = raw_session_id.strip()
    if not SESSION_ID_RE.fullmatch(session_id):
        return None, (jsonify({"error": "invalid session_id"}), 400)
    return session_id, None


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

    session_id, session_err = _validate_session_id(data.get("session_id"))
    if session_err is not None:
        return None, session_err

    return (message, session_id), None


def _enforce_rate_limit(
    limiter=None,
    max_requests: int | None = None,
    window_seconds: int | None = None,
):
    """Return a 429 response if the caller exceeded the given rate limiter, else None."""
    active_limiter = rate_limiter if limiter is None else limiter
    limit = RATE_LIMIT_MAX_REQUESTS if max_requests is None else max_requests
    window = RATE_LIMIT_WINDOW_SECONDS if window_seconds is None else window_seconds
    client_key = request.remote_addr or "unknown"
    allowed, retry_after = active_limiter.check(
        client_key,
        now=time.monotonic(),
        max_requests=limit,
        window_seconds=window,
    )
    if allowed:
        return None
    response = jsonify(
        {
            "error": "rate limit exceeded",
            "reply": "Whoa, slow down a bit! Try again in a moment.",
        }
    )
    response.status_code = 429
    response.headers["Retry-After"] = str(retry_after)
    return response


def _enforce_read_rate_limit():
    """Apply the higher-budget read/poll rate limit."""
    return _enforce_rate_limit(
        limiter=read_rate_limiter,
        max_requests=READ_RATE_LIMIT_MAX_REQUESTS,
        window_seconds=READ_RATE_LIMIT_WINDOW_SECONDS,
    )


def _prepare_chat_request():
    """Run rate limiting, payload validation, and client/history prep for chat handlers."""
    limit_response = _enforce_rate_limit()
    if limit_response is not None:
        return None, limit_response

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
    active_db, active_sessions = _get_stores()
    request_messages = active_sessions.get_snapshot(
        session_id,
        message,
        now=time.monotonic(),
        max_history=MAX_HISTORY,
        max_sessions=MAX_SESSIONS,
        ttl_seconds=SESSION_TTL_SECONDS,
    )
    return (
        session_id,
        message,
        anthropic_client,
        model_name,
        request_messages,
        active_db,
        active_sessions,
    ), None


TIMER_TOOL_SCHEMA = {
    "name": "create_timer",
    "description": (
        "Set a reminder timer for the user in seconds (1 to 86400). "
        "Convert minutes or hours into seconds."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "label": {"type": "string", "description": "Short reminder label."},
            "delay_seconds": {
                "type": "number",
                "description": "Seconds until the timer fires (1 to 86400).",
            },
        },
        "required": ["label", "delay_seconds"],
        "additionalProperties": False,
    },
}
CHAT_TOOLS = [EMAIL_TOOL_SCHEMA, TIMER_TOOL_SCHEMA]


def _create_timer_record(active_db: SQLiteStore, session_id: str, raw_input):
    """Validate timer fields and create a pending timer scoped to session_id."""
    if not isinstance(raw_input, dict):
        return None, ("invalid request", 400)

    raw_label = raw_input.get("label", "")
    if not isinstance(raw_label, str):
        return None, ("label must be a string", 400)
    label = raw_label.strip()
    if not label:
        return None, ("empty label", 400)
    if len(label) > MAX_TIMER_LABEL_CHARS:
        return None, ("label too long", 400)

    delay = raw_input.get("delay_seconds")
    if (
        isinstance(delay, bool)
        or not isinstance(delay, (int, float))
        or not math.isfinite(delay)
        or delay <= 0
        or delay > MAX_TIMER_DELAY_SECONDS
    ):
        return None, (
            "invalid delay_seconds"
            if isinstance(delay, bool) or not isinstance(delay, (int, float))
            else "delay_seconds out of range",
            400,
        )

    now = time.time()
    timer = active_db.create_timer(
        session_id=session_id,
        label=label,
        due_at=now + float(delay),
        created_at=now,
        max_per_session=MAX_TIMERS_PER_SESSION,
    )
    if timer is None:
        return None, ("too many pending timers", 429)
    return timer, None


def _create_draft_record(active_db: SQLiteStore, session_id: str, raw_input):
    """Validate draft fields and store a hashed-token draft in SQLite."""
    if not isinstance(raw_input, dict):
        return None, ("invalid request", 400)
    cleaned, err_msg = validate_email_fields(
        raw_input.get("to", ""),
        raw_input.get("subject", ""),
        raw_input.get("body", ""),
    )
    if err_msg is not None:
        return None, (err_msg, 400)
    recipient, subject, body = cleaned

    confirm_token = generate_confirm_token()
    token_hash = hash_confirm_token(confirm_token)
    now = time.time()
    draft = active_db.create_email_draft(
        session_id=session_id,
        recipient=recipient,
        subject=subject,
        body=body,
        token_hash=token_hash,
        expires_at=now + EMAIL_DRAFT_TTL_SECONDS,
        created_at=now,
        max_per_session=MAX_EMAIL_DRAFTS_PER_SESSION,
    )
    if draft is None:
        return None, ("too many pending email drafts", 429)
    return {**draft, "confirm_token": confirm_token}, None


def _extract_text(content_blocks) -> str:
    return "".join(
        block.text
        for block in content_blocks
        if getattr(block, "type", None) == "text"
    )


def _tool_error_result(tool_use_id: str, message: str) -> dict:
    return {
        "type": "tool_result",
        "tool_use_id": tool_use_id,
        "is_error": True,
        "content": json.dumps({"status": "error", "error": message}),
    }


def _process_tool_calls(active_db: SQLiteStore, session_id: str, content_blocks):
    """Execute bounded tool calls without exposing confirm_token to the LLM."""
    tool_blocks = [
        b for b in content_blocks if getattr(b, "type", None) == "tool_use"
    ]
    if not tool_blocks:
        return None, None, None, []

    assistant_content = []
    for block in content_blocks:
        btype = getattr(block, "type", None)
        if btype == "text":
            assistant_content.append({"type": "text", "text": block.text})
        elif btype == "tool_use":
            assistant_content.append(
                {
                    "type": "tool_use",
                    "id": block.id,
                    "name": block.name,
                    "input": block.input,
                }
            )

    tool_results = []
    prepared_draft = None
    created_timers = []
    for block in tool_blocks:
        if block.name == "prepare_email_draft":
            if prepared_draft is not None:
                tool_results.append(
                    _tool_error_result(block.id, "only one email draft per turn is allowed")
                )
                continue
            draft_with_token, err_info = _create_draft_record(
                active_db, session_id, block.input
            )
            if err_info is not None:
                tool_results.append(_tool_error_result(block.id, err_info[0]))
            else:
                prepared_draft = draft_with_token
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": json.dumps(
                            {
                                "status": "draft_prepared",
                                "draft_id": draft_with_token["id"],
                                "to": draft_with_token["recipient"],
                                "subject": draft_with_token["subject"],
                                "note": "Draft awaiting explicit user confirmation in the UI. Never claim it was sent.",
                            }
                        ),
                    }
                )
        elif block.name == "create_timer":
            if len(created_timers) >= MAX_TOOL_TIMERS_PER_TURN:
                tool_results.append(
                    _tool_error_result(block.id, "too many timers created in one turn")
                )
                continue
            timer, err_info = _create_timer_record(active_db, session_id, block.input)
            if err_info is not None:
                tool_results.append(_tool_error_result(block.id, err_info[0]))
            else:
                created_timers.append(timer)
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": json.dumps(
                            {
                                "status": "timer_created",
                                "timer_id": timer["id"],
                                "label": timer["label"],
                                "due_at": timer["due_at"],
                            }
                        ),
                    }
                )
        else:
            tool_results.append(_tool_error_result(block.id, "unsupported tool"))

    return assistant_content, tool_results, prepared_draft, created_timers


def chat():
    prepared, error_response = _prepare_chat_request()
    if error_response is not None:
        return error_response
    (
        session_id,
        message,
        anthropic_client,
        model_name,
        request_messages,
        active_db,
        active_sessions,
    ) = prepared

    prepared_draft = None
    created_timers = []
    try:
        response = anthropic_client.messages.create(
            model=model_name,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            messages=request_messages,
            tools=CHAT_TOOLS,
        )
        assistant_content, tool_results, prepared_draft, created_timers = _process_tool_calls(
            active_db, session_id, response.content
        )
        if tool_results is not None:
            followup = anthropic_client.messages.create(
                model=model_name,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                messages=[
                    *request_messages,
                    {"role": "assistant", "content": assistant_content},
                    {"role": "user", "content": tool_results},
                ],
            )
            reply = _extract_text(followup.content).strip() or (
                "Done! Check below for the details."
            )
        else:
            reply = _extract_text(response.content).strip() or "Hmm, not sure what to say."
    except Exception:
        current_app.logger.exception("Claude API call failed")
        return jsonify(
            {
                "reply": "Oops, my brain glitched. Try again?",
                "error": "upstream_error",
            }
        ), 500

    active_sessions.commit_turn(
        session_id,
        message,
        reply,
        now=time.monotonic(),
        max_history=MAX_HISTORY,
        max_sessions=MAX_SESSIONS,
    )
    payload = {"reply": reply}
    if prepared_draft is not None:
        payload["email_draft"] = prepared_draft
    if created_timers:
        payload["timers"] = created_timers
    return jsonify(payload)


def _sse_event(payload: dict) -> str:
    """Format a dictionary as an SSE data frame."""
    return f"data: {json.dumps(payload)}\n\n"


def chat_stream():
    """Stream assistant text deltas over Server-Sent Events."""
    prepared, error_response = _prepare_chat_request()
    if error_response is not None:
        return error_response
    (
        session_id,
        message,
        anthropic_client,
        model_name,
        request_messages,
        active_db,
        active_sessions,
    ) = prepared
    logger = current_app.logger

    def generate():
        chunks = []
        try:
            with anthropic_client.messages.stream(
                model=model_name,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                messages=request_messages,
                tools=CHAT_TOOLS,
            ) as stream:
                for text_chunk in stream.text_stream:
                    if text_chunk:
                        chunks.append(text_chunk)
                        yield _sse_event({"type": "delta", "text": text_chunk})
                get_final = getattr(stream, "get_final_message", None)
                final_message = get_final() if callable(get_final) else None

            if final_message is not None:
                (
                    assistant_content,
                    tool_results,
                    prepared_draft,
                    created_timers,
                ) = _process_tool_calls(active_db, session_id, final_message.content)
                if prepared_draft is not None:
                    yield _sse_event({"type": "email_draft", "draft": prepared_draft})
                for timer in created_timers:
                    yield _sse_event({"type": "timer_created", "timer": timer})
                if tool_results is not None:
                    need_space = bool(
                        chunks and not chunks[-1].endswith((" ", "\n", "\t"))
                    )
                    with anthropic_client.messages.stream(
                        model=model_name,
                        max_tokens=MAX_TOKENS,
                        system=SYSTEM_PROMPT,
                        messages=[
                            *request_messages,
                            {"role": "assistant", "content": assistant_content},
                            {"role": "user", "content": tool_results},
                        ],
                    ) as followup_stream:
                        for text_chunk in followup_stream.text_stream:
                            if text_chunk:
                                if need_space and not text_chunk[0].isspace():
                                    text_chunk = " " + text_chunk
                                need_space = False
                                chunks.append(text_chunk)
                                yield _sse_event({"type": "delta", "text": text_chunk})
        except GeneratorExit:
            logger.debug("SSE client disconnected before stream completion")
            return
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
        active_sessions.commit_turn(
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


def list_messages():
    """Return persisted messages for a validated session_id."""
    limit_response = _enforce_read_rate_limit()
    if limit_response is not None:
        return limit_response

    session_id, err = _validate_session_id(request.args.get("session_id"))
    if err is not None:
        return err

    raw_limit = request.args.get("limit", "50")
    try:
        limit = max(1, min(100, int(raw_limit)))
    except ValueError:
        return jsonify({"error": "invalid limit"}), 400

    active_db, _ = _get_stores()
    return jsonify({"messages": active_db.list_messages(session_id, limit=limit)})


def delete_messages():
    """Delete persisted and cached messages scoped to a validated session_id."""
    limit_response = _enforce_read_rate_limit()
    if limit_response is not None:
        return limit_response

    session_id, err = _validate_session_id(request.args.get("session_id"))
    if err is not None:
        return err

    _, active_sessions = _get_stores()
    deleted = active_sessions.delete_session(session_id)
    return jsonify({"deleted": deleted})


def list_timers():
    """Return pending timers scoped to a validated session_id."""
    limit_response = _enforce_read_rate_limit()
    if limit_response is not None:
        return limit_response

    session_id, err = _validate_session_id(request.args.get("session_id"))
    if err is not None:
        return err

    active_db, _ = _get_stores()
    return jsonify({"timers": active_db.list_timers(session_id)})


def create_timer():
    """Create a pending timer for a validated session_id."""
    limit_response = _enforce_rate_limit()
    if limit_response is not None:
        return limit_response

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "invalid request"}), 400

    session_id, err = _validate_session_id(data.get("session_id"))
    if err is not None:
        return err

    active_db, _ = _get_stores()
    timer, err_info = _create_timer_record(active_db, session_id, data)
    if err_info is not None:
        return jsonify({"error": err_info[0]}), err_info[1]
    return jsonify({"timer": timer}), 201


def delete_timer(timer_id: int):
    """Cancel a timer belonging to session_id."""
    limit_response = _enforce_read_rate_limit()
    if limit_response is not None:
        return limit_response

    session_id, err = _validate_session_id(request.args.get("session_id"))
    if err is not None:
        return err

    active_db, _ = _get_stores()
    if not active_db.delete_timer(session_id, timer_id):
        return jsonify({"error": "timer not found"}), 404
    return jsonify({"deleted": True})


def poll_timers():
    """Fire and return newly triggered timers for session_id."""
    limit_response = _enforce_read_rate_limit()
    if limit_response is not None:
        return limit_response

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "invalid request"}), 400

    session_id, err = _validate_session_id(data.get("session_id"))
    if err is not None:
        return err

    active_db, _ = _get_stores()
    fired = active_db.poll_fired_timers(session_id, now=time.time())
    return jsonify({"fired": fired})


def list_email_drafts():
    """List pending unconfirmed email drafts scoped to session_id."""
    limit_response = _enforce_read_rate_limit()
    if limit_response is not None:
        return limit_response

    session_id, err = _validate_session_id(request.args.get("session_id"))
    if err is not None:
        return err

    active_db, _ = _get_stores()
    return jsonify({"drafts": active_db.list_email_drafts(session_id)})


def create_email_draft_endpoint():
    """Create a pending email draft requiring explicit user confirmation."""
    limit_response = _enforce_rate_limit()
    if limit_response is not None:
        return limit_response

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "invalid request"}), 400

    session_id, err = _validate_session_id(data.get("session_id"))
    if err is not None:
        return err

    active_db, _ = _get_stores()
    draft_with_token, err_info = _create_draft_record(active_db, session_id, data)
    if err_info is not None:
        return jsonify({"error": err_info[0]}), err_info[1]
    return jsonify({"draft": draft_with_token}), 201


def confirm_email_draft():
    """Verify single-use confirmation token and send an approved email draft."""
    limit_response = _enforce_rate_limit()
    if limit_response is not None:
        return limit_response

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "invalid request"}), 400

    session_id, err = _validate_session_id(data.get("session_id"))
    if err is not None:
        return err

    draft_id = data.get("draft_id")
    confirm_token = data.get("confirm_token")
    if isinstance(draft_id, bool) or not isinstance(draft_id, int) or draft_id <= 0:
        return jsonify({"error": "invalid draft_id"}), 400
    if not isinstance(confirm_token, str) or not confirm_token.strip():
        return jsonify({"error": "invalid confirm_token"}), 400

    active_db, _ = _get_stores()
    draft, claim_err = active_db.claim_email_draft(
        session_id=session_id,
        draft_id=draft_id,
        token_hash=hash_confirm_token(confirm_token.strip()),
        max_attempts=MAX_DRAFT_CONFIRM_ATTEMPTS,
    )
    if claim_err is not None:
        status_map = {
            "not_found": 404,
            "already_processed": 409,
            "expired": 410,
            "invalid_token": 403,
            "draft_locked": 423,
        }
        return jsonify({"error": claim_err}), status_map.get(claim_err, 400)

    sender = current_app.config.get("EMAIL_SENDER") or send_smtp_email
    try:
        sender(draft["recipient"], draft["subject"], draft["body"])
    except EmailNotConfiguredError:
        active_db.finalize_email_draft(session_id, draft_id, 0)
        return jsonify({"error": "email_not_configured"}), 503
    except Exception:
        current_app.logger.exception("SMTP email delivery failed")
        active_db.finalize_email_draft(session_id, draft_id, 0)
        return jsonify({"error": "email_delivery_failed"}), 502

    active_db.finalize_email_draft(session_id, draft_id, 1)
    return jsonify({"sent": True, "draft_id": draft_id})


def delete_email_draft(draft_id: int):
    """Cancel a pending email draft scoped to session_id."""
    limit_response = _enforce_read_rate_limit()
    if limit_response is not None:
        return limit_response

    session_id, err = _validate_session_id(request.args.get("session_id"))
    if err is not None:
        return err

    active_db, _ = _get_stores()
    if not active_db.cancel_email_draft(session_id, draft_id):
        return jsonify({"error": "draft not found"}), 404
    return jsonify({"cancelled": True})


def create_app(
    anthropic_client=None,
    model: str | None = None,
    db_path: str | None = None,
    email_sender=None,
    trust_proxy_hops: int | None = None,
) -> Flask:
    """Create and configure the Flask application instance."""
    flask_app = Flask(__name__, static_folder="static", static_url_path="")
    flask_app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
    flask_app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 300
    flask_app.config["ANTHROPIC_CLIENT"] = anthropic_client
    flask_app.config["EMAIL_SENDER"] = email_sender
    flask_app.config["ANTHROPIC_MODEL"] = (
        model.strip() if isinstance(model, str) and model.strip() else None
    )

    hops = (
        TRUST_PROXY_HOPS
        if trust_proxy_hops is None
        else max(0, min(5, int(trust_proxy_hops)))
    )
    if hops > 0:
        flask_app.wsgi_app = ProxyFix(
            flask_app.wsgi_app,
            x_for=hops,
            x_proto=hops,
            x_host=hops,
            x_port=hops,
        )

    if db_path is not None:
        custom_db = SQLiteStore(db_path)
        flask_app.config["DB_STORE"] = custom_db
        flask_app.config["SESSION_STORE"] = SessionStore(
            max_history=MAX_HISTORY,
            max_sessions=MAX_SESSIONS,
            ttl_seconds=SESSION_TTL_SECONDS,
            db_store=custom_db,
        )

    flask_app.after_request(_add_security_headers)
    flask_app.register_error_handler(404, _not_found)
    flask_app.register_error_handler(405, _method_not_allowed)
    flask_app.register_error_handler(413, _request_too_large)
    flask_app.register_error_handler(500, _internal_server_error)
    flask_app.add_url_rule("/", view_func=index)
    flask_app.add_url_rule("/api/health", view_func=health, methods=["GET"])
    flask_app.add_url_rule("/api/chat", view_func=chat, methods=["POST"])
    flask_app.add_url_rule("/api/chat/stream", view_func=chat_stream, methods=["POST"])
    flask_app.add_url_rule("/api/messages", view_func=list_messages, methods=["GET"])
    flask_app.add_url_rule("/api/messages", view_func=delete_messages, methods=["DELETE"])
    flask_app.add_url_rule("/api/timers", view_func=list_timers, methods=["GET"])
    flask_app.add_url_rule("/api/timers", view_func=create_timer, methods=["POST"])
    flask_app.add_url_rule(
        "/api/timers/<int:timer_id>", view_func=delete_timer, methods=["DELETE"]
    )
    flask_app.add_url_rule("/api/timers/poll", view_func=poll_timers, methods=["POST"])
    flask_app.add_url_rule(
        "/api/emails/drafts", view_func=list_email_drafts, methods=["GET"]
    )
    flask_app.add_url_rule(
        "/api/emails/draft", view_func=create_email_draft_endpoint, methods=["POST"]
    )
    flask_app.add_url_rule(
        "/api/emails/confirm", view_func=confirm_email_draft, methods=["POST"]
    )
    flask_app.add_url_rule(
        "/api/emails/drafts/<int:draft_id>",
        view_func=delete_email_draft,
        methods=["DELETE"],
    )
    return flask_app


app = create_app()


if __name__ == "__main__":
    if not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        raise RuntimeError("ANTHROPIC_API_KEY missing in environment or .env")
    watcher = TimerWatcher(
        db_store,
        interval_seconds=TIMER_CHECK_INTERVAL_SECONDS,
        retention_seconds=RETENTION_PURGE_SECONDS,
    )
    watcher.start()
    try:
        app.run(
            host=os.environ.get("HOST", "127.0.0.1"),
            port=_parse_port_env("PORT", default=5000),
            debug=_parse_bool_env("FLASK_DEBUG", default=False),
        )
    finally:
        watcher.stop()
        db_store.close()
