/**
 * Two dialogs as their board (VMConnect): a machine's "Other ways in" (its screen in the browser, SSH,
 * Remote desktop and the folders shared with it, each with Copy) and "Can machines run at full speed?"
 * (the four KVM checks in words with their technical names small, and only the fix that applies).
 */
import { api } from '../../api.js';
import { html, raw } from '../../html.js';
import { showToast } from '../../toast.js';
import { t } from '../../i18n.js';
import { vmState } from './state.js';
import { copyToClipboard, openVmConsole } from './console.js';
import { openVmDialog } from './dialog.js';
import { osHue, osLetter, sshCommand } from './card.js';
import { kvmFix } from './host-words.js';
import { insertDisc } from './guest-tools.js';
import { mayManageVms } from './rights.js';
import { mountCommand, networkOf, shareTag, sharingOf, shownIp, stateBadge } from './words.js';

const STATE_KEYS = {
  running: 'vmm.st_running',
  paused: 'vmm.st_paused',
  stopped: 'vmm.st_stopped',
  shutoff: 'vmm.st_stopped',
  shutting_down: 'vmp.st_shutting',
};
const STATE_WORDS = {
  running: 'Running',
  paused: 'Paused',
  stopped: 'Stopped',
  shutoff: 'Stopped',
  shutting_down: 'Shutdown requested',
};

/** A VM's state in words ("running" -> "Running"); an unknown state is shown as it came. */
export function vmStateLabel(state) {
  const s = String(state || '').toLowerCase();
  if (!s) return t('vmm.st_unknown', 'Unknown');
  return STATE_KEYS[s] ? t(STATE_KEYS[s], STATE_WORDS[s]) : s;
}

/** The module's own name for the processor ("kvm_intel", "kvm_amd", or both when unknown). */
const moduleName = (k) => (k.intel_vtx ? 'kvm_intel' : k.amd_v ? 'kvm_amd' : 'kvm_intel / kvm_amd');

/** The four KVM checks: plain words, the technical name under them, the result and its tone. */
export function kvmChecks(k) {
  const restricted = !!(k.cgroup_restricted || k.substate === 'container_restricted');
  const virt = !!(k.hardware_virt || k.intel_vtx || k.amd_v);
  let access = { tone: 'crit', text: t('vmsp.not_allowed', 'Not allowed') };
  if (k.device_writable) access = { tone: 'ok', text: t('vmc.allowed', 'Allowed') };
  else if (k.substate === 'native_restricted')
    access = { tone: 'warn', text: t('vmc.os_restart', 'Not yet: restart the machine') };
  const pass = (text) => ({ tone: 'ok', text });
  return [
    {
      label: t('vmsp.c1', '1. The processor can run machines quickly'),
      tech: 'VT-x / AMD-V',
      ...(virt
        ? pass(t('vmc.supported', 'Supported'))
        : { tone: 'crit', text: t('vmc.bios_off', 'Turned off in the BIOS') }),
    },
    {
      label: t('vmsp.c2', '2. Its helper in the system is loaded'),
      tech: moduleName(k),
      ...(k.module_loaded
        ? pass(t('vmc.loaded', 'Loaded'))
        : { tone: 'warn', text: t('vmc.mod_missing', 'Module missing') }),
    },
    {
      label: t('vmsp.c3', '3. The device for it exists'),
      tech: '/dev/kvm',
      ...(k.device_present ? pass(t('vmsp.there', 'There')) : { tone: 'crit', text: t('vmc.node_missing', 'Missing') }),
    },
    {
      label: t('vmsp.c4', '4. Kiboto may use the device'),
      tech: restricted && !k.device_writable ? t('vmsp.c4_why', 'The container blocks it') : '/dev/kvm',
      ...access,
    },
  ];
}

const svg = (d, size = 18) =>
  raw(
    `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`
  );
const ICON = {
  screen: 'M3 4h18v12H3z M8 20h8 M12 16v4',
  ssh: 'M4 5h16v14H4z M7 10l3 2-3 2 M12 15h5',
  rdp: 'M3 4h18v12H3z M8 20h8 M12 16v4 M9 9l3 3 3-3',
  folder: 'M3 6h6l2 2h10v11H3z',
  bolt: 'M13 2L4 14h7l-1 8 9-12h-7z',
  warn: 'M12 3l10 18H2z M12 10v4 M12 17h0',
  ok: 'M5 12l5 5 9-10',
  no: 'M6 6l12 12 M18 6L6 18',
};

