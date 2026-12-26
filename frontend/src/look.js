/**
 * The person's look (APP-B): mode (dark, light or auto), a palette or a coordinated collection, the tint (0 = Subtle
 * … 1 = Strong), True black (dark mode only) and an optional own accent. It is kept with the
 * person's account, so it follows them to every device, and in this browser for a fast start.
 * Choices saved before APP-B (desktop_theme: cyber, sapphire, light, oled, …) are read and
 * translated, never overwritten, so an older cached page keeps working.
 */
import { api } from './api.js';
import { KibotoEventBus } from './event-bus.js';
import { paintAccent } from './accent-fit.js';
import themeMeta from './theme-meta.json';

import { collectionFor } from './components/look-collections.js';

export const THEMES = Object.keys(themeMeta.page);
export const isCollection = (theme) => Boolean(collectionFor(theme));
// sun (APP-D): light from sunrise to sunset where the NAS is, dark after
export const MODES = ['dark', 'light', 'auto', 'sun'];
/** @typedef {{ mode: string, theme: string, tint: number, trueBlack: boolean, accent: string, wallpaperAccent: boolean }} Look */

/** @type {Readonly<Look>} */
export const DEFAULT_LOOK = Object.freeze({
  mode: 'dark',
  theme: 'lagoon',
  tint: 0,
  trueBlack: false,
  accent: '',
  wallpaperAccent: false, // APP-D: the accent follows the wallpaper
});
/** How far the slider raises each theme's neutral colour (scripts/themes.py: TINT_MAX). */
const TINT_MAX = {
  lagoon: 3,
  fjord: 3,
  moss: 3,
  heather: 3,
  canyon: 2,
  coral: 2.5,
  dune: 2,
  indigo: 3,
  slate: 1.5,
  classic: 1.5,
  paper: 1.5,
  alloy: 1.5,
  snow: 1.5,
  bloom: 1.5,
  tide: 1.5,
  ember: 1.5,
  iris: 1.5,
  grove: 1.5,
  eclipse: 1.5,
  terracotta: 1.5,
  fern: 1.5,
  flax: 1.5,
};
/** The page colour per theme, for the phone's status bar (theme-color). */
const PAGE = themeMeta.page;
/** Each theme's main colour, dark and light (scripts/theme_palettes.json: primary). */
const PRIMARY = themeMeta.primary;
/** The colour a look's controls are drawn in: the person's own accent, else the theme's main colour. */
export function lookColour(look, dark = true) {
  const l = normalizeLook(look);
  return l.accent || PRIMARY[l.theme][dark ? 0 : 1];
}
/** Theme names saved before APP-B, and what they are now (scripts/theme_palettes.json: migration). */
const LEGACY = {
  cyber: { theme: 'lagoon' },
  amber: { theme: 'canyon' },
  crimson: { theme: 'canyon' },
  emerald: { theme: 'moss' },
  sapphire: { theme: 'fjord' },
  amethyst: { theme: 'heather' },
  light: { theme: 'lagoon', mode: 'light' },
  oled: { theme: 'lagoon', mode: 'dark', trueBlack: true },
  auto: { theme: 'lagoon', mode: 'auto' },
  system: { theme: 'lagoon', mode: 'auto' },
};
const LOOK_KEY = 'kiboto_look';
const PAINTED_KEY = 'kiboto_look_painted';
export const SHELL_TOKENS_KEY = 'kiboto_shell_tokens_v1'; // gitleaks:allow (a storage key name)
const SHELL_TOKEN_NAMES = '--win-tint --card-hi --accent-rgb --track --fg --role-n0-rgb --role-n1-rgb'.split(' ');
let _applySeq = 0;
let _switchRaf1 = 0;
let _switchRaf2 = 0;
let _persistRaf = 0;
let _persistIdle = 0;
/** @type {(() => void) | null} */
let _pendingPersistFn = null;
const _pagehideWins = new WeakSet();

function _flushPendingPersist() {
  const fn = _pendingPersistFn;
  if (!fn) return;
  _cancelPersistShellTokens(typeof window === 'undefined' ? null : window);
  fn();
}

