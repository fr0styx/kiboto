/**
 * Kernel hardware error log (`dmesg`) and BIOS/UEFI firmware diagnostics dialog.
 * Loaded on demand from the "This machine" card.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Localized label for a kernel diagnostic subsystem tag. */
export function subsystemLabel(sub) {
  if (sub === 'storage') return t('kd.sub_storage', 'Storage');
  if (sub === 'memory') return t('kd.sub_memory', 'Memory / MCE');
  if (sub === 'network') return t('kd.sub_network', 'Network');
  if (sub === 'usb') return t('kd.sub_usb', 'USB');
  if (sub === 'thermal') return t('kd.sub_thermal', 'Thermal / PCIe');
  return t('kd.sub_kernel', 'Kernel');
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
 * Opens the Kernel & Hardware Diagnostics dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openKernelDiagDialog() {
  document.getElementById('machine-kernel-diag-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-kernel-diag-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'kd-title');

  const close = () => closeDialog(dlg);
  let includeWarnings = false;

  const load = async () => {
    try {
      draw(
        await api.get(
          `/api/system/machine/kernel-diagnostics?include_warnings=${includeWarnings ? 'true' : 'false'}&limit=80`
        )
      );
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const fw = data?.firmware || {};
    const entries = Array.isArray(data?.entries) ? data.entries : [];
    const biosLine = [fw.bios_vendor, fw.bios_version, fw.bios_date].filter(Boolean).join(' · ');
    const hwLine = [fw.product_name, fw.board_name].filter(Boolean).join(' · ');

    const entriesHtml = !data
      ? ''
      : !data.dmesg_available
        ? html`<p class="dr-intro">${t('kd.dmesg_restricted', 'Kernel ring buffer could not be read: {note}', { note: data.dmesg_note || '-' })}</p>`
        : entries.length
          ? entries.map(
              (e) => html`<div class="cpool-box">
                <p class="cpool-xs-bold-muted">${subsystemLabel(e.subsystem)}${e.timestamp ? ` · ${e.timestamp}` : ''}</p>
                <p><code>${e.message}</code></p>
              </div>`
            )
          : html`<p class="dr-intro">${t('kd.clean', 'No kernel errors logged since last boot.')}</p>`;

    const bodyHtml = data
      ? html`<div class="cpool-box">
            <p>
              <strong>${t('kd.kernel_label', 'Kernel:')}</strong> ${fw.kernel_release || '-'} (${fw.architecture || '-'}${fw.uefi ? ', UEFI' : ''})
            </p>
            ${biosLine ? html`<p class="cpool-xs-bold-muted">${t('kd.bios_label', 'Firmware: {bios}', { bios: biosLine })}</p>` : ''}
            ${hwLine ? html`<p class="cpool-xs-bold-muted">${t('kd.board_label', 'Hardware: {hw}', { hw: hwLine })}</p>` : ''}
            <p class="cpool-xs-bold-muted">
              ${t(
                'kd.summary_counts',
                '{total, plural, one {# event} other {# events}} · {storage} storage · {memory} memory',
                {
                  total: data.entry_count || 0,
                  storage: data.storage_error_count || 0,
                  memory: data.memory_error_count || 0,
                }
              )}
            </p>
          </div>
          <div class="drive-guide-actions">
            <button
              type="button"
              class="btn-pill-toggle is-small${includeWarnings ? ' is-primary' : ''}"
              id="kd-toggle-warn"
            >
              ${includeWarnings ? t('kd.errors_only_btn', 'Errors only') : t('kd.include_warn_btn', 'Include warnings')}
            </button>
          </div>
          ${entriesHtml}`
      : '';

    dlg.innerHTML = html`<h2 id="kd-title" class="drive-guide-title">
        ${t('kd.title', 'Kernel & hardware log')}
      </h2>
      <p class="dr-intro">
        ${t('kd.intro', 'Inspect BIOS/UEFI firmware details and kernel hardware errors (NVMe/SATA, memory/MCE, network, USB) since boot.')}
      </p>
      ${bodyHtml}
      <p class="fw-error" id="kd-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle is-small" id="kd-refresh">${t('kd.refresh', 'Refresh')}</button>
        <button type="button" class="btn-pill-toggle is-primary" data-kd-close>${t('dg.close', 'Close')}</button>
      </div>`;

    dlg.querySelector('[data-kd-close]')?.addEventListener('click', close);
    dlg.querySelector('#kd-refresh')?.addEventListener('click', () => load());
    dlg.querySelector('#kd-toggle-warn')?.addEventListener('click', () => {
      includeWarnings = !includeWarnings;
      load();
    });
  };

  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  await load();
  return dlg;
}
