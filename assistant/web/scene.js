// The Study: the home screen is one room, drawn as flat SVG.
//
// This file draws the room (window, pinboard, clock, shelf, lamp, desk, radio)
// and keeps it alive: the sky and the wall follow the laptop's clock, the wall
// clock shows the real time, and the person at the desk shows what the
// assistant is doing. Nothing here talks to the backend: app.js tells the
// scene what happened (a state, a voice level, a refusal) and the scene shows it.
//
// Movement is CSS animation of position and opacity only, so it stays smooth.

import { characterSvg, cleanLook } from "./character.js";

// How the room looks at each time of day. "wall" is the dark room, "wallLight"
// the light room. "metal" is the lamp's arm and the radio's aerial in the dark
// room: at night they are lighter than the wall, or they could not be seen. Kept as plain JSON: a test reads this block and checks that
// text stays readable on every wall colour.
/* LOOKS-START */
const LOOKS = {
  "morning": {"wall": "#2F5F86", "wallLight": "#D3E4F0", "skyTop": "#BFDDF2", "skyLow": "#FFE3B0",
              "hills": "#3E7B5E", "sun": "#FFE07A", "metal": "#0F2238", "stars": 0, "birds": 1, "cloud": 0, "glow": 0.26, "hour": 7.5},
  "day":     {"wall": "#2B5A80", "wallLight": "#E2ECF2", "skyTop": "#8CC4EE", "skyLow": "#CDE8FA",
              "hills": "#3E8E5A", "sun": "#FFE07A", "metal": "#0F2238", "stars": 0, "birds": 0, "cloud": 1, "glow": 0.28, "hour": 14.5},
  "sunset":  {"wall": "#1F3A5F", "wallLight": "#F0D6BC", "skyTop": "#7A9CC6", "skyLow": "#F4A259",
              "hills": "#2F5D50", "sun": "#FFD27A", "metal": "#0A1626", "stars": 0, "birds": 0, "cloud": 0, "glow": 0.38, "hour": 17.5},
  "night":   {"wall": "#142640", "wallLight": "#AAB9CF", "skyTop": "#0B1730", "skyLow": "#1B2B4F",
              "hills": "#12261F", "sun": "#FFD27A", "metal": "#4C6C99", "stars": 1, "birds": 0, "cloud": 0, "glow": 0.52, "hour": 0}
};
/* LOOKS-END */

// Where one time of day ends and the next begins (hours on the laptop's clock).
const CHANGES = [[5, "night", "morning"], [10, "morning", "day"], [16, "day", "sunset"], [19, "sunset", "night"]];
const BLEND_HOURS = 1;             // each change is blended over this long, half before and half after

// The sun's way across the window: hour, x, y, size.
const SUN_PATH = [[5, 104, 320, 30], [7.5, 132, 262, 30], [10, 172, 190, 29], [13, 224, 142, 28],
  [14.5, 262, 150, 28], [16, 272, 198, 31], [17.5, 250, 266, 34], [19, 238, 332, 34]];
// The moon's way: hours counted from 19:00.
const MOON_PATH = [[0, 214, 214], [5, 256, 156], [10, 292, 206]];

export const TIMES = ["morning", "day", "sunset", "night"];

export function phaseAt(hour) {
  if (hour >= 5 && hour < 10) return "morning";
  if (hour >= 10 && hour < 16) return "day";
  if (hour >= 16 && hour < 19) return "sunset";
  return "night";
}

const channel = (hex, i) => parseInt(hex.slice(i, i + 2), 16);
function mixColour(a, b, t) {
  const part = (i) => Math.round(channel(a, i) + (channel(b, i) - channel(a, i)) * t)
    .toString(16).padStart(2, "0");
  return `#${part(1)}${part(3)}${part(5)}`.toUpperCase();
}
const mix = (a, b, t) => a + (b - a) * t;
const smooth = (t) => t * t * (3 - 2 * t);

function along(path, at) {
  if (at <= path[0][0]) return path[0].slice(1);
  for (let i = 1; i < path.length; i++) {
    if (at <= path[i][0]) {
      const t = (at - path[i - 1][0]) / (path[i][0] - path[i - 1][0]);
      return path[i].slice(1).map((value, k) => mix(path[i - 1][k + 1], value, t));
    }
  }
  return path[path.length - 1].slice(1);
}