function _ensurePagehideFlush(win) {
  if (!win || typeof win.addEventListener !== 'function' || _pagehideWins.has(win)) return;
  _pagehideWins.add(win);
  win.addEventListener('pagehide', _flushPendingPersist);
}

function _cancelSwitchRelease(win) {
  const cRaf = win?.cancelAnimationFrame || (typeof cancelAnimationFrame === 'function' ? cancelAnimationFrame : null);
  if (_switchRaf1) {
    cRaf?.(_switchRaf1);
    _switchRaf1 = 0;
  }
  if (_switchRaf2) {
    cRaf?.(_switchRaf2);
    _switchRaf2 = 0;
  }
}

function _scheduleReleaseThemeSwitch(seq, doc, win) {
  const root = doc?.documentElement;
  if (!root) return;
  _cancelSwitchRelease(win);
  const raf =
    win?.requestAnimationFrame || (typeof requestAnimationFrame === 'function' ? requestAnimationFrame : null);
  if (!raf) {
    root.classList.remove('kb-theme-switching');
    return;
  }
  _switchRaf1 = raf(() => {
    _switchRaf1 = 0;
    if (seq !== _applySeq) return;
    _switchRaf2 = raf(() => {
      _switchRaf2 = 0;
      if (seq !== _applySeq) return;
      root.classList.remove('kb-theme-switching');
    });
  });
}

function _cancelPersistShellTokens(win) {
  _pendingPersistFn = null;
  if (_persistRaf) {
    const cRaf =
      win?.cancelAnimationFrame || (typeof cancelAnimationFrame === 'function' ? cancelAnimationFrame : null);
    cRaf?.(_persistRaf);
    _persistRaf = 0;
  }
  if (_persistIdle) {
    if (typeof win?.cancelIdleCallback === 'function') win.cancelIdleCallback(_persistIdle);
    else clearTimeout(_persistIdle);
    _persistIdle = 0;
  }
}

function _schedulePersistShellTokens(seq, dark, isOled, doc, win) {
  _cancelPersistShellTokens(win);
  const run = () => {
    _pendingPersistFn = null;
    _persistRaf = 0;
    _persistIdle = 0;
    if (seq !== _applySeq) return;
    _persistShellTokens(dark, isOled, doc, win);
  };
  if (typeof win?.requestIdleCallback === 'function') {
    _pendingPersistFn = run;
    _ensurePagehideFlush(win);
    if (typeof win.requestAnimationFrame === 'function') {
      _persistRaf = win.requestAnimationFrame(() => {
        _persistRaf = 0;
        if (seq !== _applySeq) return;
        _persistIdle = win.requestIdleCallback(run, { timeout: 500 });
      });
    } else {
      _persistIdle = win.requestIdleCallback(run, { timeout: 500 });
    }
    return;
  }
  const isJsdom = typeof win?.navigator?.userAgent === 'string' && /jsdom/i.test(win.navigator.userAgent);
  if (!isJsdom && typeof win?.requestAnimationFrame === 'function') {
    _pendingPersistFn = run;
    _ensurePagehideFlush(win);
    _persistRaf = win.requestAnimationFrame(() => {
      _persistRaf = 0;
      if (seq !== _applySeq) return;
      _persistIdle = /** @type {any} */ (setTimeout(run, 0));
    });
    return;
  }
  run();
}
// a theme's stylesheet loads when it is chosen, not with the first page (first-load budget)
const SHEETS = {
  lagoon: () => import('./styles/themes/lagoon.css'),
  fjord: () => import('./styles/themes/fjord.css'),
  moss: () => import('./styles/themes/moss.css'),
  heather: () => import('./styles/themes/heather.css'),
  canyon: () => import('./styles/themes/canyon.css'),
  coral: () => import('./styles/themes/coral.css'),
  dune: () => import('./styles/themes/dune.css'),
  indigo: () => import('./styles/themes/indigo.css'),
  classic: () => import('./styles/themes/classic.css'),
  paper: () => import('./styles/themes/paper.css'),
  alloy: () => import('./styles/themes/alloy.css'),
  snow: () => import('./styles/themes/snow.css'),
  bloom: () => import('./styles/themes/bloom.css'),
  tide: () => import('./styles/themes/tide.css'),
  ember: () => import('./styles/themes/ember.css'),
  iris: () => import('./styles/themes/iris.css'),
  grove: () => import('./styles/themes/grove.css'),
  eclipse: () => import('./styles/themes/eclipse.css'),
  terracotta: () => import('./styles/themes/terracotta.css'),
  fern: () => import('./styles/themes/fern.css'),
  flax: () => import('./styles/themes/flax.css'),
  slate: () => import('./styles/themes/slate.css'),
};
// the light look's controls and window parts (lightfix-b): loaded with the light look, not the first page
const LIGHT_SHEET = () => import('./styles/light-lazy.css');
let _lightSheetLoaded = false;
let _lightSheetPromise = null;

