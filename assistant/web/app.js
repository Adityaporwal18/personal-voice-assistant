// The web app for the Personal Voice Assistant.
//
// It talks to the laptop backend in two ways:
//   - normal requests to /api/... (each one carries this device's token)
//   - one live connection (/ws) on which the backend pushes events and sound

import { Orb } from "./orb.js";

const $ = (id) => document.getElementById(id);
const esc = (text) => String(text ?? "").replace(/[&<>"']/g, (ch) => (
  { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));

const store = {
  token: null,
  me: { id: "", name: "", local: false },
  info: null,          // answer of /api/state
  settings: {},
  choices: {},
  serverState: "idle", // what the backend says this device's request is doing
  recording: false,    // this browser is recording the microphone
  playing: false,      // this browser is playing a spoken reply
  replyText: "",
  cameraMode: "describe",
  activityFilter: "all",
};

const orb = new Orb($("orb"));

// --- talking to the backend ----------------------------------------------------

async function api(path, { method = "GET", body } = {}) {
  const headers = { Authorization: `Bearer ${store.token}` };
  let payload = body;
  if (body && !(body instanceof FormData) && !(body instanceof Blob)) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const response = await fetch(path, { method, headers, body: payload });
  if (!response.ok) {
    let detail = response.statusText;
    try { detail = (await response.json()).detail || detail; } catch { /* not JSON */ }
    const error = new Error(typeof detail === "string" ? detail : "The request failed.");
    error.status = response.status;
    throw error;
  }
  return response.json();
}

let toastTimer = null;
function toast(message, bad = false) {
  const box = $("toast");
  box.textContent = message;
  box.classList.toggle("bad", bad);
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidden = true; }, bad ? 6000 : 3500);
}

async function run(work) {
  try { return await work(); } catch (error) { toast(error.message, true); return null; }
}

// --- start-up ----------------------------------------------------------------------

async function fetchLaptopToken() {
  try {
    const response = await fetch("/api/local-token");
    if (response.ok) return (await response.json()).token;
  } catch { /* not the laptop */ }
  return null;
}

async function start() {
  // A phone gets its token from the pairing link: https://laptop:port/#token=...
  const fromLink = new URLSearchParams(location.hash.slice(1)).get("token");
  if (fromLink) {
    localStorage.setItem("token", fromLink);
    history.replaceState(null, "", location.pathname);
  }
  store.token = localStorage.getItem("token") || await fetchLaptopToken();
  if (!store.token) { $("gate").hidden = false; return; }

  try {
    await loadState();
  } catch (error) {
    if (error.status !== 401) { toast(error.message, true); return; }
    // The saved token is no longer valid. The laptop can fetch a new one.
    localStorage.removeItem("token");
    store.token = await fetchLaptopToken();
    if (!store.token) { $("gate").hidden = false; return; }
    await loadState();
  }
  localStorage.setItem("token", store.token);
  connect();
  refreshSystem();
  setInterval(refreshSystem, 5000);
  setInterval(tickClock, 1000);
  tickClock();
  if ("serviceWorker" in navigator && window.isSecureContext) {
    navigator.serviceWorker.register("sw.js").catch(() => {});
  }
}

async function loadState() {
  store.info = await api("/api/state");
  store.me = store.info.device;
  store.serverState = store.info.state;
  applyIdentity(store.info.name, store.info.accent);
  renderBadges();
  renderParts();
  renderSecurity();
  showPending(store.info.pending);
  updateOrb();
  // Controls that only work on the laptop are switched off on a phone.
  document.querySelectorAll(".laptop-only").forEach((el) => { el.disabled = !store.me.local; });
  document.querySelectorAll(".laptop-only-block").forEach((el) => el.classList.toggle("off", !store.me.local));
}

function applyIdentity(name, accent) {
  document.title = name;
  document.documentElement.dataset.accent = accent;
  orb.refreshColor();
  $("command-input").placeholder = store.me.local
    ? `Type a command, or say "Hey ${name}"`
    : "Type a command, or tap the mic";
}

// --- the live connection --------------------------------------------------------------

let socket = null;
function connect() {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${scheme}://${location.host}/ws`);
  socket.binaryType = "arraybuffer";
  socket.onopen = () => {
    socket.send(JSON.stringify({ token: store.token }));
    missedConnections = 0;
    if (store.stopped) backOnline();
  };
  socket.onmessage = (message) => {
    if (typeof message.data === "string") onEvent(JSON.parse(message.data));
    else { queueSound(message.data, nextSoundNumber); nextSoundNumber = null; }
  };
  socket.onclose = () => {
    // The assistant was stopped (Quit, Control+C, or its Terminal window was
    // closed). Say so, and keep trying: when it is started again, this page
    // connects by itself.
    missedConnections += 1;
    if (missedConnections >= 2 && !store.stopped) showStopped();
    connectionLost();
    setTimeout(connect, store.stopped ? 3000 : 1500);
  };
}
let missedConnections = 0;
let nextSoundNumber = null;   // the number of the piece of sound that arrives next
setInterval(() => { if (socket?.readyState === 1) socket.send("ping"); }, 25000);

const mine = (event) => event.device === store.me.id;

function onEvent(event) {
  switch (event.type) {
    case "hello":
      store.serverState = event.state;
      updateOrb();
      connectionBack();
      break;
    case "sound_next":
      nextSoundNumber = event.n;
      break;
    case "stop_sound":
      stopSound();
      break;
    case "conversation":
      // Nobody spoke any more: the laptop has stopped listening to this device.
      if (mine(event) && !event.on) endConversation(false);
      break;
    case "state":
      if (mine(event)) { store.serverState = event.state; updateOrb(); }
      break;
    case "level":
      if (store.serverState === "listening") orb.setLevel(event.level);
      break;
    case "partial":
      // The words so far, while the user is still speaking.
      if (mine(event) && currentState() === "listening") {
        $("t-heard").textContent = `${event.text} …`;
        $("t-heard").classList.add("partial");
      }
      break;
    case "heard":
      if (mine(event)) beginExchange(event.text);
      break;
    case "reply_part":
      if (mine(event)) appendReply(event.text);
      break;
    case "reply_reset":
      if (mine(event)) { store.replyText = ""; $("t-reply").textContent = ""; }
      break;
    case "action":
      break;   // chips are drawn from the final reply
    case "reply":
      if (mine(event)) finishExchange(event);
      break;
    case "stopped":
      if (mine(event)) { stopSound(); $("t-reply").classList.remove("streaming"); }
      break;
    case "rejected":
      if (mine(event)) notice(event.pin_needed
        ? "Three voice checks in a row failed. Voice commands are off until you type your PIN on the Security screen."
        : `I did not recognise your voice (score ${Number(event.score).toFixed(2)}). Open Security and type your PIN to continue.`);
      break;
    case "reminder":
      toast(event.text);
      notice(event.text);
      break;
    case "status":
      if (store.info) { store.info.parts = event; renderParts(); }
      break;
    case "microphone":
      if (store.info) { store.info.parts.microphone_silent = event.silent; renderParts(); }
      break;
    case "settings":
      applyIdentity(event.name, event.accent);
      $("p-mode").textContent = event.mode;
      if (store.info && event.silent !== undefined) {
        store.info.silent_mode = event.silent;
        store.info.mic_muted = !!event.mic_muted;
        renderBadges();
        renderParts();
      }
      break;
    case "interrupted":
      if (mine(event)) stopSound();
      break;
    case "wake_heard":
      showWakeHeard(event);
      break;
    case "mic_level":
      showMicLevel(event);
      break;
    case "intruder":
      // Shown on every device, the paired phones too.
      toast("Intruder alert: someone who is not you tried to give a command. See the Security screen.", true);
      notice("Intruder alert: a voice or face that is not yours tried to give a command. The photo and sound are on the Security screen.");
      if (activeScreen() === "security") loadIntruders();
      break;
    case "health":
      // The microphone or the wake listener was restarted, or could not be.
      toast(event.detail, event.status !== "done");
      break;
    case "learned":
      if (mine(event)) toast(`Learned for next time: "${event.heard}" means "${event.meant}".`);
      break;
    case "quit":
      showStopped();
      break;
    case "error":
      toast(event.message, true);
      break;
  }
}

// --- home: transcript ----------------------------------------------------------------------

function beginExchange(heard) {
  $("t-heard").textContent = heard;
  $("t-heard").classList.remove("partial");
  $("t-understood").hidden = true;
  $("t-reply").textContent = "";
  $("t-reply").classList.add("streaming");
  $("t-actions").innerHTML = "";
  $("t-notice").hidden = true;
  $("t-confirm").hidden = true;
  store.replyText = "";
}

