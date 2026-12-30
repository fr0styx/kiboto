/**
 * Read-only Linux network routing table (`ip route`) and ARP/NDP LAN neighbor cache (`ip neigh`) dialog.
 * Loaded on demand from the Network tab in Management.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { openCanvasDialog, closeCanvasDialog } from '../kb-dialog.js';

/** Filters route rows by search query. */
export function filterRoutes(routes, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return routes || [];
  return (routes || []).filter(
    (r) =>
      String(r.destination || '')
        .toLowerCase()
        .includes(q) ||
      String(r.gateway || '')
        .toLowerCase()
        .includes(q) ||
      String(r.interface || '')
        .toLowerCase()
        .includes(q) ||
      String(r.source || '')
        .toLowerCase()
        .includes(q) ||
      String(r.protocol || '')
        .toLowerCase()
        .includes(q)
  );
}

/** Filters ARP/NDP neighbor rows by search query. */
export function filterNeighbors(neighbors, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return neighbors || [];
  return (neighbors || []).filter(
    (n) =>
      String(n.ip || '')
        .toLowerCase()
        .includes(q) ||
      String(n.mac || '')
        .toLowerCase()
        .includes(q) ||
      String(n.interface || '')
        .toLowerCase()
        .includes(q) ||
      String(n.state || '')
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

function renderRoutes(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('nnb.no_routes', 'No matching routing table entries found.')}</p>`;
  }
  return rows.map((r) => {
    const via = r.gateway ? ` via ${r.gateway}` : '';
    const meta = [
      r.family ? r.family.toUpperCase() : '',
      r.interface ? r.interface : '',
      r.protocol ? r.protocol : '',
      r.source ? `src ${r.source}` : '',
      r.metric != null ? `metric ${r.metric}` : '',
      r.linkdown ? t('nnb.linkdown', 'link down') : '',
    ]
      .filter(Boolean)
      .join(' · ');
    return html`<div class="cpool-box">
      <p>
        <code>${r.destination}${via}</code>
      </p>
      <p class="cpool-xs-bold-muted">${meta}</p>
    </div>`;
  });
}

function renderNeighbors(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('nnb.no_neighbors', 'No matching ARP/NDP LAN neighbors found.')}</p>`;
  }
  return rows.map(
    (n) => html`<div class="cpool-box">
      <p>
        <code>${n.ip}</code> · <strong>${n.mac || t('nnb.no_mac', 'No MAC')}</strong>
      </p>
      <p class="cpool-xs-bold-muted">
        ${n.interface || '-'} · ${n.state} · ${(n.family || 'ipv4').toUpperCase()}
      </p>
    </div>`
  );
}

/**
 * Opens the network routing table & LAN neighbors dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openNetNeighborsDialog() {
  document.getElementById('net-neighbors-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'net-neighbors-dialog';
  dlg.className = 'kb-sheet kb-sheet--side';
  dlg.dataset.sheet = 'side';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'nnb-title');

  const close = () => closeDialog(dlg);
  let tab = 'routes';
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/network/diagnostics/neighbors');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const routes = Array.isArray(data?.routes) ? data.routes : [];
    const neighbors = Array.isArray(data?.neighbors) ? data.neighbors : [];
    const listContent =
      tab === 'routes' ? renderRoutes(filterRoutes(routes, query)) : renderNeighbors(filterNeighbors(neighbors, query));

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('nnb.unavailable', 'Routing and neighbor table inspection (iproute2) is not available here.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-nnb-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('nnb.summary_label', 'Kernel tables:')}</strong>
                ${t(
                  'nnb.summary_counts',
                  '{routes, plural, one {# route} other {# routes}} · {neigh, plural, one {# LAN neighbor} other {# LAN neighbors}} · {reach, plural, one {# reachable} other {# reachable}}',
                  {
                    routes: Number(data.route_count || 0),
                    neigh: Number(data.neighbor_count || 0),
                    reach: Number(data.reachable_count || 0),
                  }
                )}
              </p>
            </div>
            <div class="drive-guide-actions">
              <button
                type="button"
                class="btn-pill-toggle is-small${tab === 'routes' ? ' is-primary' : ''}"
                data-nnb-tab="routes"
              >
                ${t('nnb.tab_routes', 'Routes')}
              </button>
              <button
                type="button"
                class="btn-pill-toggle is-small${tab === 'neighbors' ? ' is-primary' : ''}"
                data-nnb-tab="neighbors"
              >
                ${t('nnb.tab_neighbors', 'ARP / LAN neighbors')}
              </button>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="nnb-filter">${t('nnb.filter_label', 'Filter')}</label>
              <input
                id="nnb-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('nnb.filter_placeholder', 'Search IP, subnet, gateway, MAC address, or interface...')}"
              />
            </div>
            <div id="nnb-list">${listContent}</div>
            <p class="fw-error" id="nnb-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="nnb-refresh">${t('nnb.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-nnb-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="nnb-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-nnb-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<header class="kb-dialog-head kb-sheet-head">
        <span class="kb-dialog-icon" aria-hidden="true"><svg class="ic" aria-hidden="true"><use href="#i-net"/></svg></span>
        <div class="kb-dialog-titles">
          <h2 id="nnb-title" class="kb-dialog-title">${t('nnb.title', 'Routing table & LAN neighbors')}</h2>
          <p class="kb-dialog-sub">${t('nnb.intro', 'Inspect active IPv4/IPv6 kernel routes, default gateways, Docker/VLAN subnets, and cached ARP/NDP LAN neighbors.')}</p>
        </div>
        <button type="button" class="kb-dialog-close" data-dialog-close aria-label="${t('common.close', 'Close')}">×</button>
      </header>
      <div class="kb-dialog-body kb-sheet-body">${bodyHtml}</div>`;

    dlg.querySelector('[data-nnb-close]')?.addEventListener('click', close);
    dlg.querySelector('#nnb-refresh')?.addEventListener('click', () => load());

    dlg.querySelectorAll('[data-nnb-tab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        tab = /** @type {HTMLElement} */ (btn).dataset.nnbTab || 'routes';
        draw(state);
      });
    });

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#nnb-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#nnb-list');
      if (!listEl || !state) return;
      listEl.innerHTML =
        tab === 'routes'
          ? html`${renderRoutes(filterRoutes(state.routes || [], query))}`
          : html`${renderNeighbors(filterNeighbors(state.neighbors || [], query))}`;
    });
  };

  // Backdrop click, [data-dialog-close], and Escape cancel are handled by openCanvasDialog().

  showDialog(dlg);
  await load();
  return dlg;
}
