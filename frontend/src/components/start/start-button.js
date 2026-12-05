/**
 * The Start button: the first item of the dock, and the small part of the Start menu that is in the
 * first load. The panel itself (start-panel.js and its sheet) loads on the first hover, focus or
 * press of the button, or on Ctrl/Cmd+K.
 *
 * Behind a switch while the menu is being built: localStorage 'kiboto_start_v1' set to '1' in this
 * browser turns it on. Off (the default), the dock, the magnifier and Ctrl/Cmd+K are as before.
 *
 * The dock draws all its buttons again on every change (DockManager.render); this button is made
 * once and put back each time, so the panel keeps its anchor, its aria-expanded and focus.
 * The panel gets the registry and the gates from here (it must not import first-load modules of the
 * dock's chunk, or the build would split them into a new first-load file).
 */
import { t } from '../../i18n.js';
import { KibotoEventBus } from '../../event-bus.js';
import { APPS, APP_GROUPS } from '../../app-registry.js';
import { canOpen, currentUser, hasScope } from '../../route-access.js';
import { advancedOn } from '../../advanced.js';
import { state } from '../../state.js';
import { addDesktopShortcut } from '../desktop-shortcuts.js';
import { showToast } from '../../toast.js';

export const START_FLAG = 'kiboto_start_v1'; // gitleaks:allow (a storage key name)

/** Whether the Start menu is switched on in this browser. */
export function startEnabled() {
  try {
    return globalThis.localStorage?.getItem(START_FLAG) === '1';
  } catch {
    return false;
  }
}

/** @type {HTMLButtonElement | null} */
let _btn = null;
/** @type {{pinDock?: (id: string) => void, isDockPinned?: (id: string) => boolean, canPinDock?: (id: string) => boolean}} */
let _dock = {};
/** @type {Promise<any> | null} */
let _panel = null;
/** @type {any} */
let _index = null;

/** Spotlight's index (its Settings pages, actions and typed commands), for Start's search. */
export function setSearchIndex(index) {
  _index = index;
}

function loadPanel() {
  if (!_panel) {
    _panel = import('./start-panel.js').catch((err) => {
      _panel = null; // a later press tries again
      throw err;
    });
  }
  return _panel;
}

/** Adds an app to the desktop as a shortcut that opens it (desktop-shortcuts.js). */
function addToDesktop(entry) {
  const shown = entry.desktopIconId && document.getElementById(entry.desktopIconId);
  addDesktopShortcut({
    id: shown ? entry.desktopIconId : `start-${entry.id}-desktop-icon`, // its own icon: "already there"
    name: entry.title(),
    title: entry.title(),
    icon: entry.icon,
    svg: true,
    app: entry.id,
  });
}

/** What the panel needs from the first load, handed over instead of imported. */
function context() {
  return {
    button: _btn,
    apps: APPS,
    groups: APP_GROUPS,
    user: currentUser,
    canOpen,
    hasScope,
    advancedOn,
    hasLcd: () => {
      const s = /** @type {any} */ (state).latestStats || {};
      return Boolean(s.peripherals?.fb_active || s.hardware?.has_lcd);
    },
    open: (/** @type {string} */ id) => KibotoEventBus.emit('app:open', { id }),
    pinDock: (/** @type {string} */ id) => _dock.pinDock?.(id),
    isDockPinned: (/** @type {string} */ id) => Boolean(_dock.isDockPinned?.(id)),
    canPinDock: (/** @type {string} */ id) => Boolean(_dock.canPinDock?.(id)),
    addToDesktop,
    toast: showToast,
    searchIndex: () => _index,
  };
}

/**
 * Opens or closes Start. Nothing happens until the account is known, or while the switch is off.
 * @param {{search?: boolean, opener?: Element | null}} [opts]
 */
export function toggleStart(opts = {}) {
  return withPanel((m) => m.toggleStart(context(), opts));
}

/** Runs `fn` with the panel's module; nothing until the account is known, or while the switch is off. */
function withPanel(fn) {
  if (!startEnabled() || !currentUser()) return Promise.resolve(false);
  return loadPanel()
    .then(fn)
    .catch((err) => {
      console.error('Could not open Start:', err);
      return false;
    });
}

/**
 * Opens Start (or keeps it open) with these words in its search: what openSpotlight(words) does
 * while Start is switched on.
 * @param {{query?: string, opener?: Element | null}} [opts]
 */
export function openStart(opts = {}) {
  return withPanel((m) => m.openStart(context(), opts));
}

/**
 * The Start button for the dock, or null while the switch is off or the account is not known yet.
 * @param {typeof _dock} [dock] what the dock lets Start do (pin an app to it)
 */
export function startDockButton(dock) {
  if (!startEnabled() || !currentUser()) return null;
  if (dock) _dock = dock;
  if (!_btn) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.id = 'kb-start-btn';
    btn.className = 'dock-item dock-item-start';
    btn.setAttribute('aria-label', t('stm.button', 'Start'));
    btn.setAttribute('data-i18n-aria-label', 'stm.button');
    btn.setAttribute('title', t('stm.button', 'Start'));
    btn.setAttribute('data-i18n-title', 'stm.button');
    btn.setAttribute('aria-controls', 'kb-start');
    btn.setAttribute('aria-keyshortcuts', 'Control+K Meta+K');
    btn.innerHTML = '<svg aria-hidden="true"><use href="#i-grid"/></svg>';
    const warm = () => loadPanel().catch(() => {}); // the code arrives while the pointer is on its way
    btn.addEventListener('pointerenter', warm);
    btn.addEventListener('focus', warm);
    btn.addEventListener('click', () => toggleStart({ search: true, opener: btn }));
    _btn = btn;
  }
  const open = Boolean(document.getElementById('kb-start')?.classList.contains('open'));
  _btn.setAttribute('aria-expanded', String(open));
  return _btn;
}

// The dock was drawn before the account was known: draw it again once it is, with the button
KibotoEventBus.on?.('session:user', (user) => {
  if (user && startEnabled() && !_btn?.isConnected) /** @type {any} */ (window).DockManager?.render?.();
});

/* ---------- phones (stage 4): the All apps tab (start-phone.js) ---------- */

/** @type {Promise<any> | null} */
let _phone = null;

function loadPhone() {
  if (!_phone) {
    _phone = import('./start-phone.js').catch((err) => {
      _phone = null; // a later tap tries again
      throw err;
    });
  }
  return _phone;
}

/** Loads the phone's All apps while the finger is still on its tab. */
export function warmPhoneApps() {
  if (startEnabled()) loadPhone().catch(() => {});
}

/**
 * Draws All apps into the phone's launcher. False while the switch is off, the account is not
 * known yet, or the code did not load.
 * @param {HTMLElement} launcher
 * @returns {Promise<boolean>}
 */
export function openPhoneApps(launcher) {
  if (!startEnabled() || !currentUser()) return Promise.resolve(false);
  return loadPhone()
    .then((m) => m.showPhoneApps(launcher, context()))
    .catch((err) => {
      console.error('Could not open All apps:', err);
      return false;
    });
}
