/**
 * Kernel virtual memory, OOM kill & reclaim stall auditor dialog (`/proc/vmstat`).
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Builds display rows for VM event counters. */
export function buildVmStatRows(data) {
  const d = data && typeof data === 'object' ? data : {};
  return [
    { label: t('hvms.oom_kills', 'OOM killer terminations'), value: Number(d.oom_kills || 0) },
    { label: t('hvms.alloc_stalls', 'Direct memory reclaim stalls'), value: Number(d.alloc_stalls || 0) },
    { label: t('hvms.compact_stalls', 'Memory compaction stalls'), value: Number(d.compact_stalls || 0) },
    { label: t('hvms.major_faults', 'Major page faults'), value: Number(d.major_page_faults || 0) },
    { label: t('hvms.swap_in', 'Swap pages read in'), value: Number(d.swap_in_pages || 0) },
    { label: t('hvms.swap_out', 'Swap pages written out'), value: Number(d.swap_out_pages || 0) },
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
 * Opens the kernel virtual memory & OOM event auditor dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openVmstatDialog() {
  document.getElementById('machine-vmstat-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-vmstat-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'hvms-title');

  const close = () => closeDialog(dlg);

  const load = async () => {
    try {
      const data = await api.get('/api/system/machine/vmstat');
      draw(data);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const rows = buildVmStatRows(data);
    const tunables = data
      ? [
          data.swappiness != null ? `vm.swappiness=${data.swappiness}` : '',
          data.vfs_cache_pressure != null ? `vfs_cache_pressure=${data.vfs_cache_pressure}` : '',
          data.dirty_ratio != null ? `dirty_ratio=${data.dirty_ratio}%` : '',
          data.dirty_background_ratio != null ? `dirty_background_ratio=${data.dirty_background_ratio}%` : '',
        ].filter(Boolean)
      : [];

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hvms.unavailable', 'Kernel VM event telemetry (/proc/vmstat) is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-hvms-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hvms.status_label', 'Memory event status:')}</strong>
                ${data.status === 'attention' ? t('hvms.st_attention', 'Attention') : t('hvms.st_ok', 'Healthy')}
              </p>
              ${data.hint ? html`<p class="cpool-xs-bold-muted">${data.hint}</p>` : ''}
              ${tunables.length ? html`<p class="cpool-xs-bold-muted"><code>${tunables.join(' · ')}</code></p>` : ''}
            </div>
            <div id="hvms-list">
              ${rows.map(
                (r) => html`<div class="cpool-box">
                  <p>${r.label}: <strong>${r.value}</strong></p>
                </div>`
              )}
            </div>
            <p class="fw-error" id="hvms-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="hvms-refresh">${t('hvms.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-hvms-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="hvms-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-hvms-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="hvms-title" class="drive-guide-title">
        ${t('hvms.title', 'Virtual memory & OOM events')}
      </h2>
      <p class="dr-intro">
        ${t('hvms.intro', 'Audit kernel OOM killer terminations, memory reclaim stalls, swap paging activity, and active /proc/sys/vm tuning.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hvms-close]')?.addEventListener('click', close);
    dlg.querySelector('#hvms-refresh')?.addEventListener('click', () => load());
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
