// Where windows were: saved bounds and the open-windows list, restored after a reload.
// Part of dock.js, split out by ARC-5.

import { state } from '../../state.js';
import { KNOWN_APPS } from './apps.js';
import { openConsoleWindow } from './console-window.js';
import { DockManager } from './dock-manager.js';
import { getSnapGeometry } from './snap.js';
import { bringToFront } from './window-drag.js';
import { isCompact } from '../../device.js';
import { KibotoEventBus } from '../../event-bus.js';
import { forgetWindows, isMine, ownerName } from './whose-windows.js';

const WIN_BOUNDS_KEY = 'kiboto_window_bounds_v2'; // gitleaks:allow (a storage key name)
export const OPEN_WINDOWS_KEY = 'kiboto_open_windows_v1'; // gitleaks:allow (a storage key name)

export function loadSavedWindowBounds() {
  try {
    return JSON.parse(localStorage.getItem(WIN_BOUNDS_KEY) || '{}');
  } catch {
    return {};
  }
}

export function saveWindowBounds(id, bounds) {
  if (!id || isCompact()) return;
  try {
    const all = loadSavedWindowBounds();
    all[id] = { ...(all[id] || {}), ...bounds };
    if (id === 'fm') all['file-manager-window'] = all[id];
    if (id === 'file-manager-window') all['fm'] = all[id];
    if (id === 'management') all['management-window'] = all[id];
    if (id === 'management-window') all['management'] = all[id];
    if (id === 'console') all['console-window'] = all[id];
    if (id === 'console-window') all['console'] = all[id];
    if (id === 'smart') all['smart-modal-window'] = all[id];
    if (id === 'smart-modal-window') all['smart'] = all[id];
    if (id === 'container-inspector') all['container-inspector-window'] = all[id];
    if (id === 'container-inspector-window') all['container-inspector'] = all[id];
    localStorage.setItem(WIN_BOUNDS_KEY, JSON.stringify(all));
  } catch (e) {
    console.warn('Failed to save window bounds', e);
  }
}

export function clearMobileInlineBounds(el) {
  if (!el || !el.style) return;
  el.style.removeProperty('top');
  el.style.removeProperty('left');
  el.style.removeProperty('right');
  el.style.removeProperty('bottom');
  el.style.removeProperty('width');
  el.style.removeProperty('height');
  el.style.removeProperty('margin');
  if (el.style.transform && el.style.transform !== 'translateX(-50%)') {
    el.style.removeProperty('transform');
  }
}

let _wasNarrowScreen = typeof window !== 'undefined' && isCompact();

// Phone layout clears window positions. When the screen widens past it (a narrow browser
// window made wider, a tablet turned), put open windows back where they were saved, or at
// least below the navigation bar.
export function restoreWindowsAfterWiden() {
  const narrow = isCompact();
  const widened = _wasNarrowScreen && !narrow;
  _wasNarrowScreen = narrow;
  if (!widened) {
    if (!narrow) clampWindowsIntoView();
    return;
  }
  const bar = document.querySelector('.suite-navbar, #suite-navbar');
  const barBottom = bar ? Math.round(bar.getBoundingClientRect().bottom) : 48;
  document.querySelectorAll('.os-window').forEach((win) => {
    if (win.dataset.snapped || win.classList.contains('maximized') || getComputedStyle(win).display === 'none') return;
    if (!win.style.top) applySavedBounds(win, win.dataset.windowId || win.id);
    const r = win.getBoundingClientRect();
    if (r.width === 0 || (r.top >= barBottom && r.left >= 0)) return;
    win.style.left = `${Math.max(24, Math.round((window.innerWidth - r.width) / 2))}px`;
    win.style.top = `${barBottom + 8}px`;
  });
}

/** A browser made narrower or shorter left windows past its edge, out of reach: each comes back in
 *  far enough to grab its title bar (OS9-UI-23j). */
export function clampWindowsIntoView(grab = 80) {
  document.querySelectorAll('.os-window').forEach((node) => {
    const win = /** @type {HTMLElement} */ (node);
    if (win.dataset.snapped || win.classList.contains('maximized') || getComputedStyle(win).display === 'none') return;
    const r = win.getBoundingClientRect();
    if (r.width === 0) return;
    if (r.left > window.innerWidth - grab) win.style.left = `${Math.max(0, Math.round(window.innerWidth - r.width))}px`;
    if (r.top > window.innerHeight - grab) win.style.top = `${Math.max(0, Math.round(window.innerHeight - grab))}px`;
  });
}

