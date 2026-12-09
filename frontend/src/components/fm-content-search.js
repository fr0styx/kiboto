/**
 * Text inside files in Files' search (ADR 0020). The search's "Inside files: off · Turn on" row
 * (fm-search-panel.js, filesui-a; it was a "Names / Names and text inside" menu in the search box)
 * sets the choice. With text inside on, the server looks the words up in Kib's index too (no disk is read) and the
 * rows show where the words were found, marked. A bar above the results says when the folder
 * is not in the index, when Kib has read nothing yet, and when encrypted folders were left out;
 * an administrator who manages Kib adds the folder from there or from the right-click menu,
 * where the folder of everyone's home folders offers "Index everyone's home folder" (off until
 * turned on). Guests search names only, so they do not see the choice.
 */
import '../styles/fm-live-lazy.css';
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { hasScope } from '../route-access.js';
import { showToast } from '../toast.js';
import { escapeHtml } from '../utils.js';
import { currentUser } from './fm-view-prefs.js';
import { newStrip, paneStrip } from './fm-strip.js';

const KEY = 'kiboto_fm_match';

/** Whether the person may add folders to the text index (they manage Kib). */
export function mayManageIndex(user = currentUser()) {
  return Boolean(user) && hasScope(user.scopes || user.user?.scopes || [], 'ai:manage');
}

/** Guests search names only. */
export function isGuest(user = currentUser()) {
  const role = String((user && (user.role || user.role_id || user.user?.role)) || '').toLowerCase();
  return role === 'guest';
}

/** "names" or "content": the window's choice, else the one this browser remembers. */
export function searchMatch(fm) {
  if (isGuest()) return 'names';
  if (fm && (fm._match === 'names' || fm._match === 'content')) return fm._match;
  try {
    return localStorage.getItem(KEY) === 'content' ? 'content' : 'names';
  } catch {
    return 'names';
  }
}

/** The part of the search address for the choice. */
export function matchParam(fm) {
  return searchMatch(fm) === 'content' ? '&match=content' : '';
}

/**
 * Sets the window's choice ("names" or "content") and remembers it in this browser; the search's
 * "Inside files" row (fm-search-panel.js) calls it. It was a menu at the end of the search box.
 * @param {any} fm
 * @param {string} match
 */
export function setSearchMatch(fm, match) {
  fm._match = match === 'content' && !isGuest() ? 'content' : 'names';
  try {
    localStorage.setItem(KEY, fm._match);
  } catch {
    /* this window still keeps it */
  }
  return fm._match;
}

/** A result's snippet as HTML: the text escaped, the words found marked. */
export function snippetHtml(file) {
  const parts = Array.isArray(file?.snippet_parts) ? file.snippet_parts : null;
  if (!parts || !parts.length) return file?.snippet ? escapeHtml(file.snippet) : '';
  return parts.map((p) => (p && p.hit ? `<mark>${escapeHtml(p.text)}</mark>` : escapeHtml(p?.text || ''))).join('');
}

/** The cell part a row shows under a text hit (empty for others). */
export function snippetCell(file) {
  const inner = file && file.found_by === 'text' ? snippetHtml(file) : '';
  return inner ? `<span class="fm-row-snippet">${inner}</span>` : '';
}

function under(path, folder) {
  const p = String(path || '').replace(/\/+$/, '');
  const f = String(folder || '').replace(/\/+$/, '');
  return Boolean(f) && (p === f || p.startsWith(`${f}/`));
}

/** What the bar says for a search answer `res`; empty when there is nothing to say. */
export function barNotes(res) {
  const ti = res && res.match === 'content' ? res.text_index : null;
  if (!ti) return [];
  const notes = [];
  if (ti.remote)
    notes.push(
      t('fmcs.remote', 'Cloud folders and other servers are searched by name only, never for text inside files.')
    );
  else if (ti.state === 'none')
    notes.push(t('fmcs.no_index', "Kib hasn't read any files yet, so only names were searched."));
  else if (!ti.covered)
    notes.push(
      t('fmcs.not_covered', "Text inside files is searched in the folders Kib reads. This folder isn't one of them.")
    );
  if (ti.encrypted_skipped) notes.push(t('fmcs.encrypted', 'Encrypted folders are never searched for text.'));
  return notes;
}