// Everything the room needs to know about one moment: colours, sun and moon.
// One time of day blends slowly into the next; nothing jumps.
export function lookAt(hour) {
  let look = { ...LOOKS[phaseAt(hour)] };
  for (const [change, from, to] of CHANGES) {
    const t = (hour - (change - BLEND_HOURS / 2)) / BLEND_HOURS;
    if (t <= 0 || t >= 1) continue;
    const a = LOOKS[from], b = LOOKS[to], s = smooth(t);
    look = {};
    for (const key of Object.keys(a)) {
      look[key] = typeof a[key] === "string" ? mixColour(a[key], b[key], s) : mix(a[key], b[key], s);
    }
  }
  const [sunX, sunY, sunR] = along(SUN_PATH, hour);
  const sunUp = hour > 4.5 && hour < 19.5;
  const [moonX, moonY] = along(MOON_PATH, (hour - 19 + 24) % 24);
  return { ...look, phase: phaseAt(hour), sunX, sunY, sunScale: sunR / 30, sunShown: sunUp ? 1 : 0, moonX, moonY };
}

// "rain", "cloud" and so on, from the words of the weather action.
export function weatherKind(sky) {
  const words = String(sky || "").toLowerCase();
  if (!words) return "";
  if (words.includes("thunder")) return "storm";
  if (words.includes("snow")) return "snow";
  if (/rain|drizzle|shower/.test(words)) return "rain";
  if (words.includes("fog")) return "fog";
  if (words.includes("partly") || words.includes("mostly clear")) return "partly";
  if (words.includes("cloud") || words.includes("overcast")) return "cloud";
  return "clear";
}

// --- the drawing ----------------------------------------------------------------------------

const cloudShape = (x, y, s = 1) => `<g transform="translate(${x} ${y}) scale(${s})">`
  + `<ellipse cx="0" cy="9" rx="30" ry="11"/><circle cx="-10" cy="2" r="12"/><circle cx="9" cy="-3" r="15"/></g>`;

function windowSvg(uid, place = "") {
  let rain = "", snow = "";
  for (let row = 0; row < 9; row++) {
    for (let x = 78 + (row % 2) * 15; x < 340; x += 30) {
      rain += `<path d="M${x} ${72 + row * 40} l-6 16"/>`;
      if ((x + row) % 2 === 0) snow += `<circle cx="${x + 6}" cy="${80 + row * 40}" r="2.6"/>`;
    }
  }
  return `<g class="sc-window" ${place}>`
    + `<rect x="56" y="380" width="288" height="14" fill="#D9D4C7"/>`
    + `<rect x="70" y="90" width="260" height="290" fill="#F2EFE6"/>`
    + `<clipPath id="sc-pane-${uid}"><rect x="84" y="104" width="232" height="262"/></clipPath>`
    + `<g clip-path="url(#sc-pane-${uid})">`
    +   `<rect class="sc-sky-top" x="84" y="104" width="232" height="150"/>`
    +   `<rect class="sc-sky-low" x="84" y="254" width="232" height="112"/>`
    +   `<g class="sc-stars" fill="#FBF7EC"><circle cx="112" cy="130" r="2.5"/><circle cx="150" cy="170" r="2"/><circle cx="176" cy="122" r="2"/><circle cx="228" cy="196" r="2.5"/><circle cx="292" cy="128" r="2"/><circle cx="130" cy="210" r="2"/><circle cx="268" cy="232" r="1.8"/><circle cx="104" cy="182" r="1.6"/></g>`
    +   `<g class="sc-moon"><circle r="24" fill="#F2EFE6"/><circle cx="-8" cy="-7" r="5" fill="#D9D4C7"/><circle cx="8" cy="8" r="3.5" fill="#D9D4C7"/></g>`
    +   `<circle class="sc-sun" r="30"/>`
    +   `<g class="sc-cloud" fill="#FBF7EC">${cloudShape(84, 150)}</g>`
    +   `<g class="sc-birds" fill="none" stroke="#16302A" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">`
    +     `<g class="sc-flock"><path d="M104 150 l9 -7 l9 7"/><path d="M134 132 l8 -6 l8 6"/></g>`
    +     `<g class="sc-flock b"><path d="M150 168 l10 -7 l10 7"/><path d="M118 190 l7 -5 l7 5"/></g></g>`
    +   `<g class="sc-overcast">${cloudShape(128, 142, 1.5)}${cloudShape(232, 164, 1.7)}${cloudShape(288, 128, 1.2)}</g>`
    +   `<path class="sc-hills" d="M84 366 V318 Q140 280 200 312 T316 296 V366Z"/>`
    +   `<rect class="sc-fog" x="84" y="222" width="232" height="144" fill="#E6EAEE"/>`
    +   `<g class="sc-rain" fill="none" stroke="#E3EEF8" stroke-width="2.4" stroke-linecap="round">${rain}</g>`
    +   `<g class="sc-snow" fill="#FBF7EC">${snow}</g>`
    + `</g>`
    + `<rect x="196" y="104" width="8" height="262" fill="#F2EFE6"/>`
    + `<rect x="84" y="228" width="232" height="8" fill="#F2EFE6"/>`
    + `</g>`;
}

