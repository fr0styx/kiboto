// Window snapping: zones, geometry, unified maximize and applying a snap.
// Part of dock.js, split out by ARC-5.

import { announceA11y } from '../../a11y.js';
import { t } from '../../i18n.js';
import { _dockAutohide, _dockPosition, _dockSize } from './dock-settings.js';
import { DESKTOP_WINDOW_SELECTOR, INNER_WIN_SELECTOR, OVERLAY_SELECTOR } from './window-drag.js';
import { loadSavedWindowBounds, saveOpenWindowsState, saveWindowBounds, windowSession } from './window-state.js';
import { animateWindowRectFLIP } from './window-motion.js';

export const NAVBAR_OFFSET = 48;
export const DOCK_MARGIN = 76;

const LEGACY_IDS = {
  'file-manager-window': 'fm',
  'smart-modal-window': 'smart',
  'notif-center-panel': 'notif-center',
  'jobs-app-window': 'jobs',
};

const numOr = (v) => (Number.isFinite(v) ? Math.round(v) : undefined);
const pxOf = (v) => (typeof v === 'string' && v.endsWith('px') ? numOr(parseFloat(v)) : undefined);
const posOf = (v) => (Number.isFinite(v) && v > 0 ? Math.round(v) : undefined);

/** Resolves the canonical DockManager id for a window element so drag, snap and maximize share one key. */
export function resolveCanonicalWindowId(el, explicitId = '') {
  if (explicitId) return explicitId;
  if (!el) return '';
  if (el.dataset?.windowId) return el.dataset.windowId;
  const wins = typeof window !== 'undefined' ? window.DockManager?.windows : null;
  if (wins) {
    for (const [id, entry] of Object.entries(wins)) {
      const wEl = entry?.el;
      if (wEl && (wEl === el || wEl.contains?.(el) || el.contains?.(wEl))) return id;
    }
  }
  if (el.id && LEGACY_IDS[el.id]) return LEGACY_IDS[el.id];
  if (el.classList?.contains('file-manager-window')) return 'fm';
  if (el.classList?.contains('mgmt-app-window')) return 'management';
  if (el.classList?.contains('chassis-front-panel')) return 'console';
  return el.id ? el.id.replace(/(?:-manager|-modal)?-window$/, '') : '';
}

/** Live workspace insets respecting dock position (bottom/left/top), size and autohide. */
export function getWorkspaceInsets() {
  const winW = typeof window !== 'undefined' ? window.innerWidth : 1440;
  const winH = typeof window !== 'undefined' ? window.innerHeight : 900;
  let left = 8;
  let top = NAVBAR_OFFSET;
  let bottom = 16;

  if (!_dockAutohide) {
    if (_dockPosition === 'left') {
      left = (_dockSize === 'large' ? 84 : _dockSize === 'small' ? 60 : 70) + 12;
    } else if (_dockPosition === 'top') {
      top = NAVBAR_OFFSET + (_dockSize === 'large' ? 76 : _dockSize === 'small' ? 56 : 64) + 8;
    } else {
      bottom = _dockSize === 'large' ? 88 : _dockSize === 'small' ? 68 : DOCK_MARGIN;
    }
  }
  return {
    winW,
    winH,
    left,
    top,
    right: 8,
    bottom,
    availW: Math.max(240, winW - left - 8),
    availH: Math.max(200, winH - top - bottom),
  };
}

export function getSnapGeometry(snapZone) {
  const { left: l, top: tp, availW: w, availH: h } = getWorkspaceInsets();
  const hw = Math.round((w - 8) / 2);
  const rw = w - hw - 8;
  const hh = Math.round((h - 8) / 2);
  const bh = h - hh - 8;
  const z = (left, top, width, height, k, fb) => ({ left, top, width, height, label: t(k, fb) });
  const r = l + hw + 8;
  const b = tp + hh + 8;
  return (
    {
      'top-left': z(l, tp, hw, hh, 'snap.top_left', 'Top left (1/4)'),
      'top-right': z(r, tp, rw, hh, 'snap.top_right', 'Top right (1/4)'),
      'bottom-left': z(l, b, hw, bh, 'snap.bottom_left', 'Bottom left (1/4)'),
      'bottom-right': z(r, b, rw, bh, 'snap.bottom_right', 'Bottom right (1/4)'),
      left: z(l, tp, hw, h, 'snap.left_half', 'Left half (1/2)'),
      right: z(r, tp, rw, h, 'snap.right_half', 'Right half (1/2)'),
      maximize: z(l, tp, w, h, 'snap.full', 'Maximize (full)'),
    }[snapZone] || null
  );
}

