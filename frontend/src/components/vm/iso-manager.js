// Installer images: the official catalog, downloads and uploads.
// Part of vm-manager.js, split out by ARC-5.

import { api, pageHeaders } from '../../api.js';
import { escapeHtml, trapFocus } from '../../utils.js';
import { showToast, showConfirmToast } from '../../toast.js';
import { t } from '../../i18n.js';
import { makeDraggable, bringToFront } from '../dock.js';
import { vmState } from './state.js';
import { isoDir } from './words.js';
import { mayManageVms } from './rights.js';
import { loadIsos } from './isos.js';
import { openVmCreateWizard } from './create-wizard.js';
import { loadVmDashboard } from '../vm-manager.js';
import { formatFixed } from '../../format.js';
import { setIconLabel } from '../../ui/primitives.js';

// An icon next to translated words: screen readers skip it (UX-35)
const ico = (e) => `<span aria-hidden="true">${e}</span>`;

/**
 * Official OS Catalog Data Definition
 */
export const OFFICIAL_ISO_CATALOG = [
  {
    id: 'ubuntu-2404',
    name: 'Ubuntu Server 24.04.1 LTS',
    family: 'linux',
    badge: 'Official Canonical',
    edition: 'Noble Numbat',
    size_formatted: '2.6 GB',
    arch: 'x86_64',
    kernel: 'Linux 6.8',
    url: 'https://old-releases.ubuntu.com/releases/24.04.1/ubuntu-24.04.1-live-server-amd64.iso',
    filename: 'ubuntu-24.04.1-live-server-amd64.iso',
    desc: 'Enterprise grade cloud & container host. Pre-configured with cloud-init and OpenSSH.',
  },
  {
    id: 'debian-12',
    name: 'Debian 12.7.0 (Bookworm) Netinst',
    family: 'linux',
    badge: 'Stable Minimal',
    edition: 'Netinst Minimal',
    size_formatted: '630 MB',
    arch: 'x86_64',
    kernel: 'Linux 6.1 LTS',
    url: 'https://cdimage.debian.org/cdimage/archive/12.7.0/amd64/iso-cd/debian-12.7.0-amd64-netinst.iso',
    filename: 'debian-12.7.0-amd64-netinst.iso',
    desc: 'The universal operating system. Ultra-light memory footprint, rock solid package ecosystem.',
  },
  {
    id: 'alpine-320',
    name: 'Alpine Linux 3.20.3',
    family: 'linux',
    badge: 'Micro Hypervisor',
    edition: 'Standard Edition',
    size_formatted: '209 MB',
    arch: 'x86_64',
    kernel: 'Linux 6.6 LTS',
    url: 'https://dl-cdn.alpinelinux.org/alpine/v3.20/releases/x86_64/alpine-standard-3.20.3-x86_64.iso',
    filename: 'alpine-standard-3.20.3-x86_64.iso',
    desc: 'Musl libc and BusyBox based ultra-lean OS. Boots in 400ms, uses under 32MB host RAM.',
  },
  {
    id: 'fedora-40',
    name: 'Fedora Server 40',
    family: 'linux',
    badge: 'Modern Enterprise',
    edition: 'Server Netinstall',
    size_formatted: '2.5 GB',
    arch: 'x86_64',
    kernel: 'Linux 6.8',
    url: 'https://archives.fedoraproject.org/pub/archive/fedora/linux/releases/40/Server/x86_64/iso/Fedora-Server-dvd-x86_64-40-1.14.iso',
    filename: 'Fedora-Server-dvd-x86_64-40-1.14.iso',
    desc: 'Leading-edge Linux platform with native systemd-nspawn, Podman, and Cockpit integration.',
  },
  {
    id: 'truenas-scale',
    name: 'TrueNAS SCALE 24.04.2',
    family: 'storage',
    badge: 'Scale-Out NAS',
    edition: 'Dragonfish',
    size_formatted: '1.7 GB',
    arch: 'x86_64',
    kernel: 'Linux 6.6 LTS',
    url: 'https://download.sys.truenas.net/TrueNAS-SCALE-Dragonfish/24.04.2/TrueNAS-SCALE-24.04.2.iso',
    filename: 'TrueNAS-SCALE-24.04.2.iso',
    desc: 'Debian-based open hyper-converged scale-out storage, ZFS pools, and containerized apps.',
  },
  {
    id: 'virtio-win',
    name: 'VirtIO Windows Guest Tools',
    family: 'windows',
    badge: 'KVM Drivers',
    edition: 'Stable 0.1.262',
    size_formatted: '650 MB',
    arch: 'x86_64 / x86',
    kernel: 'WHQL Signed',
    url: 'https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/archive-virtio/virtio-win-0.1.262-2/virtio-win-0.1.262.iso',
    filename: 'virtio-win-0.1.262.iso',
    desc: 'Essential Red Hat signed VirtIO storage (viostor), network (NetKVM), and memory balloon drivers.',
  },
  {
    id: 'haos',
    name: 'Home Assistant OS 18.4',
    family: 'linux',
    badge: 'Ready-made disk',
    edition: '18.4',
    size_formatted: '485 MB',
    arch: 'x86_64',
    kernel: 'UEFI',
    url: 'https://github.com/home-assistant/operating-system/releases/download/18.4/haos_ova-18.4.qcow2.xz',
    filename: 'haos_ova-18.4.qcow2',
    disk: true, // a ready-made disk, chosen under "Ready-made disk", never booted as an ISO
    desc: "Home Assistant's own system as a ready-made disk: no installer, it starts straight away (VMs decision 5).",
  },
];

