/**
 * Files on a Calendar event (calcv-c, the CalendarEvent board): the files under the notes in the
 * editor, "Attach a file" and Kiboto's own file picker. The picker lists only the places Files opens
 * to the person (their own folder and the shared folders they may open) and their folders and files
 * as Files lists them; the event keeps where the file is, never a copy and never a share link. A file
 * the person may open shows its folders and opens in the file viewer (the server checks their rights
 * again); one they may not open shows its name only; one moved or deleted says so. A phone's link to a
 * file (#/calendar/f<id>) opens it here after signing in.
 */
import { t } from '../../i18n.js';
import { html } from '../../html.js';
import { api } from '../../api.js';
import { showToast } from '../../toast.js';
import { icon } from './cal-icons.js';

export const MAX_FILES = 10;

/** The picker: where it is and what it lists. `at` is the place (null: the list of places). */
export const pick = {
  open: false,
  /** @type {{name: string, path: string, home?: boolean} | null} */ at: null,
  path: '',
  /** @type {string[]} the folders below the place */ trail: [],
  /** @type {any[]} */ places: [],
  /** @type {any[]} */ entries: [],
  busy: false,
  note: '',
};

/** "Files › Household › Football": the file's folders as Files names them, at most four deep. */
export function whereWords(f) {
  const folders = [...(f.mine ? [t('fmhome.my_files', 'My files')] : []), ...(f.folders || [])];
  const shown = folders.length > 4 ? [folders[0], '…', ...folders.slice(-2)] : folders;
  return [t('fm.title', 'Files'), ...shown].join(' › ');
}

function fileRow(f, i, ro) {
  const off = ro
    ? ''
    : html`<button type="button" class="calx-ib is-tiny" data-calf="remove" data-i="${i}" aria-label="${t('calf.remove', 'Take {name} off this event', { name: f.name })}">${icon('x')}</button>`;
  if (f.can_open === false)
    return html`<li class="calf-file is-locked">${icon('clip')}<span class="calf-fn"><strong>${f.name}</strong><span class="calx-hint">${t('calf.cant_open', 'You can’t open this file')}</span></span>${off}</li>`;
  if (f.state === 'gone')
    return html`<li class="calf-file is-gone">${icon('clip')}<span class="calf-fn"><strong>${f.name}</strong><span class="calx-hint">${t('calf.gone', 'This file was moved or deleted')}</span></span>${off}</li>`;
  const sleep =
    f.state === 'asleep'
      ? html`<span class="calx-hint">${t('calf.asleep', 'On a sleeping drive: it wakes when you open the file')}</span>`
      : '';
  return html`<li class="calf-file"><button type="button" class="calf-open" data-calf="open" data-i="${i}">${icon('clip')}<span class="calf-fn"><span class="calf-line"><strong>${f.name}</strong><span class="calf-where">· ${whereWords(f)}</span></span>${sleep}</span></button>${off}</li>`;
}

/**
 * The files under the notes and "Attach a file": for someone who may only look, the files alone.
 * @param {any} f the editor's form
 * @param {boolean} ro
 * @param {boolean} shared the event is in a shared calendar (who sees what of a file is said)
 */
export function filesHtml(f, ro, shared = false) {
  const files = f.files || [];
  if (!files.length && ro) return '';
  const list = files.length
    ? html`<ul class="calf-files" role="list">${files.map((x, i) => fileRow(x, i, ro))}</ul>`
    : '';
  const add =
    ro || files.length >= MAX_FILES
      ? ''
      : html`<button type="button" class="calf-add" data-calf="pick">${icon('clip')}${t('calf.attach', 'Attach a file')}</button>`;
  const hint =
    shared && files.length && !ro
      ? html`<p class="calx-hint">${t('calf.shared_hint', 'People in this calendar who can’t open a file see its name only.')}</p>`
      : '';
  return html`${list}${add}${hint}`;
}

/* ---------- the picker ---------- */

function crumbs() {
  if (!pick.at) return t('fm.title', 'Files');
  return [t('fm.title', 'Files'), pick.at.name, ...pick.trail].join(' › ');
}

function pickRows() {
  if (pick.busy) return html`<p class="calx-empty">${t('photos.loading', 'Reading…')}</p>`;
  if (pick.note) return html`<p class="calx-empty">${pick.note}</p>`;
  if (!pick.at) {
    if (!pick.places.length)
      return html`<p class="calx-empty">${t('calf.no_places', 'There is no place here you can open.')}</p>`;
    return html`<ul class="calf-plist" role="list">${pick.places.map((p, i) => html`<li><button type="button" class="calf-row" data-calf="place" data-i="${i}">${icon(p.home ? 'home' : 'folder')}<span>${p.name}</span></button></li>`)}</ul>`;
  }
  if (!pick.entries.length) return html`<p class="calx-empty">${t('state.empty', 'Nothing here yet.')}</p>`;
  return html`<ul class="calf-plist" role="list">${pick.entries.map(
    (e, i) =>
      html`<li><button type="button" class="calf-row${e.is_dir ? '' : ' is-file'}" data-calf="${e.is_dir ? 'dir' : 'file'}" data-i="${i}">${icon(e.is_dir ? 'folder' : 'file')}<span>${e.name}</span></button></li>`
  )}</ul>`;
}

