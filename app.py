import atexit
import os
import re
import sys
import threading
import time
import uuid

import anthropic
from flask import Flask, current_app, g, jsonify, request, send_from_directory
from werkzeug.middleware.proxy_fix import ProxyFix

from config import (
    ANTHROPIC_TIMEOUT_SECONDS,
    ANTHROPIC_VERSION,
    DB_PATH,
    DEFAULT_MODEL,
    EMAIL_DRAFT_TTL_SECONDS,
    MAX_DRAFT_CONFIRM_ATTEMPTS,
    MAX_HISTORY,
    MAX_RATE_LIMIT_KEYS,
    MAX_REQUEST_BYTES,
    MAX_SESSIONS,
    MAX_TOKENS,
    MODEL,
    RATE_LIMIT_MAX_REQUESTS,
    RATE_LIMIT_WINDOW_SECONDS,
    READ_RATE_LIMIT_MAX_REQUESTS,
    READ_RATE_LIMIT_WINDOW_SECONDS,
    RETENTION_PURGE_SECONDS,
    SESSION_TTL_SECONDS,
    SYSTEM_PROMPT,
    TIMER_CHECK_INTERVAL_SECONDS,
    TRUST_PROXY_HOPS,
    parse_bool_env as _parse_bool_env,
    parse_port_env as _parse_port_env,
)
from db import SQLiteStore, TimerWatcher
from routes import chat_bp, emails_bp, timers_bp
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
        timeout=float(ANTHROPIC_TIMEOUT_SECONDS),
        max_retries=2,
        default_headers={"anthropic-version": ANTHROPIC_VERSION},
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
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def _assign_request_id():
    """Assign a validated incoming X-Request-ID or generate a fresh trace ID."""
    incoming = request.headers.get("X-Request-ID", "").strip()
    g.request_id = incoming if REQUEST_ID_RE.fullmatch(incoming) else uuid.uuid4().hex[:16]


def _get_anthropic_client():
    """Return the module Anthropic client, lazily initializing if needed."""
    global client
    if client is not None:
        return client

    with client_lock:
        if client is None:
            client = _build_anthropic_client()
        return client


def _add_security_headers(response):
    """Apply baseline HTTP security headers and endpoint cache policies."""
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
    request_id = getattr(g, "request_id", None)
    if request_id:
        response.headers.setdefault("X-Request-ID", request_id)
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
    current_app.logger.exception(
        "Unhandled server error [request_id=%s]: %s",
        getattr(g, "request_id", "-"),
        type(error).__name__,
    )
    if request.path.startswith("/api/"):
        return jsonify({"error": "internal_error"}), 500
    return "Internal Server Error", 500


def index():
    return send_from_directory(current_app.static_folder, "index.html")


def health():
    active_db = current_app.config.get("DB_STORE") or db_store
    if not active_db.ping():
        return jsonify({"status": "degraded", "error": "database_unavailable"}), 503
    return jsonify({"status": "ok"})


def create_app(
    anthropic_client=None,
    model: str | None = None,
    db_path: str | None = None,
    email_sender=None,
    trust_proxy_hops: int | None = None,
) -> Flask:
    """Create and configure the Flask application instance."""
    flask_app = Flask(__name__, static_folder="static", static_url_path="")
    flask_app.config["RUNTIME_MODULE"] = sys.modules[__name__]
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

    flask_app.before_request(_assign_request_id)
    flask_app.after_request(_add_security_headers)
    flask_app.register_error_handler(404, _not_found)
    flask_app.register_error_handler(405, _method_not_allowed)
    flask_app.register_error_handler(413, _request_too_large)
    flask_app.register_error_handler(500, _internal_server_error)
    flask_app.add_url_rule("/", view_func=index)
    flask_app.add_url_rule("/api/health", view_func=health, methods=["GET"])
    flask_app.register_blueprint(chat_bp)
    flask_app.register_blueprint(timers_bp)
    flask_app.register_blueprint(emails_bp)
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