const PARTS = {
  pinboard: `<g class="sc-pinboard"><rect x="420" y="56" width="440" height="280" rx="6" fill="#7A4E28"/><rect x="432" y="68" width="416" height="256" fill="#C79A63"/></g>`,
  clock: `<g class="sc-clock"><circle cx="1000" cy="170" r="66" fill="#0F2238"/><circle cx="1000" cy="170" r="56" fill="#FBF7EC"/>`
    + `<g fill="#0F2238"><rect x="997" y="118" width="6" height="12"/><rect x="997" y="210" width="6" height="12"/><rect x="948" y="167" width="12" height="6"/><rect x="1040" y="167" width="12" height="6"/></g>`
    + `<g stroke="#0F2238" stroke-linecap="round"><path class="sc-hand-hour" d="M1000 170 V140" stroke-width="7"/><path class="sc-hand-min" d="M1000 170 V126" stroke-width="5"/></g>`
    + `<path class="sc-hand-sec" d="M1000 170 V124" stroke="#E4572E" stroke-width="2.5" stroke-linecap="round"/>`
    + `<circle cx="1000" cy="170" r="5" fill="#E4572E"/></g>`,
  shelf: `<rect class="sc-shelf" x="900" y="340" width="320" height="14" fill="#8E5A2D"/>`,
  camera: `<g class="sc-camera"><rect x="946" y="278" width="28" height="14" rx="3" fill="#2B2B2B"/><rect x="930" y="288" width="92" height="52" rx="8" fill="#2B2B2B"/>`
    + `<circle cx="976" cy="314" r="18" fill="#4A6FA5" stroke="#FBF7EC" stroke-width="3"/><circle cx="1008" cy="300" r="4" fill="#FFD27A"/></g>`,
  padlock: `<g class="sc-padlock"><path class="sc-shackle" d="M1074 298 v-14 a14 14 0 0 1 28 0 v14" fill="none" stroke="#D9A441" stroke-width="8"/>`
    + `<rect x="1062" y="296" width="52" height="44" rx="8" fill="#D9A441"/><circle cx="1088" cy="316" r="5" fill="#1F3A5F"/><rect x="1086" y="318" width="4" height="10" rx="2" fill="#1F3A5F"/></g>`,
  plant: `<g class="sc-plant"><g fill="#3E8E5A"><ellipse cx="1178" cy="278" rx="10" ry="30"/><ellipse cx="1160" cy="288" rx="9" ry="24" transform="rotate(-30 1160 288)"/><ellipse cx="1196" cy="288" rx="9" ry="24" transform="rotate(30 1196 288)"/></g><path d="M1152 306 h52 l-6 34 h-40Z" fill="#D98E5F"/></g>`,
  lamp: `<g class="sc-lamp"><polygon class="sc-cone" points="422,394 468,410 830,580 470,580"/>`
    + `<rect class="sc-metal-fill" x="372" y="568" width="76" height="12" rx="6"/>`
    + `<path class="sc-metal" d="M410 568 L372 440 L436 384" fill="none" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>`
    + `<path class="sc-shade" d="M428 356 L482 380 L470 412 L410 388Z" fill="#E4572E"/>`
    + `<circle class="sc-bulb" cx="444" cy="402" r="8"/></g>`,
  papers: `<g class="sc-papers"><rect x="96" y="562" width="170" height="18" fill="#FBF7EC"/><rect x="104" y="548" width="170" height="16" fill="#E2DAC6"/><rect x="92" y="534" width="170" height="16" fill="#FBF7EC" transform="rotate(-2 177 542)"/></g>`,
  radio: `<g class="sc-radio"><path class="sc-metal" d="M1174 496 L1210 430" stroke-width="4" stroke-linecap="round"/>`
    + `<rect x="1040" y="496" width="150" height="84" rx="12" fill="#D9A441"/>`
    + `<circle cx="1085" cy="538" r="26" fill="#0F2238"/><circle cx="1085" cy="538" r="9" fill="#D9A441"/>`
    + `<rect x="1126" y="516" width="48" height="8" rx="4" fill="#0F2238"/><circle cx="1150" cy="552" r="10" fill="#0F2238"/>`
    + `<g class="sc-waves" fill="none" stroke="#FFE9A8" stroke-width="4" stroke-linecap="round"><path class="sc-wave" d="M1222 420 a14 14 0 0 1 0 22"/><path class="sc-wave b" d="M1234 410 a26 26 0 0 1 0 42"/><path class="sc-wave c" d="M1246 400 a38 38 0 0 1 0 62"/></g>`
    + `<g class="sc-mute-tag"><path d="M1210 432 L1224 452" stroke="#FBF7EC" stroke-width="2"/>`
    + `<g transform="rotate(8 1226 466)"><rect x="1198" y="452" width="56" height="28" rx="5" fill="#E4572E"/>`
    + `<path d="M1210 462 h5 l6 -5 v18 l-6 -5 h-5Z" fill="#FBF7EC"/>`
    + `<path d="M1229 460 l9 12 M1238 460 l-9 12" stroke="#FBF7EC" stroke-width="2.6" stroke-linecap="round"/></g></g></g>`,
  mug: `<g class="sc-mug"><g class="sc-steams" fill="none" stroke-width="3" stroke-linecap="round"><path class="sc-steam" d="M304 524 q-6 -10 0 -20"/><path class="sc-steam b" d="M320 524 q6 -10 0 -20"/></g>`
    + `<rect x="290" y="536" width="44" height="44" rx="6" fill="#FBF7EC"/><path d="M334 548 q18 8 0 22" fill="none" stroke="#FBF7EC" stroke-width="6"/></g>`,
  desk: `<g class="sc-desk"><rect x="-400" y="580" width="2080" height="34" fill="#B9773F"/><rect x="-400" y="614" width="2080" height="186" fill="#6E4421"/></g>`,
  drawer: `<g class="sc-drawer"><rect x="1010" y="640" width="210" height="110" rx="6" fill="none" stroke="#B9773F" stroke-width="3"/><circle cx="1115" cy="672" r="8" fill="#B9773F"/></g>`,
};

