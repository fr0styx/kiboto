// Settings › Updates: "Keep Kiboto's start page in browsers" (later-sw), for administrators, off unless
// turned on. On: each browser keeps the start page and its files, so Kiboto opens at once and says
// plainly when it can't be reached; a new version still takes over at the next load. Off: every browser
// drops its copy at its next visit (the kill switch). One browser can also go without: open Kiboto with
// ?nosw. Its words are a part of their own (frontend/scripts/locale-parts.mjs "startkeep").
import { api } from '../api.js';
import { t, loadTexts } from '../i18n.js';
import { showToast } from '../toast.js';
import { escapeHtml } from '../utils.js';
import '../styles/start-keep.css';

await loadTexts('startkeep');

const esc = (s) => escapeHtml(String(s ?? ''));

/** The row's note: what on and off do. */
export function keepNote(on) {
  return on
    ? t(
        'skp.note_on',
        'On: browsers open Kiboto at once from the copy they keep, and show a clear page when Kiboto can’t be reached. A new version takes over at the next load.'
      )
    : t(
        'skp.note_off',
        'Off: browsers load the start page from Kiboto each time. Turning it off makes every browser drop its copy at its next visit.'
      );
}

export function rowHtml(on) {
  return `<div class="upd-daily stk-row">
      <span class="upd-daily-text">
        <label class="upd-daily-name" for="start-keep-toggle">${esc(t('skp.switch', 'Keep Kiboto’s start page in browsers'))}</label>
        <span class="ab-xs-muted" id="start-keep-note">${esc(keepNote(on))}</span>
        <span class="ab-xs-muted">${esc(t('skp.nosw', 'Only the start page and its files are kept, never your files or answers, and they go at sign-out. To open one browser without it, add ?nosw to Kiboto’s address.'))}</span>
      </span>
      <input type="checkbox" class="sth-switch" role="switch" id="start-keep-toggle" aria-describedby="start-keep-note"${on ? ' checked' : ''}>
    </div>`;
}

/**
 * Draws the switch in its place on the Updates page; hidden for anyone the server does not show it to.
 * @returns {Promise<boolean | null>} whether it is on, null when it is not shown
 */
export async function renderStartKeep(mount = document.getElementById('start-keep-row')) {
  if (!mount) return null;
  let on;
  try {
    on = Boolean((await api.get('/api/system/start-page'))?.keep);
  } catch {
    mount.hidden = true; // an older server, or no right to see it
    return null;
  }
  mount.innerHTML = rowHtml(on);
  mount.hidden = false;
  const box = /** @type {HTMLInputElement} */ (mount.querySelector('#start-keep-toggle'));
  box.addEventListener('change', async () => {
    const want = box.checked;
    box.disabled = true;
    try {
      const res = await api.put('/api/system/start-page', { keep: want });
      box.checked = Boolean(res?.keep);
      const note = mount.querySelector('#start-keep-note');
      if (note) note.textContent = keepNote(box.checked);
    } catch (err) {
      box.checked = !want;
      showToast(
        t('skp.not_saved', 'The start page setting was not saved: {why}', { why: err?.message || '' }),
        'error'
      );
    } finally {
      box.disabled = false;
    }
  });
  return on;
}
