const chatEl = document.getElementById("chat");
const textInput = document.getElementById("textInput");
const sendBtn = document.getElementById("sendBtn");
const micBtn = document.getElementById("micBtn");
const langBtn = document.getElementById("langBtn");

const LANGS = ["en-IN", "ml-IN", "ta-IN", "hi-IN"];
let langIndex = 0;

const sessionId = `session-${Date.now()}`;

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
    if (transcript) sendMessage(transcript);
  };
  recognition.onerror = () => {
    addMessage("Voice input failed. Try again?", "assistant");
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
    try {
      recognition.start();
    } catch (err) {
      isListening = false;
      micBtn.classList.remove("listening");
      addMessage("Voice input couldn't start. Try again?", "assistant");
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
