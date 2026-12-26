/**
 * A new virtual machine, the one way to make one (VM rebuild; VM redesign, 9 Dec: the full form was
 * merged in): first what to run (six choices), then its name and details, then its size (Small,
 * Medium, Large, or the sliders), network and shared folder, with "More options" for the rest
 * (firmware, security chip, screen, disk type, driver disc, more memory than the safe limit), then a
 * review. Create downloads what is missing (the installer, Home Assistant's disk, the Windows driver
 * disc), makes the machine and, when asked, starts it. New machine in Disc images opens it on its file.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { vmState } from './state.js';
import { openVmDialog } from './dialog.js';
import { followVmJob, jobDetail } from './jobs.js';
import { loadIsos } from './isos.js';
import { bindBridgeLink, bridgeNoteHtml, networkChoices } from './edit-extra.js';
import {
  defaultNetwork,
  isoDir,
  mountCommand,
  nameOk,
  networkChoiceWords,
  networkUnusableWords,
  refusalText,
  startWarnings,
} from './words.js';
import {
  CHOICE_IDS,
  IMPORT_RE,
  catalogFor,
  choiceCards,
  cloudProblem,
  createPayload,
  defaultsFor,
  driverEntry,
  fitToHost,
  isDiskFile,
  looksLikeRadioStick,
  sshKeysFrom,
  suggestName,
} from './create-choices.js';
import {
  loadNetCards,
  readRouter,
  routerDefaults,
  routerDetailsHtml,
  routerFirstStep,
  routerProblem,
  routerReviewRows,
} from './create-router.js';
import { choiceForEntry, expressHtml, expressOk, gridHtml, newMachinePlace, pickerHtml } from './create-picker.js';
import { newWinSetup, readWinSetup, toggleWinSetup, winSetupHtml, winSetupProblem } from './win-setup.js';
import {
  gamingHtml,
  gamingPayload,
  gamingProblem,
  gamingReview,
  gamingStep,
  loadGpus,
  readGaming,
} from './gaming-pc.js';
import { newRole, readRole, roleChooserHtml, roleReviewRow, roleStep, syncRoleFields } from './cloud-roles.js';

const WINDOWS_PAGE = 'https://www.microsoft.com/software-download/windows11';
export const STEP_COUNT = 4;

/** The two steps the indicator shows (VMCreate board): choosing a system is step 1; the details,
 *  the size and the review are "Check and create". */
function stepNames() {
  return [t('vmcv.st_choose', 'Choose a system'), t('vmx.st_review', 'Check and create')];
}

/** A fresh wizard state. */
export function newWizardState() {
  return {
    step: 1,
    choice: '',
    entry: null,
    hwKey: '',
    hw: defaultsFor('own'),
    name: '',
    nameTouched: false,
    network: defaultNetwork(vmState.networks),
    shares: [],
    usb: [],
    cloud: { user: '', keys: [], password: '', address: '', gateway: '', role: newRole() },
    router: routerDefaults([], []),
    sata: false,
    win: newWinSetup(), // Install Windows for me, off unless ticked
    gaming: false, // the Windows choice as a Gaming PC (gaming-pc.js)
    gpus: null,
    gpuSlot: '',
    isoPath: '',
    diskImagePath: '',
    driverIsoPath: '',
    importPath: '',
    ownKind: 'iso',
    autostart: false,
    startNow: true,
    size: '',
    driverPick: '',
    catalogId: '',
    pick: { filter: 'all', query: '' },
    data: { catalog: [], isos: [], disks: [], shares: [], usb: [] },
  };
}

// ---------- step 1: choose a system (create-picker.js) ----------

function stepWhat(s) {
  return pickerHtml(s, s.choice && s.choice !== 'own' && s.choice !== 'import' ? plannedSteps(s) : []);
}

// ---------- step 2: details ----------

function nameField(s) {
  return html`<label class="vmx-label" for="vmx-wiz-name">${t('vmd.name_label', 'Machine name *')}</label>
    <input id="vmx-wiz-name" class="vmx-input" type="text" maxlength="64" value="${s.name}" aria-describedby="vmx-wiz-name-rule" />
    <p class="vmx-hint" id="vmx-wiz-name-rule">${t('vmd.name_rule', '2 to 64 characters. Spaces are fine; / \\ < > " and ` are not.')}</p>`;
}

function entryRadios(list, s, emptyText) {
  if (!list.length) return html`<p class="vmx-note is-warn">${emptyText}</p>`;
  return html`<fieldset class="vmx-choices"><legend class="vmx-sr">${t('vmx.pick_one', 'Pick one')}</legend>
    ${list.map(
      (e) => html`<label class="vmx-radio">
        <input type="radio" name="vmx-entry" value="${e.id}" ${s.entry?.id === e.id ? 'checked' : ''} />
        <span><strong>${e.name}</strong>
          <span class="vmx-hint">${e.description || ''}</span>
          <span class="vmx-hint">${e.downloaded ? t('vmx.dl_have', 'Already on this Kiboto') : t('vmx.dl_size', 'Downloads {size}', { size: e.size_formatted || '' })}</span></span>
      </label>`
    )}</fieldset>`;
}

/** The list with the disc the flow was opened on (Disc images' New machine), even before it is listed. */
function withPicked(list, path) {
  if (!path || list.some((i) => i.path === path)) return list;
  return [...list, { path, name: String(path).split('/').pop(), size_formatted: '' }];
}

function isoOptions(list, selected, noneText) {
  return html`<option value="">${noneText}</option>${list.map(
    (i) =>
      html`<option value="${i.path}" ${i.path === selected ? 'selected' : ''}>${i.name} (${i.size_formatted || ''})</option>`
  )}`;
}

function detailsWindows(s) {
  const entry = catalogFor('windows', s.data.catalog)[0];
  const isos = s.data.isos.filter((i) => !/virtio/i.test(i.name));
  if (!s.isoPath) s.isoPath = isos.find((i) => /win/i.test(i.name))?.path || ''; // the file Kiboto picked up
  return html`<ol class="vmx-guide">
      <li><span class="vmx-guide-text">${t('vmx.win_step_dl', 'Download Windows 11 from Microsoft: choose “Windows 11 disk image (ISO)” and your language.')}</span>
        <a class="btn-pill-toggle is-small" href="${entry?.guided_url || WINDOWS_PAGE}" target="_blank" rel="noopener noreferrer">${t('vmx.win_open', 'Open Microsoft’s download page')}</a></li>
      <li><span class="vmx-guide-text">${t('vmx.win_step_put', 'Put the file in this Kiboto’s installer folder, or upload it in Disc images. Kiboto finds it there by itself.')}
        <code class="vmx-path" translate="no">${isoDir(vmState.telemetry)}</code></span>
        <button type="button" class="btn-pill-toggle is-small" data-wiz="rescan">${t('vmx.win_look', 'Look again')}</button></li>
      <li><label class="vmx-label" for="vmx-wiz-iso">${t('vmx.win_step_pick', 'Choose the Windows installer:')}</label>
        <select id="vmx-wiz-iso" class="tz-select vmx-select">${isoOptions(isos, s.isoPath, isos.length ? t('vmx.own_none', 'Choose…') : t('vmx.win_none', 'Not found yet'))}</select></li>
    </ol>
    <p class="vmx-hint">${t('vmx.win_auto', 'Kiboto turns on UEFI, Secure Boot and the security chip (TPM), and adds the driver disc (virtio-win) so Windows Setup sees its disk.')}</p>
    <label class="vmx-check"><input type="checkbox" id="vmx-wiz-sata" ${s.sata ? 'checked' : ''} />
      <span>${t('vmx.win_sata', 'Use a SATA disk instead (slower, but Setup needs no driver)')}</span></label>
    ${winSetupHtml(s.win)}
    ${s.gaming ? gamingHtml(s) : ''}
    ${nameField(s)}`;
}

