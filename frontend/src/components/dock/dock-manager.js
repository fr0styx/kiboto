// DockManager: the dock's items, pinned apps and window registry.
// Part of dock.js, split out by ARC-5.

import { eventView } from '../../event-view.js';
import { formatTime } from '../../format.js';
import { KibotoEventBus } from '../../event-bus.js';
import { state } from '../../state.js';
import { t } from '../../i18n.js';
import { KNOWN_APPS, canPin, showDockItemContextMenu, toggleFmWindowSwitcher } from './apps.js';
import { canonicalAppId } from '../../app-registry.js';
import { _dockPosition } from './dock-settings.js';
import {
  DOCK_PINNED_KEY,
  bellEvents,
  isEventChecked,
  showDockToast,
  updateNotificationBadge,
} from './notifications.js';
import { bringToFront, keyboardFocused } from './window-drag.js';
import {
  animateWindowClose,
  animateWindowMinimize,
  animateWindowOpen,
  animateWindowRestore,
  cancelWindowAnimation,
} from './window-motion.js';
import { placeIfUnplaced } from '../../window-focus.js';
import { applySavedBounds, restoredWindowOpened, saveOpenWindowsState, windowSession } from './window-state.js';
import { syncDesktopTabOrder } from './desktop-tab-order.js';
import { prefetchWindow } from '../../lazy-windows.js';
import { startDockButton } from '../start/start-button.js';
import { readBootDockHints } from '../../boot-hints.js';
import {
  clearInflightStub,
  closeStubEntry,
  hydrateStubEntry,
  isLazyStub,
  registerStubEntry,
} from './minimized-stubs.js';

let _saveQueued = false;
let _saveIdle = 0;
let _saveTimer = 0;
let _flushBound = false;
let _renderedWithBootHints = false;

function flushSaveOpenWindowsState() {
  if (!_saveQueued) return;
  _saveQueued = false;
  if (_saveIdle && typeof window !== 'undefined' && window.cancelIdleCallback) window.cancelIdleCallback(_saveIdle);
  if (_saveTimer) clearTimeout(_saveTimer);
  _saveIdle = 0;
  _saveTimer = 0;
  saveOpenWindowsState();
}

function bindSaveFlush() {
  if (_flushBound || typeof window === 'undefined') return;
  _flushBound = true;
  window.addEventListener('pagehide', flushSaveOpenWindowsState);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') flushSaveOpenWindowsState();
  });
}

function scheduleSaveOpenWindowsState() {
  if (!document.body?.classList?.contains('phone-shell')) return void saveOpenWindowsState();
  bindSaveFlush();
  if (_saveQueued) return;
  _saveQueued = true;
  if (typeof window !== 'undefined' && window.requestIdleCallback) {
    _saveIdle = window.requestIdleCallback(flushSaveOpenWindowsState, { timeout: 1000 });
  } else {
    _saveTimer = /** @type {any} */ (setTimeout(flushSaveOpenWindowsState, 0));
  }
}

const INNER_WIN_SEL = '.smart-modal-window, .chassis-front-panel, .os-window, .mgmt-app-window, .file-manager-window';
const FLEX_WIN_CLS = ['os-window', 'file-manager-window', 'smart-modal-backdrop'];
const isFmAppId = (id) =>
  id === 'fm' || (typeof id === 'string' && (id.startsWith('fm-') || id.startsWith('file-manager-window')));
const innerWinOf = (el) => (el?.matches?.(INNER_WIN_SEL) ? el : el?.querySelector?.(INNER_WIN_SEL) || el);

function hideWinEl(el, hideInner = true) {
  if (!el) return;
  el.classList.add('window-minimized');
  el.classList.remove('open');
  el.style.setProperty('display', 'none', 'important');
  if (hideInner) {
    const inner = el.querySelector(INNER_WIN_SEL);
    if (inner) {
      inner.classList.add('window-minimized');
      inner.style.setProperty('display', 'none', 'important');
    }
  }
}

