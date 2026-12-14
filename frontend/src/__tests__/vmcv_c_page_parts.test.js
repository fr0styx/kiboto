/** vmcv-c: a machine's page and the library as the boards (VMDetail, VMLibrary): Disk and Network
 *  graphs with the 1 h / 24 h / 7 days switch, the "Changes apply after a restart" banner with Undo
 *  changes and Shut down and apply, the paused and off words over a card's screen, and the machine's
 *  own settings in sections with a side nav on its Settings tab. Also the console opening a machine
 *  at the scaling and keyboard layout it was made with. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { initVmManager, loadVmDashboard } from '../components/vm-manager.js';
import { api } from '../api.js';
import { vmState } from '../components/vm/state.js';
import { closeMachinePage, showSection } from '../components/vm/page.js';
import { cardHtml, screenNote } from '../components/vm/card.js';
import { diskRate, loadUsage, resetUsageForTesting, usageHtml, usageView } from '../components/vm/usage.js';
import { changeWords, pendingHtml, pendingWords } from '../components/vm/pending.js';
import { clearHistoryForTesting } from '../components/vm/live.js';
import { machineLayout, mountConsoleExtras } from '../components/vm/console-extras.js';
import { sectionTerm } from '../components/vm/edit-sections.js';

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

const NOW = new Date('2026-12-05T14:20:00Z');
const TEL = {
  kvm: { state: 'active', substate: 'active' },
  memory_budget: { total_host_ram_gb: 32, allocated_vm_ram_gb: 8, host_reserve_gb: 6, safe_headroom_gb: 18 },
  cpu_capacity: { host_threads: 16, allocated_vcpus: 4, overcommit_ratio: 0.25, status: 'nominal' },
};
const WIN = {
  id: 'vm-win',
  name: 'Windows 11',
  description: 'Windows 11 Pro',
  state: 'running',
  os_family: 'windows',
  vcpus: 4,
  ram_gb: 12,
  ip: '192.0.2.52',
  network: { mode: 'bridge', bridge: 'br0' },
  agent: { connected: true },
  stats: { cpu_pct: 18, ram_pct: 50, uptime_s: 600, disk_bps: 3_200_000, net_down_bps: 150_000, net_up_bps: 25_000 },
  pending: [
    { key: 'ram_gb', was: 8, now: 12 },
    { key: 'usb_passthrough', added: ['Label printer'], removed: [] },
  ],
};
const USAGE = {
  range: '24h',
  step_s: 1200,
  t: [1, 2, 3],
  cpu: [10, 20, 15],
  ram: [40, 41, 42],
  disk: [1000, null, 3000],
  down: [10, 20, 30],
  up: [1, 2, 3],
};

let list = [];
function routes(url) {
  if (url === '/api/vms/telemetry') return Promise.resolve(TEL);
  if (url === '/api/vms' || url === '/api/vms?light=1') return Promise.resolve(list);
  if (url === '/api/vms/backups') return Promise.resolve({ backups: [] });
  if (url === '/api/vms/backup-plans') return Promise.resolve({ plans: [] });
  if (url.startsWith('/api/vms/vm-win/usage?range=')) {
    const range = url.split('=')[1];
    return Promise.resolve({ ...USAGE, range });
  }
  if (url === '/api/vms/vm-win') return Promise.resolve({ ...WIN, stats_history: { cpu: [5, 9], ram: [40, 41] } });
  if (url.startsWith('/api/vms/isos')) return Promise.resolve([]);
  return Promise.resolve([]);
}
const flush = async (n = 8) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const open = async () => {
  initVmManager();
  await loadVmDashboard();
  await flush();
  $('#vm-grid [data-vm-id="vm-win"] .vmx-open').click();
  await flush();
};

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
  vi.clearAllMocks();
  api.get.mockReset();
  api.post.mockReset();
  api.get.mockImplementation(routes);
  api.post.mockResolvedValue({});
  document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
  window._vmManagerInitialized = false;
  vmState.loaded = false;
  vmState.list = [];
  vmState.backups = null;
  list = [WIN];
  closeMachinePage();
  clearHistoryForTesting();
  resetUsageForTesting();
  document.documentElement.lang = 'en';
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
});

afterEach(() => {
  closeMachinePage();
  vi.useRealTimers();
  /** @type {any} */ (globalThis).kibotoUser = undefined;
});

