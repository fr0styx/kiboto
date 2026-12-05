/**
 * The Start menu's rules, without any page: which apps a person sees, the pins a role starts with,
 * how the search folds and ranks names, and where the arrow keys go. Loaded with the panel
 * (start-panel.js), never in the first load. The list of apps and the gates are handed in by the
 * first-load stub (start-button.js), so this module imports nothing of the dock's.
 */
import { KibotoEventBus } from '../../event-bus.js';

export const PINS_STORE = 'kiboto_start_pinned_v1'; // gitleaks:allow (a storage key name)
export const VIEW_STORE = 'kiboto_start_view_v1'; // gitleaks:allow (a storage key name)
export const HIDDEN_STORE = 'kiboto_start_hidden_v1'; // gitleaks:allow (a storage key name)
export const SEEN_STORE = 'kiboto_start_seen_v1'; // gitleaks:allow (a storage key name)
/** The first row of Pinned: apps shared with the person fill it after the role's pins. */
export const PIN_ROW = 8;
/** How many household apps the "seen" and "hidden" lists remember (the account keeps 64 KiB in all). */
const LIST_MAX = 200;
/** A person who can open this many entries or fewer gets one grid, without sections. */
export const COMPACT_MAX = 12;

/**
 * The pins a role starts with, in order (each only if the person may open it). Settings is last;
 * a child gets no Settings pin (it stays in All apps). Apps shared with the person fill the first
 * row after these (stage 3).
 */
export const DEFAULT_PINS = {
  superadmin: ['fm', 'photos', 'videos', 'kib', 'containers', 'backup', 'management'],
  storage_admin: ['fm', 'photos', 'videos', 'storage', 'drive-health', 'backup', 'versions', 'management'],
  app_operator: ['fm', 'containers', 'management'],
  backup_operator: ['fm', 'backup', 'versions', 'storage', 'management'],
  auditor: ['activity', 'drive-health', 'management'],
  share_user: ['fm', 'photos', 'videos', 'calendar', 'kib', 'versions', 'management'],
  kid: ['photos', 'videos', 'fm'],
  guest: ['fm', 'photos', 'videos'],
};
const FALLBACK_PINS = DEFAULT_PINS.share_user;

let _autoFill = [];
/** The apps shared with the person (stage 3), which fill the first row of the role's pins. */
export function setAutoFill(keys) {
  _autoFill = [...keys];
}

/**
 * The pins a person starts with, by their role, with apps shared with them filling the first row
 * (before Settings, which stays last). Given what the person may open now, the room counts only
 * the role's pins they see.
 * @param {string} roleId
 * @param {Set<string> | null} [visibleIds]
 */
export function defaultPins(roleId, visibleIds = null) {
  const base = [...(DEFAULT_PINS[/** @type {keyof typeof DEFAULT_PINS} */ (roleId)] || FALLBACK_PINS)];
  const seen = (/** @type {string} */ k) => !visibleIds || visibleIds.has(k);
  const room = Math.max(0, PIN_ROW - base.filter(seen).length);
  const fill = _autoFill.filter((k) => !base.includes(k) && seen(k)).slice(0, room);
  const last = base[base.length - 1] === 'management' ? base.splice(-1) : [];
  return [...base, ...fill, ...last];
}

/**
 * Whether the person may see this entry in Start. Hiding is only presentation: every app and page
 * still checks the person's rights on the server.
 * @param {any} entry an app of the registry
 * @param {{user: any, canOpen: (route: string, user: any) => boolean, hasScope: (scopes: string[], need: string) => boolean,
 *          advancedOn: () => boolean, hasLcd: () => boolean}} ctx
 */
export function mayList(entry, ctx) {
  const user = ctx.user;
  if (!entry || entry.listed === false || !user) return false;
  if (entry.route && !ctx.canOpen(entry.route, user)) return false;
  if (entry.scopes && !entry.scopes.some((/** @type {string} */ s) => ctx.hasScope(user.scopes || [], s))) return false;
  if (entry.advanced && !ctx.advancedOn()) return false;
  if (entry.needs === 'lcd' && !ctx.hasLcd()) return false;
  if (entry.id === 'kib' && !user.ai?.chat) return false; // Kib only when the household's AI switch lets this role ask
  return true;
}

/** The entries this person sees, in the registry's order. */
export function visibleApps(apps, ctx) {
  return apps.filter((a) => mayList(a, ctx));
}

/* ---------- the person's pins and view (kept with their account: account-desktop-prefs.js) ---------- */

function store() {
  try {
    return globalThis.localStorage || null;
  } catch {
    return null;
  }
}

/** The pins the person keeps, or null when they never changed them (the role's apply). */
export function storedPins() {
  try {
    const list = JSON.parse(store()?.getItem(PINS_STORE) || 'null');
    return Array.isArray(list) ? list.filter((id) => typeof id === 'string') : null;
  } catch {
    return null;
  }
}

