/**
 * The Snapshots and Devices sections of a machine's page (VM redesign, 9 Dec): the snapshots list with
 * Take, Go back and Delete, and the machine's USB devices with Attach, Detach and "Add a USB device"
 * (the first device of a machine is added here too: it used to need the settings dialog, audit
 * problem 20). Both draw inside the page, never a dialog over a dialog. An account that may only
 * look sees the lists without their buttons.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showConfirmToast, showToast } from '../../toast.js';
import { vmState } from './state.js';
import { isOff, snapshotList } from './power.js';
import { askRevert, liveRule, snapKind } from './snapshot-words.js';
import { sameUsbDevice, usbPickValue, usbStatusHtml } from './usb-entries.js';
import { confirmUsbUse, usbUseNote } from './usb-use.js';
import { seenCounts } from './edit-modal.js';
import { snapshotTreeHtml } from './snapshot-tree.js';
import { isPrimaryHostRenderGpu, primaryRenderGpuBlastBannerHtml } from './gpu-blast.js';

const SNAP_NAME = /^[a-zA-Z0-9_-]{1,64}$/; // SNAPSHOT_NAME_PATTERN on the server
const errText = (err) => err?.message || err?.detail || '';
const reloadList = () => vmState.reload?.();

/** A snapshot name for now: snap-20261209-142301. */
export function snapNameNow(d = new Date()) {
  const p = (n) => String(n).padStart(2, '0');
  return `snap-${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`;
}

export function snapRowsHtml(snaps, vm, manage) {
  if (!snaps.length)
    return html`<p class="vmx-empty">${t('vm.no_snapshots', 'No snapshots yet. Take one before a big update, so you can go back.')}</p>`;
  const running = !isOff(vm);
  return html`<ul class="vmx-bk-list">
    ${snaps.map((s) => {
      const blocked = running && !s.is_live; // a disk-only snapshot needs the machine off
      return html`<li class="vmx-bk" data-snap="${s.name}">
        <div class="vmx-bk-main">
          <strong>${s.name}</strong>
          ${s.description ? html`<span class="vmx-muted">${s.description}</span>` : ''}
          <span class="vmx-muted">${[s.date || s.created_at || '', s.size_formatted || '', snapKind(s)].filter(Boolean).join(' · ')}</span>
        </div>
        ${
          manage
            ? html`<div class="vmx-bk-acts">
              <button type="button" class="btn-pill-toggle is-small" data-snap-act="revert" ${blocked ? html`disabled title="${t('vsn.revert_off', 'Shut {name} down first to go back to a snapshot.', { name: vm.name })}"` : ''}>${t('vmx.revert_go', 'Go back')}</button>
              <button type="button" class="btn-pill-toggle is-small is-danger" data-snap-act="delete">${t('vm.delete_snapshot', 'Delete')}</button>
            </div>`
            : ''
        }
      </li>`;
    })}
  </ul>`;
}

/**
 * The Snapshots section inside `root`.
 * @param {HTMLElement} root
 * @param {any} vm
 * @param {boolean} manage
 */
