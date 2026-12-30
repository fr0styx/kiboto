// The VM settings dialog and the QEMU error dialog.
// Part of vm-manager.js, split out by ARC-5.

import { shareReadOnly, shareRecord } from './power.js';
import { api } from '../../api.js';
import { escapeHtml } from '../../utils.js';
import { showToast } from '../../toast.js';
import { t } from '../../i18n.js';

// An icon next to translated words: screen readers skip it (UX-35)
const ico = (e) => `<span aria-hidden="true">${e}</span>`;
import { makeDraggable, bringToFront } from '../dock.js';
import { keepFull, vmState } from './state.js';
import { asDialog, askBeforeDiscard } from './dialog-a11y.js';
import { usbUseNote, confirmUsbUse } from './usb-use.js';
import { usbEntryCard, usbPickValue, sameUsbDevice } from './usb-entries.js';
import { openVmDevicesPage } from './devices-page.js';
import { loadIsos, fillIsoSelect } from './isos.js';
import { openKvmDiagnosticsModal } from './connect-modal.js';
import { vtpmBadgeHtml } from './shared.js';
import { loadVmDashboard } from '../vm-manager.js';
import { formatFixed } from '../../format.js';
import { editExtraHtml, bindEditExtra, editExtraPayload } from './edit-extra.js';
import { bindCpuLayout, cpuLayoutHtml, cpuLayoutPayload } from './cpu-layout.js';
import { sectionize } from './edit-sections.js';
import { openWhyStopped } from './why-stopped.js';
import { bindGpuOptions, functionsOf, gpuOptionsHtml, isDisplay } from './gpu-options.js';
import { isPrimaryHostRenderGpu, primaryRenderGpuBlastBannerHtml } from './gpu-blast.js';

/**
 * Opens detailed Error Modal when QEMU hypervisor fails to launch
 */
export function openQemuErrorModal(vmName, errorMsg, vmId = null) {
  let modal = document.getElementById('modal-qemu-error');
  if (!modal) {
    modal = document.createElement('div');
    modal.id = 'modal-qemu-error';
    modal.className = 'smart-modal-backdrop';
    document.body.appendChild(modal);
  } else {
    modal.className = 'smart-modal-backdrop';
  }

  modal.innerHTML = `
    <div class="smart-modal-window vm-modal-window vme-size">
      <div class="smart-modal-header kb-note--crit">
        <div class="smart-modal-title vme-row-crit">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="7.86 2 16.14 2 22 7.86 22 16.14 16.14 22 7.86 22 2 16.14 2 7.86 7.86 2"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
          <span>${t('vmd.fail_title', 'The virtual machine could not start')}</span>
        </div>
        <button type="button" id="qemu-error-close" class="modal-close-btn kb-muted" style="cursor: pointer; font-size: 16px;" aria-label="${t('diagnostics.close_btn', 'Close')}" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn" data-i18n-title="diagnostics.close_btn">✕</button>
      </div>
      <div class="smart-modal-body vme-col">
        <div class="vme-fs13-strong">
          ${t('vmd.fail_msg', '{name} could not start. The hypervisor reported this error:', { name: `<strong>${escapeHtml(vmName)}</strong>` })}
        </div>
        <div class="qemu-error-box kb-note--crit kb-box" style="padding: 12px; font-size: var(--kb-fs-xs); line-height: 1.5; white-space: pre-wrap; word-break: break-all; max-height: 160px; overflow-y: auto;">${escapeHtml(errorMsg || t('vmd.fail_exit', 'The process stopped early with an error code.'))}</div>
        <div class="vme-xs-muted">
          <strong>${t('vmd.try_this', 'What to try:')}</strong>
          <ul class="vme-x">
            <li>${t('vmd.try_kvm', 'Check that KVM acceleration ({path}) is available.', { path: '<code>/dev/kvm</code>' })}</li>
            <li>${t('vmd.try_paths', 'Check that the boot ISO and the virtual disk exist and are not in use.')}</li>
            <li>${t('vmd.try_ram', 'Check that the server has enough free memory.')}</li>
          </ul>
        </div>
      </div>
      <div class="smart-modal-footer vme-row-box">
        <button id="btn-qemu-error-diag" class="btn-console-act" style="color: var(--kb-text-accent);">
          ${ico('🛠️')} ${t('vmd.run_diag', 'Run KVM checks')}
        </button>
        ${
          vmId
            ? `
          <button id="btn-qemu-error-edit" class="btn-console-act vme-strong-box">
            ${ico('⚙️')} ${t('vmd.edit_settings', 'Edit VM settings')}
          </button>
        `
            : ''
        }
        ${
          vmId
            ? `<button type="button" id="btn-qemu-error-why" class="btn-console-act vme-strong-box">${escapeHtml(t('vmx.why', 'Why it stopped'))}</button>`
            : ''
        }
        <button id="btn-qemu-error-dismiss" class="btn-console-act vme-soft-box">
          ${t('vmd.dismiss', 'Dismiss')}
        </button>
      </div>
    </div>
  `;

  modal.classList.add('open');
  modal.style.display = 'flex';

  const closeBtn = modal.querySelector('#qemu-error-close');
  const dismissBtn = modal.querySelector('#btn-qemu-error-dismiss');
  const diagBtn = modal.querySelector('#btn-qemu-error-diag');
  const editBtn = modal.querySelector('#btn-qemu-error-edit');

  const close = () => {
    modal.classList.remove('open');
    modal.style.display = 'none';
  };

  if (closeBtn) closeBtn.onclick = close;
  if (dismissBtn) dismissBtn.onclick = close;
  modal.onclick = (e) => {
    if (e.target === modal) close();
  };

  if (diagBtn) {
    diagBtn.onclick = () => {
      close();
      openKvmDiagnosticsModal();
    };
  }
  if (editBtn && vmId) {
    editBtn.onclick = () => {
      close();
      openVmEditModal(vmId);
    };
  }
  const whyBtn = modal.querySelector('#btn-qemu-error-why');
  if (whyBtn && vmId) {
    whyBtn.onclick = () => {
      close();
      openWhyStopped(vmId, { onEdit: () => openVmEditModal(vmId), onChecks: () => openKvmDiagnosticsModal() });
    };
  }
}

/**
 * Opens VM Configuration / Edit Modal (#modal-vm-edit)
 * Allows modifying RAM, vCPUs, description, attached ISO, boot order, and autostart
 */
/** A disk that is there already: it has a file, or a name its file will be made from. */
export function isExistingDisk(disk) {
  return !!(disk && (disk.path || disk.name || disk.size_gb));
}

/** The name shown for a disk; one made without a name shows its file's name. */
export function diskLabel(disk, idx) {
  if (disk?.name) return disk.name;
  const file =
    String(disk?.path || '')
      .split('/')
      .pop() || '';
  return file.replace(/\.(qcow2|raw|img)$/, '') || `data-disk-${idx}`;
}

/** The disks to save, and the ones whose size grew (sent to disk/resize after the save). A disk
 * that is there already is sent as it is stored, with its file; a new one with its name. */
