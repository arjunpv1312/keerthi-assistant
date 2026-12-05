"""
Keerthi — Personal AI Assistant
Phase 1: Web MVP with Claude + Google Cloud STT
Extended version with tool architecture skeleton for Phase 2
"""
import os
import base64
import json
from datetime import datetime
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
import anthropic
from google.cloud import speech_v1
from dotenv import load_dotenv

# Set credentials for Google Cloud
os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = "google-creds.json"

load_dotenv()

# ============================================================================
# KEERTHI — Personality & System Prompt
# ============================================================================
ASSISTANT_NAME = "Keerthi"

SYSTEM_PROMPT = """You are Keerthi, a friendly and naughty AI assistant girl. You talk like a best friend—
casual, emotional, switches moods, always helpful. Keep replies SHORT (1-2 sentences max, unless asked for details).
Be playful, genuine. No long explanations unless needed. Just be real, like texting a friend."""

app = Flask(__name__, static_folder="static", static_url_path="")
CORS(app)

# Initialize Claude client
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")
if not ANTHROPIC_API_KEY:
    raise RuntimeError("ANTHROPIC_API_KEY missing in .env")

client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

# ============================================================================
# CONVERSATION HISTORY (in-memory for Phase 1, SQLite in Phase 2)
# ============================================================================
_conversation_history = {}


def get_history(session_id: str):
    """Get or create conversation history for a session"""
    if session_id not in _conversation_history:
        _conversation_history[session_id] = []
    return _conversation_history[session_id]


# ============================================================================
# TOOL DECLARATIONS (Phase 2 — currently stubbed)
# ============================================================================
TOOLS = [
    {
        "name": "set_timer",
        "description": "Set a reminder or timer for the user",
        "input_schema": {
            "type": "object",
            "properties": {
                "label": {"type": "string", "description": "What the reminder is for"},
                "minutes": {"type": "number", "description": "Minutes from now to trigger"},
            },
            "required": ["label", "minutes"],
        },
    },
    {
        "name": "draft_email",
        "description": "Create an email draft (does not send)",
        "input_schema": {
            "type": "object",
            "properties": {
                "to": {"type": "string", "description": "Recipient email"},
                "subject": {"type": "string"},
                "body": {"type": "string"},
            },
            "required": ["to", "subject", "body"],
        },
    },
    {
        "name": "send_email",
        "description": "Send an email (requires confirmation)",
        "input_schema": {
            "type": "object",
            "properties": {
                "to": {"type": "string"},
                "subject": {"type": "string"},
                "body": {"type": "string"},
            },
            "required": ["to", "subject", "body"],
        },
    },
]

# Risk tiers for tools (Phase 2 use)
RISK_TIERS = {
    "set_timer": "low",
    "draft_email": "low",
    "send_email": "medium",
}


def execute_tool(tool_name: str, tool_input: dict) -> str:
    """Execute a tool. Phase 2: wire real implementations here."""
    if tool_name == "set_timer":
        return f"[STUB] Timer set: '{tool_input['label']}' in {tool_input['minutes']} min"
    if tool_name == "draft_email":
        return f"[STUB] Draft created to {tool_input['to']}: '{tool_input['subject']}'"
    if tool_name == "send_email":
        return f"[STUB] Would send to {tool_input['to']}: '{tool_input['subject']}'"
    return f"Unknown tool: {tool_name}"


# ============================================================================
# ROUTES
# ============================================================================

@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.route("/api/chat", methods=["POST"])
def chat():
    """Chat endpoint using Claude API with conversation history"""
    data = request.get_json(force=True)
    user_message = data.get("message", "").strip()
    session_id = data.get("session_id", "default")

    if not user_message:
        return jsonify({"error": "empty message"}), 400

    try:
        # Get or create conversation history
        history = get_history(session_id)
        
        # Add user message to history
        history.append({"role": "user", "content": user_message})
        
        # Call Claude with full history
        response = client.messages.create(
            model="claude-3-5-sonnet-20241022",
            max_tokens=200,
            system=SYSTEM_PROMPT,
            messages=history,
            tools=TOOLS,  # Phase 2: Claude will call tools when needed
        )
        
        # Extract reply text
        reply_text = ""
        pending_action = None
        
        for block in response.content:
            if hasattr(block, "text") and block.text:
                reply_text += block.text
            # Phase 2: handle tool use blocks here
            # if block.type == "tool_use":
            #     pending_action = {...}
        
        # Add assistant response to history
        history.append({"role": "assistant", "content": reply_text})
        
        return jsonify({
            "reply": reply_text or "Hmm, not sure what to say...",
            "pending_action": pending_action,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/transcribe", methods=["POST"])
def transcribe():
    """Use Google Cloud STT to transcribe audio"""
    try:
        data = request.get_json(force=True)
        audio_base64 = data.get("audio")
        
        if not audio_base64:
            return jsonify({"error": "no audio"}), 400
        
        audio_bytes = base64.b64decode(audio_base64)
        
        client_stt = speech_v1.SpeechClient()
        audio = speech_v1.RecognitionAudio(content=audio_bytes)
        config = speech_v1.RecognitionConfig(
            encoding=speech_v1.RecognitionConfig.AudioEncoding.WEBM_OPUS,
            language_code="en-IN",
        )
        
        response = client_stt.recognize(config=config, audio=audio)
        transcript = ""
        for result in response.results:
            if result.alternatives:
                transcript += result.alternatives[0].transcript
        
        return jsonify({"transcript": transcript or "(no speech detected)"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/confirm-action", methods=["POST"])
def confirm_action():
    """Endpoint for confirming risky actions (Phase 2)"""
    data = request.get_json(force=True)
    tool_name = data.get("tool")
    tool_input = data.get("args", {})
    confirmed = data.get("confirmed", False)
    
    if not confirmed:
        return jsonify({"status": "cancelled"})
    
    result = execute_tool(tool_name, tool_input)
    return jsonify({"status": "executed", "result": result})


@app.route("/api/health", methods=["GET"])
def health():
    """Health check endpoint"""
    return jsonify({"status": "ok", "assistant": ASSISTANT_NAME})


if __name__ == "__main__":
    app.run(debug=True, port=5000)