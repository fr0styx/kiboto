/**
 * Top CPU & memory process inspector (`/proc`).
 * A tool of System › Diagnostics, drawn in its side sheet (diag-tools.js).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes } from '../../utils.js';

/** Filters process rows by name, command line, state, or PID. */
export function filterProcesses(rows, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return rows || [];
  return (rows || []).filter(
    (p) =>
      String(p.name || '')
        .toLowerCase()
        .includes(q) ||
      String(p.command || '')
        .toLowerCase()
        .includes(q) ||
      String(p.state || '')
        .toLowerCase()
        .includes(q) ||
      String(p.pid || '').includes(q)
  );
}

function stateLabel(state) {
  if (state === 'running') return t('hpr.state_running', 'Running');
  if (state === 'zombie') return t('hpr.state_zombie', 'Zombie');
  if (state === 'disk_sleep') return t('hpr.state_disk', 'Disk wait');
  if (state === 'stopped') return t('hpr.state_stopped', 'Stopped');
  return t('hpr.state_sleeping', 'Sleeping');
}

function renderList(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('hpr.no_matches', 'No matching processes found.')}</p>`;
  }
  return rows.map(
    (p) => html`<div class="cpool-box">
      <p>
        <code>${p.name}</code> · <strong>${formatBytes(Number(p.rss_bytes || 0))}</strong> ·
        ${t('hpr.cpu_time', '{sec}s CPU', { sec: p.cpu_seconds })}
      </p>
      <p class="cpool-xs-bold-muted">
        PID ${p.pid} · ${stateLabel(p.state)} ·
        ${t('hpr.threads_count', '{n, plural, one {# thread} other {# threads}}', {
          n: Number(p.threads || 1),
        })}
      </p>
      ${p.command && p.command !== p.name ? html`<p class="cpool-xs-bold-muted"><code>${p.command}</code></p>` : ''}
    </div>`
  );
}

/**
 * Draws the top CPU & memory process inspector into `host`, the Diagnostics side sheet, and reads it.
 * @param {HTMLElement} host
 * @returns {Promise<() => Promise<void>>} reads it again
 */
export async function mountTool(host) {
  let sortBy = 'memory';
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get(`/api/system/machine/processes?sort_by=${encodeURIComponent(sortBy)}&limit=40`);
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const procs = Array.isArray(data?.processes) ? data.processes : [];
    const filtered = filterProcesses(procs, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hpr.unavailable', 'Process telemetry is not available in this environment.')}
            </p>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hpr.summary_label', 'Active processes:')}</strong>
                ${t(
                  'hpr.summary_counts',
                  '{total, plural, one {# process} other {# processes}} · {running, plural, one {# running} other {# running}} · {zombies, plural, one {# zombie} other {# zombies}}',
                  {
                    total: Number(data.total_processes || 0),
                    running: Number(data.running_count || 0),
                    zombies: Number(data.zombie_count || 0),
                  }
                )}
              </p>
            </div>
            <div class="drive-guide-actions">
              <button
                type="button"
                class="btn-pill-toggle is-small${sortBy === 'memory' ? ' is-primary' : ''}"
                data-hpr-sort="memory"
              >
                ${t('hpr.sort_memory', 'Top memory')}
              </button>
              <button
                type="button"
                class="btn-pill-toggle is-small${sortBy === 'cpu' ? ' is-primary' : ''}"
                data-hpr-sort="cpu"
              >
                ${t('hpr.sort_cpu', 'Top CPU time')}
              </button>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="hpr-filter">${t('hpr.filter_label', 'Filter')}</label>
              <input
                id="hpr-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('hpr.filter_placeholder', 'Search process name, command, state, or PID...')}"
              />
            </div>
            <div id="hpr-list">${renderList(filtered)}</div>
            <p class="fw-error" id="hpr-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`
      : html`<p class="fw-error" id="hpr-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`;

    host.innerHTML = html`<p class="dr-intro">
        ${t('hpr.intro', 'Inspect the highest-memory and highest-CPU processes currently running on this system.')}
      </p>
      ${bodyHtml}`;

    host.querySelectorAll('[data-hpr-sort]').forEach((btn) => {
      btn.addEventListener('click', () => {
        sortBy = /** @type {HTMLElement} */ (btn).dataset.hprSort || 'memory';
        load();
      });
    });

    const filterInput = /** @type {HTMLInputElement | null} */ (host.querySelector('#hpr-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = host.querySelector('#hpr-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderList(filterProcesses(state.processes || [], query))}`;
    });
  };

  await load();
  return load;
}
