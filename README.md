# What it is

Keerthi is a local Flask chat app that sends text messages to Claude and uses browser speech recognition and speech synthesis for voice input and spoken replies.

## Setup

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
python app.py
```

Add your Anthropic API key to `.env`, then open http://127.0.0.1:5000 in Chrome.

## What works now

- Text chat through the `/api/chat` Flask endpoint
- Browser voice input with English, Malayalam, Tamil, or Hindi selected manually
- Browser speech output
- In-memory chat history during the server session
- Health check at `/api/health`

## Known limits

- Browser support determines whether voice recognition and synthesis work.
- Voice languages must be selected manually.
- Chat history is lost when the server restarts.

## Next steps

- Persist chat history
- Add timers
- Add an email tool that asks for confirmation before sending
