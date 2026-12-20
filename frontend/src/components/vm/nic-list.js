/**
 * A machine's network adapters in its settings (Network section): the first adapter is the network
 * choice above (#vm-edit-network) with its VLAN number and type here; up to three more, each with
 * its network, VLAN number and type, added and removed in the list. Read back into the save as
 * `adapters` (backend/services/vm_nics.py); each adapter keeps its hardware address (data-mac).
 * Its words are a part of their own (locale-parts.mjs "vmnet"), so it imports no VM module: the
 * networks come in with their names (`label`, from the settings' own words).
 */
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';

await loadTexts('vmnet');

export const MAX_NICS = 4;

/** The machine's adapters as the server gives them, else its one adapter from the fields it always had. */
export function adaptersOf(vm) {
  if (Array.isArray(vm?.adapters) && vm.adapters.length) return vm.adapters;
  const more = Array.isArray(vm?.more_nics) ? vm.more_nics : [];
  return [
    {
      index: 0,
      bridge: vm?.bridge || 'nat',
      vlan: vm?.nic_vlan || null,
      model: vm?.nic_model || 'virtio',
      mac: vm?.mac || '',
    },
    ...more.slice(0, MAX_NICS - 1).map((a, i) => ({ index: i + 1, vlan: null, model: 'virtio', mac: '', ...a })),
  ];
}

/** Whether an adapter on this network can have a VLAN number: a bridge the server did not say no for. */
export function vlanAllowed(nets, id) {
  if (!id || id === 'nat') return false;
  const net = (nets || []).find((n) => n.id === id);
  return !net || net.vlan !== false;
}

function vlanNote(nets, id) {
  if (vlanAllowed(nets, id))
    return t('vmnic.vlan_hint', 'Only if your network uses VLANs: 1 to 4094. Leave it empty otherwise.');
  return id === 'nat'
    ? t('vmnic.vlan_nat', 'The private network has no VLANs.')
    : t('vmnic.vlan_no', "This network can't carry a VLAN number.");
}

/** The VLAN number and adapter type of adapter `i`. */
function fieldsHtml(i, nic, nets) {
  const ok = vlanAllowed(nets, nic.bridge || 'nat');
  const model = nic.model === 'e1000' ? 'e1000' : 'virtio';
  return html`<div class="vmnic-fields">
    <label class="vmnic-field"><span>${t('vmnic.vlan', 'VLAN number (optional)')}</span>
      <input id="vm-nic-vlan-${i}" class="vmx-input is-num" type="number" min="1" max="4094" inputmode="numeric"
        value="${ok && nic.vlan ? nic.vlan : ''}" ${ok ? '' : 'disabled'} aria-describedby="vm-nic-vlan-${i}-note" data-nic-vlan /></label>
    <label class="vmnic-field"><span>${t('vmnic.model', 'Adapter type')}</span>
      <select id="vm-nic-model-${i}" class="tz-select vmx-select" data-nic-model>
        <option value="virtio" ${model === 'virtio' ? 'selected' : ''}>${t('vmnic.virtio', 'VirtIO: fastest, for most systems')}</option>
        <option value="e1000" ${model === 'e1000' ? 'selected' : ''}>${t('vmnic.e1000', 'Intel e1000: for older systems without VirtIO drivers')}</option>
      </select></label>
    <p class="vmx-hint" id="vm-nic-vlan-${i}-note" data-nic-note>${vlanNote(nets, nic.bridge || 'nat')}</p>
  </div>`;
}

/** One more adapter's row (2 to 4). */
export function nicRowHtml(i, nic, nets) {
  const current = nic.bridge || 'nat';
  const list = nets.some((n) => n.id === current) ? nets : [...nets, { id: current, label: current }];
  return html`<li class="vmnic-row" data-nic-row data-mac="${nic.mac || ''}">
    <div class="vmnic-head">
      <label class="vme-xs-bold-muted" for="vm-nic-net-${i}" data-nic-label>${t('vmnic.adapter', 'Adapter {n}', { n: i + 1 })}</label>
      <button type="button" class="btn-pill-toggle is-small is-ghost" data-nic-remove
        aria-label="${t('vmnic.remove_aria', 'Remove adapter {n}', { n: i + 1 })}">${t('vmnic.remove', 'Remove')}</button>
    </div>
    <select id="vm-nic-net-${i}" class="tz-select vmx-select" data-nic-net>${list.map(
      (n) => html`<option value="${n.id}" ${n.id === current ? 'selected' : ''}>${n.label || n.id}</option>`
    )}</select>
    ${nic.fell_back ? html`<p class="vmx-hint is-warn">${t('vmnic.fell_back', 'Not on {bridge} now: on the private network until it can be.', { bridge: current })}</p>` : ''}
    ${fieldsHtml(i, nic, nets)}
  </li>`;
}

/** The block under the network choice: adapter 1's VLAN and type, the others, and Add. */
export function nicListHtml(vm, nets) {
  const all = adaptersOf(vm);
  const first = { ...all[0], bridge: all[0].bridge || 'nat' };
  return html`<div class="vmnic" id="vm-edit-nics" data-first-mac="${first.mac || ''}">
    ${fieldsHtml(0, first, nets)}
    <p class="vme-xs-bold-muted vmnic-title">${t('vmnic.title', 'More network adapters')}</p>
    <ul class="vmnic-list">${all.slice(1, MAX_NICS).map((nic, i) => nicRowHtml(i + 1, nic, nets))}</ul>
    <button type="button" class="btn-pill-toggle is-small" data-nic-add ${all.length >= MAX_NICS ? 'disabled' : ''}
      title="${all.length >= MAX_NICS ? t('vmnic.max', 'A machine has 4 network adapters at most.') : ''}">+ ${t('vmnic.add', 'Add network adapter')}</button>
  </div>`;
}

