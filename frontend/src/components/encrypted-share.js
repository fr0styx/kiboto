/**
 * Shared folders encrypted as a whole: the line on a share card that says whether one is locked,
 * with its Unlock, Lock and password buttons, and the dialogs they open; the recovery key shown
 * once after one is made. The routes are /api/storage/shares/<name>/{unlock,lock,encryption-password},
 * whichever engine encrypts the folder (ZFS's own on a ZFS pool, gocryptfs elsewhere); a folder on
 * ZFS can also get a new recovery key (/recovery-key).
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';

const REASONS = {
  update: () => t('encshare.when_update', 'after an update'),
  restart: () => t('encshare.when_restart', 'after a restart'),
};

/** Why NFS is off for an encrypted shared folder, for the protocol tag's title. */
export function noNfsWhy() {
  return t('encshare.no_nfs', 'An encrypted folder on this pool is shared over SMB only.');
}

/** The card's line for an encrypted shared folder ('' for any other share). */
export function encryptedShareRow(s) {
  const enc = s?.encryption;
  if (!enc) return '';
  const open = !!enc.unlocked;
  const state = open ? t('encshare.state_open', 'Unlocked') : t('encshare.state_locked', 'Locked');
  const why = !open && REASONS[enc.reason] ? REASONS[enc.reason]() : '';
  const act = open
    ? html`<button type="button" class="btn-share-enc btn-pill-toggle is-small" data-enc="lock">
        ${t('encshare.lock', 'Lock')}
      </button>`
    : html`<button type="button" class="btn-share-enc btn-pill-toggle is-small share-enc-unlock" data-enc="unlock">
        ${t('encshare.unlock', 'Unlock')}
      </button>`;
  // the SettingsFolders board: a calm box (the amber is the lock's alone), its state, then what to do
  return html`<div class="share-enc ${open ? 'is-open' : 'is-locked'}" role="status" data-share-name="${s.name}">
    <p class="share-enc-head">
      <span class="share-enc-ic" aria-hidden="true">${open ? '🔓' : '🔒'}</span><strong>${state}</strong>${
        why ? html` <span class="share-enc-when">· ${why}</span>` : ''
      }
    </p>
    <p class="share-enc-note">
      ${open ? '' : html`${t('encshare.unlock_again', 'Unlock it to use it again.')} `}${
        enc.engine === 'zfs'
          ? t(
              'encshare.card_note_zfs',
              'Encrypted by ZFS: snapshots, NFS and copies to another server keep working; the copies stay encrypted.'
            )
          : t('encshare.card_note', 'Encrypted: shared over SMB only, with no snapshots.')
      }
    </p>
    <div class="share-enc-acts">
      ${act}
      <button type="button" class="btn-share-enc btn-pill-toggle is-small" data-enc="password">
        ${t('ef.pw_change', 'Change password')}
      </button>
      <button type="button" class="btn-share-enc btn-pill-toggle is-small" data-enc="people">
        ${t('encshare.who', 'Who may open it')}
      </button>
      ${
        enc.recovery
          ? html`<button type="button" class="btn-share-enc btn-pill-toggle is-small" data-enc="recovery">
            ${t('encshare.rk_new', 'New recovery key')}
          </button>`
          : ''
      }
      ${
        enc.manage && enc.seal_offered
          ? html`<button
              type="button"
              class="btn-share-enc btn-pill-toggle is-small"
              data-enc="start"
              data-enc-on="${enc.open_at_start ? '1' : ''}"
              aria-pressed="${enc.open_at_start ? 'true' : 'false'}"
            >
              ${t('encshare.start_btn', 'Open at start')}
            </button>`
          : ''
      }
    </div>
  </div>`;
}

/** The card's line again, after a refresh found the folder locked or open. */
export function refreshEncryptedRow(card, s) {
  const was = card.querySelector('.share-enc');
  const now = encryptedShareRow(s);
  if (was && now) was.outerHTML = String(now);
}

