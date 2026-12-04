/**
 * A machine's USB devices by a stable name (ADR 0014): how Kiboto finds each one again (its serial
 * number, the socket it is in, or only its model as before), the person's own name for it, and
 * "Attach when plugged in" (on for new entries). On a running machine: Attach and Detach, the
 * devices plugged in or not, and the notes (an old entry converted, a device unplugged).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { openVmDialog } from './dialog.js';

/** The picker's value for a plugged-in device: enough for the server to find that exact one. */
export function usbPickValue(d) {
  return {
    vendor_id: d.vendor_id,
    product_id: d.product_id,
    description: d.description || d.product,
    manufacturer: d.manufacturer,
    serial: d.serial || '',
    sysfs_path: d.sysfs_path || '',
    nas_use: d.nas_use || '',
  };
}

/** Two entries name the same device: same model, and the same serial or socket where both have one. */
export function sameUsbDevice(a, b) {
  if (a.vendor_id !== b.vendor_id || a.product_id !== b.product_id) return false;
  if (a.serial && b.serial) return a.serial === b.serial;
  const pa = a.port || a.sysfs_path || '';
  const pb = b.port || b.sysfs_path || '';
  return !(pa && pb) || pa === pb;
}

/** How Kiboto finds the device again, in words (a new entry: how it will). */
export function usbMatchText(dev) {
  const match = dev.match || (dev.serial ? 'serial' : dev.port || dev.sysfs_path ? 'port' : 'model');
  if (match === 'serial') return t('vmusb.by_serial', 'Found by its serial number, in any socket');
  if (match === 'port') return t('vmusb.by_port', 'Found by its socket: keep it in this socket');
  return t('vmusb.by_model', 'Found by its model: any device like it');
}

/**
 * One entry in the machine's settings: its name, how it is found, the switch, Remove.
 * @param {any} dev
 * @param {() => void} onRemove
 */
export function usbEntryCard(dev, onRemove) {
  const card = document.createElement('div');
  card.className = 'usb-device-card vmu-card';
  const name = dev.description || dev.product || t('vmusb.device', 'USB device');
  const remove = t('ui.remove_device', 'Remove device');
  card.innerHTML = String(html`
    <div class="vmu-main">
      <div class="vme-xs-bold-strong-2">${name}</div>
      <div class="vme-xs-muted-3">${usbMatchText(dev)}</div>
      <label class="vmu-field"
        ><span>${t('vmusb.label', 'Your name for it')}</span>
        <input
          type="text"
          class="vmu-label"
          maxlength="60"
          value="${dev.label || ''}"
          placeholder="${t('vmusb.label_eg', 'e.g. Zigbee stick')}"
      /></label>
      <label class="vmx-check"
        ><input type="checkbox" class="vmu-auto" ${dev.auto_attach === false ? '' : 'checked'} />
        <span>${t('vmusb.auto', 'Attach when plugged in')}</span></label
      >
    </div>
    <div class="vme-row-2">
      <span class="usb-vidpid-badge" translate="no">${dev.vendor_id}:${dev.product_id}</span>
      <button
        type="button"
        class="btn-remove-usb vme-xs-crit-box"
        title="${remove}"
        data-i18n-title="ui.remove_device"
        aria-label="${remove}"
        data-i18n-aria-label="ui.remove_device"
      >
        ✕
      </button>
    </div>`);
  const label = /** @type {HTMLInputElement} */ (card.querySelector('.vmu-label'));
  const auto = /** @type {HTMLInputElement} */ (card.querySelector('.vmu-auto'));
  label.addEventListener('input', () => {
    dev.label = label.value.trim();
  });
  auto.addEventListener('change', () => {
    dev.auto_attach = auto.checked;
  });
  card.querySelector('.btn-remove-usb')?.addEventListener('click', onRemove);
  return card;
}