export async function mountSnapshots(root, vm, manage) {
  root.innerHTML = html`<div class="vmx-bk-head">
      <p class="vmx-hint">${liveRule(vm)}</p>
      ${manage ? html`<button type="button" class="btn-pill-toggle is-small is-primary" data-snap-take>${t('vm.take_snapshot', 'Take a snapshot')}</button>` : ''}
    </div>
    <form class="vmpg-snap-form" data-snap-form hidden>
      <input type="text" name="name" maxlength="64" aria-label="${t('vm.snapshot_name', 'Snapshot name')}" data-i18n-aria-label="vm.snapshot_name" title="${t('vm.snap_name_rule', 'Letters, numbers, - and _ only.')}" data-i18n-title="vm.snap_name_rule" />
      <input type="text" name="description" aria-label="${t('vm.snapshot_desc', 'Description (optional)')}" data-i18n-aria-label="vm.snapshot_desc" placeholder="${t('vm.snapshot_desc', 'Description (optional)')}" data-i18n-placeholder="vm.snapshot_desc" />
      <button type="submit" class="btn-pill-toggle is-small is-primary">${t('ui.save_snapshot', 'Save the snapshot')}</button>
    </form>
    <div data-snap-schedule></div>
    <div class="vmpg-snaps" data-snap-list><p class="vmx-muted">${t('vsn.loading', 'Loading snapshots…')}</p></div>
    <p class="vmx-hint">${t('vmpg.snap_not_backup', 'A snapshot lives on the same disk as the machine, so it is not a backup.')}</p>`;
  const list = /** @type {HTMLElement} */ (root.querySelector('[data-snap-list]'));
  const form = /** @type {HTMLFormElement} */ (root.querySelector('[data-snap-form]'));
  let snaps = [];
  const load = async () => {
    try {
      snaps = snapshotList(await api.get(`/api/vms/${encodeURIComponent(vm.id)}/snapshots`));
      list.innerHTML = String(snapshotTreeHtml(snaps, vm, manage));
    } catch (err) {
      list.innerHTML = html`<p class="vmx-note is-warn" role="alert">${t('vsn.load_failed', 'Could not load the snapshots: {error}', { error: errText(err) })}</p>`;
    }
  };
  root.querySelector('[data-snap-take]')?.addEventListener('click', () => {
    form.hidden = !form.hidden;
    const name = /** @type {HTMLInputElement} */ (form.elements.namedItem('name'));
    if (!form.hidden) {
      name.value = snapNameNow();
      name.focus();
    }
  });
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const name = String(/** @type {HTMLInputElement} */ (form.elements.namedItem('name')).value || '').trim();
    const description = String(
      /** @type {HTMLInputElement} */ (form.elements.namedItem('description')).value || ''
    ).trim();
    if (!SNAP_NAME.test(name)) {
      showToast(
        t(
          'vm.snap_name_rule_bad',
          '"{name}" can\'t be used. Use letters, numbers, - and _ only, up to 64 characters.',
          { name }
        ),
        'warning'
      );
      return;
    }
    const btn = /** @type {HTMLButtonElement} */ (form.querySelector('button[type="submit"]'));
    btn.disabled = true;
    try {
      await api.post(`/api/vms/${encodeURIComponent(vm.id)}/snapshots`, { name, description, live: !isOff(vm) });
      showToast(
        t('toast.snapshot_created_successfully', "Snapshot '{name}' created successfully.", { name }),
        'success'
      );
      form.hidden = true;
      await load();
    } catch (err) {
      showToast(
        t('toast.failed_to_create_snapshot', 'Failed to create snapshot: {error}', { error: errText(err) }),
        'error'
      );
    } finally {
      btn.disabled = false;
    }
  });
  list.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-snap-act]'));
    const name = /** @type {HTMLElement | null} */ (btn?.closest('[data-snap]'))?.dataset.snap;
    if (!btn || !name) return;
    const snap = snaps.find((s) => s.name === name) || { name };
    if (btn.dataset.snapAct === 'revert') {
      askRevert(vm, snap, () => {
        load();
        reloadList();
      });
      return;
    }
    showConfirmToast(
      t('vsn.del_q', 'Delete the snapshot “{snap}”? This can’t be undone.', { snap: name }),
      async () => {
        try {
          await api.delete(`/api/vms/${encodeURIComponent(vm.id)}/snapshots/${encodeURIComponent(name)}`, {
            confirmed: true,
          });
          showToast(t('toast.deleted_snapshot', "Deleted snapshot '{snapName}'.", { snapName: name }), 'success');
          await load();
        } catch (err) {
          showToast(t('toast.delete_failed', 'Delete failed: {error}', { error: errText(err) }), 'error');
        }
      }
    );
  });
  const schedule = /** @type {HTMLElement | null} */ (root.querySelector('[data-snap-schedule]'));
  if (schedule && manage)
    import('./snapshot-schedule-card.js').then((m) => m.mountVmSnapshotSchedule(schedule, vm.id)).catch(() => {});
  await load();
}

/** The status as an account that may only look sees it: no Attach, Detach or "use the one plugged in". */
const lookOnly = (status) => ({
  ...status,
  running: false,
  devices: (status.devices || []).map((r) => ({ ...r, rematch: false })),
});

