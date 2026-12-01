/**
 * Machine: the keys that sign in over SSH as the administrator account (A9). Keys go on an account
 * of their own (kibadmin, no password, may use sudo), never on root's. Saving asks for the person's
 * password and, when their account has it, the code of their second sign-in step again: a key is a
 * shell on the machine.
 */
import { api } from '../../api.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { showNetDialog, hideNetDialog } from './net-dialog.js';

const ID = 'ssh-keys-overlay';

function close() {
  const overlay = document.getElementById(ID);
  if (!overlay) return;
  hideNetDialog(overlay);
  overlay.remove();
}

function field(labelText, input) {
  const label = document.createElement('label');
  label.className = 'cv-row-xs-strong';
  label.append(Object.assign(document.createElement('span'), { textContent: labelText }), input);
  return label;
}

/** One line per key the account has now. */
export function keyLines(view) {
  const keys = view?.keys || [];
  if (!keys.length) return [t('ssha.none', 'No keys yet: nobody signs in as the administrator account.')];
  return keys.map((k) => `${k.type} ${k.fingerprint}${k.comment ? ` (${k.comment})` : ''}`);
}

export async function openSshKeysDialog() {
  close();
  let view;
  try {
    view = await api.get('/api/system/machine/ssh-admin');
  } catch (e) {
    showToast(e instanceof Error ? e.message : String(e), 'error');
    return null;
  }
  const overlay = document.createElement('div');
  overlay.id = ID;
  overlay.className = 'smart-modal-backdrop';
  overlay.setAttribute('role', 'dialog');
  overlay.setAttribute('aria-modal', 'true');
  overlay.setAttribute('aria-labelledby', 'ssh-keys-title');
  const win = document.createElement('div');
  win.className = 'smart-modal-window';
  const head = document.createElement('div');
  head.className = 'smart-modal-header';
  head.append(
    Object.assign(document.createElement('span'), {
      className: 'smart-modal-title',
      id: 'ssh-keys-title',
      textContent: t('ssha.title', 'SSH keys for the administrator account'),
    })
  );
  const body = document.createElement('div');
  body.className = 'smart-modal-body';
  const why = Object.assign(document.createElement('p'), {
    className: 'fw-why',
    textContent: t(
      'ssha.why',
      'Each key signs in as kibadmin, which may use sudo. Paste one public key per line (ssh-ed25519 …). The keys here replace the ones the account has; leave it empty to remove them all.'
    ),
  });
  const now = document.createElement('ul');
  for (const line of keyLines(view)) now.append(Object.assign(document.createElement('li'), { textContent: line }));
  const keys = Object.assign(document.createElement('textarea'), { id: 'ssh-keys-text', rows: 5, spellcheck: false });
  keys.placeholder = t('ssha.placeholder', 'ssh-ed25519 AAAA… me@laptop');
  const pw = Object.assign(document.createElement('input'), {
    id: 'ssh-keys-password',
    type: 'password',
    autocomplete: 'current-password',
  });
  const code = Object.assign(document.createElement('input'), {
    id: 'ssh-keys-code',
    type: 'text',
    inputMode: 'numeric',
    autocomplete: 'one-time-code',
  });
  const row = document.createElement('div');
  row.className = 'ddns-actions';
  const cancel = Object.assign(document.createElement('button'), {
    type: 'button',
    className: 'btn-pill-toggle',
    textContent: t('common.cancel', 'Cancel'),
  });
  const save = Object.assign(document.createElement('button'), {
    type: 'button',
    id: 'ssh-keys-save',
    className: 'btn-pill-toggle active is-primary',
    textContent: t('ssha.save', 'Save the keys'),
  });
  row.append(cancel, save);
  body.append(
    why,
    now,
    field(t('ssha.keys', 'Public keys'), keys),
    field(t('ssha.password', 'Your password'), pw),
    field(t('ssha.code', 'Code of your second sign-in step (if you use one)'), code),
    row
  );
  win.append(head, body);
  overlay.append(win);
  document.body.append(overlay);
  showNetDialog(overlay, close);
  cancel.onclick = close;
  save.onclick = async () => {
    save.disabled = true;
    try {
      await api.put('/api/system/machine/ssh-admin', {
        keys: keys.value.split('\n').filter((line) => line.trim()),
        current_password: pw.value,
        mfa_code: code.value.trim(),
      });
      showToast(t('ssha.saved', 'The keys are saved. Sign in as kibadmin with one of them.'), 'success');
      close();
    } catch (e) {
      save.disabled = false;
      showToast(e instanceof Error ? e.message : String(e), 'error');
    }
  };
  return overlay;
}