function appendReply(piece) {
  store.replyText += piece;
  $("t-reply").textContent = store.replyText;
  $("t-reply").classList.add("streaming");
}

function chipsHtml(actions) {
  return (actions || []).map((action) => (
    `<span class="chip ${esc(action.status)}" title="${esc(action.message)}">`
    + `${esc(action.action.replaceAll("_", " "))} · ${esc(action.status)}</span>`)).join("");
}

function finishExchange(reply) {
  if (reply.heard !== undefined && reply.heard !== "" ) $("t-heard").textContent = reply.heard;
  $("t-reply").textContent = reply.text || "";
  $("t-reply").classList.remove("streaming");
  // When a misheard name was repaired, show what the command became.
  $("t-understood").hidden = !reply.understood;
  if (reply.understood) $("t-understood").innerHTML = `understood as: <b>${esc(reply.understood)}</b>`;
  $("t-actions").innerHTML = chipsHtml(reply.actions);
  showPending(reply.pending);
  if (reply.provider) $("p-provider").textContent = reply.provider;
  if (reply.ui?.screen === "camera") {
    showScreen("camera");
    if (reply.ui.question) $("camera-question").value = reply.ui.question;
    if (reply.ui.mode) setCameraMode(reply.ui.mode);
  }
  if (reply.ui?.need_pin) notice("Open Security and type your PIN, then ask again.");
}

function showPending(pending) {
  const waiting = pending && pending.device === store.me.id;
  $("t-confirm").hidden = !waiting;
  if (waiting) $("t-confirm-text").textContent = `Should I ${pending.what}?`;
}

// Small signs under the orb: things the user should not forget are switched on.
function renderBadges() {
  $("badge-silent").hidden = !store.info?.silent_mode;
  if ($("set-silent_mode")) $("set-silent_mode").checked = !!store.info?.silent_mode;
  $("badge-muted").hidden = !store.info?.mic_muted;
  if ($("set-mic_muted")) $("set-mic_muted").checked = !!store.info?.mic_muted;
  $("mic-button").classList.toggle("muted", !!store.info?.mic_muted);
}

$("badge-muted").addEventListener("click", async () => {
  if (!store.me.local) { toast("Unmute the microphone on the laptop itself."); return; }
  await run(() => api("/api/mic/mute", { method: "POST", body: { muted: false } }));
});

$("badge-silent").addEventListener("click", async () => {
  if (await saveSetting("silent_mode", false)) toast("I am speaking again.");
});

function notice(text) {
  $("t-notice").textContent = text;
  $("t-notice").hidden = !text;
}

// --- home: the orb state ---------------------------------------------------------------------

function currentState() {
  if (store.playing) return "speaking";
  // In a conversation the microphone stays open between a reply and the follow-up.
  if (conversation.on && store.serverState === "idle") return "listening";
  return store.serverState;
}

function updateOrb() {
  const state = currentState();
  orb.setState(state);
  const name = store.info?.name || "Assistant";
  const parts = store.info?.parts || {};
  const wakeWorks = usesLaptopMic() && parts.wake && !parts.microphone_silent;
  const idleLine = store.stopped ? "Not running"
    : store.info?.mic_muted && store.me.local ? "Microphone muted"
    : wakeWorks ? `Say "Hey ${name}"` : "Tap to talk";
  $("state-line").textContent = conversation.on && conversation.lostAt ? "Connecting again"
    : {
      idle: store.info?.parts?.loading ? "Loading the voice models" : idleLine,
      listening: "Listening",
      thinking: "Thinking",
      speaking: "Speaking",
    }[state];
  document.body.dataset.state = state;
  $("stop-button").hidden = state === "idle";
  $("mic-button").classList.toggle("live", state === "listening");
  renderTalkButton(state);
}

// The big button under the sphere. On a phone it starts and ends the conversation.
function renderTalkButton(state) {
  const button = $("talk-button");
  const here = !usesLaptopMic();          // this browser's own microphone is used
  button.hidden = !store.info || store.stopped || (store.me.local && !here);
  button.classList.toggle("on", conversation.on);
  button.dataset.state = state;
  $("talk-button-label").textContent = conversation.on ? "End conversation" : "Start talking";
  $("talk-button-hint").textContent = conversation.on
    ? { listening: "I am listening. Just speak.", thinking: "One moment.",
        speaking: "Speak to interrupt me.", idle: "I am listening. Just speak." }[state]
    : "One tap. Then just talk: I keep listening after each answer.";
}

// --- home: talking ---------------------------------------------------------------------------

let audioContext = null;
function getAudioContext() {
  audioContext ??= new (window.AudioContext || window.webkitAudioContext)();
  if (audioContext.state !== "running") audioContext.resume().catch(() => {});
  return audioContext;
}

// True when the laptop's own microphone listens for this page (the laptop's browser,
// with the microphone loop running). Otherwise this browser's microphone is used.
function usesLaptopMic() {
  return !!(store.me.local && store.info?.parts?.microphone);
}

async function talk() {
  if (usesLaptopMic()) {
    const state = currentState();
    if (state === "thinking" || state === "speaking") { await stopEverything(); return; }
    if (store.info.mic_muted) { toast("The microphone is muted. Click the badge, or press Control+Option+M, to unmute."); return; }
    await run(() => api("/api/talk", { method: "POST" }));
    return;
  }
  if (conversation.on) endConversation(); else await startConversation();
}

// --- a spoken conversation from this browser (a phone) -------------------------------------------
//
// One tap opens the microphone, and it stays open for the whole conversation.
// The sound goes to the laptop in small pieces over the live connection. The
// laptop decides when a command starts and ends, with the same waiting times
// as for its own microphone (Settings: wait for the first word, the pause
// that ends a command, and how long it keeps listening after a reply).

const FRAME_SAMPLES = 1280;            // 80 ms at 16 kHz: what the laptop works with
const conversation = {
  on: false,
  stream: null, source: null, node: null, mute: null,
  frame: new Int16Array(FRAME_SAMPLES), filled: 0,
  sum: 0, count: 0, phase: 0,          // for bringing the sound down to 16 kHz
  lastSound: 0,                        // when the microphone last gave sound
  lock: null,                          // keeps the screen awake
  reopening: false,
  lostAt: 0,                           // when the connection was lost, or 0
  watch: null,
};

async function startConversation() {
  if (!navigator.mediaDevices?.getUserMedia) {
    toast("This browser cannot use the microphone on this page. Open the https link from the Security screen.", true);
    return;
  }
  if (socket?.readyState !== 1) { toast("Not connected to the laptop yet. Try again in a moment.", true); return; }
  getAudioContext();                   // a tap is needed before a phone may play sound
  if (!(await openMicrophone())) return;
  conversation.on = true;
  conversation.lostAt = 0;
  socket.send(JSON.stringify({ type: "talk", on: true }));
  keepAwake(true);
  clearInterval(conversation.watch);
  conversation.watch = setInterval(watchConversation, 1000);
  uiSound("wake");
  notice("");
  updateOrb();
}

function endConversation(tellLaptop = true) {
  if (!conversation.on) return;
  conversation.on = false;
  conversation.lostAt = 0;
  clearInterval(conversation.watch);
  closeMicrophone();
  keepAwake(false);
  if (tellLaptop) {
    stopSound();
    if (socket?.readyState === 1) socket.send(JSON.stringify({ type: "talk", on: false }));
  }
  orb.setLevel(0);
  updateOrb();
}

async function openMicrophone() {
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      // The browser removes the phone's own voice from the microphone, so
      // speaking over a reply can interrupt it.
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
  } catch {
    toast("Allow the microphone for this page, then tap again.", true);
    return false;
  }
  const context = getAudioContext();
  conversation.stream = stream;
  conversation.source = context.createMediaStreamSource(stream);
  conversation.mute = context.createGain();
  conversation.mute.gain.value = 0;                    // the microphone is never played back
  conversation.filled = conversation.sum = conversation.count = conversation.phase = 0;
  conversation.lastSound = performance.now();
  try {
    await context.audioWorklet.addModule("capture.js");
    conversation.node = new AudioWorkletNode(context, "capture");
    conversation.node.port.onmessage = (event) => microphoneSound(event.data, context.sampleRate);
  } catch {
    // An older browser: the same thing, the old way.
    conversation.node = context.createScriptProcessor(2048, 1, 1);
    conversation.node.onaudioprocess = (event) => microphoneSound(
      event.inputBuffer.getChannelData(0), context.sampleRate);
  }
  conversation.source.connect(conversation.node).connect(conversation.mute).connect(context.destination);
  for (const track of stream.getAudioTracks()) track.addEventListener("ended", microphoneDropped);
  return true;
}

