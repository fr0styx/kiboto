/**
 * This machine, on a machine set up for Kiboto: its parts are drawn where each belongs in Settings
 * (setui-b): the system disk on System › About, its clock on System › Date and time, SSH on
 * Security, virtual machines on the home network on Network, CPU power mode on Hardware & power ›
 * Power, the services on System › Services, the Diagnostics list (diag-tools.js) and the boot
 * copies on System › Start from before an update. Where Kiboto is a guest (Unraid, a Docker host)
 * every part stays hidden, with the System pages that only hold them: all of that belongs to the host.
 */
import { api } from '../../api.js';
import { t } from '../../i18n.js';
import { escapeHtml, formatBytes } from '../../utils.js';
import { NOT_HERE, mark } from '../../hide-marks.js';
import { diagListHtml, wireDiagList } from './diag-tools.js';

/** The line under "Set the clock from the internet". */
export function clockStatus(clock) {
  if (!clock || !clock.can) return t('machine.clock_cannot', 'This machine has nothing that sets its clock.');
  if (!clock.automatic) return t('machine.clock_off', 'Off: the clock is not checked and can drift.');
  return clock.in_step
    ? t('machine.clock_in_step', 'On: the clock is in step.')
    : t('machine.clock_waiting', 'On: waiting for the first answer.');
}

/** The line under "Virtual machines on the home network". */
export function bridgeStatus(bridge) {
  if (!bridge || !bridge.can)
    return t('machine.bridge_cannot', "This machine's network is set up outside Kiboto, so Kiboto leaves it alone.");
  return bridge.on
    ? t('machine.bridge_on', 'On: virtual machines get an address on your home network, through {port}.', {
        port: bridge.port || '-',
      })
    : t('machine.bridge_off', 'Off: virtual machines reach the network through this machine only.');
}

/** The line under "Command line over the network (SSH)". */
/** Whether a password signs in over SSH (a machine installed from Kiboto's image only). */
export function sshPasswordsStatus(on) {
  return on
    ? t('machine.ssh_passwords_on', "On: a password signs in over SSH, root's too.")
    : t(
        'machine.ssh_passwords_off',
        'Off: only a key signs in over SSH. Kiboto turned password sign-in off at its first sign-in.'
      );
}

export function sshStatus(ssh) {
  if (!ssh || !ssh.installed) return t('machine.ssh_missing', 'SSH is not installed on this machine.');
  return ssh.on
    ? t('machine.ssh_on', 'On: someone with an account on this machine can sign in to its command line.')
    : t('machine.ssh_off', 'Off: the command line can be used only at the machine itself.');
}

/** How full the system disk is, and what is (not) on it; "" when it could not be read. */
export function systemDiskStatus(disk) {
  if (!disk || !disk.total_bytes) return '';
  return t(
    'machine.system_disk_status',
    "{free} free of {total}. It holds the system and Kiboto's settings; shared folders and apps live on the pools.",
    { free: formatBytes(disk.free_bytes || 0), total: formatBytes(disk.total_bytes) }
  );
}

function row(id, icon, title, status, on, usable) {
  const label = on ? t('nas_name.btn_on', 'On') : t('nas_name.btn_off', 'Off');
  return `
    <div class="nsv-row-3">
      <div class="nsv-row-4">
        <span class="nsv-fs18" aria-hidden="true">${icon}</span>
        <div>
          <div class="nsv-fs13-bold-strong" id="${id}-title">${escapeHtml(title)}</div>
          <div class="nsv-xs-muted" id="${id}-status">${escapeHtml(status)}</div>
        </div>
      </div>
      <button type="button" class="btn-pill-toggle${on ? ' active' : ''}" id="${id}-toggle" aria-pressed="${on ? 'true' : 'false'}" aria-labelledby="${id}-title ${id}-toggle"${usable ? '' : ' disabled'}>${escapeHtml(label)}</button>
    </div>`;
}

const ERR = '<div class="ddns-error" data-machine-error role="alert" hidden></div>';

/** The parts of This machine by the mount each is drawn into ("" for a part with nothing to say). */
export function machineParts(st) {
  const clock = st.clock || {};
  const ssh = st.ssh || {};
  const disk = systemDiskStatus(st.system_disk);
  const zone = st.time_zone ? t('machine.zone', 'Time zone: {zone}.', { zone: st.time_zone }) : '';
  return {
    'machine-card': disk
      ? `<div class="nsv-row-4">
      <span class="nsv-fs18" aria-hidden="true">💽</span>
      <div>
        <div class="nsv-fs13-bold-strong">${escapeHtml(t('machine.system_disk', 'System disk'))}</div>
        <div class="nsv-xs-muted" id="machine-system-disk">${escapeHtml(disk)}</div>
      </div>
    </div>`
      : '',
    'machine-clock-mount': `${zone ? `<div class="nsv-xs-muted-2" id="machine-called">${escapeHtml(zone)}</div>` : ''}
    ${row('machine-clock', '🕒', t('machine.clock', 'Set the clock from the internet'), clockStatus(clock), Boolean(clock.automatic), Boolean(clock.can))}
    ${
      clock.can
        ? `<div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('ntp.card_hint', 'See live NTP offset or choose custom time servers.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-ntp-btn">${escapeHtml(t('ntp.btn_label', 'Time servers'))}</button></div>`
        : ''
    }${ERR}`,
    'machine-ssh-mount': `${row('machine-ssh', '⌨️', t('machine.ssh', 'Command line over the network (SSH)'), sshStatus(ssh), Boolean(ssh.on), Boolean(ssh.installed))}
    ${typeof st.ssh_passwords === 'boolean' ? row('machine-ssh-passwords', '🔑', t('machine.ssh_passwords', 'Sign in over SSH with a password'), sshPasswordsStatus(st.ssh_passwords), st.ssh_passwords, Boolean(ssh.installed)) : ''}
    ${ssh.installed && typeof st.ssh_passwords === 'boolean' ? `<div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('ssha.card_hint', 'Sign in over SSH with a key, as an administrator account of its own (kibadmin), never as root.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-ssh-keys-btn">${escapeHtml(t('ssha.btn_label', 'SSH keys'))}</button></div>` : ''}${ERR}`,
    'machine-bridge-mount': `${row('machine-bridge', '🖧', t('machine.bridge', 'Virtual machines on the home network'), bridgeStatus(st.bridge), Boolean(st.bridge?.on), Boolean(st.bridge?.can))}${ERR}`,
    'machine-services-mount': `<div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hsvc.card_hint', 'Check background NAS services, view journal logs, or restart a service.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-services-btn">${escapeHtml(t('hsvc.btn_label', 'System services'))}</button></div>`,
    'machine-power-mount': `<div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('pp.card_hint', 'Tune CPU frequency scaling between quiet power saving and peak performance.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-power-btn">${escapeHtml(t('pp.btn_label', 'Power mode'))}</button></div>`,
    'machine-diag-mount': String(diagListHtml()),
    'machine-boot-mount': `<div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hbe.card_hint', 'Copies of the system kept before updates, to start from if one goes wrong.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-boot-envs-btn">${escapeHtml(t('hbe.btn_label', 'Boot environments'))}</button></div>`,
  };
}

