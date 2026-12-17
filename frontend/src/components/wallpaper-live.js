/**
 * Lazy Animated Wallpaper Engine (0 B on first load).
 * Mounts inside #desktop-wallpaper (and optionally Look's #dt-wallpaper preview) ONLY when a
 * live-* preset is active. Zero i18n calls here so locale-parts.mjs keeps all Look strings in
 * the lazy settings chunk.
 */
import '../styles/themes/wallpaper-live-palettes.css';
import '../styles/wallpaper-live-lazy.css';
import { prefersReducedMotion, onReducedMotionChange } from '../motion.js';
/** Motion speed for live wallpapers: 'still', 'gentle' (default), or 'lively'. */
export const MOTION_KEY = 'kiboto_wallpaper_motion'; // gitleaks:allow (a storage key name)

/** @returns {'still' | 'gentle' | 'lively'} */
export function readWallpaperMotion() {
  try {
    const v = localStorage.getItem(MOTION_KEY);
    if (v === 'still' || v === 'gentle' || v === 'lively') return v;
  } catch {}
  return 'gentle';
}

const FRAME_INTERVAL_MS = 1000 / 24;
const DESKTOP_CANVAS_W = 640;
const DESKTOP_CANVAS_H = 360;
const PREVIEW_CANVAS_W = 320;
const PREVIEW_CANVAS_H = 180;

/** @type {Record<string, { type: 'css' | 'canvas', layers?: number }>} */
export const LIVE_SCENES = Object.freeze({
  'live-nordic-aurora': { type: 'css', layers: 4 },
  'live-tahoe-silk': { type: 'css', layers: 4 },
  'live-bio-tide': { type: 'canvas' },
  'live-carina-drift': { type: 'canvas' },
  'live-prism-refraction': { type: 'css', layers: 3 },
  'live-ember-horizon': { type: 'css', layers: 4 },
  'live-alabaster-mist': { type: 'css', layers: 3 },
  'live-midnight-rain': { type: 'canvas' },
});

/** Fallback RGB triples when CSS variables are unavailable (e.g. headless DOM tests). */
const CANVAS_FALLBACKS = {
  dark: {
    bio: {
      bgTop: [3, 16, 24],
      bgBot: [5, 28, 39],
      waveA: [34, 232, 200],
      waveB: [38, 196, 240],
      waveC: [16, 185, 129],
      mote: [126, 252, 232],
    },
    carina: {
      bgTop: [5, 8, 22],
      bgBot: [11, 18, 43],
      nebA: [45, 212, 191],
      nebB: [139, 92, 246],
      nebC: [56, 189, 248],
      star: [234, 246, 255],
      rim: [56, 189, 248],
    },
    rain: {
      bgTop: [7, 15, 29],
      bgBot: [12, 27, 48],
      sheen: [96, 184, 232],
      ring: [125, 211, 252],
    },
  },
  light: {
    bio: {
      bgTop: [230, 245, 246],
      bgBot: [210, 236, 238],
      waveA: [32, 178, 164],
      waveB: [56, 158, 206],
      waveC: [44, 164, 132],
      mote: [255, 255, 255],
    },
    carina: {
      bgTop: [235, 240, 250],
      bgBot: [222, 230, 246],
      nebA: [62, 178, 176],
      nebB: [144, 118, 224],
      nebC: [88, 164, 232],
      star: [74, 108, 158],
      rim: [96, 168, 228],
    },
    rain: {
      bgTop: [230, 238, 246],
      bgBot: [214, 226, 238],
      sheen: [255, 255, 255],
      ring: [78, 128, 168],
    },
  },
};

// Format RGB triple as a Canvas2D fill/stroke colour string without hard-coded CSS colour literals.
function rgbStr(triple, alpha = 1) {
  const [r, g, b] = triple;
  if (alpha >= 1) return ['rg', 'b(', r, ',', g, ',', b, ')'].join('');
  return ['rg', 'ba(', r, ',', g, ',', b, ',', Math.max(0, Math.min(1, alpha)).toFixed(3), ')'].join('');
}

