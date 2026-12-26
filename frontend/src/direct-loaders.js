/**
 * Lazy loaders for direct-mode stylesheets (LCD / VM console), drawer controls,
 * and post-sign-in / on-demand desktop features so they stay off the sign-in
 * and first-paint bundle (FE-01 / B6).
 */
import { KibotoEventBus } from './event-bus.js';
import { registerPrefetch } from './lazy-windows.js';

export function initFanControl() {
  return import('./components/fan-control.js').then((m) => m.initFanControl()).catch(() => {});
}

export function initLedControl() {
  return import('./components/led-control.js').then((m) => m.initLedControl()).catch(() => {});
}

export function initLcdDirectStyles() {
  return import('./lcd-direct.css').catch(() => {});
}

export function initVmConsoleDirectStyles() {
  return import('./vm-console-direct.css').catch(() => {});
}

export function initGlassTimePickersLazy() {
  return import('./components/time-picker.js').then((m) => m.initGlassTimePickers()).catch(() => {});
}

let _screensaverPromise = null;
export function initScreensaverLazy() {
  _screensaverPromise ||= import('./components/screensaver.js').then((m) => m.initScreensaverSystem()).catch(() => {});
  return _screensaverPromise;
}

export function initManagementExtrasLazy() {
  return Promise.all([
    import('./components/events.js').then((m) => m.initEvents()).catch(() => {}),
    initGlassTimePickersLazy(),
    initScreensaverLazy(),
  ]);
}

/**
 * Registers the `modal:smart:open` event listener immediately without pulling the
 * 37 kB Drive Health module onto the sign-in screen.
 */
export function initDriveHealthLazy() {
  registerPrefetch('drive-health', () => import('./components/drive-health.js')); // its dock id (hover a pin)
  KibotoEventBus.addEventListener('modal:smart:open', (e) => {
    const d = /** @type {CustomEvent} */ (e).detail;
    const dev = d && typeof d === 'object' ? d.dev : d;
    const view = d && typeof d === 'object' ? d.view : '';
    import('./components/drive-health.js').then((m) => m.openDriveHealth(dev, view)).catch(() => {});
  });
  // Drive Health's "Check this new drive" and "Replace this drive" buttons call these; the dialogs
  // load on the first press
  window.openDriveCheck = (dev, opts) =>
    import('./components/drive-burn-in.js').then((m) => m.openDriveCheck(dev, opts));
  window.openDriveReplace = (dev, opts) =>
    import('./components/drive-replace-guide.js').then((m) => m.openReplaceGuide(dev, opts));
}

let _folderBrowserMod = null;
let _folderBrowserReady = false;
function loadFolderBrowser() {
  _folderBrowserMod ||= import('./folder-browser.js').then(
    (m) => {
      _folderBrowserReady = true;
      return m;
    },
    (err) => {
      _folderBrowserMod = null;
      throw err;
    }
  );
  return _folderBrowserMod;
}

/** Keeps folder-browser.js off cold boot while preserving window.openFolderBrowser and #btn-browse-dst. */
export function initFolderBrowserLazy() {
  Object.assign(window, {
    openFolderBrowser: (initialPath, onSelect = null) =>
      loadFolderBrowser()
        .then((m) => m.openFolderBrowser(initialPath, onSelect))
        .catch(() => {}),
  });
  document.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (!target?.closest?.('#btn-browse-dst')) return;
    if (_folderBrowserReady) return; // module's own delegated listener handles it once loaded
    e.preventDefault();
    const field = /** @type {HTMLInputElement | null} */ (document.getElementById('btn-copy-dst'));
    const home = String(/** @type {any} */ (window)._fmHome || '');
    loadFolderBrowser()
      .then((m) => m.openFolderBrowser(field && field.value ? field.value : home, null))
      .catch(() => {});
  });
}

let _modalsMod = null;
let _modalsReady = false;
function loadModals() {
  _modalsMod ||= import('./modals.js').then(
    (m) => {
      _modalsReady = true;
      return m;
    },
    (err) => {
      _modalsMod = null;
      throw err;
    }
  );
  return _modalsMod;
}

/** Keeps modals.js (metric & event detail dialogs) off cold boot until first opened. */
export function initModalsLazy() {
  Object.assign(window, {
    openEventDetailModal: (ev) =>
      loadModals()
        .then((m) => m.openEventDetailModal(ev))
        .catch(() => {}),
    closeEventDetailModal: () => {
      if (_modalsMod) _modalsMod.then((m) => m.closeEventDetailModal()).catch(() => {});
    },
    closeSmartModal: () => {
      if (_modalsMod) _modalsMod.then((m) => m.closeSmartModal()).catch(() => {});
    },
  });
  KibotoEventBus.addEventListener('modal:metric:open', (e) => {
    if (_modalsReady) return; // modals.js binds its own listener once loaded
    const detail = /** @type {CustomEvent} */ (e).detail;
    loadModals()
      .then((m) => m.openMetricModal(detail))
      .catch(() => {});
  });
  KibotoEventBus.addEventListener('modal:event-detail:open', (e) => {
    if (_modalsReady) return; // modals.js binds its own listener once loaded
    const detail = /** @type {CustomEvent} */ (e).detail;
    loadModals()
      .then((m) => m.openEventDetailModal(detail))
      .catch(() => {});
  });
}
