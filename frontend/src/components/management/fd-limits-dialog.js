/**
 * Open file descriptors & kernel resource limits auditor dialog (`/proc/sys/fs/file-nr`).
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Filters top FD holder rows by process name or PID. */
export function filterFdHolders(rows, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return rows || [];
  return (rows || []).filter(
    (h) =>
      String(h.name || '')
        .toLowerCase()
        .includes(q) || String(h.pid || '').includes(q)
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

function renderHolders(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('hfd.no_matches', 'No matching processes with open file descriptors found.')}</p>`;
  }
  return rows.map(
    (h) => html`<div class="cpool-box">
      <p>
        <code>${h.name}</code> · <strong>${t('hfd.fd_count', '{n, plural, one {# open FD} other {# open FDs}}', { n: Number(h.fd_count || 0) })}</strong>
      </p>
      <p class="cpool-xs-bold-muted">PID ${h.pid}</p>
    </div>`
  );
}

/**
 * Opens the open file descriptors & kernel limits auditor dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openFdLimitsDialog() {
  document.getElementById('machine-fd-limits-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-fd-limits-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'hfd-title');

  const close = () => closeDialog(dlg);
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/fd-limits?limit=25');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const holders = Array.isArray(data?.top_holders) ? data.top_holders : [];
    const filtered = filterFdHolders(holders, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hfd.unavailable', 'File descriptor telemetry (/proc/sys/fs/file-nr) is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-hfd-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hfd.summary_label', 'Kernel file descriptors:')}</strong>
                ${t('hfd.summary_counts', '{alloc} allocated / {max} max ({pct}%)', {
                  alloc: Number(data.allocated_fds || 0),
                  max: Number(data.max_fds || 0),
                  pct: data.usage_pct,
                })}
              </p>
              ${
                data.threads_max
                  ? html`<p class="cpool-xs-bold-muted">${t('hfd.threads_max', 'Kernel threads limit: {n}', { n: Number(data.threads_max) })}</p>`
                  : ''
              }
              ${data.hint ? html`<p class="cpool-xs-bold-muted">${data.hint}</p>` : ''}
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="hfd-filter">${t('hfd.filter_label', 'Filter')}</label>
              <input
                id="hfd-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('hfd.filter_placeholder', 'Search process name or PID...')}"
              />
            </div>
            <div id="hfd-list">${renderHolders(filtered)}</div>
            <p class="fw-error" id="hfd-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="hfd-refresh">${t('hfd.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-hfd-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="hfd-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-hfd-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="hfd-title" class="drive-guide-title">
        ${t('hfd.title', 'Open file descriptors & limits')}
      </h2>
      <p class="dr-intro">
        ${t('hfd.intro', 'Monitor system-wide open file descriptors against fs.file-max and inspect top processes holding file handles.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hfd-close]')?.addEventListener('click', close);
    dlg.querySelector('#hfd-refresh')?.addEventListener('click', () => load());

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#hfd-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#hfd-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderHolders(filterFdHolders(state.top_holders || [], query))}`;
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