function showDialog(dlg) {
  document.body.appendChild(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
}

function closeDialog(dlg) {
  if (typeof dlg.close === 'function' && dlg.open) dlg.close();
  dlg.remove();
}

const base = (name) => `/api/storage/shares/${encodeURIComponent(name)}`;

/** A dialog with password fields; `send` gets the fields' values and may throw. */
function secretDialog(id, title, intro, fields, okText, send, done) {
  document.getElementById(id)?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = id;
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', `${id}-title`);
  dlg.innerHTML = html`<h2 id="${id}-title" class="drive-guide-title">${title}</h2>
    <p class="dr-intro">${intro}</p>
    <form>
      ${fields.map(
        (f) =>
          html`<div class="cpool-box">
            <label class="cpool-xs-bold-muted" for="${id}-${f.name}">${f.label}</label>
            <input
              type="password"
              id="${id}-${f.name}"
              name="${f.name}"
              class="tz-select-input cpool-xs-strong-box"
              autocomplete="${f.auto}"
              maxlength="256"
              required
            />
          </div>`
      )}
      <p class="fw-error" role="alert" hidden></p>
      <div class="drive-guide-actions">
        <button type="submit" class="btn-pill-toggle is-primary">${okText}</button>
        <button type="button" class="btn-pill-toggle" data-enc-close>${t('common.cancel', 'Cancel')}</button>
      </div>
    </form>`;
  const form = /** @type {HTMLFormElement} */ (dlg.querySelector('form'));
  const err = /** @type {HTMLElement} */ (dlg.querySelector('.fw-error'));
  const ok = /** @type {HTMLButtonElement} */ (dlg.querySelector('button[type="submit"]'));
  dlg.querySelector('[data-enc-close]')?.addEventListener('click', () => closeDialog(dlg));
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const values = Object.fromEntries(
      fields.map((f) => [f.name, /** @type {HTMLInputElement} */ (form.elements.namedItem(f.name)).value])
    );
    err.hidden = true;
    ok.disabled = true;
    try {
      await send(values);
      closeDialog(dlg);
      done();
    } catch (ex) {
      err.textContent = ex?.message || String(ex);
      err.hidden = false;
    } finally {
      ok.disabled = false;
    }
  });
  showDialog(dlg);
  return dlg;
}

/** Unlock with the folder's password or its recovery key. */
export function openUnlockDialog(name, done = () => {}) {
  return secretDialog(
    'encshare-unlock',
    t('encshare.unlock_title', 'Unlock {name}', { name }),
    t('encshare.unlock_intro', 'Type the folder’s password. If it is lost, its recovery key opens the folder as well.'),
    [{ name: 'secret', label: t('encshare.what_opens', 'Password or recovery key'), auto: 'current-password' }],
    t('encshare.unlock', 'Unlock'),
    async (v) => {
      await api.post(`${base(name)}/unlock`, { secret: v.secret });
      showToast(t('encshare.unlocked', '{name} is unlocked.', { name }), 'success');
    },
    done
  );
}

/** A new password, given the old one or the recovery key. */
export function openPasswordDialog(name, done = () => {}) {
  return secretDialog(
    'encshare-password',
    t('encshare.pw_title', 'New password for {name}', { name }),
    t(
      'encshare.pw_intro',
      'Type the current password, or the recovery key if it is lost. The old password still opens backups made before.'
    ),
    [
      { name: 'secret', label: t('encshare.what_opens', 'Password or recovery key'), auto: 'current-password' },
      { name: 'next', label: t('ef.pw_new', 'New password'), auto: 'new-password' },
      { name: 'again', label: t('ef.again', 'Password again'), auto: 'new-password' },
    ],
    t('encshare.save', 'Save'),
    async (v) => {
      if (v.next !== v.again) throw new Error(t('ef.mismatch', 'The two passwords are not the same.'));
      await api.post(`${base(name)}/encryption-password`, { secret: v.secret, new_password: v.next });
      showToast(t('ef.pw_changed', 'The folder has a new password.'), 'success');
    },
    done
  );
}

/** A new recovery key (ZFS only), given the password or the current key; shown once, like the first. */
export function openRecoveryDialog(name, done = () => {}) {
  let key = '';
  return secretDialog(
    'encshare-recovery',
    t('encshare.rk_new_title', 'New recovery key for {name}', { name }),
    t(
      'encshare.rk_new_intro',
      'Type the folder’s password or its current recovery key. The new key replaces the old one, which then no longer opens the folder; copies made before, in snapshots and backups, still open with the old one.'
    ),
    [{ name: 'secret', label: t('encshare.what_opens', 'Password or recovery key'), auto: 'current-password' }],
    t('encshare.rk_new', 'New recovery key'),
    async (v) => {
      const made = await api.post(`${base(name)}/recovery-key`, { secret: v.secret });
      key = made?.recovery_key || '';
    },
    () => {
      done();
      if (key) openFolderKeyDialog(name, key);
    }
  );
}

/** Lock: SMB stops serving it, then its files are put away. */
export async function lockShare(name, done = () => {}) {
  try {
    await api.post(`${base(name)}/lock`, {});
    showToast(t('encshare.locked', '{name} is locked.', { name }), 'success');
    done();
    return true;
  } catch (err) {
    showToast(err?.message || String(err), 'error');
    return false;
  }
}