/** Shows or hides the bar above the results for the answer `res`. */
export function contentBar(fm, res, user = currentUser()) {
  const found = paneStrip(fm, 'fm-cs-bar');
  const header = found.header;
  let bar = found.bar;
  const notes = barNotes(res);
  if (!notes.length) {
    if (bar) bar.hidden = true;
    return null;
  }
  if (!bar && header) bar = newStrip(header, 'fm-cs-bar');
  if (!bar) return null;
  const ti = res.text_index;
  const text = document.createElement('span');
  text.className = 'fm-cs-note';
  text.textContent = notes.join(' ');
  const actions = document.createElement('span');
  actions.className = 'fm-cs-actions';
  const here = fm.currentPath;
  if (mayManageIndex(user) && ti.state !== 'none' && !ti.covered && !ti.remote && here) {
    actions.append(
      button(t('fmcs.add_here', 'Add this folder'), () => addToIndex(here).then((ok) => ok && (bar.hidden = true)))
    );
    if (ti.homes && under(here, ti.homes) && !ti.index_all_homes) {
      actions.append(
        button(t('fmcs.homes_on', "Index everyone's home folder"), () =>
          setIndexAllHomes(true).then((ok) => ok && (bar.hidden = true))
        )
      );
    }
  }
  bar.replaceChildren(text, actions);
  bar.hidden = false;
  return bar;
}

function button(label, onClick) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'btn-pill-toggle is-small';
  b.textContent = label;
  b.addEventListener('click', onClick);
  return b;
}

/** Adds a folder to the text index; says what happens next. */
export async function addToIndex(path) {
  try {
    const res = await api.post('/api/fs/content-index', { path });
    showToast(
      res && res.queued
        ? t('fmcs.added_later', 'Added. Its disk is asleep, so Kib reads it when the disk is awake anyway.')
        : t('fmcs.added', 'Added. Text search finds its files once Kib has read them.'),
      'success'
    );
    return true;
  } catch (err) {
    showToast(t('fmcs.add_failed', "Couldn't add the folder: {error}", { error: err?.message || '?' }), 'error');
    return false;
  }
}

/** The administrator's option: Kib reads every person's home folder (each still finds only their own). */
export async function setIndexAllHomes(on) {
  try {
    await api.put('/api/fs/content-index/settings', { index_all_homes: Boolean(on) });
    showToast(
      on
        ? t('fmcs.homes_added', "Kib reads everyone's home folder now. Each person finds only their own files.")
        : t('fmcs.homes_removed', "Kib no longer reads everyone's home folder."),
      'success'
    );
    return true;
  } catch (err) {
    showToast(t('fmcs.homes_failed', "Couldn't change the setting: {error}", { error: err?.message || '?' }), 'error');
    return false;
  }
}

function menuRow(act, icon, label) {
  const box = document.createElement('div');
  box.innerHTML = html`<div class="fm-ctx-item" data-act="${act}" role="menuitem" tabindex="-1"><span aria-hidden="true">${icon}</span> ${label}</div>`;
  return /** @type {HTMLElement} */ (box.firstElementChild);
}

/**
 * The right-click menu of a folder, for someone who manages Kib: "Add to text search" where the
 * folder is not in the index, and on the folder of everyone's homes the option to index them all.
 * `cm` is the open menu (FmContextMenu); the row joins it once the server answered.
 */
export async function offerTextIndex(cm, path, user = currentUser()) {
  if (!path || !mayManageIndex(user)) return null;
  let state;
  try {
    state = await api.get(`/api/fs/content-index?path=${encodeURIComponent(path)}`);
  } catch {
    return null;
  }
  const menu = cm?.menuEl;
  if (!state || !state.can_add || state.encrypted || state.remote || !menu || menu.style.display === 'none')
    return null;
  if (menu.querySelector('[data-act^="text-index"]')) return null;
  const isHomes = String(path).replace(/\/+$/, '') === String(state.homes || '').replace(/\/+$/, '');
  let row;
  if (isHomes) {
    const on = Boolean(state.index_all_homes);
    row = menuRow(
      'text-index-homes',
      '🔎',
      on
        ? t('fmcs.homes_off', "Stop indexing everyone's home folder")
        : t('fmcs.homes_on', "Index everyone's home folder")
    );
    row.addEventListener('click', (ev) => {
      ev.stopPropagation();
      cm.hide();
      setIndexAllHomes(!on);
    });
  } else if (!state.covered) {
    row = menuRow('text-index-add', '🔎', t('fmcs.menu_add', 'Add to text search'));
    row.addEventListener('click', (ev) => {
      ev.stopPropagation();
      cm.hide();
      addToIndex(path);
    });
  } else return null;
  const before = menu.querySelector('[data-act="ask-kib"]');
  if (before) before.before(row);
  else menu.append(row);
  return row;
}