let _isoPollTimers = {};

/**
 * The library's own list: the installer images and, marked disk_image, the disk images in the same
 * folders (exports, downloaded cloud images, ready-made disks), so they can be deleted here too (VM
 * trial). The installer lists elsewhere keep only the discs (vmState.isos).
 */
async function loadLibrary() {
  const all = await api.get('/api/vms/isos?with_disks=true').catch(() => null);
  if (!Array.isArray(all)) {
    await loadIsos();
    vmState.libraryImages = null;
    return;
  }
  vmState.libraryImages = all;
  vmState.isos = all.filter((i) => !i.disk_image);
  vmState.diskImages = all.filter((i) => i.disk_image && !/\.ova$/i.test(String(i.name || '')));
}

/** What the library lists: its own list once read, else the discs. */
const libraryList = () => (Array.isArray(vmState.libraryImages) ? vmState.libraryImages : vmState.isos || []);

/**
 * What the delete prompt and its toasts say: an export or a cloud image is a disk image, not an ISO
 * (VM trial, 9 Dec).
 * @param {string} name
 * @param {boolean} disk
 */
export function deleteWords(name, disk) {
  if (disk) {
    return {
      title: t('viso.del_disk_title', 'Delete disk image'),
      done: t('viso.del_disk_done', 'Disk image “{name}” was deleted.', { name }),
      failed: (error) => t('viso.del_disk_failed', 'The disk image was not deleted: {error}', { error }),
    };
  }
  return {
    title: t('vms.delete_iso_title', 'Delete ISO image'),
    done: t('toast.iso_deleted_successfully', "ISO '{name}' deleted successfully.", { name }),
    failed: (error) => t('toast.failed_to_delete_iso', 'Failed to delete ISO: {error}', { error }),
  };
}

/** A row's delete button, named for what it deletes; hidden from an account that may only look. */
function deleteButton(iso, manage) {
  const tip = iso.disk_image
    ? t('viso.del_disk_tip', 'Delete the disk image from storage')
    : t('ui.delete_iso_from_storage', 'Delete ISO from storage');
  return `<button class="btn-pill-toggle btn-delete-iso is-danger"${manage ? '' : ' hidden'} data-path="${escapeHtml(iso.path)}" data-name="${escapeHtml(iso.name)}"${iso.disk_image ? ' data-disk="1"' : ''} title="${escapeHtml(tip)}" aria-label="${escapeHtml(tip)}">🗑</button>`;
}

/** The NAS's real installer folder (from the server), or words for it (audit problem 6). */
const dirOf = () => isoDir(vmState.telemetry);

/**
 * Opens ISO Management Modal (#modal-iso-manager) as an independent Desktop OS Window
 */
