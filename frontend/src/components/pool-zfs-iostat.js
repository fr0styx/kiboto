/**
 * OpenZFS per-vdev and per-drive live I/O statistics (`zpool iostat -vHp`) dialog.
 * Loaded on demand from any unlocked OpenZFS pool card in Storage.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { formatBytes } from '../utils.js';

/** Formats bytes/sec cleanly using formatBytes + '/s'. */
export function fmtRate(bytesPerSec) {
  const n = Number(bytesPerSec || 0);
  return `${formatBytes(n > 0 ? n : 0)}/s`;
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

function kindLabel(kind) {
  const k = String(kind || 'device').toLowerCase();
  if (k === 'pool') return t('zio.kind_pool', 'Pool total');
  if (k === 'vdev') return t('zio.kind_vdev', 'Vdev');
  if (k === 'cache') return t('zio.kind_cache', 'L2ARC cache');
  if (k === 'logs') return t('zio.kind_logs', 'SLOG log');
  if (k === 'spares') return t('zio.kind_spares', 'Hot spare');
  if (k === 'special') return t('zio.kind_special', 'Special vdev');
  return t('zio.kind_device', 'Drive');
}

function renderVdevs(vdevs) {
  if (!vdevs.length) {
    return html`<p class="dr-intro">${t('zio.empty', 'No vdev I/O statistics reported for this pool.')}</p>`;
  }
  return vdevs.map(
    (v) => html`<div class="cpool-box">
      <p>
        <code>${v.name}</code> · <strong>${kindLabel(v.kind)}</strong>
      </p>
      <p class="cpool-xs-bold-muted">
        ${t('zio.live_line', 'Live: {riops} R IOPS ({rbw}) · {wiops} W IOPS ({wbw})', {
          riops: Number(v.read_iops || 0),
          rbw: fmtRate(v.read_bytes_per_sec),
          wiops: Number(v.write_iops || 0),
          wbw: fmtRate(v.write_bytes_per_sec),
        })}
      </p>
      <p class="cpool-xs-bold-muted">
        ${t('zio.avg_line', 'Boot avg: R {arbw} · W {awbw} · Alloc {alloc} / Free {free}', {
          arbw: fmtRate(v.avg_read_bytes_per_sec),
          awbw: fmtRate(v.avg_write_bytes_per_sec),
          alloc: formatBytes(Number(v.alloc_bytes || 0)),
          free: formatBytes(Number(v.free_bytes || 0)),
        })}
      </p>
    </div>`
  );
}

/**
 * Opens the live per-vdev OpenZFS I/O statistics dialog.
 * @param {string} poolId
 * @param {string} [poolName]
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openZfsIostatDialog(poolId, poolName = '') {
  document.getElementById('pool-zfs-iostat-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'pool-zfs-iostat-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'zio-title');
  const label = poolName || poolId;
  const url = `/api/storage/pools/${encodeURIComponent(poolId)}/zfs-iostat`;

  /** @type {ReturnType<typeof setInterval> | null} */
  let timer = null;
  let autoRefresh = false;
  let busy = false;
  let closed = false;

  const stopTimer = () => {
    if (timer) {
      clearInterval(timer);
      timer = null;
    }
  };

  const close = () => {
    closed = true;
    stopTimer();
    closeDialog(dlg);
  };

  const load = async () => {
    if (busy || closed) return;
    busy = true;
    try {
      const data = await api.get(url);
      if (!closed) draw(data);
    } catch (e) {
      if (!closed) draw(null, e instanceof Error ? e.message : String(e));
    } finally {
      busy = false;
    }
  };

  const draw = (data, error = '') => {
    const vdevs = Array.isArray(data?.vdevs) ? data.vdevs : [];
    const bodyHtml = data
      ? html`<div id="zio-list">${renderVdevs(vdevs)}</div>
          <p class="fw-error" id="zio-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button
              type="button"
              class="btn-pill-toggle is-small${autoRefresh ? ' is-primary' : ''}"
              id="zio-auto"
            >
              ${autoRefresh ? t('zio.auto_on', 'Auto-refresh: on (3s)') : t('zio.auto_off', 'Auto-refresh (3s)')}
            </button>
            <button type="button" class="btn-pill-toggle is-small" id="zio-refresh">${t('zio.refresh', 'Sample again')}</button>
            <button type="button" class="btn-pill-toggle is-primary" data-zio-close>${t('dg.close', 'Close')}</button>
          </div>`
      : html`<p class="fw-error" id="zio-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-small" id="zio-refresh">${t('zio.refresh', 'Sample again')}</button>
            <button type="button" class="btn-pill-toggle is-primary" data-zio-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="zio-title" class="drive-guide-title">
        ${t('zio.title', 'ZFS live I/O for {pool}', { pool: label })}
      </h2>
      <p class="dr-intro">
        ${t('zio.intro', 'Per-vdev and per-drive OpenZFS read/write IOPS and throughput sampled over a 1-second window.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-zio-close]')?.addEventListener('click', close);
    dlg.querySelector('#zio-refresh')?.addEventListener('click', () => load());
    dlg.querySelector('#zio-auto')?.addEventListener('click', () => {
      autoRefresh = !autoRefresh;
      stopTimer();
      if (autoRefresh) {
        timer = setInterval(() => {
          load();
        }, 3000);
      }
      draw(data, error);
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
