/** Machines on a phone (VMPhone board): each row says its state and how long it runs, the memory is
 *  one line, and a tap raises the machine's sheet with Open screen, the usual steps and Turn off now. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { initVmManager, loadVmDashboard, renderMemory } from '../components/vm-manager.js';
import { api } from '../api.js';
import { vmState } from '../components/vm/state.js';
import { cardHtml, patchLive, phoneLine } from '../components/vm/card.js';
import { isPhone, sheetHtml, sheetItems, sheetLine } from '../components/vm/phone-sheet.js';
import { closeMachinePage } from '../components/vm/page.js';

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

const WIN = {
  id: 'vm-win',
  name: 'Windows 11',
  description: 'Windows 11 Pro',
  state: 'running',
  os_family: 'windows',
  vcpus: 4,
  ram_gb: 8,
  ip: '192.0.2.52',
  stats: { cpu_pct: 10, ram_pct: 50, uptime_s: 3 * 3600 },
};
const OFF = { id: 'vm-off', name: 'Fedora test', description: 'Fedora 43', state: 'stopped', vcpus: 4, ram_gb: 10 };
const MEM = { total_host_ram_gb: 32, allocated_vm_ram_gb: 18, host_reserve_gb: 6, safe_headroom_gb: 8 };

let phone = true;
const flush = async (n = 8) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));

beforeEach(() => {
  vi.clearAllMocks();
  phone = true;
  globalThis.matchMedia = /** @type {any} */ (vi.fn((q) => ({ matches: phone && q.includes('600px'), media: q })));
  api.get.mockImplementation(async (url) => {
    if (url === '/api/vms/telemetry') return { memory_budget: MEM, kvm: { state: 'active' } };
    if (url === '/api/vms' || url === '/api/vms?light=1') return [{ ...WIN }, { ...OFF }];
    if (url === '/api/vms/vm-win') return { ...WIN };
    return [];
  });
  document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
  window._vmManagerInitialized = false;
  vmState.loaded = false;
  vmState.list = [];
  closeMachinePage();
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
});

afterEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = undefined;
});

describe('the rows on a phone (VMPhone)', () => {
  it('say the state and how long it runs, and the mark when it needs more memory than is free', () => {
    expect(phoneLine(WIN)).toBe('Running · up 3 h 0 min');
    expect(phoneLine(OFF)).toBe('Off');
    const box = document.createElement('div');
    box.innerHTML = String(cardHtml(OFF, { mem: MEM }));
    expect(box.querySelector('.vmx-ph-line').textContent).toBe('Off · Needs 10 GB · 8 GB free');
    box.innerHTML = String(cardHtml(WIN));
    const card = /** @type {HTMLElement} */ (box.firstElementChild);
    patchLive(card, { ...WIN, stats: { cpu_pct: 5, ram_pct: 40, uptime_s: 4 * 3600 } });
    expect(card.querySelector('[data-live="phone"]').textContent).toBe('Running · up 4 h 0 min');
  });

  it('put the memory in one line under the bar', () => {
    document.body.innerHTML = '<p id="vm-mem-line"></p>';
    renderMemory(MEM);
    expect($('#vm-mem-line').textContent).toBe('8 GB free for machines · 6 GB kept for this Kiboto');
    renderMemory({});
    expect($('#vm-mem-line').textContent).toBe('');
  });
});