/**
 * Adds a plugged-in device to the machine's list (and attaches it at once while it runs). The
 * machine's full record is read first and its counts sent, so a partial record never empties the
 * list (VM R1).
 * @returns {Promise<any>} the USB status after it
 */
export async function addUsbDevice(vm, item) {
  const id = encodeURIComponent(vm.id);
  const full = await api.get(`/api/vms/${id}`);
  const entries = Array.isArray(full?.usb_passthrough) ? full.usb_passthrough : [];
  if (entries.some((d) => sameUsbDevice(d, item))) {
    showToast(t('toast.device_is_already_attached_to_this', 'Device is already attached to this VM'), 'warning');
    return api.get(`/api/vms/${id}/usb`);
  }
  await api.put(`/api/vms/${id}`, { usb_passthrough: [...entries, item], seen_counts: seenCounts(full) });
  let status = await api.get(`/api/vms/${id}/usb`);
  const row = (status?.devices || []).find((r) => sameUsbDevice(r, item));
  if (status?.running && row?.plugged && !row.attached)
    status = await api.post(`/api/vms/${id}/usb/attach`, { key: row.key });
  showToast(
    t('vmpg.usb_added', '{device} was added to {name}.', { device: item.description || item.vendor_id, name: vm.name }),
    'success'
  );
  return status;
}

/** What a USB row's button did, in words. */
export function usbDoneWords(act, device, name) {
  if (act === 'detach') return t('vmpg.usb_detached', '{device} was detached from {name}.', { device, name });
  if (act === 'rematch')
    return t('vmpg.usb_rematched', '{name} now uses the {device} plugged in now.', { device, name });
  return t('vmpg.usb_attached', '{device} is attached to {name}.', { device, name });
}

/**
 * The Devices section inside `root`.
 * @param {HTMLElement} root
 * @param {any} vm
 * @param {boolean} manage
 */
export async function mountDevices(root, vm, manage) {
  const base = `/api/vms/${encodeURIComponent(vm.id)}/usb`;
  root.innerHTML = html`<h3 class="vmd-h">${t('vmusb.m_usb', 'USB devices')}</h3>
    <div class="vmu-body" data-usb-body><p class="vmx-muted">${t('vmusb.loading', 'Looking at the USB devices…')}</p></div>
    ${
      manage
        ? html`<div class="vmpg-usb-add">
          <select data-usb-pick aria-label="${t('vmpg.usb_add', 'Add a USB device')}" data-i18n-aria-label="vmpg.usb_add"><option value="">${t('vmd.usb_scanning', 'Looking for USB devices…')}</option></select>
          <button type="button" class="btn-pill-toggle is-small is-primary" data-usb-add>${t('vmpg.usb_add', 'Add a USB device')}</button>
        </div>
        <p class="vmx-hint">${t('vmpg.usb_hint', 'A device added here is handed to the machine whenever it is plugged in; while the machine runs it is attached at once.')}</p>`
        : ''
    }`;
  const body = /** @type {HTMLElement} */ (root.querySelector('[data-usb-body]'));
  const show = (status) => {
    body.innerHTML = String(usbStatusHtml(manage ? status : lookOnly(status)));
  };
  body.addEventListener('click', async (e) => {
    const btn = /** @type {HTMLButtonElement | null} */ (
      /** @type {HTMLElement} */ (e.target).closest('[data-usb-act]')
    );
    const key = /** @type {HTMLElement | null} */ (btn?.closest('[data-usb-key]'))?.dataset.usbKey;
    if (!btn || !key) return;
    btn.disabled = true;
    const act = btn.dataset.usbAct || '';
    const device = btn.closest('[data-usb-key]')?.querySelector('strong')?.textContent?.trim() || key;
    try {
      show(await api.post(`${base}/${act}`, { key }));
      showToast(usbDoneWords(act, device, vm.name), 'success'); // said, like adding one (VM trial)
    } catch (err) {
      btn.disabled = false;
      showToast(t('vmusb.act_failed', 'Not done: {error}', { error: errText(err) }), 'error');
    }
  });
  const pick = /** @type {HTMLSelectElement | null} */ (root.querySelector('[data-usb-pick]'));
  if (pick) {
    api
      .get('/api/vms/usb-devices')
      .then((devs) => {
        // a root hub is the NAS's own USB controller: not something to hand to a machine (VMs report 26)
        const usable = Array.isArray(devs) ? devs.filter((d) => d && !d.is_root_hub) : [];
        pick.innerHTML = html`<option value="">${usable.length ? t('vmd.usb_pick', '— Choose a USB device —') : t('vmd.usb_none', 'No USB devices found')}</option>
          ${usable.map((d) => {
            const use = usbUseNote(d);
            return html`<option value="${JSON.stringify(usbPickValue(d))}">${d.description || d.product || `${d.vendor_id}:${d.product_id}`}${use ? ` (${use})` : ''}</option>`;
          })}`;
      })
      .catch(() => {
        pick.innerHTML = html`<option value="">${t('vmd.usb_failed', 'Could not look for USB devices')}</option>`;
      });
    root.querySelector('[data-usb-add]')?.addEventListener('click', () => {
      if (!pick.value) {
        showToast(t('toast.select_a_host_usb_device_to', 'Select a host USB device to attach'), 'warning');
        return;
      }
      const item = JSON.parse(pick.value);
      confirmUsbUse(item, async () => {
        try {
          show(await addUsbDevice(vm, item));
          reloadList();
        } catch (err) {
          showToast(t('vmusb.act_failed', 'Not done: {error}', { error: errText(err) }), 'error');
        }
      });
    });
  }
  try {
    show(await api.get(base));
  } catch (err) {
    body.textContent = t('vmusb.failed', 'Could not look at the USB devices: {error}', { error: errText(err) });
  }
}

