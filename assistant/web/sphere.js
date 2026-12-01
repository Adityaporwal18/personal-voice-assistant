// The particle sphere in the centre of the Home screen.
//
// A few thousand glowing points, drawn with WebGL. All the movement is worked
// out on the graphics chip (in the small programs below), so it stays smooth:
// the page only sends a handful of numbers for every frame.
//
// What the points do:
//   idle       drift slowly around their places on a sphere
//   listening  pull together, and pulse with the level of your voice
//   thinking   leave the sphere and spin as three rings
//   speaking   ripple outward in waves, as strong as the assistant's own voice
//   blocked    flash red and scatter, then come back (a command was refused)
// At the start they fly in from far away and form the sphere.
//
// On a slow device the number of points goes down by itself until the
// picture is smooth again. With "Reduce motion" the sphere stands still and
// only changes shape when the state changes.

const MOST = 5200;          // points kept ready; fewer are drawn on slower devices
const FEWEST = 700;

const VERTEX = `
attribute vec3 aBase;
attribute vec4 aSeed;
uniform float uTime;
uniform vec4 uMix;        // how much of: listening, thinking, speaking, blocked
uniform float uLevel;
uniform float uIntro;
uniform float uSize;
uniform float uSpin;
uniform float uCalm;
varying float vAlpha;

mat3 turnY(float a) { float c = cos(a), s = sin(a); return mat3(c, 0.0, -s, 0.0, 1.0, 0.0, s, 0.0, c); }
mat3 turnX(float a) { float c = cos(a), s = sin(a); return mat3(1.0, 0.0, 0.0, 0.0, c, s, 0.0, -s, c); }
mat3 turnZ(float a) { float c = cos(a), s = sin(a); return mat3(c, s, 0.0, -s, c, 0.0, 0.0, 0.0, 1.0); }

void main() {
  float listen = uMix.x, think = uMix.y, speak = uMix.z, blocked = uMix.w;
  float move = 1.0 - uCalm;
  float t = uTime;

  // Idle: every point wanders a little around its own place.
  vec3 drift = vec3(sin(t * 0.31 + aSeed.x * 6.283), sin(t * 0.27 + aSeed.y * 6.283),
                    sin(t * 0.23 + aSeed.z * 6.283)) * 0.045 * move;
  vec3 p = normalize(aBase + drift) * (1.0 + 0.02 * sin(t * 0.6 + aSeed.w * 6.283) * move);
  p *= mix(1.0, 0.86 + 0.14 * aSeed.w, 0.3);          // a shell with a little depth

  // Listening: pull together, and breathe out with the voice.
  p *= 1.0 - 0.2 * listen + listen * uLevel * (0.08 + 0.26 * aSeed.x);

  // Thinking: three tilted rings, turning in opposite directions.
  float k = floor(aSeed.y * 3.0);
  float way = mod(k, 2.0) < 0.5 ? 1.0 : -1.0;
  float angle = aSeed.x * 6.2832 + t * (0.9 + 0.35 * k) * way * move;
  float radius = 0.74 + 0.17 * k + (aSeed.z - 0.5) * 0.05;
  vec3 ring = vec3(cos(angle) * radius, (aSeed.w - 0.5) * 0.05, sin(angle) * radius);
  ring = turnZ(k * 0.9) * turnX(0.55 + k * 1.05) * ring;
  p = mix(p, ring, think * think * (3.0 - 2.0 * think));

  // Speaking: waves that run from the front of the sphere to the back.
  float spread = acos(clamp(aBase.z, -1.0, 1.0));
  float wave = sin(spread * 9.0 - t * 5.5 * move);
  p *= 1.0 + speak * ((0.03 + 0.17 * uLevel) * wave + 0.07 * uLevel);

  // Blocked: thrown outward.
  vec3 away = normalize(aBase + (aSeed.xyz - 0.5) * 1.2);
  p += away * blocked * (0.3 + 0.9 * aSeed.w);

  // The start: fly in from far away, not all at the same moment.
  float arrived = clamp((uIntro - aSeed.z * 0.45) / 0.55, 0.0, 1.0);
  arrived = 1.0 - pow(1.0 - arrived, 3.0);
  vec3 far = normalize(aSeed.xyz - 0.5 + 0.001) * (3.0 + 2.2 * aSeed.w);
  p = mix(far, p, arrived);

  p = turnX(0.3) * turnY(uSpin) * p;

  // Seen from a little way off: near points are bigger and brighter.
  float near = 3.4 / (3.4 - p.z);
  gl_Position = vec4(p.xy * near * 0.5, 0.0, 1.0);
  gl_PointSize = uSize * near * (0.55 + 0.95 * aSeed.w)
    * (1.0 + (speak * 0.5 + listen * 0.6) * uLevel + blocked * 0.6);
  vAlpha = (0.3 + 0.7 * smoothstep(-1.1, 1.1, p.z)) * (0.5 + 0.5 * aSeed.x) * arrived;
  // Points that fly far out fade before they reach the edge of the picture.
  vAlpha *= 1.0 - smoothstep(0.72, 1.0, max(abs(gl_Position.x), abs(gl_Position.y)));
}`;