describe("a machine's sheet (VMPhone)", () => {
  it('offers Open screen, Shut down, Restart, Snapshots, Settings and the rows while it runs', () => {
    const it_ = sheetItems(WIN, true, true);
    expect(it_.main).toBe('screen');
    expect(it_.tiles.map((x) => x.act || x.go)).toEqual(['stop', 'restart', 'snapshots', 'settings']);
    expect(it_.rows.map((x) => x.act || `${x.go}${x.then ? `+${x.then}` : ''}`)).toEqual([
      'snapshots+take',
      'overview',
      'force_off',
    ]);
    expect(sheetItems(OFF, true, true).tiles[0].act).toBe('start');
    expect(sheetItems({ ...OFF, state: 'paused' }, true, true).tiles[0].act).toBe('resume');
    // an account that may only look: no power, no snapshot, no screen without the console right
    const look = sheetItems(WIN, false, false);
    expect(look.main).toBe('');
    expect(look.tiles.map((x) => x.go)).toEqual(['snapshots', 'settings']);
    expect(look.rows.map((x) => x.go)).toEqual(['overview']);
    expect(sheetLine(WIN)).toBe('Running · up 3 h 0 min · 192.0.2.52');
    expect(String(sheetHtml(WIN, true, true))).toContain('Turn off now');
  });

  it('keeps a waiting machine accessible on phones without offering Start or early force off', () => {
    const waiting = { ...WIN, state: 'shutting_down' };
    const early = String(sheetHtml(waiting, true, true));
    expect(early).toContain('data-act="screen"');
    expect(early).toContain('Waiting for the machine to turn off');
    expect(early).not.toContain('data-act="start"');
    expect(early).not.toContain('data-then="take"');
    expect(early).not.toContain('data-act="force_off"');
    const late = { ...waiting, turn_off_offered: true, os_family: 'linux', video_adapter: 'none' };
    const both = String(sheetHtml(late, true, true));
    expect(both).toContain('data-act="serial"');
    expect(both).toContain('missing boot disk');
    expect(both).toContain('data-act="force_off"');
    expect(sheetItems(late, true, false).main).toBe('');
    expect(sheetItems({ ...waiting, video_adapter: 'none' }, true, true).main).toBe('');
    expect(String(sheetHtml(late, false, true))).not.toContain('data-act="force_off"');
  });

  it('a tap on a row raises the sheet on a phone, and opens the page elsewhere', async () => {
    initVmManager();
    await loadVmDashboard();
    $('#vm-grid [data-vm-id="vm-win"] .vmx-open').click();
    await flush();
    expect(isPhone()).toBe(true);
    const sheet = $('#modal-vm-sheet');
    expect(sheet.classList.contains('is-sheet')).toBe(true);
    // no title bar: the name is the sheet's own heading and its label; a grabber closes it
    expect(sheet.querySelector('.smart-modal-header')).toBeNull();
    expect(sheet.querySelector('.vmsh-name').textContent).toBe('Windows 11');
    expect(sheet.querySelector('.vmx-sheet').getAttribute('aria-label')).toBe('Windows 11');
    expect($('#vm-page').hidden).toBe(true);
    // Settings on the sheet opens the page on Settings
    /** @type {HTMLElement} */ (sheet.querySelector('[data-go="settings"]')).click();
    await flush();
    expect($('#modal-vm-sheet')).toBeNull();
    expect($('#vm-page').hidden).toBe(false);
    expect($('#vmpg-tab-settings').getAttribute('aria-selected')).toBe('true');
    closeMachinePage();
    phone = false;
    $('#vm-grid [data-vm-id="vm-win"] .vmx-sub').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flush();
    expect($('#modal-vm-sheet')).toBeNull();
    expect($('#vm-page').hidden).toBe(false);
  });

  it("the sheet's power buttons do what the tile's do", async () => {
    initVmManager();
    await loadVmDashboard();
    const act = vi.fn();
    vmState.act = act;
    $('#vm-grid [data-vm-id="vm-win"] .vmx-sub').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    /** @type {HTMLElement} */ ($('#modal-vm-sheet [data-act="restart"]')).click();
    expect(act).toHaveBeenCalledWith('vm-win', 'restart');
    expect($('#modal-vm-sheet')).toBeNull();
  });

  it('Take a snapshot now opens the Snapshots section with its form', async () => {
    api.get.mockImplementation(async (url) => {
      if (url === '/api/vms/telemetry') return { memory_budget: MEM };
      if (url === '/api/vms' || url === '/api/vms?light=1') return [{ ...WIN }, { ...OFF }];
      if (url === '/api/vms/vm-win') return { ...WIN };
      return [];
    });
    initVmManager();
    await loadVmDashboard();
    $('#vm-grid [data-vm-id="vm-win"] .vmx-sub').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    /** @type {HTMLElement} */ ($('#modal-vm-sheet [data-then="take"]')).click();
    await flush(12);
    expect($('#vmpg-tab-snapshots').getAttribute('aria-selected')).toBe('true');
    expect(/** @type {HTMLFormElement} */ ($('#vmpg-body .vmpg-snap-form')).hidden).toBe(false);
  });
});
