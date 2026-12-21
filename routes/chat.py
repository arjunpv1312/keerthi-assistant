import json

import anthropic
from flask import Blueprint, Response, current_app, jsonify, request, stream_with_context

from config import (
    MAX_MESSAGE_CHARS,
    MAX_TOKENS,
    MAX_TOOL_TIMERS_PER_TURN,
    SYSTEM_PROMPT,
)
from db import SQLiteStore
from email_service import EMAIL_TOOL_SCHEMA
from routes.common import (
    create_draft_record,
    create_timer_record,
    enforce_read_rate_limit,
    enforce_write_rate_limit,
    get_anthropic_client,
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

    anthropic_client = get_anthropic_client()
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

    rt = get_runtime()
    model_name = current_app.config.get("ANTHROPIC_MODEL") or rt.MODEL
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
        anthropic_client,
        model_name,
        request_messages,
        active_db,
        active_sessions,
    ), None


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
            draft_with_token, err_info = create_draft_record(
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
            timer, err_info = create_timer_record(active_db, session_id, block.input)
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


def _sse_event(payload: dict) -> str:
    """Format a dictionary as an SSE data frame."""
    return f"data: {json.dumps(payload)}\n\n"


def _classify_anthropic_error(exc: Exception) -> tuple[int, str, str]:
    """Map Anthropic SDK exceptions to safe HTTP statuses, error codes, and user replies."""
    if isinstance(exc, anthropic.APITimeoutError):
        return 504, "upstream_timeout", "That took too long—want to try again?"
    if isinstance(exc, anthropic.RateLimitError):
        return (
            429,
            "upstream_rate_limit",
            "I'm getting too many requests right now—try again in a moment.",
        )
    if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        return (
            502,
            "upstream_auth_error",
            "API authentication failed. Check ANTHROPIC_API_KEY in .env.",
        )
    if isinstance(exc, (anthropic.BadRequestError, anthropic.NotFoundError)):
        return (
            502,
            "upstream_bad_request",
            "Model or request was rejected by the AI provider. Check ANTHROPIC_MODEL and ANTHROPIC_VERSION in .env.",
        )
    return 500, "upstream_error", "Oops, my brain glitched. Try again?"


@chat_bp.route("/api/chat", methods=["POST"])
def chat():
    prepared, error_response = _prepare_chat_request()
    if error_response is not None:
        return error_response
    (
        rt,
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
    except Exception as exc:
        current_app.logger.exception("Claude API call failed")
        status_code, err_code, reply_text = _classify_anthropic_error(exc)
        return jsonify({"reply": reply_text, "error": err_code}), status_code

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
        except Exception as exc:
            logger.exception("Claude streaming API call failed")
            _status_code, err_code, reply_text = _classify_anthropic_error(exc)
            yield _sse_event(
                {
                    "type": "error",
                    "error": err_code,
                    "reply": reply_text,
                }
            )
            return

        reply = "".join(chunks).strip() or "Hmm, not sure what to say."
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
