// The index behind "Search settings": every page, tab and setting of the Settings window, read at
// build time from management-window.html, the one source of the window's markup. Each entry keeps
// the i18n keys of its name and description, so results show in the person's language, and where
// it lives (section, pane, an anchor inside the pane), so a result opens and highlights it. Built
// from the markup on every build and test run, it cannot fall behind a new row. What JS draws into
// an empty mount is listed by hand in settings-index-extra.js; a test holds both together.
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parse } from 'parse5';

const HERE = dirname(fileURLToPath(import.meta.url));
const MGMT_HTML = join(HERE, '..', 'src', 'windows', 'management-window.html');

const attr = (el, name) => el.attrs?.find((a) => a.name === name)?.value;
const has = (el, name) => attr(el, name) !== undefined;
const classes = (el) => (attr(el, 'class') || '').split(/\s+/).filter(Boolean);
const hasClass = (el, c) => classes(el).includes(c);
const kids = (el) => (el.tagName === 'template' ? el.content.childNodes : el.childNodes || []);
const isEl = (n) => Boolean(n.tagName);

function* walk(node) {
  for (const k of kids(node)) {
    if (!isEl(k)) continue;
    yield k;
    yield* walk(k);
  }
}

const text = (el) =>
  kids(el)
    .map((n) => (n.nodeName === '#text' ? n.value : isEl(n) && n.tagName !== 'svg' ? text(n) : ''))
    .join('')
    .replace(/\s+/g, ' ')
    .trim();

/** The element's own words as [key, English]: its data-i18n, or the first child that carries one. */
function words(el) {
  if (!el) return null;
  const own = attr(el, 'data-i18n');
  if (own) return [own, text(el)];
  for (const d of walk(el)) {
    const k = attr(d, 'data-i18n');
    if (k && !isDesc(d)) return [k, text(d)];
  }
  return null;
}

// a line under a name, not a name: "…-desc", "…-hint", a <p>, a muted line that is not bold
const isDesc = (el) => {
  const c = attr(el, 'class') || '';
  return (
    /(desc|hint|meta|why|help|note|-sub\b)/.test(c) ||
    (/muted/.test(c) && !/bold/.test(c)) ||
    ['p', 'small'].includes(el.tagName)
  );
};

function up(el, test) {
  for (let p = el.parentNode; p && isEl(p); p = p.parentNode) if (test(p)) return p;
  return null;
}

const CONTROL_TYPES = new Set([
  'checkbox',
  'range',
  'text',
  'number',
  'email',
  'url',
  'password',
  'time',
  'color',
  'tel',
  'date',
]);
const HEADINGS = new Set(['h3', 'h4', 'summary', 'legend']);
const HEADING_CLASS =
  /\b(invite-title|nt-card-title|nt-section-head|users-bar-title|account-h|mgmt-card-intro-title|card-head-title)\b/;
// words that say what a button does to the page, not which setting it is
const GENERIC =
  /^(\W*\s*)?(refresh|save|cancel|test|copy|preview|reset|all|today|previous month|next month|stop|pause|resume|export|rename|delete|close|open|search|filter|sort:?|\+ add|add|apply|use it|discard changes)$/i;
// pages of content (chats, a log, the machines): their headings, not their buttons
const CONTENT = new Set([
  'mgmt-pane-ai-chat',
  'mgmt-pane-ai-rag',
  'mgmt-pane-events',
  'mgmt-pane-metrics',
  'mgmt-pane-vms-list',
  'mgmt-pane-copy',
]);
const isControl = (el) =>
  (el.tagName === 'input' && CONTROL_TYPES.has(attr(el, 'type') || 'text')) ||
  el.tagName === 'select' ||
  el.tagName === 'textarea' ||
  el.tagName === 'button' ||
  (el.tagName === 'a' && hasClass(el, 'btn-pill-toggle'));

/** The title of the row a control sits in: the nearest earlier words, not a description, close by. */
function rowTitle(el) {
  for (let p = el.parentNode, n = 0; p && isEl(p) && n < 3; p = p.parentNode, n++) {
    if (hasClass(p, 'mgmt-tab-pane') || hasClass(p, 'mgmt-detail-body')) break;
    let found = null;
    for (const d of walk(p)) {
      if (d === el) break;
      const k = attr(d, 'data-i18n');
      if (k && !isDesc(d) && !isControl(d) && !up(d, isControl)) found = [k, text(d)];
    }
    if (found) return found;
  }
  return null;
}

