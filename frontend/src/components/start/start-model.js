/**
 * The Start menu's rules, without any page: which apps a person sees, the pins a role starts with,
 * how the search folds and ranks names, and where the arrow keys go. Loaded with the panel
 * (start-panel.js), never in the first load. The list of apps and the gates are handed in by the
 * first-load stub (start-button.js), so this module imports nothing of the dock's.
 */
import { KibotoEventBus } from '../../event-bus.js';
import { english, getLanguage, t } from '../../i18n.js';
import { html } from '../../html.js';

export const PINS_STORE = 'kiboto_start_pinned_v1'; // gitleaks:allow (a storage key name)
export const VIEW_STORE = 'kiboto_start_view_v1'; // gitleaks:allow (a storage key name)
export const HIDDEN_STORE = 'kiboto_start_hidden_v1'; // gitleaks:allow (a storage key name)
export const SEEN_STORE = 'kiboto_start_seen_v1'; // gitleaks:allow (a storage key name)
/** Recent (stage 6a): {on, apps}; absent while the person has not turned it on (the default). The
 *  first-load stub (start-button.js) records into it under the same name. */
export const RECENT_STORE = 'kiboto_start_recent_v1'; // gitleaks:allow (a storage key name)
/** The person's own choice of Start's layout: 'compact' or 'regular'; absent: their role's. */
export const LAYOUT_STORE = 'kiboto_start_layout_v1'; // gitleaks:allow (a storage key name)
/** How many recently opened apps Start shows. */
export const RECENT_MAX = 6;
/** The first row of Pinned: apps shared with the person fill it after the role's pins. */
export const PIN_ROW = 8;
/** How many household apps the "seen" and "hidden" lists remember (the account keeps 64 KiB in all). */
const LIST_MAX = 200;
/** The roles whose Start starts as one A–Z list: no Pinned, no groups, no Recent and no Start options.
 *  Guests and children; everyone else (administrators included) starts with Pinned and groups.
 *  Each person can switch in Settings → Appearance → Dock (LAYOUT_STORE), and their choice wins. */
const COMPACT_ROLES = new Set(['guest', 'kid']);

/** The layout the person picked, or null while they never picked one (their role's applies). */
export function storedLayout() {
  try {
    const v = store()?.getItem(LAYOUT_STORE);
    return v === 'compact' || v === 'regular' ? v : null;
  } catch {
    return null;
  }
}

/** Whether this person's Start is the compact view (desktop and phone alike): their own choice,
 *  else their role's. */
export function compactFor(roleId) {
  const own = storedLayout();
  return own ? own === 'compact' : COMPACT_ROLES.has(roleId);
}

/** Keeps the person's choice of layout (with their account, like their pins). */
export function writeLayout(layout) {
  writeStore(LAYOUT_STORE, layout === 'compact' ? 'compact' : 'regular');
}

/** Settings → Appearance → Dock: the Start layout buttons show the layout in use and keep a change. */
export function mountLayoutSwitch(pane, roleId) {
  const btns = /** @type {HTMLButtonElement[]} */ ([...(pane?.querySelectorAll('.start-layout-btn') || [])]);
  const show = () => {
    const now = compactFor(roleId) ? 'compact' : 'regular';
    for (const b of btns) {
      const on = b.dataset.layout === now;
      b.classList.toggle('active', on);
      b.setAttribute('aria-checked', String(on));
    }
  };
  for (const b of btns) {
    if (b.dataset.wired) continue;
    b.dataset.wired = '1';
    b.addEventListener('click', () => {
      writeLayout(b.dataset.layout);
      show();
    });
  }
  show();
}

/**
 * The pins a role starts with, in order (each only if the person may open it). Settings is last;
 * a child gets no Settings pin (it stays in All apps). Apps shared with the person fill the first
 * row after these (stage 3).
 */
export const DEFAULT_PINS = {
  superadmin: ['fm', 'photos', 'videos', 'kib', 'containers', 'backup', 'management'],
  storage_admin: ['fm', 'photos', 'videos', 'storage', 'drive-health', 'backup', 'management'],
  app_operator: ['fm', 'containers', 'management'],
  backup_operator: ['fm', 'backup', 'storage', 'management'],
  auditor: ['activity', 'drive-health', 'management'],
  // Earlier versions left Start (D4): pinned for no role; a pin a person or household kept opens File Explorer
  share_user: ['fm', 'photos', 'videos', 'calendar', 'kib', 'management'],
  kid: ['photos', 'videos', 'fm'],
  guest: ['fm', 'photos', 'videos'],
};
const FALLBACK_PINS = DEFAULT_PINS.share_user;