function showWinEl(el, flexImportant = false) {
  el.classList.remove('window-minimized');
  el.classList.add('open');
  el.style.removeProperty('display');
  if (FLEX_WIN_CLS.some((c) => el.classList.contains(c))) {
    el.style.setProperty('display', 'flex', flexImportant ? 'important' : '');
  }
}

function pinToast(id, key, fallback, windows) {
  const name = KNOWN_APPS[id]?.getTitle ? KNOWN_APPS[id].getTitle() : windows[id]?.title || '';
  const msg = t(key, fallback);
  showDockToast(name ? `${name}: ${msg}` : msg, id);
}

const CLOSE_BTN_IDS = {
  management: 'management-close',
  diagnostics: 'smart-modal-close',
  'container-inspector': 'ci-close-btn',
  'app-deploy': 'adm-close-btn',
  'cloud-remote': 'modal-remote-close-btn',
};
const HIDE_WIN_IDS = {
  'vm-console': 'vm-console-window',
  containers: 'containers-manager-window',
  'containers-manager': 'containers-manager-window',
  vm: 'vm-manager-window',
  'vm-manager': 'vm-manager-window',
};

let _hoverTimer = null;
let _hoverSeq = 0;
const cancelHide = () => clearTimeout(_hoverTimer);
function hideDockTooltip(delay = 220) {
  _hoverSeq += 1;
  cancelHide();
  _hoverTimer = setTimeout(() => document.getElementById('dock-hover-tooltip')?.classList.remove('visible'), delay);
}
let _left = { clientX: 0, clientY: 0 };
/** Leaving an icon for the Dock's own gap beside it: a slow pointer may be on its way to the card. */
function leaveDockItem(e) {
  _left = e;
  hideDockTooltip(e.relatedTarget?.id === 'os-dock' ? 900 : 220);
}
/** Whether the pointer, entering a neighbour's icon, is on its way to the card that is open. */
function headsForCard(e) {
  if (!document.getElementById('dock-hover-tooltip')?.classList.contains('visible')) return false;
  const dx = e.clientX - _left.clientX;
  const dy = e.clientY - _left.clientY;
  if (_dockPosition === 'left') return dx > Math.abs(dy) / 3;
  return (_dockPosition === 'top' ? dy : -dy) > Math.abs(dx) / 3;
}
function showDockTooltip(dockItem, id, title, icon, isMinimized, isClosed = false) {
  cancelHide();
  const seq = ++_hoverSeq;
  let tooltip = document.getElementById('dock-hover-tooltip');
  if (!tooltip && typeof document !== 'undefined' && document.body) {
    tooltip = document.createElement('div');
    tooltip.id = 'dock-hover-tooltip';
    tooltip.className = 'dock-hover-tooltip';
    document.body.appendChild(tooltip);
  }
  const wasVisibleForItem = Boolean(tooltip?.classList.contains('visible') && tooltip.dataset.currentWindowId === id);
  if (tooltip) {
    const textEl = document.getElementById('dock-tooltip-text');
    if (textEl) textEl.textContent = title;
    tooltip.dataset.currentWindowId = id;
    tooltip.dataset.dockPos = _dockPosition;
    tooltip.classList.add('visible');
  }
  return import('./dock-hover-preview.js')
    .then((m) =>
      seq === _hoverSeq
        ? m.hydrateDockTooltipPreview(tooltip, {
            dockItem,
            dockPos: _dockPosition,
            wasVisibleForItem,
            id,
            isRunning: !isClosed,
            isMinimized,
            title,
            icon,
            DockManager,
            KNOWN_APPS,
            hideDockTooltip,
            cancelHide,
            bringToFront,
            bellEvents,
            isEventChecked,
            eventView,
            formatTime,
          })
        : null
    )
    .catch(() => null);
}
function wireTip(el, id, title, icon, isMin, isClosed = false) {
  el._dockTip = { title, icon, isMin, isClosed };
  const open = () => {
    const tip = el._dockTip || { title, icon, isMin, isClosed };
    showDockTooltip(el, id, tip.title, tip.icon, tip.isMin, tip.isClosed);
  };
  el.addEventListener('mouseenter', (e) => {
    if (!headsForCard(e)) return void open();
    cancelHide();
    _hoverTimer = setTimeout(open, 160);
  });
  el.addEventListener('focus', () => keyboardFocused(el) && open());
  el.addEventListener('mouseleave', leaveDockItem);
  el.addEventListener('blur', () => hideDockTooltip());
}