/** True once light-lazy.css (57-light-surfaces + 58-light-palette) is already in the document. */
export function isLightSheetLoaded(doc = typeof document === 'undefined' ? null : document) {
  if (_lightSheetLoaded) return true;
  if (doc?.head?.querySelector?.('link[rel="stylesheet"][href*="light-lazy-"]')) {
    _lightSheetLoaded = true;
    return true;
  }
  return false;
}

/** Loads light-lazy.css once; returns a resolved promise immediately if already present. */
export function ensureLightSheet(doc = typeof document === 'undefined' ? null : document) {
  if (isLightSheetLoaded(doc)) return Promise.resolve(true);
  if (!_lightSheetPromise) {
    _lightSheetPromise = LIGHT_SHEET()
      .then(() => {
        _lightSheetLoaded = true;
        return true;
      })
      .catch(() => {
        _lightSheetPromise = null;
        return false;
      });
  }
  return _lightSheetPromise;
}

/**
 * A look with every field present and valid; anything unknown falls back to the default.
 * @param {any} raw
 * @returns {Look}
 */
export function normalizeLook(raw) {
  const r = raw && typeof raw === 'object' ? raw : {};
  const tint = Number(r.tint);
  const accent = typeof r.accent === 'string' && /^#[0-9a-f]{6}$/i.test(r.accent) ? r.accent.toLowerCase() : '';
  return {
    mode: MODES.includes(r.mode) ? r.mode : DEFAULT_LOOK.mode,
    theme: THEMES.includes(r.theme) ? r.theme : DEFAULT_LOOK.theme,
    tint: Number.isFinite(tint) ? Math.min(1, Math.max(0, Math.round(tint * 100) / 100)) : 0,
    trueBlack: r.trueBlack === true,
    accent,
    wallpaperAccent: r.wallpaperAccent === true,
  };
}

/**
 * A theme name saved before APP-B as a look (unknown names give the default).
 * @param {string} name
 * @param {Look} [base]
 * @returns {Look}
 */
export function fromLegacy(name, base = DEFAULT_LOOK) {
  return normalizeLook({ ...base, ...(LEGACY[name] || (THEMES.includes(name) ? { theme: name } : {})) });
}

function _storage() {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    return null;
  }
}

/** Whether this browser holds a look saved since APP-B. */
export function hasOwnLook(storage = _storage()) {
  try {
    return Boolean(storage && storage.getItem(LOOK_KEY));
  } catch {
    return false;
  }
}

/** This browser's look: the saved one, else the pre-APP-B theme (and accent), else the default. */
export function loadLook(storage = _storage()) {
  try {
    const saved = storage && storage.getItem(LOOK_KEY);
    if (saved) return normalizeLook(JSON.parse(saved));
    const legacy = storage && storage.getItem('desktop_theme');
    const accent = (storage && storage.getItem('desktop_custom_accent')) || '';
    // a saved "yak" (a hidden theme, removed) becomes the default look
    return normalizeLook({ ...fromLegacy(legacy && legacy !== 'yak' ? legacy : 'cyber'), accent });
  } catch {
    return { ...DEFAULT_LOOK };
  }
}

