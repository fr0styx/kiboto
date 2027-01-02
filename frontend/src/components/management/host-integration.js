/** Companion only. A snapshot on entry or Refresh, independent of the live hardware cards. */
import { api } from '../../api.js';
import { formatDateTime } from '../../format.js';
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { mayUse } from '../../route-access.js';
import { uiButton } from '../../ui/primitives.js';
import '../../styles/host-integration-lazy.css';

const hosts = new Map([
  ['unraid', 'Unraid'],
  ['truenas', 'TrueNAS'],
  ['proxmox', 'Proxmox VE'],
  ['fygoos', 'FygoOS'],
  ['zettos', 'ZettOS'],
  ['ugos', 'UGOS'],
  ['generic_linux', 'Linux'],
]);

function row(label, value, hint = '', tone = '') {
  return html`<div class="host-int-row">
    <dt>${label}</dt>
    <dd class="kb-state ${tone}">${value}</dd>
    ${hint && html`<dd class="kb-muted">${hint}</dd>`}
  </div>`;
}

function connection(label, status, guidance, detected = false) {
  if (status === 'connected') return row(label, t('net.connected', 'Connected'), '', 'kb-state--ok');
  if (status === 'detected' && detected) return row(label, t('hostint.detected', 'Detected'), '', 'kb-state--ok');
  if (status === 'denied') return row(label, t('hostint.denied', 'Permission denied'), guidance, 'host-int-warn');
  if (status === 'missing') return row(label, t('hostint.missing', 'Not detected'), guidance);
  if (status === 'offline') return row(label, t('hostint.offline', 'No response'), guidance, 'host-int-warn');
  return row(label, t('appst.unknown', 'Unknown'), guidance);
}

function powerRows(data) {
  const monitoring = t('hostint.monitoring', 'UPS monitoring');
  const shutdown = t('hostint.shutdown', 'Automatic shutdown');
  const reading = !data.stale && data.ups === 'reading';
  const owner = new Map([
    ['unraid', 'Unraid'],
    ['truenas', 'TrueNAS'],
    ['kiboto', 'Kiboto'],
  ]).get(data.shutdown);
  const expected = ['unraid', 'truenas'].includes(data.platform) ? data.platform : 'kiboto';
  const verified = reading && hosts.has(data.platform) && data.shutdown === expected;
  const guidance = t('hostint.power_help', 'Open Power to check the UPS connection and who can shut down the server.');
  const ups = reading
    ? row(monitoring, t('hostint.reading', 'Receiving readings'), '', 'kb-state--ok')
    : data.ups === 'off'
      ? row(monitoring, t('prot.off', 'Off'))
      : connection(monitoring, data.ups, '');
  return html`${ups}${
    verified
      ? row(shutdown, t('hostint.verified', '{name} · Verified', { name: owner }), '', 'kb-state--ok')
      : row(
          shutdown,
          t('hostint.unverified', 'Not verified'),
          guidance,
          data.shutdown === 'failed' ? 'host-int-warn' : ''
        )
  }`;
}

function snapshot(data) {
  const unknown = t('appst.unknown', 'Unknown');
  const host = hosts.get(data.platform);
  const observer = data.storage === 'host';
  const active = data.storage === 'kiboto';
  const version = data.version || t('hostint.no_version', 'Version unknown');
  const storage = observer
    ? t('hostint.host_storage', 'Use the host to create pools and manage shared folders.')
    : active
      ? t('hostint.local_storage', 'Kiboto can create pools and manage shared folders.')
      : t('hostint.storage_help', 'Open Storage to check which pools and folders Kiboto can see.');
  const denied = [data.vm, data.docker, data.ups].includes('denied');
  const stamp = data.checked_at
    ? formatDateTime(data.checked_at, { dateStyle: 'medium', timeStyle: 'medium' }, unknown)
    : unknown;
  return html`<div class="host-int-top">
      <strong>${host ? `${host} · ${version}` : t('hostint.no_host', 'Host unknown')}</strong>
      <span class="kb-muted">${t('hostint.checked', 'Last successful check · {time}', { time: stamp })}</span>
    </div>
    ${data.stale && html`<p class="host-int-warn">${t('hostint.stale', 'These readings are out of date. Refresh when the server is responding again.')}</p>`}
    ${denied && html`<p class="kb-muted">${t('hostint.access', 'Some optional permissions are missing. Allow access only for features you use.')}</p>`}
    <dl>
      ${row(t('hostint.compat', 'Compatibility'), observer ? t('hostint.observer', 'Host-managed storage') : active ? t('hostint.active', 'Kiboto-managed storage') : unknown, storage)}
      ${connection(t('jobs.kind_docker_cleanup', 'Docker'), data.docker, t('hostint.docker_help', 'For app management, check Docker and its socket permissions on the host.'))}
      ${connection(t('hostint.vm', 'VM acceleration (KVM)'), data.vm, t('hostint.vm_help', 'Open Virtual Machines to check whether Kiboto can use KVM.'))}
      ${connection(t('hostint.devices', 'Drive visibility'), data.devices, t('hostint.device_help', 'For drive health readings, check which drives the host shares with Kiboto.'), true)}
      ${powerRows(data)}
    </dl>`;
}

export async function loadHostIntegration() {
  const root = document.getElementById('hw-host-integration');
  if (!root) return;
  const edition = document.documentElement.dataset.edition;
  if (!mayUse(['system:config']) || (edition && edition !== 'companion')) {
    root.hidden = true;
    root.replaceChildren();
    return;
  }
  root.innerHTML = html`<div class="host-int-head">
    <h3 class="account-h" id="host-integration-title">${t('hostint.title', 'Host integration')}</h3>
    ${raw(uiButton({ label: t('common.refresh', 'Refresh'), small: true }))}
  </div>
  <div class="kb-card kb-card--boxed" role="status"></div>`;
  const body = /** @type {HTMLElement} */ (root.querySelector('[role="status"]'));
  const refresh = /** @type {HTMLButtonElement} */ (root.querySelector('button'));
  root.hidden = edition !== 'companion';
  async function read() {
    if (!mayUse(['system:config'])) {
      root.hidden = true;
      root.replaceChildren();
      return;
    }
    if (refresh.getAttribute('aria-disabled') === 'true') return;
    refresh.setAttribute('aria-disabled', 'true');
    body.textContent = t('ui.checking', 'Checking…');
    try {
      const data = await api.get('/api/system/host-integration', { cache: 'no-store' });
      if (!root.contains(body)) return;
      root.hidden = data?.edition !== 'companion' || !mayUse(['system:config']);
      if (!root.hidden) body.innerHTML = snapshot(data);
    } catch {
      body.textContent = t('hostint.retry', 'Couldn’t load the host checks. Check your connection and refresh.');
    } finally {
      refresh.removeAttribute('aria-disabled');
    }
  }
  refresh.addEventListener('click', read);
  await read();
}