export function evaluateSnapZone(clientX, clientY) {
  if (typeof window === 'undefined') return null;
  const c = 48;
  const e = 25;
  const { left: l, top: tp, bottom: b } = getWorkspaceInsets();
  const bot = window.innerHeight - b;
  if (clientX <= l + c && clientY <= tp + c) return 'top-left';
  if (clientX >= window.innerWidth - c && clientY <= tp + c) return 'top-right';
  if (clientX <= l + c && clientY >= bot - c) return 'bottom-left';
  if (clientX >= window.innerWidth - c && clientY >= bot - c) return 'bottom-right';
  if (clientY <= tp + 12 || clientY <= e) return 'maximize';
  if (clientX <= l + e) return 'left';
  if (clientX >= window.innerWidth - e) return 'right';
  return null;
}

function normRect(p) {
  if (!p || typeof p !== 'object') return null;
  const out = {
    left: numOr(Number(p.left)),
    top: numOr(Number(p.top)),
    width: posOf(Number(p.width)),
    height: posOf(Number(p.height)),
  };
  return out.left === undefined && out.top === undefined && !out.width && !out.height ? null : out;
}

function readDatasetRect(el) {
  try {
    return el?.dataset?.preferredRect ? normRect(JSON.parse(el.dataset.preferredRect)) : null;
  } catch {
    return null;
  }
}

function savedBoundsFor(id) {
  if (!id) return null;
  const all = loadSavedWindowBounds();
  return all[id] || all[windowSession.canonicalWindowId(id)] || null;
}

/** Releases inline max-width/max-height clamps while snapped and preserves originals for unsnap. */
export function releaseSnapMaxBounds(el) {
  if (!el?.style) return;
  if (el._preSnapMaxWidth === undefined && el.style.maxWidth) el._preSnapMaxWidth = el.style.maxWidth;
  if (el._preSnapMaxHeight === undefined && el.style.maxHeight) el._preSnapMaxHeight = el.style.maxHeight;
  if (el._preSnapMaxWidth !== undefined) el.style.maxWidth = 'none';
  if (el._preSnapMaxHeight !== undefined) el.style.maxHeight = 'none';
}

/** Restores any inline max-width/max-height clamps that were suspended while snapped. */
export function restoreSnapMaxBounds(el) {
  if (!el?.style) return;
  if (el._preSnapMaxWidth !== undefined) {
    el.style.maxWidth = el._preSnapMaxWidth;
    delete el._preSnapMaxWidth;
  }
  if (el._preSnapMaxHeight !== undefined) {
    el.style.maxHeight = el._preSnapMaxHeight;
    delete el._preSnapMaxHeight;
  }
}

/** Reads the pre-snap floating rect from dataset, legacy RAM cache, or persisted bounds. */
export function readPreferredRect(dragEl, winId = '') {
  if (!dragEl) return null;
  const fromDs = readDatasetRect(dragEl);
  if (fromDs) return fromDs;
  const id = resolveCanonicalWindowId(dragEl, winId);
  const savedPref = normRect(savedBoundsFor(id)?.preferredRect);
  const preW = posOf(parseFloat(dragEl._preSnapWidth));
  const preH = posOf(parseFloat(dragEl._preSnapHeight));
  if (preW || preH) {
    return { left: savedPref?.left, top: savedPref?.top, width: preW, height: preH };
  }
  return savedPref;
}

/** Snapshots floating geometry before entering snap/maximize without overwriting an existing snapshot. */
function animateSnapStyle(dragEl, extra, onMutate = null) {
  animateWindowRectFLIP(dragEl, () => {
    dragEl.classList.remove('is-maximized', 'maximized');
    dragEl.style.removeProperty('transition');
    onMutate?.();
    Object.assign(dragEl.style, {
      position: 'fixed',
      transform: 'none',
      ...extra,
    });
  });
}

export function capturePreferredRect(dragEl, winId = '') {
  if (!dragEl) return null;
  const existing = readDatasetRect(dragEl);
  if (existing) return existing;

  const id = resolveCanonicalWindowId(dragEl, winId);
  const saved = savedBoundsFor(id);
  const sp = normRect(saved?.preferredRect);
  const { winW, winH, left: il, top: it } = getWorkspaceInsets();
  const center = (max, min, size) => Math.max(min, Math.round((max - size) / 2));

  let pref;
  if (dragEl.dataset?.snapped && sp?.width && sp?.height) {
    pref = {
      left: sp.left ?? center(winW, il, sp.width),
      top: sp.top ?? center(winH, it, sp.height),
      width: sp.width,
      height: sp.height,
    };
  } else {
    const fb = sp || saved;
    const r = dragEl.getBoundingClientRect?.();
    const width =
      posOf(parseFloat(dragEl._preSnapWidth)) ||
      pxOf(dragEl.style?.width) ||
      posOf(r?.width) ||
      dragEl.offsetWidth ||
      posOf(fb?.width) ||
      640;
    const height =
      posOf(parseFloat(dragEl._preSnapHeight)) ||
      pxOf(dragEl.style?.height) ||
      posOf(r?.height) ||
      dragEl.offsetHeight ||
      posOf(fb?.height) ||
      400;
    pref = {
      left:
        pxOf(dragEl.style?.left) ?? (r?.width > 0 ? Math.round(r.left) : (numOr(fb?.left) ?? center(winW, il, width))),
      top:
        pxOf(dragEl.style?.top) ?? (r?.height > 0 ? Math.round(r.top) : (numOr(fb?.top) ?? center(winH, it, height))),
      width,
      height,
    };
  }
  dragEl.dataset.preferredRect = JSON.stringify(pref);
  dragEl._preSnapWidth = `${pref.width}px`;
  dragEl._preSnapHeight = `${pref.height}px`;
  return pref;
}

