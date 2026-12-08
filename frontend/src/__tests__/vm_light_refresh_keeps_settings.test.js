/** VM R1: the ten-second light list (/api/vms?light=1) carries only state, address, network and
 *  numbers. It replaced the list, so the cards lost their description and size, and Settings opened
 *  from such a record saved the machine's devices, shares and extra disks away. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';
import { initVmManager, loadVmDashboard, openVmEditModal, refreshLight } from '../components/vm-manager.js';
import { mergeLight, vmState } from '../components/vm/state.js';
import { openVmDetails } from '../components/vm/details.js';
import { showToast } from '../toast.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true) },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));

const USB = [{ key: 'usb-1234:5678', vendor_id: '1234', product_id: '5678', description: 'Game Pad' }];
const PCI = [{ address: '0000:03:00.0' }];
const SHARES = [{ host_path: '/mnt/storage/media', mount_tag: 'media', driver: 'virtiofs', read_only: false }];
const DISKS = [{ name: 'data', size_gb: 50, bus: 'virtio', path: '/mnt/vms/v1/data.qcow2', format: 'qcow2' }];

/** A machine as GET /api/vms and /api/vms/{id} give it (vm_view.full). */
const fullVm = () => ({
  id: 'v1',
  name: 'web',
  state: 'stopped',
  description: 'The house wiki',
  disk_size_gb: 40,
  vcpus: 2,
  ram_gb: 4,
  firmware: 'uefi',
  machine: 'q35',
  usb_passthrough: USB.map((d) => ({ ...d })),
  pci_passthrough: PCI.map((d) => ({ ...d })),
  host_shares: SHARES.map((d) => ({ ...d })),
  secondary_disks: DISKS.map((d) => ({ ...d })),
  boot: { order: 'disk', firmware: 'uefi', secure_boot: false, tpm: 'off', machine: 'q35' },
  autostart: { on: false, order: 0, delay_s: 0 },
  held: '',
});
/** The same machine as the light list gives it (vm_view.light: _LIGHT_KEYS plus ip, network, stats). */
const lightVm = (state = 'stopped') => ({
  id: 'v1',
  name: 'web',
  state,
  os_family: 'linux',
  ip: null,
  ip_address: '',
  network: { mode: 'nat' },
  stats: null,
  held: '',
});

function answer(routes) {
  api.get.mockImplementation(async (url) => {
    for (const [match, reply] of routes) if (url === match) return typeof reply === 'function' ? reply() : reply;
    if (url === '/api/vms/telemetry') return { memory_budget: {}, cpu_capacity: { host_threads: 8 } };
    if (url.startsWith('/api/vms/isos')) return [];
    return [];
  });
}