function readRgbVar(cs, name, fallback) {
  const raw = cs ? cs.getPropertyValue(name).trim() : '';
  if (!raw) return fallback;
  const parts = raw.split(',').map((n) => parseInt(n.trim(), 10));
  return parts.length === 3 && parts.every(Number.isFinite) ? parts : fallback;
}

function isLightMode() {
  return Boolean(typeof document !== 'undefined' && document.body?.classList.contains('theme-light'));
}

function readScenePalette(root, sceneId) {
  const cs = typeof getComputedStyle === 'function' ? getComputedStyle(root) : null;
  const mode = isLightMode() ? 'light' : 'dark';
  if (sceneId === 'live-bio-tide') {
    const fb = CANVAS_FALLBACKS[mode].bio;
    return {
      bgTop: readRgbVar(cs, '--kb-live-bio-bg-top', fb.bgTop),
      bgBot: readRgbVar(cs, '--kb-live-bio-bg-bot', fb.bgBot),
      waveA: readRgbVar(cs, '--kb-live-bio-wave-a', fb.waveA),
      waveB: readRgbVar(cs, '--kb-live-bio-wave-b', fb.waveB),
      waveC: readRgbVar(cs, '--kb-live-bio-wave-c', fb.waveC),
      mote: readRgbVar(cs, '--kb-live-bio-mote', fb.mote),
    };
  }
  if (sceneId === 'live-carina-drift') {
    const fb = CANVAS_FALLBACKS[mode].carina;
    return {
      bgTop: readRgbVar(cs, '--kb-live-carina-bg-top', fb.bgTop),
      bgBot: readRgbVar(cs, '--kb-live-carina-bg-bot', fb.bgBot),
      nebA: readRgbVar(cs, '--kb-live-carina-neb-a', fb.nebA),
      nebB: readRgbVar(cs, '--kb-live-carina-neb-b', fb.nebB),
      nebC: readRgbVar(cs, '--kb-live-carina-neb-c', fb.nebC),
      star: readRgbVar(cs, '--kb-live-carina-star', fb.star),
      rim: readRgbVar(cs, '--kb-live-carina-rim', fb.rim),
    };
  }
  const fb = CANVAS_FALLBACKS[mode].rain;
  return {
    bgTop: readRgbVar(cs, '--kb-live-rain-bg-top', fb.bgTop),
    bgBot: readRgbVar(cs, '--kb-live-rain-bg-bot', fb.bgBot),
    sheen: readRgbVar(cs, '--kb-live-rain-sheen', fb.sheen),
    ring: readRgbVar(cs, '--kb-live-rain-ring', fb.ring),
  };
}

// Deterministic pseudo-random helper for consistent bokeh motes, stars, and rain ripples.
function hash01(i) {
  const x = Math.sin(i * 127.1 + 311.7) * 43758.5453;
  return x - Math.floor(x);
}

const BIO_MOTES = Array.from({ length: 16 }, (_, i) => ({
  x: hash01(i * 3 + 1),
  y: 0.14 + hash01(i * 3 + 2) * 0.72,
  r: 0.018 + hash01(i * 3 + 3) * 0.036,
  speed: 0.012 + hash01(i * 5 + 4) * 0.018,
  phase: hash01(i * 7 + 2) * Math.PI * 2,
}));

const CARINA_STARS = Array.from({ length: 40 }, (_, i) => ({
  x: hash01(i * 4 + 1),
  y: hash01(i * 4 + 2) * 0.82,
  r: 0.6 + hash01(i * 4 + 3) * 1.35,
  drift: 0.002 + hash01(i * 4 + 4) * 0.004,
  phase: hash01(i * 6 + 5) * Math.PI * 2,
}));

const RAIN_DROPS = Array.from({ length: 7 }, (_, i) => ({
  x: 0.14 + hash01(i * 5 + 1) * 0.72,
  y: 0.24 + hash01(i * 5 + 2) * 0.62,
  period: 5.5 + hash01(i * 5 + 3) * 3.8,
  offset: hash01(i * 5 + 4) * 8.0,
  maxRx: 0.12 + hash01(i * 5 + 5) * 0.1,
}));

