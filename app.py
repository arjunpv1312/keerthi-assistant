import os

import anthropic
from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_from_directory

load_dotenv()

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")
if not ANTHROPIC_API_KEY:
    raise RuntimeError("ANTHROPIC_API_KEY missing in .env")

client = anthropic.Anthropic(
    api_key=ANTHROPIC_API_KEY,
    timeout=20.0,
    max_retries=2,
)

MODEL = "claude-haiku-5-5"
MAX_TOKENS = 300
MAX_HISTORY = 20
MAX_MESSAGE_CHARS = 2000
MAX_REQUEST_BYTES = 32 * 1024
SYSTEM_PROMPT = (
    "You are Keerthi, a friendly, playful AI assistant girl who talks like a best "
    "friend: casual, warm, a little naughty, expressive. Keep replies to 1-2 short "
    "sentences unless the user asks for detail. Reply in the same language the user "
    "writes in (English, Malayalam, Tamil or Hindi)."
)

app = Flask(__name__, static_folder="static", static_url_path="")
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
histories = {}


@app.after_request
def add_security_headers(response):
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
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.errorhandler(413)
def request_too_large(_error):
    """Return JSON error when request body exceeds MAX_CONTENT_LENGTH."""
    return jsonify({"error": "request too large"}), 413


@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


@app.route("/api/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "invalid request"}), 400

    raw_message = data.get("message", "")
    if not isinstance(raw_message, str):
        return jsonify({"error": "message must be a string"}), 400

    message = raw_message.strip()
    if not message:
        return jsonify({"error": "empty message"}), 400
    if len(message) > MAX_MESSAGE_CHARS:
        return jsonify({"error": "message too long"}), 400

    session_id = data.get("session_id", "default")
    if not isinstance(session_id, str):
        return jsonify({"error": "invalid session_id"}), 400
    session_id = session_id.strip() or "default"

    history = histories.setdefault(session_id, [])
    history.append({"role": "user", "content": message})
    del history[:-MAX_HISTORY]
    if history and history[0]["role"] != "user":
        del history[0]

    try:
        response = client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            messages=history,
        )
        reply = (
            "".join(
                block.text
                for block in response.content
                if block.type == "text"
            ).strip()
            or "Hmm, not sure what to say."
        )
    except Exception as e:
        history.pop()
        app.logger.exception("Claude API call failed")
        return jsonify(
            {
                "reply": "Oops, my brain glitched. Try again?",
                "error": type(e).__name__,
            }
        ), 500

    history.append({"role": "assistant", "content": reply})
    return jsonify({"reply": reply})


def _parse_bool_env(name: str, default: bool = False) -> bool:
    """Parse a boolean environment variable with a safe default."""
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _parse_port_env(name: str, default: int = 5000) -> int:
    """Parse a TCP port environment variable within 1..65535."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        port = int(raw)
    except ValueError:
        return default
    return port if 1 <= port <= 65535 else default


if __name__ == "__main__":
    app.run(
        host=os.environ.get("HOST", "127.0.0.1"),
        port=_parse_port_env("PORT", default=5000),
        debug=_parse_bool_env("FLASK_DEBUG", default=False),
    )