describe('the light refresh keeps the full records (VM R1)', () => {
  beforeEach(() => {
    for (const m of [api.get, api.post, api.put, api.delete]) m.mockReset().mockResolvedValue([]);
    vi.mocked(showToast).mockReset();
    document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
    window._vmManagerInitialized = false;
    vmState.list = [];
    vmState.telemetry = { memory_budget: {}, cpu_capacity: { host_threads: 8 } };
  });

  it('mergeLight lays the light fields over the kept records, adds new machines and drops gone ones', () => {
    const kept = [fullVm(), { ...fullVm(), id: 'gone', name: 'old' }];
    const { list, fresh } = mergeLight(kept, [
      { ...lightVm('running'), ip: '192.0.2.5' },
      { id: 'v2', name: 'new', state: 'stopped' },
    ]);
    expect(list.map((v) => v.id)).toEqual(['v1', 'v2']);
    expect(list[0]).toMatchObject({ state: 'running', ip: '192.0.2.5', description: 'The house wiki' });
    expect(list[0].usb_passthrough).toEqual(USB);
    expect(list[0].secondary_disks).toEqual(DISKS);
    // the new machine and the one whose state changed are read in full
    expect(fresh).toEqual(['v1', 'v2']);
    expect(mergeLight(list, [lightVm('running'), { id: 'v2', name: 'new', state: 'stopped' }]).fresh).toEqual([]);
  });

  it('a light field the server leaves out is dropped, the full fields stay', () => {
    const kept = [{ ...fullVm(), state: 'shutting_down', turn_off_offered: true }];
    const { list } = mergeLight(kept, [lightVm('stopped')]);
    expect('turn_off_offered' in list[0]).toBe(false);
    expect(list[0].description).toBe('The house wiki');
  });

  it('after a light refresh the card still has its description and size, and the record its devices', async () => {
    answer([
      ['/api/vms', () => [fullVm()]],
      ['/api/vms?light=1', () => [lightVm()]],
    ]);
    initVmManager();
    await loadVmDashboard();
    await refreshLight();
    const vm = vmState.list.find((v) => v.id === 'v1');
    expect(vm.description).toBe('The house wiki');
    expect(vm.usb_passthrough).toEqual(USB);
    expect(vm.pci_passthrough).toEqual(PCI);
    expect(vm.host_shares).toEqual(SHARES);
    expect(vm.secondary_disks).toEqual(DISKS);
    expect(vm.firmware).toBe('uefi');
    const grid = document.getElementById('vm-grid')?.textContent || '';
    expect(grid).toContain('The house wiki');
    expect(grid).not.toContain('undefined');
  });

  it('a machine new in the light list is read in full', async () => {
    answer([
      ['/api/vms', () => []],
      ['/api/vms?light=1', () => [lightVm()]],
      ['/api/vms/v1', () => fullVm()],
    ]);
    initVmManager();
    await loadVmDashboard();
    await refreshLight();
    expect(api.get).toHaveBeenCalledWith('/api/vms/v1');
    expect(vmState.list[0].usb_passthrough).toEqual(USB);
  });

  it('Settings after a light refresh sends the stored devices, shares and disks', async () => {
    // the list holds only the light record, as the old refresh left it
    vmState.list = [lightVm()];
    answer([['/api/vms/v1', () => fullVm()]]);
    api.put.mockResolvedValue({ id: 'v1' });
    const modal = await openVmEditModal('v1');
    expect(modal).not.toBeNull();
    /** @type {HTMLButtonElement} */ (document.querySelector('#vm-edit-submit')).click();
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    const [url, body] = api.put.mock.calls[0];
    expect(url).toBe('/api/vms/v1');
    expect(body.usb_passthrough).toEqual(USB);
    expect(body.pci_passthrough).toEqual(PCI);
    expect(body.host_shares).toEqual([
      expect.objectContaining({ host_path: '/mnt/storage/media', mount_tag: 'media' }),
    ]);
    expect(body.secondary_disks).toEqual([expect.objectContaining({ name: 'data', path: '/mnt/vms/v1/data.qcow2' })]);
    expect(body.firmware).toBe('uefi');
    expect(body.description).toBe('The house wiki');
    expect(body.seen_counts).toEqual({ usb_passthrough: 1, pci_passthrough: 1, host_shares: 1, secondary_disks: 1 });
  });

  it('Settings shows and sends the 9p driver the NAS really shares folders with, whatever the record says', async () => {
    vmState.list = [lightVm()];
    answer([['/api/vms/v1', () => fullVm()]]);
    api.put.mockResolvedValue({ id: 'v1' });
    const modal = await openVmEditModal('v1');
    expect(modal).not.toBeNull();
    const row = /** @type {HTMLElement} */ (document.querySelector('#vm-edit-host-shares-list .host-share-row'));
    expect(row.querySelector('select.share-driver')).toBeNull();
    expect(row.textContent).toContain('9p');
    expect(row.textContent).not.toContain('VirtIO-FS');
    /** @type {HTMLButtonElement} */ (document.querySelector('#btn-edit-add-host-share')).click();
    /** @type {HTMLButtonElement} */ (document.querySelector('#vm-edit-submit')).click();
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    const body = api.put.mock.calls[0][1];
    expect(body.host_shares.map((s) => s.driver)).toEqual(['9p', '9p']);
  });

  it('Settings does not open, and nothing is saved, when the machine cannot be read', async () => {
    vmState.list = [lightVm()];
    api.get.mockImplementation(async (url) => {
      if (url === '/api/vms/v1') throw new Error('offline');
      return [];
    });
    expect(await openVmEditModal('v1')).toBeNull();
    expect(document.getElementById('modal-vm-edit')).toBeNull();
    expect(api.put).not.toHaveBeenCalled();
    expect(vi.mocked(showToast).mock.calls[0][0]).toContain('web');
  });

  it('the details dialog reads the machine fresh before it draws', async () => {
    vmState.list = [lightVm()];
    answer([['/api/vms/v1', () => fullVm()]]);
    const modal = await openVmDetails('v1');
    expect(api.get).toHaveBeenCalledWith('/api/vms/v1');
    expect(vmState.list[0].description).toBe('The house wiki');
    expect(vmState.list[0].usb_passthrough).toEqual(USB);
    expect(modal.textContent).toContain('web');
    modal.remove(); // its refresh stops itself at the next tick
  });

  it('a 409 from the server says the machine changed since the window opened', async () => {
    answer([['/api/vms/v1', () => fullVm()]]);
    api.put.mockRejectedValue(Object.assign(new Error('changed'), { status: 409, error: 'vm_settings_changed' }));
    await openVmEditModal('v1');
    /** @type {HTMLButtonElement} */ (document.querySelector('#vm-edit-submit')).click();
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenCalledWith(expect.stringContaining('open Settings again'), 'error')
    );
  });
});