export function disksFromRows(rows) {
  const disks = [];
  const grow = [];
  for (const row of rows) {
    const size = parseInt(row.querySelector('.disk-size')?.value, 10);
    const bus = row.querySelector('.disk-bus')?.value || 'virtio';
    if ('size' in row.dataset) {
      const was = parseInt(row.dataset.size, 10) || 0;
      const disk = { name: row.dataset.name || '', size_gb: was, bus };
      if (row.dataset.path) disk.path = row.dataset.path;
      if (row.dataset.format) disk.format = row.dataset.format;
      disks.push(disk);
      if (size > was) grow.push({ disk_index: disks.length, new_size_gb: size });
      continue;
    }
    const name = row.querySelector('.disk-name')?.value?.trim();
    if (name && size > 0) disks.push({ name, size_gb: size, bus });
  }
  return { disks, grow };
}

/** How many of each list the dialog was drawn with: the server refuses the save when its stored
 *  machine has a different number, so a dialog drawn from a partial record cannot empty them. */
export function seenCounts(vm) {
  const n = (k) => (Array.isArray(vm?.[k]) ? vm[k].length : 0);
  return {
    usb_passthrough: n('usb_passthrough'),
    pci_passthrough: n('pci_passthrough'),
    host_shares: n('host_shares'),
    secondary_disks: n('secondary_disks'),
  };
}

/**
 * Opens a machine's settings, always from its full record read just now (GET /api/vms/{id}): the
 * list may hold only the light refresh's fields, and a save from those emptied the machine's
 * devices, shares and extra disks (VM R1). When that read fails nothing opens, so nothing is saved.
 * `vmObj` only names the machine in the message then.
 *
 * With `opts.host` the same form is drawn inside that element (the machine page's Settings tab,
 * vmcv-c): no window of its own, no title bar, Cancel and a save call `opts.onClose`.
 * @param {string} vmId
 * @param {any} [vmObj]
 * @param {{ host?: HTMLElement, onClose?: () => void }} [opts]
 */
