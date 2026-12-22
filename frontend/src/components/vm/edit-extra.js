/**
 * The parts of a machine's settings the VM rebuild adds: its network (changeable, in plain words),
 * Secure Boot, the disk bus, the clipboard channel, and when it starts with the NAS (order and wait). Drawn into the edit
 * dialog and read back into its PUT.
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { vmState } from './state.js';
import { userMay } from './rdp-offer.js';
import { autostartOf, bootOf, networkChoiceWords, networkOf } from './words.js';
import { speedSwitchHtml } from './win-speed.js';
import { giveBackFieldHtml, giveBackPayload } from './give-back.js';
import { bindNicList, nicListHtml, nicPayload } from './nic-list.js';

/** The networks to offer: the server's list, else the bridges the host has plus the private one;
 *  with no bridge known, the private one alone (never a bridge that may not be there). */
export function networkChoices(vm = null) {
  let nets = Array.isArray(vmState.networks) && vmState.networks.length ? vmState.networks : null;
  if (!nets) {
    const bridges = (vmState.bridges || []).filter((b) => b && !/^(docker|br-|veth|virbr)/.test(b));
    nets = [{ id: 'nat' }, ...bridges.map((b, i) => ({ id: b, kind: i === 0 ? 'home' : '' }))];
  }
  const current = vm ? currentNetwork(vm) : '';
  if (current && !nets.some((n) => n.id === current)) nets = [...nets, { id: current, kind: '' }];
  return nets;
}

/** The networks with their names, for the adapter list (nic-list.js imports no VM module). */
const namedNetworks = (nets) => nets.map((n) => ({ ...n, label: networkChoiceWords(n) }));

/** Whether this person may make a network bridge (Settings › Network › Ports and wiring checks
 *  system:config). An account not known yet gets no link: it would lead to a page it can't use. */
export const mayMakeBridge = (user = /** @type {any} */ (globalThis).kibotoUser) => userMay('system:config', user);

/** Whether a list of networks has a bridge besides the private network. */
export const hasBridge = (nets) => (nets || []).some((n) => n && n.id !== 'nat');

/** Under a network choice: with no bridge, that the home network needs one; and "Create a bridge…"
 *  for those who may make one (it opens Settings where bridges are made). "" when neither applies. */
export function bridgeNoteHtml(nets, user = undefined) {
  const may = mayMakeBridge(user);
  const none = !hasBridge(nets);
  if (!none && !may) return '';
  const words = !none
    ? ''
    : may
      ? t(
          'vmbr.none',
          'The home network needs a network bridge first. Until there is one, machines use the private network.'
        )
      : t(
          'vmbr.none_ask',
          'The home network needs a network bridge first: someone who looks after this Kiboto makes one in Settings.'
        );
  return html`<p class="vmx-hint vmbr-note">${words}${
    may
      ? html` <button type="button" class="vmx-link vmbr-link" data-make-bridge>${t('vmbr.make', 'Create a bridge…')}</button>`
      : ''
  }</p>`;
}

/** Opens Settings › Network › Ports and wiring, where bridges are made. A dialog over the page (the
 *  settings of a machine) closes first, or Settings would open behind it; a new machine's flow that
 *  fills the VM window stays as it is. */
export function openBridgeSettings(from = null) {
  const dialog = from?.closest('.smart-modal-backdrop:not(.is-page)');
  /** @type {HTMLElement | null} */ (dialog?.querySelector('.vmx-close, #vm-edit-modal-close') || null)?.click();
  /** @type {any} */ (window).openManagementSection?.('settings/network/wiring');
}

/** Wires "Create a bridge…" inside `root`, once. */
export function bindBridgeLink(root) {
  if (!root || root.dataset.bridgeLink) return;
  root.dataset.bridgeLink = '1';
  root.addEventListener('click', (e) => {
    const link = /** @type {HTMLElement} */ (e.target).closest('[data-make-bridge]');
    if (link) openBridgeSettings(/** @type {HTMLElement} */ (link));
  });
}

/** The network id a machine is set to ("nat" for the private one). */
export function currentNetwork(vm) {
  const n = vm?.network;
  if (n && typeof n === 'object' && !n.fell_back && n.mode === 'nat') return 'nat';
  const net = networkOf(vm);
  if (net.mode === 'nat' && !net.fellBack) return 'nat';
  return vm?.bridge || net.bridge || 'nat';
}

/** The network <select>'s options. */
export function networkOptionsHtml(nets, selected) {
  return html`${nets.map(
    (n) => html`<option value="${n.id}" ${n.id === selected ? 'selected' : ''}>${networkChoiceWords(n)}</option>`
  )}`;
}

