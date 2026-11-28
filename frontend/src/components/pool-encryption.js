/**
 * Encrypted ZFS pool dialogs (loaded on demand from Storage pool cards and Create Pool):
 * - one-time recovery key display after creation or key rotation
 * - unlock dialog (recovery key or saved machine/TPM key)
 * - encryption settings dialog (TPM auto-unlock toggle, key rotation, lock pool)
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';

/** Shows a modal <dialog> cleanly (falling back to open attribute under jsdom). */
function showDialog(dlg) {
  document.body.appendChild(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
}

/** Closes and removes a <dialog>. */
function closeDialog(dlg) {
  if (typeof dlg.close === 'function' && dlg.open) dlg.close();
  dlg.remove();
}

/**
 * Displays the 120-bit recovery key once after creating an encrypted pool or rotating its key.
 * @param {string} poolName
 * @param {string} recoveryKey
 * @param {{ autoUnlock?: boolean, sealedTo?: string, rotated?: boolean }} [opts]
 */
export function openRecoveryKeyDialog(poolName, recoveryKey, opts = {}) {
  document.getElementById('pool-recovery-key-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'pool-recovery-key-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'pe-rk-title');

  const title = opts.rotated
    ? t('pe.rk_rotated_title', 'New recovery key for {pool}', { pool: poolName })
    : t('pe.rk_created_title', 'Recovery key for {pool}', { pool: poolName });

  const intro = opts.rotated
    ? t(
        'pe.rk_rotated_intro',
        'Write down or print this new recovery key and keep it somewhere safe. The previous key no longer works.'
      )
    : t(
        'pe.rk_created_intro',
        'Write down or print this recovery key and keep it somewhere safe. It is shown only once and is needed if you move these drives to another machine or the TPM is reset.'
      );

  const autoNote = opts.autoUnlock
    ? opts.sealedTo === 'chip'
      ? t('pe.rk_tpm_on', 'Auto-unlock is on: a copy is sealed to this machine’s TPM for normal restarts.')
      : t('pe.rk_host_on', 'Auto-unlock is on: a copy is sealed to this machine for normal restarts.')
    : t('pe.rk_auto_off', 'Auto-unlock is off: you will enter this recovery key after each restart.');

  dlg.innerHTML = html`<h2 id="pe-rk-title" class="drive-guide-title">${title}</h2>
    <p class="dr-intro">${intro}</p>
    <div class="cpool-box">
      <code id="pe-rk-value" translate="no">${recoveryKey}</code>
      <button type="button" class="btn-pill-toggle is-small" id="pe-rk-copy">
        ${t('pe.copy_key', 'Copy key')}
      </button>
    </div>
    <p class="dr-intro">${autoNote}</p>
    <label class="pg-choice">
      <input type="checkbox" id="pe-rk-confirm" />
      <span>${t('pe.rk_saved_check', 'I have saved this recovery key in a safe place.')}</span>
    </label>
    <div class="drive-guide-actions">
      <button type="button" class="btn-pill-toggle is-primary" id="pe-rk-done" disabled>
        ${t('pe.done', 'Done')}
      </button>
    </div>`;

  const close = () => closeDialog(dlg);
  const confirmBox = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#pe-rk-confirm'));
  const doneBtn = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#pe-rk-done'));
  const copyBtn = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#pe-rk-copy'));

  confirmBox?.addEventListener('change', () => {
    if (doneBtn) doneBtn.disabled = !confirmBox.checked;
  });
  doneBtn?.addEventListener('click', close);
  copyBtn?.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(recoveryKey);
      showToast(t('pe.key_copied', 'Recovery key copied to clipboard.'), 'success');
    } catch {
      showToast(t('pe.copy_failed', 'Could not copy automatically. Select and copy the key manually.'), 'error');
    }
  });
  dlg.addEventListener('cancel', (e) => {
    if (!confirmBox?.checked) e.preventDefault();
    else close();
  });

  showDialog(dlg);
  return dlg;
}

/**
 * Opens the unlock dialog for a locked encrypted ZFS pool.
 * @param {string} poolId
 * @param {string} [poolName]
 * @param {{ autoUnlock?: boolean }} [opts]
 * @param {() => void} [done]
 */
