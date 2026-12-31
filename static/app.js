const chatEl = document.getElementById("chat");
const composerForm = document.getElementById("composerForm");
const textInput = document.getElementById("textInput");
const sendBtn = document.getElementById("sendBtn");
const micBtn = document.getElementById("micBtn");
const langBtn = document.getElementById("langBtn");
const statusEl = document.getElementById("status");
const voiceToggleBtn = document.getElementById("voiceToggleBtn");
const clearHistoryBtn = document.getElementById("clearHistoryBtn");
const newChatBtn = document.getElementById("newChatBtn");
const historyToggleBtn = document.getElementById("historyToggleBtn");
const historyPanel = document.getElementById("historyPanel");
const historyListEl = document.getElementById("historyList");
const timersToggleBtn = document.getElementById("timersToggleBtn");
const timersPanel = document.getElementById("timersPanel");
const timerForm = document.getElementById("timerForm");
const timerLabelInput = document.getElementById("timerLabel");
const timerMinutesInput = document.getElementById("timerMinutes");
const timerListEl = document.getElementById("timerList");
const emailToggleBtn = document.getElementById("emailToggleBtn");
const emailPanel = document.getElementById("emailPanel");
const emailForm = document.getElementById("emailForm");
const emailToInput = document.getElementById("emailTo");
const emailSubjectInput = document.getElementById("emailSubject");
const emailBodyInput = document.getElementById("emailBody");

const SESSION_STORAGE_KEY = "keerthi_session_id";
const KNOWN_SESSIONS_KEY = "keerthi_known_sessions";
const MAX_KNOWN_SESSIONS = 20;
const VOICE_MUTED_KEY = "keerthi_voice_muted";
const TIMER_POLL_INTERVAL_MS = 15000;

const LANG_OPTIONS = [
  { code: "en-IN", label: "EN" },
  { code: "ml-IN", label: "ML" },
  { code: "ta-IN", label: "TA" },
  { code: "hi-IN", label: "HI" },
];
const SPEECH_ERROR_MSG = "Didn't catch that, try again";
const STREAM_IDLE_TIMEOUT_MS = 270000;
const MAX_REQUEST_TIMEOUT_MS = 300000;
const SpeechRecognition =
  window.SpeechRecognition || window.webkitSpeechRecognition;
const speechSupported = Boolean(SpeechRecognition);
let langIndex = 0;
let isSending = false;
let activeController = null;

function loadVoiceMuted() {
  try {
    return window.localStorage.getItem(VOICE_MUTED_KEY) === "1";
  } catch (_err) {
    return false;
  }
}

let isVoiceMuted = loadVoiceMuted();

function createSessionId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") {
    return window.crypto.randomUUID();
  }
  if (window.crypto && typeof window.crypto.getRandomValues === "function") {
    const bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  }
  return `session-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function loadKnownSessions() {
  try {
    const raw = window.localStorage.getItem(KNOWN_SESSIONS_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((id) => typeof id === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(id))
      .slice(0, MAX_KNOWN_SESSIONS);
  } catch (_err) {
    return [];
  }
}

function recordKnownSession(id) {
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(id)) return;
  const next = [id, ...loadKnownSessions().filter((s) => s !== id)].slice(
    0,
    MAX_KNOWN_SESSIONS,
  );
  try {
    window.localStorage.setItem(KNOWN_SESSIONS_KEY, JSON.stringify(next));
  } catch (_err) {
    // Ignore localStorage restrictions
  }
}

function loadOrCreateSessionId() {
  try {
    const existing =
      window.localStorage.getItem(SESSION_STORAGE_KEY) ||
      window.sessionStorage.getItem(SESSION_STORAGE_KEY);
    if (existing && /^[A-Za-z0-9_-]{1,64}$/.test(existing)) {
      recordKnownSession(existing);
      return existing;
    }
  } catch (_err) {
    // Ignore storage restrictions
  }
  const fresh = createSessionId();
  saveSessionId(fresh);
  return fresh;
}

function saveSessionId(id) {
  recordKnownSession(id);
  try {
    window.localStorage.setItem(SESSION_STORAGE_KEY, id);
  } catch (_err) {
    // Ignore localStorage restrictions
  }
  try {
    window.sessionStorage.setItem(SESSION_STORAGE_KEY, id);
  } catch (_err) {
    // Ignore sessionStorage restrictions
  }
}

let sessionId = loadOrCreateSessionId();

function appendInlineFormatted(parent, text) {
  const parts = text.split(/(`[^`\n]+`)/g);
  for (const part of parts) {
    if (part.startsWith("`") && part.endsWith("`") && part.length >= 2) {
      const code = document.createElement("code");
      code.className = "msg-inline-code";
      code.textContent = part.slice(1, -1);
      parent.appendChild(code);
    } else if (part) {
      parent.appendChild(document.createTextNode(part));
    }
  }
}

