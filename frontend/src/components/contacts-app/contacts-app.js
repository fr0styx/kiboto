/**
 * Built-in native 3-pane Contacts app.
 * Manages personal ("My contacts", strictly private) and shared ("Household", kids read-only)
 * address books backed by CardDAV SQLite (`contacts.db` on system disk — zero pool/HDD wakes),
 * with contact photo editing, bulk multi-select & move/copy, CSV/vCard import/export, synced
 * per-user favorites, first-class group management, A–Z jump rail + keyboard shortcuts, in-app
 * CardDAV setup sheet, Calendar birthday bridge, 30-day Recently Deleted, and duplicate merge.
 * Loaded lazily on first open (0 B first-load budget).
 */
import { api } from '../../api.js';
import { readSwr, writeSwr, isSwrSame } from '../../app-swr.js';
import { setStateHooks, applyPendingAppState } from '../dock/app-state-registry.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { addLateIcons } from '../../icons/late-icons.js';
import { watchSideScroll } from '../../side-scroll.js';
import { SHORT_URL_SECS, signedUrl } from '../../signed-url.js';
import { formatDate } from '../../format.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { copyText } from '../../utils.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import { canOpen, currentUser } from '../../route-access.js';
import '../../styles/contacts-lazy.css';
import {
  attachFilterChipBar,
  attachMasterDetail,
  attachTouchScrubRail,
  prefersReducedMotion,
} from '../../ui/mobile-primitives.js';

await loadTexts('contacts');
addLateIcons();

export const WIN_ID = 'contacts-window';
export const DOCK_ID = 'contacts';
export const ICON = '#i-contacts';

const SAFE_PHOTO_RE = /^data:image\/(jpeg|png|webp|gif);base64,[A-Za-z0-9+/=\s]+$/i;
const SAFE_HTTP_RE = /^https?:\/\//i;
const AZ_LETTERS = [...'ABCDEFGHIJKLMNOPQRSTUVWXYZ', '#'];
const MAX_PHOTO_UPLOAD_BYTES = 10 * 1024 * 1024;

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
  message: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
  edit: '<path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.12 2.12 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/>',
  copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
  chevLeft: '<polyline points="15 18 9 12 15 6"/>',
  menu: '<line x1="4" y1="7" x2="20" y2="7"/><line x1="4" y1="12" x2="20" y2="12"/><line x1="4" y1="17" x2="20" y2="17"/>',
  sort: '<path d="M3 7h12M3 12h8M3 17h4M17 6v12m0 0l-3-3m3 3l3-3"/>',
  checkSq: '<polyline points="9 11 12 14 22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>',
  swap: '<polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/>',
  calendar:
    '<rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/>',
  camera:
    '<path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/>',
  move: '<path d="M5 12h14"/><polyline points="12 5 19 12 12 19"/>',
  mapPin: '<path d="M21 10c0 7-9 13-9 13S3 17 3 10a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/>',
  qr: '<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/><path d="M14 14h3v3h-3zM20 14v3h-1M14 20h3M20 20h1"/>',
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
const SEARCH_DEBOUNCE_MS = 100;
/** @type {ReturnType<typeof setTimeout> | null} */
let _searchTimer = null;
/** @type {'contacts' | 'birthdays' | 'duplicates' | 'deleted' | 'sync'} */
let _mode = 'contacts';
let _selectedKey = ''; // `${book}:${name}`
let _editing = false;
/** @type {any} */
let _draft = null;
/** @type {any} "Use a photo from Photos" open in the edit form (contact-face-photo.js) */
let _facePick = null;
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
let _qrOpen = false;
/** @type {ReturnType<typeof attachMasterDetail> | null} */
let _masterDetail = null;
/** @type {(() => void) | null} */
let _stopScrubRail = null;
let _navOpen = false;
let _selectMode = false;
/** @type {Set<string>} */
let _selectedSet = new Set();
let _lastCheckedKey = '';
/** @type {'' | 'group' | 'move'} */
let _bulkPanel = '';
let _renamingGroup = '';
/** @type {30 | 60 | 366} */
let _bdayDays = 60;
/** @type {(() => void) | null} */
let _unwatchChips = null;
/** @type {{ imported: number, skipped: number, errors: number, truncated: boolean, totalFound: number } | null} */
let _importBanner = null;
/** @type {any} */
let _phoneSync = null;
let _phoneSyncForm = false;
/** @type {{ name: string, password: string } | null} */
let _phoneSyncMade = null;
let _phoneSyncSeq = 0;

function isOpen() {
  return Boolean(document.getElementById(WIN_ID));
}

function cardKey(c) {
  return `${c.book}:${c.name}`;
}

function parseCardKey(key) {
  const idx = String(key || '').indexOf(':');
  if (idx <= 0) return null;
  return { book: key.slice(0, idx), name: key.slice(idx + 1) };
}

function isFavorite(c) {
  return Boolean(c?.favorite);
}

/**
 * Center-crops an image file to a 256x256 JPEG data URL (quality 0.82) using HTML5 Canvas.
 * @param {Blob} file
 * @returns {Promise<string>}
 */
export async function resizePhotoToDataUrl(file) {
  if (!file || file.size > MAX_PHOTO_UPLOAD_BYTES) {
    throw new Error('Photo file exceeds 10 MB limit');
  }
  if (String(file.type || '').toLowerCase() === 'image/svg+xml') {
    throw new Error('SVG images are not supported');
  }
  const url = URL.createObjectURL(file);
  try {
    const img = await new Promise((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error('Image load failed'));
      el.src = url;
    });
    const w = img.naturalWidth || img.width || 256;
    const h = img.naturalHeight || img.height || 256;
    const side = Math.min(w, h) || 1;
    const sx = Math.floor((w - side) / 2);
    const sy = Math.floor((h - side) / 2);
    const canvas = document.createElement('canvas');
    canvas.width = 256;
    canvas.height = 256;
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('Canvas unavailable');
    ctx.drawImage(img, sx, sy, side, side, 0, 0, 256, 256);
    const dataUrl = canvas.toDataURL('image/jpeg', 0.82);
    if (!SAFE_PHOTO_RE.test(dataUrl)) throw new Error('Invalid encoded photo');
    return dataUrl;
  } finally {
    URL.revokeObjectURL(url);
  }
}

async function toggleFavorite(c) {
  if (!c) return;
  const prev = Boolean(c.favorite);
  const next = !prev;
  c.favorite = next;
  renderAll();
  try {
    const res = await api.put(`/api/contacts/${c.book}/${encodeURIComponent(c.name)}/favorite`, { favorite: next });
    if (!isOpen()) return;
    if (res && typeof res.favorite === 'boolean') c.favorite = res.favorite;
    renderAll();
  } catch (err) {
    if (!isOpen()) return;
    c.favorite = prev;
    _errorMsg = (err && err.message) || t('ct.favorite_failed', 'Could not update favorite.');
    renderAll();
  }
}

const SAFE_CONTACT_PHOTO_API_RE = /^\/api\/contacts\/[a-z0-9_-]+\/[^?#\s]+\/photo(?:\?[^#\s]*)?$/i;

function safePhotoUrl(url, size = 'md') {
  if (typeof url !== 'string' || !url) return '';
  if (SAFE_PHOTO_RE.test(url)) return url;
  if (SAFE_CONTACT_PHOTO_API_RE.test(url)) {
    const px = size === 'lg' ? 256 : 96;
    const sep = url.includes('?') ? '&' : '?';
    const sized = /[?&]s=/.test(url) ? url : `${url}${sep}s=${px}`;
    return signedUrl(sized);
  }
  return '';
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

function nextBirthdayIso(bday) {
  const s = String(bday || '').trim();
  if (!s) return '';
  let month;
  let day;
  if (/^--\d{2}-\d{2}$/.test(s)) {
    month = Number(s.slice(2, 4));
    day = Number(s.slice(5, 7));
  } else if (/^\d{4}-\d{2}-\d{2}/.test(s)) {
    month = Number(s.slice(5, 7));
    day = Number(s.slice(8, 10));
  } else {
    return '';
  }
  if (month < 1 || month > 12 || day < 1 || day > 31) return '';
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  for (const yr of [today.getFullYear(), today.getFullYear() + 1]) {
    let d = day;
    if (month === 2 && day === 29) {
      const leap = (yr % 4 === 0 && yr % 100 !== 0) || yr % 400 === 0;
      if (!leap) d = 28;
    }
    const cand = new Date(yr, month - 1, d);
    if (cand >= today) {
      const mm = String(month).padStart(2, '0');
      const dd = String(d).padStart(2, '0');
      return `${yr}-${mm}-${dd}`;
    }
  }
  return '';
}

/** A birthday as people say it ("29 December 1988", "29 December" without a year); anything else as stored. */
function birthdayText(bday) {
  const s = String(bday || '').trim();
  let m = /^--(\d{2})-(\d{2})$/.exec(s);
  if (m) return formatDate(new Date(2000, Number(m[1]) - 1, Number(m[2])), { day: 'numeric', month: 'long' }, s);
  m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  if (m) return formatDate(new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])), { dateStyle: 'long' }, s);
  return s;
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

function groupEditableCount(g) {
  if (typeof g?.editable_count === 'number') return g.editable_count;
  const all = Array.isArray(_overview?.contacts) ? _overview.contacts : [];
  const low = String(g?.name || '').toLowerCase();
  let count = 0;
  for (const c of all) {
    if (!bookMeta(c.book).can_edit) continue;
    if ((c.groups || []).some((x) => String(x).toLowerCase() === low)) count += 1;
  }
  return count;
}

function estimateDuplicateCount() {
  if (_serverDupCount !== null) return _serverDupCount;
  const contacts = Array.isArray(_overview?.contacts) ? _overview.contacts : [];
  const editable = new Set(targetEditableBooks());
  /** @type {Map<string, Set<string>>} */
  const buckets = new Map();
  /** @type {Map<string, string>} */
  const parent = new Map();
  const find = (x) => {
    let cur = x;
    while ((parent.get(cur) || cur) !== cur) {
      const p = parent.get(cur) || cur;
      parent.set(cur, parent.get(p) || p);
      cur = p;
    }
    return cur;
  };
  const union = (a, b) => {
    const ra = find(a);
    const rb = find(b);
    if (ra !== rb) parent.set(rb, ra);
  };
  const addKey = (bk, key, cardName) => {
    const full = `${bk}:${key}`;
    const node = `${bk}:${cardName}`;
    let set = buckets.get(full);
    if (!set) {
      set = new Set();
      buckets.set(full, set);
    }
    for (const other of set) {
      if (!parent.has(other)) parent.set(other, other);
      if (!parent.has(node)) parent.set(node, node);
      union(other, node);
    }
    set.add(node);
  };
  for (const c of contacts) {
    if (!editable.has(c.book)) continue;
    const fn = String(c.fn || '')
      .trim()
      .toLowerCase()
      .replace(/\s+/g, ' ');
    if (fn && fn !== 'unnamed') addKey(c.book, `n:${fn}`, c.name);
    for (const em of c.emails || []) {
      const v = String(em.value || '')
        .trim()
        .toLowerCase();
      if (v) addKey(c.book, `e:${v}`, c.name);
    }
    for (const p of c.phones || []) {
      const digits = String(p.value || '').replace(/\D+/g, '');
      if (digits.length >= 7) addKey(c.book, `p:${digits.slice(-10)}`, c.name);
    }
  }
  /** @type {Map<string, number>} */
  const clusterSizes = new Map();
  for (const node of parent.keys()) {
    const root = find(node);
    clusterSizes.set(root, (clusterSizes.get(root) || 0) + 1);
  }
  let count = 0;
  for (const sz of clusterSizes.values()) {
    if (sz >= 2) count += 1;
  }
  return count;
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
  const qDigits = q.replace(/\D+/g, '');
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
    if (hay.includes(q)) return true;
    if (qDigits.length >= 3) {
      return (c.phones || []).some((p) =>
        String(p.value || '')
          .replace(/\D+/g, '')
          .includes(qDigits)
      );
    }
    return false;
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
    .replace(/\r\n|\r|\n/g, '\\n')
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

export function buildSingleVcard(c) {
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

function triggerVcardDownload(text, filename) {
  const blob = new Blob([text], { type: 'text/vcard;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function downloadSingleVcard(c) {
  const slug =
    String(c.fn || 'contact')
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-|-$/g, '') || 'contact';
  const filename = `${slug}.vcf`;
  try {
    if (typeof api.downloadBlob === 'function') {
      await api.downloadBlob('/api/contacts/export-selected?raw=1', filename, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ items: [{ book: c.book, name: c.name }] }),
      });
      return;
    }
    const res = await api.post('/api/contacts/export-selected', { items: [{ book: c.book, name: c.name }] });
    if (res?.vcf) {
      triggerVcardDownload(res.vcf, filename);
      return;
    }
  } catch (err) {
    showToast((err && err.message) || t('ct.export_failed', 'Could not export contact.'), 'error');
    return;
  }
  const text = buildSingleVcard(c);
  triggerVcardDownload(text, filename);
}

function selectedBulkItems() {
  const all = Array.isArray(_overview?.contacts) ? _overview.contacts : [];
  const validKeys = new Set(all.map((c) => cardKey(c)));
  /** @type {{ book: string, name: string }[]} */
  const items = [];
  for (const k of _selectedSet) {
    if (!validKeys.has(k)) continue;
    const parsed = parseCardKey(k);
    if (parsed) items.push(parsed);
  }
  return items;
}

function jumpToAlphaLetter(win, letter) {
  if (!win || !letter) return;
  const esc = typeof CSS !== 'undefined' && typeof CSS.escape === 'function' ? CSS.escape(letter) : letter;
  const head = win.querySelector(`#ct-list [data-ct-alpha="${esc}"]`);
  head?.scrollIntoView?.({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'start' });
}

function isPhoneShell() {
  return Boolean(document.body?.classList?.contains('phone-shell'));
}

function clearPhoneHeader() {
  /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(WIN_ID);
}

