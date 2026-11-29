/**
 * NUMA topology & HugePages / Transparent HugePages auditor dialog.
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes } from '../../utils.js';

/** Formats static HugePages summary text. */
export function formatHugepagesLine(data) {
  const d = data && typeof data === 'object' ? data : {};
  const tot = Number(d.hugepages_total || 0);
  const free = Number(d.hugepages_free || 0);
  const sizeKb = Number(d.hugepage_size_kb || 0);
  return t('hhpg.static_line', 'Static HugePages: {used} used / {total} total ({size} KiB each)', {
    used: Math.max(0, tot - free),
    total: tot,
    size: sizeKb,
  });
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
 * Opens the NUMA topology & HugePages / THP auditor dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openHugepagesDialog() {
  document.getElementById('machine-hugepages-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-hugepages-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'hhpg-title');

  const close = () => closeDialog(dlg);

  const load = async () => {
    try {
      const data = await api.get('/api/system/machine/hugepages');
      draw(data);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const nodes = Array.isArray(data?.numa_nodes) ? data.numa_nodes : [];

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hhpg.unavailable', 'NUMA and HugePages telemetry is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-hhpg-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hhpg.thp_label', 'Transparent HugePages:')}</strong>
                <code>${data.thp_enabled || 'unknown'}</code>
                ${data.thp_defrag ? ` · ${t('hhpg.defrag', 'Defrag')}: ${data.thp_defrag}` : ''}
              </p>
              <p class="cpool-xs-bold-muted">
                ${formatHugepagesLine(data)} · ${t('hhpg.anon', 'Anon THP')}: ${formatBytes(Number(data.anon_hugepages_bytes || 0))}
              </p>
              ${data.hint ? html`<p class="cpool-xs-bold-muted">${data.hint}</p>` : ''}
            </div>
            <div id="hhpg-nodes">
              ${
                nodes.length
                  ? nodes.map(
                      (n) => html`<div class="cpool-box">
                      <p>
                        <code>NUMA ${n.node}</code> · <strong>${formatBytes(Number(n.mem_total_bytes || 0))}</strong>
                        (${t('hhpg.free', '{val} free', { val: formatBytes(Number(n.mem_free_bytes || 0)) })})
                      </p>
                      ${n.cpus ? html`<p class="cpool-xs-bold-muted">${t('hhpg.cpus', 'CPUs')}: <code>${n.cpus}</code></p>` : ''}
                    </div>`
                    )
                  : html`<p class="dr-intro">${t('hhpg.no_numa', 'Single uniform memory domain (no NUMA nodes reported).')}</p>`
              }
            </div>
            <p class="fw-error" id="hhpg-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="hhpg-refresh">${t('hhpg.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-hhpg-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="hhpg-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-hhpg-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="hhpg-title" class="drive-guide-title">
        ${t('hhpg.title', 'NUMA topology & HugePages')}
      </h2>
      <p class="dr-intro">
        ${t('hhpg.intro', 'Inspect Transparent HugePages policy, static HugePages allocation, and NUMA memory/CPU nodes for VM and database tuning.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hhpg-close]')?.addEventListener('click', close);
    dlg.querySelector('#hhpg-refresh')?.addEventListener('click', () => load());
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
