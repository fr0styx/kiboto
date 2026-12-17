// What the first frame of a refresh needs that the page cannot know yet (instant refresh): the icons
// this person's rights hid, whether the Hardware button, the UPS pill and Kib's face show, the drive
// grid's height, the person's name and initial, the desktop's words in their language and the cards of
// the app widgets (mkt-o). Kept for
// the person whose desktop this browser holds (kiboto_desktop_owner); drawKept() puts it in at
// start-up, before the first paint (index.html's main script holds the paint: blocking="render").
// Layout facts and words only, never a reading; whatever is wrong for a moment is put right by the
// code that decides it, as before. Lazy modules report through the event bus (boot:*), so they need
// not import this first-load module.
import { KibotoEventBus } from './event-bus.js';
import { isPhone } from './device.js';

const STORE = 'kiboto_boot_hints'; // gitleaks:allow (a storage key name)
const OWNER = 'kiboto_desktop_owner'; // gitleaks:allow (a storage key name)
const ID = /^[\w-]+$/;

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

/** Whether the weather card has a place to show (widgets.js asks for one otherwise). */
function weatherPlaceSet() {
  try {
    const c = JSON.parse(store()?.getItem('kiboto_widgets_config') || '{}') || {};
    return Boolean(
      c.weatherAuto || String(c.weatherCity || '').trim() || (c.weatherLat != null && c.weatherLon != null)
    );
  } catch {
    return false;
  }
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
  const { hide, tall, on, me, words, apps, ai } = readHints();
  // the app widgets drawn last time keep their room from the first frame (app-widgets.js fills them)
  const box = $('desktop-widgets-container');
  for (const a of Array.isArray(apps) ? apps : []) if (box && ID.test(a?.k)) box.append(appBox(doc, a));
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
  if (flags.includes('ups')) $('topbar-ups-pill')?.classList.remove('hidden');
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
  let lang = '';
  try {
    lang = store()?.getItem('kiboto_language') || '';
  } catch {
    /* no storage: the page's own words */
  }
  const select = /** @type {HTMLSelectElement | null} */ ($('suite-lang-select'));
  if (select && [...select.options].some((o) => o.value === lang)) select.value = lang;
  if (!words || words.lang !== lang) return;
  for (const el of doc.querySelectorAll(WORDED)) {
    const word = words.t?.[el.getAttribute('data-i18n') || ''];
    if (typeof word === 'string' && word && el.childElementCount === 0) el.textContent = word;
  }
}

KibotoEventBus.on('boot:shown', (/** @type {{name: string, shown: boolean}} */ e) => noteShown(e.name, e.shown));
KibotoEventBus.on('boot:tall', (/** @type {{id: string, px: number}} */ e) => noteTall(e.id, e.px));
KibotoEventBus.on('boot:apps', (/** @type {object[]} */ a) => write({ apps: a.length ? a : undefined }));
KibotoEventBus.on('boot:me', (/** @type {{n: string, l: string, c: string}} */ e) => noteMe(e));
KibotoEventBus.on('boot:ai', (/** @type {string} */ label) => write({ ai: label || undefined }));
if (typeof window !== 'undefined') {
  window.addEventListener('kiboto:lang-changed', (e) => noteWords(/** @type {CustomEvent} */ (e).detail?.lang));
}
