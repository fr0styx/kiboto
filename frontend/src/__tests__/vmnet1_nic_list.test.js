/** vmnet-1: a machine's network adapters in its settings: up to four, each with a network, an optional
 *  VLAN number and a type, read back into the save as `adapters` with each adapter's own address. */
import { describe, it, expect, beforeEach } from 'vitest';
import { adaptersOf, bindNicList, MAX_NICS, nicListHtml, nicPayload, vlanAllowed } from '../components/vm/nic-list.js';
import { bindEditExtra, editExtraHtml, editExtraPayload } from '../components/vm/edit-extra.js';
import { vmState } from '../components/vm/state.js';
import { changeWords } from '../components/vm/pending.js';

const NETS = [
  { id: 'nat', kind: 'nat' },
  { id: 'br0', kind: 'home', vlan: true },
  { id: 'virbr0', kind: 'other', vlan: false },
];

/** @param {string} sel */
const q = (sel) => /** @type {any} */ (document.querySelector(sel));

function mount(vm) {
  document.body.innerHTML = `<div id="m"><select id="vm-edit-network">${NETS.map(
    (n) => `<option value="${n.id}" ${n.id === (vm.bridge || 'nat') ? 'selected' : ''}>${n.id}</option>`
  ).join('')}</select>${String(nicListHtml(vm, NETS))}</div>`;
  const m = /** @type {HTMLElement} */ (document.getElementById('m'));
  bindNicList(m, NETS);
  return m;
}

describe('the adapters a machine has', () => {
  it('reads a machine made before as one adapter with its own network and address', () => {
    expect(adaptersOf({ bridge: 'br0', mac: '52:54:00:00:00:01' })).toEqual([
      { index: 0, bridge: 'br0', vlan: null, model: 'virtio', mac: '52:54:00:00:00:01' },
    ]);
    const fromServer = [
      { index: 0, bridge: 'nat' },
      { index: 1, bridge: 'br0', vlan: 4 },
    ];
    expect(adaptersOf({ adapters: fromServer })).toBe(fromServer);
    expect(adaptersOf({ more_nics: [{ bridge: 'br0' }] })[1]).toMatchObject({ index: 1, model: 'virtio' });
  });

  it('offers a VLAN number only on a bridge that can carry one', () => {
    expect(vlanAllowed(NETS, 'br0')).toBe(true);
    expect(vlanAllowed(NETS, 'virbr0')).toBe(false);
    expect(vlanAllowed(NETS, 'nat')).toBe(false);
    expect(vlanAllowed(NETS, 'br9')).toBe(true); // not in the list: the server decides at its start
  });
});

