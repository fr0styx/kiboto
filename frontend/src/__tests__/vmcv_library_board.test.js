/** The Virtual Machines library as its board (VMLibrary): the head's counts with their dots, search,
 *  the "⋯" tools, the Memory card, tiles with the screen on top and one full-width button, the problem
 *  mark, the last backup, and the New machine tile. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { initVmManager, loadVmDashboard, toolItems } from '../components/vm-manager.js';
import { api } from '../api.js';
import { vmState } from '../components/vm/state.js';
import { backupFacts, noBackupWords, whenShort } from '../components/vm/library.js';
import { cardHtml, mainActions, osHue, osLetter, roomProblem, sizeShort, tileLine } from '../components/vm/card.js';
import { summaryParts } from '../components/vm/words.js';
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

const NOW = Date.UTC(2026, 11, 9, 12, 0, 0);
const TEL = {
  kvm: { state: 'active', substate: 'active' },
  memory_budget: {
    total_host_ram_gb: 32,
    allocated_vm_ram_gb: 18,
    host_reserve_gb: 6,
    safe_headroom_gb: 8,
    safe_max_vm_ram_gb: 26,
  },
  cpu_capacity: { host_threads: 16, allocated_vcpus: 10, overcommit_ratio: 0.6, status: 'nominal' },
};
const HA = {
  id: 'vm-ha',
  name: 'Home Assistant',
  description: 'Home Assistant OS 16',
  state: 'running',
  os_family: 'linux',
  vcpus: 2,
  ram_gb: 4,
  ip: '192.0.2.40',
  network: { mode: 'bridge', bridge: 'br0' },
  stats: { cpu_pct: 4, ram_pct: 60, uptime_s: 3 * 86400 },
};
const DEB = {
  ...HA,
  id: 'vm-deb',
  name: 'Debian server',
  description: 'Debian 13',
  ip: '10.0.2.15',
  network: { mode: 'nat' },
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
  description: 'Ubuntu 24.04 LTS',
  state: 'stopped',
  vcpus: 4,
  ram_gb: 6,
};
const FED = { id: 'vm-fed', name: 'Fedora test', description: 'Fedora 43', state: 'stopped', vcpus: 4, ram_gb: 10 };
const CRASHED = { ...UBU, id: 'vm-x', name: 'Crashy', last_error: { text: 'It ran out of memory.' } };
const BACKUPS = { backups: [{ vm_id: 'vm-ubu', created_at: NOW / 1000 - 2 * 86400 }] };
const PLANS = { plans: [{ machines: [{ id: 'vm-ha', last_ok: NOW / 1000 - 3600 }] }] };

let list = [];
function routes(url) {
  if (url === '/api/vms/telemetry') return Promise.resolve(TEL);
  if (url === '/api/vms' || url === '/api/vms?light=1') return Promise.resolve(list);
  if (url === '/api/vms/backups') return Promise.resolve(BACKUPS);
  if (url === '/api/vms/backup-plans') return Promise.resolve(PLANS);
  return Promise.resolve([]);
}
const flush = async (n = 6) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const tile = (id) => $(`#vm-grid [data-vm-id="${id}"]`);

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockReset();
  api.get.mockImplementation(routes);
  document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
  window._vmManagerInitialized = false;
  vmState.loaded = false;
  vmState.list = [];
  vmState.backups = null;
  list = [HA, DEB, MC, UBU, FED];
  closeMachinePage();
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
});

afterEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = undefined;
});

describe('the library head and the Memory card (VMLibrary)', () => {
  it('counts running, paused and off, and the ones that need a look, each with its tone', () => {
    expect(summaryParts([HA, DEB, MC, UBU, CRASHED])).toEqual([
      { tone: 'ok', text: '2 running' },
      { tone: 'plain', text: '1 paused · 1 off' },
      { tone: 'warn', text: '1 needs a look' },
    ]);
    expect(summaryParts([HA])).toEqual([{ tone: 'ok', text: '1 running' }]);
  });

  it('draws the title, the counts with dots, the search, Backups, "⋯", the gear and New machine', async () => {
    initVmManager();
    await loadVmDashboard();
    await flush();
    expect($('.vmx-top .vmx-title').textContent).toBe('Machines');
    const counts = [...document.querySelectorAll('#vm-summary .vmx-count')];
    // Fedora test needs 10 GB and 8 GB is free: it is off and needs a look, as the board counts it
    expect(counts.map((c) => c.dataset.tone)).toEqual(['ok', 'plain', 'warn']);
    expect(counts.map((c) => c.textContent)).toEqual(['2 running', '1 paused · 2 off', '1 needs a look']);
    expect(counts[0].querySelector('.vmx-dot')).not.toBeNull();
    expect($('#vm-search-box').hidden).toBe(false);
    expect($('#btn-vm-create').textContent).toContain('New machine');
    expect($('#vm-tools-menu [aria-controls="vm-tools"]')).not.toBeNull();
    expect([...document.querySelectorAll('#vm-tools [data-cmd]')].map((b) => b.dataset.cmd)).toEqual([
      'devices',
      'refresh',
    ]);
    expect(toolItems(false).map((i) => i.cmd)).toEqual(['refresh']); // Devices changes the host
    // Disc images has its own button beside Backups (VMDiscs), and opens as a page of the window
    expect($('#btn-vm-discs').textContent).toBe('Disc images');
    expect($('#btn-vm-discs').parentElement.nextElementSibling.id).toBe('btn-vm-backups');
    expect(toolItems(true, true).map((i) => i.cmd)).toEqual(['isos', 'devices', 'refresh']); // a phone: in "⋯"
    $('#btn-vm-discs').click();
    await flush();
    expect($('#vm-discs').hidden).toBe(false);
    expect($('#vm-lib').hidden).toBe(true);
    $('#btn-vm-backups').click(); // one page at a time
    await flush();
    expect($('#vm-discs').hidden).toBe(true);
    expect($('#vm-backups').hidden).toBe(false);
    $('#vm-backups [data-ba="back"]').click();
    expect($('#vm-backups').hidden).toBe(true);
    expect($('#vm-lib').hidden).toBe(false);
  });

  it('shows memory as a bar with the GB of each part, and the virtualization and backup lines', async () => {
    initVmManager();
    await loadVmDashboard();
    await flush();
    expect($('#vm-total-line').textContent).toBe('32 GB in this Kiboto');
    expect($('#vm-mem-used').textContent).toBe('18 GB');
    expect($('#vm-reserve-ram').textContent).toBe('6 GB');
    expect($('#vm-mem-free').textContent).toBe('8 GB');
    expect($('#vm-seg-running').style.width).toBe('56%');
    expect($('#vm-seg-reserve').style.width).toBe('19%');
    expect($('#vm-memory-segments').getAttribute('aria-label')).toBe(
      'Used by machines 18 GB, kept for this Kiboto 6 GB, free for machines 8 GB'
    );
    expect($('#vm-kvm-words').textContent).toBe('Fast: hardware virtualization is on');
    // Home Assistant is in a plan and Ubuntu has a backup: three have none
    const line = $('#vm-backup-line');
    expect(line.hidden).toBe(false);
    expect(line.textContent).toContain('3 machines have no backup');
    expect(line.querySelector('[data-setup]').dataset.setup).toBe('vm-deb');
  });

  it('works out the newest backup of each machine and says when one has none', () => {
    const facts = backupFacts(BACKUPS, PLANS);
    expect(facts.last.get('vm-ubu')).toBe(NOW / 1000 - 2 * 86400);
    expect(facts.covered.has('vm-ha')).toBe(true);
    expect(noBackupWords([HA, UBU], facts)).toBe('');
    expect(noBackupWords([HA, FED], facts)).toBe('1 machine has no backup');
    expect(noBackupWords([HA], null)).toBe('');
    expect(backupFacts(null, null).covered.size).toBe(0);
    expect(whenShort(NOW / 1000 - 30 * 86400, NOW)).not.toBe('');
    expect(whenShort(0, NOW)).toBe('');
  });
});

describe('the tiles (VMLibrary)', () => {
  it('opens with the screen, the state over it, the letter, the name, "⋯" and one full-width button', () => {
    const markup = String(cardHtml(HA, { mem: TEL.memory_budget }));
    const box = document.createElement('div');
    box.innerHTML = markup;
    const card = /** @type {HTMLElement} */ (box.firstElementChild);
    expect(card.firstElementChild.classList.contains('vmx-screen')).toBe(true);
    expect(card.querySelector('.vmx-screen img[data-vm-thumb="vm-ha"]')).not.toBeNull();
    expect(card.querySelector('.vmx-pill .vmx-state').textContent).toBe('Running');
    expect(card.querySelector('.vmx-card-head .vmx-os').textContent).toBe('H');
    expect(card.querySelector('.vmx-card-head .vmx-menu-btn.is-icon')).not.toBeNull();
    expect(card.querySelector('.vmx-sub .vmx-size').textContent).toBe('2 CPU · 4 GB');
    expect(card.querySelector('.vmx-line').textContent).toContain('192.0.2.40');
    expect(card.querySelector('.vmx-main').textContent).toContain('Open screen');
    expect(card.dataset.search).toBe('home assistant home assistant os 16');
    expect(markup).not.toMatch(/\sstyle="/);
  });

  it('says the line in words: address and uptime, the private network, what a pause keeps, the last backup', () => {
    expect(tileLine(HA)).toBe('192.0.2.40 · up 3 days 0 h');
    expect(tileLine(DEB)).toBe('10.0.2.15 · private network');
    expect(tileLine(MC)).toBe('Kept in memory · 4 GB held');
    expect(tileLine(UBU, 'Sun 03:00')).toBe('Last backup Sun 03:00');
    expect(tileLine(UBU)).toBe('');
    expect(sizeShort({ vcpus: 0 })).toBe('1 CPU · — GB');
    expect(osLetter({ description: '  ubuntu' })).toBe('U');
    expect(osLetter({})).toBe('?');
    expect(osHue(HA)).toBe(osHue({ ...HA, id: 'other' }));
  });

  it('marks a machine off that needs more memory than is free, never one that runs or may go over', () => {
    expect(roomProblem(FED, TEL.memory_budget)).toBe('Needs 10 GB · 8 GB free');
    expect(roomProblem(UBU, TEL.memory_budget)).toBe('');
    expect(roomProblem({ ...FED, state: 'running' }, TEL.memory_budget)).toBe('');
    expect(roomProblem({ ...FED, override_active: true }, TEL.memory_budget)).toBe('');
    expect(roomProblem(FED, {})).toBe('');
    const markup = String(cardHtml(FED, { mem: TEL.memory_budget }));
    expect(markup).toContain('data-problem="1"');
    expect(markup).toContain('Needs 10 GB · 8 GB free');
  });

  it('gives a machine that stopped by itself "See why and fix" and its reason', () => {
    const main = String(mainActions(CRASHED, true, true));
    expect(main).toContain('data-act="why"');
    expect(main).toContain('See why and fix');
    expect(String(mainActions(MC, true, true))).toContain('data-act="resume"');
    expect(String(cardHtml(CRASHED))).toContain('It ran out of memory.');
  });

  it('draws the last backup on a tile once the backups are read, and a New machine tile after them', async () => {
    initVmManager();
    await loadVmDashboard();
    await flush();
    expect(tile('vm-ubu').querySelector('.vmx-line').textContent).toContain('Last backup');
    expect(tile('vm-ubu').dataset.lastBackup).not.toBe('');
    const tileNew = $('#vm-new-tile');
    expect(tileNew.hidden).toBe(false);
    expect(tileNew.textContent).toContain('From the catalog, a disc image or a disk');
    expect(tileNew.parentElement).toBe($('#vm-lib'));
  });

  it('filters the tiles by name or system and says when none matches', async () => {
    initVmManager();
    await loadVmDashboard();
    const box = /** @type {HTMLInputElement} */ ($('#vm-search'));
    box.value = 'debian';
    box.dispatchEvent(new Event('input'));
    expect(tile('vm-deb').hidden).toBe(false);
    expect(tile('vm-ha').hidden).toBe(true);
    expect($('#vm-no-match').hidden).toBe(true);
    box.value = 'nothing like it';
    box.dispatchEvent(new Event('input'));
    expect($('#vm-no-match').hidden).toBe(false);
    box.value = '';
    box.dispatchEvent(new Event('input'));
    expect(tile('vm-ha').hidden).toBe(false);
  });

  it('shows an account that may only look no New machine, no Devices and no backup nudge', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:read'] };
    initVmManager();
    await loadVmDashboard();
    await flush();
    expect($('#btn-vm-create').hidden).toBe(true);
    expect($('#vm-new-tile').hidden).toBe(true);
    expect($('#vm-tools [data-cmd="devices"]')).toBeNull();
    expect($('#vm-backup-line').hidden).toBe(true);
    expect(tile('vm-ubu').querySelector('.vmx-main')).toBeNull();
  });
});
