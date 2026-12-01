/**
 * The screen savers' drawings, each a renderer for a canvas of any size: the full screen while the
 * screen saver runs, and the small preview on each style's card in Appearance. A renderer is
 * `make(ctx, w, h, o) => frame(t)`: `o.speed` scales how fast things move (1 is as made), `o.amount`
 * how many there are, and `t` is time in ms that runs at that speed. Nothing here reads the page.
 */
import { formatTime } from '../format.js';

const rand = (a, b) => a + Math.random() * (b - a);

/** The drawings' colours, from the --ss-* tokens (00-tokens.css); named colours where none is set. */
const FALLBACK = {
  ink: 'black',
  star: 'aliceblue',
  'matrix-head': 'palegreen',
  'matrix-trail': 'limegreen',
  clock: 'sandybrown',
  'clock-glow': 'darkorange',
  'aurora-bg': 'black',
  'aurora-1': 'turquoise',
  'aurora-2': 'deepskyblue',
  'aurora-3': 'mediumpurple',
  'aurora-4': 'mediumseagreen',
  'aurora-5': 'cornflowerblue',
  firefly: 'greenyellow',
  'firefly-bg': 'black',
  line: 'lightskyblue',
  night: 'black',
  'water-top': 'midnightblue',
  'water-deep': 'black',
  bubble: 'lightblue',
};
let _colours = null;
function c(name) {
  if (!_colours) {
    _colours = {};
    const cs = typeof document !== 'undefined' ? getComputedStyle(document.documentElement) : null;
    for (const k of Object.keys(FALLBACK)) _colours[k] = (cs && cs.getPropertyValue(`--ss-${k}`).trim()) || FALLBACK[k];
  }
  return _colours[name];
}

/** Fills the whole canvas with a colour at an opacity (a fading trail when it is below 1). */
function wash(ctx, w, h, colour, alpha = 1) {
  ctx.globalAlpha = alpha;
  ctx.fillStyle = colour;
  ctx.fillRect(0, 0, w, h);
  ctx.globalAlpha = 1;
}

/** Green code falling down a black screen. */
function matrixRain(ctx, w, h, o) {
  const size = Math.max(7, Math.round(16 * Math.min(1, h / 800)));
  const drops = new Array(Math.ceil(w / size)).fill(0).map(() => Math.floor(rand(0, h / size)));
  const lit = Math.min(1, 0.5 * o.amount); // how many columns fall at once
  const chars = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ@#$%&*+-/<>~ｦｱｳｴｵｶｷｹｺｻｼｽｾｿﾀﾂﾃﾅﾆﾇﾈﾊﾋﾎﾏﾐﾑﾒﾓﾔﾕﾗﾘﾜ';
  wash(ctx, w, h, c('ink'));
  return () => {
    wash(ctx, w, h, c('ink'), 0.08);
    ctx.font = `${size}px monospace`;
    for (let i = 0; i < drops.length; i++) {
      if ((i * 0.618) % 1 > lit + 0.5) continue;
      const ch = chars[Math.floor(Math.random() * chars.length)];
      const x = i * size;
      const y = Math.floor(drops[i]) * size;
      ctx.fillStyle = c('matrix-head');
      ctx.fillText(ch, x, y);
      ctx.fillStyle = c('matrix-trail');
      ctx.fillText(ch, x, y - size);
      if (y > h && Math.random() > 0.975) drops[i] = 0;
      drops[i] += o.speed;
    }
  };
}

