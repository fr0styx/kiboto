// What the first frame of a refresh needs that the page cannot know yet (instant refresh): the icons
// this person's rights hid, whether the Hardware button, the UPS pill and Kib's face show, the drive
// grid's height, the person's name and initial, the desktop's words in their language, the cards of the
// app widgets (mkt-o) and the machine's case on the Settings icon. Kept for the person whose desktop
// this browser holds (kiboto_desktop_owner); drawKept() puts it in at start-up, before the first paint
// (index.html's main script holds the paint: blocking="render"). Layout facts and words only, never a
// reading; whatever is wrong for a moment is put right by the code that decides it, as before. Lazy
// modules report through the event bus (boot:*), so they need not import this first-load module.
import { KibotoEventBus } from './event-bus.js';
import { isCompact, isPhone } from './device.js';
import { readDockPrefsFromStorage, resolveEffectiveRect } from './window-geometry.js';

const STORE = 'kiboto_boot_hints'; // gitleaks:allow (a storage key name)
const OWNER = 'kiboto_desktop_owner'; // gitleaks:allow (a storage key name)
export const TAB_SESSION_KEY = 'kiboto_tab_session_v3'; // gitleaks:allow (a storage key name)
export const WIN_SEED_KEY = 'kiboto_win_seed_v3'; // gitleaks:allow (a storage key name)
const ID = /^[\w-]+$/;
/** @type {ReturnType<typeof setTimeout> | null} */
let _hydrateTimer = null;
let _dockHintsDone = false;
// the window restore (window-session.js) owns the shells once it starts: they stay until each window is
// up, not the 3 s of the failsafe (a slow machine showed a window's place empty, then the window again)
let _claimed = false;
/** @type {ReturnType<typeof setTimeout> | null} */
let _claimTimer = null;
// windows still on their way after the restore ended: their shells and dock places stay until they are up
/** @type {Set<string>} */
const _waiting = new Set();

/** @returns {Storage | null} */
function sessionStore() {
  try {
    return globalThis.sessionStorage || null;
  } catch {
    return null;
  }
}

/** @returns {Storage | null} */
function store() {
  try {
    return globalThis.localStorage || null;
  } catch {
    return null;
  }
}

/** The hints kept for the person this browser holds now ({} for anyone else, or none). */
export function readHints() {
  const s = store();
  try {
    const owner = s?.getItem(OWNER);
    const h = JSON.parse(s?.getItem(STORE) || 'null');
    return owner && h && typeof h === 'object' && h.u === owner ? h : {};
  } catch {
    return {};
  }
}

function write(change) {
  const s = store();
  const owner = s?.getItem(OWNER);
  if (!s || !owner) return;
  const was = readHints();
  const text = JSON.stringify({ ...was, ...change, u: owner });
  if (text === JSON.stringify({ ...was, u: owner })) return;
  try {
    s.setItem(STORE, text);
  } catch {
    /* storage full or off: the next refresh draws from the defaults */
  }
}

/** A part that shows or not (hw: the Hardware button, ups: the UPS pill, nokib: Kib's face put away). */
export function noteShown(name, shown) {
  const on = (readHints().on || []).filter((/** @type {string} */ n) => n !== name);
  write({ on: shown ? [...on, name].sort() : on });
}

/** The desktop icons hidden from this person. */
export function noteHidden(hide) {
  if (isPhone()) return;
  write({ hide: [...hide].sort() });
}

/** The drawn height of a part whose size follows the machine (the drive temperatures grid). */
export function noteTall(id, px) {
  write({ tall: { ...readHints().tall, [id]: px } });
}

/** The person's name, initial and its colour (a picture is not kept: its address is signed). */
export function noteMe(me) {
  write({ me: { n: String(me.n || ''), l: String(me.l || ''), c: String(me.c || '') } });
}

/** The desktop's parts with words of their own: the top bar, the widgets, the icons. */
const WORDED = 'header [data-i18n], #desktop-widgets-container [data-i18n], #desktop-icons-container [data-i18n]';