/**
 * Inline Hardware summary and quick-edit section directly inside a VM's page (Wave 2).
 * Avoids opening stacked modals for common CPU, RAM, autostart, and passthrough checks.
 * @param {HTMLElement} root
 * @param {any} vm
 * @param {boolean} manage
 * @param {{ openSettings?: () => void }} [opts]
 */
export async function mountHardware(root, vm, manage, opts = {}) {
  root.innerHTML = String(html`<p class="vmx-muted">${t('state.loading', 'Loading…')}</p>`);
  const id = encodeURIComponent(vm.id);
  const full = (await api.get(`/api/vms/${id}`).catch(() => null)) || vm;
  const pci = Array.isArray(full.pci_passthrough) ? full.pci_passthrough : [];
  const usb = Array.isArray(full.usb_passthrough) ? full.usb_passthrough : [];
  const disks = Array.isArray(full.secondary_disks) ? full.secondary_disks : [];
  const maxThreads = Math.max(1, Number(vmState.telemetry?.cpu_capacity?.host_threads) || 16);
  const maxRam = Math.max(1, Math.floor(Number(vmState.telemetry?.memory_budget?.safe_max_vm_ram_gb) || 64));
  const netMode = full.network?.mode === 'bridge' ? `Bridge (${full.network.bridge || 'br0'})` : 'NAT';
  const primaryGpuAttached = pci.find((d) => isPrimaryHostRenderGpu(d));

  root.innerHTML = String(html`
    <div class="vmhw-grid">
      <section class="vmhw-card">
        <h3 class="vmd-h">${t('vmhw.compute_h', 'Processor & Memory')}</h3>
        ${
          manage
            ? html`<form class="vmhw-form" data-vmhw-form>
                <div class="vmhw-fields">
                  <label class="vmhw-field">
                    <span class="vmhw-label">${t('vmhw.vcpus', 'vCPUs')}</span>
                    <input type="number" name="vcpus" class="tz-select-input" min="1" max="${maxThreads}" step="1" value="${Number(full.vcpus) || 2}" />
                  </label>
                  <label class="vmhw-field">
                    <span class="vmhw-label">${t('vmhw.ram_gb', 'Memory (GB)')}</span>
                    <input type="number" name="ram_gb" class="tz-select-input" min="0.5" max="${maxRam}" step="0.5" value="${Number(full.ram_gb) || 4}" />
                  </label>
                </div>
                <label class="vmx-check">
                  <input type="checkbox" name="autostart" ${full.autostart ? 'checked' : ''} />
                  <span>${t('vmx.f_auto', 'Starts with this Kiboto')}</span>
                </label>
                <div class="vmhw-actions">
                  <button type="submit" class="btn-pill-toggle is-small is-primary">${t('vmhw.apply', 'Apply hardware changes')}</button>
                  <button type="button" class="btn-pill-toggle is-small is-ghost" data-vmhw-full>${t('vmhw.full_settings', 'Full hardware & PCI settings ›')}</button>
                </div>
              </form>`
            : html`<dl class="vmhw-dl">
                <div><dt>${t('vmhw.vcpus', 'vCPUs')}</dt><dd>${Number(full.vcpus) || 2}</dd></div>
                <div><dt>${t('vmhw.ram_gb', 'Memory (GB)')}</dt><dd>${Number(full.ram_gb) || 4} GB</dd></div>
                <div><dt>${t('vmx.f_auto', 'Starts with this Kiboto')}</dt><dd>${full.autostart ? t('vmhw.yes', 'Yes') : t('vmhw.no', 'No')}</dd></div>
              </dl>`
        }
      </section>

      <section class="vmhw-card">
        <h3 class="vmd-h">${t('vmhw.storage_net_h', 'Storage, Display & Network')}</h3>
        <dl class="vmhw-dl">
          <div><dt>${t('vmcv.disk_fact', 'Disk')}</dt><dd>${full.disk_size_gb || 0} GB${disks.length ? ` (+${disks.length})` : ''}</dd></div>
          <div><dt>${t('vmhw.video', 'Display adapter')}</dt><dd>${full.video_adapter || full.display_adapter || 'virtio-gpu'}</dd></div>
          <div><dt>${t('mgmt.network_sec_title', 'Network')}</dt><dd>${netMode}</dd></div>
          <div><dt>${t('vmhw.firmware', 'Firmware')}</dt><dd>${(full.firmware || 'seabios').toUpperCase()}</dd></div>
        </dl>
      </section>

      <section class="vmhw-card vmhw-wide">
        <h3 class="vmd-h">${t('vmhw.passthrough_h', 'Attached USB & PCI devices')}</h3>
        ${primaryGpuAttached ? primaryRenderGpuBlastBannerHtml(primaryGpuAttached) : ''}
        <dl class="vmhw-dl">
          <div><dt>${t('vmusb.m_usb', 'USB devices')}</dt><dd>${usb.length ? usb.map((u) => u.description || u.vendor_id).join(', ') : t('vmhw.none', 'None')}</dd></div>
          <div><dt>${t('vmpci.devices', 'PCI devices')}</dt><dd>${pci.length ? pci.map((d) => `${d.name || d.slot} (${d.slot})`).join(', ') : t('vmhw.none', 'None')}</dd></div>
        </dl>
      </section>
    </div>
  `);

  root.querySelector('[data-vmhw-full]')?.addEventListener('click', () => opts.openSettings?.());

  const form = /** @type {HTMLFormElement | null} */ (root.querySelector('[data-vmhw-form]'));
  form?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const vcpus = Math.max(
      1,
      parseInt(/** @type {HTMLInputElement} */ (form.elements.namedItem('vcpus')).value, 10) || 2
    );
    const rawRam = parseFloat(/** @type {HTMLInputElement} */ (form.elements.namedItem('ram_gb')).value);
    const ram_gb = Number.isFinite(rawRam) && rawRam >= 0.5 ? rawRam : 4;
    const autostart = Boolean(/** @type {HTMLInputElement} */ (form.elements.namedItem('autostart')).checked);
    const submitBtn = /** @type {HTMLButtonElement | null} */ (form.querySelector('button[type="submit"]'));
    if (submitBtn) submitBtn.disabled = true;
    try {
      await api.put(`/api/vms/${id}`, { vcpus, ram_gb, autostart, seen_counts: seenCounts(full) });
      showToast(t('vmhw.saved', 'Hardware settings saved.'), 'success');
      reloadList();
    } catch (err) {
      showToast(t('vmhw.save_failed', 'Could not save hardware settings: {error}', { error: errText(err) }), 'error');
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  });
}