/** Android: the person brings the disc (Android-x86, BlissOS); plain install steps and the limits. */
function detailsAndroid(s) {
  const isos = s.data.isos.filter((i) => !/virtio/i.test(i.name));
  if (!s.isoPath) s.isoPath = isos.find((i) => /android|bliss/i.test(i.name))?.path || ''; // one Kiboto found
  return html`<ol class="vmx-guide">
      <li><span class="vmx-guide-text">${t('vmand.step_get', 'Download an Android-x86 or BlissOS disc (ISO) from the project’s own site.')}</span></li>
      <li><span class="vmx-guide-text">${t('vmx.win_step_put', 'Put the file in this Kiboto’s installer folder, or upload it in Disc images. Kiboto finds it there by itself.')}
        <code class="vmx-path" translate="no">${isoDir(vmState.telemetry)}</code></span>
        <button type="button" class="btn-pill-toggle is-small" data-wiz="rescan">${t('vmx.win_look', 'Look again')}</button></li>
      <li><label class="vmx-label" for="vmx-wiz-iso">${t('vmand.step_pick', 'Choose the Android installer:')}</label>
        <select id="vmx-wiz-iso" class="tz-select vmx-select">${isoOptions(withPicked(isos, s.isoPath), s.isoPath, isos.length ? t('vmx.own_none', 'Choose…') : t('vmx.win_none', 'Not found yet'))}</select></li>
    </ol>
    <p class="vmx-hint">${t('vmand.install', 'In the installer, make one partition on the disk, format it as ext4 and say yes to GRUB. Then take the disc out in the machine’s settings and restart it.')}</p>
    <p class="vmx-note is-warn">${t('vmand.limits', 'Known limits: Google Play services are not guaranteed, there is no 3D graphics acceleration, and apps made only for ARM phones may not run.')}</p>
    ${nameField(s)}`;
}

function detailsCloud(s) {
  const c = s.cloud;
  return html`${entryRadios(catalogFor('cloud', s.data.catalog), s, t('vmx.cloud_none', 'This Kiboto offers no cloud images yet. Update Kiboto, or choose “Download for me”.'))}
    <label class="vmx-label" for="vmx-ci-user">${t('vmx.ci_user', 'Your user name in the machine')}</label>
    <input id="vmx-ci-user" class="vmx-input" type="text" maxlength="32" value="${c.user}" autocomplete="off" />
    <label class="vmx-label" for="vmx-ci-keys">${t('vmx.ci_keys', 'Your SSH public key (one per line)')}</label>
    <textarea id="vmx-ci-keys" class="vmx-input vmx-textarea" rows="3" spellcheck="false" placeholder="ssh-ed25519 AAAA… you@laptop" data-sample>${c.keys.join('\n')}</textarea>
    ${roleChooserHtml(c.role)}
    <details class="vmx-more-opts"><summary>${t('vmx.ci_more', 'Password and fixed address (optional)')}</summary>
      <label class="vmx-label" for="vmx-ci-pass">${t('vmx.ci_pass', 'Password (only if you have no SSH key)')}</label>
      <input id="vmx-ci-pass" class="vmx-input" type="password" autocomplete="new-password" value="${c.password}" />
      <label class="vmx-label" for="vmx-ci-ip">${t('vmx.ci_ip', 'Fixed address, like 192.168.1.50/24 (empty: from your router)')}</label>
      <input id="vmx-ci-ip" class="vmx-input" type="text" value="${c.address}" placeholder="192.168.1.50/24" data-sample />
      <label class="vmx-label" for="vmx-ci-gw">${t('vmx.ci_gw', 'Router address')}</label>
      <input id="vmx-ci-gw" class="vmx-input" type="text" value="${c.gateway}" placeholder="192.168.1.1" data-sample />
    </details>
    ${nameField(s)}`;
}

function detailsHaos(s) {
  const entry = catalogFor('haos', s.data.catalog)[0];
  const sticks = s.data.usb.filter((d) => d && !d.is_root_hub);
  return html`<p>${
    entry
      ? entry.downloaded
        ? t('vmx.haos_have', '{name} is on this Kiboto already.', { name: entry.name })
        : t('vmx.haos_dl', '{name} is downloaded first ({size}).', {
            name: entry.name,
            size: entry.size_formatted || '',
          })
      : t('vmx.haos_missing', 'Home Assistant OS is not in this Kiboto’s catalog. Update Kiboto first.')
  }</p>
    <fieldset class="vmx-choices"><legend>${t('vmx.haos_sticks', 'Pass through your Zigbee or Z-Wave stick')}</legend>
      ${
        sticks.length
          ? sticks.map(
              (d) => html`<label class="vmx-check">
              <input type="checkbox" data-usb="${d.vendor_id}:${d.product_id}" ${s.usb.some((u) => u.vendor_id === d.vendor_id && u.product_id === d.product_id) ? 'checked' : ''} />
              <span>${d.description || d.product || `${d.vendor_id}:${d.product_id}`}
                ${looksLikeRadioStick(d) ? html`<span class="kb-tag kb-tag--ok">${t('vmx.haos_stick', 'Looks like a radio stick')}</span>` : ''}</span>
            </label>`
            )
          : html`<p class="vmx-hint">${t('vmx.haos_no_usb', 'No USB devices found. You can add the stick later in the machine’s settings.')}</p>`
      }
    </fieldset>
    ${nameField(s)}`;
}

function detailsOwn(s) {
  return html`<fieldset class="vmx-choices"><legend class="vmx-sr">${t('vmx.pick_one', 'Pick one')}</legend>
      <label class="vmx-radio"><input type="radio" name="vmx-own" value="iso" ${s.ownKind === 'iso' ? 'checked' : ''} />
        <span><strong>${t('vmx.own_iso', 'Install from an ISO')}</strong></span></label>
      <label class="vmx-radio"><input type="radio" name="vmx-own" value="disk" ${s.ownKind === 'disk' ? 'checked' : ''} />
        <span><strong>${t('vmx.own_disk', 'Start from a disk file (copied, the original stays)')}</strong></span></label>
    </fieldset>
    <label class="vmx-label" for="vmx-wiz-iso">${t('vmx.own_iso_pick', 'Installer')}</label>
    <select id="vmx-wiz-iso" class="tz-select vmx-select">${isoOptions(withPicked(s.data.isos, s.isoPath), s.isoPath, t('vmx.own_none', 'Choose…'))}</select>
    <label class="vmx-label" for="vmx-wiz-disk">${t('vmx.own_disk_pick', 'Disk file')}</label>
    <select id="vmx-wiz-disk" class="tz-select vmx-select">${isoOptions(s.data.disks, s.diskImagePath, t('vmx.own_none', 'Choose…'))}</select>
    <label class="vmx-label" for="vmx-wiz-os">${t('vmd.os_family', 'OS family')}</label>
    <select id="vmx-wiz-os" class="tz-select vmx-select">
      <option value="linux" ${s.hw.os_family === 'linux' ? 'selected' : ''}>Linux</option>
      <option value="windows" ${s.hw.os_family === 'windows' ? 'selected' : ''}>Windows</option>
      <option value="bsd" ${s.hw.os_family === 'bsd' ? 'selected' : ''}>BSD</option>
      <option value="other" ${s.hw.os_family === 'other' ? 'selected' : ''}>${t('vmd.os_other', 'Other')}</option>
    </select>
    <button type="button" class="btn-pill-toggle is-ghost is-small" data-wiz="rescan">${t('vmx.win_look', 'Look again')}</button>
    ${nameField(s)}`;
}

