/**
 * Kiboto - Network Manager & Ports Inspector
 * Modular controller for host network adapters, virtual switching, and listening socket inspection.
 */
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { addLateIcons } from '../icons/late-icons.js';

addLateIcons(); // an app's port line has an icon not in the first load (budgetmv)

let _cachedPorts = [];
let _portsBound = false;

export async function fetchListeningPorts() {
  try {
    const res = await api.get('/api/network/ports/listening');
    _cachedPorts = res && res.ports ? res.ports : [];
    renderListeningPortsTable(_cachedPorts);
    return _cachedPorts;
  } catch (err) {
    console.debug('[NetworkManager] Error fetching listening ports:', err);
    const tbody = document.getElementById('net-listening-ports-tbody');
    if (tbody) {
      tbody.innerHTML = `<tr><td colspan="6" style="text-align: center; color: var(--crit); padding: 18px;">${escapeHtml(t('nmx.failed', 'Failed to load listening ports: {error}', { error: String(err.message || err) }))}</td></tr>`;
    }
    return [];
  }
}

export function renderListeningPortsTable(ports, filter = '') {
  const tbody = document.getElementById('net-listening-ports-tbody');
  if (!tbody) return;

  const q = (filter || '').toLowerCase().trim();
  const filtered = (ports || []).filter((p) => {
    if (!q) return true;
    return (
      String(p.port).includes(q) ||
      (p.protocol || '').toLowerCase().includes(q) ||
      (p.bind_address || '').toLowerCase().includes(q) ||
      (p.service || '').toLowerCase().includes(q) ||
      (p.container || '').toLowerCase().includes(q)
    );
  });

  if (filtered.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" class="nport-none">${t('nmx.none', 'No port matches the filter.')}</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered
    .map((p) => {
      const isUdp = (p.protocol || '').toLowerCase() === 'udp';
      const protoBadge = `<span class="nport-tag${isUdp ? ' is-udp' : ''}">${isUdp ? 'UDP' : 'TCP'}</span>`;
      // a UDP socket has no "listening" state: it is open (bound) or not
      const stateBadge = `<span class="nport-state">${escapeHtml(isUdp ? t('nmx.open', 'Open') : t('nmx.listening', 'Listening'))}</span>`;
      const containerCol = p.container
        ? `<span class="nport-app"><svg class="ic" aria-hidden="true"><use href="#i-docker"/></svg>${escapeHtml(p.container)}</span>`
        : `<span class="nport-host">${t('nmx.host', 'This Kiboto')}</span>`;

      return `
      <tr data-port="${escapeHtml(String(p.port))}" data-proto="${escapeHtml(String(p.protocol))}">
        <td class="nport-port">:${escapeHtml(String(p.port))}</td>
        <td>${protoBadge}</td>
        <td class="nport-addr">${escapeHtml(String(p.bind_address))}</td>
        <td class="nport-service">${escapeHtml(String(p.service || t('nmx.unknown', 'Unknown')))}</td>
        <td>${containerCol}</td>
        <td class="nport-state-cell">${stateBadge}</td>
      </tr>
    `;
    })
    .join('');
}

export function initNetworkPortsInspector() {
  if (_portsBound) return;
  _portsBound = true;

  const btnRefresh = document.getElementById('btn-refresh-net-ports');
  if (btnRefresh) {
    btnRefresh.addEventListener('click', () => fetchListeningPorts());
  }

  const searchInput = document.getElementById('net-ports-search');
  if (searchInput) {
    searchInput.addEventListener('input', (e) => {
      renderListeningPortsTable(_cachedPorts, /** @type {HTMLInputElement} */ (e.target).value);
    });
  }
}