/** A command or address with its Copy button (disabled, saying why, while there is none yet). */
function copyRow(text, why = '') {
  return html`<div class="vmwi-copy">
    <code class="vmwi-code" translate="no">${text || why}</code>
    <button type="button" class="btn-pill-toggle is-small" data-wi="copy" data-copy="${text}" ${text ? '' : html`disabled title="${why}"`}>${t('catalog.copy', 'Copy')}</button>
  </div>`;
}

function part(icon, title, note, body) {
  return html`<section class="vmwi-part">
    <span class="vmwi-ico">${svg(ICON[icon])}</span>
    <div class="vmwi-body"><strong>${title}</strong><span class="vmx-muted">${note}</span>${body}</div>
  </section>`;
}

/** Whether the machine is on the private network (chosen, or fallen back to it): nothing at home
 *  reaches it there, so its address is no way in. */
export function onPrivateNetwork(vm) {
  return networkOf(vm).mode === 'nat';
}

/** Where the machine's address is, in words: "192.0.2.61 on your home network". */
function addressWords(vm, ip) {
  if (!ip) return t('vmc.no_ip', 'No network address yet (waiting for DHCP)');
  return onPrivateNetwork(vm)
    ? t('vmwi.ip_private', '{ip} on its private network', { ip })
    : t('vmwi.ip_home', '{ip} on your home network', { ip });
}

/** Windows over virtiofs: WinFsp and the VirtIO-FS service from the guest tools disc, which those
 *  who look after the machines can put in from here (guest-tools.js). */
function windowsFoldersHtml() {
  const file = 'virtio-win-guest-tools.exe';
  return html`<p class="vmwi-win">${t(
    'vmwi.vfs_win',
    'In Windows, install WinFsp (winfsp.dev) first. Then run {file} from the guest tools disc and start the VirtIO-FS Service (VirtioFsSvc) in Services. The folder then shows as a drive in File Explorer.',
    { file }
  )}</p>
    ${mayManageVms() ? html`<div class="vmwi-acts"><button type="button" class="btn-pill-toggle is-small" data-wi="disc">${t('vmgt.disc', 'Insert the guest tools disc')}</button></div>` : ''}`;
}

/** The folders shared with the machine and how to reach them inside: the mount line for each over
 *  9p or virtiofs, or for Windows over virtiofs the steps above. */
function foldersPart(vm, shares, names) {
  const method = sharingOf(vm);
  if (method === 'virtiofs' && vm.os_family === 'windows')
    return part(
      'folder',
      t('vmwi.folders', 'Folders you shared with it'),
      t('vmwi.folders_d_win', '{names}. Do this once inside the machine to reach them.', { names }),
      windowsFoldersHtml()
    );
  return part(
    'folder',
    t('vmwi.folders', 'Folders you shared with it'),
    t('vmwi.folders_d', '{names}. Run this once inside the machine to reach them.', { names }),
    shares.map((s) => copyRow(`sudo mkdir -p /mnt/${shareTag(s.mount_tag)} && ${mountCommand(s.mount_tag, method)}`))
  );
}

/** Puts the guest tools disc in (guest-tools.js) and says when it went in. */
async function discIn(vm, btn) {
  btn.disabled = true;
  btn.title = t('vmgt.disc_busy', 'Putting the disc in…');
  try {
    if (await insertDisc(vm)) showToast(t('vmgt.disc_set', 'The guest tools disc is in its second CD drive.'), 'info');
  } finally {
    btn.disabled = false;
    btn.title = '';
  }
}

/** SSH and Remote desktop to the machine's address on the home network, each with Copy. */
function homeWaysHtml(vm, ip, wait) {
  return html`${part('ssh', t('vmwi.ssh', 'SSH from a terminal'), t('vmwi.ssh_d', 'Paste into a terminal, OpenSSH or PuTTY'), copyRow(sshCommand(vm), wait))}
  ${part(
    'rdp',
    t('vmwi.rdp', 'Remote desktop'),
    t('vmwi.rdp_d', 'From the Windows Remote Desktop app, or any RDP app'),
    html`<div class="vmwi-copy-row">${copyRow(ip ? `${ip}:3389` : '', wait)}<button type="button" class="btn-pill-toggle is-small" data-wi="rdp" ${ip ? '' : html`disabled title="${wait}"`}>${t('vmwi.rdp_file', 'Download .rdp file')}</button></div>`
  )}`;
}

/** On the private network nothing at home reaches the machine: no address to copy, and why. */
function privateWaysHtml() {
  return part(
    'ssh',
    t('vmwi.nat_ways', 'SSH and remote desktop'),
    t(
      'vmwi.nat_ways_d',
      'Not from your home network: this machine is on the private network, which reaches the internet only. To use them, put it on your home network in its settings.'
    ),
    ''
  );
}

