# What it is

Keerthi is a local Flask chat app that sends text messages to the Claude API and uses browser speech recognition and speech synthesis for voice input and output.

## Setup

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

Add your Anthropic API key to `.env`, then run:

```powershell
python app.py
```

Open http://127.0.0.1:5000 in Chrome.

## What works now

- Text chat with Claude
- Browser voice input and spoken replies

## Known limits

- Voice input and output depend on browser support.
- The language is selected manually.
- Chat history is lost when the server restarts.

## Next

- Conversation persistence
- Email tool with confirmation
- Timers