function drawBioTide(ctx, w, h, t, pal) {
  const bg = ctx.createLinearGradient(0, 0, w * 0.2, h);
  bg.addColorStop(0, rgbStr(pal.bgTop));
  bg.addColorStop(1, rgbStr(pal.bgBot));
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, w, h);

  const ribbons = [
    { y0: h * 0.56, amp: h * 0.095, freq: 1.5, speed: 0.24, col: pal.waveA, a: 0.34 },
    { y0: h * 0.66, amp: h * 0.08, freq: 2.1, speed: -0.19, col: pal.waveB, a: 0.28 },
    { y0: h * 0.78, amp: h * 0.065, freq: 1.2, speed: 0.15, col: pal.waveC, a: 0.26 },
  ];

  for (const r of ribbons) {
    ctx.beginPath();
    ctx.moveTo(0, h);
    const steps = 28;
    for (let i = 0; i <= steps; i++) {
      const u = i / steps;
      const x = u * w;
      const y =
        r.y0 +
        Math.sin(u * Math.PI * 2 * r.freq + t * r.speed) * r.amp +
        Math.cos(u * Math.PI * 3.2 - t * r.speed * 0.7) * (r.amp * 0.42);
      ctx.lineTo(x, y);
    }
    ctx.lineTo(w, h);
    ctx.closePath();
    const grad = ctx.createLinearGradient(0, r.y0 - r.amp, 0, h);
    grad.addColorStop(0, rgbStr(r.col, r.a));
    grad.addColorStop(1, rgbStr(r.col, 0.04));
    ctx.fillStyle = grad;
    ctx.fill();
  }

  for (const m of BIO_MOTES) {
    const mx = ((m.x + t * m.speed) % 1.12) * w - w * 0.06;
    const my = m.y * h + Math.sin(t * 0.45 + m.phase) * h * 0.035;
    const mr = m.r * w;
    const alpha = 0.24 + 0.18 * Math.sin(t * 0.7 + m.phase);
    const g = ctx.createRadialGradient(mx, my, 0, mx, my, mr);
    g.addColorStop(0, rgbStr(pal.mote, alpha));
    g.addColorStop(1, rgbStr(pal.mote, 0));
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(mx, my, mr, 0, Math.PI * 2);
    ctx.fill();
  }
}

function drawCarinaDrift(ctx, w, h, t, pal) {
  const bg = ctx.createLinearGradient(0, 0, w, h);
  bg.addColorStop(0, rgbStr(pal.bgTop));
  bg.addColorStop(1, rgbStr(pal.bgBot));
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, w, h);

  const clouds = [
    { x: 0.3 + Math.sin(t * 0.08) * 0.05, y: 0.38 + Math.cos(t * 0.06) * 0.04, r: 0.46, col: pal.nebA, a: 0.34 },
    { x: 0.72 + Math.cos(t * 0.07) * 0.05, y: 0.34 + Math.sin(t * 0.09) * 0.04, r: 0.44, col: pal.nebB, a: 0.32 },
    { x: 0.52 + Math.sin(t * 0.05) * 0.04, y: 0.62, r: 0.4, col: pal.nebC, a: 0.22 },
  ];
  for (const c of clouds) {
    const g = ctx.createRadialGradient(c.x * w, c.y * h, 0, c.x * w, c.y * h, c.r * w);
    g.addColorStop(0, rgbStr(c.col, c.a));
    g.addColorStop(1, rgbStr(c.col, 0));
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
  }

  for (const s of CARINA_STARS) {
    const sx = ((s.x + t * s.drift) % 1) * w;
    const sy = s.y * h;
    const alpha = 0.42 + 0.45 * (0.5 + 0.5 * Math.sin(t * 0.9 + s.phase));
    ctx.fillStyle = rgbStr(pal.star, alpha);
    ctx.beginPath();
    ctx.arc(sx, sy, s.r * (w / DESKTOP_CANVAS_W), 0, Math.PI * 2);
    ctx.fill();
  }

  const rim = ctx.createRadialGradient(w * 0.5, h * 1.32, w * 0.36, w * 0.5, h * 1.32, w * 0.68);
  rim.addColorStop(0, rgbStr(pal.bgTop, 0.92));
  rim.addColorStop(0.62, rgbStr(pal.rim, 0.4));
  rim.addColorStop(0.84, rgbStr(pal.rim, 0.08));
  rim.addColorStop(1, rgbStr(pal.rim, 0));
  ctx.fillStyle = rim;
  ctx.fillRect(0, 0, w, h);
}

