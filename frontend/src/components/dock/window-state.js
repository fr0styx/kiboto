// TabSessionV3 synchronous core: Tier-1/Tier-2 storage, per-app LWW geometry,
// pagehide/visibilitychange flush, and lazy hydration trigger.

import { state } from '../../state.js';
import { appById, canonicalAppId } from '../../app-registry.js';
import { KNOWN_APPS, prefetchKnownApp } from './apps.js';
import { openConsoleWindow } from './console-window.js';
import { DockManager } from './dock-manager.js';
import { getSnapGeometry, releaseSnapMaxBounds, restoreSnapMaxBounds } from './snap.js';
import { applyDeterministicZIndex, bringToFront, syncActiveWindowZIndex } from './window-drag.js';
import { readDockPrefsFromStorage, resolveEffectiveRect } from '../../window-geometry.js';
import { isCompact } from '../../device.js';
import {
  claimWindowShells,
  clearAllWindowShells,
  finishWindowHydrating,
  keepWindowShells,
  removeWindowShell,
} from '../../boot-hints.js';
import { KibotoEventBus } from '../../event-bus.js';
import { prefetchWindow } from '../../lazy-windows.js';
import { currentUser } from '../../route-access.js';
import { forgetWindows, isMine, ownerName } from './whose-windows.js';

const BOUNDS_KEY = 'kiboto_window_bounds_v2'; // gitleaks:allow
export const OPEN_WINDOWS_KEY = 'kiboto_open_windows_v1'; // gitleaks:allow
export const TAB_SESSION_KEY = 'kiboto_tab_session_v3'; // gitleaks:allow
export const WIN_SEED_KEY = 'kiboto_win_seed_v3'; // gitleaks:allow
export const WIN_GEOM_KEY = 'kiboto_win_geom_v3'; // gitleaks:allow
export const OWNER_KEY = 'kiboto_desktop_owner'; // gitleaks:allow

const ALIAS = {
  'file-manager': 'fm',
  'containers-manager': 'containers',
  'vm-manager': 'vm',
  fsapp: 'console',
  'jobs-app': 'jobs',
  'app-deploy-modal': 'app-deploy',
  'my-apps': 'myapps',
  'notif-center-panel': 'notif',
  'notif-center': 'notif',
  'smart-modal': 'smart',
  diagnostics: 'smart',
  fb: 'folder-browser',
};
const PAIR = { fm: 'file-manager', smart: 'smart-modal', 'app-deploy': 'app-deploy-modal' };
const pairOf = (c) => `${PAIR[c] || c}-window`;
const TRANS = new Set(['vm', 'containers', 'kib', 'security-hub', 'drive-health']);

const st = (s, ov) => {
  if (ov) return ov;
  try {
    return s ? sessionStorage : localStorage;
  } catch {
    return null;
  }
};
const jg = (store, k, fb = null) => {
  try {
    return JSON.parse(store?.getItem(k) || 'null') ?? fb;
  } catch {
    return fb;
  }
};
const js = (store, k, v) => {
  try {
    return (store?.setItem(k, JSON.stringify(v)), true);
  } catch {
    return false;
  }
};
const uid = (p) =>
  `${p}-${typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID().slice(0, 12) : Date.now().toString(36) + Math.random().toString(36).slice(2, 6)}`;
const isFm = (id) => id === 'fm' || /^fm-\d+$/.test(String(id));
const canon = (raw) => {
  if (!raw) return '';
  const s = String(raw);
  const m = /^file-manager-window-(\d+)$/.exec(s);
  if (m) return `fm-${m[1]}`;
  const b = s.endsWith('-window') ? s.slice(0, -7) : s;
  return Object.hasOwn(ALIAS, b) ? ALIAS[b] : b === 'smart' ? 'smart' : canonicalAppId(b);
};
const appOf = (id) => (isFm(canon(id)) ? 'fm' : canon(id));

