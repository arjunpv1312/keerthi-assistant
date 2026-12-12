from flask import Blueprint, jsonify, request

from routes.common import (
    create_timer_record,
    enforce_read_rate_limit,
    enforce_write_rate_limit,
    get_runtime,
    get_stores,
    validate_session_id,
)

timers_bp = Blueprint("timers", __name__)


@timers_bp.route("/api/timers", methods=["GET"])
def list_timers():
    """Return pending timers scoped to a validated session_id."""
    limit_response = enforce_read_rate_limit()
    if limit_response is not None:
        return limit_response

    session_id, err = validate_session_id(request.args.get("session_id"))
    if err is not None:
        return err

    active_db, _ = get_stores()
    return jsonify({"timers": active_db.list_timers(session_id)})


@timers_bp.route("/api/timers", methods=["POST"])
def create_timer():
    """Create a pending timer for a validated session_id."""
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
    timer, err_info = create_timer_record(active_db, session_id, data)
    if err_info is not None:
        return jsonify({"error": err_info[0]}), err_info[1]
    return jsonify({"timer": timer}), 201


@timers_bp.route("/api/timers/<int:timer_id>", methods=["DELETE"])
def delete_timer(timer_id: int):
    """Cancel a timer belonging to session_id."""
    limit_response = enforce_read_rate_limit()
    if limit_response is not None:
        return limit_response

    session_id, err = validate_session_id(request.args.get("session_id"))
    if err is not None:
        return err

    active_db, _ = get_stores()
    if not active_db.delete_timer(session_id, timer_id):
        return jsonify({"error": "timer not found"}), 404
    return jsonify({"deleted": True})


@timers_bp.route("/api/timers/poll", methods=["POST"])
def poll_timers():
    """Fire and return newly triggered timers for session_id."""
    limit_response = enforce_read_rate_limit()
    if limit_response is not None:
        return limit_response

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "invalid request"}), 400

    session_id, err = validate_session_id(data.get("session_id"))
    if err is not None:
        return err

    active_db, _ = get_stores()
    fired = active_db.poll_fired_timers(session_id, now=get_runtime().time.time())
    return jsonify({"fired": fired})