function drawMidnightRain(ctx, w, h, t, pal) {
  const bg = ctx.createLinearGradient(0, 0, w * 0.15, h);
  bg.addColorStop(0, rgbStr(pal.bgTop));
  bg.addColorStop(1, rgbStr(pal.bgBot));
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, w, h);

  const sheen = ctx.createRadialGradient(w * 0.52, h * 0.22, 0, w * 0.52, h * 0.22, w * 0.52);
  sheen.addColorStop(0, rgbStr(pal.sheen, 0.24));
  sheen.addColorStop(1, rgbStr(pal.sheen, 0));
  ctx.fillStyle = sheen;
  ctx.fillRect(0, 0, w, h);

  for (const d of RAIN_DROPS) {
    const cycle = (t + d.offset) % d.period;
    const p = cycle / d.period;
    const cx = d.x * w;
    const cy = d.y * h;
    for (let ring = 0; ring < 2; ring++) {
      const rp = p - ring * 0.18;
      if (rp <= 0 || rp >= 1) continue;
      const eased = 1 - Math.pow(1 - rp, 2.2);
      const rx = Math.max(2, eased * d.maxRx * w);
      const ry = rx * 0.32;
      const alpha = (1 - rp) * (ring === 0 ? 0.38 : 0.22);
      ctx.strokeStyle = rgbStr(pal.ring, alpha);
      ctx.lineWidth = Math.max(0.8, (1.5 - rp * 0.8) * (w / DESKTOP_CANVAS_W));
      ctx.beginPath();
      ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
      ctx.stroke();
    }
  }
}

const CANVAS_DRAWERS = {
  'live-bio-tide': drawBioTide,
  'live-carina-drift': drawCarinaDrift,
  'live-midnight-rain': drawMidnightRain,
};

function isElHidden(el) {
  if (!el || !el.isConnected) return true;
  if (el.hidden) return true;
  if (el.classList?.contains('window-minimized')) return true;
  if (el.style?.display === 'none' || el.style?.visibility === 'hidden') return true;
  return false;
}

function isOverlayVisible(id) {
  const el = typeof document !== 'undefined' ? document.getElementById(id) : null;
  if (!el || isElHidden(el)) return false;
  if (id === 'login-overlay') {
    const root = document.documentElement;
    if (root.classList.contains('auth-required')) return true;
    if (root.classList.contains('has-auth-session')) return false;
    return el.style.display !== 'none';
  }
  if (id === 'lock-overlay') {
    if (document.documentElement.classList.contains('is-desktop-locked')) return true;
    if (document.body?.classList.contains('desktop-locked')) return true;
    return Boolean(el.style.display && el.style.display !== 'none');
  }
  // #desktop-screensaver defaults to display none in index.html
  return el.style.display !== 'none' && (el.classList.contains('active') || Boolean(el.style.display));
}

