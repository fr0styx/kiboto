/**
 * E11: SFTP's port and the ways to sign in, folded in the SFTP dialog (GET/POST /api/sftp/config).
 * Made here, not in the page's first HTML. Passwords, keys or both: at least one stays on.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';

function el(tag, props = {}, kids = []) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids);
  return node;
}

function check(id, label) {
  const input = el('input', { type: 'checkbox', id });
  return {
    input,
    row: el('label', { className: 'sftp-set-check', htmlFor: id }, [input, el('span', { textContent: label })]),
  };
}

/** The line under the status: the real port, not the 2222 the page was written with. */
export function portLine(port) {
  return t('sftp.port_line', 'Port {port} · each account sees only its own folders', { port });
}

/** Adds the "Port and sign-in" fold after the status row of the SFTP dialog, once; `onSaved` refreshes it. */
export function installSftpSettings(modal, onSaved) {
  const body = modal && modal.querySelector('.smart-modal-body');
  if (!body || body.querySelector('.sftp-settings')) return null;
  const port = el('input', {
    type: 'number',
    id: 'sftp-set-port',
    min: '1024',
    max: '65535',
    step: '1',
    className: 'tz-select-input',
  });
  const pw = check('sftp-set-password', t('sftp.sign_in_password', 'Sign in with a password'));
  const bySsh = check('sftp-set-key', t('sftp.sign_in_key', 'Sign in with a key'));
  const error = el('p', { className: 'fw-error', hidden: true });
  error.setAttribute('role', 'alert');
  const save = el('button', {
    type: 'submit',
    className: 'btn-pill-toggle',
    textContent: t('sftp.save_settings', 'Save'),
  });
  const form = el('form', { className: 'sftp-set-form' }, [
    el('label', { className: 'sftp-set-port', htmlFor: 'sftp-set-port' }, [
      el('span', { textContent: t('sftp.port', 'Port') }),
      port,
    ]),
    pw.row,
    bySsh.row,
    el('p', {
      className: 'sftp-xs-muted',
      textContent: t(
        'sftp.sign_in_hint',
        'Kiboto accounts sign in with their password. With passwords off, only SFTP accounts that have a key can sign in.'
      ),
    }),
    error,
    el('div', { className: 'sftp-set-actions' }, [save]),
  ]);
  const fold = el('details', { className: 'sftp-settings' }, [
    el('summary', { textContent: t('sftp.settings', 'Port and sign-in') }),
    form,
  ]);
  const anchor = body.querySelector('.sftp-row-box');
  if (anchor) anchor.after(fold);
  else body.prepend(fold);

  const load = async () => {
    try {
      const cfg = await api.get('/api/sftp/config');
      port.value = String(cfg.port ?? 2222);
      pw.input.checked = cfg.allow_password_auth !== false;
      bySsh.input.checked = cfg.allow_pubkey_auth !== false;
    } catch {
      error.textContent = t('sftp.settings_failed', "Couldn't read the SFTP settings.");
      error.hidden = false;
    }
  };
  fold.addEventListener('toggle', () => {
    if (fold.open) load();
  });

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    error.hidden = true;
    if (!pw.input.checked && !bySsh.input.checked) {
      error.textContent = t('sftp.keep_one_way', 'Keep passwords or keys on: with both off, nobody could sign in.');
      error.hidden = false;
      return;
    }
    const n = Number(port.value);
    if (!Number.isInteger(n) || n < 1024 || n > 65535) {
      error.textContent = t('sftp.port_range', 'Choose a port from 1024 to 65535.');
      error.hidden = false;
      return;
    }
    save.disabled = true;
    try {
      const res = await api.post('/api/sftp/config', {
        port: n,
        allow_password_auth: pw.input.checked,
        allow_pubkey_auth: bySsh.input.checked,
      });
      showToast(
        res && res.restarted
          ? t('sftp.saved_restarted', 'Saved. SFTP started again on port {port}.', { port: n })
          : t('sftp.saved', 'SFTP settings saved.'),
        'success'
      );
      if (onSaved) await onSaved();
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
    } finally {
      save.disabled = false;
    }
  });
  return fold;
}