function detailsImport(s) {
  const files = [...s.data.disks, ...s.data.isos].filter((f) => IMPORT_RE.test(f.name));
  return html`<p class="vmx-hint">${t('vmx.imp_hint', 'Put the file in the installer folder first (or upload it in Disc images). Its disks are converted and copied; the file stays as it is.')}
    <code class="vmx-path" translate="no">${isoDir(vmState.telemetry)}</code></p>
    <label class="vmx-label" for="vmx-wiz-import">${t('vmx.imp_pick', 'The file to import')}</label>
    <select id="vmx-wiz-import" class="tz-select vmx-select">${isoOptions(files, s.importPath, files.length ? t('vmx.own_none', 'Choose…') : t('vmx.imp_none', 'No OVA, vmdk, vdi, vhdx or qcow2 file found'))}</select>
    <label class="vmx-label" for="vmx-wiz-import-path">${t('vmx.imp_path', 'Or its full path on this Kiboto')}</label>
    <input id="vmx-wiz-import-path" class="vmx-input" type="text" value="${files.some((f) => f.path === s.importPath) ? '' : s.importPath}" placeholder="/mnt/pool/isos/machine.ova" data-sample />
    <button type="button" class="btn-pill-toggle is-ghost is-small" data-wiz="rescan">${t('vmx.win_look', 'Look again')}</button>
    ${nameField(s)}`;
}

/**
 * The flow opened on a file (Disc images' New machine): an installer, a ready-made disk to copy, or a
 * machine copy to import, on the details step with a name from the file.
 * @param {any} s
 * @param {{ isoPath?: string, diskImagePath?: string, importPath?: string }} opts
 */
export function startOn(s, opts) {
  const path = opts.isoPath || opts.diskImagePath || opts.importPath;
  if (!path) return;
  if (opts.importPath) {
    s.choice = 'import';
    s.importPath = opts.importPath;
  } else {
    s.choice = 'own';
    s.ownKind = opts.isoPath ? 'iso' : 'disk';
    s.isoPath = opts.isoPath || '';
    s.diskImagePath = opts.diskImagePath || '';
  }
  s.step = 2;
  s.name = suggestName(
    String(path).split('/').pop(),
    vmState.list.map((v) => v.name)
  );
}

/** The entry a list starts with: one already on the NAS, else the first. */
export function firstEntry(list) {
  return list.find((e) => e.downloaded) || list[0] || null;
}

function stepDetails(s) {
  if (!s.entry && ['download', 'cloud', 'haos'].includes(s.choice)) {
    s.entry = firstEntry(catalogFor(s.choice, s.data.catalog));
    if (s.entry && !s.nameTouched)
      s.name = suggestName(
        s.entry.distribution || s.entry.name,
        vmState.list.map((v) => v.name)
      );
  }
  if (s.choice === 'download') {
    return html`${entryRadios(catalogFor('download', s.data.catalog), s, t('vmx.cat_none', 'The catalog could not be read.'))}${nameField(s)}`;
  }
  const by = {
    windows: detailsWindows,
    android: detailsAndroid,
    cloud: detailsCloud,
    haos: detailsHaos,
    own: detailsOwn,
    import: detailsImport,
    router: (x) => html`${routerDetailsHtml(x, namedNetworks(), isoOptions)}${nameField(x)}`,
  };
  return (by[s.choice] || detailsOwn)(s);
}

// ---------- step 3: size, network, shared folder ----------

/** Ready sizes (VMCreate mockup): processors, memory and disk, kept inside this NAS's limits. */
export const SIZES = {
  small: { vcpus: 1, ram_gb: 2, disk_size_gb: 20 },
  medium: { vcpus: 2, ram_gb: 4, disk_size_gb: 40 },
  large: { vcpus: 4, ram_gb: 8, disk_size_gb: 80 },
};

/** The ready size that matches the machine's numbers now, or ''. */
export function sizeOf(hw, telemetry = vmState.telemetry) {
  return (
    Object.keys(SIZES).find((k) => {
      const fit = fitToHost({ ...hw, ...SIZES[k] }, telemetry);
      return fit.vcpus === hw.vcpus && fit.ram_gb === hw.ram_gb && fit.disk_size_gb === hw.disk_size_gb;
    }) || ''
  );
}

function sizeWords(k) {
  const z = SIZES[k];
  const title = {
    small: t('vmnew.small', 'Small'),
    medium: t('vmnew.medium', 'Medium'),
    large: t('vmnew.large', 'Large'),
  }[k];
  return {
    title,
    sub: t('vmnew.size_sub', '{n} CPU · {ram} GB · {disk} GB disk', {
      n: z.vcpus,
      ram: z.ram_gb,
      disk: z.disk_size_gb,
    }),
  };
}

/** The memory the slider allows: the safe limit, or all the NAS's memory when that is allowed. */
function ramLimit(s) {
  const mem = vmState.telemetry?.memory_budget || {};
  const safe = Number(mem.safe_slider_max_gb) || 16;
  return s.hw.override ? Math.max(safe, Math.floor(Number(mem.total_host_ram_gb) || safe)) : safe;
}

/** Whether the security chip can start on this NAS (swtpm installed), said beside its switch. */
function tpmBadge() {
  if (vmState.telemetry?.kvm?.vtpm_available === false)
    return html`<span class="kb-tag kb-tag--warn vm-tpm-badge unavailable" title="${t('vm.tpm_unavailable_hint', 'Install the swtpm package on the host (or update the container image) to use vTPM.')}" data-i18n-title="vm.tpm_unavailable_hint">${t('vm.tpm_unavailable', 'swtpm not installed')}</span>`;
  return html`<span class="kb-tag kb-tag--ok vm-tpm-badge">${t('vm.tpm_available', 'Security chip (vTPM) available')}</span>`;
}

function moreOptions(s) {
  const d = s.hw;
  const sel = (v, now) => (v === now ? 'selected' : '');
  const drivers = s.data.isos.filter((i) => i.path !== s.isoPath);
  return html`<details class="vmx-more-opts" data-more ${s.moreOpen ? 'open' : ''}>
    <summary>${t('vmnew.more', 'More options')}</summary>
    <fieldset class="vmx-choices"><legend>${t('vmnew.firmware', 'Firmware')}</legend>
      <label class="vmx-radio"><input type="radio" name="vmx-fw" value="seabios" ${d.firmware !== 'uefi' ? 'checked' : ''} /><span>${t('vmnew.fw_bios', 'BIOS (older systems)')}</span></label>
      <label class="vmx-radio"><input type="radio" name="vmx-fw" value="uefi" ${d.firmware === 'uefi' ? 'checked' : ''} /><span>${t('vmnew.fw_uefi', 'UEFI (Windows 11 and newer systems)')}</span></label>
    </fieldset>
    <label class="vmx-check"><input type="checkbox" id="vmx-wiz-tpm" ${d.tpm_enabled ? 'checked' : ''} /><span>${t('vmnew.tpm', 'Security chip (TPM)')}</span></label>
    ${tpmBadge()}
    <label class="vmx-check"><input type="checkbox" id="vmx-wiz-secure" ${d.secure_boot ? 'checked' : ''} /><span>${t('vmnew.secure', 'Secure Boot (needs UEFI)')}</span></label>
    <label class="vmx-label" for="vmx-wiz-video">${t('vmnew.video', 'Screen')}</label>
    <select id="vmx-wiz-video" class="tz-select vmx-select">
      <option value="virtio-gpu" ${sel('virtio-gpu', d.video_adapter)}>${t('vmnew.v_virtio', 'Standard (virtio)')}</option>
      <option value="vga" ${sel('vga', d.video_adapter)}>${t('vmnew.v_vga', 'Compatible (VGA)')}</option>
      <option value="qxl" ${sel('qxl', d.video_adapter)}>QXL</option>
      <option value="none" ${sel('none', d.video_adapter)}>${t('vmnew.v_none', 'None: text console only')}</option>
    </select>
    <label class="vmx-label" for="vmx-wiz-bus">${t('vmnew.bus', 'Disk type')}</label>
    <select id="vmx-wiz-bus" class="tz-select vmx-select">
      <option value="virtio" ${sel('virtio', d.disk_bus)}>${t('vmnew.bus_virtio', 'Fast (virtio; Windows needs the driver disc)')}</option>
      <option value="sata" ${sel('sata', d.disk_bus)}>${t('vmnew.bus_sata', 'SATA (slower, every system sees it)')}</option>
      <option value="nvme" ${sel('nvme', d.disk_bus)}>NVMe</option>
    </select>
    <label class="vmx-label" for="vmx-wiz-driver">${t('vmd.driver_iso_label', 'Driver disc (optional)')}</label>
    <select id="vmx-wiz-driver" class="tz-select vmx-select">${isoOptions(drivers, s.driverPick, t('vmd.driver_iso_none', 'None'))}</select>
    <label class="vmx-check"><input type="checkbox" id="vmx-wiz-override" ${d.override ? 'checked' : ''} />
      <span>${t('vmnew.override', 'Allow more memory than the safe limit (this Kiboto itself may run short)')}</span></label>
  </details>`;
}