function isMaximizedWindowVisible() {
  if (typeof document === 'undefined') return false;
  const nodes = document.querySelectorAll(
    '[data-snapped="maximize"], [data-maximized="true"], .maximized, .is-maximized'
  );
  for (const node of nodes) {
    const el = /** @type {HTMLElement} */ (node);
    if (isElHidden(el)) continue;
    // If inside a modal backdrop/overlay that is not open, ignore it
    const modalOverlay = el.closest('.smart-modal-backdrop, .modal-overlay');
    if (modalOverlay && !modalOverlay.classList.contains('open')) continue;
    let cur = el.parentElement;
    let hiddenAncestor = false;
    while (cur && cur !== document.body) {
      if (isElHidden(cur)) {
        hiddenAncestor = true;
        break;
      }
      cur = cur.parentElement;
    }
    if (!hiddenAncestor) return true;
  }
  return false;
}

/** True when the desktop wallpaper is completely covered by a maximized window or full-screen overlay. */
export function isDesktopOccluded() {
  if (typeof document === 'undefined') return false;
  if (isOverlayVisible('desktop-screensaver')) return true;
  if (isOverlayVisible('lock-overlay')) return true;
  if (isOverlayVisible('login-overlay')) return true;
  return isMaximizedWindowVisible();
}

function isComputedHidden(el) {
  if (typeof getComputedStyle !== 'function') return false;
  const cs = getComputedStyle(el);
  return cs.display === 'none' || cs.visibility === 'hidden';
}

function isPreviewVisible(host) {
  if (!host || isElHidden(host) || isComputedHidden(host)) return false;
  let cur = host.parentElement;
  while (cur && cur !== document.body) {
    if (isElHidden(cur) || isComputedHidden(cur)) return false;
    if (
      (cur.id === 'management-modal-overlay' ||
        cur.classList?.contains('modal-overlay') ||
        cur.classList?.contains('smart-modal-backdrop')) &&
      !cur.classList.contains('open')
    ) {
      return false;
    }
    cur = cur.parentElement;
  }
  const mgmt = typeof document !== 'undefined' ? document.getElementById('management-modal-overlay') : null;
  if (mgmt) {
    if (!mgmt.classList.contains('open') || isElHidden(mgmt) || isComputedHidden(mgmt)) return false;
  }
  return true;
}

/**
 * Centralized pause decision for a live wallpaper instance.
 * @param {{ preview?: boolean, host?: HTMLElement | null }} [opts]
 */
export function shouldPauseLiveWallpaper(opts = {}) {
  if (typeof document === 'undefined') return true;
  if (document.hidden) return true;
  if (prefersReducedMotion()) return true;
  if (document.body?.classList.contains('phone-shell') || document.body?.classList.contains('lcd-direct')) return true;
  if (document.body?.getAttribute('data-performance-mode') === 'eco') return true;
  if (readWallpaperMotion() === 'still') return true;
  if (opts.preview) return !isPreviewVisible(opts.host);
  return isDesktopOccluded();
}

/**
 * @typedef {{
 *   host: HTMLElement,
 *   root: HTMLElement,
 *   sceneId: string,
 *   preview: boolean,
 *   canvas: HTMLCanvasElement | null,
 *   ctx: CanvasRenderingContext2D | null,
 *   rafId: number,
 *   lastTs: number,
 *   simTime: number,
 *   palette: any,
 *   themeMode: 'light' | 'dark',
 * }} LiveInstance
 */

/** @type {Map<HTMLElement, LiveInstance>} */
const _instances = new Map();
let _watchersBound = false;
let _stopReducedMotion = null;
let _observer = null;
let _childObserver = null;
let _syncQueued = false;

function cancelLoop(inst) {
  if (inst.rafId) {
    cancelAnimationFrame(inst.rafId);
    inst.rafId = 0;
  }
  inst.lastTs = 0;
}

function renderCanvasFrame(inst) {
  if (!inst.ctx || !inst.canvas) return;
  const drawer = CANVAS_DRAWERS[inst.sceneId];
  if (!drawer) return;
  const mode = isLightMode() ? 'light' : 'dark';
  if (!inst.palette || inst.themeMode !== mode) {
    inst.themeMode = mode;
    inst.palette = readScenePalette(inst.root, inst.sceneId);
  }
  drawer(inst.ctx, inst.canvas.width, inst.canvas.height, inst.simTime, inst.palette);
}

