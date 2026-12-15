/** VM trial on the test machine (vmfixe): an account that may only look sees no refused button in the
 *  header panels, the ISO library lists disk images too, a machine without a disc says it starts from
 *  its disk, USB buttons say what they did, and the phone's tab row is cued. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { initVmManager, loadVmDashboard } from '../components/vm-manager.js';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { backupsHtml } from '../components/vm/backups.js';
import { openAllBackups } from '../components/vm/backups-all.js';
import { openIsoManagerModal } from '../components/vm/iso-manager.js';
import { pageHtml } from '../components/vm/devices-page.js';
import { bootFrom, bootWords } from '../components/vm/words.js';
import { closeMachinePage, cueTabs, openMachinePage } from '../components/vm/page.js';
import { mountDevices, usbDoneWords } from '../components/vm/page-sections.js';
import { mayChangeHost } from '../components/vm/rights.js';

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

const ADMIN = { scopes: ['*'] };
const LOOKER = { scopes: ['vms:read'] };
const KEEPER = { scopes: ['vms:read', 'vms:manage'] };
const BACKUPS = [{ id: 'b1', vm_id: 'vm-a', vm_name: 'Office PC 2', created_at_iso: '2026-12-09', vm_exists: true }];
const IMAGES = [
  { name: 'debian.iso', path: '/isos/debian.iso', size_formatted: '0.6 GB' },
  {
    name: 'Office PC 2-disk0.qcow2',
    path: '/isos/exports/Office PC 2-disk0.qcow2',
    size_formatted: '3 GB',
    disk_image: true,
  },
  { name: 'Office PC 2.ova', path: '/isos/exports/Office PC 2.ova', size_formatted: '3 GB', disk_image: true },
];
const flush = async (n = 6) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const as = (user) => {
  /** @type {any} */ (globalThis).kibotoUser = user;
};

beforeEach(() => {
  vi.clearAllMocks();
  for (const m of [api.get, api.post, api.put, api.delete]) m.mockReset();
  api.get.mockImplementation(async (url) => {
    if (url === '/api/vms/backups') return BACKUPS;
    if (url === '/api/vms/isos?with_disks=true') return IMAGES;
    if (url === '/api/vms/telemetry')
      return { iso_dir: '/isos', memory_budget: { safe_headroom_gb: 0 }, cpu_capacity: { host_threads: 4 } };
    return [];
  });
  document.body.innerHTML =
    '<div id="vm-desktop-icon"></div><div class="vmdi" id="vm-discs" hidden></div><div class="vmba" id="vm-backups" hidden></div>';
  vmState.isos = [];
  vmState.diskImages = [];
  as(ADMIN);
});
afterEach(() => {
  as(undefined);
});

describe('header panels for an account that may only look (3)', () => {
  it('Backups of all machines lists them without Restore, Back up now or Delete', async () => {
    as(LOOKER);
    vmState.list = [{ id: 'vm-a', name: 'Office PC 2', state: 'stopped' }];
    const page = await openAllBackups();
    expect(page.textContent).toContain('Office PC 2');
    expect(page.querySelector('[data-ba="restore"], [data-ba="now"], [data-ba="times"], .vmx-menu-wrap')).toBeNull();
    as(KEEPER);
    const again = await openAllBackups();
    expect(again.querySelectorAll('[data-ba="restore"]').length).toBe(1);
    expect(again.querySelector('[data-ba="now"]')).not.toBeNull();
    expect(String(backupsHtml(BACKUPS, true, false))).not.toContain('data-bk-act');
    vmState.list = [];
  });

  it('Disc images offers no upload, download, New machine or Delete', async () => {
    as(LOOKER);
    await openIsoManagerModal('local');
    await flush();
    const lib = $('#vm-discs');
    expect(lib.querySelector('[data-di="upload"], [data-di="drop"], [data-di="new"], [data-di="get"]')).toBeNull();
    expect(lib.querySelector('.vmdi-more')).toBeNull();
    expect(lib.textContent).toContain('debian.iso');
  });

  it('the IOMMU switch and the kept cards need the right to change the host', () => {
    const page = {
      managed: true,
      iommu: true,
      cpu: 'intel',
      checklist: [{ id: 'flags', state: 'todo' }],
      groups: [{ id: 1, devices: [{ slot: '0000:03:00.0', kind: 'network', vendor: 'Intel' }] }],
      names: true,
    };
    expect(String(pageHtml(page))).toContain('data-iommu="on"');
    expect(String(pageHtml(page))).toContain('data-keep=');
    as(KEEPER); // looks after machines, but may not change the host (system:config)
    expect(mayChangeHost()).toBe(false);
    expect(String(pageHtml(page))).not.toContain('data-iommu');
    expect(String(pageHtml(page))).not.toContain('data-keep=');
  });

  it('the room for a new machine is said only to who may make one', async () => {
    as(LOOKER);
    initVmManager();
    await loadVmDashboard();
    expect($('#vm-room').textContent).toBe('');
    window._vmManagerInitialized = false;
    document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
    as(ADMIN);
    initVmManager();
    await loadVmDashboard();
    expect($('#vm-room').textContent).toBe('No memory is free for another machine right now.');
  });
});

