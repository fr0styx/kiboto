/**
 * Linux PSI stall pressure (CPU, memory, I/O contention), RAM cache/slab breakdown, and swap/ZRAM dialog.
 * Loaded on demand from the "This machine" card.
 */
import { api } from '../../api.js';
import { formatBytes, formatFixed } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Formats a PSI resource row (`some` 10s/60s/300s averages). */
export function formatPsiRow(section) {
  const s = section?.some;
  if (!s) return t('rp.psi_na', 'Not available');
  return t('rp.psi_avgs', '10s: {a10}% · 1m: {a60}% · 5m: {a300}%', {
    a10: formatFixed(s.avg10 || 0, 2),
    a60: formatFixed(s.avg60 || 0, 2),
    a300: formatFixed(s.avg300 || 0, 2),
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
 * Opens the Memory, Swap & Resource Pressure dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openPressureDialog() {
  document.getElementById('machine-pressure-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-pressure-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'rp-title');

  const close = () => closeDialog(dlg);

  const load = async () => {
    try {
      draw(await api.get('/api/system/machine/pressure'));
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const mem = data?.memory || {};
    const swaps = Array.isArray(data?.swaps) ? data.swaps : [];
    const psi = data?.psi || {};

    const swapHtml = swaps.length
      ? swaps.map(
          (sw) => html`<div class="cpool-box">
            <p><strong>${sw.filename}</strong> (${sw.kind})</p>
            <p class="cpool-xs-bold-muted">
              ${t('rp.swap_row', '{used} used of {size} · Priority {prio}', {
                used: formatBytes(sw.used_bytes || 0),
                size: formatBytes(sw.size_bytes || 0),
                prio: sw.priority,
              })}
            </p>
          </div>`
        )
      : html`<p class="dr-intro">${t('rp.no_swap', 'No swap or ZRAM devices are active.')}</p>`;

    const bodyHtml = data
      ? html`<div class="cpool-box">
            <p>
              <strong>${t('rp.ram_heading', 'Memory breakdown:')}</strong>
              ${t('rp.ram_used', '{used} used · {avail} available of {total}', {
                used: formatBytes(mem.used_bytes || 0),
                avail: formatBytes(mem.available_bytes || 0),
                total: formatBytes(mem.total_bytes || 0),
              })}
            </p>
            <p class="cpool-xs-bold-muted">
              ${t(
                'rp.ram_details',
                'Page cache: {cache} · Buffers: {buf} · Kernel slab: {slab} · Pending writes (dirty): {dirty}',
                {
                  cache: formatBytes(mem.cached_bytes || 0),
                  buf: formatBytes(mem.buffers_bytes || 0),
                  slab: formatBytes(mem.slab_bytes || 0),
                  dirty: formatBytes(mem.dirty_bytes || 0),
                }
              )}
            </p>
          </div>
          ${
            data.psi_supported
              ? html`<div class="cpool-box">
                  <p><strong>${t('rp.psi_heading', 'Contention / Stall Pressure (PSI)')}</strong></p>
                  <p class="cpool-xs-bold-muted">${t('rp.psi_cpu', 'CPU wait: {vals}', { vals: formatPsiRow(psi.cpu) })}</p>
                  <p class="cpool-xs-bold-muted">${t('rp.psi_mem', 'Memory wait: {vals}', { vals: formatPsiRow(psi.memory) })}</p>
                  <p class="cpool-xs-bold-muted">${t('rp.psi_io', 'Disk I/O wait: {vals}', { vals: formatPsiRow(psi.io) })}</p>
                </div>`
              : html`<p class="dr-intro">${t('rp.psi_unsupported', 'Kernel PSI stall metrics are not enabled on this host.')}</p>`
          }
          <h3>${t('rp.swap_heading', 'Swap & ZRAM')}</h3>
          ${swapHtml}`
      : '';

    dlg.innerHTML = html`<h2 id="rp-title" class="drive-guide-title">
        ${t('rp.title', 'Memory, swap & stall pressure')}
      </h2>
      <p class="dr-intro">
        ${t('rp.intro', 'Spot CPU, memory, or disk I/O bottlenecks with Linux PSI metrics and inspect kernel cache and swap usage.')}
      </p>
      ${bodyHtml}
      <p class="fw-error" id="rp-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle is-small" id="rp-refresh">${t('rp.refresh', 'Refresh')}</button>
        <button type="button" class="btn-pill-toggle is-primary" data-rp-close>${t('dg.close', 'Close')}</button>
      </div>`;

    dlg.querySelector('[data-rp-close]')?.addEventListener('click', close);
    dlg.querySelector('#rp-refresh')?.addEventListener('click', () => load());
  };

  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  await load();
  return dlg;
}
