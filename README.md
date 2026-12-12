# Keerthi Assistant

Keerthi is a local Flask chat app that streams replies from Anthropic's Claude API, persists chat history and timers in SQLite, and uses browser speech recognition and speech synthesis for voice input and spoken replies.

## Setup

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
python app.py
```

Set `ANTHROPIC_API_KEY` in `.env`, then open http://127.0.0.1:5000 in Chrome or Edge.

### Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | *(required)* | Anthropic API key used when running the server |
| `ANTHROPIC_MODEL` | `claude-haiku-4-5` | Claude model ID |
| `KEERTHI_DB_PATH` | `keerthi.db` | Path to the SQLite database file (`:memory:` supported) |
| `FLASK_DEBUG` | `false` | Set `true` only for local development |
| `HOST` | `127.0.0.1` | Bind address |
| `PORT` | `5000` | Listen port (`1`–`65535`) |

## Running Tests

```powershell
pip install -r requirements-dev.txt
.\venv\Scripts\python.exe -m pytest -v
node --check static/app.js
```

## What Works Now

- Streaming chat via `POST /api/chat/stream` (SSE) and JSON chat via `POST /api/chat` with `session_id` validation, 32 KB request cap, per-IP rate limiting (30 req/min), and HTTP security headers
- Persistent SQLite storage (`db.py`) for conversation turns (`GET /api/messages`) and session-scoped timers (`GET/POST /api/timers`, `DELETE /api/timers/<id>`, `POST /api/timers/poll`) with a 15-second background `TimerWatcher`
- Thread-safe, LRU- and TTL-bounded in-memory session cache (`stores.py`) hydrated from SQLite across restarts
- Browser voice input (click-to-toggle) and speech output across English, Malayalam, Tamil, and Hindi
- Accessible WCAG AA UI with keyboard navigation and mobile `100dvh` layout
- Health check at `GET /api/health`

## Known Limits

- Browser support determines whether voice recognition and synthesis work.
- Voice languages must be selected manually.
- Designed for local/single-instance use; no user authentication is built in.

## Next Steps

- Add an email tool with explicit server-side confirmation tokens before sending