/** Says in the button's name what its mark shows: on top, open behind, or minimised. */
function nameDockItem(item) {
  const title = item._dockTip?.title;
  if (!title || !item.dataset.windowId) return;
  const is = (cls) => item.classList.contains(cls);
  const state = is('pinned-closed')
    ? ''
    : is('active-window')
      ? t('dock.state_top', 'On top now')
      : is('minimized')
        ? t('dock.state_min', 'Minimized')
        : t('dock.state_open', 'Open behind');
  item.setAttribute('aria-label', state ? `${title}, ${state}` : title);
}

export const DockManager = {
  windows: {},
  activeId: null,
  showTooltip: showDockTooltip,

  storedPins() {
    try {
      const list = JSON.parse(localStorage.getItem(DOCK_PINNED_KEY) || 'null');
      if (Array.isArray(list)) return list;
    } catch (e) {
      console.warn('Failed to load pinned apps', e);
    }
    return [];
  },

  getPinnedApps() {
    return [...new Set(this.storedPins().map((id) => canonicalAppId(id)))];
  },

  isPinned(id) {
    return Boolean(id && id !== 'home' && id !== 'notif' && this.getPinnedApps().includes(canonicalAppId(id)));
  },

  pinApp(rawId) {
    if (!rawId || rawId === 'home' || rawId === 'notif') return;
    const id = canonicalAppId(rawId);
    if (!canPin(id) || this.getPinnedApps().includes(id)) return;
    localStorage.setItem(DOCK_PINNED_KEY, JSON.stringify([...this.storedPins(), id]));
    KibotoEventBus.emit('desktop-prefs:changed');
    this.render();
    pinToast(id, 'dock.pinned_toast', 'Pinned to Dock', this.windows);
  },

  unpinApp(rawId) {
    if (!rawId) return;
    const id = canonicalAppId(rawId);
    if (!this.getPinnedApps().includes(id)) return;
    localStorage.setItem(
      DOCK_PINNED_KEY,
      JSON.stringify(this.storedPins().filter((item) => canonicalAppId(item) !== id))
    );
    KibotoEventBus.emit('desktop-prefs:changed');
    if (this.windows[id]?.closed) delete this.windows[id];
    this.render();
    pinToast(id, 'dock.unpinned_toast', 'Unpinned from Dock', this.windows);
  },

  togglePin(id) {
    this.isPinned(id) ? this.unpinApp(id) : this.pinApp(id);
  },

  close(id) {
    this.closeWindow(id);
  },

  registerStub(id, meta = {}) {
    const rec = registerStubEntry(this, id, meta, KNOWN_APPS);
    if (rec) scheduleSaveOpenWindowsState();
    return rec;
  },

  hydrateStub(id) {
    return hydrateStubEntry(this, id, KNOWN_APPS);
  },

  closeWindow(id, options = {}) {
    if (closeStubEntry(this, id, { ...options, onClosed: () => scheduleSaveOpenWindowsState() })) return;
    if (typeof this.windows[id]?.onClose === 'function') return void this.windows[id].onClose();
    if (isFmAppId(id)) {
      const closeBtn = this.windows[id]?.el?.querySelector('.close-btn');
      if (closeBtn) return void closeBtn.click();
      if (id === 'fm' && typeof window.closeAllFileManagerWindows === 'function') {
        return void window.closeAllFileManagerWindows();
      }
    } else if (id === 'console') {
      if (this.windows['console']) return void this.unregister('console');
      const overlay = document.getElementById('console-modal-overlay');
      const modal = document.getElementById('console-window');
      animateWindowClose(modal || overlay, () => {
        hideWinEl(overlay, false);
        hideWinEl(modal, false);
      });
      return;
    } else if (CLOSE_BTN_IDS[id]) {
      const btn = document.getElementById(CLOSE_BTN_IDS[id]);
      if (btn) return void btn.click();
    } else if (HIDE_WIN_IDS[id]) {
      const extraEl = document.getElementById(HIDE_WIN_IDS[id]);
      if (extraEl && extraEl !== this.windows[id]?.el) {
        animateWindowClose(extraEl, () => {
          const cur = this.windows[id];
          if (cur && !cur.closed && !cur.minimized) return;
          hideWinEl(extraEl, false);
        });
      }
    }
    this.unregister(id);
  },

  register(id, el, icon, title, initialMinimized = false) {
    clearInflightStub(id);
    const rec = this.windows[id];
    const wasHidden =
      !rec || rec.closed || rec.minimized || el.classList.contains('window-minimized') || el.style.display === 'none';
    if (!rec) {
      this.windows[id] = { el, icon, title, minimized: initialMinimized, closed: initialMinimized, lazyStub: false };
    } else {
      rec.el = el;
      rec.lazyStub = false;
      if (icon) rec.icon = icon;
      if (title) rec.title = title;
      rec.closed = initialMinimized;
    }
    const target = innerWinOf(el);
    cancelWindowAnimation(el);
    if (target && target !== el) cancelWindowAnimation(target);
    const extraEl = HIDE_WIN_IDS[id] ? document.getElementById(HIDE_WIN_IDS[id]) : null;
    if (extraEl && extraEl !== el && extraEl !== target) cancelWindowAnimation(extraEl);
    if (!initialMinimized) {
      this.windows[id].minimized = false;
      this.windows[id].closed = false;
      showWinEl(el, false);
      const innerWin = el.querySelector(INNER_WIN_SEL);
      if (innerWin) {
        innerWin.classList.remove('window-minimized', 'window-minimizing', 'window-closing');
        innerWin.style.removeProperty('display');
      }
      if (target) {
        const restoring = Boolean(windowSession?.isRestoring?.(id) || this.windowSession?.isRestoring?.(id));
        queueMicrotask(() => placeIfUnplaced(target));
        if (wasHidden && !restoring) animateWindowOpen(target);
      }
    } else {
      this.windows[id].minimized = true;
      this.windows[id].closed = true;
      hideWinEl(el);
    }
    this.render();
    KibotoEventBus.emit('window:state-changed', { id, action: 'register' });
    if (!initialMinimized) {
      restoredWindowOpened(id);
      scheduleSaveOpenWindowsState();
    }
  },

  forgetOnReload(id) {
    if (!this.windows[id]) return;
    this.windows[id].transient = true;
    scheduleSaveOpenWindowsState();
  },

  unregister(id) {
    const winObj = this.windows[id];
    if (!winObj) return;
    clearInflightStub(id);
    const el = winObj.el;
    if (this.isPinned(id)) {
      winObj.minimized = true;
      winObj.closed = true;
      winObj.lazyStub = false;
    } else {
      delete this.windows[id];
    }
    if (this.activeId === id) this.activeId = null;
    if (el) {
      const winEl = innerWinOf(el);
      const alreadyHidden = el.style.display === 'none' || el.classList.contains('window-minimized');
      const finishHide = () => {
        const cur = this.windows[id];
        if (cur && !cur.closed && !cur.minimized) return;
        hideWinEl(el);
        if (id === 'console') hideWinEl(document.getElementById('console-window'), false);
      };
      if (alreadyHidden) {
        cancelWindowAnimation(winEl);
        finishHide();
      } else {
        animateWindowClose(winEl, finishHide);
      }
    }
    this.render();
    KibotoEventBus.emit('window:state-changed', { id, action: 'unregister' });
    scheduleSaveOpenWindowsState();
  },

  minimize(id) {
    const rec = this.windows[id];
    if (!rec) return;
    rec.minimized = true;
    if (!isLazyStub(rec) && rec.el) {
      const el = rec.el;
      const winEl = innerWinOf(el);
      const dockId = isFmAppId(id) ? 'fm' : id;
      const alreadyHidden = el.style.display === 'none' || el.classList.contains('window-minimized');
      if (alreadyHidden) {
        cancelWindowAnimation(winEl);
        hideWinEl(el);
      } else {
        animateWindowMinimize(winEl, dockId, () => {
          if (this.windows[id]?.minimized) hideWinEl(el);
        });
      }
    }
    this.updateWindowState(id);
    KibotoEventBus.emit('window:state-changed', { id, action: 'minimize' });
    scheduleSaveOpenWindowsState();
  },

  restore(id) {
    const rec = this.windows[id];
    if (!rec) return;
    if (isLazyStub(rec)) return this.hydrateStub(id);
    const wasMinimized = Boolean(rec.minimized && !rec.closed);
    const wasClosed = Boolean(rec.closed);
    rec.minimized = false;
    rec.closed = false;
    const el = rec.el;
    if (!el) return;
    const winEl = innerWinOf(el);
    cancelWindowAnimation(el);
    if (winEl && winEl !== el) cancelWindowAnimation(winEl);
    const extraEl = HIDE_WIN_IDS[id] ? document.getElementById(HIDE_WIN_IDS[id]) : null;
    if (extraEl && extraEl !== el && extraEl !== winEl) cancelWindowAnimation(extraEl);
    showWinEl(el, true);
    if (winEl) {
      winEl.classList.remove('window-minimized', 'window-minimizing', 'window-closing');
      if (winEl !== el) winEl.style.removeProperty('display');
      const restoring = Boolean(windowSession?.isRestoring?.(id) || this.windowSession?.isRestoring?.(id));
      bringToFront(winEl);
      applySavedBounds(winEl, id);
      queueMicrotask(() => placeIfUnplaced(winEl));
      if (!restoring) {
        if (wasMinimized) animateWindowRestore(winEl, isFmAppId(id) ? 'fm' : id);
        else if (wasClosed) animateWindowOpen(winEl);
      }
    }
    if (id === 'console' && window.updateLcdPages && state.latestStats) {
      window.updateLcdPages(state.latestStats);
    }
    this.updateWindowState(id);
    KibotoEventBus.emit('window:state-changed', { id, action: 'restore' });
    restoredWindowOpened(id);
    scheduleSaveOpenWindowsState();
  },

  focusWindow(id) {
    const win = this.windows[id];
    if (!win) return;
    if (win.minimized || win.closed || isLazyStub(win)) return this.restore(id);
    const el = win.el;
    const winEl = el?.classList?.contains('file-manager-window')
      ? el
      : el?.querySelector?.('.file-manager-window') || el;
    if (winEl) bringToFront(winEl);
    this.setActiveId(id);
  },

  toggle(id) {
    const rec = this.windows[id];
    if (!rec) return;
    if (rec.minimized || isLazyStub(rec)) return this.restore(id);
    const winEl = innerWinOf(rec.el);
    if (winEl) bringToFront(winEl);
  },

  toggleDesktop() {
    const winIds = Object.keys(this.windows).filter((id) => !this.windows[id].closed);
    const anyOpen = winIds.some((id) => !this.windows[id].minimized);
    winIds.forEach((id) => (anyOpen ? this.minimize(id) : this.restore(id)));
  },

  lastUsedFmId(list = null) {
    const isFm = (k) => k === 'fm' || (typeof k === 'string' && /^fm-\d+$/.test(k));
    const ids = list
      ? list.map((w) => w.id)
      : Object.keys(this.windows).filter((k) => isFm(k) && !this.windows[k].closed);
    if (!ids.length) return null;
    const stamp = (k) => Number(this.windows[k]?.lastUsed) || 0;
    const best = ids.reduce((a, b) => (stamp(b) > stamp(a) ? b : a), ids[0]);
    if (stamp(best) > 0) return best;
    return ids.includes(this.activeId) ? this.activeId : ids[0];
  },

  _computeDisplayedIds(allWins) {
    const fmRunning = Object.entries(allWins).some(([k, v]) => isFmAppId(k) && !v.closed);
    const displayedIds = [...this.getPinnedApps()];
    if (fmRunning && !displayedIds.includes('fm')) displayedIds.push('fm');
    Object.keys(allWins).forEach((id) => {
      if (!allWins[id].closed && !isFmAppId(id) && !displayedIds.includes(id)) displayedIds.push(id);
    });
    return displayedIds;
  },

  setActiveId(id) {
    this.activeId = id;
    const dock = document.getElementById('os-dock');
    if (!dock) return;
    const isFm = isFmAppId(id);
    const fmAnyVisible =
      isFm && Object.entries(this.windows).some(([k, v]) => isFmAppId(k) && !v.closed && !v.minimized);
    dock.querySelectorAll('.dock-item').forEach((item) => {
      const winId = /** @type {HTMLElement} */ (item).dataset.windowId;
      if (!winId) return;
      const rec = this.windows[winId];
      const isActive = isFm
        ? winId === 'fm' && fmAnyVisible
        : winId === id && Boolean(rec && !rec.closed && !rec.minimized);
      item.classList.toggle('active-window', isActive);
      item.querySelector('.dock-indicator-dot')?.classList.toggle('active-dot', isActive);
      nameDockItem(item);
    });
  },

  updateWindowState(id) {
    if (document.body?.classList?.contains('phone-shell')) return;
    syncDesktopTabOrder(this.windows);
    const dock = document.getElementById('os-dock');
    if (!dock || _renderedWithBootHints || readBootDockHints()) {
      this.render();
      return;
    }
    const desiredIds = this._computeDisplayedIds(this.windows);
    const existingButtons = Array.from(dock.querySelectorAll('.dock-item[data-window-id]'));
    if (
      existingButtons.length !== desiredIds.length ||
      existingButtons.some((btn, idx) => /** @type {HTMLElement} */ (btn).dataset.windowId !== desiredIds[idx])
    ) {
      this.render();
      return;
    }
    const dockId = isFmAppId(id) ? 'fm' : id;
    const item = /** @type {HTMLElement | null} */ (
      existingButtons.find((btn) => /** @type {HTMLElement} */ (btn).dataset.windowId === dockId) || null
    );
    if (!item) {
      this.render();
      return;
    }
    const isFm = dockId === 'fm';
    const fmWindows = isFm
      ? Object.entries(this.windows)
          .filter(([k, v]) => isFmAppId(k) && !v.closed)
          .map(([k, v]) => ({ id: k, ...v }))
      : [];
    const entry = this.windows[dockId];
    const isRunning = isFm ? fmWindows.length > 0 : Boolean(entry && !entry.closed);
    const allMin = isFm ? fmWindows.every((w) => w.minimized) : Boolean(entry?.minimized);
    const wasClosed = item.classList.contains('pinned-closed');
    // Running <-> closed changes click handler / prefetch semantics; rebuild only on that transition.
    if (wasClosed !== !isRunning) {
      this.render();
      return;
    }
    item.classList.toggle('minimized', isRunning && allMin);
    if (isFm) {
      const existingBadge = item.querySelector('.dock-count-badge');
      if (fmWindows.length > 1) {
        if (existingBadge) existingBadge.textContent = String(fmWindows.length);
        else {
          const badge = document.createElement('span');
          badge.className = 'dock-count-badge';
          badge.textContent = String(fmWindows.length);
          item.appendChild(badge);
        }
      } else if (existingBadge) {
        existingBadge.remove();
      }
    }
    if (/** @type {any} */ (item)._dockTip) {
      /** @type {any} */ (item)._dockTip.isMin = !isRunning || allMin;
      /** @type {any} */ (item)._dockTip.isClosed = !isRunning;
    }
    this.setActiveId(this.activeId);
  },

  updateTitle(id, title) {
    if (!id || !title) return;
    if (this.windows[id]) this.windows[id].title = title;
    const dock = document.getElementById('os-dock');
    if (!dock) return;
    const dockId = isFmAppId(id) ? 'fm' : id;
    const item = /** @type {HTMLElement | null} */ (dock.querySelector(`.dock-item[data-window-id="${dockId}"]`));
    if (!item) return;
    item.setAttribute('aria-label', title);
    if (/** @type {any} */ (item)._dockTip) {
      /** @type {any} */ (item)._dockTip.title = title;
      nameDockItem(item);
    }
    const tooltip = document.getElementById('dock-hover-tooltip');
    if (tooltip && tooltip.classList.contains('visible') && tooltip.dataset.currentWindowId === dockId) {
      const textEl = tooltip.querySelector('.dkw-name');
      if (textEl) textEl.textContent = title;
    }
  },

  render() {
    if (document.body?.classList?.contains('phone-shell')) return;
    syncDesktopTabOrder(this.windows);
    const dockContainer = document.getElementById('os-dock-container');
    const dock = document.getElementById('os-dock');
    if (!dock || !dockContainer) return;

    dock.classList.add('active');
    const before = Array.from(dock.querySelectorAll('.dock-item'));
    const had = before.find((b) => b === document.activeElement || b.contains(document.activeElement)) || null;
    const hadAt = had ? before.indexOf(had) : -1;
    const hadWindow = had ? had.getAttribute('data-window-id') : null;
    const frag = document.createDocumentFragment();

    const startBtn = startDockButton({
      pinDock: (id) => this.pinApp(id),
      isDockPinned: (id) => this.isPinned(id),
      canPinDock: canPin,
    });
    if (startBtn) frag.appendChild(startBtn);

    const makeStaticItem = (id, cls, i18nKey, fallback, icon, extraHtml, onClick) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = cls;
      const label = t(i18nKey, fallback);
      btn.setAttribute('aria-label', label);
      btn.setAttribute('data-i18n-aria-label', i18nKey);
      btn.innerHTML = `<svg><use href="${icon}"/></svg>${extraHtml}`;
      wireTip(btn, id, label, icon, false);
      btn.addEventListener('click', () => {
        hideDockTooltip();
        onClick();
      });
      frag.appendChild(btn);
    };

    makeStaticItem('home', 'dock-item', 'dock.home', 'Dashboard Home', '#i-globe', '', () => this.toggleDesktop());

    const bootHints = readBootDockHints();
    _renderedWithBootHints = Boolean(bootHints);
    const allWins = bootHints ? { ...bootHints.windows, ...this.windows } : this.windows;
    const activeWinId = this.activeId || bootHints?.focusedId || null;

    const realFmWindows = Object.entries(this.windows)
      .filter(([k, v]) => isFmAppId(k) && !v.closed)
      .map(([k, v]) => ({ id: k, ...v }));
    const fmWindows = Object.entries(allWins)
      .filter(([k, v]) => isFmAppId(k) && !v.closed)
      .map(([k, v]) => ({ id: k, ...v }));
    const fmRunning = fmWindows.length > 0;
    const displayedIds = [...this.getPinnedApps()];
    if (fmRunning && !displayedIds.includes('fm')) displayedIds.push('fm');
    Object.keys(allWins).forEach((id) => {
      if (!allWins[id].closed && !isFmAppId(id) && !displayedIds.includes(id)) displayedIds.push(id);
    });

    displayedIds.forEach((id) => {
      const isFm = id === 'fm';
      const isRealRunning = isFm ? realFmWindows.length > 0 : !!(this.windows[id] && !this.windows[id].closed);
      const entry = allWins[id];
      const isRunning = isFm ? fmRunning : !!(entry && !entry.closed);
      const isPinned = this.isPinned(id);
      const win = entry
        ? {
            ...entry,
            icon: entry.icon || KNOWN_APPS[id]?.icon || '#i-globe',
            title: entry.title || KNOWN_APPS[id]?.getTitle?.() || id,
          }
        : KNOWN_APPS[id] && (isFm || canPin(id))
          ? { icon: KNOWN_APPS[id].icon, title: KNOWN_APPS[id].getTitle(), minimized: !isRunning, closed: !isRunning }
          : null;
      if (!win) return;

      const allMin = isFm ? fmWindows.every((w) => w.minimized) : win.minimized;
      const isActive =
        isRunning &&
        (isFm ? isFmAppId(activeWinId) && fmWindows.some((w) => !w.minimized) : activeWinId === id && !win.minimized);
      const item = document.createElement('button');
      item.type = 'button';
      item.className = `dock-item${!isRunning ? ' pinned-closed' : allMin ? ' minimized' : ''}${isActive ? ' active-window' : ''}`;
      item.setAttribute('aria-label', win.title);
      item.dataset.windowId = id;
      item.innerHTML =
        `<svg><use href="${win.icon}"/></svg>` +
        (isFm && fmWindows.length > 1 ? `<span class="dock-count-badge">${fmWindows.length}</span>` : '');

      item.addEventListener('mousedown', (e) => {
        e.stopPropagation();
        if (isFm && e.button === 1) e.preventDefault();
      });
      if (isFm) {
        item.addEventListener('auxclick', (e) => {
          if (e.button !== 1) return;
          e.preventDefault();
          hideDockTooltip();
          if (typeof window.openNewFileManagerWindow === 'function') window.openNewFileManagerWindow();
          else KNOWN_APPS.fm?.launch?.();
        });
      }
      if (!isRealRunning) {
        let lastPrefetchAt = 0;
        const triggerPrefetch = () => {
          const now = Date.now();
          if (lastPrefetchAt && now - lastPrefetchAt < 15_000) return;
          lastPrefetchAt = now;
          Promise.resolve(prefetchWindow(id)).catch(() => {});
        };
        item.addEventListener('pointerenter', triggerPrefetch);
        item.addEventListener('pointerdown', triggerPrefetch);
        item.addEventListener('focus', triggerPrefetch);
      }
      wireTip(item, id, win.title, win.icon, !isRunning || allMin, !isRunning);
      nameDockItem(item);
      item.addEventListener('click', () => {
        hideDockTooltip();
        if (!isRealRunning) {
          if (KNOWN_APPS[id]?.launch) {
            KNOWN_APPS[id].launch();
            KibotoEventBus.emit('app:launched', { id });
          }
        } else if (isFm) {
          const target = this.lastUsedFmId(realFmWindows);
          const front = target === this.activeId && !this.windows[target]?.minimized;
          if (front && realFmWindows.length > 1) toggleFmWindowSwitcher(item, realFmWindows);
          else if (target) this.focusWindow(target);
        } else {
          this.toggle(id);
        }
      });
      item.addEventListener('contextmenu', (e) => {
        e.preventDefault();
        e.stopPropagation();
        hideDockTooltip();
        showDockItemContextMenu(
          e.pageX,
          e.pageY,
          id,
          win.title,
          isPinned,
          isRealRunning,
          isFm ? realFmWindows : undefined
        );
      });
      frag.appendChild(item);
    });

    makeStaticItem(
      'notif',
      'dock-item dock-notif-btn',
      'dock.notifications',
      'Notifications',
      '#i-bell',
      '<span class="dock-badge" id="dock-notif-badge" aria-hidden="true" data-live>0</span>',
      () => window.toggleNotificationCenter?.()
    );

    dock.replaceChildren(frag);
    updateNotificationBadge();

    const dockButtons = Array.from(dock.querySelectorAll('.dock-item'));
    const back = !had
      ? null
      : had.isConnected
        ? had
        : dockButtons.find((b) => hadWindow && b.getAttribute('data-window-id') === hadWindow) ||
          dockButtons[hadAt] ||
          null;
    dockButtons.forEach((btn, idx) => {
      btn.setAttribute('tabindex', (back ? btn === back : idx === 0) ? '0' : '-1');
    });
    if (back) back.focus({ preventScroll: true });

    if (dock.classList.contains('dock-magnify-enabled')) {
      dockButtons.forEach((item) => item.style.setProperty('--dock-item-scale', '1'));
    }
    KibotoEventBus.emit('dock:rendered');
  },
};

KibotoEventBus.on?.('boot:shells-done', () => {
  if (_renderedWithBootHints) {
    _renderedWithBootHints = false;
    DockManager.render();
  }
});
