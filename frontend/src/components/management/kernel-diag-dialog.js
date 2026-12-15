/**
 * Kernel hardware error log (`dmesg`) and BIOS/UEFI firmware diagnostics.
 * A tool of System › Diagnostics, drawn in its side sheet (diag-tools.js).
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

/**
 * Draws the Kernel & Hardware Diagnostics into `host`, the Diagnostics side sheet, and reads it.
 * @param {HTMLElement} host
 * @returns {Promise<() => Promise<void>>} reads it again
 */
export async function mountTool(host) {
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

    host.innerHTML = html`<p class="dr-intro">
        ${t('kd.intro', 'Inspect BIOS/UEFI firmware details and kernel hardware errors (NVMe/SATA, memory/MCE, network, USB) since boot.')}
      </p>
      ${bodyHtml}
      <p class="fw-error" id="kd-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`;
    host.querySelector('#kd-toggle-warn')?.addEventListener('click', () => {
      includeWarnings = !includeWarnings;
      load();
    });
  };

  await load();
  return load;
}