/** Numbers the rows again after one went, so labels and ids follow their place. */
function renumber(block) {
  block.querySelectorAll('[data-nic-row]').forEach((row, k) => {
    const i = k + 1;
    const label = row.querySelector('[data-nic-label]');
    if (label) label.textContent = t('vmnic.adapter', 'Adapter {n}', { n: i + 1 });
    row
      .querySelector('[data-nic-remove]')
      ?.setAttribute('aria-label', t('vmnic.remove_aria', 'Remove adapter {n}', { n: i + 1 }));
  });
  const add = /** @type {HTMLButtonElement | null} */ (block.querySelector('[data-nic-add]'));
  if (add) {
    const full = block.querySelectorAll('[data-nic-row]').length + 1 >= MAX_NICS;
    add.disabled = full;
    add.title = full ? t('vmnic.max', 'A machine has 4 network adapters at most.') : '';
  }
}

/** The VLAN field of the adapter whose network changed follows what that network can carry. */
function followNetwork(scope, nets, id) {
  const vlan = /** @type {HTMLInputElement | null} */ (scope.querySelector('[data-nic-vlan]'));
  const note = scope.querySelector('[data-nic-note]');
  if (!vlan) return;
  const ok = vlanAllowed(nets, id);
  vlan.disabled = !ok;
  if (!ok) vlan.value = '';
  if (note) note.textContent = vlanNote(nets, id);
}

/** Wires Add, Remove and the network choices inside the dialog. */
export function bindNicList(modal, nets) {
  const block = /** @type {HTMLElement | null} */ (modal.querySelector('#vm-edit-nics'));
  if (!block || block.dataset.bound) return;
  block.dataset.bound = '1';
  const firstFields = /** @type {HTMLElement | null} */ (block.querySelector('.vmnic-fields'));
  modal.querySelector('#vm-edit-network')?.addEventListener('change', (e) => {
    if (firstFields) followNetwork(firstFields, nets, /** @type {HTMLSelectElement} */ (e.target).value);
  });
  block.addEventListener('change', (e) => {
    const sel = /** @type {HTMLElement} */ (e.target);
    if (!sel.matches('[data-nic-net]')) return;
    const row = /** @type {HTMLElement | null} */ (sel.closest('[data-nic-row]'));
    if (row) followNetwork(row, nets, /** @type {HTMLSelectElement} */ (sel).value);
  });
  block.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    const list = block.querySelector('.vmnic-list');
    if (target.closest('[data-nic-add]') && list) {
      const count = list.querySelectorAll('[data-nic-row]').length;
      if (count + 1 >= MAX_NICS) return;
      const used = new Set([...block.querySelectorAll('[id^="vm-nic-net-"]')].map((el) => el.id));
      let n = 1;
      while (used.has(`vm-nic-net-${n}`)) n += 1;
      list.insertAdjacentHTML('beforeend', String(nicRowHtml(n, { bridge: 'nat' }, nets)));
      renumber(block);
      /** @type {HTMLElement | null} */ (list.lastElementChild?.querySelector('[data-nic-net]') || null)?.focus();
      return;
    }
    const remove = target.closest('[data-nic-remove]');
    if (remove) {
      remove.closest('[data-nic-row]')?.remove();
      renumber(block);
      /** @type {HTMLElement | null} */ (block.querySelector('[data-nic-add]'))?.focus();
    }
  });
}

/** A VLAN field's number, or null when empty; text that is no number is sent as it is (the server refuses it in words). */
function vlanValue(scope) {
  const el = /** @type {HTMLInputElement | null} */ (scope.querySelector('[data-nic-vlan]'));
  const raw = (el?.value ?? '').trim();
  if (!el || el.disabled || raw === '') return null;
  const n = Number(raw);
  return Number.isInteger(n) ? n : raw;
}

const modelValue = (scope) =>
  /** @type {HTMLSelectElement | null} */ (scope.querySelector('[data-nic-model]'))?.value || 'virtio';

/** The `adapters` list for the save, or null when the dialog has no adapter block. */
export function nicPayload(modal) {
  const block = /** @type {HTMLElement | null} */ (modal.querySelector('#vm-edit-nics'));
  if (!block) return null;
  const firstNet = /** @type {HTMLSelectElement | null} */ (modal.querySelector('#vm-edit-network'));
  const firstFields = /** @type {HTMLElement} */ (block.querySelector('.vmnic-fields'));
  const out = [
    {
      bridge: firstNet?.value || 'nat',
      vlan: vlanValue(firstFields),
      model: modelValue(firstFields),
      mac: block.dataset.firstMac || '',
    },
  ];
  block.querySelectorAll('[data-nic-row]').forEach((row) => {
    const el = /** @type {HTMLElement} */ (row);
    const net = /** @type {HTMLSelectElement | null} */ (el.querySelector('[data-nic-net]'));
    out.push({ bridge: net?.value || 'nat', vlan: vlanValue(el), model: modelValue(el), mac: el.dataset.mac || '' });
  });
  return out;
}
