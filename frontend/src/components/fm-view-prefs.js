/**
 * The File Explorer's view, sort and "Show hidden files" follow the person (SET-28 Files 4): kept in
 * their account's preferences, with this browser's copy as the fallback. On their first sign-in the
 * browser's old values win once and are saved to the account.
 */
import { api } from '../api.js';

/** The signed-in account (route-access.js keeps it here; importing session.js pulls in more than this needs). */
export function currentUser() {
  return /** @type {any} */ (globalThis).kibotoUser || null;
}

/** Kids and guests make no links for outsiders (the server refuses them too); true while the account isn't known. */
export function canMakeLinks(user = currentUser()) {
  return !['kid', 'guest'].includes(String(user?.role_id || user?.user?.role_id || ''));
}

const VIEWS = ['list', 'compact', 'icon', 'column'];
const SORTS = ['name', 'size', 'type', 'mtime'];

/** The person's saved File Explorer view, or null when they have none yet. */
export function personFilesView(user = currentUser()) {
  const prefs = (user && (user.preferences || user.user?.preferences)) || {};
  return prefs.files && typeof prefs.files === 'object' ? prefs.files : null;
}

function readLocal() {
  try {
    return {
      view: localStorage.getItem('kiboto_fm_view_mode') || 'list',
      sort: localStorage.getItem('kiboto_fm_sort') || 'name',
      sort_dir: localStorage.getItem('kiboto_fm_sort_dir') || 'asc',
      hidden: localStorage.getItem('kiboto_fm_hidden') === '1',
    };
  } catch {
    return {};
  }
}

export const ICON_SIZE = { min: 72, max: 200, start: 110 };

/** An icon size the server keeps (72 to 200 pixels), or the starting one. */
export function iconSize(v) {
  const n = Math.round(Number(v));
  return Number.isFinite(n) && n >= ICON_SIZE.min && n <= ICON_SIZE.max ? n : ICON_SIZE.start;
}

/** What a new window starts with; `seed` when the account has nothing yet (save the browser's once). */
export function startingView(person = personFilesView(), local = readLocal()) {
  const src = person || local || {};
  return {
    view: VIEWS.includes(src.view) ? src.view : 'list',
    sort: SORTS.includes(src.sort) ? src.sort : 'name',
    sort_dir: src.sort_dir === 'desc' ? 'desc' : 'asc',
    hidden: Boolean(src.hidden),
    icon_size: iconSize(src.icon_size),
    seed: !person,
  };
}

/**
 * The person's own choices that are not part of a window's view (Files' Settings › For me): one
 * click opens (a mouse; touch always opens on a tap), asking before the bin (filesui-b); where a new
 * window starts, whether its tabs come back, pictures of files and the answer to a taken name
 * (filesui-c). Each starts as the server's default until chosen.
 */
export function filesChoices(person = personFilesView()) {
  return {
    one_click: person?.one_click === true,
    ask_bin: person?.ask_bin === true,
    start: person?.start === 'last' ? 'last' : 'home',
    reopen_tabs: person?.reopen_tabs !== false,
    thumbs: person?.thumbs === 'never' ? 'never' : 'awake',
    conflict: ['keep_both', 'skip'].includes(person?.conflict) ? person.conflict : 'ask',
  };
}

const CHOICES = {
  start: ['home', 'last'],
  thumbs: ['awake', 'never'],
  conflict: ['ask', 'keep_both', 'skip'],
};

let _timer = null;

/** The choices `v` names, each as the server keeps it; the ones it leaves out stay as they are. */
function pickChoices(v) {
  const out = {};
  if (typeof v.one_click === 'boolean') out.one_click = v.one_click;
  if (typeof v.ask_bin === 'boolean') out.ask_bin = v.ask_bin;
  if (typeof v.reopen_tabs === 'boolean') out.reopen_tabs = v.reopen_tabs;
  for (const [key, allowed] of Object.entries(CHOICES)) if (allowed.includes(v[key])) out[key] = v[key];
  if (v.icon_size != null) out.icon_size = iconSize(v.icon_size);
  return out;
}

/** Saves the view in this browser at once and in the account a moment later. */
export function saveFilesView(v, wait = 600) {
  const kept = { ...filesChoices(), icon_size: iconSize(personFilesView()?.icon_size), ...pickChoices(v) };
  const files = { view: v.view, sort: v.sort, sort_dir: v.sort_dir, hidden: Boolean(v.hidden), ...kept };
  try {
    localStorage.setItem('kiboto_fm_view_mode', files.view);
    localStorage.setItem('kiboto_fm_sort', files.sort);
    localStorage.setItem('kiboto_fm_sort_dir', files.sort_dir);
    localStorage.setItem('kiboto_fm_hidden', files.hidden ? '1' : '0');
  } catch {
    /* a private window: the account still keeps it */
  }
  const user = currentUser();
  if (!user) return null;
  const holder = user.preferences ? user : user.user && user.user.preferences ? user.user : user;
  holder.preferences = { ...(holder.preferences || {}), files };
  clearTimeout(_timer);
  _timer = setTimeout(() => api.put('/api/auth/me/preferences', { files }).catch(() => {}), wait);
  return files;
}

/** The entries to list: hidden files (a name starting with a dot) only when asked for, and never a
 *  ".." row (filesui-b): the breadcrumbs, Back and Alt+Up go to the folder above. */
export function visibleEntries(entries, showHidden) {
  const all = (entries || []).filter((f) => f.name !== '..');
  if (showHidden) return { list: all, hidden: 0 };
  const list = all.filter((f) => !String(f.name || '').startsWith('.'));
  return { list, hidden: all.length - list.length };
}