function closeMicrophone() {
  for (const track of conversation.stream?.getTracks() || []) {
    track.removeEventListener("ended", microphoneDropped);
    track.stop();
  }
  try { conversation.source?.disconnect(); conversation.node?.disconnect(); conversation.mute?.disconnect(); } catch { /* already gone */ }
  if (conversation.node?.port) conversation.node.port.onmessage = null;
  conversation.stream = conversation.source = conversation.node = conversation.mute = null;
}

// Microphone sound arrives at the browser's own rate (often 48 kHz). The laptop
// wants 16 kHz, 16 bit: each sample sent is the average of the ones it stands for.
function microphoneSound(samples, rate) {
  if (!conversation.on) return;
  conversation.lastSound = performance.now();
  const step = rate / 16000;
  let loud = 0;
  for (let i = 0; i < samples.length; i++) {
    const value = samples[i];
    loud += value * value;
    conversation.sum += value;
    conversation.count += 1;
    conversation.phase += 1;
    if (conversation.phase >= step) {
      conversation.phase -= step;
      const average = conversation.sum / conversation.count;
      conversation.sum = conversation.count = 0;
      conversation.frame[conversation.filled++] = Math.max(-32768, Math.min(32767, Math.round(average * 32767)));
      if (conversation.filled === FRAME_SAMPLES) {
        if (socket?.readyState === 1 && !conversation.lostAt) socket.send(conversation.frame.buffer.slice(0));
        conversation.filled = 0;
      }
    }
  }
  if (currentState() === "listening") orb.setLevel(Math.min(1, Math.sqrt(loud / samples.length) * 9));
}

// The browser took the microphone away (a phone call, another app, a permission change).
async function microphoneDropped() {
  if (!conversation.on || conversation.reopening) return;
  conversation.reopening = true;
  closeMicrophone();
  const again = await openMicrophone();
  conversation.reopening = false;
  if (!conversation.on) { closeMicrophone(); return; }
  if (again) {
    toast("The microphone was away for a moment. I am listening again.");
    if (socket?.readyState === 1) socket.send(JSON.stringify({ type: "talk", on: true }));
  } else {
    endConversation();
    notice("The browser closed the microphone, so the conversation has ended. Tap to start again.");
  }
}

// Once a second during a conversation: is the microphone still giving sound,
// and has a lost connection been away for too long?
function watchConversation() {
  if (!conversation.on) return;
  const quietFor = performance.now() - conversation.lastSound;
  if (quietFor > 2500 && audioContext?.state !== "running") audioContext.resume().catch(() => {});
  if (quietFor > 6000 && document.visibilityState === "visible") microphoneDropped();
  if (conversation.lostAt && Date.now() - conversation.lostAt > 20000) {
    endConversation(false);
    notice("The connection to the laptop was lost, so the conversation has ended. Tap to start again.");
  }
}

function connectionLost() {
  if (!conversation.on || conversation.lostAt) return;
  conversation.lostAt = Date.now();
  stopSound();
  updateOrb();
}

// The live connection is back: carry on with the conversation where it was.
function connectionBack() {
  if (!conversation.on || !conversation.lostAt) return;
  conversation.lostAt = 0;
  socket.send(JSON.stringify({ type: "talk", on: true }));
  toast("Connected again. I am listening.");
  updateOrb();
}

// Keep the screen on during a conversation, so the phone does not lock in the middle.
async function keepAwake(on) {
  try {
    if (on && "wakeLock" in navigator && !conversation.lock) {
      const lock = await navigator.wakeLock.request("screen");
      conversation.lock = lock;
      lock.addEventListener("release", () => { if (conversation.lock === lock) conversation.lock = null; });
    } else if (!on && conversation.lock) {
      const lock = conversation.lock;
      conversation.lock = null;
      await lock.release();
    }
  } catch { /* the browser said no (battery saver): the conversation works without it */ }
}

// Coming back to the page: the browser lets go of the screen lock and may have
// paused the sound while the page was hidden.
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible" || !conversation.on) return;
  keepAwake(true);
  getAudioContext();
  conversation.lastSound = performance.now();
  if (conversation.stream?.getAudioTracks().some((track) => track.readyState === "ended")) microphoneDropped();
});

// --- spoken replies sent to this device -------------------------------------------------------------
//
// The voice arrives in pieces. Each piece is placed exactly at the end of the
// one before it, so there is no gap between sentences.

const voice = {
  line: Promise.resolve(),   // pieces are prepared one after another, in order
  playing: new Set(),
  nextAt: 0,                 // when the last piece that was placed ends
  waiting: 0,                // pieces received and not yet finished
  round: 0,                  // goes up on "stop": pieces of an older round are dropped
  heardNumber: 0,            // the highest numbered piece that has finished
  analyser: null,
  timer: null,
};

function queueSound(data, number) {
  const round = voice.round;
  voice.waiting += 1;
  voice.line = voice.line.then(async () => {
    try {
      if (round !== voice.round) return pieceFinished(number);
      const context = getAudioContext();
      const buffer = await context.decodeAudioData(data);
      if (round !== voice.round) return pieceFinished(number);
      if (!voice.analyser) {
        voice.analyser = context.createAnalyser();
        voice.analyser.connect(context.destination);
      }
      const source = context.createBufferSource();
      source.buffer = buffer;
      source.connect(voice.analyser);
      const at = Math.max(context.currentTime + 0.03, voice.nextAt);
      voice.nextAt = at + buffer.duration;
      source.onended = () => { voice.playing.delete(source); pieceFinished(number); };
      voice.playing.add(source);
      source.start(at);
      setPlaying(true);
    } catch {
      pieceFinished(number);
    }
    return null;
  });
}

function pieceFinished(number) {
  voice.waiting = Math.max(0, voice.waiting - 1);
  if (number !== null && number !== undefined) voice.heardNumber = Math.max(voice.heardNumber, number);
  if (voice.waiting === 0) {
    setPlaying(false);
    // Tell the laptop: only now does its wait for a follow-up begin.
    if (socket?.readyState === 1 && voice.heardNumber) socket.send(JSON.stringify({ type: "played", count: voice.heardNumber }));
  }
  return null;
}

function setPlaying(playing) {
  if (store.playing === playing) return;
  store.playing = playing;
  clearInterval(voice.timer);
  if (playing) {
    const samples = new Float32Array(voice.analyser.fftSize);
    voice.timer = setInterval(() => {
      voice.analyser.getFloatTimeDomainData(samples);
      let sum = 0;
      for (const value of samples) sum += value * value;
      orb.setLevel(Math.min(1, Math.sqrt(sum / samples.length) * 6));
    }, 60);
  }
  updateOrb();
}

function stopSound() {
  voice.round += 1;
  voice.nextAt = 0;
  for (const source of [...voice.playing]) {
    source.onended = null;
    try { source.stop(); } catch { /* already stopped */ }
    voice.playing.delete(source);
    voice.waiting = Math.max(0, voice.waiting - 1);
  }
  if (voice.waiting === 0) setPlaying(false);
}

async function stopEverything() {
  stopSound();
  $("t-reply").classList.remove("streaming");
  await run(() => api("/api/stop", { method: "POST" }));
  updateOrb();
}

// Short, soft sounds of the app itself. (Filled in with the design: wake, done, error.)
function uiSound() { /* see the sounds section */ }

async function sendCommand(text) {
  if (!store.me.local) getAudioContext();   // lets the phone play the spoken reply
  const reply = await run(() => api("/api/command", { method: "POST", body: { text } }));
  // If the live connection is down, show the answer from the request itself.
  if (reply && socket?.readyState !== 1) finishExchange({ ...reply, heard: text });
}

$("command-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = $("command-input");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  sendCommand(text);
});
$("mic-button").addEventListener("click", talk);
$("orb-button").addEventListener("click", talk);
$("talk-button").addEventListener("click", talk);
$("stop-button").addEventListener("click", stopEverything);
$("confirm-yes").addEventListener("click", () => answerQuestion(true));
$("confirm-no").addEventListener("click", () => answerQuestion(false));

async function answerQuestion(yes) {
  $("t-confirm").hidden = true;
  await run(() => api("/api/confirm", { method: "POST", body: { yes } }));
}

document.addEventListener("keydown", (event) => {
  const typing = ["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(event.target.tagName);
  if (event.code === "Space" && !typing && activeScreen() === "home") { event.preventDefault(); talk(); }
  if (event.key === "Escape") stopEverything();
});

// --- edge panels ---------------------------------------------------------------------------------

function tickClock() {
  const now = new Date();
  $("p-time").textContent = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  $("p-date").textContent = now.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });
}

function setMeter(id, percent, label) {
  $(id).textContent = label ?? `${percent}%`;
  $(`${id}-bar`).style.width = `${Math.max(0, Math.min(100, percent))}%`;
}

