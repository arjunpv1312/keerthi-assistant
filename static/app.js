const chatEl = document.getElementById("chat");
const textInput = document.getElementById("textInput");
const sendBtn = document.getElementById("sendBtn");
const micBtn = document.getElementById("micBtn");
const langBtn = document.getElementById("langBtn");
const statusEl = document.getElementById("status");
const newChatBtn = document.getElementById("newChatBtn");

const LANGS = ["en-IN", "ml-IN", "ta-IN", "hi-IN"];
let langIndex = 0;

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

async function sendMessage(text) {
  if (!text.trim()) return;

  addMessage(text, "user");
  textInput.value = "";
  textInput.disabled = true;
  sendBtn.disabled = true;

  const typingBubble = document.createElement("div");
  typingBubble.className = "msg msg-assistant";
  typingBubble.textContent = "Keerthi is typing…";
  chatEl.appendChild(typingBubble);
  chatEl.scrollTop = chatEl.scrollHeight;

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text, session_id: sessionId }),
    });
    const data = await res.json();

    if (!res.ok) {
      addMessage(data.reply || "Something went wrong.", "assistant");
      return;
    }

    if (data.reply) {
      addMessage(data.reply, "assistant");
      speak(data.reply);
    }
  } catch (err) {
    addMessage("Oops, something went wrong. Try again?", "assistant");
  } finally {
    typingBubble.remove();
    textInput.disabled = false;
    sendBtn.disabled = false;
    textInput.focus();
  }
}

function speak(text) {
  if (!("speechSynthesis" in window)) return;

  const textWithoutEmoji = text
    .replace(/\p{Extended_Pictographic}/gu, "")
    .trim();
  if (!textWithoutEmoji) return;

  const utter = new SpeechSynthesisUtterance(textWithoutEmoji);
  utter.lang = LANGS[langIndex];
  utter.pitch = 1.3;
  utter.rate = 0.95;
  window.speechSynthesis.speak(utter);
}

const SpeechRecognition =
  window.SpeechRecognition || window.webkitSpeechRecognition;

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
      statusEl.textContent = "Didn't catch that, try again";
    }
  };
  recognition.onerror = () => {
    statusEl.textContent = "Didn't catch that, try again";
  };
  recognition.onend = () => {
    isListening = false;
    micBtn.classList.remove("listening");
  };

  micBtn.addEventListener("click", () => {
    if (isListening) return;

    recognition.lang = LANGS[langIndex];
    isListening = true;
    micBtn.classList.add("listening");
    statusEl.textContent = "Listening…";
    try {
      recognition.start();
    } catch (err) {
      isListening = false;
      micBtn.classList.remove("listening");
      statusEl.textContent = "Didn't catch that, try again";
    }
  });
} else {
  micBtn.disabled = true;
  micBtn.title = "Speech recognition is not supported in this browser.";
}

sendBtn.addEventListener("click", () => sendMessage(textInput.value));

textInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") sendMessage(textInput.value);
});

langBtn.addEventListener("click", () => {
  langIndex = (langIndex + 1) % LANGS.length;
  const labels = ["EN", "ML", "TA", "HI"];
  langBtn.textContent = labels[langIndex];
});

newChatBtn.addEventListener("click", () => {
  sessionId = createSessionId();
  while (chatEl.children.length > 1) {
    chatEl.removeChild(chatEl.lastElementChild);
  }
  textInput.value = "";
  statusEl.textContent = "";
  textInput.focus();
});
