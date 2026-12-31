import json
import re

from flask import Blueprint, Response, current_app, jsonify, request, stream_with_context

from config import (
    MAX_MESSAGE_CHARS,
    MAX_TOKENS,
    MAX_TOOL_TIMERS_PER_TURN,
    SYSTEM_PROMPT,
)
from db import SQLiteStore
from email_service import EMAIL_TOOL_SCHEMA
import llm_provider
from llm_provider import ProviderError
from routes.common import (
    create_draft_record,
    create_timer_record,
    enforce_read_rate_limit,
    enforce_write_rate_limit,
    get_runtime,
    get_stores,
    validate_session_id,
)

chat_bp = Blueprint("chat", __name__)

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
OLLAMA_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": tool["name"],
            "description": tool["description"],
            "parameters": tool["input_schema"],
        },
    }
    for tool in CHAT_TOOLS
]
TIMER_INTENT = re.compile(r"\b(timer|remind(?:er)?|alarm)\b", re.IGNORECASE)
EMAIL_INTENT = re.compile(
    r"\b(draft|write|compose|prepare|send)\b.{0,30}\b(email|e-mail)\b"
    r"|\b(email|e-mail)\b.{0,30}\b(draft|write|compose|prepare|send)\b",
    re.IGNORECASE,
)


def _tools_for_message(message: str) -> list[dict]:
    """Only send function schemas to Ollama when the user asks for that action."""
    selected = []
    for tool in OLLAMA_TOOLS:
        name = tool["function"]["name"]
        if name == "create_timer" and TIMER_INTENT.search(message):
            selected.append(tool)
        elif name == "prepare_email_draft" and EMAIL_INTENT.search(message):
            selected.append(tool)
    return selected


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

    session_id, session_err = validate_session_id(data.get("session_id"))
    if session_err is not None:
        return None, session_err

    return (message, session_id), None


def _prepare_chat_request():
    """Run rate limiting, payload validation, and client/history prep for chat handlers."""
    limit_response = enforce_write_rate_limit()
    if limit_response is not None:
        return None, limit_response

    parsed, error_response = _parse_chat_payload(request.get_json(silent=True))
    if error_response is not None:
        return None, error_response
    message, session_id = parsed

    rt = get_runtime()
    active_db, active_sessions = get_stores()
    request_messages = active_sessions.get_snapshot(
        session_id,
        message,
        now=rt.time.monotonic(),
        max_history=rt.MAX_HISTORY,
        max_sessions=rt.MAX_SESSIONS,
        ttl_seconds=rt.SESSION_TTL_SECONDS,
    )
    return (
        rt,
        session_id,
        message,
        request_messages,
        active_db,
        active_sessions,
    ), None


def _tool_error_result(message: str) -> dict:
    return {
        "status": "error",
        "error": message,
    }


def _process_tool_calls(active_db: SQLiteStore, session_id: str, tool_calls: list[dict]):
    """Run Ollama function calls; confirmation tokens never go back to the model."""
    tool_results = []
    prepared_draft = None
    created_timers = []
    for tool_call in tool_calls:
        function = tool_call.get("function") or {}
        name = function.get("name")
        arguments = function.get("arguments") or {}
        result = None

        if name == "prepare_email_draft":
            if prepared_draft is not None:
                result = _tool_error_result("only one email draft per turn is allowed")
            else:
                draft_with_token, err_info = create_draft_record(
                    active_db, session_id, arguments
                )
                if err_info is not None:
                    result = _tool_error_result(err_info[0])
                else:
                    prepared_draft = draft_with_token
                    result = {
                        "status": "draft_prepared",
                        "draft_id": draft_with_token["id"],
                        "to": draft_with_token["recipient"],
                        "subject": draft_with_token["subject"],
                        "note": "Draft awaiting explicit user confirmation in the UI. Never claim it was sent.",
                    }
        elif name == "create_timer":
            if len(created_timers) >= MAX_TOOL_TIMERS_PER_TURN:
                result = _tool_error_result("too many timers created in one turn")
            else:
                timer, err_info = create_timer_record(active_db, session_id, arguments)
                if err_info is not None:
                    result = _tool_error_result(err_info[0])
                else:
                    created_timers.append(timer)
                    result = {
                        "status": "timer_created",
                        "timer_id": timer["id"],
                        "label": timer["label"],
                        "due_at": timer["due_at"],
                    }
        else:
            result = _tool_error_result("unsupported tool")

        tool_results.append(
            {
                "role": "tool",
                "tool_name": name or "unknown",
                "content": json.dumps(result),
            }
        )

    return tool_results, prepared_draft, created_timers