/** The "Other ways in" dialog's parts. */
export function waysHtml(vm) {
  const ip = shownIp(vm);
  const wait = t('vm.why_no_ip', 'Waiting for the VM to get a network address');
  const shares = Array.isArray(vm.host_shares) ? vm.host_shares : [];
  const names = shares.map((s) => s.name || s.mount_tag).join(', ');
  return html`${part(
    'screen',
    t('vmwi.screen', 'Its screen, here in the browser'),
    t('vmwi.screen_d', 'Its desktop, or a text console for a machine without one'),
    html`<div class="vmwi-acts"><button type="button" class="btn-pill-toggle is-small is-primary" data-wi="gui">${t('vmwi.open_screen', 'Open the screen')}</button>
      ${vm.os_family === 'windows' ? '' : html`<button type="button" class="btn-pill-toggle is-small" data-wi="tty">${t('vmwi.text', 'Text console')}</button>`}</div>`
  )}
  ${onPrivateNetwork(vm) ? privateWaysHtml() : homeWaysHtml(vm, ip, wait)}
  ${shares.length ? foldersPart(vm, shares, names) : ''}
  <p class="vmwi-foot">${t('vmwi.home', 'These work from your home network. From away, turn on Away from home first.')}</p>`;
}

function headHtml(vm) {
  const badge = stateBadge(vm);
  const ip = shownIp(vm);
  return html`<span class="vmwi-head"><span class="vmx-os vmwi-os" data-hue="${osHue(vm)}" aria-hidden="true">${osLetter(vm)}</span>
    <span><span class="vmwi-title">${t('vmwi.title', 'Other ways into {name}', { name: vm.name || t('vmm.appliance', 'Virtual machine') })}</span>
    <span class="vmwi-line" data-tone="${badge.tone}"><i class="vmx-dot" aria-hidden="true"></i>${badge.text} · <span translate="no">${addressWords(vm, ip)}</span></span></span></span>`;
}

function rdpFile(vm) {
  const ip = shownIp(vm);
  if (!ip) return;
  const content = `full address:s:${ip}:3389\nprompt for credentials:i:1\nadministrative session:i:1\n`;
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([content], { type: 'application/x-rdp' }));
  a.download = `${String(vm.name || 'machine').replace(/\s+/g, '_')}.rdp`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(a.href);
}

async function copyOut(text) {
  if (!text) return;
  const ok = await copyToClipboard(text);
  showToast(
    ok ? t('vmwi.copied', 'Copied.') : t('vmwi.not_copied', 'Not copied: select it and copy it yourself.'),
    ok ? 'info' : 'error'
  );
}

function showWays(vm) {
  const { modal, close } = openVmDialog({
    id: 'modal-vm-connect',
    title: t('vmwi.title', 'Other ways into {name}', { name: vm.name || t('vmm.appliance', 'Virtual machine') }),
    head: headHtml(vm),
    body: waysHtml(vm),
  });
  modal.classList.add('vmwi');
  modal.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-wi]'));
    const what = btn?.dataset.wi;
    if (what === 'copy') return void copyOut(btn?.dataset.copy || '');
    if (what === 'rdp') return rdpFile(vm);
    if (what === 'disc' && btn) return void discIn(vm, btn);
    if (what === 'gui' || what === 'tty') {
      close();
      openVmConsole(vm.id, vm.name, what === 'gui' ? 'gui' : 'cli');
    }
  });
  return modal;
}

/** Opens a machine's "Other ways in" (from its page). */
export function openVmConnectModal(vmId, vmObj = null) {
  const known = vmObj || vmState.list.find((v) => v.id === vmId);
  if (known) return showWays(known);
  api
    .get(`/api/vms/${encodeURIComponent(vmId)}`)
    .then((direct) => {
      if (direct?.id) showWays(direct);
      else showToast(t('toast.virtual_machine_not_found', "Virtual machine '{vmId}' not found", { vmId }), 'error');
    })
    .catch((err) =>
      showToast(
        t('toast.virtual_machine_not_found_2', "Virtual machine '{vmId}' not found: {error}", {
          vmId,
          error: err.message || 'Error',
        }),
        'error'
      )
    );
  return null;
}