export function applySavedBounds(dragEl, winId) {
  if (!dragEl || dragEl.id === 'global-toast-container') return;
  if (isCompact()) {
    clearMobileInlineBounds(dragEl);
    return;
  }
  const id = winId || dragEl.id || dragEl.dataset.windowId;
  if (!id) return;
  const all = loadSavedWindowBounds();
  const saved =
    all[id] ||
    (id === 'file-manager-window' ? all['fm'] : id === 'fm' ? all['file-manager-window'] : null) ||
    (id === 'management-window' ? all['management'] : id === 'management' ? all['management-window'] : null) ||
    (id === 'console-window' ? all['console'] : id === 'console' ? all['console-window'] : null) ||
    (id === 'smart-modal-window' ? all['smart'] : id === 'smart' ? all['smart-modal-window'] : null) ||
    (id === 'container-inspector-window'
      ? all['container-inspector']
      : id === 'container-inspector'
        ? all['container-inspector-window']
        : null) ||
    (id === 'app-deploy-modal-window'
      ? all['app-deploy']
      : id === 'app-deploy'
        ? all['app-deploy-modal-window']
        : null);
  if (!saved || saved.left == null || saved.top == null) return;

  const targetW = saved.width || dragEl.offsetWidth || 500;
  const targetH = saved.height || dragEl.offsetHeight || 400;
  const maxL = Math.max(24, window.innerWidth - targetW - 10);
  const maxT = Math.max(48, window.innerHeight - targetH - 70);
  const clampedLeft = Math.max(24, Math.min(maxL, saved.left));
  const clampedTop = Math.max(48, Math.min(maxT, saved.top));

  dragEl.style.position = 'fixed';
  dragEl.style.left = `${clampedLeft}px`;
  dragEl.style.top = `${clampedTop}px`;
  dragEl.style.transform = 'none';

  if (
    id === 'console' ||
    id === 'console-window' ||
    dragEl.id === 'console-window' ||
    id === 'copy-toast' ||
    dragEl.id === 'copy-toast'
  ) {
    dragEl.style.removeProperty('width');
    dragEl.style.removeProperty('height');
    if (saved && (saved.width || saved.height)) {
      delete saved.width;
      delete saved.height;
      try {
        localStorage.setItem(WIN_BOUNDS_KEY, JSON.stringify(all));
      } catch (_) {}
    }
  } else {
    if (saved.width) {
      dragEl.style.width = `${Math.min(window.innerWidth - 20, Math.max(320, saved.width))}px`;
    }
    if (saved.height) {
      dragEl.style.height = `${Math.min(window.innerHeight - 80, Math.max(200, saved.height))}px`;
    }
  }
  if (saved.snapped) {
    dragEl.dataset.snapped = saved.snapped;
    if (saved.snapped === 'maximize') {
      dragEl.style.left = '8px';
      dragEl.style.top = '48px';
      dragEl.style.width = 'calc(100vw - 16px)';
      dragEl.style.height = 'calc(100vh - 48px - 76px)';
    } else if (saved.snapped === 'left') {
      dragEl.style.left = '8px';
      dragEl.style.top = '48px';
      dragEl.style.width = 'calc(50vw - 12px)';
      dragEl.style.height = 'calc(100vh - 48px - 76px)';
    } else if (saved.snapped === 'right') {
      dragEl.style.left = 'calc(50vw + 4px)';
      dragEl.style.top = '48px';
      dragEl.style.width = 'calc(50vw - 12px)';
      dragEl.style.height = 'calc(100vh - 48px - 76px)';
    } else {
      const geom = getSnapGeometry(saved.snapped);
      if (geom) {
        dragEl.style.left = `${geom.left}px`;
        dragEl.style.top = `${geom.top}px`;
        dragEl.style.width = `${geom.width}px`;
        dragEl.style.height = `${geom.height}px`;
      }
    }
  }
}

let isWindowRestorationComplete = true;

// A window reopened after a reload whose code still loads (a lazy chunk, the language) is not in the
// dock yet: a save meanwhile (another window opening, the page hiding) keeps its entry, so a second
// reload or a chunk that fails to load does not lose it. It leaves this list when it opens, or after
// PENDING_MS.
const PENDING_MS = 20000;
/** @type {Map<string, {entry: any, minimize: boolean, timer: any}>} */
const pendingRestore = new Map();

function holdRestore(id, entry, minimize = Boolean(entry.minimized)) {
  clearTimeout(pendingRestore.get(id)?.timer);
  const timer = setTimeout(() => pendingRestore.delete(id), PENDING_MS);
  pendingRestore.set(id, { entry, minimize, timer });
}

function dropPendingRestores() {
  pendingRestore.forEach((held) => clearTimeout(held.timer));
  pendingRestore.clear();
}

/** DockManager tells this when a window opens: a reopened one is no longer waited for, and one saved
 *  minimised goes back to the dock once its opener has finished showing it. */
