// The web app for the Personal Voice Assistant.
//
// It talks to the laptop backend in two ways:
//   - normal requests to /api/... (each one carries this device's token)
//   - one live connection (/ws) on which the backend pushes events and sound

import { Scene, objectIcon } from "./scene.js";
import { PRESETS, COLOUR_NAMES, cleanLook, portraitSvg } from "./character.js";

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
  look: { light: false, calm: false, sounds: true },   // from Settings: theme, less motion, sounds
  clockOffset: 0,      // the laptop's clock minus this device's clock, in seconds
  cardsThisExchange: 0,
};

// The study: the room on the home screen. The person at the desk shows what
// the assistant is doing.
const scene = new Scene({ root: $("screen-home"), wide: $("scene-wide"), narrow: $("scene-narrow") });
// True when the whole room is shown (a laptop). On a phone the pieces stand under each other.
const wideLayout = window.matchMedia("(min-width: 960px) and (min-height: 560px)");
document.querySelectorAll(".nav-icon[data-icon]").forEach((holder) => {
  holder.innerHTML = objectIcon(holder.dataset.icon);
});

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
  routeFromHash();
  connect();
  refreshSystem();
  loadBoard();
  setInterval(loadBoard, 120000);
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
  applyLook(store.info.look);
  applyCharacter(store.info.character);
  applyIdentity(store.info.name);
  renderBadges();
  renderParts();
  renderSecurity();
  showPending(store.info.pending);
  updateScene();
  // Controls that only work on the laptop are switched off on a phone.
  document.querySelectorAll(".laptop-only").forEach((el) => { el.disabled = !store.me.local; });
  document.querySelectorAll(".laptop-only-block").forEach((el) => el.classList.toggle("off", !store.me.local));
}

// The look: a light or a dark room, and how much may move. "Reduce motion" is
// on when it is switched on in Settings, or when the system asks for less motion.
const systemCalm = window.matchMedia("(prefers-reduced-motion: reduce)");
const isCalm = () => !!store.look.calm || systemCalm.matches;

function applyLook(look) {
  if (look) store.look = { ...store.look, ...look };
  const root = document.documentElement;
  root.dataset.theme = store.look.light ? "light" : "dark";
  root.classList.toggle("calm", isCalm());
  scene.setCalm(isCalm());
  scene.setLight(store.look.light);
  scene.setTimeMode(store.look.scene_time || "auto");      // follow the clock, or one fixed time of day
  $("theme-color").content = scene.wall;
}
systemCalm.addEventListener("change", () => applyLook());
// The browser's own bar takes the colour of the wall.
scene.onPhase = () => { $("theme-color").content = scene.wall; };

function applyIdentity(name) {
  document.title = name;
  $("command-input").placeholder = store.me.local
    ? `Type a command, or say "Hey ${name}"`
    : "Type a command, or tap the lamp";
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
      updateScene();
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
      if (mine(event)) { store.serverState = event.state; updateScene(); }
      break;
    case "level":
      // How loud the microphone is while listening, and the voice while speaking.
      if (store.serverState === "listening" || store.serverState === "speaking") scene.setLevel(event.level);
      break;
    case "partial":
      // The words so far, while the user is still speaking.
      if (mine(event) && currentState() === "listening") showHeard(`${event.text} …`, true);
      break;
    case "heard":
      if (mine(event)) beginExchange(event.text);
      break;
    case "reply_part":
      if (mine(event)) appendReply(event.text);
      break;
    case "reply_reset":
      if (mine(event)) { store.replyText = ""; $("t-reply").textContent = ""; say(""); }
      break;
    case "action":
      // Chips are drawn from the final reply. A card is shown as soon as its
      // action is done, and a refused action makes the person shake their head.
      boardSoon();                 // the pinboard and the window show what happened, on every device
      if (!mine(event)) break;
      if (event.card) { addCard(event.card); store.cardsThisExchange += 1; }
      if (event.status === "blocked" || event.status === "denied") showBlocked(event.message);
      break;
    case "reply":
      if (mine(event)) finishExchange(event);
      break;
    case "stopped":
      if (mine(event)) { stopSound(); $("t-reply").classList.remove("streaming"); }
      break;
    case "rejected":
      if (mine(event)) showBlocked("I did not recognise your voice.");
      if (mine(event)) notice(event.pin_needed
        ? "Three voice checks in a row failed. Voice commands are off until you type your PIN on the Security screen."
        : `I did not recognise your voice (score ${Number(event.score).toFixed(2)}). Open Security and type your PIN to continue.`);
      break;
    case "reminder":
      toast(event.text);
      notice(event.text, false);
      boardSoon();
      break;
    case "status":
      if (store.info) { store.info.parts = event; renderParts(); }
      break;
    case "microphone":
      if (store.info) { store.info.parts.microphone_silent = event.silent; renderParts(); }
      break;
    case "settings":
      if (event.look) applyLook(event.look);
      if (event.character) applyCharacter(event.character);
      applyIdentity(event.name);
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
      if (event.status === "done") toast(event.detail);
      else problem(event.detail);
      break;
    case "learned":
      if (mine(event)) toast(`Learned for next time: "${event.heard}" means "${event.meant}".`);
      break;
    case "quit":
      showStopped();
      break;
    case "error":
      problem(event.message);
      break;
  }
}

// --- home: transcript ----------------------------------------------------------------------

// Put a text on the screen word by word. Words that are already there stay
// where they are, and only the new ones fade in.
function showWords(element, text) {
  const words = String(text || "").match(/\S+\s*/g) || [];
  const shown = [...element.querySelectorAll(".w")];
  let same = 0;
  while (same < shown.length && same < words.length && shown[same].textContent === words[same]) same += 1;
  if (!shown.length) element.textContent = "";
  for (const old of shown.slice(same)) old.remove();
  const fresh = document.createDocumentFragment();
  words.slice(same).forEach((word, index) => {
    const span = document.createElement("span");
    span.className = "w";
    span.textContent = word;
    span.style.animationDelay = `${Math.min(index, 14) * 45}ms`;
    fresh.append(span);
  });
  element.append(fresh);
}