async function refreshSystem() {
  if (store.stopped) return;
  let system;
  try { system = await api("/api/system"); } catch { return; }
  if (system.battery) setMeter("p-battery", system.battery.percent,
    `${system.battery.percent}%${system.battery.charging ? " charging" : ""}`);
  else setMeter("p-battery", 0, "none");
  setMeter("p-cpu", system.cpu);
  setMeter("p-mem", system.memory);
  $("p-net").textContent = system.online ? "Online" : "Offline";
  $("p-net-dot").className = `dot ${system.online ? "on" : "bad"}`;
  $("p-mode").textContent = system.mode;
  if (system.last_provider) $("p-provider").textContent = system.last_provider;
}

function setDot(id, on, label) {
  $(`${id}-dot`).className = `dot ${on ? "on" : ""}`;
  $(id).textContent = label;
}

function renderParts() {
  const parts = store.info?.parts || {};
  const security = store.info?.security || {};
  const micWorks = parts.microphone && !parts.microphone_silent;
  setDot("p-mic", micWorks && !store.info?.mic_muted, store.info?.mic_muted ? "Microphone muted"
    : parts.microphone_silent ? "Microphone blocked"
    : parts.microphone ? "Microphone on" : "Microphone off");
  if (parts.microphone_silent && store.me.local) {
    notice("The microphone gives only silence. Allow the microphone for your terminal app in System Settings, Privacy and Security, Microphone. Then restart the assistant.");
  }
  setDot("p-wake", parts.wake && store.settings.wake_enabled !== false,
    parts.wake ? "Wake phrase ready" : "Wake phrase off");
  setDot("p-lock", security.voice_enrolled && security.voice_lock,
    security.voice_enrolled ? "Voice lock on" : "Voice lock not set");
  updateOrb();

  // Tell the user plainly when something they need is missing.
  const providers = store.info?.providers || [];
  const usable = providers.some((p) => p.in_mode && p.configured);
  const problems = Object.entries(parts.problems || {});
  if (!parts.loading && !usable) {
    notice("No AI service is set up for this mode. Add your keys to the .env file (see the README), then restart.");
  } else if (!parts.loading && problems.length && store.me.local) {
    notice(`Not ready: ${problems.map(([part]) => part.replace("_", " ")).join(", ")}. Run "python -m assistant setup".`);
  }
}

// --- screens ----------------------------------------------------------------------------------------

const activeScreen = () => document.querySelector(".screen.active").id.replace("screen-", "");

function showScreen(name) {
  document.querySelectorAll(".screen").forEach((el) => el.classList.toggle("active", el.id === `screen-${name}`));
  document.querySelectorAll(".nav-btn").forEach((el) => el.classList.toggle("active", el.dataset.screen === name));
  if (name !== "camera") stopCamera();
  if (name === "camera") loadCamera();
  if (name === "activity") loadActivity();
  if (name === "security") loadSecurity();
  if (name === "settings") loadSettings();
}
document.querySelectorAll(".nav-btn").forEach((button) => {
  button.addEventListener("click", () => showScreen(button.dataset.screen));
});

// --- activity ------------------------------------------------------------------------------------------

const timeText = (seconds) => new Date(seconds * 1000).toLocaleString([], {
  day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

async function loadActivity() {
  const data = await run(() => api("/api/activity"));
  if (!data) return;
  store.activity = data;
  renderActivity();
}

function renderActivity() {
  const { turns, actions, devices } = store.activity;
  // Pair each thing the user said with the reply and the actions that followed.
  const exchanges = [];
  turns.forEach((turn, index) => {
    if (turn.role !== "user") return;
    const next = turns.slice(index + 1).find((t) => t.role === "user" && t.device === turn.device);
    const end = next ? next.ts : Infinity;
    const reply = turns.slice(index + 1).find((t) => t.role === "assistant" && t.device === turn.device && t.ts <= end);
    exchanges.push({
      ts: turn.ts, said: turn.text, reply: reply?.text || "", provider: reply?.provider || "",
      stt: turn.meta?.stt || null, timing: reply?.meta?.timing || null,
      understood: turn.meta?.understood || "",
      device: devices[turn.device] || turn.device,
      actions: actions.filter((a) => a.device === turn.device && a.ts >= turn.ts && a.ts < end)
        .sort((a, b) => a.ts - b.ts),
    });
  });
  const filter = store.activityFilter;
  const shown = exchanges.reverse().filter((item) => (
    filter === "all" || item.actions.some((a) => a.status === filter)));
  $("timeline").innerHTML = shown.length ? shown.map((item) => `
    <li>
      <div class="when">${esc(timeText(item.ts))} · ${esc(item.device)}${item.provider ? ` · ${esc(item.provider)}` : ""}</div>
      <div class="said">${esc(item.said)}</div>
      <div class="answer">${esc(item.reply)}</div>
      ${detailLine(item)}
      <div class="chips">${chipsHtml(item.actions.map((a) => ({ action: a.action, status: a.status, message: a.detail })))}</div>
    </li>`).join("") : '<li class="empty">Nothing here yet. Ask the assistant something.</li>';
}

// One small line under each exchange: who heard it, and how long each step took.
function detailLine(item) {
  const parts = [];
  if (item.understood) parts.push(`understood as: ${esc(item.understood)}`);
  if (item.stt) parts.push(`heard by ${esc(item.stt.engine_label)} (${Math.round(item.stt.confidence * 100)}% sure)`);
  const t = item.timing;
  if (t) {
    // Times are counted from the moment the recording ended.
    const steps = [["wait_for_silence", "pause that ended it"], ["early_work", "finishing work begun in the pause"], ["voice_check", "voice check"],
      ["speech_to_text", "speech to text"], ["first_text", "AI first words"],
      ["first_sound", "first sound"], ["total", "total"]]
      .filter(([key]) => t[key] !== undefined).map(([key, label]) => `${label} ${Number(t[key]).toFixed(1)} s`);
    if (t.after_speech !== undefined) steps.push(`first sound ${Number(t.after_speech).toFixed(1)} s after you stopped speaking`);
    // A silence between two pieces of the voice. Above 0.3 seconds it is heard as a break.
    if (t.longest_pause !== undefined && t.longest_pause > 0.3) steps.push(`<b class="warn">the voice paused for ${Number(t.longest_pause).toFixed(1)} s</b>`);
    if (steps.length) parts.push(steps.join(" · "));
  }
  return parts.length ? `<div class="detail">${parts.join(" · ")}</div>` : "";
}

$("activity-filters").addEventListener("click", (event) => {
  const button = event.target.closest("[data-filter]");
  if (!button) return;
  store.activityFilter = button.dataset.filter;
  document.querySelectorAll("#activity-filters .chip-btn").forEach((el) => el.classList.toggle("active", el === button));
  renderActivity();
});

// --- camera ---------------------------------------------------------------------------------------------

let cameraStream = null;

async function startCamera() {
  if (!navigator.mediaDevices?.getUserMedia) {
    toast("The live camera needs the https link. You can still choose a photo.", true);
    return;
  }
  try {
    cameraStream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "environment", width: { ideal: 1280 } }, audio: false });
  } catch {
    toast("Allow the camera for this page, then try again.", true);
    return;
  }
  const video = $("camera-video");
  video.srcObject = cameraStream;
  await video.play();
  $("camera-empty").hidden = true;
  resetCameraShot();
}

function stopCamera() {
  cameraStream?.getTracks().forEach((track) => track.stop());
  cameraStream = null;
  $("camera-video").srcObject = null;
  $("camera-empty").hidden = false;
  resetCameraShot();
}

function resetCameraShot() {
  $("camera-still").hidden = true;
  $("camera-answer").hidden = true;
  $("camera-again").hidden = true;
  $("camera-capture").disabled = false;
}

// Mark the chosen button in every "segmented" switch on the page.
function markSegments(settings) {
  document.querySelectorAll(".segmented").forEach((group) => {
    group.querySelectorAll("button").forEach((button) => {
      button.classList.toggle("active", button.dataset.value === settings[group.dataset.setting]);
    });
  });
}

async function loadCamera() {
  const data = await run(() => api("/api/settings"));
  if (!data) return;
  store.settings = data.settings;
  markSegments(data.settings);
}

function setCameraMode(mode) {
  store.cameraMode = mode;
  document.querySelectorAll("#camera-modes .chip-btn").forEach((el) => el.classList.toggle("active", el.dataset.mode === mode));
}

