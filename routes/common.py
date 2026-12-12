import math

from flask import current_app, jsonify, request

from config import (
    EMAIL_DRAFT_TTL_SECONDS,
    MAX_EMAIL_DRAFTS_PER_SESSION,
    MAX_TIMER_DELAY_SECONDS,
    MAX_TIMER_LABEL_CHARS,
    MAX_TIMERS_PER_SESSION,
    SESSION_ID_RE,
)
from db import SQLiteStore
from email_service import (
    generate_confirm_token,
    hash_confirm_token,
    validate_email_fields,
)


def get_runtime():
    """Return the host app module so dynamic configuration/monkeypatches apply."""
    return current_app.config["RUNTIME_MODULE"]


def get_stores():
    """Return active (db_store, session_store) for the current Flask app."""
    rt = get_runtime()
    active_db = current_app.config.get("DB_STORE") or rt.db_store
    active_sessions = current_app.config.get("SESSION_STORE") or rt.session_store
    return active_db, active_sessions


def get_anthropic_client():
    """Return an explicitly injected client or the runtime's lazy client."""
    injected = current_app.config.get("ANTHROPIC_CLIENT")
    if injected is not None:
        return injected
    return get_runtime()._get_anthropic_client()


def validate_session_id(raw_session_id):
    """Validate and normalize session_id, returning (session_id, error_response)."""
    if not isinstance(raw_session_id, str):
        return None, (jsonify({"error": "invalid session_id"}), 400)
    session_id = raw_session_id.strip()
    if not SESSION_ID_RE.fullmatch(session_id):
        return None, (jsonify({"error": "invalid session_id"}), 400)
    return session_id, None


def _check_limiter(limiter, max_requests: int, window_seconds: int):
    rt = get_runtime()
    client_key = request.remote_addr or "unknown"
    allowed, retry_after = limiter.check(
        client_key,
        now=rt.time.monotonic(),
        max_requests=max_requests,
        window_seconds=window_seconds,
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


def enforce_write_rate_limit():
    """Apply the write/LLM rate limit."""
    rt = get_runtime()
    return _check_limiter(
        rt.rate_limiter,
        rt.RATE_LIMIT_MAX_REQUESTS,
        rt.RATE_LIMIT_WINDOW_SECONDS,
    )


def enforce_read_rate_limit():
    """Apply the higher-budget read/poll/delete rate limit."""
    rt = get_runtime()
    return _check_limiter(
        rt.read_rate_limiter,
        rt.READ_RATE_LIMIT_MAX_REQUESTS,
        rt.READ_RATE_LIMIT_WINDOW_SECONDS,
    )


def create_timer_record(active_db: SQLiteStore, session_id: str, raw_input):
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

    now = get_runtime().time.time()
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


def create_draft_record(active_db: SQLiteStore, session_id: str, raw_input):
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
    now = get_runtime().time.time()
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
