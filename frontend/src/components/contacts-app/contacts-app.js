/**
 * Built-in native 3-pane Contacts app.
 * Manages personal ("My contacts", strictly private) and shared ("Household", kids read-only)
 * address books backed by CardDAV SQLite (`contacts.db` on system disk — zero pool/HDD wakes),
 * with 30-day Recently Deleted, duplicate finder & atomic merge, .vcf import/export, favorites,
 * and upcoming birthdays. Loaded lazily on first open (0 B first-load budget).
 */
import { api } from '../../api.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { watchSideScroll } from '../../side-scroll.js';
import { SHORT_URL_SECS, signedUrl } from '../../signed-url.js';
import { showToast } from '../../toast.js';
import { copyText } from '../../utils.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import '../../styles/contacts-lazy.css';

await loadTexts('contacts');

export const WIN_ID = 'contacts-window';
export const DOCK_ID = 'contacts';
export const ICON = '#i-contacts';

const SAFE_PHOTO_RE = /^data:image\/(jpeg|png|webp|gif);base64,[A-Za-z0-9+/=\s]+$/i;
const SAFE_HTTP_RE = /^https?:\/\//i;
const FAV_STORAGE_KEY = 'kb.contacts.favorites';

const dm = () => /** @type {any} */ (window).DockManager;
const appTitle = () => t('ct.title', 'Contacts');

const ICONS = {
  plus: '<path d="M12 5v14M5 12h14"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M5 20a7 7 0 0 1 14 0"/>',
  users:
    '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
  contacts:
    '<rect x="4" y="3" width="16" height="18" rx="2"/><circle cx="12" cy="10" r="2.5"/><path d="M8.5 17a3.5 3.5 0 0 1 7 0"/>',
  star: '<polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>',
  cake: '<path d="M20 21v-8a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8"/><path d="M4 16s.5-1 2-1 2.5 2 4 2 2.5-2 4-2 2.5 2 4 2 2-1 2-1"/><path d="M2 21h20"/><path d="M7 8v3"/><path d="M12 8v3"/><path d="M17 8v3"/>',
  merge: '<circle cx="18" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M6 21V9a9 9 0 0 0 9 9"/>',
  trash: '<path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>',
  tag: '<path d="M20.59 13.41l-7.17 7.17a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82z"/><circle cx="7" cy="7" r="1.5"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.35-4.35"/>',
  x: '<path d="M18 6L6 18M6 6l12 12"/>',
  more: '<circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/>',
  upload:
    '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/>',
  download:
    '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/>',
  phone:
    '<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.13.96.36 1.9.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.91.34 1.85.57 2.81.7A2 2 0 0 1 22 16.92z"/>',
  mail: '<rect x="2" y="4" width="20" height="16" rx="2"/><polyline points="22 6 12 13 2 6"/>',
  edit: '<path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.12 2.12 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/>',
  copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
  chevLeft: '<polyline points="15 18 9 12 15 6"/>',
  menu: '<line x1="4" y1="7" x2="20" y2="7"/><line x1="4" y1="12" x2="20" y2="12"/><line x1="4" y1="17" x2="20" y2="17"/>',
  sort: '<path d="M3 7h12M3 12h8M3 17h4M17 6v12m0 0l-3-3m3 3l3-3"/>',
};

/** @param {keyof typeof ICONS} name @param {string} [cls] */
function svgIcon(name, cls = '') {
  const c = cls ? `ct-svg ${cls}` : 'ct-svg';
  return html`<svg class="${c}" viewBox="0 0 24 24" aria-hidden="true">${raw(ICONS[name] || '')}</svg>`;
}

/** @type {any} */
let _overview = null;
/** @type {'all' | 'contacts' | 'household'} */
let _bookFilter = 'all';
let _groupFilter = '';
let _favoritesOnly = false;
/** @type {'name' | 'last'} */
let _sortBy = 'name';
let _search = '';
/** @type {'contacts' | 'birthdays' | 'duplicates' | 'deleted'} */
let _mode = 'contacts';
let _selectedKey = ''; // `${book}:${name}`
let _editing = false;
/** @type {any} */
let _draft = null;
let _saving = false;
let _busy = false;
let _overviewSeq = 0;
let _panelSeq = 0;
let _errorMsg = '';
/** @type {any[]} */
let _duplicates = [];
/** @type {number | null} */
let _serverDupCount = null;
/** @type {any[]} */
let _deleted = [];
let _phoneDetail = false;
let _navOpen = false;
/** @type {(() => void) | null} */
let _unwatchChips = null;
/** @type {Set<string>} */
let _favorites = loadFavorites();

function loadFavorites() {
  try {
    const rawVal = window.localStorage?.getItem(FAV_STORAGE_KEY);
    if (!rawVal) return new Set();
    const parsed = JSON.parse(rawVal);
    return Array.isArray(parsed) ? new Set(parsed.filter((x) => typeof x === 'string')) : new Set();
  } catch {
    return new Set();
  }
}

function persistFavorites() {
  try {
    window.localStorage?.setItem(FAV_STORAGE_KEY, JSON.stringify([..._favorites]));
  } catch {
    // ignore storage errors in private browsing
  }
}

function isOpen() {
  return Boolean(document.getElementById(WIN_ID));
}

function cardKey(c) {
  return `${c.book}:${c.name}`;
}

function isFavorite(c) {
  if (!c) return false;
  return Boolean(c.favorite || _favorites.has(cardKey(c)));
}

function toggleFavorite(c) {
  if (!c) return;
  const k = cardKey(c);
  if (_favorites.has(k)) _favorites.delete(k);
  else _favorites.add(k);
  persistFavorites();
}

function safePhotoUrl(url) {
  return typeof url === 'string' && SAFE_PHOTO_RE.test(url) ? url : '';
}

function safeWebUrl(url) {
  const s = String(url || '').trim();
  if (!s) return '';
  if (SAFE_HTTP_RE.test(s)) return s;
  if (/^[a-z0-9][a-z0-9.-]+\.[a-z]{2,}(\/|$)/i.test(s)) return `https://${s}`;
  return '';
}