// The whole room, for a wide screen.
function wideSvg(look, uid) {
  return `<svg class="scene-art" viewBox="0 0 1280 800" aria-hidden="true" focusable="false">`
    + windowSvg(uid) + PARTS.pinboard + PARTS.clock + PARTS.shelf + PARTS.camera + PARTS.padlock + PARTS.plant
    + PARTS.lamp + PARTS.papers
    + `<g class="sc-person">${characterSvg(look, { uid })}</g>`
    + PARTS.radio + PARTS.mug + PARTS.desk + PARTS.drawer + `</svg>`;
}

// A phone: the person at the desk with the lamp and the laptop, and the window behind.
function narrowSvg(look, uid) {
  return `<svg class="scene-art" viewBox="340 290 440 324" aria-hidden="true" focusable="false">`
    + windowSvg(uid, 'transform="translate(450 255) scale(0.5)"') + PARTS.lamp
    + `<g class="sc-person">${characterSvg(look, { uid })}</g>` + PARTS.desk + `</svg>`;
}

// Small pictures of the objects, for the bar at the bottom of a phone.
const ICON_BOXES = { papers: "84 526 198 60", camera: "924 272 104 72", padlock: "1054 264 68 80",
  drawer: "1004 634 222 122", radio: "1034 424 186 160", lamp: "360 348 130 238" };