function stepSize(s) {
  const threads = Number(vmState.telemetry?.cpu_capacity?.host_threads) || 8;
  const ramMax = ramLimit(s);
  const nets = networkChoices();
  const win = s.hw.os_family === 'windows';
  const now = sizeOf(s.hw);
  return html`<div class="vm-presets" role="group" aria-label="${t('vmnew.sizes', 'Size')}" data-i18n-aria-label="vmnew.sizes">
      ${Object.keys(SIZES).map((k) => {
        const w = sizeWords(k);
        return html`<button type="button" class="vm-preset" data-size="${k}" aria-pressed="${now === k ? 'true' : 'false'}"><strong>${w.title}</strong><span>${w.sub}</span></button>`;
      })}
    </div>
    <div class="vmx-size-grid">
      <label class="vmx-label" for="vmx-wiz-cpu">${t('vmx.cpu', 'Processor')}: <output id="vmx-wiz-cpu-out">${t('vmx.vcpus', '{n, plural, one {# processor} other {# processors}}', { n: s.hw.vcpus })}</output></label>
      <input id="vmx-wiz-cpu" type="range" min="1" max="${threads}" step="1" value="${s.hw.vcpus}" />
      <label class="vmx-label" for="vmx-wiz-ram">${t('vm.memory', 'Memory')}: <output id="vmx-wiz-ram-out">${t('vmx.ram_gb', '{gb} GB memory', { gb: s.hw.ram_gb })}</output></label>
      <input id="vmx-wiz-ram" type="range" min="0.5" max="${ramMax}" step="0.5" value="${s.hw.ram_gb}" />
      ${
        s.choice === 'import'
          ? ''
          : html`<label class="vmx-label" for="vmx-wiz-disk-gb">${t('vmd.os_disk', 'System disk (GB)')}</label>
            <input id="vmx-wiz-disk-gb" class="vmx-input is-num" type="number" min="5" max="4096" value="${s.hw.disk_size_gb}" />`
      }
    </div>
    ${
      s.choice === 'router' // its LAN and WAN were chosen on the step before
        ? ''
        : html`<fieldset class="vmx-choices"><legend>${t('vmx.f_network', 'Network')}</legend>
      ${nets.map(
        (
          n
        ) => html`<label class="vmx-radio"><input type="radio" name="vmx-net" value="${n.id}" ${s.network === n.id ? 'checked' : ''} />
          <span>${networkChoiceWords(n)}${
            networkUnusableWords(n) ? html`<small class="vmx-hint">${networkUnusableWords(n)}</small>` : ''
          }</span></label>`
      )}
      ${bridgeNoteHtml(nets)}
    </fieldset>`
    }
    <fieldset class="vmx-choices"><legend>${t('vmx.share_title', 'Share a Kiboto folder')}</legend>
      ${
        win
          ? html`<p class="vmx-hint">${t('vmx.share_win', 'Windows reaches Kiboto folders over the network: in File Explorer, open \\\\{host}\\ followed by the folder’s name.', { host: location.hostname })}</p>`
          : s.data.shares.length
            ? s.data.shares.map(
                (
                  sh
                ) => html`<label class="vmx-check"><input type="checkbox" data-share="${sh.name}" ${s.shares.some((x) => x.name === sh.name) ? 'checked' : ''} />
                <span>${sh.name} <span class="vmx-muted" translate="no">${sh.path}</span></span></label>`
              )
            : html`<p class="vmx-hint">${t('vmx.share_none', 'No shared folders found on this Kiboto.')}</p>`
      }
      ${win || !s.data.shares.length ? '' : html`<p class="vmx-hint">${t('vmx.share_how', 'Inside Linux: {command}', { command: shareHint(s.data.shares[0]) })}</p>`}
    </fieldset>
    <label class="vmx-check"><input type="checkbox" id="vmx-wiz-auto" ${s.autostart ? 'checked' : ''} /><span>${t('vmd.autostart', 'Start with this Kiboto')}</span></label>
    <label class="vmx-check"><input type="checkbox" id="vmx-wiz-start" ${s.startNow ? 'checked' : ''} /><span>${t('vmx.start_now', 'Start it when it is made')}</span></label>
    ${moreOptions(s)}`;
}

// ---------- step 4: review ----------

/** The networks with their names, for the router's pickers (create-router.js imports no VM module). */
const namedNetworks = () => networkChoices().map((n) => ({ ...n, label: networkChoiceWords(n) }));

/** What will happen, in order, for the review page. */
export function plannedSteps(s) {
  const out = [];
  if (s.entry && !s.entry.downloaded)
    out.push(
      t('vmx.do_download', 'Download and check {name} ({size})', {
        name: s.entry.name,
        size: s.entry.size_formatted || '',
      })
    );
  if (s.choice === 'windows') out.push(t('vmx.do_drivers', 'Add the Windows driver disc (downloaded once if needed)'));
  if (s.choice === 'import') out.push(t('vmx.do_import', 'Convert and copy the machine’s disks'));
  else out.push(t('vmx.do_create', 'Make the machine and its {gb} GB disk', { gb: s.hw.disk_size_gb }));
  if (s.choice === 'android')
    out.push(t('vmand.do_tablet', 'Add a tablet pointer, so the mouse lands where you point'));
  if (s.choice === 'cloud') out.push(t('vmx.do_cloud', 'Set up your user and key on its first start'));
  if (s.choice === 'windows' && s.win?.on)
    out.push(t('vmwin.do', 'Install Windows by itself, then the guest tools at the first sign-in'));
  if (s.choice === 'windows' && s.gaming) out.push(gamingStep());
  if (s.choice === 'cloud' && roleStep(s.cloud.role)) out.push(roleStep(s.cloud.role));
  if (s.choice === 'router') out.push(routerFirstStep());
  if (s.startNow) out.push(t('vmx.do_start', 'Start it'));
  return out;
}