/** The verdict at the top: yes, or why machines run slowly. */
function verdictHtml(k) {
  if (k.state === 'active')
    return html`<p class="vmsp-verdict" data-tone="ok">${svg(ICON.ok)}<span><strong>${t('vmsp.yes', 'Yes.')}</strong> ${t('vmsp.yes_d', 'Machines run at full speed: the processor helps them.')}</span></p>`;
  const why =
    {
      bios_disabled: t('vmsp.why_bios', 'the processor’s help is turned off in the BIOS.'),
      module_missing: t('vmsp.why_module', 'its helper in the system is not loaded.'),
    }[k.substate] || t('vmsp.why_access', 'Kiboto may not use the processor’s help.');
  return html`<p class="vmsp-verdict" data-tone="warn">${svg(ICON.warn)}<span><strong>${t('vmsp.not_yet', 'Not yet.')}</strong> ${t('vmsp.slow', 'Machines start, but run several times slower:')} ${why}${
    k.substate === 'container_restricted' ? ` ${t('vmsp.one_fix', 'One setting fixes it.')}` : ''
  }</span></p>`;
}

/** "How to fix it": only the fix for this NAS's problem. */
export function fixHtml(k) {
  if (k.state === 'active') return '';
  const boxed = k.substate === 'container_restricted' || (!!k.cgroup_restricted && !k.device_writable);
  if (boxed)
    return html`<div class="vmsp-fix"><strong>${t('vmsp.fix', 'How to fix it')}</strong>
      <span>${t('vmsp.fix_box', 'Kiboto runs in a container. Give the container the device, then restart Kiboto:')}</span>
      ${copyRow('--device /dev/kvm')}
      <span class="vmx-muted">${t('vmsp.fix_unraid', 'On Unraid: edit Kiboto’s container, turn on Advanced View, paste the line under Extra Parameters and press Apply.')}</span></div>`;
  const text =
    k.substate === 'native_restricted'
      ? t('vmsp.fix_native', 'Restart this Kiboto: it may use the device from its next start.')
      : kvmFix(k);
  return text
    ? html`<div class="vmsp-fix"><strong>${t('vmsp.fix', 'How to fix it')}</strong><span>${text}</span></div>`
    : '';
}

/** The speed check's parts. */
export function speedHtml(k) {
  return html`${verdictHtml(k)}
    <ul class="vmsp-checks">${kvmChecks(k).map(
      (
        c
      ) => html`<li data-tone="${c.tone}"><span class="vmsp-mark">${svg(c.tone === 'ok' ? ICON.ok : c.tone === 'crit' ? ICON.no : ICON.warn, 14)}</span>
        <span class="vmsp-what"><strong>${c.label}</strong><span translate="no">${c.tech}</span></span><span class="vmsp-state">${c.text}</span></li>`
    )}</ul>
    ${fixHtml(k)}
    <details class="vmsp-bios"><summary>${t('vmsp.bios', 'Turned off in the BIOS? What to look for')}</summary>
      <p>${t('vmh.fix_bios', 'Restart this Kiboto and switch on Intel VT-x or AMD SVM in its BIOS or UEFI settings.')}</p></details>`;
}

/** Opens "Can machines run at full speed?" with what is known, then checks again at once. */
export function openKvmDiagnosticsModal(kvm = null) {
  let k = kvm || vmState.telemetry?.kvm || {};
  const { modal } = openVmDialog({
    id: 'modal-kvm-diagnose',
    title: t('vmsp.title', 'Can machines run at full speed?'),
    head: html`<span class="vmwi-head"><span class="vmwi-os vmsp-bolt">${svg(ICON.bolt)}</span><span><span class="vmwi-title">${t('vmsp.title', 'Can machines run at full speed?')}</span><span class="vmwi-line vmsp-when" hidden>${t('vmsp.checked', 'Checked just now')}</span></span></span>`,
    body: html`<div class="vmsp-body">${speedHtml(k)}</div>`,
    footer: html`<button type="button" class="btn-pill-toggle is-small is-primary" data-sp="again">${t('vmsp.again', 'Check again')}</button>`,
  });
  modal.classList.add('vmwi');
  const body = /** @type {HTMLElement} */ (modal.querySelector('.vmsp-body'));
  const again = /** @type {HTMLButtonElement} */ (modal.querySelector('[data-sp="again"]'));
  const check = async () => {
    again.disabled = true;
    const fresh = await api.get('/api/vms/kvm/diagnose').catch(() => null);
    again.disabled = false;
    if (!fresh || !modal.isConnected) return;
    k = fresh;
    if (vmState.telemetry) vmState.telemetry.kvm = fresh;
    body.innerHTML = String(speedHtml(k));
    /** @type {HTMLElement} */ (modal.querySelector('.vmsp-when')).hidden = false;
  };
  again.addEventListener('click', check);
  modal.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-wi="copy"]'));
    if (btn) void copyOut(btn.dataset.copy || '');
  });
  check();
  return modal;
}
