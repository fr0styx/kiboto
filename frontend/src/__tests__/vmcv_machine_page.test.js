/** A machine's page as its board (VMDetail): the header (Back, the letter, the name with its state
 *  line, Shut down, Restart, "⋯", Open screen), the tabs with their counts, and the Overview in two
 *  columns: the live screen, the facts, the other ways in, usage and the snapshot timeline. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { initVmManager, loadVmDashboard } from '../components/vm-manager.js';
import { api } from '../api.js';
import { vmState } from '../components/vm/state.js';
import { closeMachinePage, pageHeadHtml, pageState, refreshPage, tabsHtml } from '../components/vm/page.js';
import { factGridHtml, previewRunning, timelineHtml, waysIn } from '../components/vm/page-overview.js';
import { clearHistoryForTesting } from '../components/vm/live.js';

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
  ram_gb: 8,
  disk_size_gb: 64,
  ip: '192.0.2.52',
  network: { mode: 'bridge', bridge: 'br0' },
  agent: { connected: true },
  stats: { cpu_pct: 18, ram_pct: 75, uptime_s: 3 * 3600 + 600 },
};
const DEB = {
  id: 'vm-deb',
  name: 'Debian server',
  description: 'Debian 13',
  state: 'stopped',
  os_family: 'linux',
  vcpus: 2,
  ram_gb: 2,
  disk_size_gb: 32,
  network: { mode: 'nat' },
};
const SNAPS = [
  { name: 'auto-1', description: 'Automatic', created_at: 1765000000, is_live: false },
  { name: 'pre-24h2', description: 'Before the update', created_at: 1764900000, is_live: true },
];

let list = [];
function routes(url) {
  if (url === '/api/vms/telemetry') return Promise.resolve(TEL);
  if (url === '/api/vms' || url === '/api/vms?light=1') return Promise.resolve(list);
  if (url === '/api/vms/backups') return Promise.resolve({ backups: [{ vm_id: 'vm-win', created_at: 1765000000 }] });
  if (url === '/api/vms/backup-plans') return Promise.resolve({ plans: [] });
  if (url === '/api/vms/vm-win/snapshots') return Promise.resolve({ snapshots: SNAPS });
  if (url === '/api/vms/vm-win/snapshot-schedule') return Promise.resolve({ enabled: true, cadence: 'daily', keep: 3 });
  if (url === '/api/vms/vm-win')
    return Promise.resolve({
      ...WIN,
      usb_passthrough: [{ vendor_id: '04f9' }],
      stats_history: { cpu: [5, 9, 18], ram: [70, 72, 75] },
    });
  if (url === '/api/vms/vm-deb') return Promise.resolve(DEB);
  return Promise.resolve([]);
}
const flush = async (n = 8) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const open = async (id) => {
  initVmManager();
  await loadVmDashboard();
  await flush();
  $(`#vm-grid [data-vm-id="${id}"] .vmx-open`).click();
  await flush();
};

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockReset();
  api.get.mockImplementation(routes);
  document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
  window._vmManagerInitialized = false;
  vmState.loaded = false;
  vmState.list = [];
  vmState.backups = null;
  list = [WIN, DEB];
  closeMachinePage();
  clearHistoryForTesting();
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
});

afterEach(() => {
  closeMachinePage();
  /** @type {any} */ (globalThis).kibotoUser = undefined;
});