function stepReview(s) {
  const card = choiceCards().find((c) => c.id === s.choice);
  const rows = [
    [t('vmx.r_what', 'What'), s.entry ? s.entry.name : s.gaming ? t('vmgpu.tile', 'Gaming PC') : card?.title || ''],
    [t('vmx.r_name', 'Name'), s.name],
    [
      t('vmx.r_size', 'Size'),
      `${t('vmx.vcpus', '{n, plural, one {# processor} other {# processors}}', { n: s.hw.vcpus })} · ${t('vmx.ram_gb', '{gb} GB memory', { gb: s.hw.ram_gb })}${s.choice === 'import' ? '' : ` · ${t('vmx.disk_gb', '{gb} GB disk', { gb: s.hw.disk_size_gb })}`}`,
    ],
    ...(s.choice === 'router'
      ? routerReviewRows(namedNetworks(), s.router, s.data.netCards || [])
      : [
          [
            t('vmx.f_network', 'Network'),
            networkChoiceWords(networkChoices().find((n) => n.id === s.network) || { id: s.network }),
          ],
        ]),
    s.shares.length ? [t('vmx.share_title', 'Share a Kiboto folder'), s.shares.map((x) => x.name).join(', ')] : null,
    s.usb.length
      ? [t('vmx.r_usb', 'USB devices'), s.usb.map((u) => u.description || `${u.vendor_id}:${u.product_id}`).join(', ')]
      : null,
    s.choice === 'windows'
      ? [t('vmx.r_security', 'Security'), t('vmx.r_win_sec', 'UEFI, Secure Boot and the security chip (TPM) on')]
      : null,
    s.choice === 'cloud' ? [t('vmx.r_user', 'Sign in as'), s.cloud.user] : null,
    s.choice === 'windows' && s.gaming ? gamingReview(s) : null,
    s.choice === 'cloud' ? roleReviewRow(s.cloud.role) : null,
  ].filter(Boolean);
  return html`<dl class="vmx-facts-list">${rows.map((r) => html`<div><dt>${r[0]}</dt><dd>${r[1]}</dd></div>`)}</dl>
    <p class="vmx-label">${t('vmx.r_then', 'Create will:')}</p>
    <ol class="vmx-plan">${plannedSteps(s).map((p) => html`<li>${p}</li>`)}</ol>
    <div class="vmx-progress" hidden><progress class="vmx-progress-bar" max="100"></progress><p class="vmx-progress-words" role="status" aria-live="polite"></p></div>`;
}

// ---------- reading each step back ----------

const q = (root, sel) => /** @type {HTMLInputElement | null} */ (root.querySelector(sel));

function readDetails(root, s) {
  const name = q(root, '#vmx-wiz-name');
  if (name) s.name = name.value.trim();
  const picked = q(root, 'input[name="vmx-entry"]:checked');
  if (picked) s.entry = s.data.catalog.find((e) => e.id === picked.value) || null;
  if (s.choice === 'haos') s.entry = catalogFor('haos', s.data.catalog)[0] || null;
  if (s.choice === 'router') readRouter(root, s);
  if (['windows', 'own', 'android'].includes(s.choice)) s.isoPath = q(root, '#vmx-wiz-iso')?.value || '';
  if (s.choice === 'windows') {
    s.sata = !!q(root, '#vmx-wiz-sata')?.checked;
    readWinSetup(root, s.win);
  }
  if (s.choice === 'windows' && s.gaming) readGaming(root, s);
  if (s.choice === 'own') {
    s.ownKind = q(root, 'input[name="vmx-own"]:checked')?.value || 'iso';
    s.diskImagePath = s.ownKind === 'disk' ? q(root, '#vmx-wiz-disk')?.value || '' : '';
    if (s.ownKind === 'disk') s.isoPath = '';
    s.hw.os_family = q(root, '#vmx-wiz-os')?.value || 'linux';
  }
  if (s.choice === 'import')
    s.importPath = (q(root, '#vmx-wiz-import-path')?.value || '').trim() || q(root, '#vmx-wiz-import')?.value || '';
  if (s.choice === 'cloud') {
    s.cloud = {
      user: (q(root, '#vmx-ci-user')?.value || '').trim(),
      keys: sshKeysFrom(q(root, '#vmx-ci-keys')?.value),
      password: q(root, '#vmx-ci-pass')?.value || '',
      address: (q(root, '#vmx-ci-ip')?.value || '').trim(),
      gateway: (q(root, '#vmx-ci-gw')?.value || '').trim(),
      role: readRole(root),
    };
  }
  if (s.choice === 'haos') {
    s.usb = [];
    root.querySelectorAll('input[data-usb]:checked').forEach((box) => {
      const [vid, pid] = String(/** @type {HTMLElement} */ (box).dataset.usb).split(':');
      const d = s.data.usb.find((x) => x.vendor_id === vid && x.product_id === pid);
      if (d)
        s.usb.push({
          vendor_id: vid,
          product_id: pid,
          description: d.description || d.product || '',
          manufacturer: d.manufacturer || '',
          serial: d.serial || '', // that exact stick, by its serial or socket (ADR 0014)
          sysfs_path: d.sysfs_path || '',
        });
    });
  }
}

function readSize(root, s) {
  s.hw.vcpus = Number(q(root, '#vmx-wiz-cpu')?.value) || s.hw.vcpus;
  s.hw.ram_gb = Number(q(root, '#vmx-wiz-ram')?.value) || s.hw.ram_gb;
  if (q(root, '#vmx-wiz-disk-gb'))
    s.hw.disk_size_gb = Math.max(5, Number(q(root, '#vmx-wiz-disk-gb').value) || s.hw.disk_size_gb);
  s.network = q(root, 'input[name="vmx-net"]:checked')?.value || s.network;
  s.shares = [];
  root.querySelectorAll('input[data-share]:checked').forEach((box) => {
    const sh = s.data.shares.find((x) => x.name === /** @type {HTMLElement} */ (box).dataset.share);
    if (sh) s.shares.push(sh);
  });
  s.autostart = !!q(root, '#vmx-wiz-auto')?.checked;
  s.startNow = !!q(root, '#vmx-wiz-start')?.checked;
  const more = root.querySelector('[data-more]');
  if (!more) return;
  s.moreOpen = /** @type {HTMLDetailsElement} */ (more).open;
  s.hw.firmware = q(root, 'input[name="vmx-fw"]:checked')?.value || s.hw.firmware;
  s.hw.tpm_enabled = !!q(root, '#vmx-wiz-tpm')?.checked;
  s.hw.secure_boot = s.hw.firmware === 'uefi' && !!q(root, '#vmx-wiz-secure')?.checked;
  s.hw.video_adapter = q(root, '#vmx-wiz-video')?.value || s.hw.video_adapter;
  s.hw.disk_bus = q(root, '#vmx-wiz-bus')?.value || s.hw.disk_bus;
  s.hw.override = !!q(root, '#vmx-wiz-override')?.checked;
  s.driverPick = q(root, '#vmx-wiz-driver')?.value || '';
  if (s.driverPick) s.driverIsoPath = s.driverPick;
}

/** Sets the sliders and the disk to a ready size. */
function applySize(root, s, key) {
  const fit = fitToHost({ ...s.hw, ...SIZES[key] }, vmState.telemetry);
  const set = (sel, v) => {
    const el = q(root, sel);
    if (el) {
      el.value = String(v);
      el.dispatchEvent(new Event('input', { bubbles: true }));
    }
  };
  set('#vmx-wiz-cpu', fit.vcpus);
  set('#vmx-wiz-ram', fit.ram_gb);
  set('#vmx-wiz-disk-gb', fit.disk_size_gb);
  root
    .querySelectorAll('[data-size]')
    .forEach((b) =>
      b.setAttribute('aria-pressed', /** @type {HTMLElement} */ (b).dataset.size === key ? 'true' : 'false')
    );
}

