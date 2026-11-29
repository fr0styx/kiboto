/**
 * Kernel clocksource & hardening sysctl posture dialog.
 * Loaded on demand from the "This machine" card in Management.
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
 * Opens the kernel clocksource & hardening posture dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openClocksourceDialog() {
  document.getElementById('machine-clocksource-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-clocksource-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'hclk-title');

  const close = () => closeDialog(dlg);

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
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-hclk-close>${t('dg.close', 'Close')}</button>
            </div>`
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
            <p class="fw-error" id="hclk-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="hclk-refresh">${t('hclk.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-hclk-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="hclk-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-hclk-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="hclk-title" class="drive-guide-title">
        ${t('hclk.title', 'Clocksource & kernel hardening')}
      </h2>
      <p class="dr-intro">
        ${t('hclk.intro', 'Verify high-resolution TSC clocksource health for low-latency VMs/databases alongside core kernel hardening sysctls.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hclk-close]')?.addEventListener('click', close);
    dlg.querySelector('#hclk-refresh')?.addEventListener('click', () => load());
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