/** Keeps the look in this browser (the old desktop_theme key is left alone). */
export function storeLook(look, storage = _storage()) {
  try {
    storage?.setItem(LOOK_KEY, JSON.stringify(normalizeLook(look)));
  } catch {}
}

/** How strongly the neutrals are tinted: 1 at Subtle, up to the theme's maximum at Strong. */
export function tintFactor(look) {
  const l = normalizeLook(look);
  return Math.round((1 + l.tint * (TINT_MAX[l.theme] - 1)) * 100) / 100;
}

let _darkQuery = null;
let _applied = null;
let _sun = null; // GET /api/system/sun, with when it was asked
let _sunTimer = null;

/** Whether it is night where the NAS is ("By sunset"); null while that is not known. */
export function nightBySun(sun, nowMs = Date.now()) {
  const day = sun?.days?.[0];
  if (!day) return null;
  if (day.polar) return day.polar === 'night';
  const now = nowMs / 1000;
  return now < day.sunrise || now >= day.sunset;
}

/** The next sunrise or sunset after now, in milliseconds, or null. */
export function nextSunChange(sun, nowMs = Date.now()) {
  for (const day of sun?.days || []) {
    for (const at of [day.sunrise, day.sunset]) if (at && at * 1000 > nowMs) return at * 1000;
  }
  return null;
}

/** Asks for today's sunrise and sunset (once, and again after midnight) and switches at each. */
function _followSun(win) {
  const fresh = _sun && Date.now() - _sun.at < 12 * 3600 * 1000;
  if (fresh || _sun?.asking) return;
  _sun = { ...(_sun || {}), asking: true, at: _sun?.at || 0 };
  api
    .get('/api/system/sun')
    .then((answer) => {
      _sun = { ...answer, at: Date.now() };
      if (_applied?.look.mode === 'sun') applyLook(_applied.look, _applied.doc, win);
    })
    .catch(() => {
      _sun = null; // the sign-in screen: the device's own preference until someone signs in
    });
}

function _scheduleSun(win) {
  clearTimeout(_sunTimer);
  const next = nextSunChange(_sun);
  const wait = next ? next - Date.now() + 5000 : 6 * 3600 * 1000;
  _sunTimer = setTimeout(
    () => {
      if (!next && _sun) _sun.at = 0; // after the last known change: ask again
      if (_applied?.look.mode === 'sun') applyLook(_applied.look, _applied.doc, win);
    },
    Math.min(wait, 2 ** 31 - 1)
  );
}

function _prefersDark(win) {
  if (!win?.matchMedia) return true;
  if (!_darkQuery) {
    _darkQuery = win.matchMedia('(prefers-color-scheme: dark)');
    // Auto follows the device while the page is open
    _darkQuery.addEventListener?.('change', () => {
      if (_applied && _applied.look.mode === 'auto') applyLook(_applied.look, _applied.doc, win);
    });
  }
  return _darkQuery.matches;
}

/**
 * Puts the look on the page: the theme's class, light or dark, True black, the tint, the person's
 * own accent (fitted to the mode), the phone's status-bar colour, and the theme's stylesheet when it
 * is needed. Returns "dark" or "light".
 */