const _instId = uid('inst');
let _tabId = '';
let _lockedTabId = '';
let _hydrateGen = 0;
/** @type {(() => void) | null} */
let _relLock = null;
const releaseLock = () => {
  _relLock?.();
  _relLock = null;
  _lockedTabId = '';
};
/** @type {'BOOT_SHELLS' | 'HYDRATING' | 'SETTLED'} */
let _phase = 'BOOT_SHELLS';
let isWindowRestorationComplete = false;
let _dirty = false;
// A page that brought windows back (a refresh, or a new tab starting from the last layout) becomes the
// layout new tabs start from only once the person uses it: a window that comes up after the restore's
// wait and what it redraws are no choice of theirs, and another tab may hold the one they chose last.
let _broughtBack = false;
let _usedHere = false;
/** @type {Record<string, string>} */
let _hashes = {};
/** @type {Promise<any>} */
let _ready = Promise.resolve({ status: 'idle' });

const ownerId = (ls) => {
  const u = currentUser();
  return u?.id != null ? String(u.id) : st(0, ls)?.getItem(OWNER_KEY) || '';
};
const readV3 = (s, k, ov) => {
  const v = jg(st(s, ov), k);
  return v?.v === 3 && v.windows ? v : null;
};
const readTab = (ss) => readV3(1, TAB_SESSION_KEY, ss);
const writeTab = (s, ss) => js(st(1, ss), TAB_SESSION_KEY, s);
const readSeed = (ls) => readV3(0, WIN_SEED_KEY, ls);
const writeSeed = ({ mirroredHashes: _, ...seed }, ls) => js(st(0, ls), WIN_SEED_KEY, seed);
const readGeom = (ls) => jg(st(0, ls), WIN_GEOM_KEY, {});
const tabId = (ss) => (_tabId ||= readTab(ss)?.tabId || uid('tab'));

function mergeGeom(rawId, patch, ts = Date.now(), ls) {
  const cid = canon(rawId);
  const store = st(0, ls);
  if (!cid || !patch || !store) return null;
  const all = readGeom(store);
  const prev = all[cid];
  const at = Number.isFinite(+ts) ? +ts : Date.now();
  if (prev && +(prev.updatedAt || 0) > at) return prev;
  const snapped = patch.snapped !== undefined ? String(patch.snapped || '') : String(prev?.snapped || '');
  const maximized =
    patch.maximized !== undefined
      ? !!patch.maximized
      : patch.snapped !== undefined
        ? snapped === 'maximize'
        : !!prev?.maximized;
  const src = patch.preferredRect || patch;
  const inc = {};
  for (const k of ['left', 'top', 'width', 'height']) {
    if (src?.[k] != null && Number.isFinite(+src[k])) inc[k] = Math.round(+src[k]);
  }
  let preferredRect = prev?.preferredRect ? { ...prev.preferredRect } : null;
  if (Object.keys(inc).length && (patch.preferredRect || (!snapped && !maximized) || !preferredRect)) {
    preferredRect = { ...(preferredRect || {}), ...inc };
  }
  return ((all[cid] = { preferredRect, snapped, maximized, updatedAt: at }), js(store, WIN_GEOM_KEY, all), all[cid]);
}

/** Ends the restore's gate and takes the shells away; `keep` names windows still loading, whose shells
 *  stay until each is up (an event handler's payload is not a list: everything goes). */
function teardownShells(keep = undefined) {
  if (typeof document === 'undefined') return [];
  if (Array.isArray(keep) && keep.length) return keepWindowShells(keep, document);
  clearAllWindowShells(document);
  document.querySelectorAll('.kb-window-shell').forEach((e) => e.remove());
  finishWindowHydrating(document);
  return [];
}