export function openUnlockPoolDialog(poolId, poolName = '', opts = {}, done = () => {}) {
  document.getElementById('pool-unlock-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'pool-unlock-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'pe-unlock-title');
  const label = poolName || poolId;
  const url = `/api/storage/pools/${encodeURIComponent(poolId)}/unlock`;

  dlg.innerHTML = html`<h2 id="pe-unlock-title" class="drive-guide-title">
      ${t('pe.unlock_title', 'Unlock {pool}', { pool: label })}
    </h2>
    <p class="dr-intro">
      ${t('pe.unlock_intro', 'Enter the 24-character recovery key to unlock this pool and mount its shared folders.')}
    </p>
    ${
      opts.autoUnlock
        ? html`<div class="cpool-box">
            <button type="button" class="btn-pill-toggle is-primary" id="pe-unlock-saved">
              ${t('pe.unlock_with_saved', 'Unlock with saved machine key')}
            </button>
          </div>`
        : ''
    }
    <form id="pe-unlock-form">
      <div class="cpool-box">
        <label class="cpool-xs-bold-muted" for="pe-unlock-key">${t('pe.recovery_key', 'Recovery key')}</label>
        <input
          type="text"
          id="pe-unlock-key"
          class="tz-select-input cpool-xs-strong-box"
          autocomplete="off"
          spellcheck="false"
          placeholder="XXXX-XXXX-XXXX-XXXX-XXXX-XXXX"
        />
      </div>
      <label class="pg-choice">
        <input type="checkbox" id="pe-unlock-remember" ${opts.autoUnlock ? 'checked' : ''} />
        <span>${t('pe.remember_machine', 'Remember on this machine (auto-unlock at boot)')}</span>
      </label>
      <p class="fw-error" id="pe-unlock-error" role="alert" hidden></p>
      <div class="drive-guide-actions">
        <button type="submit" class="btn-pill-toggle is-primary" id="pe-unlock-submit">
          ${t('pe.unlock', 'Unlock')}
        </button>
        <button type="button" class="btn-pill-toggle" data-pe-close>${t('common.cancel', 'Cancel')}</button>
      </div>
    </form>`;

  const close = () => closeDialog(dlg);
  const errBox = /** @type {HTMLElement | null} */ (dlg.querySelector('#pe-unlock-error'));
  const submitBtn = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#pe-unlock-submit'));
  const savedBtn = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#pe-unlock-saved'));
  const keyInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#pe-unlock-key'));
  const rememberBox = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#pe-unlock-remember'));

  const showErr = (msg) => {
    if (!errBox) return;
    errBox.textContent = msg;
    errBox.hidden = false;
  };

  const runUnlock = async (payload) => {
    if (errBox) errBox.hidden = true;
    if (submitBtn) submitBtn.disabled = true;
    if (savedBtn) savedBtn.disabled = true;
    try {
      await api.post(url, payload);
      close();
      showToast(t('pe.unlocked_toast', 'Pool “{pool}” is now unlocked.', { pool: label }), 'success');
      done();
    } catch (e) {
      showErr(e instanceof Error ? e.message : String(e));
    } finally {
      if (submitBtn) submitBtn.disabled = false;
      if (savedBtn) savedBtn.disabled = false;
    }
  };

  savedBtn?.addEventListener('click', () => runUnlock({ use_saved: true }));
  dlg.querySelector('#pe-unlock-form')?.addEventListener('submit', (e) => {
    e.preventDefault();
    const key = keyInput?.value.trim() || '';
    if (!key) {
      showErr(t('pe.enter_key', 'Enter the pool recovery key.'));
      return;
    }
    runUnlock({ recovery_key: key, remember: Boolean(rememberBox?.checked), use_saved: false });
  });
  dlg.querySelector('[data-pe-close]')?.addEventListener('click', close);
  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  return dlg;
}

/**
 * Opens encryption management actions for an unlocked encrypted ZFS pool:
 * toggle machine/TPM auto-unlock, rotate the recovery key, or lock the pool.
 * @param {{ id: string, name?: string, auto_unlock?: boolean }} pool
 * @param {() => void} [done]
 */
