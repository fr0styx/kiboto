/** The Virtual Machines regions the 15 Dec board check found still open: a machine that cannot start
 *  for lack of memory needs a look and offers "See why and fix" (VMLibrary), the phone sheet rises
 *  from the bottom over the dimmed list (VMPhone), hand-made snapshots say "Kept" (VMDetail), the
 *  Express checks name the pool's free space (VMCreate), and the page says who uses the machine and
 *  how much of its disk is used (VMDetail). */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { initVmManager, loadVmDashboard } from '../components/vm-manager.js';
import { api } from '../api.js';
import { vmState, mergeLight } from '../components/vm/state.js';
import { cardHtml, mainActions, moreItems } from '../components/vm/card.js';
import { summaryParts } from '../components/vm/words.js';
import { closeMachinePage, headLine, pageHeadHtml, usedByWords } from '../components/vm/page.js';
import { diskWords, factGridHtml, keptSnap, timelineHtml } from '../components/vm/page-overview.js';
import { expressChecks, newMachinePlace } from '../components/vm/create-picker.js';
import { openRoomProblem } from '../components/vm/why-stopped.js';
import { openPhoneSheet } from '../components/vm/phone-sheet.js';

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

const MEM = { total_host_ram_gb: 32, allocated_vm_ram_gb: 18, host_reserve_gb: 6, safe_headroom_gb: 8 };
const TEL = { kvm: { state: 'active' }, memory_budget: MEM };
const HA = {
  id: 'vm-ha',
  name: 'Home Assistant',
  description: 'Home Assistant OS 16',
  state: 'running',
  vcpus: 2,
  ram_gb: 4,
  disk_size_gb: 32,
  ip: '192.0.2.40',
  network: { mode: 'bridge', bridge: 'br0' },
  stats: { cpu_pct: 4, ram_pct: 60, uptime_s: 3 * 3600 },
};
const MC = {
  id: 'vm-mc',
  name: 'Minecraft server',
  description: 'Ubuntu Server',
  state: 'paused',
  vcpus: 2,
  ram_gb: 4,
};
const UBU = {
  id: 'vm-ubu',
  name: 'Ubuntu desktop',
  description: 'Ubuntu 24.04',
  state: 'stopped',
  vcpus: 4,
  ram_gb: 6,
};
const FED = { id: 'vm-fed', name: 'Fedora test', description: 'Fedora 43', state: 'stopped', vcpus: 4, ram_gb: 10 };
const CRASHED = { ...UBU, id: 'vm-x', name: 'Crashy', ram_gb: 12, last_error: { text: 'It ran out of memory.' } };
const short = (v) => v.id === 'vm-fed' || v.id === 'vm-x';

let list = [];
const flush = async (n = 8) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockReset();
  api.get.mockImplementation(async (url) => {
    if (url === '/api/vms/telemetry') return TEL;
    if (url === '/api/vms' || url === '/api/vms?light=1') return list;
    if (url === '/api/vms/vm-fed') return { ...FED };
    if (url === '/api/vms/vm-ha') return { ...HA };
    return [];
  });
  document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
  window._vmManagerInitialized = false;
  vmState.loaded = false;
  vmState.list = [];
  vmState.backups = null;
  vmState.telemetry = null;
  list = [HA, MC, UBU, FED].map((v) => ({ ...v })); // the page puts full records in place of these
  closeMachinePage();
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
});

afterEach(() => {
  closeMachinePage();
  /** @type {any} */ (globalThis).kibotoUser = undefined;
});