/** What a control is called: aria-labelledby, <label for>, a wrapping <label>, its own words, the
 *  title of its row, or its aria-label. */
function controlWords(el, byId, labelFor) {
  const lb = attr(el, 'aria-labelledby');
  const viaId = lb && words(byId.get(lb.split(/\s+/)[0]));
  if (viaId) return viaId;
  const id = attr(el, 'id');
  const viaFor = id && labelFor.has(id) && words(labelFor.get(id));
  if (viaFor) return viaFor;
  const wrap = up(el, (p) => p.tagName === 'label');
  const viaWrap = wrap && words(wrap);
  if (viaWrap) return viaWrap;
  const button = el.tagName === 'button' || el.tagName === 'a';
  const own = button ? words(el) : null;
  if (own) return own;
  const row = button ? null : rowTitle(el); // a button says what it does itself
  if (row) return row;
  const aria = attr(el, 'data-i18n-aria-label') || attr(el, 'data-i18n-title');
  return aria ? [aria, attr(el, 'aria-label') || attr(el, 'title') || ''] : null;
}

/** A line under the name, from the row around it while that row holds no other control. */
function descWords(el, nameKey) {
  for (let p = el.parentNode, n = 0; p && isEl(p) && n < 3; p = p.parentNode, n++) {
    if (hasClass(p, 'mgmt-tab-pane') || hasClass(p, 'mgmt-detail-body') || hasClass(p, 'mgmt-detail-card')) break;
    const inside = [...walk(p)];
    if (inside.some((d) => d !== el && isControl(d) && !up(d, (q) => q === el))) {
      if (n > 0 || !HEADING_CLASS.test(attr(el, 'class') || '')) break;
    }
    const d = inside.find((x) => attr(x, 'data-i18n') && attr(x, 'data-i18n') !== nameKey && isDesc(x));
    if (d) return [attr(d, 'data-i18n'), text(d)];
  }
  return null;
}

/** Whether a control is left out: window buttons, tabs, filters, hidden helpers, plain verbs. */
function skipped(el, w) {
  const c = attr(el, 'class') || '';
  if (
    /\b(win-btn|mgmt-inner-tab|mgmt-sidebar-item|close-btn|wallpaper-cat-pill|tz-region-pill|ai-hf-filter-btn)\b/.test(
      c
    )
  )
    return true;
  if (has(el, 'data-search-skip') || up(el, (p) => has(p, 'data-search-skip'))) return true;
  if (attr(el, 'aria-hidden') === 'true' || attr(el, 'type') === 'search' || /search|filter/.test(attr(el, 'id') || ''))
    return true;
  return Boolean(w && GENERIC.test(w[1]));
}

/**
 * Reads the window's markup into the index.
 * @param {string} html management-window.html
 * @returns {{places: Array<Array<string|number>>, entries: Array<Array<string|number>>, unlabelled: string[], mounts: Array<[string, number, number]>}}
 */
