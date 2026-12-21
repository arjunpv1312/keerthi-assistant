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

### Production WSGI Startup

For multi-request or production deployments, serve [wsgi.py](wsgi.py) with a WSGI server (starting the background 15-second `TimerWatcher` automatically):

```powershell
# Windows (after pip install waitress)
waitress-serve --host=127.0.0.1 --port=5000 wsgi:application

# Linux (after pip install gunicorn)
gunicorn -w 1 --threads 8 -b 127.0.0.1:5000 wsgi:application
```

*(Keep `-w 1` when using in-memory rate limiters and SQLite WAL so worker processes share the same `TimerWatcher` and session cache.)*

### Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | *(required)* | Anthropic API key used when running the server |
| `ANTHROPIC_MODEL` | `claude-opus-5-5` | Claude model ID |
| `ANTHROPIC_VERSION` | `2026-10-21` | `anthropic-version` API header |
| `ANTHROPIC_MAX_TOKENS` | `1024` | Max output tokens per reply (`1`–`8192`) |
| `ANTHROPIC_TIMEOUT_SECONDS` | `45` | Anthropic API request timeout in seconds (`5`–`120`) |
| `KEERTHI_DB_PATH` | `keerthi.db` | Path to the SQLite database file (`:memory:` supported) |
| `FLASK_DEBUG` | `false` | Set `true` only for local development |
| `HOST` | `127.0.0.1` | Bind address |
| `PORT` | `5000` | Listen port (`1`–`65535`) |
| `TRUST_PROXY_HOPS` | `0` | Trusted reverse-proxy hops (`0`–`5`) for `ProxyFix` |
| `SMTP_HOST` | *(empty)* | Optional SMTP server hostname for confirmed emails |
| `SMTP_PORT` | `587` | SMTP server port |
| `SMTP_USER` | *(empty)* | SMTP username |
| `SMTP_PASSWORD` | *(empty)* | SMTP password |
| `SMTP_FROM` | `SMTP_USER` | Sender email address |
| `SMTP_USE_TLS` | `true` | Enable STARTTLS for SMTP |

## Running Tests

```powershell
pip install -r requirements-dev.txt
.\venv\Scripts\python.exe -m pytest -v
node --check static/app.js
```

## What Works Now

- Streaming chat via `POST /api/chat/stream` (SSE with idle-timeout reset) and JSON chat via `POST /api/chat` with `session_id` validation, 32 KB request cap, separate write/read rate limits, `X-Request-ID` tracing, and HTTP security headers
- Persistent SQLite storage (`db.py`) for conversation turns (`GET/DELETE /api/messages`, `POST /api/sessions/summaries`), session-scoped timers (`GET/POST /api/timers`, `DELETE /api/timers/<id>`, `POST /api/timers/poll`), and confirmed email drafts (`GET /api/emails/drafts`, `POST /api/emails/draft`, `POST /api/emails/confirm`, `DELETE /api/emails/drafts/<id>`)
- AI tools for `create_timer` (chat/voice timer creation) and draft-only `prepare_email_draft` with single-use SHA-256-hashed confirmation tokens (`email_service.py`); emails are never sent without explicit user confirmation in the UI
- Thread-safe, LRU- and TTL-bounded in-memory session cache (`stores.py`) hydrated from SQLite across restarts
- Browser voice input (click-to-toggle), spoken reply mute toggle (`🔊`/`🔇`), and speech output across English, Malayalam, Tamil, and Hindi
- Client-scoped `💬 History` conversation switcher, `Clear` history button, XSS-safe fenced/inline code-block rendering, accessible WCAG AA UI, and mobile `100dvh` layout
- Database-aware readiness check at `GET /api/health` (`200` when healthy, `503` if degraded)

## Known Limits

- Browser support determines whether voice recognition and synthesis work.
- Voice languages must be selected manually.
- Email sending requires configuring `SMTP_HOST`, `SMTP_USER`, and `SMTP_PASSWORD` in `.env` (returns `503` otherwise).
- Designed for local/single-instance use; no user authentication is built in.