export function applyLook(
  look,
  doc = typeof document === 'undefined' ? null : document,
  win = typeof window === 'undefined' ? null : window
) {
  const l = normalizeLook(look);
  let night = null;
  if (l.mode === 'sun') {
    _followSun(win);
    night = nightBySun(_sun);
    _scheduleSun(win);
  }
  const dark =
    l.mode === 'dark' ||
    night === true ||
    ((l.mode === 'auto' || (l.mode === 'sun' && night === null)) && _prefersDark(win));
  _applied = { look: l, doc };
  const body = doc?.body;
  if (body) {
    const seq = ++_applySeq;
    _cancelSwitchRelease(win);
    _cancelPersistShellTokens(win);
    let releaseScheduled = false;
    doc?.documentElement?.classList?.add('kb-theme-switching');
    try {
      for (const c of [...body.classList]) if (c.startsWith('kb-theme-')) body.classList.remove(c);
      const collection = isCollection(l.theme);
      body.classList.toggle('kb-collection', collection);
      body.classList.add(`kb-theme-${l.theme}`);
      const isOled = dark && l.trueBlack;
      const deferLight = !dark && !isLightSheetLoaded(doc);
      if (!deferLight) body.classList.toggle('theme-light', !dark);
      body.classList.toggle('theme-oled', isOled);
      body.classList.toggle('kb-tinted', l.tint > 0);
      if (l.tint > 0) body.style.setProperty('--kb-tint', String(tintFactor(l)));
      else body.style.removeProperty('--kb-tint');
      const pending = [];
      if (l.theme !== 'lagoon' || l.tint > 0) pending.push(SHEETS[l.theme]().catch(() => null));
      if (collection) pending.push(import('./styles/collections-lazy.css').catch(() => null));
      if (!dark) pending.push(ensureLightSheet(doc).catch(() => null));
      // the person's own accent, fitted to this mode (A11-UX-1): again whenever the mode changes
      paintAccent(l.accent, dark, doc);
      if (pending.length) {
        releaseScheduled = true;
        Promise.all(pending)
          .then(() => {
            if (seq !== _applySeq) return;
            if (deferLight) body.classList.add('theme-light');
            _clearPrebootTokens(doc, Boolean(l.accent));
            _schedulePersistShellTokens(seq, dark, isOled, doc, win);
            _scheduleReleaseThemeSwitch(seq, doc, win);
          })
          .catch(() => {
            if (seq === _applySeq) doc?.documentElement?.classList?.remove('kb-theme-switching');
          });
      } else {
        _clearPrebootTokens(doc, Boolean(l.accent));
        _schedulePersistShellTokens(seq, dark, isOled, doc, win);
        _scheduleReleaseThemeSwitch(seq, doc, win);
        releaseScheduled = true;
      }
    } finally {
      if (!releaseScheduled) doc?.documentElement?.classList?.remove('kb-theme-switching');
    }
  } else {
    paintAccent(l.accent, dark, doc);
  }
  const themeHex = PAGE[l.theme][dark ? 0 : 1];
  const meta = doc?.querySelector?.('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', themeHex);
  doc?.querySelector?.('meta[name="color-scheme"]')?.setAttribute('content', dark ? 'dark' : 'light');
  doc?.documentElement?.classList.remove('kb-light-first', 'kb-oled-first');
  // the next load paints in this mode & theme hex from its first frame (index.html's first script)
  try {
    _storage()?.setItem(PAINTED_KEY, `${dark ? 'dark' : 'light'} ${themeHex}`);
  } catch {}
  return dark ? 'dark' : 'light';
}

function _clearPrebootTokens(doc, keepAccent = false) {
  const root = doc?.documentElement;
  if (!root) return;
  root.classList.remove('kb-oled-first', 'kb-light-first');
  for (const k of SHELL_TOKEN_NAMES) {
    if (keepAccent && k === '--accent-rgb') continue;
    root.style?.removeProperty?.(k);
  }
}

function _persistShellTokens(dark, trueBlack, doc, win, storage = _storage()) {
  const body = doc?.body;
  if (!body || !storage) return;
  /** @type {Record<string, string | boolean>} */
  const out = { dark: Boolean(dark), trueBlack: Boolean(trueBlack) };
  try {
    const cs = win?.getComputedStyle?.(body);
    if (cs) {
      for (const k of SHELL_TOKEN_NAMES) {
        const v = String(cs.getPropertyValue(k) || '').trim();
        if (v) out[k] = v;
      }
    }
    storage.setItem(SHELL_TOKENS_KEY, JSON.stringify(out));
  } catch {}
}

/** Clears cached Frame-0 shell tokens and any pre-boot root overrides. */
export function clearShellTokens(doc = typeof document === 'undefined' ? null : document, storage = _storage()) {
  _applySeq++;
  const win = typeof window === 'undefined' ? null : window;
  _cancelSwitchRelease(win);
  _cancelPersistShellTokens(win);
  doc?.documentElement?.classList?.remove('kb-theme-switching');
  _clearPrebootTokens(doc, false);
  try {
    storage?.removeItem(SHELL_TOKENS_KEY);
  } catch {}
}