export function extractSettingsIndex(html) {
  const doc = parse(String(html || ''));
  const win = [...walk(doc)].find((el) => attr(el, 'id') === 'management-window');
  const out = { places: [], entries: [], unlabelled: [], mounts: [] };
  if (!win) return out;
  const inWin = [...walk(win)];
  const byId = new Map(inWin.filter((el) => attr(el, 'id')).map((el) => [attr(el, 'id'), el]));
  const labelFor = new Map(
    inWin.filter((el) => el.tagName === 'label' && attr(el, 'for')).map((el) => [attr(el, 'for'), el])
  );

  // the pages are the sidebar's entries; the tabs show one or more panes each
  const pages = inWin
    .filter(
      (el) =>
        hasClass(el, 'mgmt-sidebar-item') &&
        attr(el, 'data-mgmt-target') &&
        attr(el, 'data-mgmt-target') !== 'management-hub-view'
    )
    .map((el) => ({
      target: attr(el, 'data-mgmt-target'),
      pane: attr(el, 'data-mgmt-pane') || '',
      route: attr(el, 'data-route') || '',
      words: words(el),
      group: words(groupOf(el) || el), // the sidebar's group (setui-a): "Security" for its page "Connections"
      el,
    }));
  // pages that left the sidebar for an app (setui-b) are still found, under Apps: Kib's settings
  // (opened in Kib's window, management.js openInApp) and Performance's page
  for (const [target, pane, key, en] of LEFT_PAGES)
    if (inWin.some((el) => attr(el, 'id') === target))
      pages.push({ target, pane, route: '', words: [key, en], group: ['setx.apps', 'Apps'], el: null });
  // the group button of a page under it (aria-controls names the pages' box; data-more-pages the
  // older pages of a group that is one page now, setcv-a), or the page itself
  function groupOf(el) {
    const box = up(el, (p) => hasClass(p, 'mgmt-sidebar-pages'));
    const id = box && attr(box, 'id');
    return id ? inWin.find((b) => attr(b, 'aria-controls') === id || attr(b, 'data-more-pages') === id) : null;
  }
  const tabs = inWin
    .filter((el) => hasClass(el, 'mgmt-inner-tab'))
    .map((el) => ({
      panes: (attr(el, 'data-tab-panes') || attr(el, 'data-tab-target') || '').split(/\s+/).filter(Boolean),
      words: words(el),
      route: attr(el, 'data-route') || '',
      flags: (has(el, 'data-admin-only') ? 1 : 0) | (has(el, 'hidden') ? 4 : 0),
    }));
  const general = pages.find((p) => p.route === 'general');
  const pageOf = (section, pane) =>
    pages.find((p) => p.pane && p.pane === pane) ||
    pages.find((p) => p.target === section && !p.pane) ||
    (section === 'mgmt-sec-system-group' ? general : null) ||
    pages.find((p) => p.target === section);

  const placeIdx = new Map();
  const place = (section, pane) => {
    const id = `${section}|${pane}`;
    if (placeIdx.has(id)) return placeIdx.get(id);
    const page = pageOf(section, pane);
    if (!page) return -1;
    const tab = tabs.find((t) => t.panes.includes(pane));
    const tw = tab?.words && tab.words[0] !== page.words[0] ? tab.words : ['', ''];
    out.places.push([
      section,
      pane,
      page.words[0],
      page.words[1],
      tw[0],
      tw[1],
      tab?.route || page.route,
      tab?.flags || 0,
      page.group[0] === page.words[0] ? '' : page.group[0],
      page.group[0] === page.words[0] ? '' : page.group[1],
    ]);
    placeIdx.set(id, out.places.length - 1);
    return out.places.length - 1;
  };
  // a page that is a part of its pane (setcv-e, setcv-f): what it holds is found on that page
  const partPanes = new Set(pages.map((p) => p.pane).filter(Boolean));
  const where = (el) => {
    const card = up(el, (p) => hasClass(p, 'mgmt-detail-card'));
    if (!card) return -1;
    const part = up(el, (p) => hasClass(p, 'set-part') && partPanes.has(attr(p, 'id')));
    const pane = part || up(el, (p) => hasClass(p, 'mgmt-tab-pane'));
    return place(attr(card, 'id'), pane ? attr(pane, 'id') : attr(card, 'id'));
  };
  const seen = new Set();
  const add = (kind, w, at, el, d) => {
    if (at < 0 || seen.has(`${at}|${w[0]}`)) return;
    seen.add(`${at}|${w[0]}`);
    const flags = el && (has(el, 'data-admin-only') || up(el, (p) => has(p, 'data-admin-only'))) ? 1 : 0;
    const anchor = !el
      ? ''
      : attr(el, 'id')
        ? `#${attr(el, 'id')}`
        : attr(el, 'data-i18n') === w[0]
          ? ''
          : `[data-i18n="${w[0]}"]`;
    out.entries.push([kind, w[0], w[1], d?.[0] || '', d?.[1] || '', at, anchor, flags]);
  };

  // the sidebar's entries in order: each page, and each group of several pages, found as its first page
  for (const el of inWin.filter((x) => hasClass(x, 'mgmt-sidebar-item'))) {
    const page = pages.find((p) => p.el === el);
    if (page) {
      const before = out.entries.length;
      add('p', page.words, place(page.target, page.pane || page.target), null, null);
      // a page for administrators only (Updates, setcv-b): found only by them
      if (out.entries.length > before && has(el, 'data-admin-only')) out.entries[before][7] |= 1;
    }
    const box = attr(el, 'aria-controls') && byId.get(attr(el, 'aria-controls'));
    const first = box && pages.find((p) => up(p.el, (x) => x === box));
    if (first) add('p', words(el), place(first.target, first.pane || first.target), null, null);
  }
  for (const page of pages.filter((p) => !p.el))
    add('p', page.words, place(page.target, page.pane || page.target), null, null);
  for (const tab of tabs) {
    const first = byId.get(tab.panes[0]);
    if (tab.words && first) add('t', tab.words, where(kids(first).find(isEl) || first), null, null);
  }
  const mounts = [];
  for (const el of inWin) {
    const card = up(el, (p) => hasClass(p, 'mgmt-detail-card'));
    if (!card) continue;
    const paneId = attr(up(el, (p) => hasClass(p, 'mgmt-tab-pane')) || card, 'id');
    const tag = el.tagName;
    if ((HEADINGS.has(tag) || HEADING_CLASS.test(attr(el, 'class') || '')) && words(el)) {
      add('g', words(el), where(el), el, descWords(el, words(el)[0]));
      continue;
    }
    if (attr(el, 'role') !== 'radiogroup' && !isControl(el)) {
      if (attr(el, 'id') && /(-card|-mount|-slot|-panel)$/.test(attr(el, 'id')) && !kids(el).some(isEl))
        mounts.push(el);
      continue;
    }
    if (attr(el, 'role') !== 'radiogroup' && (up(el, (p) => attr(p, 'role') === 'radiogroup') || CONTENT.has(paneId)))
      continue;
    const w = controlWords(el, byId, labelFor);
    if (skipped(el, w)) continue;
    if (w?.[0]) add('s', w, where(el), el, descWords(el, w[0]));
    else if (tag !== 'button' || attr(el, 'id')) out.unlabelled.push(attr(el, 'id') || `${tag} in ${paneId}`);
  }
  // an empty mount that code fills: settings-extra.js names what it holds (a test holds the two together)
  for (const m of mounts)
    out.mounts.push([
      attr(m, 'id'),
      where(m),
      has(m, 'data-admin-only') || up(m, (p) => has(p, 'data-admin-only')) ? 1 : 0,
    ]);
  return out;
}

