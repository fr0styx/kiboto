/** A new machine as its board (VMCreate): it fills the VM window, its first screen is the system
 *  picker (where it comes from, the catalog's systems with filters and a search, what the chosen one
 *  is and what Kiboto will do) and the Express setup makes and starts a catalog system in one click. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { openVmCreateWizard } from '../components/vm/create-wizard.js';
import { expressChecks, expressOk, filterTiles, systemTiles } from '../components/vm/create-picker.js';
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

const CATALOG = [
  {
    id: 'debian-13',
    name: 'Debian 13',
    version: '13.2',
    description: 'Small and steady',
    category: 'linux',
    downloaded: false,
    size_formatted: '650 MB',
    recommended_specs: { min_vcpus: 2, min_ram_gb: 2, min_disk_gb: 32 },
  },
  {
    id: 'haos',
    name: 'Home Assistant OS 16.3',
    distribution: 'Home Assistant',
    version: '16.3',
    description: 'Smart-home hub',
    category: 'appliance',
    network: 'home',
    downloaded: true,
  },
  { id: 'openwrt', name: 'OpenWrt', category: 'appliance' },
  { id: 'deb-cloud', name: 'Debian 13 cloud', kind: 'cloud' },
  { id: 'virtio-win', name: 'VirtIO drivers', category: 'drivers' },
];

const flush = async (n = 8) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const wiz = () => /** @type {HTMLElement} */ (document.getElementById('modal-vm-wizard'));
const $ = (sel) => /** @type {HTMLElement} */ (wiz().querySelector(sel));

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
  vmState.list = [{ id: 'v1', name: 'web' }];
  vmState.networks = [{ id: 'nat' }, { id: 'br0', kind: 'home' }];
  vmState.telemetry = {
    cpu_capacity: { host_threads: 8 },
    memory_budget: { safe_slider_max_gb: 12, safe_headroom_gb: 8 },
  };
  vmState.reload = vi.fn();
  api.get.mockImplementation(async (url) => {
    if (url === '/api/vms/catalog') return CATALOG;
    if (url === '/api/vms/isos') return [{ name: 'a.iso', path: '/isos/a.iso' }];
    if (url === '/api/jobs') return { active: [], history: [] };
    return [];
  });
  api.post.mockImplementation(async (url) => {
    if (url.startsWith('/api/vms/catalog/')) return { status: 'already_present', path: '/isos/haos.qcow2' };
    if (url === '/api/vms') return { id: 'vm-new' };
    return {};
  });
});

describe('the systems of the picker', () => {
  it('lists every catalog system but the driver disc, adds Windows 11, and sorts them onto the shelves', () => {
    const tiles = systemTiles(CATALOG);
    expect(tiles.map((x) => `${x.choice}:${x.group}`)).toEqual([
      'download:server',
      'haos:home',
      'download:network',
      'cloud:server',
      'windows:desktop',
      'windows:desktop', // the Gaming PC: Windows with a graphics card (vm_gpu)
      'router:network',
      'android:desktop',
    ]);
    expect(tiles[0].version).toBe('13.2');
    expect(tiles[1].version).toBe(''); // the name says it already
    expect(filterTiles(tiles, 'home').map((x) => x.name)).toEqual(['Home Assistant OS 16.3']);
    expect(filterTiles(tiles, 'network').map((x) => x.name)).toEqual(['OpenWrt', 'Router and firewall']);
    expect(filterTiles(tiles, 'all', 'steady').map((x) => x.name)).toEqual(['Debian 13']);
    // another name finds it too, and the shelf's own name
    const omarchy = {
      id: 'omarchy',
      name: 'Omarchy 4.6.1',
      section: 'desktop',
      aliases: ['omarchy', 'dhh', 'hyprland'],
    };
    const more = systemTiles([...CATALOG, omarchy]);
    expect(filterTiles(more, 'all', 'Hyprland').map((x) => x.name)).toEqual(['Omarchy 4.6.1']);
    expect(filterTiles(more, 'desktop', 'dhh').map((x) => x.name)).toEqual(['Omarchy 4.6.1']);
    expect(filterTiles(more, 'server', 'dhh')).toEqual([]);
    expect(filterTiles(more, 'all', 'home automation').map((x) => x.name)).toEqual(['Home Assistant OS 16.3']);
    expect(systemTiles([{ id: 'w', name: 'Windows 11', category: 'windows' }])).toHaveLength(4);
    expect(systemTiles(null).map((x) => x.key)).toEqual(['windows:', 'windows:gaming', 'router:', 'android:']);
  });

  it('offers Express only for a system that needs no more answers, and checks memory and the download', () => {
    expect(expressOk({ choice: 'haos', entry: CATALOG[1] })).toBe(true);
    expect(expressOk({ choice: 'cloud', entry: CATALOG[3] })).toBe(false); // a user and a key first
    expect(expressOk({ choice: 'windows', entry: null })).toBe(false);
    const s = { entry: CATALOG[0], hw: { ram_gb: 4 } };
    expect(expressChecks(s, vmState.telemetry)).toEqual([
      { tone: 'ok', text: 'Enough memory: 4 of 8 GB free' },
      { tone: '', text: 'Downloads 650 MB first, then starts' },
    ]);
    expect(expressChecks({ entry: CATALOG[1], hw: { ram_gb: 12 } }, vmState.telemetry)).toEqual([
      { tone: 'warn', text: 'Needs 12 GB of memory, 8 GB is free' },
      { tone: 'ok', text: 'Already on this Kiboto' },
    ]);
    expect(expressChecks({ hw: { ram_gb: 2 } }, {})).toEqual([]);
  });
});

