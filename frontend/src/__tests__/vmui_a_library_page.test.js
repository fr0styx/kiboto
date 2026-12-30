/** VM redesign (vmui-a): the library's load states and plain header, what each account is shown, the
 *  machine's own page and its sections, and the clean restart with Force restart. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { initVmManager, loadVmDashboard } from '../components/vm-manager.js';
import { api } from '../api.js';
import { showConfirmToast, showDangerConfirm, showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { cpuNote, loadStateHtml, roomWords } from '../components/vm/library.js';
import { mainActions, moreItems } from '../components/vm/card.js';
import { needsWatching, restartingActionsHtml } from '../components/vm/power.js';
import { stateBadge } from '../components/vm/words.js';
import { clearHistoryForTesting, historyOf, seedHistory } from '../components/vm/live.js';
import { closeMachinePage, pageState, refreshPage } from '../components/vm/page.js';
import { mayManageVms, mayOpenConsole } from '../components/vm/rights.js';
import { addUsbDevice, snapNameNow } from '../components/vm/page-sections.js';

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
  kvm: { state: 'active' },
  memory_budget: {
    total_host_ram_gb: 16,
    allocated_vm_ram_gb: 4,
    host_reserve_gb: 2,
    safe_headroom_gb: 10,
    safe_max_vm_ram_gb: 14,
  },
  cpu_capacity: { host_threads: 8, allocated_vcpus: 2, overcommit_ratio: 0.25, status: 'nominal' },
};
const RUNNING = {
  id: 'vm-r',
  name: 'Mum PC',
  state: 'running',
  os_family: 'linux',
  vcpus: 2,
  ram_gb: 4,
  ip: '10.0.0.7',
};
const OFF = {
  id: 'vm-o',
  name: 'Old box',
  state: 'stopped',
  os_family: 'linux',
  vcpus: 1,
  ram_gb: 1,
  iso_path: '/isos/x.iso',
};

const ADMIN = { scopes: ['*'] };
const LOOKER = { scopes: ['vms:read'] };
const USER = { scopes: ['vms:read', 'vms:write'] };

let list = [];
let full = {};
let tel = TEL;
function routes(url) {
  if (url === '/api/vms/telemetry') return Promise.resolve(tel);
  if (url === '/api/vms' || url === '/api/vms?light=1') return Promise.resolve(list);
  if (url.startsWith('/api/vms/') && full[url.slice('/api/vms/'.length)]) return Promise.resolve(full[url.slice(9)]);
  return Promise.resolve([]);
}

const flush = async (n = 6) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const tile = (id) => $(`#vm-grid [data-vm-id="${id}"]`);

beforeEach(() => {
  vi.clearAllMocks();
  for (const m of [api.get, api.post, api.put, api.delete]) m.mockReset();
  api.get.mockImplementation(routes);
  api.post.mockResolvedValue({});
  api.put.mockResolvedValue({});
  document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
  window._vmManagerInitialized = false;
  vmState.loaded = false;
  vmState.list = [];
  list = [RUNNING, OFF];
  full = {};
  tel = TEL;
  closeMachinePage();
  clearHistoryForTesting();
  /** @type {any} */ (globalThis).kibotoUser = ADMIN;
});

afterEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = undefined;
});