/** The block for the edit dialog. */
export function editExtraHtml(vm) {
  const boot = bootOf(vm);
  const auto = autostartOf(vm);
  const uefi = (vm.firmware || 'seabios') === 'uefi';
  const bus = vm.disk_bus || 'virtio';
  return html`<section class="vmx-edit-extra vme-box">
    <div>
      <label class="vme-xs-bold-muted" for="vm-edit-network">${t('vmx.f_network', 'Network')}</label>
      <select id="vm-edit-network" class="tz-select vmx-select">${networkOptionsHtml(networkChoices(vm), currentNetwork(vm))}</select>
      <p class="vmx-hint">${t('vmx.net_edit_hint', 'Used from its next start. On the home network it gets an address from your router, like any other device.')}</p>
      ${bridgeNoteHtml(networkChoices(vm))}
      ${nicListHtml(vm, namedNetworks(networkChoices(vm)))}
    </div>
    <div>
      <label class="vme-xs-bold-muted" for="vm-edit-disk-bus">${t('vmx.bus_label', 'How the system disk is connected')}</label>
      <select id="vm-edit-disk-bus" class="tz-select vmx-select">
        <option value="virtio" ${bus === 'virtio' ? 'selected' : ''}>${t('vmx.bus_virtio', 'Fastest (VirtIO): Windows needs the driver disc')}</option>
        <option value="sata" ${bus === 'sata' ? 'selected' : ''}>${t('vmx.bus_sata', 'Works without drivers (SATA): slower')}</option>
      </select>
    </div>
    ${giveBackFieldHtml(vm)}
    <label class="vmx-check">
      <input type="checkbox" id="vm-edit-secure-boot" ${boot.secureBoot !== false && uefi ? 'checked' : ''} ${uefi ? '' : 'disabled'} />
      <span>${t('vmx.secure_boot', 'Secure Boot (Windows 11 wants it on)')}</span>
    </label>
    <label class="vmx-check">
      <input type="checkbox" id="vm-edit-clip-channel" ${vm.clipboard_channel || vm.clipboard?.channel ? 'checked' : ''} />
      <span>${t('vmx.clip_channel', 'Clipboard channel, so the console can send your clipboard (needs spice-vdagent in the machine; used from its next start)')}</span>
    </label>
    ${speedSwitchHtml(vm)}
    ${uefi ? '' : html`<p class="vmx-hint" id="vm-edit-secure-hint">${t('vmx.secure_needs_uefi', 'Secure Boot needs UEFI firmware.')}</p>`}
    <fieldset class="vmx-auto">
      <legend class="vme-xs-bold-muted">${t('vmd.autostart', 'Start with this Kiboto')}</legend>
      <label class="vmx-check"><input type="checkbox" id="vm-edit-autostart-x" ${auto.on ? 'checked' : ''} />
        <span>${t('vmx.auto_on', 'Start this machine when this Kiboto starts')}</span></label>
      <div class="vmx-auto-row">
        <label for="vm-edit-auto-order">${t('vmx.auto_order', 'Order')}</label>
        <input id="vm-edit-auto-order" class="vmx-input is-num" type="number" min="0" max="999" value="${auto.order}" />
        <label for="vm-edit-auto-delay">${t('vmx.auto_delay', 'Then wait (seconds)')}</label>
        <input id="vm-edit-auto-delay" class="vmx-input is-num" type="number" min="0" max="600" value="${auto.delay}" />
      </div>
      <p class="vmx-hint">${t('vmx.auto_hint', 'Lower numbers start first. The wait gives a machine time to come up before the next one starts, for example a router before the machines behind it.')}</p>
    </fieldset>
  </section>`;
}

/** Wires the block: Secure Boot follows the firmware choice. */
export function bindEditExtra(modal) {
  bindBridgeLink(modal);
  bindNicList(modal, namedNetworks(networkChoices()));
  const sb = /** @type {HTMLInputElement | null} */ (modal.querySelector('#vm-edit-secure-boot'));
  modal.querySelectorAll('input[name="vm-edit-firmware"]').forEach((r) =>
    r.addEventListener('change', () => {
      if (!sb) return;
      const uefi =
        /** @type {HTMLInputElement | null} */ (modal.querySelector('input[name="vm-edit-firmware"]:checked'))
          ?.value === 'uefi';
      sb.disabled = !uefi;
      if (!uefi) sb.checked = false;
      const hint = /** @type {HTMLElement | null} */ (modal.querySelector('#vm-edit-secure-hint'));
      if (hint) hint.hidden = uefi;
    })
  );
}

/** The fields the block adds to the PUT. */
export function editExtraPayload(modal) {
  const val = (sel) => /** @type {HTMLInputElement | null} */ (modal.querySelector(sel));
  /** A number field clamped to the server's range; null when it is blank or left as drawn, so the stored value stays. */
  const num = (sel, lo, hi) => {
    const el = val(sel);
    const raw = (el?.value ?? '').trim();
    if (!el || raw === '' || raw === el.defaultValue) return null;
    const n = Number(raw);
    return Number.isFinite(n) ? Math.max(lo, Math.min(hi, Math.round(n))) : null;
  };
  const out = {};
  if (val('#vm-edit-network')) out.bridge = val('#vm-edit-network').value;
  const adapters = nicPayload(modal); // the adapter list (nic-list.js), the first one's network included
  if (adapters) out.adapters = adapters;
  if (val('#vm-edit-disk-bus')) out.disk_bus = val('#vm-edit-disk-bus').value;
  if (val('#vm-edit-secure-boot')) out.secure_boot = !!val('#vm-edit-secure-boot').checked;
  if (val('#vm-edit-clip-channel')) out.clipboard_channel = !!val('#vm-edit-clip-channel').checked;
  if (val('#vm-edit-win-speed')) out.windows_speed = !!val('#vm-edit-win-speed').checked;
  Object.assign(out, giveBackPayload(modal));
  if (val('#vm-edit-autostart-x')) {
    out.autostart = !!val('#vm-edit-autostart-x').checked;
    const order = num('#vm-edit-auto-order', 0, 999);
    const delay = num('#vm-edit-auto-delay', 0, 600);
    if (order !== null) out.autostart_order = order;
    if (delay !== null) out.autostart_delay_s = delay;
  }
  return out;
}