function openContactsMoreSheet() {
  const canEdit = bookMeta(activeWriteBook()).can_edit;
  const dupCount = _serverDupCount !== null ? _serverDupCount : estimateDuplicateCount();
  const items = [
    {
      id: 'ct-sync',
      label: t('ct.sync_phones', 'Sync on phones'),
      subtitle: t('ct.sync_note', 'Syncs with iPhone, Android, Mac, and Thunderbird over CardDAV.'),
      iconHref: '#i-sync',
      onClick: () => {
        _mode = 'sync';
        _editing = false;
        _phoneDetail = true;
        _navOpen = false;
        syncShellClasses();
        renderAll();
        void loadPhoneSync();
      },
    },
    {
      id: 'ct-birthdays',
      label: t('ct.birthdays', 'Upcoming birthdays'),
      iconHref: '#i-calendar',
      onClick: () => {
        _mode = 'birthdays';
        _editing = false;
        _phoneDetail = true;
        _navOpen = false;
        syncShellClasses();
        renderAll();
      },
    },
    {
      id: 'ct-duplicates',
      label: t('ct.duplicates', 'Duplicates'),
      subtitle: dupCount > 0 ? String(dupCount) : '',
      iconHref: '#i-users',
      onClick: () => {
        _mode = 'duplicates';
        _editing = false;
        _phoneDetail = true;
        _navOpen = false;
        syncShellClasses();
        renderAll();
        void loadDuplicates();
      },
    },
    {
      id: 'ct-deleted',
      label: t('ct.recently_deleted', 'Recently deleted'),
      iconHref: '#i-trash',
      onClick: () => {
        _mode = 'deleted';
        _editing = false;
        _phoneDetail = true;
        _navOpen = false;
        syncShellClasses();
        renderAll();
        void loadDeleted();
      },
    },
  ];
  if (canEdit) {
    items.push({
      id: 'ct-import',
      label: t('ct.import_file', 'Import (.vcf / .csv)'),
      iconHref: '#i-upload',
      onClick: () => /** @type {HTMLInputElement | null} */ (document.getElementById('ct-import-file'))?.click(),
    });
  }
  items.push(
    {
      id: 'ct-export',
      label: t('ct.export_vcf', 'Export'),
      iconHref: '#i-save',
      onClick: () => {
        const list = filteredContacts();
        if (!list.length) return;
        const text = list.map((c) => buildSingleVcard(c)).join('\r\n');
        triggerVcardDownload(text, 'contacts.vcf');
      },
    },
    {
      id: 'ct-books',
      label: t('ct.books_nav', 'Address books'),
      iconHref: '#i-contacts',
      onClick: () => {
        _navOpen = true;
        syncShellClasses();
      },
    }
  );
  void import('../../mobile-sheet.js').then(({ openMobileSheet }) => {
    openMobileSheet({ title: appTitle(), items });
  });
}

function openContactDetailSheet(c) {
  if (!c) return;
  const canEdit = bookMeta(c.book).can_edit;
  const otherBook = c.book === 'household' ? 'contacts' : 'household';
  const canCopyOther = bookMeta(otherBook).can_edit;
  const canMoveOther = canEdit && canCopyOther;
  const copyOtherLabel =
    otherBook === 'household'
      ? t('ct.copy_to_household', 'Copy to Household')
      : t('ct.copy_to_mine', 'Copy to My contacts');
  const moveOtherLabel =
    otherBook === 'household'
      ? t('ct.move_to_household', 'Move to Household')
      : t('ct.move_to_mine', 'Move to My contacts');
  const seePhotos = Boolean(c.photos_person && _overview?.photo_people);
  const clickAct = (act) =>
    /** @type {HTMLElement | null} */ (
      document.getElementById(WIN_ID)?.querySelector(`.ct-detail-actions [data-ct-act="${act}"]`)
    )?.click();
  const fav = isFavorite(c);
  const items = [
    {
      id: 'ct-fav',
      label: fav ? t('ct.unfavorite', 'Remove favorite') : t('ct.favorite', 'Favorite'),
      iconHref: '#i-contacts',
      onClick: () => void toggleFavorite(c),
    },
  ];
  if (seePhotos) {
    items.push({
      id: 'ct-photos',
      label: t('ctf.see_photos', 'Photos'),
      iconHref: '#i-camera',
      onClick: () => clickAct('open-photos-person'),
    });
  }
  items.push({
    id: 'ct-export-one',
    label: t('ct.export_vcard', 'Export vCard'),
    iconHref: '#i-save',
    onClick: () => void downloadSingleVcard(c),
  });
  if (canCopyOther && !_busy) {
    items.push({
      id: 'ct-copy-other',
      label: copyOtherLabel,
      iconHref: '/zi-sprite.svg#zi-files',
      onClick: () => clickAct('copy-other-book'),
    });
  }
  if (canMoveOther && !_busy) {
    items.push({
      id: 'ct-move-other',
      label: moveOtherLabel,
      iconHref: '/zi-sprite.svg#zi-arrow-right',
      onClick: () => clickAct('move-other-book'),
    });
  }
  if (canEdit && !_busy) {
    items.push({
      id: 'ct-delete',
      label: t('ct.delete', 'Delete'),
      iconHref: '#i-trash',
      destructive: true,
      onClick: () => clickAct('delete'),
    });
  }
  void import('../../mobile-sheet.js').then(({ openMobileSheet }) => {
    openMobileSheet({ title: String(c.fn || appTitle()), items });
  });
}

const MORE_ICON_HTML =
  '<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>';

function syncPhoneHeader() {
  const ps = /** @type {any} */ (globalThis).kibotoPhoneShell;
  const win = document.getElementById(WIN_ID);
  if (!ps?.setHeader || !isPhoneShell() || !win || !win.classList.contains('open')) return;
  const inDetail = _phoneDetail || _mode !== 'contacts' || _editing;
  if (inDetail) {
    const sel = _mode === 'contacts' ? selectedContact() : null;
    const title = _editing
      ? t('ct.edit_contact', 'Edit contact')
      : _mode === 'birthdays'
        ? t('ct.birthdays', 'Upcoming birthdays')
        : _mode === 'duplicates'
          ? t('ct.duplicates', 'Duplicates')
          : _mode === 'deleted'
            ? t('ct.recently_deleted', 'Recently deleted')
            : _mode === 'sync'
              ? t('ct.sync_phones', 'Sync on phones')
              : String(sel?.fn || appTitle());
    const canEdit = Boolean(sel && bookMeta(sel.book).can_edit);
    ps.setHeader({
      pageId: WIN_ID,
      title,
      onBack: () => /** @type {any} */ (win).pageBack?.(),
      primaryAction:
        _mode === 'contacts' && !_editing && sel && canEdit
          ? { label: t('ct.edit', 'Edit'), onClick: () => startEditSelected() }
          : null,
      actions:
        _mode === 'contacts' && !_editing && sel
          ? [
              {
                id: 'ct-detail-more',
                iconHtml: MORE_ICON_HTML,
                ariaLabel: t('ct.more', 'More'),
                onClick: () => openContactDetailSheet(sel),
              },
            ]
          : [],
    });
    return;
  }
  const canEdit = bookMeta(activeWriteBook()).can_edit;
  const actions = [];
  if (canEdit) {
    actions.push({
      id: 'ct-new',
      iconHref: '#i-plus',
      ariaLabel: t('ct.new_contact', 'New contact'),
      onClick: () => startNewDraft(),
    });
  }
  actions.push({
    id: 'ct-more',
    iconHtml: MORE_ICON_HTML,
    ariaLabel: t('ct.more', 'More'),
    onClick: () => openContactsMoreSheet(),
  });
  ps.setHeader({
    pageId: WIN_ID,
    title: activeScopeTitle(),
    onBack: _navOpen
      ? () => {
          _navOpen = false;
          syncShellClasses();
        }
      : null,
    actions,
  });
}

function syncShellClasses() {
  const shell = document.getElementById('ct-shell');
  if (!shell) return;
  shell.classList.toggle('is-phone-detail', _phoneDetail);
  shell.classList.toggle('is-nav-open', _navOpen);
  if (_masterDetail) {
    const sel = _phoneDetail ? selectedContact() : null;
    const title = sel ? String(sel.fn || sel.name || '') : '';
    _masterDetail.setPane(_phoneDetail ? 'detail' : 'list', { title });
  }
  syncPhoneHeader();
}

function hideWindow(win, how) {
  clearPhoneHeader();
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const d = dm();
  if (!d) return;
  if (how === 'close') d.unregister?.(DOCK_ID);
  else d.minimize?.(DOCK_ID);
}

export function closeContactsApp() {
  clearPhoneHeader();
  const win = document.getElementById(WIN_ID);
  _unwatchChips?.();
  _unwatchChips = null;
  _masterDetail?.destroy();
  _masterDetail = null;
  _stopScrubRail?.();
  _stopScrubRail = null;
  _overviewSeq += 1;
  _panelSeq += 1;
  _overview = null;
  _bookFilter = 'all';
  _groupFilter = '';
  _favoritesOnly = false;
  _sortBy = 'name';
  _search = '';
  if (_searchTimer) {
    clearTimeout(_searchTimer);
    _searchTimer = null;
  }
  _mode = 'contacts';
  _selectedKey = '';
  _editing = false;
  _draft = null;
  _facePick = null;
  _importBanner = null;
  _phoneSync = null;
  _phoneSyncForm = false;
  _phoneSyncMade = null;
  _phoneSyncSeq += 1;
  _saving = false;
  _busy = false;
  _errorMsg = '';
  _duplicates = [];
  _serverDupCount = null;
  _deleted = [];
  _phoneDetail = false;
  _qrOpen = false;
  _navOpen = false;
  _selectMode = false;
  _selectedSet = new Set();
  _lastCheckedKey = '';
  _bulkPanel = '';
  _renamingGroup = '';
  _bdayDays = 60;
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
        <section class="ct-list-pane" data-phone-pane="list" aria-label="${t('ct.list_nav', 'Contact list')}">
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
            <input type="file" id="ct-import-file" class="ct-hidden-file" accept=".vcf,.vcard,.csv,text/vcard,text/csv" aria-label="${t('ct.import_file', 'Import (.vcf / .csv)')}" />
          </div>
          <div class="ct-list-body">
            <div class="ct-list" id="ct-list"></div>
            <div class="ct-az-rail" id="ct-az-rail" role="navigation" aria-label="${t('ct.az_index', 'Alphabetical index')}" hidden></div>
          </div>
          <div class="ct-bulk-bar" id="ct-bulk-bar" hidden></div>
        </section>
        <section class="ct-detail-pane" id="ct-detail" data-phone-pane="detail" aria-label="${t('ct.detail_nav', 'Contact details')}"></section>
      </div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  const hdr = /** @type {HTMLElement | null} */ (win.querySelector('.os-window-header'));
  if (hdr) makeDraggable?.(win, hdr, DOCK_ID);
  const strip = document.getElementById('ct-chip-strip');
  if (strip) {
    const stopSide = watchSideScroll(strip);
    const chipBar = attachFilterChipBar(strip);
    _unwatchChips = () => {
      stopSide?.();
      chipBar.destroy();
    };
  }
  const shellEl = /** @type {HTMLElement | null} */ (win.querySelector('#ct-shell'));
  if (shellEl && !_masterDetail) {
    _masterDetail = attachMasterDetail(shellEl, {
      initialPane: _phoneDetail ? 'detail' : 'list',
      pageId: WIN_ID,
      manageHeader: false,
      backLabel: () => t('ct.back', 'Back'),
      onBack: () => {
        _phoneDetail = false;
        syncShellClasses();
      },
    });
  }
  /** @type {any} */ (win).pageBack = () => {
    if (_navOpen) {
      _navOpen = false;
      syncShellClasses();
      return true;
    }
    if (_editing) {
      _editing = false;
      _draft = null;
      renderAll();
      return true;
    }
    if (_phoneDetail || _mode !== 'contacts') {
      _phoneDetail = false;
      _mode = 'contacts';
      syncShellClasses();
      renderAll();
      return true;
    }
    return false;
  };
  const railEl = /** @type {HTMLElement | null} */ (win.querySelector('#ct-az-rail'));
  if (railEl && !_stopScrubRail) {
    _stopScrubRail = attachTouchScrubRail(railEl, {
      itemSelector: '.ct-az-btn:not([disabled]):not([data-disabled="1"])',
      letterAttr: 'data-ct-az',
      onSelect: (letter) => jumpToAlphaLetter(win, letter),
    });
  }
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
    if (!d.windows?.[DOCK_ID]?.el) d.register?.(DOCK_ID, win, ICON, appTitle(), false);
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = closeContactsApp;
    d.restore?.(DOCK_ID);
  }
  bringToFront?.(win);
  syncPhoneHeader();
  return win;
}

function applyContactsOverview(res) {
  _overview = res;
  _serverDupCount = null;
  _errorMsg = '';
  const allKeys = new Set((Array.isArray(res?.contacts) ? res.contacts : []).map((c) => cardKey(c)));
  for (const k of [..._selectedSet]) {
    if (!allKeys.has(k)) _selectedSet.delete(k);
  }
  const list = filteredContacts();
  if (_selectedKey && !selectedContact()) {
    _selectedKey = list[0] ? cardKey(list[0]) : '';
  } else if (!_selectedKey && list.length) {
    _selectedKey = cardKey(list[0]);
  }
}

