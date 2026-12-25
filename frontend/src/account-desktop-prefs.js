/**
 * The person's desktop follows their account: the dock, the widgets (the weather place too), the
 * glass, the screen saver, the icons, the language and the folds they opened or closed. The browser
 * keeps these in its own storage, which is per browser and per address, so another browser, or the
 * same NAS at another address, started from the defaults again.
 *
 * At sign-in (and each time the account is read) the account's values are written into the
 * browser's storage before the desktop reads them for this person; modules that already drew
 * themselves are told to read them again ('desktop-prefs:applied'). The first browser to sign in
 * after this change uploads what it has where the account has nothing. After that, a change is
 * uploaded about a second after it is made. A change made in another browser shows at the next
 * sign-in or page load (open browsers are not updated live).
 */
import { auth, pageHeaders } from './api.js';
import { KibotoEventBus } from './event-bus.js';

/** The names kept with the account; the same list as backend/services/desktop_prefs.py. */
export const DESKTOP_KEYS = [
  'kiboto_widgets_config',
  'kiboto_dock_size',
  'kiboto_dock_scale',
  'kiboto_dock_position',
  'kiboto_dock_magnification',
  'kiboto_dock_autohide',
  'kiboto_dock_pinned_apps_v1',
  'kiboto_start_pinned_v1',
  'kiboto_start_view_v1',
  'kiboto_start_hidden_v1',
  'kiboto_start_seen_v1',
  'kiboto_start_recent_v1',
  'kiboto_start_layout_v1',
  'kiboto_wallpaper_blur',
  'kiboto_wallpaper_dim',
  'kiboto_wallpaper_choice',
  'kiboto_login_wallpaper',
  'kiboto_wallpaper_motion',
  'kiboto_glass_blur',
  'kiboto_glass_opacity',
  'kiboto_window_radius',
  'kiboto_window_glow',
  'kiboto_eco_mode',
  'kiboto_screensaver_enabled',
  'kiboto_screensaver_mode',
  'kiboto_screensaver_speed',
  'kiboto_screensaver_timeout',
  'kiboto_screensaver_require_lock',
  'kiboto_screensaver_amount',
  'kiboto_auto_lock_timeout_ms',
  'kiboto_language',
  'kiboto_desktop_icon_positions_v3',
  'kiboto_custom_desktop_shortcuts_v1',
  'kiboto_collapsed_cards',
  'kiboto_ups_policy_collapsed',
  'kiboto_ai_sidebar_collapsed',
  'kiboto_ai_filters_open',
  'kiboto_remote_apps_open',
  'kiboto_sec_passed_open',
  'kiboto_getting_started_hidden',
  'kiboto_fm_last_path',
  'kiboto_fm_tabs',
  'lcd_dash_card_order',
  'lcd_dash_cards_locked',
  'lcd_led_card_order',
  'lcd_led_cards_locked',
  'lcd_copy_card_order',
  'lcd_copy_cards_locked',
];
/** Whose desktop this browser's storage holds now (a person's id; kept in this browser only). */
// The sign-in marker is cleared at logout. Retain only the owner ID here so the next
// person never adopts the desktop the previous person left in this browser.
const PREFS_OWNER_KEY = 'kiboto_desktop_prefs_owner';
export const OWNER_KEY = 'kiboto_desktop_owner'; // gitleaks:allow (a storage key name)
const FM_LIVE_KEYS = new Set(['kiboto_fm_last_path', 'kiboto_fm_tabs']);

/** Whether any File Explorer window is currently open in this tab. */
export function hasOpenFileManagerWindows() {
  const wins = typeof window !== 'undefined' ? /** @type {any} */ (window).DockManager?.windows : null;
  if (wins && Object.entries(wins).some(([id, w]) => (id === 'fm' || id.startsWith('fm-')) && w && !w.closed))
    return true;
  return (
    typeof document !== 'undefined' &&
    Boolean(document.querySelector('.file-manager-window.open:not(.window-minimized)'))
  );
}
const UPLOAD_DELAY_MS = 1000;
const LOOK_EVERY_MS = 4000;
const MAX_BYTES = 64 * 1024;