describe('the adapter list in the settings', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });

  it('draws the first adapter’s VLAN and type and each other adapter as a row', () => {
    mount({
      bridge: 'br0',
      mac: '52:54:00:00:00:01',
      adapters: [
        { index: 0, bridge: 'br0', vlan: 20, model: 'e1000', mac: '52:54:00:00:00:01' },
        { index: 1, bridge: 'virbr0', vlan: null, model: 'virtio', mac: '52:54:00:00:00:02', fell_back: true },
      ],
    });
    expect(q('#vm-nic-vlan-0').value).toBe('20');
    expect(q('#vm-nic-model-0').value).toBe('e1000');
    expect(document.querySelectorAll('[data-nic-row]').length).toBe(1);
    expect(q('#vm-nic-net-1').value).toBe('virbr0');
    expect(q('#vm-nic-vlan-1').disabled).toBe(true);
    expect(q('#vm-nic-vlan-1-note').textContent).toContain("can't carry a VLAN");
    expect(q('[data-nic-row]').textContent).toContain('on the private network');
    expect(q('[data-nic-remove]').getAttribute('aria-label')).toBe('Remove adapter 2');
  });

  it('adds adapters up to four, removes them, and numbers the rest again', () => {
    const m = mount({ bridge: 'nat', mac: '52:54:00:00:00:01' });
    const add = q('[data-nic-add]');
    for (let i = 0; i < 5; i += 1) add.click();
    expect(document.querySelectorAll('[data-nic-row]').length).toBe(MAX_NICS - 1);
    expect(add.disabled).toBe(true);
    expect(add.title).toContain('4 network adapters at most');
    /** @type {HTMLElement} */ (document.querySelectorAll('[data-nic-remove]')[0]).click();
    expect(document.querySelectorAll('[data-nic-row]').length).toBe(2);
    expect(add.disabled).toBe(false);
    const labels = [...document.querySelectorAll('[data-nic-label]')].map((l) => l.textContent);
    expect(labels).toEqual(['Adapter 2', 'Adapter 3']);
    add.click();
    const ids = [...document.querySelectorAll('[data-nic-net]')].map((el) => el.id);
    expect(new Set(ids).size).toBe(3); // a new row never takes an id still in use
    expect(nicPayload(m)).toHaveLength(4);
  });

  it('a VLAN field follows its network: off and emptied on the private network', () => {
    const m = mount({ bridge: 'br0', mac: '52:54:00:00:00:01', nic_vlan: 7 });
    const net = q('#vm-edit-network');
    net.value = 'nat';
    net.dispatchEvent(new Event('change'));
    expect(q('#vm-nic-vlan-0').disabled).toBe(true);
    expect(q('#vm-nic-vlan-0').value).toBe('');
    expect(q('#vm-nic-vlan-0-note').textContent).toContain('private network has no VLANs');
    net.value = 'br0';
    net.dispatchEvent(new Event('change'));
    expect(q('#vm-nic-vlan-0').disabled).toBe(false);
    q('[data-nic-add]').click();
    const row = q('#vm-nic-net-1');
    row.value = 'br0';
    row.dispatchEvent(new Event('change', { bubbles: true }));
    expect(q('#vm-nic-vlan-1').disabled).toBe(false);
    q('#vm-nic-vlan-1').value = '30';
    expect(nicPayload(m)[1]).toEqual({ bridge: 'br0', vlan: 30, model: 'virtio', mac: '' });
  });

  it('sends every adapter with the address it has, and a typed VLAN as the server should judge it', () => {
    const m = mount({
      bridge: 'br0',
      mac: '52:54:00:00:00:01',
      more_nics: [{ bridge: 'br0', vlan: 5, model: 'e1000', mac: '52:54:00:00:00:02' }],
    });
    expect(nicPayload(m)).toEqual([
      { bridge: 'br0', vlan: null, model: 'virtio', mac: '52:54:00:00:00:01' },
      { bridge: 'br0', vlan: 5, model: 'e1000', mac: '52:54:00:00:00:02' },
    ]);
    q('#vm-nic-vlan-0').value = '1.5';
    expect(nicPayload(m)[0].vlan).toBe('1.5');
    document.body.innerHTML = '<div id="x"></div>';
    expect(nicPayload(/** @type {HTMLElement} */ (document.getElementById('x')))).toBeNull();
  });
});

describe('in the machine’s settings dialog', () => {
  it('sits under the network choice and goes into the save', () => {
    vmState.networks = NETS;
    document.body.innerHTML = `<div id="m">${String(
      editExtraHtml({ bridge: 'br0', mac: '52:54:00:00:00:01', firmware: 'seabios' })
    )}</div>`;
    const m = /** @type {HTMLElement} */ (document.getElementById('m'));
    bindEditExtra(m);
    q('[data-nic-add]').click();
    const out = editExtraPayload(m);
    expect(out.bridge).toBe('br0');
    expect(out.adapters.map((a) => a.bridge)).toEqual(['br0', 'nat']);
    vmState.networks = [];
  });

  it('says an adapter change waits for a restart in the network’s words', () => {
    expect(changeWords({ key: 'more_nics', was: null, now: [{}] })).toBe('the network changed');
    expect(changeWords({ key: 'nic_vlan', was: null, now: 3 })).toBe('the network changed');
  });
});