function renderFormattedMessage(container, text) {
  container.textContent = "";
  const fenceRe = /```(?:[a-zA-Z0-9_+-]+)?\n([\s\S]*?)```/g;
  let lastIndex = 0;
  let match;
  while ((match = fenceRe.exec(text)) !== null) {
    if (match.index > lastIndex) {
      appendInlineFormatted(container, text.slice(lastIndex, match.index));
    }
    const pre = document.createElement("pre");
    pre.className = "msg-code-block";
    const code = document.createElement("code");
    code.textContent = match[1].replace(/\n$/, "");
    pre.appendChild(code);
    container.appendChild(pre);
    lastIndex = fenceRe.lastIndex;
  }
  if (lastIndex < text.length) {
    appendInlineFormatted(container, text.slice(lastIndex));
  }
}

function addMessage(text, who) {
  const div = document.createElement("div");
  div.className = `msg msg-${who}`;
  if (who === "assistant") {
    renderFormattedMessage(div, text);
  } else {
    div.textContent = text;
  }
  chatEl.appendChild(div);
  chatEl.scrollTop = chatEl.scrollHeight;
}

function stopSpeaking() {
  if ("speechSynthesis" in window) {
    window.speechSynthesis.cancel();
  }
}

async function parseJsonSafe(res) {
  try {
    return await res.json();
  } catch (_err) {
    return null;
  }
}

function setComposerDisabled(disabled) {
  textInput.disabled = disabled;
  sendBtn.disabled = disabled;
  micBtn.disabled = disabled || !speechSupported;
}