/** What stops the wizard leaving a step, in words, or "". */
export function stepProblem(s) {
  if (s.step === 1 && !CHOICE_IDS.includes(s.choice)) return t('vmx.need_choice', 'Choose what to run.');
  if (s.step !== 2) return '';
  if (['download', 'cloud', 'haos'].includes(s.choice) && !s.entry)
    return t('vmx.need_entry', 'Choose one from the list.');
  if (s.choice === 'windows' && !s.isoPath)
    return t('vmx.need_win_iso', 'Download the Windows installer and choose it here.');
  if (s.choice === 'windows' && winSetupProblem(s.win)) return winSetupProblem(s.win);
  if (s.choice === 'windows' && s.gaming && gamingProblem(s)) return gamingProblem(s);
  if (s.choice === 'android' && !s.isoPath)
    return t('vmand.need_iso', 'Save an Android disc into Disc images and choose it here.');
  if (s.choice === 'own' && !s.isoPath && !s.diskImagePath)
    return t('vmx.need_file', 'Choose an installer or a disk file.');
  if (s.choice === 'import' && !s.importPath) return t('vmx.need_import', 'Choose the file to import.');
  if (s.choice === 'router') {
    const why = routerProblem(s.router, s.isoPath);
    if (why) return why;
  }
  if (s.choice === 'cloud') {
    const why = cloudProblem(s.cloud);
    if (why) return why;
  }
  if (!nameOk(s.name)) return t('vmd.name_rule', '2 to 64 characters. Spaces are fine; / \\ < > " and ` are not.');
  if (vmState.list.some((v) => String(v.name).toLowerCase() === s.name.toLowerCase()))
    return t('vmx.name_taken', 'A machine with this name exists already.');
  return '';
}

// ---------- create ----------

async function followDownload(taskId, onProgress) {
  for (let i = 0; i < 7200; i += 1) {
    const tasks = await api.get('/api/vms/catalog/tasks').catch(() => []);
    const task = (Array.isArray(tasks) ? tasks : []).find((x) => x.task_id === taskId);
    if (task) {
      onProgress(task);
      if (task.status === 'completed') return task.path || '';
      if (['failed', 'checksum_mismatch', 'cancelled'].includes(task.status))
        throw new Error(task.error || task.status);
    }
    await new Promise((r) => setTimeout(r, 1500));
  }
  throw new Error(t('vmx.dl_slow', 'The download did not finish.'));
}

/** Makes sure a catalog entry is on the NAS; resolves its path. */
async function ensureEntry(entry, onProgress) {
  const res = await api.post(`/api/vms/catalog/${encodeURIComponent(entry.id)}/download`, {});
  if (res?.path) return res.path;
  return followDownload(res?.task_id, onProgress);
}

async function runCreate(modal, s) {
  const box = /** @type {HTMLElement | null} */ (modal.querySelector('.vmx-progress'));
  const bar = /** @type {HTMLProgressElement | null} */ (modal.querySelector('.vmx-progress-bar'));
  const words = modal.querySelector('.vmx-progress-words');
  const say = (text, pct = null) => {
    if (box) box.hidden = false;
    if (words) words.textContent = pct == null ? text : `${text} (${Math.round(pct)}%)`;
    if (bar) {
      if (pct == null) bar.removeAttribute('value');
      else bar.value = pct;
    }
  };
  if (s.entry) {
    say(t('vmx.dl_now', 'Downloading {name}…', { name: s.entry.name }));
    const path = await ensureEntry(s.entry, (task) =>
      say(t('vmx.dl_now', 'Downloading {name}…', { name: s.entry.name }), task.progress_pct)
    );
    if (isDiskFile(path)) s.diskImagePath = path;
    else s.isoPath = path;
    s.catalogId = s.entry.id;
  }
  if (s.choice === 'windows') {
    const drivers = driverEntry(s.data.catalog);
    if (drivers) {
      say(t('vmx.dl_now', 'Downloading {name}…', { name: drivers.name }));
      s.driverIsoPath = await ensureEntry(drivers, (task) =>
        say(t('vmx.dl_now', 'Downloading {name}…', { name: drivers.name }), task.progress_pct)
      );
    }
  }
  say(t('vmx.making', 'Making the machine…'));
  let res;
  if (s.choice === 'import') {
    res = await api.post('/api/vms/import', {
      path: s.importPath,
      name: s.name,
      vcpus: s.hw.vcpus,
      ram_gb: s.hw.ram_gb,
      bridge: s.network,
      autostart: s.autostart,
    });
  } else {
    const body = createPayload(s);
    res = await api.post('/api/vms', s.choice === 'windows' && s.gaming ? gamingPayload(body, s) : body);
  }
  const id = res?.id || res?.vm?.id || res?.vm_id || '';
  if (s.startNow && id) await startWhenMade(s, id, res?.job_id, say);
  return id;
}

/**
 * Starts the new machine. An import answers while its disks are still being converted in a job,
 * and a machine whose disks are being copied is refused a start, so that job is followed first.
 */
async function startWhenMade(s, id, jobId, say) {
  const notStarted = (error) =>
    showToast(
      t('vmx.made_not_started', '{name} was made but did not start: {error}', { name: s.name, error }),
      'warning'
    );
  if (jobId) {
    const copying = t('vmx.clone_working', 'Copying the disks…');
    const end = await followVmJob(jobId, (job) =>
      say(jobDetail(job) || copying, typeof job?.percent === 'number' ? job.percent : null)
    );
    if (end.status !== 'done') {
      notStarted(end.error || t('vmx.err_generic', 'It stopped with an error.'));
      return;
    }
  }
  say(t('vmx.starting', 'Starting…'));
  try {
    const res = await api.post(`/api/vms/${encodeURIComponent(id)}/action`, { action: 'start' });
    for (const warning of startWarnings(res)) showToast(warning, 'warning'); // as a start from its tile says
  } catch (err) {
    notStarted(refusalText(err));
  }
}

// ---------- the dialog ----------

function chooseDefaults(s) {
  const key = `${s.choice}|${s.entry?.id || ''}|${s.gaming ? 'gaming' : ''}`;
  if (s.hwKey === key) return;
  const os = s.choice === 'own' ? s.hw.os_family : null;
  const want = defaultsFor(s.choice, s.entry);
  if (s.gaming) want.disk_size_gb = 128; // room for a few games (vm_presets' Gaming PC)
  s.hw = fitToHost(want, vmState.telemetry);
  if (os) s.hw.os_family = os;
  s.hwKey = key;
  s.network = defaultNetwork(vmState.networks, wantsHome(s)); // private unless it needs the home network
}

/** A machine that goes on the home network: its catalog entry says so, it is Home Assistant OS, or
 *  the household chose "On my home network" for new machines (Virtual Machines settings). */
export const wantsHome = (s) => s.choice === 'haos' || s.entry?.network === 'home' || vmState.homeForNew === true;

/** How Linux inside opens a shared folder: the server's own command, else the one for the way the
 *  new machine shares folders (virtiofs or 9p). */
function shareHint(share) {
  return share?.linux || mountCommand(share?.tag || share?.name, share?.method);
}

/** The folders a machine can be given: the VM page's own list (with the mount tag and command, and
 *  the way a new machine shares them: virtiofs or 9p; an older server says none, which is 9p), else,
 *  from an older server, the NAS's shares. */
