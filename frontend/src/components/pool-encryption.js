/**
 * Encrypted ZFS pool dialogs (loaded on demand from Storage pool cards and Create Pool):
 * - one-time recovery key display after creation, or after the first step of a key rotation, which
 *   then waits for the new key to be typed back (the old key works until then, for 24 hours)
 * - unlock dialog (recovery key or saved machine/TPM key)
 * - encryption settings dialog (TPM auto-unlock toggle, key rotation, lock pool)
 */
import { api } from '../api.js';
import { formatDateTime } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showToast } from '../toast.js';

await loadTexts('poolenc');

/** Shows a modal <dialog> cleanly (falling back to open attribute under jsdom). */
function showDialog(dlg) {
  document.body.appendChild(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
}

/** Closes and removes a <dialog>. */
/** The machine's recovery key could not be put on the pool (its key box): said, never silent. */
function boxFailed(res) {
  if (!res?.box_failed) return;
  showToast(
    t(
      'pe.box_failed',
      'The machine’s recovery key could not be kept on this pool, so after a new system disk only the pool’s own recovery key opens it. Keep that key safe.'
    ),
    'error'
  );
}

function closeDialog(dlg) {
  if (typeof dlg.close === 'function' && dlg.open) dlg.close();
  dlg.remove();
}

/**
 * Displays the 120-bit recovery key once after creating an encrypted pool or rotating its key.
 * @param {string} poolName
 * @param {string} recoveryKey
 * @param {{ autoUnlock?: boolean, autoFailed?: boolean, sealedTo?: string, rotated?: boolean }} [opts]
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

  const autoNote = opts.autoFailed
    ? t(
        'pe.rk_auto_failed',
        'Automatic unlock could not be set up on this machine, so you will enter this recovery key after each restart. You can turn it on again in the pool’s encryption settings.'
      )
    : opts.autoUnlock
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
 * The second step of a key rotation: the new key (shown here once, right after the first step) is
 * typed back, and only then does the old key stop working. Closed without that, the new key waits
 * up to 24 hours and is then removed; the old key keeps working.
 * @param {string} poolId
 * @param {string} poolName
 * @param {string} [recoveryKey] shown when the dialog follows the first step; '' when opened later
 * @param {() => void} [done]
 */
export function openConfirmKeyDialog(poolId, poolName, recoveryKey = '', done = () => {}) {
  document.getElementById('pool-recovery-key-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'pool-recovery-key-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'pe-rk-title');
  const base = `/api/storage/pools/${encodeURIComponent(poolId)}/rotate-key`;
  dlg.innerHTML = html`<h2 id="pe-rk-title" class="drive-guide-title">
      ${
        recoveryKey
          ? t('pe.rk_rotated_title', 'New recovery key for {pool}', { pool: poolName })
          : t('pe.newkey_confirm_title', 'Confirm the new key for {pool}', { pool: poolName })
      }
    </h2>
    ${
      recoveryKey
        ? html`<p class="dr-intro">
              ${t(
                'pe.newkey_intro',
                'Write down or print this new recovery key and keep it somewhere safe. The old key keeps working until you confirm the new one.'
              )}
            </p>
            <div class="cpool-box">
              <code id="pe-rk-value" translate="no">${recoveryKey}</code>
              <button type="button" class="btn-pill-toggle is-small" id="pe-rk-copy">
                ${t('pe.copy_key', 'Copy key')}
              </button>
            </div>`
        : ''
    }
    <form id="pe-newkey-form">
      <div class="cpool-box">
        <label class="cpool-xs-bold-muted" for="pe-newkey-typed">
          ${t('pe.newkey_type_back', 'Type the new key from your copy to confirm you saved it')}
        </label>
        <input
          type="text"
          id="pe-newkey-typed"
          class="tz-select-input cpool-xs-strong-box"
          autocomplete="off"
          spellcheck="false"
          placeholder="XXXX-XXXX-XXXX-XXXX-XXXX-XXXX"
        />
      </div>
      <p class="fw-error" id="pe-newkey-error" role="alert" hidden></p>
      <div class="drive-guide-actions">
        <button type="submit" class="btn-pill-toggle is-primary" id="pe-newkey-confirm">
          ${t('pe.newkey_confirm', 'Confirm new key')}
        </button>
        <button type="button" class="btn-pill-toggle" id="pe-newkey-later">${t('pe.newkey_later', 'Later')}</button>
      </div>
    </form>`;

  const errBox = /** @type {HTMLElement | null} */ (dlg.querySelector('#pe-newkey-error'));
  const typed = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#pe-newkey-typed'));
  const submit = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#pe-newkey-confirm'));
  const showErr = (msg) => {
    if (!errBox) return;
    errBox.textContent = msg;
    errBox.hidden = !msg;
  };
  const later = () => {
    closeDialog(dlg);
    showToast(
      t(
        'pe.newkey_later_toast',
        'The new key is not confirmed yet, so the old key still works. Confirm it within 24 hours in the pool’s encryption settings, or the new key is removed.'
      ),
      'info'
    );
    done();
  };

  dlg.querySelector('#pe-rk-copy')?.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(recoveryKey);
      showToast(t('pe.key_copied', 'Recovery key copied to clipboard.'), 'success');
    } catch {
      showToast(t('pe.copy_failed', 'Could not copy automatically. Select and copy the key manually.'), 'error');
    }
  });
  dlg.querySelector('#pe-newkey-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const key = typed?.value.trim() || '';
    if (!key) {
      showErr(t('pe.newkey_enter', 'Type the new recovery key.'));
      return;
    }
    showErr('');
    if (submit) submit.disabled = true;
    try {
      const res = await api.post(`${base}/confirm`, { recovery_key: key });
      closeDialog(dlg);
      showToast(t('pe.newkey_done_toast', 'New recovery key confirmed. The old key no longer works.'), 'success');
      boxFailed(res);
      if (res?.auto_unlock_failed) {
        showToast(
          t(
            'pe.rk_auto_failed',
            'Automatic unlock could not be set up on this machine, so you will enter this recovery key after each restart. You can turn it on again in the pool’s encryption settings.'
          ),
          'error'
        );
      }
      done();
    } catch (err) {
      const status = /** @type {any} */ (err)?.status;
      if (status === 400) {
        showErr(t('pe.newkey_mismatch', 'That is not the new key. Check what you wrote down and type it again.'));
      } else if (status === 410) {
        showErr(
          t('pe.newkey_gone', 'No new key is waiting any more, and the old key still works. Rotate the key again.')
        );
      } else {
        showErr(err instanceof Error ? err.message : String(err));
      }
    } finally {
      if (submit) submit.disabled = false;
    }
  });
  dlg.querySelector('#pe-newkey-later')?.addEventListener('click', later);
  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    later();
  });

  showDialog(dlg);
  return dlg;
}