function clearSession({ includeSeed = false, scrub = false, ss = null, ls = null } = {}) {
  _hashes = {};
  _dirty = false;
  try {
    const s1 = st(1, ss);
    const s0 = st(0, ls);
    s1?.removeItem(TAB_SESSION_KEY);
    s1?.removeItem('kiboto_mirrored_hashes_v1');
    if (includeSeed) {
      s0?.removeItem(WIN_SEED_KEY);
      s0?.removeItem(OPEN_WINDOWS_KEY);
    }
    if (scrub) {
      const dm = /** @type {any} */ (DockManager);
      if (dm) dm._pending = null;
      if (dm?._appState?.clearUserDraftsAndRecents) {
        dm._appState.clearUserDraftsAndRecents({ ss: s1, ls: s0 });
      } else {
        for (const [store, pfx] of [
          [s1, ['kiboto:docs:draft:', 'kiboto:editor:draft:']],
          [s0, ['kiboto_editor_recent_v1:']],
        ]) {
          if (store) for (const k of Object.keys(store)) if (pfx.some((p) => k.startsWith(p))) store.removeItem(k);
        }
      }
    }
  } catch {}
}

export function loadSavedWindowBounds() {
  return jg(st(0), BOUNDS_KEY, {});
}

export function saveWindowBounds(id, bounds, { passive = false } = {}) {
  if (!id || isCompact()) return;
  const cid = canon(id);
  if (!cid) return;
  const ts = Date.now();
  try {
    mergeGeom(cid, bounds, ts);
    const all = loadSavedWindowBounds();
    const merged = { ...(all[cid] || all[id] || {}), ...bounds, updatedAt: ts };
    all[cid] = all[pairOf(cid)] = merged;
    if (id !== cid) all[id] = merged;
    js(st(0), BOUNDS_KEY, all);
    if (passive) flush({ passive: true });
    else if (isWindowRestorationComplete) _dirty = true;
  } catch (e) {
    console.warn('save bounds', e);
  }
}

export function clearMobileInlineBounds(el) {
  if (!el?.style) return;
  for (const p of ['top', 'left', 'right', 'bottom', 'width', 'height', 'margin']) el.style.removeProperty(p);
  restoreSnapMaxBounds(el);
  if (el.style.transform && el.style.transform !== 'translateX(-50%)') el.style.removeProperty('transform');
}

let _wasNarrow = typeof window !== 'undefined' && isCompact();
const eachOpenWin = (fn) =>
  document.querySelectorAll('.os-window').forEach((n) => {
    const w = /** @type {HTMLElement} */ (n);
    if (!w.dataset.snapped && !w.classList.contains('maximized') && getComputedStyle(w).display !== 'none') fn(w);
  });

export function restoreWindowsAfterWiden() {
  const narrow = isCompact();
  const widened = _wasNarrow && !narrow;
  _wasNarrow = narrow;
  if (!widened) return void (!narrow && clampWindowsIntoView());
  const bar = document.querySelector('.suite-navbar,#suite-navbar');
  const barBottom = bar ? Math.round(bar.getBoundingClientRect().bottom) : 48;
  eachOpenWin((w) => {
    if (!w.style.top) applySavedBounds(w, w.dataset.windowId || w.id);
    const r = w.getBoundingClientRect();
    if (r.width && (r.top < barBottom || r.left < 0)) {
      w.style.left = `${Math.max(24, Math.round((window.innerWidth - r.width) / 2))}px`;
      w.style.top = `${barBottom + 8}px`;
    }
  });
}

export function clampWindowsIntoView(grab = 80) {
  eachOpenWin((w) => {
    const r = w.getBoundingClientRect();
    if (!r.width) return;
    if (r.left > window.innerWidth - grab) w.style.left = `${Math.max(0, Math.round(window.innerWidth - r.width))}px`;
    if (r.top > window.innerHeight - grab) w.style.top = `${Math.max(0, Math.round(window.innerHeight - grab))}px`;
  });
}

const setBox = (s, l, t, w, h) => ((s.left = l), (s.top = t), (s.width = w), (s.height = h));