// Shrink a picture to at most 1280 pixels on the long side and return a JPEG.
function toJpeg(source, width, height) {
  const scale = Math.min(1, 1280 / Math.max(width, height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  canvas.getContext("2d").drawImage(source, 0, 0, canvas.width, canvas.height);
  return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
}

async function askAboutPhoto(blob) {
  const still = $("camera-still");
  still.src = URL.createObjectURL(blob);
  still.hidden = false;
  $("camera-empty").hidden = true;
  const answer = $("camera-answer");
  answer.textContent = "Looking";
  answer.hidden = false;
  $("camera-capture").disabled = true;
  if (!store.me.local) getAudioContext();
  const form = new FormData();
  form.append("image", blob, "photo.jpg");
  form.append("question", $("camera-question").value.trim());
  form.append("mode", store.cameraMode);
  const result = await run(() => api("/api/vision", { method: "POST", body: form }));
  answer.textContent = result ? result.text : "I could not look at that photo.";
  answer.lang = result?.lang || "en";
  $("camera-again").hidden = false;
  $("camera-capture").disabled = false;
}

$("camera-start").addEventListener("click", startCamera);
$("camera-again").addEventListener("click", () => { resetCameraShot(); if (!cameraStream) $("camera-empty").hidden = false; });
$("camera-modes").addEventListener("click", (event) => {
  const button = event.target.closest("[data-mode]");
  if (button) setCameraMode(button.dataset.mode);
});
$("camera-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const video = $("camera-video");
  if (!cameraStream || !video.videoWidth) { toast("Turn the camera on, or choose a photo."); return; }
  askAboutPhoto(await toJpeg(video, video.videoWidth, video.videoHeight));
});
$("camera-file").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  const bitmap = await createImageBitmap(file);
  askAboutPhoto(await toJpeg(bitmap, bitmap.width, bitmap.height));
});

// --- security ----------------------------------------------------------------------------------------------

const VOICE_SENTENCES = [
  "Hey Assistant, what is the weather today?",
  "Open Chrome and play my favourite song.",
  "Aaj mera din kaisa rahega, batao.",
  "Set a reminder for six in the evening.",
  "Mera resume dhundho aur khol do.",
];
let voiceCount = 0;
let faceCount = 0;

function setTag(id, on, onText, offText) {
  $(id).textContent = on ? onText : offText;
  $(id).classList.toggle("on", !!on);
}

function steps(id, done, total) {
  $(id).innerHTML = Array.from({ length: total }, (_, i) => `<i class="${i < done ? "done" : ""}"></i>`).join("");
}

function renderSecurity() {
  const security = store.info?.security || {};
  setTag("voice-tag", security.voice_enrolled && security.voice_lock,
    "on", security.voice_enrolled ? "saved, switched off" : "not set up");
  setTag("face-tag", security.face_enrolled && security.face_unlock,
    "on", security.face_enrolled ? "saved, switched off" : "not set up");
  setTag("pin-tag", security.pin_set, security.unlocked ? "unlocked" : "set", "not set");
  setTag("private-tag", store.info?.private_mode, "on", "off");
  $("set-voice_lock").checked = !!security.voice_lock;
  $("set-face_unlock").checked = !!security.face_unlock;
  $("set-private_mode").checked = !!store.info?.private_mode;
  $("pin-current").hidden = !security.pin_set;
  steps("voice-steps", voiceCount, VOICE_SENTENCES.length);
  steps("face-steps", security.face_enrolled ? 3 : faceCount, 3);
  // Voice lock details: how many samples, and the score of the last check.
  $("voice-more").hidden = !security.voice_enrolled;
  $("voice-record").textContent = security.voice_enrolled ? "Start over (5 new samples)" : "Record a sample";
  $("voice-samples-line").textContent = security.voice_enrolled
    ? `${security.voice_samples} of ${security.voice_samples_max} samples saved. More samples from other places (across the room, with a fan or music on) make it more reliable.`
    : "";
  const last = security.voice_last;
  $("voice-score-line").textContent = security.pin_needed
    ? "Three voice checks in a row failed. Type your PIN below to switch voice commands back on."
    : last ? `Last voice check: score ${last.score.toFixed(2)}, needed ${security.voice_threshold.toFixed(2)}: ${last.allowed ? "passed" : "refused"}.${security.voice_fails ? ` Failed checks in a row: ${security.voice_fails} of 3.` : ""}`
    : "";
}

async function loadSecurity() {
  await run(async () => {
    store.info = await api("/api/state");
    renderSecurity();
    const [devices, activity, data] = await Promise.all([
      api("/api/security/devices"), api("/api/activity"), api("/api/settings")]);
    setSliders(data.settings);
    $("set-intruder_alert").checked = !!data.settings.intruder_alert;
    loadIntruders();
    renderDevices(devices);
    $("log-body").innerHTML = activity.actions.map((row) => `
      <tr>
        <td>${esc(timeText(row.ts))}</td>
        <td>${esc(row.action.replaceAll("_", " "))}</td>
        <td class="status-${esc(row.status)}">${esc(row.status)}</td>
        <td>${esc(row.detail)}</td>
        <td>${esc(activity.devices[row.device] || row.device || "")}</td>
      </tr>`).join("") || '<tr><td colspan="5" class="empty">No actions yet.</td></tr>';
  });
}

// Intruder alerts: photos and sound are fetched with this device's token, then shown.
async function protectedUrl(path) {
  const response = await fetch(path, { headers: { Authorization: `Bearer ${store.token}` } });
  return response.ok ? URL.createObjectURL(await response.blob()) : "";
}

async function loadIntruders() {
  const data = await run(() => api("/api/security/intruders"));
  if (!data) return;
  setTag("intruder-tag", data.enabled, "on", "off");
  const list = $("intruder-list");
  list.innerHTML = data.alerts.length ? "" : '<li style="border-color: var(--line)"><small>No alerts. Nobody else has tried to give a command.</small></li>';
  for (const alert of data.alerts) {
    const item = document.createElement("li");
    const what = alert.kind === "face" ? "A face that is not yours" : "A voice that is not yours";
    item.innerHTML = `<b>${esc(what)}</b><small>${esc(timeText(alert.ts))} · ${esc(alert.from)}${alert.kind === "voice" ? ` · voice score ${Number(alert.score).toFixed(2)}` : ""}</small>`;
    list.append(item);
    if (alert.photo) {
      const image = document.createElement("img");
      image.alt = "Photo taken by the laptop camera at that moment";
      image.src = await protectedUrl(`/api/security/intruders/${alert.id}/photo`);
      item.append(image);
    }
    if (alert.sound) {
      const audio = document.createElement("audio");
      audio.controls = true;
      audio.preload = "none";
      audio.src = await protectedUrl(`/api/security/intruders/${alert.id}/sound`);
      item.append(audio);
    }
  }
}

$("intruder-clear").addEventListener("click", async () => {
  if (await run(() => api("/api/security/intruders", { method: "DELETE" }))) { toast("Alerts deleted."); loadIntruders(); }
});

function renderDevices(data) {
  const rows = [`<li><span class="dot on"></span><span class="grow">Laptop<small>This computer</small></span></li>`];
  for (const device of data.devices) {
    const seen = device.last_seen ? `last used ${timeText(device.last_seen)}` : "never used";
    rows.push(`<li>
      <span class="dot ${device.online ? "on" : ""}"></span>
      <span class="grow">${esc(device.name)}<small>${device.online ? "connected now" : esc(seen)}</small></span>
      ${store.me.local ? `<button class="btn" data-remove="${esc(device.id)}">Remove</button>` : ""}
    </li>`);
  }
  if (!data.phone_access) rows.push('<li><span class="grow"><small>Phone access is switched off in Settings.</small></span></li>');
  $("device-list").innerHTML = rows.join("");
}

$("device-list").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-remove]");
  if (!button) return;
  await run(() => api(`/api/security/devices/${button.dataset.remove}`, { method: "DELETE" }));
  loadSecurity();
});

$("pair-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const name = $("pair-name").value.trim() || "Phone";
  const result = await run(() => api("/api/security/devices", { method: "POST", body: { name } }));
  if (!result) return;
  $("pair-name").value = "";
  showPairing(result);
  loadSecurity();
});

// The "Add a phone" dialog: the QR code, and the same link and code as text.
function showPairing(result) {
  $("pair-title").textContent = `Add ${result.name || "a phone"}`;
  $("pair-qr").innerHTML = result.qr;       // an SVG made by the laptop backend
  $("pair-links").innerHTML = result.links.map((link, index) => `
    <div class="copy-row">
      <div><small>${index === 0 ? "Pairing link (this is what the QR code holds)" : "Other address for the same phone"}</small><code id="pair-link-${index}">${esc(link)}</code></div>
      <button type="button" class="btn" data-copy="pair-link-${index}">Copy</button>
    </div>`).join("");
  $("pair-code").textContent = result.code;
  $("pair-dialog").showModal();
  $("pair-dialog").scrollTop = 0;
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // Older browsers, or a page that is not allowed to use the clipboard.
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    $("pair-dialog").append(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    return ok;
  }
}