async function loadShares() {
  const own = await api.get('/api/vms/share-folders').catch(() => null);
  const method = own?.method === 'virtiofs' ? 'virtiofs' : '9p';
  if (own && Array.isArray(own.folders))
    return own.folders.map((f) => ({
      name: f.name,
      path: f.path,
      tag: f.mount_tag || f.name,
      linux: f.linux_hint || '',
      method,
    }));
  const res = await api.get('/api/storage/shares').catch(() => ({ shares: [] }));
  return (res?.shares || []).filter((x) => x.mountpoint).map((x) => ({ name: x.name, path: x.mountpoint }));
}

/** USB devices with the server's radio marks (usb-picker), else the plain list from an older server. */
async function loadUsb() {
  const picked = await api.get('/api/vms/usb-picker').catch(() => null);
  if (Array.isArray(picked)) return picked;
  const plain = await api.get('/api/vms/usb-devices').catch(() => []);
  return Array.isArray(plain) ? plain : [];
}

/** The network the household gives new machines (GET /api/vms/household); an older server has none. */
async function readHomeForNew() {
  const house = await Promise.resolve()
    .then(() => api.get('/api/vms/household'))
    .catch(() => null);
  vmState.homeForNew = house?.settings?.network === 'home';
  vmState.newPlace = newMachinePlace(house);
}

async function loadData(s) {
  const [catalog, , shares, usb, nets] = await Promise.all([
    api.get('/api/vms/catalog').catch(() => []),
    loadIsos(),
    loadShares(),
    loadUsb(),
    vmState.networks.length ? Promise.resolve(vmState.networks) : api.get('/api/vms/networks').catch(() => []),
    readHomeForNew(),
  ]);
  if (!vmState.telemetry) {
    // opened from Settings before the VM window read the host's numbers (VMs report 18)
    const tel = await api.get('/api/vms/telemetry').catch(() => null);
    if (tel && typeof tel === 'object') vmState.telemetry = tel;
  }
  if (Array.isArray(nets) && nets.length) vmState.networks = nets;
  s.data = {
    catalog: Array.isArray(catalog) ? catalog : [],
    isos: vmState.isos || [],
    disks: vmState.diskImages || [],
    shares,
    usb,
  };
  if (!s.network || s.network === 'nat') s.network = defaultNetwork(vmState.networks, wantsHome(s));
}

/**
 * Opens the wizard. `isoPath` (Disc images' New machine) starts it on "your own ISO" with that disc.
 * @param {{ isoPath?: string, diskImagePath?: string, importPath?: string, pick?: string }} [opts]
 */
