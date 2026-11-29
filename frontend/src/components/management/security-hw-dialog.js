/**
 * Hardware security posture dialog (TPM 2.0, EFI Secure Boot, AES-NI & kernel entropy).
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Formats EFI Secure Boot state string into a translated label. */
export function secureBootLabel(state) {
  const s = String(state || '').toLowerCase();
  if (s === 'enabled') return t('hsec.sb_enabled', 'Enabled');
  if (s === 'disabled') return t('hsec.sb_disabled', 'Disabled');
  if (s === 'legacy_bios') return t('hsec.sb_legacy', 'Legacy BIOS (non-UEFI)');
  return t('hsec.sb_unknown', 'UEFI (state unreadable)');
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

/**
 * Opens the hardware security posture dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openHardwareSecurityDialog() {
  document.getElementById('machine-hw-security-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-hw-security-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'hsec-title');

  const close = () => closeDialog(dlg);

  const load = async () => {
    try {
      const data = await api.get('/api/system/machine/hardware-security');
      draw(data);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const flags = Array.isArray(data?.crypto_flags) ? data.crypto_flags : [];
    const devices = Array.isArray(data?.tpm_devices) ? data.tpm_devices : [];

    const bodyHtml = data
      ? html`<div class="cpool-box">
            <p>
              <strong>${t('hsec.tpm_label', 'TPM chip:')}</strong>
              ${
                data.tpm_present
                  ? t('hsec.tpm_yes', 'Detected (TPM {ver})', { ver: data.tpm_version || '2.0' })
                  : t('hsec.tpm_no', 'Not detected')
              }
            </p>
            ${devices.length ? html`<p class="cpool-xs-bold-muted"><code>${devices.join(', ')}</code></p>` : ''}
          </div>
          <div class="cpool-box">
            <p>
              <strong>${t('hsec.sb_label', 'EFI Secure Boot:')}</strong>
              ${secureBootLabel(data.secure_boot)}
            </p>
          </div>
          <div class="cpool-box">
            <p>
              <strong>${t('hsec.crypto_label', 'Hardware AES-NI offload:')}</strong>
              ${data.aes_ni ? t('hsec.aes_yes', 'Available') : t('hsec.aes_no', 'Not detected')}
            </p>
            ${flags.length ? html`<p class="cpool-xs-bold-muted"><code>${flags.join(' · ')}</code></p>` : ''}
          </div>
          <div class="cpool-box">
            <p>
              <strong>${t('hsec.entropy_label', 'Kernel entropy pool:')}</strong>
              ${t('hsec.entropy_val', '{bits} / {pool} bits', {
                bits: Number(data.entropy_bits || 0),
                pool: Number(data.entropy_pool_bits || 256),
              })}
            </p>
            <p class="cpool-xs-bold-muted">
              ${
                data.hw_rng
                  ? t('hsec.hwrng_val', 'Hardware RNG: {name}', { name: data.hw_rng })
                  : t('hsec.hwrng_none', 'Hardware RNG: kernel CSPRNG only')
              }
            </p>
          </div>
          <p class="fw-error" id="hsec-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-small" id="hsec-refresh">${t('hsec.refresh', 'Refresh')}</button>
            <button type="button" class="btn-pill-toggle is-primary" data-hsec-close>${t('dg.close', 'Close')}</button>
          </div>`
      : html`<p class="fw-error" id="hsec-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-hsec-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="hsec-title" class="drive-guide-title">
        ${t('hsec.title', 'Hardware security posture')}
      </h2>
      <p class="dr-intro">
        ${t('hsec.intro', 'Verify TPM 2.0 readiness for encrypted pool auto-unlock, EFI Secure Boot state, CPU AES-NI crypto offload, and kernel entropy.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hsec-close]')?.addEventListener('click', close);
    dlg.querySelector('#hsec-refresh')?.addEventListener('click', () => load());
  };

  dlg.addEventListener('click', (e) => {
    if (e.target === dlg) close();
  });
  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  await load();
  return dlg;
}