// What the user said, on the front of the desk.
function showHeard(text, partial = false) {
  showWords($("t-heard"), text);
  $("t-heard").classList.toggle("partial", partial);
  $("t-heard-label").hidden = !text;
}

// The reply is set in large type. A longer reply gets smaller type, so it still fits.
function sizeReply() {
  const length = $("t-reply").textContent.length;
  $("t-reply").dataset.size = length <= 34 ? "l" : length <= 96 ? "m" : "s";
}

function beginExchange(heard) {
  showHeard(heard);
  store.cardsThisExchange = 0;
  $("t-understood").hidden = true;
  $("t-reply").textContent = "";
  $("t-reply").classList.add("streaming");
  $("t-actions").innerHTML = "";
  notice("");
  say("");
  $("t-confirm").hidden = true;
  store.replyText = "";
  renderBubble();
}

function appendReply(piece) {
  store.replyText += piece;
  showWords($("t-reply"), store.replyText);
  sizeReply();
  $("t-reply").classList.add("streaming");
  // Keep the newest words in view.
  $("t-reply").scrollTop = $("t-reply").scrollHeight;
  if (!wideLayout.matches && !$("answer-cards").childElementCount) $("room").scrollTop = $("room").scrollHeight;
  renderBubble();
}

function chipsHtml(actions) {
  return (actions || []).map((action) => (
    `<span class="chip ${esc(action.status)}" title="${esc(action.message)}">`
    + `${esc(action.action.replaceAll("_", " "))} · ${esc(action.status)}</span>`)).join("");
}

function finishExchange(reply) {
  if (reply.heard !== undefined && reply.heard !== "") showHeard(reply.heard);
  $("t-heard").classList.remove("partial");
  showWords($("t-reply"), reply.text || "");
  store.replyText = reply.text || "";
  sizeReply();
  $("t-reply").classList.remove("streaming");
  // Cards normally arrive one by one as each action finishes. Without the live
  // connection they come with the reply.
  const actions = reply.actions || [];
  if (!store.cardsThisExchange) for (const action of actions) if (action.card) addCard(action.card);
  store.cardsThisExchange = 0;
  if (reply.ui?.clear_cards) clearCards();
  const refused = actions.find((action) => action.status === "blocked" || action.status === "denied");
  const failed = actions.find((action) => action.status === "failed");
  if (refused) showBlocked(refused.message);
  else if (failed) { uiSound("error"); say(failed.message || reply.text, "problem", 8000); }
  else if (reply.ui?.problem) say(reply.text, "problem", 9000);        // no AI service could answer
  else if (actions.some((action) => action.status === "done")) uiSound("done");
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
  renderBubble();
}

// Two things the user should not forget are switched on: silent mode (the
// radio shows it) and a muted microphone (the status line and the lamp show it).
function renderBadges() {
  const silent = !!store.info?.silent_mode;
  const muted = !!store.info?.mic_muted;
  if ($("set-silent_mode")) $("set-silent_mode").checked = silent;
  if ($("set-mic_muted")) $("set-mic_muted").checked = muted;
  scene.setSilent(silent);
  const radioHint = silent ? "Silent mode: replies are text only. Press to let the assistant speak."
    : "The assistant speaks its replies. Press for silent mode.";
  for (const button of [$("radio-button"), $("nav-radio")]) {
    button.setAttribute("aria-pressed", String(silent));
    button.title = radioHint;
  }
  $("radio-label").textContent = silent ? "Silent" : "Voice on";
  $("nav-radio-label").textContent = silent ? "Silent" : "Voice on";
  $("mic-button").classList.toggle("muted", muted);
  $("strip-mute").classList.toggle("is-off", muted);
  $("s-mute").textContent = muted ? "Mic muted" : "Mic on";
  $("strip-mute").title = muted ? "The laptop microphone is muted. Click to unmute."
    : "The laptop microphone is on. Click to mute.";
}

$("strip-mute").addEventListener("click", async () => {
  if (!store.me.local) { toast("The microphone of the laptop can only be muted on the laptop itself."); return; }
  await run(() => api("/api/mic/mute", { method: "POST", body: { muted: !store.info?.mic_muted } }));
});

// The radio: press it to switch silent mode on or off.
async function toggleSilent() {
  const silent = !store.info?.silent_mode;
  if (await saveSetting("silent_mode", silent)) toast(silent ? "Silent mode: I will answer in text only." : "I am speaking again.");
}
$("radio-button").addEventListener("click", toggleSilent);
$("nav-radio").addEventListener("click", toggleSilent);

// --- home: the speech bubble ---------------------------------------------------------------------
//
// The bubble beside the person holds, from most to least pressing: a question
// that needs a yes or a no, a notice (something is missing or went wrong), why
// a request was refused, and the reply while it is being spoken.

const bubble = { text: "", kind: "", timer: null };

// Words for the bubble. "kind" is "blocked" or "problem"; they stay for a few seconds.
function say(text, kind = "", milliseconds = 0) {
  clearTimeout(bubble.timer);
  bubble.text = text || "";
  bubble.kind = text ? kind : "";
  if (text && milliseconds) bubble.timer = setTimeout(() => say(""), milliseconds);
  renderBubble();
}

function renderBubble() {
  const speaking = currentState() === "speaking" && !!store.replyText;
  const words = bubble.text || (speaking ? store.replyText : "");
  const line = $("bubble-say");
  line.textContent = words;
  line.hidden = !words;
  line.dataset.kind = bubble.text ? bubble.kind : "say";
  // The spoken reply is also on the front of the desk: a screen reader reads it there.
  line.setAttribute("aria-hidden", String(!bubble.text));
  const pressing = !$("t-confirm").hidden || !$("t-notice").hidden;
  $("bubble").hidden = !words && !pressing;
  // Something to answer or to know (a question, a refusal, a problem) gets room for
  // its words: on a phone it stands under the room, where it cannot scroll out of view.
  $("bubble").classList.toggle("is-long", pressing || !!bubble.text);
  // Puzzled while something is wrong: a problem in the bubble, or the laptop
  // has no internet (unless "Offline only" was chosen on purpose).
  const offline = store.online === false && !String(store.info?.mode || "").startsWith("offline");
  scene.setPuzzled(bubble.kind === "problem" || (!$("t-notice").hidden && store.noticeIsProblem) || offline);
}