describe('a machine that cannot start for lack of memory (VMLibrary)', () => {
  it('counts as off and as needing a look, once even when it also stopped by itself', () => {
    expect(summaryParts([HA, MC, UBU, FED], short)).toEqual([
      { tone: 'ok', text: '1 running' },
      { tone: 'plain', text: '1 paused · 2 off' },
      { tone: 'warn', text: '1 needs a look' },
    ]);
    // a crash is counted once; without the memory rule the count is as before
    expect(summaryParts([FED, CRASHED], short).map((p) => p.text)).toEqual(['0 running', '1 off', '2 need a look']);
    expect(summaryParts([HA, FED]).map((p) => p.text)).toEqual(['1 running', '1 off']);
  });

  it('offers "See why and fix" in place of Start, and Start first in "⋯"', () => {
    const box = document.createElement('div');
    box.innerHTML = String(cardHtml(FED, { mem: MEM }));
    const main = box.querySelector('.vmx-main');
    expect(main.dataset.act).toBe('room');
    expect(main.textContent).toBe('See why and fix');
    expect(main.classList.contains('is-primary')).toBe(false);
    expect(moreItems(FED, true, true)[0].cmd).toBe('start');
    expect(moreItems(FED, true, false).some((i) => i.cmd === 'start')).toBe(false);
    // enough room: plain Start; a crash keeps its own "why"; someone who may only look sees no button
    box.innerHTML = String(cardHtml(UBU, { mem: MEM }));
    expect(box.querySelector('.vmx-main').dataset.act).toBe('start');
    expect(String(mainActions(CRASHED, true, true, false, true))).toContain('data-act="why"');
    expect(String(mainActions(FED, false, true, false, true))).toBe('');
  });

  it('draws the count in the head and opens the reason with the memory held, then Settings', async () => {
    initVmManager();
    await loadVmDashboard();
    await flush();
    const counts = [...document.querySelectorAll('#vm-summary .vmx-count')].map((c) => c.textContent);
    expect(counts).toEqual(['1 running', '1 paused · 2 off', '1 needs a look']);
    const card = $('#vm-grid [data-vm-id="vm-fed"]');
    expect(card.querySelector('.vmx-main').dataset.act).toBe('room');
    /** @type {HTMLElement} */ (card.querySelector('.vmx-main')).click();
    const dlg = $('#modal-vm-why');
    expect(dlg.querySelector('.smart-modal-title').textContent).toBe('Why Fedora test cannot start');
    expect(dlg.querySelector('.vmx-why-text').textContent).toBe(
      'Fedora test needs 10 GB of memory to start, and 8 GB is free for machines now.'
    );
    expect([...dlg.querySelectorAll('.vmx-room-list li')].map((li) => li.textContent)).toEqual([
      'Home Assistant4 GB',
      'Minecraft server4 GB',
    ]);
    /** @type {HTMLElement} */ (dlg.querySelector('[data-why="edit"]')).click();
    await flush();
    expect($('#modal-vm-why')).toBeNull();
    expect($('#vm-page').hidden).toBe(false);
    expect($('#vmpg-tab-settings').getAttribute('aria-selected')).toBe('true');
  });

  it("gives the machine's page the same main button", () => {
    vmState.telemetry = TEL;
    const box = document.createElement('div');
    box.innerHTML = String(pageHeadHtml(FED, true));
    expect(box.querySelector('.vmpg-acts .vmx-main').dataset.act).toBe('room');
    vmState.telemetry = null;
    box.innerHTML = String(pageHeadHtml(FED, true));
    expect(box.querySelector('.vmpg-acts .vmx-main').dataset.act).toBe('start');
  });

  it('says what it knows when the free room is not known', () => {
    vmState.list = [FED];
    vmState.telemetry = null;
    const dlg = openRoomProblem('vm-fed');
    expect(dlg.querySelector('.vmx-why-text').textContent).toContain('and — GB is free');
    expect(dlg.querySelector('.vmx-room-list')).toBeNull();
  });
});

