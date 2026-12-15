/**
 * Kernel clocksource & hardening sysctl posture.
 * A tool of System › Diagnostics, drawn in its side sheet (diag-tools.js).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Builds display rows for core kernel hardening sysctl values. */
export function buildHardeningRows(data) {
  const d = data && typeof data === 'object' ? data : {};
  const fmt = (v) => (v != null ? String(v) : t('hclk.na', 'N/A'));
  return [
    { param: 'kernel.randomize_va_space', label: t('hclk.aslr', 'ASLR memory randomization'), val: fmt(d.aslr_level) },
    { param: 'kernel.kptr_restrict', label: t('hclk.kptr', 'Kernel pointer hiding'), val: fmt(d.kptr_restrict) },
    { param: 'kernel.dmesg_restrict', label: t('hclk.dmesg', 'Restrict dmesg to root'), val: fmt(d.dmesg_restrict) },
    {
      param: 'kernel.unprivileged_bpf_disabled',
      label: t('hclk.bpf', 'Disable unprivileged eBPF'),
      val: fmt(d.unprivileged_bpf_disabled),
    },
    { param: 'kernel.yama.ptrace_scope', label: t('hclk.ptrace', 'Yama ptrace scope'), val: fmt(d.ptrace_scope) },
  ];
}

/**
 * Draws the kernel clocksource & hardening posture into `host`, the Diagnostics side sheet, and reads it.
 * @param {HTMLElement} host
 * @returns {Promise<() => Promise<void>>} reads it again
 */
export async function mountTool(host) {
  const load = async () => {
    try {
      const data = await api.get('/api/system/machine/clocksource');
      draw(data);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const rows = buildHardeningRows(data);
    const avail = Array.isArray(data?.available_clocksources) ? data.available_clocksources : [];

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hclk.unavailable', 'Kernel clocksource telemetry is not available in this environment.')}
            </p>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hclk.current_label', 'Active clocksource:')}</strong>
                <code>${data.current_clocksource || t('hclk.na', 'N/A')}</code> ·
                ${data.status === 'attention' ? t('hclk.st_attention', 'Attention') : t('hclk.st_ok', 'Healthy')}
              </p>
              ${avail.length ? html`<p class="cpool-xs-bold-muted">${t('hclk.avail', 'Available')}: <code>${avail.join(', ')}</code></p>` : ''}
              ${data.hint ? html`<p class="cpool-xs-bold-muted">${data.hint}</p>` : ''}
            </div>
            <div id="hclk-list">
              ${rows.map(
                (r) => html`<div class="cpool-box">
                  <p><code>${r.param}</code> = <strong>${r.val}</strong></p>
                  <p class="cpool-xs-bold-muted">${r.label}</p>
                </div>`
              )}
            </div>
            <p class="fw-error" id="hclk-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`
      : html`<p class="fw-error" id="hclk-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`;

    host.innerHTML = html`<p class="dr-intro">
        ${t('hclk.intro', 'Verify high-resolution TSC clocksource health for low-latency VMs/databases alongside core kernel hardening sysctls.')}
      </p>
      ${bodyHtml}`;
  };

  await load();
  return load;
}