/** The desktop's words in the language just applied (none kept for English, the page's own). */
export function noteWords(lang, doc = document) {
  if (!lang || lang === 'en') return write({ words: undefined });
  /** @type {Record<string, string>} */
  const t = {};
  for (const el of doc.querySelectorAll(WORDED)) t[el.getAttribute('data-i18n') || ''] = el.textContent || '';
  write({ words: { lang, t } });
}

/** The person's widget choices as widgets.js keeps them ({} when none or unreadable). */
function widgetsConfig() {
  try {
    const c = JSON.parse(store()?.getItem('kiboto_widgets_config') || '{}');
    return c && typeof c === 'object' ? c : {};
  } catch {
    return {};
  }
}

/** Whether the weather card has a place to show (widgets.js asks for one otherwise). */
function weatherPlaceSet() {
  const c = widgetsConfig();
  return Boolean(c.weatherAuto || String(c.weatherCity || '').trim() || (c.weatherLat != null && c.weatherLon != null));
}

/**
 * The widgets in the person's order (app widgets among the built-in ones) and at the sizes picked,
 * as widgets.js puts them (widget-names.js placeWidgets, the sizes' classes), from the first frame.
 */
function placeWidgetsKept(box) {
  const c = widgetsConfig();
  const order = Array.isArray(c.order) ? c.order.filter((id) => typeof id === 'string' && ID.test(id)) : [];
  const idOf = (/** @type {Element} */ el) => {
    const raw = el.id.replace(/^widget-/, '');
    return raw.startsWith('app-') ? raw : raw.replace(/-/g, '_');
  };
  if (order.length) {
    [...box.children]
      .map((el, i) => {
        const at = order.indexOf(idOf(el));
        return /** @type {[number, Element]} */ ([at >= 0 ? at : (idOf(el).startsWith('app-') ? 2e6 : 1e6) + i, el]);
      })
      .sort((a, b) => a[0] - b[0])
      .forEach(([, el]) => box.append(el));
  }
  for (const [id, size] of Object.entries(c.sizes && typeof c.sizes === 'object' ? c.sizes : {})) {
    const el = ID.test(id) && !id.startsWith('app-') && box.querySelector(`#widget-${id.replace(/_/g, '-')}`);
    if (el && (size === 'small' || size === 'large')) el.classList.add(`wsz-${size}`);
  }
}

/** How the UPS widget can stand (ups-reading.js), and whether it then shows a reading. */
const UPS_STATES = { none: false, unreachable: false, unreadable: false, battery: true, mains: true };

/** @returns {string} the language chosen in this browser ('' while it follows the browser's own) */
const langKept = () => _get(store(), 'kiboto_language');

/** The UPS widget as drawn: its state, and its words in the language they were drawn in. */
function noteUps(e) {
  write({ ups: { s: e.state, b: e.badge, l: e.line, a: e.act, lang: langKept() } });
}

/** Whether this tab still holds numbers it may show (widgets.js keepNumbers: 10 minutes at most). */
function numbersFresh() {
  try {
    const age = Date.now() - JSON.parse(_get(sessionStore(), `kiboto_last_numbers:${_get(store(), OWNER)}`)).at;
    return age >= 0 && age <= 600000;
  } catch {
    return false;
  }
}

/**
 * The UPS widget as it last stood (ups-widget.js draws the same parts, and takes these over). "Online"
 * and "on battery" are readings: only while this tab's numbers may be shown, else a dash until they come.
 */