$("pair-dialog").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-copy]");
  if (!button) return;
  const ok = await copyText($(button.dataset.copy).textContent);
  button.textContent = ok ? "Copied" : "Select and copy";
  setTimeout(() => { button.textContent = "Copy"; }, 1600);
});
$("pair-done").addEventListener("click", () => $("pair-dialog").close());
$("pair-dialog").addEventListener("close", () => {
  // The link and code are secrets: do not leave them in the page.
  $("pair-qr").innerHTML = "";
  $("pair-links").innerHTML = "";
  $("pair-code").textContent = "";
});

// A phone that could not scan the QR code can paste the pairing code instead.
$("gate-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const code = $("gate-code").value.trim().split("#token=").pop();
  if (!code) return;
  localStorage.setItem("token", code);
  location.reload();
});

$("voice-record").addEventListener("click", async () => {
  const button = $("voice-record");
  $("voice-enrol").hidden = false;
  $("voice-sentence").textContent = VOICE_SENTENCES[voiceCount % VOICE_SENTENCES.length];
  button.disabled = true;
  button.textContent = "Recording for 4 seconds, speak now";
  const result = await run(() => api("/api/security/voice/sample", { method: "POST" }));
  button.disabled = false;
  button.textContent = "Record a sample";
  if (!result) return;
  voiceCount = result.count;
  steps("voice-steps", voiceCount, result.needed);
  if (voiceCount >= result.needed) {
    const saved = await run(() => api("/api/security/voice/finish", { method: "POST" }));
    if (saved) {
      voiceCount = 0;
      $("voice-enrol").hidden = true;
      toast("Your voice print is saved. The voice lock is on.");
      loadSecurity();
    }
  } else {
    $("voice-sentence").textContent = VOICE_SENTENCES[voiceCount];
  }
});

// More samples later: each one from a different place or with a different noise.
const VOICE_PLACES = [
  "Sit at the laptop and speak normally.",
  "Move about two metres away and speak a little louder.",
  "Speak from across the room.",
  "Turn on a fan, or play quiet music, and speak from your usual seat.",
  "Speak quietly, as you would late at night.",
];
$("voice-add").addEventListener("click", async () => {
  const button = $("voice-add");
  const count = store.info?.security?.voice_samples || 0;
  const sentence = VOICE_SENTENCES[count % VOICE_SENTENCES.length];
  toast(`${VOICE_PLACES[count % VOICE_PLACES.length]} Then read aloud: "${sentence}"`);
  await new Promise((resolve) => setTimeout(resolve, 3500));
  button.disabled = true;
  button.textContent = "Recording for 4 seconds, speak now";
  const result = await run(() => api("/api/security/voice/add", { method: "POST" }));
  button.disabled = false;
  button.textContent = "Add a sample";
  if (result) { toast(`Sample ${result.count} of ${result.voice_samples_max} saved.`); loadSecurity(); }
});

$("voice-test").addEventListener("click", async () => {
  const button = $("voice-test");
  button.disabled = true;
  button.textContent = "Speak now for 3 seconds";
  const result = await run(() => api("/api/security/voice/test", { method: "POST" }));
  button.disabled = false;
  button.textContent = "Test my voice";
  if (result) {
    $("voice-score-line").textContent = `Test: score ${result.score.toFixed(2)}, needed ${result.threshold.toFixed(2)}: ${result.passed ? "this voice would pass" : "this voice would be refused"}.`;
  }
});

$("voice-clear").addEventListener("click", async () => {
  voiceCount = 0;
  if (await run(() => api("/api/security/voice", { method: "DELETE" }))) { toast("Voice print removed."); loadSecurity(); }
});

$("face-capture").addEventListener("click", async () => {
  const button = $("face-capture");
  button.disabled = true;
  button.textContent = "Look at the camera";
  const result = await run(() => api("/api/security/face/sample", { method: "POST" }));
  button.disabled = false;
  button.textContent = "Take a photo";
  if (!result) return;
  faceCount = result.count;
  toast(result.count >= result.needed ? "Face unlock is ready." : `Photo ${result.count} of ${result.needed} saved. Turn your head a little and take another.`);
  loadSecurity();
});

$("face-clear").addEventListener("click", async () => {
  faceCount = 0;
  if (await run(() => api("/api/security/face", { method: "DELETE" }))) { toast("Face data removed."); loadSecurity(); }
});

$("unlock-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const result = await run(() => api("/api/security/unlock", { method: "POST", body: { pin: $("unlock-pin").value } }));
  $("unlock-pin").value = "";
  if (result) { toast(result.message, !result.ok); loadSecurity(); }
});

$("pin-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = { pin: $("pin-new").value, current: $("pin-current").value };
  const result = await run(() => api("/api/security/pin", { method: "POST", body }));
  $("pin-new").value = "";
  $("pin-current").value = "";
  if (result) { toast("PIN saved."); loadSecurity(); }
});

// --- settings --------------------------------------------------------------------------------------------------

// Settings that are a plain on/off switch: the input is called "set-<key>".
const SWITCHES = ["wake_enabled", "phone_access", "voice_lock", "face_unlock", "private_mode",
  "silent_mode", "barge_in", "echo_cancellation", "noise_suppression", "auto_gain", "cloud_stt",
  "think_ahead", "live_transcript", "intruder_alert", "share_active_app", "mic_muted", "mute_hotkey",
  "sound_wake", "sound_idle"];

const MODE_HINTS = {
  auto: "Claude answers first. If it fails, Gemini, then Groq, then the offline model take over.",
  paid: "Only Claude is used. If it cannot answer, nothing else is tried.",
  free: "Claude is never called, so nothing is spent. Gemini, then Groq, then the offline model answer. More actions are read back before they run.",
  offline: "Only the offline model on this laptop is used. No internet is needed.",
};

async function saveSetting(key, value) {
  const result = await run(() => api("/api/settings", { method: "PUT", body: { [key]: value } }));
  if (!result) { loadSettings(); return null; }
  store.settings = result.settings;
  if (store.info && key === "silent_mode") { store.info.silent_mode = result.settings.silent_mode; renderBadges(); }
  if (key === "accent" || key === "assistant_name") {
    applyIdentity(result.settings.assistant_name, result.settings.accent);
    if (store.info) store.info.name = result.settings.assistant_name;
  }
  return result;
}

async function loadSettings() {
  await run(async () => {
    const [data, actions, info] = await Promise.all([api("/api/settings"), api("/api/actions"), api("/api/state")]);
    store.settings = data.settings;
    store.choices = data.choices;
    store.info = info;
    const settings = data.settings;

    $("set-assistant_name").value = settings.assistant_name;
    $("set-home_city").value = settings.home_city;
    $("set-extra_words").value = settings.extra_words;
    $("set-contacts").value = settings.contacts;
    const stt = info.speech_to_text || {};
    $("stt-line").textContent = `The next command will be heard by: ${stt.label || "not loaded"}.`
      + (stt.cloud_error ? ` The cloud engine failed last time (${stt.cloud_error}), so the laptop is used for a minute.` : "");
    startMicMeter();
    loadCorrections();
    setSliders(settings);
    for (const key of SWITCHES) if ($(`set-${key}`) && key in settings) $(`set-${key}`).checked = settings[key];
    $("barge-hint").hidden = !store.me.local;
    for (const key of ["voice_en", "voice_hi"]) {
      $(`set-${key}`).innerHTML = data.choices[key].map((voice) => (
        `<option value="${esc(voice)}" ${voice === settings[key] ? "selected" : ""}>${esc(voiceLabel(voice))}</option>`)).join("");
    }
    markSegments(settings);
    $("mode-hint").textContent = MODE_HINTS[settings.ai_mode];
    $("set-wake_sounds_like").value = settings.wake_sounds_like || "";
    loadWake();

    $("provider-list").innerHTML = info.providers.map((provider) => {
      const status = !provider.configured ? "not set up" : provider.resting ? "resting after an error" : "ready";
      return `<li>
        <span class="dot ${provider.configured && !provider.resting ? "on" : ""}"></span>
        <span class="grow">${esc(provider.label)}<small>${esc(status)}${provider.in_mode ? "" : " · not used in this mode"}${provider.last_error ? ` · ${esc(provider.last_error)}` : ""}</small></span>
      </li>`;
    }).join("");

    store.actions = actions;
    loadRoutines();
    loadHealth();
    const groups = {};
    for (const action of actions) (groups[action.group] ??= []).push(action);
    $("action-groups").innerHTML = Object.entries(groups).map(([group, list]) => `
      <div class="action-group"><h3>${esc(group)}</h3>
      ${list.map((action) => `
        <div class="action-row">
          <div><code>${esc(action.name.replaceAll("_", " "))}</code>
          <small>${esc(action.description)}${action.asks === "never" ? "" : ` Asks first: ${esc(action.asks)}.`}</small></div>
          <label class="switch"><input type="checkbox" data-action="${esc(action.name)}" ${action.enabled ? "checked" : ""} ${store.me.local ? "" : "disabled"}><span></span></label>
        </div>`).join("")}
      </div>`).join("");

    const hw = info.hardware;
    $("hardware-line").textContent = `${hw.os} ${hw.os_version}, ${hw.cpu}, ${hw.cores} cores, ${hw.ram_gb} GB RAM. `
      + `Speech model: Whisper ${info.recommended.stt_model}. Voice: Kokoro. Version ${info.version}.`;
  });
}