describe('the paused and off words over a card (VMLibrary)', () => {
  it('says since when a machine is paused, or when it was last on', () => {
    const paused = { id: 'p', name: 'Minecraft server', state: 'paused', paused_at: NOW.getTime() / 1000 };
    expect(screenNote(paused)).toMatch(/^Paused at \d\d:\d\d( [AP]M)?$/);
    const off = { id: 'o', name: 'Ubuntu desktop', state: 'stopped', last_on_at: NOW.getTime() / 1000 };
    expect(screenNote(off)).toMatch(/^Last on Sat\W+(5 Dec|Dec 5)$/);
    expect(screenNote({ id: 'n', state: 'stopped' })).toBe('');
    expect(screenNote({ id: 'r', state: 'running', paused_at: 5 })).toBe('');
    const box = document.createElement('div');
    box.innerHTML = String(cardHtml(off));
    expect(box.querySelector('.vmx-screen .vmx-screen-note').textContent).toBe(screenNote(off));
  });
});

describe('usage over 1 h, 24 h or 7 days (VMDetail)', () => {
  it('says disk and network rates in words', () => {
    expect(diskRate(3_200_000)).toBe('3.2 MB/s');
    expect(diskRate(42_000)).toBe('42 kB/s');
    expect(diskRate(undefined)).toBe('—');
    const box = document.createElement('div');
    box.innerHTML = String(usageHtml(WIN));
    const net = box.querySelector('.vmov-use.is-net');
    expect(net.querySelector('strong').textContent).toBe('1.4 Mb/s');
    expect(net.textContent).toContain('down 1.2 · up 0.2');
    expect(box.querySelector('.vmov-use.is-disk strong').textContent).toBe('3.2 MB/s');
    box.innerHTML = String(usageHtml({ ...WIN, network: { mode: 'nat' } }));
    expect(box.querySelector('.vmov-use.is-net').textContent).toContain('Not measured on the private network');
    box.innerHTML = String(usageHtml({ ...WIN, stats: { cpu_pct: 1, ram_pct: 1 } }));
    expect(box.querySelector('.vmov-use.is-net').textContent).toContain('Measured while it runs');
    expect(box.querySelector('.vmov-use.is-disk strong').textContent).toBe('—');
  });

  it('reads the chosen range from the server and draws the four graphs from it', async () => {
    await open();
    expect(api.get).toHaveBeenCalledWith('/api/vms/vm-win/usage?range=1h');
    expect($('.vmov-range [aria-pressed="true"]').textContent).toBe('1 h');
    expect($('.vmov-usage').textContent).toContain('Kept on the system disk, not your pools');
    $('.vmov-range [data-range="24h"]').click();
    await flush();
    expect(api.get).toHaveBeenCalledWith('/api/vms/vm-win/usage?range=24h');
    expect(usageView.range).toBe('24h');
    expect($('.vmov-range [aria-pressed="true"]').textContent).toBe('24 h');
    expect(document.querySelectorAll('#vmpg-body .vmov-use polyline')).toHaveLength(4);
    // a second press of the chosen range reads nothing
    const calls = api.get.mock.calls.length;
    $('.vmov-range [data-range="24h"]').click();
    await flush();
    expect(api.get.mock.calls.length).toBe(calls);
  });

  it('reads a range again only after a minute, and keeps what it had when a read fails', async () => {
    const redraw = vi.fn();
    expect(await loadUsage(WIN, redraw)).toBe(true);
    expect(await loadUsage(WIN, redraw)).toBe(false); // read just now
    vi.setSystemTime(new Date(NOW.getTime() + 61_000));
    api.get.mockRejectedValueOnce(new Error('gone'));
    expect(await loadUsage(WIN, redraw)).toBe(false);
    expect(usageView.data.range).toBe('1h');
    expect(redraw).toHaveBeenCalledTimes(1);
  });
});

