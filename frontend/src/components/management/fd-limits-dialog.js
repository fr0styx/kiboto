/**
 * Open file descriptors & kernel resource limits auditor (`/proc/sys/fs/file-nr`).
 * A tool of System › Diagnostics, drawn in its side sheet (diag-tools.js).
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
 * Draws the open file descriptors & kernel limits auditor into `host`, the Diagnostics side sheet, and reads it.
 * @param {HTMLElement} host
 * @returns {Promise<() => Promise<void>>} reads it again
 */
export async function mountTool(host) {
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
            </p>`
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
            <p class="fw-error" id="hfd-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`
      : html`<p class="fw-error" id="hfd-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`;

    host.innerHTML = html`<p class="dr-intro">
        ${t('hfd.intro', 'Monitor system-wide open file descriptors against fs.file-max and inspect top processes holding file handles.')}
      </p>
      ${bodyHtml}`;

    const filterInput = /** @type {HTMLInputElement | null} */ (host.querySelector('#hfd-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = host.querySelector('#hfd-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderHolders(filterFdHolders(state.top_holders || [], query))}`;
    });
  };

  await load();
  return load;
}