const FRAGMENT = `
precision mediump float;
uniform vec3 uColor;
uniform vec3 uAlert;
uniform float uBlocked;
uniform float uLight;
varying float vAlpha;

void main() {
  float d = length(gl_PointCoord - 0.5) * 2.0;
  float glow = pow(smoothstep(1.0, 0.0, d), 1.7);
  vec3 colour = mix(uColor, uAlert, uBlocked);
  colour = mix(colour, vec3(1.0), (1.0 - uLight) * 0.4 * smoothstep(0.55, 0.0, d));
  gl_FragColor = vec4(colour, glow * vAlpha * mix(0.9, 1.0, uLight));
}`;

const STATES = ["idle", "listening", "thinking", "speaking"];

// A small random number maker that gives the same points every time.
function randomMaker(seed) {
  let value = seed;
  return () => {
    value = (value * 1664525 + 1013904223) % 4294967296;
    return value / 4294967296;
  };
}

export class Sphere {
  // Returns null when this browser cannot draw it (the page then uses the flat orb).
  static make(canvas) {
    try {
      const sphere = new Sphere(canvas);
      return sphere.gl ? sphere : null;
    } catch {
      return null;
    }
  }

  constructor(canvas) {
    this.canvas = canvas;
    this.state = "idle";
    this.mix = { listening: 0, thinking: 0, speaking: 0, blocked: 0 };
    this.level = 0;
    this.smooth = 0;
    this.levelAt = 0;
    this.time = 0;
    this.spin = 0;
    this.intro = 0;
    this.blockedUntil = 0;
    this.calm = false;
    this.visible = true;
    this.last = performance.now();
    this.frames = 0;
    this.fps = 60;
    this.checkedAt = this.last;
    this.ratioLimit = 2;
    this.count = Sphere.startCount();
    this.startedWith = this.count;
    this.color = [0.31, 0.89, 1.0];
    this.alert = [1.0, 0.36, 0.4];
    this.light = 0;
    this.needsDraw = true;
    this.setUp();
    if (!this.gl) return;
    canvas.addEventListener("webglcontextlost", (event) => { event.preventDefault(); this.gl = null; });
    canvas.addEventListener("webglcontextrestored", () => { this.setUp(); this.needsDraw = true; });
    new ResizeObserver(() => { this.resize(); this.needsDraw = true; }).observe(canvas);
    this.refreshColor();
    requestAnimationFrame((now) => this.frame(now));
  }

  // Fewer points to begin with on a phone or a small laptop.
  static startCount() {
    const cores = navigator.hardwareConcurrency || 4;
    const memory = navigator.deviceMemory || 4;
    const small = Math.min(screen.width, screen.height) < 700
      || window.matchMedia("(pointer: coarse)").matches;
    let count = small ? 2200 : 4200;
    if (cores <= 4 || memory <= 4) count = Math.round(count * 0.7);
    return count;
  }