/** Takes the look classes off the page. */
export function clearLook(doc = typeof document === 'undefined' ? null : document) {
  clearShellTokens(doc);
  const body = doc?.body;
  if (!body) return;
  for (const c of [...body.classList]) if (c.startsWith('kb-theme-')) body.classList.remove(c);
  body.classList.remove('kb-collection', 'kb-tinted', 'theme-light', 'theme-oled');
  body.style.removeProperty('--kb-tint');
  paintAccent('', true, doc);
}

KibotoEventBus.on?.('auth:logout', () => {
  clearShellTokens();
  setLookOwner('');
});

// The sign-in screen in the look of the person signing in (APP-D): each person's look is kept in
// this browser, under a hash of their name, when they sign in or change it; nothing is asked of the
// server, so the screen tells nobody which names have accounts.
const PEOPLE_KEY = 'kiboto_looks_by_person';
const PEOPLE_WP_KEY = 'kiboto_wallpapers_by_person';
const PEOPLE_KEPT = 8;
const PUBLIC_WP_PRESET_RE = /^(?:gradient|scenic|neon|black|live)-[a-z0-9-]+$/;
const LEGACY_WP_URL_RE = /^\/wallpapers\/((?:gradient|scenic|neon|black|live)-[a-z0-9-]+)\.(?:svg|webp)$/;
let _owner = '';

/** Normalizes a public-safe wallpaper choice ('', 'none', 'preset:id', or 'shared:name'); private 'mine:' is omitted. */
export function sanitizePublicWallpaperChoice(raw) {
  const val = String(raw || '').trim();
  if (!val) return '';
  if (val === 'none') return 'none';
  const legacy = LEGACY_WP_URL_RE.exec(val);
  if (legacy) return `preset:${legacy[1]}`;
  if (val.startsWith('preset:')) {
    const id = val.slice(7);
    return PUBLIC_WP_PRESET_RE.test(id) ? `preset:${id}` : '';
  }
  if (val.startsWith('shared:')) {
    const name = val.slice(7);
    if (name && !name.includes('/') && !name.includes('\\') && !name.includes('..')) return `shared:${name}`;
  }
  return '';
}

