# Keerthi — Personal AI Assistant

A friendly, voice-enabled AI assistant built with Claude API and browser speech I/O. Keerthi talks like your best friend — casual, naughty, emotionally expressive, and always helpful.

## Features

- **Chat Interface** — Talk to Keerthi via text
- **Voice Input** — Speak naturally, browser transcribes (English, Malayalam, Tamil, Hindi language selection)
- **Voice Output** — Keerthi speaks back with adjustable pitch/rate for feminine voice
- **Instant Responses** — Powered by Claude 3.5 Sonnet
- **Conversation Memory** — Maintains context across messages in a session
- **Clean UI** — Dark theme, mobile-responsive design

## Architecture

```
Frontend (Browser)          Backend (Flask)              AI Brain
├─ HTML/CSS/JS             ├─ Flask server             └─ Claude API
├─ Web Speech API          ├─ Conversation history     (via Anthropic SDK)
│  (speech recognition)    └─ Chat endpoint
└─ Browser TTS             
   (speech synthesis)      
```

**Phase 1** (current): Core chat + voice I/O, in-memory session history.

**Phase 2** (planned): SQLite persistence, email tool, risk-gated actions, Google Cloud STT for better multi-language support.

## Setup

### Requirements

- Python 3.10+
- Chrome/Edge browser (best SpeechRecognition support)
- Claude API key (https://console.anthropic.com/)

### Installation

```bash
# Clone repo
git clone https://github.com/arjunpv1312/keerthi-assistant.git
cd keerthi-assistant

# Create virtual environment
python3 -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Setup environment
cp .env.example .env
# Edit .env, paste your ANTHROPIC_API_KEY from https://console.anthropic.com/

# Run
python app.py
```

Open browser → http://127.0.0.1:5000

## Usage

### Text Chat
Type a message and hit **Send** or press Enter. Keerthi replies with text + voice.

### Voice Chat
Click the 🎤 button, speak your message (English/Malayalam/Tamil/Hindi), release. Keerthi transcribes and responds with voice.

Change language: Tap the language pill (top right) to cycle EN → ML → TA → HI.

## File Structure

```
keerthi-assistant/
├── app.py                 # Flask backend, Claude integration
├── requirements.txt       # Python dependencies
├── .env.example          # Template for API keys
├── .gitignore            # Git exclusions
├── README.md             # This file
└── static/
    ├── index.html        # Chat UI
    ├── style.css         # Styling (dark theme)
    └── app.js            # Frontend logic (chat, voice I/O)
```

## Keerthi's Personality

- **Friendly & casual** — talks like a best friend, not a bot
- **Naughty & playful** — uses emojis, switches emotions
- **Genuinely helpful** — coding help, soft-skill coaching, task management (Phase 2)
- **Concise** — short replies (1-2 sentences) unless asked for details

System prompt in `app.py` line 24 — customize her tone here.

## Known Limitations

- **Voice gender inconsistency** — browser's native TTS has OS-dependent voice quality. English sometimes defaults to male voice depending on your system. Phase 2 upgrade to Google Cloud TTS will fix this.
- **Language is manually toggled** — browser SpeechRecognition doesn't auto-detect which language you're speaking. Phase 2 will add Google Cloud STT for true auto-detection.
- **No emoji pronunciation** — Keerthi strips emojis before speaking (they show in chat, but won't be read aloud).
- **Session resets on server restart** — conversation history is in-memory. Phase 2 adds SQLite persistence.

## Architecture Notes for Developers

### Tool System (Phase 2 Ready)

`app.py` includes a tool declaration system with risk tiers (low/medium/high). Currently stubbed. Phase 2 will wire real implementations:

- `set_timer` (low risk) — auto-executes
- `draft_email` (low risk) — auto-executes  
- `send_email` (medium risk) — requires user confirmation
- `read_file`, `send_message`, etc. (future)

See `TOOLS` list and `execute_tool()` function in `app.py` for the skeleton.

### Conversation History

Currently in-memory dictionary (`_conversation_history`). For production:
- Replace with SQLite (Phase 2)
- Schema: `timers` table, `chats` table (id, session_id, role, content, timestamp)
- Add background scheduler for timer checking (polling every 15 sec)

### Voice I/O

**Input:** Browser `SpeechRecognition` API (Chrome/Edge/Safari).  
**Output:** Browser `SpeechSynthesis` API with pitch=1.3, rate=0.95 for feminine voice.

Phase 2: Swap for Google Cloud Speech-to-Text (auto-detect language) + Cloud Text-to-Speech (consistent female voice, supports ML/TA/HI/EN).

## Deployment

### Local Development
```bash
python app.py  # Runs on http://127.0.0.1:5000
```

### Production (Render.com example)
```bash
# Create Procfile
echo "web: gunicorn app:app" > Procfile

# Push to GitHub, connect Render, set ANTHROPIC_API_KEY env var
```

## Troubleshooting

**Q: "ANTHROPIC_API_KEY missing in .env"**
- Get key from https://console.anthropic.com/
- Add to `.env`: `ANTHROPIC_API_KEY=sk-...`
- Restart server

**Q: Voice not working / "Microphone access denied"**
- Browser needs microphone permission (check browser settings)
- Chrome/Edge work best
- Firefox/Safari may need permission prompt

**Q: Text message gets no reply**
- Check API key is valid and has available quota
- Check console for errors (F12 → Console tab)
- Make sure `.env` file exists and is readable

**Q: "Oops, something went wrong. Try again?"**
- Server error — check terminal for traceback
- Often API key issue or network timeout
- Try again in 10 seconds (rate limit?)

## Roadmap

### Phase 1 (Done)
- ✅ Chat with Claude
- ✅ Voice input (browser SpeechRecognition)
- ✅ Voice output (browser TTS)
- ✅ Multi-language UI (EN/ML/TA/HI selection)
- ✅ Keerthi personality
- ✅ GitHub repo

### Phase 2 (Next)
- 🔲 SQLite persistence (chat history, timers)
- 🔲 Email tool (Gmail OAuth)
- 🔲 Timers with background scheduler
- 🔲 Risk-gating confirm cards
- 🔲 Google Cloud STT (auto language detect)
- 🔲 Google Cloud TTS (consistent female voice)

### Phase 3 (Long-term)
- 🔲 Electron desktop wrapper
- 🔲 Python service for OS-level actions (file access, process control)
- 🔲 Image analysis tool
- 🔲 Multi-user support
- 🔲 Soft-skill coaching mode (interview practice, presentation feedback)

## Learning Value

This project demonstrates:
- **LLM integration** — prompt engineering, function calling, multi-turn context
- **Web architecture** — Flask backend, REST API, frontend-backend communication
- **Web APIs** — SpeechRecognition, SpeechSynthesis, fetch()
- **Full-stack development** — from UI to backend to cloud APIs
- **Agent design** — tool routing, risk tiering, confirmation flows (Phase 2)

## License

MIT — Use freely, credit appreciated.

## Author

Built as a **BTEC AI & Data Science capstone project** with focus on learning system design, not just shipping features.

Questions? Open an issue or reach out.

---

**Happy chatting with Keerthi! 🎀**