/** The notice in the encryption dialog while a new key waits to be confirmed. */
function pendingNoticeHtml(until) {
  return html`<div class="cpool-box" id="pe-newkey-pending">
    <p class="dr-intro">
      ${t(
        'pe.newkey_pending_note',
        'A new recovery key is waiting for you to confirm that you saved it. Until then the old key still works. If it is not confirmed by {time}, the new key is removed.',
        { time: formatDateTime(until) }
      )}
    </p>
    <div class="drive-guide-actions">
      <button type="button" class="btn-pill-toggle is-primary" id="pe-newkey-open">
        ${t('pe.newkey_confirm', 'Confirm new key')}
      </button>
      <button type="button" class="btn-pill-toggle" id="pe-newkey-cancel">
        ${t('pe.newkey_cancel', 'Remove new key')}
      </button>
    </div>
  </div>`;
}

/**
 * Opens the unlock dialog for a locked encrypted ZFS pool.
 * @param {string} poolId
 * @param {string} [poolName]
 * @param {{ autoUnlock?: boolean, storeMissing?: boolean }} [opts]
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
      opts.storeMissing
        ? html`<p class="dr-intro" id="pe-keys-unseen">
            ${t(
              'pe.keys_unseen_note',
              'Auto-unlock could not open this pool: the place on the system disk that holds this machine’s stored drive keys did not mount at this start. Unlock it with its recovery key, then restart the machine to bring the stored keys back.'
            )}
          </p>`
        : ''
    }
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
      ${
        opts.storeMissing
          ? ''
          : html`<label class="pg-choice">
              <input type="checkbox" id="pe-unlock-remember" ${opts.autoUnlock ? 'checked' : ''} />
              <span>${t('pe.remember_machine', 'Remember on this machine (auto-unlock at boot)')}</span>
            </label>`
      }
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
      const res = await api.post(url, payload);
      close();
      showToast(t('pe.unlocked_toast', 'Pool “{pool}” is now unlocked.', { pool: label }), 'success');
      boxFailed(res);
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
 * @param {{ id: string, name?: string, auto_unlock?: boolean, strict_pcr7?: boolean, key_rotation_until?: number }} pool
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
  let strictPcr7 = Boolean(pool.strict_pcr7);
  const until = Number(pool.key_rotation_until) || 0;
  const pending = until * 1000 > Date.now();

  const render = (error = '') => {
    dlg.innerHTML = html`<h2 id="pe-manage-title" class="drive-guide-title">
        ${t('pe.manage_title', 'Encryption for {pool}', { pool: label })}
      </h2>
      <p class="dr-intro">
        ${
          autoUnlock
            ? strictPcr7
              ? t(
                  'pe.status_auto_pcr7_on',
                  'This pool is encrypted with AES-256 and auto-unlocks with Strict Secure Boot lock (TPM PCR 7).'
                )
              : t(
                  'pe.status_auto_on',
                  'This pool is encrypted with AES-256 and unlocks automatically at boot using this machine’s sealed key.'
                )
            : t(
                'pe.status_auto_off',
                'This pool is encrypted with AES-256. Auto-unlock is off, so the recovery key is required after each restart.'
              )
        }
      </p>
      ${pending ? pendingNoticeHtml(until) : ''}
      <p class="kb-muted">
        ${t(
          'pe.threat_model_note',
          'Standard TPM auto-unlock protects stolen drives while surviving BIOS updates, but an unencrypted OS disk allows local boot tampering. Enable Strict Secure Boot lock (PCR 7) only after saving your recovery key.'
        )}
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
                ${t('pe.current_recovery_key', 'Current recovery key (needed to turn on auto-unlock or to rotate the key)')}
              </label>
              <input
                type="text"
                id="pe-enable-rk"
                class="tz-select-input cpool-xs-strong-box"
                autocomplete="off"
                spellcheck="false"
                placeholder="XXXX-XXXX-XXXX-XXXX-XXXX-XXXX"
              />
              <label class="pg-choice">
                <input type="checkbox" id="pe-strict-pcr7" ${strictPcr7 ? 'checked' : ''} />
                <span>${t('pe.pcr7_opt_in', 'Strict Secure Boot lock (bind TPM to PCR 7)')}</span>
              </label>
              <label class="pg-choice" id="pe-rk-confirm-wrap" ${strictPcr7 ? '' : 'hidden'}>
                <input type="checkbox" id="pe-rk-confirmed" />
                <span>${t(
                  'pe.rk_confirmed_label',
                  'I have saved my recovery key safely (needed if Secure Boot or firmware keys change)'
                )}</span>
              </label>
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
    const pcr7Input = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#pe-strict-pcr7'));
    const rkConfirmWrap = /** @type {HTMLElement | null} */ (dlg.querySelector('#pe-rk-confirm-wrap'));
    const rkConfirmInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#pe-rk-confirmed'));
    pcr7Input?.addEventListener('change', () => {
      if (rkConfirmWrap) rkConfirmWrap.hidden = !pcr7Input.checked;
    });
    const errBox = /** @type {HTMLElement | null} */ (dlg.querySelector('#pe-manage-error'));
    const setErr = (msg) => {
      if (!errBox) return;
      errBox.textContent = msg;
      errBox.hidden = !msg;
    };

    dlg.querySelector('[data-pe-close]')?.addEventListener('click', close);

    dlg.querySelector('#pe-newkey-open')?.addEventListener('click', () => {
      close();
      openConfirmKeyDialog(pool.id, label, '', done);
    });
    dlg.querySelector('#pe-newkey-cancel')?.addEventListener('click', async () => {
      setErr('');
      try {
        await api.post(`${base}/rotate-key/cancel`, {});
        close();
        showToast(t('pe.newkey_cancelled_toast', 'The new key was removed. The old key still works.'), 'info');
        done();
      } catch (e) {
        setErr(e instanceof Error ? e.message : String(e));
      }
    });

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
      const wantPcr7 = next ? Boolean(pcr7Input?.checked) : false;
      const rkConfirmed = next ? Boolean(rkConfirmInput?.checked) : false;
      if (wantPcr7 && !rkConfirmed) {
        setErr(t('pe.confirm_rk_required', 'Confirm you have saved your recovery key before enabling PCR 7 lock.'));
        return;
      }
      setErr('');
      try {
        const res = await api.put(`${base}/auto-unlock`, {
          enabled: next,
          recovery_key: recoveryKey,
          current_password: password,
          ...(wantPcr7 ? { strict_pcr7: true, recovery_key_confirmed: rkConfirmed } : {}),
        });
        autoUnlock = Boolean(res?.auto_unlock);
        strictPcr7 = Boolean(res?.strict_pcr7 ?? (autoUnlock && wantPcr7));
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
        // drives that do not unlock by themselves take a new key only with the current one
        const currentKey = (!autoUnlock && rkInput?.value.trim()) || '';
        const body = currentKey
          ? { current_password: password, current_key: currentKey }
          : { current_password: password };
        const res = await api.post(`${base}/rotate-key`, body, { confirmed: true });
        close();
        done();
        // the new key works beside the old one until it is typed back (within 24 hours)
        if (res?.recovery_key) openConfirmKeyDialog(pool.id, label, res.recovery_key, done);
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
