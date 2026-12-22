/** vmnet-2: the router and firewall one-click: OPNsense from the catalog or pfSense from the
 *  person's own disc, a home side (LAN) and an internet side (WAN, a bridge or a network card of
 *  its own), the warning that the home's internet goes down with this Kiboto, and the create request. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import {
  PFSENSE_PAGE,
  loadNetCards,
  routerAdapters,
  routerCards,
  routerDefaults,
  routerDetailsHtml,
  routerProblem,
  sideWords,
} from '../components/vm/create-router.js';
import { createPayload } from '../components/vm/create-choices.js';
import { choiceForEntry } from '../components/vm/create-picker.js';
import { openVmCreateWizard } from '../components/vm/create-wizard.js';
import { api } from '../api.js';
import { vmState } from '../components/vm/state.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true) },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const NETS = [
  { id: 'nat', kind: 'nat' },
  { id: 'br0', kind: 'home', vlan: true },
  { id: 'br1', kind: 'other', vlan: false },
];
const OPN = {
  id: 'opnsense',
  name: 'OPNsense 26.7',
  category: 'appliance',
  downloaded: false,
  size_formatted: '500 MB',
  recommended_specs: { min_vcpus: 2, min_ram_gb: 4, min_disk_gb: 20 },
};
const PCI = {
  groups: [
    {
      devices: [
        { slot: '0000:03:00.0', kind: 'network', vendor: 'Intel', name: 'I226-V', why: '', used_by: '' },
        { slot: '0000:04:00.0', kind: 'network', vendor: 'Intel', name: 'host port', why: 'network', used_by: '' },
        { slot: '0000:05:00.0', kind: 'network', vendor: 'Intel', name: 'taken', why: '', used_by: 'Other' },
        { slot: '0000:06:00.0', kind: 'graphics', vendor: 'AMD', name: 'GPU', why: '', used_by: '' },
      ],
    },
  ],
};

const flush = async (n = 8) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const wiz = () => /** @type {HTMLElement} */ (document.getElementById('modal-vm-wizard'));
const $ = (sel) => /** @type {any} */ (wiz().querySelector(sel));

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
  vmState.list = [];
  vmState.networks = NETS;
  vmState.telemetry = {
    cpu_capacity: { host_threads: 8 },
    memory_budget: { safe_slider_max_gb: 12, safe_headroom_gb: 8 },
  };
  vmState.reload = vi.fn();
  api.get.mockImplementation(async (url) => {
    if (url === '/api/vms/catalog') return [OPN];
    if (url === '/api/vms/isos') return [{ name: 'netgate-installer-amd64.iso', path: '/isos/pf.iso' }];
    if (url === '/api/vms/devices/pci') return PCI;
    if (url === '/api/jobs') return { active: [], history: [] };
    return [];
  });
  api.post.mockImplementation(async (url) => {
    if (url.startsWith('/api/vms/catalog/')) return { status: 'already_present', path: '/isos/OPNsense.iso' };
    if (url === '/api/vms') return { id: 'vm-new' };
    return {};
  });
});

describe('the router’s answers', () => {
  it('starts with OPNsense when the catalog has it, LAN on the home network and WAN on another bridge', () => {
    expect(routerDefaults(NETS, [OPN])).toEqual({
      system: 'opnsense',
      lan: 'br0',
      lanVlan: '',
      wan: 'br1',
      wanVlan: '',
    });
    expect(routerDefaults(NETS, []).system).toBe('pfsense'); // an older catalog has no OPNsense
    expect(choiceForEntry(OPN)).toBe('router');
  });

  it('makes LAN the first adapter and WAN the second, or a network card of its own', () => {
    const r = { system: 'opnsense', lan: 'br0', lanVlan: '', wan: 'br0', wanVlan: '20' };
    expect(routerAdapters(r)).toEqual([
      { bridge: 'br0', vlan: null, model: 'virtio' },
      { bridge: 'br0', vlan: 20, model: 'virtio' },
    ]);
    expect(routerCards(r)).toEqual([]);
    const card = { ...r, wan: 'card:0000:03:00.0' };
    expect(routerAdapters(card)).toEqual([{ bridge: 'br0', vlan: null, model: 'virtio' }]);
    expect(routerCards(card)).toEqual([{ slot: '0000:03:00.0' }]);
  });

  it('says in words what is missing or wrong', () => {
    const ok = { system: 'opnsense', lan: 'br0', lanVlan: '', wan: 'br1', wanVlan: '' };
    expect(routerProblem(ok)).toBe('');
    expect(routerProblem({ ...ok, system: 'pfsense' })).toBe('Download the pfSense installer and choose it here.');
    expect(routerProblem({ ...ok, system: 'pfsense' }, '/isos/pf.iso')).toBe('');
    expect(routerProblem({ ...ok, lan: 'nat' })).toMatch(/LAN side/);
    expect(routerProblem({ ...ok, wan: '' })).toMatch(/WAN side/);
    expect(routerProblem({ ...ok, wanVlan: '5000' })).toBe('A VLAN number is between 1 and 4094.');
    expect(routerProblem({ ...ok, wanVlan: '2.5' })).toBe('A VLAN number is between 1 and 4094.');
    expect(routerProblem({ ...ok, wan: 'br0' })).toMatch(/different networks/);
    expect(routerProblem({ ...ok, wan: 'br0', wanVlan: '7' })).toBe('');
  });

  it('offers only the network cards a machine may have', async () => {
    expect(await loadNetCards()).toEqual([{ slot: '0000:03:00.0', name: 'Intel I226-V' }]);
    api.get.mockRejectedValueOnce(new Error('old server'));
    expect(await loadNetCards()).toEqual([]);
  });

  it('names each side for the review', () => {
    expect(sideWords(NETS, 'br0', '20')).toMatch(/· VLAN 20$/);
    expect(sideWords(NETS, 'card:0000:03:00.0', '', [{ slot: '0000:03:00.0', name: 'Intel I226-V' }])).toBe(
      'A network card of its own: Intel I226-V'
    );
  });
});

