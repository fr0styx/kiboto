/**
 * Files' places by name (filesui-a): the person's own folder is "My files", a shared folder is its
 * share's name, the main pool is "Shared folders", a pool or a cloud folder its own name. The sidebar,
 * the Home page and the breadcrumbs say these names; a path such as /mnt/user is never shown as the
 * place. The places come from /api/fs/roots, which tells free space from the last reading and whether
 * a drive sleeps without waking it.
 */
import { t } from '../i18n.js';
import { escapeHtml } from '../utils.js';
import { formatBytes } from '../format.js';

/** The Home page's place in a window's history (never a folder on the server). */
export const FM_HOME = 'kiboto:home';
/** Files › Shared by me (filescv-d): a page of its own in the history, like Home. */
export const FM_SHARED = 'kiboto:shared';

/** @type {any} the last /fs/roots answer */
let roots = null;

/** Keeps the places the server listed (the sidebar reads /fs/roots and hands them here). */
export function setPlaces(data) {
  roots = data && typeof data === 'object' ? data : null;
}

/** The last /fs/roots answer, or null before the first. */
export function getPlaces() {
  return roots;
}

/**
 * The places with a name of their own, the longest path first so the most precise one wins.
 * @returns {Array<{ path: string, name: string, kind: string, place: any }>}
 */
export function namedPlaces() {
  return placesFrom(roots);
}

/**
 * The named places of one /fs/roots answer (Activity names where a file is with them, as Files does).
 * @param {any} roots
 * @returns {Array<{ path: string, name: string, kind: string, place: any }>}
 */
export function placesFrom(roots) {
  if (!roots || typeof roots !== 'object') return [];
  /** @type {Array<{ path: string, name: string, kind: string, place: any }>} */
  const out = [];
  const add = (place, name, kind) => {
    const path = String(place?.path || '').replace(/\/+$/, '');
    if (path) out.push({ path, name, kind, place });
  };
  if (roots.home) add(roots.home, t('fmhome.my_files', 'My files'), 'home');
  for (const s of roots.shared || []) add(s, String(s.name), 'share');
  for (const p of roots.pools || []) add(p, String(p.name), 'pool');
  for (const r of roots.remotes || []) add(r, String(r.name), 'remote');
  if (roots.array) add(roots.array, t('fm.place_shares', 'Shared folders'), 'array');
  return out.sort((a, b) => b.path.length - a.path.length);
}

/**
 * The folder that holds everyone's own folder ("/mnt/user/homes"), or '' when this server keeps
 * them elsewhere. Files calls it "People's folders" rather than by its folder name.
 */
export function homesDir() {
  const home = String(roots?.home?.path || '').replace(/\/+$/, '');
  const dir = home.slice(0, home.lastIndexOf('/'));
  return dir.endsWith('/homes') ? dir : '';
}

/** The named place `path` is in (itself or a folder inside it), or null. */
export function placeOf(path) {
  const p = String(path || '');
  return namedPlaces().find((n) => p === n.path || p.startsWith(`${n.path}/`)) || null;
}

/**
 * Whether the drive `path` is on sleeps, as the server last said without waking it: a household
 * folder's own mark first (it may sit on a pool of its own), else the named place's.
 */
export function asleepAt(path) {
  const p = String(path || '');
  const own = (roots?.household || []).find((h) => p === h.path || p.startsWith(`${h.path}/`));
  return Boolean(own ? own.asleep : placeOf(p)?.place?.asleep);
}

/** "1.2 TB free" from a place's last reading, or '' when it was never read. */
export function freeText(place) {
  const s = place?.space;
  if (!s || typeof s.free !== 'number') return '';
  return t('fmhome.free', '{size} free', { size: formatBytes(s.free) });
}

/** A small "asleep" mark for a place whose drive sleeps (told without waking it), or ''. */
export function asleepMark(place) {
  if (!place?.asleep) return '';
  const said = t('fmhome.asleep_hint', 'Its drive is asleep: opening it wakes the drive');
  return `<span class="fm-place-asleep" title="${escapeHtml(said)}">${escapeHtml(t('fmhome.asleep', 'Asleep'))}</span>`;
}

/** The free space and asleep mark under a place's name in the sidebar, or ''. */
export function placeMeta(place) {
  const free = freeText(place);
  const mark = asleepMark(place);
  if (!free && !mark) return '';
  return `<span class="fm-place-meta">${free ? `<span class="fm-place-free">${escapeHtml(free)}</span>` : ''}${mark}</span>`;
}
