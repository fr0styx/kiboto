// DockManager: the dock's items, pinned apps and window registry.
// Part of dock.js, split out by ARC-5.

import { eventView } from '../../event-view.js';
import { KibotoEventBus } from '../../event-bus.js';
import { escapeHtml } from '../../utils.js';
import { state } from '../../state.js';
import { t } from '../../i18n.js';
import { formatTime } from '../../format.js';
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
import { applySavedBounds, restoredWindowOpened, saveOpenWindowsState } from './window-state.js';
import { syncDesktopTabOrder } from './desktop-tab-order.js';
import { prefetchWindow } from '../../lazy-windows.js';
import { startDockButton } from '../start/start-button.js';
import { readBootDockHints } from '../../boot-hints.js';

let _saveQueued = false;
let _saveIdle = 0;
let _saveTimer = 0;
let _flushBound = false;
let _renderedWithBootHints = false;

function flushSaveOpenWindowsState() {
  if (!_saveQueued) return;
  _saveQueued = false;
  if (_saveIdle && typeof window !== 'undefined' && window.cancelIdleCallback) {
    window.cancelIdleCallback(_saveIdle);
  }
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

export const DockManager = {
  windows: {},
  activeId: null,

  /** The pins as stored (an older id stays as it was saved: an older Kiboto reads them too). */
  storedPins() {
    try {
      const raw = localStorage.getItem(DOCK_PINNED_KEY);
      if (raw) {
        const list = JSON.parse(raw);
        if (Array.isArray(list)) return list;
      }
    } catch (e) {
      console.warn('Failed to load pinned apps', e);
    }
    return [];
  },

  /** The pinned apps by their app ids (a pin saved as 'smart' is Drive Health), each once. */
  getPinnedApps() {
    return [...new Set(this.storedPins().map((id) => canonicalAppId(id)))];
  },

  isPinned(id) {
    if (!id || id === 'home' || id === 'notif') return false;
    return this.getPinnedApps().includes(canonicalAppId(id));
  },

  pinApp(rawId) {
    if (!rawId || rawId === 'home' || rawId === 'notif') return;
    const id = canonicalAppId(rawId);
    if (!this.getPinnedApps().includes(id)) {
      const list = this.storedPins();
      list.push(id);
      localStorage.setItem(DOCK_PINNED_KEY, JSON.stringify(list));
      KibotoEventBus.emit('desktop-prefs:changed');
      this.render();
      const appName = KNOWN_APPS[id]?.getTitle ? KNOWN_APPS[id].getTitle() : this.windows[id]?.title || '';
      const toastMsg = appName
        ? `${appName}: ${t('dock.pinned_toast', 'Pinned to Dock')}`
        : t('dock.pinned_toast', 'Pinned to Dock');
      showDockToast(toastMsg, id);
    }
  },

  unpinApp(rawId) {
    if (!rawId) return;
    const id = canonicalAppId(rawId);
    if (this.getPinnedApps().includes(id)) {
      // every stored form of it goes ('smart' and 'drive-health')
      const list = this.storedPins().filter((item) => canonicalAppId(item) !== id);
      localStorage.setItem(DOCK_PINNED_KEY, JSON.stringify(list));
      KibotoEventBus.emit('desktop-prefs:changed');
      if (this.windows[id] && this.windows[id].closed) {
        delete this.windows[id];
      }
      this.render();
      const appName = KNOWN_APPS[id]?.getTitle ? KNOWN_APPS[id].getTitle() : this.windows[id]?.title || '';
      const toastMsg = appName
        ? `${appName}: ${t('dock.unpinned_toast', 'Unpinned from Dock')}`
        : t('dock.unpinned_toast', 'Unpinned from Dock');
      showDockToast(toastMsg, id);
    }
  },

  togglePin(id) {
    if (this.isPinned(id)) {
      this.unpinApp(id);
    } else {
      this.pinApp(id);
    }
  },

  close(id) {
    this.closeWindow(id);
  },

  closeWindow(id) {
    if (typeof this.windows[id]?.onClose === 'function') {
      this.windows[id].onClose(); // a pop-up parked in the dock closes through its own close button
      return;
    }
    if (id === 'fm' || (id && (id.startsWith('fm-') || id.startsWith('file-manager-window')))) {
      // one File Explorer window closes, through its own close button; "Close all" is its own entry
      const closeBtn = this.windows[id]?.el?.querySelector('.close-btn');
      if (closeBtn) {
        closeBtn.click();
        return;
      }
      if (id === 'fm' && typeof window.closeAllFileManagerWindows === 'function') {
        window.closeAllFileManagerWindows();
        return;
      }
    } else if (id === 'management') {
      const mgmtClose = document.getElementById('management-close');
      if (mgmtClose) {
        mgmtClose.click();
        return;
      }
    } else if (id === 'console') {
      const consoleOverlay = document.getElementById('console-modal-overlay');
      const consoleModal = document.getElementById('console-window');
      if (consoleOverlay) {
        consoleOverlay.classList.remove('open');
        consoleOverlay.style.setProperty('display', 'none', 'important');
      }
      if (consoleModal) {
        consoleModal.classList.add('window-minimized');
        consoleModal.style.setProperty('display', 'none', 'important');
      }
      this.unregister('console');
      return;
    } else if (id === 'diagnostics') {
      const smartClose = document.getElementById('smart-modal-close');
      if (smartClose) {
        smartClose.click();
        return;
      }
    } else if (id === 'container-inspector') {
      const ciClose = document.getElementById('ci-close-btn');
      if (ciClose) {
        ciClose.click();
        return;
      }
    } else if (id === 'app-deploy') {
      const deployClose = document.getElementById('adm-close-btn');
      if (deployClose) {
        deployClose.click();
        return;
      }
    } else if (id === 'cloud-remote') {
      const crClose = document.getElementById('modal-remote-close-btn');
      if (crClose) {
        crClose.click();
        return;
      }
    } else if (id === 'vm-console') {
      const cw = document.getElementById('vm-console-window');
      if (cw) {
        cw.classList.add('window-minimized');
        cw.classList.remove('open');
        cw.style.setProperty('display', 'none', 'important');
      }
    } else if (id === 'containers' || id === 'containers-manager') {
      const cWin = document.getElementById('containers-manager-window');
      if (cWin) {
        cWin.classList.add('window-minimized');
        cWin.classList.remove('open');
        cWin.style.setProperty('display', 'none', 'important');
      }
    } else if (id === 'vm' || id === 'vm-manager') {
      const vmWin = document.getElementById('vm-manager-window');
      if (vmWin) {
        vmWin.classList.add('window-minimized');
        vmWin.classList.remove('open');
        vmWin.style.setProperty('display', 'none', 'important');
      }
    }

    if (this.windows[id] && this.windows[id].el) {
      const el = this.windows[id].el;
      el.classList.add('window-minimized');
      el.classList.remove('open');
      el.style.setProperty('display', 'none', 'important');
      const innerWin = el.querySelector(
        '.smart-modal-window, .chassis-front-panel, .os-window, .mgmt-app-window, .file-manager-window'
      );
      if (innerWin) {
        innerWin.classList.add('window-minimized');
        innerWin.style.setProperty('display', 'none', 'important');
      }
    }

    this.unregister(id);
  },

  register(id, el, icon, title, initialMinimized = false) {
    if (!this.windows[id]) {
      this.windows[id] = { el, icon, title, minimized: initialMinimized, closed: initialMinimized };
    } else {
      this.windows[id].el = el;
      if (icon) this.windows[id].icon = icon;
      if (title) this.windows[id].title = title;
      this.windows[id].closed = initialMinimized;
    }
    const innerWin = el.querySelector(
      '.smart-modal-window, .chassis-front-panel, .os-window, .mgmt-app-window, .file-manager-window'
    );
    if (!initialMinimized) {
      this.windows[id].minimized = false;
      this.windows[id].closed = false;
      el.classList.remove('window-minimized');
      el.classList.add('open');
      el.style.removeProperty('display');
      if (
        el.classList.contains('smart-modal-backdrop') ||
        el.classList.contains('os-window') ||
        el.classList.contains('file-manager-window')
      ) {
        el.style.setProperty('display', 'flex');
      }
      if (innerWin) {
        innerWin.classList.remove('window-minimized');
        innerWin.style.removeProperty('display');
      }
    } else {
      this.windows[id].minimized = true;
      this.windows[id].closed = true;
      el.classList.add('window-minimized');
      el.classList.remove('open');
      el.style.setProperty('display', 'none', 'important');
      if (innerWin) {
        innerWin.classList.add('window-minimized');
        innerWin.style.setProperty('display', 'none', 'important');
      }
    }
    this.render();
    if (!initialMinimized) {
      restoredWindowOpened(id);
      scheduleSaveOpenWindowsState();
    }
  },

  /** A window bound to what a reload does not keep (a dialog's form, an install under way): it is
   *  not saved with the open windows, so it does not come back empty after a reload. */
  forgetOnReload(id) {
    if (!this.windows[id]) return;
    this.windows[id].transient = true;
    scheduleSaveOpenWindowsState();
  },

  unregister(id) {
    if (this.windows[id]) {
      const winObj = this.windows[id];
      if (winObj.el) {
        winObj.el.classList.add('window-minimized');
        winObj.el.classList.remove('open');
        winObj.el.style.setProperty('display', 'none', 'important');
        const innerWin = winObj.el.querySelector(
          '.smart-modal-window, .chassis-front-panel, .os-window, .mgmt-app-window, .file-manager-window'
        );
        if (innerWin) {
          innerWin.classList.add('window-minimized');
          innerWin.style.setProperty('display', 'none', 'important');
        }
      }
      if (this.isPinned(id)) {
        winObj.minimized = true;
        winObj.closed = true;
      } else {
        delete this.windows[id];
      }
      if (this.activeId === id) this.activeId = null;
      this.render();
      scheduleSaveOpenWindowsState();
    }
  },

  minimize(id) {
    if (this.windows[id]) {
      this.windows[id].minimized = true;
      this.windows[id].el.classList.add('window-minimized');
      this.windows[id].el.classList.remove('open');
      this.windows[id].el.style.setProperty('display', 'none', 'important');
      const innerWin = this.windows[id].el.querySelector(
        '.smart-modal-window, .chassis-front-panel, .os-window, .mgmt-app-window'
      );
      if (innerWin) {
        innerWin.classList.add('window-minimized');
        innerWin.style.setProperty('display', 'none', 'important');
      }
      this.render();
      scheduleSaveOpenWindowsState();
    }
  },

  restore(id) {
    if (this.windows[id]) {
      this.windows[id].minimized = false;
      this.windows[id].closed = false;
      this.windows[id].el.classList.remove('window-minimized');
      this.windows[id].el.classList.add('open');
      this.windows[id].el.style.removeProperty('display');

      const el = this.windows[id].el;

      if (
        el.classList.contains('os-window') ||
        el.classList.contains('file-manager-window') ||
        el.classList.contains('smart-modal-backdrop')
      ) {
        el.style.setProperty('display', 'flex', 'important');
      }

      const winEl =
        el.classList.contains('smart-modal-window') ||
        el.classList.contains('chassis-front-panel') ||
        el.classList.contains('os-window') ||
        el.classList.contains('file-manager-window') ||
        el.classList.contains('mgmt-app-window')
          ? el
          : el.querySelector(
              '.smart-modal-window, .chassis-front-panel, .os-window, .file-manager-window, .mgmt-app-window'
            ) || el;
      if (winEl) {
        winEl.classList.remove('window-minimized');
        // a window inside an overlay shows again by its own sheet; a window that is its own dock entry
        // keeps the display set above: apps whose sheet hides them until opened (Front panel,
        // Activity, Jobs, My apps, Notification settings) stayed hidden when it was taken off here
        if (winEl !== el) winEl.style.removeProperty('display');
        bringToFront(winEl);
        applySavedBounds(winEl, id);
      }
      if (id === 'console' && window.updateLcdPages && state.latestStats) {
        window.updateLcdPages(state.latestStats);
      }
      this.render();
      restoredWindowOpened(id);
      scheduleSaveOpenWindowsState();
    }
  },

  /** Restores a window if it is minimised and brings it to the front. */
  focusWindow(id) {
    const win = this.windows[id];
    if (!win) return;
    if (win.minimized || win.closed) {
      this.restore(id);
      return;
    }
    const el = win.el;
    const winEl = el?.classList?.contains('file-manager-window')
      ? el
      : el?.querySelector?.('.file-manager-window') || el;
    if (winEl) bringToFront(winEl);
    this.activeId = id;
    this.render();
  },

  toggle(id) {
    if (this.windows[id]) {
      if (this.windows[id].minimized) {
        this.restore(id);
      } else {
        const el = this.windows[id].el;
        const winEl =
          el.classList.contains('smart-modal-window') ||
          el.classList.contains('chassis-front-panel') ||
          el.classList.contains('os-window') ||
          el.classList.contains('file-manager-window') ||
          el.classList.contains('mgmt-app-window')
            ? el
            : el.querySelector(
                '.smart-modal-window, .chassis-front-panel, .os-window, .file-manager-window, .mgmt-app-window'
              ) || el;
        if (winEl) {
          bringToFront(winEl);
        }
      }
    }
  },

  /** Home: hide every open window, or bring them back when none shows. Closed windows (a pinned app,
   *  a pop-up set up ahead of use) stay closed. The Home button and its desktop preview both use it. */
  toggleDesktop() {
    const winIds = Object.keys(this.windows).filter((id) => !this.windows[id].closed);
    const anyOpen = winIds.some((id) => !this.windows[id].minimized);
    winIds.forEach((id) => (anyOpen ? this.minimize(id) : this.restore(id)));
  },

  /** The File Explorer window used last (each window stamps `lastUsed` when it is used): a click
   *  on the dock icon brings that one forward. */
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

  setActiveId(id) {
    this.activeId = id;
    const dock = document.getElementById('os-dock');
    if (!dock) return;
    const isFm =
      id === 'fm' || (typeof id === 'string' && (id.startsWith('fm-') || id.startsWith('file-manager-window')));
    dock.querySelectorAll('.dock-item').forEach((item) => {
      const winId = item.dataset.windowId;
      if (!winId) return;
      const isActive = winId === id || (isFm && winId === 'fm');
      item.classList.toggle('active-window', isActive);
      const dot = item.querySelector('.dock-indicator-dot');
      if (dot) dot.classList.toggle('active-dot', isActive);
    });
  },

  render() {
    if (document.body?.classList?.contains('phone-shell')) return;
    syncDesktopTabOrder(this.windows);
    const dockContainer = document.getElementById('os-dock-container');
    const dock = document.getElementById('os-dock');
    if (!dock || !dockContainer) return;

    dock.classList.add('active');
    // replaceChildren below takes every button out of the page for a moment, which drops keyboard focus
    // to the page; the button that had it gets it back after the redraw
    const before = Array.from(dock.querySelectorAll('.dock-item'));
    const had = before.find((b) => b === document.activeElement || b.contains(document.activeElement)) || null;
    const hadAt = had ? before.indexOf(had) : -1;
    const hadWindow = had ? had.getAttribute('data-window-id') : null;
    const frag = document.createDocumentFragment();

    let hoverTimeout = null;

    function ensureDockTooltip() {
      let tooltip = document.getElementById('dock-hover-tooltip');
      if (!tooltip) {
        tooltip = document.createElement('div');
        tooltip.id = 'dock-hover-tooltip';
        tooltip.className = 'dock-hover-tooltip';
        tooltip.innerHTML = `
          <div class="dock-tooltip-header">
            <div class="dock-tooltip-title">
              <svg class="ic ic-sm" id="dock-tooltip-icon"><use href="#i-chip"/></svg>
              <span id="dock-tooltip-text">${t('dock.window', 'Window')}</span>
            </div>
            <div class="dock-tooltip-actions">
              <span class="dock-tooltip-status" id="dock-tooltip-badge">${escapeHtml(t('dock.badge_active', 'Active'))}</span>
              <button type="button" class="dock-tooltip-close-btn" id="dock-tooltip-close-btn" title="${t('dock.close_window', 'Close Window')}" data-i18n-title="dock.close_window" aria-label="${t('dock.close_window', 'Close Window')}" data-i18n-aria-label="dock.close_window">✕</button>
            </div>
          </div>
          <div class="dock-tooltip-preview" id="dock-tooltip-preview-content"></div>
        `;
        document.body.appendChild(tooltip);

        tooltip.addEventListener('mouseenter', () => clearTimeout(hoverTimeout));
        tooltip.addEventListener('mouseleave', () => hideDockTooltip());
      }
      return tooltip;
    }

    const APP_DESCRIPTIONS = {
      fm: () => t('dock.desc_fm', 'Your files and the shared folders'),
      containers: () => t('dock.desc_containers', 'Docker Containers & Compose Stacks'),
      vm: () => t('dock.desc_vm', 'KVM Virtual Machine Management'),
      management: () => t('dock.desc_mgmt', 'Settings for the whole server'),
      console: () => t('dock.desc_console', 'Kiboto Appliance LCD Display'),
      'drive-health': () => t('dock.desc_smart', 'S.M.A.R.T. Health & Diagnostics'),
      'cloud-remote': () => t('dock.desc_remotes', 'Cloud Storage & Remote Mounts'),
      kib: () => t('dock.desc_kib', 'AI Knowledge & Visual Search'),
      'app-deploy': () => 'App Deployment & Compose Stacks',
    };

    function resolveAppWindow(id) {
      const lastFm = id === 'fm' ? DockManager.lastUsedFmId() : null;
      if (lastFm && DockManager.windows[lastFm]?.el) return DockManager.windows[lastFm].el;
      if (DockManager.windows[id]?.el) {
        return DockManager.windows[id].el;
      }
      if (id === 'management') {
        return document.getElementById('management-window') || document.querySelector('.management-window');
      }
      if (id === 'containers') {
        return (
          document.getElementById('containers-manager-window') || document.querySelector('.containers-manager-window')
        );
      }
      if (id === 'vm') {
        return document.getElementById('vm-manager-window') || document.querySelector('.vm-manager-window');
      }
      if (id === 'fm') {
        return (
          document.querySelector('.file-manager-window.active-window') ||
          document.getElementById('file-manager-window') ||
          document.querySelector('.file-manager-window')
        );
      }
      if (id === 'console') {
        return document.getElementById('screen-window') || document.getElementById('screen');
      }
      if (id === 'diagnostics') {
        return document.querySelector('#smart-modal-overlay .smart-modal-window');
      }
      if (id === 'cloud-remote') {
        return document.getElementById('cloud-remote-window');
      }
      if (id === 'app-deploy') {
        return document.getElementById('app-deploy-modal-window');
      }
      return document.getElementById(id) || document.getElementById(`${id}-window`);
    }

    function isAppWindowRunning(id, winEl) {
      if (DockManager.windows[id]) {
        return !DockManager.windows[id].closed;
      }
      if (id === 'fm') {
        const isFmAppId = (wId) =>
          wId === 'fm' || (typeof wId === 'string' && (wId.startsWith('fm-') || wId.startsWith('file-manager-window')));
        return Object.entries(DockManager.windows).some(([k, v]) => isFmAppId(k) && !v.closed);
      }
      if (winEl) {
        const overlay =
          winEl.closest?.(
            '.os-modal-overlay, .smart-modal-overlay, #console-modal-overlay, #management-modal-overlay'
          ) || winEl;
        return overlay.style.display !== 'none' || overlay.classList.contains('open');
      }
      return false;
    }

    function generatePreviewForWindow(id, isRunning = true, isMinimized = false, title = '', icon = '') {
      if (id === 'home') {
        const container = document.createElement('div');
        container.className = 'dock-preview-desktop-home';
        const bgUrl = document.documentElement.style.getPropertyValue('--wallpaper-image') || '';
        if (bgUrl && bgUrl !== 'none') {
          container.style.backgroundImage = bgUrl;
        } else {
          container.style.background =
            'radial-gradient(ellipse at 50% 40%, var(--role-n1, #1a2629) 0%, var(--role-desktop, #0b1416) 100%)';
        }
        const winIds = Object.keys(DockManager.windows);
        const activeWins = winIds.filter((k) => !DockManager.windows[k].closed && !DockManager.windows[k].minimized);
        const countStr = t('dock.active_windows', '{count, plural, one {# active window} other {# active windows}}', {
          count: activeWins.length,
        });
        container.innerHTML = `
          <div class="dock-desktop-home-card">
            <span class="dkp-e18">🖥️</span>
            <strong>${escapeHtml(t('dock.desktop_workspace', 'Desktop Workspace'))}</strong>
            <span>${escapeHtml(countStr)}</span>
          </div>
          <div class="dock-preview-hover-overlay">
            <div class="dock-preview-action-chip">
              <span>↩ ${escapeHtml(t('dock.click_to_focus', 'Click to Bring to Front'))}</span>
            </div>
          </div>
        `;
        container.addEventListener('click', (e) => {
          e.stopPropagation();
          hideDockTooltip();
          DockManager.toggleDesktop();
        });
        return container;
      }

      if (id === 'notif') {
        const container = document.createElement('div');
        container.className = 'dock-preview-notif-feed';
        container.addEventListener('click', (e) => {
          e.stopPropagation();
          hideDockTooltip();
          if (window.toggleNotificationCenter) window.toggleNotificationCenter();
        });

        const events = bellEvents(); // what asks for attention, as in the bell itself (SET-13)

        if (events.length === 0) {
          container.innerHTML = `
            <div class="dkp-empty">
              <span class="dkp-empty-icon">🔔</span>
              <strong class="dkp-strong-xs">${escapeHtml(t('dock.notifications', 'Notifications'))}</strong>
              <span class="dkp-muted-xs">${escapeHtml(t('dock.no_alerts', 'No recent notifications'))}</span>
            </div>
          `;
          return container;
        }

        const itemsHtml = events
          .slice(0, 2)
          .map((ev) => {
            const view = eventView(ev);
            const nIcon = view.icon;
            const col = view.color;
            const timeStr = formatTime(view.when, undefined, '');
            return `
            <div class="dock-notif-feed-item">
              <span class="dkp-ico">${nIcon}</span>
              <div class="dkp-body">
                <div class="dkp-row">
                  <strong class="dock-notif-feed-item-title" style="color:${col};">${escapeHtml(view.title || t('dock.alert_untitled', 'Alert'))}</strong>
                  <span class="dkp-time">${timeStr}</span>
                </div>
                <div class="dock-notif-feed-item-msg">${escapeHtml(view.message || '')}</div>
              </div>
            </div>
          `;
          })
          .join('');

        container.innerHTML = `
          <div class="dkp-head">
            <span class="dkp-head-title">${escapeHtml(t('dock.recent_alerts', 'Recent alerts'))}</span>
            <span class="dkp-head-count">${escapeHtml(t('dock.alerts_total', '{count, plural, one {# in all} other {# in all}}', { count: events.length }))}</span>
          </div>
          <div class="dkp-list">
            ${itemsHtml}
          </div>
          <div class="dock-preview-hover-overlay">
            <div class="dock-preview-action-chip">
              <span>🔔 ${escapeHtml(t('dock.open_alerts', 'Open the notifications'))}</span>
            </div>
          </div>
        `;
        return container;
      }

      if (id === 'copy') {
        const container = document.createElement('div');
        container.className = 'dock-preview-summary';
        const status = escapeHtml(
          document.getElementById('copy-toast-status')?.textContent || t('dock.copy_default', 'Copying')
        );
        const pct = escapeHtml(document.getElementById('copy-toast-pct')?.textContent || '0%');
        const file = escapeHtml(
          document.getElementById('copy-toast-file')?.textContent || t('dock.copy_preparing', 'Preparing…')
        );
        container.innerHTML = `
          <div class="dkp-row-xs">
            <strong class="dkp-strong">${status}</strong>
            <strong class="dkp-ok">${pct}</strong>
          </div>
          <div class="dkp-bar">
            <div class="dkp-bar-fill" style="width:${pct};"></div>
          </div>
          <div class="dkp-file">${file}</div>
        `;
        return container;
      }

      // Check running status
      const winEl = resolveAppWindow(id);
      const appRunning = isRunning || isAppWindowRunning(id, winEl);

      if (appRunning && winEl) {
        const winCard =
          winEl.querySelector(
            '.smart-modal-window, .os-window, .management-window, .containers-manager-window, .vm-manager-window, .file-manager-window, #screen'
          ) || winEl;

        let origW = parseInt(winCard.style?.width, 10) || winCard.offsetWidth;
        let origH = parseInt(winCard.style?.height, 10) || winCard.offsetHeight;

        if (!origW || origW < 300) {
          if (id === 'management') origW = 1080;
          else if (id === 'containers') origW = 1040;
          else if (id === 'vm') origW = 960;
          else if (id === 'fm') origW = 920;
          else if (id === 'console') origW = 640;
          else if (id === 'smart') origW = 760;
          else origW = 960;
        }
        if (!origH || origH < 200) {
          if (id === 'management') origH = 680;
          else if (id === 'containers') origH = 660;
          else if (id === 'vm') origH = 600;
          else if (id === 'fm') origH = 580;
          else if (id === 'console') origH = 172;
          else if (id === 'smart') origH = 520;
          else origH = 600;
        }

        const clone = winCard.cloneNode(true);
        clone.removeAttribute('id');
        clone.querySelectorAll('[id]').forEach((el) => el.removeAttribute('id'));
        clone.querySelectorAll('[name]').forEach((el) => el.removeAttribute('name'));
        clone.classList.remove('window-minimized', 'window-dragging', 'hidden');
        clone.classList.add('dock-cloned-preview-win');
        clone.style.setProperty('display', 'flex', 'important');
        clone.style.setProperty('visibility', 'visible', 'important');
        clone.style.setProperty('opacity', '1', 'important');
        clone.style.setProperty('transform', 'none', 'important');
        clone.style.setProperty('position', 'relative', 'important');
        clone.style.setProperty('top', '0px', 'important');
        clone.style.setProperty('left', '0px', 'important');
        clone.style.setProperty('right', 'auto', 'important');
        clone.style.setProperty('bottom', 'auto', 'important');
        clone.style.setProperty('inset', 'auto', 'important');
        clone.style.setProperty('width', `${origW}px`, 'important');
        clone.style.setProperty('height', `${origH}px`, 'important');
        clone.style.setProperty('max-width', 'none', 'important');
        clone.style.setProperty('max-height', 'none', 'important');
        clone.style.setProperty('min-width', '0', 'important');
        clone.style.setProperty('min-height', '0', 'important');
        clone.style.setProperty('pointer-events', 'none', 'important');
        clone.style.setProperty('user-select', 'none', 'important');
        clone.style.setProperty('margin', '0', 'important');
        clone.style.setProperty('transition', 'none', 'important');
        clone.style.setProperty('animation', 'none', 'important');

        // Copy canvas graphics (e.g. system charts, LCD framebuffers)
        const srcCanvases = winCard.querySelectorAll('canvas');
        const cloneCanvases = clone.querySelectorAll('canvas');
        srcCanvases.forEach((srcC, idx) => {
          const dstC = cloneCanvases[idx];
          if (dstC && srcC.width && srcC.height) {
            dstC.width = srcC.width;
            dstC.height = srcC.height;
            const ctx = dstC.getContext('2d');
            if (ctx) {
              try {
                ctx.drawImage(srcC, 0, 0);
              } catch {}
            }
          }
        });

        const PREVIEW_MAX_W = 260;
        const PREVIEW_MAX_H = 156;
        const scale = Math.min(PREVIEW_MAX_W / origW, PREVIEW_MAX_H / origH);
        const scaledW = origW * scale;
        const scaledH = origH * scale;
        const leftOffset = Math.max(0, Math.round((PREVIEW_MAX_W - scaledW) / 2));
        const topOffset = Math.max(0, Math.round((PREVIEW_MAX_H - scaledH) / 2));

        const scaler = document.createElement('div');
        scaler.className = 'dock-preview-live-scaler';
        scaler.style.width = `${origW}px`;
        scaler.style.height = `${origH}px`;
        scaler.style.transform = `scale(${scale})`;
        scaler.style.transformOrigin = 'top left';
        scaler.style.left = `${leftOffset}px`;
        scaler.style.top = `${topOffset}px`;

        scaler.appendChild(clone);

        const container = document.createElement('div');
        container.className = 'dock-preview-live-container';
        container.appendChild(scaler);

        const overlay = document.createElement('div');
        overlay.className = 'dock-preview-hover-overlay';
        const chip = document.createElement('div');
        chip.className = 'dock-preview-action-chip';
        chip.innerHTML = isMinimized
          ? `<span>↩ ${escapeHtml(t('dock.click_to_restore', 'Click to Restore'))}</span>`
          : `<span>🔍 ${escapeHtml(t('dock.click_to_focus', 'Click to Bring to Front'))}</span>`;
        overlay.appendChild(chip);
        container.appendChild(overlay);

        container.addEventListener('click', (e) => {
          e.stopPropagation();
          hideDockTooltip();
          if (id === 'fm') {
            DockManager.focusWindow(DockManager.lastUsedFmId() || 'fm');
          } else {
            DockManager.restore(id);
            if (winCard) bringToFront(winCard);
          }
        });
        return container;
      }

      // App is closed / pinned: show splash card
      if (KNOWN_APPS[id] || title) {
        const container = document.createElement('div');
        container.className = 'dock-preview-app-splash';
        const appObj = KNOWN_APPS[id];
        const appTitle = appObj?.getTitle ? appObj.getTitle() : title || id;
        const appIcon = appObj?.icon || icon || '#i-chip';
        const appDesc = (APP_DESCRIPTIONS[id] ? APP_DESCRIPTIONS[id]() : '') || 'Application';

        container.innerHTML = `
          <div class="dock-splash-icon-ring">
            <svg><use href="${appIcon}"/></svg>
          </div>
          <div class="dock-splash-title">${escapeHtml(appTitle)}</div>
          <div class="dock-splash-desc">${escapeHtml(appDesc)}</div>
          <div class="dock-preview-action-chip dkp-chip-gap">
            <span>▶ ${escapeHtml(t('dock.click_to_open', 'Click to open application'))}</span>
          </div>
        `;

        container.addEventListener('click', (e) => {
          e.stopPropagation();
          hideDockTooltip();
          if (appObj?.launch) {
            appObj.launch();
            KibotoEventBus.emit('app:launched', { id }); // Start's Recent, when the person turned it on
          }
        });
        return container;
      }

      return null;
    }

    function showDockTooltip(dockItem, id, title, icon, isMinimized, isClosed = false) {
      clearTimeout(hoverTimeout);
      const tooltip = ensureDockTooltip();
      const textEl = document.getElementById('dock-tooltip-text');
      const iconEl = document.getElementById('dock-tooltip-icon');
      const badgeEl = document.getElementById('dock-tooltip-badge');
      const closeBtn = document.getElementById('dock-tooltip-close-btn');
      const previewEl = document.getElementById('dock-tooltip-preview-content');

      if (textEl) textEl.textContent = title;
      if (iconEl) iconEl.innerHTML = `<use href="${icon}"/>`;

      if (badgeEl) {
        if (id === 'home') {
          badgeEl.textContent = t('ui.desktop', 'Desktop');
          badgeEl.className = 'dock-tooltip-status active';
        } else if (id === 'notif') {
          const unreadCount = bellEvents().filter((e) => !isEventChecked(e)).length;
          if (unreadCount > 0) {
            badgeEl.textContent = t('dock.badge_unread', '{count} unread', {
              count: unreadCount > 99 ? '99+' : unreadCount,
            }).toLocaleUpperCase();
            badgeEl.className = 'dock-tooltip-status alert';
          } else {
            badgeEl.textContent = t('dock.badge_clear', 'All caught up').toLocaleUpperCase();
            badgeEl.className = 'dock-tooltip-status active';
          }
        } else if (isClosed) {
          badgeEl.textContent = 'PINNED';
          badgeEl.className = 'dock-tooltip-status pinned';
        } else {
          badgeEl.textContent = (
            isMinimized ? t('dock.badge_minimized', 'Minimized') : t('dock.badge_active', 'Active')
          ).toLocaleUpperCase();
          badgeEl.className = 'dock-tooltip-status ' + (isMinimized ? 'minimized' : 'active');
        }
      }

      if (closeBtn) {
        if (isClosed || id === 'home' || id === 'notif') {
          closeBtn.style.display = 'none';
        } else {
          closeBtn.style.display = 'flex';
          closeBtn.onclick = (e) => {
            e.stopPropagation();
            hideDockTooltip();
            // the File Explorer's icon stands for all its windows: its ✕ closes the one used last
            DockManager.closeWindow(id === 'fm' ? DockManager.lastUsedFmId() || id : id);
          };
        }
      }

      if (previewEl) {
        const previewContent = generatePreviewForWindow(id, !isClosed, isMinimized, title, icon);
        if (previewContent) {
          if (typeof previewEl.replaceChildren === 'function') {
            previewEl.replaceChildren(previewContent);
          } else {
            previewEl.innerHTML = '';
            previewEl.appendChild(previewContent);
          }
          previewEl.style.display = 'flex';
        } else {
          previewEl.style.display = 'none';
          if (typeof previewEl.replaceChildren === 'function') {
            previewEl.replaceChildren();
          } else {
            previewEl.innerHTML = '';
          }
        }
      }

      const isAlreadyVisibleForThisItem =
        tooltip.classList.contains('visible') && tooltip.dataset.currentWindowId === id;
      tooltip.dataset.currentWindowId = id;
      tooltip.dataset.dockPos = _dockPosition;

      if (!isAlreadyVisibleForThisItem) {
        const dockEl = document.getElementById('os-dock');
        const dockRect = dockEl ? dockEl.getBoundingClientRect() : null;
        const rect = dockItem.getBoundingClientRect();
        const tooltipW = tooltip.offsetWidth || 280;
        const tooltipH = tooltip.offsetHeight || 190;

        if (_dockPosition === 'left') {
          const leftPos = dockRect ? Math.round(dockRect.right + 12) : Math.round(rect.right + 12);
          let topPos = Math.round(rect.top + rect.height / 2 - tooltipH / 2);
          topPos = Math.max(56, Math.min(window.innerHeight - tooltipH - 16, topPos));
          tooltip.style.left = `${leftPos}px`;
          tooltip.style.top = `${topPos}px`;
          tooltip.style.bottom = 'auto';

          const arrowY = Math.max(16, Math.min(tooltipH - 16, Math.round(rect.top + rect.height / 2 - topPos)));
          tooltip.style.setProperty('--arrow-y', `${arrowY}px`);
        } else if (_dockPosition === 'top') {
          const centerX =
            dockEl && dockRect && typeof dockItem.offsetLeft === 'number'
              ? dockRect.left + dockItem.offsetLeft - (dockEl.scrollLeft || 0) + dockItem.offsetWidth / 2
              : rect.left + rect.width / 2;
          let leftPos = Math.round(centerX - tooltipW / 2);
          leftPos = Math.max(16, Math.min(window.innerWidth - tooltipW - 16, leftPos));
          const topPos = dockRect ? Math.round(dockRect.bottom + 12) : Math.round(rect.bottom + 12);
          tooltip.style.left = `${leftPos}px`;
          tooltip.style.top = `${topPos}px`;
          tooltip.style.bottom = 'auto';

          const arrowX = Math.max(16, Math.min(tooltipW - 16, Math.round(centerX - leftPos)));
          tooltip.style.setProperty('--arrow-x', `${arrowX}px`);
        } else {
          // Bottom (Default)
          const centerX =
            dockEl && dockRect && typeof dockItem.offsetLeft === 'number'
              ? dockRect.left + dockItem.offsetLeft - (dockEl.scrollLeft || 0) + dockItem.offsetWidth / 2
              : rect.left + rect.width / 2;

          let leftPos = Math.round(centerX - tooltipW / 2);
          leftPos = Math.max(16, Math.min(window.innerWidth - tooltipW - 16, leftPos));
          const bottomPos = dockRect
            ? Math.max(10, Math.round(window.innerHeight - dockRect.top + 14))
            : Math.max(10, Math.round(window.innerHeight - rect.top + 10));

          tooltip.style.left = `${leftPos}px`;
          tooltip.style.bottom = `${bottomPos}px`;
          tooltip.style.top = 'auto';

          const arrowX = Math.max(16, Math.min(tooltipW - 16, Math.round(centerX - leftPos)));
          tooltip.style.setProperty('--arrow-x', `${arrowX}px`);
        }

        tooltip.classList.add('visible');
      }
    }

    this.showTooltip = showDockTooltip;

    function hideDockTooltip() {
      clearTimeout(hoverTimeout);
      hoverTimeout = setTimeout(() => {
        const tooltip = document.getElementById('dock-hover-tooltip');
        if (tooltip) tooltip.classList.remove('visible');
      }, 120);
    }

    // Start: one button made once and put back first on every render (Ctrl/Cmd+K opens it too)
    const startBtn = startDockButton({
      pinDock: (id) => this.pinApp(id),
      isDockPinned: (id) => this.isPinned(id),
      canPinDock: canPin,
    });
    if (startBtn) frag.appendChild(startBtn);

    const dashItem = document.createElement('button');
    dashItem.type = 'button';
    dashItem.className = 'dock-item';
    dashItem.setAttribute('aria-label', t('dock.home', 'Dashboard Home'));
    dashItem.setAttribute('data-i18n-aria-label', 'dock.home');
    dashItem.innerHTML = `<svg><use href="#i-globe"/></svg>`;
    dashItem.addEventListener('mouseenter', () =>
      showDockTooltip(dashItem, 'home', t('dock.home', 'Dashboard Home'), '#i-globe', false)
    );
    dashItem.addEventListener(
      'focus',
      () =>
        keyboardFocused(dashItem) &&
        showDockTooltip(dashItem, 'home', t('dock.home', 'Dashboard Home'), '#i-globe', false)
    );
    dashItem.addEventListener('mouseleave', hideDockTooltip);
    dashItem.addEventListener('blur', hideDockTooltip);
    dashItem.addEventListener('click', () => {
      hideDockTooltip();
      this.toggleDesktop();
    });
    frag.appendChild(dashItem);

    // Dynamic apps (pinned + running)
    const pinned = this.getPinnedApps();
    const isFmAppId = (wId) =>
      wId === 'fm' || (typeof wId === 'string' && (wId.startsWith('fm-') || wId.startsWith('file-manager-window')));

    const bootHints = readBootDockHints();
    _renderedWithBootHints = Boolean(bootHints);
    const allWins = bootHints ? { ...bootHints.windows, ...this.windows } : this.windows;
    const activeWinId = this.activeId || bootHints?.focusedId || null;

    // Collect all open FM windows (including Frame-0 pre-hydration hints for visuals, plus real hydrated list for actions)
    const realFmWindows = Object.entries(this.windows)
      .filter(([k, v]) => isFmAppId(k) && !v.closed)
      .map(([k, v]) => ({ id: k, ...v }));
    const fmWindows = Object.entries(allWins)
      .filter(([k, v]) => isFmAppId(k) && !v.closed)
      .map(([k, v]) => ({ id: k, ...v }));
    const fmRunning = fmWindows.length > 0;

    const runningIds = Object.keys(allWins).filter((id) => !allWins[id].closed);
    const displayedIds = [...pinned]; // nothing pinned hides behind a switch (setui-a)

    // If any FM window is running and 'fm' isn't already in displayedIds, add 'fm'
    if (fmRunning && !displayedIds.includes('fm')) {
      displayedIds.push('fm');
    }

    runningIds.forEach((id) => {
      // Group all FM windows under 'fm'
      if (isFmAppId(id)) return;
      if (!displayedIds.includes(id)) {
        displayedIds.push(id);
      }
    });

    displayedIds.forEach((id) => {
      if (id === 'fm') {
        const isRunning = fmRunning;
        const isPinned = this.isPinned('fm');
        const win =
          this.windows['fm'] ||
          (KNOWN_APPS.fm
            ? {
                icon: KNOWN_APPS.fm.icon,
                title: KNOWN_APPS.fm.getTitle(),
                minimized: !isRunning,
                closed: !isRunning,
              }
            : null);
        if (!win) return;

        const item = document.createElement('button');
        item.type = 'button';
        let cls = 'dock-item';
        if (!isRunning) cls += ' pinned-closed';
        else if (fmWindows.every((w) => w.minimized)) cls += ' minimized';
        const isFmActive = isFmAppId(activeWinId) && isRunning && fmWindows.some((w) => !w.minimized);
        if (isFmActive) cls += ' active-window';
        item.className = cls;
        item.setAttribute('aria-label', win.title);
        item.dataset.windowId = 'fm';

        let innerContent = `<svg><use href="${win.icon}"/></svg>`;
        if (fmWindows.length > 1) {
          innerContent += `<span class="dock-count-badge">${fmWindows.length}</span>`;
        }
        item.innerHTML = innerContent;

        item.addEventListener('mousedown', (e) => e.stopPropagation());
        item.addEventListener('mouseenter', () =>
          showDockTooltip(
            item,
            'fm',
            win.title,
            win.icon,
            !isRunning || fmWindows.every((w) => w.minimized),
            !isRunning
          )
        );
        item.addEventListener(
          'focus',
          () =>
            keyboardFocused(item) &&
            showDockTooltip(
              item,
              'fm',
              win.title,
              win.icon,
              !isRunning || fmWindows.every((w) => w.minimized),
              !isRunning
            )
        );
        item.addEventListener('mouseleave', hideDockTooltip);
        item.addEventListener('blur', hideDockTooltip);

        item.addEventListener('click', () => {
          hideDockTooltip();
          if (!realFmWindows.length) {
            if (KNOWN_APPS.fm?.launch) {
              KNOWN_APPS.fm.launch();
              KibotoEventBus.emit('app:launched', { id: 'fm' }); // Start's Recent, when the person turned it on
            }
            return;
          }
          // the window used last comes forward; a second click on it lists every window
          const target = this.lastUsedFmId(realFmWindows);
          const front = target === this.activeId && !this.windows[target]?.minimized;
          if (front && realFmWindows.length > 1) toggleFmWindowSwitcher(item, realFmWindows);
          else if (target) this.focusWindow(target);
        });
        // a middle click opens another window, as in a browser's tab bar
        item.addEventListener('mousedown', (e) => {
          if (e.button === 1) e.preventDefault(); // no autoscroll
        });
        item.addEventListener('auxclick', (e) => {
          if (e.button !== 1) return;
          e.preventDefault();
          hideDockTooltip();
          if (typeof window.openNewFileManagerWindow === 'function') window.openNewFileManagerWindow();
          else KNOWN_APPS.fm?.launch?.();
        });

        item.addEventListener('contextmenu', (e) => {
          e.preventDefault();
          e.stopPropagation();
          hideDockTooltip();
          showDockItemContextMenu(e.pageX, e.pageY, 'fm', win.title, isPinned, realFmWindows.length > 0, realFmWindows);
        });

        frag.appendChild(item);
        return;
      }

      const isRealRunning = !!(this.windows[id] && !this.windows[id].closed);
      const entry = allWins[id];
      const isRunning = !!(entry && !entry.closed);
      const isPinned = this.isPinned(id);
      // a closed pin is drawn only when it opens again from closed (a container's details, a dialog: not)
      const win = entry
        ? {
            ...entry,
            icon: entry.icon || KNOWN_APPS[id]?.icon || '#i-globe',
            title: entry.title || KNOWN_APPS[id]?.getTitle?.() || id,
          }
        : KNOWN_APPS[id] && canPin(id)
          ? { icon: KNOWN_APPS[id].icon, title: KNOWN_APPS[id].getTitle(), minimized: true, closed: true }
          : null;

      if (!win) return;

      const item = document.createElement('button');
      item.type = 'button';
      let cls = 'dock-item';
      if (!isRunning) cls += ' pinned-closed';
      else if (win.minimized) cls += ' minimized';
      if (activeWinId === id && isRunning && !win.minimized) cls += ' active-window';
      item.className = cls;
      item.setAttribute('aria-label', win.title);
      item.dataset.windowId = id;
      item.innerHTML = `<svg><use href="${win.icon}"/></svg>`;

      item.addEventListener('mousedown', (e) => e.stopPropagation());
      if (!isRunning) {
        item.addEventListener(
          'pointerenter',
          () => {
            const p = prefetchWindow(id);
            if (p && typeof p.catch === 'function') p.catch(() => {});
          },
          { once: true }
        );
      }
      item.addEventListener('mouseenter', () =>
        showDockTooltip(item, id, win.title, win.icon, win.minimized, !isRunning)
      );
      item.addEventListener(
        'focus',
        () => keyboardFocused(item) && showDockTooltip(item, id, win.title, win.icon, win.minimized, !isRunning)
      );
      item.addEventListener('mouseleave', hideDockTooltip);
      item.addEventListener('blur', hideDockTooltip);
      item.addEventListener('click', () => {
        hideDockTooltip();
        if (!isRealRunning) {
          if (KNOWN_APPS[id]?.launch) {
            KNOWN_APPS[id].launch();
            KibotoEventBus.emit('app:launched', { id }); // Start's Recent, when the person turned it on
          }
        } else {
          this.toggle(id);
        }
      });
      item.addEventListener('contextmenu', (e) => {
        e.preventDefault();
        e.stopPropagation();
        hideDockTooltip();
        showDockItemContextMenu(e.pageX, e.pageY, id, win.title, isPinned, isRealRunning);
      });

      frag.appendChild(item);
    });

    // Notification Center Button
    const notifItem = document.createElement('button');
    notifItem.type = 'button';
    notifItem.className = 'dock-item dock-notif-btn';
    notifItem.setAttribute('aria-label', t('dock.notifications', 'Notifications'));
    notifItem.setAttribute('data-i18n-aria-label', 'dock.notifications');
    notifItem.innerHTML = `<svg><use href="#i-bell"/></svg><span class="dock-badge" id="dock-notif-badge" aria-hidden="true" data-live>0</span>`;
    notifItem.addEventListener('mouseenter', () =>
      showDockTooltip(notifItem, 'notif', t('dock.notifications', 'Notifications'), '#i-bell', false)
    );
    notifItem.addEventListener(
      'focus',
      () =>
        keyboardFocused(notifItem) &&
        showDockTooltip(notifItem, 'notif', t('dock.notifications', 'Notifications'), '#i-bell', false)
    );
    notifItem.addEventListener('mouseleave', hideDockTooltip);
    notifItem.addEventListener('blur', hideDockTooltip);
    notifItem.addEventListener('click', () => {
      hideDockTooltip();
      if (window.toggleNotificationCenter) window.toggleNotificationCenter();
    });
    frag.appendChild(notifItem);

    // Atomically swap dock items without geometry collapse
    dock.replaceChildren(frag);
    // The bell was rebuilt with an empty badge; put the unread count back now rather than at the next stats update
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
      dock.querySelectorAll('.dock-item').forEach((item) => {
        item.style.setProperty('--dock-item-scale', '1');
      });
    }
  },
};

KibotoEventBus.on?.('boot:shells-done', () => {
  if (_renderedWithBootHints) {
    _renderedWithBootHints = false;
    DockManager.render();
  }
});
