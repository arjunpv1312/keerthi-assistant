const chatEl = document.getElementById("chat");
const textInput = document.getElementById("textInput");
const sendBtn = document.getElementById("sendBtn");
const micBtn = document.getElementById("micBtn");
const langBtn = document.getElementById("langBtn");
const statusEl = document.getElementById("status");
const newChatBtn = document.getElementById("newChatBtn");

const LANG_OPTIONS = [
  { code: "en-IN", label: "EN" },
  { code: "ml-IN", label: "ML" },
  { code: "ta-IN", label: "TA" },
  { code: "hi-IN", label: "HI" },
];
const SPEECH_ERROR_MSG = "Didn't catch that, try again";
const REQUEST_TIMEOUT_MS = 25000;
const SpeechRecognition =
  window.SpeechRecognition || window.webkitSpeechRecognition;
const speechSupported = Boolean(SpeechRecognition);
let langIndex = 0;
let isSending = false;
let activeController = null;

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

let sessionId = createSessionId();

function addMessage(text, who) {
  const div = document.createElement("div");
  div.className = `msg msg-${who}`;
  div.textContent = text;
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
  const timeoutId = window.setTimeout(
    () => controller.abort("timeout"),
    REQUEST_TIMEOUT_MS,
  );

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: trimmed, session_id: sessionId }),
      signal: controller.signal,
    });
    const data = await parseJsonSafe(res);

    if (!res.ok) {
      const errMsg =
        (data && (data.reply || data.error)) ||
        `Request failed (${res.status}).`;
      addMessage(errMsg, "assistant");
      return;
    }

    if (data && data.reply) {
      addMessage(data.reply, "assistant");
      speak(data.reply);
    } else {
      addMessage("Oops, received an empty response. Try again?", "assistant");
    }
  } catch (err) {
    if (controller.signal.aborted && controller.signal.reason === "reset") {
      return;
    }
    if (
      (controller.signal.aborted && controller.signal.reason === "timeout") ||
      (err && err.name === "AbortError")
    ) {
      addMessage("Request timed out. Try again?", "assistant");
      return;
    }
    addMessage("Oops, something went wrong. Try again?", "assistant");
  } finally {
    window.clearTimeout(timeoutId);
    if (activeController === controller) {
      activeController = null;
    }
    typingBubble.remove();
    isSending = false;
    setComposerDisabled(false);
    textInput.focus();
  }
}

function speak(text) {
  if (!("speechSynthesis" in window)) return;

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
  recognition.onerror = () => {
    statusEl.textContent = SPEECH_ERROR_MSG;
  };
  recognition.onend = () => {
    isListening = false;
    micBtn.classList.remove("listening");
  };

  micBtn.addEventListener("click", () => {
    if (isListening) return;

    recognition.lang = LANG_OPTIONS[langIndex].code;
    isListening = true;
    micBtn.classList.add("listening");
    statusEl.textContent = "Listening…";
    try {
      recognition.start();
    } catch (err) {
      isListening = false;
      micBtn.classList.remove("listening");
      statusEl.textContent = SPEECH_ERROR_MSG;
    }
  });
} else {
  micBtn.disabled = true;
  micBtn.title = "Speech recognition is not supported in this browser.";
}

sendBtn.addEventListener("click", () => sendMessage(textInput.value));

textInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault();
    sendMessage(textInput.value);
  }
});

langBtn.textContent = LANG_OPTIONS[langIndex].label;
langBtn.addEventListener("click", () => {
  langIndex = (langIndex + 1) % LANG_OPTIONS.length;
  langBtn.textContent = LANG_OPTIONS[langIndex].label;
});

newChatBtn.addEventListener("click", () => {
  if (activeController) {
    activeController.abort("reset");
    activeController = null;
  }
  stopSpeaking();
  sessionId = createSessionId();
  while (chatEl.children.length > 1) {
    chatEl.removeChild(chatEl.lastElementChild);
  }
  textInput.value = "";
  statusEl.textContent = "";
  textInput.focus();
});