// Something went wrong: on the home screen the person looks puzzled and says
// what, in plain words. On another screen it is a short message at the top.
function problem(text) {
  if (!text) return;
  if (activeScreen() === "home") say(text, "problem", 9000);
  else toast(text, true);
}

// A request was refused: the person shakes their head, the lamp turns red for
// two seconds, and the bubble says why.
function showBlocked(reason = "") {
  scene.block();
  uiSound("error");
  say(reason || "I will not do that.", "blocked", 7000);
}

// Something the user should know: a missing part, a lost connection, a hint.
function notice(text, problem = true) {
  $("t-notice").textContent = text;
  $("t-notice").hidden = !text;
  store.noticeIsProblem = !!text && problem;
  renderBubble();
}

// --- home: what the assistant is doing ---------------------------------------------------------

function currentState() {
  if (store.playing) return "speaking";
  // In a conversation the microphone stays open between a reply and the follow-up.
  if (conversation.on && store.serverState === "idle") return "listening";
  return store.serverState;
}

function updateScene() {
  const state = currentState();
  scene.setState(state);
  const name = store.info?.name || "Assistant";
  const parts = store.info?.parts || {};
  const wakeWorks = usesLaptopMic() && parts.wake && !parts.microphone_silent;
  const muted = !!(store.info?.mic_muted && store.me.local);
  const idleLine = store.stopped ? "Not running"
    : muted ? "Microphone muted"
    : wakeWorks ? `Say "Hey ${name}"` : "Tap the lamp to talk";
  $("state-line").textContent = conversation.on && conversation.lostAt ? "Connecting again"
    : {
      idle: store.info?.parts?.loading ? "Loading the voice models" : idleLine,
      listening: "Listening · lamp is on",
      thinking: "Thinking · lamp is on",
      speaking: "Speaking · lamp is on",
    }[state];
  // The lamp is the push-to-talk button: its label says what a press does now.
  const lampWord = state === "idle" ? (muted ? "Mic muted" : "Talk") : state === "listening" ? "Listening" : "Stop";
  $("lamp-label").textContent = lampWord;
  $("lamp-label-narrow").textContent = lampWord;
  $("wake-line").textContent = wakeWorks ? `Hey ${name}` : name;
  document.body.dataset.state = state;
  $("stop-button").hidden = state === "idle";
  $("mic-button").classList.toggle("live", state === "listening");
  renderTalkButton(state);
  renderBubble();
}

// The big button under the room. On a phone it starts and ends the conversation.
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
    if (store.info.mic_muted) { toast("The microphone is muted. Click \"Mic muted\" at the top, or press Control+Option+M, to unmute."); return; }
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
  updateScene();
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
  scene.setLevel(0);
  updateScene();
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
  if (currentState() === "listening") scene.setLevel(Math.min(1, Math.sqrt(loud / samples.length) * 9));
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
  updateScene();
}

// The live connection is back: carry on with the conversation where it was.
function connectionBack() {
  if (!conversation.on || !conversation.lostAt) return;
  conversation.lostAt = 0;
  socket.send(JSON.stringify({ type: "talk", on: true }));
  toast("Connected again. I am listening.");
  updateScene();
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
      scene.setLevel(Math.min(1, Math.sqrt(sum / samples.length) * 6));
    }, 60);
  }
  updateScene();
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
  updateScene();
}

// Short, soft sounds of the app itself: rising for "I am listening", a light
// double note for "done", falling for "that did not work". They can be
// switched off in Settings. A browser only plays sound after a tap or a key.
const SOUNDS = {
  wake: [[660, 0], [880, 0.09]],
  done: [[784, 0], [1047, 0.1]],
  error: [[330, 0], [247, 0.13]],
};
function uiSound(kind) {
  if (!store.look.sounds || !SOUNDS[kind]) return;
  if (kind === "wake" && usesLaptopMic()) return;       // the laptop plays its own wake sound
  if (!audioContext || audioContext.state !== "running") return;
  for (const [frequency, delay] of SOUNDS[kind]) {
    const oscillator = audioContext.createOscillator();
    const gain = audioContext.createGain();
    const at = audioContext.currentTime + delay;
    oscillator.frequency.value = frequency;
    gain.gain.setValueAtTime(0.0001, at);
    gain.gain.exponentialRampToValueAtTime(0.05, at + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.24);
    oscillator.connect(gain).connect(audioContext.destination);
    oscillator.start(at);
    oscillator.stop(at + 0.26);
  }
}

// --- home: answer cards ---------------------------------------------------------------------------
//
// Something worth looking at (the weather, a timer, a list, the battery, web
// results, a photo) comes as a paper the person holds up. A paper goes away
// after a few seconds, when its cross is pressed, or when you say "clear".
// Every text on a card is put in as text, never as HTML.