async function readChatStream(res, onEvent) {
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const processFrame = (frame) => {
    for (const line of frame.split("\n")) {
      if (!line.startsWith("data:")) continue;
      const raw = line.slice(5).trim();
      if (!raw) continue;
      try {
        onEvent(JSON.parse(raw));
      } catch (_err) {
        // Ignore malformed SSE payload frames
      }
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";
    for (const frame of frames) {
      processFrame(frame);
    }
  }
  buffer += decoder.decode().replace(/\r\n/g, "\n");
  if (buffer.trim()) {
    processFrame(buffer);
  }
}

async function sendMessage(text) {
  const trimmed = text.trim();
  if (!trimmed || isSending) return;

  isSending = true;
  addMessage(trimmed, "user");
  textInput.value = "";
  setComposerDisabled(true);

  const typingBubble = document.createElement("div");
  typingBubble.className = "msg msg-assistant";
  typingBubble.textContent = "Keerthi is typing…";
  chatEl.appendChild(typingBubble);
  chatEl.scrollTop = chatEl.scrollHeight;

  const controller = new AbortController();
  activeController = controller;
  let idleTimeoutId = null;
  const resetIdleTimeout = () => {
    window.clearTimeout(idleTimeoutId);
    idleTimeoutId = window.setTimeout(
      () => controller.abort("timeout"),
      STREAM_IDLE_TIMEOUT_MS,
    );
  };
  const overallTimeoutId = window.setTimeout(
    () => controller.abort("timeout"),
    MAX_REQUEST_TIMEOUT_MS,
  );
  resetIdleTimeout();
  let hasFinalized = false;

  try {
    const useStream = typeof ReadableStream !== "undefined";
    const endpoint = useStream ? "/api/chat/stream" : "/api/chat";
    const res = await fetch(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: trimmed, session_id: sessionId }),
      signal: controller.signal,
    });

    if (!res.ok) {
      const data = await parseJsonSafe(res);
      const errMsg =
        (data && (data.reply || data.error)) ||
        `Request failed (${res.status}).`;
      typingBubble.textContent = errMsg;
      hasFinalized = true;
      return;
    }

    if (useStream && res.body) {
      let streamedText = "";
      let streamReply = "";
      let streamError = "";
      let pendingDraft = null;
      let timerCreated = false;

      await readChatStream(res, (evt) => {
        resetIdleTimeout();
        if (evt.type === "delta" && typeof evt.text === "string") {
          streamedText += evt.text;
          typingBubble.textContent = streamedText;
          chatEl.scrollTop = chatEl.scrollHeight;
        } else if (evt.type === "email_draft" && evt.draft) {
          pendingDraft = evt.draft;
        } else if (evt.type === "timer_created") {
          timerCreated = true;
        } else if (evt.type === "done") {
          streamReply = evt.reply || streamedText;
        } else if (evt.type === "error") {
          streamError = evt.reply || evt.error || "Oops, something went wrong. Try again?";
        }
      });

      if (streamError) {
        typingBubble.textContent = streamError;
        hasFinalized = true;
        return;
      }

      const finalReply = streamReply || streamedText;
      if (finalReply) {
        renderFormattedMessage(typingBubble, finalReply);
        hasFinalized = true;
        if (pendingDraft) {
          renderEmailConfirmationCard(pendingDraft);
        }
        if (timerCreated) {
          loadTimers();
        }
        speak(finalReply);
      } else {
        typingBubble.textContent = "Oops, received an empty response. Try again?";
        hasFinalized = true;
      }
      return;
    }

    const data = await parseJsonSafe(res);
    if (data && data.reply) {
      renderFormattedMessage(typingBubble, data.reply);
      hasFinalized = true;
      if (data.email_draft) {
        renderEmailConfirmationCard(data.email_draft);
      }
      if (Array.isArray(data.timers) && data.timers.length) {
        loadTimers();
      }
      speak(data.reply);
    } else {
      typingBubble.textContent = "Oops, received an empty response. Try again?";
      hasFinalized = true;
    }
  } catch (err) {
    if (controller.signal.aborted && controller.signal.reason === "reset") {
      return;
    }
    if (
      (controller.signal.aborted && controller.signal.reason === "timeout") ||
      (err && err.name === "AbortError")
    ) {
      typingBubble.textContent = "Request timed out. Try again?";
      hasFinalized = true;
      return;
    }
    typingBubble.textContent = "Oops, something went wrong. Try again?";
    hasFinalized = true;
  } finally {
    window.clearTimeout(idleTimeoutId);
    window.clearTimeout(overallTimeoutId);
    if (activeController === controller) {
      activeController = null;
    }
    if (!hasFinalized) {
      typingBubble.remove();
    }
    isSending = false;
    setComposerDisabled(false);
    textInput.focus();
  }
}

function speak(text) {
  if (isVoiceMuted || !("speechSynthesis" in window)) return;

  const textWithoutEmoji = text
    .replace(/\p{Extended_Pictographic}/gu, "")
    .trim();
  if (!textWithoutEmoji) return;

  stopSpeaking();
  const utter = new SpeechSynthesisUtterance(textWithoutEmoji);
  utter.lang = LANG_OPTIONS[langIndex].code;
  utter.pitch = 1.3;
  utter.rate = 0.95;
  window.speechSynthesis.speak(utter);
}