export function objectIcon(name) {
  const inner = name === "lamp" ? PARTS.lamp.replace(/<polygon class="sc-cone"[^>]*\/>/, "") : PARTS[name];
  return `<svg class="object-icon" data-object="${name}" viewBox="${ICON_BOXES[name]}" aria-hidden="true" focusable="false">${inner}</svg>`;
}

// --- the living scene -----------------------------------------------------------------------

const STATES = ["idle", "listening", "thinking", "speaking"];
let drawn = 0;

export class Scene {
  // root: the element that carries the state (the home screen).
  // wide, narrow: where the two drawings go. vars: the element that gets the colours.
  constructor({ root, wide, narrow, vars = document.documentElement }) {
    this.root = root;
    this.holders = [[wide, wideSvg], [narrow, narrowSvg]].filter(([holder]) => holder);
    this.vars = vars;
    this.look = cleanLook();
    this.state = "idle";
    this.silent = false;
    this.calm = false;
    this.light = false;
    this.timeMode = "auto";          // "auto" follows the clock, or one fixed time of day
    this.clockOffset = 0;            // the laptop's clock minus this device's, in seconds
    this.zoneOffset = null;          // the laptop's time zone, in seconds east of UTC
    this.weather = "";
    this.wall = LOOKS.day.wall;
    this.levelTimer = null;
    this.blockTimer = null;
    this.onPhase = null;             // called when the time of day changes
    this.phase = "";
    this.puzzled = false;
    this.blocked = false;
    this.root.classList.add("poses");
    this.draw();
    this.tick();
    this.timer = setInterval(() => this.tick(), 1000);
  }

  draw() {
    for (const [holder, make] of this.holders) holder.innerHTML = make(this.look, `s${++drawn}`);
    this.lastMinute = -1;
    this.syncSeconds();
  }

  setLook(look) {
    const next = cleanLook(look);
    if (JSON.stringify(next) === JSON.stringify(this.look)) return;
    this.look = next;
    this.draw();
    this.tick();
  }

  setState(state) {
    if (!STATES.includes(state)) state = "idle";
    this.state = state;
    this.root.dataset.state = state;
    clearTimeout(this.levelTimer);
    // Until a voice level arrives, the mouth moves by itself while speaking.
    this.root.classList.toggle("no-level", state === "speaking");
    this.setVar("--level", "0");
    this.pose();
  }

  // How loud the voice (while speaking) or the microphone (while listening) is: 0 to 1.
  setLevel(level) {
    const value = Math.max(0, Math.min(1, Number(level) || 0));
    this.setVar("--level", value.toFixed(2));
    if (this.state !== "speaking") return;
    this.root.classList.remove("no-level");
    clearTimeout(this.levelTimer);
    this.levelTimer = setTimeout(() => {
      if (this.state === "speaking") this.root.classList.add("no-level");
    }, 600);
  }

  // A request was refused: the person shakes their head and the lamp is red for two seconds.
  block() {
    this.root.classList.remove("is-blocked");
    void this.root.offsetWidth;                // lets the head shake start again
    this.root.classList.add("is-blocked");
    this.blocked = true;
    this.pose();
    clearTimeout(this.blockTimer);
    this.blockTimer = setTimeout(() => {
      this.root.classList.remove("is-blocked");
      this.blocked = false;
      this.pose();
    }, 2000);
  }