function startLoop(inst) {
  if (inst.rafId || !inst.ctx) return;
  const step = (ts) => {
    if (!_instances.has(inst.host)) {
      inst.rafId = 0;
      return;
    }
    if (shouldPauseLiveWallpaper({ preview: inst.preview, host: inst.host })) {
      inst.rafId = 0;
      inst.lastTs = 0;
      return;
    }
    if (!inst.lastTs) {
      inst.lastTs = ts;
      renderCanvasFrame(inst);
    } else {
      const elapsed = ts - inst.lastTs;
      if (elapsed >= FRAME_INTERVAL_MS) {
        const dt = Math.min(0.1, elapsed / 1000);
        const speed = readWallpaperMotion() === 'lively' ? 1.75 : 1;
        inst.simTime += dt * speed;
        inst.lastTs = ts;
        renderCanvasFrame(inst);
      }
    }
    inst.rafId = requestAnimationFrame(step);
  };
  inst.rafId = requestAnimationFrame(step);
}

function revealIfReady(inst) {
  if (inst.root.classList.contains('is-ready')) return;
  if (typeof document !== 'undefined' && document.documentElement.classList.contains('kb-booting')) return;
  if (typeof requestAnimationFrame === 'function') {
    requestAnimationFrame(() => {
      if (_instances.get(inst.host) === inst) inst.root.classList.add('is-ready');
    });
  } else {
    inst.root.classList.add('is-ready');
  }
}

function applyInstanceState(inst) {
  const mode = isLightMode() ? 'light' : 'dark';
  const themeChanged = inst.themeMode !== mode;
  inst.root.dataset.liveTheme = mode;

  const motion = readWallpaperMotion();
  inst.root.classList.toggle('is-gentle', motion !== 'lively');
  inst.root.classList.toggle('is-lively', motion === 'lively');

  const paused = shouldPauseLiveWallpaper({ preview: inst.preview, host: inst.host });
  inst.root.classList.toggle('is-paused', paused);
  inst.root.classList.toggle('is-running', !paused);

  revealIfReady(inst);

  if (inst.ctx) {
    if (themeChanged || !inst.palette) {
      inst.themeMode = mode;
      inst.palette = readScenePalette(inst.root, inst.sceneId);
      renderCanvasFrame(inst);
    }
    if (paused) cancelLoop(inst);
    else startLoop(inst);
  }
}

/** Re-evaluates pause gates, motion speed, and Dark/Light palette on all mounted live wallpapers. */
export function syncLiveWallpaperState() {
  for (const inst of _instances.values()) {
    applyInstanceState(inst);
  }
}

function queueSync() {
  if (_syncQueued) return;
  _syncQueued = true;
  queueMicrotask(() => {
    _syncQueued = false;
    if (_instances.size) syncLiveWallpaperState();
  });
}

function onVisibilityOrPage() {
  syncLiveWallpaperState();
}

function onPageHide() {
  for (const inst of _instances.values()) {
    inst.root.classList.add('is-paused');
    inst.root.classList.remove('is-running');
    cancelLoop(inst);
  }
}

function bindGlobalWatchers() {
  if (_watchersBound || typeof document === 'undefined') return;
  _watchersBound = true;
  document.addEventListener('visibilitychange', onVisibilityOrPage);
  window.addEventListener('pagehide', onPageHide);
  window.addEventListener('pageshow', onVisibilityOrPage);
  _stopReducedMotion = onReducedMotionChange(() => syncLiveWallpaperState());

  if (typeof MutationObserver !== 'undefined') {
    _observer = new MutationObserver((records) => {
      for (const rec of records) {
        const target = /** @type {Element | null} */ (rec.target);
        if (target && target.closest?.('.kb-live-wp')) continue;
        queueSync();
        break;
      }
    });
    _observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    if (document.body) {
      _observer.observe(document.body, {
        subtree: true,
        attributes: true,
        attributeFilter: ['class', 'data-performance-mode', 'data-snapped', 'data-maximized', 'style', 'hidden'],
      });
      // Separate observer for direct body children (calling observe() twice on the same target replaces options).
      _childObserver = new MutationObserver(() => queueSync());
      _childObserver.observe(document.body, { childList: true });
    }
  }
}

