/**
 * PCIe link negotiation & bandwidth bottleneck auditor dialog (`/sys/bus/pci/devices`).
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Filters PCIe link rows by mode (`all` or `downgraded`) and search query. */
export function filterPcieLinks(rows, mode, query) {
  const onlyDown = mode === 'downgraded';
  const q = String(query || '')
    .trim()
    .toLowerCase();
  return (rows || []).filter((d) => {
    if (onlyDown && !d.downgraded) return false;
    if (!q) return true;
    return (
      String(d.address || '')
        .toLowerCase()
        .includes(q) ||
      String(d.driver || '')
        .toLowerCase()
        .includes(q) ||
      String(d.vendor || '')
        .toLowerCase()
        .includes(q) ||
      String(d.device_id || '')
        .toLowerCase()
        .includes(q)
    );
  });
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
    return html`<p class="dr-intro">${t('hpci.no_matches', 'No matching PCIe endpoints found.')}</p>`;
  }
  return rows.map((d) => {
    const cur = `${d.current_speed || '?'} x${Number(d.current_width || 0)}`;
    const rated = `${d.max_speed || '?'} x${Number(d.max_width || 0)}`;
    const badge = d.downgraded ? t('hpci.st_downgraded', 'Downgraded') : t('hpci.st_full', 'Full link');
    const meta = [
      d.vendor && d.device_id ? `${d.vendor}:${d.device_id}` : '',
      d.power_state ? `Power ${d.power_state}` : '',
    ]
      .filter(Boolean)
      .join(' · ');
    return html`<div class="cpool-box">
      <p>
        <code>${d.address}</code> · <strong>${d.driver || t('hpci.no_driver', 'unbound')}</strong> · ${badge}
      </p>
      <p class="cpool-xs-bold-muted">
        ${t('hpci.link_line', 'Current {cur} · Rated {rated}', { cur, rated })}${meta ? ` · ${meta}` : ''}
      </p>
      ${d.hint ? html`<p class="cpool-xs-bold-muted">${d.hint}</p>` : ''}
    </div>`;
  });
}

/**
 * Opens the PCIe link negotiation & bandwidth bottleneck auditor dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openPcieLinksDialog() {
  document.getElementById('machine-pcie-links-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-pcie-links-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'hpci-title');

  const close = () => closeDialog(dlg);
  let mode = 'all';
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/pcie-links');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const devs = Array.isArray(data?.devices) ? data.devices : [];
    const filtered = filterPcieLinks(devs, mode, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hpci.unavailable', 'PCIe sysfs link telemetry is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-hpci-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hpci.summary_label', 'PCIe endpoints:')}</strong>
                ${t(
                  'hpci.summary_counts',
                  '{total, plural, one {# endpoint} other {# endpoints}} · {down, plural, one {# downgraded} other {# downgraded}}',
                  { total: Number(data.device_count || 0), down: Number(data.downgraded_count || 0) }
                )}
              </p>
            </div>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small${mode === 'all' ? ' is-primary' : ''}" data-hpci-mode="all">
                ${t('hpci.mode_all', 'All')}
              </button>
              <button type="button" class="btn-pill-toggle is-small${mode === 'downgraded' ? ' is-primary' : ''}" data-hpci-mode="downgraded">
                ${t('hpci.mode_downgraded', 'Downgraded only')}
              </button>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="hpci-filter">${t('hpci.filter_label', 'Filter')}</label>
              <input
                id="hpci-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('hpci.filter_placeholder', 'Search PCI address, driver (nvme, igc, mpt3sas)...')}"
              />
            </div>
            <div id="hpci-list">${renderDevices(filtered)}</div>
            <p class="fw-error" id="hpci-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="hpci-refresh">${t('hpci.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-hpci-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="hpci-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-hpci-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="hpci-title" class="drive-guide-title">
        ${t('hpci.title', 'PCIe link negotiation')}
      </h2>
      <p class="dr-intro">
        ${t('hpci.intro', 'Compare negotiated vs. rated PCIe speed and lane width to spot NVMe, HBA, NIC, or GPU slot bottlenecks.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hpci-close]')?.addEventListener('click', close);
    dlg.querySelector('#hpci-refresh')?.addEventListener('click', () => load());
    dlg.querySelectorAll('[data-hpci-mode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        mode = /** @type {HTMLElement} */ (btn).dataset.hpciMode || 'all';
        draw(state);
      });
    });

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#hpci-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#hpci-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderDevices(filterPcieLinks(state.devices || [], mode, query))}`;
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