function browserStore() {
  try {
    return globalThis.localStorage || null;
  } catch {
    return null;
  }
}

/** The desktop settings this browser holds, by name (names it does not hold are left out). */
export function readDesktop(store = browserStore()) {
  /** @type {Record<string, string>} */
  const out = {};
  if (!store) return out;
  for (const key of DESKTOP_KEYS) {
    try {
      const v = store.getItem(key);
      if (v !== null) out[key] = v;
    } catch {
      /* storage blocked */
    }
  }
  return out;
}

// what this browser held before any module of this page wrote a default: only these are taken up
// by an account that has nothing yet, so a new browser's defaults never become the person's
const _atLoad = readDesktop();

let _person = null; // the person whose desktop is being kept (null: nobody, or not known yet)
let _known = {}; // what the account holds, as far as this page knows
let _timer = null;
let _looking = null;
let _listening = false;
let _stopped = false;

function accountDesktop(user) {
  const d = user && user.preferences && user.preferences.desktop;
  /** @type {Record<string, string>} */
  const out = {};
  if (!d || typeof d !== 'object') return out;
  for (const key of DESKTOP_KEYS) if (typeof d[key] === 'string') out[key] = d[key];
  return out;
}

function write(store, key, value) {
  try {
    if (value === null) store.removeItem(key);
    else store.setItem(key, value);
    return true;
  } catch {
    return false;
  }
}

/**
 * What to do with each setting when `user`'s account is read: `put` goes into this browser,
 * `drop` leaves it (someone else's), `send` goes up to the account. Pure, for the tests.
 * @param {Record<string,string>} account  the account's values
 * @param {Record<string,string>} local    this browser's values
 * @param {{ owner: string|null, userId: string, atLoad: Record<string,string>, pending: Record<string,string|null> }} ctx
 */
export function planDesktop(account, local, { owner, userId, atLoad, pending }) {
  const put = {};
  const drop = [];
  const send = {};
  const theirs = Boolean(owner) && owner !== userId; // this browser holds another person's desktop
  for (const key of DESKTOP_KEYS) {
    const here = key in local ? local[key] : null;
    if (key in pending) {
      send[key] = pending[key]; // changed on this page and not sent yet: the newer choice
    } else if (key in account) {
      if (here !== account[key]) put[key] = account[key];
    } else if (theirs) {
      if (here !== null) drop.push(key);
    } else if (here !== null && (owner || key in atLoad)) {
      send[key] = here;
    }
  }
  return { put, drop, send };
}

/** Changes made on this page that the account does not have yet. */
function unsent(store) {
  if (!_person) return {};
  const now = readDesktop(store);
  /** @type {Record<string, string|null>} */
  const out = {};
  for (const key of DESKTOP_KEYS) {
    const v = key in now ? now[key] : null;
    const was = key in _known ? _known[key] : null;
    if (v !== was) out[key] = v;
  }
  return out;
}

async function send(changes, person, { keepalive = false } = {}) {
  if (_stopped || !person || person !== _person || !Object.keys(changes).length) return false;
  if (JSON.stringify(changes).length > MAX_BYTES) return false; // the server would refuse it
  const was = { ..._known };
  for (const [k, v] of Object.entries(changes)) {
    if (v === null) delete _known[k];
    else _known[k] = v;
  }
  const token = auth.getToken();
  try {
    const res = await window.fetch('/api/auth/me/preferences?minimal=1', {
      method: 'PUT',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...pageHeaders(),
      },
      credentials: 'include',
      body: JSON.stringify({ desktop: changes }),
      keepalive,
    });
    if (res.status === 401 || res.status === 403) _stopped = person === _person; // not a person's session
    if (res.ok || res.status < 500) return res.ok; // a refusal is not tried again and again
  } catch (e) {
    console.warn('[Desktop] settings were not saved to the account yet', e);
  }
  if (person === _person) _known = was; // tried again at the next look
  return false;
}

/** Looks for changed settings and sends them about a second later. */
export function noteDesktopChange() {
  if (!_person || _timer) return;
  _timer = setTimeout(() => {
    _timer = null;
    send(unsent(browserStore()), _person);
  }, UPLOAD_DELAY_MS);
}

