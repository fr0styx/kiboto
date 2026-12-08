/**
 * Replication: one copy from the replica brought back to this machine (B11). It comes back as a new
 * folder beside the original, never over it, and the replica keeps all its copies. Bringing a copy
 * back could only be done by hand before.
 */
import { api } from '../../api.js';
import { postWithOwnPassword } from '../admin-password.js';
import { formatDateTime } from '../../format.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { showNetDialog, hideNetDialog } from './net-dialog.js';

const ID = 'repl-back-overlay';

/** "kiboto-repl-<id>-20261201-130000" → "1 Dec 2026, 13:00" where the name holds a time. */
export function copyLabel(name) {
  const m = /(\d{4})(\d{2})(\d{2})-?(\d{2})(\d{2})(\d{2})?$/.exec(String(name || ''));
  if (!m) return String(name || '');
  const when = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]));
  return Number.isNaN(when.getTime()) ? String(name) : formatDateTime(when);
}

function close() {
  const overlay = document.getElementById(ID);
  if (!overlay) return;
  hideNetDialog(overlay);
  overlay.remove();
}

/** Opens the dialog for job `id` named `name`. */
export async function openBringBack(id, name) {
  close();
  const overlay = document.createElement('div');
  overlay.id = ID;
  overlay.className = 'smart-modal-backdrop';
  overlay.setAttribute('role', 'dialog');
  overlay.setAttribute('aria-modal', 'true');
  overlay.setAttribute('aria-labelledby', 'repl-back-title');
  const win = document.createElement('div');
  win.className = 'smart-modal-window';
  const head = document.createElement('div');
  head.className = 'smart-modal-header';
  const title = Object.assign(document.createElement('span'), {
    className: 'smart-modal-title',
    id: 'repl-back-title',
    textContent: t('repl.back_title', 'Bring back a copy of {name}', { name }),
  });
  head.append(title);
  const body = document.createElement('div');
  body.className = 'smart-modal-body';
  const why = Object.assign(document.createElement('p'), {
    className: 'fw-why',
    textContent: t(
      'repl.back_why',
      'The copy comes back as a new folder beside the original. The original and the copies on the replica are not changed.'
    ),
  });
  const pick = document.createElement('select');
  pick.id = 'repl-back-pick';
  pick.setAttribute('aria-label', t('repl.back_pick', 'Copy to bring back'));
  pick.disabled = true;
  pick.append(new Option(t('repl.back_loading', 'Reading the replica…'), ''));
  const row = document.createElement('div');
  row.className = 'ddns-actions';
  const cancel = Object.assign(document.createElement('button'), {
    type: 'button',
    className: 'btn-pill-toggle',
    textContent: t('common.cancel', 'Cancel'),
  });
  const go = Object.assign(document.createElement('button'), {
    type: 'button',
    id: 'repl-back-go',
    className: 'btn-pill-toggle active is-primary',
    textContent: t('repl.back_go', 'Bring back'),
    disabled: true,
  });
  row.append(cancel, go);
  body.append(why, pick, row);
  win.append(head, body);
  overlay.append(win);
  document.body.append(overlay);
  showNetDialog(overlay, close);
  cancel.onclick = close;

  let found;
  try {
    found = (await api.get(`/api/storage/replication/jobs/${encodeURIComponent(id)}/copies`))?.copies || [];
  } catch (e) {
    pick.replaceChildren(new Option(t('repl.back_unread', "The replica couldn't be read."), ''));
    showToast(e instanceof Error ? e.message : String(e), 'error');
    return overlay;
  }
  if (!found.length) {
    pick.replaceChildren(new Option(t('repl.back_none', 'The replica has no copies of this job yet.'), ''));
    return overlay;
  }
  pick.replaceChildren(...found.map((n) => new Option(copyLabel(n), n)));
  pick.disabled = false;
  go.disabled = false;
  go.onclick = async () => {
    go.disabled = true;
    try {
      // the first copy from another machine asks for your password: the root service then keeps a record of it
      const res = await postWithOwnPassword(`/api/storage/replication/jobs/${encodeURIComponent(id)}/bring-back`, {
        snapshot: pick.value,
      });
      if (!res) {
        go.disabled = false; // the password was not given: nothing started
        return;
      }
      showToast(
        t('repl.back_started', 'Bringing the copy back. The Jobs centre follows it; it lands beside the original.'),
        'success'
      );
      close();
    } catch (e) {
      go.disabled = false;
      showToast(e instanceof Error ? e.message : String(e), 'error');
    }
  };
  return overlay;
}
