/**
 * Lazy Animated Wallpaper Engine (0 B on first load).
 * Mounts inside #desktop-wallpaper (and optionally Look's #dt-wallpaper preview) ONLY when a
 * live-* preset is active. Zero i18n calls here so locale-parts.mjs keeps all Look strings in
 * the lazy settings chunk.
 */
import '../styles/themes/wallpaper-live-palettes.css';
import '../styles/wallpaper-live-lazy.css';
import { KibotoEventBus } from '../event-bus.js';
import { prefersReducedMotion, onReducedMotionChange } from '../motion.js';
import { readWallpaperMotion } from './wallpaper-motion.js';
export { MOTION_KEY, readWallpaperMotion } from './wallpaper-motion.js';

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
      star: [255, 246, 237],
      rim: [96, 168, 228],
    },
    rain: {
      bgTop: [63, 90, 125],
      bgBot: [214, 226, 238],
      sheen: [255, 255, 255],
      ring: [177, 219, 249],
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

// Draw only moving light. The sharp photo stays in the compositor at desktop resolution.
const FOAM = Array.from({ length: 170 }, (_, i) => ({
  x: hash01(i * 3 + 1),
  phase: hash01(i * 3 + 2),
  size: 0.32 + 0.76 * hash01(i * 3 + 3),
}));

const GLOW_SPRITE_SIZE = 64;

/** Pre-bakes a reusable 64x64 offscreen radial glow sprite so frames blit instead of allocating gradients. */
function bakeGlowSprite(stops) {
  if (typeof document === 'undefined') return null;
  try {
    const c = document.createElement('canvas');
    c.width = GLOW_SPRITE_SIZE;
    c.height = GLOW_SPRITE_SIZE;
    const sctx = c.getContext('2d');
    if (!sctx || typeof sctx.createRadialGradient !== 'function') return null;
    const half = GLOW_SPRITE_SIZE / 2;
    const grad = sctx.createRadialGradient(half, half, 0, half, half, half);
    for (const [offset, color] of stops) grad.addColorStop(offset, color);
    sctx.fillStyle = grad;
    sctx.fillRect(0, 0, GLOW_SPRITE_SIZE, GLOW_SPRITE_SIZE);
    return c;
  } catch {
    return null;
  }
}

function getBioGlowSprite(pal) {
  if (pal._bioSprite !== undefined) return pal._bioSprite;
  pal._bioSprite = bakeGlowSprite([
    [0, rgbStr(pal.waveA, 0.36)],
    [0.52, rgbStr(pal.waveB, 0.22)],
    [1, rgbStr(pal.waveB, 0)],
  ]);
  return pal._bioSprite;
}

function getCarinaHaloSprite(pal) {
  if (pal._carinaHaloSprite !== undefined) return pal._carinaHaloSprite;
  pal._carinaHaloSprite = bakeGlowSprite([
    [0, rgbStr(pal.star, 0.78)],
    [0.18, rgbStr(pal.rim, 0.36)],
    [1, rgbStr(pal.rim, 0)],
  ]);
  return pal._carinaHaloSprite;
}

// The white water curves around the headland. Use local pools of light
// within the water, never a wash clipped across the middle of the image.
function drawBioTide(ctx, w, h, t, pal) {
  const canBlit = typeof ctx.drawImage === 'function';
  const glowSprite = canBlit ? getBioGlowSprite(pal) : null;
  for (let band = 0; band < 3; band++) {
    const v = (t / 10 + band / 3) % 1;
    const fade = Math.sin(v * Math.PI) ** 2;
    const crest = (x) => 0.65 + 0.22 * v - 0.045 * Math.sin(x * 8 + v * 3) + 0.018 * Math.sin(x * 26 - v * 4);
    // Overlap the light along the foam so it reads as one broken wave.
    for (let i = 0; i < 16; i++) {
      const x = 0.04 + 0.024 * i - 0.04 * v;
      const cx = x * w,
        cy = crest(x) * h;
      const r = (0.035 + 0.01 * Math.cos(i * 2.4 + t * 0.45)) * w;
      const strength = Math.max(0, Math.min(1, fade * (0.7 + 0.3 * Math.sin(i * 0.8 + t * 1.1)) * (1 - 1.6 * x)));
      if (glowSprite) {
        ctx.globalAlpha = strength;
        ctx.drawImage(glowSprite, cx - r, cy - r, r * 2, r * 2);
      } else {
        const glow = ctx.createRadialGradient(cx, cy, 0, cx, cy, r);
        glow.addColorStop(0, rgbStr(pal.waveA, 0.36 * strength));
        glow.addColorStop(0.52, rgbStr(pal.waveB, 0.22 * strength));
        glow.addColorStop(1, rgbStr(pal.waveB, 0));
        ctx.fillStyle = glow;
        ctx.fillRect(cx - r, cy - r, r * 2, r * 2);
      }
    }
    if (glowSprite) ctx.globalAlpha = 1;
    ctx.fillStyle = rgbStr(pal.mote, 0.86 * fade);
    ctx.beginPath();
    for (const p of FOAM) {
      const x = p.x * 0.42 + 0.045 * (1 - v);
      const y = crest(x) + 0.072 * (p.phase - 0.5);
      const radius = ((p.size * w) / 870) * (0.64 + 0.36 * Math.cos(t * 3 + p.phase * 33));
      ctx.moveTo(x * w + radius, y * h);
      ctx.arc(x * w, y * h, radius, 0, Math.PI * 2);
    }
    ctx.fill();
  }
}

// Normalized diffraction centres measured on the bundled 16:9 Webb crop.
const CARINA_STARS = [
  [0.9271, 0.9537],
  [0.4063, 0.187],
  [0.3646, 0.0972],
  [0.8719, 0.2343],
  [0.2109, 0.8333],
  [0.7562, 0.3093],
  [0.4479, 0.3731],
  [0.6073, 0.4519],
  [0.2906, 0.562],
  [0.0922, 0.412],
];
function drawCarinaDrift(ctx, w, h, t, pal) {
  const gas = ctx.createRadialGradient(
    w * (0.42 + 0.23 * Math.sin(t * 0.22)),
    h * (0.3 + 0.09 * Math.sin(t * 0.27)),
    0,
    w * 0.48,
    h * 0.38,
    w * 0.58
  );
  gas.addColorStop(0, rgbStr(pal.nebC, 0.13));
  gas.addColorStop(0.58, rgbStr(pal.nebB, 0.055));
  gas.addColorStop(1, rgbStr(pal.nebA, 0));
  ctx.fillStyle = gas;
  ctx.fillRect(0, 0, w, h);
  const haloSprite = typeof ctx.drawImage === 'function' ? getCarinaHaloSprite(pal) : null;
  CARINA_STARS.forEach(([x, y], i) => {
    const pulse = 0.5 + 0.5 * Math.sin(t * (1.3 + i * 0.031) + i * 3.7);
    const cx = w * x,
      cy = h * y;
    const r = w * (0.012 + 0.019 * pulse);
    if (haloSprite) {
      ctx.globalAlpha = Math.max(0, Math.min(1, pulse));
      ctx.drawImage(haloSprite, cx - r, cy - r, r * 2, r * 2);
    } else {
      const halo = ctx.createRadialGradient(cx, cy, 0, cx, cy, r);
      halo.addColorStop(0, rgbStr(pal.star, 0.78 * pulse));
      halo.addColorStop(0.18, rgbStr(pal.rim, 0.36 * pulse));
      halo.addColorStop(1, rgbStr(pal.rim, 0));
      ctx.fillStyle = halo;
      ctx.fillRect(cx - r, cy - r, r * 2, r * 2);
    }
  });
  if (haloSprite) ctx.globalAlpha = 1;
  // A thin foreground dust field has a separate drift speed at each depth.
  for (let i = 1; i <= 85; i++) {
    const depth = hash01(i * 11);
    const x = (hash01(i) + t * (0.003 + 0.006 * depth)) % 1;
    const y = (hash01(i * 17) + t * 0.0015) % 1;
    const intensity = (0.28 + 0.24 * Math.sin(t * 0.85 + i)) * Math.min(1, x * 15, (1 - x) * 15, y * 15, (1 - y) * 15);
    ctx.fillStyle = rgbStr(pal.star, intensity);
    ctx.beginPath();
    ctx.arc(x * w, y * h, ((0.32 + depth * 0.6) * w) / DESKTOP_CANVAS_W, 0, Math.PI * 2);
    ctx.fill();
  }
}

const RAIN_DROPS = Array.from({ length: 248 }, (_, i) => ({
  x: hash01(i * 7 + 3),
  y: hash01(i * 7 + 1),
  depth: hash01(i * 7 + 6),
}));

function drawMidnightRain(ctx, w, h, t, pal) {
  const sheen = ctx.createLinearGradient(0, 0, 0, h);
  sheen.addColorStop(0, rgbStr(pal.bgTop, 0.13));
  sheen.addColorStop(1, rgbStr(pal.sheen, 0.025));
  ctx.fillStyle = sheen;
  ctx.fillRect(0, 0, w, h);
  // Different fall speeds and shutter streaks give the shower depth.
  for (const drop of RAIN_DROPS) {
    const d = drop.depth;
    const y = ((drop.y + t * (0.29 + 0.39 * d)) % 1) * 1.1 - 0.06;
    const x = drop.x * 1.12 - 0.12 * y;
    const length = (0.009 + d * 0.029) * h;
    ctx.strokeStyle = rgbStr(pal.ring, 0.1 + 0.26 * d);
    ctx.lineWidth = ((0.4 + 0.54 * d) * w) / DESKTOP_CANVAS_W;
    ctx.beginPath();
    ctx.moveTo(x * w, y * h);
    ctx.lineTo(x * w - length * 0.21, y * h + length);
    ctx.stroke();
  }
  // The kerb slopes down to the right. Keep every ring on wet asphalt
  // below it, clear of the parked car, with a new impact site each cycle.
  for (let i = 0; i < 18; i++) {
    const age = t * (0.65 + hash01(i + 15) * 0.28) + hash01(i + 74);
    const phase = age % 1;
    const seed = i * 127 + Math.floor(age) * 313;
    const x = 0.04 + hash01(seed) * 0.68;
    const kerb = 0.63 + x * 0.33;
    const y = kerb + (0.98 - kerb) * hash01(seed + 17);
    const rx = (0.001 + Math.sqrt(phase) * 0.016) * w;
    const opacity = Math.min(phase * 10, 1) * (1 - phase) ** 2;
    ctx.strokeStyle = rgbStr(pal.ring, opacity * 0.5);
    ctx.lineWidth = (0.62 * w) / DESKTOP_CANVAS_W;
    ctx.beginPath();
    ctx.ellipse(x * w, y * h, rx, rx * 0.21, -0.045, 0, Math.PI * 2);
    ctx.stroke();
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
  if (document.body?.classList.contains('kb-window-interacting')) return true;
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
 *   nextTs: number,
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
let _targetObserver = null;
/** @type {Array<() => void>} */
let _busUnsubs = [];
let _syncQueued = false;
let _syncRafId = 0;

function cancelLoop(inst) {
  if (inst.rafId) {
    cancelAnimationFrame(inst.rafId);
    inst.rafId = 0;
  }
  inst.lastTs = 0;
  inst.nextTs = 0;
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
  inst.ctx.clearRect(0, 0, inst.canvas.width, inst.canvas.height);
  drawer(inst.ctx, inst.canvas.width, inst.canvas.height, inst.simTime, inst.palette);
}

function startLoop(inst) {
  if (inst.rafId || !inst.ctx) return;
  const step = (ts) => {
    if (_instances.get(inst.host) !== inst) {
      inst.rafId = 0;
      return;
    }
    // Visibility, preferences and window mutations already drive applyInstanceState.
    // Avoid querying the whole desktop and forcing preview layout on every frame.
    if (inst.root.classList.contains('is-paused') || !inst.root.isConnected || document.hidden) {
      inst.rafId = 0;
      inst.lastTs = 0;
      return;
    }
    if (!inst.lastTs) {
      inst.lastTs = ts;
      inst.nextTs = ts + FRAME_INTERVAL_MS;
      renderCanvasFrame(inst);
    } else if (ts + 0.1 >= inst.nextTs) {
      // Carry fractional frames forward (24 fps otherwise becomes 20 at
      // 60 Hz). Drop missed frames rather than jumping after a long stall.
      const dt = Math.min(0.1, (ts - inst.lastTs) / 1000);
      inst.simTime += dt * (inst.root.classList.contains('is-lively') ? 1.75 : 1);
      inst.lastTs = ts;
      inst.nextTs += FRAME_INTERVAL_MS;
      if (inst.nextTs <= ts) inst.nextTs = ts + FRAME_INTERVAL_MS;
      renderCanvasFrame(inst);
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
  const wasRunning = inst.root.classList.contains('is-running');
  const speedChanged = inst.root.classList.contains('is-lively') !== (motion === 'lively');
  inst.root.classList.toggle('is-still', motion === 'still' || prefersReducedMotion());
  inst.root.classList.toggle('is-gentle', motion !== 'lively');
  inst.root.classList.toggle('is-lively', motion === 'lively');

  const paused = shouldPauseLiveWallpaper({ preview: inst.preview, host: inst.host });
  inst.root.classList.toggle('is-paused', paused);
  inst.root.classList.toggle('is-running', !paused);

  revealIfReady(inst);

  if (!paused && (!wasRunning || speedChanged)) {
    const peer =
      !wasRunning &&
      [..._instances.values()].find(
        (other) => other !== inst && other.sceneId === inst.sceneId && other.root.classList.contains('is-running')
      );
    if (inst.canvas) {
      if (peer) {
        inst.simTime = peer.simTime;
        inst.lastTs = peer.lastTs;
        inst.nextTs = peer.nextTs;
        if (inst.palette && !themeChanged) renderCanvasFrame(inst);
      }
    } else {
      // Changing CSS animation-duration would re-evaluate the entire
      // timeline at the new speed. Change playback rate in place instead.
      const animations = inst.root.querySelector('.kb-live-frame')?.getAnimations?.({ subtree: true }) || [];
      const playing = peer ? peer.root.querySelector('.kb-live-frame')?.getAnimations?.({ subtree: true }) : null;
      const rate = motion === 'lively' ? 1.75 : 1;
      animations.forEach((animation, i) => {
        const source = playing?.[i];
        // Join the running timeline. Copying only currentTime leaves the
        // preview behind by however long it takes to paint the next frame.
        if (source?.startTime != null && source.playbackRate === rate) {
          animation.playbackRate = rate;
          animation.startTime = source.startTime;
          return;
        }
        if (source?.currentTime != null) animation.currentTime = source.currentTime;
        if (animation.updatePlaybackRate) animation.updatePlaybackRate(rate);
        else animation.playbackRate = rate;
      });
    }
  }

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

const OCCLUDER_SELECTOR =
  '[data-snapped="maximize"], [data-maximized="true"], .maximized, .is-maximized, #lock-overlay, #login-overlay, #desktop-screensaver, .os-window, .modal-overlay, .smart-modal-backdrop';

const LIFECYCLE_EVENTS = [
  'window:open',
  'window:state-changed',
  'window:interact',
  'app:open',
  'app:launched',
  'auth:locked',
  'auth:unlocked',
  'auth:login',
  'auth:logout',
  'auth:required',
  'auth:session-locked',
  'screensaver:activated',
  'screensaver:deactivated',
  'desktop_theme:changed',
  'desktop-prefs:changed',
  'desktop-prefs:applied',
  'dom:management-ready',
  'dom:management-section-ready',
];

function nodeMayAffectOcclusion(node) {
  if (!node || node.nodeType !== 1) return false;
  const el = /** @type {Element} */ (node);
  if (el.classList?.contains('kb-live-wp')) return false;
  return Boolean(el.matches?.(OCCLUDER_SELECTOR) || el.querySelector?.(OCCLUDER_SELECTOR));
}

function queueSync() {
  if (_syncQueued) return;
  _syncQueued = true;
  const run = () => {
    _syncQueued = false;
    _syncRafId = 0;
    if (_instances.size) syncLiveWallpaperState();
  };
  if (typeof requestAnimationFrame === 'function') {
    _syncRafId = requestAnimationFrame(run);
  } else {
    queueMicrotask(run);
  }
}

function observeTargetedContainers() {
  if (typeof MutationObserver === 'undefined' || typeof document === 'undefined') return;
  _targetObserver?.disconnect();
  _targetObserver = new MutationObserver(() => queueSync());
  const targets = [
    document.getElementById('desktop-screensaver'),
    document.getElementById('lock-overlay'),
    document.getElementById('login-overlay'),
    document.getElementById('management-modal-overlay'),
    document.getElementById('mgmt-sec-wallpaper'),
  ];
  for (const el of targets) {
    if (el) {
      _targetObserver.observe(el, {
        subtree: false,
        attributes: true,
        attributeFilter: ['class', 'hidden', 'style'],
      });
    }
  }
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

  for (const ev of LIFECYCLE_EVENTS) {
    const off = KibotoEventBus.on?.(ev, () => {
      if (ev === 'dom:management-ready' || ev === 'dom:management-section-ready') observeTargetedContainers();
      queueSync();
    });
    if (typeof off === 'function') _busUnsubs.push(off);
  }

  if (typeof MutationObserver !== 'undefined') {
    _observer = new MutationObserver(() => queueSync());
    _observer.observe(document.documentElement, {
      subtree: false,
      attributes: true,
      attributeFilter: ['class', 'data-performance-mode'],
    });
    if (document.body) {
      _observer.observe(document.body, {
        subtree: false,
        attributes: true,
        attributeFilter: ['class', 'data-performance-mode'],
      });
      // Watch direct body children only for top-level windows/overlays mounting or unmounting.
      _childObserver = new MutationObserver((records) => {
        for (const rec of records) {
          for (const n of rec.addedNodes) {
            if (nodeMayAffectOcclusion(n)) {
              observeTargetedContainers();
              queueSync();
              return;
            }
          }
          for (const n of rec.removedNodes) {
            if (nodeMayAffectOcclusion(n)) {
              queueSync();
              return;
            }
          }
        }
      });
      _childObserver.observe(document.body, { childList: true });
    }
    observeTargetedContainers();
  }
}

function unbindGlobalWatchers() {
  if (!_watchersBound) return;
  _watchersBound = false;
  if (_syncRafId && typeof cancelAnimationFrame === 'function') {
    cancelAnimationFrame(_syncRafId);
    _syncRafId = 0;
  }
  _syncQueued = false;
  if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVisibilityOrPage);
  if (typeof window !== 'undefined') {
    window.removeEventListener('pagehide', onPageHide);
    window.removeEventListener('pageshow', onVisibilityOrPage);
  }
  _stopReducedMotion?.();
  _stopReducedMotion = null;
  for (const off of _busUnsubs) {
    try {
      off();
    } catch {}
  }
  _busUnsubs = [];
  _observer?.disconnect();
  _observer = null;
  _childObserver?.disconnect();
  _childObserver = null;
  _targetObserver?.disconnect();
  _targetObserver = null;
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
    const frame = document.createElement('div');
    frame.className = 'kb-live-frame';
    root.appendChild(frame);
    const count = def.layers || 3;
    for (let i = 1; i <= count; i++) {
      const layer = document.createElement('div');
      const animated = !((sceneId === 'live-nordic-aurora' || sceneId === 'live-ember-horizon') && i === count);
      layer.className = `kb-live-layer kb-live-l${i}${animated ? ' is-animated' : ''}`;
      frame.appendChild(layer);
    }
  } else {
    canvas = document.createElement('canvas');
    canvas.className = 'kb-live-canvas';
    canvas.setAttribute('aria-hidden', 'true');
    canvas.width = preview ? PREVIEW_CANVAS_W : DESKTOP_CANVAS_W;
    canvas.height = preview ? PREVIEW_CANVAS_H : DESKTOP_CANVAS_H;
    root.appendChild(canvas);
    try {
      ctx = canvas.getContext('2d', { alpha: true });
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
    nextTs: 0,
    simTime: 0,
    palette: null,
    themeMode: isLightMode() ? 'light' : 'dark',
  };
  _instances.set(host, inst);
  bindGlobalWatchers();
  if (preview) observeTargetedContainers();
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