const CARD_SECONDS = 16;
const MOST_CARDS = 4;
const svg = (path) => `<svg viewBox="0 0 24 24" aria-hidden="true">${path}</svg>`;
const ICON = {
  sun: svg('<circle cx="12" cy="12" r="4.4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.900 4.900l2.100 2.100M17 17l2.100 2.100M19.100 4.900 17 7M7 17l-2.100 2.100" stroke="currentColor" stroke-width="1.800" stroke-linecap="round" fill="none"/>'),
  cloud: svg('<path d="M7 18.500a4.500 4.500 0 0 1-.6-8.960A5.500 5.500 0 0 1 17 9.200a4.650 4.650 0 0 1 .5 9.300H7Z"/>'),
  partly: svg('<circle cx="8" cy="8" r="3.200"/><path d="M8 1.800v1.700M1.800 8h1.700M3.600 3.600l1.200 1.200M12.400 3.600l-1.200 1.200" stroke="currentColor" stroke-width="1.600" stroke-linecap="round" fill="none"/><path d="M9.500 20a3.800 3.800 0 0 1-.5-7.570A4.800 4.800 0 0 1 18.200 12a4 4 0 0 1 .3 8h-9Z"/>'),
  rain: svg('<path d="M7 14.500a4.300 4.300 0 0 1-.6-8.560A5.300 5.300 0 0 1 16.700 5.400a4.550 4.550 0 0 1 .5 9.100H7Z"/><path d="M8 17.500 7 21M12.500 17.500l-1 3.500M17 17.500 16 21" stroke="currentColor" stroke-width="1.800" stroke-linecap="round" fill="none"/>'),
  storm: svg('<path d="M7 13.500a4.300 4.300 0 0 1-.6-8.560A5.300 5.300 0 0 1 16.700 4.400a4.550 4.550 0 0 1 .5 9.100H7Z"/><path d="m12.500 14.500-3 4.500h3l-1.500 3.500 4.500-5.500h-3l1.500-2.500h-1.500Z"/>'),
  snow: svg('<path d="M7 13.500a4.300 4.300 0 0 1-.6-8.560A5.300 5.300 0 0 1 16.700 4.400a4.550 4.550 0 0 1 .5 9.100H7Z"/><circle cx="8" cy="18" r="1.200"/><circle cx="12.500" cy="20" r="1.200"/><circle cx="16.500" cy="17.500" r="1.200"/>'),
  fog: svg('<path d="M4 8h16M3 12h18M5 16h14M8 20h8" stroke="currentColor" stroke-width="1.900" stroke-linecap="round" fill="none"/>'),
  clock: svg('<circle cx="12" cy="12" r="8.500" fill="none" stroke="currentColor" stroke-width="1.800"/><path d="M12 7v5.200l3.300 2" fill="none" stroke="currentColor" stroke-width="1.800" stroke-linecap="round"/>'),
  bell: svg('<path d="M12 3a5.500 5.500 0 0 0-5.500 5.500c0 4.500-2 6-2 6h15s-2-1.500-2-6A5.500 5.500 0 0 0 12 3Zm-2.200 14.500a2.300 2.300 0 0 0 4.400 0h-4.400Z"/>'),
  check: svg('<path d="M9.500 16.200 5.300 12l-1.400 1.400 5.600 5.600 10.600-10.600-1.400-1.400-9.200 9.200Z"/>'),
  battery: svg('<rect x="2.500" y="7.500" width="17" height="9" rx="2.200" fill="none" stroke="currentColor" stroke-width="1.700"/><rect x="20.400" y="10.400" width="1.800" height="3.200" rx=".6"/><rect x="4.500" y="9.500" width="9" height="5" rx="1"/>'),
  web: svg('<circle cx="12" cy="12" r="8.500" fill="none" stroke="currentColor" stroke-width="1.700"/><path d="M3.500 12h17M12 3.500c2.600 2.400 2.600 14.600 0 17M12 3.500c-2.600 2.400-2.600 14.600 0 17" fill="none" stroke="currentColor" stroke-width="1.500"/>'),
  photo: svg('<path d="M9 4 7.500 6H4.800A1.800 1.800 0 0 0 3 7.800v10.400A1.800 1.800 0 0 0 4.800 20h14.400a1.800 1.800 0 0 0 1.800-1.800V7.800A1.800 1.800 0 0 0 19.200 6h-2.700L15 4H9Zm3 4.600a4.200 4.200 0 1 1 0 8.400 4.200 4.200 0 0 1 0-8.400Z"/>'),
  app: svg('<rect x="3.500" y="4.500" width="17" height="15" rx="2.500" fill="none" stroke="currentColor" stroke-width="1.700"/><path d="M3.500 9h17" stroke="currentColor" stroke-width="1.700"/>'),
  file: svg('<path d="M4 6.500A1.500 1.500 0 0 1 5.500 5h4l2 2.200h7A1.500 1.500 0 0 1 20 8.700v8.800a1.500 1.500 0 0 1-1.500 1.500h-13A1.500 1.500 0 0 1 4 17.500v-11Z"/>'),
  sound: svg('<path d="M4 9v6h4l5 4V5L8 9H4Zm11.500 3a4 4 0 0 0-2-3.500v7a4 4 0 0 0 2-3.500Zm-2-7.700v2.100a6 6 0 0 1 0 11.200v2.100a8 8 0 0 0 0-15.400Z"/>'),
  shield: svg('<path d="M12 2 4 5v6c0 5 3.400 9.300 8 11 4.600-1.700 8-6 8-11V5l-8-3Z"/>'),
  chat: svg('<path d="M4 5.500A1.500 1.500 0 0 1 5.500 4h13A1.500 1.500 0 0 1 20 5.500v9a1.500 1.500 0 0 1-1.500 1.500H10l-4.500 4v-4h0A1.500 1.500 0 0 1 4 14.500v-9Z"/>'),
  memory: svg('<path d="M12 3a6 6 0 0 0-3.500 10.900V16h7v-2.100A6 6 0 0 0 12 3Zm-2.500 15h5v1.300a1.700 1.700 0 0 1-1.700 1.700h-1.600a1.700 1.700 0 0 1-1.700-1.700V18Z"/>'),
  layers: svg('<path d="m12 3 9 5-9 5-9-5 9-5Zm-6.700 8.700L12 15.400l6.700-3.700L21 13l-9 5-9-5 2.300-1.300Z"/>'),
  play: svg('<path d="M8 5.500v13l11-6.500-11-6.500Z"/>'),
};

function weatherIcon(sky) {
  const words = String(sky || "").toLowerCase();
  if (words.includes("thunder")) return ICON.storm;
  if (words.includes("snow")) return ICON.snow;
  if (/rain|drizzle|shower/.test(words)) return ICON.rain;
  if (words.includes("fog")) return ICON.fog;
  if (words.includes("partly") || words.includes("mostly clear")) return ICON.partly;
  if (words.includes("cloud")) return ICON.cloud;
  return ICON.sun;
}