export function applyWindowSnap(dragEl, snapZone, winId) {
  if (!dragEl || !snapZone) return;
  const geom = getSnapGeometry(snapZone);
  if (!geom) return;

  const id = resolveCanonicalWindowId(dragEl, winId);
  const pref = capturePreferredRect(dragEl, id);

  dragEl.dataset.snapped = snapZone;
  animateSnapStyle(
    dragEl,
    {
      left: `${geom.left}px`,
      top: `${geom.top}px`,
      width: `${geom.width}px`,
      height: `${geom.height}px`,
    },
    () => releaseSnapMaxBounds(dragEl)
  );

  if (id) {
    saveWindowBounds(id, {
      left: geom.left,
      top: geom.top,
      width: geom.width,
      height: geom.height,
      preferredRect: pref,
      snapped: snapZone,
    });
    saveOpenWindowsState();
  }

  if (typeof announceA11y === 'function') {
    announceA11y(t('snap.done', 'Window snapped to {zone}', { zone: geom.label }));
  }
}

export function getActiveWindowElement() {
  const activeWin = document.querySelector('.active-window');
  if (activeWin) return activeWin;
  if (window.DockManager && window.DockManager.activeId) {
    const w = window.DockManager.windows[window.DockManager.activeId];
    if (w && w.el) {
      return (
        w.el.querySelector?.(`${INNER_WIN_SELECTOR}, .os-window, #file-manager-window, #notif-center-panel`) || w.el
      );
    }
  }
  const allWins = Array.from(document.querySelectorAll(DESKTOP_WINDOW_SELECTOR))
    .filter((el) => {
      const parent = el.closest?.(OVERLAY_SELECTOR) || el;
      return parent.style.display !== 'none' && !parent.classList.contains('hidden');
    })
    .sort((a, b) => parseInt(b.style.zIndex || '0', 10) - parseInt(a.style.zIndex || '0', 10));
  return allWins[0] || null;
}

export function restoreWindowSnap(dragEl, winId) {
  if (!dragEl) return;
  const id = resolveCanonicalWindowId(dragEl, winId);
  const pref = readPreferredRect(dragEl, id);

  dragEl.dataset.snapped = '';
  const { winW, winH, left: il, top: it } = getWorkspaceInsets();
  const width = pref?.width || 0;
  const height = pref?.height || 0;
  const left = pref?.left ?? pxOf(dragEl.style.left) ?? Math.max(il, Math.round((winW - (width || 640)) / 2));
  const top = pref?.top ?? pxOf(dragEl.style.top) ?? Math.max(it, Math.round((winH - (height || 400)) / 2));
  const stylePatch = {};
  if (pref?.left !== undefined) stylePatch.left = `${left}px`;
  if (pref?.top !== undefined) stylePatch.top = `${top}px`;
  if (width) stylePatch.width = `${width}px`;
  if (height) stylePatch.height = `${height}px`;
  animateSnapStyle(dragEl, stylePatch, () => restoreSnapMaxBounds(dragEl));

  delete dragEl.dataset.preferredRect;
  dragEl._preSnapWidth = null;
  dragEl._preSnapHeight = null;

  if (id) {
    const bounds = { snapped: '', preferredRect: null, left, top };
    if (width) bounds.width = width;
    if (height) bounds.height = height;
    saveWindowBounds(id, bounds);
    saveOpenWindowsState();
  }
  if (typeof announceA11y === 'function') {
    announceA11y('Window restored to normal size');
  }
}

/** Unified maximize toggle (exempting #console-window's fixed 712x270 scaled bezel). */
export function toggleWindowMaximize(winEl, winId) {
  if (!winEl) return false;
  if (winEl.id === 'console-window') {
    if (typeof window !== 'undefined' && typeof window.toggleConsoleMaximize === 'function') {
      window.toggleConsoleMaximize();
    } else {
      document.getElementById('console-max')?.click();
    }
    return winEl.dataset.maximized === 'true';
  }
  const id = resolveCanonicalWindowId(winEl, winId);
  const isMax =
    winEl.dataset.snapped === 'maximize' ||
    winEl.classList.contains('is-maximized') ||
    winEl.classList.contains('maximized');
  if (isMax) {
    restoreWindowSnap(winEl, id);
    return false;
  }
  applyWindowSnap(winEl, 'maximize', id);
  return true;
}