  setUp() {
    const gl = this.canvas.getContext("webgl", { alpha: true, antialias: false, depth: false });
    if (!gl) { this.gl = null; return; }
    const compile = (type, source) => {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
      return shader;
    };
    const program = gl.createProgram();
    gl.attachShader(program, compile(gl.VERTEX_SHADER, VERTEX));
    gl.attachShader(program, compile(gl.FRAGMENT_SHADER, FRAGMENT));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
    gl.useProgram(program);

    // The points: spread evenly over a sphere, each with four random numbers.
    const random = randomMaker(20261201);
    const data = new Float32Array(MOST * 7);
    const golden = Math.PI * (3 - Math.sqrt(5));
    const order = Array.from({ length: MOST }, (_, index) => index);
    for (let i = MOST - 1; i > 0; i--) {              // shuffled, so that any first part
      const j = Math.floor(random() * (i + 1));       // of the list still covers the sphere
      [order[i], order[j]] = [order[j], order[i]];
    }
    order.forEach((index, slot) => {
      const y = 1 - (index + 0.5) * 2 / MOST;
      const ring = Math.sqrt(1 - y * y);
      const turn = golden * index;
      data.set([Math.cos(turn) * ring, y, Math.sin(turn) * ring,
        random(), random(), random(), random()], slot * 7);
    });
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    const base = gl.getAttribLocation(program, "aBase");
    const seed = gl.getAttribLocation(program, "aSeed");
    gl.enableVertexAttribArray(base);
    gl.vertexAttribPointer(base, 3, gl.FLOAT, false, 28, 0);
    gl.enableVertexAttribArray(seed);
    gl.vertexAttribPointer(seed, 4, gl.FLOAT, false, 28, 12);
    gl.enable(gl.BLEND);
    gl.clearColor(0, 0, 0, 0);
    this.at = {};
    for (const name of ["uTime", "uMix", "uLevel", "uIntro", "uSize", "uSpin", "uCalm",
      "uColor", "uAlert", "uBlocked", "uLight"]) this.at[name] = gl.getUniformLocation(program, name);
    this.gl = gl;
    this.resize();
  }

  resize() {
    if (!this.gl) return;
    const box = this.canvas.getBoundingClientRect();
    const ratio = Math.min(window.devicePixelRatio || 1, this.ratioLimit);
    const size = Math.max(160, Math.round(box.width * ratio));
    if (this.canvas.width !== size) {
      this.canvas.width = size;
      this.canvas.height = size;
    }
    this.gl.viewport(0, 0, size, size);
  }

  // The accent colour and the theme come from the page's styles.
  refreshColor() {
    const styles = getComputedStyle(document.documentElement);
    const read = (name, fallback) => {
      const parts = styles.getPropertyValue(name).split(",").map((part) => Number(part) / 255);
      return parts.length === 3 && parts.every((part) => Number.isFinite(part)) ? parts : fallback;
    };
    this.color = read("--sphere-rgb", read("--accent-rgb", this.color));
    this.alert = read("--danger-rgb", this.alert);
    this.light = document.documentElement.dataset.theme === "light" ? 1 : 0;
    this.needsDraw = true;
  }

  setState(state) {
    if (STATES.includes(state) && state !== this.state) { this.state = state; this.needsDraw = true; }
  }

  // A sound level between 0 and 1: your voice while listening, its own while speaking.
  setLevel(level) {
    this.level = Math.max(0, Math.min(1, level));
    this.levelAt = performance.now();
  }

  // A command was refused: flash red and scatter.
  block() {
    this.blockedUntil = performance.now() + 420;
    this.needsDraw = true;
  }

  // "Reduce motion": stand still.
  setCalm(calm) {
    this.calm = !!calm;
    if (this.calm) this.intro = 1;
    this.needsDraw = true;
  }

