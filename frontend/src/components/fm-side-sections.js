/**
 * Files' sidebar in sections (fmside-1). At the top, with no heading: Home, My files, Recent and the
 * shared pages. Then sections a person can fold, each remembered with their account: Pinned, Shared
 * folders (the household's folders by name, no free space per row), Views, Drives (one row per drive
 * with a thin bar and its free space, said once), Cloud (with a small "+" in its heading) and, for
 * administrators only, System (folded until they open it): the system's own folders at a pool's top,
 * each with a name that says what it is and its folder name beside it.
 *
 * Layout only: every place listed is one the person could open before, nothing more.
 */
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { formatBytes } from '../format.js';
import { SIDE_SECTIONS } from './fm-view-prefs.js';

/** The sections a person may fold; System starts folded. */
export const SECTIONS = SIDE_SECTIONS;
export const FOLDED_AT_FIRST = ['system'];

/** pool_alerts.py: a drive is getting full from 85 % used, nearly full from 95 %. */
export const FULL_WARN = 85;
export const FULL_CRIT = 95;

/**
 * The system's own folders at a pool's top (path_access.SYSTEM_FOLDERS: Unraid's shares, the same
 * names on Kiboto's own installs), in the order System lists them, with the name each is shown by.
 */
const SYSTEM_NAMES = {
  appdata: () => t('fm.place_appdata', 'App data'),
  system: () => t('fm.place_system', 'System files'),
  isos: () => t('fmsec.isos', 'Disc images'),
  domains: () => t('fmsec.domains', 'Machine disks'),
};

const CHEVRON =
  '<svg viewBox="0 0 24 24" width="12" height="12" stroke="currentColor" stroke-width="2.5" fill="none" stroke-linecap="round" aria-hidden="true"><path d="M6 9l6 6 6-6"></path></svg>';

function clean(p) {
  return String(p || '').replace(/\/+$/, '') || '/';
}

/** How full a place's drive is, from its last reading, or null when it was never read. */
export function usage(place) {
  const s = place?.space;
  if (!s || typeof s.free !== 'number' || !(Number(s.total) > 0)) return null;
  const pct = Math.min(100, Math.max(0, Math.round((1 - s.free / s.total) * 100)));
  const level = pct >= FULL_CRIT ? 'crit' : pct >= FULL_WARN ? 'warn' : 'ok';
  return { pct, level, free: s.free, total: Number(s.total) };
}

/**
 * Whether two places sit on one drive, by their readings: the same free space (within half a percent;
 * the readings are taken a moment apart). A dataset or a shared folder reports its drive's free space
 * with a total of its own, so the totals are not compared.
 */
export function sameDrive(a, b) {
  const x = usage(a);
  const y = usage(b);
  if (!x || !y) return false;
  return Math.abs(x.free - y.free) <= 0.005 * Math.max(x.total, y.total);
}

/** The lowercase folder name a system place is known by (appdata, system, isos, domains), or ''. */
export function systemKind(place) {
  const name = String(place?.path || '')
    .replace(/\/+$/, '')
    .split('/')
    .pop()
    ?.toLowerCase();
  return name && name in SYSTEM_NAMES ? name : '';
}

/**
 * The household's folders split for the sidebar: an administrator sees the system's own folders under
 * System, merged with the same folders Files names on Unraid (App data, System files) so each shows
 * once; everyone else keeps every folder they may open under Shared folders, as before.
 * @param {any[]} household
 * @param {{ admin: boolean, extra?: any[] }} opts `extra`: the system places Files adds itself
 */
export function splitPlaces(household, { admin, extra = [] }) {
  const list = Array.isArray(household) ? household : [];
  if (!admin) return { shares: list, system: [] };
  const shares = [];
  /** @type {Map<string, any>} */
  const sys = new Map();
  for (const p of list) {
    if (systemKind(p)) sys.set(clean(p.path), p);
    else shares.push(p);
  }
  for (const p of extra) if (!sys.has(clean(p.path))) sys.set(clean(p.path), p);
  const order = Object.keys(SYSTEM_NAMES);
  const system = [...sys.values()]
    .map((p) => {
      const kind = systemKind(p);
      const folder = String(p.path).replace(/\/+$/, '').split('/').pop() || '';
      return { ...p, name: kind ? SYSTEM_NAMES[kind]() : p.name, folder };
    })
    .sort((a, b) => order.indexOf(systemKind(a)) - order.indexOf(systemKind(b)));
  return { shares, system };
}

/**
 * The rows of Drives: each pool and disk, then the main storage when it is a drive of its own (on
 * Unraid the array) and the household's folders are listed by name, then the boot drive.
 * @param {{ pools?: any[], array?: any, household?: any[] | null, onUnraid?: boolean, boot?: boolean }} o
 */
