/**
 * Linux sysfs thermal zones, trip points & cooling device throttling dialog.
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Filters thermal zones by zone id or sensor type. */
export function filterThermalZones(rows, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return rows || [];
  return (rows || []).filter(
    (z) =>
      String(z.zone || '')
        .toLowerCase()
        .includes(q) ||
      String(z.type || '')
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

function renderZones(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('htz.no_matches', 'No matching thermal zones found.')}</p>`;
  }
  return rows.map((z) => {
    const tempText = z.temp_c != null ? `${z.temp_c} °C` : t('htz.temp_na', 'N/A');
    const critText = z.critical_c != null ? ` · ${t('htz.crit', 'Critical {c} °C', { c: z.critical_c })}` : '';
    const trips =
      Array.isArray(z.trip_points) && z.trip_points.length
        ? z.trip_points.map((tp) => `${tp.type}: ${tp.temp_c} °C`).join(' · ')
        : '';
    return html`<div class="cpool-box">
      <p>
        <code>${z.zone}</code> · <strong>${z.type || z.zone}</strong> · ${tempText}${critText}
      </p>
      ${trips ? html`<p class="cpool-xs-bold-muted">${trips}</p>` : ''}
    </div>`;
  });
}

/**
 * Opens the thermal zones & cooling devices inspector dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openThermalZonesDialog() {
  document.getElementById('machine-thermal-zones-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-thermal-zones-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'htz-title');

  const close = () => closeDialog(dlg);
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/thermal-zones');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const zones = Array.isArray(data?.zones) ? data.zones : [];
    const cooling = Array.isArray(data?.cooling_devices) ? data.cooling_devices : [];
    const filtered = filterThermalZones(zones, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('htz.unavailable', 'Sysfs thermal zone telemetry is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-htz-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('htz.summary_label', 'Thermal sensors:')}</strong>
                ${t(
                  'htz.summary_counts',
                  '{zones, plural, one {# zone} other {# zones}} · {cool, plural, one {# cooling device} other {# cooling devices}} · {throt} throttling',
                  {
                    zones: zones.length,
                    cool: cooling.length,
                    throt: Number(data.throttling_count || 0),
                  }
                )}
              </p>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="htz-filter">${t('htz.filter_label', 'Filter')}</label>
              <input
                id="htz-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('htz.filter_placeholder', 'Search thermal zone or sensor type (x86_pkg_temp, acpitz)...')}"
              />
            </div>
            <div id="htz-list">${renderZones(filtered)}</div>
            ${
              cooling.length
                ? html`<div class="cpool-box">
                  <p><strong>${t('htz.cooling_title', 'Cooling & throttling devices')}</strong></p>
                  ${cooling.map(
                    (c) => html`<p class="cpool-xs-bold-muted">
                      <code>${c.device}</code> · ${c.type} · ${c.cur_state}/${c.max_state}${c.throttled ? ` (${t('htz.throttled', 'throttling')})` : ''}
                    </p>`
                  )}
                </div>`
                : ''
            }
            <p class="fw-error" id="htz-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="htz-refresh">${t('htz.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-htz-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="htz-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-htz-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="htz-title" class="drive-guide-title">
        ${t('htz.title', 'Thermal zones & throttling')}
      </h2>
      <p class="dr-intro">
        ${t('htz.intro', 'Inspect ACPI, CPU, chipset, and NVMe thermal zones, critical trip points, and processor cooling throttle states.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-htz-close]')?.addEventListener('click', close);
    dlg.querySelector('#htz-refresh')?.addEventListener('click', () => load());

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#htz-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#htz-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderZones(filterThermalZones(state.zones || [], query))}`;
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