  // Shown for a moment by the page: how many points, and how smooth.
  stats() {
    return { points: this.count, startedWith: this.startedWith, fps: Math.round(this.fps), webgl: !!this.gl };
  }

  // Too slow? Draw fewer points, then a coarser picture.
  watchSpeed(now) {
    const since = now - this.checkedAt;
    if (since < 1500) return;
    this.fps = this.frames * 1000 / since;
    this.frames = 0;
    this.checkedAt = now;
    if (now - this.startedAt < 2500 || this.calm) return;      // the first moments are always busy
    if (this.fps < 48 && this.count > FEWEST) {
      this.count = Math.max(FEWEST, Math.round(this.count * 0.72));
      if (this.fps < 36 && this.ratioLimit > 1) { this.ratioLimit -= 0.5; this.resize(); }
    }
  }

  frame(now) {
    requestAnimationFrame((next) => this.frame(next));
    const dt = Math.min(0.1, (now - this.last) / 1000);
    this.last = now;
    this.startedAt ??= now;
    if (!this.gl || !this.visible || document.visibilityState !== "visible") { this.checkedAt = now; this.frames = 0; return; }
    if (this.canvas.offsetParent === null) { this.checkedAt = now; this.frames = 0; return; }   // another screen is shown

    const blocked = now < this.blockedUntil ? 1 : 0;
    const targets = { listening: this.state === "listening" ? 1 : 0, thinking: this.state === "thinking" ? 1 : 0,
      speaking: this.state === "speaking" ? 1 : 0, blocked };
    let moving = false;
    for (const key of Object.keys(targets)) {
      const speed = key === "blocked" ? (blocked ? 16 : 3.2) : 4.5;
      const step = this.calm ? 1 : 1 - Math.exp(-dt * speed);
      const before = this.mix[key];
      this.mix[key] += (targets[key] - before) * step;
      if (Math.abs(targets[key] - this.mix[key]) > 0.002) moving = true;
    }
    // With no real sound level (the laptop speaks through its own speakers), move gently anyway.
    let level = this.level;
    if (now - this.levelAt > 300) {
      level = this.state === "speaking" ? 0.4 + 0.22 * Math.sin(this.time * 7.3) + 0.14 * Math.sin(this.time * 12.7)
        : this.state === "listening" ? 0.12 + 0.08 * Math.sin(this.time * 3.1) : 0;
    }
    this.smooth += (level - this.smooth) * (1 - Math.exp(-dt * 12));

    if (this.calm) {
      // Stand still: draw only when something changed.
      if (!this.needsDraw && !moving) return;
    } else {
      this.time += dt;
      this.spin += dt * (0.1 + 0.55 * this.mix.thinking + 0.12 * this.mix.speaking);
      if (this.intro < 1) this.intro = Math.min(1, this.intro + dt / 1.9);
    }
    this.needsDraw = false;
    this.draw();
    this.frames += 1;
    this.watchSpeed(now);
  }

  draw() {
    const gl = this.gl;
    const at = this.at;
    if (this.light) gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    else gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE, gl.ONE, gl.ONE);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.uniform1f(at.uTime, this.time);
    gl.uniform4f(at.uMix, this.mix.listening, this.mix.thinking, this.mix.speaking, this.mix.blocked);
    gl.uniform1f(at.uLevel, this.calm ? 0 : this.smooth);
    gl.uniform1f(at.uIntro, this.intro);
    gl.uniform1f(at.uSize, this.canvas.width * (this.light ? 0.0058 : 0.0066));
    gl.uniform1f(at.uSpin, this.spin);
    gl.uniform1f(at.uCalm, this.calm ? 1 : 0);
    gl.uniform3fv(at.uColor, this.color);
    gl.uniform3fv(at.uAlert, this.alert);
    gl.uniform1f(at.uBlocked, Math.min(1, this.mix.blocked * 1.6));
    gl.uniform1f(at.uLight, this.light);
    gl.drawArrays(gl.POINTS, 0, this.count);
  }
}