describe('the library (VM redesign)', () => {
  it('shows placeholder tiles while the first read is on its way, then the tiles', async () => {
    let answer = () => {};
    api.get.mockImplementation((url) =>
      url === '/api/vms' ? new Promise((r) => (answer = () => r(list))) : routes(url)
    );
    initVmManager();
    const loading = loadVmDashboard();
    expect(document.querySelectorAll('#vm-load-state .vmx-skel')).toHaveLength(3);
    expect($('#vm-load-state [aria-busy="true"]').textContent).toContain('Loading the virtual machines');
    expect($('#vm-lib').hidden).toBe(true);
    answer();
    await loading;
    expect($('#vm-load-state').innerHTML).toBe('');
    expect($('#vm-lib').hidden).toBe(false);
    expect(tile('vm-r')).not.toBeNull();
  });

  it('says in the window when the list cannot be read, and Try again reads it again', async () => {
    api.get.mockImplementation((url) => (url === '/api/vms' ? Promise.reject(new Error('offline')) : routes(url)));
    initVmManager();
    await loadVmDashboard();
    const error = $('#vm-load-state .vmx-load-error');
    expect(error.getAttribute('role')).toBe('alert');
    expect(error.textContent).toContain('The virtual machines could not be read: offline');
    expect(showToast).not.toHaveBeenCalled(); // in the window, not a toast that goes away
    expect($('#vm-empty-state').hidden).toBe(true); // "no machines yet" would be untrue
    api.get.mockImplementation(routes);
    $('[data-vm-retry]').click();
    await flush();
    expect($('#vm-load-state').innerHTML).toBe('');
    expect(tile('vm-o')).not.toBeNull();
  });

  it('a later failed refresh keeps the tiles and only says so', async () => {
    initVmManager();
    await loadVmDashboard();
    api.get.mockImplementation((url) => (url === '/api/vms' ? Promise.reject(new Error('blip')) : routes(url)));
    await loadVmDashboard();
    expect(tile('vm-r')).not.toBeNull();
    expect(showToast.mock.calls.at(-1)[0]).toContain('blip');
  });

  it('says the free room in one sentence; the numbers are for experts', () => {
    expect(roomWords(TEL.memory_budget)).toBe('10 GB of memory is free for machines.');
    expect(roomWords({ safe_headroom_gb: 0 })).toBe('No memory is free for another machine right now.');
    expect(roomWords({})).toBe('');
    expect(cpuNote('moderate_overcommit').tone).toBe('warn');
    expect(cpuNote('heavy_overcommit').text).toContain('mostly idle');
    expect(cpuNote(undefined)).toEqual({ tone: '', text: '' });
    expect(loadStateHtml('ready')).toBe('');
  });

  it('gives each tile one main button and opens the page when the tile is clicked', async () => {
    initVmManager();
    await loadVmDashboard();
    expect(tile('vm-r').querySelectorAll('.vmx-actions .vmx-main')).toHaveLength(1);
    expect(tile('vm-o').querySelector('.vmx-actions .is-primary').textContent).toContain('Start');
    tile('vm-r')
      .querySelector('.vmx-sub')
      .dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flush();
    expect($('#vm-page').hidden).toBe(false);
    expect($('#vm-page .vmpg-name').textContent).toBe('Mum PC'); // a name with a space, as typed
    expect($('#vm-telemetry-header').hidden).toBe(true);
    $('[data-page-back]').click();
    expect($('#vm-page').hidden).toBe(true);
    expect($('#vm-lib').hidden).toBe(false);
    expect($('#vm-telemetry-header').hidden).toBe(false);
  });
});

describe('what each account is shown (17)', () => {
  it('an account that may only look gets no button the server would refuse', async () => {
    /** @type {any} */ (globalThis).kibotoUser = LOOKER;
    initVmManager();
    await loadVmDashboard();
    expect($('#btn-vm-create').hidden).toBe(true);
    expect($('#btn-vm-empty-create').hidden).toBe(true);
    expect(tile('vm-o').querySelector('[data-act="start"]')).toBeNull();
    expect(tile('vm-o').querySelector('[data-act="eject"]')).toBeNull();
    expect(tile('vm-o').querySelector('.vmx-menu-btn')).toBeNull(); // nothing at all in "⋯"
    expect(tile('vm-r').querySelector('[data-act="screen"]')).toBeNull(); // no console right
    expect(moreItems(RUNNING, false).map((i) => i.cmd)).toEqual(['all']);
    tile('vm-o').querySelector('.vmx-open').click();
    await flush();
    $('#vmpg-tab-settings').click();
    await flush();
    expect($('#vmpg-body').textContent).toContain('Only someone who looks after the machines can change them.');
    expect($('#vmpg-body [data-act="edit"]')).toBeNull();
  });

  it('an account with the console right opens the screen but has no power buttons', () => {
    expect(mayOpenConsole(USER)).toBe(true);
    expect(mayManageVms(USER)).toBe(false);
    expect(String(mainActions(RUNNING, false, true))).toContain('data-act="screen"');
    expect(String(mainActions(OFF, false, true))).toBe('');
    expect(String(mainActions({ ...RUNNING, video_adapter: 'none' }, false, true))).toContain('data-act="serial"');
    // an account not known yet keeps every button: the server still decides
    expect(mayManageVms(null)).toBe(true);
    expect(mayOpenConsole({})).toBe(true);
    expect(mayManageVms({ scopes: ['vms:manage'] })).toBe(true);
  });
});

