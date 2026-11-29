/**
 * Systemd failed units & current-boot error journal quick-view dialog.
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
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
 * Opens the failed systemd units & boot error journal dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openFailedUnitsDialog() {
  document.getElementById('machine-failed-units-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-failed-units-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'hfu-title');

  const close = () => closeDialog(dlg);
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
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-hfu-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hfu.summary_label', 'Failed units:')}</strong>
                ${t(
                  'hfu.summary_counts',
                  '{failed, plural, one {# failed unit} other {# failed units}} · {errs, plural, one {# boot error} other {# boot errors}}',
                  { failed: Number(data.failed_count || 0), errs: bootErrors.length }
                )}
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
            <p class="fw-error" id="hfu-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="hfu-refresh">${t('hfu.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-hfu-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="hfu-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-hfu-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="hfu-title" class="drive-guide-title">
        ${t('hfu.title', 'Failed units & boot errors')}
      </h2>
      <p class="dr-intro">
        ${t('hfu.intro', 'Spot failed systemd services and error-level boot journal entries in one quick view.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hfu-close]')?.addEventListener('click', close);
    dlg.querySelector('#hfu-refresh')?.addEventListener('click', () => load());

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#hfu-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#hfu-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderUnits(filterFailedUnits(state.units || [], query))}`;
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