describe('Changes apply after a restart (VMDetail)', () => {
  it('says each change in words, joined as the language joins a list', () => {
    expect(changeWords({ key: 'ram_gb', was: 8, now: 12 })).toBe('memory 8 → 12 GB');
    expect(changeWords({ key: 'vcpus', was: 2, now: 4 })).toBe('processors 2 → 4');
    expect(changeWords({ key: 'usb_passthrough', added: ['Label printer'], removed: ['Old mouse'] })).toBe(
      'Label printer (USB) added, Old mouse (USB) removed'
    );
    expect(changeWords({ key: 'host_shares', added: [], removed: [] })).toBe('shared folders changed');
    expect(changeWords({ key: 'video_adapter', was: 'vga', now: 'virtio-gpu' })).toBe('the graphics adapter changed');
    expect(changeWords({ key: 'odd', was: 1, now: 2 })).toBe('odd changed');
    expect(pendingWords(WIN.pending)).toBe('memory 8 → 12 GB and Label printer (USB) added');
    expect(pendingHtml({ ...WIN, pending: [] })).toBe('');
    const box = document.createElement('div');
    box.innerHTML = String(pendingHtml(WIN, false));
    expect(box.textContent).toContain('Changes apply after a restart:');
    expect(box.querySelector('[data-pending]')).toBeNull(); // only someone who may change machines
  });

  it('shows the banner on the page; Undo changes and Shut down and apply ask the server', async () => {
    await open();
    expect($('[data-page-pending] .vmpg-pending').textContent).toContain('memory 8 → 12 GB');
    $('[data-pending="undo"]').click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-win/undo-changes', {});
    $('[data-pending="apply"]').click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-win/clean-restart?apply=true', {});
    // once the server says nothing waits, the banner goes
    list = [{ ...WIN, pending: [] }];
    await loadVmDashboard();
    await flush();
    expect($('[data-page-pending] .vmpg-pending')).toBeNull();
  });

  it('says a refusal in words', async () => {
    const { showToast } = await import('../toast.js');
    api.post.mockRejectedValueOnce({ message: 'Only a running machine can be restarted.' });
    await open();
    $('[data-pending="apply"]').click();
    await flush();
    expect(showToast).toHaveBeenCalledWith('Only a running machine can be restarted.', 'error');
  });
});

describe('the Settings tab: the machine’s settings on its page', () => {
  it('draws the sections with a side nav, plain label first and the technical term second', async () => {
    await open();
    await showSection('settings');
    await vi.waitFor(() => expect($('#vmpg-settings .vme-nav')).not.toBeNull());
    const items = [...document.querySelectorAll('#vmpg-settings .vme-nav-item')];
    const labels = items.map((b) => b.querySelector('.vme-nav-label').textContent);
    expect(labels.indexOf('Network')).toBeLessThan(labels.length - 1); // Network is not last
    const size = items.find((b) => b.dataset.sec === 'size');
    expect(size.querySelector('.vme-nav-term').textContent).toBe('vCPU · RAM');
    expect(sectionTerm('general')).toBe('');
    expect(document.getElementById('modal-vm-edit')).toBeNull(); // no window over the page
    expect($('#vmpg-settings .smart-modal-header')).toBeNull();
    // Cancel draws the section again from the machine's record
    $('#vmpg-settings #vm-edit-cancel').click();
    await vi.waitFor(() => expect($('#vmpg-settings .vme-nav')).not.toBeNull());
  });
});

describe('the console opens a machine as it was made', () => {
  it('uses the machine’s keyboard layout and screen scaling', () => {
    expect(machineLayout({ keyboard_layout: 'de' })).toBe('de');
    expect(machineLayout({ keyboard_layout: 'xx' })).toBe('');
    expect(machineLayout(null)).toBe('');
    vmState.list = [{ id: 'vm-a', name: 'Den', state: 'running', screen_scale: 'actual' }];
    const win = document.createElement('div');
    win.innerHTML = '<div id="vm-vnc-container"></div><div id="vmcon-more-panel"></div>';
    document.body.append(win);
    mountConsoleExtras(win, 'vm-a');
    expect(win.dataset.vmxFit).toBe('0');
    expect(win.querySelector('#vm-vnc-container').classList.contains('vmx-actual')).toBe(true);
    // the person's own choice stays while the same machine's screen is open
    win.dataset.vmxFit = '1';
    mountConsoleExtras(win, 'vm-a');
    expect(win.dataset.vmxFit).toBe('1');
  });
});
