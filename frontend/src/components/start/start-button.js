/**
 * The Start button: the first item of the dock, and the small part of the Start menu that is in the
 * first load. The panel itself (start-panel.js and its sheet) loads on the first hover, focus or
 * press of the button, or on Ctrl/Cmd+K.
 *
 * The dock draws all its buttons again on every change (DockManager.render); this button is made
 * once and put back each time, so the panel keeps its anchor, its aria-expanded and focus.
 * The panel gets the registry and the gates from here (it must not import first-load modules of the
 * dock's chunk, or the build would split them into a new first-load file).
 */
import { t } from '../../i18n.js';
import { KibotoEventBus } from '../../event-bus.js';
import { APPS, APP_GROUPS, APP_VIEWS, VIEW_ALIASES, appById, canonicalAppId } from '../../app-registry.js';
import { canOpen, currentUser, hasScope } from '../../route-access.js';
import { state } from '../../state.js';
import { SYSTEM_SHORTCUTS, addDesktopShortcut, getCustomShortcuts } from '../desktop-shortcuts.js';
import { showToast } from '../../toast.js';

/** @type {((id: string) => any) | null} */
let _prefetcher = null;

/** Registers a read-only chunk prefetcher without importing lazy-windows into start-button. */
export function setStartPrefetcher(fn) {
  _prefetcher = typeof fn === 'function' ? fn : null;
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

/** Whether a desktop icon is shown, not hidden by the person's rights or by them. */
function iconShown(id) {
  const el = id ? document.getElementById(id) : null;
  return Boolean(el && !el.hidden && el.style.display !== 'none' && !el.classList.contains('hidden'));
}

/** Whether the app is on the desktop already: its own icon, a shortcut to it, or the Settings
 *  shortcut of the same place (desktop-shortcuts.js). */
function onDesktop(entry) {
  if (!entry || entry.desktop === false) return true; // an app with no desktop icon (Front screen) is not offered
  const own = `start-${entry.id}-desktop-icon`;
  if (iconShown(entry.desktopIconId)) return true;
  const places = new Set(SYSTEM_SHORTCUTS.filter((s) => entry.route && s.route === entry.route).map((s) => s.id));
  return getCustomShortcuts().some(
    (s) => s.id === own || places.has(s.id) || (s.app && canonicalAppId(s.app) === entry.id)
  );
}

/** Adds an app to the desktop as a shortcut that opens it, the way the desktop adds one
 *  (desktop-shortcuts.js); nothing when it is there already. */
function addToDesktop(entry) {
  if (onDesktop(entry)) return false;
  return addDesktopShortcut({
    id: `start-${entry.id}-desktop-icon`,
    name: entry.title(),
    title: entry.title(),
    icon: entry.icon,
    svg: true,
    app: entry.id,
  });
}

/* ---------- Recent (stage 6a): only while the person turned it on ---------- */

export const RECENT_STORE = 'kiboto_start_recent_v1'; // gitleaks:allow (a storage key name)
const RECENT_MAX = 6;

/** Notes an app the person opened, newest first (start-model.js reads the list). Nothing is
 *  recorded while their Recent is off (the default). */
export function noteRecent(key) {
  if (!key) return;
  try {
    const was = JSON.parse(localStorage.getItem(RECENT_STORE) || 'null');
    if (was?.on !== true) return;
    const before = Array.isArray(was.apps) ? was.apps.filter((/** @type {any} */ k) => k !== key) : [];
    localStorage.setItem(RECENT_STORE, JSON.stringify({ on: true, apps: [key, ...before].slice(0, RECENT_MAX) }));
  } catch {
    return;
  }
  KibotoEventBus.emit('desktop-prefs:changed'); // the account keeps a copy
}

/** One of Kiboto's own apps opened from any launcher (an old id as its app). */
function noteApp(id) {
  const entry = appById(canonicalAppId(String(id || '')));
  if (entry && entry.listed !== false) noteRecent(entry.id);
}
// app:open: Start, Spotlight, desktop shortcuts and routes; app:launched: the dock opening an app
KibotoEventBus.on?.('app:open', (/** @type {any} */ d) => noteApp(d?.id));
KibotoEventBus.on?.('app:launched', (/** @type {any} */ d) => noteApp(d?.id));
// the desktop's own icons open their windows themselves
document.addEventListener(
  'click',
  (e) => {
    const icon = /** @type {Element | null} */ (e.target)?.closest?.('[id$="-desktop-icon"]');
    const entry = icon && APPS.find((a) => a.desktopIconId === icon.id);
    if (entry) noteApp(entry.id);
  },
  true
);

/** What the panel needs from the first load, handed over instead of imported. */
function context() {
  return {
    button: _btn,
    apps: APPS,
    views: APP_VIEWS,
    aliases: VIEW_ALIASES,
    groups: APP_GROUPS,
    user: currentUser,
    canOpen,
    hasScope,
    hasLcd: () => {
      const s = /** @type {any} */ (state).latestStats || {};
      return Boolean(s.peripherals?.fb_active || s.hardware?.has_lcd);
    },
    // an app, or an app at one of its views (APP_VIEWS: a search result of its own)
    open: (/** @type {string} */ id, /** @type {string} */ view = '') =>
      KibotoEventBus.emit('app:open', view ? { id, view } : { id }),
    prefetch: (/** @type {string} */ id) => {
      if (!id || !_prefetcher) return undefined;
      const p = _prefetcher(canonicalAppId(id));
      if (p && typeof p.catch === 'function') p.catch(() => {});
      return p;
    },
    pinDock: (/** @type {string} */ id) => _dock.pinDock?.(id),
    isDockPinned: (/** @type {string} */ id) => Boolean(_dock.isDockPinned?.(id)),
    canPinDock: (/** @type {string} */ id) => Boolean(_dock.canPinDock?.(id)),
    addToDesktop,
    onDesktop,
    noteRecent,
    toast: showToast,
    searchIndex: () => _index,
  };
}

/**
 * Opens or closes Start. Nothing happens until the account is known.
 * @param {{search?: boolean, opener?: Element | null}} [opts]
 */
export function toggleStart(opts = {}) {
  return withPanel((m) => m.toggleStart(context(), opts));
}

/** Runs `fn` with the panel's module; nothing until the account is known. */
function withPanel(fn) {
  if (!currentUser()) return Promise.resolve(false);
  return loadPanel()
    .then(fn)
    .catch((err) => {
      console.error('Could not open Start:', err);
      return false;
    });
}

/**
 * Opens Start (or keeps it open) with these words in its search: what openSpotlight(words) does.
 * @param {{query?: string, opener?: Element | null}} [opts]
 */
export function openStart(opts = {}) {
  return withPanel((m) => m.openStart(context(), opts));
}

/**
 * The Start button for the dock, or null while the account is not known yet.
 * @param {typeof _dock} [dock] what the dock lets Start do (pin an app to it)
 */
export function startDockButton(dock) {
  // a signed-in page has it from its first dock, before the account is read (instant refresh)
  if (!currentUser() && !document.documentElement.classList.contains('has-auth-session')) return null;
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
  if (user && !_btn?.isConnected) /** @type {any} */ (window).DockManager?.render?.();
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
  loadPhone().catch(() => {});
}

/**
 * Draws All apps into the phone's launcher. False while the account is not known yet, or the
 * code did not load.
 * @param {HTMLElement} launcher
 * @returns {Promise<boolean>}
 */
const PHONE_PIN_STORE = 'kiboto_start_pinned_v1'; // gitleaks:allow (a storage key name)
const PHONE_DEFAULT_PINS = ['photos', 'videos', 'notes', 'papers', 'monitor', 'security-hub', 'sync', 'terminal'];
const PHONE_PIN_I18N = {
  photos: 'photos.title',
  videos: 'vapp.title',
  notes: 'nt.title',
  papers: 'ppr.title',
  monitor: 'mon.title',
  'security-hub': 'sechub.title',
  sync: 'sy.title',
  terminal: 'term.title',
};

/** Pinned apps for Phone Home: reads the person's Start pins or sensible defaults, filtered to available apps. */
export function getPhonePinnedApps(max = 8) {
  let ids = null;
  try {
    const raw = JSON.parse(localStorage.getItem(PHONE_PIN_STORE) || 'null');
    if (Array.isArray(raw) && raw.length) ids = raw.filter((k) => typeof k === 'string');
  } catch {
    ids = null;
  }
  const user = currentUser();
  const seen = new Set();
  const out = [];
  const list = ids || PHONE_DEFAULT_PINS;
  for (const rawId of list) {
    const id = canonicalAppId(rawId);
    if (!id || seen.has(id) || id === 'fm' || id === 'management' || id === 'kib') continue;
    const app = appById(id);
    if (!app || !app.route || app.listed === false) continue;
    if (user && !canOpen(app.route, user)) continue;
    seen.add(id);
    out.push({
      id: app.id,
      route: app.route,
      icon: app.icon,
      title: app.title(),
      i18nKey: PHONE_PIN_I18N[app.id] || '',
    });
    if (out.length >= max) break;
  }
  if (!out.length && ids) {
    for (const id of PHONE_DEFAULT_PINS) {
      const app = appById(id);
      if (!app || !app.route) continue;
      if (user && !canOpen(app.route, user)) continue;
      out.push({
        id: app.id,
        route: app.route,
        icon: app.icon,
        title: app.title(),
        i18nKey: PHONE_PIN_I18N[app.id] || '',
      });
      if (out.length >= max) break;
    }
  }
  return out;
}

export function openPhoneApps(launcher) {
  if (!currentUser()) return Promise.resolve(false);
  return loadPhone()
    .then((m) => m.showPhoneApps(launcher, context()))
    .catch((err) => {
      console.error('Could not open All apps:', err);
      return false;
    });
}

/* ---------- Settings (stage 6b): the household's Start pins per role, for administrators ---------- */

// Settings → Appearance → Dock: everyone picks Start's layout (compact or regular) there
KibotoEventBus.on?.('settings:start-defaults', (/** @type {HTMLElement | null} */ pane) => {
  const user = currentUser();
  if (!pane || !user) return;
  import('./start-model.js')
    .then((m) => m.mountLayoutSwitch(pane, user.role_id))
    .catch((err) => console.error('Could not show the Start layout switch:', err));
});

// Settings → People → Everyone's desktop asks for the editor each time the page opens (household-desktop.js):
// the pins are the household's, so they left Appearance, which holds each person's own look (setui-b)
KibotoEventBus.on?.('settings:household-start', (/** @type {HTMLElement | null} */ pane) => {
  const user = currentUser();
  if (!pane || !user || !hasScope(user.scopes || [], 'system:config')) return;
  import('./start-defaults.js')
    .then((m) => m.mountStartDefaults(pane, context()))
    .catch((err) => console.error('Could not show the Start pins per role:', err));
});