const shown = (value, unit = "") => (value === null || value === undefined ? "--" : `${value}${unit}`);

function cardParts(card) {
  switch (card.kind) {
    case "weather": return {
      title: card.place || "Weather", icon: ICON.cloud,
      body: `<div class="weather-now">${weatherIcon(card.sky)}<div>
          <div class="weather-temp">${esc(shown(card.temp))}<sup>°C</sup></div>
          <div class="weather-sky">${esc(card.sky)}</div></div></div>
        <div class="weather-facts"><span>Feels ${esc(shown(card.feels, "°"))}</span><span>Humidity ${esc(shown(card.humidity, "%"))}</span><span>Wind ${esc(shown(card.wind))} km/h</span></div>
        <div class="weather-days">${(card.days || []).map((day) => `<div><small>${esc(day.day)} · ${esc(day.sky)}</small>${esc(shown(day.max, "°"))} / ${esc(shown(day.min, "°"))} · rain ${esc(shown(day.rain, "%"))}</div>`).join("")}</div>`,
    };
    case "timer": return {
      title: "Timer", icon: ICON.clock, seconds: 0,
      body: `<div class="timer"><svg viewBox="0 0 80 80" aria-hidden="true"><circle class="track" cx="40" cy="40" r="34"/><circle class="left" cx="40" cy="40" r="34" stroke-dasharray="213.630" stroke-dashoffset="0"/></svg>
        <div><div class="timer-time">--:--</div><small>${esc(card.label)}</small></div></div>`,
    };
    case "list": return {
      title: card.title || "List", icon: card.icon === "check" ? ICON.check : ICON.bell,
      body: (card.items || []).length
        ? `<ul>${card.items.map((item) => `<li><span>${esc(item.text)}</span>${item.note ? `<small>${esc(item.note)}</small>` : ""}</li>`).join("")}</ul>${card.more ? `<div class="more">and ${esc(card.more)} more</div>` : ""}`
        : '<div class="more">Nothing here.</div>',
    };
    case "battery": {
      const left = card.minutes_left > 0 ? `about ${Math.floor(card.minutes_left / 60)} h ${Math.floor(card.minutes_left % 60)} min left` : "on battery";
      return {
        title: "Battery", icon: ICON.battery,
        body: `<div class="gauge ${card.percent < 20 && !card.charging ? "low" : ""}"><div class="gauge-body"><div class="gauge-fill" style="width: ${Math.max(3, Math.min(100, Number(card.percent) || 0))}%"></div></div>
          <div><div class="gauge-number">${esc(card.percent)}%</div><small>${card.charging ? "charging" : esc(left)}</small></div></div>`,
      };
    }
    case "web": return {
      title: card.title || "Web results", icon: ICON.web, seconds: 24,
      body: (card.results || []).filter((result) => /^https?:\/\//i.test(result.link)).map((result) => (
        `<a class="web-result" href="${esc(result.link)}" target="_blank" rel="noopener noreferrer"><b>${esc(result.title)}</b><small>${esc(result.source)}</small></a>`)).join(""),
    };
    case "photo": return {
      title: card.title || "Camera", icon: ICON.photo, seconds: 24,
      body: `<div class="photo"><img src="${esc(card.image)}" alt="The photo that was asked about"><p lang="${esc(card.lang || "en")}">${esc(card.text)}</p></div>`,
    };
    default: return null;
  }
}

function addCard(card) {
  const parts = cardParts(card);
  if (!parts || !parts.body) return null;
  const box = document.createElement("article");
  box.className = "acard";
  box.dataset.kind = card.kind;
  box.innerHTML = `<header class="acard-head">${parts.icon}<button type="button" class="acard-title">${esc(parts.title)}</button>`
    + '<button type="button" class="acard-close" aria-label="Close this card">×</button></header>' + parts.body;
  box.querySelector(".acard-close").addEventListener("click", () => removeCard(box));
  // In the pile only the top paper is open: pressing the heading of another one brings it up.
  box.querySelector(".acard-title").addEventListener("click", () => {
    if (box !== $("answer-cards").firstElementChild) $("answer-cards").prepend(box);
  });
  const seconds = parts.seconds ?? CARD_SECONDS;
  if (seconds) {
    // The line at the bottom runs out, and then the card leaves. Pointing at
    // the card holds the line (see design.css).
    const life = document.createElement("i");
    life.className = "life";
    life.style.animationDuration = `${seconds}s`;
    life.addEventListener("animationend", () => removeCard(box));
    box.append(life);
    if (isCalm()) box.leaveTimer = setTimeout(() => removeCard(box), seconds * 1000);
  }
  if (card.kind === "timer") runTimerCard(box, card);
  if (card.kind === "photo") box.release = () => URL.revokeObjectURL(card.image);
  const stack = $("answer-cards");
  stack.prepend(box);
  cardsChanged();
  // On a phone the cards are under the words: bring the new one into view.
  if (!wideLayout.matches) {
    setTimeout(() => box.scrollIntoView({ block: "nearest", behavior: isCalm() ? "auto" : "smooth" }), 80);
  }
  for (const extra of [...stack.querySelectorAll(".acard:not(.leaving)")].slice(MOST_CARDS)) removeCard(extra);
  return box;
}

// A timer card: the ring shrinks until the time is up.
function runTimerCard(box, card) {
  const ring = box.querySelector(".left");
  const text = box.querySelector(".timer-time");
  const tick = () => {
    const left = card.ends - (Date.now() / 1000 + store.clockOffset);
    if (left <= 0) {
      clearInterval(box.ticker);
      ring.style.strokeDashoffset = "213.63";
      text.textContent = "Done";
      box.classList.add("done");
      box.leaveTimer = setTimeout(() => removeCard(box), 8000);
      return;
    }
    const whole = Math.ceil(left);
    text.textContent = `${String(Math.floor(whole / 60)).padStart(2, "0")}:${String(whole % 60).padStart(2, "0")}`;
    box.querySelector(".acard-title").textContent = `Timer · ${text.textContent}`;   // readable in the pile too
    ring.style.strokeDashoffset = String(213.63 * (1 - Math.min(1, left / card.seconds)));
  };
  tick();
  box.ticker = setInterval(tick, 250);
}