export function applySavedBounds(dragEl, winId) {
  if (!dragEl || dragEl.id === 'global-toast-container') return;
  if (isCompact()) return void clearMobileInlineBounds(dragEl);
  const raw = winId || dragEl.dataset?.windowId || dragEl.id;
  const cid = canon(raw);
  if (!cid) return;
  const g = readGeom()[cid];
  const leg = loadSavedWindowBounds();
  const legRec = leg[cid] || leg[raw] || leg[pairOf(cid)];
  const pref = g?.preferredRect || legRec?.preferredRect || null;
  const sv = g ? { ...(g.preferredRect || {}), snapped: g.snapped || '', maximized: !!g.maximized } : legRec;
  if (!sv || (sv.left == null && !sv.snapped && !sv.maximized)) return;

  const [vw, vh] = [window.innerWidth || 1440, window.innerHeight || 900];
  const s = dragEl.style;
  s.position = 'fixed';
  s.left = `${Math.max(24, Math.min(Math.max(24, vw - (sv.width || dragEl.offsetWidth || 500) - 10), Math.round(sv.left ?? 24)))}px`;
  s.top = `${Math.max(48, Math.min(Math.max(48, vh - (sv.height || dragEl.offsetHeight || 400) - 70), Math.round(sv.top ?? 48)))}px`;
  s.transform = 'none';

  // Only legacy fixed-aspect LCD (#console-window) & copy-toast strip size; Front Panel (#fsapp-window) keeps saved size.
  if (dragEl.id === 'console-window' || cid === 'copy-toast' || dragEl.id === 'copy-toast') {
    s.removeProperty('width');
    s.removeProperty('height');
  } else {
    if (sv.width) s.width = `${Math.min(vw - 20, Math.max(320, Math.round(sv.width)))}px`;
    if (sv.height) s.height = `${Math.min(vh - 80, Math.max(200, Math.round(sv.height)))}px`;
  }

  // A wide Settings window can be dragged partly off screen. Keep the same
  // reachable title bar and position as the first frame painted by boot-hints.
  if (cid === 'management' && pref?.width && pref.height && !sv.maximized && !sv.snapped) {
    const rect = resolveEffectiveRect(
      { id: cid, preferredRect: pref },
      { w: vw, h: vh },
      readDockPrefsFromStorage(st(false))
    );
    setBox(s, `${rect.left}px`, `${rect.top}px`, `${rect.width}px`, `${rect.height}px`);
  }

  if (pref && typeof pref === 'object') {
    dragEl.dataset.preferredRect = JSON.stringify(pref);
    if (pref.width) dragEl._preSnapWidth = `${Math.round(pref.width)}px`;
    if (pref.height) dragEl._preSnapHeight = `${Math.round(pref.height)}px`;
  }

  const snap = sv.maximized ? 'maximize' : sv.snapped;
  if (!snap) {
    if (dragEl.dataset.snapped) dragEl.dataset.snapped = '';
    restoreSnapMaxBounds(dragEl);
    return;
  }
  dragEl.dataset.snapped = snap;
  releaseSnapMaxBounds(dragEl);
  const gm = getSnapGeometry(snap);
  if (gm) setBox(s, `${gm.left}px`, `${gm.top}px`, `${gm.width}px`, `${gm.height}px`);
}

const RESTORE_INNER_SEL =
  '.smart-modal-window, .chassis-front-panel, .os-window, .file-manager-window, .mgmt-app-window, .container-inspector-window';
const innerWinElOf = (el) => (el?.matches?.(RESTORE_INNER_SEL) ? el : el?.querySelector?.(RESTORE_INNER_SEL) || el);

// The title bar as it is drawn (its icon, words and the control that has focus), for the shell
// painted in a refresh's first frame (boot-hints.js): the dock's icon and name are not what the bar
// shows (File Explorer: a folder and "Files — Home").
const FACE_CLS = /^[a-z][\w-]{0,40}$/i;
const FACE_STATE = /^(?:open|active|active-window|window-minimized|maximized|is-maximized|window-focus-pulse|kb-.*)$/;
const FACE_SVG = ['viewBox', 'width', 'height', 'fill', 'stroke', 'stroke-width', 'stroke-linecap', 'stroke-linejoin'];
const faceCls = (n) =>
  Array.from(n?.classList || [])
    .filter((c) => FACE_CLS.test(c) && !FACE_STATE.test(c))
    .join(' ');