function drawUpsKept(doc, kept) {
  const card = doc.getElementById('widget-ups-gauge');
  if (!card || !Object.hasOwn(UPS_STATES, kept?.s) || kept.lang !== langKept()) return;
  const reads = UPS_STATES[/** @type {keyof typeof UPS_STATES} */ (kept.s)];
  const badge = doc.getElementById('w-ups-badge');
  const [b, l, a] = [kept.b, kept.l, kept.a].map((w) => (typeof w === 'string' ? w.slice(0, 200) : ''));
  if (!reads && !l) return;
  card.dataset.ups = kept.s;
  if (badge && b && (!reads || numbersFresh())) badge.textContent = b;
  if (reads) return;
  // the top bar's pill says the same words for a UPS that cannot be read: its neighbours stay put
  const pill = doc.getElementById('topbar-ups-text');
  const dot = doc.getElementById('topbar-ups-dot');
  if (pill && b) pill.textContent = b;
  if (dot) dot.style.background = 'var(--warn)';
  const box = card.appendChild(doc.createElement('div'));
  box.className = 'ups-w-empty';
  box.dataset.key = `${l}|${a}`;
  const line = box.appendChild(doc.createElement('span'));
  line.className = 'ups-w-line';
  line.textContent = l;
  if (!a) return;
  const btn = box.appendChild(doc.createElement('button'));
  btn.type = 'button';
  btn.className = 'btn-pill-toggle is-small';
  btn.dataset.upsSetup = '';
  btn.textContent = a;
}

/** An app's widget card as app-widgets.js draws it: its title and its frame's room (same markup). */
function appBox(doc, a) {
  const el = doc.createElement('div');
  el.className = 'desktop-widget app-widget';
  el.id = `widget-app-${a.k}`;
  const head = el.appendChild(doc.createElement('div'));
  head.className = 'widget-header';
  const title = head.appendChild(doc.createElement('span'));
  title.className = 'widget-title';
  title.textContent = String(a.t || '');
  const frame = el.appendChild(doc.createElement('div'));
  frame.className = 'aw-frame';
  frame.dataset.live = '';
  frame.style.height = `${a.h > 0 && a.h < 400 ? a.h : 96}px`;
  return el;
}

function addStyle(doc, id, css) {
  const style = doc.createElement('style');
  style.id = id;
  style.textContent = css;
  doc.head.appendChild(style);
}

/** Puts in, on a signed-in page, what was kept for this person; runs before the first paint. */
export function drawKept(doc = document) {
  const root = doc.documentElement;
  if (!root.classList.contains('has-auth-session')) return;
  // nothing animates until the first numbers are drawn (widgets.js), 3 s at most
  root.classList.add('kb-booting');
  setTimeout(() => root.classList.remove('kb-booting'), 3000);
  const $ = (/** @type {string} */ id) => doc.getElementById(id);
  if (!weatherPlaceSet()) {
    const body = $('w-weather-body');
    const ask = $('w-weather-ask');
    const city = $('w-weather-city');
    if (body) body.style.display = 'none';
    if (ask) ask.hidden = false;
    if (city) city.hidden = true;
  }
  const { hide, tall, on, me, words, apps, ai, aiRoom } = readHints();
  // the app widgets drawn last time keep their room from the first frame (app-widgets.js fills them)
  const box = $('desktop-widgets-container');
  for (const a of Array.isArray(apps) ? apps : []) if (box && ID.test(a?.k)) box.append(appBox(doc, a));
  if (box) placeWidgetsKept(box);
  drawUpsKept(doc, readHints().ups);
  const phone = isPhone();
  // the icons hidden last time stay out until the account is read (desktop-icons.js takes this away)
  if (!phone) {
    const css = (Array.isArray(hide) ? hide : [])
      .filter((id) => typeof id === 'string' && ID.test(id))
      .map((id) => `#desktop-icons-container #${id}{display:none}`)
      .join('');
    if (css) addStyle(doc, 'kiboto-icons-early-style', css);
  }
  // the drive grid keeps its room until the first numbers fill it (widgets.js takes this away)
  const grid = tall ? Number(tall['w-drive-temp-grid']) : NaN;
  if (grid >= 0)
    addStyle(
      doc,
      'kiboto-tall-early-style',
      `#w-drive-temp-grid{box-sizing:border-box;height:${grid}px;overflow:hidden}`
    );
  const flags = Array.isArray(on) ? on : [];
  const hw = $('hw-drawer-btn');
  const kib = $('kib-buddy');
  if (flags.includes('hw') && hw) hw.hidden = false;
  for (const [k, pid] of [
    ['ups', 'topbar-ups-pill'],
    ['unraid-array', 'unraid-array-pill'],
    ['unraid-parity', 'unraid-parity-pill'],
    ['unraid-mover', 'unraid-mover-pill'],
  ]) {
    if (flags.includes(k)) $(pid)?.classList.remove('hidden');
  }
  if (flags.includes('sec')) {
    const secPill = $('topbar-security-pill');
    if (secPill) {
      secPill.classList.remove('hidden');
      if (flags.includes('sec-att')) secPill.classList.add('is-attention');
    }
  }
  if (!phone && flags.includes('nokib') && kib) kib.hidden = true;
  const name = $('topbar-user-display-name');
  const initial = $('topbar-user-avatar-initial');
  if (me?.n && name) name.textContent = me.n;
  if (me?.l && initial) initial.textContent = me.l;
  if (me?.c && initial?.parentElement) initial.parentElement.dataset.avatarColor = me.c;
  const aiText = $('topbar-ai-accel-text');
  if (typeof ai === 'string' && ai && aiText) aiText.textContent = ai;
  // the room of its widest label (widgets.js keepAiRoom): the pills left of it stay put when it changes
  if (aiText && Number.isFinite(aiRoom) && aiRoom > 0 && aiRoom < 400) aiText.style.minWidth = `${aiRoom}px`;
  let lang = '';
  try {
    lang = store()?.getItem('kiboto_language') || '';
  } catch {
    /* no storage: the page's own words */
  }
  const select = /** @type {HTMLSelectElement | null} */ ($('suite-lang-select'));
  if (select && [...select.options].some((o) => o.value === lang)) select.value = lang;
  if (words && words.lang === lang) {
    for (const el of doc.querySelectorAll(WORDED)) {
      const word = words.t?.[el.getAttribute('data-i18n') || ''];
      if (typeof word === 'string' && word && el.childElementCount === 0) el.textContent = word;
    }
  }
  drawWindowShells(doc);
}

