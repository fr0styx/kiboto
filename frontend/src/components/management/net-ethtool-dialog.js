/**
 * NIC hardware offload, ring buffers & driver firmware inspector dialog (`ethtool`).
 * Loaded on demand from Network settings.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { openCanvasDialog, closeCanvasDialog } from '../kb-dialog.js';

/** Filters NIC ethtool entries by interface name, driver, firmware, or PCI bus info. */
export function filterEthtoolInterfaces(rows, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return rows || [];
  return (rows || []).filter(
    (n) =>
      String(n.name || '')
        .toLowerCase()
        .includes(q) ||
      String(n.driver || '')
        .toLowerCase()
        .includes(q) ||
      String(n.firmware || '')
        .toLowerCase()
        .includes(q) ||
      String(n.bus_info || '')
        .toLowerCase()
        .includes(q)
  );
}

function showDialog(dlg) {
  document.body.appendChild(dlg);
  openCanvasDialog(dlg, { onClose: () => dlg.remove() });
}

function closeDialog(dlg) {
  closeCanvasDialog(dlg);
  dlg.remove();
}

function formatOffloads(offloads) {
  const entries = Object.entries(offloads && typeof offloads === 'object' ? offloads : {});
  if (!entries.length) return '';
  return entries.map(([k, v]) => `${k.replace(/-offload$/, '').replace(/-checksumming$/, '-csum')}: ${v}`).join(' · ');
}

function renderInterfaces(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('neth.empty', 'No matching network interfaces found.')}</p>`;
  }
  return rows.map((n) => {
    const speed = Number(n.speed_mbps || 0) > 0 ? `${n.speed_mbps} Mbps` : t('neth.speed_unknown', 'Link down');
    const drvParts = [
      n.driver ? `${t('neth.driver', 'Driver')} ${n.driver}` : '',
      n.firmware ? `FW ${n.firmware}` : '',
      n.bus_info ? n.bus_info : '',
    ].filter(Boolean);
    const r = n.rings && typeof n.rings === 'object' ? n.rings : {};
    const ringText =
      r.rx_max || r.tx_max
        ? t('neth.rings', 'Rings RX {rx}/{rxMax} · TX {tx}/{txMax}', {
            rx: Number(r.rx_current || 0),
            rxMax: Number(r.rx_max || 0),
            tx: Number(r.tx_current || 0),
            txMax: Number(r.tx_max || 0),
          })
        : '';
    const offloadText = formatOffloads(n.offloads);

    return html`<div class="cpool-box">
      <p>
        <code>${n.name}</code> · <strong>${speed}</strong> · MTU ${Number(n.mtu || 0)} (${n.operstate || 'unknown'})
      </p>
      ${drvParts.length ? html`<p class="cpool-xs-bold-muted">${drvParts.join(' · ')}</p>` : ''}
      ${ringText ? html`<p class="cpool-xs-bold-muted">${ringText}</p>` : ''}
      ${offloadText ? html`<p class="cpool-xs-bold-muted">${offloadText}</p>` : ''}
      ${n.hint ? html`<p class="cpool-xs-bold-muted">${n.hint}</p>` : ''}
    </div>`;
  });
}

/**
 * Opens the NIC hardware offloads, ring buffers & driver firmware dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openNetEthtoolDialog() {
  document.getElementById('net-ethtool-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'net-ethtool-dialog';
  dlg.className = 'kb-sheet kb-sheet--side';
  dlg.dataset.sheet = 'side';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'neth-title');

  const close = () => closeDialog(dlg);
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/network/diagnostics/ethtool');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const ifaces = Array.isArray(data?.interfaces) ? data.interfaces : [];
    const filtered = filterEthtoolInterfaces(ifaces, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('neth.unavailable', 'NIC hardware offload telemetry is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-neth-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('neth.summary_label', 'Detected interfaces:')}</strong>
                ${t('neth.summary_counts', '{n, plural, one {# interface} other {# interfaces}}', { n: ifaces.length })}
                ${
                  data.ethtool_present
                    ? ` · ${t('neth.ethtool_yes', 'ethtool active')}`
                    : ` · ${t('neth.ethtool_no', 'sysfs fallback (ethtool not installed)')}`
                }
              </p>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="neth-filter">${t('neth.filter_label', 'Filter')}</label>
              <input
                id="neth-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('neth.filter_placeholder', 'Search interface, driver, or PCI bus...')}"
              />
            </div>
            <div id="neth-list">${renderInterfaces(filtered)}</div>
            <p class="fw-error" id="neth-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="neth-refresh">${t('neth.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-neth-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="neth-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-neth-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<header class="kb-dialog-head kb-sheet-head">
        <span class="kb-dialog-icon" aria-hidden="true"><svg class="ic" aria-hidden="true"><use href="#i-net"/></svg></span>
        <div class="kb-dialog-titles">
          <h2 id="neth-title" class="kb-dialog-title">${t('neth.title', 'NIC offloads, rings & firmware')}</h2>
          <p class="kb-dialog-sub">${t('neth.intro', 'Inspect NIC driver firmware, RX/TX ring buffer sizes, and hardware offloads (TSO, GSO, GRO, checksum) for multi-gigabit NAS tuning.')}</p>
        </div>
        <button type="button" class="kb-dialog-close" data-dialog-close aria-label="${t('common.close', 'Close')}">×</button>
      </header>
      <div class="kb-dialog-body kb-sheet-body">${bodyHtml}</div>`;

    dlg.querySelector('[data-neth-close]')?.addEventListener('click', close);
    dlg.querySelector('#neth-refresh')?.addEventListener('click', () => load());

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#neth-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#neth-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderInterfaces(filterEthtoolInterfaces(state.interfaces || [], query))}`;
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
