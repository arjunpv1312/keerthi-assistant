from flask import Blueprint, current_app, jsonify, request

from config import MAX_DRAFT_CONFIRM_ATTEMPTS
from email_service import EmailNotConfiguredError, hash_confirm_token, send_smtp_email
from routes.common import (
    create_draft_record,
    enforce_read_rate_limit,
    enforce_write_rate_limit,
    get_runtime,
    get_stores,
    validate_session_id,
)

emails_bp = Blueprint("emails", __name__)


@emails_bp.route("/api/emails/drafts", methods=["GET"])
def list_email_drafts():
    """List pending unconfirmed email drafts scoped to session_id."""
    limit_response = enforce_read_rate_limit()
    if limit_response is not None:
        return limit_response

    session_id, err = validate_session_id(request.args.get("session_id"))
    if err is not None:
        return err

    active_db, _ = get_stores()
    return jsonify(
        {"drafts": active_db.list_email_drafts(session_id, now=get_runtime().time.time())}
    )


@emails_bp.route("/api/emails/draft", methods=["POST"])
def create_email_draft_endpoint():
    """Create a pending email draft requiring explicit user confirmation."""
    limit_response = enforce_write_rate_limit()
    if limit_response is not None:
        return limit_response

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "invalid request"}), 400

    session_id, err = validate_session_id(data.get("session_id"))
    if err is not None:
        return err

    active_db, _ = get_stores()
    draft_with_token, err_info = create_draft_record(active_db, session_id, data)
    if err_info is not None:
        return jsonify({"error": err_info[0]}), err_info[1]
    return jsonify({"draft": draft_with_token}), 201


@emails_bp.route("/api/emails/confirm", methods=["POST"])
def confirm_email_draft():
    """Verify single-use confirmation token and send an approved email draft."""
    limit_response = enforce_write_rate_limit()
    if limit_response is not None:
        return limit_response

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "invalid request"}), 400

    session_id, err = validate_session_id(data.get("session_id"))
    if err is not None:
        return err

    draft_id = data.get("draft_id")
    confirm_token = data.get("confirm_token")
    if isinstance(draft_id, bool) or not isinstance(draft_id, int) or draft_id <= 0:
        return jsonify({"error": "invalid draft_id"}), 400
    if not isinstance(confirm_token, str) or not confirm_token.strip():
        return jsonify({"error": "invalid confirm_token"}), 400

    active_db, _ = get_stores()
    draft, claim_err = active_db.claim_email_draft(
        session_id=session_id,
        draft_id=draft_id,
        token_hash=hash_confirm_token(confirm_token.strip()),
        now=get_runtime().time.time(),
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


@emails_bp.route("/api/emails/drafts/<int:draft_id>", methods=["DELETE"])
def delete_email_draft(draft_id: int):
    """Cancel a pending email draft scoped to session_id."""
    limit_response = enforce_read_rate_limit()
    if limit_response is not None:
        return limit_response

    session_id, err = validate_session_id(request.args.get("session_id"))
    if err is not None:
        return err

    active_db, _ = get_stores()
    if not active_db.cancel_email_draft(session_id, draft_id):
        return jsonify({"error": "draft not found"}), 404
    return jsonify({"cancelled": True})