function _get(s, k) {
  try {
    return s?.getItem(k) || '';
  } catch {
    return '';
  }
}

function _readValidatedSession(doc) {
  const root = doc?.documentElement;
  if (
    !root?.classList.contains('has-auth-session') ||
    root.classList.contains('auth-required') ||
    root.classList.contains('is-desktop-locked') ||
    isPhone() ||
    isCompact()
  )
    return null;
  const b = doc.body?.classList;
  const qs = typeof window !== 'undefined' ? window.location?.search || '' : '';
  if (
    b?.contains('lcd-direct') ||
    b?.contains('vm-console-direct') ||
    /(?:^|[?&])(?:mode=(?:lcd|vm-console)|lcd_token=)(?:&|$)/.test(qs)
  )
    return null;
  const ls = store();
  const ownerId = _get(ls, OWNER);
  if (!ownerId) return null;
  const ss = sessionStore();
  const t1 = _get(ss, TAB_SESSION_KEY);
  const raw = t1 || _get(ls, WIN_SEED_KEY);
  if (!raw) return null;
  let ses;
  try {
    ses = JSON.parse(raw);
  } catch {
    if (t1) {
      try {
        ss?.removeItem(TAB_SESSION_KEY);
      } catch {}
    }
    return null;
  }
  if (!ses || typeof ses !== 'object' || ses.v !== 3) return null;
  if (!ses.whoId || ses.whoId !== ownerId) {
    try {
      ss?.removeItem(TAB_SESSION_KEY);
    } catch {}
    return null;
  }
  return ses;
}