describe("a machine's sheet on a phone (VMPhone)", () => {
  it('has no title bar: a grabber closes it, its name is its heading and its label', () => {
    vmState.list = [HA];
    const opened = vi.fn(() => Promise.resolve());
    const sheet = openPhoneSheet('vm-ha', opened);
    const win = sheet.querySelector('.smart-modal-window');
    expect(win.classList.contains('vmx-sheet')).toBe(true);
    expect(win.getAttribute('role')).toBe('dialog');
    expect(win.getAttribute('aria-label')).toBe('Home Assistant');
    expect(sheet.querySelector('.smart-modal-header')).toBeNull();
    expect(sheet.querySelector('h2.vmsh-name').textContent).toBe('Home Assistant');
    const grab = /** @type {HTMLElement} */ (sheet.querySelector('.vmx-grab'));
    expect(grab.getAttribute('aria-label')).toBe('Close');
    expect(win.firstElementChild).toBe(grab);
    grab.click();
    expect($('#modal-vm-sheet')).toBeNull();
    expect(opened).not.toHaveBeenCalled();
  });

  it('is spared by the phone rule that makes every other dialog full-screen', () => {
    const phone = readFileSync('frontend/src/styles/23-mobile-stacked.css', 'utf8');
    expect(phone).toContain('.smart-modal-window:not(#copy-toast):not(.vmx-sheet),');
    expect(phone).not.toMatch(/\.smart-modal-window:not\(#copy-toast\),/);
    const tablet = readFileSync('frontend/src/styles/24-tablet-bottom-sheet.css', 'utf8');
    expect(tablet).toContain('body.mobile-mode .smart-modal-window:not(#copy-toast):not(.vmx-sheet),');
    expect(tablet).not.toMatch(/body\.mobile-mode \.smart-modal-window:not\(#copy-toast\),/);
    const vm = readFileSync('frontend/src/styles/41-vm-config.css', 'utf8');
    expect(vm).toContain('.vm-modal-window:not(.vmx-sheet) {');
    const sheet = readFileSync('frontend/src/styles/90-vm-rebuild.css', 'utf8');
    expect(sheet).toMatch(
      /\.vmx-backdrop\.is-sheet > \.smart-modal-window\.vm-modal-window\.vmx-dlg\.vmx-sheet \{[^}]*border-radius: 22px 22px 0 0/
    );
    // it ends at the phone's tab bar, which stays on top
    expect(sheet).toMatch(/body\.phone-shell \.vmx-backdrop\.is-sheet \{ padding-bottom: var\(--phone-page-bottom/);
  });

  it('leaves the other dialogs their title bar', () => {
    vmState.list = [FED];
    vmState.telemetry = TEL;
    const dlg = openRoomProblem('vm-fed');
    expect(dlg.querySelector('.smart-modal-header .vmx-close')).not.toBeNull();
    expect(dlg.querySelector('.vmx-sheet')).toBeNull();
  });
});

describe('the snapshot timeline (VMDetail)', () => {
  it('marks the snapshots taken by hand "Kept", never the automatic ones', () => {
    const snaps = [
      { name: 'auto-20261207-0300', description: 'Automatic', created_at: 1765076400 },
      { name: 'pre-24h2', description: 'Before the 24H2 update', created_at: 1764960000, is_live: true },
    ];
    expect(keptSnap(snaps[0])).toBe(false);
    expect(keptSnap(snaps[1])).toBe(true);
    expect(keptSnap({})).toBe(false);
    const box = document.createElement('div');
    box.innerHTML = String(timelineHtml(HA, snaps, null, true));
    const rows = [...box.querySelectorAll('li[data-snap]')];
    expect(rows[0].querySelector('.vmov-kept')).toBeNull();
    const kept = rows[1].querySelector('.vmov-kept');
    expect(kept.getAttribute('title')).toBe('Kept: automatic clean-up skips it');
    expect(kept.textContent).toContain('Kept');
    expect(kept.querySelector('.vmx-sr').textContent).toBe('Kept: automatic clean-up skips it');
  });
});

describe('the Express checks (VMCreate)', () => {
  const HOUSE = {
    places: { machines: '/mnt/fast/vms' },
    choices: {
      places: [
        { pool: 'Big pool', machines: '/mnt/big/vms', space: { free: 9e12 } },
        { pool: 'Fast pool', machines: '/mnt/fast/vms', space: { free: 1.6 * 1024 ** 4 } },
      ],
    },
  };

  it('finds the pool new machines go to and its free space from the last reading', () => {
    expect(newMachinePlace(HOUSE)).toEqual({ pool: 'Fast pool', free: 1.6 * 1024 ** 4 });
    expect(newMachinePlace({ ...HOUSE, places: { machines: '/elsewhere' } })).toBeNull();
    expect(
      newMachinePlace({ places: HOUSE.places, choices: { places: [{ pool: 'Fast pool', machines: '/mnt/fast/vms' }] } })
    ).toBeNull();
    expect(newMachinePlace(null)).toBeNull();
  });

  it('says the pool has room, or that it has less than the disk', () => {
    const tel = { memory_budget: { safe_headroom_gb: 8 } };
    const place = newMachinePlace(HOUSE);
    expect(expressChecks({ hw: { ram_gb: 4, disk_size_gb: 64 } }, tel, place)).toEqual([
      { tone: 'ok', text: 'Enough memory: 4 of 8 GB free' },
      { tone: 'ok', text: 'Fast pool has 1.6 TB free' },
    ]);
    expect(
      expressChecks({ hw: { ram_gb: 4, disk_size_gb: 64 } }, tel, { pool: 'Fast pool', free: 20 * 1024 ** 3 })
    ).toEqual([
      { tone: 'ok', text: 'Enough memory: 4 of 8 GB free' },
      { tone: 'warn', text: 'Fast pool has 20 GB free, less than the 64 GB disk' },
    ]);
    expect(expressChecks({ hw: { ram_gb: 4, disk_size_gb: 64 } }, tel)).toHaveLength(1);
  });
});

describe('who uses the machine, and its disk (VMDetail)', () => {
  it('names the accounts that have its screen open, after how long it runs', () => {
    expect(usedByWords({ viewers: ['Ana', 'Sam'] })).toBe('used by Ana and Sam');
    expect(usedByWords({ viewers: [] })).toBe('');
    expect(usedByWords({})).toBe('');
    expect(headLine({ ...HA, viewers: ['Ana', 'Sam'] })).toBe('Running for 3 h 0 min · used by Ana and Sam');
    expect(headLine(HA)).toBe('Running for 3 h 0 min');
  });

  it('forgets the viewers when a refresh no longer carries them', () => {
    const kept = [{ ...HA, viewers: ['Ana'] }];
    const { list: merged } = mergeLight(kept, [{ id: 'vm-ha', state: 'running' }]);
    expect(merged[0].viewers).toBeUndefined();
  });

  it('says how much of the disk is used while it runs, else its size', () => {
    expect(diskWords({ disk_size_gb: 128, disk_used_bytes: 41 * 1024 ** 3 })).toBe('41 of 128 GB used');
    expect(diskWords({ disk_size_gb: 32, disk_used_bytes: 2.5 * 1024 ** 3 })).toBe('2.5 of 32 GB used');
    expect(diskWords({ disk_size_gb: 32, disk_used_bytes: null })).toBe('32 GB');
    expect(diskWords({})).toBe('—');
    const box = document.createElement('div');
    box.innerHTML = String(factGridHtml({ ...HA, disk_size_gb: 128, disk_used_bytes: 41 * 1024 ** 3 }));
    expect(box.textContent).toContain('41 of 128 GB used');
  });
});
