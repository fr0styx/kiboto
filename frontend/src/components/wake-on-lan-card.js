/**
 * Wake-on-LAN on the Power page, beside the night schedule and drive sleep: each wired port's
 * switch and the address a wake app needs. The same switch is in Network's port settings; this
 * puts it where people look for power. Where the host's own settings decide (Kiboto beside
 * another system), the switches are shown read-only with a line saying so.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { escapeHtml } from '../utils.js';

/** The ports worth showing: real network cards, not bridges or virtual ones. */
export function wiredPorts(topology) {
  const list = (topology && topology.physical_interfaces) || [];
  return list.filter((p) => p && p.name && !/^(lo|docker|veth|br-|virbr|vnet|tap|tun|wg|tailscale)/.test(p.name));
}

/** One port's line: whether it can wake the NAS, and its state. */
export function portState(port) {
  if (!port.wol_supported) return t('wolc.cannot', 'This network card can’t wake this Kiboto.');
  return port.wol_enabled ? t('wolc.on', 'Wakes this Kiboto on a magic packet.') : t('wolc.off', 'Off');
}

function row(port, canChange) {
  const id = `wolc-${port.name}`;
  const label = port.alias ? `${port.alias} (${port.name})` : port.name;
  const disabled = !canChange || !port.wol_supported ? ' disabled' : '';
  const mac = port.mac
    ? `<span class="wolc-mac"><code>${escapeHtml(port.mac)}</code> <button type="button" class="btn-pill-toggle is-small wolc-copy" data-mac="${escapeHtml(port.mac)}">${escapeHtml(t('wolc.copy', 'Copy'))}</button></span>`
    : '';
  return `
    <div class="wolc-row" data-port="${escapeHtml(port.name)}">
      <label class="wolc-switch" for="${escapeHtml(id)}">
        <input type="checkbox" class="sth-switch" role="switch" id="${escapeHtml(id)}" data-port="${escapeHtml(port.name)}"${port.wol_enabled ? ' checked' : ''}${disabled}>
        <span class="wolc-name">${escapeHtml(label)}</span>
      </label>
      <span class="wolc-state">${escapeHtml(portState(port))}</span>
      ${mac}
    </div>`;
}

function html(ports, canChange) {
  const rows = ports.length
    ? ports.map((p) => row(p, canChange)).join('')
    : `<p class="fw-status">${escapeHtml(t('wolc.none', 'No wired network ports were found.'))}</p>`;
  const host = canChange
    ? ''
    : `<p class="fw-status">${escapeHtml(t('wolc.host_decides', 'On this machine its own system decides Wake-on-LAN; Kiboto shows what is set.'))}</p>`;
  return `
    <div class="fw-head">
      <div>
        <h3 class="account-h" id="wolc-title">${escapeHtml(t('wolc.title', 'Wake-on-LAN'))}</h3>
        <p class="fw-status">${escapeHtml(t('wolc.help', 'Switch this Kiboto on from your phone or computer with a wake app, using the port’s address below. Works from sleep and from off.'))}</p>
      </div>
    </div>
    ${host}
    <div class="wolc-list">${rows}</div>
    <p class="fw-why">${escapeHtml(t('wolc.bios', 'Waking from off also needs Wake on LAN (or PCIe PME) turned on in the computer’s BIOS, and ErP/EuP power saving turned off.'))}</p>
    <div class="fw-error" id="wolc-error" role="alert" hidden></div>`;
}

async function loadPorts() {
  const [caps, topology] = await Promise.all([api.get('/api/network/capabilities'), api.get('/api/network/topology')]);
  const canChange = Boolean(caps && caps.can_change && caps.can_change.wake_on_lan);
  const ports = await Promise.all(
    wiredPorts(topology).map(async (p) => {
      try {
        const cfg = await api.get(`/api/network/port/${encodeURIComponent(p.name)}`);
        return { ...p, wol_supported: Boolean(cfg.wol_supported), wol_enabled: Boolean(cfg.wol_enabled) };
      } catch {
        return { ...p, wol_supported: false, wol_enabled: false };
      }
    })
  );
  return { ports, canChange };
}

export async function renderWakeOnLanCard(mount = document.getElementById('wake-on-lan-card')) {
  if (!mount) return null;
  let st;
  try {
    st = await loadPorts();
  } catch {
    mount.hidden = true; // no rights to the network, or it could not be read
    return null;
  }
  mount.innerHTML = html(st.ports, st.canChange);
  mount.hidden = false;
  const err = /** @type {HTMLElement} */ (mount.querySelector('#wolc-error'));
  mount.querySelectorAll('input[data-port]').forEach((el) => {
    const box = /** @type {HTMLInputElement} */ (el);
    box.addEventListener('change', async () => {
      err.hidden = true;
      box.disabled = true;
      try {
        await api.post(`/api/network/port/${encodeURIComponent(box.dataset.port || '')}`, {
          wol_enabled: box.checked,
        });
        await renderWakeOnLanCard(mount);
      } catch (e) {
        box.checked = !box.checked;
        box.disabled = false;
        err.textContent = e instanceof Error ? e.message : String(e);
        err.hidden = false;
      }
    });
  });
  mount.querySelectorAll('.wolc-copy').forEach((el) => {
    const btn = /** @type {HTMLButtonElement} */ (el);
    btn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(btn.dataset.mac || '');
        btn.textContent = t('wolc.copied', 'Copied');
      } catch {
        /* no clipboard here: the address is on screen to copy by hand */
      }
    });
  });
  return st;
}