/** The pins to show: the person's own, else their role's. Unknown and forbidden ids stay stored
 *  (an app may be shared again, or Advanced turned on) but are not shown. */
export function pinsFor(roleId, visibleIds) {
  const ids = storedPins() ?? defaultPins(roleId, visibleIds);
  const seen = new Set();
  return ids.filter((id) => visibleIds.has(id) && !seen.has(id) && seen.add(id));
}

function writeStore(name, value) {
  try {
    store()?.setItem(name, value);
  } catch {
    return; // a private window: the change lasts until the panel closes
  }
  KibotoEventBus.emit('desktop-prefs:changed'); // the account keeps a copy
}

/** Pins or unpins an app in Start; the role's pins (as shown) become the person's own list on the
 *  first change. */
export function setPinned(id, pinned, roleId, visibleIds = null) {
  const list = storedPins() ?? defaultPins(roleId, visibleIds);
  const next = list.filter((x) => x !== id);
  if (pinned) next.push(id);
  writeStore(PINS_STORE, JSON.stringify(next));
  return next;
}

export function isPinned(id, roleId, visibleIds = null) {
  return (storedPins() ?? defaultPins(roleId, visibleIds)).includes(id);
}

/** An app newly shared with the person goes into Pinned when its first row has room. */
export function pinIfRoom(key, roleId, visibleIds) {
  const list = storedPins() ?? defaultPins(roleId, visibleIds);
  if (list.includes(key) || pinsFor(roleId, visibleIds).length >= PIN_ROW) return false;
  const at = list.lastIndexOf('management');
  list.splice(at >= 0 ? at : list.length, 0, key);
  writeStore(PINS_STORE, JSON.stringify(list));
  return true;
}

function readList(name) {
  try {
    const list = JSON.parse(store()?.getItem(name) || '[]');
    return Array.isArray(list) ? list.filter((x) => typeof x === 'string') : [];
  } catch {
    return [];
  }
}

/** The household apps the person took out of their Start (it does not change who may open them). */
export function hiddenKeys() {
  return new Set(readList(HIDDEN_STORE));
}

export function setHidden(key, hidden) {
  const next = readList(HIDDEN_STORE).filter((k) => k !== key);
  if (hidden) next.push(key);
  writeStore(HIDDEN_STORE, JSON.stringify(next.slice(-LIST_MAX)));
}

/** {known, fresh}: the household apps Start has listed for the person, and those not opened yet. */
export function readSeen() {
  try {
    const raw = JSON.parse(store()?.getItem(SEEN_STORE) || 'null');
    if (!raw || !Array.isArray(raw.known)) return null;
    const ok = (/** @type {any} */ l) => (Array.isArray(l) ? l.filter((x) => typeof x === 'string') : []);
    return { known: ok(raw.known), fresh: ok(raw.fresh) };
  } catch {
    return null;
  }
}

function writeSeen(seen) {
  writeStore(SEEN_STORE, JSON.stringify({ known: seen.known.slice(-LIST_MAX), fresh: seen.fresh.slice(-LIST_MAX) }));
}

/**
 * Notes the household apps listed now. The first time, every app counts as seen (no flood of "New"
 * marks on the day Start arrives). After that, an app not seen before is "New" until first opened,
 * and is returned so it can be pinned when it was shared with the person.
 * @param {string[]} keys
 * @returns {{fresh: Set<string>, added: string[]}}
 */
export function noteSeen(keys) {
  const seen = readSeen();
  if (!seen) {
    writeSeen({ known: [...keys], fresh: [] });
    return { fresh: new Set(), added: [] };
  }
  const known = new Set(seen.known);
  const added = keys.filter((k) => !known.has(k));
  if (added.length) writeSeen({ known: [...seen.known, ...added], fresh: [...seen.fresh, ...added] });
  return { fresh: new Set([...seen.fresh, ...added]), added };
}

/** An app opened for the first time loses its "New" mark. */
export function markOpened(key) {
  const seen = readSeen();
  if (!seen || !seen.fresh.includes(key)) return;
  writeSeen({ known: seen.known, fresh: seen.fresh.filter((k) => k !== key) });
}

/** 'az' (the default) or 'groups'. */
export function readView() {
  try {
    return store()?.getItem(VIEW_STORE) === 'groups' ? 'groups' : 'az';
  } catch {
    return 'az';
  }
}

export function writeView(view) {
  writeStore(VIEW_STORE, view === 'groups' ? 'groups' : 'az');
}

/* ---------- search: folding and fixed ranking tiers ---------- */

const EXTRA = { ß: 'ss', ı: 'i', ø: 'o', æ: 'ae', œ: 'oe', đ: 'd', ł: 'l', þ: 'th' };
const CJK = /[぀-ヿ㐀-鿿豈-﫿가-힯]/;

