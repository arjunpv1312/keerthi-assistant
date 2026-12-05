const chatEl = document.getElementById("chat");
const textInput = document.getElementById("textInput");
const sendBtn = document.getElementById("sendBtn");
const micBtn = document.getElementById("micBtn");
const langBtn = document.getElementById("langBtn");

const LANGS = ["en-IN", "ml-IN", "ta-IN", "hi-IN"];
let langIndex = 0;

const sessionId = `session-${Date.now()}`;

// ============================================================================
// Chat UI
// ============================================================================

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

    if (data.reply) {
      addMessage(data.reply, "assistant");
      speak(data.reply);
    }
  } catch (err) {
    addMessage("Oops, something went wrong. Try again?", "assistant");
  }
}

// ============================================================================
// Voice Output (Text-to-Speech)
// ============================================================================

function speak(text) {
  if (!("speechSynthesis" in window)) return;
  
  // Remove emojis before speaking
  const textWithoutEmoji = text.replace(/[\p{Emoji}]/gu, "").trim();
  
  if (!textWithoutEmoji) return;
  
  const utter = new SpeechSynthesisUtterance(textWithoutEmoji);
  utter.lang = LANGS[langIndex];
  utter.pitch = 1.3;   // More feminine
  utter.rate = 0.95;   // Clear speed
  utter.volume = 0.9;
  window.speechSynthesis.speak(utter);
}

// ============================================================================
// Voice Input (Speech-to-Text) — Google Cloud STT via MediaRecorder
// ============================================================================

let mediaRecorder;
let audioChunks = [];
let isRecording = false;

if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
  micBtn.addEventListener("click", async () => {
    if (isRecording) {
      // Stop recording
      mediaRecorder.stop();
      isRecording = false;
      micBtn.classList.remove("listening");
      return;
    }
    
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaRecorder = new MediaRecorder(stream);
      audioChunks = [];
      isRecording = true;
      
      mediaRecorder.ondataavailable = (e) => audioChunks.push(e.data);
      
      mediaRecorder.onstop = async () => {
        const audioBlob = new Blob(audioChunks, { type: "audio/webm" });
        const reader = new FileReader();
        
        reader.onload = async () => {
          const base64 = reader.result.split(',')[1];
          
          try {
            // Call Cloud STT endpoint
            const res = await fetch("/api/transcribe", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ audio: base64 }),
            });
            const data = await res.json();
            
            if (data.transcript) {
              sendMessage(data.transcript);
            } else if (data.error) {
              addMessage(`Error: ${data.error}`, "assistant");
            }
          } catch (err) {
            addMessage("Transcription failed. Try again?", "assistant");
          }
        };
        
        reader.readAsDataURL(audioBlob);
        
        // Stop the audio stream
        stream.getTracks().forEach(track => track.stop());
      };
      
      micBtn.classList.add("listening");
      mediaRecorder.start();
    } catch (err) {
      addMessage("Microphone access denied. Check browser permissions.", "assistant");
      micBtn.classList.remove("listening");
    }
  });
} else {
  micBtn.disabled = true;
  micBtn.title = "Microphone not supported in this browser.";
}

// ============================================================================
// Event Listeners
// ============================================================================

sendBtn.addEventListener("click", () => sendMessage(textInput.value));

textInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") sendMessage(textInput.value);
});

langBtn.addEventListener("click", () => {
  langIndex = (langIndex + 1) % LANGS.length;
  const labels = ["EN", "ML", "TA", "HI"];
  langBtn.textContent = labels[langIndex];
});