export async function openIsoManagerModal(initialTab = 'catalog') {
  if (!vmState.telemetry?.iso_dir) {
    // the real folder comes from the server (opened before the VM window read the host's numbers)
    const tel = await api.get('/api/vms/telemetry').catch(() => null);
    if (tel && typeof tel === 'object' && !Array.isArray(tel))
      vmState.telemetry = { ...(vmState.telemetry || {}), ...tel };
  }
  let modal = document.getElementById('modal-iso-manager');
  if (!modal) {
    modal = document.createElement('div');
    modal.id = 'modal-iso-manager';
    modal.className = 'os-window vm-iso-window';
    modal.style.cssText = 'display: none; width: 860px; height: 620px; min-width: 600px; min-height: 440px;';

    const left = Math.max(30, Math.floor((window.innerWidth - 860) / 2) + 20);
    const top = Math.max(40, Math.floor((window.innerHeight - 620) / 2) + 25);
    modal.style.left = `${left}px`;
    modal.style.top = `${top}px`;

    modal.innerHTML = `
      <div class="os-window-header vmi-x" id="iso-win-header">
        <div class="os-window-title vmi-row">
          <svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none"><circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="3"/><line x1="12" y1="2" x2="12" y2="5"/></svg>
          <span>${t('vmm.iso_library', 'ISO library')}</span>
        </div>
        <div class="os-window-controls">
          <button class="win-btn min-btn" id="iso-win-min" title="${t('window.minimize', 'Minimize')}" data-i18n-title="window.minimize" aria-label="${t('window.minimize', 'Minimize')}" data-i18n-aria-label="window.minimize"></button>
          <button class="win-btn max-btn" id="iso-win-max" title="${t('ui.maximize', 'Maximize')}" data-i18n-title="ui.maximize" aria-label="${t('ui.maximize', 'Maximize')}" data-i18n-aria-label="ui.maximize"></button>
          <button class="win-btn close-btn" id="iso-modal-close" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"></button>
        </div>
      </div>

      <!-- Navigation Tabs -->
      <div class="iso-modal-tabs vmi-row-box">
        <button id="tab-btn-catalog" class="btn-pill-toggle active vmi-grow">
          <span>${ico('🌐')} ${t('viso.tab_catalog', 'Download catalog')}</span>
        </button>
        <button id="tab-btn-local" class="btn-pill-toggle vmi-grow">
          <span>${ico('📁')} ${escapeHtml(t('viso.tab_local', 'On this NAS ({path})', { path: dirOf() }))}</span>
        </button>
      </div>

      <div class="os-window-body vmi-grow-2">
        <!-- Tab 1: Official Catalog -->
        <div id="tab-content-catalog">
          <div class="vmi-xs-muted">
            ${t('viso.catalog_desc', 'Checked operating system images you can download to your storage pool in one click')} (<code class="vmi-accent" translate="no">${escapeHtml(dirOf())}</code>).
          </div>
          <div class="catalog-grid vmi-x-2" id="catalog-grid-container" style="display: grid;">
            <!-- Rendered by renderCatalogCards() -->
          </div>
        </div>

        <!-- Tab 2: Local Storage ISOs & Drag-and-Drop Upload -->
        <div id="tab-content-local" style="display: none;">
          <!-- Dropzone -->
          <div id="iso-dropzone" class="iso-dropzone kb-box"${mayManageVms() ? '' : ' hidden'} style="padding: 24px; text-align: center; cursor: pointer; transition: 0.2s; transition-property: background-color, border-color, color, box-shadow, opacity, transform;">
            <div class="vmi-fs28">💿</div>
            <div class="vmi-fs13-bold-strong">${t('viso.drop', 'Drag ISO files here to upload them')}</div>
            <div class="vmi-xs-muted-2">${t('viso.dest', 'Saved to:')} <code class="vmi-accent" translate="no">${escapeHtml(dirOf())}</code> • ${t('viso.types', '.iso and .img files up to 50 GB')}</div>
            <input type="file" id="iso-file-input" accept=".iso,.img"  style="display: none;"/>
            <button id="btn-browse-iso" class="btn-pill-toggle vmi-x-3">${t('viso.browse', 'Choose an ISO file…')}</button>
          </div>

          <!-- Upload Progress Card -->
          <div class="vmi-box" id="iso-upload-progress-card" style="display: none;">
            <div class="vmi-row-xs">
              <span class="vmi-semi-strong" id="upload-filename">uploading.iso</span>
              <span class="vmi-accent" id="upload-rate">0 MB/s</span>
            </div>
            <div class="vmi-box-2">
              <div id="upload-progress-bar" style="width: 0%; height: 100%; background: var(--kb-text-ok); transition: width 0.15s;"></div>
            </div>
          </div>

          <!-- Existing Local Files Table -->
          <div class="vmi-x-4">
            <div class="vmi-row-2">
              <div class="vmi-xs-bold-strong">${escapeHtml(t('viso.found', 'Images in {path}', { path: dirOf() }))}</div>
              <button id="btn-refresh-local-isos" class="btn-pill-toggle is-small">${ico('↺')} ${t('vm.refresh', 'Refresh')}</button>
            </div>
            <div class="vmi-x-5" id="local-iso-list" style="display: flex;"></div>
          </div>
        </div>
      </div>
    `;

    document.body.appendChild(modal);

    // Register with DockManager
    if (window.DockManager) {
      window.DockManager.register('vm-iso-manager', modal, '#i-vm', t('vmm.iso_library', 'ISO library'));
    }

    makeDraggable(modal, modal.querySelector('#iso-win-header'));
    modal.addEventListener('mousedown', () => bringToFront(modal));

    // Minimize, Maximize, Close Bindings
    const minBtn = modal.querySelector('#iso-win-min');
    const maxBtn = modal.querySelector('#iso-win-max');
    const closeBtn = modal.querySelector('#iso-modal-close');

    if (minBtn) {
      minBtn.onclick = (e) => {
        if (e) {
          e.preventDefault();
          e.stopPropagation();
        }
        if (modal._unbindTrap) {
          try {
            modal._unbindTrap();
          } catch (_) {}
          modal._unbindTrap = null;
        }
        modal.classList.add('window-minimized');
        modal.classList.remove('open');
        modal.style.setProperty('display', 'none', 'important');
        if (window.DockManager) window.DockManager.minimize('vm-iso-manager');
      };
    }

    let isMax = false;
    let preBounds = null;
    if (maxBtn) {
      maxBtn.onclick = () => {
        if (!isMax) {
          preBounds = {
            left: modal.style.left,
            top: modal.style.top,
            width: modal.style.width,
            height: modal.style.height,
          };
          modal.style.left = '0px';
          modal.style.top = '36px';
          modal.style.width = '100vw';
          modal.style.height = 'calc(100vh - 36px - 72px)';
          isMax = true;
        } else {
          if (preBounds) {
            modal.style.left = preBounds.left;
            modal.style.top = preBounds.top;
            modal.style.width = preBounds.width;
            modal.style.height = preBounds.height;
          }
          isMax = false;
        }
      };
    }

    if (closeBtn) {
      closeBtn.onclick = (e) => {
        if (e) {
          e.preventDefault();
          e.stopPropagation();
        }
        if (modal._unbindTrap) {
          try {
            modal._unbindTrap();
          } catch (_) {}
          modal._unbindTrap = null;
        }
        modal.classList.add('window-minimized');
        modal.classList.remove('open');
        modal.style.setProperty('display', 'none', 'important');
        if (window.DockManager) window.DockManager.closeWindow('vm-iso-manager');
      };
    }

    // Drag and Drop Upload Event Listeners
    const dropzone = modal.querySelector('#iso-dropzone');
    const fileInput = modal.querySelector('#iso-file-input');
    const btnBrowse = modal.querySelector('#btn-browse-iso');

    if (btnBrowse && fileInput) {
      btnBrowse.onclick = () => fileInput.click();
      fileInput.onchange = (e) => {
        const file = /** @type {HTMLInputElement} */ (e.target).files[0];
        if (file) handleUpload(file);
      };
    }

    if (dropzone) {
      dropzone.ondragover = (e) => {
        e.preventDefault();
        dropzone.dataset.tone = 'ok';
      };
      dropzone.ondragleave = () => {
        dropzone.dataset.tone = 'plain';
      };
      dropzone.ondrop = (e) => {
        e.preventDefault();
        dropzone.dataset.tone = 'plain';
        const file = e.dataTransfer.files[0];
        if (file) handleUpload(file);
      };
    }

    modal.querySelector('#btn-refresh-local-isos')?.addEventListener('click', async () => {
      await Promise.all([loadVmDashboard(), loadLibrary()]);
      renderLocalIsoList();
      renderCatalogCards();
      showToast(t('toast.iso_list_refreshed', 'ISO list refreshed.'), 'info');
    });
  }

  // Real Streaming Upload Implementation
  function handleUpload(file) {
    if (!file) return;
    const progCard = modal.querySelector('#iso-upload-progress-card');
    const progBar = modal.querySelector('#upload-progress-bar');
    const progFilename = modal.querySelector('#upload-filename');
    const progRate = modal.querySelector('#upload-rate');

    if (progCard) progCard.style.display = 'block';
    if (progFilename) progFilename.textContent = file.name;
    if (progBar) progBar.style.width = '0%';
    if (progRate) progRate.textContent = t('ui.starting_upload', 'Starting upload…');

    const xhr = new XMLHttpRequest();
    let lastTime = Date.now();
    let lastLoaded = 0;

    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) {
        const pct = Math.round((e.loaded / e.total) * 100);
        const now = Date.now();
        const dt = (now - lastTime) / 1000;
        if (dt >= 0.25) {
          const speed = (e.loaded - lastLoaded) / (1024 * 1024) / dt;
          lastTime = now;
          lastLoaded = e.loaded;
          if (progRate) progRate.textContent = `${formatFixed(speed, 1)} MB/s (${pct}%)`;
        }
        if (progBar) progBar.style.width = `${pct}%`;
      }
    };

    xhr.onload = async () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        if (progBar) progBar.style.width = '100%';
        if (progRate) progRate.textContent = t('ui.upload_complete', 'Upload complete');
        showToast(
          t('viso.up_named', "ISO '{name}' was uploaded to {path}", { name: file.name, path: dirOf() }),
          'success'
        );
        await Promise.all([loadVmDashboard(), loadLibrary()]);
        renderLocalIsoList();
        renderCatalogCards();
        document.getElementById('fm-refresh-btn')?.click();
      } else {
        let errDetail = 'Upload failed';
        try {
          const errObj = JSON.parse(xhr.responseText);
          if (errObj && errObj.detail) errDetail = errObj.detail;
        } catch (_) {}
        showToast(t('toast.upload_failed', 'Upload failed: {errDetail}', { errDetail: errDetail }), 'error');
        if (progRate) progRate.textContent = t('viso.upload_error', 'Error: {error}', { error: errDetail });
      }
    };

    xhr.onerror = () => {
      showToast(t('toast.network_error_while_uploading_iso', 'Network error while uploading ISO'), 'error');
      if (progRate) progRate.textContent = t('ui.network_error', 'Network error');
    };

    xhr.open('POST', '/api/vms/isos/upload');
    xhr.setRequestHeader('x-filename', file.name);
    for (const [name, value] of Object.entries(pageHeaders())) xhr.setRequestHeader(name, value);
    xhr.withCredentials = true;
    xhr.send(file);
  }

  // Populate or refresh local ISOs
  function renderLocalIsoList() {
    const localList = modal.querySelector('#local-iso-list');
    if (!localList) return;
    const manage = mayManageVms(); // an account that may only look sees no Create, Delete or upload

    const images = libraryList();
    if (!images.length) {
      localList.innerHTML = `<div class="vmi-xs-muted-3">${escapeHtml(t('viso.none', 'No ISO images in {path} yet.', { path: dirOf() }))}</div>`;
    } else {
      localList.innerHTML = images
        .map(
          (iso) => `
        <div class="vmi-row-box-2">
          <div class="vmi-row-3">
            <span class="vmi-fs18">💿</span>
            <div class="vmi-grow-3">
              <div class="vmi-xs-bold-strong-2">${escapeHtml(iso.name)}${iso.disk_image ? ` <span class="kb-tag kb-tag--plain">${escapeHtml(t('viso.disk_image', 'Disk image'))}</span>` : ''}</div>
              <div class="vmi-xs-muted-mono">${escapeHtml(iso.path)}</div>
            </div>
          </div>
          <div class="vmi-row-4">
            <span class="vmi-xs-semi-muted">${iso.size_formatted}</span>
            <button class="btn-pill-toggle btn-boot-iso" data-path="${escapeHtml(iso.path)}"${manage && !iso.disk_image ? '' : ' hidden'} style="color: var(--kb-text-accent);">${ico('▶')} ${t('viso.boot', 'Create VM')}</button>
            ${deleteButton(iso, manage)}
          </div>
        </div>
      `
        )
        .join('');

      localList.querySelectorAll('.btn-boot-iso').forEach((btn) => {
        btn.onclick = () => {
          const path = btn.dataset.path;
          if (window.DockManager) window.DockManager.minimize('vm-iso-manager');
          else modal.style.display = 'none';
          openVmCreateWizard({ isoPath: path }); // the one way to make a machine, on this disc
        };
      });

      localList.querySelectorAll('.btn-delete-iso').forEach((btn) => {
        btn.onclick = () => {
          const path = btn.dataset.path;
          const name = btn.dataset.name;
          const said = deleteWords(name, btn.dataset.disk === '1');
          showConfirmToast(
            said.title,
            t('viso.delete_q', 'Delete “{name}” from storage? This can’t be undone.', { name }),
            async () => {
              try {
                await api.delete(`/api/vms/isos?path=${encodeURIComponent(path)}`);
                showToast(said.done, 'info');
                await Promise.all([loadVmDashboard(), loadLibrary()]);
                renderLocalIsoList();
                renderCatalogCards();
                document.getElementById('fm-refresh-btn')?.click();
              } catch (err) {
                showToast(said.failed(err.message), 'error');
              }
            }
          );
        };
      });
    }
  }

  // Live Catalog Downloader & Task Poller
  function trackDownload(catalogId, taskId) {
    if (_isoPollTimers[catalogId]) clearInterval(_isoPollTimers[catalogId]);
    _isoPollTimers[catalogId] = setInterval(async () => {
      try {
        const tasks = await api.get('/api/vms/catalog/tasks');
        const task = (tasks || []).find((t) => t.catalog_id === catalogId || t.task_id === taskId);
        if (!task) return;

        const targetProg = modal.querySelector(`#prog-wrap-${catalogId}`);
        const targetBar = modal.querySelector(`#prog-bar-${catalogId}`);
        const targetPct = modal.querySelector(`#prog-pct-${catalogId}`);
        const targetStat = modal.querySelector(`#prog-stat-${catalogId}`);
        const btn = modal.querySelector(`.btn-dl-catalog[data-id="${catalogId}"]`);

        if (targetProg) targetProg.style.display = 'block';
        if (targetBar) targetBar.style.width = `${task.progress_pct || 0}%`;
        if (targetPct) targetPct.textContent = `${task.progress_pct || 0}%`;

        if (task.status === 'downloading') {
          if (targetStat) {
            targetStat.textContent = t('viso.downloading', 'Downloading… {speed} MB/s ({pct}%)', {
              speed: task.speed_mb_s || 0,
              pct: task.progress_pct || 0,
            });
            targetStat.dataset.tone = 'ok';
          }
          if (btn) {
            btn.disabled = true;
            setIconLabel(btn, '⏳', t('ui.downloading', 'Downloading…'));
          }
        } else if (task.status === 'completed') {
          clearInterval(_isoPollTimers[catalogId]);
          delete _isoPollTimers[catalogId];
          if (targetBar) targetBar.style.width = '100%';
          if (targetPct) targetPct.textContent = t('preview.actual_size', '100%');
          if (targetStat) {
            targetStat.textContent = t('viso.dl_to', 'Downloaded to {path}', { path: dirOf() });
            targetStat.dataset.tone = 'ok';
          }
          if (btn) {
            btn.disabled = false;
            btn.textContent = t('ui.ready', '✓ Ready');
            btn.dataset.tone = 'ok';
          }
          showToast(
            t('viso.dl_named', "Downloaded '{name}' to {path}", {
              path: dirOf(),
              name: task.name || catalogId,
            }),
            'success'
          );
          await Promise.all([loadVmDashboard(), loadLibrary()]);
          renderCatalogCards();
          renderLocalIsoList();
          document.getElementById('fm-refresh-btn')?.click();
        } else if (task.status === 'failed' || task.status === 'checksum_mismatch') {
          clearInterval(_isoPollTimers[catalogId]);
          delete _isoPollTimers[catalogId];
          if (targetStat) {
            targetStat.textContent = t('viso.failed', 'Failed: {error}', {
              error: task.error || t('viso.checksum', 'the checksum did not match'),
            });
            targetStat.dataset.tone = 'crit';
          }
          if (btn) {
            btn.disabled = false;
            setIconLabel(btn, '⬇', t('ui.retry', 'Retry'));
            btn.style.opacity = '1';
          }
          showToast(t('toast.download_failed', 'Download failed: {error}', { error: task.error || 'Error' }), 'error');
        }
      } catch (_) {}
    }, 800);
  }

  // Render Official Catalog Cards with Real Live In-Storage Detection
  function renderCatalogCards(catalogList) {
    const manage = mayManageVms(); // no Download or Create for an account that may only look
    const container = modal.querySelector('#catalog-grid-container');
    if (!container) return;

    const list = catalogList || OFFICIAL_ISO_CATALOG;
    container.innerHTML = list
      .map((item) => {
        const inStorage = [...(vmState.isos || []), ...(vmState.diskImages || [])].some(
          (iso) =>
            iso.name.toLowerCase() === item.filename.toLowerCase() ||
            (iso.path && iso.path.toLowerCase().endsWith(item.filename.toLowerCase()))
        );

        return `
        <div class="catalog-card glassmorphic-card kb-box" style="padding: 14px;">
          <div class="vmi-row-5">
            <div>
              <span style="font-size: var(--kb-fs-xs); font-weight: 800; padding: 2px 6px; color: var(--kb-text-accent);">${item.badge}</span>
              ${inStorage ? `<span style="font-size: var(--kb-fs-xs); font-weight: 800; padding: 2px 6px; margin-left: 6px; color: var(--kb-text-ok);">${ico('✓')} ${t('viso.in_storage', 'On this NAS')}</span>` : ''}
              <div class="vmi-fs13-bold-strong-2">${escapeHtml(item.name)}</div>
            </div>
            <span class="vmi-xs-bold-muted">${item.size_formatted}</span>
          </div>
          <div class="vmi-xs-muted-4">${escapeHtml(item.desc || item.description || '')}</div>
          
          <!-- Download Progress Bar (Hidden by default or shown if in-flight) -->
          <div id="prog-wrap-${item.id}" style="${inStorage ? 'display: block;' : 'display: none;'} margin-bottom: 10px;">
            <div class="vmi-row-xs-2">
              <span id="prog-stat-${item.id}" style="color: ${inStorage ? 'var(--kb-text-ok)' : 'var(--kb-text-accent)'};">${inStorage ? escapeHtml(t('viso.dl_to', 'Downloaded to {path}', { path: dirOf() })) : t('viso.ready', 'Ready')}</span>
              <span class="vmi-bold-strong" id="prog-pct-${item.id}">${inStorage ? '100%' : '0%'}</span>
            </div>
            <div class="vmi-box-3">
              <div id="prog-bar-${item.id}" style="width: ${inStorage ? '100%' : '0%'}; height: 100%; background: ${inStorage ? 'var(--kb-text-ok)' : 'var(--kb-text-accent)'}; transition: width 0.2s;"></div>
            </div>
          </div>

          <div class="vmi-row-6">
            <span class="vmi-xs-muted-mono">${item.arch || item.architecture || 'x86_64'} • ${item.kernel || 'Linux'}</span>
            <div class="vmi-row-7">
              ${
                inStorage
                  ? `
                <button class="btn-pill-toggle btn-boot-catalog-iso" data-filename="${escapeHtml(item.filename)}"${item.disk || !manage ? ' hidden' : ''} style="color: var(--kb-text-accent);">
                  ${ico('▶')} ${t('viso.boot', 'Create VM')}
                </button>
                <button class="btn-save-preset btn-dl-catalog" data-id="${item.id}" disabled style="padding: 5px 10px; font-size: var(--kb-fs-xs); font-weight: 700; color: var(--kb-text-ok);">
                  ${ico('✓')} ${t('viso.ready', 'Ready')}
                </button>
              `
                  : `
                <button class="btn-save-preset btn-dl-catalog" data-id="${item.id}"${manage ? '' : ' hidden'} style="padding: 5px 12px; font-size: var(--kb-fs-xs); font-weight: 700; background: var(--brand); color: var(--accent-contrast-fg);">
                  <span>${ico('⬇')} ${t('viso.download', 'Download')}</span>
                </button>
              `
              }
            </div>
          </div>
        </div>
      `;
      })
      .join('');

    // Bind 1-click Download buttons
    container.querySelectorAll('.btn-dl-catalog:not(:disabled)').forEach((btn) => {
      btn.onclick = async () => {
        const id = btn.dataset.id;
        btn.disabled = true;
        setIconLabel(btn, '⏳', t('ui.connecting_2', 'Connecting…'));

        const targetProg = modal.querySelector(`#prog-wrap-${id}`);
        const targetStat = modal.querySelector(`#prog-stat-${id}`);
        if (targetProg) targetProg.style.display = 'block';
        if (targetStat) {
          targetStat.textContent = t('ui.contacting_download_mirror', 'Contacting download mirror…');
          targetStat.dataset.tone = 'ok';
        }

        try {
          const res = await api.post(`/api/vms/catalog/${id}/download`);
          if (res && res.status === 'already_present') {
            showToast(t('viso.exists_in', 'That ISO is already in {path}', { path: dirOf() }), 'info');
            await Promise.all([loadVmDashboard(), loadLibrary()]);
            renderCatalogCards();
            renderLocalIsoList();
            return;
          }
          trackDownload(id, res.task_id);
        } catch (err) {
          showToast(
            t('toast.failed_to_initiate_download', 'Failed to initiate download: {error}', { error: err.message }),
            'error'
          );
          if (targetStat) {
            targetStat.textContent = t('viso.error', 'Error: {error}', { error: err.message });
            targetStat.dataset.tone = 'crit';
          }
          btn.disabled = false;
          setIconLabel(btn, '⬇', t('ui.retry', 'Retry'));
        }
      };
    });

    // Bind Boot buttons
    container.querySelectorAll('.btn-boot-catalog-iso').forEach((btn) => {
      btn.onclick = () => {
        const fn = btn.dataset.filename;
        const isoObj = (vmState.isos || []).find((i) => i.name.toLowerCase() === fn.toLowerCase());
        const dir = vmState.telemetry?.iso_dir;
        const isoPath = isoObj ? isoObj.path : dir ? `${String(dir).replace(/\/+$/, '')}/${fn}` : '';
        if (window.DockManager) window.DockManager.minimize('vm-iso-manager');
        else modal.style.display = 'none';
        openVmCreateWizard({ isoPath });
      };
    });
  }

  // Tab switching logic
  const tabBtnCatalog = modal.querySelector('#tab-btn-catalog');
  const tabBtnLocal = modal.querySelector('#tab-btn-local');
  const tabContentCatalog = modal.querySelector('#tab-content-catalog');
  const tabContentLocal = modal.querySelector('#tab-content-local');

  function switchTab(tab) {
    if (tab === 'local') {
      tabBtnLocal?.classList.add('active');
      tabBtnCatalog?.classList.remove('active');
      if (tabContentLocal) tabContentLocal.style.display = 'block';
      if (tabContentCatalog) tabContentCatalog.style.display = 'none';
    } else {
      tabBtnCatalog?.classList.add('active');
      tabBtnLocal?.classList.remove('active');
      if (tabContentCatalog) tabContentCatalog.style.display = 'block';
      if (tabContentLocal) tabContentLocal.style.display = 'none';
    }
  }

  if (tabBtnCatalog) tabBtnCatalog.onclick = () => switchTab('catalog');
  if (tabBtnLocal) tabBtnLocal.onclick = () => switchTab('local');
  switchTab(initialTab);

  if (window.DockManager) {
    window.DockManager.restore('vm-iso-manager');
  } else {
    modal.style.display = 'flex';
  }
  bringToFront(modal);

  if (modal._unbindTrap) {
    try {
      modal._unbindTrap();
    } catch (_) {}
    modal._unbindTrap = null;
  }
  modal._unbindTrap = trapFocus(modal, () => {
    const closeBtn = modal.querySelector('#iso-modal-close');
    if (closeBtn) closeBtn.click();
    else {
      modal.classList.add('window-minimized');
      modal.classList.remove('open');
      modal.style.setProperty('display', 'none', 'important');
    }
  });

  // Load and render both tabs: what is known now, then the installer folders read once
  renderLocalIsoList();
  renderCatalogCards();
  loadLibrary().then(() => {
    renderLocalIsoList();
    renderCatalogCards();
  });

  // Fetch live catalog and active tasks from backend
  try {
    const [remoteCatalog, tasks] = await Promise.all([
      api.get('/api/vms/catalog').catch(() => null),
      api.get('/api/vms/catalog/tasks').catch(() => null),
    ]);

    if (remoteCatalog && remoteCatalog.length > 0) {
      renderCatalogCards(remoteCatalog);
    }

    if (tasks && tasks.length > 0) {
      tasks.forEach((t) => {
        if (t.status === 'downloading') {
          trackDownload(t.catalog_id, t.task_id);
        }
      });
    }
  } catch (_) {}
}
