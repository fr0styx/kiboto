/**
 * The "Recent" place of the File Explorer's sidebar (FM phase 2): the person's own files, newest
 * first, that they opened, uploaded, changed, moved or made (GET /api/fs/recent; the server checks
 * each against what they may open now and touches no disk). The list shows them like search
 * results: where each lives and what was done with it, when.
 */
import { t } from '../i18n.js';

/** What was done, in words. */
export function actionWord(action) {
  const words = {
    opened: t('fmrec.opened', 'Opened'),
    uploaded: t('fmrec.uploaded', 'Uploaded'),
    changed: t('fmrec.changed', 'Changed'),
    moved: t('fmrec.moved', 'Moved'),
    created: t('fmrec.created', 'Made'),
  };
  return words[action] || '';
}

/** The server's items as rows of the list. `is_dir` is said only where the server knows it. */
export function recentEntries(items) {
  return (Array.isArray(items) ? items : [])
    .filter((it) => it && typeof it.path === 'string')
    .map((it) => ({
      name: it.name || it.path.split('/').pop() || it.path,
      path: it.path,
      is_dir: it.is_dir === true,
      size: null,
      mtime: Number(it.ts) || 0,
      _found: true,
      _recent: String(it.action || ''),
      _dirKnown: typeof it.is_dir === 'boolean',
      secs: Number(it.secs) > 0 ? Number(it.secs) : 0, // a video's length, where the server knew it
      can_write: typeof it.can_write === 'boolean' ? it.can_write : null,
    }));
}

/** The person's recent files as rows. */
export async function loadRecent(apiGet, opts = {}, limit = 100) {
  const res = await apiGet(`/api/fs/recent?limit=${limit}`, opts);
  return recentEntries(res?.items);
}

/**
 * The line above the list while it shows Recent, with a way back to the folder; `null` removes it.
 * @param {any} win
 * @param {(() => void) | null} onBack
 */
export function placeNote(win, onBack) {
  const main = win.viewport?.closest('.fm-main-pane');
  if (!main) return null;
  main.querySelector(':scope > .fm-place-note')?.remove();
  if (!onBack) return null;
  const note = document.createElement('div');
  note.className = 'fm-place-note';
  note.setAttribute('role', 'status');
  const text = document.createElement('span');
  text.textContent = t('fmrec.note', 'Recent: files you opened, uploaded or changed, newest first.');
  const back = document.createElement('button');
  back.type = 'button';
  back.className = 'btn-pill-toggle is-small';
  const name =
    String(win.currentPath || '')
      .split('/')
      .filter(Boolean)
      .pop() || '/';
  back.textContent = t('fm.back_to', 'Back to {name}', { name });
  back.addEventListener('click', () => onBack());
  note.append(text, back);
  main.prepend(note);
  return note;
}