def _run_ollama_turn(active_db, session_id, request_messages, message):
    """Run one Ollama response, execute requested tools, and get a final reply."""
    tools = _tools_for_message(message)
    completion = llm_provider.ollama_chat_completion(
        system=SYSTEM_PROMPT,
        messages=request_messages,
        max_tokens=MAX_TOKENS,
        tools=tools or None,
    )
    tool_calls = completion["tool_calls"]
    if not tool_calls:
        return completion["content"], None, []

    tool_results, prepared_draft, created_timers = _process_tool_calls(
        active_db, session_id, tool_calls
    )
    followup_messages = [
        *request_messages,
        {
            "role": "assistant",
            "content": completion["content"],
            "tool_calls": tool_calls,
        },
        *tool_results,
    ]
    followup = llm_provider.ollama_chat_completion(
        system=SYSTEM_PROMPT,
        messages=followup_messages,
        max_tokens=MAX_TOKENS,
        tools=tools or None,
    )
    reply = " ".join(
        part.strip()
        for part in (completion["content"], followup["content"])
        if part.strip()
    )
    if not reply:
        reply = "Done! Check below for the details."
    return reply, prepared_draft, created_timers


def _sse_event(payload: dict) -> str:
    """Format a dictionary as an SSE data frame."""
    return f"data: {json.dumps(payload)}\n\n"


@chat_bp.route("/api/chat", methods=["POST"])
def chat():
    prepared, error_response = _prepare_chat_request()
    if error_response is not None:
        return error_response
    (
        rt,
        session_id,
        message,
        request_messages,
        active_db,
        active_sessions,
    ) = prepared
    try:
        reply, prepared_draft, created_timers = _run_ollama_turn(
            active_db,
            session_id,
            request_messages,
            message,
        )
    except ProviderError as exc:
        current_app.logger.exception("Ollama chat request failed")
        return jsonify({"reply": str(exc), "error": "ollama_unavailable"}), 503
    except Exception:
        current_app.logger.exception("Unexpected Ollama chat failure")
        return jsonify(
            {"reply": "Oops, my brain glitched. Try again?", "error": "upstream_error"}
        ), 500

    active_sessions.commit_turn(
        session_id,
        message,
        reply,
        now=rt.time.monotonic(),
        max_history=rt.MAX_HISTORY,
        max_sessions=rt.MAX_SESSIONS,
    )
    payload = {"reply": reply}
    if prepared_draft is not None:
        payload["email_draft"] = prepared_draft
    if created_timers:
        payload["timers"] = created_timers
    return jsonify(payload)