describe("a machine's page", () => {
  it('has five sections and draws its graphs from the server at once (12)', async () => {
    full['vm-r'] = { ...RUNNING, stats_history: { cpu: [5, 9, 30], ram: [40, 41, 42] } };
    initVmManager();
    await loadVmDashboard();
    tile('vm-r').querySelector('.vmx-open').click();
    await flush();
    const tabs = [...document.querySelectorAll('#vm-page [role="tab"]')];
    expect(tabs.map((b) => b.childNodes[0].textContent.trim())).toEqual([
      'Overview',
      'Hardware',
      'Snapshots',
      'Backups',
      'Devices',
      'Settings',
    ]);
    expect(tabs[0].getAttribute('aria-selected')).toBe('true');
    // the usage cards as the board (vmui-a): processor and memory held, each with its sparkline
    expect(document.querySelectorAll('#vmpg-body .vmov-use polyline')).toHaveLength(2);
    expect($('#vmpg-body').textContent).toContain('Memory held');
    expect($('#vmpg-body').textContent).toContain('of 4 GB given to it');
    expect(historyOf('vm-r').cpu).toEqual([5, 9, 30]);
    // the arrow keys move between the sections
    tabs[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    await flush();
    expect($('#vmpg-tab-settings').getAttribute('aria-selected')).toBe('true');
    // the machine's own settings on the page, in sections with a side nav (vmcv-c)
    await vi.waitFor(() => expect($('#vmpg-body #vmpg-settings .vme-nav')).not.toBeNull());
  });

  it('lists the snapshots in the page and takes one there', async () => {
    api.get.mockImplementation((url) =>
      url === '/api/vms/vm-o/snapshots' ? Promise.resolve([{ name: 'before-update', is_live: false }]) : routes(url)
    );
    initVmManager();
    await loadVmDashboard();
    vmState.act('vm-o', 'snapshots'); // the old menu command opens the page's section
    await flush();
    expect($('#vmpg-tab-snapshots').getAttribute('aria-selected')).toBe('true');
    expect($('#vmpg-body [data-snap="before-update"]')).not.toBeNull();
    expect(document.querySelector('.smart-modal-backdrop')).toBeNull(); // no dialog
    $('[data-snap-take]').click();
    const form = /** @type {HTMLFormElement} */ ($('[data-snap-form]'));
    expect(form.hidden).toBe(false);
    form.elements.namedItem('name').value = 'bad name';
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    expect(api.post).not.toHaveBeenCalled();
    form.elements.namedItem('name').value = 'fresh';
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-o/snapshots', { name: 'fresh', description: '', live: false });
    expect(snapNameNow(new Date(2026, 11, 9, 14, 3, 1))).toBe('snap-20261209-140301');
    $('#vmpg-body [data-snap-act="delete"]').click();
    expect(showConfirmToast).toHaveBeenCalled();
  });

  it('adds the first USB device of a running machine in its Devices section and attaches it (20)', async () => {
    const stick = { vendor_id: '10c4', product_id: 'ea60', description: 'Zigbee stick', serial: 'S1' };
    full['vm-r'] = { ...RUNNING, usb_passthrough: [] };
    let status = { running: true, devices: [] };
    api.get.mockImplementation((url) => {
      if (url === '/api/vms/usb-devices')
        return Promise.resolve([stick, { vendor_id: '1d6b', product_id: '0002', is_root_hub: true }]);
      if (url === '/api/vms/vm-r/usb') return Promise.resolve(status);
      return routes(url);
    });
    api.put.mockImplementation(() => {
      status = { running: true, devices: [{ ...stick, key: 'k1', plugged: true, attached: false }] };
      return Promise.resolve({});
    });
    api.post.mockImplementation((url) =>
      Promise.resolve(
        url.endsWith('/usb/attach')
          ? { running: true, devices: [{ ...stick, key: 'k1', plugged: true, attached: true }] }
          : {}
      )
    );
    initVmManager();
    await loadVmDashboard();
    vmState.act('vm-r', 'usb');
    await flush();
    const pick = /** @type {HTMLSelectElement} */ ($('[data-usb-pick]'));
    expect(pick.options).toHaveLength(2); // the root hub is not offered
    pick.value = pick.options[1].value;
    $('[data-usb-add]').click();
    await flush(10);
    expect(api.put).toHaveBeenCalledWith('/api/vms/vm-r', {
      usb_passthrough: [expect.objectContaining({ vendor_id: '10c4', serial: 'S1' })],
      seen_counts: expect.objectContaining({ usb_passthrough: 0 }),
    });
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-r/usb/attach', { key: 'k1' });
    expect($('#vmpg-body').textContent).toContain('Attached');
  });

  it('does not add a device twice', async () => {
    api.get.mockImplementation((url) =>
      url === '/api/vms/vm-r'
        ? Promise.resolve({ usb_passthrough: [{ vendor_id: 'a', product_id: 'b' }] })
        : Promise.resolve({ devices: [] })
    );
    await addUsbDevice(RUNNING, { vendor_id: 'a', product_id: 'b' });
    expect(api.put).not.toHaveBeenCalled();
    expect(showToast.mock.calls.at(-1)[1]).toBe('warning');
  });

  it('shows the backups of the machine in its Backups section', async () => {
    initVmManager();
    await loadVmDashboard();
    vmState.act('vm-o', 'backups');
    await flush();
    expect($('#vmpg-body [data-bk-now]')).not.toBeNull();
    expect(api.get).toHaveBeenCalledWith('/api/vms/vm-o/backups');
  });

  it('closes when its machine is gone, and Delete shows why it is held (8)', async () => {
    list = [RUNNING, { ...OFF, held: 'A backup of this machine is running.' }];
    initVmManager();
    await loadVmDashboard();
    tile('vm-o').querySelector('.vmx-open').click();
    await flush();
    const del = $('#vm-page [data-cmd="delete"]');
    expect(del.getAttribute('aria-disabled')).toBe('true');
    expect(del.textContent).toContain('A backup of this machine is running.');
    $('#vm-page .vmx-menu-btn').click();
    del.click();
    expect(showConfirmToast).not.toHaveBeenCalled();
    list = [RUNNING];
    vmState.list = list;
    refreshPage();
    expect(pageState.id).toBe('');
    expect($('#vm-page').hidden).toBe(true);
  });
});

describe('Restart is a clean restart; Force restart is the reset button', () => {
  it('names the wait, offers Force restart after two minutes, and keeps reading the list', () => {
    const waiting = { ...RUNNING, restarting: true, restart_how: 'agent' };
    expect(stateBadge(waiting)).toEqual({ text: 'Restarting', tone: 'warn' });
    expect(needsWatching([waiting])).toBe(true);
    expect(restartingActionsHtml(waiting)).toContain('The system inside is starting again');
    expect(restartingActionsHtml(waiting)).not.toContain('<button');
    const late = { ...waiting, restart_late: true };
    expect(restartingActionsHtml(late)).toContain('data-act="force_restart"');
    expect(restartingActionsHtml(late)).toContain('vmx-act');
    expect(moreItems(waiting, true).map((i) => i.cmd)).not.toContain('restart'); // no second restart
    expect(moreItems(waiting, true).map((i) => i.cmd)).toContain('force_restart');
  });

  it('the late tile sends Force restart after the red question', async () => {
    list = [{ ...RUNNING, restarting: true, restart_late: true }];
    initVmManager();
    await loadVmDashboard();
    tile('vm-r').querySelector('[data-act="force_restart"]').click();
    expect(showDangerConfirm.mock.calls.at(-1)[0]).toBe('Force Mum PC to restart?');
    expect(api.post).not.toHaveBeenCalled();
    showDangerConfirm.mock.calls.at(-1)[2]();
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-r/action', { action: 'force_restart' });
  });

  it('Restart on the page sends the clean restart; Turn off now waits while an action is on its way (23)', async () => {
    let answer = () => {};
    api.post.mockImplementation(() => new Promise((r) => (answer = () => r({ status: 'ok' }))));
    list = [RUNNING, { id: 'vm-s', name: 'slow', state: 'shutting_down', turn_off_offered: true, vcpus: 1, ram_gb: 1 }];
    initVmManager();
    await loadVmDashboard();
    const off = tile('vm-s').querySelector('.btn-vm-force-off');
    off.click();
    showDangerConfirm.mock.calls.at(-1)[2]();
    expect(off.disabled).toBe(true); // a second press sends nothing
    answer();
    await flush();
    tile('vm-r').querySelector('.vmx-open').click();
    await flush();
    $('#vm-page .vmpg-acts [data-act="restart"]').click();
    showConfirmToast.mock.calls.at(-1)[2]();
    expect(api.post).toHaveBeenLastCalledWith('/api/vms/vm-r/clean-restart', {});
    expect($('#vm-page .vmpg-acts [data-act="restart"]').disabled).toBe(true);
    answer();
    await flush();
  });
});

describe('graphs from the server', () => {
  it('lays the server readings under a shorter local history, and keeps a longer one', () => {
    expect(seedHistory('a', { cpu: [1, 2], ram: [3, 4] })).toEqual({ cpu: [1, 2], ram: [3, 4] });
    expect(seedHistory('a', { cpu: [9], ram: [9] })).toEqual({ cpu: [1, 2], ram: [3, 4] });
    expect(seedHistory('a', { cpu: [1, 2, 3], ram: [1] }).cpu).toEqual([1, 2]); // not paired: ignored
    expect(seedHistory('b', null)).toEqual({ cpu: [], ram: [] });
  });
});