/** A click on one of the card's buttons. */
export function onEncryptedButton(btn, done) {
  const name = btn.closest('.share-enc')?.getAttribute('data-share-name') || '';
  const what = btn.dataset.enc;
  if (what === 'unlock') return openUnlockDialog(name, done);
  if (what === 'password') return openPasswordDialog(name, done);
  if (what === 'recovery') return openRecoveryDialog(name, done);
  if (what === 'people') return import('./encshare-extras.js').then((m) => m.openPeopleEditor(name, done));
  if (what === 'start')
    return import('./share-encrypt.js')
      .then((m) => m.openStartDialog(name, btn.dataset.encOn === '1', done))
      .catch((err) => showToast(err?.message || String(err), 'error'));
  return lockShare(name, done);
}

/** The recovery key of a folder just made, shown this once; resolves when it is closed. */
export function openFolderKeyDialog(name, key, unlocked = true) {
  document.getElementById('encshare-key')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'encshare-key';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'encshare-key-title');
  dlg.innerHTML = html`<h2 id="encshare-key-title" class="drive-guide-title">
      ${t('encshare.rk_title', 'Recovery key for {name}', { name })}
    </h2>
    <p class="dr-intro">
      ${t(
        'encshare.rk_intro',
        'Write down or print this recovery key and keep it somewhere safe. It opens the folder if its password is forgotten. Kiboto shows it only this once; without the password and this key, the files are lost.'
      )}
    </p>
    <div class="cpool-box">
      <code translate="no">${key}</code>
      <button type="button" class="btn-pill-toggle is-small" data-enc-copy>${t('ef.copy', 'Copy')}</button>
    </div>
    ${
      unlocked
        ? ''
        : html`<p class="dr-intro">${t('encshare.made_locked', 'The folder was made but did not open: unlock it from its card.')}</p>`
    }
    <label class="pg-choice">
      <input type="checkbox" data-enc-saved />
      <span>${t('ef.saved', 'I have saved it')}</span>
    </label>
    <div class="drive-guide-actions">
      <button type="button" class="btn-pill-toggle is-primary" data-enc-done disabled>${t('encshare.done', 'Done')}</button>
    </div>`;
  const saved = /** @type {HTMLInputElement} */ (dlg.querySelector('[data-enc-saved]'));
  const doneBtn = /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-enc-done]'));
  saved.addEventListener('change', () => {
    doneBtn.disabled = !saved.checked;
  });
  dlg.querySelector('[data-enc-copy]')?.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(key);
      showToast(
        t('ef.copied', 'The recovery key is copied. Paste it somewhere safe, away from this server.'),
        'success'
      );
    } catch {
      showToast(t('encshare.copy_failed', 'Could not copy it: select the key and copy it by hand.'), 'error');
    }
  });
  dlg.addEventListener('cancel', (e) => {
    if (!saved.checked) e.preventDefault();
  });
  const closed = new Promise((resolve) => {
    doneBtn.addEventListener('click', () => {
      closeDialog(dlg);
      resolve(true);
    });
  });
  showDialog(dlg);
  return closed;
}

/** The new-shared-folder form's encryption part: shown when chosen, NFS and Time Machine off then. */
export function wireEncryptChoice(doc = document) {
  const box = /** @type {HTMLInputElement | null} */ (doc.getElementById('create-share-encrypt'));
  const opts = doc.getElementById('create-share-encrypt-opts');
  if (!box || !opts) return;
  box.checked = false;
  for (const id of ['create-share-encrypt-pw', 'create-share-encrypt-again']) {
    const f = /** @type {HTMLInputElement | null} */ (doc.getElementById(id));
    if (f) f.value = '';
  }
  const sync = () => {
    opts.hidden = !box.checked;
  };
  box.onchange = sync;
  sync();
}

/**
 * The form's encryption choice for the request, or an error to show; {} when not chosen. NFS is
 * the server's to refuse: it works on a ZFS pool, not on others.
 */
export function encryptChoice(_exportNfs, timeMachine, doc = document) {
  const box = /** @type {HTMLInputElement | null} */ (doc.getElementById('create-share-encrypt'));
  if (!box?.checked) return {};
  const pw = /** @type {HTMLInputElement | null} */ (doc.getElementById('create-share-encrypt-pw'))?.value || '';
  const again = /** @type {HTMLInputElement | null} */ (doc.getElementById('create-share-encrypt-again'))?.value || '';
  if (pw !== again) return { error: t('ef.mismatch', 'The two passwords are not the same.') };
  if (pw.length < 12)
    return { error: t('encshare.too_short', 'Use at least 12 characters: a few words make a good one.') };
  if (timeMachine)
    return {
      error: t(
        'encshare.no_tm',
        'A Time Machine folder can’t be encrypted here: Time Machine encrypts its own backups.'
      ),
    };
  return { body: { encrypt: true, encrypt_password: pw } };
}