export function driveRows({ pools = [], array = null, household = null, onUnraid = false, boot = false }) {
  const rows = (pools || []).map((p) => ({ ...p, kind: p.type === 'disk' ? 'usb' : 'drive' }));
  const top = array?.path ? clean(array.path) : '';
  const apart =
    top &&
    household &&
    !rows.some((p) => clean(p.path) === top || clean(p.path).startsWith(`${top}/`) || sameDrive(p, array));
  if (apart)
    rows.push({
      ...array,
      name: onUnraid ? t('fmsec.array', 'Array') : t('fmsec.main', 'Main storage'),
      kind: 'drive',
      main: true,
    });
  if (boot) rows.push({ path: '/boot', name: t('fm.place_boot', 'Boot drive'), kind: 'chip', boot: true });
  return rows;
}

/** A place's free space for its row, only when no row of Drives already says it. */
export function freeOnRow(place, drives) {
  const u = usage(place);
  if (!u || (drives || []).some((d) => sameDrive(d, place))) return '';
  return t('fmhome.free', '{size} free', { size: formatBytes(u.free) });
}

/** What a drive's bar says in words (a colour is never the only sign). */
function fullness(u) {
  if (u.level === 'crit') return t('fmsec.almost_full', 'Almost full');
  if (u.level === 'warn') return t('fmsec.getting_full', 'Getting full');
  return '';
}

/**
 * A drive row's inside after its icon: its name over a thin bar of what is used, and its free space.
 * @returns {{ inner: import('../html.js').SafeHtml, title: string }}
 */
export function driveInner(drive) {
  const u = usage(drive);
  const free = u ? t('fmhome.free', '{size} free', { size: formatBytes(u.free) }) : '';
  const said = u ? fullness(u) : '';
  const title = [
    drive.name,
    u ? t('fmhome.free_of', '{free} free of {total}', { free: formatBytes(u.free), total: formatBytes(u.total) }) : '',
    said,
  ]
    .filter(Boolean)
    .join(' · ');
  const step = u ? String(Math.round(u.pct / 5) * 5) : '';
  const inner = html`<span class="fm-side-name"><span class="fm-tree-label">${drive.name}</span>${
    u
      ? html`<span class="fm-side-bar fm-store-bar is-${u.level}" aria-hidden="true"><span class="fm-store-fill" data-pct="${step}"></span></span>`
      : ''
  }</span>${free ? html`<span class="fm-place-meta"><span class="fm-place-free is-${u?.level || 'ok'}">${free}</span>${said ? html`<span class="sr-only">${said}</span>` : ''}</span>` : ''}`;
  return { inner, title };
}

/** A system folder's inside after its icon: the name that says what it is, its folder name beside it. */
export function systemInner(place) {
  const hint = place.folder && place.folder !== place.name ? place.folder : '';
  return {
    inner: html`<span class="fm-tree-label">${place.name}</span>${hint ? html`<span class="fm-side-hint">${hint}</span>` : ''}`,
    title: hint ? `${place.name} · ${hint}` : place.name,
  };
}

/**
 * One foldable section: its heading is a button that folds it (aria-expanded), with an optional
 * small button beside it (Cloud's "+"). `here`: the folder on screen is inside it (shown on the
 * heading while it is folded).
 * @param {{ id: string, uid: string, title: string, body: any, folded: boolean, here?: boolean, add?: any }} o
 */
export function sectionHtml({ id, uid, title, body, folded, here = false, add = '' }) {
  const box = `fmsec-${uid}-${id}`;
  return html`<div class="fm-tree-group fm-side-sec fm-tree-${id}" data-side="${id}">
    <div class="fm-side-head">
      <button type="button" class="fm-side-toggle${here && folded ? ' has-here' : ''}" data-side-toggle="${id}" aria-expanded="${String(!folded)}" aria-controls="${box}"><span class="fm-tree-group-title">${title}</span><span class="fm-side-chev" aria-hidden="true">${raw(CHEVRON)}</span></button>${raw(String(add))}
    </div>
    <div class="fm-side-body" id="${box}"${raw(folded ? ' hidden' : '')}>${raw(String(body))}</div>
  </div>`;
}

/** The sections the person folded, from their saved choice (System until they open it). */
export function foldedSet(list) {
  return new Set((Array.isArray(list) ? list : FOLDED_AT_FIRST).filter((s) => SECTIONS.includes(s)));
}

/** At most this many folders of the tree are remembered open. */
export const TREE_OPEN_MAX = 60;

/** The remembered open folders after `path` was opened or closed (closing forgets the ones inside it too). */
export function rememberOpen(list, path, open) {
  const p = clean(path);
  const kept = (Array.isArray(list) ? list : []).filter((x) => x !== p && !(!open && x.startsWith(`${p}/`)));
  if (open) kept.push(p);
  return kept.slice(-TREE_OPEN_MAX);
}
