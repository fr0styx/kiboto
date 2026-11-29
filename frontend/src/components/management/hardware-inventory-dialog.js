/**
 * PCIe & USB hardware inventory dialog (drivers, IOMMU groups, attached USB devices).
 * Loaded on demand from the "This machine" card.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Filters PCIe or USB device rows by case-insensitive substring match across key fields. */
export function filterHardwareDevices(items, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return items;
  return items.filter((item) =>
    Object.values(item || {}).some((v) =>
      String(v || '')
        .toLowerCase()
        .includes(q)
    )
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

/**
 * Opens the PCIe & USB Hardware Inventory dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openHardwareInventoryDialog() {
  document.getElementById('machine-hw-inventory-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-hw-inventory-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'hwi-title');

  const close = () => closeDialog(dlg);
  let activeTab = 'pci';
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/hardware-inventory');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const renderList = (data) => {
    if (activeTab === 'pci') {
      const list = filterHardwareDevices(Array.isArray(data?.pci_devices) ? data.pci_devices : [], query);
      if (!list.length) return html`<p class="dr-intro">${t('hwi.no_pci', 'No matching PCIe devices found.')}</p>`;
      return list.map((d) => {
        const meta = [
          d.slot,
          d.driver ? t('hwi.driver', 'Driver: {drv}', { drv: d.driver }) : '',
          d.iommu_group ? t('hwi.iommu', 'IOMMU group {grp}', { grp: d.iommu_group }) : '',
        ]
          .filter(Boolean)
          .join(' · ');
        return html`<div class="cpool-box">
          <p><strong>${d.device_class || 'PCI'}</strong> · ${d.vendor ? `${d.vendor} ` : ''}${d.device}</p>
          <p class="cpool-xs-bold-muted">${meta}</p>
        </div>`;
      });
    }
    const list = filterHardwareDevices(Array.isArray(data?.usb_devices) ? data.usb_devices : [], query);
    if (!list.length) return html`<p class="dr-intro">${t('hwi.no_usb', 'No matching USB devices found.')}</p>`;
    return list.map(
      (u) => html`<div class="cpool-box">
        <p><strong>${u.description}</strong></p>
        <p class="cpool-xs-bold-muted">
          ${t('hwi.usb_meta', 'Bus {bus} Device {dev} · ID {id}', { bus: u.bus, dev: u.device, id: u.usb_id })}
        </p>
      </div>`
    );
  };

  const draw = (data, error = '') => {
    const bodyHtml = data
      ? html`<div class="cpool-box">
            <p>
              <strong>${t('hwi.summary_label', 'Detected hardware:')}</strong>
              ${t(
                'hwi.summary_values',
                '{pci, plural, one {# PCIe device} other {# PCIe devices}} · {usb, plural, one {# USB device} other {# USB devices}}',
                { pci: data.pci_count || 0, usb: data.usb_count || 0 }
              )}
            </p>
          </div>
          <div class="drive-guide-actions">
            <button
              type="button"
              class="btn-pill-toggle is-small${activeTab === 'pci' ? ' is-primary' : ''}"
              data-hwi-tab="pci"
            >
              ${t('hwi.tab_pci', 'PCIe devices')}
            </button>
            <button
              type="button"
              class="btn-pill-toggle is-small${activeTab === 'usb' ? ' is-primary' : ''}"
              data-hwi-tab="usb"
            >
              ${t('hwi.tab_usb', 'USB devices')}
            </button>
          </div>
          <div class="cpool-box">
            <label class="cpool-xs-bold-muted" for="hwi-filter">${t('hwi.filter_label', 'Filter devices')}</label>
            <input
              id="hwi-filter"
              type="search"
              class="tz-select-input cpool-xs-strong-box"
              value="${query}"
              placeholder="${t('hwi.filter_placeholder', 'Search by name, vendor, driver, or ID…')}"
            />
          </div>
          <div id="hwi-list">${renderList(data)}</div>`
      : '';

    dlg.innerHTML = html`<h2 id="hwi-title" class="drive-guide-title">
        ${t('hwi.title', 'Hardware inventory')}
      </h2>
      <p class="dr-intro">
        ${t('hwi.intro', 'Inspect attached PCIe cards (with kernel drivers and IOMMU groups) and USB peripherals.')}
      </p>
      ${bodyHtml}
      <p class="fw-error" id="hwi-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle is-small" id="hwi-refresh">${t('hwi.refresh', 'Refresh')}</button>
        <button type="button" class="btn-pill-toggle is-primary" data-hwi-close>${t('dg.close', 'Close')}</button>
      </div>`;

    dlg.querySelector('[data-hwi-close]')?.addEventListener('click', close);
    dlg.querySelector('#hwi-refresh')?.addEventListener('click', () => load());
    dlg.querySelectorAll('[data-hwi-tab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        activeTab = /** @type {HTMLElement} */ (btn).dataset.hwiTab || 'pci';
        draw(state);
      });
    });
    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#hwi-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#hwi-list');
      if (listEl && state) listEl.innerHTML = html`${renderList(state)}`;
    });
  };

  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  await load();
  return dlg;
}
