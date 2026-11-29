/**
 * Block device I/O scheduler, read-ahead, sector size & TRIM queue auditor dialog.
 * Loaded on demand from Storage Disks Inventory.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';

/** Filters block queue rows by device name, model, or active scheduler. */
export function filterBlockQueues(rows, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return rows || [];
  return (rows || []).filter(
    (d) =>
      String(d.device || '')
        .toLowerCase()
        .includes(q) ||
      String(d.model || '')
        .toLowerCase()
        .includes(q) ||
      String(d.scheduler || '')
        .toLowerCase()
        .includes(q)
  );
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

function renderDevices(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('bque.empty', 'No matching block devices found.')}</p>`;
  }
  return rows.map((d) => {
    const kind = d.rotational ? t('bque.kind_hdd', 'HDD') : t('bque.kind_ssd', 'SSD / NVMe');
    const trim = d.trim_supported ? t('bque.trim_yes', 'TRIM supported') : t('bque.trim_no', 'No TRIM');
    const sec =
      d.logical_block_size && d.physical_block_size ? `${d.logical_block_size}B / ${d.physical_block_size}B` : '';
    const detail = [
      `${t('bque.scheduler', 'Scheduler')}: ${d.scheduler || 'none'}`,
      `${t('bque.read_ahead', 'Read-ahead')}: ${Number(d.read_ahead_kb || 0)} KiB`,
      `${t('bque.queue_depth', 'Queue')}: ${Number(d.nr_requests || 0)}`,
      trim,
      sec,
      d.write_cache ? d.write_cache : '',
    ]
      .filter(Boolean)
      .join(' · ');

    return html`<div class="cpool-box">
      <p>
        <code>/dev/${d.device}</code> · <strong>${d.model || d.device}</strong> · ${kind}
      </p>
      <p class="cpool-xs-bold-muted">${detail}</p>
      ${d.hint ? html`<p class="cpool-xs-bold-muted">${d.hint}</p>` : ''}
    </div>`;
  });
}

/**
 * Opens the block device I/O scheduler, read-ahead & TRIM queue auditor dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openBlockQueuesDialog() {
  document.getElementById('block-queues-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'block-queues-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'bque-title');

  const close = () => closeDialog(dlg);
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/storage/disks/queues');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const devs = Array.isArray(data?.devices) ? data.devices : [];
    const filtered = filterBlockQueues(devs, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('bque.unavailable', 'Block queue sysfs telemetry is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-bque-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('bque.summary_label', 'Block queues:')}</strong>
                ${t('bque.summary_counts', '{n, plural, one {# drive} other {# drives}} inspected without disk wake', {
                  n: Number(data.device_count || 0),
                })}
              </p>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="bque-filter">${t('bque.filter_label', 'Filter')}</label>
              <input
                id="bque-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('bque.filter_placeholder', 'Search drive, model, or scheduler (none, mq-deadline, kyber)...')}"
              />
            </div>
            <div id="bque-list">${renderDevices(filtered)}</div>
            <p class="fw-error" id="bque-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="bque-refresh">${t('bque.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-bque-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="bque-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-bque-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="bque-title" class="drive-guide-title">
        ${t('bque.title', 'Block I/O schedulers & queues')}
      </h2>
      <p class="dr-intro">
        ${t('bque.intro', 'Inspect active Linux I/O schedulers, read-ahead cache, queue depth, sector sizes, write cache, and TRIM support without waking sleeping drives.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-bque-close]')?.addEventListener('click', close);
    dlg.querySelector('#bque-refresh')?.addEventListener('click', () => load());

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#bque-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#bque-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderDevices(filterBlockQueues(state.devices || [], query))}`;
    });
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
