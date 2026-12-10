# Keerthi Assistant

Keerthi is a local Flask chat app that sends messages to Anthropic's Claude API and uses browser speech recognition and speech synthesis for voice input and spoken replies.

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
| `FLASK_DEBUG` | `false` | Set `true` only for local development |
| `HOST` | `127.0.0.1` | Bind address |
| `PORT` | `5000` | Listen port (`1`–`65535`) |

## Running Tests

```powershell
pip install -r requirements-dev.txt
.\venv\Scripts\python.exe -m pytest -v
```

## What Works Now

- Text chat through `POST /api/chat` with `session_id` validation, 32 KB request cap, per-IP rate limiting (30 req/min), and security headers
- Browser voice input and speech output across English, Malayalam, Tamil, and Hindi
- Thread-safe, bounded in-memory session history (up to 20 messages per session, 500 sessions, 1-hour idle TTL)
- Health check at `GET /api/health`

## Known Limits

- Browser support determines whether voice recognition and synthesis work.
- Voice languages must be selected manually.
- Chat history is stored in memory and lost when the server restarts.
- Designed for local/single-instance use; no user authentication is built in.

## Next Steps

- Persist chat history in SQLite
- Add timers
- Add an email tool with explicit server-side confirmation before sending