@chat_bp.route("/api/chat/stream", methods=["POST"])
def chat_stream():
    """Stream assistant text deltas over Server-Sent Events."""
    prepared, error_response = _prepare_chat_request()
    if error_response is not None:
        return error_response
    (
        rt,
        session_id,
        message,
        request_messages,
        active_db,
        active_sessions,
    ) = prepared
    logger = current_app.logger
    tools = _tools_for_message(message)
    if tools:
        try:
            reply, prepared_draft, created_timers = _run_ollama_turn(
                active_db,
                session_id,
                request_messages,
                message,
            )
        except ProviderError as exc:
            logger.exception("Ollama streaming request failed")
            return jsonify({"reply": str(exc), "error": "ollama_unavailable"}), 503
        except Exception:
            logger.exception("Unexpected Ollama streaming failure")
            return jsonify(
                {"reply": "Oops, my brain glitched. Try again?", "error": "upstream_error"}
            ), 500

        active_sessions.commit_turn(
            session_id,
            message,
            reply,
            now=rt.time.monotonic(),
            max_history=rt.MAX_HISTORY,
            max_sessions=rt.MAX_SESSIONS,
        )

        def generate_tool_reply():
            yield _sse_event({"type": "delta", "text": reply})
            if prepared_draft is not None:
                yield _sse_event({"type": "email_draft", "draft": prepared_draft})
            for timer in created_timers:
                yield _sse_event({"type": "timer_created", "timer": timer})
            yield _sse_event({"type": "done", "reply": reply})

        return Response(
            stream_with_context(generate_tool_reply()),
            mimetype="text/event-stream",
            headers={"X-Accel-Buffering": "no"},
        )

    try:
        ollama_events = llm_provider.ollama_chat_stream(
            system=SYSTEM_PROMPT,
            messages=request_messages,
            max_tokens=MAX_TOKENS,
        )
    except ProviderError as exc:
        logger.exception("Ollama streaming request failed")
        return jsonify({"reply": str(exc), "error": "ollama_unavailable"}), 503
    except Exception:
        logger.exception("Unexpected Ollama streaming failure")
        return jsonify(
            {"reply": "Oops, my brain glitched. Try again?", "error": "upstream_error"}
        ), 500

    def generate():
        reply = ""
        try:
            for event in ollama_events:
                if event["type"] == "delta":
                    reply += event["text"]
                    yield _sse_event(event)
                elif event["type"] == "done":
                    reply = event["content"]
        except ProviderError as exc:
            logger.exception("Ollama streaming response failed")
            yield _sse_event(
                {
                    "type": "error",
                    "error": "ollama_unavailable",
                    "reply": str(exc),
                }
            )
            return

        active_sessions.commit_turn(
            session_id,
            message,
            reply,
            now=rt.time.monotonic(),
            max_history=rt.MAX_HISTORY,
            max_sessions=rt.MAX_SESSIONS,
        )
        yield _sse_event({"type": "done", "reply": reply})

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"X-Accel-Buffering": "no"},
    )


@chat_bp.route("/api/messages", methods=["GET"])
def list_messages():
    """Return persisted messages for a validated session_id."""
    limit_response = enforce_read_rate_limit()
    if limit_response is not None:
        return limit_response

    session_id, err = validate_session_id(request.args.get("session_id"))
    if err is not None:
        return err

    raw_limit = request.args.get("limit", "50")
    try:
        limit = max(1, min(100, int(raw_limit)))
    except ValueError:
        return jsonify({"error": "invalid limit"}), 400

    active_db, _ = get_stores()
    return jsonify({"messages": active_db.list_messages(session_id, limit=limit)})


@chat_bp.route("/api/messages", methods=["DELETE"])
def delete_messages():
    """Delete persisted and cached messages scoped to a validated session_id."""
    limit_response = enforce_read_rate_limit()
    if limit_response is not None:
        return limit_response

    session_id, err = validate_session_id(request.args.get("session_id"))
    if err is not None:
        return err

    _, active_sessions = get_stores()
    deleted = active_sessions.delete_session(session_id)
    return jsonify({"deleted": deleted})


@chat_bp.route("/api/sessions/summaries", methods=["POST"])
def session_summaries():
    """Return persisted summaries only for caller-supplied valid session_ids."""
    limit_response = enforce_read_rate_limit()
    if limit_response is not None:
        return limit_response

    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("session_ids"), list):
        return jsonify({"error": "invalid session_ids"}), 400

    raw_ids = data["session_ids"]
    if len(raw_ids) > 20:
        return jsonify({"error": "too many session_ids"}), 400

    valid_ids = []
    seen = set()
    for raw_id in raw_ids:
        sid, err = validate_session_id(raw_id)
        if err is not None:
            return err
        if sid not in seen:
            seen.add(sid)
            valid_ids.append(sid)

    active_db, _ = get_stores()
    return jsonify({"sessions": active_db.get_session_summaries(valid_ids)})