function faceOf(el) {
  const win = innerWinElOf(el);
  const title = win?.querySelector?.('.os-window-title, .smart-modal-title');
  if (!title) return undefined;
  const parts = [];
  for (const n of Array.from(title.children).slice(0, 4)) {
    if (n.tagName.toLowerCase() === 'svg') {
      const attrs = {};
      for (const a of FACE_SVG) if (n.getAttribute(a)) attrs[a] = n.getAttribute(a);
      const href = n.querySelector('use')?.getAttribute('href') || '';
      const d = href ? [] : Array.from(n.querySelectorAll('path'), (p) => p.getAttribute('d') || '').slice(0, 4);
      parts.push({ svg: 1, cls: faceCls(n), attrs, href, d });
    } else if (n.tagName === 'SPAN' && !(/** @type {HTMLElement} */ (n).hidden)) {
      parts.push({ cls: faceCls(n), text: (n.textContent || '').trim().slice(0, 120) });
    }
  }
  const ctl = Array.from(win.querySelectorAll('.os-window-controls .win-btn')).slice(0, 4);
  const at = /** @type {HTMLElement | null} */ (document.activeElement);
  // the ring shows on focus from the keyboard (or a script), not from a click
  const ring = (() => {
    try {
      return Boolean(at && ctl.includes(at) && at.matches(':focus-visible'));
    } catch {
      return false;
    }
  })();
  const focus = ring && at ? ctl.indexOf(at) : -1;
  return { cls: faceCls(win), parts, focus };
}

const pending = new Map();
const holdRestore = (id, entry, minimize = !!entry.minimized, meta = null) => {
  const c = canon(id);
  _broughtBack = true;
  clearTimeout(pending.get(c)?.timer);
  const targetZ = meta?.targetZ ?? entry?.targetZ ?? null;
  const isFocused = Boolean(meta?.isFocused ?? entry?.isFocused);
  const focusedId = meta?.focusedId ? canon(meta.focusedId) : entry?.focusedId ? canon(entry.focusedId) : '';
  pending.set(c, {
    entry,
    minimize,
    targetZ,
    isFocused,
    focusedId,
    timer: setTimeout(() => pending.delete(c), 20000),
  });
};
const dropPending = () => (pending.forEach((h) => clearTimeout(h.timer)), pending.clear());

export function restoredWindowOpened(id) {
  const c = canon(id);
  if (typeof document !== 'undefined') {
    removeWindowShell(c, document);
    if (id !== c) removeWindowShell(id, document);
  }
  const held = pending.get(c) || pending.get(id);
  if (!held) return;
  clearTimeout(held.timer);
  pending.delete(c);
  pending.delete(id);

  const k = DockManager.windows[id] ? id : c;
  const w = DockManager.windows[k];
  if (w?.el && c !== 'notif') {
    const winEl = innerWinElOf(w.el);
    if (winEl && held.targetZ != null && Number.isFinite(held.targetZ)) {
      applyDeterministicZIndex(winEl, held.targetZ);
    }
    if (held.isFocused && winEl) {
      document.querySelectorAll('.active-window').forEach((n) => {
        if (n !== winEl && !n.classList.contains('dock-item')) n.classList.remove('active-window');
      });
      winEl.classList.add('active-window');
      DockManager.setActiveId?.(k);
    } else if (held.focusedId && winEl) {
      winEl.classList.remove('active-window');
      const focWin = DockManager.windows[held.focusedId];
      if (focWin?.el && !focWin.minimized) {
        const focEl = innerWinElOf(focWin.el);
        if (focEl) focEl.classList.add('active-window');
        DockManager.setActiveId?.(held.focusedId);
      }
    }
  }

  if (!held.minimize) return;
  setTimeout(() => {
    const mk = DockManager.windows[id] ? id : c;
    const mw = DockManager.windows[mk];
    if (mw && !mw.closed && !mw.minimized) DockManager.minimize(mk);
  }, 60);
}