describe('the router’s details', () => {
  const state = (router) => ({ router, isoPath: '', data: { catalog: [OPN], isos: [], netCards: [] } });
  const opts = () => '';

  it('warns that the home’s internet goes down with this Kiboto', () => {
    const out = String(routerDetailsHtml(state(routerDefaults(NETS, [OPN])), NETS, opts));
    expect(out).toContain('When this Kiboto restarts or is off, your home’s internet goes down.');
    expect(out).toContain('role="note"');
  });

  it('guides pfSense to Netgate’s page and downloads nothing', () => {
    const out = String(routerDetailsHtml(state({ ...routerDefaults(NETS, [OPN]), system: 'pfsense' }), NETS, opts));
    expect(out).toContain(`href="${PFSENSE_PAGE}"`);
    expect(out).toContain('rel="noopener noreferrer"');
    expect(out).toContain('id="vmx-wiz-iso"');
  });
});

describe('making a router in the wizard', () => {
  it('sends the router preset with LAN and WAN, a VLAN on the WAN, and starts it with this Kiboto', async () => {
    openVmCreateWizard();
    await flush();
    $('.vmcr-sys[data-choice="router"]').click();
    await flush();
    expect(wiz().textContent).toContain('When this Kiboto restarts or is off');
    $('[data-wiz="next"]').click();
    await flush();
    expect($('#vmrt-lan').value).toBe('br0');
    $('#vmrt-wan').value = 'br0';
    $('#vmrt-wan-vlan').value = '20';
    $('[data-wiz="next"]').click();
    await flush();
    expect(wiz().querySelector('input[name="vmx-net"]')).toBeNull(); // LAN and WAN were chosen already
    expect($('#vmx-wiz-auto').checked).toBe(true);
    $('[data-wiz="next"]').click();
    await flush();
    expect(wiz().textContent).toContain('Put it first in the start order');
    $('[data-wiz="create"]').click();
    await flush(20);
    const sent = api.post.mock.calls.find((c) => c[0] === '/api/vms')?.[1];
    expect(sent).toMatchObject({
      preset: 'router',
      bridge: 'br0',
      os_family: 'bsd',
      autostart: true,
      iso_path: '/isos/OPNsense.iso',
      catalog_id: 'opnsense',
      pci_passthrough: [],
      adapters: [
        { bridge: 'br0', vlan: null, model: 'virtio' },
        { bridge: 'br0', vlan: 20, model: 'virtio' },
      ],
    });
  });

  it('gives a network card of its own as the WAN', () => {
    const s = {
      choice: 'router',
      hw: { os_family: 'bsd', vcpus: 2, ram_gb: 4, disk_size_gb: 20, firmware: 'seabios', video_adapter: 'vga' },
      router: { system: 'opnsense', lan: 'br0', lanVlan: '', wan: 'card:0000:03:00.0', wanVlan: '' },
      network: 'nat',
      shares: [],
      usb: [],
      name: 'Wall',
      isoPath: '/isos/OPNsense.iso',
    };
    const body = createPayload(s);
    expect(body.adapters).toEqual([{ bridge: 'br0', vlan: null, model: 'virtio' }]);
    expect(body.pci_passthrough).toEqual([{ slot: '0000:03:00.0' }]);
    expect(body.bridge).toBe('br0');
  });
});