async function loadOverview({ fromSwr = null } = {}) {
  const seq = ++_overviewSeq;
  const prevKey = _selectedKey;
  const prevHadError = Boolean(_errorMsg);
  try {
    const url = _bdayDays === 60 ? '/api/contacts/overview' : `/api/contacts/overview?bday_days=${_bdayDays}`;
    const res = await api.get(url);
    if (seq !== _overviewSeq || !isOpen()) return;
    if (_bdayDays === 60) {
      writeSwr('contacts:overview', res);
    }
    const unchanged = Boolean(fromSwr && !prevHadError && res !== fromSwr && isSwrSame(fromSwr, res));
    applyContactsOverview(res);
    if (unchanged && prevKey === _selectedKey) return;
  } catch (err) {
    if (seq !== _overviewSeq || !isOpen()) return;
    if (err?.status === 401 || err?.status === 403) {
      _overview = null;
    }
    _errorMsg = (err && err.message) || t('ct.load_failed', 'Could not load contacts.');
  }
  if (_editing) {
    syncShellClasses();
    renderSidebar();
    renderListControls();
    renderList();
    if (_errorMsg) showToast(_errorMsg, 'error');
  } else {
    renderAll();
  }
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
  const photo = safePhotoUrl(contact?.photo_data_url, size) || safePhotoUrl(contact?.photo_url, size);
  const sz = size === 'lg' ? ' is-lg' : size === 'sm' ? ' is-sm' : '';
  const col = avatarColorClass(contact?.fn || contact?.name || '');
  const cls = `ct-avatar ${col}${sz}`;
  if (photo) {
    return html`<span class="${cls}" aria-hidden="true"><img src="${photo}" alt="" loading="lazy" decoding="async" /></span>`;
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
            .map((g) => {
              const editCount = groupEditableCount(g);
              const canEditGroup = editCount > 0 && !_busy;
              const disabledTip =
                editCount === 0
                  ? t('ct.group_readonly_tip', 'No editable contacts in this group')
                  : t('ct.saving_tip', 'Saving…');
              if (_renamingGroup === g.name) {
                return html`<form class="ct-group-rename-form" id="ct-group-rename-form" data-ct-rename-old="${g.name}">
                  <input type="text" class="ct-input" id="ct-group-rename-input" name="new_name" value="${g.name}" maxlength="64" aria-label="${t('ct.rename_group', 'Rename group')}" required />
                  <div class="ct-detail-actions">
                    <button type="submit" class="ct-btn is-sm is-primary" title="${t('ct.save', 'Save')}" ${_busy ? raw('disabled') : raw('')}>${t('ct.save', 'Save')}</button>
                    <button type="button" class="ct-btn is-sm is-quiet" data-ct-act="cancel-rename-group">${t('ct.cancel', 'Cancel')}</button>
                  </div>
                </form>`;
              }
              return html`<div class="ct-group-row">
                ${navBtn(
                  'group',
                  'tag',
                  g.name,
                  '',
                  g.count,
                  _mode === 'contacts' && _groupFilter === g.name,
                  html`data-ct-group="${g.name}"`
                )}
                <span class="ct-group-acts">
                  <button type="button" class="ct-group-act" data-ct-group-rename="${g.name}" aria-label="${t('ct.rename_group', 'Rename group')}: ${g.name}" title="${canEditGroup ? t('ct.rename_group', 'Rename group') : disabledTip}" ${canEditGroup ? raw('') : raw('disabled')}>${svgIcon('edit', 'is-sm')}</button>
                  <button type="button" class="ct-group-act" data-ct-group-delete="${g.name}" aria-label="${t('ct.delete_group', 'Remove group')}: ${g.name}" title="${canEditGroup ? t('ct.delete_group', 'Remove group') : disabledTip}" ${canEditGroup ? raw('') : raw('disabled')}>${svgIcon('trash', 'is-sm')}</button>
                </span>
              </div>`;
            })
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
      <button type="button" class="ct-foot-btn${_mode === 'sync' ? ' is-active' : ''}" aria-current="${_mode === 'sync' ? 'page' : 'false'}" data-ct-nav="sync" title="${syncTitle}">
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
          <button type="button" class="ct-menu-item" data-ct-act="import" title="${canEdit ? t('ct.import_file', 'Import (.vcf / .csv)') : t('ct.readonly_tip', 'Read-only address book')}" ${canEdit ? raw('') : raw('disabled')}>${svgIcon('upload', 'is-sm')}<span>${t('ct.import_file', 'Import (.vcf / .csv)')}</span></button>
          <button type="button" class="ct-menu-item" data-ct-act="export" title="${t('ct.export_vcf', 'Export')}">${svgIcon('download', 'is-sm')}<span>${t('ct.export_vcf', 'Export')}</span></button>
          <button type="button" class="ct-menu-item" data-ct-act="export-csv" title="${t('ct.export_csv', 'Export CSV (.csv)')}">${svgIcon('download', 'is-sm')}<span>${t('ct.export_csv', 'Export CSV (.csv)')}</span></button>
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
      html`<button type="button" class="ct-chip${_selectMode ? ' is-on' : ''}" data-ct-chip="select-mode" aria-pressed="${_selectMode ? 'true' : 'false'}">${svgIcon('checkSq', 'is-sm')}<span>${_selectMode ? t('ct.select_done', 'Done') : t('ct.select_mode', 'Select')}</span></button>`,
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
    if (isPhoneShell()) {
      const groups = Array.isArray(_overview?.groups) ? _overview.groups.slice(0, 8) : [];
      for (const g of groups) {
        const gName = typeof g === 'string' ? g : String(g?.name || '');
        if (!gName || gName === _groupFilter) continue;
        chips.push(
          html`<button type="button" class="ct-chip" data-ct-nav="group" data-ct-group="${gName}">${svgIcon('tag', 'is-sm')}<span>${gName}</span></button>`
        );
      }
    }
    strip.innerHTML = html`${raw(chips.join(''))}`;
  }
}

function renderBulkBar() {
  const bar = document.getElementById('ct-bulk-bar');
  if (!bar) return;
  if (!_selectMode) {
    bar.hidden = true;
    bar.innerHTML = '';
    return;
  }
  bar.hidden = false;
  const visible = filteredContacts();
  const items = selectedBulkItems();
  const count = items.length;
  const allVisibleSelected =
    (visible.length > 0 && visible.every((c) => _selectedSet.has(cardKey(c)))) || (count > 0 && visible.length === 0);
  const editableCount = items.filter((it) => bookMeta(it.book).can_edit).length;
  const hhCanEdit = bookMeta('household').can_edit;
  const canMutate = count > 0 && editableCount === count && !_busy;
  const mutateTip = !count
    ? t('ct.bulk_none_tip', 'Select at least one contact first')
    : editableCount !== count
      ? t('ct.bulk_readonly_tip', 'Selected contacts are in a read-only address book')
      : t('ct.saving_tip', 'Saving…');
  const exportTip = !count
    ? t('ct.bulk_none_tip', 'Select at least one contact first')
    : t('ct.bulk_export', 'Export .vcf');
  const moveTip = !count
    ? t('ct.bulk_none_tip', 'Select at least one contact first')
    : t('ct.bulk_move_copy', 'Move / Copy');

  let subHtml = raw('');
  if (_bulkPanel === 'group') {
    const groups = Array.isArray(_overview?.groups) ? _overview.groups : [];
    subHtml = html`<div class="ct-bulk-sub">
      <input type="text" id="ct-bulk-group-input" class="ct-input" list="ct-bulk-group-list" placeholder="${t('ct.bulk_group_ph', 'Group name…')}" aria-label="${t('ct.bulk_group_ph', 'Group name…')}" maxlength="64" />
      <datalist id="ct-bulk-group-list">${raw(groups.map((g) => html`<option value="${g.name}"></option>`).join(''))}</datalist>
      <button type="button" class="ct-btn is-sm is-primary" data-ct-bulk="add-group" title="${canMutate ? t('ct.add_to_group', 'Add to group') : mutateTip}" ${canMutate ? raw('') : raw('disabled')}>${t('ct.add_to_group', 'Add to group')}</button>
      <button type="button" class="ct-btn is-sm is-quiet" data-ct-bulk="remove-group" title="${canMutate ? t('ct.remove_from_group', 'Remove from group') : mutateTip}" ${canMutate ? raw('') : raw('disabled')}>${t('ct.remove_from_group', 'Remove from group')}</button>
    </div>`;
  } else if (_bulkPanel === 'move' && hhCanEdit) {
    const canCopy = count > 0 && !_busy;
    subHtml = html`<div class="ct-bulk-sub">
      <button type="button" class="ct-btn is-sm is-quiet" data-ct-bulk="copy-household" title="${canCopy ? t('ct.copy_to_household', 'Copy to Household') : moveTip}" ${canCopy ? raw('') : raw('disabled')}>${t('ct.copy_to_household', 'Copy to Household')}</button>
      <button type="button" class="ct-btn is-sm is-quiet" data-ct-bulk="move-household" title="${canMutate ? t('ct.move_to_household', 'Move to Household') : mutateTip}" ${canMutate ? raw('') : raw('disabled')}>${t('ct.move_to_household', 'Move to Household')}</button>
      <button type="button" class="ct-btn is-sm is-quiet" data-ct-bulk="copy-contacts" title="${canCopy ? t('ct.copy_to_mine', 'Copy to My contacts') : moveTip}" ${canCopy ? raw('') : raw('disabled')}>${t('ct.copy_to_mine', 'Copy to My contacts')}</button>
      <button type="button" class="ct-btn is-sm is-quiet" data-ct-bulk="move-contacts" title="${canMutate ? t('ct.move_to_mine', 'Move to My contacts') : mutateTip}" ${canMutate ? raw('') : raw('disabled')}>${t('ct.move_to_mine', 'Move to My contacts')}</button>
    </div>`;
  }

  bar.innerHTML = html`
    <div class="ct-bulk-top">
      <button type="button" class="ct-btn is-sm is-quiet" data-ct-bulk="toggle-all">${allVisibleSelected ? t('ct.clear_selection', 'Clear') : t('ct.select_all', 'Select all')}</button>
      <span class="ct-bulk-count">${t('ct.selected_count', '{n} selected', { n: count })}</span>
    </div>
    <div class="ct-bulk-acts">
      <button type="button" class="ct-btn is-sm is-quiet" data-ct-bulk="panel-group" title="${canMutate ? t('ct.bulk_group', 'Group…') : mutateTip}" ${canMutate ? raw('') : raw('disabled')}>${svgIcon('tag', 'is-sm')}<span>${t('ct.bulk_group', 'Group…')}</span></button>
      ${
        hhCanEdit
          ? html`<button type="button" class="ct-btn is-sm is-quiet" data-ct-bulk="panel-move" title="${moveTip}" ${count > 0 && !_busy ? raw('') : raw('disabled')}>${svgIcon('move', 'is-sm')}<span>${t('ct.bulk_move_copy', 'Move / Copy')}</span></button>`
          : raw('')
      }
      <button type="button" class="ct-btn is-sm is-quiet" data-ct-bulk="export" title="${exportTip}" ${count > 0 && !_busy ? raw('') : raw('disabled')}>${svgIcon('download', 'is-sm')}<span>${t('ct.bulk_export', 'Export .vcf')}</span></button>
      <button type="button" class="ct-btn is-sm is-danger" data-ct-bulk="delete" title="${canMutate ? t('ct.delete', 'Delete') : mutateTip}" ${canMutate ? raw('') : raw('disabled')}>${svgIcon('trash', 'is-sm')}<span>${t('ct.delete', 'Delete')}</span></button>
    </div>
    ${subHtml}
  `;
}