const bindDockSession = () => {
  if (DockManager && !DockManager.windowSession) DockManager.windowSession = windowSession;
};

export function setWindowRestorationComplete(val = true) {
  bindDockSession();
  isWindowRestorationComplete = !!val;
  _phase = isWindowRestorationComplete ? 'SETTLED' : 'BOOT_SHELLS';
}

function extraOf(cid, el) {
  if (cid === 'management') {
    const hub = document.getElementById('management-hub-view');
    const det = document.getElementById('management-detail-container');
    const card =
      det?.style.display !== 'none' && (!hub || hub.style.display === 'none')
        ? [...document.querySelectorAll('.mgmt-detail-card')].find((c) => {
            const d = /** @type {HTMLElement} */ (c).style.display;
            return d && d !== 'none';
          })
        : null;
    return {
      activePane: card
        ? /** @type {HTMLElement | null} */ (card.querySelector('.mgmt-inner-tab.active'))?.dataset.tabTarget || card.id
        : 'hub',
    };
  }
  if (isFm(cid)) {
    const p = el?.dataset?.fmPath || el?.querySelector?.('.fm-path-input')?.value;
    return p ? { activePath: p } : {};
  }
  if (cid === 'vm-console' || cid === 'vm-rdp') {
    const vmId = el?._vmId || el?.dataset?.vmId;
    return vmId ? { vmData: { vmId, vmName: el._vmName || el.dataset?.vmName || '' } } : {};
  }
  if (cid === 'container-inspector') {
    const tid = document.getElementById('ci-header-id')?.textContent?.trim();
    return tid && tid !== '--'
      ? { containerData: { cid: tid, cname: document.getElementById('ci-header-title')?.textContent?.trim() || '' } }
      : {};
  }
  return {};
}

const isDirect = (mode, cls) =>
  (typeof window !== 'undefined' && window.location.search.includes(mode)) || document.body?.classList?.contains(cls);