describe('Disc images: disk images too (5)', () => {
  it('lists exports and other disk images, marked, each with a way to start a machine', async () => {
    await openIsoManagerModal('local');
    await flush();
    expect(api.get).toHaveBeenCalledWith('/api/vms/isos?with_disks=true');
    const rows = [...$('#vm-discs').querySelectorAll('.is-local [data-disc]')].map(
      (r) => r.querySelector('.vmdi-name').textContent
    );
    expect(rows).toEqual(['debian.iso', 'Office PC 2-disk0.qcow2', 'Office PC 2.ova']);
    expect($('#vm-discs').textContent).toContain('Machine copy');
    expect($('#vm-discs').querySelectorAll('.is-local [data-di="new"]')).toHaveLength(3);
    // the installer lists elsewhere keep only the discs; the ready-made disks leave out the OVA
    expect(vmState.isos.map((i) => i.name)).toEqual(['debian.iso']);
    expect(vmState.diskImages.map((i) => i.name)).toEqual(['Office PC 2-disk0.qcow2']);
  });

  it('falls back to the discs when the server does not know the list', async () => {
    api.get.mockImplementation(async (url) => {
      if (url === '/api/vms/isos?with_disks=true') throw new Error('old server');
      if (url === '/api/vms/isos') return [IMAGES[0]];
      return [];
    });
    await openIsoManagerModal('local');
    await flush();
    expect($('#vm-discs .is-local').textContent).toContain('debian.iso');
  });
});

describe('smaller trial findings (5)', () => {
  it('a machine set to the installer with no disc in it starts from its disk', () => {
    expect(bootFrom({ boot_order: 'iso' })).toBe('iso'); // the light list may not carry iso_path
    expect(bootFrom({ boot_order: 'iso', iso_path: null })).toBe('disk');
    expect(bootFrom({ boot: { order: 'iso', iso_attached: false } })).toBe('disk');
    expect(bootFrom({ boot: { order: 'iso', iso_attached: true } })).toBe('iso');
    expect(bootWords({ boot_order: 'iso', iso_path: '' })).toBe('Boots from: Its disk');
  });

  it("a USB row's button says what it did", async () => {
    expect(usbDoneWords('detach', 'Zigbee stick', 'HA')).toBe('Zigbee stick was detached from HA.');
    expect(usbDoneWords('rematch', 'Zigbee stick', 'HA')).toBe('HA now uses the Zigbee stick plugged in now.');
    const root = document.createElement('div');
    document.body.append(root);
    const row = {
      key: 'k1',
      label: 'Zigbee stick',
      plugged: true,
      attached: false,
      vendor_id: '10c4',
      product_id: 'ea60',
    };
    api.get.mockImplementation(async () => ({ running: true, devices: [row] }));
    api.post.mockResolvedValue({ running: true, devices: [{ ...row, attached: true }] });
    await mountDevices(root, { id: 'vm-a', name: 'HA' }, true);
    /** @type {HTMLElement} */ (root.querySelector('[data-usb-act="attach"]')).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-a/usb/attach', { key: 'k1' });
    expect(showToast).toHaveBeenCalledWith('Zigbee stick is attached to HA.', 'success');
  });

  it("the phone's tab row is watched for the sideways cue", async () => {
    vmState.list = [{ id: 'vm-a', name: 'Office PC 2', state: 'stopped' }];
    document.body.innerHTML = '<div id="vm-page" hidden></div>';
    await openMachinePage('vm-a', 'devices');
    await flush(10);
    expect($('.vmpg-tabs').dataset.sideWatch).toBe('1');
    expect(await cueTabs(document.createElement('div'))).toBeUndefined(); // nothing to watch
    closeMachinePage();
  });
});
