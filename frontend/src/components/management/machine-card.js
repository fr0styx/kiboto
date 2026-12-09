/**
 * This machine, on a machine set up for Kiboto: its parts are drawn where each belongs in Settings
 * (setui-b): the system disk on System › About, its clock on System › Date and time, SSH on
 * Security, virtual machines on the home network on Network, CPU power mode on Hardware & power ›
 * Power, the services on System › Services, the inspectors on System › Diagnostics and the boot
 * copies on System › Start from before an update. Where Kiboto is a guest (Unraid, a Docker host)
 * every part stays hidden, with the System pages that only hold them: all of that belongs to the host.
 */
import { api } from '../../api.js';
import { t } from '../../i18n.js';
import { escapeHtml, formatBytes } from '../../utils.js';
import { NOT_HERE, mark } from '../../hide-marks.js';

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
    'machine-diag-mount': `<div id="machine-diag-details">
      <div class="nsv-xs-muted-2">${escapeHtml(t('machine.diag_perf', 'Performance & memory'))}</div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hpr.card_hint', 'Inspect top processes by resident memory (RSS) or cumulative CPU time.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-processes-btn">${escapeHtml(t('hpr.btn_label', 'Processes'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('rp.card_hint', 'Inspect kernel RAM cache, swap/ZRAM, and CPU/memory/I/O stall pressure.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-pressure-btn">${escapeHtml(t('rp.btn_label', 'Memory & PSI'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hvms.card_hint', 'Audit kernel OOM kills, memory reclaim stalls, swap activity, and vm.* tunables.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-vmstat-btn">${escapeHtml(t('hvms.btn_label', 'VM & OOM'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hhpg.card_hint', 'Inspect Transparent HugePages policy, static HugePages, and NUMA memory nodes.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-hugepages-btn">${escapeHtml(t('hhpg.btn_label', 'NUMA & HugePages'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hfd.card_hint', 'Monitor kernel open file descriptors against fs.file-max and top FD holders.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-fd-limits-btn">${escapeHtml(t('hfd.btn_label', 'Open FDs'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hino.card_hint', 'Monitor inotify file watches and kernel AIO limits across running services.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-inotify-btn">${escapeHtml(t('hino.btn_label', 'File watchers'))}</button></div>
      <div class="nsv-xs-muted-2">${escapeHtml(t('machine.diag_hw', 'Hardware & power'))}</div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hwi.card_hint', 'Inspect attached PCIe cards, kernel drivers, IOMMU groups, and USB devices.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-hwi-btn">${escapeHtml(t('hwi.btn_label', 'Hardware'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hpci.card_hint', 'Audit PCIe link speed and lane width for NVMe, HBA, NIC, and GPU bottlenecks.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-pcie-links-btn">${escapeHtml(t('hpci.btn_label', 'PCIe links'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('htz.card_hint', 'Inspect ACPI thermal zones, trip points, and CPU cooling throttling states.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-thermal-zones-btn">${escapeHtml(t('htz.btn_label', 'Thermal zones'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hacp.card_hint', 'Inspect ACPI wakeup devices, Wake-on-LAN readiness, and suspend modes.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-acpi-wakeup-btn">${escapeHtml(t('hacp.btn_label', 'ACPI wakeup'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hirq.card_hint', 'Inspect top NVMe, NIC, and HBA hardware interrupts and CPU IRQ balance.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-irqs-btn">${escapeHtml(t('hirq.btn_label', 'Interrupts'))}</button></div>
      <div class="nsv-xs-muted-2">${escapeHtml(t('machine.diag_boot', 'Storage, boot & schedules'))}</div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hmnt.card_hint', 'Inspect local filesystem space, inode utilization, and read-only mounts.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-mounts-btn">${escapeHtml(t('hmnt.btn_label', 'Mounts & inodes'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hbt.card_hint', 'Inspect systemd boot stages and the slowest startup units.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-boot-btn">${escapeHtml(t('hbt.btn_label', 'Boot profile'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hfu.card_hint', 'Check failed systemd units and error-level boot journal messages.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-failed-units-btn">${escapeHtml(t('hfu.btn_label', 'Failed units'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('htm.card_hint', 'Inspect scheduled systemd maintenance timers (scrubs, TRIM, updates).'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-timers-btn">${escapeHtml(t('htm.btn_label', 'Host timers'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hcr.card_hint', 'Audit scheduled tasks in /etc/crontab, /etc/cron.d, and periodic cron folders.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-cron-btn">${escapeHtml(t('hcr.btn_label', 'Cron jobs'))}</button></div>
      <div class="nsv-xs-muted-2">${escapeHtml(t('machine.diag_sec', 'Kernel & security'))}</div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('kd.card_hint', 'Check BIOS/UEFI firmware info and kernel hardware errors since boot.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-kernel-btn">${escapeHtml(t('kd.btn_label', 'Kernel log'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hmod.card_hint', 'Inspect loaded Linux storage, filesystem, network, and GPU kernel modules.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-modules-btn">${escapeHtml(t('hmod.btn_label', 'Kernel drivers'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hsy.card_hint', 'Inspect live Linux /proc/sys tuning parameters (VM, TCP buffers, inotify).'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-sysctl-btn">${escapeHtml(t('hsy.btn_label', 'Kernel sysctl'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hclk.card_hint', 'Verify active TSC clocksource health and core kernel hardening sysctls.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-clocksource-btn">${escapeHtml(t('hclk.btn_label', 'Clocksource'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hcm.card_hint', 'Audit CPU microcode revision, SMT state, and Spectre/Meltdown mitigations.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-cpu-mitigations-btn">${escapeHtml(t('hcm.btn_label', 'CPU mitigations'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hsec.card_hint', 'Verify TPM 2.0, EFI Secure Boot, CPU AES-NI crypto offload, and hardware RNG.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-hw-security-btn">${escapeHtml(t('hsec.btn_label', 'Hardware security'))}</button></div>
      <div class="nsv-row-3"><span class="nsv-xs-muted">${escapeHtml(t('hlg.card_hint', 'Monitor active terminal sessions and recent accepted or failed SSH logins.'))}</span><button type="button" class="btn-pill-toggle is-small" id="machine-logins-btn">${escapeHtml(t('hlg.btn_label', 'SSH & logins'))}</button></div>
    </div>`,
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
  $('machine-clock-toggle')?.addEventListener('click', () =>
    send({ clock_automatic: !st.clock.automatic }, 'machine-clock-toggle')
  );
  $('machine-pressure-btn')?.addEventListener('click', async () => {
    const { openPressureDialog } = await import('./pressure-dialog.js');
    openPressureDialog();
  });
  $('machine-timers-btn')?.addEventListener('click', async () => {
    const { openTimersDialog } = await import('./timers-dialog.js');
    openTimersDialog();
  });
  $('machine-logins-btn')?.addEventListener('click', async () => {
    const { openLoginsDialog } = await import('./logins-dialog.js');
    openLoginsDialog();
  });
  $('machine-sysctl-btn')?.addEventListener('click', async () => {
    const { openSysctlDialog } = await import('./sysctl-dialog.js');
    openSysctlDialog();
  });
  $('machine-mounts-btn')?.addEventListener('click', async () => {
    const { openMountsDialog } = await import('./mounts-dialog.js');
    openMountsDialog();
  });
  $('machine-processes-btn')?.addEventListener('click', async () => {
    const { openProcessesDialog } = await import('./processes-dialog.js');
    openProcessesDialog();
  });
  $('machine-cron-btn')?.addEventListener('click', async () => {
    const { openCronDialog } = await import('./cron-dialog.js');
    openCronDialog();
  });
  $('machine-modules-btn')?.addEventListener('click', async () => {
    const { openModulesDialog } = await import('./modules-dialog.js');
    openModulesDialog();
  });
  $('machine-boot-btn')?.addEventListener('click', async () => {
    const { openBootProfileDialog } = await import('./boot-dialog.js');
    openBootProfileDialog();
  });
  $('machine-boot-envs-btn')?.addEventListener('click', async () => {
    const { openBootEnvironmentsDialog } = await import('./boot-envs-dialog.js');
    openBootEnvironmentsDialog();
  });
  $('machine-fd-limits-btn')?.addEventListener('click', async () => {
    const { openFdLimitsDialog } = await import('./fd-limits-dialog.js');
    openFdLimitsDialog();
  });
  $('machine-hw-security-btn')?.addEventListener('click', async () => {
    const { openHardwareSecurityDialog } = await import('./security-hw-dialog.js');
    openHardwareSecurityDialog();
  });
  $('machine-failed-units-btn')?.addEventListener('click', async () => {
    const { openFailedUnitsDialog } = await import('./failed-units-dialog.js');
    openFailedUnitsDialog();
  });
  $('machine-cpu-mitigations-btn')?.addEventListener('click', async () => {
    const { openCpuMitigationsDialog } = await import('./cpu-mitigations-dialog.js');
    openCpuMitigationsDialog();
  });
  $('machine-pcie-links-btn')?.addEventListener('click', async () => {
    const { openPcieLinksDialog } = await import('./pcie-links-dialog.js');
    openPcieLinksDialog();
  });
  $('machine-thermal-zones-btn')?.addEventListener('click', async () => {
    const { openThermalZonesDialog } = await import('./thermal-zones-dialog.js');
    openThermalZonesDialog();
  });
  $('machine-vmstat-btn')?.addEventListener('click', async () => {
    const { openVmstatDialog } = await import('./vmstat-dialog.js');
    openVmstatDialog();
  });
  $('machine-inotify-btn')?.addEventListener('click', async () => {
    const { openInotifyDialog } = await import('./inotify-dialog.js');
    openInotifyDialog();
  });
  $('machine-acpi-wakeup-btn')?.addEventListener('click', async () => {
    const { openAcpiWakeupDialog } = await import('./acpi-wakeup-dialog.js');
    openAcpiWakeupDialog();
  });
  $('machine-clocksource-btn')?.addEventListener('click', async () => {
    const { openClocksourceDialog } = await import('./clocksource-dialog.js');
    openClocksourceDialog();
  });
  $('machine-irqs-btn')?.addEventListener('click', async () => {
    const { openIrqsDialog } = await import('./irqs-dialog.js');
    openIrqsDialog();
  });
  $('machine-hugepages-btn')?.addEventListener('click', async () => {
    const { openHugepagesDialog } = await import('./hugepages-dialog.js');
    openHugepagesDialog();
  });
  $('machine-hwi-btn')?.addEventListener('click', async () => {
    const { openHardwareInventoryDialog } = await import('./hardware-inventory-dialog.js');
    openHardwareInventoryDialog();
  });
  $('machine-kernel-btn')?.addEventListener('click', async () => {
    const { openKernelDiagDialog } = await import('./kernel-diag-dialog.js');
    openKernelDiagDialog();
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