/** Accent, width and case folding: "Ｃafé" and "cafe" are the same; ß is ss. */
export function fold(text) {
  return String(text || '')
    .normalize('NFKD')
    .replace(/\p{M}/gu, '')
    .toLowerCase()
    .replace(/[ßıøæœđłþ]/g, (c) => EXTRA[/** @type {keyof typeof EXTRA} */ (c)]);
}

/** The words of a name, folded: split on spaces, punctuation and camelCase; each Han or kana run
 *  is a word of its own. */
export function words(text) {
  const spaced = String(text || '')
    .replace(/([a-z])([A-Z])/g, '$1 $2')
    .replace(/([぀-ヿ㐀-鿿]+)/g, ' $1 ');
  return fold(spaced)
    .split(/[^\p{L}\p{N}]+/u)
    .filter(Boolean);
}

/** One edit apart (a letter added, dropped, changed or two swapped): "fiels" finds "files". */
export function oneEditApart(a, b) {
  if (a === b) return true;
  if (Math.abs(a.length - b.length) > 1) return false;
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i++;
  if (a.length === b.length) {
    if (a.slice(i + 1) === b.slice(i + 1)) return true; // changed
    return a[i] === b[i + 1] && a[i + 1] === b[i] && a.slice(i + 2) === b.slice(i + 2); // swapped
  }
  const [long, short] = a.length > b.length ? [a, b] : [b, a];
  return long.slice(i + 1) === short.slice(i);
}

/**
 * How well a query matches an entry, as a fixed tier (lower is better), or 0 for no match:
 * 1 the whole name, 2 the start of the name, 3 the start of a word in the name, 4 the initials,
 * 5 the start of a search word, 6 anywhere in the name (2+ letters; one Han character is enough),
 * 7 one typo away from the start of a word (4+ letters). Fixed tiers keep results from reshuffling
 * while the same word is typed.
 * @param {string} query folded query
 * @param {{name: string, keys?: string[]}} item
 */
export function tier(query, item) {
  const q = query.trim();
  if (!q) return 0;
  const name = fold(item.name);
  if (name === q) return 1;
  if (name.startsWith(q)) return 2;
  const ws = words(item.name);
  if (ws.some((w) => w.startsWith(q))) return 3;
  if (
    ws.length > 1 &&
    ws
      .map((w) => w[0])
      .join('')
      .startsWith(q)
  )
    return 4;
  const keys = (item.keys || []).map(fold);
  if (keys.some((k) => k.startsWith(q) || words(k).some((w) => w.startsWith(q)))) return 5;
  if ((q.length >= 2 || CJK.test(q)) && name.includes(q)) return 6;
  if (q.length >= 4) {
    const near = (/** @type {string} */ w) =>
      [q.length - 1, q.length, q.length + 1].some((n) => n > 0 && oneEditApart(q, w.slice(0, n)));
    if (ws.some(near) || keys.flatMap(words).some(near)) return 7;
  }
  return 0;
}

/**
 * The entries that match, best first; ties by name in the reader's language.
 * @template {{name: string, keys?: string[]}} T
 * @param {string} query
 * @param {T[]} items
 * @param {string} [locale]
 * @returns {T[]}
 */
export function search(query, items, locale) {
  const q = fold(query).trim();
  if (!q) return [];
  const collator = new Intl.Collator(locale || undefined, { numeric: true, sensitivity: 'base' });
  return items
    .map((item) => ({ item, t: tier(q, item) }))
    .filter((r) => r.t > 0)
    .sort((a, b) => a.t - b.t || collator.compare(a.item.name, b.item.name))
    .map((r) => r.item);
}

/** A–Z in the reader's language. */
export function byName(items, locale) {
  const collator = new Intl.Collator(locale || undefined, { numeric: true, sensitivity: 'base' });
  return [...items].sort((a, b) => collator.compare(a.name, b.name));
}

/* ---------- keyboard ---------- */

/**
 * Where an arrow key moves in a wrapping grid of `count` items, `cols` wide; -1 when it would leave
 * the grid (the caller moves on to the next or previous list). Left and Right swap in a
 * right-to-left page.
 * @param {number} i
 * @param {string} key
 * @param {{cols: number, count: number, rtl?: boolean, ctrl?: boolean}} o
 */
export function nextIndex(i, key, { cols, count, rtl = false, ctrl = false }) {
  const c = Math.max(1, cols || 1);
  const last = count - 1;
  const rowStart = i - (i % c);
  const fwd = rtl ? 'ArrowLeft' : 'ArrowRight';
  const back = rtl ? 'ArrowRight' : 'ArrowLeft';
  if (key === fwd) return i < last ? i + 1 : -1;
  if (key === back) return i > 0 ? i - 1 : -1;
  if (key === 'ArrowDown') return i + c <= last ? i + c : rowStart + c <= last ? last : -1;
  if (key === 'ArrowUp') return i - c >= 0 ? i - c : -1;
  if (key === 'Home') return ctrl ? 0 : rowStart;
  if (key === 'End') return ctrl ? last : Math.min(rowStart + c - 1, last);
  return i;
}
