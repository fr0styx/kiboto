/**
 * Shared folders from other computers after settings came back on Kiboto OS (a restore from the
 * copy on the pools, a settings backup): Samba's accounts are not in the copy, so each person's
 * shares open again at their first sign-in on the web, and one with two-step sign-in or a passkey
 * makes a new shared folders password (backend/services/smb_after_move.py). The sign-in and the
 * Shared folders page say so.
 */
import { t } from '../i18n.js';
import { showToast } from '../toast.js';

/** What the reader must do, from `after_restore_me`: "sign_in", "own_password" or "". */
export function meText(note) {
  if (note === 'own_password')
    return t(
      'sar.me_own',
      'Make a new shared folders password in My account to use shared folders from other computers again.'
    );
  if (note === 'sign_in')
    return t('sar.me_sign_in', 'Sign in on the web once more to use shared folders from other computers again.');
  return '';
}

/** The Shared folders page's line: who waits (for those who manage people), and the reader's own step. */
export function pageText(status) {
  const waiting = (status && status.after_restore_waiting) || [];
  const parts = [];
  if (waiting.length)
    parts.push(
      t(
        'sar.waiting',
        'After the restore, these people can use shared folders from other computers once they sign in on the web: {names}.',
        { names: waiting.join(', ') }
      )
    );
  const me = meText(status && status.after_restore_me);
  if (me) parts.push(me);
  return parts.join(' ');
}

/** Puts the line above the shared folders (or takes it away), beside `container`. */
export function showOnPage(container, status) {
  const text = pageText(status);
  let line = document.getElementById('shares-after-restore');
  if (!text) {
    line?.remove();
    return false;
  }
  if (!line) {
    line = document.createElement('p');
    line.id = 'shares-after-restore';
    line.className = 'fw-status';
    line.setAttribute('role', 'status');
    container.before(line);
  }
  line.textContent = text;
  return true;
}

/** After a sign-in: the shares opened again with this password, or the step still to take. */
export function sayAtSignIn(note) {
  const text =
    note === 'back'
      ? t('sar.back', 'Your shared folders open from other computers again with this password.')
      : meText(note);
  if (!text) return false;
  showToast(text, note === 'back' ? 'success' : 'info');
  return true;
}