/** Stars rushing past, as if in flight. */
function starfield(ctx, w, h, o) {
  const n = Math.max(30, Math.round(((w * h) / 4600) * o.amount));
  const stars = Array.from({ length: n }, () => ({ x: rand(-w, w), y: rand(-h, h), z: rand(1, w) }));
  const speed = Math.max(2, w / 160) * o.speed;
  return () => {
    wash(ctx, w, h, c('ink'), 0.25);
    ctx.fillStyle = c('star');
    for (const s of stars) {
      s.z -= speed;
      if (s.z <= 0) Object.assign(s, { x: rand(-w, w), y: rand(-h, h), z: w });
      const k = w / 5 / s.z;
      const px = s.x * k + w / 2;
      const py = s.y * k + h / 2;
      if (px < 0 || px > w || py < 0 || py > h) continue;
      const near = 1 - s.z / w;
      ctx.globalAlpha = Math.min(1, near * 1.2);
      ctx.beginPath();
      ctx.arc(px, py, Math.max(0.7, near * 3 * Math.max(0.5, Math.min(1, h / 400))), 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  };
}

/** The glowing clock (the full screen shows it as page text, drifting; this is its picture). */
function retroClock(ctx, w, h) {
  return () => {
    wash(ctx, w, h, c('ink'));
    const text = formatTime(new Date(), { hour: '2-digit', minute: '2-digit', hour12: false });
    ctx.font = `700 ${Math.round(h * 0.42)}px monospace`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.shadowColor = c('clock-glow');
    ctx.shadowBlur = h * 0.12;
    ctx.fillStyle = c('clock');
    ctx.fillText(text, w / 2, h / 2);
    ctx.shadowBlur = 0;
  };
}

/** Soft bands of light drifting across the dark. */
function aurora(ctx, w, h, o) {
  const all = [
    { tone: 'aurora-1', y: 0.38, amp: 0.1, freq: 1.3, speed: 0.00021 },
    { tone: 'aurora-2', y: 0.5, amp: 0.08, freq: 1.9, speed: 0.00016 },
    { tone: 'aurora-3', y: 0.62, amp: 0.07, freq: 1.1, speed: 0.00012 },
    { tone: 'aurora-4', y: 0.3, amp: 0.06, freq: 2.4, speed: 0.00019 },
    { tone: 'aurora-5', y: 0.7, amp: 0.05, freq: 0.8, speed: 0.0001 },
  ];
  const bands = all.slice(0, Math.max(1, Math.min(all.length, Math.round(3 * o.amount))));
  return (now) => {
    ctx.globalCompositeOperation = 'source-over';
    wash(ctx, w, h, c('aurora-bg'), 0.35);
    ctx.globalCompositeOperation = 'lighter';
    for (const b of bands) {
      for (let pass = 0; pass < 3; pass++) {
        ctx.beginPath();
        for (let x = 0; x <= w; x += Math.max(4, w / 120)) {
          const t = now * b.speed;
          const y =
            h * (b.y + b.amp * Math.sin((x / w) * Math.PI * 2 * b.freq + t * 6) + 0.03 * Math.sin(t * 3 + x / 90));
          if (x === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.strokeStyle = c(b.tone);
        ctx.globalAlpha = (0.05 + pass * 0.03) * (0.8 + 0.2 * Math.sin(now * 0.0003 + b.freq));
        ctx.lineWidth = h * (0.16 - pass * 0.05);
        ctx.stroke();
      }
    }
    ctx.globalAlpha = 1;
    ctx.globalCompositeOperation = 'source-over';
  };
}

/** Little lights wandering and glowing in the dark. */
function fireflies(ctx, w, h, o) {
  const n = Math.max(Math.round(8 * o.amount), Math.round(((w * h) / 22000) * o.amount));
  const flies = Array.from({ length: n }, () => ({
    x: rand(0, w),
    y: rand(0, h),
    a: rand(0, Math.PI * 2),
    p: rand(0, Math.PI * 2),
    v: rand(0.2, 0.7),
  }));
  const r = Math.max(2, h / 90);
  return (now) => {
    wash(ctx, w, h, c('firefly-bg'), 0.3);
    for (const f of flies) {
      f.a += rand(-0.15, 0.15);
      f.x = (f.x + Math.cos(f.a) * f.v * (h / 400) * o.speed + w) % w;
      f.y = (f.y + Math.sin(f.a) * f.v * (h / 400) * o.speed + h) % h;
      const glow = 0.35 + 0.65 * Math.max(0, Math.sin(now * 0.002 + f.p));
      const g = ctx.createRadialGradient(f.x, f.y, 0, f.x, f.y, r * 4);
      g.addColorStop(0, c('firefly'));
      g.addColorStop(1, 'transparent');
      ctx.globalAlpha = glow;
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(f.x, f.y, r * 4, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  };
}

/** Points of light that join up as they drift past each other. */
function constellation(ctx, w, h, o) {
  const n = Math.max(Math.round(18 * o.amount), Math.min(160, Math.round(((w * h) / 16000) * o.amount)));
  const pts = Array.from({ length: n }, () => ({
    x: rand(0, w),
    y: rand(0, h),
    vx: rand(-0.3, 0.3),
    vy: rand(-0.3, 0.3),
  }));
  const reach = Math.max(48, Math.min(w, h) / 4);
  const step = Math.max(0.3, h / 600) * o.speed;
  return () => {
    wash(ctx, w, h, c('night'));
    for (const p of pts) {
      p.x += p.vx * step;
      p.y += p.vy * step;
      if (p.x < 0 || p.x > w) p.vx *= -1;
      if (p.y < 0 || p.y > h) p.vy *= -1;
    }
    ctx.lineWidth = Math.max(0.5, h / 900);
    ctx.strokeStyle = c('line');
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const d = Math.hypot(pts[i].x - pts[j].x, pts[i].y - pts[j].y);
        if (d > reach) continue;
        ctx.globalAlpha = 0.5 * (1 - d / reach);
        ctx.beginPath();
        ctx.moveTo(pts[i].x, pts[i].y);
        ctx.lineTo(pts[j].x, pts[j].y);
        ctx.stroke();
      }
    }
    ctx.globalAlpha = 1;
    ctx.fillStyle = c('star');
    for (const p of pts) ctx.fillRect(p.x - 1, p.y - 1, 2, 2);
  };
}

/** Bubbles rising slowly through deep water. */
function bubbles(ctx, w, h, o) {
  const n = Math.max(Math.round(8 * o.amount), Math.round(((w * h) / 30000) * o.amount));
  const make = (y) => ({ x: rand(0, w), y, r: Math.max(3, rand(h / 80, h / 22)), v: rand(0.3, 1), p: rand(0, 6) });
  const list = Array.from({ length: n }, () => make(rand(0, h)));
  return (now) => {
    const g = ctx.createLinearGradient(0, 0, 0, h);
    g.addColorStop(0, c('water-top'));
    g.addColorStop(1, c('water-deep'));
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
    ctx.lineWidth = Math.max(1, h / 500);
    for (const b of list) {
      b.y -= b.v * Math.max(0.4, h / 500) * o.speed;
      if (b.y + b.r < 0) Object.assign(b, make(h + b.r));
      const x = b.x + Math.sin(now * 0.001 + b.p) * b.r * 0.6;
      ctx.globalAlpha = 0.55;
      ctx.strokeStyle = c('bubble');
      ctx.beginPath();
      ctx.arc(x, b.y, b.r, 0, Math.PI * 2);
      ctx.stroke();
      ctx.globalAlpha = 0.35;
      ctx.fillStyle = c('star');
      ctx.beginPath();
      ctx.arc(x - b.r * 0.35, b.y - b.r * 0.35, b.r * 0.18, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  };
}

/** A plain black screen: the least power, and nothing to burn in. */
function blank(ctx, w, h) {
  return () => wash(ctx, w, h, c('ink'));
}

export const RENDERERS = {
  matrix_rain: matrixRain,
  retro_clock: retroClock,
  starfield,
  aurora,
  fireflies,
  constellation,
  bubbles,
  blank,
};

export const SPEEDS = { min: 0.25, max: 3, normal: 1 };
export const AMOUNTS = { min: 0.25, max: 2, normal: 1 };
const clamp = (v, lo, hi, d) => (Number.isFinite(+v) ? Math.min(hi, Math.max(lo, +v)) : d);

/** Draws `mode` on `canvas` at its shown size; returns stop(). `still` draws one frame only. */
export function runArt(canvas, mode, { fps = 30, still = false, onFrame = null, speed = 1, amount = 1 } = {}) {
  const o = {
    speed: clamp(speed, SPEEDS.min, SPEEDS.max, 1),
    amount: clamp(amount, AMOUNTS.min, AMOUNTS.max, 1),
  };
  const make = RENDERERS[mode] || RENDERERS.matrix_rain;
  const ctx = canvas.getContext('2d');
  if (!ctx) return () => {};
  const dpr = Math.min(2, (typeof window !== 'undefined' && window.devicePixelRatio) || 1);
  const w = Math.max(1, canvas.clientWidth || canvas.width || 300);
  const h = Math.max(1, canvas.clientHeight || canvas.height || 150);
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  ctx.setTransform?.(dpr, 0, 0, dpr, 0, 0);
  const frame = make(ctx, w, h, o);
  let t = Date.now(); // time as the drawing sees it: it runs at the chosen speed
  frame(t);
  if (still || mode === 'blank') return () => {};
  let id = 0;
  let last = 0;
  let wall = 0;
  const every = 1000 / fps;
  const loop = (now) => {
    id = requestAnimationFrame(loop);
    if (now - last < every) return;
    t += (wall ? now - wall : every) * o.speed;
    wall = now;
    last = now;
    if (onFrame && onFrame() === false) {
      cancelAnimationFrame(id);
      return;
    }
    frame(t);
  };
  id = requestAnimationFrame(loop);
  return () => cancelAnimationFrame(id);
}