describe('the new machine screen (VMCreate)', () => {
  it('fills the open VM window instead of a dialog over the page', async () => {
    document.body.innerHTML = '<div id="vm-manager-window" class="os-window"></div>';
    openVmCreateWizard();
    await flush();
    expect(wiz().parentElement.id).toBe('vm-manager-window');
    expect(wiz().classList.contains('is-page')).toBe(true);
    expect(wiz().querySelector('.smart-modal-title').textContent).toBe('New machine');
    expect([...wiz().querySelectorAll('[data-wiz-step]')].map((li) => li.textContent.trim())).toEqual([
      '1 Choose a system',
      '2 Check and create',
    ]);
    expect($('[data-wiz-step="1"]').getAttribute('aria-current')).toBe('step');
  });

  it('filters and searches the systems without losing the search box', async () => {
    openVmCreateWizard();
    await flush();
    expect([...wiz().querySelectorAll('[data-filter]')].map((b) => b.textContent)).toEqual([
      'All',
      'Desktop',
      'Server',
      'Network and firewall',
      'Home automation',
    ]); // only the shelves something stands on
    $('[data-filter="network"]').click();
    expect([...wiz().querySelectorAll('.vmcr-sys')].map((b) => b.dataset.entry)).toEqual(['openwrt', '']);
    expect($('[data-filter="network"]').getAttribute('aria-pressed')).toBe('true');
    const box = /** @type {HTMLInputElement} */ ($('#vmcr-search'));
    box.focus();
    box.value = 'open';
    box.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() =>
      expect([...wiz().querySelectorAll('.vmcr-sys')].map((b) => b.dataset.entry)).toEqual(['openwrt'])
    );
    expect(document.activeElement).toBe(box);
    box.value = 'nothing';
    box.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => expect($('.vmcr-grid').textContent).toContain('No system matches.'));
  });

  it('shows what the chosen system is, what Kiboto will do and the Express setup', async () => {
    openVmCreateWizard();
    await flush();
    $('.vmcr-sys[data-entry="haos"]').click();
    expect($('.vmcr-sys[data-entry="haos"]').getAttribute('aria-pressed')).toBe('true');
    expect($('.vmcr-about h3').textContent).toBe('About Home Assistant OS 16.3');
    expect([...wiz().querySelectorAll('.vmcr-will li')].map((li) => li.textContent)).toEqual([
      'Make the machine and its 32 GB disk',
      'Start it',
    ]);
    const chips = [...wiz().querySelectorAll('.vmcr-chips .vmcr-chip')].map((c) => c.textContent);
    expect(chips).toEqual(['Home Assistant', '2 CPU', '4 GB memory', '32 GB disk', 'On your home network (br0)']);
    expect($('.vmcr-checks').textContent).toContain('Enough memory: 4 of 8 GB free');
    expect($('.vmx-dlg-foot > [data-wiz="express"]').hidden).toBe(false);
    expect($('.vmx-dlg-foot > [data-wiz="next"]').textContent).toBe('Customize first');
    // a chip opens Customize on the details
    $('.vmcr-chips .vmcr-chip').click();
    expect(wiz().dataset.step).toBe('2');
    expect($('[data-wiz-step="2"]').getAttribute('aria-current')).toBe('step');
  });

  it('Create and start makes the chosen catalog system and starts it in one click', async () => {
    openVmCreateWizard();
    await flush();
    $('.vmcr-sys[data-entry="haos"]').click();
    $('.vmx-dlg-foot > [data-wiz="express"]').click();
    await flush(12);
    const body = api.post.mock.calls.find((c) => c[0] === '/api/vms')[1];
    expect(body).toMatchObject({ name: 'Home Assistant', disk_image_path: '/isos/haos.qcow2', bridge: 'br0' });
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-new/action', { action: 'start' });
    expect(wiz()).toBeNull();
    expect(vmState.reload).toHaveBeenCalled();
  });

  it('says why Express could not make it and keeps the screen with its buttons', async () => {
    api.post.mockImplementation(async (url) => {
      if (url.startsWith('/api/vms/catalog/')) return { status: 'already_present', path: '/isos/debian.iso' };
      throw Object.assign(new Error('Not enough memory'), { body: { detail: 'Not enough memory' } });
    });
    openVmCreateWizard();
    await flush();
    $('.vmcr-sys[data-entry="debian-13"]').click();
    $('.vmx-dlg-foot > [data-wiz="express"]').click();
    await flush(12);
    expect($('.vmx-wiz-problem').textContent).toContain('Not enough memory');
    expect(/** @type {HTMLButtonElement} */ ($('.vmx-dlg-foot > [data-wiz="express"]')).disabled).toBe(false);
  });

  it('checks the details before Express makes it (a name already in use)', async () => {
    openVmCreateWizard();
    await flush();
    $('.vmcr-sys[data-entry="debian-13"]').click();
    vmState.list = [{ id: 'v1', name: $('.vmcr-chips .vmcr-chip').textContent }]; // made elsewhere meanwhile
    $('.vmx-dlg-foot > [data-wiz="express"]').click();
    await flush();
    expect($('.vmx-wiz-problem').textContent).toBe('A machine with this name exists already.');
    expect(api.post).not.toHaveBeenCalled();
  });

  it('a system that needs answers (Windows, a cloud image) goes on with Customize first only', async () => {
    openVmCreateWizard();
    await flush();
    $('.vmcr-sys[data-choice="windows"]').click();
    expect($('.vmcr-sys[data-choice="windows"]').getAttribute('aria-pressed')).toBe('true');
    expect($('.vmx-dlg-foot > [data-wiz="express"]').hidden).toBe(true);
    expect($('.vmcr-express').textContent).toContain('needs a few answers first');
    $('.vmx-dlg-foot > [data-wiz="next"]').click();
    expect(wiz().dataset.step).toBe('2');
    expect(wiz().querySelector('#vmx-wiz-iso')).not.toBeNull();
  });

  it('Android brings its own disc: plain steps, the limits, and the preset with a tablet pointer', async () => {
    api.get.mockImplementation(async (url) => {
      if (url === '/api/vms/catalog') return CATALOG;
      if (url === '/api/vms/isos')
        return [
          { name: 'a.iso', path: '/isos/a.iso' },
          { name: 'Bliss-v16.9.7-x86_64.iso', path: '/isos/bliss.iso' },
        ];
      if (url === '/api/jobs') return { active: [], history: [] };
      return [];
    });
    openVmCreateWizard();
    await flush();
    $('.vmcr-sys[data-choice="android"]').click();
    expect($('.vmcr-sys[data-choice="android"]').getAttribute('aria-pressed')).toBe('true');
    expect($('.vmcr-about h3').textContent).toBe('About Android');
    expect($('.vmcr-about').textContent).toContain('Kiboto bundles and downloads none');
    expect([...wiz().querySelectorAll('.vmcr-will li')].map((li) => li.textContent)).toEqual([
      'Make the machine and its 32 GB disk',
      'Add a tablet pointer, so the mouse lands where you point',
      'Start it',
    ]);
    expect($('.vmx-dlg-foot > [data-wiz="express"]').hidden).toBe(true); // the disc is chosen first
    $('.vmx-dlg-foot > [data-wiz="next"]').click();
    expect(wiz().dataset.step).toBe('2');
    expect(/** @type {HTMLSelectElement} */ ($('#vmx-wiz-iso')).value).toBe('/isos/bliss.iso'); // found by name
    expect(wiz().textContent).toContain('Google Play services are not guaranteed');
    /** @type {HTMLSelectElement} */ ($('#vmx-wiz-iso')).value = '';
    $('.vmx-dlg-foot > [data-wiz="next"]').click();
    expect($('.vmx-wiz-problem').textContent).toBe('Save an Android disc into Disc images and choose it here.');
    /** @type {HTMLSelectElement} */ ($('#vmx-wiz-iso')).value = '/isos/bliss.iso';
    $('.vmx-dlg-foot > [data-wiz="next"]').click(); // the size
    $('.vmx-dlg-foot > [data-wiz="next"]').click(); // the review
    $('.vmx-dlg-foot > [data-wiz="create"]').click();
    await flush(12);
    const body = api.post.mock.calls.find((c) => c[0] === '/api/vms')[1];
    expect(body).toMatchObject({
      name: 'Android',
      preset: 'android',
      iso_path: '/isos/bliss.iso',
      boot_order: 'iso',
      firmware: 'uefi',
      secure_boot: false,
      disk_bus: 'sata',
      video_adapter: 'virtio-gpu',
      vcpus: 2,
      ram_gb: 4,
      disk_size_gb: 32,
      bridge: 'nat',
    });
    expect(api.post.mock.calls.some((c) => String(c[0]).startsWith('/api/vms/catalog/'))).toBe(false); // nothing downloaded
  });

  it('an own disc image, an import or an empty machine go straight to their questions', async () => {
    openVmCreateWizard();
    await flush();
    expect($('.vmcr-door[data-door="own"]').textContent).toContain('1 in Disc images');
    $('.vmcr-empty').click();
    expect(wiz().dataset.step).toBe('2');
    expect($('.vmcr-express')).toBeNull(); // the Express setup is the first screen's
  });
});