function removeCard(box) {
  if (!box || box.classList.contains("leaving")) return;
  box.classList.add("leaving");
  clearInterval(box.ticker);
  clearTimeout(box.leaveTimer);
  const gone = () => {
    box.release?.();
    box.remove();
    cardsChanged();
  };
  box.addEventListener("animationend", gone, { once: true });
  setTimeout(gone, 600);
}

// The speech bubble stands on top of the pile of papers, however tall the pile is.
new ResizeObserver(() => {
  $("screen-home").style.setProperty("--pile", `${$("answer-cards").offsetHeight}px`);
}).observe($("answer-cards"));

// With a card on show, the person holds it up.
function cardsChanged() {
  const any = !!document.querySelector("#answer-cards .acard:not(.leaving)");
  $("screen-home").classList.toggle("has-cards", any);
  scene.setHolding(any);
}

function clearCards() {
  document.querySelectorAll("#answer-cards .acard").forEach(removeCard);
}

async function sendCommand(text) {
  getAudioContext();   // lets a phone play the spoken reply, and this page its soft sounds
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
$("lamp-button").addEventListener("click", talk);
$("lamp-button-narrow").addEventListener("click", talk);
$("talk-button").addEventListener("click", talk);
$("stop-button").addEventListener("click", stopEverything);
$("confirm-yes").addEventListener("click", () => answerQuestion(true));
$("confirm-no").addEventListener("click", () => answerQuestion(false));

async function answerQuestion(yes) {
  $("t-confirm").hidden = true;
  await run(() => api("/api/confirm", { method: "POST", body: { yes } }));
}

// Keyboard shortcuts. Each object in the room has one, shown on its label:
// L (or Space) lamp, R radio, A activity, C camera, K security ("key"),
// D settings ("drawer"), H back to the study, Escape stops.
const SHORTCUT_SCREENS = { a: "activity", c: "camera", k: "security", d: "settings", h: "home" };

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") { stopEverything(); return; }
  if (event.ctrlKey || event.metaKey || event.altKey || event.repeat) return;
  const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(event.target.tagName) || event.target.isContentEditable;
  if (typing || document.querySelector("dialog[open]") || !$("gate").hidden) return;
  const onButton = event.target.tagName === "BUTTON" || event.target.tagName === "A";
  const home = activeScreen() === "home";
  const key = event.key.toLowerCase();
  if (event.code === "Space" && !onButton && home) { event.preventDefault(); talk(); return; }
  if (key === "l" && home) { event.preventDefault(); talk(); return; }
  if (key === "r" && home) { event.preventDefault(); toggleSilent(); return; }
  if (SHORTCUT_SCREENS[key]) { event.preventDefault(); showScreen(SHORTCUT_SCREENS[key]); }
});

// --- the room's real data: the weather in the window (and the notes on the pinboard) ---------------

// What the laptop knows for the room. Asked for at the start, after every
// action, and every two minutes (a weather report is shown for three hours).
async function loadBoard() {
  if (store.stopped || !store.token) return;
  let board;
  try { board = await api("/api/board"); } catch { return; }
  // Rain, snow, fog or clouds in the window, when the weather action reported them lately.
  scene.setWeather(board.weather ? board.weather.sky : "");
  renderBoard(board);
}

let boardTimer = null;
function boardSoon() {
  clearTimeout(boardTimer);
  boardTimer = setTimeout(loadBoard, 500);
}

// --- home: the pinboard --------------------------------------------------------------------------
//
// Real notes: reminders that are waiting, saved routines, what was done today
// and what was refused. At most six, newest first. A note that was not there
// before drops onto the board. Tapping a note opens it.

const board = { notes: [], known: null };

function renderBoard(data) {
  const notes = data.notes || [];
  const pinboard = $("pinboard");
  const fresh = (note) => board.known !== null && !board.known.has(note.id + "|" + (note.count || ""));
  pinboard.dataset.count = String(notes.length);
  pinboard.innerHTML = notes.map((note, index) => `<li>
      <button type="button" class="note${fresh(note) ? " fresh" : ""}" data-kind="${esc(note.kind)}" data-index="${index}" aria-haspopup="dialog">
        <span class="note-label">${esc(note.label)}</span>
        <span class="note-title">${esc(note.title)}</span>
        <span class="note-body">${esc(note.body)}</span>
      </button></li>`).join("")
    + (notes.length ? "" : `<li><div class="note" data-kind="empty">
        <span class="note-label">Pinboard</span>
        <span class="note-body">Nothing is pinned yet. Reminders, routines and what I did today show up here.</span></div></li>`)
    + (data.more ? `<li class="board-more-item"><a class="board-more" href="#activity" data-screen="activity">+${Number(data.more)} more in Activity</a></li>` : "");
  board.notes = notes;
  board.known = new Set(notes.map((note) => note.id + "|" + (note.count || "")));
}

$("pinboard").addEventListener("click", (event) => {
  const button = event.target.closest("button.note");
  if (button) openNote(board.notes[Number(button.dataset.index)]);
});

const NOTE_SCREENS = { activity: "Open Activity", settings: "Open Settings" };

function openNote(note) {
  if (!note) return;
  const dialog = $("note-dialog");
  dialog.dataset.kind = note.kind;
  $("note-kind").textContent = note.label;
  $("note-title").textContent = note.kind === "done" ? `${note.title} done today` : note.title;
  $("note-body").innerHTML = (note.lines?.length ? note.lines : [note.body]).map((line) => `<p>${esc(line)}</p>`).join("");
  const action = $("note-action");
  action.hidden = !NOTE_SCREENS[note.screen];
  action.textContent = NOTE_SCREENS[note.screen] || "";
  action.dataset.screen = note.screen || "";
  dialog.showModal();
}
$("note-close").addEventListener("click", () => $("note-dialog").close());
$("note-action").addEventListener("click", () => {
  $("note-dialog").close();
  showScreen($("note-action").dataset.screen);
});