function voiceLabel(voice) {
  const kinds = { af: "American woman", am: "American man", bf: "British woman", bm: "British man", hf: "Hindi woman", hm: "Hindi man" };
  const name = voice.slice(3);
  return `${name[0].toUpperCase()}${name.slice(1)} (${kinds[voice.slice(0, 2)] || "voice"})`;
}

// --- the wake word: what can be said, a warning for unknown names, training and testing ---

async function loadWake() {
  const wake = await run(() => api("/api/wake"));
  if (wake) renderWake(wake);
}

function renderWake(wake) {
  const name = wake.name || store.settings.assistant_name || "Assistant";
  $("name-hint").textContent = `Wake it by saying: ${(wake.phrases || [`Hey ${name}`]).join(", ")}.`;
  $("wake-phrases").textContent = wake.ready
    ? `You can say: ${wake.phrases.join(", ")}.`
    : "The wake listener is not loaded. Push-to-talk still works.";
  const unknown = wake.unknown_words || [];
  $("wake-unknown").hidden = !unknown.length;
  if (unknown.length) {
    $("wake-unknown-text").textContent = wake.needs_check
      ? `The wake model does not know the word "${unknown.join(" ")}". The name still works after Hey, Hi or Okay, because the speech model checks it, but that is a little slower and the name alone will not wake it. To make it faster, type how the name sounds using common English words.`
      : `The wake model does not know "${unknown.join(" ")}", so it listens for "${wake.sounds_like}" instead. The speech model still checks the real name.`;
  }
  if (wake.stats) {
    const s = wake.stats;
    $("wake-stats").textContent = `Last ${s.days} days: ${s.wakes} wake-ups, ${s.false} by mistake, ${s.missed} missed, ${s.turned_down} turned down. ${s.advice}`;
  }
}

$("save-name").addEventListener("click", async () => {
  const result = await saveSetting("assistant_name", $("set-assistant_name").value.trim());
  if (result) { toast(`Hello, I am ${result.settings.assistant_name} now.`); updateOrb(); loadWake(); }
});
$("save-sounds").addEventListener("click", async () => {
  if (await saveSetting("wake_sounds_like", $("set-wake_sounds_like").value.trim())) { toast("Saved."); loadWake(); }
});

// "Train my wake word": ten recordings of "Hey <name>", then the level is set from them.
$("wake-train").addEventListener("click", async () => {
  const button = $("wake-train");
  const name = store.settings.assistant_name || "Assistant";
  const text = $("wake-train-text");
  $("wake-steps").hidden = false;
  text.hidden = false;
  button.disabled = true;
  await run(() => api("/api/wake/train", { method: "DELETE" }));
  for (let done = 0; done < 10;) {
    steps("wake-steps", done, 10);
    text.textContent = `Recording ${done + 1} of 10. Say now: "Hey ${name}"`;
    const result = await run(() => api("/api/wake/train", { method: "POST" }));
    if (!result) break;
    done = result.count;
    const heard = result.score > 0 ? `heard "${result.heard}" (score ${result.score})`
      : result.by_speech_model ? `the speech model heard "${result.checked}"` : "not recognised";
    text.textContent = `Recording ${result.count} of 10: ${heard}.`;
    if (result.done) {
      steps("wake-steps", 10, 10);
      text.textContent = `Done. ${result.advice} The "sure" level is now ${result.threshold}, and the slider is back in the middle.`;
      store.settings = result.settings;
      setSliders(result.settings);
      break;
    }
    await new Promise((resolve) => setTimeout(resolve, 900));
  }
  button.disabled = false;
  loadWake();
});

// "Test wake word": for 20 seconds the listener only shows what it hears.
let wakeTestTimer = null;
$("wake-test").addEventListener("click", async () => {
  const result = await run(() => api("/api/wake/test", { method: "POST", body: { seconds: 20 } }));
  if (!result) return;
  const list = $("wake-heard");
  list.hidden = false;
  list.innerHTML = '<li class="rejected"><b>Listening for 20 seconds. Say the wake phrase a few times.</b></li>';
  $("wake-test").disabled = true;
  clearTimeout(wakeTestTimer);
  wakeTestTimer = setTimeout(() => {
    $("wake-test").disabled = false;
    list.insertAdjacentHTML("afterbegin", '<li class="rejected"><b>Test finished. The wake phrase works normally again.</b></li>');
    loadWake();
  }, 20000);
});

function showWakeHeard(event) {
  if (!event.test) return;
  const words = { wake: "would wake", verified: "would wake (after the second check)", rejected: "ignored" };
  const checked = event.checked ? ` · speech model: "${esc(event.checked)}"` : "";
  $("wake-heard").insertAdjacentHTML("afterbegin",
    `<li class="${esc(event.decision)}"><b>heard "${esc(event.heard)}"${checked}</b><span>score ${Number(event.score).toFixed(2)}</span><span>${words[event.decision] || esc(event.decision)}</span></li>`);
}
$("save-city").addEventListener("click", async () => {
  if (await saveSetting("home_city", $("set-home_city").value.trim())) toast("Home city saved.");
});
$("save-words").addEventListener("click", async () => {
  if (await saveSetting("extra_words", $("set-extra_words").value.trim())) toast("Words saved.");
});
$("save-contacts").addEventListener("click", async () => {
  if (await saveSetting("contacts", $("set-contacts").value.trim())) toast("Names saved.");
});

async function loadCorrections() {
  const rows = await run(() => api("/api/corrections"));
  if (!rows) return;
  $("corrections-box").hidden = !rows.length;
  $("corrections-list").innerHTML = rows.map((row) => `<li>
    <span class="grow">"${esc(row.heard)}"<small>means: ${esc(row.meant)}</small></span>
    ${store.me.local ? `<button class="btn" data-forget="${row.id}">Forget</button>` : ""}</li>`).join("");
}
$("corrections-list").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-forget]");
  if (!button) return;
  await run(() => api(`/api/corrections/${button.dataset.forget}`, { method: "DELETE" }));
  loadCorrections();
});

// The live microphone meter. The backend sends levels for 20 seconds at a time,
// and the page asks again for as long as Settings stays open.
let meterTimer = null;
async function startMicMeter() {
  clearTimeout(meterTimer);
  if (!store.me.local || activeScreen() !== "settings" || !store.info?.parts?.microphone) return;
  try { await api("/api/mic/meter", { method: "POST", body: { seconds: 20 } }); } catch { return; }
  meterTimer = setTimeout(startMicMeter, 18000);
}

function showMicLevel(event) {
  $("mic-level").style.width = `${Math.round(Math.min(1, event.level * 2.5) * 100)}%`;
  const voice = event.speech !== null && event.speech >= 0.5;
  $("mic-voice").textContent = event.speech === null ? "level only" : voice ? "voice" : "quiet";
  $("mic-voice").classList.toggle("on", voice);
}

document.querySelectorAll(".segmented").forEach((group) => {
  group.addEventListener("click", async (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    const result = await saveSetting(group.dataset.setting, button.dataset.value);
    if (!result) return;
    group.querySelectorAll("button").forEach((el) => el.classList.toggle("active", el === button));
    if (group.dataset.setting === "ai_mode") { $("mode-hint").textContent = MODE_HINTS[button.dataset.value]; loadSettings(); }
  });
});

for (const key of ["voice_en", "voice_hi"]) {
  $(`set-${key}`).addEventListener("change", (event) => saveSetting(key, event.target.value));
}
// Every slider saves its setting when released and shows its value while moving.
function showSliderValue(slider) {
  const output = $(slider.id.replace("set-", "out-"));
  if (!output) return;
  const value = Number(slider.value);
  output.textContent = value === 0 && slider.dataset.zero ? slider.dataset.zero
    : `${value}${slider.dataset.unit ? ` ${slider.dataset.unit}` : ""}`;
}

function setSliders(settings) {
  document.querySelectorAll('input[type="range"][id^="set-"]').forEach((slider) => {
    const key = slider.id.slice(4);
    if (settings[key] !== undefined) slider.value = settings[key];
    showSliderValue(slider);
  });
}

