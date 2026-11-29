/**
 * NVMe controller health, wear endurance, spare capacity, and PCIe link dialog.
 * Loaded on demand from Storage Disks Inventory.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { formatBytes } from '../utils.js';

/** Filters NVMe controllers by search query (controller name, model, serial, firmware, status). */
export function filterNvmeControllers(rows, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return rows || [];
  return (rows || []).filter(
    (c) =>
      String(c.controller || '')
        .toLowerCase()
        .includes(q) ||
      String(c.model || '')
        .toLowerCase()
        .includes(q) ||
      String(c.serial || '')
        .toLowerCase()
        .includes(q) ||
      String(c.firmware || '')
        .toLowerCase()
        .includes(q) ||
      String(c.status || '')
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

function statusLabel(status) {
  if (status === 'critical') return t('nvme.status_critical', 'Critical');
  if (status === 'attention') return t('nvme.status_attention', 'Attention');
  return t('nvme.status_ok', 'Healthy');
}

function renderControllers(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('nvme.empty', 'No NVMe controllers detected on this system.')}</p>`;
  }
  return rows.map((c) => {
    const link = [c.link_speed, c.link_width].filter(Boolean).join(' ');
    const wearParts = [];
    if (c.percentage_used != null) wearParts.push(t('nvme.wear_pct', 'Wear {pct}%', { pct: c.percentage_used }));
    if (c.available_spare_pct != null)
      wearParts.push(t('nvme.spare_pct', 'Spare {pct}%', { pct: c.available_spare_pct }));
    if (c.temperature_c != null) wearParts.push(`${c.temperature_c} °C`);
    if (c.media_errors != null) wearParts.push(t('nvme.media_errors', 'Media errors: {n}', { n: c.media_errors }));
    const ioParts = [];
    if (c.bytes_written != null)
      ioParts.push(t('nvme.written', 'Written {val}', { val: formatBytes(Number(c.bytes_written)) }));
    if (c.bytes_read != null) ioParts.push(t('nvme.read', 'Read {val}', { val: formatBytes(Number(c.bytes_read)) }));
    if (c.power_on_hours != null) ioParts.push(t('nvme.poh', '{h} h on', { h: c.power_on_hours }));

    return html`<div class="cpool-box">
      <p>
        <code>/dev/${c.controller}</code> · <strong>${c.model || c.controller}</strong> · ${statusLabel(c.status)}
      </p>
      <p class="cpool-xs-bold-muted">
        ${[c.firmware ? `FW ${c.firmware}` : '', link, c.serial ? `S/N ${c.serial}` : ''].filter(Boolean).join(' · ')}
      </p>
      ${wearParts.length ? html`<p class="cpool-xs-bold-muted">${wearParts.join(' · ')}</p>` : ''}
      ${ioParts.length ? html`<p class="cpool-xs-bold-muted">${ioParts.join(' · ')}</p>` : ''}
      ${c.hint ? html`<p class="cpool-xs-bold-muted">${c.hint}</p>` : ''}
    </div>`;
  });
}

/**
 * Opens the NVMe controller health & wear telemetry dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openNvmeHealthDialog() {
  document.getElementById('nvme-health-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'nvme-health-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'nvme-title');

  const close = () => closeDialog(dlg);
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/storage/disks/nvme-health');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const ctrls = Array.isArray(data?.controllers) ? data.controllers : [];
    const filtered = filterNvmeControllers(ctrls, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('nvme.unavailable', 'NVMe sysfs telemetry is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-nvme-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('nvme.summary_label', 'NVMe controllers:')}</strong>
                ${t(
                  'nvme.summary_counts',
                  '{total, plural, one {# controller} other {# controllers}} · {warn, plural, one {# needs attention} other {# need attention}}',
                  {
                    total: Number(data.controller_count || 0),
                    warn: Number(data.attention_count || 0),
                  }
                )}
              </p>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="nvme-filter">${t('nvme.filter_label', 'Filter')}</label>
              <input
                id="nvme-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('nvme.filter_placeholder', 'Search controller, model, serial, or firmware...')}"
              />
            </div>
            <div id="nvme-list">${renderControllers(filtered)}</div>
            <p class="fw-error" id="nvme-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="nvme-refresh">${t('nvme.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-nvme-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="nvme-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-nvme-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="nvme-title" class="drive-guide-title">
        ${t('nvme.title', 'NVMe health & wear endurance')}
      </h2>
      <p class="dr-intro">
        ${t('nvme.intro', 'Inspect NVMe controller wear level, spare blocks, media errors, lifetime bytes written, and PCIe link width without waking spinning drives.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-nvme-close]')?.addEventListener('click', close);
    dlg.querySelector('#nvme-refresh')?.addEventListener('click', () => load());

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#nvme-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#nvme-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderControllers(filterNvmeControllers(state.controllers || [], query))}`;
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
