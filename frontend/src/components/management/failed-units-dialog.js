/**
 * Systemd failed units & current-boot error journal quick-view.
 * A tool of System › Diagnostics, drawn in its side sheet (diag-tools.js).
 */
import { api } from '../../api.js';
import { formatNumber } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Filters failed unit rows by unit name or description. */
export function filterFailedUnits(rows, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return rows || [];
  return (rows || []).filter(
    (u) =>
      String(u.unit || '')
        .toLowerCase()
        .includes(q) ||
      String(u.description || '')
        .toLowerCase()
        .includes(q)
  );
}

function renderUnits(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('hfu.none_failed', 'No failed systemd units detected.')}</p>`;
  }
  return rows.map(
    (u) => html`<div class="cpool-box">
      <p>
        <code>${u.unit}</code> · <strong>${u.active || 'failed'}</strong> (${u.sub || 'failed'})
      </p>
      ${u.description ? html`<p class="cpool-xs-bold-muted">${u.description}</p>` : ''}
    </div>`
  );
}

/**
 * Draws the failed systemd units & boot error journal into `host`, the Diagnostics side sheet, and reads it.
 * @param {HTMLElement} host
 * @returns {Promise<() => Promise<void>>} reads it again
 */
export async function mountTool(host) {
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/failed-units?limit=40');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const units = Array.isArray(data?.units) ? data.units : [];
    const bootErrors = Array.isArray(data?.boot_errors) ? data.boot_errors : [];
    const filtered = filterFailedUnits(units, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hfu.unavailable', 'Systemd failed-unit telemetry is not available in this host environment.')}
            </p>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hfu.summary_label', 'Failed units:')}</strong>
                ${
                  data.errors_shown === false // a helper: "0 boot errors" would be untrue
                    ? formatNumber(Number(data.failed_count || 0))
                    : t(
                        'hfu.summary_counts',
                        '{failed, plural, one {# failed unit} other {# failed units}} · {errs, plural, one {# boot error} other {# boot errors}}',
                        { failed: Number(data.failed_count || 0), errs: bootErrors.length }
                      )
                }
              </p>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="hfu-filter">${t('hfu.filter_label', 'Filter')}</label>
              <input
                id="hfu-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('hfu.filter_placeholder', 'Filter failed unit name or description...')}"
              />
            </div>
            <div id="hfu-list">${renderUnits(filtered)}</div>
            ${
              bootErrors.length
                ? html`<div class="cpool-box">
                  <p><strong>${t('hfu.boot_errors_title', 'Recent boot errors (journalctl)')}</strong></p>
                  ${bootErrors.map((line) => html`<p class="cpool-xs-bold-muted"><code>${line}</code></p>`)}
                </div>`
                : ''
            }
            <p class="fw-error" id="hfu-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`
      : html`<p class="fw-error" id="hfu-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`;

    host.innerHTML = html`<p class="dr-intro">
        ${t('hfu.intro', 'Spot failed systemd services and error-level boot journal entries in one quick view.')}
      </p>
      ${bodyHtml}`;

    const filterInput = /** @type {HTMLInputElement | null} */ (host.querySelector('#hfu-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = host.querySelector('#hfu-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderUnits(filterFailedUnits(state.units || [], query))}`;
    });
  };

  await load();
  return load;
}