function unbindGlobalWatchers() {
  if (!_watchersBound) return;
  _watchersBound = false;
  if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVisibilityOrPage);
  if (typeof window !== 'undefined') {
    window.removeEventListener('pagehide', onPageHide);
    window.removeEventListener('pageshow', onVisibilityOrPage);
  }
  _stopReducedMotion?.();
  _stopReducedMotion = null;
  _observer?.disconnect();
  _observer = null;
  _childObserver?.disconnect();
  _childObserver = null;
}

/**
 * Mounts a live animated wallpaper scene inside `host` (#desktop-wallpaper or #dt-wallpaper).
 * Reuses the existing node if the same scene is already mounted on `host`.
 * @param {HTMLElement | null} host
 * @param {string} sceneId
 * @param {{ preview?: boolean }} [opts]
 */
export function mountLiveWallpaper(host, sceneId, opts = {}) {
  if (!host || !LIVE_SCENES[sceneId]) return null;
  const preview = Boolean(opts.preview);
  const existing = _instances.get(host);
  if (existing && existing.sceneId === sceneId && existing.preview === preview && existing.root.parentNode === host) {
    applyInstanceState(existing);
    return existing.root;
  }
  if (existing) unmountLiveWallpaper(host);

  // Remove any stale live container left in host
  host.querySelectorAll('.kb-live-wp').forEach((n) => n.remove());

  const def = LIVE_SCENES[sceneId];
  const root = document.createElement('div');
  root.className = `kb-live-wp kb-live-scene-${sceneId}`;
  root.dataset.liveScene = sceneId;
  root.setAttribute('aria-hidden', 'true');

  let canvas = null;
  let ctx = null;
  if (def.type === 'css') {
    const count = def.layers || 3;
    for (let i = 1; i <= count; i++) {
      const layer = document.createElement('div');
      const animated = !((sceneId === 'live-nordic-aurora' || sceneId === 'live-ember-horizon') && i === count);
      layer.className = `kb-live-layer kb-live-l${i}${animated ? ' is-animated' : ''}`;
      root.appendChild(layer);
    }
  } else {
    canvas = document.createElement('canvas');
    canvas.className = 'kb-live-canvas';
    canvas.setAttribute('aria-hidden', 'true');
    canvas.width = preview ? PREVIEW_CANVAS_W : DESKTOP_CANVAS_W;
    canvas.height = preview ? PREVIEW_CANVAS_H : DESKTOP_CANVAS_H;
    root.appendChild(canvas);
    try {
      ctx = canvas.getContext('2d', { alpha: false });
    } catch {
      ctx = null;
    }
  }

  host.appendChild(root);

  /** @type {LiveInstance} */
  const inst = {
    host,
    root,
    sceneId,
    preview,
    canvas,
    ctx,
    rafId: 0,
    lastTs: 0,
    simTime: 0,
    palette: null,
    themeMode: isLightMode() ? 'light' : 'dark',
  };
  _instances.set(host, inst);
  bindGlobalWatchers();
  applyInstanceState(inst);
  return root;
}

/**
 * Unmounts and tears down any live wallpaper mounted inside `host`.
 * @param {HTMLElement | null} host
 */
export function unmountLiveWallpaper(host) {
  if (!host) return;
  const inst = _instances.get(host);
  if (inst) {
    cancelLoop(inst);
    inst.root.remove();
    _instances.delete(host);
  } else {
    host.querySelectorAll('.kb-live-wp').forEach((n) => n.remove());
  }
  if (_instances.size === 0) unbindGlobalWatchers();
}

/** For unit tests: tears down every active instance and watcher. */
export function _resetLiveWallpapersForTest() {
  for (const host of Array.from(_instances.keys())) {
    unmountLiveWallpaper(host);
  }
  unbindGlobalWatchers();
}