if (SpeechRecognition) {
  const recognition = new SpeechRecognition();
  let isListening = false;

  const setListeningState = (listening) => {
    isListening = listening;
    micBtn.classList.toggle("listening", listening);
    micBtn.setAttribute("aria-pressed", listening ? "true" : "false");
    micBtn.setAttribute(
      "aria-label",
      listening ? "Stop voice input" : "Start voice input",
    );
    micBtn.title = listening ? "Click to stop" : "Click to talk";
  };

  recognition.continuous = false;
  recognition.interimResults = false;
  recognition.onresult = (event) => {
    const transcript = Array.from(event.results)
      .map((result) => result[0].transcript)
      .join("")
      .trim();
    if (transcript) {
      statusEl.textContent = "";
      sendMessage(transcript);
    } else {
      statusEl.textContent = SPEECH_ERROR_MSG;
    }
  };
  recognition.onerror = (event) => {
    if (event && event.error === "aborted") return;
    statusEl.textContent = SPEECH_ERROR_MSG;
  };
  recognition.onend = () => {
    setListeningState(false);
  };

  micBtn.addEventListener("click", () => {
    if (isListening) {
      statusEl.textContent = "";
      recognition.stop();
      setListeningState(false);
      return;
    }

    recognition.lang = LANG_OPTIONS[langIndex].code;
    setListeningState(true);
    statusEl.textContent = "Listening…";
    try {
      recognition.start();
    } catch (err) {
      setListeningState(false);
      statusEl.textContent = SPEECH_ERROR_MSG;
    }
  });
} else {
  micBtn.disabled = true;
  micBtn.title = "Speech recognition is not supported in this browser.";
}

composerForm.addEventListener("submit", (e) => {
  e.preventDefault();
  sendMessage(textInput.value);
});

textInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.isComposing || e.keyCode === 229)) {
    e.preventDefault();
  }
});

function updateLangButton() {
  const { label } = LANG_OPTIONS[langIndex];
  langBtn.textContent = label;
  langBtn.setAttribute("aria-label", `Switch voice language, current: ${label}`);
}

updateLangButton();
langBtn.addEventListener("click", () => {
  langIndex = (langIndex + 1) % LANG_OPTIONS.length;
  updateLangButton();
});

function updateVoiceButton() {
  voiceToggleBtn.textContent = isVoiceMuted ? "🔇" : "🔊";
  voiceToggleBtn.setAttribute("aria-pressed", isVoiceMuted ? "true" : "false");
  voiceToggleBtn.setAttribute(
    "aria-label",
    isVoiceMuted ? "Voice replies muted" : "Voice replies enabled",
  );
  voiceToggleBtn.title = isVoiceMuted
    ? "Unmute spoken replies"
    : "Mute spoken replies";
}

updateVoiceButton();
voiceToggleBtn.addEventListener("click", () => {
  isVoiceMuted = !isVoiceMuted;
  if (isVoiceMuted) {
    stopSpeaking();
  }
  try {
    window.localStorage.setItem(VOICE_MUTED_KEY, isVoiceMuted ? "1" : "0");
  } catch (_err) {
    // Ignore localStorage restrictions
  }
  updateVoiceButton();
});

function closePanels() {
  historyPanel.hidden = true;
  historyToggleBtn.setAttribute("aria-expanded", "false");
  timersPanel.hidden = true;
  timersToggleBtn.setAttribute("aria-expanded", "false");
  emailPanel.hidden = true;
  emailToggleBtn.setAttribute("aria-expanded", "false");
  syncTimerSchedulers();
}

function resetChatLog() {
  if (activeController) {
    activeController.abort("reset");
    activeController = null;
  }
  stopSpeaking();
  closePanels();
  while (chatEl.children.length > 1) {
    chatEl.removeChild(chatEl.lastElementChild);
  }
  textInput.value = "";
}

clearHistoryBtn.addEventListener("click", async () => {
  resetChatLog();
  try {
    const res = await fetch(
      `/api/messages?session_id=${encodeURIComponent(sessionId)}`,
      { method: "DELETE" },
    );
    statusEl.textContent = res.ok
      ? "Chat history cleared"
      : "Could not clear saved history";
  } catch (_err) {
    statusEl.textContent = "Could not clear saved history";
  }
  textInput.focus();
});