function renderList() {
  const el = document.getElementById('ct-list');
  const rail = document.getElementById('ct-az-rail');
  if (!el) return;
  const prevListScroll = el.scrollTop;
  const list = filteredContacts();
  if (!list.length) {
    if (rail) {
      rail.hidden = true;
      rail.innerHTML = '';
    }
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
    renderBulkBar();
    return;
  }

  let currentLetter = '';
  /** @type {Set<string>} */
  const presentLetters = new Set();
  const parts = [];
  for (const c of list) {
    const letter = alphaBucketOf(c);
    presentLetters.add(letter);
    if (letter !== currentLetter) {
      currentLetter = letter;
      parts.push(html`<div class="ct-alpha-head" data-ct-alpha="${letter}" aria-hidden="true">${letter}</div>`);
    }
    const k = cardKey(c);
    const active = _selectMode ? _selectedSet.has(k) : _mode === 'contacts' && k === _selectedKey;
    const sub = c.emails?.[0]?.value || c.phones?.[0]?.value || c.org || '';
    const fav = isFavorite(c);
    const rowBtn = html`<button type="button" class="ct-row${active ? ' is-active' : ''}" aria-current="${!_selectMode && active ? 'page' : 'false'}" data-ct-select="${k}">
      ${renderAvatar(c, 'md')}
      <span class="ct-row-meta">
        <span class="ct-row-name">${c.fn}</span>
        ${sub ? html`<span class="ct-row-sub">${sub}</span>` : raw('')}
      </span>
      <span class="ct-row-trail">
        ${fav ? html`<span class="ct-star-mark" aria-hidden="true">${svgIcon('star', 'is-sm is-filled')}</span>` : raw('')}
        ${_bookFilter === 'all' && c.book === 'household' ? html`<span class="ct-pill">${t('ct.book_household', 'Household')}</span>` : raw('')}
      </span>
    </button>`;
    if (_selectMode) {
      const checked = _selectedSet.has(k);
      parts.push(
        html`<div class="ct-row-item">
          <label class="ct-check-hit">
            <input type="checkbox" class="ct-check" data-ct-check="${k}" aria-label="${t('ct.select_contact', 'Select {name}', { name: c.fn })}" ${checked ? raw('checked') : raw('')} />
          </label>
          ${rowBtn}
        </div>`
      );
    } else {
      parts.push(rowBtn);
    }
  }
  el.innerHTML = html`${raw(parts.join(''))}`;

  if (rail) {
    if (list.length >= 15) {
      rail.hidden = false;
      rail.innerHTML = html`${raw(
        AZ_LETTERS.map((L) => {
          const has = presentLetters.has(L);
          const tip = has ? L : t('ct.az_empty', 'No contacts under {letter}', { letter: L });
          if (isPhoneShell()) {
            return html`<span class="mp-scrub-letter ct-az-btn" data-ct-az="${L}" role="button" aria-label="${tip}"${has ? raw(' tabindex="0"') : raw(' aria-disabled="true" data-disabled="1"')}>${L}</span>`;
          }
          return html`<button type="button" class="ct-az-btn" data-ct-az="${L}" title="${tip}" aria-label="${tip}" ${has ? raw('') : raw('disabled')}>${L}</button>`;
        }).join('')
      )}`;
    } else {
      rail.hidden = true;
      rail.innerHTML = '';
    }
  }
  if (prevListScroll > 0) el.scrollTop = prevListScroll;
  renderBulkBar();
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
  const errBanner = _errorMsg
    ? html`<div class="ct-banner" role="alert">
        <span>${_errorMsg}</span>
        <button type="button" class="ct-btn is-sm" data-ct-act="dismiss-error">${t('ct.dismiss', 'Dismiss')}</button>
      </div>`
    : raw('');
  if (!_importBanner) return errBanner;
  const ib = _importBanner;
  const msg = ib.truncated
    ? t(
        'ct.import_truncated_banner',
        'Imported {imported} of {total, plural, one {# contact} other {# contacts}}. Some entries exceeded the batch limit — split remaining contacts to import the rest.',
        { imported: ib.imported, total: ib.totalFound }
      )
    : t('ct.import_done_banner', 'Imported {n, plural, one {# contact} other {# contacts}}.', { n: ib.imported });
  return html`${errBanner}<div class="ct-banner${ib.truncated ? ' is-warn' : ' is-info'}" role="status">
    <span>${msg}</span>
    <div class="ct-banner-acts">
      <button type="button" class="ct-btn is-sm is-primary" data-ct-act="review-import-dups">
        ${t('ct.review_duplicates', 'Review duplicates')}
      </button>
      <button type="button" class="ct-btn is-sm" data-ct-act="dismiss-import-banner">
        ${t('ct.dismiss', 'Dismiss')}
      </button>
    </div>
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
  const otherBook = c.book === 'household' ? 'contacts' : 'household';
  const canCopyOther = bookMeta(otherBook).can_edit;
  const canMoveOther = canEdit && canCopyOther;
  const copyOtherLabel =
    otherBook === 'household'
      ? t('ct.copy_to_household', 'Copy to Household')
      : t('ct.copy_to_mine', 'Copy to My contacts');
  const moveOtherLabel =
    otherBook === 'household'
      ? t('ct.move_to_household', 'Move to Household')
      : t('ct.move_to_mine', 'Move to My contacts');
  const subParts = [c.title, c.org].filter(Boolean).join(' · ');
  const fav = isFavorite(c);
  const seePhotos = Boolean(c.photos_person && _overview?.photo_people); // linked to a person in Photos
  const firstTel = (c.phones || []).map((p) => safeTel(p.value)).find(Boolean) || '';
  const firstMail = (c.emails || []).map((em) => safeMailto(em.value)).find(Boolean) || '';

  const infoRows = [];
  for (const p of c.phones || []) {
    const href = safeTel(p.value);
    infoRows.push(
      html`<div class="ct-field-row">
        <span class="ct-field-label">${typeLabel(p.type)}</span>
        <span class="ct-field-val">${href ? html`<a class="ct-link" href="${href}">${p.value}</a>` : p.value}</span>
        <button type="button" class="ct-btn is-sm is-quiet ct-copy-btn" data-ct-copy="${p.value}" aria-label="${t('ct.copy_value', 'Copy {value}', { value: p.value })}">${svgIcon('copy', 'is-sm')}<span>${t('ct.copy', 'Copy')}</span></button>
      </div>`
    );
  }
  for (const em of c.emails || []) {
    const href = safeMailto(em.value);
    infoRows.push(
      html`<div class="ct-field-row">
        <span class="ct-field-label">${typeLabel(em.type)}</span>
        <span class="ct-field-val">${href ? html`<a class="ct-link" href="${href}">${em.value}</a>` : em.value}</span>
        <button type="button" class="ct-btn is-sm is-quiet ct-copy-btn" data-ct-copy="${em.value}" aria-label="${t('ct.copy_value', 'Copy {value}', { value: em.value })}">${svgIcon('copy', 'is-sm')}<span>${t('ct.copy', 'Copy')}</span></button>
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
              const mapQuery = [a.street, a.city, a.region, a.postal, a.country].filter(Boolean).join(', ');
              const mapUrl = mapQuery
                ? `https://www.openstreetmap.org/search?query=${encodeURIComponent(mapQuery)}`
                : '';
              return html`<div class="ct-field-row">
                <span class="ct-field-label">${typeLabel(a.type)}</span>
                <span class="ct-field-val ct-notes">${formatted}</span>
                <span class="ct-field-actions">
                  ${
                    mapUrl
                      ? html`<a class="ct-btn is-sm is-quiet ct-map-link" href="${mapUrl}" target="_blank" rel="noopener noreferrer" aria-label="${t('ct.open_in_maps', 'Open in Maps')}">${svgIcon('mapPin', 'is-sm')}<span>${t('ct.open_in_maps', 'Open in Maps')}</span></a>`
                      : raw('')
                  }
                  <button type="button" class="ct-btn is-sm is-quiet ct-copy-btn" data-ct-copy="${formatted}" aria-label="${t('ct.copy_address', 'Copy address')}">${svgIcon('copy', 'is-sm')}<span>${t('ct.copy', 'Copy')}</span></button>
                </span>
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
    const nextIso = nextBirthdayIso(c.birthday);
    extraRows.push(
      html`<div class="ct-field-row">
        <span class="ct-field-label">${t('ct.birthday', 'Birthday')}</span>
        <span class="ct-field-val">${birthdayText(c.birthday)}</span>
        ${
          nextIso
            ? html`<button type="button" class="ct-btn is-sm is-quiet ct-cal-btn" data-ct-open-cal="${nextIso}" aria-label="${t('ct.open_in_calendar', 'Open in Calendar')}">${svgIcon('calendar', 'is-sm')}<span class="ct-wide-only">${t('ct.open_in_calendar', 'Open in Calendar')}</span><span class="ct-phone-only">${t('ct.calendar_short', 'Calendar')}</span></button>`
            : raw('')
        }
      </div>`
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
            <div class="ct-tags"><span class="ct-pill">${bookLabel(c.book)}</span>${fav ? html`<span class="ct-pill is-fav ct-phone-only">${svgIcon('star', 'is-sm is-filled')}${t('ct.favorite', 'Favorite')}</span>` : raw('')}</div>
          </div>
        </div>
        <div class="ct-detail-actions">
          <button type="button" class="ct-btn is-quiet ct-edit-btn" data-ct-act="edit" title="${canEdit ? t('ct.edit', 'Edit') : t('ct.readonly_tip', 'Read-only address book')}" ${canEdit ? raw('') : raw('disabled')}>${svgIcon('edit', 'is-sm')}<span>${t('ct.edit', 'Edit')}</span></button>
          ${firstTel ? html`<a class="ct-btn is-quiet" href="${firstTel}">${svgIcon('phone', 'is-sm')}<span>${t('ct.call', 'Call')}</span></a>` : raw('')}
          ${firstTel ? html`<a class="ct-btn is-quiet ct-phone-only" href="${firstTel.replace(/^tel:/i, 'sms:')}">${svgIcon('message', 'is-sm')}<span>${t('ct.phones', 'Phone')}</span></a>` : raw('')}
          ${firstMail ? html`<a class="ct-btn is-quiet" href="${firstMail}">${svgIcon('mail', 'is-sm')}<span>${t('ct.emails', 'Email')}</span></a>` : raw('')}
          <button type="button" class="ct-btn is-quiet ct-phone-only" data-ct-act="toggle-qr" aria-expanded="${_qrOpen ? 'true' : 'false'}">${svgIcon('qr', 'is-sm')}<span>${t('ct.share_qr', 'Share QR')}</span></button>
          <button type="button" class="ct-btn is-quiet ct-phone-only" data-ct-act="export-one">${svgIcon('download', 'is-sm')}<span>${t('ct.export_vcard', 'Export vCard')}</span></button>
          <button type="button" class="ct-btn is-quiet ct-wide-only${fav ? ' is-fav' : ''}" data-ct-act="favorite" aria-pressed="${fav ? 'true' : 'false'}" title="${fav ? t('ct.unfavorite', 'Remove favorite') : t('ct.favorite', 'Favorite')}">${svgIcon('star', fav ? 'is-sm is-filled' : 'is-sm')}<span>${t('ct.favorite', 'Favorite')}</span></button>
          ${seePhotos ? html`<button type="button" class="ct-btn is-quiet ct-wide-only" data-ct-act="open-photos-person">${svgIcon('users', 'is-sm')}<span>${t('ctf.see_photos', 'Photos')}</span></button>` : raw('')}
          <button type="button" class="ct-btn is-quiet ct-wide-only" data-ct-act="toggle-qr" aria-expanded="${_qrOpen ? 'true' : 'false'}">${svgIcon('qr', 'is-sm')}<span>${t('ct.share_qr', 'Share QR')}</span></button>
          <button type="button" class="ct-btn is-quiet ct-wide-only" data-ct-act="export-one">${svgIcon('download', 'is-sm')}<span>${t('ct.export_vcard', 'Export vCard')}</span></button>
          ${
            canCopyOther
              ? html`<button type="button" class="ct-btn is-quiet ct-wide-only" data-ct-act="copy-other-book" title="${copyOtherLabel}" ${_busy ? raw('disabled') : raw('')}>${svgIcon('copy', 'is-sm')}<span>${copyOtherLabel}</span></button>`
              : raw('')
          }
          ${
            canMoveOther
              ? html`<button type="button" class="ct-btn is-quiet ct-wide-only" data-ct-act="move-other-book" title="${moveOtherLabel}" ${_busy ? raw('disabled') : raw('')}>${svgIcon('move', 'is-sm')}<span>${moveOtherLabel}</span></button>`
              : raw('')
          }
          <button type="button" class="ct-btn is-danger ct-wide-only" data-ct-act="delete" title="${canEdit ? t('ct.delete', 'Delete') : t('ct.readonly_tip', 'Read-only address book')}" ${canEdit && !_busy ? raw('') : raw('disabled')}>${svgIcon('trash', 'is-sm')}<span>${t('ct.delete', 'Delete')}</span></button>
          <details class="ct-io-menu ct-more-menu ct-phone-only" id="ct-more-menu">
            <summary class="ct-btn is-quiet">${svgIcon('more', 'is-sm')}<span>${t('ct.more', 'More')}</span></summary>
            <div class="ct-io-pop">
              <button type="button" class="ct-menu-item" data-ct-act="favorite" aria-pressed="${fav ? 'true' : 'false'}">${svgIcon('star', fav ? 'is-sm is-filled' : 'is-sm')}<span>${fav ? t('ct.unfavorite', 'Remove favorite') : t('ct.favorite', 'Favorite')}</span></button>
              ${seePhotos ? html`<button type="button" class="ct-menu-item" data-ct-act="open-photos-person">${svgIcon('users', 'is-sm')}<span>${t('ctf.see_photos', 'Photos')}</span></button>` : raw('')}
              <button type="button" class="ct-menu-item" data-ct-act="export-one">${svgIcon('download', 'is-sm')}<span>${t('ct.export_vcard', 'Export vCard')}</span></button>
              ${canCopyOther ? html`<button type="button" class="ct-menu-item" data-ct-act="copy-other-book" title="${copyOtherLabel}" ${_busy ? raw('disabled') : raw('')}>${svgIcon('copy', 'is-sm')}<span>${copyOtherLabel}</span></button>` : raw('')}
              ${canMoveOther ? html`<button type="button" class="ct-menu-item" data-ct-act="move-other-book" title="${moveOtherLabel}" ${_busy ? raw('disabled') : raw('')}>${svgIcon('move', 'is-sm')}<span>${moveOtherLabel}</span></button>` : raw('')}
              <button type="button" class="ct-menu-item is-danger" data-ct-act="delete" title="${canEdit ? t('ct.delete', 'Delete') : t('ct.readonly_tip', 'Read-only address book')}" ${canEdit && !_busy ? raw('') : raw('disabled')}>${svgIcon('trash', 'is-sm')}<span>${t('ct.delete', 'Delete')}</span></button>
            </div>
          </details>
        </div>
      </div>
      ${
        _qrOpen
          ? html`<section class="ct-card ct-vcard-qr-card" role="region" aria-label="${t('ct.qr_card_title', 'Share contact QR')}">
              <div class="ct-vcard-qr-head">
                <h3 class="ct-card-title">${t('ct.qr_card_title', 'Share contact QR')}</h3>
                <button type="button" class="ct-btn is-sm is-quiet" data-ct-act="close-qr" aria-label="${t('common.close', 'Close')}">${svgIcon('x', 'is-sm')}</button>
              </div>
              <div class="ct-vcard-qr-body">
                <div class="ct-vcard-qr-box" data-ct-vcard-qr role="img" aria-label="${t('ct.qr_card_label', 'vCard QR code for {name}', { name: c.fn })}"></div>
                <div class="ct-vcard-qr-meta">
                  <p class="ct-detail-sub">${t('ct.qr_card_hint', 'Scan with a phone camera to add this contact directly. Generated locally on your Kiboto.')}</p>
                  <button type="button" class="ct-btn is-sm is-quiet ct-copy-btn" data-ct-copy="${buildSingleVcard(c)}">${svgIcon('copy', 'is-sm')}<span>${t('ct.copy_vcard', 'Copy vCard')}</span></button>
                </div>
              </div>
            </section>`
          : raw('')
      }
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
  const previewPhoto =
    d.photo_action === 'remove'
      ? ''
      : d.photo_action === 'set'
        ? safePhotoUrl(d.photo_data_url, 'lg')
        : safePhotoUrl(d.photo_data_url, 'lg') || safePhotoUrl(d.photo_url, 'lg');
  const hasPhoto = Boolean(previewPhoto);
  const photoPickLabel = hasPhoto ? t('ct.change_photo', 'Change photo') : t('ct.upload_photo', 'Upload photo');
  const rmPhotoTip = !hasPhoto
    ? t('ct.no_photo_tip', 'No photo to remove')
    : _saving
      ? t('ct.saving_tip', 'Saving…')
      : t('ct.remove_photo', 'Remove photo');

  const knownGroups = new Map();
  for (const g of Array.isArray(_overview?.groups) ? _overview.groups : []) {
    if (g?.name) knownGroups.set(String(g.name).toLowerCase(), String(g.name));
  }
  const activeGroupSet = new Set();
  for (const g of d.groups || []) {
    const clean = String(g || '').trim();
    if (!clean) continue;
    const low = clean.toLowerCase();
    activeGroupSet.add(low);
    if (!knownGroups.has(low)) knownGroups.set(low, clean);
  }
  const allGroupNames = [...knownGroups.values()].sort((a, b) =>
    a.localeCompare(b, undefined, { sensitivity: 'base' })
  );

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
          <div class="ct-photo-editor">
            ${renderAvatar(
              {
                fn: d.fn || `${d.first_name || ''} ${d.last_name || ''}`.trim() || '?',
                name: d.name,
                photo_data_url: d.photo_action === 'remove' ? '' : d.photo_data_url,
                photo_url: d.photo_action === 'remove' || d.photo_action === 'set' ? '' : d.photo_url,
              },
              'lg'
            )}
            <div class="ct-photo-actions">
              <input type="file" id="ct-photo-file" class="ct-hidden-file" accept="image/jpeg,image/png,image/webp,image/gif" aria-label="${photoPickLabel}" />
              <button type="button" class="ct-btn is-sm is-quiet" data-ct-act="pick-photo" title="${_saving ? t('ct.saving_tip', 'Saving…') : photoPickLabel}" ${_saving ? raw('disabled') : raw('')}>${svgIcon('camera', 'is-sm')}<span>${photoPickLabel}</span></button>
              ${_overview?.photo_people ? html`<button type="button" class="ct-btn is-sm is-quiet" data-ct-act="photo-from-photos" aria-expanded="${String(Boolean(_facePick))}">${svgIcon('users', 'is-sm')}<span>${t('ctf.from_photos', 'Use a photo from Photos')}</span></button>` : raw('')}
              <button type="button" class="ct-btn is-sm is-danger" data-ct-act="remove-photo" title="${rmPhotoTip}" ${hasPhoto && !_saving ? raw('') : raw('disabled')}>${svgIcon('trash', 'is-sm')}<span>${t('ct.remove_photo', 'Remove photo')}</span></button>
            </div>
          </div>
          ${_facePick ? html`<div id="ct-face-pick"></div>` : raw('')}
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
              <label class="ct-form-label" for="ct-f-group-add">${t('ct.groups', 'Groups')}</label>
              <div class="ct-group-picker">
                ${
                  allGroupNames.length
                    ? html`<div class="ct-tags">${raw(
                        allGroupNames
                          .map((g) => {
                            const on = activeGroupSet.has(g.toLowerCase());
                            return html`<button type="button" class="ct-chip${on ? ' is-on' : ''}" data-ct-draft-group="${g}" aria-pressed="${on ? 'true' : 'false'}">${svgIcon('tag', 'is-sm')}<span>${g}</span></button>`;
                          })
                          .join('')
                      )}</div>`
                    : raw('')
                }
                <div class="ct-group-add-row">
                  <input id="ct-f-group-add" class="ct-input" type="text" placeholder="${t('ct.add_group_ph', 'Add group…')}" maxlength="64" />
                  <button type="button" class="ct-btn is-sm is-quiet" data-ct-act="add-draft-group">${svgIcon('plus', 'is-sm')}<span>${t('ct.add', 'Add')}</span></button>
                </div>
              </div>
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
  const ranges = [
    { days: 30, label: t('ct.bday_range_thirty', '30 days') },
    { days: 60, label: t('ct.bday_range_sixty', '60 days') },
    { days: 366, label: t('ct.bday_range_year', 'All year') },
  ];
  const rangeBar = html`<div class="ct-detail-actions">
    ${raw(
      ranges
        .map(
          (r) =>
            html`<button type="button" class="ct-chip${_bdayDays === r.days ? ' is-on' : ''}" data-ct-bday-days="${r.days}" aria-pressed="${_bdayDays === r.days ? 'true' : 'false'}">${r.label}</button>`
        )
        .join('')
    )}
  </div>`;

  if (!bdays.length) {
    return html`<div class="ct-detail-inner">
      ${phoneBackHtml()}
      ${bannerHtml()}
      <div class="ct-detail-head is-row">
        <h2 class="ct-detail-name">${t('ct.birthdays', 'Upcoming birthdays')}</h2>
        ${rangeBar}
      </div>
      <div class="ct-empty">
        <h3 class="ct-empty-title">${t('ct.no_birthdays', 'No upcoming birthdays')}</h3>
        <p class="ct-empty-sub">${t('ct.no_birthdays_sub', 'Add birthdays to your contacts to see upcoming celebrations here.')}</p>
      </div>
    </div>`;
  }
  return html`
    <div class="ct-detail-inner">
      ${phoneBackHtml()}
      ${bannerHtml()}
      <div class="ct-detail-head is-row">
        <h2 class="ct-detail-name">${t('ct.birthdays', 'Upcoming birthdays')}</h2>
        ${rangeBar}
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
                <span class="ct-pill is-brand">${formatDate(b.next_date) || b.next_date}</span>
                <button type="button" class="ct-btn is-sm is-quiet" data-ct-open-cal="${b.next_date}">${svgIcon('calendar', 'is-sm')}<span>${t('ct.open_in_calendar', 'Open in Calendar')}</span></button>
                <button type="button" class="ct-btn is-sm is-quiet" data-ct-jump="${b.book}:${b.name}">${t('ct.view', 'View')}</button>
              </div>`;
            })
            .join('')
        )}
      </section>
    </div>
  `;
}