document.querySelectorAll('input[type="range"][id^="set-"]').forEach((slider) => {
  slider.addEventListener("input", () => showSliderValue(slider));
  slider.addEventListener("change", () => saveSetting(slider.id.slice(4), Number(slider.value)));
});
for (const key of SWITCHES) {
  $(`set-${key}`).addEventListener("change", async (event) => {
    const result = await saveSetting(key, event.target.checked);
    if (result && ["voice_lock", "face_unlock", "private_mode"].includes(key)) loadSecurity();
    if (result && key === "phone_access") toast("Restart the assistant for this to take effect.");
  });
}

$("action-groups").addEventListener("change", async (event) => {
  if (!event.target.dataset.action) return;
  const disabled = [...document.querySelectorAll("#action-groups input[data-action]")]
    .filter((input) => !input.checked).map((input) => input.dataset.action);
  await saveSetting("disabled_actions", disabled);
});

// --- health: is each part working? ------------------------------------------------------------------------

function healthRow(item) {
  const dot = item.ok === true ? "good" : item.ok === false ? "bad" : "";
  return `<li data-part="${esc(item.part)}"><span class="dot ${dot}"></span>
    <span class="grow">${esc(item.label)}<small>${esc(item.detail)}</small></span>
    ${store.me.local ? `<button class="btn" data-test="${esc(item.part)}">Test</button>` : ""}</li>`;
}

async function loadHealth() {
  const data = await run(() => api("/api/health"));
  if (!data) return;
  $("health-list").innerHTML = data.items.map(healthRow).join("");
  $("hotkey-hint").textContent = data.hotkey.ready
    ? `Press ${data.hotkey.label} anywhere on the laptop to mute or unmute the microphone. While it is muted, a badge shows on the Home screen and nothing is heard, not even the wake phrase.`
    : `The mute hotkey (${data.hotkey.label}) is not active. You can still mute with the switch above.`;
}

$("health-list").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-test]");
  if (!button) return;
  button.disabled = true;
  button.textContent = "Testing";
  const result = await run(() => api("/api/health/test", { method: "POST", body: { part: button.dataset.test } }));
  if (result) button.closest("li").outerHTML = healthRow(result);
  else { button.disabled = false; button.textContent = "Test"; }
});

// --- routines: a name and a list of actions ----------------------------------------------------------------

async function loadRoutines() {
  const routines = await run(() => api("/api/routines"));
  if (!routines) return;
  $("routine-list").innerHTML = routines.map((routine) => `<li>
    <span class="grow">${esc(routine.name)}<small>${routine.steps.map((step) => esc(stepText(step))).join(" → ")}</small></span>
    <button class="btn" data-run-routine="${esc(routine.name)}">Start</button>
    ${store.me.local ? `<button class="btn" data-edit-routine="${routine.id}">Edit</button><button class="btn" data-delete-routine="${routine.id}">Delete</button>` : ""}
  </li>`).join("") || '<li><span class="grow"><small>No routines yet.</small></span></li>';
  store.routines = routines;
  if (!$("routine-steps").children.length) addRoutineStep();
}

function stepText(step) {
  const inputs = Object.entries(step.args || {}).map(([key, value]) => `${key} ${value}`).join(", ");
  return `${step.action.replaceAll("_", " ")}${inputs ? ` (${inputs})` : ""}`;
}

// One step in the editor: pick an action, then fill in its inputs.
function addRoutineStep(step = null) {
  const usable = (store.actions || []).filter((action) => action.in_routines);
  const row = document.createElement("li");
  row.innerHTML = `<div>
    <select class="step-action" aria-label="Action">${usable.map((action) => `<option value="${esc(action.name)}">${esc(action.name.replaceAll("_", " "))}</option>`).join("")}</select>
    <span class="step-inputs"></span>
    <button type="button" class="btn" data-remove-step>Remove</button></div>`;
  $("routine-steps").append(row);
  const select = row.querySelector(".step-action");
  if (step) select.value = step.action;
  drawStepInputs(row, step?.args || {});
  select.addEventListener("change", () => drawStepInputs(row, {}));
}

function drawStepInputs(row, values) {
  const action = (store.actions || []).find((item) => item.name === row.querySelector(".step-action").value);
  row.querySelector(".step-inputs").innerHTML = (action?.inputs || []).map((input) => {
    const value = values[input.name] ?? "";
    const label = `${input.name}${input.required ? "" : " (optional)"}`;
    if (input.choices) {
      return `<label>${esc(label)} <select data-input="${esc(input.name)}"><option value=""></option>${input.choices.map((choice) => `<option ${choice === value ? "selected" : ""}>${esc(choice)}</option>`).join("")}</select></label>`;
    }
    if (input.type === "boolean") {
      return `<label>${esc(label)} <select data-input="${esc(input.name)}" data-kind="boolean"><option value=""></option><option value="true" ${value === true ? "selected" : ""}>yes</option><option value="false" ${value === false ? "selected" : ""}>no</option></select></label>`;
    }
    const number = input.type === "integer" || input.type === "number";
    return `<label>${esc(label)} <input type="${number ? "number" : "text"}" data-input="${esc(input.name)}" data-kind="${number ? "number" : "text"}" value="${esc(value)}" ${input.minimum !== null && input.minimum !== undefined ? `min="${input.minimum}"` : ""} ${input.maximum !== null && input.maximum !== undefined ? `max="${input.maximum}"` : ""}></label>`;
  }).join("");
}

function readRoutineSteps() {
  return [...$("routine-steps").children].map((row) => {
    const args = {};
    row.querySelectorAll("[data-input]").forEach((field) => {
      if (field.value === "") return;
      args[field.dataset.input] = field.dataset.kind === "number" ? Number(field.value)
        : field.dataset.kind === "boolean" ? field.value === "true" : field.value;
    });
    return { action: row.querySelector(".step-action").value, args };
  });
}

$("routine-add-step").addEventListener("click", () => addRoutineStep());
$("routine-steps").addEventListener("click", (event) => {
  if (event.target.closest("[data-remove-step]")) event.target.closest("li").remove();
});
$("routine-save").addEventListener("click", async () => {
  const body = { name: $("routine-name").value.trim(), steps: readRoutineSteps() };
  const saved = await run(() => api("/api/routines", { method: "POST", body }));
  if (!saved) return;
  toast(`Saved. Say: "start ${saved.name}".`);
  $("routine-name").value = "";
  $("routine-steps").innerHTML = "";
  loadRoutines();
});
$("routine-list").addEventListener("click", async (event) => {
  const start = event.target.closest("[data-run-routine]");
  const edit = event.target.closest("[data-edit-routine]");
  const remove = event.target.closest("[data-delete-routine]");
  if (start) { showScreen("home"); sendCommand(`start ${start.dataset.runRoutine}`); }
  if (edit) {
    const routine = (store.routines || []).find((item) => String(item.id) === edit.dataset.editRoutine);
    if (!routine) return;
    $("routine-name").value = routine.name;
    $("routine-steps").innerHTML = "";
    routine.steps.forEach((step) => addRoutineStep(step));
  }
  if (remove) {
    await run(() => api(`/api/routines/${remove.dataset.deleteRoutine}`, { method: "DELETE" }));
    loadRoutines();
  }
});

// --- quit --------------------------------------------------------------------------------------------------

// After Quit (or Control+C) the page stays open, so say clearly that nothing is listening.
function showStopped() {
  store.stopped = true;
  store.serverState = "idle";
  stopSound();
  orb.setState("idle");
  $("state-line").textContent = "Not running";
  $("stop-button").hidden = true;
  setDot("p-mic", false, "Not running");
  setDot("p-wake", false, "Not running");
  showScreen("home");
  notice("The assistant is not running. To start it, double-click \"Start Assistant\" in the project folder (or run \"python -m assistant\"). This page connects again by itself.");
}

// The assistant was started again: load everything fresh.
async function backOnline() {
  store.stopped = false;
  notice("");
  try { await loadState(); refreshSystem(); } catch { /* it will be tried again on the next connect */ }
}

// The Quit button asks once more by changing its own label, so one stray click does nothing.
let quitTimer = null;
$("quit-button").addEventListener("click", async () => {
  const button = $("quit-button");
  if (!button.classList.contains("armed")) {
    button.classList.add("armed");
    button.textContent = "Click again to quit";
    quitTimer = setTimeout(() => { button.classList.remove("armed"); button.textContent = "Quit the assistant"; }, 4000);
    return;
  }
  clearTimeout(quitTimer);
  button.disabled = true;
  if (await run(() => api("/api/quit", { method: "POST" }))) showStopped();
  button.disabled = false;
  button.classList.remove("armed");
  button.textContent = "Quit the assistant";
});

start();