/** The picker over the editor, while it is open. */
export function pickerHtml() {
  if (!pick.open) return '';
  const back = pick.at
    ? html`<button type="button" class="calx-ib is-small" data-calf="up" aria-label="${t('fm.back', 'Back')}" data-i18n-aria-label="fm.back">${icon('back')}</button>`
    : '';
  return html`<div class="calf-pick" role="dialog" aria-modal="true" aria-labelledby="calf-pick-h" data-calf-picker>
    <div class="calf-phd">${back}<h3 id="calf-pick-h" class="calx-dtitle">${t('calf.attach', 'Attach a file')}</h3><button type="button" class="calx-ib calf-pclose" data-calf="pick-close" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn">${icon('x')}</button></div>
    <p class="calf-crumbs">${crumbs()}</p>
    <div class="calf-pbody">${pickRows()}</div>
    <p class="calx-hint calf-pnote">${t('calf.pick_note', 'Only the places you can open are here. The event keeps a link to the file, never a copy.')}</p>
  </div>`;
}

/** The places Files opens to the person: their own folder, then the shared folders they may open. */
async function loadPlaces() {
  const roots = await api.get('/api/fs/roots', { ttlMs: 15000 });
  const out = [];
  if (roots?.home?.path) out.push({ name: t('fmhome.my_files', 'My files'), path: roots.home.path, home: true });
  for (const sh of roots?.household || []) if (sh?.path) out.push({ name: sh.name, path: sh.path });
  return out;
}

async function loadFolder(path) {
  pick.path = path;
  pick.busy = true;
  pick.note = '';
  try {
    const res = await api.get(`/api/browse?path=${encodeURIComponent(path)}&sort=name&hidden=0&limit=1000`);
    pick.entries = (res?.dirs || []).filter((e) => e && e.name !== '..' && e.path);
  } catch (err) {
    pick.entries = [];
    pick.note = err?.message || t('calx.not_read', 'Calendar could not be read just now.');
  }
  pick.busy = false;
}

/** Opens the picker at the list of places. */
export async function startPick() {
  Object.assign(pick, { open: true, at: null, path: '', trail: [], entries: [], busy: true, note: '' });
  try {
    pick.places = await loadPlaces();
  } catch (err) {
    pick.places = [];
    pick.note = err?.message || t('calx.not_read', 'Calendar could not be read just now.');
  }
  pick.busy = false;
}

export function closePick() {
  pick.open = false;
  pick.entries = [];
}

/** A file chosen in the picker, added to the form (each file once, at most MAX_FILES). */
function choose(f, entry) {
  f.files = f.files || [];
  if (f.files.some((x) => x.path === entry.path)) return closePick();
  if (f.files.length >= MAX_FILES) {
    showToast(t('calf.too_many', 'At most 10 files on one event.'), 'error');
    return closePick();
  }
  const home = Boolean(pick.at?.home);
  f.files.push({
    path: entry.path,
    name: entry.name,
    folders: home ? [...pick.trail] : [pick.at?.name || '', ...pick.trail],
    mine: home,
    can_open: true,
    state: 'ok',
  });
  return closePick();
}

const REFUSED = {
  calendar_file_no_access: () => t('calf.cant_open', 'You can’t open this file'),
  calendar_file_gone: () => t('calf.gone', 'This file was moved or deleted'),
  calendar_bad_file: () => t('calf.not_file', 'That file can’t be attached.'),
  calendar_too_many_files: () => t('calf.too_many', 'At most 10 files on one event.'),
};

/** What the server refused about a file, in the reader's words; '' when it was something else. */
export function fileRefusal(err) {
  const known = REFUSED[err?.error || err?.body?.error];
  return known ? known() : '';
}

/** Opens a file in the file viewer: one on the event through the server (it checks the rights again). */
export async function openFile(f) {
  try {
    const res = f.id ? await api.get(`/api/calendar/files/${encodeURIComponent(f.id)}`) : f;
    /** @type {any} */ (window).openFilePreviewModal?.(res.path, res.name);
    return false;
  } catch (err) {
    if (err?.error === 'cancelled') return false;
    showToast(fileRefusal(err) || err?.message || t('calx.not_read', 'Calendar could not be read just now.'), 'error');
    const code = err?.error || err?.body?.error;
    if (code === 'calendar_file_gone') f.state = 'gone';
    else if (code === 'calendar_file_no_access') f.can_open = false;
    return Boolean(code === 'calendar_file_gone' || code === 'calendar_file_no_access');
  }
}

/** The file a phone's link names (#/calendar/f<id>), opened after signing in. */
export function openLinked(id) {
  return openFile({ id });
}

/**
 * A click on a files button in the editor; whether the editor must be drawn again.
 * @param {HTMLElement} b the [data-calf] button
 * @param {any} f the editor's form
 */
export async function onFilesClick(b, f) {
  const act = b.dataset.calf;
  const i = Number(b.dataset.i);
  if (act === 'pick') {
    await startPick();
    return true;
  }
  if (act === 'pick-close') {
    closePick();
    return true;
  }
  if (act === 'remove') {
    f.files = (f.files || []).filter((_x, n) => n !== i);
    return true;
  }
  if (act === 'open') return openFile((f.files || [])[i] || {});
  if (act === 'place' && pick.places[i]) {
    pick.at = pick.places[i];
    pick.trail = [];
    await loadFolder(pick.places[i].path);
    return true;
  }
  if (act === 'dir' && pick.entries[i]) {
    pick.trail.push(pick.entries[i].name);
    await loadFolder(pick.entries[i].path);
    return true;
  }
  if (act === 'file' && pick.entries[i]) {
    choose(f, pick.entries[i]);
    return true;
  }
  if (act === 'up') {
    if (!pick.trail.length) {
      pick.at = null;
      pick.entries = [];
      pick.note = '';
      return true;
    }
    pick.trail.pop();
    await loadFolder(pick.path.slice(0, pick.path.lastIndexOf('/')) || pick.at?.path || '');
    return true;
  }
  return false;
}