newChatBtn.addEventListener("click", () => {
  resetChatLog();
  sessionId = createSessionId();
  saveSessionId(sessionId);
  timerLabelInput.value = "";
  emailToInput.value = "";
  emailSubjectInput.value = "";
  emailBodyInput.value = "";
  statusEl.textContent = "";
  renderTimers([]);
  textInput.focus();
});

let activeTimers = [];
let timerLabelNodes = [];
let pollIntervalId = null;
let countdownIntervalId = null;

function formatRemaining(dueAtSeconds) {
  const diffSec = Math.max(0, Math.round(dueAtSeconds - Date.now() / 1000));
  if (diffSec < 60) return `${diffSec}s`;
  const mins = Math.floor(diffSec / 60);
  const secs = diffSec % 60;
  return secs ? `${mins}m ${secs}s` : `${mins}m`;
}

function updateTimerCountdowns() {
  for (const entry of timerLabelNodes) {
    entry.span.textContent = `${entry.label} (${formatRemaining(entry.dueAt)})`;
  }
}

function syncTimerSchedulers() {
  const isVisible = !document.hidden;
  const hasTimers = activeTimers.length > 0;

  if (hasTimers && isVisible) {
    if (pollIntervalId === null) {
      pollIntervalId = window.setInterval(pollFiredTimers, TIMER_POLL_INTERVAL_MS);
    }
  } else if (pollIntervalId !== null) {
    window.clearInterval(pollIntervalId);
    pollIntervalId = null;
  }

  if (hasTimers && isVisible && !timersPanel.hidden) {
    if (countdownIntervalId === null) {
      countdownIntervalId = window.setInterval(updateTimerCountdowns, 1000);
    }
  } else if (countdownIntervalId !== null) {
    window.clearInterval(countdownIntervalId);
    countdownIntervalId = null;
  }
}

function renderTimers(timers) {
  activeTimers = Array.isArray(timers) ? timers : [];
  timerLabelNodes = [];
  timerListEl.textContent = "";
  if (!activeTimers.length) {
    const empty = document.createElement("li");
    empty.className = "timer-unit";
    empty.textContent = "No active timers.";
    timerListEl.appendChild(empty);
    syncTimerSchedulers();
    return;
  }

  for (const timer of activeTimers) {
    const li = document.createElement("li");
    li.className = "timer-item";

    const labelSpan = document.createElement("span");
    labelSpan.textContent = `${timer.label} (${formatRemaining(timer.due_at)})`;
    timerLabelNodes.push({ span: labelSpan, label: timer.label, dueAt: timer.due_at });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "timer-del-btn";
    delBtn.textContent = "×";
    delBtn.setAttribute("aria-label", `Cancel timer ${timer.label}`);
    delBtn.addEventListener("click", async () => {
      try {
        const res = await fetch(
          `/api/timers/${encodeURIComponent(timer.id)}?session_id=${encodeURIComponent(sessionId)}`,
          { method: "DELETE" },
        );
        if (res.ok) {
          loadTimers();
        }
      } catch (_err) {
        statusEl.textContent = "Could not cancel timer";
      }
    });

    li.appendChild(labelSpan);
    li.appendChild(delBtn);
    timerListEl.appendChild(li);
  }
  syncTimerSchedulers();
}

async function loadMessages() {
  try {
    const res = await fetch(
      `/api/messages?session_id=${encodeURIComponent(sessionId)}`,
    );
    const data = await parseJsonSafe(res);
    if (!res.ok || !data || !Array.isArray(data.messages)) return;
    for (const msg of data.messages) {
      if (msg.role === "user" || msg.role === "assistant") {
        addMessage(msg.content, msg.role);
      }
    }
  } catch (_err) {
    // Keep default greeting on load error
  }
}

async function loadTimers() {
  try {
    const res = await fetch(
      `/api/timers?session_id=${encodeURIComponent(sessionId)}`,
    );
    const data = await parseJsonSafe(res);
    if (res.ok && data && Array.isArray(data.timers)) {
      renderTimers(data.timers);
    }
  } catch (_err) {
    // Ignore transient timer fetch failures
  }
}