describe('the header and the tabs (VMDetail)', () => {
  it('has Back as an icon, the letter, the name, the state line, then Shut down, Restart, "⋯" and Open screen', () => {
    const box = document.createElement('div');
    box.innerHTML = String(pageHeadHtml(WIN, true));
    expect(box.querySelector('[data-page-back]').getAttribute('aria-label')).toBe('Back to Machines');
    expect(box.querySelector('.vmpg-os').textContent).toBe('W');
    expect(box.querySelector('.vmpg-line').dataset.tone).toBe('ok');
    expect(box.querySelector('.vmpg-line').textContent).toBe('Running for 3 h 10 min');
    const order = [...box.querySelectorAll('.vmpg-acts [data-act], .vmpg-acts .vmx-menu-btn')].map(
      (b) => b.dataset.act || 'more'
    );
    expect(order).toEqual(['stop', 'restart', 'more', 'screen']);
    expect(box.querySelector('[data-act="screen"]').classList.contains('is-primary')).toBe(true);
    // off: its state and system on the line, Start as the main button
    box.innerHTML = String(pageHeadHtml(DEB, true));
    expect(box.querySelector('.vmpg-line').textContent).toBe('Off · Debian 13');
    expect(box.querySelector('[data-act="start"]')).not.toBeNull();
    expect(box.querySelector('[data-act="stop"]')).toBeNull();
  });

  it('counts the snapshots, backups and devices on the tabs once they are read', async () => {
    expect(String(tabsHtml('overview', {}))).not.toContain('vmpg-count');
    await open('vm-win');
    const count = (s) => $(`#vmpg-tab-${s} .vmpg-count`)?.textContent;
    expect(count('snapshots')).toBe('2');
    expect(count('backups')).toBe('1');
    expect(count('devices')).toBe('1');
    expect(count('settings')).toBeUndefined();
    expect(pageState.counts).toEqual({ snapshots: 2, backups: 1, devices: 1 });
  });
});