function safeMailto(email) {
  const clean = String(email || '')
    .trim()
    .split(/[?&#]/)[0];
  return clean ? `mailto:${encodeURIComponent(clean)}` : '';
}

function safeTel(phone) {
  const clean = String(phone || '')
    .trim()
    .replace(/[^0-9+*#()\-.\s]/g, '');
  return clean ? `tel:${clean}` : '';
}

function initialsOf(name) {
  const parts = String(name || '')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (!parts.length) return '?';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

function avatarColorClass(seed) {
  const s = String(seed || '');
  let h = 0;
  for (let i = 0; i < s.length; i += 1) h = (h * 31 + s.charCodeAt(i)) >>> 0;
  return `ct-av-${h % 6}`;
}

function bookMeta(id) {
  const books = Array.isArray(_overview?.books) ? _overview.books : [];
  return books.find((b) => b.id === id) || { id, count: 0, can_edit: id === 'contacts', deleted_count: 0 };
}

function bookLabel(id) {
  return id === 'household' ? t('ct.book_household', 'Household') : t('ct.book_mine', 'My contacts');
}

function activeWriteBook() {
  if (_bookFilter === 'household' && bookMeta('household').can_edit) return 'household';
  return 'contacts';
}

function targetEditableBooks() {
  if (_bookFilter === 'contacts') return ['contacts'];
  if (_bookFilter === 'household') return bookMeta('household').can_edit ? ['household'] : [];
  const out = [];
  if (bookMeta('contacts').can_edit) out.push('contacts');
  if (bookMeta('household').can_edit) out.push('household');
  return out;
}

function estimateDuplicateCount() {
  if (_serverDupCount !== null) return _serverDupCount;
  const contacts = Array.isArray(_overview?.contacts) ? _overview.contacts : [];
  const editable = new Set(targetEditableBooks());
  /** @type {Map<string, Set<string>>} */
  const buckets = new Map();
  const addKey = (bk, key, cardName) => {
    const full = `${bk}:${key}`;
    let set = buckets.get(full);
    if (!set) {
      set = new Set();
      buckets.set(full, set);
    }
    set.add(cardName);
  };
  for (const c of contacts) {
    if (!editable.has(c.book)) continue;
    const fn = String(c.fn || '')
      .trim()
      .toLowerCase();
    if (fn) addKey(c.book, `n:${fn}`, c.name);
    for (const em of c.emails || []) {
      const v = String(em.value || '')
        .trim()
        .toLowerCase();
      if (v) addKey(c.book, `e:${v}`, c.name);
    }
    for (const p of c.phones || []) {
      const digits = String(p.value || '').replace(/\D+/g, '');
      if (digits.length >= 7) addKey(c.book, `p:${digits.slice(-9)}`, c.name);
    }
  }
  /** @type {Set<string>} */
  const dupPairs = new Set();
  for (const [k, names] of buckets.entries()) {
    if (names.size > 1) dupPairs.add(`${k.split(':')[0]}:${[...names].sort().join('|')}`);
  }
  return dupPairs.size;
}

function sortKeyOf(c) {
  if (_sortBy === 'last') {
    const last = String(c.last_name || '').trim();
    const first = String(c.first_name || '').trim();
    if (last) return `${last} ${first}`.trim();
  }
  return String(c.fn || c.first_name || c.last_name || '').trim();
}

function alphaBucketOf(c) {
  const key = sortKeyOf(c);
  const ch = key.charAt(0).toUpperCase();
  return ch && /\p{L}/u.test(ch) ? ch : '#';
}

function filteredContacts() {
  const list = Array.isArray(_overview?.contacts) ? _overview.contacts : [];
  const q = _search.trim().toLowerCase();
  const g = _groupFilter.trim().toLowerCase();
  const matched = list.filter((c) => {
    if (_bookFilter !== 'all' && c.book !== _bookFilter) return false;
    if (_favoritesOnly && !isFavorite(c)) return false;
    if (g && !(c.groups || []).some((x) => x.toLowerCase() === g)) return false;
    if (!q) return true;
    const hay = [
      c.fn,
      c.first_name,
      c.last_name,
      c.nickname,
      c.org,
      c.title,
      c.notes,
      ...(c.emails || []).map((e) => e.value),
      ...(c.phones || []).map((p) => p.value),
      ...(c.groups || []),
    ]
      .join(' ')
      .toLowerCase();
    return hay.includes(q);
  });
  return [...matched].sort((a, b) => sortKeyOf(a).localeCompare(sortKeyOf(b), undefined, { sensitivity: 'base' }));
}

function selectedContact() {
  const all = Array.isArray(_overview?.contacts) ? _overview.contacts : [];
  return all.find((c) => cardKey(c) === _selectedKey) || null;
}

function activeScopeTitle() {
  if (_groupFilter) return _groupFilter;
  if (_favoritesOnly) return t('ct.favorites', 'Favorites');
  if (_bookFilter === 'contacts') return t('ct.book_mine', 'My contacts');
  if (_bookFilter === 'household') return t('ct.book_household', 'Household');
  return appTitle();
}

function escapeVcardVal(val) {
  return String(val || '')
    .replace(/\\/g, '\\\\')
    .replace(/\r?\n/g, '\\n')
    .replace(/;/g, '\\;')
    .replace(/,/g, '\\,');
}

function cleanVcardLine(val) {
  return String(val || '')
    .replace(/[\r\n]+/g, ' ')
    .trim();
}

function cleanVcardType(val, fallback) {
  const cleaned = String(val || '')
    .replace(/[\r\n]+/g, '')
    .replace(/[^A-Za-z0-9-]/g, '')
    .toUpperCase();
  return cleaned || fallback;
}

function buildSingleVcard(c) {
  const lines = ['BEGIN:VCARD', 'VERSION:3.0'];
  lines.push(`FN:${escapeVcardVal(c.fn || '')}`);
  lines.push(`N:${escapeVcardVal(c.last_name || '')};${escapeVcardVal(c.first_name || '')};;;`);
  if (c.nickname) lines.push(`NICKNAME:${escapeVcardVal(c.nickname)}`);
  if (c.org) lines.push(`ORG:${escapeVcardVal(c.org)}`);
  if (c.title) lines.push(`TITLE:${escapeVcardVal(c.title)}`);
  for (const p of c.phones || []) {
    const v = cleanVcardLine(p.value);
    if (v) lines.push(`TEL;TYPE=${cleanVcardType(p.type, 'CELL')}:${v}`);
  }
  for (const em of c.emails || []) {
    const v = cleanVcardLine(em.value);
    if (v) lines.push(`EMAIL;TYPE=${cleanVcardType(em.type, 'HOME')}:${v}`);
  }
  for (const a of c.addresses || []) {
    const parts = [a.street, a.city, a.region, a.postal, a.country].map((x) => escapeVcardVal(x || ''));
    if (parts.some(Boolean)) {
      lines.push(`ADR;TYPE=${cleanVcardType(a.type, 'HOME')}:;;${parts.join(';')}`);
    }
  }
  for (const u of c.urls || []) {
    const v = cleanVcardLine(u.value);
    if (v) lines.push(`URL:${v}`);
  }
  const bday = cleanVcardLine(c.birthday);
  if (bday) lines.push(`BDAY:${bday}`);
  if ((c.groups || []).length) {
    lines.push(`CATEGORIES:${c.groups.map((g) => escapeVcardVal(g)).join(',')}`);
  }
  if (c.notes) lines.push(`NOTE:${escapeVcardVal(c.notes)}`);
  lines.push('END:VCARD', '');
  return lines.join('\r\n');
}

function downloadSingleVcard(c) {
  const text = buildSingleVcard(c);
  const slug =
    String(c.fn || 'contact')
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-|-$/g, '') || 'contact';
  const blob = new Blob([text], { type: 'text/vcard;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `${slug}.vcf`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function syncShellClasses() {
  const shell = document.getElementById('ct-shell');
  if (!shell) return;
  shell.classList.toggle('is-phone-detail', _phoneDetail);
  shell.classList.toggle('is-nav-open', _navOpen);
}

function hideWindow(win, how) {
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const d = dm();
  if (!d) return;
  if (how === 'close') d.unregister?.(DOCK_ID);
  else d.minimize?.(DOCK_ID);
}

export function closeContactsApp() {
  const win = document.getElementById(WIN_ID);
  _unwatchChips?.();
  _unwatchChips = null;
  _overviewSeq += 1;
  _panelSeq += 1;
  _overview = null;
  _bookFilter = 'all';
  _groupFilter = '';
  _favoritesOnly = false;
  _sortBy = 'name';
  _search = '';
  _mode = 'contacts';
  _selectedKey = '';
  _editing = false;
  _draft = null;
  _saving = false;
  _busy = false;
  _errorMsg = '';
  _duplicates = [];
  _serverDupCount = null;
  _deleted = [];
  _phoneDetail = false;
  _navOpen = false;
  if (!win) return;
  hideWindow(win, 'close');
  win.remove();
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  const ctl = (act, cls, key, words) =>
    html`<button type="button" class="win-btn ${cls}" data-ctw="${act}" title="${t(key, words)}" data-i18n-title="${key}" aria-label="${t(key, words)}" data-i18n-aria-label="${key}"></button>`;
  document.body.insertAdjacentHTML(
    'beforeend',
    html`<div id="${WIN_ID}" class="os-window contacts-window" role="dialog" aria-labelledby="ct-win-title" data-phone-head="1">
      <div class="os-window-header">
        <div class="os-window-title">
          <svg class="ic ct-wic" aria-hidden="true"><use href="${ICON}"/></svg>
          <span id="ct-win-title" data-i18n="ct.title">${appTitle()}</span>
        </div>
        <div class="os-window-controls">
          ${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}
          ${ctl('max', 'max-btn', 'ui.maximize', 'Maximize')}
          ${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}
        </div>
      </div>
      <div class="ct-shell" id="ct-shell">
        <div class="ct-scrim" data-ct-act="close-nav" aria-hidden="true"></div>
        <nav class="ct-sidebar" id="ct-sidebar" aria-label="${t('ct.books_nav', 'Address books')}"></nav>
        <section class="ct-list-pane" aria-label="${t('ct.list_nav', 'Contact list')}">
          <div class="ct-list-head">
            <div class="ct-ph-bar" id="ct-ph-bar"></div>
            <div class="ct-search-row">
              <div class="ct-search-wrap">
                ${svgIcon('search', 'is-sm')}
                <input type="search" id="ct-search" class="ct-search" placeholder="${t('ct.search_ph', 'Search contacts…')}" aria-label="${t('ct.search_ph', 'Search contacts…')}" />
                <button type="button" id="ct-search-clear" class="ct-search-clear" data-ct-act="clear-search" aria-label="${t('ct.clear_search', 'Clear search')}" hidden>${svgIcon('x', 'is-sm')}</button>
              </div>
              <div id="ct-io-slot"></div>
            </div>
            <div class="ct-chip-strip" id="ct-chip-strip" data-side-scroll="1"></div>
            <input type="file" id="ct-import-file" class="ct-hidden-file" accept=".vcf,.vcard,text/vcard" aria-label="${t('ct.import_vcf', 'Import')}" />
          </div>
          <div class="ct-list" id="ct-list"></div>
        </section>
        <section class="ct-detail-pane" id="ct-detail" aria-label="${t('ct.detail_nav', 'Contact details')}"></section>
      </div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  const hdr = /** @type {HTMLElement | null} */ (win.querySelector('.os-window-header'));
  if (hdr) makeDraggable?.(win, hdr);
  const strip = document.getElementById('ct-chip-strip');
  if (strip) _unwatchChips = watchSideScroll(strip);
  wireEvents(win);
  return win;
}

function showWindow() {
  const win = ensureWindow();
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]) d.register?.(DOCK_ID, win, ICON, appTitle(), false);
    d.restore?.(DOCK_ID);
  }
  restoreWindowSnap?.(win, DOCK_ID);
  bringToFront?.(win);
  return win;
}

async function loadOverview() {
  const seq = ++_overviewSeq;
  try {
    const res = await api.get('/api/contacts/overview');
    if (seq !== _overviewSeq || !isOpen()) return;
    _overview = res;
    _serverDupCount = null;
    _errorMsg = '';
    const list = filteredContacts();
    if (_selectedKey && !selectedContact()) {
      _selectedKey = list[0] ? cardKey(list[0]) : '';
    } else if (!_selectedKey && list.length) {
      _selectedKey = cardKey(list[0]);
    }
  } catch (err) {
    if (seq !== _overviewSeq || !isOpen()) return;
    _errorMsg = (err && err.message) || t('ct.load_failed', 'Could not load contacts.');
  }
  renderAll();
}

async function loadDuplicates() {
  const seq = ++_panelSeq;
  const books = targetEditableBooks();
  try {
    const results = await Promise.all(
      books.map((b) =>
        api
          .get(`/api/contacts/${b}/duplicates`)
          .then((r) => (Array.isArray(r?.clusters) ? r.clusters : []).map((cl) => ({ ...cl, book: cl.book || b })))
      )
    );
    if (seq !== _panelSeq || !isOpen() || _mode !== 'duplicates' || _editing) return;
    _duplicates = results.flat();
    _serverDupCount = _duplicates.length;
    _errorMsg = '';
  } catch (err) {
    if (seq !== _panelSeq || !isOpen() || _mode !== 'duplicates' || _editing) return;
    _duplicates = [];
    _errorMsg = (err && err.message) || t('ct.load_failed', 'Could not load contacts.');
  }
  renderSidebar();
  renderDetail();
}

async function loadDeleted() {
  const seq = ++_panelSeq;
  const books = targetEditableBooks();
  try {
    const results = await Promise.all(
      books.map((b) =>
        api
          .get(`/api/contacts/${b}/deleted`)
          .then((r) => (Array.isArray(r?.items) ? r.items : []).map((item) => ({ ...item, book: item.book || b })))
      )
    );
    if (seq !== _panelSeq || !isOpen() || _mode !== 'deleted' || _editing) return;
    _deleted = results.flat().sort((a, b) => Number(b.deleted_at || 0) - Number(a.deleted_at || 0));
    _errorMsg = '';
  } catch (err) {
    if (seq !== _panelSeq || !isOpen() || _mode !== 'deleted' || _editing) return;
    _deleted = [];
    _errorMsg = (err && err.message) || t('ct.load_failed', 'Could not load contacts.');
  }
  renderDetail();
}

/** @param {any} contact @param {'sm' | 'md' | 'lg'} [size] */
function renderAvatar(contact, size = 'md') {
  const photo = safePhotoUrl(contact?.photo_data_url);
  const sz = size === 'lg' ? ' is-lg' : size === 'sm' ? ' is-sm' : '';
  const col = avatarColorClass(contact?.fn || contact?.name || '');
  const cls = `ct-avatar ${col}${sz}`;
  if (photo) {
    return html`<span class="${cls}" aria-hidden="true"><img src="${photo}" alt="" /></span>`;
  }
  return html`<span class="${cls}" aria-hidden="true">${initialsOf(contact?.fn)}</span>`;
}

function renderSidebar() {
  const el = document.getElementById('ct-sidebar');
  if (!el) return;
  const mine = bookMeta('contacts');
  const hh = bookMeta('household');
  const total = mine.count + hh.count;
  const allContacts = Array.isArray(_overview?.contacts) ? _overview.contacts : [];
  const favCount = allContacts.filter((c) => isFavorite(c)).length;
  const groups = Array.isArray(_overview?.groups) ? _overview.groups : [];
  const bdays = Array.isArray(_overview?.upcoming_birthdays) ? _overview.upcoming_birthdays : [];
  const dupCount = estimateDuplicateCount();
  const totalDel = (mine.can_edit ? mine.deleted_count : 0) + (hh.can_edit ? hh.deleted_count : 0);
  const syncOn = Boolean(_overview?.carddav_enabled);
  const canEdit = bookMeta(activeWriteBook()).can_edit;

  const navBtn = (act, iconName, label, sub, count, active, extraAttr = '') =>
    html`<button type="button" class="ct-nav-btn${active ? ' is-active' : ''}" aria-current="${active ? 'page' : 'false'}" ${raw(extraAttr)} data-ct-nav="${act}">
      ${svgIcon(iconName)}
      <span class="ct-nav-text">
        <span class="ct-nav-label">${label}</span>
        ${sub ? html`<span class="ct-nav-sub">${sub}</span>` : raw('')}
      </span>
      ${count !== null ? html`<span class="ct-nav-count">${count}</span>` : raw('')}
    </button>`;

  const groupHtml = groups.length
    ? html`<div class="ct-side-section">
        <p class="ct-side-heading">${t('ct.groups', 'Groups')}</p>
        ${raw(
          groups
            .map((g) =>
              navBtn(
                'group',
                'tag',
                g.name,
                '',
                g.count,
                _mode === 'contacts' && _groupFilter === g.name,
                html`data-ct-group="${g.name}"`
              )
            )
            .join('')
        )}
      </div>`
    : raw('');

  const syncTitle = `${syncOn ? t('ct.sync_on', 'Phone sync is on') : t('ct.sync_off', 'Phone sync is off')} · ${t('ct.sync_note', 'Syncs with iPhone, Android, Mac, and Thunderbird over CardDAV.')}`;

  el.innerHTML = html`
    <div class="ct-side-close-row">
      <span class="ct-side-close-title">${appTitle()}</span>
      <button type="button" class="ct-round" data-ct-act="close-nav" aria-label="${t('ct.close_menu', 'Close menu')}">${svgIcon('x')}</button>
    </div>
    <button type="button" class="ct-new-btn" data-ct-act="new" title="${canEdit ? t('ct.new_contact', 'New contact') : t('ct.readonly_tip', 'Read-only address book')}" ${canEdit ? raw('') : raw('disabled')}>
      ${svgIcon('plus')}
      <span>${t('ct.new_contact', 'New contact')}</span>
    </button>
    <div class="ct-side-groups">
      <div class="ct-side-section">
        <p class="ct-side-heading">${t('ct.side_mine', 'Mine')}</p>
        ${navBtn('book-contacts', 'user', t('ct.book_mine', 'My contacts'), t('ct.only_you', 'Only you'), mine.count, _mode === 'contacts' && _bookFilter === 'contacts' && !_groupFilter && !_favoritesOnly)}
      </div>
      <div class="ct-side-section">
        <p class="ct-side-heading">${t('ct.side_shared', 'Shared')}</p>
        ${navBtn('book-household', 'users', t('ct.book_household', 'Household'), t('ct.everyone_home', 'Everyone at home'), hh.count, _mode === 'contacts' && _bookFilter === 'household' && !_groupFilter && !_favoritesOnly)}
      </div>
      <div class="ct-side-section">
        <p class="ct-side-heading">${t('ct.side_views', 'Views')}</p>
        ${navBtn('book-all', 'contacts', t('ct.book_all', 'All contacts'), '', total, _mode === 'contacts' && _bookFilter === 'all' && !_groupFilter && !_favoritesOnly)}
        ${navBtn('favorites', 'star', t('ct.favorites', 'Favorites'), '', favCount, _mode === 'contacts' && _favoritesOnly)}
        ${navBtn('birthdays', 'cake', t('ct.birthdays', 'Upcoming birthdays'), '', bdays.length, _mode === 'birthdays')}
        ${navBtn('duplicates', 'merge', t('ct.duplicates', 'Duplicates'), '', dupCount, _mode === 'duplicates')}
      </div>
      ${groupHtml}
    </div>
    <div class="ct-side-foot">
      <button type="button" class="ct-foot-btn" data-ct-act="open-sync-settings" title="${syncTitle}">
        <span class="ct-sync-dot${syncOn ? ' is-on' : ''}" aria-hidden="true"></span>
        <span class="ct-foot-sync">
          <span>${t('ct.sync_phones', 'Sync on phones')}</span>
          <span class="ct-foot-sync-link">${t('ct.carddav_settings', 'CardDAV settings')}</span>
        </span>
      </button>
      <button type="button" class="ct-foot-btn${_mode === 'deleted' ? ' is-active' : ''}" aria-current="${_mode === 'deleted' ? 'page' : 'false'}" data-ct-nav="deleted">
        ${svgIcon('trash')}
        <span class="ct-nav-label">${t('ct.recently_deleted', 'Recently deleted')}</span>
        <span class="ct-nav-count">${totalDel}</span>
      </button>
    </div>
  `;
}

function renderListControls() {
  const canEdit = bookMeta(activeWriteBook()).can_edit;

  const phBar = document.getElementById('ct-ph-bar');
  if (phBar) {
    phBar.innerHTML = html`
      <button type="button" class="ct-round" data-ct-act="open-nav" aria-label="${t('ct.books_nav', 'Address books')}" title="${t('ct.books_nav', 'Address books')}">${svgIcon('menu')}</button>
      <span class="ct-ph-title">${activeScopeTitle()}</span>
      <button type="button" class="ct-round is-primary" data-ct-act="new" aria-label="${t('ct.new_contact', 'New contact')}" title="${canEdit ? t('ct.new_contact', 'New contact') : t('ct.readonly_tip', 'Read-only address book')}" ${canEdit ? raw('') : raw('disabled')}>${svgIcon('plus')}</button>
    `;
  }

  const ioSlot = document.getElementById('ct-io-slot');
  if (ioSlot) {
    ioSlot.innerHTML = html`
      <details class="ct-io-menu" id="ct-io-menu">
        <summary class="ct-io-trigger" title="${t('ct.io_menu', 'Import / Export')}" aria-label="${t('ct.io_menu', 'Import / Export')}">${svgIcon('more')}</summary>
        <div class="ct-io-pop">
          <button type="button" class="ct-menu-item" data-ct-act="import" title="${canEdit ? t('ct.import_vcf', 'Import') : t('ct.readonly_tip', 'Read-only address book')}" ${canEdit ? raw('') : raw('disabled')}>${svgIcon('upload', 'is-sm')}<span>${t('ct.import_vcf', 'Import')}</span></button>
          <button type="button" class="ct-menu-item" data-ct-act="export" title="${t('ct.export_vcf', 'Export')}">${svgIcon('download', 'is-sm')}<span>${t('ct.export_vcf', 'Export')}</span></button>
        </div>
      </details>
    `;
  }

  const clearBtn = document.getElementById('ct-search-clear');
  if (clearBtn) clearBtn.hidden = !_search;

  const strip = document.getElementById('ct-chip-strip');
  if (strip) {
    const sortLabel = _sortBy === 'last' ? t('ct.sort_last', 'By last name') : t('ct.sort_az', 'A–Z');
    const chips = [
      html`<button type="button" class="ct-chip${_sortBy === 'last' ? ' is-on' : ''}" data-ct-sort="toggle" aria-pressed="${_sortBy === 'last' ? 'true' : 'false'}">${svgIcon('sort', 'is-sm')}<span>${sortLabel}</span></button>`,
      html`<button type="button" class="ct-chip${_favoritesOnly ? ' is-on' : ''}" data-ct-chip="favorites" aria-pressed="${_favoritesOnly ? 'true' : 'false'}">${svgIcon('star', _favoritesOnly ? 'is-sm is-filled' : 'is-sm')}<span>${t('ct.favorites', 'Favorites')}</span></button>`,
    ];
    if (_bookFilter !== 'all') {
      chips.push(
        html`<button type="button" class="ct-chip is-on" data-ct-chip="clear-book">${bookLabel(_bookFilter)} ${svgIcon('x', 'is-sm')}</button>`
      );
    }
    if (_groupFilter) {
      chips.push(
        html`<button type="button" class="ct-chip is-on" data-ct-chip="clear-group">${svgIcon('tag', 'is-sm')}<span>${_groupFilter}</span>${svgIcon('x', 'is-sm')}</button>`
      );
    }
    strip.innerHTML = html`${raw(chips.join(''))}`;
  }
}

function renderList() {
  const el = document.getElementById('ct-list');
  if (!el) return;
  const list = filteredContacts();
  if (!list.length) {
    const title = _search
      ? t('ct.no_matches', 'No matching contacts')
      : _favoritesOnly
        ? t('ct.no_favorites', 'No favorite contacts yet')
        : t('ct.empty_list', 'No contacts yet');
    const sub = _search
      ? t('ct.try_other_search', 'Try another name, email, or phone number.')
      : _favoritesOnly
        ? t('ct.no_favorites_sub', 'Star a contact to keep them easy to reach here.')
        : t('ct.empty_list_sub', 'Add a contact or import a .vcf file from your phone.');
    el.innerHTML = html`<div class="ct-empty">
      <p class="ct-empty-title">${title}</p>
      <p class="ct-empty-sub">${sub}</p>
    </div>`;
    return;
  }

  let currentLetter = '';
  const parts = [];
  for (const c of list) {
    const letter = alphaBucketOf(c);
    if (letter !== currentLetter) {
      currentLetter = letter;
      parts.push(html`<div class="ct-alpha-head" aria-hidden="true">${letter}</div>`);
    }
    const k = cardKey(c);
    const active = _mode === 'contacts' && k === _selectedKey;
    const sub = c.emails?.[0]?.value || c.phones?.[0]?.value || c.org || '';
    const fav = isFavorite(c);
    parts.push(
      html`<button type="button" class="ct-row${active ? ' is-active' : ''}" aria-current="${active ? 'page' : 'false'}" data-ct-select="${k}">
        ${renderAvatar(c, 'md')}
        <span class="ct-row-meta">
          <span class="ct-row-name">${c.fn}</span>
          ${sub ? html`<span class="ct-row-sub">${sub}</span>` : raw('')}
        </span>
        <span class="ct-row-trail">
          ${fav ? html`<span class="ct-star-mark" aria-hidden="true">${svgIcon('star', 'is-sm is-filled')}</span>` : raw('')}
          ${_bookFilter === 'all' && c.book === 'household' ? html`<span class="ct-pill">${t('ct.book_household', 'Household')}</span>` : raw('')}
        </span>
      </button>`
    );
  }
  el.innerHTML = html`${raw(parts.join(''))}`;
}

function typeLabel(kind) {
  const k = String(kind || '').toLowerCase();
  if (k === 'work') return t('ct.type_work', 'Work');
  if (k === 'cell') return t('ct.type_mobile', 'Mobile');
  if (k === 'other') return t('ct.type_other', 'Other');
  return t('ct.type_home', 'Home');
}

function dupReasonLabel(reason) {
  const r = String(reason || '').toLowerCase();
  if (r.includes('email')) return t('ct.dup_reason_email', 'Same email address');
  if (r.includes('phone') || r.includes('tel')) return t('ct.dup_reason_phone', 'Same phone number');
  return t('ct.dup_reason_name', 'Same name');
}

function bannerHtml() {
  if (!_errorMsg) return raw('');
  return html`<div class="ct-banner" role="alert">
    <span>${_errorMsg}</span>
    <button type="button" class="ct-btn is-sm" data-ct-act="dismiss-error">${t('ct.dismiss', 'Dismiss')}</button>
  </div>`;
}

function phoneBackHtml() {
  return html`<div class="ct-detail-back">
    <button type="button" class="ct-back-btn" data-ct-act="phone-back">
      ${svgIcon('chevLeft')}
      <span>${t('ct.back', 'Back')}</span>
    </button>
  </div>`;
}

function renderContactView(c) {
  const canEdit = bookMeta(c.book).can_edit;
  const subParts = [c.title, c.org].filter(Boolean).join(' · ');
  const fav = isFavorite(c);
  const firstTel = (c.phones || []).map((p) => safeTel(p.value)).find(Boolean) || '';
  const firstMail = (c.emails || []).map((em) => safeMailto(em.value)).find(Boolean) || '';

  const infoRows = [];
  for (const p of c.phones || []) {
    const href = safeTel(p.value);
    infoRows.push(
      html`<div class="ct-field-row">
        <span class="ct-field-label">${typeLabel(p.type)}</span>
        <span class="ct-field-val">${href ? html`<a class="ct-link" href="${href}">${p.value}</a>` : p.value}</span>
        <button type="button" class="ct-btn is-sm is-quiet" data-ct-copy="${p.value}">${svgIcon('copy', 'is-sm')}<span>${t('ct.copy', 'Copy')}</span></button>
      </div>`
    );
  }
  for (const em of c.emails || []) {
    const href = safeMailto(em.value);
    infoRows.push(
      html`<div class="ct-field-row">
        <span class="ct-field-label">${typeLabel(em.type)}</span>
        <span class="ct-field-val">${href ? html`<a class="ct-link" href="${href}">${em.value}</a>` : em.value}</span>
        <button type="button" class="ct-btn is-sm is-quiet" data-ct-copy="${em.value}">${svgIcon('copy', 'is-sm')}<span>${t('ct.copy', 'Copy')}</span></button>
      </div>`
    );
  }
  for (const u of c.urls || []) {
    const href = safeWebUrl(u.value);
    infoRows.push(
      html`<div class="ct-field-row">
        <span class="ct-field-label">${typeLabel(u.type)}</span>
        <span class="ct-field-val">
          ${href ? html`<a class="ct-link" href="${href}" target="_blank" rel="noopener noreferrer">${u.value}</a>` : u.value}
        </span>
      </div>`
    );
  }
  const contactInfoHtml = infoRows.length
    ? html`<section class="ct-card">
        <h3 class="ct-card-title">${t('ct.contact_info', 'Contact info')}</h3>
        ${raw(infoRows.join(''))}
      </section>`
    : raw('');

  const addrsHtml = (c.addresses || []).length
    ? html`<section class="ct-card">
        <h3 class="ct-card-title">${t('ct.addresses', 'Address')}</h3>
        ${raw(
          c.addresses
            .map((a) => {
              const formatted = [a.street, [a.city, a.region, a.postal].filter(Boolean).join(', '), a.country]
                .filter(Boolean)
                .join('\n');
              return html`<div class="ct-field-row">
                <span class="ct-field-label">${typeLabel(a.type)}</span>
                <span class="ct-field-val ct-notes">${formatted}</span>
                <button type="button" class="ct-btn is-sm is-quiet" data-ct-copy="${formatted}">${svgIcon('copy', 'is-sm')}<span>${t('ct.copy', 'Copy')}</span></button>
              </div>`;
            })
            .join('')
        )}
      </section>`
    : raw('');

  const extraRows = [];
  if (c.nickname) {
    extraRows.push(
      html`<div class="ct-field-row"><span class="ct-field-label">${t('ct.nickname', 'Nickname')}</span><span class="ct-field-val">${c.nickname}</span></div>`
    );
  }
  if (c.birthday) {
    extraRows.push(
      html`<div class="ct-field-row"><span class="ct-field-label">${t('ct.birthday', 'Birthday')}</span><span class="ct-field-val">${c.birthday}</span></div>`
    );
  }
  if ((c.groups || []).length) {
    extraRows.push(
      html`<div class="ct-field-row">
        <span class="ct-field-label">${t('ct.groups', 'Groups')}</span>
        <span class="ct-field-val ct-tags">${raw(
          c.groups
            .map(
              (g) =>
                html`<button type="button" class="ct-pill is-brand ct-pill-btn" data-ct-nav="group" data-ct-group="${g}">${g}</button>`
            )
            .join('')
        )}</span>
      </div>`
    );
  }
  const detailsHtml = extraRows.length
    ? html`<section class="ct-card"><h3 class="ct-card-title">${t('ct.details', 'Details')}</h3>${raw(extraRows.join(''))}</section>`
    : raw('');

  const notesHtml = c.notes
    ? html`<section class="ct-card"><h3 class="ct-card-title">${t('ct.notes', 'Notes')}</h3><p class="ct-notes">${c.notes}</p></section>`
    : raw('');

  return html`
    <div class="ct-detail-inner">
      ${phoneBackHtml()}
      ${bannerHtml()}
      <div class="ct-detail-head">
        <div class="ct-detail-id">
          ${renderAvatar(c, 'lg')}
          <div class="ct-detail-id-text">
            <h2 class="ct-detail-name">${c.fn}</h2>
            ${subParts ? html`<p class="ct-detail-sub">${subParts}</p>` : raw('')}
            <div class="ct-tags"><span class="ct-pill">${bookLabel(c.book)}</span></div>
          </div>
        </div>
        <div class="ct-detail-actions">
          <button type="button" class="ct-btn is-primary" data-ct-act="edit" title="${canEdit ? t('ct.edit', 'Edit') : t('ct.readonly_tip', 'Read-only address book')}" ${canEdit ? raw('') : raw('disabled')}>${svgIcon('edit', 'is-sm')}<span>${t('ct.edit', 'Edit')}</span></button>
          ${firstTel ? html`<a class="ct-btn is-quiet" href="${firstTel}">${svgIcon('phone', 'is-sm')}<span>${t('ct.call', 'Call')}</span></a>` : raw('')}
          ${firstMail ? html`<a class="ct-btn is-quiet" href="${firstMail}">${svgIcon('mail', 'is-sm')}<span>${t('ct.emails', 'Email')}</span></a>` : raw('')}
          <button type="button" class="ct-btn is-quiet${fav ? ' is-fav' : ''}" data-ct-act="favorite" aria-pressed="${fav ? 'true' : 'false'}" title="${fav ? t('ct.unfavorite', 'Remove favorite') : t('ct.favorite', 'Favorite')}">${svgIcon('star', fav ? 'is-sm is-filled' : 'is-sm')}<span>${t('ct.favorite', 'Favorite')}</span></button>
          <button type="button" class="ct-btn is-quiet" data-ct-act="export-one">${svgIcon('download', 'is-sm')}<span>${t('ct.export_vcard', 'Export vCard')}</span></button>
          <button type="button" class="ct-btn is-danger" data-ct-act="delete" title="${canEdit ? t('ct.delete', 'Delete') : t('ct.readonly_tip', 'Read-only address book')}" ${canEdit && !_busy ? raw('') : raw('disabled')}>${svgIcon('trash', 'is-sm')}<span>${t('ct.delete', 'Delete')}</span></button>
        </div>
      </div>
      ${contactInfoHtml}
      ${addrsHtml}
      ${detailsHtml}
      ${notesHtml}
    </div>
  `;
}

function renderEditorForm() {
  const d = _draft;
  const isNew = !d.name;
  const hhCanEdit = bookMeta('household').can_edit;
  const hasYearlessBday = !d._clearBirthday && typeof d._origBirthday === 'string' && d._origBirthday.startsWith('--');
  const dynRows = (kind, list, ph, types) =>
    list
      .map(
        (item, idx) => html`<div class="ct-dyn-row">
          <select class="ct-select" data-ct-arr="${kind}" data-ct-idx="${idx}" data-ct-prop="type" aria-label="${t('ct.label', 'Label')}">
            ${raw(types.map((tp) => html`<option value="${tp}" ${item.type === tp ? raw('selected') : raw('')}>${typeLabel(tp)}</option>`).join(''))}
          </select>
          <input type="text" class="ct-input" value="${item.value || ''}" placeholder="${ph}" data-ct-arr="${kind}" data-ct-idx="${idx}" data-ct-prop="value" aria-label="${ph}" />
          <button type="button" class="ct-btn is-sm is-quiet" data-ct-rem="${kind}:${idx}" aria-label="${t('ct.remove', 'Remove')}">${svgIcon('x', 'is-sm')}</button>
        </div>`
      )
      .join('');

  const addrRows = (d.addresses || [])
    .map(
      (a, idx) => html`<div class="ct-addr-row">
        <select class="ct-select" data-ct-arr="addresses" data-ct-idx="${idx}" data-ct-prop="type" aria-label="${t('ct.label', 'Label')}">
          ${raw(['home', 'work', 'other'].map((tp) => html`<option value="${tp}" ${a.type === tp ? raw('selected') : raw('')}>${typeLabel(tp)}</option>`).join(''))}
        </select>
        <button type="button" class="ct-btn is-sm is-quiet" data-ct-rem="addresses:${idx}" aria-label="${t('ct.remove', 'Remove')}">${svgIcon('x', 'is-sm')}<span>${t('ct.remove', 'Remove')}</span></button>
        <input type="text" class="ct-input" value="${a.street || ''}" placeholder="${t('ct.street', 'Street')}" data-ct-arr="addresses" data-ct-idx="${idx}" data-ct-prop="street" aria-label="${t('ct.street', 'Street')}" />
        <input type="text" class="ct-input" value="${a.city || ''}" placeholder="${t('ct.city', 'City')}" data-ct-arr="addresses" data-ct-idx="${idx}" data-ct-prop="city" aria-label="${t('ct.city', 'City')}" />
        <input type="text" class="ct-input" value="${a.region || ''}" placeholder="${t('ct.region', 'State / Region')}" data-ct-arr="addresses" data-ct-idx="${idx}" data-ct-prop="region" aria-label="${t('ct.region', 'State / Region')}" />
        <input type="text" class="ct-input" value="${a.postal || ''}" placeholder="${t('ct.postal', 'Postal code')}" data-ct-arr="addresses" data-ct-idx="${idx}" data-ct-prop="postal" aria-label="${t('ct.postal', 'Postal code')}" />
        <input type="text" class="ct-input" value="${a.country || ''}" placeholder="${t('ct.country', 'Country')}" data-ct-arr="addresses" data-ct-idx="${idx}" data-ct-prop="country" aria-label="${t('ct.country', 'Country')}" />
      </div>`
    )
    .join('');

  return html`
    <div class="ct-detail-inner">
      ${phoneBackHtml()}
      ${bannerHtml()}
      <form class="ct-form" id="ct-edit-form">
        <div class="ct-detail-head is-row">
          <h2 class="ct-detail-name">${isNew ? t('ct.new_contact', 'New contact') : t('ct.edit_contact', 'Edit contact')}</h2>
          <div class="ct-detail-actions">
            <button type="button" class="ct-btn is-quiet" data-ct-act="cancel-edit">${t('ct.cancel', 'Cancel')}</button>
            <button type="submit" class="ct-btn is-primary" title="${t('ct.save', 'Save')}" ${_saving ? raw('disabled') : raw('')}>${t('ct.save', 'Save')}</button>
          </div>
        </div>

        <section class="ct-card">
          <div class="ct-form-grid">
            ${
              isNew && hhCanEdit
                ? html`<div class="ct-form-field is-full">
                    <label class="ct-form-label" for="ct-f-book">${t('ct.books_heading', 'Address books')}</label>
                    <select id="ct-f-book" class="ct-select" name="book">
                      <option value="contacts" ${d.book === 'contacts' ? raw('selected') : raw('')}>${t('ct.book_mine', 'My contacts')}</option>
                      <option value="household" ${d.book === 'household' ? raw('selected') : raw('')}>${t('ct.book_household', 'Household')}</option>
                    </select>
                  </div>`
                : raw('')
            }
            <div class="ct-form-field">
              <label class="ct-form-label" for="ct-f-first">${t('ct.first_name', 'First name')}</label>
              <input id="ct-f-first" class="ct-input" type="text" name="first_name" value="${d.first_name || ''}" />
            </div>
            <div class="ct-form-field">
              <label class="ct-form-label" for="ct-f-last">${t('ct.last_name', 'Last name')}</label>
              <input id="ct-f-last" class="ct-input" type="text" name="last_name" value="${d.last_name || ''}" />
            </div>
            <div class="ct-form-field is-full">
              <label class="ct-form-label" for="ct-f-fn">${t('ct.display_name', 'Display name')}</label>
              <input id="ct-f-fn" class="ct-input" type="text" name="fn" value="${d.fn || ''}" placeholder="${t('ct.display_name_ph', 'Optional — filled from first and last name')}" />
            </div>
            <div class="ct-form-field">
              <label class="ct-form-label" for="ct-f-org">${t('ct.company', 'Company')}</label>
              <input id="ct-f-org" class="ct-input" type="text" name="org" value="${d.org || ''}" />
            </div>
            <div class="ct-form-field">
              <label class="ct-form-label" for="ct-f-title">${t('ct.job_title', 'Job title')}</label>
              <input id="ct-f-title" class="ct-input" type="text" name="title" value="${d.title || ''}" />
            </div>
            <div class="ct-form-field">
              <label class="ct-form-label" for="ct-f-nick">${t('ct.nickname', 'Nickname')}</label>
              <input id="ct-f-nick" class="ct-input" type="text" name="nickname" value="${d.nickname || ''}" />
            </div>
            <div class="ct-form-field">
              <label class="ct-form-label" for="ct-f-bday">${t('ct.birthday', 'Birthday')}</label>
              <input id="ct-f-bday" class="ct-input" type="date" name="birthday" value="${/^\d{4}-\d{2}-\d{2}$/.test(d.birthday || '') ? d.birthday : ''}" />
              ${
                hasYearlessBday
                  ? html`<div class="ct-detail-actions">
                      <span class="ct-bday-note">${t('ct.bday_yearless_note', 'Saved without year ({bday}) — leave date blank to keep it', { bday: d._origBirthday })}</span>
                      <button type="button" class="ct-btn is-sm is-quiet" data-ct-act="clear-bday">${t('ct.clear_bday', 'Clear birthday')}</button>
                    </div>`
                  : raw('')
              }
            </div>
            <div class="ct-form-field is-full">
              <label class="ct-form-label" for="ct-f-groups">${t('ct.groups_csv', 'Groups (comma-separated)')}</label>
              <input id="ct-f-groups" class="ct-input" type="text" name="groups" value="${(d.groups || []).join(', ')}" placeholder="${t('ct.groups_ph', 'Family, Work, Neighbors')}" />
            </div>
          </div>
        </section>

        <section class="ct-card">
          <div class="ct-card-head">
            <h3 class="ct-card-title">${t('ct.phones', 'Phone')}</h3>
            <button type="button" class="ct-btn is-sm is-quiet" data-ct-add="phones">${svgIcon('plus', 'is-sm')}<span>${t('ct.add_phone', 'Add phone')}</span></button>
          </div>
          ${raw(dynRows('phones', d.phones, t('ct.phone_ph', '+1 555-0100'), ['cell', 'home', 'work', 'other']))}
        </section>

        <section class="ct-card">
          <div class="ct-card-head">
            <h3 class="ct-card-title">${t('ct.emails', 'Email')}</h3>
            <button type="button" class="ct-btn is-sm is-quiet" data-ct-add="emails">${svgIcon('plus', 'is-sm')}<span>${t('ct.add_email', 'Add email')}</span></button>
          </div>
          ${raw(dynRows('emails', d.emails, t('ct.email_ph', 'name@example.com'), ['home', 'work', 'other']))}
        </section>

        <section class="ct-card">
          <div class="ct-card-head">
            <h3 class="ct-card-title">${t('ct.addresses', 'Address')}</h3>
            <button type="button" class="ct-btn is-sm is-quiet" data-ct-add="addresses">${svgIcon('plus', 'is-sm')}<span>${t('ct.add_address', 'Add address')}</span></button>
          </div>
          ${raw(addrRows)}
        </section>

        <section class="ct-card">
          <div class="ct-card-head">
            <h3 class="ct-card-title">${t('ct.websites', 'Website')}</h3>
            <button type="button" class="ct-btn is-sm is-quiet" data-ct-add="urls">${svgIcon('plus', 'is-sm')}<span>${t('ct.add_website', 'Add website')}</span></button>
          </div>
          ${raw(dynRows('urls', d.urls, 'https://example.com', ['home', 'work', 'other']))}
        </section>

        <section class="ct-card">
          <label class="ct-card-title" for="ct-f-notes">${t('ct.notes', 'Notes')}</label>
          <textarea id="ct-f-notes" class="ct-textarea" name="notes">${d.notes || ''}</textarea>
        </section>
      </form>
    </div>
  `;
}

function renderBirthdaysView() {
  const bdays = Array.isArray(_overview?.upcoming_birthdays) ? _overview.upcoming_birthdays : [];
  if (!bdays.length) {
    return html`<div class="ct-detail-inner">
      ${phoneBackHtml()}
      ${bannerHtml()}
      <div class="ct-empty">
        <h2 class="ct-empty-title">${t('ct.no_birthdays', 'No upcoming birthdays')}</h2>
        <p class="ct-empty-sub">${t('ct.no_birthdays_sub', 'Add birthdays to your contacts to see upcoming celebrations here.')}</p>
      </div>
    </div>`;
  }
  return html`
    <div class="ct-detail-inner">
      ${phoneBackHtml()}
      ${bannerHtml()}
      <div class="ct-detail-head">
        <div>
          <h2 class="ct-detail-name">${t('ct.birthdays', 'Upcoming birthdays')}</h2>
        </div>
      </div>
      <section class="ct-card">
        ${raw(
          bdays
            .map((b) => {
              const when =
                b.days_until === 0
                  ? t('ct.today', 'Today')
                  : t('ct.in_days', 'In {n, plural, one {# day} other {# days}}', { n: b.days_until });
              const age = b.turning_age ? ` · ${t('ct.turning_age', 'Turns {age}', { age: b.turning_age })}` : '';
              return html`<div class="ct-bday-row">
                ${renderAvatar({ fn: b.fn, name: b.name }, 'sm')}
                <div class="ct-bday-meta">
                  <span class="ct-row-name">${b.fn}</span>
                  <span class="ct-bday-when">${when}${age}</span>
                </div>
                <span class="ct-pill is-brand">${b.next_date}</span>
                <button type="button" class="ct-btn is-sm is-quiet" data-ct-jump="${b.book}:${b.name}">${t('ct.view', 'View')}</button>
              </div>`;
            })
            .join('')
        )}
      </section>
    </div>
  `;
}

function renderDuplicatesView() {
  const scopeLabel = _bookFilter === 'all' ? t('ct.book_all', 'All contacts') : bookLabel(_bookFilter);
  if (!_duplicates.length) {
    return html`<div class="ct-detail-inner">
      ${phoneBackHtml()}
      ${bannerHtml()}
      <div class="ct-empty">
        <h2 class="ct-empty-title">${t('ct.no_duplicates', 'No duplicates found')}</h2>
        <p class="ct-empty-sub">${t('ct.no_duplicates_sub', 'Checked {book} for matching names, emails, and phone numbers.', { book: scopeLabel })}</p>
      </div>
    </div>`;
  }
  return html`
    <div class="ct-detail-inner">
      ${phoneBackHtml()}
      ${bannerHtml()}
      <div class="ct-detail-head">
        <div>
          <h2 class="ct-detail-name">${t('ct.duplicates', 'Duplicates')}</h2>
          <p class="ct-detail-sub">${t('ct.no_duplicates_sub', 'Checked {book} for matching names, emails, and phone numbers.', { book: scopeLabel })}</p>
        </div>
      </div>
      ${raw(
        _duplicates
          .map((cl) => {
            const [primary, ...others] = cl.contacts || [];
            if (!primary) return '';
            const bk = cl.book || 'contacts';
            return others
              .map(
                (dup) => html`<section class="ct-card ct-job-card">
                  <div class="ct-tags">
                    <span class="ct-pill">${bookLabel(bk)}</span>
                    <span class="ct-pill is-brand">${dupReasonLabel(cl.reason)}</span>
                  </div>
                  <div class="ct-dup-pair">
                    <div class="ct-dup-person">
                      ${renderAvatar(primary, 'sm')}
                      <div class="ct-row-meta">
                        <span class="ct-row-name">${primary.fn}</span>
                        <span class="ct-row-sub">${primary.emails?.[0]?.value || primary.phones?.[0]?.value || ''}</span>
                      </div>
                    </div>
                    <div class="ct-dup-person">
                      ${renderAvatar(dup, 'sm')}
                      <div class="ct-row-meta">
                        <span class="ct-row-name">${dup.fn}</span>
                        <span class="ct-row-sub">${dup.emails?.[0]?.value || dup.phones?.[0]?.value || ''}</span>
                      </div>
                    </div>
                  </div>
                  <div class="ct-card-foot">
                    <p class="ct-job-explain">${t('ct.merge_explain', 'Keeps {primary}, copies any missing details from {secondary}, and moves the extra copy to Recently deleted for 30 days.', { primary: primary.fn, secondary: dup.fn })}</p>
                    <button type="button" class="ct-btn is-primary" data-ct-merge-a="${primary.name}" data-ct-merge-b="${dup.name}" data-ct-merge-book="${bk}" title="${t('ct.merge', 'Merge')}" ${_busy ? raw('disabled') : raw('')}>${t('ct.merge', 'Merge')}</button>
                  </div>
                </section>`
              )
              .join('');
          })
          .join('')
      )}
    </div>
  `;
}

function renderDeletedView() {
  const scopeLabel = _bookFilter === 'all' ? t('ct.book_all', 'All contacts') : bookLabel(_bookFilter);
  if (!_deleted.length) {
    return html`<div class="ct-detail-inner">
      ${phoneBackHtml()}
      ${bannerHtml()}
      <div class="ct-empty">
        <h2 class="ct-empty-title">${t('ct.no_deleted', 'Recently deleted is empty')}</h2>
        <p class="ct-empty-sub">${t('ct.deleted_sub', 'Deleted contacts stay recoverable here for 30 days.')}</p>
      </div>
    </div>`;
  }
  return html`
    <div class="ct-detail-inner">
      ${phoneBackHtml()}
      ${bannerHtml()}
      <div class="ct-detail-head is-row">
        <div>
          <h2 class="ct-detail-name">${t('ct.recently_deleted', 'Recently deleted')}</h2>
          <p class="ct-detail-sub">${scopeLabel} · ${t('ct.deleted_sub', 'Deleted contacts stay recoverable here for 30 days.')}</p>
        </div>
        <button type="button" class="ct-btn is-danger" data-ct-act="empty-deleted" title="${t('ct.empty_deleted', 'Empty')}" ${_busy ? raw('disabled') : raw('')}>${t('ct.empty_deleted', 'Empty')}</button>
      </div>
      ${raw(
        _deleted
          .map(
            (item) => html`<section class="ct-card ct-job-card">
              <div class="ct-detail-id">
                ${renderAvatar({ fn: item.fn, name: item.name }, 'md')}
                <div class="ct-row-meta">
                  <span class="ct-row-name">${item.fn}</span>
                  ${item.email ? html`<span class="ct-row-sub">${item.email}</span>` : raw('')}
                </div>
                <span class="ct-pill">${bookLabel(item.book)}</span>
              </div>
              <div class="ct-card-foot">
                <p class="ct-job-explain">${t('ct.restore_explain', 'Restore back to {book}, or remove permanently.', { book: bookLabel(item.book) })}</p>
                <div class="ct-detail-actions">
                  <button type="button" class="ct-btn is-primary" data-ct-restore="${item.id}" data-ct-book="${item.book}" title="${t('ct.restore', 'Restore')}" ${_busy ? raw('disabled') : raw('')}>${t('ct.restore', 'Restore')}</button>
                  <button type="button" class="ct-btn is-danger" data-ct-purge="${item.id}" data-ct-book="${item.book}" title="${t('ct.delete_forever', 'Delete forever')}" ${_busy ? raw('disabled') : raw('')}>${t('ct.delete_forever', 'Delete forever')}</button>
                </div>
              </div>
            </section>`
          )
          .join('')
      )}
    </div>
  `;
}

function renderDetail() {
  const el = document.getElementById('ct-detail');
  if (!el) return;
  if (_editing && _draft) {
    el.innerHTML = renderEditorForm();
    return;
  }
  if (_mode === 'birthdays') {
    el.innerHTML = renderBirthdaysView();
    return;
  }
  if (_mode === 'duplicates') {
    el.innerHTML = renderDuplicatesView();
    return;
  }
  if (_mode === 'deleted') {
    el.innerHTML = renderDeletedView();
    return;
  }
  const c = selectedContact();
  if (!c) {
    el.innerHTML = html`<div class="ct-detail-inner">
      ${phoneBackHtml()}
      ${bannerHtml()}
      <div class="ct-empty">
        <h2 class="ct-empty-title">${t('ct.pick_contact', 'Select a contact')}</h2>
        <p class="ct-empty-sub">${t('ct.pick_contact_sub', 'Choose someone from the list or create a new contact.')}</p>
      </div>
    </div>`;
    return;
  }
  el.innerHTML = renderContactView(c);
}

function renderAll() {
  syncShellClasses();
  renderSidebar();
  renderListControls();
  renderList();
  renderDetail();
}

function syncDraftFromForm() {
  const form = document.getElementById('ct-edit-form');
  if (!form || !_draft) return;
  const val = (name) => /** @type {HTMLInputElement | null} */ (form.querySelector(`[name="${name}"]`))?.value ?? '';
  const bookEl = /** @type {HTMLSelectElement | null} */ (form.querySelector('[name="book"]'));
  if (bookEl) _draft.book = bookEl.value;
  _draft.first_name = val('first_name');
  _draft.last_name = val('last_name');
  _draft.fn = val('fn');
  _draft.org = val('org');
  _draft.title = val('title');
  _draft.nickname = val('nickname');
  const rawBday = val('birthday');
  if (rawBday) {
    _draft.birthday = rawBday;
    _draft._clearBirthday = false;
  } else if (
    !_draft._clearBirthday &&
    typeof _draft._origBirthday === 'string' &&
    _draft._origBirthday.startsWith('--')
  ) {
    // Preserve yearless RFC 6350 birthday (--MM-DD) when the date picker was left untouched
    _draft.birthday = _draft._origBirthday;
  } else {
    _draft.birthday = '';
  }
  _draft.notes = val('notes');
  _draft.groups = val('groups')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  for (const kind of ['phones', 'emails', 'urls']) {
    const arr = _draft[kind] || [];
    for (let i = 0; i < arr.length; i += 1) {
      const tEl = /** @type {HTMLSelectElement | null} */ (
        form.querySelector(`[data-ct-arr="${kind}"][data-ct-idx="${i}"][data-ct-prop="type"]`)
      );
      const vEl = /** @type {HTMLInputElement | null} */ (
        form.querySelector(`[data-ct-arr="${kind}"][data-ct-idx="${i}"][data-ct-prop="value"]`)
      );
      if (tEl) arr[i].type = tEl.value;
      if (vEl) arr[i].value = vEl.value;
    }
  }
  const addrs = _draft.addresses || [];
  for (let i = 0; i < addrs.length; i += 1) {
    for (const prop of ['type', 'street', 'city', 'region', 'postal', 'country']) {
      const aEl = /** @type {HTMLInputElement | HTMLSelectElement | null} */ (
        form.querySelector(`[data-ct-arr="addresses"][data-ct-idx="${i}"][data-ct-prop="${prop}"]`)
      );
      if (aEl) addrs[i][prop] = aEl.value;
    }
  }
}

async function saveDraft() {
  if (_saving || !_draft) return;
  syncDraftFromForm();
  _saving = true;
  renderDetail();
  const payload = {
    fn: _draft.fn,
    first_name: _draft.first_name,
    last_name: _draft.last_name,
    nickname: _draft.nickname,
    org: _draft.org,
    title: _draft.title,
    emails: (_draft.emails || []).filter((x) => x.value?.trim()),
    phones: (_draft.phones || []).filter((x) => x.value?.trim()),
    urls: (_draft.urls || []).filter((x) => x.value?.trim()),
    addresses: (_draft.addresses || []).filter((a) =>
      [a.street, a.city, a.region, a.postal, a.country].some((v) => String(v || '').trim())
    ),
    birthday: _draft.birthday || '',
    notes: _draft.notes || '',
    groups: _draft.groups || [],
    if_match: _draft.etag || '',
  };
  try {
    let res;
    if (_draft.name) {
      res = await api.put(`/api/contacts/${_draft.book}/${encodeURIComponent(_draft.name)}`, payload);
    } else {
      res = await api.post(`/api/contacts/${_draft.book}`, payload);
    }
    if (!isOpen()) return;
    const saved = res?.contact;
    _editing = false;
    _draft = null;
    _saving = false;
    if (saved) _selectedKey = cardKey(saved);
    showToast(t('ct.saved', 'Contact saved'), 'success');
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _saving = false;
    _errorMsg = (err && err.message) || t('ct.save_failed', 'Could not save contact.');
    renderDetail();
  }
}

function startNewDraft() {
  _mode = 'contacts';
  _editing = true;
  _navOpen = false;
  _phoneDetail = true;
  _draft = {
    book: activeWriteBook(),
    name: '',
    etag: '',
    fn: '',
    first_name: '',
    last_name: '',
    nickname: '',
    org: '',
    title: '',
    birthday: '',
    _origBirthday: '',
    _clearBirthday: false,
    notes: '',
    groups: _groupFilter ? [_groupFilter] : [],
    phones: [{ type: 'cell', value: '' }],
    emails: [{ type: 'home', value: '' }],
    urls: [],
    addresses: [],
  };
  renderAll();
  /** @type {HTMLInputElement | null} */ (document.getElementById('ct-f-first'))?.focus();
}

function startEditSelected() {
  const c = selectedContact();
  if (!c) return;
  _editing = true;
  _phoneDetail = true;
  _draft = {
    ...c,
    _origBirthday: c.birthday || '',
    _clearBirthday: false,
    phones: (c.phones || []).map((x) => ({ ...x })),
    emails: (c.emails || []).map((x) => ({ ...x })),
    urls: (c.urls || []).map((x) => ({ ...x })),
    addresses: (c.addresses || []).map((x) => ({ ...x })),
    groups: [...(c.groups || [])],
  };
  if (!_draft.phones.length) _draft.phones.push({ type: 'cell', value: '' });
  if (!_draft.emails.length) _draft.emails.push({ type: 'home', value: '' });
  syncShellClasses();
  renderDetail();
  /** @type {HTMLInputElement | null} */ (document.getElementById('ct-f-first'))?.focus();
}

function closeIoMenu() {
  const ioMenu = /** @type {HTMLDetailsElement | null} */ (document.getElementById('ct-io-menu'));
  if (ioMenu) ioMenu.open = false;
}

function wireEvents(win) {
  win.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      const ioMenu = /** @type {HTMLDetailsElement | null} */ (document.getElementById('ct-io-menu'));
      if (ioMenu?.open) {
        e.preventDefault();
        ioMenu.open = false;
        return;
      }
      if (_navOpen) {
        e.preventDefault();
        _navOpen = false;
        syncShellClasses();
        return;
      }
      if (_editing) {
        e.preventDefault();
        _editing = false;
        _draft = null;
        if (!_selectedKey) _phoneDetail = false;
        syncShellClasses();
        renderDetail();
      }
    }
  });

  win.addEventListener('input', (e) => {
    const el = /** @type {HTMLInputElement | null} */ (e.target);
    if (el?.id === 'ct-search') {
      _search = el.value || '';
      const clearBtn = document.getElementById('ct-search-clear');
      if (clearBtn) clearBtn.hidden = !_search;
      renderList();
    }
  });

  win.addEventListener('change', async (e) => {
    const el = /** @type {HTMLInputElement | null} */ (e.target);
    if (el?.id === 'ct-import-file' && el.files?.[0]) {
      if (_busy) return;
      const file = el.files[0];
      el.value = '';
      _busy = true;
      try {
        const text = await file.text();
        const book = activeWriteBook();
        const res = await api.post(`/api/contacts/${book}/import`, { vcf: text });
        if (!isOpen()) return;
        const n = Number(res?.imported || 0);
        if (n > 0) {
          showToast(
            t('ct.imported_toast', 'Imported {n, plural, one {# contact} other {# contacts}}', { n }),
            'success'
          );
        } else {
          showToast(
            t('ct.import_none', 'No new contacts imported (skipped: {skipped}, errors: {errors})', {
              skipped: Number(res?.skipped || 0),
              errors: Number(res?.errors || 0),
            }),
            'warning'
          );
        }
        await loadOverview();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ct.import_failed', 'Could not import .vcf file.');
        renderDetail();
      } finally {
        _busy = false;
      }
    }
  });

  win.addEventListener('submit', async (e) => {
    const form = /** @type {HTMLFormElement | null} */ (e.target);
    if (form?.id === 'ct-edit-form') {
      e.preventDefault();
      await saveDraft();
    }
  });

  win.addEventListener('click', async (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (!target) return;

    if (!target.closest('#ct-io-menu')) closeIoMenu();

    const winBtn = target.closest('[data-ctw]');
    if (winBtn) {
      const act = winBtn.getAttribute('data-ctw');
      if (act === 'min') hideWindow(win, 'min');
      else if (act === 'max') applyWindowSnap?.(win, DOCK_ID, win.classList.contains('maximized') ? 'restore' : 'max');
      else if (act === 'close') closeContactsApp();
      return;
    }

    const sortBtn = target.closest('[data-ct-sort]');
    if (sortBtn) {
      _sortBy = _sortBy === 'name' ? 'last' : 'name';
      renderListControls();
      renderList();
      return;
    }

    const chipBtn = target.closest('[data-ct-chip]');
    if (chipBtn) {
      const chip = chipBtn.getAttribute('data-ct-chip');
      if (chip === 'favorites') {
        _mode = 'contacts';
        _favoritesOnly = !_favoritesOnly;
      } else if (chip === 'clear-book') {
        _bookFilter = 'all';
        _serverDupCount = null;
      } else if (chip === 'clear-group') {
        _groupFilter = '';
      }
      renderAll();
      return;
    }

    const navBtn = target.closest('[data-ct-nav]');
    if (navBtn) {
      const nav = navBtn.getAttribute('data-ct-nav');
      _editing = false;
      _draft = null;
      _navOpen = false;
      if (nav === 'book-all') {
        _mode = 'contacts';
        if (_bookFilter !== 'all') _serverDupCount = null;
        _bookFilter = 'all';
        _groupFilter = '';
        _favoritesOnly = false;
        _phoneDetail = false;
        renderAll();
      } else if (nav === 'book-contacts') {
        _mode = 'contacts';
        if (_bookFilter !== 'contacts') _serverDupCount = null;
        _bookFilter = 'contacts';
        _groupFilter = '';
        _favoritesOnly = false;
        _phoneDetail = false;
        renderAll();
      } else if (nav === 'book-household') {
        _mode = 'contacts';
        if (_bookFilter !== 'household') _serverDupCount = null;
        _bookFilter = 'household';
        _groupFilter = '';
        _favoritesOnly = false;
        _phoneDetail = false;
        renderAll();
      } else if (nav === 'favorites') {
        _mode = 'contacts';
        _groupFilter = '';
        _favoritesOnly = true;
        _phoneDetail = false;
        renderAll();
      } else if (nav === 'group') {
        _mode = 'contacts';
        _favoritesOnly = false;
        _groupFilter = navBtn.getAttribute('data-ct-group') || '';
        _phoneDetail = false;
        renderAll();
      } else if (nav === 'birthdays') {
        _mode = 'birthdays';
        _phoneDetail = true;
        renderAll();
      } else if (nav === 'duplicates') {
        _mode = 'duplicates';
        _phoneDetail = true;
        syncShellClasses();
        renderSidebar();
        await loadDuplicates();
      } else if (nav === 'deleted') {
        _mode = 'deleted';
        _phoneDetail = true;
        syncShellClasses();
        renderSidebar();
        await loadDeleted();
      }
      return;
    }

    const selBtn = target.closest('[data-ct-select]');
    if (selBtn) {
      _mode = 'contacts';
      _editing = false;
      _draft = null;
      _navOpen = false;
      _phoneDetail = true;
      _selectedKey = selBtn.getAttribute('data-ct-select') || '';
      renderAll();
      return;
    }

    const jumpBtn = target.closest('[data-ct-jump]');
    if (jumpBtn) {
      _mode = 'contacts';
      if (_bookFilter !== 'all') _serverDupCount = null;
      _bookFilter = 'all';
      _groupFilter = '';
      _favoritesOnly = false;
      _phoneDetail = true;
      _selectedKey = jumpBtn.getAttribute('data-ct-jump') || '';
      renderAll();
      return;
    }

    const copyBtn = target.closest('[data-ct-copy]');
    if (copyBtn) {
      await copyText(copyBtn.getAttribute('data-ct-copy') || '');
      showToast(t('ct.copied', 'Copied to clipboard'), 'success');
      return;
    }

    const addKind = target.closest('[data-ct-add]')?.getAttribute('data-ct-add');
    if (addKind && _draft) {
      syncDraftFromForm();
      if (addKind === 'addresses') {
        _draft.addresses = [
          ...(_draft.addresses || []),
          { type: 'home', street: '', city: '', region: '', postal: '', country: '' },
        ];
      } else {
        _draft[addKind] = [...(_draft[addKind] || []), { type: addKind === 'phones' ? 'cell' : 'home', value: '' }];
      }
      renderDetail();
      return;
    }

    const remSpec = target.closest('[data-ct-rem]')?.getAttribute('data-ct-rem');
    if (remSpec && _draft) {
      syncDraftFromForm();
      const [kind, idxStr] = remSpec.split(':');
      const idx = Number(idxStr);
      if (Array.isArray(_draft[kind])) _draft[kind].splice(idx, 1);
      renderDetail();
      return;
    }

    const mergeBtn = target.closest('[data-ct-merge-a]');
    if (mergeBtn) {
      if (_busy) return;
      const book = mergeBtn.getAttribute('data-ct-merge-book') || 'contacts';
      const primary_name = mergeBtn.getAttribute('data-ct-merge-a') || '';
      const secondary_name = mergeBtn.getAttribute('data-ct-merge-b') || '';
      _busy = true;
      renderDetail();
      try {
        await api.post(`/api/contacts/${book}/merge`, { primary_name, secondary_name });
        if (!isOpen()) return;
        showToast(t('ct.merged', 'Contacts merged'), 'success');
        await loadOverview();
        if (_mode === 'duplicates') await loadDuplicates();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ct.merge_failed', 'Could not merge contacts.');
        renderDetail();
      } finally {
        _busy = false;
        if (isOpen()) renderDetail();
      }
      return;
    }

    const restoreBtn = target.closest('[data-ct-restore]');
    if (restoreBtn) {
      if (_busy) return;
      const restoreId = restoreBtn.getAttribute('data-ct-restore') || '';
      const book = restoreBtn.getAttribute('data-ct-book') || activeWriteBook();
      _busy = true;
      renderDetail();
      try {
        await api.post(`/api/contacts/${book}/deleted/${encodeURIComponent(restoreId)}/restore`, {});
        if (!isOpen()) return;
        showToast(t('ct.restored', 'Contact restored'), 'success');
        await loadOverview();
        if (_mode === 'deleted') await loadDeleted();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ct.restore_failed', 'Could not restore contact.');
        renderDetail();
      } finally {
        _busy = false;
        if (isOpen()) renderDetail();
      }
      return;
    }

    const purgeBtn = target.closest('[data-ct-purge]');
    if (purgeBtn) {
      if (_busy) return;
      if (!window.confirm(t('ct.confirm_purge', 'Permanently delete this contact? This cannot be undone.'))) return;
      const purgeId = purgeBtn.getAttribute('data-ct-purge') || '';
      const book = purgeBtn.getAttribute('data-ct-book') || activeWriteBook();
      _busy = true;
      renderDetail();
      try {
        await api.delete(`/api/contacts/${book}/deleted/${encodeURIComponent(purgeId)}`);
        if (!isOpen()) return;
        await loadOverview();
        if (_mode === 'deleted') await loadDeleted();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ct.delete_failed', 'Could not delete contact.');
        renderDetail();
      } finally {
        _busy = false;
        if (isOpen()) renderDetail();
      }
      return;
    }

    const act = target.closest('[data-ct-act]')?.getAttribute('data-ct-act');
    if (!act) return;
    if (act === 'new') {
      startNewDraft();
    } else if (act === 'edit') {
      startEditSelected();
    } else if (act === 'favorite') {
      const c = selectedContact();
      if (!c) return;
      toggleFavorite(c);
      renderAll();
    } else if (act === 'export-one') {
      const c = selectedContact();
      if (c) downloadSingleVcard(c);
    } else if (act === 'cancel-edit') {
      _editing = false;
      _draft = null;
      if (!_selectedKey) _phoneDetail = false;
      syncShellClasses();
      renderDetail();
    } else if (act === 'phone-back') {
      _editing = false;
      _draft = null;
      _phoneDetail = false;
      if (_mode !== 'contacts') _mode = 'contacts';
      renderAll();
    } else if (act === 'open-nav') {
      _navOpen = true;
      syncShellClasses();
    } else if (act === 'close-nav') {
      _navOpen = false;
      syncShellClasses();
    } else if (act === 'clear-search') {
      _search = '';
      const searchEl = /** @type {HTMLInputElement | null} */ (document.getElementById('ct-search'));
      if (searchEl) {
        searchEl.value = '';
        searchEl.focus();
      }
      renderListControls();
      renderList();
    } else if (act === 'clear-bday' && _draft) {
      syncDraftFromForm();
      _draft.birthday = '';
      _draft._origBirthday = '';
      _draft._clearBirthday = true;
      renderDetail();
    } else if (act === 'delete') {
      const c = selectedContact();
      if (!c || _busy) return;
      _busy = true;
      renderDetail();
      try {
        await api.delete(`/api/contacts/${c.book}/${encodeURIComponent(c.name)}`);
        if (!isOpen()) return;
        showToast(t('ct.deleted_toast', 'Moved to Recently deleted'), 'success');
        _selectedKey = '';
        _phoneDetail = false;
        await loadOverview();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ct.delete_failed', 'Could not delete contact.');
        renderDetail();
      } finally {
        _busy = false;
      }
    } else if (act === 'import') {
      closeIoMenu();
      /** @type {HTMLInputElement | null} */ (document.getElementById('ct-import-file'))?.click();
    } else if (act === 'export') {
      closeIoMenu();
      const book = _bookFilter === 'household' ? 'household' : 'contacts';
      window.open(signedUrl(`/api/contacts/${book}/export.vcf`, SHORT_URL_SECS), '_blank', 'noopener');
    } else if (act === 'empty-deleted') {
      if (_busy) return;
      if (!window.confirm(t('ct.confirm_empty', 'Permanently delete all contacts in Recently deleted?'))) return;
      const books = targetEditableBooks();
      _busy = true;
      renderDetail();
      try {
        await Promise.all(books.map((b) => api.delete(`/api/contacts/${b}/deleted`)));
        if (!isOpen()) return;
        await loadOverview();
        if (_mode === 'deleted') await loadDeleted();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ct.delete_failed', 'Could not delete contact.');
        renderDetail();
      } finally {
        _busy = false;
        if (isOpen()) renderDetail();
      }
    } else if (act === 'open-sync-settings') {
      _navOpen = false;
      syncShellClasses();
      import('../calendar-app/calendar-app.js')
        .then((m) => m.openCalendarApp?.({ view: 'settings' }))
        .catch((err) => console.error('Could not open Calendar sync settings:', err));
    } else if (act === 'dismiss-error') {
      _errorMsg = '';
      renderDetail();
    }
  });
}

export async function openContactsApp() {
  showWindow();
  await loadOverview();
}

export default { openContactsApp, closeContactsApp };