export function restoredWindowOpened(id) {
  const held = pendingRestore.get(id);
  if (!held) return;
  clearTimeout(held.timer);
  pendingRestore.delete(id);
  if (!held.minimize) return;
  setTimeout(() => {
    const win = DockManager.windows[id];
    if (win && !win.closed && !win.minimized) DockManager.minimize(id);
  }, 60);
}

// Windows that show one thing come back with it: the field of the saved entry that carries it
const DATA_BOUND = { 'container-inspector': 'containerData', 'vm-console': 'vmData', 'vm-rdp': 'vmData' };

export function setWindowRestorationComplete(val = true) {
  isWindowRestorationComplete = !!val;
}

export function saveOpenWindowsState() {
  if (!isWindowRestorationComplete) return;
  if (
    state.isVmConsoleDirect ||
    (typeof window !== 'undefined' && window.location.search.includes('mode=vm-console')) ||
    (typeof document !== 'undefined' && document.body && document.body.classList.contains('vm-console-direct'))
  )
    return;
  if (isCompact()) return;
  try {
    const stateObj = {
      activeId: DockManager.activeId,
      who: ownerName(), // SET-12: the list is one person's, not the browser's
      windows: {},
    };

    if (DockManager && DockManager.windows) {
      Object.keys(DockManager.windows).forEach((id) => {
        const win = DockManager.windows[id];
        if (win && !win.closed && !win.transient) {
          stateObj.windows[id] = {
            minimized: !!win.minimized,
            open: true,
          };
          if (id === 'management') {
            const hubView = document.getElementById('management-hub-view');
            const detailContainer = document.getElementById('management-detail-container');
            const isDetailVisible =
              detailContainer &&
              detailContainer.style.display !== 'none' &&
              (!hubView || hubView.style.display === 'none');
            if (isDetailVisible) {
              const visibleCard = Array.from(document.querySelectorAll('.mgmt-detail-card')).find(
                (c) => c.style.display === 'block' || (c.style.display !== 'none' && c.style.display !== '')
              );
              if (visibleCard) {
                const activeTab = visibleCard.querySelector('.mgmt-inner-tab.active');
                stateObj.windows[id].activePane =
                  activeTab && activeTab.dataset.tabTarget ? activeTab.dataset.tabTarget : visibleCard.id;
              } else {
                stateObj.windows[id].activePane = 'hub';
              }
            } else {
              stateObj.windows[id].activePane = 'hub';
            }
          } else if (isFmWindowId(id)) {
            // every File Explorer window keeps its own folder
            const path = win.el?.dataset?.fmPath || win.el?.querySelector?.('.fm-path-input')?.value;
            if (path) stateObj.windows[id].activePath = path;
          } else if (id === 'vm-console' || id === 'vm-rdp') {
            // the virtual machine whose screen it shows (vm/console.js, vm/remote-desktop.js)
            const vmId = win.el?._vmId || win.el?.dataset?.vmId;
            if (vmId) stateObj.windows[id].vmData = { vmId, vmName: win.el._vmName || win.el.dataset?.vmName || '' };
          } else if (id === 'container-inspector') {
            const titleId = document.getElementById('ci-header-id');
            const titleName = document.getElementById('ci-header-title');
            if (titleId && titleId.textContent && titleId.textContent !== '--') {
              stateObj.windows[id].containerData = {
                cid: titleId.textContent.trim(),
                cname: titleName ? titleName.textContent.trim() : '',
              };
            }
          }
        }
      });
    }
    pendingRestore.forEach((held, id) => {
      if (!stateObj.windows[id]) stateObj.windows[id] = held.entry; // still loading
    });

    const notifPanel = document.getElementById('notif-center-panel');
    if (notifPanel && notifPanel.style.display !== 'none' && notifPanel.style.display !== '') {
      stateObj.windows['notif'] = {
        open: true,
        minimized: false,
      };
    }

    localStorage.setItem(OPEN_WINDOWS_KEY, JSON.stringify(stateObj));
  } catch (e) {
    console.warn('Failed to save open windows state', e);
  }
}

/** "fm" (the first File Explorer window) or "fm-2", "fm-3", … */
function isFmWindowId(id) {
  return id === 'fm' || /^fm-\d+$/.test(String(id));
}

/** Brings one File Explorer window back with its own folder, number and place; every window
 *  comes back, not only the first. */
function restoreFmWindow(id, entry) {
  const opts = { dockId: id, minimized: Boolean(entry.minimized), restoring: true };
  if (typeof window.openNewFileManagerWindow === 'function') {
    window.openNewFileManagerWindow(entry.activePath || null, opts);
  } else if (id === 'fm' && KNOWN_APPS['fm']?.launch) {
    KNOWN_APPS['fm'].launch(entry.activePath);
  }
}