function _safeIcon(ic) {
  if (typeof ic !== 'string' || !ic) return '';
  if (/^(?:#i-|\/zi-sprite\.svg#)[\w-]+$/.test(ic)) return ic;
  return ID.test(ic) ? `/zi-sprite.svg#${ic}` : '';
}

const CLS = /^[a-z][\w-]{0,40}$/i;
const ATTR = /^[\w .,#%-]{1,40}$/;
const PATH = /^[\d\s.,a-z+-]{1,600}$/i;
const SVG_ATTRS = ['viewBox', 'width', 'height', 'fill', 'stroke', 'stroke-width', 'stroke-linecap', 'stroke-linejoin'];
const _tokens = (/** @type {any} */ v) => (typeof v === 'string' ? v.split(' ').filter((c) => CLS.test(c)) : []);

/** The title bar as the window drew it (window-state.js faceOf), checked again: words, class names,
 *  a sprite icon or the plain path of an inline one. @param {any} f */
function _face(f) {
  if (!f || typeof f !== 'object' || !Array.isArray(f.parts) || f.parts.length > 4) return null;
  const parts = f.parts
    .filter((/** @type {any} */ p) => p && typeof p === 'object')
    .map((/** @type {any} */ p) => ({
      svg: p.svg ? 1 : 0,
      cls: _tokens(p.cls).join(' '),
      text: typeof p.text === 'string' ? p.text.slice(0, 120) : '',
      href: p.href,
      attrs: p.attrs && typeof p.attrs === 'object' ? p.attrs : {},
      d: Array.isArray(p.d)
        ? p.d.filter((/** @type {any} */ x) => typeof x === 'string' && PATH.test(x)).slice(0, 4)
        : [],
    }));
  return { cls: _tokens(f.cls), parts, focus: Number.isInteger(f.focus) ? f.focus : -1 };
}

/** @param {Document} doc @param {any} part */
function _icon(doc, part) {
  const href = _safeIcon(part.href);
  if (!href && !part.d?.length) return null;
  const ns = 'http://www.w3.org/2000/svg';
  const svg = doc.createElementNS(ns, 'svg');
  svg.setAttribute('class', part.cls || '');
  svg.setAttribute('aria-hidden', 'true');
  for (const a of SVG_ATTRS) {
    const v = part.attrs?.[a];
    if (typeof v === 'string' && ATTR.test(v)) svg.setAttribute(a, v);
  }
  if (href) {
    const use = doc.createElementNS(ns, 'use');
    use.setAttribute('href', href);
    svg.appendChild(use);
  }
  for (const d of href ? [] : part.d) {
    const path = doc.createElementNS(ns, 'path');
    path.setAttribute('d', d);
    svg.appendChild(path);
  }
  return svg;
}

/** Paints inert Frame-0 window shells from TabSessionV3 (Tier 1 sessionStorage, fallback Tier 2 seed). */
export function drawWindowShells(doc = document) {
  clearAllWindowShells(doc);
  _dockHintsDone = false;
  _claimed = false;
  const ses = _readValidatedSession(doc);
  const wins = ses?.windows && typeof ses.windows === 'object' ? ses.windows : null;
  const zOrder = Array.isArray(ses?.zOrder) ? ses.zOrder : [];
  if (!wins || !zOrder.length || !doc.body) return 0;
  const dockPrefs = readDockPrefsFromStorage(store());
  const vp = {
    w: (typeof window !== 'undefined' && window.innerWidth) || 1440,
    h: (typeof window !== 'undefined' && window.innerHeight) || 900,
  };
  const mk = (/** @type {string} */ tag, /** @type {string} */ cls) => {
    const n = doc.createElement(tag);
    n.className = cls;
    return n;
  };
  let mounted = 0;
  zOrder.forEach((id, idx) => {
    if (typeof id !== 'string' || id === 'notif' || !ID.test(id)) return;
    const rec = wins[id];
    if (!rec || typeof rec !== 'object' || rec.minimized) return;
    const snapped = Boolean(rec.maximized || (typeof rec.snapped === 'string' && rec.snapped));
    if (!snapped && !(Number(rec.preferredRect?.width) > 0 && Number(rec.preferredRect?.height) > 0)) return;
    const r = resolveEffectiveRect(rec, vp, dockPrefs);
    const chrome = rec.chrome === 'mgmt' || rec.chrome === 'transparent' ? rec.chrome : 'std';
    const el = mk('div', `os-window kb-window-shell kb-shell-${chrome}${id === ses.focusedId ? ' active-window' : ''}`);
    el.dataset.kbShell = '1';
    el.dataset.windowId = id;
    el.setAttribute('aria-hidden', 'true');
    el.inert = true;
    el.setAttribute('inert', '');
    el.style.left = `${r.left}px`;
    el.style.top = `${r.top}px`;
    el.style.width = `${r.width}px`;
    el.style.height = `${r.height}px`;
    el.style.zIndex = String(1000 + idx);
    const hdr = mk('div', 'os-window-header');
    const tw = mk('div', chrome === 'mgmt' ? 'os-window-title mgmt-header-title' : 'os-window-title');
    const face = _face(rec.face);
    if (face && chrome === 'std') el.classList.add(...face.cls);
    for (const part of face?.parts || [{ svg: 1, cls: 'ic', href: rec.icon }, { text: rec.title }]) {
      if (part.svg) {
        const svg = _icon(doc, part);
        if (svg) tw.appendChild(svg);
        continue;
      }
      const lbl = doc.createElement('span');
      if (part.cls) lbl.className = part.cls;
      lbl.textContent = String(part.text || '');
      tw.appendChild(lbl);
    }
    const ctrls = mk('div', 'os-window-controls');
    ['min-btn', 'max-btn', 'close-btn'].forEach((c, i) =>
      ctrls.appendChild(mk('span', `win-btn ${c}${face?.focus === i ? ' kb-shell-focus' : ''}`))
    );
    hdr.append(tw, ctrls);
    el.append(hdr, mk('div', 'kb-shell-body'));
    doc.body.appendChild(el);
    mounted++;
  });
  if (mounted) {
    doc.documentElement.classList.add('kb-win-hydrating');
    if (_hydrateTimer) clearTimeout(_hydrateTimer);
    _hydrateTimer = setTimeout(() => {
      _hydrateTimer = null;
      if (_claimed) return; // the restore is under way: it ends the gate and takes the shells away itself
      clearAllWindowShells(doc);
      finishWindowHydrating(doc);
    }, 3000);
  }
  return mounted;
}

/** Removes a single pre-hydration window shell once its real window mounts. */
export function removeWindowShell(id, doc = document) {
  if (typeof id !== 'string' || !ID.test(id)) return;
  doc.querySelector(`[data-kb-shell="1"][data-window-id="${id}"]`)?.remove();
  if (!_waiting.delete(id) || _waiting.size) return;
  // the last window on its way is up (or will not come): the dock keeps only the windows that are there
  _endClaim();
  KibotoEventBus.emit('boot:shells-done');
}

/** Removes all pre-hydration window shells from the document. */
export function clearAllWindowShells(doc = document) {
  doc.querySelectorAll('[data-kb-shell="1"]').forEach((el) => el.remove());
  _waiting.clear();
  _endClaim();
}

function _endClaim() {
  _claimed = false;
  if (_claimTimer) clearTimeout(_claimTimer);
  _claimTimer = null;
}

/**
 * The window restore starts: from here it ends the gate and takes the shells away (windowSession's
 * teardownShells), the 3 s failsafe stands down. A restore that never ends is cut off after `ms`.
 */
export function claimWindowShells(doc = document, ms = 20000) {
  _claimed = true;
  if (_claimTimer) clearTimeout(_claimTimer);
  _claimTimer = setTimeout(() => {
    _claimTimer = null;
    const had = _waiting.size > 0;
    clearAllWindowShells(doc);
    finishWindowHydrating(doc);
    if (had) KibotoEventBus.emit('boot:shells-done');
  }, ms);
}

/**
 * The restore ended with some windows still loading (`ids`): their shells and their places in the dock
 * stay until each is up (removeWindowShell), the other shells go and the gate ends.
 * @param {string[]} ids
 */
export function keepWindowShells(ids, doc = document) {
  _waiting.clear();
  for (const id of ids) {
    if (typeof id === 'string' && ID.test(id) && doc.querySelector(`[data-kb-shell="1"][data-window-id="${id}"]`))
      _waiting.add(id);
  }
  doc.querySelectorAll('[data-kb-shell="1"]').forEach((el) => {
    if (!_waiting.has(/** @type {HTMLElement} */ (el).dataset.windowId || '')) el.remove();
  });
  if (!_waiting.size) _endClaim();
  finishWindowHydrating(doc);
  return [..._waiting];
}

/** Ends the Frame-0 window hydration gate and cancels the 3 s failsafe timer. */
export function finishWindowHydrating(doc = document) {
  const wasActive =
    !_dockHintsDone || Boolean(_hydrateTimer) || Boolean(doc?.documentElement?.classList?.contains('kb-win-hydrating'));
  if (_hydrateTimer) {
    clearTimeout(_hydrateTimer);
    _hydrateTimer = null;
  }
  _dockHintsDone = true;
  doc?.documentElement?.classList?.remove('kb-win-hydrating');
  if (wasActive) KibotoEventBus.emit('boot:shells-done');
}

/** Pre-hydration dock running/minimized hints from TabSessionV3 for Frame-0 DockManager.render(). */
export function readBootDockHints(doc = document) {
  // once the restore ended, only the windows still on their way keep their places (keepWindowShells)
  if (_dockHintsDone && !_waiting.size) return null;
  const ses = _readValidatedSession(doc);
  const wins = ses?.windows && typeof ses.windows === 'object' ? ses.windows : null;
  if (!wins) return null;
  const order = Array.isArray(ses.zOrder) ? ses.zOrder : [];
  /** @type {Record<string, { icon: string, title: string, minimized: boolean, closed: boolean }>} */
  const windows = {};
  for (const id of [...order, ...Object.keys(wins)]) {
    if (typeof id !== 'string' || id === 'notif' || !ID.test(id) || windows[id]) continue;
    if (_dockHintsDone && !_waiting.has(id)) continue;
    const rec = wins[id];
    if (rec && typeof rec === 'object') {
      windows[id] = {
        icon: _safeIcon(rec.icon),
        title: String(rec.title || ''),
        minimized: Boolean(rec.minimized),
        closed: false,
      };
    }
  }
  return Object.keys(windows).length
    ? { windows, focusedId: typeof ses.focusedId === 'string' ? ses.focusedId : null }
    : null;
}

KibotoEventBus.on('boot:shown', (/** @type {{name: string, shown: boolean}} */ e) => noteShown(e.name, e.shown));
KibotoEventBus.on('boot:tall', (/** @type {{id: string, px: number}} */ e) => noteTall(e.id, e.px));
KibotoEventBus.on('boot:ups', noteUps);
KibotoEventBus.on('boot:apps', (/** @type {object[]} */ a) => write({ apps: a.length ? a : undefined }));
KibotoEventBus.on('boot:me', (/** @type {{n: string, l: string, c: string}} */ e) => noteMe(e));
// read by the script behind the picture in index.html: here the page's own picture may be in already, and
// the browser shows that one until the other has loaded
KibotoEventBus.on('boot:case', (/** @type {string} */ pic) => write({ pic }));
KibotoEventBus.on('boot:ai', (/** @type {string} */ label) => write({ ai: label || undefined }));
KibotoEventBus.on('boot:ai-room', (/** @type {number} */ px) => write({ aiRoom: px > 0 ? px : undefined }));
for (const ev of ['auth:logout', 'auth:required', 'auth:session-locked', 'auth:locked']) {
  KibotoEventBus.on(ev, () => {
    if (typeof document !== 'undefined') {
      clearAllWindowShells(document);
      finishWindowHydrating(document);
    }
  });
}
if (typeof window !== 'undefined') {
  window.addEventListener('kiboto:lang-changed', (e) => noteWords(/** @type {CustomEvent} */ (e).detail?.lang));
}