/** Sends what is waiting now (before signing out, or when the page goes away). */
export function flushDesktopPrefs({ keepalive = false } = {}) {
  clearTimeout(_timer);
  _timer = null;
  return send(unsent(browserStore()), _person, { keepalive });
}

function startLooking() {
  if (typeof window === 'undefined') return;
  if (!_looking)
    _looking = setInterval(() => {
      if (Object.keys(unsent(browserStore())).length) noteDesktopChange();
    }, LOOK_EVERY_MS);
  if (_listening) return;
  _listening = true;
  const now = () => {
    if (Object.keys(unsent(browserStore())).length) flushDesktopPrefs({ keepalive: true });
  };
  window.addEventListener('pagehide', now);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') now();
  });
  KibotoEventBus.on('desktop-prefs:changed', noteDesktopChange);
}

/**
 * The signed-in person changed or their account was read: put their desktop into this browser.
 * Returns the names whose value changed here. An account read without its settings (the sign-in
 * answer of an older server) changes nothing yet: the full read follows.
 */
export function followAccountDesktop(user, store = browserStore()) {
  if (!user || !user.id) {
    _person = null; // signed out: nothing is sent for anyone until the next person is known
    clearTimeout(_timer);
    _timer = null;
    return [];
  }
  if (user.id !== _person) {
    clearTimeout(_timer); // waiting changes belonged to the person before
    _timer = null;
  }
  if (!store || !user.preferences || typeof user.preferences !== 'object') {
    if (user.id !== _person) _person = null;
    return [];
  }
  _stopped = false; // the account was just read: this session may save settings
  const pending = user.id === _person ? unsent(store) : {};
  let owner = null;
  try {
    owner = store.getItem(PREFS_OWNER_KEY) || store.getItem(OWNER_KEY);
  } catch {
    /* storage blocked */
  }
  const userId = String(user.id);
  const fmOpen = !(owner && owner !== userId) && hasOpenFileManagerWindows();
  const account = accountDesktop(user);
  const plan = planDesktop(account, readDesktop(store), { owner, userId, atLoad: _atLoad, pending });
  const changed = [];
  const quarantinedFmKeys = [];
  for (const [k, v] of Object.entries(plan.put)) {
    if (fmOpen && FM_LIVE_KEYS.has(k)) quarantinedFmKeys.push(k);
    else if (write(store, k, v)) changed.push(k);
  }
  for (const k of plan.drop) if (write(store, k, null)) changed.push(k);
  write(store, PREFS_OWNER_KEY, user.id);
  write(store, OWNER_KEY, user.id);
  _person = user.id;
  _known = account;
  for (const k of quarantinedFmKeys) {
    try {
      const cur = store.getItem(k);
      if (cur === null) delete _known[k];
      else _known[k] = cur;
    } catch {
      delete _known[k];
    }
  }
  if (owner && owner !== userId) KibotoEventBus.emit('desktop-prefs:owner-changed', user);
  if (Object.keys(plan.send).length) send(plan.send, user.id);
  startLooking();
  if (changed.length || quarantinedFmKeys.length)
    KibotoEventBus.emit(
      'desktop-prefs:applied',
      quarantinedFmKeys.length ? { keys: changed, quarantinedFmKeys, skipFmLiveNav: true } : { keys: changed }
    );
  const dockKeys = changed.filter((k) => k.startsWith('kiboto_dock_'));
  if (dockKeys.length) KibotoEventBus.emit('dock:geometry-changed', { keys: dockKeys, source: 'desktop-prefs' });
  return changed;
}

/** For the tests: forget this page's state. */
export function _resetDesktopSync() {
  clearTimeout(_timer);
  _timer = null;
  clearInterval(_looking);
  _looking = null;
  _person = null;
  _known = {};
  _stopped = false;
  for (const k of Object.keys(_atLoad)) delete _atLoad[k];
}

/** For the tests: what this browser held at load. */
export function _setAtLoad(values) {
  for (const k of Object.keys(_atLoad)) delete _atLoad[k];
  Object.assign(_atLoad, values);
}