async function pollFiredTimers() {
  try {
    const res = await fetch("/api/timers/poll", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId }),
    });
    const data = await parseJsonSafe(res);
    if (!res.ok || !data || !Array.isArray(data.fired) || !data.fired.length) {
      return;
    }
    for (const timer of data.fired) {
      const notice = `⏰ Timer done: ${timer.label}`;
      addMessage(notice, "system");
      speak(`Timer done: ${timer.label}`);
    }
    loadTimers();
  } catch (_err) {
    // Ignore transient timer poll failures
  }
}

async function loadSessionHistory() {
  historyListEl.textContent = "";
  const ids = loadKnownSessions();
  if (!ids.length) {
    const empty = document.createElement("li");
    empty.className = "timer-unit";
    empty.textContent = "No saved conversations yet.";
    historyListEl.appendChild(empty);
    return;
  }

  try {
    const res = await fetch("/api/sessions/summaries", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_ids: ids }),
    });
    const data = await parseJsonSafe(res);
    const sessions = res.ok && data && Array.isArray(data.sessions) ? data.sessions : [];
    if (!sessions.length) {
      const empty = document.createElement("li");
      empty.className = "timer-unit";
      empty.textContent = "No saved conversations yet.";
      historyListEl.appendChild(empty);
      return;
    }

    for (const s of sessions) {
      const li = document.createElement("li");
      li.className = "timer-item";

      const switchBtn = document.createElement("button");
      switchBtn.type = "button";
      switchBtn.className = "history-item-btn";
      switchBtn.textContent = s.preview || "(empty conversation)";
      switchBtn.title = s.preview || s.session_id;
      switchBtn.addEventListener("click", async () => {
        resetChatLog();
        sessionId = s.session_id;
        saveSessionId(sessionId);
        statusEl.textContent = "";
        await loadMessages();
        await loadTimers();
        textInput.focus();
      });

      const meta = document.createElement("span");
      meta.className = "history-item-meta";
      meta.textContent =
        s.session_id === sessionId
          ? `current · ${s.message_count}`
          : `${s.message_count} msgs`;

      li.appendChild(switchBtn);
      li.appendChild(meta);
      historyListEl.appendChild(li);
    }
  } catch (_err) {
    const errLi = document.createElement("li");
    errLi.className = "timer-unit";
    errLi.textContent = "Could not load conversation history.";
    historyListEl.appendChild(errLi);
  }
}

historyToggleBtn.addEventListener("click", () => {
  const shouldOpen = historyPanel.hidden;
  closePanels();
  if (shouldOpen) {
    historyPanel.hidden = false;
    historyToggleBtn.setAttribute("aria-expanded", "true");
    loadSessionHistory();
  }
});

timersToggleBtn.addEventListener("click", () => {
  const shouldOpen = timersPanel.hidden;
  closePanels();
  if (shouldOpen) {
    timersPanel.hidden = false;
    timersToggleBtn.setAttribute("aria-expanded", "true");
    syncTimerSchedulers();
    loadTimers();
    timerLabelInput.focus();
  }
});

emailToggleBtn.addEventListener("click", () => {
  const shouldOpen = emailPanel.hidden;
  closePanels();
  if (shouldOpen) {
    emailPanel.hidden = false;
    emailToggleBtn.setAttribute("aria-expanded", "true");
    emailToInput.focus();
  }
});

