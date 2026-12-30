/**
 * Machine: the keys that sign in over SSH as the administrator account (A9). Keys go on an account
 * of their own (kibadmin, no password, may use sudo), never on root's. Saving asks for the person's
 * password and, when their account has it, the code of their second sign-in step again: a key is a
 * shell on the machine.
 */
import { api } from '../../api.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { openCanvasDialog, closeCanvasDialog } from '../kb-dialog.js';
import { addLateIcons } from '../../icons/late-icons.js';

addLateIcons();

const ID = 'ssh-keys-overlay';

function close() {
  const overlay = /** @type {HTMLDialogElement | null} */ (document.getElementById(ID));
  if (!overlay) return;
  closeCanvasDialog(overlay);
  overlay.remove();
}

function field(labelText, input) {
  const label = document.createElement('label');
  label.className = 'oa-field';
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
  const dlg = document.createElement('dialog');
  dlg.id = ID;
  dlg.className = 'kb-sheet kb-sheet--side';
  dlg.dataset.sheet = 'side';
  dlg.setAttribute('aria-labelledby', 'ssh-keys-title');

  const head = document.createElement('header');
  head.className = 'kb-dialog-head kb-sheet-head';
  const icon = document.createElement('span');
  icon.className = 'kb-dialog-icon';
  icon.setAttribute('aria-hidden', 'true');
  icon.innerHTML = '<svg class="ic" aria-hidden="true"><use href="#i-key"/></svg>';
  const titles = document.createElement('div');
  titles.className = 'kb-dialog-titles';
  titles.append(
    Object.assign(document.createElement('h2'), {
      className: 'kb-dialog-title',
      id: 'ssh-keys-title',
      textContent: t('ssha.title', 'SSH keys for the administrator account'),
    })
  );
  const xBtn = Object.assign(document.createElement('button'), {
    type: 'button',
    className: 'kb-dialog-close',
    textContent: '×',
  });
  xBtn.setAttribute('data-dialog-close', '');
  xBtn.setAttribute('aria-label', t('common.close', 'Close'));
  head.append(icon, titles, xBtn);

  const body = document.createElement('div');
  body.className = 'kb-dialog-body kb-sheet-body';
  const why = Object.assign(document.createElement('p'), {
    className: 'kb-muted ssh-keys-why',
    textContent: t(
      'ssha.why',
      'Each key signs in as kibadmin, which may use sudo. Paste one public key per line (ssh-ed25519 …). The keys here replace the ones the account has; leave it empty to remove them all.'
    ),
  });
  const card = document.createElement('div');
  card.className = 'sth-card ssh-keys-card';
  const now = document.createElement('ul');
  now.className = 'ssh-keys-list';
  for (const line of keyLines(view)) now.append(Object.assign(document.createElement('li'), { textContent: line }));
  card.append(now);

  const keys = Object.assign(document.createElement('textarea'), {
    id: 'ssh-keys-text',
    className: 'oa-input oa-code',
    rows: 5,
    spellcheck: false,
  });
  keys.placeholder = t('ssha.placeholder', 'ssh-ed25519 AAAA… me@laptop');
  const pw = Object.assign(document.createElement('input'), {
    id: 'ssh-keys-password',
    className: 'oa-input',
    type: 'password',
    autocomplete: 'current-password',
  });
  const code = Object.assign(document.createElement('input'), {
    id: 'ssh-keys-code',
    className: 'oa-input',
    type: 'text',
    inputMode: 'numeric',
    autocomplete: 'one-time-code',
  });

  body.append(
    why,
    card,
    field(t('ssha.keys', 'Public keys'), keys),
    field(t('ssha.password', 'Your password'), pw),
    field(t('ssha.code', 'Code of your second sign-in step (if you use one)'), code)
  );

  const foot = document.createElement('footer');
  foot.className = 'kb-dialog-foot kb-sheet-foot';
  const cancel = Object.assign(document.createElement('button'), {
    type: 'button',
    className: 'btn-pill-toggle',
    textContent: t('common.cancel', 'Cancel'),
  });
  cancel.setAttribute('data-dialog-close', '');
  const save = Object.assign(document.createElement('button'), {
    type: 'button',
    id: 'ssh-keys-save',
    className: 'btn-pill-toggle is-primary',
    textContent: t('ssha.save', 'Save the keys'),
  });
  foot.append(cancel, save);

  dlg.append(head, body, foot);
  document.body.append(dlg);
  openCanvasDialog(dlg, { onClose: () => dlg.remove() });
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
  return dlg;
}
