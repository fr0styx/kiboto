/**
 * Live per-drive disk I/O throughput, IOPS, queue depth, and % busy monitor dialog.
 * Samples `/proc/diskstats` via `/api/storage/disks/io` without waking sleeping drives.
 */
import { api } from '../api.js';
import { formatBytes, formatFixed } from '../format.js';
import { html } from '../html.js';
import { t } from '../i18n.js';

const POLL_MS = 3000;

/** Formats a drive's live read/write throughput & IOPS summary. */
export function formatDiskIoRate(d) {
  if (!d) return '';
  return t('dio.rate_line', 'Read: {rmb} MB/s ({riops} IOPS) · Write: {wmb} MB/s ({wiops} IOPS)', {
    rmb: formatFixed(d.read_mb_s || 0, 2),
    riops: formatFixed(d.read_iops || 0, 1),
    wmb: formatFixed(d.write_mb_s || 0, 2),
    wiops: formatFixed(d.write_iops || 0, 1),
  });
}

function showDialog(dlg) {
  document.body.appendChild(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
}

/**
 * Opens the Live Disk I/O Performance dialog with 3 s auto-refresh.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openDiskIoDialog() {
  document.getElementById('storage-disk-io-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'storage-disk-io-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'dio-title');

  /** @type {ReturnType<typeof setInterval> | null} */
  let timer = null;
  let inFlight = false;

  const close = () => {
    if (timer) {
      clearInterval(timer);
      timer = null;
    }
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };

  const load = async () => {
    if (inFlight) return;
    inFlight = true;
    try {
      draw(await api.get('/api/storage/disks/io'));
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    } finally {
      inFlight = false;
    }
  };

  const draw = (data, error = '') => {
    const disks = Array.isArray(data?.disks) ? data.disks : [];
    const rowsHtml = disks.length
      ? disks.map(
          (d) => html`<div class="cpool-box">
            <p>
              <strong>/dev/${d.name}</strong> ·
              ${t('dio.busy_queue', '{busy}% busy · Queue {q}', {
                busy: formatFixed(d.busy_percent || 0, 1),
                q: d.in_flight || 0,
              })}
            </p>
            <p class="cpool-xs-bold-muted">${formatDiskIoRate(d)}</p>
            <p class="cpool-xs-bold-muted">
              ${t('dio.totals', 'Since boot: {read} read · {written} written', {
                read: formatBytes(d.total_read_bytes || 0),
                written: formatBytes(d.total_write_bytes || 0),
              })}
            </p>
          </div>`
        )
      : html`<p class="dr-intro">${t('dio.empty', 'No physical block devices reported in /proc/diskstats.')}</p>`;

    const bodyHtml = data
      ? html`<div class="cpool-box">
            <p>
              <strong>${t('dio.summary_label', 'Combined throughput:')}</strong>
              ${t(
                'dio.summary_values',
                '{rmb} MB/s read · {wmb} MB/s write across {count, plural, one {# drive} other {# drives}}',
                {
                  rmb: formatFixed(data.total_read_mb_s || 0, 2),
                  wmb: formatFixed(data.total_write_mb_s || 0, 2),
                  count: data.disk_count || 0,
                }
              )}
            </p>
          </div>
          ${rowsHtml}`
      : '';

    dlg.innerHTML = html`<h2 id="dio-title" class="drive-guide-title">
        ${t('dio.title', 'Live disk I/O')}
      </h2>
      <p class="dr-intro">
        ${t('dio.intro', 'Real-time per-drive throughput, IOPS, queue depth, and busy percentage from kernel counters (never wakes sleeping drives).')}
      </p>
      ${bodyHtml}
      <p class="fw-error" id="dio-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle is-small" id="dio-refresh">${t('dio.refresh', 'Refresh')}</button>
        <button type="button" class="btn-pill-toggle is-primary" data-dio-close>${t('dg.close', 'Close')}</button>
      </div>`;

    dlg.querySelector('[data-dio-close]')?.addEventListener('click', close);
    dlg.querySelector('#dio-refresh')?.addEventListener('click', () => load());
  };

  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  await load();
  timer = setInterval(() => {
    if (document.body.contains(dlg)) load();
    else close();
  }, POLL_MS);
  return dlg;
}