function flush({ passive = false } = {}) {
  bindDockSession();
  if (
    !isWindowRestorationComplete ||
    state.isVmConsoleDirect ||
    isDirect('mode=vm-console', 'vm-console-direct') ||
    isCompact()
  )
    return;
  try {
    const now = Date.now();
    const geom = readGeom();
    const v3W = {};
    const openApps = [];
    const zList = [];

    const put = (cid, win, extra, pend = null) => {
      const g = geom[cid];
      const el = win?.el;
      const snapped = String(el?.dataset?.snapped || pend?.snapped || g?.snapped || '');
      const maximized = Boolean(
        el?.classList?.contains('maximized') || snapped === 'maximize' || pend?.maximized || g?.maximized
      );
      const aId = appOf(cid);
      v3W[cid] = {
        id: cid,
        appId: aId,
        title: String(win?.title || pend?.title || ''),
        icon: String(win?.icon || pend?.icon || ''),
        chrome:
          cid === 'management'
            ? 'mgmt'
            : cid === 'console' && el?.id === 'console-window'
              ? 'console'
              : TRANS.has(aId)
                ? 'transparent'
                : 'std',
        preferredRect: g?.preferredRect ? { ...g.preferredRect } : pend?.preferredRect || null,
        snapped,
        maximized,
        minimized: Boolean(win ? win.minimized : pend?.minimized),
        face: el ? faceOf(el) : pend?.face,
        customTitle: Boolean(win?.customTitle || pend?.customTitle),
        hasUnsavedDraft: Boolean(win?.hasUnsavedDraft || pend?.hasUnsavedDraft),
        state: (() => {
          if (pend) return pend.state || pend;
          const dm = /** @type {any} */ (DockManager);
          const snap =
            dm?._appState?.collectAppState?.(cid) ||
            dm?._appState?.peekPendingAppState?.(cid)?.snap ||
            dm?._pending?.[cid] ||
            null;
          const base = win?.lazyStub && win?.state && typeof win.state === 'object' ? win.state : null;
          const merged = { ...(base || {}), ...(extra || {}), ...(snap || {}) };
          if (cid === 'management' && snap?.pane) merged.activePane = snap.pane;
          if (isFm(cid) && snap?.path && !merged.activePath) merged.activePath = snap.path;
          return Object.keys(merged).length ? merged : undefined;
        })(),
        updatedAt: +(g?.updatedAt || pend?.updatedAt || now),
      };
      openApps.push(cid);
      if (cid !== 'notif')
        zList.push([cid, parseInt(el?.style?.zIndex || el?.parentElement?.style?.zIndex || '0', 10) || 0]);
    };

    for (const [rawId, win] of Object.entries(DockManager?.windows || {})) {
      if (win && !win.closed && !win.transient) {
        const cid = canon(rawId);
        if (cid) put(cid, win, extraOf(cid, win.el));
      }
    }
    pending.forEach((h, cid) => !v3W[cid] && put(cid, null, {}, h.entry));
    const np = document.getElementById('notif-center-panel');
    if (np?.style.display && np.style.display !== 'none')
      put('notif', { title: '', icon: '#i-bell', minimized: false }, {});

    zList.sort((a, b) => a[1] - b[1]);
    const focusedId = DockManager.activeId ? canon(DockManager.activeId) : null;
    const zOrder = zList.map((x) => x[0]);
    if (focusedId && focusedId !== 'notif' && zOrder.includes(focusedId)) {
      zOrder.splice(zOrder.indexOf(focusedId), 1);
      zOrder.push(focusedId);
    }

    const session = {
      v: 3,
      tabId: tabId(),
      whoId: ownerId(),
      who: ownerName(),
      viewport: { w: window.innerWidth || 1440, h: window.innerHeight || 900 },
      openApps,
      zOrder,
      focusedId,
      mirroredHashes: { ...(readTab()?.mirroredHashes || jg(st(1), 'kiboto_mirrored_hashes_v1') || {}), ..._hashes },
      windows: v3W,
      updatedAt: now,
    };
    writeTab(session);
    if ((!passive || _dirty) && (_usedHere || !_broughtBack)) {
      writeSeed(session);
      const legW = {};
      for (const [k, v] of Object.entries(v3W)) legW[k] = { minimized: v.minimized, open: true, ...(v.state || {}) };
      js(st(0), OPEN_WINDOWS_KEY, { activeId: focusedId, who: ownerName(), windows: legW });
      _dirty = false;
    }
  } catch (e) {
    console.warn('save windows', e);
  }
}

export function saveOpenWindowsState() {
  if (!isWindowRestorationComplete) return;
  _dirty = true;
  flush({ passive: false });
}

export const windowSession = {
  get ready() {
    return _ready;
  },
  get phase() {
    return _phase;
  },
  get tabId() {
    return tabId();
  },
  get instanceId() {
    return _instId;
  },
  canonicalWindowId: canon,
  readTabSession: readTab,
  writeTabSession: writeTab,
  readWinSeed: readSeed,
  readWinGeom: readGeom,
  mergeWinGeom: mergeGeom,
  flush,
  clear: clearSession,
  teardownShells,
  removeShell: (id) => (typeof document !== 'undefined' ? removeWindowShell(id, document) : undefined),
  isSettled: () => isWindowRestorationComplete && _phase === 'SETTLED',
  /** Whether a refresh is bringing this window back (it is held until it opens, even past the restore's wait). */
  isRestoring: (id) => pending.has(canon(id)),
  isDirty: () => _dirty,
  markDirty: () => {
    if (isWindowRestorationComplete) _dirty = true;
  },
  setMirroredHash: (id, h) => {
    const c = canon(id);
    if (!c) return;
    if (h) _hashes[c] = String(h);
    else {
      delete _hashes[c];
      const cur = readTab();
      if (cur?.mirroredHashes && c in cur.mirroredHashes) {
        delete cur.mirroredHashes[c];
        writeTab(cur);
      }
    }
  },
  getMirroredHashes: () => ({
    ...(readTab()?.mirroredHashes || jg(st(1), 'kiboto_mirrored_hashes_v1') || {}),
    ..._hashes,
  }),
  resetForTesting: () => {
    _hydrateGen += 1;
    dropPending();
    releaseLock();
    _tabId = '';
    _phase = 'BOOT_SHELLS';
    isWindowRestorationComplete = _dirty = _broughtBack = _usedHere = false;
    _hashes = {};
    _ready = Promise.resolve({ status: 'idle' });
  },
};

