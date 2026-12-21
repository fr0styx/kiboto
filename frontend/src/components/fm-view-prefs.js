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

/** The household's "Who may make links" (Files' Settings, filescv-c), as the server last said it. */
let _linkWho = 'adults';
let _askedRule = null;
const ADMIN_SCOPES = ['*', 'superadmin', 'storage:admin', 'shares:manage'];

/** Notes the household's rule for links (from GET /api/fs/settings). */
export function noteLinkRule(who) {
  if (['admins', 'adults', 'everyone'].includes(who)) _linkWho = who;
}

/** Asks the server for the household's rule for links once per page; Files calls it as a window opens. */
export function learnLinkRule() {
  _askedRule ||= api
    .get('/api/fs/settings')
    .then((s) => noteLinkRule(s?.links?.who))
    .catch(() => {
      _askedRule = null;
    });
  return _askedRule;
}

/**
 * Kids and guests make no links for outsiders (the server refuses them too); with the household's rule
 * "Administrators" only they do. True while the account isn't known.
 */
export function canMakeLinks(user = currentUser()) {
  if (['kid', 'guest'].includes(String(user?.role_id || user?.user?.role_id || ''))) return false;
  const scopes = user?.scopes || user?.user?.scopes;
  if (_linkWho !== 'admins' || !Array.isArray(scopes)) return true;
  return scopes.some((s) => ADMIN_SCOPES.includes(s));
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
 * (filesui-c); photo folders as a grid, name endings, dates, the picture size limit, folder sizes,
 * the warning before an ending changes and a drag onto another drive (filescv-c); the folder tree in
 * the sidebar (ftree-1); the sidebar's folded sections and the tree's folders the person opened
 * (fmside-1). Each starts as the server's default until chosen.
 */
export function filesChoices(person = personFilesView()) {
  const pick = (key, allowed, start) => (allowed.includes(person?.[key]) ? person[key] : start);
  return {
    one_click: person?.one_click === true,
    ask_bin: person?.ask_bin === true,
    start: person?.start === 'last' ? 'last' : 'home',
    reopen_tabs: person?.reopen_tabs !== false,
    thumbs: pick('thumbs', CHOICES.thumbs, 'awake'),
    conflict: pick('conflict', CHOICES.conflict, 'ask'),
    // filescv-c: Look, Pictures of files and Safety; photo folders as a grid and the ending warning
    // start on (as the board draws them), the rest as Files did before
    photo_grid: person?.photo_grid !== false,
    endings: person?.endings !== false,
    dates: pick('dates', CHOICES.dates, 'relative'),
    thumb_max_mb: pick('thumb_max_mb', THUMB_MAX_MB, 0),
    folder_sizes: pick('folder_sizes', CHOICES.folder_sizes, 'size'),
    warn_ending: person?.warn_ending !== false,
    drag_other: pick('drag_other', CHOICES.drag_other, 'copy'),
    // ftree-1: the folder tree in the sidebar, off until the person turns it on
    folder_tree: person?.folder_tree === true,
    // fmside-1: the sidebar's sections the person folded (System until they open it), the tree's open folders
    side_folded: Array.isArray(person?.side_folded)
      ? person.side_folded.filter((s) => SIDE_SECTIONS.includes(s))
      : ['system'],
    tree_open: Array.isArray(person?.tree_open) ? person.tree_open.filter(isFolderPath).slice(-60) : [],
  };
}

/** The sidebar's sections a person may fold (fmside-1), in their order. */
export const SIDE_SECTIONS = ['pinned', 'shared', 'views', 'drives', 'cloud', 'system'];

/** A folder's path as the account keeps it: absolute, with no ".." in it. */
function isFolderPath(p) {
  return typeof p === 'string' && p.startsWith('/') && p.length <= 1024 && !p.split('/').includes('..');
}

const CHOICES = {
  start: ['home', 'last'],
  thumbs: ['awake', 'always', 'never'],
  conflict: ['ask', 'keep_both', 'skip'],
  dates: ['relative', 'date'],
  folder_sizes: ['size', 'items', 'off'],
  drag_other: ['copy', 'move', 'ask'],
};
const SWITCHES = ['one_click', 'ask_bin', 'reopen_tabs', 'photo_grid', 'endings', 'warn_ending', 'folder_tree'];
/** "Skip files bigger than" in MB; 0 makes a picture of a file of any size. */
export const THUMB_MAX_MB = [0, 20, 100, 500];

/** Whether Files shows a picture of `file` (a photo or video): the person's choices, never for a file over their limit. */
export function wantsPicture(file, c = filesChoices()) {
  if (c.thumbs === 'never') return false;
  const size = Number(file?.size);
  return !c.thumb_max_mb || !Number.isFinite(size) || size <= c.thumb_max_mb * 1024 * 1024;
}

/** The ending of a name (".jpg"), or '' when it has none (a hidden file's dot is not an ending). */
export function endingOf(name) {
  const n = String(name || '');
  const dot = n.lastIndexOf('.');
  return dot > 0 && dot < n.length - 1 ? n.slice(dot).toLowerCase() : '';
}

/** A file's name as the lists show it: without its ending when the person hides endings (never in a rename). */
export function listName(file, c = filesChoices()) {
  const name = String(file?.name || '');
  if (c.endings || file?.is_dir) return name;
  const end = endingOf(name);
  return end ? name.slice(0, name.length - end.length) : name;
}

let _timer = null;

/** The choices `v` names, each as the server keeps it; the ones it leaves out stay as they are. */
function pickChoices(v) {
  const out = {};
  for (const key of SWITCHES) if (typeof v[key] === 'boolean') out[key] = v[key];
  for (const [key, allowed] of Object.entries(CHOICES)) if (allowed.includes(v[key])) out[key] = v[key];
  if (v.thumb_max_mb != null && THUMB_MAX_MB.includes(Number(v.thumb_max_mb)))
    out.thumb_max_mb = Number(v.thumb_max_mb);
  if (v.icon_size != null) out.icon_size = iconSize(v.icon_size);
  if (Array.isArray(v.side_folded)) out.side_folded = v.side_folded.filter((s) => SIDE_SECTIONS.includes(s));
  if (Array.isArray(v.tree_open)) out.tree_open = v.tree_open.filter(isFolderPath).slice(-60);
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
  // Any failure here (offline, signed out, the page closing) must not escape the timer: the choice
  // is already kept on this device and in the person's preferences above (13 Dec).
  _timer = setTimeout(() => {
    try {
      const sent = api.put('/api/auth/me/preferences', { files });
      if (sent && typeof sent.catch === 'function') sent.catch(() => {});
    } catch {
      /* nothing more to do: the choice is kept on this device and in the preferences above */
    }
  }, wait);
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