// --- the status line ---------------------------------------------------------------------------------

function tickClock() {
  $("p-time").textContent = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

async function refreshSystem() {
  if (store.stopped) return;
  let system;
  try { system = await api("/api/system"); } catch { return; }
  // The laptop's battery (also when seen on a phone).
  $("strip-battery").hidden = !system.battery;
  if (system.battery) {
    $("s-battery").textContent = `${system.battery.percent}%${system.battery.charging ? " +" : ""}`;
    $("strip-battery").classList.toggle("low", system.battery.percent < 20 && !system.battery.charging);
    $("strip-battery").title = `Laptop battery: ${system.battery.percent}%${system.battery.charging ? ", charging" : ""}`;
  }
  if (system.time) {
    store.clockOffset = system.time - Date.now() / 1000;
    scene.setClock(store.clockOffset, system.zone);
  }
  $("p-cpu").textContent = `${system.cpu}%`;
  $("p-mem").textContent = `${system.memory}%`;
  if (store.online !== system.online) {
    const before = store.online;
    store.online = system.online;
    if (!system.online) say("The laptop has no internet. I can still control the laptop, and answer with the offline model.", "problem", 12000);
    else if (before === false) say("The internet is back.", "", 4000);
    else renderBubble();
  }
  $("p-net").textContent = system.online ? "Online" : "Offline";
  $("p-net-dot").className = `dot ${system.online ? "on" : "bad"}`;
  $("p-mode").textContent = system.mode;
  if (system.last_provider) $("p-provider").textContent = system.last_provider;
}

function renderParts() {
  const parts = store.info?.parts || {};
  const security = store.info?.security || {};
  if (parts.microphone_silent && store.me.local) {
    notice("The microphone gives only silence. Allow the microphone for your terminal app in System Settings, Privacy and Security, Microphone. Then restart the assistant.");
  }
  // The padlock on the shelf is closed while the voice lock is on.
  const locked = !!(security.voice_enrolled && security.voice_lock);
  scene.setLocked(locked);
  $("padlock-label").textContent = locked ? "Security · locked" : "Security";
  updateScene();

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

const SCREENS = ["home", "activity", "camera", "security", "settings"];

function showScreen(name) {
  if (!SCREENS.includes(name)) name = "home";
  document.querySelectorAll(".screen").forEach((el) => el.classList.toggle("active", el.id === `screen-${name}`));
  document.querySelectorAll(".nav-btn[data-screen]").forEach((el) => el.classList.toggle("active", el.dataset.screen === name));
  document.body.dataset.screen = name;
  // The address shows the screen, so the browser's Back button leads back to the study.
  const hash = name === "home" ? "" : `#${name}`;
  if (location.hash !== hash) history.pushState(null, "", hash || location.pathname);
  if (name !== "camera") stopCamera();
  if (name === "camera") loadCamera();
  if (name === "activity") loadActivity();
  if (name === "security") loadSecurity();
  if (name === "settings") loadSettings();
}

function routeFromHash() {
  const name = location.hash.slice(1);
  showScreen(SCREENS.includes(name) ? name : "home");
}
window.addEventListener("popstate", routeFromHash);

// Every link to a screen: the objects in the room, the bar at the bottom, "Back to the study".
document.addEventListener("click", (event) => {
  const link = event.target.closest("a[data-screen]");
  if (!link) return;
  event.preventDefault();
  showScreen(link.dataset.screen);
});

// --- activity ------------------------------------------------------------------------------------------

const timeText = (seconds) => new Date(seconds * 1000).toLocaleString([], {
  day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

// "Today", "Yesterday", or the date: the tab between two days on the Activity desk.
function dayText(seconds) {
  const day = new Date(seconds * 1000), today = new Date();
  const days = Math.round((new Date(today.getFullYear(), today.getMonth(), today.getDate())
    - new Date(day.getFullYear(), day.getMonth(), day.getDate())) / 86400000);
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  return day.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });
}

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
  let lastDay = "";
  $("timeline").innerHTML = shown.length ? shown.map((item, index) => {
    const statuses = item.actions.map((a) => a.status);
    const mark = statuses.some((status) => status === "blocked" || status === "denied") ? "blocked"
      : statuses.includes("failed") ? "failed" : "";
    // The stamp on the sheet: what became of the request.
    const stamp = mark === "blocked" ? "Refused" : mark === "failed" ? "Failed"
      : statuses.includes("done") ? "Done" : statuses.includes("asked") ? "Asked" : "";
    // A tab where a new day begins.
    const day = dayText(item.ts);
    const tab = day === lastDay ? "" : `<li class="day"><span>${esc(day)}</span></li>`;
    lastDay = day;
    return `${tab}
    <li class="${mark}" style="animation-delay: ${Math.min(index, 10) * 35}ms">
      <span class="node" title="${esc(item.actions[0]?.action.replaceAll("_", " ") || "conversation")}">${actionIcon(item.actions, mark)}</span>
      <div class="entry">
        ${stamp ? `<span class="stamp stamp-${stamp.toLowerCase()}">${stamp}</span>` : ""}
        <div class="when">${esc(timeText(item.ts))} · ${esc(item.device)}${item.provider ? ` · ${esc(item.provider)}` : ""}</div>
        <div class="said">${esc(item.said)}</div>
        <div class="answer">${esc(item.reply)}</div>
        ${detailLine(item)}
        <div class="chips">${chipsHtml(item.actions.map((a) => ({ action: a.action, status: a.status, message: a.detail })))}</div>
      </div>
    </li>`;
  }).join("") : '<li class="empty">Nothing here yet. Ask the assistant something.</li>';
}

// The icon on the timeline: what kind of thing was done for a command.
const ACTION_ICONS = [
  [/weather/, "partly"], [/timer|alarm|remind|scheduled|time/, "clock"], [/todo/, "check"],
  [/camera|screen|screenshot/, "photo"], [/web|site|search|news/, "web"], [/youtube|music|play/, "play"],
  [/volume|mute|silent|brightness/, "sound"], [/battery/, "battery"], [/file|folder|trash|clipboard|save/, "file"],
  [/remember|forget|fact|memory/, "memory"], [/routine|briefing/, "layers"], [/lock|voice_check|pin|private|mode/, "shield"],
  [/app|window|open|close|quit/, "app"],
];
function actionIcon(actions, mark) {
  if (mark === "blocked") return ICON.shield;
  const name = actions.find((a) => a.action !== "voice_check")?.action || "";
  for (const [pattern, icon] of ACTION_ICONS) if (name && pattern.test(name)) return ICON[icon];
  return ICON.chat;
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

// The word on top of the viewfinder: off, live, looking, or a photo.
const CAMERA_WORDS = { off: "Camera off", live: "Live", looking: "Looking", photo: "Photo" };
function cameraStatus(status) {
  $("viewfinder").dataset.status = status;
  $("camera-status").textContent = CAMERA_WORDS[status];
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
  $("camera-scan").hidden = true;
  $("camera-again").hidden = true;
  $("camera-capture").disabled = false;
  cameraStatus(cameraStream ? "live" : "off");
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
  answer.hidden = true;
  $("camera-scan").hidden = false;                 // the scanning line, while it looks
  cameraStatus("looking");
  $("camera-capture").disabled = true;
  getAudioContext();
  const form = new FormData();
  form.append("image", blob, "photo.jpg");
  form.append("question", $("camera-question").value.trim());
  form.append("mode", store.cameraMode);
  const result = await run(() => api("/api/vision", { method: "POST", body: form }));
  $("camera-scan").hidden = true;
  answer.textContent = result ? result.text : "I could not look at that photo.";
  answer.lang = result?.lang || "en";
  answer.hidden = false;                           // the answer, on the paper slip under the camera
  cameraStatus("photo");
  uiSound(result ? "done" : "error");
  // The same answer as a card on the Home screen, with the photo.
  if (result) addCard({ kind: "photo", image: URL.createObjectURL(blob), text: result.text, lang: result.lang });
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
  "sound_wake", "sound_idle", "light_theme", "reduce_motion", "ui_sounds",
  "char_glasses", "char_beard", "char_cap"];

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
  if (key === "assistant_name") {
    applyIdentity(result.settings.assistant_name);
    if (store.info) store.info.name = result.settings.assistant_name;
  }
  if (["light_theme", "reduce_motion", "ui_sounds", "scene_time"].includes(key)) {
    applyLook({ light: result.settings.light_theme, calm: result.settings.reduce_motion,
      sounds: result.settings.ui_sounds, scene_time: result.settings.scene_time });
  }
  if (key.startsWith("char_")) applyCharacter(characterFrom(result.settings));
  return result;
}

// --- settings: the look of the person ---------------------------------------------------------------

const CHARACTER_PARTS = ["outfit", "outfit_colour", "skin", "hair", "hair_colour", "face", "glasses", "beard", "cap"];
const characterFrom = (settings) => Object.fromEntries(CHARACTER_PARTS.map((part) => [part, settings[`char_${part}`]]));

// The look of the person: in the room, on the phone and in the preview.
function applyCharacter(look) {
  if (!look) return;
  store.character = cleanLook(look);
  scene.setLook(store.character);
  renderCharacterEditor();
}

function renderCharacterEditor() {
  const look = store.character || cleanLook();
  $("character-preview").innerHTML = portraitSvg(look, { uid: "preview" });
  document.querySelectorAll(".swatches").forEach((group) => {
    const colour = look[group.dataset.setting.replace("char_", "")];
    group.querySelectorAll(".swatch").forEach((button) => {
      const chosen = button.dataset.value === colour;
      button.classList.toggle("active", chosen);
      button.setAttribute("aria-pressed", String(chosen));
    });
    const picker = group.querySelector('input[type="color"]');
    if (picker) picker.value = colour.toLowerCase();
  });
}

// The round colour buttons, and a picker for any other colour where the design asks for one.
document.querySelectorAll(".swatches").forEach((group) => {
  const key = group.dataset.setting, part = key.replace("char_", "");
  group.innerHTML = PRESETS[group.dataset.presets].map((colour) => (
    `<button type="button" class="swatch" data-value="${esc(colour)}" style="--swatch:${esc(colour)}"`
    + ` aria-label="${esc(COLOUR_NAMES[colour] || colour)}" title="${esc(COLOUR_NAMES[colour] || colour)}"></button>`)).join("")
    + (group.dataset.picker ? `<label>Other <input type="color" aria-label="Pick any ${esc(group.dataset.picker)}"></label>` : "");
  // The preview follows at once. The colour is saved when it is chosen.
  const choose = (colour, save) => {
    store.character = cleanLook({ ...store.character, [part]: colour });
    renderCharacterEditor();
    if (save) saveSetting(key, colour.toUpperCase());
  };
  group.addEventListener("click", (event) => {
    const button = event.target.closest(".swatch");
    if (button) choose(button.dataset.value, true);
  });
  const picker = group.querySelector('input[type="color"]');
  if (picker) {
    picker.addEventListener("input", () => choose(picker.value, false));
    picker.addEventListener("change", () => choose(picker.value, true));
  }
});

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
    applyCharacter(characterFrom(settings));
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
  if (result) { toast(`Hello, I am ${result.settings.assistant_name} now.`); updateScene(); loadWake(); }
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
    ? `Press ${data.hotkey.label} anywhere on the laptop to mute or unmute the microphone. While it is muted, the status line in the study says so and nothing is heard, not even the wake phrase.`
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
  boardSoon();                       // the new routine is pinned to the board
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
    boardSoon();
  }
});

// --- quit --------------------------------------------------------------------------------------------------

// After Quit (or Control+C) the page stays open, so say clearly that nothing is listening.
function showStopped() {
  store.stopped = true;
  store.serverState = "idle";
  stopSound();
  updateScene();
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