export function openVmCreateWizard(opts = {}) {
  const s = newWizardState();
  startOn(s, opts);
  const names = stepNames();
  // inside the open VM window the flow fills it, as its board; from elsewhere (Settings) a dialog
  const win = document.getElementById('vm-manager-window');
  const host = win && win.style.display !== 'none' ? win : null;
  const steps = html`<ol class="vm-steps vmcr-steps" aria-label="${t('vmst.steps', 'Steps')}" data-i18n-aria-label="vmst.steps">${names.map(
    (n, i) => html`<li data-wiz-step="${i + 1}"><span class="vm-step-n" aria-hidden="true">${i + 1}</span> ${n}</li>`
  )}</ol>`;
  /** @type {ReturnType<typeof setTimeout> | null} */
  let searchTimer = null;
  const clearSearchTimer = () => {
    if (searchTimer !== null) {
      clearTimeout(searchTimer);
      searchTimer = null;
    }
  };
  const { modal, close: closeDlg } = openVmDialog({
    id: 'modal-vm-wizard',
    title: t('vmcv.new', 'New machine'),
    wide: true,
    host,
    aside: host ? steps : '', // in the window the steps sit in the head's row, as on the board
    body: html`${host ? '' : steps}
      <div class="vmx-wiz-step"></div>
      <p class="vmx-note is-warn vmx-wiz-problem" role="alert" hidden></p>`,
    footer: html`<div class="vmcr-x-slot"></div>
      <button type="button" class="btn-pill-toggle is-small" data-wiz="cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-small" data-wiz="back">${t('vmst.back', 'Back')}</button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-wiz="next">${t('vmst.next', 'Next')}</button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-wiz="express">${t('vmcv.create_start', 'Create and start')}</button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-wiz="create">${t('vmx.create_go', 'Create')}</button>`,
  });
  modal.dataset.wizard = '1';
  bindBridgeLink(modal); // "Create a bridge…" under the network choice
  const stepBox = /** @type {HTMLElement} */ (modal.querySelector('.vmx-wiz-step'));
  const problem = /** @type {HTMLElement} */ (modal.querySelector('.vmx-wiz-problem'));
  const btn = (k) => /** @type {HTMLButtonElement} */ (modal.querySelector(`.vmx-dlg-foot > [data-wiz="${k}"]`));
  const slot = /** @type {HTMLElement} */ (modal.querySelector('.vmcr-x-slot'));

  const close = () => {
    clearSearchTimer();
    closeDlg();
  };
  const render = () => {
    clearSearchTimer();
    const by = { 1: stepWhat, 2: stepDetails, 3: stepSize, 4: stepReview };
    stepBox.innerHTML = String(by[s.step](s));
    modal.dataset.step = String(s.step);
    const shown = s.step === 1 ? '1' : '2';
    modal.querySelectorAll('[data-wiz-step]').forEach((li) => {
      if (/** @type {HTMLElement} */ (li).dataset.wizStep === shown) li.setAttribute('aria-current', 'step');
      else li.removeAttribute('aria-current');
    });
    const picked = s.step === 1 && !!s.choice;
    slot.innerHTML = s.step === 1 ? String(expressHtml(s, vmState.telemetry, vmState.newPlace)) : '';
    btn('back').hidden = s.step === 1;
    btn('cancel').hidden = s.step === 1; // the header's ✕ closes the first screen
    btn('next').hidden = s.step === STEP_COUNT || (s.step === 1 && !picked);
    btn('next').textContent = s.step === 1 ? t('vmcv.customize', 'Customize first') : t('vmst.next', 'Next');
    btn('next').classList.toggle('is-primary', !(s.step === 1 && expressOk(s)));
    btn('express').hidden = !(s.step === 1 && expressOk(s));
    btn('create').hidden = s.step !== STEP_COUNT;
    problem.hidden = true;
    const first = /** @type {HTMLElement | null} */ (
      stepBox.querySelector(
        s.step === 1
          ? '.vmcr-sys[aria-pressed="true"], .vmcr-door'
          : '[aria-pressed="true"], input:not([type="hidden"]), select, button'
      )
    );
    first?.focus();
  };

  /** A system of the grid is chosen: its name, size and network are set, and the screen shows them. */
  const choose = (choice, entryId, gaming = false) => {
    // Windows comes from Microsoft's page (its entry is a guide, not a download); Android has no entry
    const entry = entryId && choice !== 'windows' ? s.data.catalog.find((x) => String(x.id) === entryId) || null : null;
    if (s.choice !== choice || (s.entry?.id || '') !== (entry?.id || '') || s.gaming !== gaming) {
      if (choice === 'android') s.isoPath = ''; // not a disc another choice picked
      s.choice = choice;
      s.entry = entry;
      s.gaming = gaming;
      s.nameTouched = false;
      s.name = suggestName(
        entry
          ? entry.distribution || entry.name
          : gaming
            ? t('vmgpu.tile', 'Gaming PC')
            : choiceCards().find((c) => c.id === choice)?.title,
        vmState.list.map((v) => v.name)
      );
      if (gaming && !s.gpus)
        loadGpus(s).then(() => {
          if (!modal.isConnected || s.step !== 2) return;
          readDetails(stepBox, s);
          render();
        });
      s.usb =
        choice === 'haos'
          ? s.data.usb.filter(looksLikeRadioStick).map((d) => ({
              vendor_id: d.vendor_id,
              product_id: d.product_id,
              description: d.description || d.product || '',
              serial: d.serial || '',
              sysfs_path: d.sysfs_path || '',
            }))
          : [];
      chooseDefaults(s);
      if (choice === 'router') {
        s.router = routerDefaults(networkChoices(), s.data.catalog);
        s.autostart = true; // a router starts with the NAS
        if (!s.data.netCards)
          loadNetCards().then((cards) => {
            s.data.netCards = cards;
            if (s.step !== 2 || s.choice !== 'router') return;
            readDetails(stepBox, s); // keep what was typed
            render();
          });
      }
    }
    render();
  };

  const read = () => {
    if (s.step === 2) readDetails(stepBox, s);
    if (s.step === 3) readSize(stepBox, s);
  };
  const go = (to) => {
    read();
    if (to > s.step) {
      const why = stepProblem(s);
      if (why) {
        problem.textContent = why;
        problem.hidden = false;
        return;
      }
    }
    if (s.step === 2 && to === 3) chooseDefaults(s);
    s.step = Math.max(1, Math.min(STEP_COUNT, to));
    render();
  };

  stepBox.addEventListener('click', async (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    const filter = /** @type {HTMLElement | null} */ (target.closest('[data-filter]'));
    if (filter) {
      s.pick.filter = filter.dataset.filter || 'all';
      stepBox
        .querySelectorAll('[data-filter]')
        .forEach((b) => b.setAttribute('aria-pressed', b === filter ? 'true' : 'false'));
      return redrawGrid();
    }
    const choice = /** @type {HTMLElement | null} */ (target.closest('[data-choice]'));
    if (choice) {
      const id = choice.dataset.choice || '';
      if (choice.classList.contains('vmcr-sys'))
        return choose(id, choice.dataset.entry || '', choice.dataset.gaming === '1');
      // an own disc image or a disk to import: its own questions come next
      if (s.choice !== id) {
        s.choice = id;
        s.entry = null;
        s.gaming = false;
        s.usb = [];
        s.nameTouched = false;
        s.name = suggestName(
          choiceCards().find((c) => c.id === id)?.title,
          vmState.list.map((v) => v.name)
        );
      }
      return go(2);
    }
    const size = /** @type {HTMLElement | null} */ (target.closest('[data-size]'))?.dataset.size;
    if (size) return applySize(stepBox, s, size);
    const act = /** @type {HTMLElement | null} */ (target.closest('[data-wiz]'))?.dataset.wiz;
    if (act === 'rescan') {
      readDetails(stepBox, s);
      await loadIsos();
      s.data.isos = vmState.isos || [];
      s.data.disks = vmState.diskImages || [];
      render();
    }
  });
  stepBox.addEventListener('change', (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (el.name === 'vmx-entry') {
      const entry = s.data.catalog.find((x) => x.id === el.value);
      const nameBox = q(stepBox, '#vmx-wiz-name');
      if (entry && nameBox && (!nameBox.value || nameBox.dataset.auto !== 'no'))
        nameBox.value = suggestName(
          entry.distribution || entry.name,
          vmState.list.map((v) => v.name)
        );
    }
    if (el.id === 'vmx-wiz-name') s.nameTouched = true;
    if (el.id === 'vmx-win-auto') toggleWinSetup(stepBox);
    if (el.name === 'vmx-ci-role') syncRoleFields(stepBox);
    if (el.id === 'vmx-wiz-override') {
      s.hw.override = el.checked;
      const ram = q(stepBox, '#vmx-wiz-ram');
      if (ram) ram.max = String(ramLimit(s));
    }
  });
  const redrawGrid = () => {
    clearSearchTimer();
    const grid = stepBox.querySelector('.vmcr-grid');
    if (grid) grid.innerHTML = String(gridHtml(s));
  };
  stepBox.addEventListener('input', (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (el.id === 'vmcr-search') {
      s.pick.query = el.value;
      clearSearchTimer();
      if (!el.value) return redrawGrid();
      searchTimer = setTimeout(() => {
        searchTimer = null;
        redrawGrid();
      }, 100);
      return;
    }
    if (el.id === 'vmx-wiz-cpu')
      q(stepBox, '#vmx-wiz-cpu-out').textContent = t(
        'vmx.vcpus',
        '{n, plural, one {# processor} other {# processors}}',
        { n: Number(el.value) }
      );
    if (el.id === 'vmx-wiz-ram')
      q(stepBox, '#vmx-wiz-ram-out').textContent = t('vmx.ram_gb', '{gb} GB memory', { gb: Number(el.value) });
    if (['vmx-wiz-cpu', 'vmx-wiz-ram', 'vmx-wiz-disk-gb'].includes(el.id)) {
      // a ready size stays pressed only while the numbers are its own
      const hw = {
        ...s.hw,
        vcpus: Number(q(stepBox, '#vmx-wiz-cpu')?.value) || s.hw.vcpus,
        ram_gb: Number(q(stepBox, '#vmx-wiz-ram')?.value) || s.hw.ram_gb,
        disk_size_gb: Number(q(stepBox, '#vmx-wiz-disk-gb')?.value) || s.hw.disk_size_gb,
      };
      const now = sizeOf(hw);
      stepBox
        .querySelectorAll('[data-size]')
        .forEach((b) =>
          b.setAttribute('aria-pressed', /** @type {HTMLElement} */ (b).dataset.size === now ? 'true' : 'false')
        );
    }
  });
  btn('cancel').addEventListener('click', close);
  btn('back').addEventListener('click', () => go(s.step - 1));
  btn('next').addEventListener('click', () => go(s.step + 1));
  slot.addEventListener('click', (e) => {
    // a chip of the Express setup opens Customize on the details
    if (/** @type {HTMLElement} */ (e.target).closest('[data-wiz="next"]')) go(2);
  });
  const createNow = async () => {
    const all = modal.querySelectorAll('.vmx-dlg-foot button');
    all.forEach((b) => (/** @type {HTMLButtonElement} */ (b).disabled = true));
    try {
      await runCreate(modal, s);
      showToast(
        t('toast.virtual_machine_created_successfully', "Virtual machine '{name}' created successfully!", {
          name: s.name,
        }),
        'success'
      );
      close();
      vmState.reload?.();
    } catch (err) {
      all.forEach((b) => (/** @type {HTMLButtonElement} */ (b).disabled = false));
      problem.textContent = t('toast.failed_to_create_vm', 'Failed to create VM: {error}', { error: refusalText(err) });
      problem.hidden = false;
    }
  };
  btn('create').addEventListener('click', createNow);
  btn('express').addEventListener('click', () => {
    // made and started as it is shown: the details' checks still apply (the name, a free name)
    s.startNow = true;
    const why = stepProblem({ ...s, step: 2 });
    if (why) {
      problem.textContent = why;
      problem.hidden = false;
      return;
    }
    createNow();
  });

  render();
  loadData(s).then(() => {
    if (!modal.isConnected) return;
    const picked = opts.pick ? s.data.catalog.find((x) => String(x.id) === String(opts.pick)) : null;
    if (s.step === 1 && picked) return choose(choiceForEntry(picked), String(picked.id)); // Disc images' New machine
    if (s.step === 1) return render(); // the catalog's systems are in
    // what was typed on this step while the lists loaded is kept, and so is the field being typed in
    const typing = /** @type {HTMLElement | null} */ (stepBox.querySelector(':focus'))?.id || '';
    read();
    render();
    if (typing)
      /** @type {HTMLElement | undefined} */ (
        [...stepBox.querySelectorAll('[id]')].find((el) => el.id === typing)
      )?.focus();
  });
  return modal;
}