describe('the Overview (VMDetail)', () => {
  it('shows the live screen with Open screen, refreshed while the page is open and stopped when it closes', async () => {
    await open('vm-win');
    const img = /** @type {HTMLImageElement} */ ($('#vmpg-body img[data-vm-preview="vm-win"]'));
    expect(img.getAttribute('src')).toContain('/api/vms/vm-win/screenshot?w=640&fmt=webp');
    expect($('#vmpg-body .vmov-screen .vmx-pill').textContent).toContain('Live · every 5 s');
    expect($('#vmpg-body .vmov-open').dataset.act).toBe('screen');
    expect(previewRunning()).toBe(true);
    $('[data-page-back]').click();
    expect(previewRunning()).toBe(false);
  });

  it('stops the live screen when the window closes and starts it again when the window opens (A11-PERF-3)', async () => {
    await open('vm-win');
    expect(previewRunning()).toBe(true);
    $('#vm-close').click();
    expect(previewRunning()).toBe(false);
    window.openVmManager();
    await flush();
    expect(previewRunning()).toBe(true);
    // opened again while it runs: no second start (and no extra picture)
    const img = /** @type {HTMLImageElement} */ ($('#vmpg-body img[data-vm-preview="vm-win"]'));
    const before = img.getAttribute('src');
    window.openVmManager();
    expect(img.getAttribute('src')).toBe(before);
  });

  it('asks for no picture while nobody can see it: a hidden tab or a minimised window (A11-PERF-3)', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] });
    try {
      vi.setSystemTime(1765000000000);
      await open('vm-win');
      const img = /** @type {HTMLImageElement} */ ($('#vmpg-body img[data-vm-preview="vm-win"]'));
      const first = img.getAttribute('src');
      vi.setSystemTime(1765000005000);
      vmState.window.classList.add('window-minimized');
      vi.advanceTimersByTime(5000);
      expect(img.getAttribute('src')).toBe(first);
      vmState.window.classList.remove('window-minimized');
      const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
      vi.advanceTimersByTime(5000);
      expect(img.getAttribute('src')).toBe(first);
      hidden.mockRestore();
      vi.advanceTimersByTime(5000);
      expect(img.getAttribute('src')).not.toBe(first);
      expect(previewRunning()).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it('keeps the screen between two reads of the list and draws only the usage again', async () => {
    await open('vm-win');
    const screen = $('#vmpg-body .vmov-screen');
    vmState.list = [{ ...WIN, stats: { cpu_pct: 44, ram_pct: 75, uptime_s: 4 * 3600 } }, DEB];
    refreshPage();
    expect($('#vmpg-body .vmov-screen')).toBe(screen);
    expect($('#vmpg-body .vmov-use.is-cpu strong').textContent).toBe('44%');
    expect($('.vmpg-line .vmx-state').textContent).toBe('Running for 4 h 0 min');
  });

  it('gives the facts in two columns with Copy, the last backup and Change', async () => {
    await open('vm-win');
    const facts = [...document.querySelectorAll('#vmpg-body .vmov-facts dt')].map((d) => d.textContent);
    expect(facts).toEqual([
      'Address on your network',
      'System',
      'Guest tools',
      'Memory',
      'Disk',
      'Last backup',
      'Starts with this Kiboto',
    ]);
    expect($('#vmpg-body .vmov-facts [data-act="copy-ip"]')).not.toBeNull();
    expect($('#vmpg-body .vmov-facts').textContent).toContain('Installed · copy-paste and resize work');
    expect($('#vmpg-body .vmov-facts').textContent).toContain('64 GB');
    expect($('#vmpg-body .vmov-facts [data-go="settings"]').textContent).toBe('Change');
    expect($('#vmpg-body .vmov-facts [data-act="backups"]')).toBeNull(); // it has a backup
  });

  it('names the private network, offers Set up without a backup, and hides changes from a looker', () => {
    const box = document.createElement('div');
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
    box.innerHTML = String(factGridHtml(DEB));
    expect(box.textContent).toContain('Address on the private network');
    expect(box.textContent).toContain('None yet');
    expect(box.querySelector('[data-act="backups"]').textContent).toBe('Set up');
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:read'] };
    box.innerHTML = String(factGridHtml(DEB));
    expect(box.querySelector('[data-act="backups"]')).toBeNull();
    expect(box.querySelector('[data-act="edit"]')).toBeNull();
  });

  it('lists the other ways in short, without the screen and the address copy', () => {
    const cmds = waysIn(WIN, true).map((w) => w.cmd);
    expect(cmds).not.toContain('screen');
    expect(cmds).not.toContain('copy-ip');
    expect(cmds).toContain('rdp');
    expect(waysIn({ ...DEB, state: 'running', ip: '192.0.2.9' }, false).map((w) => w.cmd)).not.toContain('serial');
  });

  it('shows usage as processor and memory held with sparklines from the server', async () => {
    await open('vm-win');
    const uses = [...document.querySelectorAll('#vmpg-body .vmov-use')];
    expect(uses.map((u) => u.querySelector('figcaption span').textContent)).toEqual([
      'Processor',
      'Memory held',
      'Disk',
      'Network',
    ]);
    expect(uses[0].querySelector('strong').textContent).toBe('18%');
    expect(uses[1].querySelector('strong').textContent).toBe('6.0 GB');
    expect(uses[1].textContent).toContain('of 8 GB given to it');
    expect(document.querySelectorAll('#vmpg-body .vmov-use polyline')).toHaveLength(2);
  });

  it('draws the snapshots as a timeline from "You are here" with the schedule and Go back here', async () => {
    await open('vm-win');
    const rows = [...document.querySelectorAll('#vmpg-body .vmov-line > li')];
    expect(rows[0].textContent).toContain('You are here');
    expect(rows[0].textContent).toContain('Now · running');
    expect(rows.slice(1).map((r) => r.dataset.snap)).toEqual(['auto-1', 'pre-24h2']);
    expect(rows[2].textContent).toContain('Memory and all disks');
    expect($('#vmpg-body .vmov-snaps').textContent).toContain('Automatic: daily, keep 3');
    rows[1].querySelector('[data-snap-back]').click();
    await flush();
    expect(document.getElementById('modal-vm-revert')).not.toBeNull(); // asks first
  });

  it('Take a snapshot opens the Snapshots section with its form', async () => {
    await open('vm-win');
    $('#vmpg-body [data-go="snapshots"]').click();
    await flush();
    expect($('#vmpg-tab-snapshots').getAttribute('aria-selected')).toBe('true');
    expect(previewRunning()).toBe(false);
    expect(/** @type {HTMLFormElement} */ ($('#vmpg-body .vmpg-snap-form')).hidden).toBe(false);
  });

  it('says when there are no snapshots and none are taken by themselves, and a looker cannot go back', () => {
    const box = document.createElement('div');
    box.innerHTML = String(timelineHtml(DEB, [], null, true));
    expect(box.textContent).toContain('No automatic snapshots');
    expect(box.textContent).toContain('No snapshots yet.');
    expect(box.querySelector('.is-now').textContent).not.toContain('running');
    box.innerHTML = String(timelineHtml(WIN, SNAPS, { enabled: true, cadence: 'weekly', keep: 5 }, false));
    expect(box.textContent).toContain('Automatic: weekly, keep 5');
    expect(box.querySelector('[data-snap-back]')).toBeNull();
    expect(box.querySelector('[data-go]')).toBeNull();
  });
});