export function openPoolEncryptionDialog(pool, done = () => {}) {
  document.getElementById('pool-encryption-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'pool-encryption-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'pe-manage-title');
  const label = pool.name || pool.id;
  const base = `/api/storage/pools/${encodeURIComponent(pool.id)}`;
  let autoUnlock = Boolean(pool.auto_unlock);

  const render = (error = '') => {
    dlg.innerHTML = html`<h2 id="pe-manage-title" class="drive-guide-title">
        ${t('pe.manage_title', 'Encryption for {pool}', { pool: label })}
      </h2>
      <p class="dr-intro">
        ${
          autoUnlock
            ? t(
                'pe.status_auto_on',
                'This pool is encrypted with AES-256-GCM and unlocks automatically at boot using this machine’s sealed key.'
              )
            : t(
                'pe.status_auto_off',
                'This pool is encrypted with AES-256-GCM. Auto-unlock is off, so the recovery key is required after each restart.'
              )
        }
      </p>
      <div class="cpool-box">
        <label class="cpool-xs-bold-muted" for="pe-admin-pwd">
          ${t('pe.admin_password', 'Kiboto password (required for key changes)')}
        </label>
        <input
          type="password"
          id="pe-admin-pwd"
          class="tz-select-input cpool-xs-strong-box"
          autocomplete="current-password"
        />
      </div>
      ${
        !autoUnlock
          ? html`<div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="pe-enable-rk">
                ${t('pe.current_recovery_key', 'Current recovery key (required to enable auto-unlock)')}
              </label>
              <input
                type="text"
                id="pe-enable-rk"
                class="tz-select-input cpool-xs-strong-box"
                autocomplete="off"
                spellcheck="false"
                placeholder="XXXX-XXXX-XXXX-XXXX-XXXX-XXXX"
              />
            </div>`
          : ''
      }
      <p class="fw-error" id="pe-manage-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle" id="pe-toggle-auto">
          ${
            autoUnlock
              ? t('pe.disable_auto_unlock', 'Turn off auto-unlock')
              : t('pe.enable_auto_unlock', 'Turn on auto-unlock')
          }
        </button>
        <button type="button" class="btn-pill-toggle" id="pe-rotate-key">
          ${t('pe.rotate_key', 'Rotate recovery key')}
        </button>
        <button type="button" class="btn-pill-toggle is-danger" id="pe-lock-pool">
          ${t('pe.lock_now', 'Lock pool')}
        </button>
        <button type="button" class="btn-pill-toggle is-primary" data-pe-close>${t('dg.close', 'Close')}</button>
      </div>`;

    const close = () => closeDialog(dlg);
    const pwdInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#pe-admin-pwd'));
    const rkInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#pe-enable-rk'));
    const errBox = /** @type {HTMLElement | null} */ (dlg.querySelector('#pe-manage-error'));
    const setErr = (msg) => {
      if (!errBox) return;
      errBox.textContent = msg;
      errBox.hidden = !msg;
    };

    dlg.querySelector('[data-pe-close]')?.addEventListener('click', close);

    dlg.querySelector('#pe-toggle-auto')?.addEventListener('click', async () => {
      const password = pwdInput?.value || '';
      if (!password) {
        setErr(t('pe.enter_password', 'Enter your Kiboto password first.'));
        return;
      }
      const next = !autoUnlock;
      const recoveryKey = next ? rkInput?.value.trim() || '' : '';
      if (next && !recoveryKey) {
        setErr(t('pe.enter_key', 'Enter the pool recovery key.'));
        return;
      }
      setErr('');
      try {
        const res = await api.put(`${base}/auto-unlock`, {
          enabled: next,
          recovery_key: recoveryKey,
          current_password: password,
        });
        autoUnlock = Boolean(res?.auto_unlock);
        showToast(
          autoUnlock
            ? t('pe.auto_enabled_toast', 'Auto-unlock turned on for “{pool}”.', { pool: label })
            : t('pe.auto_disabled_toast', 'Auto-unlock turned off for “{pool}”.', { pool: label }),
          'success'
        );
        done();
        render();
      } catch (e) {
        setErr(e instanceof Error ? e.message : String(e));
      }
    });

    dlg.querySelector('#pe-rotate-key')?.addEventListener('click', async () => {
      const password = pwdInput?.value || '';
      if (!password) {
        setErr(t('pe.enter_password', 'Enter your Kiboto password first.'));
        return;
      }
      setErr('');
      try {
        const res = await api.post(`${base}/rotate-key`, { current_password: password }, { confirmed: true });
        close();
        done();
        if (res?.recovery_key) {
          openRecoveryKeyDialog(label, res.recovery_key, {
            autoUnlock: Boolean(res.auto_unlock),
            sealedTo: res.sealed_to || '',
            rotated: true,
          });
        }
      } catch (e) {
        if (/** @type {any} */ (e)?.error === 'cancelled') return;
        setErr(e instanceof Error ? e.message : String(e));
      }
    });

    dlg.querySelector('#pe-lock-pool')?.addEventListener('click', async () => {
      setErr('');
      try {
        await api.post(`${base}/lock`, {}, { confirmed: true });
        close();
        showToast(t('pe.locked_toast', 'Pool “{pool}” is now locked.', { pool: label }), 'info');
        done();
      } catch (e) {
        if (/** @type {any} */ (e)?.error === 'cancelled') return;
        setErr(e instanceof Error ? e.message : String(e));
      }
    });
  };

  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    closeDialog(dlg);
  });
  render();
  showDialog(dlg);
  return dlg;
}
