/**
 * Kiboto Dock & Window Manager
 * Handles floating modal registration, minimize/restore, dragging, and z-index depth stacking.
 *
 * This module starts the dock (initDockSystem) and registers the window globals; the pieces
 * live in ./dock/ (ARC-5) and are re-exported here under the same names.
 */

import { onManagementDom } from '../management-dom.js';
import { state } from '../state.js';
import { t } from '../i18n.js';
import { KibotoEventBus } from '../event-bus.js';
import { _isConsoleMaximized, toggleConsoleMaximize } from './dock/console-window.js';
import { initDraggableDesktopIcons } from './dock/desktop-icons.js';
import { DockManager } from './dock/dock-manager.js';
import {
  applyDockSettings,
  applySavedDockSettings,
  getDockSettings,
  initDockSettingsControls,
  initParabolicDockMagnification,
} from './dock/dock-settings.js';
import {
  DOCK_PINNED_KEY,
  isEventChecked,
  markEventChecked,
  renderNotificationCenter,
  resetCheckedEventsState,
  updateNotificationBadge,
} from './dock/notifications.js';
import {
  getCurrentWorkspace,
  initWindowKeyboardShortcuts,
  initWorkspaceSwitcher,
  switchWorkspace,
} from './dock/shortcuts.js';
import { initStackedViewToggle } from './dock/stacked-view.js';
import { KNOWN_APPS } from './dock/apps.js';
import { updateStubTitlesOnLangChange } from './dock/minimized-stubs.js';
import { getActiveWindowElement, restoreWindowSnap } from './dock/snap.js';
import { initTopbarUserPill } from './dock/user-pill.js';
import { bringToFront, makeDraggable } from './dock/window-drag.js';
import {
  clearMobileInlineBounds,
  loadSavedWindowBounds,
  restoreOpenWindowsState,
  saveOpenWindowsState,
  saveWindowBounds,
  setWindowRestorationComplete,
} from './dock/window-state.js';
export { KNOWN_APPS, prefetchKnownApp, showDockItemContextMenu, toggleFmWindowSwitcher } from './dock/apps.js';
export { openConsoleWindow, toggleConsoleMaximize } from './dock/console-window.js';
export { initDraggableDesktopIcons } from './dock/desktop-icons.js';
export { DockManager } from './dock/dock-manager.js';
export {
  applyDockSettings,
  getDockSettings,
  initDockSettingsControls,
  initParabolicDockMagnification,
} from './dock/dock-settings.js';
export { initDesktopLasso } from './dock/lasso.js';
export {
  CHECKED_EVENTS_KEY,
  DOCK_PINNED_KEY,
  getEventKey,
  isEventChecked,
  markEventChecked,
  renderNotificationCenter,
  resetCheckedEventsState,
  saveCheckedEvents,
  showDockToast,
} from './dock/notifications.js';
export {
  WORKSPACES,
  getCurrentWorkspace,
  initWindowKeyboardShortcuts,
  initWorkspaceSwitcher,
  switchWorkspace,
} from './dock/shortcuts.js';
export function initSnapAssistFlyout() {
  return import('./dock/snap-assist.js').then((m) => m.initSnapAssistFlyout());
}
export {
  DOCK_MARGIN,
  NAVBAR_OFFSET,
  applyWindowSnap,
  evaluateSnapZone,
  getActiveWindowElement,
  getSnapGeometry,
  getWorkspaceInsets,
  resolveCanonicalWindowId,
  restoreWindowSnap,
  toggleWindowMaximize,
} from './dock/snap.js';
export { initTopbarUserPill, toggleUserProfileFlyout } from './dock/user-pill.js';
export {
  DESKTOP_WINDOW_SELECTOR,
  activeWindowZIndex,
  applyDeterministicZIndex,
  bringToFront,
  handleWindowActivation,
  makeDraggable,
  makeResizable,
  syncActiveWindowZIndex,
} from './dock/window-drag.js';
export {
  OPEN_WINDOWS_KEY,
  applySavedBounds,
  clearMobileInlineBounds,
  loadSavedWindowBounds,
  restoreOpenWindowsState,
  restoreWindowsAfterWiden,
  saveOpenWindowsState,
  saveWindowBounds,
  setWindowRestorationComplete,
} from './dock/window-state.js';

