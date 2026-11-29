/**
 * Systemd boot time breakdown & slow-unit startup profiler dialog (`systemd-analyze`).
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Formats millisecond durations cleanly (e.g. `450 ms`, `3.25 s`, `1m 2.5s`). */
export function formatDurationMs(ms) {
  const n = Math.max(0, Number(ms || 0));
  if (n < 1000) return `${Math.round(n)} ms`;
  const sec = n / 1000;
  if (sec < 60) return `${Math.round(sec * 100) / 100} s`;
  const mins = Math.floor(sec / 60);
  const rem = Math.round((sec - mins * 60) * 10) / 10;
  return `${mins}m ${rem}s`;
}

/** Filters boot units by unit name search query. */
export function filterBootUnits(rows, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return rows || [];
  return (rows || []).filter((u) =>
    String(u.unit || '')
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

function renderUnits(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('hbt.no_matches', 'No matching startup units found.')}</p>`;
  }
  return rows.map(
    (u) => html`<div class="cpool-box">
      <p>
        <code>${u.unit}</code> · <strong>${u.duration_text || formatDurationMs(u.duration_ms)}</strong>
      </p>
    </div>`
  );
}

/**
 * Opens the systemd boot time & startup unit profiler dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openBootProfileDialog() {
  document.getElementById('machine-boot-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-boot-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'hbt-title');

  const close = () => closeDialog(dlg);
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/boot-profile?limit=40');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const units = Array.isArray(data?.units) ? data.units : [];
    const filtered = filterBootUnits(units, query);

    const stages = data
      ? [
          data.firmware_ms ? `${t('hbt.stage_firmware', 'Firmware')}: ${formatDurationMs(data.firmware_ms)}` : '',
          data.loader_ms ? `${t('hbt.stage_loader', 'Loader')}: ${formatDurationMs(data.loader_ms)}` : '',
          data.kernel_ms ? `${t('hbt.stage_kernel', 'Kernel')}: ${formatDurationMs(data.kernel_ms)}` : '',
          data.initrd_ms ? `${t('hbt.stage_initrd', 'Initrd')}: ${formatDurationMs(data.initrd_ms)}` : '',
          data.userspace_ms ? `${t('hbt.stage_userspace', 'Userspace')}: ${formatDurationMs(data.userspace_ms)}` : '',
        ].filter(Boolean)
      : [];

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hbt.unavailable', 'Boot startup profiling is not available in this host environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-hbt-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hbt.total_label', 'Total boot time:')}</strong>
                ${formatDurationMs(data.total_ms)}
              </p>
              ${stages.length ? html`<p class="cpool-xs-bold-muted">${stages.join(' · ')}</p>` : ''}
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="hbt-filter">${t('hbt.filter_label', 'Filter')}</label>
              <input
                id="hbt-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('hbt.filter_placeholder', 'Search systemd unit name (e.g. zfs, docker, network)...')}"
              />
            </div>
            <div id="hbt-list">${renderUnits(filtered)}</div>
            <p class="fw-error" id="hbt-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="hbt-refresh">${t('hbt.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-hbt-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="hbt-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-hbt-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="hbt-title" class="drive-guide-title">
        ${t('hbt.title', 'Boot time & startup profiler')}
      </h2>
      <p class="dr-intro">
        ${t('hbt.intro', 'Inspect firmware, kernel, and userspace boot stages alongside the slowest systemd startup units.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hbt-close]')?.addEventListener('click', close);
    dlg.querySelector('#hbt-refresh')?.addEventListener('click', () => load());

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#hbt-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#hbt-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderUnits(filterBootUnits(state.units || [], query))}`;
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