export function restoreOpenWindowsState() {
  if (
    state.isLcdDirect ||
    (typeof window !== 'undefined' && window.location.search.includes('mode=lcd')) ||
    (typeof document !== 'undefined' && document.body && document.body.classList.contains('lcd-direct')) ||
    state.isVmConsoleDirect ||
    (typeof window !== 'undefined' && window.location.search.includes('mode=vm-console')) ||
    (typeof document !== 'undefined' && document.body && document.body.classList.contains('vm-console-direct')) ||
    isCompact()
  ) {
    isWindowRestorationComplete = true;
    return;
  }
  try {
    const raw = localStorage.getItem(OPEN_WINDOWS_KEY);
    if (!raw) return;
    const stateObj = JSON.parse(raw);
    if (!stateObj || !stateObj.windows) return;
    if (!isMine(stateObj)) {
      localStorage.removeItem(OPEN_WINDOWS_KEY); // another person's windows
      return;
    }

    const windowIds = Object.keys(stateObj.windows);
    if (windowIds.length === 0) return;

    windowIds.forEach((id) => {
      const entry = stateObj.windows[id];
      if (!entry || !entry.open) return;

      if (id === 'notif') {
        const notifPanel = document.getElementById('notif-center-panel');
        if (notifPanel && (notifPanel.style.display === 'none' || notifPanel.style.display === '')) {
          if (window.toggleNotificationCenter) {
            window.toggleNotificationCenter();
          }
        }
      } else if (id === 'management') {
        holdRestore(id, entry); // a window saved minimised is minimised once it opens
        if (KNOWN_APPS['management']?.launch) {
          KNOWN_APPS['management'].launch(entry.activePane === 'hub' ? null : entry.activePane);
        } else if (typeof window.openManagementWindow === 'function') {
          window.openManagementWindow(entry.activePane === 'hub' ? null : entry.activePane);
        }
      } else if (isFmWindowId(id)) {
        holdRestore(id, entry, false); // File Explorer minimises its own window
        restoreFmWindow(id, entry);
      } else if (id === 'console') {
        holdRestore(id, entry);
        if (KNOWN_APPS['console']?.launch) {
          KNOWN_APPS['console'].launch();
        } else {
          openConsoleWindow();
        }
      } else if (id === 'smart' || id === 'diagnostics') {
        // the diagnostics pop-up of a reading (it was saved as 'smart'): it needs its reading, so it
        // does not come back, and it never opens Drive Health in its place
      } else if (DATA_BOUND[id]) {
        // the container or machine it showed; launch loads the window's module first
        if (!entry[DATA_BOUND[id]]) return;
        holdRestore(id, entry);
        KNOWN_APPS[id]?.launch?.(entry[DATA_BOUND[id]]);
      } else if (KNOWN_APPS[id] && typeof KNOWN_APPS[id].launch === 'function') {
        holdRestore(id, entry);
        KNOWN_APPS[id].launch(entry.activePane);
      }
    });

    if (stateObj.activeId) {
      setTimeout(() => {
        const activeWin = DockManager.windows[stateObj.activeId];
        if (activeWin && activeWin.el && !activeWin.minimized) {
          const el = activeWin.el;
          const winEl =
            el.classList.contains('smart-modal-window') ||
            el.classList.contains('chassis-front-panel') ||
            el.classList.contains('os-window') ||
            el.classList.contains('file-manager-window') ||
            el.classList.contains('mgmt-app-window') ||
            el.classList.contains('container-inspector-window')
              ? el
              : el.querySelector(
                  '.smart-modal-window, .chassis-front-panel, .os-window, .file-manager-window, .mgmt-app-window, .container-inspector-window'
                ) || el;
          bringToFront(winEl);
          DockManager.activeId = stateObj.activeId;
          DockManager.render();
        }
      }, 120);
    }
  } catch (e) {
    console.warn('Failed to restore open windows', e);
  } finally {
    isWindowRestorationComplete = true;
    setTimeout(() => {
      saveOpenWindowsState();
    }, 200);
  }
}

/** The list as it was last stored, or null. */
function storedWindows() {
  try {
    return JSON.parse(localStorage.getItem(OPEN_WINDOWS_KEY) || 'null');
  } catch {
    return null;
  }
}

// SET-12: signing out closes every window; a session that ran out leaves them open behind the
// sign-in page, so the next person's sign-in closes what is not theirs
KibotoEventBus.on?.('auth:logout', () => {
  dropPendingRestores();
  forgetWindows(DockManager, OPEN_WINDOWS_KEY);
});
KibotoEventBus.on?.('session:user', (user) => {
  if (!user || isMine(storedWindows())) return;
  dropPendingRestores();
  forgetWindows(DockManager, OPEN_WINDOWS_KEY);
});
