// The animated orb in the centre of the home screen.
//
// It has four states and blends smoothly between them:
//   idle       a slow pulse
//   listening  a ring of bars that reacts to the voice level
//   thinking   spinning rings
//   speaking   a circular waveform

const STATES = ["idle", "listening", "thinking", "speaking"];

export class Orb {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.state = "idle";
    this.weights = { idle: 1, listening: 0, thinking: 0, speaking: 0 };
    this.level = 0;        // latest voice level, 0 to 1
    this.smooth = 0;       // the level, smoothed for drawing
    this.realLevel = false; // true when the level comes from real sound
    this.time = 0;
    this.last = performance.now();
    this.rgb = "79, 227, 255";
    this.reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    this.refreshColor();
    this.resize();
    new ResizeObserver(() => this.resize()).observe(canvas);
    requestAnimationFrame((now) => this.frame(now));
  }

  refreshColor() {
    const value = getComputedStyle(document.documentElement).getPropertyValue("--accent-rgb");
    if (value.trim()) this.rgb = value.trim();
  }

  resize() {
    const box = this.canvas.getBoundingClientRect();
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    const size = Math.max(200, Math.round(box.width * ratio));
    if (this.canvas.width !== size) {
      this.canvas.width = size;
      this.canvas.height = size;
    }
  }

  setState(state) {
    if (STATES.includes(state)) this.state = state;
  }

  // Give the orb a sound level between 0 and 1.
  setLevel(level, real = true) {
    this.level = Math.max(0, Math.min(1, level));
    this.realLevel = real;
    this.levelAt = performance.now();
  }

  color(alpha) {
    return `rgba(${this.rgb}, ${alpha})`;
  }

  frame(now) {
    const dt = Math.min(0.05, (now - this.last) / 1000);
    this.last = now;
    this.time += this.reduced ? dt * 0.25 : dt;

    // Ease each state's weight towards 1 (current state) or 0 (the others).
    for (const name of STATES) {
      const target = name === this.state ? 1 : 0;
      this.weights[name] += (target - this.weights[name]) * Math.min(1, dt * 5);
    }

    // With no real sound level (a reply played by the laptop speakers), make
    // a lively level up so the speaking waveform still moves.
    let level = this.level;
    if (!this.levelAt || now - this.levelAt > 250) {
      const t = this.time;
      level = this.state === "speaking"
        ? 0.45 + 0.3 * Math.sin(t * 9.1) * Math.sin(t * 2.3) + 0.15 * Math.sin(t * 15.7)
        : 0;
    }
    this.smooth += (level - this.smooth) * Math.min(1, dt * 12);

    this.draw();
    requestAnimationFrame((next) => this.frame(next));
  }

  draw() {
    const { ctx, canvas, time: t, weights: w } = this;
    const size = canvas.width;
    const c = size / 2;
    const R = size * 0.2;
    const level = Math.max(0, this.smooth);
    ctx.clearRect(0, 0, size, size);

    const breathe = 1 + 0.035 * Math.sin(t * 1.3);
    const core = R * (breathe + 0.22 * level * (w.listening + w.speaking * 0.6));

    // Soft halo
    const halo = ctx.createRadialGradient(c, c, core * 0.4, c, c, R * 2.5);
    halo.addColorStop(0, this.color(0.2 + 0.14 * level));
    halo.addColorStop(1, this.color(0));
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(c, c, R * 2.5, 0, Math.PI * 2);
    ctx.fill();

    // The glowing core
    const sphere = ctx.createRadialGradient(c - core * 0.25, c - core * 0.3, core * 0.05, c, c, core);
    sphere.addColorStop(0, "rgba(255, 255, 255, 0.95)");
    sphere.addColorStop(0.25, this.color(0.9));
    sphere.addColorStop(0.75, this.color(0.3));
    sphere.addColorStop(1, this.color(0.02));
    ctx.fillStyle = sphere;
    ctx.beginPath();
    ctx.arc(c, c, core, 0, Math.PI * 2);
    ctx.fill();

    ctx.lineCap = "round";
    const line = Math.max(1, size / 480);

    // Thin outer ring with tick marks, always there
    ctx.strokeStyle = this.color(0.38);
    ctx.lineWidth = line;
    ctx.beginPath();
    ctx.arc(c, c, R * 2.05, 0, Math.PI * 2);
    ctx.stroke();
    ctx.strokeStyle = this.color(0.22);
    for (let i = 0; i < 72; i++) {
      const a = (i / 72) * Math.PI * 2 + t * 0.05;
      const long = i % 6 === 0;
      const r1 = R * 2.1;
      const r2 = r1 + (long ? R * 0.1 : R * 0.045);
      ctx.beginPath();
      ctx.moveTo(c + Math.cos(a) * r1, c + Math.sin(a) * r1);
      ctx.lineTo(c + Math.cos(a) * r2, c + Math.sin(a) * r2);
      ctx.stroke();
    }

    // Idle: one slow pulse ring moving outwards
    if (w.idle > 0.01) {
      const phase = (t * 0.28) % 1;
      ctx.strokeStyle = this.color(0.45 * (1 - phase) * w.idle);
      ctx.lineWidth = line * 1.4;
      ctx.beginPath();
      ctx.arc(c, c, R * (1.1 + phase * 0.9), 0, Math.PI * 2);
      ctx.stroke();
    }

    // Listening: bars around the core that follow the voice
    if (w.listening > 0.01) {
      ctx.lineWidth = line * 2.2;
      const bars = 64;
      for (let i = 0; i < bars; i++) {
        const a = (i / bars) * Math.PI * 2 - Math.PI / 2;
        const wobble = 0.5 + 0.5 * Math.sin(i * 1.7 + t * 6) * Math.sin(i * 0.37 - t * 2.1);
        const length = R * (0.05 + (0.1 + 0.55 * level) * wobble) * w.listening;
        const r1 = R * 1.36;
        ctx.strokeStyle = this.color((0.35 + 0.6 * wobble) * w.listening);
        ctx.beginPath();
        ctx.moveTo(c + Math.cos(a) * r1, c + Math.sin(a) * r1);
        ctx.lineTo(c + Math.cos(a) * (r1 + length), c + Math.sin(a) * (r1 + length));
        ctx.stroke();
      }
    }

    // Thinking: three arcs spinning at different speeds
    if (w.thinking > 0.01) {
      const rings = [
        { r: 1.32, speed: 1.9, arc: 1.5, width: 2.4 },
        { r: 1.58, speed: -1.3, arc: 2.3, width: 1.6 },
        { r: 1.84, speed: 0.8, arc: 0.9, width: 1.2 },
      ];
      ctx.shadowColor = this.color(0.8);
      ctx.shadowBlur = size / 60;
      for (const ring of rings) {
        const start = t * ring.speed;
        ctx.strokeStyle = this.color(0.85 * w.thinking);
        ctx.lineWidth = line * ring.width;
        ctx.beginPath();
        ctx.arc(c, c, R * ring.r, start, start + ring.arc);
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(c, c, R * ring.r, start + Math.PI, start + Math.PI + ring.arc * 0.5);
        ctx.stroke();
      }
      ctx.shadowBlur = 0;
    }

    // Speaking: a circular waveform
    if (w.speaking > 0.01) {
      const amp = R * (0.04 + 0.2 * level) * w.speaking;
      ctx.strokeStyle = this.color(0.9 * w.speaking);
      ctx.lineWidth = line * 1.8;
      ctx.shadowColor = this.color(0.9);
      ctx.shadowBlur = size / 50;
      ctx.beginPath();
      const steps = 180;
      for (let i = 0; i <= steps; i++) {
        const a = (i / steps) * Math.PI * 2;
        const wave = Math.sin(a * 6 + t * 5.2) * 0.5 + Math.sin(a * 11 - t * 7.1) * 0.3
          + Math.sin(a * 17 + t * 3.4) * 0.2;
        const r = R * 1.5 + amp * wave;
        const x = c + Math.cos(a) * r;
        const y = c + Math.sin(a) * r;
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }
      ctx.closePath();
      ctx.stroke();
      ctx.shadowBlur = 0;
    }
  }
}
