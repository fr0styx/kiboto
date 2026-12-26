/**
 * Kib on the desktop: a Dock Companion Capsule sitting beside .os-dock inside #os-dock-container.
 * Supports 12 visual skins, 7 calendar seasonal outfits, calm organic idle breathing, clamped
 * pointer-tracking eyes, hover smile arcs, click spring bounce, and live NAS/AI states
 * (thinking, indexing, standby, alert). Respects prefers-reduced-motion and eco mode.
 */
import { t } from '../i18n.js';
import { KibotoEventBus } from '../event-bus.js';
import { collectionFor } from './look-collections.js';
import { loadLook } from '../look.js';
import { bindIdleGestures } from './kib-idle.js';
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

/** Reads the cached { style, season } strictly for the active desktop owner (like boot-hints.js). */
export function readCachedKibLook() {
  const s = safeStorage();
  if (!s) return { style: DEFAULT_KIB_STYLE, season: DEFAULT_KIB_SEASON };
  try {
    const owner = s.getItem(OWNER_KEY);
    const raw = s.getItem(KIB_LOOK_STORAGE_KEY);
    if (!owner || !raw) return { style: DEFAULT_KIB_STYLE, season: DEFAULT_KIB_SEASON };
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed === 'object' && parsed.u === owner) {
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

/** Caches { style, season } strictly when a desktop owner is known (or explicitly supplied). */
export function writeCachedKibLook(look, ownerId = '') {
  const s = safeStorage();
  if (!s) return;
  try {
    const owner = ownerId || s.getItem(OWNER_KEY) || '';
    if (!owner) return;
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
 * Priority: thinking > indexing > checking > standby > alert > idle.
 * @param {{ busy?: boolean, aiActive?: boolean, indexing?: boolean, checking?: boolean, standby?: boolean, alert?: boolean, secAlert?: boolean }} ctx
 * @returns {{ state: 'idle' | 'thinking' | 'indexing' | 'checking' | 'standby' | 'alert', alert: boolean }}
 */
export function deriveKibState(ctx = {}) {
  const alert = Boolean(ctx.alert || ctx.secAlert);
  if (ctx.busy || ctx.aiActive) return { state: 'thinking', alert };
  if (ctx.indexing) return { state: 'indexing', alert };
  if (ctx.checking) return { state: 'checking', alert };
  if (ctx.standby) return { state: 'standby', alert };
  if (alert) return { state: 'alert', alert: true };
  return { state: 'idle', alert: false };
}

/** Checks whether the desktop security topbar pill is visibly flagging attention. */
function topbarSecurityAttention(doc) {
  const pill = doc?.getElementById?.('topbar-security-pill');
  if (!pill || pill.classList.contains('hidden')) return false;
  return pill.classList.contains('is-attention') || pill.dataset.level === 'warn' || pill.dataset.level === 'crit';
}

/**
 * Extracts live AI, indexing, standby, and alert signals from backend/services/stats_collector.py payloads.
 * Schema keys: `disks`, `ai_active`, `gpu`, `npu`, `reindex_status`, `status`, `security`.
 */
export function signalsFromStats(stats, doc = typeof document !== 'undefined' ? document : null) {
  if (!stats || typeof stats !== 'object') {
    return { aiActive: false, indexing: false, standby: false, alert: topbarSecurityAttention(doc) };
  }
  const aiActive = Boolean(stats.ai_active);
  const indexing = stats.reindex_status?.status === 'running';
  const disks = Array.isArray(stats.disks) ? stats.disks : [];
  const allDisksStandby =
    disks.length > 0 &&
    disks.every((d) => Boolean(d?.standby || d?.health === 'standby' || d?.power_state === 'standby'));
  const npuStandby = stats.npu?.power_state === 'D3' || stats.npu?.state === 'standby';
  const gpuStandby = stats.gpu?.power_state === 'D3' || stats.gpu?.state === 'standby';
  const standby = !aiActive && !indexing && (allDisksStandby || npuStandby || gpuStandby);
  const diskAlert = disks.some((d) => d?.health === 'warn' || d?.health === 'crit');
  const statusAlert = /\b(?:ALERT|WARN|CRIT|DEGRADED)\b/i.test(String(stats.status || ''));
  const defaultPwdAlert = Boolean(stats.security?.is_default_password);
  const alert = diskAlert || statusAlert || defaultPwdAlert || topbarSecurityAttention(doc);
  return { aiActive, indexing, standby, alert };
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

  const stateCtx = {
    busy: false,
    aiActive: false,
    indexing: false,
    checking: false,
    standby: false,
    alert: false,
    secAlert: false,
  };
  /** @type {DOMRect | null} */
  let cachedBtnRect = null;
  let eyeRaf = 0;
  let lastEyeX = 0;
  let lastEyeY = 0;
  const resetEyes = () => {
    if (eyeRaf) {
      cancelAnimationFrame(eyeRaf);
      eyeRaf = 0;
    }
    cachedBtnRect = null;
    btn.style.removeProperty('--kb-eye-x');
    btn.style.removeProperty('--kb-eye-y');
  };
  const syncState = () => {
    const res = deriveKibState(stateCtx);
    btn.dataset.state = res.state;
    if (res.alert) btn.dataset.alert = '1';
    else delete btn.dataset.alert;
    if (res.state === 'standby' || res.state === 'indexing' || res.state === 'checking') resetEyes();
  };
  syncState();

  // Use the collection's finish only while this person has no saved skin.
  // Never write a theme default to the person's mascot preferences.
  let theme = loadLook().theme;
  let followsTheme = false;
  const applyLook = (look, persistCache = false, ownerId = '') => {
    const normalized = {
      style: normalizeKibStyle(look?.style),
      season: normalizeKibSeason(look?.season),
    };
    followsTheme = !look?.style;
    if (followsTheme) normalized.style = collectionFor(theme)?.skin || DEFAULT_KIB_STYLE;
    if (persistCache) writeCachedKibLook(normalized, ownerId);
    applyKibArt(btn, normalized);
  };

  // Apply cached skin/season immediately for the active owner, then let account preferences supersede.
  applyLook(readCachedKibLook(), false);

  let tapRaf1 = 0;
  let tapRaf2 = 0;
  btn.addEventListener('click', () => {
    if (tapRaf1) {
      cancelAnimationFrame(tapRaf1);
      tapRaf1 = 0;
    }
    if (tapRaf2) {
      cancelAnimationFrame(tapRaf2);
      tapRaf2 = 0;
    }
    if (!prefersReducedMotion() && doc.body.dataset.performanceMode !== 'eco') {
      if (btn.classList.contains('is-tapped')) {
        btn.classList.remove('is-tapped');
        tapRaf1 = requestAnimationFrame(() => {
          tapRaf1 = 0;
          tapRaf2 = requestAnimationFrame(() => {
            tapRaf2 = 0;
            btn.classList.add('is-tapped');
          });
        });
      } else {
        btn.classList.add('is-tapped');
      }
    } else {
      btn.classList.remove('is-tapped');
    }
    openKib(doc.defaultView || undefined);
  });
  const finishTap = (e) => {
    if (e.animationName === 'kib-buddy-tap') btn.classList.remove('is-tapped');
  };
  btn.addEventListener('animationend', finishTap);
  btn.addEventListener('animationcancel', finishTap);

  // Clamped pointer-tracking eyes (skipped on reduced-motion, eco mode, standby, indexing or storage checks)
  const flushEyes = () => {
    eyeRaf = 0;
    const rect = cachedBtnRect;
    if (!rect || !rect.width || !rect.height) return;
    const nx = ((lastEyeX - (rect.left + rect.width / 2)) / (rect.width / 2)) * 2.2;
    const ny = ((lastEyeY - (rect.top + rect.height / 2)) / (rect.height / 2)) * 1.2;
    const cx = Math.max(-2.2, Math.min(2.2, nx));
    const cy = Math.max(-1.2, Math.min(1.2, ny));
    btn.style.setProperty('--kb-eye-x', `${Math.round(cx * 100) / 100}px`);
    btn.style.setProperty('--kb-eye-y', `${Math.round(cy * 100) / 100}px`);
  };
  btn.addEventListener('pointerenter', () => {
    cachedBtnRect = btn.getBoundingClientRect();
  });
  btn.addEventListener('pointermove', (e) => {
    if (prefersReducedMotion()) return;
    if (doc.body?.getAttribute('data-performance-mode') === 'eco') return;
    const st = btn.dataset.state;
    if (st === 'standby' || st === 'indexing' || st === 'checking') return;
    if (!cachedBtnRect) cachedBtnRect = btn.getBoundingClientRect();
    if (!cachedBtnRect.width || !cachedBtnRect.height) return;
    lastEyeX = e.clientX;
    lastEyeY = e.clientY;
    if (!eyeRaf) {
      eyeRaf = requestAnimationFrame(flushEyes);
    }
  });
  btn.addEventListener('pointerleave', resetEyes);
  btn.addEventListener('blur', resetEyes);

  let lastUserId = '';
  const followUser = (/** @type {any} */ u) => {
    if (!u) return;
    const uid = String(u.id || u.username || '');
    if (uid && uid !== lastUserId) {
      lastUserId = uid;
      stateCtx.busy = false;
      resetEyes();
      syncState();
    }
    const kib = u.preferences?.kib || {};
    btn.hidden = kib.buddy === false;
    KibotoEventBus.emit('boot:shown', { name: 'nokib', shown: btn.hidden });
    applyLook({ style: kib.style, season: kib.season }, true, uid);
  };
  followUser(/** @type {any} */ (globalThis).kibotoUser);

  const sub = (ev, fn) => {
    const off = KibotoEventBus.on?.(ev, fn);
    if (typeof off === 'function') _unsubs.push(off);
  };

  sub('session:user', followUser);
  sub('desktop_theme:changed', (next) => {
    if (!next?.theme || next.theme === theme) return;
    theme = next.theme;
    if (followsTheme) applyLook({ season: btn.dataset.kibSeason });
  });
  sub('kib:look-changed', (/** @type {any} */ change) => {
    if (!change || typeof change !== 'object') return;
    if (typeof change.buddy === 'boolean') {
      btn.hidden = change.buddy === false;
      KibotoEventBus.emit('boot:shown', { name: 'nokib', shown: btn.hidden });
    }
    if (change.style !== undefined || change.season !== undefined) {
      applyLook(
        {
          style: 'style' in change ? change.style : followsTheme ? undefined : btn.dataset.kibStyle,
          season: change.season ?? btn.dataset.kibSeason,
        },
        true
      );
    }
  });
  sub('jobs:storage-check', (running) => {
    stateCtx.checking = Boolean(running);
    syncState();
  });
  sub('kib:busy', (/** @type {any} */ payload) => {
    stateCtx.busy = Boolean(typeof payload === 'object' && payload !== null ? payload.busy : payload);
    syncState();
  });
  sub('stats:updated', (/** @type {any} */ stats) => {
    const sig = signalsFromStats(stats, doc);
    stateCtx.aiActive = sig.aiActive;
    stateCtx.indexing = sig.indexing;
    stateCtx.standby = sig.standby;
    stateCtx.alert = sig.alert;
    syncState();
  });
  sub('security:badge-refresh', (/** @type {any} */ payload) => {
    if (payload && typeof payload === 'object' && typeof payload.attention === 'boolean') {
      stateCtx.secAlert = payload.attention;
    } else {
      stateCtx.secAlert = topbarSecurityAttention(doc);
    }
    syncState();
  });
  sub('auth:logout', () => {
    clearCachedKibLook();
    lastUserId = '';
    stateCtx.busy = false;
    stateCtx.aiActive = false;
    stateCtx.indexing = false;
    stateCtx.checking = false;
    stateCtx.standby = false;
    stateCtx.alert = false;
    stateCtx.secAlert = false;
    resetEyes();
    syncState();
    applyLook({ style: DEFAULT_KIB_STYLE, season: DEFAULT_KIB_SEASON }, false);
  });

  _unsubs.push(bindIdleGestures(btn));
  return btn;
}