/** Sections whose sidebar page left for an app (setui-b): section, pane, name key and English. */
export const LEFT_PAGES = [
  ['mgmt-sec-ai', '', 'mgmt.sidebar_kib', 'Kib'],
  ['mgmt-sec-activity', '', 'mgmt.sidebar_activity', 'Performance'],
  ['mgmt-sec-system-group', 'mgmt-pane-notifications', 'mgmt.sidebar_notifications', 'Notifications'],
];

const VIRTUAL_ID = 'virtual:settings-index';
const RESOLVED_ID = '\0' + VIRTUAL_ID;

/** Vite / Vitest plugin exposing virtual:settings-index (the entries as its default export). */
export function settingsIndexPlugin() {
  return {
    name: 'kiboto-settings-index',
    enforce: 'pre',
    resolveId: (id) => (id === VIRTUAL_ID ? RESOLVED_ID : null),
    load(id) {
      if (id !== RESOLVED_ID) return null;
      this.addWatchFile?.(MGMT_HTML);
      const { places, entries, mounts } = extractSettingsIndex(readFileSync(MGMT_HTML, 'utf8'));
      const at = Object.fromEntries(mounts.map(([id, place, flags]) => [id, [place, flags]]));
      return [
        `export const places = ${JSON.stringify(places)};`,
        `export const entries = ${JSON.stringify(entries)};`,
        `export const mounts = ${JSON.stringify(at)};`,
      ].join('\n');
    },
  };
}

export const readManagementHtml = () => readFileSync(MGMT_HTML, 'utf8');
