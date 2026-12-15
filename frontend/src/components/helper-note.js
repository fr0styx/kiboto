// A helper's own note (mkt-g): at the top of the desktop, until when their sign-in works and what
// they may do. It counts down by the minute; the server ends the session itself at the end time.
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { formatDateTime } from '../format.js';
import { timeLeft } from './helper-time.js';
import '../styles/helper-note-lazy.css';

const ID = 'helper-note';
let timer = 0;

/** The note's words for an end time. */
export function noteHtml(endsAt, now = Date.now() / 1000) {
  const left = Number(endsAt || 0) - now;
  const line =
    left > 0
      ? t('hlp.note_until', 'You are signed in as a helper for {time} more, until {date}.', {
          time: timeLeft(left),
          date: formatDateTime(Number(endsAt) * 1000),
        })
      : t('hlp.note_over', 'Your time as a helper is over. An administrator can give you more.');
  return `<span class="helper-note-text">${escapeHtml(line)}</span>
    <span class="helper-note-sub">${escapeHtml(t('hlp.note_may', 'You can look around, change settings and restart apps.'))}</span>
    <button type="button" class="helper-note-close" data-helper-note-close data-i18n-aria-label="hlp.note_hide" aria-label="${escapeHtml(t('hlp.note_hide', 'Hide this note'))}">×</button>`;
}

/** Shows the note for the signed-in helper (their end time from /api/auth/me). */
export async function showHelperNote(doc = document) {
  const me = await api.get('/api/auth/me').catch(() => null);
  if (!me || me.role_id !== 'helper') return null;
  doc.getElementById(ID)?.remove();
  const note = Object.assign(doc.createElement('div'), { id: ID, className: 'helper-note' });
  note.setAttribute('role', 'status');
  const draw = () => {
    note.innerHTML = noteHtml(me.helper_ends);
    note.querySelector('[data-helper-note-close]')?.addEventListener('click', () => {
      clearInterval(timer);
      note.remove();
    });
  };
  draw();
  doc.body.append(note);
  clearInterval(timer);
  timer = /** @type {any} */ (setInterval(draw, 60_000));
  return note;
}