function duplicatePairsList() {
  /** @type {{ clIdx: number, otherIdx: number, book: string, reason: string, primary: any, secondary: any }[]} */
  const pairs = [];
  _duplicates.forEach((cl, clIdx) => {
    const contacts = Array.isArray(cl?.contacts) ? cl.contacts : [];
    const primary = contacts[0];
    if (!primary) return;
    const book = cl.book || 'contacts';
    for (let i = 1; i < contacts.length; i += 1) {
      pairs.push({ clIdx, otherIdx: i, book, reason: cl.reason, primary, secondary: contacts[i] });
    }
  });
  return pairs;
}

function renderDuplicatesView() {
  const scopeLabel = _bookFilter === 'all' ? t('ct.book_all', 'All contacts') : bookLabel(_bookFilter);
  const pairs = duplicatePairsList();
  if (!pairs.length) {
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
      <div class="ct-detail-head is-row">
        <div>
          <h2 class="ct-detail-name">${t('ct.duplicates', 'Duplicates')}</h2>
          <p class="ct-detail-sub">${t('ct.no_duplicates_sub', 'Checked {book} for matching names, emails, and phone numbers.', { book: scopeLabel })}</p>
        </div>
        <button type="button" class="ct-btn is-primary" data-ct-act="merge-all" title="${t('ct.merge_all', 'Merge all')}" ${_busy ? raw('disabled') : raw('')}>${svgIcon('merge', 'is-sm')}<span>${t('ct.merge_all', 'Merge all')}</span></button>
      </div>
      ${raw(
        pairs
          .map(
            (p) => html`<section class="ct-card ct-job-card">
              <div class="ct-tags">
                <span class="ct-pill">${bookLabel(p.book)}</span>
                <span class="ct-pill is-brand">${dupReasonLabel(p.reason)}</span>
              </div>
              <div class="ct-dup-pair">
                <div class="ct-dup-person">
                  ${renderAvatar(p.primary, 'sm')}
                  <div class="ct-row-meta">
                    <span class="ct-row-name">${p.primary.fn}</span>
                    <span class="ct-row-sub">${p.primary.emails?.[0]?.value || p.primary.phones?.[0]?.value || ''}</span>
                  </div>
                  <span class="ct-pill is-brand">${t('ct.keep_badge', 'Keep')}</span>
                </div>
                <div class="ct-dup-person">
                  ${renderAvatar(p.secondary, 'sm')}
                  <div class="ct-row-meta">
                    <span class="ct-row-name">${p.secondary.fn}</span>
                    <span class="ct-row-sub">${p.secondary.emails?.[0]?.value || p.secondary.phones?.[0]?.value || ''}</span>
                  </div>
                </div>
              </div>
              <div class="ct-card-foot">
                <p class="ct-job-explain">${t('ct.merge_explain', 'Keeps {primary}, copies any missing details from {secondary}, and moves the extra copy to Recently deleted for 30 days.', { primary: p.primary.fn, secondary: p.secondary.fn })}</p>
                <div class="ct-detail-actions">
                  <button type="button" class="ct-btn is-quiet" data-ct-swap-dup="${p.clIdx}:${p.otherIdx}" title="${t('ct.swap_primary', 'Swap primary')}" ${_busy ? raw('disabled') : raw('')}>${svgIcon('swap', 'is-sm')}<span>${t('ct.swap_primary', 'Swap primary')}</span></button>
                  <button type="button" class="ct-btn is-primary" data-ct-merge-a="${p.primary.name}" data-ct-merge-b="${p.secondary.name}" data-ct-merge-book="${p.book}" title="${t('ct.merge', 'Merge')}" ${_busy ? raw('disabled') : raw('')}>${t('ct.merge', 'Merge')}</button>
                </div>
              </div>
            </section>`
          )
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

async function loadPhoneSync() {
  const seq = ++_phoneSyncSeq;
  try {
    const data = await api.get('/api/calendar/phones');
    if (seq !== _phoneSyncSeq || !isOpen()) return;
    _phoneSync = data || null;
  } catch {
    if (seq !== _phoneSyncSeq || !isOpen()) return;
    _phoneSync = null;
  }
  if (_mode === 'sync' && isOpen()) renderDetail();
}

function utf8ByteLength(str) {
  return new TextEncoder().encode(String(str || '')).length;
}

/**
 * Builds a valid vCard 3.0 payload capped to `maxBytes` UTF-8 bytes for reliable QR scanning.
 * Progressively trims notes, categories, extra addresses/URLs, and secondary phones/emails.
 */
export function buildQrVcardPayload(c, maxBytes = 1200) {
  const candidates = [
    {
      ...c,
      notes: typeof c.notes === 'string' && c.notes.length > 160 ? `${c.notes.slice(0, 157)}…` : c.notes,
    },
    { ...c, notes: '', groups: [] },
    { ...c, notes: '', groups: [], urls: [], addresses: (c.addresses || []).slice(0, 1) },
    {
      ...c,
      notes: '',
      groups: [],
      urls: [],
      addresses: [],
      phones: (c.phones || []).slice(0, 2),
      emails: (c.emails || []).slice(0, 2),
    },
    {
      fn: String(c.fn || '').slice(0, 120),
      first_name: String(c.first_name || '').slice(0, 60),
      last_name: String(c.last_name || '').slice(0, 60),
      phones: (c.phones || []).slice(0, 1),
      emails: (c.emails || []).slice(0, 1),
    },
  ];
  for (const cand of candidates) {
    const vcf = buildSingleVcard(cand);
    if (utf8ByteLength(vcf) <= maxBytes) return vcf;
  }
  return buildSingleVcard({
    fn: String(c.fn || '').slice(0, 80),
    first_name: String(c.first_name || '').slice(0, 40),
    last_name: String(c.last_name || '').slice(0, 40),
  });
}

async function fillVcardQr(root, c) {
  const box = /** @type {HTMLElement | null} */ (root?.querySelector('[data-ct-vcard-qr]'));
  if (!box || !c) return;
  const payload = buildQrVcardPayload(c);
  try {
    const { fillQr } = await import('../family-calendar.js');
    await fillQr(box, payload);
  } catch {
    box.textContent = t('ct.qr_unavailable', 'QR code could not be generated.');
    return;
  }
  if (!box.firstChild) {
    box.textContent = t('ct.qr_unavailable', 'QR code could not be generated.');
  }
}

async function fillSyncQr(root) {
  const box = /** @type {HTMLElement | null} */ (root?.querySelector('[data-ct-qr]'));
  if (!box) return;
  try {
    const { fillQr, davLink } = await import('../family-calendar.js');
    await fillQr(box, davLink(box.dataset.ctQr || ''));
  } catch {
    box.closest('.ct-qrbox')?.remove();
    return;
  }
  if (!box.firstChild) box.closest('.ct-qrbox')?.remove();
}

function renderSyncView() {
  const syncOn = Boolean(_phoneSync ? _phoneSync.on && _phoneSync.contacts : _overview?.carddav_enabled);
  const isHttps = window.location.protocol === 'https:';
  const canDownloadProfile = syncOn && isHttps;
  const profileTip = !syncOn
    ? t('ct.sync_off_tip', 'Turn on phone sync in Calendar settings first.')
    : !isHttps
      ? t('ct.sync_https_tip', 'Open Kiboto over HTTPS to download the setup profile.')
      : t('ct.sync_profile_btn', 'Download iPhone / Mac setup profile (.mobileconfig)');
  const fullUrl = `${window.location.origin}${_overview?.carddav_url || '/dav/'}`;
  const username = String(_phoneSync?.user || _overview?.carddav_user || '');
  const passwords = Array.isArray(_phoneSync?.passwords) ? _phoneSync.passwords : [];
  const canMakePass = Boolean(_phoneSync ? _phoneSync.on : syncOn) && !_phoneSyncMade;

  return html`
    <div class="ct-detail-inner">
      ${phoneBackHtml()}
      ${bannerHtml()}
      <div class="ct-detail-head">
        <div>
          <h2 class="ct-detail-name">${t('ct.sync_title', 'Sync contacts on phones & computers')}</h2>
          <p class="ct-detail-sub">${t('ct.sync_note', 'Syncs with iPhone, Android, Mac, and Thunderbird over CardDAV.')}</p>
        </div>
        <div class="ct-sync-status">
          <span class="ct-sync-dot${syncOn ? ' is-on' : ''}" aria-hidden="true"></span>
          <span>${syncOn ? t('ct.sync_on', 'Phone sync is on') : t('ct.sync_off', 'Phone sync is off')}</span>
        </div>
      </div>

      <section class="ct-card">
        <div class="ct-sync-top">
          <div class="ct-sync-fields">
            <div class="ct-field-row">
              <span class="ct-field-label">${t('ct.sync_url_label', 'CardDAV server URL')}</span>
              <span class="ct-field-val"><code class="ct-sync-code">${fullUrl}</code></span>
              <button type="button" class="ct-btn is-sm is-quiet" data-ct-copy="${fullUrl}">${svgIcon('copy', 'is-sm')}<span>${t('ct.copy', 'Copy')}</span></button>
            </div>
            ${
              username
                ? html`<div class="ct-field-row">
                    <span class="ct-field-label">${t('ct.sync_user_label', 'Username')}</span>
                    <span class="ct-field-val"><code class="ct-sync-code">${username}</code></span>
                    <button type="button" class="ct-btn is-sm is-quiet" data-ct-copy="${username}">${svgIcon('copy', 'is-sm')}<span>${t('ct.copy', 'Copy')}</span></button>
                  </div>`
                : raw('')
            }
          </div>
          ${
            isHttps
              ? html`<div class="ct-qrbox">
                  <span class="ct-qr" role="img" aria-label="${t('ct.sync_qr_label', 'QR code with the CardDAV address for DAVx⁵')}" data-ct-qr="${fullUrl}"></span>
                  <span class="ct-qr-hint">${t('ct.sync_scan_davx', 'Scan in DAVx⁵')}</span>
                </div>`
              : raw('')
          }
        </div>
        <div class="ct-detail-actions">
          <button type="button" class="ct-btn is-primary" data-ct-act="download-mobileconfig" title="${profileTip}" ${canDownloadProfile ? raw('') : raw('disabled')}>${svgIcon('download', 'is-sm')}<span>${t('ct.sync_profile_btn', 'Download iPhone / Mac setup profile (.mobileconfig)')}</span></button>
          <button type="button" class="ct-btn is-quiet" data-ct-act="open-sync-settings">${t('ct.sync_manage_btn', 'Manage phone passwords & sync switch')}</button>
        </div>
      </section>

      <section class="ct-card">
        <div class="ct-card-head">
          <h3 class="ct-card-title">${t('ct.sync_passwords_title', 'Phone passwords')}</h3>
          <button type="button" class="ct-btn is-sm is-primary" data-ct-act="phone-pass-add" title="${canMakePass ? t('ct.sync_make_password', 'Make phone password') : syncOn ? t('ct.sync_pass_once', 'Type it on the phone now. It is not shown again.') : t('ct.sync_off_tip', 'Turn on phone sync in Calendar settings first.')}" ${canMakePass ? raw('') : raw('disabled')}>
            ${svgIcon('plus', 'is-sm')}<span>${t('ct.sync_make_password', 'Make phone password')}</span>
          </button>
        </div>
        ${
          _phoneSyncMade
            ? html`<div class="ct-pass-made" role="status">
                <p><strong>${t('ct.sync_pass_for', 'Password for {name}', { name: _phoneSyncMade.name })}</strong></p>
                <div class="ct-field-row">
                  <code class="ct-sync-code">${_phoneSyncMade.password}</code>
                  <button type="button" class="ct-btn is-sm is-quiet" data-ct-copy="${_phoneSyncMade.password}">${svgIcon('copy', 'is-sm')}<span>${t('ct.copy', 'Copy')}</span></button>
                  <button type="button" class="ct-btn is-sm" data-ct-act="phone-pass-done">${t('ct.done', 'Done')}</button>
                </div>
                <p class="ct-detail-sub">${t('ct.sync_pass_once', 'Type it on the phone now. It is not shown again.')}</p>
              </div>`
            : raw('')
        }
        ${
          _phoneSyncForm
            ? html`<form id="ct-phone-pass-form" class="ct-pass-form">
                <input type="text" class="ct-input" name="name" maxlength="60" required placeholder="${t('ct.sync_device_ph', 'e.g. My phone')}" aria-label="${t('ct.sync_device_label', 'Device name')}" />
                <button type="submit" class="ct-btn is-sm is-primary">${t('ct.create', 'Create')}</button>
                <button type="button" class="ct-btn is-sm is-quiet" data-ct-act="phone-pass-cancel">${t('ct.cancel', 'Cancel')}</button>
              </form>`
            : raw('')
        }
        ${
          passwords.length
            ? html`<ul class="ct-pass-list">
                ${passwords.map(
                  (p) => html`<li class="ct-pass-row">
                    <span>${p.name}</span>
                    <button type="button" class="ct-btn is-sm is-quiet" data-ct-pass-del="${p.id}">${svgIcon('trash', 'is-sm')}<span>${t('ct.remove', 'Remove')}</span></button>
                  </li>`
                )}
              </ul>`
            : html`<p class="ct-detail-sub">${t('ct.sync_no_passwords', 'No phone passwords yet. Make one to connect a phone or desktop app.')}</p>`
        }
      </section>

      <section class="ct-card">
        <h3 class="ct-card-title">${t('ct.sync_tips_title', 'Quick setup tips')}</h3>
        <ul class="ct-sync-tips">
          <li>${t('ct.sync_tip_apple', 'iPhone, iPad & Mac: Install the setup profile above, or add a CardDAV account in Settings with the URL, username, and a phone password.')}</li>
          <li>${t('ct.sync_tip_android', 'Android: Use DAVx⁵, choose Sign in with URL and user name, enter the URL and a phone password, and tick My contacts and Household.')}</li>
          <li>${t('ct.sync_tip_thunderbird', 'Thunderbird: In Address Book, choose Add CardDAV Address Book, enter your username and the URL, and sign in with a phone password.')}</li>
        </ul>
      </section>
    </div>
  `;
}

function renderDetail() {
  const el = document.getElementById('ct-detail');
  if (!el) return;
  if (_editing && _draft) {
    el.innerHTML = renderEditorForm();
    _facePick?.mount(document.getElementById('ct-face-pick'));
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
  if (_mode === 'sync') {
    el.innerHTML = renderSyncView();
    void fillSyncQr(el);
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
  if (_qrOpen) void fillVcardQr(el, c);
}

function renderAll() {
  syncShellClasses();
  renderSidebar();
  renderListControls();
  renderList();
  renderDetail();
}

function addPendingDraftGroup() {
  if (!_draft) return false;
  const input = /** @type {HTMLInputElement | null} */ (document.getElementById('ct-f-group-add'));
  const rawVal = input?.value?.trim() || '';
  if (!rawVal) return false;
  const parts = rawVal
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  let added = false;
  for (const part of parts) {
    const low = part.toLowerCase();
    if (!(_draft.groups || []).some((g) => String(g).toLowerCase() === low)) {
      _draft.groups = [...(_draft.groups || []), part];
      added = true;
    }
  }
  if (input) input.value = '';
  return added;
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
  addPendingDraftGroup();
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
  const photoAction = _draft.photo_action || 'keep';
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
    photo_action: photoAction,
    photo_data_url: photoAction === 'set' ? _draft.photo_data_url || '' : '',
    ...(Number.isInteger(_draft._photosLink) ? { photos_person: _draft._photosLink } : {}),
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
  _facePick = null;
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
    photo_action: 'keep',
    photo_data_url: '',
    photo_url: '',
  };
  renderAll();
  /** @type {HTMLInputElement | null} */ (document.getElementById('ct-f-first'))?.focus();
}

function startEditSelected() {
  const c = selectedContact();
  if (!c) return;
  _facePick = null;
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
    photo_action: 'keep',
    photo_data_url: c.photo_data_url || '',
    photo_url: c.photo_url || '',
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

function closeMoreMenu() {
  const more = /** @type {HTMLDetailsElement | null} */ (document.getElementById('ct-more-menu'));
  if (more) more.open = false;
}

function toggleCheckedKey(k, shiftKey) {
  const list = filteredContacts();
  const wantChecked = !_selectedSet.has(k);
  if (shiftKey && _lastCheckedKey) {
    const a = list.findIndex((c) => cardKey(c) === _lastCheckedKey);
    const b = list.findIndex((c) => cardKey(c) === k);
    if (a !== -1 && b !== -1) {
      const [lo, hi] = a <= b ? [a, b] : [b, a];
      for (let i = lo; i <= hi; i += 1) {
        const key = cardKey(list[i]);
        if (wantChecked) _selectedSet.add(key);
        else _selectedSet.delete(key);
      }
      _lastCheckedKey = k;
      renderList();
      return;
    }
  }
  if (wantChecked) _selectedSet.add(k);
  else _selectedSet.delete(k);
  _lastCheckedKey = k;
  renderList();
}

function confirmDanger(title, message) {
  return new Promise((resolve) => {
    let settled = false;
    showDangerConfirm(
      title,
      message,
      () => {
        if (!settled) {
          settled = true;
          resolve(true);
        }
      },
      {
        onCancel: () => {
          if (!settled) {
            settled = true;
            resolve(false);
          }
        },
      }
    );
  });
}

async function runBulkAction(action, extra = {}) {
  const items = selectedBulkItems();
  if (!items.length || _busy) return;
  if (action === 'delete') {
    const ok = await confirmDanger(
      t('ct.delete_selected_title', 'Delete selected contacts?'),
      t(
        'ct.confirm_bulk_delete',
        'Move {n, plural, one {# selected contact} other {# selected contacts}} to Recently deleted?',
        {
          n: items.length,
        }
      )
    );
    if (!ok) return;
  }
  _busy = true;
  renderBulkBar();
  try {
    const res = await api.post('/api/contacts/bulk', { action, items, ...extra });
    if (!isOpen()) return;
    const n = Number(res?.succeeded || 0);
    if (action === 'delete') {
      showToast(
        t('ct.bulk_deleted', 'Moved {n, plural, one {# contact} other {# contacts}} to Recently deleted', { n }),
        'success'
      );
      _selectedSet.clear();
    } else if (action === 'copy_to_book') {
      showToast(t('ct.copied_to_book', 'Copied to {book}', { book: bookLabel(extra.target_book) }), 'success');
    } else if (action === 'move_to_book') {
      showToast(t('ct.moved_to_book', 'Moved to {book}', { book: bookLabel(extra.target_book) }), 'success');
      _selectedSet.clear();
    } else {
      showToast(t('ct.bulk_updated', 'Updated {n, plural, one {# contact} other {# contacts}}', { n }), 'success');
    }
    _bulkPanel = '';
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ct.bulk_failed', 'Could not complete that action.');
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

function isTypingTarget(target) {
  if (!target || !(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable;
}

function wireEvents(win) {
  win.addEventListener('keydown', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);

    if (target?.id === 'ct-f-group-add' && e.key === 'Enter') {
      e.preventDefault();
      syncDraftFromForm();
      renderDetail();
      /** @type {HTMLInputElement | null} */ (document.getElementById('ct-f-group-add'))?.focus();
      return;
    }

    if (e.key === 'Enter' || e.key === ' ') {
      const azEl = e.target instanceof Element ? e.target.closest('span.ct-az-btn[data-ct-az]') : null;
      if (azEl && azEl.getAttribute('data-disabled') !== '1') {
        e.preventDefault();
        const letter = azEl.getAttribute('data-ct-az') || '';
        if (letter) jumpToAlphaLetter(win, letter);
        return;
      }
    }
    if (e.key === 'Escape') {
      const ioMenu = /** @type {HTMLDetailsElement | null} */ (document.getElementById('ct-io-menu'));
      if (ioMenu?.open) {
        e.preventDefault();
        ioMenu.open = false;
        return;
      }
      const moreMenu = /** @type {HTMLDetailsElement | null} */ (document.getElementById('ct-more-menu'));
      if (moreMenu?.open) {
        e.preventDefault();
        moreMenu.open = false;
        return;
      }
      if (_navOpen) {
        e.preventDefault();
        _navOpen = false;
        syncShellClasses();
        return;
      }
      if (_renamingGroup) {
        e.preventDefault();
        _renamingGroup = '';
        renderSidebar();
        return;
      }
      if (_editing) {
        e.preventDefault();
        _editing = false;
        _draft = null;
        if (!_selectedKey) _phoneDetail = false;
        syncShellClasses();
        renderDetail();
        return;
      }
      if (_selectMode) {
        e.preventDefault();
        _selectMode = false;
        _selectedSet.clear();
        _lastCheckedKey = '';
        _bulkPanel = '';
        renderListControls();
        renderList();
        return;
      }
      if (_search) {
        e.preventDefault();
        if (_searchTimer) {
          clearTimeout(_searchTimer);
          _searchTimer = null;
        }
        _search = '';
        const searchEl = /** @type {HTMLInputElement | null} */ (document.getElementById('ct-search'));
        if (searchEl) searchEl.value = '';
        renderListControls();
        renderList();
        return;
      }
      return;
    }

    if (e.ctrlKey || e.metaKey || e.altKey || _editing || isTypingTarget(target)) return;

    if (e.key === '/') {
      e.preventDefault();
      const searchEl = /** @type {HTMLInputElement | null} */ (document.getElementById('ct-search'));
      searchEl?.focus();
      searchEl?.select?.();
      return;
    }
    if (e.key === 'ArrowDown' || e.key === 'j' || e.key === 'ArrowUp' || e.key === 'k') {
      const list = filteredContacts();
      if (!list.length) return;
      e.preventDefault();
      const curIdx = list.findIndex((c) => cardKey(c) === _selectedKey);
      const delta = e.key === 'ArrowDown' || e.key === 'j' ? 1 : -1;
      const nextIdx =
        curIdx === -1 ? (delta > 0 ? 0 : list.length - 1) : Math.max(0, Math.min(list.length - 1, curIdx + delta));
      _mode = 'contacts';
      _selectedKey = cardKey(list[nextIdx]);
      renderList();
      renderDetail();
      win.querySelector(`[data-ct-select="${CSS.escape(_selectedKey)}"]`)?.scrollIntoView?.({ block: 'nearest' });
      return;
    }
    if (e.key === 'n') {
      if (bookMeta(activeWriteBook()).can_edit) {
        e.preventDefault();
        startNewDraft();
      }
      return;
    }
    if (e.key === 'e') {
      const c = selectedContact();
      if (c && _mode === 'contacts' && bookMeta(c.book).can_edit) {
        e.preventDefault();
        startEditSelected();
      }
      return;
    }
    if (e.key === 's') {
      const c = selectedContact();
      if (c && _mode === 'contacts') {
        e.preventDefault();
        void toggleFavorite(c);
      }
    }
  });

  win.addEventListener('input', (e) => {
    const el = /** @type {HTMLInputElement | null} */ (e.target);
    if (el?.id === 'ct-search') {
      _search = el.value || '';
      const clearBtn = document.getElementById('ct-search-clear');
      if (clearBtn) clearBtn.hidden = !_search;
      if (_searchTimer) {
        clearTimeout(_searchTimer);
        _searchTimer = null;
      }
      if (!_search) {
        renderList();
      } else {
        _searchTimer = setTimeout(() => {
          _searchTimer = null;
          renderList();
        }, SEARCH_DEBOUNCE_MS);
      }
    }
  });

  win.addEventListener('change', async (e) => {
    const el = /** @type {HTMLInputElement | null} */ (e.target);
    if (el?.id === 'ct-photo-file' && el.files?.[0] && _draft) {
      const file = el.files[0];
      el.value = '';
      syncDraftFromForm();
      if (file.size > MAX_PHOTO_UPLOAD_BYTES || String(file.type || '').toLowerCase() === 'image/svg+xml') {
        _errorMsg = t('ct.photo_failed', 'Could not process that image. Choose a JPEG, PNG, WebP, or GIF.');
        renderDetail();
        return;
      }
      try {
        const dataUrl = await resizePhotoToDataUrl(file);
        if (!isOpen() || !_draft) return;
        _draft.photo_action = 'set';
        _draft.photo_data_url = dataUrl;
        _errorMsg = '';
        renderDetail();
      } catch {
        if (!isOpen()) return;
        _errorMsg = t('ct.photo_failed', 'Could not process that image. Choose a JPEG, PNG, WebP, or GIF.');
        renderDetail();
      }
      return;
    }

    if (el?.id === 'ct-import-file' && el.files?.[0]) {
      if (_busy) return;
      const file = el.files[0];
      el.value = '';
      const isCsv = file.name.toLowerCase().endsWith('.csv') || file.type === 'text/csv';
      const text = await file.text();
      await runContactsTextImport(text, isCsv);
    }
  });

  win.addEventListener('submit', async (e) => {
    const form = /** @type {HTMLFormElement | null} */ (e.target);
    if (form?.id === 'ct-edit-form') {
      e.preventDefault();
      await saveDraft();
      return;
    }
    if (form?.id === 'ct-phone-pass-form') {
      e.preventDefault();
      const inp = /** @type {HTMLInputElement | null} */ (form.querySelector('input[name="name"]'));
      const name = (inp?.value || '').trim();
      if (!name || _busy) return;
      _busy = true;
      try {
        const res = await api.post('/api/calendar/phones', { name });
        if (!isOpen()) return;
        _phoneSyncMade = { name: res?.item?.name || name, password: res?.password || '' };
        _phoneSyncForm = false;
        await loadPhoneSync();
      } catch (err) {
        if (!isOpen()) return;
        showToast((err && err.message) || t('ct.sync_pass_failed', 'Could not create phone password.'), 'error');
      } finally {
        _busy = false;
        if (isOpen()) renderDetail();
      }
      return;
    }
    if (form?.id === 'ct-group-rename-form') {
      e.preventDefault();
      if (_busy) return;
      const oldName = form.getAttribute('data-ct-rename-old') || '';
      const newName =
        /** @type {HTMLInputElement | null} */ (form.querySelector('[name="new_name"]'))?.value.trim() || '';
      if (!oldName || !newName || oldName === newName) {
        _renamingGroup = '';
        renderSidebar();
        return;
      }
      _busy = true;
      renderSidebar();
      try {
        await api.post('/api/contacts/groups/rename', { old_name: oldName, new_name: newName });
        if (!isOpen()) return;
        if (_groupFilter === oldName) _groupFilter = newName;
        _renamingGroup = '';
        showToast(t('ct.group_renamed', 'Group renamed'), 'success');
        await loadOverview();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ct.group_failed', 'Could not update group.');
        renderDetail();
      } finally {
        _busy = false;
        if (isOpen()) renderAll();
      }
    }
  });

  win.addEventListener('click', async (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (!target) return;

    if (isPhoneShell() && target.closest('#ct-io-menu > summary')) {
      e.preventDefault();
      closeIoMenu();
      openContactsMoreSheet();
      return;
    }
    if (isPhoneShell() && target.closest('#ct-more-menu > summary')) {
      e.preventDefault();
      closeMoreMenu();
      openContactDetailSheet(selectedContact());
      return;
    }
    if (!target.closest('#ct-io-menu')) closeIoMenu();
    if (!target.closest('#ct-more-menu summary')) closeMoreMenu();

    const winBtn = target.closest('[data-ctw]');
    if (winBtn) {
      const act = winBtn.getAttribute('data-ctw');
      if (act === 'min') hideWindow(win, 'min');
      else if (act === 'max') {
        if (win.dataset.snapped === 'maximize') restoreWindowSnap?.(win, DOCK_ID);
        else applyWindowSnap?.(win, 'maximize', DOCK_ID);
      } else if (act === 'close') closeContactsApp();
      return;
    }

    const checkEl = /** @type {HTMLInputElement | null} */ (target.closest('[data-ct-check]'));
    if (checkEl) {
      const k = checkEl.getAttribute('data-ct-check') || '';
      if (k) toggleCheckedKey(k, e.shiftKey);
      return;
    }

    const azBtn = target.closest('[data-ct-az]');
    if (azBtn) {
      const letter = azBtn.getAttribute('data-ct-az') || '';
      jumpToAlphaLetter(win, letter);
      return;
    }

    const bulkBtn = target.closest('[data-ct-bulk]');
    if (bulkBtn) {
      const bAct = bulkBtn.getAttribute('data-ct-bulk');
      if (bAct === 'toggle-all') {
        const visible = filteredContacts();
        const allSel =
          (visible.length > 0 && visible.every((c) => _selectedSet.has(cardKey(c)))) ||
          (_selectedSet.size > 0 && visible.length === 0);
        if (allSel) _selectedSet.clear();
        else for (const c of visible) _selectedSet.add(cardKey(c));
        renderList();
      } else if (bAct === 'panel-group') {
        _bulkPanel = _bulkPanel === 'group' ? '' : 'group';
        renderBulkBar();
        /** @type {HTMLInputElement | null} */ (document.getElementById('ct-bulk-group-input'))?.focus();
      } else if (bAct === 'panel-move') {
        _bulkPanel = _bulkPanel === 'move' ? '' : 'move';
        renderBulkBar();
      } else if (bAct === 'add-group' || bAct === 'remove-group') {
        const grp =
          /** @type {HTMLInputElement | null} */ (document.getElementById('ct-bulk-group-input'))?.value.trim() || '';
        if (grp) await runBulkAction(bAct === 'add-group' ? 'add_group' : 'remove_group', { group: grp });
      } else if (bAct === 'copy-household') {
        await runBulkAction('copy_to_book', { target_book: 'household' });
      } else if (bAct === 'move-household') {
        await runBulkAction('move_to_book', { target_book: 'household' });
      } else if (bAct === 'copy-contacts') {
        await runBulkAction('copy_to_book', { target_book: 'contacts' });
      } else if (bAct === 'move-contacts') {
        await runBulkAction('move_to_book', { target_book: 'contacts' });
      } else if (bAct === 'delete') {
        await runBulkAction('delete');
      } else if (bAct === 'export') {
        const items = selectedBulkItems();
        if (!items.length || _busy) return;
        _busy = true;
        renderBulkBar();
        try {
          const res = await api.post('/api/contacts/export-selected', { items });
          if (!isOpen()) return;
          if (res?.vcf) triggerVcardDownload(res.vcf, res.filename || 'selected-contacts.vcf');
        } catch (err) {
          if (!isOpen()) return;
          _errorMsg = (err && err.message) || t('ct.bulk_failed', 'Could not complete that action.');
          renderDetail();
        } finally {
          _busy = false;
          if (isOpen()) renderAll();
        }
      }
      return;
    }

    const groupRenameBtn = target.closest('[data-ct-group-rename]');
    if (groupRenameBtn) {
      _renamingGroup = groupRenameBtn.getAttribute('data-ct-group-rename') || '';
      renderSidebar();
      const inp = /** @type {HTMLInputElement | null} */ (document.getElementById('ct-group-rename-input'));
      inp?.focus();
      inp?.select?.();
      return;
    }

    const groupDelBtn = target.closest('[data-ct-group-delete]');
    if (groupDelBtn) {
      if (_busy) return;
      const name = groupDelBtn.getAttribute('data-ct-group-delete') || '';
      if (!name) return;
      const ok = await confirmDanger(
        t('ct.delete_group_title', 'Remove group?'),
        t('ct.confirm_delete_group', 'Remove group "{name}" from all editable contacts?', { name })
      );
      if (!ok) return;
      _busy = true;
      renderSidebar();
      try {
        await api.post('/api/contacts/groups/delete', { name });
        if (!isOpen()) return;
        if (_groupFilter === name) _groupFilter = '';
        showToast(t('ct.group_deleted', 'Group removed'), 'success');
        await loadOverview();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ct.group_failed', 'Could not update group.');
        renderDetail();
      } finally {
        _busy = false;
        if (isOpen()) renderAll();
      }
      return;
    }

    const draftGroupBtn = target.closest('[data-ct-draft-group]');
    if (draftGroupBtn && _draft) {
      syncDraftFromForm();
      const g = draftGroupBtn.getAttribute('data-ct-draft-group') || '';
      const low = g.toLowerCase();
      const exists = (_draft.groups || []).some((x) => String(x).toLowerCase() === low);
      _draft.groups = exists
        ? (_draft.groups || []).filter((x) => String(x).toLowerCase() !== low)
        : [...(_draft.groups || []), g];
      renderDetail();
      return;
    }

    const bdayRangeBtn = target.closest('[data-ct-bday-days]');
    if (bdayRangeBtn) {
      const days = Number(bdayRangeBtn.getAttribute('data-ct-bday-days'));
      if (days === 30 || days === 60 || days === 366) {
        _bdayDays = days;
        await loadOverview();
      }
      return;
    }

    const openCalBtn = target.closest('[data-ct-open-cal]');
    if (openCalBtn) {
      const day = openCalBtn.getAttribute('data-ct-open-cal') || '';
      if (day) {
        import('../calendar-app/calendar-app.js')
          .then((m) => m.openCalendarApp?.({ day }))
          .catch((err) => console.error('Could not open Calendar day:', err));
      }
      return;
    }

    const swapDupBtn = target.closest('[data-ct-swap-dup]');
    if (swapDupBtn) {
      const spec = swapDupBtn.getAttribute('data-ct-swap-dup') || '';
      const [clStr, idxStr] = spec.split(':');
      const cl = _duplicates[Number(clStr)];
      const idx = Number(idxStr);
      if (cl && Array.isArray(cl.contacts) && idx > 0 && idx < cl.contacts.length) {
        const tmp = cl.contacts[0];
        cl.contacts[0] = cl.contacts[idx];
        cl.contacts[idx] = tmp;
        renderDetail();
      }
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
      if (chip === 'select-mode') {
        _selectMode = !_selectMode;
        if (!_selectMode) {
          _selectedSet.clear();
          _lastCheckedKey = '';
          _bulkPanel = '';
        }
        renderListControls();
        renderList();
        return;
      }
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
      if (_searchTimer) {
        clearTimeout(_searchTimer);
        _searchTimer = null;
      }
      const nav = navBtn.getAttribute('data-ct-nav');
      _editing = false;
      _draft = null;
      _navOpen = false;
      _renamingGroup = '';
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
      } else if (nav === 'sync') {
        _mode = 'sync';
        _phoneDetail = true;
        renderAll();
        void loadPhoneSync();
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
      const k = selBtn.getAttribute('data-ct-select') || '';
      if (_selectMode) {
        if (k) toggleCheckedKey(k, e.shiftKey);
        return;
      }
      _mode = 'contacts';
      _editing = false;
      _draft = null;
      _navOpen = false;
      _phoneDetail = true;
      if (_selectedKey !== k) _qrOpen = false;
      _selectedKey = k;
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

    const copyBtn = /** @type {HTMLElement | null} */ (target.closest('[data-ct-copy]'));
    if (copyBtn) {
      await copyText(copyBtn.getAttribute('data-ct-copy') || '');
      const labelSpan = copyBtn.querySelector('span');
      if (labelSpan) {
        if (!copyBtn.dataset.origLabel) copyBtn.dataset.origLabel = labelSpan.textContent || '';
        labelSpan.textContent = t('ct.copied_short', 'Copied');
        copyBtn.classList.add('is-copied');
        clearTimeout(Number(copyBtn.dataset.copyTimer || 0));
        copyBtn.dataset.copyTimer = String(
          setTimeout(() => {
            if (copyBtn.isConnected && labelSpan) {
              labelSpan.textContent = copyBtn.dataset.origLabel || t('ct.copy', 'Copy');
              copyBtn.classList.remove('is-copied');
            }
          }, 1600)
        );
      }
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
        if (isOpen()) renderAll();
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
        if (isOpen()) renderAll();
      }
      return;
    }

    const passDelBtn = target.closest('[data-ct-pass-del]');
    if (passDelBtn) {
      const id = passDelBtn.getAttribute('data-ct-pass-del') || '';
      if (!id || _busy) return;
      _busy = true;
      try {
        await api.delete(`/api/calendar/phones/${encodeURIComponent(id)}`);
        if (!isOpen()) return;
        await loadPhoneSync();
      } catch (err) {
        if (!isOpen()) return;
        showToast((err && err.message) || t('ct.sync_pass_remove_failed', 'Could not remove phone password.'), 'error');
      } finally {
        _busy = false;
        if (isOpen()) renderDetail();
      }
      return;
    }

    const purgeBtn = target.closest('[data-ct-purge]');
    if (purgeBtn) {
      if (_busy) return;
      const ok = await confirmDanger(
        t('ct.purge_title', 'Permanently delete contact?'),
        t('ct.confirm_purge', 'Permanently delete this contact? This cannot be undone.')
      );
      if (!ok) return;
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
        if (isOpen()) renderAll();
      }
      return;
    }

    const act = target.closest('[data-ct-act]')?.getAttribute('data-ct-act');
    if (!act) return;
    if (act === 'new') {
      _qrOpen = false;
      startNewDraft();
    } else if (act === 'edit') {
      _qrOpen = false;
      startEditSelected();
    } else if (act === 'toggle-qr') {
      _qrOpen = !_qrOpen;
      renderDetail();
    } else if (act === 'close-qr') {
      _qrOpen = false;
      renderDetail();
    } else if (act === 'photo-from-photos' && _draft) {
      syncDraftFromForm();
      if (_facePick) _facePick = null;
      else {
        const m = await import('./contact-face-photo.js');
        if (!isOpen() || !_draft) return;
        const close = () => {
          _facePick = null;
          renderDetail();
        };
        _facePick = m.openPicker({
          linked: Number(_draft.photos_person) || 0,
          onClose: close,
          onPick: (url, link) => {
            if (!_draft) return;
            _draft.photo_action = 'set';
            _draft.photo_data_url = url;
            if (link !== null) _draft._photosLink = link;
            close();
          },
        });
      }
      renderDetail();
    } else if (act === 'open-photos-person') {
      const c = selectedContact();
      const pid = Number(c?.photos_person) || 0;
      if (pid)
        import('../photos-app/photos-app.js')
          .then((m) => m.openPhotos({ view: 'people', person: pid, name: c.fn }))
          .catch((err) =>
            showToast((err && err.message) || t('ct.photos_open_failed', 'Could not open Photos.'), 'error')
          );
    } else if (act === 'pick-photo') {
      /** @type {HTMLInputElement | null} */ (document.getElementById('ct-photo-file'))?.click();
    } else if (act === 'remove-photo' && _draft) {
      syncDraftFromForm();
      _draft.photo_action = 'remove';
      _draft.photo_data_url = '';
      renderDetail();
    } else if (act === 'add-draft-group' && _draft) {
      syncDraftFromForm();
      renderDetail();
      /** @type {HTMLInputElement | null} */ (document.getElementById('ct-f-group-add'))?.focus();
    } else if (act === 'cancel-rename-group') {
      _renamingGroup = '';
      renderSidebar();
    } else if (act === 'favorite') {
      const c = selectedContact();
      if (!c) return;
      await toggleFavorite(c);
    } else if (act === 'export-one') {
      const c = selectedContact();
      if (c) void downloadSingleVcard(c);
    } else if (act === 'copy-other-book' || act === 'move-other-book') {
      const c = selectedContact();
      if (!c || _busy) return;
      const targetBook = c.book === 'household' ? 'contacts' : 'household';
      const action = act === 'copy-other-book' ? 'copy_to_book' : 'move_to_book';
      _busy = true;
      renderDetail();
      try {
        const res = await api.post('/api/contacts/bulk', {
          action,
          items: [{ book: c.book, name: c.name }],
          target_book: targetBook,
        });
        if (!isOpen()) return;
        const created = Array.isArray(res?.created) ? res.created[0] : null;
        if (action === 'move_to_book' && created) {
          _selectedKey = `${created.book}:${created.name}`;
        }
        showToast(
          action === 'copy_to_book'
            ? t('ct.copied_to_book', 'Copied to {book}', { book: bookLabel(targetBook) })
            : t('ct.moved_to_book', 'Moved to {book}', { book: bookLabel(targetBook) }),
          'success'
        );
        await loadOverview();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ct.bulk_failed', 'Could not complete that action.');
        renderDetail();
      } finally {
        _busy = false;
        if (isOpen()) renderAll();
      }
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
      if (_searchTimer) {
        clearTimeout(_searchTimer);
        _searchTimer = null;
      }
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
        if (isOpen()) renderAll();
      }
    } else if (act === 'import') {
      closeIoMenu();
      /** @type {HTMLInputElement | null} */ (document.getElementById('ct-import-file'))?.click();
    } else if (act === 'export') {
      closeIoMenu();
      const book = _bookFilter === 'household' ? 'household' : 'contacts';
      window.open(signedUrl(`/api/contacts/${book}/export.vcf`, SHORT_URL_SECS), '_blank', 'noopener');
    } else if (act === 'export-csv') {
      closeIoMenu();
      const book = _bookFilter === 'household' ? 'household' : 'contacts';
      window.open(signedUrl(`/api/contacts/${book}/export.csv`, SHORT_URL_SECS), '_blank', 'noopener');
    } else if (act === 'download-mobileconfig') {
      try {
        await api.downloadBlob('/api/calendar/phones/profile', 'Kiboto contacts.mobileconfig');
      } catch (err) {
        showToast((err && err.message) || t('ct.profile_failed', 'Could not download setup profile.'), 'error');
      }
    } else if (act === 'phone-pass-add') {
      _phoneSyncForm = true;
      renderDetail();
      /** @type {HTMLInputElement | null} */ (
        document.querySelector('#ct-phone-pass-form input[name="name"]')
      )?.focus();
    } else if (act === 'phone-pass-cancel') {
      _phoneSyncForm = false;
      renderDetail();
    } else if (act === 'phone-pass-done') {
      _phoneSyncMade = null;
      renderDetail();
    } else if (act === 'review-import-dups') {
      _importBanner = null;
      _mode = 'duplicates';
      _phoneDetail = true;
      syncShellClasses();
      renderSidebar();
      await loadDuplicates();
    } else if (act === 'dismiss-import-banner') {
      _importBanner = null;
      renderDetail();
    } else if (act === 'merge-all') {
      const pairs = duplicatePairsList();
      if (!pairs.length || _busy) return;
      const ok = await confirmDanger(
        t('ct.merge_all_title', 'Merge all duplicates?'),
        t(
          'ct.confirm_merge_all',
          'Merge all {n, plural, one {# duplicate pair} other {# duplicate pairs}}? Extra copies stay in Recently deleted for 30 days.',
          { n: pairs.length }
        )
      );
      if (!ok) {
        return;
      }
      _busy = true;
      renderDetail();
      let merged = 0;
      try {
        for (const p of pairs) {
          await api.post(`/api/contacts/${p.book}/merge`, {
            primary_name: p.primary.name,
            secondary_name: p.secondary.name,
          });
          merged += 1;
        }
        if (!isOpen()) return;
        showToast(
          t('ct.merged_all', 'Merged {n, plural, one {# duplicate pair} other {# duplicate pairs}}', { n: merged }),
          'success'
        );
        await loadOverview();
        if (_mode === 'duplicates') await loadDuplicates();
      } catch (err) {
        if (!isOpen()) return;
        const errMsg = (err && err.message) || t('ct.merge_failed', 'Could not merge contacts.');
        await loadOverview();
        if (_mode === 'duplicates') await loadDuplicates();
        if (!isOpen()) return;
        _errorMsg = errMsg;
      } finally {
        _busy = false;
        if (isOpen()) renderAll();
      }
    } else if (act === 'empty-deleted') {
      if (_busy) return;
      const ok = await confirmDanger(
        t('ct.empty_deleted_title', 'Empty Recently deleted?'),
        t('ct.confirm_empty', 'Permanently delete all contacts in Recently deleted?')
      );
      if (!ok) return;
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
        if (isOpen()) renderAll();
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

function detectDayFirstLocale() {
  const lang = String(document.documentElement?.lang || navigator.language || '').toLowerCase();
  if (
    !lang ||
    lang.startsWith('en-us') ||
    lang === 'en' ||
    lang.startsWith('zh') ||
    lang.startsWith('ja') ||
    lang.startsWith('ko')
  ) {
    return false;
  }
  return true;
}

function splitVcfChunks(rawText, chunkSize = 500) {
  const lines = String(rawText || '')
    .replace(/\r\n/g, '\n')
    .replace(/\r/g, '\n')
    .split('\n');
  const cards = [];
  let cur = [];
  let inside = false;
  for (const ln of lines) {
    const up = ln.trim().toUpperCase();
    if (up === 'BEGIN:VCARD') {
      cur = ['BEGIN:VCARD'];
      inside = true;
    } else if (up === 'END:VCARD' && inside) {
      cur.push('END:VCARD');
      cards.push(cur.join('\r\n') + '\r\n');
      cur = [];
      inside = false;
    } else if (inside) {
      cur.push(ln);
    }
  }
  if (cards.length <= chunkSize) return [rawText];
  const out = [];
  for (let i = 0; i < cards.length; i += chunkSize) {
    out.push(cards.slice(i, i + chunkSize).join(''));
  }
  return out;
}

function splitCsvChunks(rawText, chunkSize = 500) {
  const text = String(rawText || '').replace(/^\uFEFF/, '');
  const nl = text.indexOf('\n');
  if (nl < 0) return [text];
  const header = text.slice(0, nl + 1);
  const rest = text.slice(nl + 1);
  const rows = [];
  let cur = '';
  let inQuotes = false;
  for (let i = 0; i < rest.length; i += 1) {
    const ch = rest[i];
    cur += ch;
    if (ch === '"') {
      if (inQuotes && rest[i + 1] === '"') {
        cur += rest[i + 1];
        i += 1;
      } else {
        inQuotes = !inQuotes;
      }
    } else if (ch === '\n' && !inQuotes) {
      if (cur.trim()) rows.push(cur);
      cur = '';
    }
  }
  if (cur.trim()) rows.push(cur);
  if (rows.length <= chunkSize) return [rawText];
  const out = [];
  for (let i = 0; i < rows.length; i += chunkSize) {
    out.push(header + rows.slice(i, i + chunkSize).join(''));
  }
  return out;
}

function finishImportSummary(totals) {
  const n = Number(totals.imported || 0);
  const skipped = Number(totals.skipped || 0);
  const errors = Number(totals.errors || 0);
  const truncated = Boolean(totals.truncated);
  const totalFound = Number(totals.total_found || n + skipped + errors);
  if (truncated) {
    showToast(
      t(
        'ct.import_truncated_toast',
        'Imported {imported} of {total, plural, one {# contact} other {# contacts}} — file exceeded batch limit.',
        {
          imported: n,
          total: totalFound,
        }
      ),
      'warning'
    );
  } else if (n > 0) {
    showToast(t('ct.imported_toast', 'Imported {n, plural, one {# contact} other {# contacts}}', { n }), 'success');
  } else {
    showToast(
      t('ct.import_none', 'No new contacts imported (skipped: {skipped}, errors: {errors})', { skipped, errors }),
      'warning'
    );
  }
  if (n > 0 || truncated) {
    _importBanner = { imported: n, skipped, errors, truncated, totalFound };
  }
}

async function runContactsTextImport(text, isCsv) {
  _busy = true;
  try {
    const book = activeWriteBook();
    const chunks = isCsv ? splitCsvChunks(text, 500) : splitVcfChunks(text, 500);
    const dayFirst = detectDayFirstLocale();
    const totals = { imported: 0, skipped: 0, errors: 0, truncated: false, total_found: 0 };
    for (const chunk of chunks) {
      const res = isCsv
        ? await api.post(`/api/contacts/${book}/import-csv`, { csv: chunk, day_first: dayFirst })
        : await api.post(`/api/contacts/${book}/import`, { vcf: chunk });
      totals.imported += Number(res?.imported || 0);
      totals.skipped += Number(res?.skipped || 0);
      totals.errors += Number(res?.errors || 0);
      totals.truncated = totals.truncated || Boolean(res?.truncated);
      totals.total_found += Number(res?.total_found || 0);
    }
    if (!isOpen()) return;
    finishImportSummary(totals);
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg =
      (err && err.message) ||
      (isCsv
        ? t('ct.import_csv_failed', 'Could not import CSV file.')
        : t('ct.import_failed', 'Could not import .vcf file.'));
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

async function importContactsFromNasPath(importPath) {
  if (!importPath) return;
  _busy = true;
  try {
    const book = activeWriteBook();
    const res = await api.post(`/api/contacts/${book}/import-file`, {
      path: String(importPath),
      day_first: detectDayFirstLocale(),
    });
    if (!isOpen()) return;
    finishImportSummary(res || {});
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ct.import_failed', 'Could not import .vcf file.');
    showToast(_errorMsg, 'error');
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

/** @param {{ importPath?: string, action?: string } | null} [opts] */
export async function openContactsApp(opts = null) {
  const user = currentUser();
  if (!user || !canOpen('contacts', user)) return;
  showWindow();
  applyPendingAppState(DOCK_ID);
  let swrSnap = null;
  if (_bdayDays === 60 && _mode === 'contacts' && !_editing) {
    const cached = readSwr('contacts:overview');
    if (cached?.data && typeof cached.data === 'object') {
      swrSnap = structuredClone(cached.data);
      applyContactsOverview(cached.data);
      renderAll();
    }
  }
  await loadOverview({ fromSwr: swrSnap });
  if (!isOpen()) return;
  if (opts && typeof opts === 'object' && typeof opts.importPath === 'string' && opts.importPath.trim()) {
    await importContactsFromNasPath(opts.importPath.trim());
  } else if (opts && typeof opts === 'object' && opts.action === 'new') {
    startNewDraft();
  }
}

export default { openContactsApp, closeContactsApp, resizePhotoToDataUrl };
setStateHooks(DOCK_ID, {
  serializeState: () => ({
    v: 1,
    bookFilter: _bookFilter,
    groupFilter: String(_groupFilter || '').slice(0, 80),
    favoritesOnly: Boolean(_favoritesOnly),
    sortBy: _sortBy,
    q: String(_search || '').slice(0, 120),
    mode: _mode,
    selectedKey: String(_selectedKey || '').slice(0, 120),
  }),
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object') return;
    if (typeof snap.bookFilter === 'string') _bookFilter = /** @type {any} */ (snap.bookFilter);
    if (typeof snap.groupFilter === 'string') _groupFilter = snap.groupFilter.slice(0, 80);
    _favoritesOnly = Boolean(snap.favoritesOnly);
    if (typeof snap.sortBy === 'string') _sortBy = /** @type {any} */ (snap.sortBy);
    if (typeof snap.q === 'string') _search = snap.q.slice(0, 120);
    if (typeof snap.mode === 'string') _mode = /** @type {any} */ (snap.mode);
    if (typeof snap.selectedKey === 'string') _selectedKey = snap.selectedKey.slice(0, 120);
    if (document.getElementById(WIN_ID)?.classList?.contains('open')) renderAll();
  },
});