  setPuzzled(on) {
    if (this.puzzled === !!on) return;
    this.puzzled = !!on;
    this.root.classList.toggle("is-puzzled", this.puzzled);
    this.pose();
  }
  setSilent(on) { this.silent = !!on; this.root.classList.toggle("is-silent", this.silent); this.pose(); }
  setHolding(on) { this.holding = !!on; this.pose(); }
  setLocked(on) { this.root.classList.toggle("is-locked", !!on); }
  setCalm(on) { this.calm = !!on; }

  // One arm can do one thing: a finger on the lips, or holding up a paper.
  pose() {
    const shh = this.silent && this.state === "idle" && !this.puzzled && !this.blocked;
    this.root.classList.toggle("pose-shh", shh);
    this.root.classList.toggle("pose-hold", !shh && !!this.holding);
  }

  setLight(light) { this.light = !!light; this.paint(); }
  setTimeMode(mode) { this.timeMode = TIMES.includes(mode) ? mode : "auto"; this.paint(); }
  setClock(offsetSeconds, zoneSeconds) {
    this.clockOffset = Number(offsetSeconds) || 0;
    if (zoneSeconds !== undefined && zoneSeconds !== null) this.zoneOffset = Number(zoneSeconds);
    this.lastMinute = -1;
    this.syncSeconds();
    this.tick();
  }

  // The weather the weather action last reported ("" when it is not recent).
  setWeather(sky) {
    this.weather = weatherKind(sky);
    this.root.dataset.weather = this.weather;
  }

  // The time on the laptop: hours, minutes and seconds.
  now() {
    const moment = new Date(Date.now() + this.clockOffset * 1000);
    if (this.zoneOffset === null) return [moment.getHours(), moment.getMinutes(), moment.getSeconds()];
    const there = new Date(moment.getTime() + this.zoneOffset * 1000);
    return [there.getUTCHours(), there.getUTCMinutes(), there.getUTCSeconds()];
  }

  setVar(name, value) { this.vars.style.setProperty(name, value); }

  // The second hand runs by itself; it only has to start at the right second.
  syncSeconds() {
    const seconds = this.now()[2] + (Date.now() % 1000) / 1000;
    this.setVar("--second-start", `${(-seconds).toFixed(2)}s`);
    for (const [holder] of this.holders) {
      const hand = holder.querySelector(".sc-hand-sec");
      if (!hand) continue;
      hand.style.animation = "none";
      void hand.getBoundingClientRect();
      hand.style.animation = "";
    }
  }

  tick() {
    const [hours, minutes, seconds] = this.now();
    if (minutes !== this.lastMinute) {
      this.lastMinute = minutes;
      this.setVar("--hour-turn", `${((hours % 12) * 30 + minutes / 2).toFixed(1)}deg`);
      this.setVar("--minute-turn", `${minutes * 6}deg`);
      this.paint();
    } else if (seconds % 30 === 0) {
      this.paint();
    }
  }

  // Colour the room for this moment (or for the time of day chosen in Settings).
  paint() {
    const [hours, minutes] = this.now();
    const hour = this.timeMode === "auto" ? hours + minutes / 60 : LOOKS[this.timeMode].hour;
    const look = lookAt(hour);
    const set = (name, value) => this.setVar(name, value);
    this.wall = this.light ? look.wallLight : look.wall;
    set("--wall", this.wall);
    set("--sky-top", look.skyTop);
    set("--sky-low", look.skyLow);
    set("--hills", look.hills);
    set("--sun", look.sun);
    set("--metal", this.light ? "#0F2238" : look.metal);
    set("--sun-x", `${look.sunX.toFixed(1)}px`);
    set("--sun-y", `${look.sunY.toFixed(1)}px`);
    set("--sun-scale", look.sunScale.toFixed(3));
    set("--sun-shown", String(look.sunShown));
    set("--moon-x", `${look.moonX.toFixed(1)}px`);
    set("--moon-y", `${look.moonY.toFixed(1)}px`);
    set("--stars", look.stars.toFixed(3));
    set("--birds", look.birds.toFixed(3));
    set("--cloud", look.cloud.toFixed(3));
    set("--glow", look.glow.toFixed(3));
    if (look.phase !== this.phase) {
      this.phase = look.phase;
      this.root.dataset.time = look.phase;
      this.onPhase?.(look.phase);
    }
  }
}
