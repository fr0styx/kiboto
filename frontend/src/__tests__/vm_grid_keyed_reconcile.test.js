import { describe, it, expect, vi, beforeEach } from 'vitest';
import { initVmManager, loadVmDashboard } from '../components/vm-manager.js';
import { api } from '../api.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true) },
}));

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const baseVm = (overrides = {}) => ({
  id: 'vm-1',
  name: 'ubuntu-prod',
  state: 'running',
  qemu_pid: 4242,
  os_family: 'linux',
  vcpus: 4,
  ram_gb: 8,
  disk_size_gb: 64,
  disk_format: 'qcow2',
  ip_address: '192.168.1.180',
  cpu_usage_pct: 10,
  ram_usage_pct: 25,
  ...overrides,
});

let vmsResponse = [];

function mockApi() {
  api.get.mockImplementation((url) => {
    if (url === '/api/vms') return Promise.resolve(vmsResponse);
    if (url === '/api/vms/isos') return Promise.resolve([]);
    if (url === '/api/vms/bridges') return Promise.resolve(['br0']);
    return Promise.resolve({});
  });
}

const card = (id) => document.querySelector(`#vm-grid [data-vm-id="${id}"]`);

describe('VM grid keyed reconciliation (AGENTS.md §1.3)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
    window._vmManagerInitialized = false;
    mockApi();
    initVmManager();
  });

  it('keeps the same card node, an open menu included, and patches the uptime in place on load-only changes', async () => {
    vmsResponse = [baseVm({ stats: { cpu_pct: 10, ram_pct: 25, uptime_s: 60 } })];
    await loadVmDashboard();
    const before = card('vm-1');
    before.querySelector('[aria-controls="vmx-more-vm-1"]').click();
    expect(document.getElementById('vmx-more-vm-1').hidden).toBe(false);

    vmsResponse = [baseVm({ stats: { cpu_pct: 20, ram_pct: 50, uptime_s: 3720 } })];
    await loadVmDashboard();
    const after = card('vm-1');

    expect(after).toBe(before);
    expect(document.getElementById('vmx-more-vm-1').hidden).toBe(false); // the menu stayed open
    // the tile's line as its board: the address and how long it runs (vmui-a); the load is on its page
    expect(after.querySelector('[data-live="up"]').textContent).toBe(' · up 1 h 2 min');
  });

  it('reads the new stats object and the uptime', async () => {
    vmsResponse = [
      baseVm({
        cpu_usage_pct: undefined,
        ram_usage_pct: undefined,
        stats: { cpu_pct: 33, ram_pct: 75, uptime_s: 3720 },
      }),
    ];
    await loadVmDashboard();
    expect(card('vm-1').querySelector('.vmx-addr').textContent).toContain('192.168.1.180');
    expect(card('vm-1').querySelector('[data-live="up"]').textContent).toBe(' · up 1 h 2 min');
  });

  it('rebuilds only the changed card on a state change, and its buttons work', async () => {
    vmsResponse = [baseVm(), baseVm({ id: 'vm-2', name: 'win11' })];
    await loadVmDashboard();
    const other = card('vm-2');

    vmsResponse = [baseVm({ state: 'stopped', qemu_pid: null }), baseVm({ id: 'vm-2', name: 'win11' })];
    await loadVmDashboard();

    expect(card('vm-2')).toBe(other);
    const startBtn = card('vm-1').querySelector('button[data-act="start"]');
    expect(startBtn).not.toBeNull();
    expect(card('vm-1').querySelector('.vmx-live')).toBeNull();
    expect(card('vm-1').textContent).not.toContain('192.168.1.180'); // a stopped machine has no address
    api.post.mockResolvedValue({ state: 'running' });
    startBtn.click();
    await Promise.resolve();
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-1/action', { action: 'start' });
  });

  it('adds, removes and reorders cards by VM id', async () => {
    vmsResponse = [baseVm(), baseVm({ id: 'vm-2', name: 'win11' })];
    await loadVmDashboard();
    const kept = card('vm-2');

    vmsResponse = [baseVm({ id: 'vm-2', name: 'win11' }), baseVm({ id: 'vm-3', name: 'debian' })];
    await loadVmDashboard();

    const ids = [...document.querySelectorAll('#vm-grid [data-vm-id]')].map((c) => c.dataset.vmId);
    expect(ids).toEqual(['vm-2', 'vm-3']);
    expect(card('vm-1')).toBeNull();
    expect(card('vm-2')).toBe(kept);
  });

  it('shows the empty state when the last VM is removed', async () => {
    vmsResponse = [baseVm()];
    await loadVmDashboard();
    vmsResponse = [];
    await loadVmDashboard();

    expect(document.querySelectorAll('#vm-grid [data-vm-id]').length).toBe(0);
    expect(document.getElementById('vm-empty-state').hidden).toBe(false);
  });
});