/** Kiboto's own pins for a role (the table above), whatever the household chose. */
export function kibotoPins(roleId) {
  return [...(DEFAULT_PINS[/** @type {keyof typeof DEFAULT_PINS} */ (roleId)] || FALLBACK_PINS)];
}

/** @type {string[] | null} */
let _household = null;
/** The household's default pins for the person's role (GET /api/start/defaults), or null while it
 *  keeps Kiboto's own. They stand in for the table above; the person's own pins still win. */
export function setRoleDefaults(pins) {
  _household = Array.isArray(pins) ? pins.filter((id) => typeof id === 'string') : null;
}

let _autoFill = [];
/** The apps shared with the person (stage 3), which fill the first row of the role's pins. */
export function setAutoFill(keys) {
  _autoFill = [...keys];
}

/**
 * The pins a person starts with, by their role (the household's choice, else Kiboto's), with apps
 * shared with them filling the first row (before Settings, which stays last). Given what the
 * person may open now, the room counts only the role's pins they see.
 * @param {string} roleId
 * @param {Set<string> | null} [visibleIds]
 */
export function defaultPins(roleId, visibleIds = null) {
  const base = _household ? [..._household] : kibotoPins(roleId);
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

/**
 * Search entries for the views inside an app (app-registry.js APP_VIEWS, handed in as ctx.views):
 * each found by search, never listed, and opened as its app at that view. Only those the person
 * may open: the view's gate (route-access.js canOpen, the check the app's own way to it makes) and
 * the app it opens in, so search never shows a door that does not open.
 * @param {any[]} views
 * @param {any[]} apps
 * @param {any} ctx as mayList's
 * @param {(app: string, view: string) => any} open
 */
export function viewItems(views, apps, ctx, open) {
  return (views || []).flatMap((/** @type {any} */ v) => {
    const app = apps.find((/** @type {any} */ a) => a.id === v.app);
    if (!app || !mayList(v, ctx) || !mayList(app, ctx)) return [];
    const where = t('stm.view_in', 'Opens in {app}', { app: app.title() });
    return [
      {
        key: v.id,
        kind: 'view',
        name: v.title(),
        keys: v.keywords || [],
        alt: englishName(v),
        sub: where,
        icon: v.icon || app.icon,
        group: app.group,
        entry: v,
        listed: false, // found by search; Pinned shows it once pinned
        label: () => `${v.title()}, ${where}`,
        open: () => open(v.app, v.view),
      },
    ];
  });
}

/** What a person reads who chose an old entry whose new home is closed to them. */
export function movedClosedText(name, app) {
  return t('stm.moved_closed', '{name} is now in {app}. Your account cannot open it there.', { name, app });
}

/**
 * Pinned tiles for old ids that are now a view inside another app (ctx.aliases, app-registry.js
 * VIEW_ALIASES) which this person cannot open there: they stay in Pinned, so a pin never silently
 * vanishes, and choosing one says why. Search never finds them. An old id the person can open is the
 * view's own search entry (viewItems), which carries that id.
 * @param {Record<string, {app: string, view: string}> | undefined} aliases
 * @param {any[] | undefined} views
 * @param {any[]} apps
 * @param {Set<string>} openKeys the keys of the entries the person can open now
 * @param {(text: string) => any} say
 */
export function closedAliasItems(aliases, views, apps, openKeys, say) {
  return Object.entries(aliases || {}).flatMap(([old, to]) => {
    if (openKeys.has(old)) return [];
    const view = (views || []).find((/** @type {any} */ v) => v.app === to.app && v.view === to.view);
    const app = apps.find((/** @type {any} */ a) => a.id === to.app);
    const name = view ? view.title() : old;
    const text = movedClosedText(name, app ? app.title() : to.app);
    return [
      {
        key: old,
        kind: 'view',
        closed: true,
        name,
        keys: [],
        icon: view?.icon || app?.icon || '#i-grid',
        group: app?.group || 'tools',
        listed: false,
        label: () => `${name}, ${text}`,
        open: () => say(text),
      },
    ];
  });
}

/** Opens Settings at the "Show advanced tools" switch (the foot of its sidebar) and says so. */
export function pointToAdvancedSwitch(doc = document) {
  const w = /** @type {any} */ (window);
  w.openManagementWindow?.();
  const text = t('sset.adv_hint', 'Turn on “Show advanced tools” at the foot of the sidebar to see this.');
  w.announceA11y?.(text);
  const input = /** @type {HTMLElement | null} */ (doc.querySelector('.mgmt-advanced-row input'));
  input?.focus();
  return text;
}

/**
 * The apps the person may open but has hidden by keeping Advanced off (Virtual machines, Network,
 * Hardware: off for new accounts, so an owner on a fresh install found no Virtual machines). Search
 * still finds them, says how to turn Advanced on and opens that switch; nothing here changes who
 * has Advanced or what it hides (VM redesign, audit problem 18).
 * @param {any[]} apps
 * @param {any} ctx as mayList's
 * @param {() => any} [point]
 */
export function advancedOffItems(apps, ctx, point = pointToAdvancedSwitch) {
  if (ctx.advancedOn()) return [];
  const all = { ...ctx, advancedOn: () => true };
  const text = t('stm.adv_off', 'Turn on “Show advanced tools” in Settings to use it');
  return (apps || [])
    .filter((/** @type {any} */ a) => a.advanced && mayList(a, all))
    .map((/** @type {any} */ e) => ({
      key: `adv-${e.id}`,
      kind: 'advanced',
      name: e.title(),
      keys: e.keywords || [],
      alt: englishName(e),
      icon: e.icon,
      group: e.group,
      listed: false, // found by search only, never pinned
      extraHtml: () => html`<span class="kb-start-line">${text}</span>`,
      label: () => `${e.title()}, ${text}`,
      open: () => point(),
      menu: (/** @type {any} */ ui) => [{ label: t('dock.open_app', 'Open'), onClick: ui.activate }], // no pin: nothing to pin yet
    }));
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

/**
 * Moves a pinned app to place `to` among the pins shown (0 is the first). Pins that are stored but not
 * shown (an app no longer shared, Advanced off) keep their places. Returns the place it ends up in,
 * or -1 when it is not shown in Pinned.
 * @param {string} id
 * @param {number} to
 * @param {string} roleId
 * @param {Set<string>} visibleIds
 */
export function movePin(id, to, roleId, visibleIds) {
  const shown = pinsFor(roleId, visibleIds);
  const from = shown.indexOf(id);
  if (from < 0) return -1;
  const at = Math.max(0, Math.min(shown.length - 1, Math.trunc(to) || 0));
  if (at === from) return at;
  const order = shown.filter((x) => x !== id);
  order.splice(at, 0, id);
  const seen = new Set();
  let i = 0;
  const next = (storedPins() ?? defaultPins(roleId, visibleIds)).flatMap((x) => {
    if (!visibleIds.has(x)) return [x];
    if (seen.has(x)) return [];
    seen.add(x);
    return [order[i++]];
  });
  writeStore(PINS_STORE, JSON.stringify(next));
  return at;
}

export function isPinned(id, roleId, visibleIds = null) {
  return (storedPins() ?? defaultPins(roleId, visibleIds)).includes(id);
}

/** An app newly shared with the person goes into Pinned when its first row has room. While the person
 *  never changed their pins, the role's pins still apply and shared apps already fill their first row
 *  (defaultPins): nothing is written, so pins an administrator sets for the role reach them (OS9-UI-17). */
export function pinIfRoom(key, roleId, visibleIds) {
  const list = storedPins();
  if (list === null) return false;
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

/* ---------- Recent: off until the person turns it on ---------- */

/** {on, apps}: whether the person turned Recent on, and the keys they opened since, newest first. */
export function readRecent() {
  try {
    const raw = JSON.parse(store()?.getItem(RECENT_STORE) || 'null');
    if (!raw || raw.on !== true) return { on: false, apps: [] };
    const apps = Array.isArray(raw.apps) ? raw.apps.filter((/** @type {any} */ k) => typeof k === 'string') : [];
    return { on: true, apps: apps.slice(0, RECENT_MAX) };
  } catch {
    return { on: false, apps: [] };
  }
}

/** Turns Recent on (an empty list) or off: off forgets the list, here and in the account. */
export function setRecentOn(on) {
  if (on) return writeStore(RECENT_STORE, JSON.stringify({ on: true, apps: [] }));
  try {
    store()?.removeItem(RECENT_STORE);
  } catch {
    return;
  }
  KibotoEventBus.emit('desktop-prefs:changed'); // the account forgets it too
}

/** Empties the list; Recent stays on. */
export function clearRecent() {
  if (readRecent().on) writeStore(RECENT_STORE, JSON.stringify({ on: true, apps: [] }));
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

// One matcher for Start's search and Spotlight's (components/search-match.js)
export { fold, imeSafe, oneEditApart, search, tier, words } from '../search-match.js';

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

/** An app's English name when Kiboto is read in another language ('' in English): matched like its name,
 *  so "photo" finds Fotos (its keywords are English, but its English name was only matched in English). */
export function englishName(entry) {
  return getLanguage() === 'en' ? '' : english(entry.title);
}