/** The elements the parts are drawn into: `mount` for the system disk, the rest by their ids. */
function partMounts(mount) {
  return Object.keys(machineParts({})).map((id) => [
    id,
    id === 'machine-card' ? mount : /** @type {HTMLElement | null} */ (document.getElementById(id)),
  ]);
}

/** Draws each part into its mount and wires it; returns the state shown (null when it could not be read). */
export async function renderMachineCard(mount = document.getElementById('machine-card')) {
  let st = null;
  try {
    st = await api.get('/api/system/machine');
  } catch {
    st = null; // an older server, or no right to see it: no card
  }
  const managed = Boolean(st && st.managed);
  // the System pages that only hold This machine's parts show on a machine set up for Kiboto
  document.querySelectorAll('[data-machine-only]').forEach((el) => mark(el, NOT_HERE, !managed));
  const parts = managed ? machineParts(st) : {};
  const shown = [];
  for (const [id, el] of partMounts(mount)) {
    if (!el) continue;
    const markup = parts[id] || '';
    el.hidden = !markup;
    el.innerHTML = markup;
    if (markup) shown.push(el);
  }
  if (!managed || !shown.length) return st;
  const $ = (id) => /** @type {any} */ (shown.map((el) => el.querySelector(`#${id}`)).find(Boolean) || null);
  const errorIn = (id) => $(id)?.closest('.nsv-col-box')?.querySelector('[data-machine-error]');
  const send = async (body, from) => {
    try {
      await api.put('/api/system/machine', body);
    } catch (e) {
      if (/** @type {any} */ (e)?.error === 'cancelled') return;
      const err = errorIn(from);
      if (!err) return;
      err.textContent =
        e instanceof Error && e.message ? e.message : t('machine.failed', 'The machine did not take the change.');
      err.hidden = false;
      return;
    }
    await renderMachineCard(mount);
  };
  wireDiagList(/** @type {HTMLElement | undefined} */ (shown.find((el) => el.id === 'machine-diag-mount')));
  $('machine-clock-toggle')?.addEventListener('click', () =>
    send({ clock_automatic: !st.clock.automatic }, 'machine-clock-toggle')
  );
  $('machine-boot-envs-btn')?.addEventListener('click', async () => {
    const { openBootEnvironmentsDialog } = await import('./boot-envs-dialog.js');
    openBootEnvironmentsDialog();
  });
  $('machine-power-btn')?.addEventListener('click', async () => {
    const { openPowerProfileDialog } = await import('./power-profile-dialog.js');
    openPowerProfileDialog();
  });
  $('machine-services-btn')?.addEventListener('click', async () => {
    const { openServicesDialog } = await import('./services-dialog.js');
    openServicesDialog();
  });
  $('machine-ntp-btn')?.addEventListener('click', async () => {
    const { openNtpDialog } = await import('./ntp-dialog.js');
    openNtpDialog(() => renderMachineCard(mount));
  });
  $('machine-ssh-keys-btn')?.addEventListener('click', async () => {
    const { openSshKeysDialog } = await import('./ssh-admin-keys.js');
    openSshKeysDialog();
  });
  $('machine-ssh-toggle')?.addEventListener('click', () => send({ ssh: !st.ssh.on }, 'machine-ssh-toggle'));
  $('machine-ssh-passwords-toggle')?.addEventListener('click', () =>
    send({ ssh_passwords: !st.ssh_passwords }, 'machine-ssh-passwords-toggle')
  );
  // a bridge changes where the machine's address lives: a trial, kept or undone like an address change
  $('machine-bridge-toggle')?.addEventListener('click', async () => {
    try {
      const trial = await api.post('/api/network/host/bridge', { on: !st.bridge?.on });
      const m = await import('./net-trial.js');
      m.showNetTrial(trial, () => renderMachineCard(mount));
    } catch (e) {
      const err = errorIn('machine-bridge-toggle');
      if (!err) return;
      err.textContent =
        e instanceof Error && e.message ? e.message : t('machine.failed', 'The machine did not take the change.');
      err.hidden = false;
    }
  });
  return st;
}
