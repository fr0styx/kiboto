/**
 * Kib on the desktop: a Dock Companion Capsule sitting beside .os-dock inside #os-dock-container.
 * Supports 12 visual skins, 7 calendar seasonal outfits, calm organic idle breathing, clamped
 * pointer-tracking eyes, hover smile arcs, click spring bounce, and live NAS/AI states
 * (thinking, indexing, standby, alert). Respects prefers-reduced-motion and eco mode.
 */
import { t } from '../i18n.js';
import { KibotoEventBus } from '../event-bus.js';
import { prefersReducedMotion } from '../motion.js';
import {
  DEFAULT_KIB_SEASON,
  DEFAULT_KIB_STYLE,
  normalizeKibSeason,
  normalizeKibStyle,
  renderKibSvg,
  resolveSeasonalProp,
} from './kib-buddy-skins.js';
import '../styles/kib-buddy-lazy.css';

export const KIB_LOOK_STORAGE_KEY = 'kiboto_kib_look'; // gitleaks:allow (a storage key name)
const OWNER_KEY = 'kiboto_desktop_owner'; // gitleaks:allow (a storage key name)

/** @type {Array<() => void>} */
let _unsubs = [];

function safeStorage() {
  try {
    return globalThis.localStorage || null;
  } catch {
    return null;
  }
}

/** Reads the cached { style, season } for the active desktop owner, if present. */
export function readCachedKibLook() {
  const s = safeStorage();
  if (!s) return { style: DEFAULT_KIB_STYLE, season: DEFAULT_KIB_SEASON };
  try {
    const raw = s.getItem(KIB_LOOK_STORAGE_KEY);
    if (!raw) return { style: DEFAULT_KIB_STYLE, season: DEFAULT_KIB_SEASON };
    const parsed = JSON.parse(raw);
    const owner = s.getItem(OWNER_KEY) || '';
    if (parsed && typeof parsed === 'object' && (!owner || !parsed.u || parsed.u === owner)) {
      return {
        style: normalizeKibStyle(parsed.style),
        season: normalizeKibSeason(parsed.season),
      };
    }
  } catch {
    /* ignore malformed cache */
  }
  return { style: DEFAULT_KIB_STYLE, season: DEFAULT_KIB_SEASON };
}

/** Caches { style, season } scoped to the active desktop owner. */
export function writeCachedKibLook(look) {
  const s = safeStorage();
  if (!s) return;
  try {
    const owner = s.getItem(OWNER_KEY) || '';
    const next = {
      u: owner,
      style: normalizeKibStyle(look?.style),
      season: normalizeKibSeason(look?.season),
    };
    s.setItem(KIB_LOOK_STORAGE_KEY, JSON.stringify(next));
  } catch {
    /* storage unavailable or full */
  }
}

/** Clears cached mascot look on logout. */
export function clearCachedKibLook() {
  try {
    safeStorage()?.removeItem(KIB_LOOK_STORAGE_KEY);
  } catch {
    /* ignore */
  }
}

/**
 * Pure state resolver for real NAS / AI telemetry.
 * Priority: thinking > indexing > standby > alert > idle.
 * @param {{ busy?: boolean, indexing?: boolean, standby?: boolean, alert?: boolean }} ctx
 * @returns {{ state: 'idle' | 'thinking' | 'indexing' | 'standby' | 'alert', alert: boolean }}
 */
export function deriveKibState(ctx = {}) {
  const alert = Boolean(ctx.alert);
  if (ctx.busy) return { state: 'thinking', alert };
  if (ctx.indexing) return { state: 'indexing', alert };
  if (ctx.standby) return { state: 'standby', alert };
  if (alert) return { state: 'alert', alert: true };
  return { state: 'idle', alert: false };
}

/** Extracts indexing, standby, and alert signals from a live stats:updated payload. */
export function signalsFromStats(stats) {
  if (!stats || typeof stats !== 'object') return { indexing: false, standby: false, alert: false };
  const indexing = stats.reindex_status?.status === 'running';
  const drives = Array.isArray(stats.drives) ? stats.drives : [];
  const allDrivesStandby =
    drives.length > 0 &&
    drives.every((d) => Boolean(d?.standby || d?.power_state === 'standby' || d?.state === 'standby'));
  const aiStandby =
    stats.ai_accel?.power_state === 'D3' || stats.ai_accel?.state === 'standby' || stats.ai_accel?.status === 'standby';
  const standby = !indexing && (allDrivesStandby || aiStandby);
  const alert =
    (Number(stats.security_attention) || 0) > 0 ||
    (Number(stats.alerts_count) || 0) > 0 ||
    stats.health === 'degraded' ||
    stats.health === 'critical';
  return { indexing, standby, alert };
}

/** Opens Kib's window on its chat. */
export function openKib(win = /** @type {any} */ (window)) {
  win?.openKibWindow?.('mgmt-pane-ai-chat');
}

/**
 * Replaces the SVG artwork inside #kib-buddy if the resolved style or seasonal prop changed.
 * @param {HTMLElement} btn
 * @param {{ style?: string, season?: string }} look
 * @param {Date} [now]
 */
export function applyKibArt(btn, look, now = new Date()) {
  const style = normalizeKibStyle(look?.style);
  const seasonMode = normalizeKibSeason(look?.season);
  const resolvedSeason = resolveSeasonalProp(seasonMode, now) || '';
  const cur = btn.querySelector('svg.kib-buddy-art');
  if (
    cur &&
    cur.querySelector('.kb-ring') &&
    cur.getAttribute('data-style') === style &&
    (cur.getAttribute('data-season') || '') === resolvedSeason
  ) {
    btn.dataset.kibStyle = style;
    btn.dataset.kibSeason = seasonMode;
    return;
  }
  const doc = btn.ownerDocument || document;
  const tpl = doc.createElement('template');
  tpl.innerHTML = renderKibSvg(style, seasonMode, { prefix: 'kblive', now });
  const nextSvg = tpl.content.firstElementChild;
  if (!nextSvg) return;
  if (cur) cur.replaceWith(nextSvg);
  else btn.prepend(nextSvg);
  btn.dataset.kibStyle = style;
  btn.dataset.kibSeason = seasonMode;
}