export async function openVmEditModal(vmId, vmObj = null, opts = {}) {
  const [fresh, , tel] = await Promise.all([
    api.get(`/api/vms/${vmId}`).catch(() => null),
    loadIsos(),
    vmState.telemetry ? Promise.resolve(vmState.telemetry) : api.get('/api/vms/telemetry').catch(() => null),
  ]);
  if (tel) vmState.telemetry = tel;
  const targetVm = fresh && fresh.id === vmId ? keepFull(fresh) : null;
  if (!targetVm) {
    const name = vmObj?.name || vmState.list.find((v) => v.id === vmId)?.name || vmId;
    showToast(
      t('vmd.edit_unread', 'Could not read the settings of {name} just now, so they did not open. Try again.', {
        name,
      }),
      'error'
    );
    return null;
  }

  const inline = !!opts.host;
  let modal = inline ? null : document.getElementById('modal-vm-edit');
  if (inline) {
    document.getElementById('modal-vm-edit')?.remove(); // one form at a time: the ids are the same
    modal = /** @type {HTMLElement} */ (opts.host);
    modal.className = 'vme-inline';
  } else if (!modal) {
    modal = document.createElement('div');
    modal.id = 'modal-vm-edit';
    modal.className = 'smart-modal-backdrop';
    document.body.appendChild(modal);
  } else {
    modal.className = 'smart-modal-backdrop';
  }

  const renderModal = (targetVm) => {
    const isRunning = targetVm.state === 'running';
    const budget = vmState.telemetry?.memory_budget || {
      total_host_ram_gb: 32.0,
      safe_max_vm_ram_gb: 28.8,
      safe_slider_max_gb: 28,
      safe_headroom_gb: 20.8,
      override_max_ram_gb: 31.0,
    };
    const hostThreads = vmState.telemetry?.cpu_capacity?.host_threads || 8;
    const currentBootOrder = targetVm.boot_order || (targetVm.iso_path ? 'iso' : 'disk');
    const targetFirmware = targetVm.firmware || 'seabios';
    const targetVideo = targetVm.video_adapter || targetVm.display_adapter || 'virtio-gpu';
    // how the machine shares folders: virtiofs only for one made with it, 9p for every other
    const shareDriver = targetVm.folder_sharing === 'virtiofs' ? 'virtiofs' : '9p';
    let currentUsbDevices = Array.isArray(targetVm.usb_passthrough)
      ? targetVm.usb_passthrough.map((d) => ({ ...d }))
      : [];
    let currentPciDevices = Array.isArray(targetVm.pci_passthrough)
      ? targetVm.pci_passthrough.map((d) => ({ ...d }))
      : [];

    modal.innerHTML = `
      <div class="smart-modal-window vm-modal-window vme-col-2">
        <div class="smart-modal-header vme-row">
          <div class="smart-modal-title vme-row-2">
            <svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none"><path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>
            <span>${escapeHtml(t('vmd.edit_title', 'Settings of {name}', { name: targetVm.name }))}</span>
          </div>
          <div class="os-window-controls vme-row-3">
            <button class="win-btn min-btn" id="vm-edit-modal-min" title="${t('window.minimize', 'Minimize')}" data-i18n-title="window.minimize" aria-label="${t('window.minimize', 'Minimize')}" data-i18n-aria-label="window.minimize"></button>
            <button class="win-btn max-btn" id="vm-edit-modal-max" title="${t('ui.maximize', 'Maximize')}" data-i18n-title="ui.maximize" aria-label="${t('ui.maximize', 'Maximize')}" data-i18n-aria-label="ui.maximize"></button>
            <button class="win-btn close-btn" id="vm-edit-modal-close" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"></button>
          </div>
        </div>

      <div class="smart-modal-body vme-col-3">
        ${
          isRunning
            ? `
          <div class="kb-box" style="padding: 10px 14px; font-size: var(--kb-fs-xs); display: flex; align-items: center; gap: 8px; color: var(--kb-text-accent);">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>
            <span>${t('vmd.running_next', 'This machine is running: what you change here is used from its next start.')}</span>
          </div>
        `
            : ''
        }

        <!-- General Info -->
        <div>
          <label class="vme-xs-bold-muted" for="vm-edit-name">${t('vmd.name_label', 'Machine name *')}</label>
          <input class="vme-xs-strong-box" type="text" id="vm-edit-name" value="${escapeHtml(targetVm.name || '')}" />
        </div>

        <div>
          <label class="vme-xs-bold-muted" for="vm-edit-desc">${t('vmd.desc_label', 'Description')}</label>
          <input class="vme-xs-strong-box" type="text" id="vm-edit-desc" value="${escapeHtml(targetVm.description || '')}" placeholder="${t('ui.appliance_description', 'What it is for')}" />
        </div>

        <!-- RAM Allocation & Dynamic Headroom -->
        <div class="vme-box">
          <div class="vme-row-4">
            <span class="vme-xs-bold-strong">${t('vmd.ram_title', 'Memory (leaves room for this Kiboto)')}</span>
            <span class="vme-xs-bold-accent" id="vm-edit-ram-display">${targetVm.ram_gb || 4.0} GB</span>
          </div>
          <input type="range" id="vm-edit-ram-slider" min="0.5" max="${Math.max(budget.safe_slider_max_gb, targetVm.ram_gb || 4)}" step="0.5" value="${targetVm.ram_gb || 4.0}"  style="width: 100%; cursor: pointer;"/>
          <div class="vme-row-xs-muted">
            <span>${t('vmd.ram_min', 'Min: 0.5 GB')}</span>
            <span id="vm-edit-slider-max-label">${t('vmd.ram_safe', 'Safe max: {gb} GB', { gb: budget.safe_slider_max_gb })}</span>
          </div>
          <div class="vme-row-box-3">
            <label class="vme-row-xs-muted-2">
              <input type="checkbox" id="vm-edit-override-toggle" ${targetVm.override_active ? 'checked' : ''} />
              <span>${t('vmd.override', 'Advanced: ignore this Kiboto’s reserve')}</span>
            </label>
            <span id="vm-edit-override-pill" style="display: ${targetVm.override_active ? 'inline-block' : 'none'}; font-size: var(--kb-fs-xs); padding: 2px 6px; border-radius: 4px; background: color-mix(in srgb, var(--kb-text-warn) 20%, transparent); color: var(--kb-text-warn); border: 1px solid color-mix(in srgb, var(--kb-text-warn) 40%, transparent);">
              ${ico('⚡')} ${t('vmd.bypassed', 'Kiboto reserve ignored')}
            </span>
          </div>
        </div>

        <!-- vCPUs Slider -->
        <div class="vme-box">
          <div class="vme-row-4">
            <span class="vme-xs-bold-strong">${t('vmd.vcpus', 'Processors (vCPUs)')}</span>
            <span class="vme-xs-bold-strong" id="vm-edit-vcpu-display">${t('vmd.vcpu_count', '{count, plural, one {# vCPU} other {# vCPUs}}', { count: targetVm.vcpus || 2 })}</span>
          </div>
          <input type="range" id="vm-edit-vcpu-slider" min="1" max="${Math.max(hostThreads, targetVm.vcpus || 2)}" step="1" value="${targetVm.vcpus || 2}"  style="width: 100%; cursor: pointer;"/>
          <div class="vme-row-xs-muted">
            <span>${t('vmd.vcpu_count', '{count, plural, one {# vCPU} other {# vCPUs}}', { count: 1 })}</span>
            <span>${t('vmd.thread_limit', 'Physical limit: {count, plural, one {# thread} other {# threads}}', { count: hostThreads })}</span>
          </div>
          <div id="vm-edit-overcommit-warning" style="display: ${(targetVm.vcpus || 2) > hostThreads ? 'block' : 'none'}; margin-top: 8px; font-size: var(--kb-fs-xs); padding: 6px 10px; border-radius: 4px; background: color-mix(in srgb, var(--kb-text-warn) 15%, transparent); color: var(--kb-text-warn); border: 1px solid color-mix(in srgb, var(--kb-text-warn) 30%, transparent);">
            ${ico('⚠️')} ${t('vmd.over_threads', 'More cores than the host has threads: busy moments may slow the VM down.')}
          </div>
          ${cpuLayoutHtml(targetVm, vmState.telemetry?.cpu_capacity?.host_threads || 0)}
        </div>

        <!-- ISO Attach / Detach & Boot Order -->
        <div class="vme-col-box">
          <div>
            <div class="vme-row-5">
              <label class="vme-xs-bold-muted-2" for="vm-edit-iso">${t('vmd.iso_label', 'Disc in the drive (ISO image)')}</label>
              ${targetVm.iso_path ? `<span class="vme-xs-warn">${ico('💿')} ${t('vmd.iso_attached', 'Attached')}</span>` : ''}
            </div>
            <select id="vm-edit-iso" class="tz-select" style="width: 100%; padding: 8px 10px; border-radius: 6px; background: var(--lt-b-1a2629ff, #1a2629); border: 1px solid var(--kb-line-12); color: var(--kb-text-strong); font-size: var(--kb-fs-xs); box-sizing: border-box;">
              <option value="">${t('vmd.iso_none', 'None (empty drive)')}</option>
              ${vmState.isos.map((iso) => `<option value="${escapeHtml(iso.path)}" ${iso.path === targetVm.iso_path ? 'selected' : ''}>${escapeHtml(iso.name)} (${iso.size_formatted})</option>`).join('')}
            </select>
          </div>

          <div>
            <label class="vme-xs-bold-muted">${t('vmd.boot_order', 'Starts from (boot order)')}</label>
            <div class="vm-boot-order-group">
              <label class="boot-order-label">
                <input type="radio" name="vm-edit-boot-order" value="iso" ${currentBootOrder === 'iso' ? 'checked' : ''} />
                <span>${ico('💿')} ${t('vmd.boot_iso', 'Boot from the ISO first')}</span>
              </label>
              <label class="boot-order-label">
                <input type="radio" name="vm-edit-boot-order" value="disk" ${currentBootOrder === 'disk' ? 'checked' : ''} />
                <span>${ico('💽')} ${t('vmd.boot_disk', 'Boot from the disk')}</span>
              </label>
            </div>
          </div>
        </div>

        <!-- Firmware & Boot Architecture -->
        <div class="vme-box">
          <div class="vme-x-2">
            <div class="vme-xs-bold-strong" data-i18n="vm.firmware_title">How it starts (firmware)</div>
            <div class="vme-xs-muted-3" data-i18n="vm.firmware_desc">${t('vm.firmware_desc', 'Modern start-up suits Windows 11 and most new systems; classic suits older ones.')}</div>
          </div>
          <div class="vm-firmware-group">
            <label class="firmware-label">
              <div class="vme-row-bold">
                <input type="radio" name="vm-edit-firmware" value="seabios" ${targetFirmware === 'seabios' ? 'checked' : ''} />
                <span data-i18n="vm.firmware_seabios">Classic start-up (BIOS): for older systems</span>
              </div>
              <div class="firmware-label-sub">${t('vmd.bios_sub', 'MBR partitions, older Linux and Windows 7/10')}</div>
            </label>
            <label class="firmware-label">
              <div class="vme-row-bold">
                <input type="radio" name="vm-edit-firmware" value="uefi" ${targetFirmware === 'uefi' ? 'checked' : ''} />
                <span data-i18n="vm.firmware_uefi">Modern start-up (UEFI): needed for Windows 11</span>
              </div>
              <div class="firmware-label-sub">${t('vmd.uefi_sub', '64-bit UEFI, saved settings, Secure Boot')}</div>
            </label>
          </div>

          <!-- Virtual TPM 2.0 Toggle -->
          <div class="vme-row-box-3">
            <label class="vme-row-xs-strong">
              <input type="checkbox" id="vm-edit-tpm" ${targetVm.tpm_enabled ? 'checked' : ''} />
              <span data-i18n="vm.tpm_title">${t('vm.tpm_title', 'Security chip (TPM 2.0): needed for Windows 11')}</span>
            </label>
            ${vtpmBadgeHtml()}
          </div>
        </div>

        <!-- Display & Video Adapter -->
        <div class="vme-box">
          <div class="vme-row-4">
            <div>
              <div class="vme-xs-bold-strong" data-i18n="vm.video_title">Screen (video adapter)</div>
              <div class="vme-xs-muted-3">${t('vmd.video_desc', 'Choose the virtual graphics card, or a text console only')}</div>
            </div>
          </div>
          <select id="vm-edit-video-adapter" class="tz-select" style="width: 100%; padding: 8px 10px; border-radius: 6px; background: var(--lt-b-1a2629ff, #1a2629); border: 1px solid var(--kb-line-12); color: var(--kb-text-strong); font-size: var(--kb-fs-xs); box-sizing: border-box;">
            <option value="virtio-gpu" ${targetVideo === 'virtio-gpu' ? 'selected' : ''}>${t('vmd.v_virtio', 'Recommended (VirtIO-GPU): fast on Linux')}</option>
            <option value="qxl" ${targetVideo === 'qxl' ? 'selected' : ''}>${t('vmx.v_qxl', 'For older Windows (QXL)')}</option>
            <option value="vga" ${targetVideo === 'vga' ? 'selected' : ''}>${t('vmd.v_vga', 'Works everywhere (standard VGA)')}</option>
            <option value="none" ${targetVideo === 'none' ? 'selected' : ''}>${t('vmd.v_none', 'No screen (text console only)')}</option>
          </select>
        </div>

        <!-- Host USB Passthrough -->
        <div class="vm-config-card vme-box-2">
          <div class="vme-row-6">
            <div>
              <div class="vme-xs-bold-strong" data-i18n="vm.usb_title">USB devices of this Kiboto (passthrough)</div>
              <div class="vme-xs-muted-3" data-i18n="vm.usb_desc">${t('vm.usb_desc', 'Give the machine a USB device plugged into this Kiboto.')}</div>
            </div>
            <button type="button" id="btn-edit-toggle-custom-usb" class="btn-pill-toggle vme-x-3" data-i18n="vm.usb_custom_btn">
              ${t('vm.usb_custom_btn', '+ Custom VID:PID')}
            </button>
          </div>

          <!-- Dynamic host USB selector row -->
          <div class="usb-select-row">
            <select id="vm-edit-host-usb-select" class="tz-select">
              <option value="">${t('vmd.usb_scanning', 'Looking for USB devices…')}</option>
            </select>
            <button type="button" id="btn-edit-add-usb-device" class="btn-attach-usb">
              ${t('vm.usb_add_btn', '+ Attach device')}
            </button>
          </div>

          <!-- Custom USB inputs (hidden by default) -->
          <div id="vm-edit-custom-usb-wrap" class="usb-custom-row" style="display: none;">
            <input class="vme-xs-strong-box-2" type="text" id="vm-edit-custom-vid" placeholder="VID (10c4)" data-sample maxlength="4" />
            <input class="vme-xs-strong-box-2" type="text" id="vm-edit-custom-pid" placeholder="PID (ea60)" data-sample maxlength="4" />
            <input type="text" id="vm-edit-custom-desc" class="usb-custom-desc vme-xs-strong-box-3" placeholder="${t('ui.device_label_e_g_zigbee', 'Device Label (e.g. Zigbee Dongle)')}" />
            <button type="button" id="btn-edit-add-custom-usb" class="btn-console-act btn-custom-add" style="padding: 4px 10px; font-size: var(--kb-fs-xs); cursor: pointer; color: var(--kb-text-ok);">
              ${t('vmd.add', 'Add')}
            </button>
          </div>

          <!-- Attached USB devices list -->
          <div class="vme-x-4" id="vm-edit-usb-list" style="display: flex;"></div>
        </div>

        <!-- Host PCI / GPU Passthrough (VFIO): shown where Kiboto hands a device over itself (Kiboto OS,
             ADR 0013) and for a machine that already has a device, so it can be removed -->
        <div class="vm-config-card vm-pci-card vme-box-2"${currentPciDevices.length ? '' : ' hidden'}>
          <div class="vme-x-2">
            <div class="vme-xs-bold-strong" data-i18n="vm.pci_title">Graphics and other cards (PCI passthrough)</div>
            <div class="vme-xs-muted-3" data-i18n="vm.pci_desc">${t('vm.pci_desc', 'Give the machine a card of this Kiboto, such as a graphics card, for its own use.')}</div>
          </div>
          <div class="vme-x-5" id="vm-edit-pci-list" style="display: flex;"></div>
          <button type="button" class="btn-pill-toggle is-ghost is-small" id="btn-edit-pci-page">${t('vmpci.open', 'PCI and graphics cards…')}</button>
        </div>

        <!-- Host Folder Passthrough (virtio 9p, or virtiofs for a machine made with it) -->
        <div class="vme-box">
          <div class="vme-row-4">
            <div>
              <span class="vme-xs-bold-strong">${
                shareDriver === 'virtiofs'
                  ? t('vmd.folders_title_vfs', 'Kiboto folders in the machine (virtiofs)')
                  : t('vmd.folders_title', 'Kiboto folders in the machine (virtio 9p)')
              }</span>
              <div class="vme-xs-muted-3">${t('vmd.folders_desc', 'Show host folders (/mnt/user/appdata, /mnt/storage) inside the VM')}</div>
            </div>
            <button type="button" id="btn-edit-add-host-share" class="btn-pill-toggle is-small">
              + ${t('ci.add_mount', 'Add folder')}
            </button>
          </div>
          <div class="vme-x-6" id="vm-edit-host-shares-list" style="display: flex;"></div>
        </div>

        <!-- Secondary Virtual Disks -->
        <div class="vme-box">
          <div class="vme-row-4">
            <div>
              <span class="vme-xs-bold-strong">${t('vmd.disks_title', 'More virtual disks')}</span>
              <div class="vme-xs-muted-3">${t('vmd.disks_desc', 'Attach more disks (data, databases)')}</div>
            </div>
            <button type="button" id="btn-edit-add-secondary-disk" class="btn-pill-toggle is-small">
              + ${t('vmd.add_disk', 'Add disk')}
            </button>
          </div>
          <div class="vme-x-6" id="vm-edit-secondary-disks-list" style="display: flex;"></div>
        </div>

        ${editExtraHtml(targetVm)}
      </div>

      <div class="smart-modal-footer vme-row-box-4">
        <button id="vm-edit-cancel" class="btn-console-act vme-soft-box-2">
          ${t('common.cancel', 'Cancel')}
        </button>
        <button id="vm-edit-submit" class="btn-console-act vmcon-go" style="padding: 6px 18px; font-weight: 700;">
          ${t('ui.save_configuration', 'Save settings')}
        </button>
      </div>
    </div>
  `;

    if (inline) {
      modal.querySelector('.smart-modal-header')?.remove();
      modal.querySelector('.smart-modal-window')?.classList.remove('smart-modal-window', 'vm-modal-window');
    } else {
      modal.classList.remove('window-minimized');
      modal.classList.add('open');
      modal.style.removeProperty('display');
      modal.style.display = 'flex';
      asDialog(modal, { modal: false, escape: false });
    }
    sectionize(modal); // sections with a side nav, Network near the top (audit problem 3)

    const modalWin = modal.querySelector('.smart-modal-window');
    const modalHdr = modal.querySelector('.smart-modal-header');

    if (modalWin) {
      modalWin.classList.remove('window-minimized');
      modalWin.style.removeProperty('display');
    }

    const closeBtn = modal.querySelector('#vm-edit-modal-close');
    const minBtn = modal.querySelector('#vm-edit-modal-min');
    const maxBtn = modal.querySelector('#vm-edit-modal-max');
    const cancelBtn = modal.querySelector('#vm-edit-cancel');
    const submitBtn = /** @type {HTMLButtonElement} */ (modal.querySelector('#vm-edit-submit'));

    const ramSlider = /** @type {HTMLInputElement} */ (modal.querySelector('#vm-edit-ram-slider'));
    const ramDisplay = modal.querySelector('#vm-edit-ram-display');
    const vcpuSlider = /** @type {HTMLInputElement} */ (modal.querySelector('#vm-edit-vcpu-slider'));
    const vcpuDisplay = modal.querySelector('#vm-edit-vcpu-display');
    const overrideToggle = /** @type {HTMLInputElement} */ (modal.querySelector('#vm-edit-override-toggle'));
    const overridePill = modal.querySelector('#vm-edit-override-pill');
    const sliderMaxLabel = modal.querySelector('#vm-edit-slider-max-label');
    const overcommitWarning = modal.querySelector('#vm-edit-overcommit-warning');

    // Make VM Configuration modal draggable & focusable
    if (modalWin && modalHdr && !inline) {
      makeDraggable(modalWin, modalHdr, 'modal-vm-edit');
      modalWin.addEventListener('pointerdown', () => bringToFront(modalWin));
      bringToFront(modalWin);
    }

    // Register in DockManager for window lifecycle (minimize & restore)
    if (!inline && window.DockManager && typeof window.DockManager.register === 'function') {
      window.DockManager.register('modal-vm-edit', modal, '#i-vm', `Edit: ${targetVm.name || 'VM Configuration'}`);
      window.DockManager.forgetOnReload?.('modal-vm-edit'); // a form: not reopened after a reload
    }

    let onKeyDown = null;
    const close = () => {
      if (inline) return opts.onClose?.();
      modal.classList.remove('open');
      modal.classList.remove('window-minimized');
      modal.style.display = 'none';
      if (modalWin) {
        modalWin.classList.remove('window-minimized');
      }
      if (onKeyDown) {
        document.removeEventListener('keydown', onKeyDown);
        onKeyDown = null;
      }
      if (window.DockManager && typeof window.DockManager.unregister === 'function') {
        window.DockManager.unregister('modal-vm-edit');
      }
    };

    onKeyDown = (e) => {
      if (
        e.key === 'Escape' &&
        modal.classList.contains('open') &&
        !document.getElementById('confirm-toast-backdrop')
      ) {
        askBeforeDiscard(modal, close); // VMs report 35
      }
    };
    if (!inline) document.addEventListener('keydown', onKeyDown);

    if (closeBtn) closeBtn.onclick = close;
    if (cancelBtn) cancelBtn.onclick = close;

    bindEditExtra(modal);
    bindCpuLayout(modal, targetVm); // sockets × cores × threads and the cores it runs on (For experts)
    // Minimize handler
    if (minBtn) {
      minBtn.onclick = (e) => {
        e.preventDefault();
        e.stopPropagation();
        modal.classList.add('window-minimized');
        modal.classList.remove('open');
        modal.style.setProperty('display', 'none', 'important');
        if (modalWin) {
          modalWin.classList.add('window-minimized');
        }
        if (window.DockManager && typeof window.DockManager.minimize === 'function') {
          window.DockManager.minimize('modal-vm-edit');
        }
      };
    }

    // Maximize / Restore toggle handler
    let isMax = false;
    let preBounds = null;
    if (maxBtn) {
      maxBtn.onclick = (e) => {
        e.preventDefault();
        e.stopPropagation();
        if (!isMax) {
          preBounds = {
            left: modalWin.style.left,
            top: modalWin.style.top,
            width: modalWin.style.width,
            height: modalWin.style.height,
            maxWidth: modalWin.style.maxWidth,
            maxHeight: modalWin.style.maxHeight,
            position: modalWin.style.position,
            borderRadius: modalWin.style.borderRadius,
          };
          modalWin.classList.add('maximized');
          modalWin.style.position = 'fixed';
          modalWin.style.left = '0px';
          modalWin.style.top = '36px';
          modalWin.style.width = '100vw';
          modalWin.style.height = 'calc(100vh - 36px - 72px)';
          modalWin.style.maxWidth = '100vw';
          modalWin.style.maxHeight = 'calc(100vh - 36px - 72px)';
          modalWin.style.borderRadius = '0px';
          maxBtn.setAttribute('title', t('vmd.restore', 'Restore'));
          maxBtn.setAttribute('data-i18n-title', 'vmd.restore');
          maxBtn.setAttribute('aria-label', t('vmd.restore', 'Restore'));
          maxBtn.setAttribute('data-i18n-aria-label', 'vmd.restore');
          isMax = true;
        } else {
          modalWin.classList.remove('maximized');
          if (preBounds) {
            modalWin.style.left = preBounds.left || '';
            modalWin.style.top = preBounds.top || '';
            modalWin.style.width = preBounds.width || '92%';
            modalWin.style.height = preBounds.height || '';
            modalWin.style.maxWidth = preBounds.maxWidth || '580px';
            modalWin.style.maxHeight = preBounds.maxHeight || '88vh';
            modalWin.style.position = preBounds.position || '';
            modalWin.style.borderRadius = preBounds.borderRadius || '14px';
          } else {
            modalWin.style.left = '';
            modalWin.style.top = '';
            modalWin.style.width = '92%';
            modalWin.style.height = '';
            modalWin.style.maxWidth = '580px';
            modalWin.style.maxHeight = '88vh';
            modalWin.style.position = '';
            modalWin.style.borderRadius = '14px';
          }
          maxBtn.setAttribute('title', t('ui.maximize', 'Maximize'));
          maxBtn.setAttribute('data-i18n-title', 'ui.maximize');
          maxBtn.setAttribute('aria-label', t('ui.maximize', 'Maximize'));
          maxBtn.setAttribute('data-i18n-aria-label', 'ui.maximize');
          isMax = false;
        }
      };
    }

    // Header double-click to toggle maximize
    if (modalHdr) {
      modalHdr.ondblclick = (e) => {
        if (
          /** @type {HTMLElement} */ (e.target).closest('button') ||
          /** @type {HTMLElement} */ (e.target).closest('input')
        )
          return;
        if (maxBtn) maxBtn.click();
      };
    }

    if (ramSlider && ramDisplay) {
      ramSlider.oninput = () => {
        ramDisplay.textContent = `${formatFixed(parseFloat(ramSlider.value), 1)} GB`;
      };
    }

    if (overrideToggle) {
      overrideToggle.onchange = () => {
        if (overrideToggle.checked) {
          ramSlider.max = budget.override_max_ram_gb || 31.0;
          if (sliderMaxLabel)
            sliderMaxLabel.textContent = t('vmd.ram_override', 'Override max: {gb} GB', { gb: ramSlider.max });
          if (overridePill) overridePill.style.display = 'inline-block';
        } else {
          ramSlider.max = budget.safe_slider_max_gb || 28;
          if (parseFloat(ramSlider.value) > parseFloat(ramSlider.max)) {
            ramSlider.value = ramSlider.max;
            ramDisplay.textContent = `${ramSlider.value} GB`;
          }
          if (sliderMaxLabel)
            sliderMaxLabel.textContent = t('vmd.ram_safe', 'Safe max: {gb} GB', { gb: ramSlider.max });
          if (overridePill) overridePill.style.display = 'none';
        }
      };
    }

    if (vcpuSlider && vcpuDisplay) {
      vcpuSlider.oninput = () => {
        const val = parseInt(vcpuSlider.value, 10);
        vcpuDisplay.textContent = t('vmd.vcpu_count', '{count, plural, one {# vCPU} other {# vCPUs}}', { count: val });
        if (overcommitWarning) {
          overcommitWarning.style.display = val > hostThreads ? 'block' : 'none';
        }
      };
    }

    // Host Shares Row Addition
    const sharesList = modal.querySelector('#vm-edit-host-shares-list');
    const btnAddShare = modal.querySelector('#btn-edit-add-host-share');
    const addShareRow = (share = {}) => {
      const row = document.createElement('div');
      row.className = 'host-share-row';
      row.style.cssText = 'display: flex; gap: 6px; align-items: center;';
      row.innerHTML = `
      <input type="text" class="share-host-path vme-xs-strong-box-grow" placeholder="/mnt/user/appdata" value="${escapeHtml(share.host_path || '/mnt/user/appdata')}" />
      <input type="text" class="share-mount-tag vme-xs-strong-box-grow-2" placeholder="appdata" value="${escapeHtml(share.mount_tag || 'appdata')}" />
      <span class="share-driver" translate="no" style="flex: 1; padding: 6px 4px; font-size: var(--kb-fs-xs); color: var(--kb-text-muted);">${escapeHtml(shareDriver)}</span>
      <select class="share-mode" style="width: 60px; padding: 6px 4px; font-size: var(--kb-fs-xs); color: var(--kb-text-strong);">
        <option value="rw" ${!shareReadOnly(share) ? 'selected' : ''}>RW</option>
        <option value="ro" ${shareReadOnly(share) ? 'selected' : ''}>RO</option>
      </select>
      <button type="button" class="btn-remove-share vme-crit-box" aria-label="${escapeHtml(t('vmp.remove_share', 'Remove this shared folder'))}" title="${escapeHtml(t('vmp.remove_share', 'Remove this shared folder'))}" data-i18n-title="vmp.remove_share" data-i18n-aria-label="vmp.remove_share"><span aria-hidden="true">✕</span></button>
    `;
      row.querySelector('.btn-remove-share').onclick = () => row.remove();
      sharesList.appendChild(row);
    };
    if (btnAddShare && sharesList) {
      btnAddShare.onclick = () => addShareRow();
      if (targetVm.host_shares && Array.isArray(targetVm.host_shares)) {
        targetVm.host_shares.forEach((s) => addShareRow(s));
      }
    }

    // Secondary Disks Row Addition
    const disksList = modal.querySelector('#vm-edit-secondary-disks-list');
    const btnAddDisk = modal.querySelector('#btn-edit-add-secondary-disk');
    const addDiskRow = (disk = {}) => {
      const idx = (disksList.children.length || 0) + 1;
      const row = document.createElement('div');
      row.className = 'secondary-disk-row';
      row.style.cssText = 'display: flex; gap: 6px; align-items: center;';
      // a disk that is there already keeps its file: its name stays, and its size only grows
      const existing = isExistingDisk(disk);
      if (existing) {
        row.dataset.path = disk.path || '';
        row.dataset.name = disk.name || '';
        row.dataset.size = String(disk.size_gb || 0);
        if (disk.format) row.dataset.format = disk.format;
      }
      row.innerHTML = `
      <input type="text" class="disk-name vme-xs-strong-box-grow" placeholder="${t('ui.disk_name', 'Disk name')}" value="${escapeHtml(diskLabel(disk, idx))}"${existing ? ` readonly data-i18n-title="vmp.disk_name_kept" title="${escapeHtml(t('vmp.disk_name_kept', 'A disk keeps its name: its file is named after it.'))}"` : ''} />
      <input type="number" class="disk-size vme-xs-strong-box-4" min="${existing ? disk.size_gb || 5 : 5}" max="4000" placeholder="${t('ui.size_gb', 'Size (GB)')}" value="${disk.size_gb || 50}" />
      <select class="disk-bus" style="width: 80px; padding: 6px 4px; font-size: var(--kb-fs-xs); color: var(--kb-text-strong);">
        <option value="virtio" ${disk.bus === 'virtio' ? 'selected' : ''}>virtio</option>
        ${['sata', 'nvme'].includes(disk.bus) ? `<option value="${disk.bus}" selected>${escapeHtml(t('vmp.bus_broken', '{bus} (does not start: choose virtio)', { bus: disk.bus }))}</option>` : ''}
      </select>
      <button type="button" class="btn-remove-disk vme-crit-box" aria-label="${escapeHtml(t('vmp.remove_disk', 'Remove this disk'))}" title="${escapeHtml(t('vmp.remove_disk', 'Remove this disk'))}" data-i18n-title="vmp.remove_disk" data-i18n-aria-label="vmp.remove_disk"><span aria-hidden="true">✕</span></button>
    `;
      row.querySelector('.btn-remove-disk').onclick = () => row.remove();
      disksList.appendChild(row);
    };
    if (btnAddDisk && disksList) {
      btnAddDisk.onclick = () => addDiskRow();
      if (targetVm.secondary_disks && Array.isArray(targetVm.secondary_disks)) {
        targetVm.secondary_disks.forEach((d) => addDiskRow(d));
      }
    }

    // Host PCI / GPU passthrough (VFIO). Only devices the host has bound to vfio-pci
    // can be picked; the rest show the driver they are on, so a host GPU, NIC or
    // disk controller is never handed to a VM by accident.
    const pciList = modal.querySelector('#vm-edit-pci-list');
    const PCI_CLASS_LABELS = {
      '0300': 'GPU',
      '0302': 'GPU',
      '0380': 'GPU',
      '0403': 'Audio',
      '0200': 'Network',
      '0280': 'Wi-Fi',
      '0108': 'NVMe',
      '0106': 'SATA',
      '0104': 'RAID',
      '0c03': 'USB',
    };
    const PCI_HIDDEN_CLASSES = new Set(['0600', '0601', '0604']); // host/ISA/PCI bridges
    const pciNote = (text, warn = false) =>
      `<div class="vm-pci-note${warn ? ' warn' : ''}" style="font-size: var(--kb-fs-xs); padding: 6px 10px; border-radius: 4px; background: ${warn ? 'color-mix(in srgb, var(--kb-text-warn) 12%, transparent)' : 'var(--kb-shade-20)'}; color: ${warn ? 'var(--kb-text-warn)' : 'var(--muted)'};">${escapeHtml(text)}</div>`;
    let pciData = null;
    const renderPciList = (data) => {
      if (!pciList) return;
      pciData = data;
      if (!data || !data.iommu_enabled) {
        pciList.innerHTML = pciNote(
          t('vm.pci_no_iommu', 'IOMMU is not enabled on this host, so PCI passthrough is unavailable.'),
          true
        );
        return;
      }
      const selected = new Set(currentPciDevices.map((d) => d.slot));
      const rows = [];
      if (data.vfio_available === false && !data.binds_at_start) {
        rows.push(
          pciNote(
            t(
              'vm.pci_vfio_missing',
              "/dev/vfio is not available here, so PCI passthrough can't be used. In a container, pass /dev/vfio to it."
            ),
            true
          )
        );
      }
      for (const group of data.groups || []) {
        const devs = (group.devices || []).filter(
          (d) => !PCI_HIDDEN_CLASSES.has(String(d.class_code || '').slice(0, 4))
        );
        if (devs.length === 0) continue;
        if (devs.length > 1) {
          rows.push(
            `<div class="vm-pci-group-note vme-xs-muted-4">${escapeHtml(t('vm.pci_group_note', 'IOMMU group {group}: pass all of its devices together', { group: group.group_id }))}</div>`
          );
        }
        for (const dev of devs) {
          const slot = String(dev.slot || '')
            .replace(/^0000:/, '')
            .toLowerCase();
          const kind = PCI_CLASS_LABELS[String(dev.class_code || '').slice(0, 4)] || 'PCI';
          // on Kiboto OS a device is handed to vfio-pci as its machine starts
          const ready = Boolean(dev.vfio_ready || dev.binds_at_start);
          const checked = selected.has(slot);
          const driverName = dev.driver || t('vm.pci_no_driver', 'no driver');
          const driverText = dev.vfio_ready
            ? 'vfio-pci'
            : dev.binds_at_start
              ? t('vm.pci_binds_at_start', 'On {driver}; goes to the machine when it starts', { driver: driverName })
              : t('vm.pci_needs_vfio', 'On {driver}; bind to vfio-pci first', { driver: driverName });
          rows.push(`
          <label class="vm-pci-row${ready ? '' : ' disabled'}" style="display: flex; align-items: center; gap: 8px; font-size: var(--kb-fs-xs); padding: 4px 8px; border-radius: 4px; background: var(--kb-shade-20); cursor: ${ready || checked ? 'pointer' : 'not-allowed'}; opacity: ${ready || checked ? '1' : '0.6'};">
            <input type="checkbox" class="vm-pci-check" data-slot="${escapeHtml(slot)}" data-name="${escapeHtml(`${kind} ${dev.name || ''}`.trim())}" ${checked ? 'checked' : ''} ${ready || checked ? '' : 'disabled'} />
            <span class="vme-bold-strong">${escapeHtml(kind)}</span>
            <span class="vme-accent-mono">${escapeHtml(slot)}</span>
            <span class="vme-muted-grow">${escapeHtml(dev.name || '')}</span>
            <span class="vm-pci-driver" style="font-size: var(--kb-fs-xs); color: ${ready ? 'var(--kb-text-ok)' : 'var(--kb-text-warn)'}; white-space: nowrap;">${escapeHtml(driverText)}</span>
          </label>
        `);
          // a chosen graphics card: its sound part, as the screen, its own vBIOS (vm_gpu)
          const entry = checked && isDisplay(dev) && currentPciDevices.find((d) => d.slot === slot);
          if (entry) {
            if (isPrimaryHostRenderGpu(dev)) {
              rows.push(
                String(primaryRenderGpuBlastBannerHtml(dev, { requireAck: true, acked: Boolean(entry._blastAck) }))
              );
            }
            rows.push(String(gpuOptionsHtml(entry, functionsOf(slot, data.groups), !!data.binds_at_start)));
          }
        }
      }
      if (rows.length === 0) rows.push(pciNote(t('vm.pci_none', 'No passthrough-capable PCI devices found.')));
      pciList.innerHTML = rows.join('');
      pciList.querySelectorAll('.vm-pci-check').forEach((cb) => {
        cb.onchange = () => {
          const slot = cb.dataset.slot;
          currentPciDevices = currentPciDevices.filter((d) => d.slot !== slot);
          if (cb.checked) currentPciDevices.push({ slot, name: cb.dataset.name || '' });
          renderPciList(data);
          /** @type {HTMLElement | null} */ (pciList.querySelector(`.vm-pci-check[data-slot="${slot}"]`))?.focus();
        };
      });
      pciList.querySelectorAll('[data-gpu-blast-ack]').forEach((ackCb) => {
        ackCb.onchange = () => {
          const slot = /** @type {HTMLInputElement} */ (ackCb).dataset.gpuBlastAck;
          const entry = currentPciDevices.find((d) => d.slot === slot);
          if (entry) entry._blastAck = /** @type {HTMLInputElement} */ (ackCb).checked;
        };
      });
    };
    if (pciList)
      bindGpuOptions(
        pciList,
        targetVm.id,
        () => currentPciDevices,
        () => renderPciList(pciData)
      );
    if (pciList) {
      pciList.innerHTML = pciNote(t('vm.pci_scanning', 'Scanning host PCI devices…'));
      modal.querySelector('#btn-edit-pci-page')?.addEventListener('click', () => openVmDevicesPage());
      api
        .get('/api/vms/iommu-groups')
        .then((data) => {
          const card = /** @type {HTMLElement | null} */ (modal.querySelector('.vm-pci-card'));
          if (card && data?.binds_at_start && data?.iommu_enabled) card.hidden = false;
          renderPciList(data);
        })
        .catch(() => {
          pciList.innerHTML = pciNote(t('vm.pci_scan_failed', 'Failed to scan host PCI devices.'), true);
        });
    }

    // Host USB Passthrough Device Management
    const usbList = modal.querySelector('#vm-edit-usb-list');
    const usbSelect = /** @type {HTMLSelectElement} */ (modal.querySelector('#vm-edit-host-usb-select'));
    const btnAddUsb = modal.querySelector('#btn-edit-add-usb-device');
    const toggleCustomUsb = modal.querySelector('#btn-edit-toggle-custom-usb');
    const customUsbWrap = modal.querySelector('#vm-edit-custom-usb-wrap');
    const btnAddCustomUsb = modal.querySelector('#btn-edit-add-custom-usb');

    const renderUsbList = () => {
      if (!usbList) return;
      usbList.innerHTML = '';
      if (currentUsbDevices.length === 0) {
        usbList.innerHTML = `
        <div class="vme-xs-muted-box-center" data-i18n="vm.usb_no_devices">
          ${t('vm.usb_no_devices', 'No host USB devices attached to this VM.')}
        </div>
      `;
        return;
      }
      currentUsbDevices.forEach((dev, idx) => {
        // its name, how Kiboto finds it again, "Attach when plugged in" (ADR 0014)
        const card = usbEntryCard(dev, () => {
          currentUsbDevices.splice(idx, 1);
          renderUsbList();
        });
        usbList.appendChild(card);
      });
    };

    renderUsbList();

    // Load available host USB devices
    api
      .get('/api/vms/usb-devices')
      .then((devs) => {
        if (!usbSelect) return;
        usbSelect.innerHTML = '<option value="">' + t('vmd.usb_pick', '— Choose a USB device —') + '</option>';
        // a root hub is the NAS's own USB controller: not something to hand to a machine (VMs report 26)
        const usable = Array.isArray(devs) ? devs.filter((d) => d && !d.is_root_hub) : [];
        if (usable.length > 0) {
          usable.forEach((d) => {
            const opt = document.createElement('option');
            opt.value = JSON.stringify(usbPickValue(d)); // its serial and socket: that exact device
            const use = usbUseNote(d);
            opt.textContent = `[${d.vendor_id}:${d.product_id}] ${d.description || d.product}${use ? ` (${use})` : ''}`;
            usbSelect.appendChild(opt);
          });
        } else {
          usbSelect.innerHTML = '<option value="">' + t('vmd.usb_none', 'No USB devices found') + '</option>';
        }
      })
      .catch(() => {
        if (!usbSelect) return;
        usbSelect.innerHTML = '<option value="">' + t('vmd.usb_failed', 'Could not look for USB devices') + '</option>';
      });

    if (btnAddUsb && usbSelect) {
      btnAddUsb.onclick = () => {
        const val = usbSelect.value;
        if (!val) {
          showToast(t('toast.select_a_host_usb_device_to', 'Select a host USB device to attach'), 'warning');
          return;
        }
        try {
          const item = JSON.parse(val);
          if (!currentUsbDevices.some((d) => sameUsbDevice(d, item))) {
            confirmUsbUse(item, () => {
              currentUsbDevices.push(item);
              renderUsbList();
              showToast(
                t('toast.attached_usb_device', 'Attached USB device: {description}', {
                  description: item.description || item.vendor_id,
                }),
                'info'
              );
            });
          } else {
            showToast(
              t('toast.device_is_already_attached_to_this', 'Device is already attached to this VM'),
              'warning'
            );
          }
        } catch (e) {
          // ignore
        }
      };
    }

    if (toggleCustomUsb && customUsbWrap) {
      toggleCustomUsb.onclick = (e) => {
        if (e) {
          e.preventDefault();
          e.stopPropagation();
        }
        const isHidden =
          customUsbWrap.style.display === 'none' ||
          (typeof window !== 'undefined' &&
            window.getComputedStyle &&
            window.getComputedStyle(customUsbWrap).display === 'none');
        customUsbWrap.style.display = isHidden ? 'flex' : 'none';
        toggleCustomUsb.classList.toggle('active', isHidden);
        toggleCustomUsb.textContent = isHidden
          ? t('vm.usb_custom_close_btn', '− Custom VID:PID')
          : t('vm.usb_custom_btn', '+ Custom VID:PID');
        if (isHidden) {
          const vidInput = modal.querySelector('#vm-edit-custom-vid');
          if (vidInput) vidInput.focus();
        }
      };
    }

    ['#vm-edit-custom-vid', '#vm-edit-custom-pid', '#vm-edit-custom-desc'].forEach((sel) => {
      const inp = modal.querySelector(sel);
      if (inp) {
        inp.addEventListener('keydown', (e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            btnAddCustomUsb?.click();
          }
        });
      }
    });

    if (btnAddCustomUsb) {
      btnAddCustomUsb.onclick = () => {
        const vid = modal.querySelector('#vm-edit-custom-vid')?.value?.trim().toLowerCase().replace('0x', '');
        const pid = modal.querySelector('#vm-edit-custom-pid')?.value?.trim().toLowerCase().replace('0x', '');
        const desc = modal.querySelector('#vm-edit-custom-desc')?.value?.trim() || `USB Device (${vid}:${pid})`;
        if (!vid || !pid || !/^[0-9a-fA-F]{1,4}$/.test(vid) || !/^[0-9a-fA-F]{1,4}$/.test(pid)) {
          showToast(
            t(
              'toast.please_enter_valid_4_character_hex',
              'Please enter valid 4-character hex VID and PID (e.g. 10c4, ea60)'
            ),
            'warning'
          );
          return;
        }
        if (!currentUsbDevices.some((d) => d.vendor_id === vid && d.product_id === pid)) {
          currentUsbDevices.push({ vendor_id: vid, product_id: pid, description: desc, manufacturer: 'Custom' });
          renderUsbList();
          modal.querySelector('#vm-edit-custom-vid').value = '';
          modal.querySelector('#vm-edit-custom-pid').value = '';
          modal.querySelector('#vm-edit-custom-desc').value = '';
          showToast(
            t('toast.added_custom_usb_device', 'Added custom USB device [{vid}:{pid}]', { vid: vid, pid: pid }),
            'info'
          );
        } else {
          showToast(t('toast.device_is_already_attached_to_this', 'Device is already attached to this VM'), 'warning');
        }
      };
    }

    if (submitBtn) {
      submitBtn.onclick = async () => {
        const newName = modal.querySelector('#vm-edit-name')?.value?.trim();
        const newDesc = modal.querySelector('#vm-edit-desc')?.value?.trim();
        const newRam = parseFloat(modal.querySelector('#vm-edit-ram-slider')?.value || targetVm.ram_gb);
        const newVcpus = parseInt(modal.querySelector('#vm-edit-vcpu-slider')?.value || targetVm.vcpus, 10);
        const newIso = modal.querySelector('#vm-edit-iso')?.value || null;
        const newBootOrder = modal.querySelector('input[name="vm-edit-boot-order"]:checked')?.value || 'iso';
        const newFirmware =
          modal.querySelector('input[name="vm-edit-firmware"]:checked')?.value || targetVm.firmware || 'seabios';
        const newVideoAdapter =
          modal.querySelector('#vm-edit-video-adapter')?.value || targetVm.video_adapter || 'virtio-gpu';
        const newTpm = !!modal.querySelector('#vm-edit-tpm')?.checked;
        const newAutostart = !!(targetVm.autostart && typeof targetVm.autostart === 'object'
          ? targetVm.autostart.on
          : targetVm.autostart);
        const overrideLimits = modal.querySelector('#vm-edit-override-toggle')?.checked ?? false;

        const hostShares = [];
        modal.querySelectorAll('.host-share-row').forEach((row) => {
          const p = row.querySelector('.share-host-path')?.value?.trim();
          const t = row.querySelector('.share-mount-tag')?.value?.trim();
          const ro = row.querySelector('.share-mode')?.value === 'ro';
          // the machine's own way (virtiofs only for a machine made with it); the server decides by the machine
          if (p && t) hostShares.push(shareRecord(p, t, shareDriver, ro));
        });

        const { disks: secondaryDisks, grow } = disksFromRows(modal.querySelectorAll('.secondary-disk-row'));

        if (!newName) {
          showToast(t('toast.vm_name_is_required', 'VM Name is required'), 'error');
          return;
        }
        const cpu = cpuLayoutPayload(modal, targetVm);
        if (cpu.problem) {
          showToast(cpu.problem, 'error');
          return;
        }

        const unackedBlast = modal.querySelector('[data-gpu-blast-ack]:not(:checked)');
        if (unackedBlast) {
          showToast(
            t('vmgpu.blast_need_ack', 'Confirm the primary GPU warning before passing through this graphics card.'),
            'warning'
          );
          /** @type {HTMLElement} */ (unackedBlast).focus();
          return;
        }
        const cleanPciDevices = currentPciDevices.map(({ _blastAck, ...rest }) => rest);

        const payload = {
          name: newName,
          description: newDesc,
          ram_gb: newRam,
          vcpus: newVcpus,
          iso_path: newIso,
          boot_order: newBootOrder,
          firmware: newFirmware,
          video_adapter: newVideoAdapter,
          tpm_enabled: newTpm,
          usb_passthrough: currentUsbDevices,
          pci_passthrough: cleanPciDevices,
          autostart: newAutostart,
          override_limits: overrideLimits,
          host_shares: hostShares,
          secondary_disks: secondaryDisks,
          ...editExtraPayload(modal), // network, Secure Boot, disk bus, start order (VM rebuild)
          ...cpu.fields,
        };

        try {
          submitBtn.disabled = true;
          submitBtn.textContent = t('ui.saving', 'Saving…');

          await api.put(`/api/vms/${vmId}`, { ...payload, seen_counts: seenCounts(targetVm) });
          // a bigger size grows the disk's file (and tells a running machine), one disk at a time
          for (const g of grow) await api.post(`/api/vms/${vmId}/disk/resize`, g);

          Object.assign(targetVm, payload);
          showToast(
            t('toast.vm_configuration_updated', "VM '{newName}' configuration updated", { newName: newName }),
            'success'
          );
          close();
          loadVmDashboard();
          window.dispatchEvent(new CustomEvent('vm-updated', { detail: { id: vmId } }));
        } catch (err) {
          const changed = err?.status === 409 && err?.error === 'vm_settings_changed';
          showToast(
            changed
              ? t(
                  'vmd.changed_since',
                  'This machine’s devices, shares or disks changed since this window opened. Close it and open Settings again.'
                )
              : t('toast.failed_to_update_vm', 'Failed to update VM: {error}', { error: err.message || 'Error' }),
            'error'
          );
        } finally {
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = t('ui.save_configuration', 'Save settings');
          }
        }
      };
    }
  };

  renderModal(targetVm);
  fillIsoSelect(document.getElementById('vm-edit-iso'), targetVm.iso_path || '');
  return modal;
}