try {
  localStorage.removeItem('kiboto_last_read_event_ts');
} catch {}

Object.assign(window, { DockManager, bringToFront });

export function initDockSystem() {
  if (
    state.isLcdDirect ||
    (typeof window !== 'undefined' && window.location.search.includes('mode=lcd')) ||
    (document.body && document.body.classList.contains('lcd-direct'))
  )
    return;
  (window.requestIdleCallback || ((fn) => setTimeout(fn, 1500)))(() => initSnapAssistFlyout().catch(() => {}));
  initTopbarUserPill();
  applySavedDockSettings(); // the dock's size and place from the first paint, not once Mission Control loads
  onManagementDom(initDockSettingsControls, 'mgmt-sec-wallpaper'); // dock settings are in Mission Control (FE-04)
  initWindowKeyboardShortcuts();
  const consoleModal = document.getElementById('console-window');
  const consoleHeader = document.querySelector('#console-window .chassis-panel-header');
  if (consoleModal) makeDraggable(consoleModal, consoleHeader, 'console');

  // a pinned Front screen is the app (front-screen-app.js), registered when it opens like other apps
  const consoleOverlay = document.getElementById('console-modal-overlay');
  const scheduleClamp = () => {
    if (document.querySelector('.os-window, #management-window, .smart-modal-window')) {
      import('./dock/clamp-windows.js').then((m) => m.clampAllWindowsIntoView()).catch(() => {});
    }
  };
  window.addEventListener('resize', scheduleClamp);
  KibotoEventBus.on?.('dock:geometry-changed', scheduleClamp);
  // the apps the person pinned, from their account, after the dock was drawn
  KibotoEventBus.on('desktop-prefs:applied', (d) => {
    if ((d?.keys || []).includes(DOCK_PINNED_KEY)) DockManager.render();
  });

  const bindTap = (id, fn) => {
    const btn = document.getElementById(id);
    if (!btn) return;
    const h = (e) => {
      if (e?.type === 'touchend') {
        e.preventDefault();
        e.stopPropagation();
      }
      fn(e);
    };
    btn.addEventListener('click', h);
    btn.addEventListener('touchend', h);
  };
  bindTap('console-min', () => DockManager.minimize('console'));
  bindTap('console-max', toggleConsoleMaximize);
  bindTap('console-close', () => DockManager.closeWindow('console'));

  window.addEventListener('resize', () => {
    const m = document.getElementById('console-window');
    if (m?.dataset.maximized === 'true' && _isConsoleMaximized) {
      const scale = Math.max(
        1,
        Math.min(Math.max(320, window.innerWidth - 64) / 712, Math.max(200, window.innerHeight - 150) / 270)
      );
      m.style.transform = `translate(-50%, -50%) scale(${scale.toFixed(3)})`;
    }
  });

  initDraggableDesktopIcons();

  // the reading window is made draggable when modals.js puts it in the page (budgetmv2)

  const fbModal = document.querySelector('#folder-browser-modal .smart-modal-window');
  const fbHeader = document.querySelector('#folder-browser-modal .smart-modal-header');
  if (fbModal) makeDraggable(fbModal, fbHeader, 'folder-browser');

  const copyToast = document.getElementById('copy-toast');
  const copyToastHeader = document.querySelector('#copy-toast .smart-modal-header');
  if (copyToast) makeDraggable(copyToast, copyToastHeader, 'copy-toast');

  let toastContainer = document.getElementById('global-toast-container');
  if (!toastContainer) {
    toastContainer = document.createElement('div');
    toastContainer.id = 'global-toast-container';
    toastContainer.style.cssText =
      'position:fixed;bottom:84px;left:50%;transform:translateX(-50%);z-index:var(--z-toast, 200000);display:flex;flex-direction:column;align-items:center;gap:8px;pointer-events:none;';
    document.body.appendChild(toastContainer);
  }

  // the Notification Center is a sheet along the right edge (dock/notifications.js places it)

  const crModal = document.getElementById('cloud-remote-window');
  const crHeader = document.getElementById('cloud-remote-window-header');
  if (crModal && crHeader) {
    makeDraggable(crModal, crHeader, 'cloud-remote');
  }

  // Stacked view (mobile mode): on by itself on narrow screens, a top-bar button where it helps
  const purgeAllMobileWindows = () => {
    document
      .querySelectorAll(
        '.os-window, .file-manager-window, #management-window, .management-window, .smart-modal-window, #console-window, .chassis-front-panel, #container-inspector-window, #stack-inspector-window, #app-deploy-modal-window, #notif-center-panel'
      )
      .forEach(clearMobileInlineBounds);
  };
  const isMobileInitial = initStackedViewToggle({
    onEnter: purgeAllMobileWindows,
    // Back to desktop windows: the resize handlers put each window where it was saved.
    onLeave: () => window.dispatchEvent(new Event('resize')),
  });
  if (isMobileInitial) {
    purgeAllMobileWindows();
    // On mobile load, start with a clean mobile desktop by minimizing the heavy console window
    if (consoleOverlay) {
      DockManager.minimize('console');
    }
  }

  // Keyboard navigation for OS dock
  const dock = document.getElementById('os-dock');
  if (dock) {
    dock.setAttribute('role', 'toolbar');
    dock.setAttribute('aria-label', t('dock.label', 'Dock: open apps'));
    dock.setAttribute('data-i18n-aria-label', 'dock.label'); // set before the language file loads: translated with the page
    dock.addEventListener('keydown', (e) => {
      const items = Array.from(dock.querySelectorAll('.dock-item'));
      const activeIdx = items.indexOf(/** @type {HTMLElement} */ (document.activeElement));
      if (activeIdx === -1) return;

      if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
        e.preventDefault();
        const next = items[(activeIdx + 1) % items.length];
        if (next) {
          items[activeIdx].setAttribute('tabindex', '-1');
          next.setAttribute('tabindex', '0');
          next.focus();
        }
      } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
        e.preventDefault();
        const prev = items[(activeIdx - 1 + items.length) % items.length];
        if (prev) {
          items[activeIdx].setAttribute('tabindex', '-1');
          prev.setAttribute('tabindex', '0');
          prev.focus();
        }
      }
    });
  }

  // Update dock window titles on language change (preserving customTitle on stubs & live windows)
  window.addEventListener('kiboto:lang-changed', () => {
    if (DockManager.windows['console'] && !DockManager.windows['console'].customTitle) {
      DockManager.windows['console'].title = t('front.title', 'Front Panel');
    }
    if (DockManager.windows['management'] && !DockManager.windows['management'].customTitle) {
      DockManager.windows['management'].title = t('dock.management', 'Settings');
    }
    updateStubTitlesOnLangChange(DockManager.windows, KNOWN_APPS);
    DockManager.render();
  });

  // Always render the dock and update notification badge on startup
  DockManager.render();
  updateNotificationBadge();
}

Object.assign(window, {
  renderNotificationCenter,
  resetCheckedEventsState,
  markEventChecked,
  isEventChecked,
  saveWindowBounds,
  loadSavedWindowBounds,
  saveOpenWindowsState,
  restoreOpenWindowsState,
  setWindowRestorationComplete,
  applyDockSettings,
  initDockSettingsControls,
  getDockSettings,
  initParabolicDockMagnification,
  getActiveWindowElement,
  restoreWindowSnap,
  getCurrentWorkspace,
  switchWorkspace,
  initWorkspaceSwitcher,
});

if (typeof window !== 'undefined') {
  window.addEventListener('beforeunload', () => {
    saveOpenWindowsState();
  });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') {
      saveOpenWindowsState();
    }
  });
}