/** Tears down previously bound event-bus listeners (keeps re-init clean in tests). */
function clearBusListeners() {
  for (const off of _unsubs) {
    try {
      off();
    } catch {
      /* ignore */
    }
  }
  _unsubs = [];
}

/**
 * Wires Kib's Dock Companion Capsule, which index.html draws on first paint (instant refresh);
 * returns the button, or null on a page without it.
 */
export function initKibBuddy(doc = document) {
  const btn = doc.getElementById('kib-buddy');
  if (!btn) return null;
  if (btn.dataset.wired) return btn;
  clearBusListeners();
  btn.dataset.wired = '1';

  const label = t('ai.tab_chat', 'Ask Kib');
  btn.setAttribute('aria-label', label);
  btn.title = label;
  const labelEl = /** @type {HTMLElement | null} */ (btn.querySelector('.kib-buddy-label'));
  if (labelEl) labelEl.textContent = label;

  const stateCtx = { busy: false, indexing: false, standby: false, alert: false };
  const syncState = () => {
    const res = deriveKibState(stateCtx);
    btn.dataset.state = res.state;
    if (res.alert) btn.dataset.alert = '1';
    else delete btn.dataset.alert;
    if (res.state === 'standby' || res.state === 'indexing') {
      btn.style.removeProperty('--kb-eye-x');
      btn.style.removeProperty('--kb-eye-y');
    }
  };
  syncState();

  const applyLook = (look, persistCache = false) => {
    const normalized = {
      style: normalizeKibStyle(look?.style),
      season: normalizeKibSeason(look?.season),
    };
    if (persistCache) writeCachedKibLook(normalized);
    applyKibArt(btn, normalized);
  };

  // Apply cached skin/season immediately, then let account preferences supersede when loaded.
  const cached = readCachedKibLook();
  applyLook(cached, false);

  btn.addEventListener('click', () => {
    btn.classList.remove('is-tapped');
    void btn.offsetWidth;
    btn.classList.add('is-tapped');
    openKib(doc.defaultView || undefined);
  });
  btn.addEventListener('animationend', (e) => {
    if (/** @type {AnimationEvent} */ (e).animationName === 'kib-buddy-tap') btn.classList.remove('is-tapped');
  });

  // Clamped pointer-tracking eyes (skipped on reduced-motion, eco mode, standby or indexing)
  const resetEyes = () => {
    btn.style.removeProperty('--kb-eye-x');
    btn.style.removeProperty('--kb-eye-y');
  };
  btn.addEventListener('pointermove', (e) => {
    if (prefersReducedMotion()) return;
    if (doc.body?.getAttribute('data-performance-mode') === 'eco') return;
    const st = btn.dataset.state;
    if (st === 'standby' || st === 'indexing') return;
    const rect = btn.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const nx = ((e.clientX - (rect.left + rect.width / 2)) / (rect.width / 2)) * 2.2;
    const ny = ((e.clientY - (rect.top + rect.height / 2)) / (rect.height / 2)) * 1.2;
    const cx = Math.max(-2.2, Math.min(2.2, nx));
    const cy = Math.max(-1.2, Math.min(1.2, ny));
    btn.style.setProperty('--kb-eye-x', `${Math.round(cx * 100) / 100}px`);
    btn.style.setProperty('--kb-eye-y', `${Math.round(cy * 100) / 100}px`);
  });
  btn.addEventListener('pointerleave', resetEyes);
  btn.addEventListener('blur', resetEyes);

  const followUser = (/** @type {any} */ u) => {
    if (!u) return;
    const kib = u.preferences?.kib || {};
    btn.hidden = kib.buddy === false;
    KibotoEventBus.emit('boot:shown', { name: 'nokib', shown: btn.hidden });
    applyLook({ style: kib.style, season: kib.season }, true);
  };
  followUser(/** @type {any} */ (globalThis).kibotoUser);

  const sub = (ev, fn) => {
    const off = KibotoEventBus.on?.(ev, fn);
    if (typeof off === 'function') _unsubs.push(off);
  };

  sub('session:user', followUser);
  sub('kib:look-changed', (/** @type {any} */ change) => {
    if (!change || typeof change !== 'object') return;
    if (typeof change.buddy === 'boolean') {
      btn.hidden = change.buddy === false;
      KibotoEventBus.emit('boot:shown', { name: 'nokib', shown: btn.hidden });
    }
    if (change.style !== undefined || change.season !== undefined) {
      applyLook(
        {
          style: change.style ?? btn.dataset.kibStyle,
          season: change.season ?? btn.dataset.kibSeason,
        },
        true
      );
    }
  });
  sub('kib:busy', (/** @type {any} */ payload) => {
    stateCtx.busy = Boolean(typeof payload === 'object' && payload !== null ? payload.busy : payload);
    syncState();
  });
  sub('stats:updated', (/** @type {any} */ stats) => {
    const sig = signalsFromStats(stats);
    stateCtx.indexing = sig.indexing;
    stateCtx.standby = sig.standby;
    stateCtx.alert = sig.alert;
    syncState();
  });
  sub('auth:logout', () => {
    clearCachedKibLook();
    stateCtx.busy = false;
    stateCtx.indexing = false;
    stateCtx.standby = false;
    stateCtx.alert = false;
    resetEyes();
    syncState();
  });

  return btn;
}
