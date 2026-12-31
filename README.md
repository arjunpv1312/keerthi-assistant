# Keerthi Assistant

Keerthi is a local Flask chat app that uses an Ollama model running on your computer, persists chat history and timers in SQLite, and uses browser speech recognition and speech synthesis for voice input and spoken replies.

## Setup

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
python app.py
```

Install Ollama, download the configured model with `ollama pull llama3.2`, and start the Ollama app/server. Then run Keerthi and open http://127.0.0.1:5000 in Chrome or Edge. Chat runs locally without an API key or Anthropic account.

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
| `KEERTHI_DB_PATH` | `keerthi.db` | Path to the SQLite database file (`:memory:` supported) |
| `OLLAMA_URL` | `http://localhost:11434` | Local Ollama server URL |
| `OLLAMA_MODEL` | `llama3.2` | Model name already pulled in Ollama |
| `OLLAMA_TIMEOUT` | `120` | Ollama response timeout in seconds |
| `OLLAMA_KEEP_ALIVE` | `10m` | Keep the loaded model in memory between requests |
| `OLLAMA_MAX_TOKENS` | `256` | Maximum output tokens per reply (`1`–`8192`) |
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
- Ollama function tools for `create_timer` (chat/voice timer creation) and draft-only `prepare_email_draft` with single-use SHA-256-hashed confirmation tokens (`email_service.py`); emails are never sent without explicit user confirmation in the UI
- Thread-safe, LRU- and TTL-bounded in-memory session cache (`stores.py`) hydrated from SQLite across restarts
- Browser voice input (click-to-toggle), spoken reply mute toggle (`🔊`/`🔇`), and speech output across English, Malayalam, Tamil, and Hindi
- Client-scoped `💬 History` conversation switcher, `Clear` history button, XSS-safe fenced/inline code-block rendering, accessible WCAG AA UI, and mobile `100dvh` layout
- Database-aware readiness check at `GET /api/health` (`200` when healthy, `503` if degraded)

## Known Limits

- Browser support determines whether voice recognition and synthesis work.
- Ollama streams ordinary chat replies as they are generated, keeps the model warm for 10 minutes, and only receives function schemas for relevant timer/email requests. The UI allows up to five minutes for slow first loads or tool follow-ups.
- Voice languages must be selected manually.
- Email sending requires configuring `SMTP_HOST`, `SMTP_USER`, and `SMTP_PASSWORD` in `.env` (returns `503` otherwise).
- Designed for local/single-instance use; no user authentication is built in.