function whyText(row) {
  const name = row.label || row.description || `${row.vendor_id}:${row.product_id}`;
  if (row.why === 'other_in_socket') return t('vmusb.w_other', 'Another device is in its socket.');
  if (row.why === 'serial_repeats')
    return t('vmusb.w_repeats', 'Two devices like {name} say the same serial number.', { name });
  if (row.why === 'two_of_model') return t('vmusb.w_two', 'Two devices like {name} are plugged in.', { name });
  return row.rematch
    ? t('vmusb.w_elsewhere', 'Not found. Plugged in elsewhere?')
    : t('vmusb.w_unplugged', 'Not plugged in');
}

function stateTag(r) {
  if (r.attached) return html`<span class="kb-tag kb-tag--ok">${t('vmusb.attached', 'Attached')}</span>`;
  if (r.plugged) return html`<span class="kb-tag kb-tag--plain">${t('vmusb.plugged', 'Plugged in')}</span>`;
  return html`<span class="kb-tag kb-tag--warn">${whyText(r)}</span>`;
}

function actsHtml(r, running) {
  const act = (name, words, primary = false) =>
    html`<button type="button" class="btn-pill-toggle is-small${primary ? ' is-primary' : ''}" data-usb-act="${name}">
      ${words}
    </button>`;
  return html`${running && r.attached ? act('detach', t('vmusb.detach', 'Detach')) : ''}
  ${running && !r.attached && r.plugged ? act('attach', t('vmusb.attach', 'Attach'), true) : ''}
  ${r.rematch ? act('rematch', t('vmusb.rematch', 'Use the one plugged in now')) : ''}`;
}

/** The running machine's devices: markup from GET /api/vms/{id}/usb. */
export function usbStatusHtml(status) {
  const rows = status.devices || [];
  const notes = (status.notes || []).slice().reverse();
  return html`
    ${rows.length ? '' : html`<p class="vmx-empty">${t('vm.usb_no_devices', 'No host USB devices attached to this VM.')}</p>`}
    <ul class="vmx-bk-list vmu-list">
      ${rows.map(
        (r) => html`<li class="vmx-bk" data-usb-key="${r.key}">
          <div class="vmx-bk-main">
            <strong>${r.label || r.description || `${r.vendor_id}:${r.product_id}`}</strong>
            <span class="vmx-muted">${usbMatchText(r)}</span>
            ${stateTag(r)}
          </div>
          <div class="vmx-bk-acts">${actsHtml(r, status.running)}</div>
        </li>`
      )}
    </ul>
    ${
      notes.length
        ? html`<h3 class="vmd-h">${t('vmusb.notes', 'What happened')}</h3>
            <ul class="vmu-notes">
              ${notes.map((n) => html`<li>${t(n.text_key || '', n.text || '', n.params || {})}</li>`)}
            </ul>`
        : ''
    }`;
}

/** USB devices of one machine, with Attach and Detach while it runs. */
export async function openVmUsbDialog(vm) {
  const { modal } = openVmDialog({
    id: 'modal-vm-usb',
    title: t('vmusb.title', 'USB devices of {name}', { name: vm.name || '' }),
    body: html`<div class="vmu-body"><p class="vmx-muted">${t('vmusb.loading', 'Looking at the USB devices…')}</p></div>`,
  });
  const body = /** @type {HTMLElement} */ (modal.querySelector('.vmu-body'));
  const base = `/api/vms/${encodeURIComponent(vm.id)}/usb`;
  const show = (status) => {
    body.innerHTML = String(usbStatusHtml(status));
  };
  body.addEventListener('click', async (e) => {
    const btn = /** @type {HTMLButtonElement | null} */ (
      /** @type {HTMLElement} */ (e.target).closest('[data-usb-act]')
    );
    const key = /** @type {HTMLElement | null} */ (btn?.closest('[data-usb-key]'))?.dataset.usbKey;
    if (!btn || !key) return;
    btn.disabled = true;
    try {
      show(await api.post(`${base}/${btn.dataset.usbAct}`, { key }));
    } catch (err) {
      btn.disabled = false;
      showToast(t('vmusb.act_failed', 'Not done: {error}', { error: err.message || err.detail }), 'error');
    }
  });
  try {
    show(await api.get(base));
  } catch (err) {
    body.textContent = t('vmusb.failed', 'Could not look at the USB devices: {error}', {
      error: err.message || err.detail,
    });
  }
  return modal;
}