function renderEmailConfirmationCard(draft) {
  const card = document.createElement("div");
  card.className = "email-confirm-card";

  const title = document.createElement("strong");
  title.textContent = "Confirm Email Before Sending";

  const toLine = document.createElement("div");
  toLine.className = "email-confirm-meta";
  toLine.textContent = `To: ${draft.recipient}`;

  const subjectLine = document.createElement("div");
  subjectLine.className = "email-confirm-meta";
  subjectLine.textContent = `Subject: ${draft.subject}`;

  const bodyEl = document.createElement("div");
  bodyEl.className = "email-confirm-body";
  bodyEl.textContent = draft.body;

  const stateEl = document.createElement("div");
  stateEl.className = "email-confirm-meta";

  const actions = document.createElement("div");
  actions.className = "email-confirm-actions";

  const confirmBtn = document.createElement("button");
  confirmBtn.type = "button";
  confirmBtn.className = "confirm-send-btn";
  confirmBtn.textContent = "Confirm & Send";

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "confirm-cancel-btn";
  cancelBtn.textContent = "Cancel";

  confirmBtn.addEventListener("click", async () => {
    confirmBtn.disabled = true;
    cancelBtn.disabled = true;
    stateEl.textContent = "Sending…";
    try {
      const res = await fetch("/api/emails/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: sessionId,
          draft_id: draft.id,
          confirm_token: draft.confirm_token,
        }),
      });
      const data = await parseJsonSafe(res);
      if (!res.ok) {
        stateEl.textContent =
          data && data.error === "email_not_configured"
            ? "SMTP credentials are not configured on the server."
            : (data && data.error) || "Could not send email.";
        if (res.status === 503 || res.status === 502) {
          confirmBtn.disabled = false;
          cancelBtn.disabled = false;
        }
        return;
      }
      stateEl.textContent = "✅ Email sent.";
      actions.remove();
    } catch (_err) {
      stateEl.textContent = "Network error while sending email.";
      confirmBtn.disabled = false;
      cancelBtn.disabled = false;
    }
  });

  cancelBtn.addEventListener("click", async () => {
    confirmBtn.disabled = true;
    cancelBtn.disabled = true;
    try {
      await fetch(
        `/api/emails/drafts/${encodeURIComponent(draft.id)}?session_id=${encodeURIComponent(sessionId)}`,
        { method: "DELETE" },
      );
    } catch (_err) {
      // Mark cancelled locally even if network fails
    }
    stateEl.textContent = "Cancelled.";
    actions.remove();
  });

  actions.appendChild(confirmBtn);
  actions.appendChild(cancelBtn);
  card.appendChild(title);
  card.appendChild(toLine);
  card.appendChild(subjectLine);
  card.appendChild(bodyEl);
  card.appendChild(stateEl);
  card.appendChild(actions);
  chatEl.appendChild(card);
  chatEl.scrollTop = chatEl.scrollHeight;
}

emailForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const to = emailToInput.value.trim();
  const subject = emailSubjectInput.value.trim();
  const body = emailBodyInput.value.trim();
  if (!to || !subject || !body) return;

  try {
    const res = await fetch("/api/emails/draft", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, to, subject, body }),
    });
    const data = await parseJsonSafe(res);
    if (!res.ok) {
      statusEl.textContent = (data && data.error) || "Could not prepare draft";
      return;
    }
    emailToInput.value = "";
    emailSubjectInput.value = "";
    emailBodyInput.value = "";
    emailPanel.hidden = true;
    emailToggleBtn.setAttribute("aria-expanded", "false");
    statusEl.textContent = "Email draft ready for confirmation";
    if (data && data.draft) {
      renderEmailConfirmationCard(data.draft);
    }
  } catch (_err) {
    statusEl.textContent = "Could not prepare draft";
  }
});

timerForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const label = timerLabelInput.value.trim();
  const minutes = Number(timerMinutesInput.value);
  if (!label || !Number.isFinite(minutes) || minutes <= 0) return;

  try {
    const res = await fetch("/api/timers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        session_id: sessionId,
        label,
        delay_seconds: Math.round(minutes * 60),
      }),
    });
    const data = await parseJsonSafe(res);
    if (!res.ok) {
      statusEl.textContent = (data && data.error) || "Could not create timer";
      return;
    }
    timerLabelInput.value = "";
    statusEl.textContent = `Timer set for ${minutes} min`;
    loadTimers();
  } catch (_err) {
    statusEl.textContent = "Could not create timer";
  }
});

document.addEventListener("visibilitychange", () => {
  syncTimerSchedulers();
  if (!document.hidden && activeTimers.length > 0) {
    pollFiredTimers();
  }
});

loadMessages();
pollFiredTimers();
loadTimers();