export function restoreOpenWindowsState() {
  bindDockSession();
  const gen = ++_hydrateGen;
  if (
    state.isLcdDirect ||
    isDirect('mode=lcd', 'lcd-direct') ||
    state.isVmConsoleDirect ||
    isDirect('mode=vm-console', 'vm-console-direct') ||
    isCompact()
  ) {
    teardownShells();
    setWindowRestorationComplete(true);
    return (_ready = Promise.resolve({ status: 'skipped' }));
  }
  _phase = 'HYDRATING';
  isWindowRestorationComplete = false;
  if (typeof document !== 'undefined') claimWindowShells(document); // the shells stay until the restore ends
  return (_ready = import('../../window-session.js')
    .then((m) =>
      gen !== _hydrateGen
        ? { status: 'superseded', restoredIds: [], prunedIds: [] }
        : m.hydrateWindowSession({
            dock: DockManager,
            apps: KNOWN_APPS,
            ws: windowSession,
            gen,
            fns: [
              openConsoleWindow,
              bringToFront,
              prefetchKnownApp,
              prefetchWindow,
              isMine,
              ownerName,
              loadSavedWindowBounds,
              holdRestore,
              dropPending,
              setWindowRestorationComplete,
              restoreOpenWindowsState,
              (k, v) =>
                k === 'h'
                  ? (_hashes = v && typeof v === 'object' ? { ...v } : {})
                  : k === 't'
                    ? (_tabId = v)
                    : k === 'l'
                      ? _lockedTabId
                      : k === 'g'
                        ? v === _hydrateGen
                        : v
                          ? ((_relLock = v.rel), (_lockedTabId = v.id))
                          : releaseLock(),
              (id) => appById(appOf(id))?.route || '',
              ownerId,
              applyDeterministicZIndex,
              syncActiveWindowZIndex,
            ],
          })
    )
    .catch((err) => {
      if (gen !== _hydrateGen) return { status: 'superseded', restoredIds: [], prunedIds: [] };
      console.warn('restore windows', err);
      teardownShells();
      setWindowRestorationComplete(true);
      return { status: 'error', error: err };
    }));
}

if (typeof window !== 'undefined') {
  const used = () => (_usedHere = true);
  window.addEventListener('pointerdown', used, { capture: true, passive: true });
  window.addEventListener('keydown', used, { capture: true, passive: true });
  window.addEventListener('pagehide', () => {
    flush({ passive: true });
    releaseLock();
  });
}
if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') flush({ passive: true });
  });
}

const wipeAll = () => {
  const wasComplete = isWindowRestorationComplete;
  _hydrateGen += 1;
  isWindowRestorationComplete = false;
  _dirty = false;
  dropPending();
  teardownShells();
  forgetWindows(DockManager, OPEN_WINDOWS_KEY);
  clearSession({ includeSeed: true, scrub: true });
  isWindowRestorationComplete = wasComplete;
};

KibotoEventBus.on?.('auth:logout', wipeAll);
KibotoEventBus.on?.('auth:required', teardownShells);
KibotoEventBus.on?.('auth:session-locked', teardownShells);
KibotoEventBus.on?.('auth:locked', teardownShells);
KibotoEventBus.on?.('session:user', (user) => {
  if (!user) return;
  const tab = readTab();
  const uidStr = user.id != null ? String(user.id) : '';
  if ((tab?.whoId && uidStr && String(tab.whoId) !== uidStr) || !isMine(jg(st(0), OPEN_WINDOWS_KEY))) wipeAll();
});