/** A short hash of a name (FNV-1a), so the browser does not list who signed in on it. */
export function personKey(name) {
  let h = 0x811c9dc5;
  for (const ch of String(name || '')
    .trim()
    .toLowerCase()) {
    h ^= ch.codePointAt(0) || 0;
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h.toString(16);
}

/** Keeps a person's look in this browser (the last eight people). */
export function rememberLookFor(name, look, storage = _storage()) {
  if (!name) return;
  try {
    const all = JSON.parse(storage?.getItem(PEOPLE_KEY) || '{}');
    const key = personKey(name);
    delete all[key];
    all[key] = normalizeLook(look);
    const keys = Object.keys(all);
    for (const old of keys.slice(0, Math.max(0, keys.length - PEOPLE_KEPT))) delete all[old];
    storage?.setItem(PEOPLE_KEY, JSON.stringify(all));
  } catch {}
}

/** The look this browser keeps for a name, or null. */
export function lookFor(name, storage = _storage()) {
  try {
    const found = JSON.parse(storage?.getItem(PEOPLE_KEY) || '{}')[personKey(name)];
    return found ? normalizeLook(found) : null;
  } catch {
    return null;
  }
}

/** Keeps a person's public-safe desktop and sign-in wallpaper choices in this browser (hashed key, last 8 people). */
export function rememberWallpaperFor(name, patch, storage = _storage()) {
  if (!name || !patch || typeof patch !== 'object') return;
  try {
    const all = JSON.parse(storage?.getItem(PEOPLE_WP_KEY) || '{}');
    const key = personKey(name);
    const prev = all[key] && typeof all[key] === 'object' ? all[key] : {};
    const next = { ...prev };
    if (Object.hasOwn(patch, 'wp')) next.wp = sanitizePublicWallpaperChoice(patch.wp);
    if (Object.hasOwn(patch, 'loginWp')) next.loginWp = sanitizePublicWallpaperChoice(patch.loginWp);
    delete all[key];
    all[key] = next;
    const keys = Object.keys(all);
    for (const old of keys.slice(0, Math.max(0, keys.length - PEOPLE_KEPT))) delete all[old];
    storage?.setItem(PEOPLE_WP_KEY, JSON.stringify(all));
  } catch {}
}

/** Updates the remembered public-safe wallpaper choices for whoever is currently signed in. */
export function rememberCurrentWallpaper(patch, storage = _storage()) {
  if (_owner) rememberWallpaperFor(_owner, patch, storage);
}

/** The public-safe wallpaper choices this browser keeps for a name, or null. */
export function wallpaperFor(name, storage = _storage()) {
  if (!name) return null;
  try {
    const found = JSON.parse(storage?.getItem(PEOPLE_WP_KEY) || '{}')[personKey(name)];
    if (!found || typeof found !== 'object') return null;
    return {
      wp: sanitizePublicWallpaperChoice(found.wp),
      loginWp: sanitizePublicWallpaperChoice(found.loginWp),
    };
  } catch {
    return null;
  }
}

/** Who is signed in: their look changes are kept for the sign-in screen too. */
export function setLookOwner(name) {
  const next = String(name || '');
  if (_owner !== next) cancelPendingSave();
  _owner = next;
}

/** The sign-in screen takes the look of a name that signed in here before, as it is typed. */
export function bindSigninLook(
  input,
  doc = typeof document === 'undefined' ? null : document,
  win = typeof window === 'undefined' ? null : window
) {
  if (!input || input.dataset.lookBound) return;
  input.dataset.lookBound = '1';
  let timer = null;
  const show = () => {
    const nextLook = lookFor(input.value) || loadLook();
    applyLook(nextLook, doc, win);
    KibotoEventBus.emit?.('signin:look-changed', { username: input.value, look: nextLook });
  };
  input.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(show, 250);
  });
  input.addEventListener('change', show);
}

let _saveTimer = null;
let _pendingResolve;
let _saving;
let _saveEpoch = 0;
function cancelPendingSave() {
  _saveEpoch++;
  clearTimeout(_saveTimer);
  _pendingResolve?.(null);
  _pendingResolve = null;
  _saving = null;
}

/** Save discrete choices immediately, debounce sliders, and keep fast changes in order. */
export function saveLookToAccount(look, delay = 400) {
  rememberLookFor(_owner, look);
  clearTimeout(_saveTimer);
  _pendingResolve?.(null);
  const epoch = _saveEpoch;
  const send = () => {
    if (epoch !== _saveEpoch) return null;
    return api.put('/api/auth/me/preferences', { look: normalizeLook(look) }, { keepalive: true }).catch(() => null);
  };
  const enqueue = () => {
    _pendingResolve = null;
    const saved = _saving ? _saving.then(send) : send();
    _saving = saved;
    return saved.finally(() => {
      if (_saving === saved) _saving = null;
    });
  };
  if (!delay) return enqueue();
  return new Promise((resolve) => {
    _pendingResolve = resolve;
    _saveTimer = setTimeout(() => resolve(enqueue()), delay);
  });
}

/** The look saved on the person's account, or null when they have none yet. */
export function lookFromAccount(user) {
  const look = user?.preferences?.look;
  return look && typeof look === 'object' ? normalizeLook(look) : null;
}

export function _resetLightSheetStateForTesting(loaded = false) {
  _lightSheetLoaded = loaded;
  _lightSheetPromise = null;
}

export function _resetForTests() {
  _darkQuery = null;
  _applied = null;
  _sun = null;
  _owner = '';
  _lightSheetLoaded = false;
  _lightSheetPromise = null;
  clearTimeout(_sunTimer);
  const win = typeof window === 'undefined' ? null : window;
  _cancelSwitchRelease(win);
  _cancelPersistShellTokens(win);
  if (typeof document !== 'undefined') document.documentElement?.classList?.remove('kb-theme-switching');
  cancelPendingSave();
}
