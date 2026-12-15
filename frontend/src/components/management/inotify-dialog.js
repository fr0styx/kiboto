/**
 * Filesystem watchers (inotify) & kernel AIO limits auditor.
 * A tool of System › Diagnostics, drawn in its side sheet (diag-tools.js).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Filters inotify consumer rows by process name or PID. */
export function filterInotifyConsumers(rows, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return rows || [];
  return (rows || []).filter(
    (c) =>
      String(c.name || '')
        .toLowerCase()
        .includes(q) || String(c.pid || '').includes(q)
  );
}

function renderConsumers(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('hino.no_matches', 'No matching processes holding inotify watchers found.')}</p>`;
  }
  return rows.map(
    (c) => html`<div class="cpool-box">
      <p>
        <code>${c.name}</code> ·
        <strong>${t('hino.watch_count', '{n, plural, one {# watch} other {# watches}}', { n: Number(c.watches || 0) })}</strong> ·
        ${t('hino.inst_count', '{n, plural, one {# instance} other {# instances}}', { n: Number(c.instances || 0) })}
      </p>
      <p class="cpool-xs-bold-muted">PID ${c.pid}</p>
    </div>`
  );
}

/**
 * Draws the filesystem watchers (inotify) & kernel AIO limits into `host`, the Diagnostics side sheet, and reads it.
 * @param {HTMLElement} host
 * @returns {Promise<() => Promise<void>>} reads it again
 */
export async function mountTool(host) {
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/inotify?limit=25');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const consumers = Array.isArray(data?.consumers) ? data.consumers : [];
    const filtered = filterInotifyConsumers(consumers, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hino.unavailable', 'Kernel inotify watcher telemetry is not available in this environment.')}
            </p>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hino.summary_label', 'inotify watchers:')}</strong>
                ${t('hino.summary_counts', 'Watches: {used} / {max} ({pct}%) · Instances: {inst} / {maxInst}', {
                  used: Number(data.active_watches || 0),
                  max: Number(data.max_user_watches || 0),
                  pct: data.watch_usage_pct != null ? data.watch_usage_pct : 0,
                  inst: Number(data.active_instances || 0),
                  maxInst: Number(data.max_user_instances || 0),
                })}
              </p>
              ${
                data.aio_max_nr
                  ? html`<p class="cpool-xs-bold-muted">
                    ${t('hino.aio_line', 'Kernel AIO slots: {cur} / {max}', {
                      cur: Number(data.aio_nr || 0),
                      max: Number(data.aio_max_nr),
                    })}
                  </p>`
                  : ''
              }
              ${data.hint ? html`<p class="cpool-xs-bold-muted">${data.hint}</p>` : ''}
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="hino-filter">${t('hino.filter_label', 'Filter')}</label>
              <input
                id="hino-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('hino.filter_placeholder', 'Search process name or PID (e.g. syncthing, plex, immich)...')}"
              />
            </div>
            <div id="hino-list">${renderConsumers(filtered)}</div>
            <p class="fw-error" id="hino-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`
      : html`<p class="fw-error" id="hino-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`;

    host.innerHTML = html`<p class="dr-intro">
        ${t('hino.intro', 'Monitor active inotify file watches against kernel limits to catch ENOSPC watcher exhaustion from media and sync apps.')}
      </p>
      ${bodyHtml}`;

    const filterInput = /** @type {HTMLInputElement | null} */ (host.querySelector('#hino-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = host.querySelector('#hino-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderConsumers(filterInotifyConsumers(state.consumers || [], query))}`;
    });
  };

  await load();
  return load;
}
