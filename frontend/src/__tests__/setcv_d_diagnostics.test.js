// System › Diagnostics (setcv-d, board SettingsTools): one list in groups with For experts folded,
// four cheap verdict lines read only when the page opens, and one side sheet that draws the chosen
// tool; the Network page's Network check and a shared folder's Space button open the same sheet.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const gets = [];
let answers = {};
vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(async (url) => {
      gets.push(url);
      const hit = Object.keys(answers).find((k) => url.startsWith(k));
      if (!hit) throw new Error(`no answer for ${url}`);
      const a = answers[hit];
      if (a instanceof Error) throw a;
      return typeof a === 'function' ? a(url) : a;
    }),
    post: vi.fn(async () => ({ job_id: 'job:1' })),
  },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
const support = vi.hoisted(() => ({ downloadDiagnosticsBundle: vi.fn(async () => {}) }));
vi.mock('../components/management/system.js', () => support);

const account = vi.hoisted(() => ({ admin: false }));
vi.mock('../route-access.js', async (real) => ({ ...(await real()), canOpen: () => account.admin }));

const dt = await import('../components/management/diag-tools.js');
const { KibotoEventBus } = await import('../event-bus.js');
const flush = () => new Promise((r) => setTimeout(r, 0));
const $ = (sel, root = document) => /** @type {HTMLElement} */ (root.querySelector(sel));

beforeEach(() => {
  gets.length = 0;
  answers = {};
  document.body.innerHTML = `<div id="management-window"><div class="management-window-body">
    <section id="mgmt-content-pane"><div id="mgmt-pane-sys-diag">
      <button type="button" id="dgx-support-file">Make a file for support</button>
      <div id="machine-diag-mount"></div></div></section></div></div>`;
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
});

afterEach(() => {
  dt.closeDiagSheet();
  delete (/** @type {any} */ (globalThis).kibotoUser);
});

function drawList() {
  const mount = $('#machine-diag-mount');
  mount.innerHTML = String(dt.diagListHtml());
  dt.wireDiagList(mount);
  return mount;
}

describe('the list', () => {
  it('has the six groups in the board order, then 12 more folded under For experts', () => {
    account.admin = true;
    const mount = drawList();
    expect([...mount.querySelectorAll('.dgx-group-h')].map((h) => h.textContent)).toEqual([
      'Space and files',
      'Network',
      'Speed and memory',
      'Hardware',
      'Start-up',
      'Security',
    ]);
    const experts = /** @type {HTMLDetailsElement} */ ($('details.dgx-experts', mount));
    expect(experts.open).toBe(false);
    expect(experts.querySelectorAll('[data-diag-tool]')).toHaveLength(12);
    expect($('.dgx-experts-sum', mount).textContent).toContain('12 more: sign-ins, drivers, tuning');
    expect(mount.querySelectorAll('[data-diag-tool]')).toHaveLength(24);
    expect($('[data-diag-tool="space"]', mount).textContent).toContain('For one shared folder');
    expect($('[data-diag-tool="sched"]', experts).textContent).toContain('Scheduled jobs');
    expect(gets).toEqual([]); // drawing the list reads nothing
  });

  it('lists who signed in from a terminal only for an administrator', () => {
    account.admin = false;
    expect($('[data-diag-tool="logins"]', drawList())).toBeNull();
    account.admin = true;
    expect($('[data-diag-tool="logins"]', drawList())).not.toBeNull();
    account.admin = false;
  });

  it('lists Where the space goes only for someone who may add up a folder (storage:admin)', () => {
    const user = { scopes: ['system:config', 'system:view'] };
    expect(String(dt.diagListHtml(user))).not.toContain('data-diag-tool="space"');
    expect(dt.maySeeSpace({ scopes: ['storage:admin'] })).toBe(true);
    expect(dt.maySeeSpace({ scopes: ['storage:*'] })).toBe(true);
    expect(dt.maySeeSpace({ scopes: ['storage:read'] })).toBe(false);
    expect(dt.maySeeSpace(null)).toBe(true); // not known yet: the server decides
  });

  it('reads only the four cheap verdicts, none from a drive, and says them', async () => {
    const mount = drawList();
    answers = {
      '/api/system/machine/pressure': { psi_supported: true, psi: { memory: { some: { avg60: 0.4 } } } },
      '/api/system/machine/failed-units': { available: true, failed_count: 0 },
      '/api/system/machine/kernel-diagnostics': { dmesg_available: true, entry_count: 3 },
      '/api/system/machine/boot-profile': { available: true, total_ms: 48200 },
    };
    await dt.readVerdicts(mount);
    expect(gets.sort()).toEqual([
      '/api/system/machine/boot-profile?limit=5',
      '/api/system/machine/failed-units?limit=5',
      '/api/system/machine/kernel-diagnostics?include_warnings=false&limit=80',
      '/api/system/machine/pressure',
    ]);
    const say = (id) => $(`[data-dgx-verdict="${id}"]`, mount).textContent;
    expect(say('pressure')).toBe('No strain now');
    expect(say('failed')).toBe('None');
    expect(say('kernel')).toBe('3 found');
    expect(say('boot')).toBe('48 s');
    expect(say('mounts')).toBe(''); // the others say nothing on the list
  });

  it('says strain and failures, and nothing where a read is refused or not here', async () => {
    const mount = drawList();
    answers = {
      '/api/system/machine/pressure': { psi_supported: true, psi: { memory: { some: { avg60: 22 } } } },
      '/api/system/machine/failed-units': { available: true, failed_count: 2 },
      '/api/system/machine/kernel-diagnostics': new Error('Permission denied'),
      '/api/system/machine/boot-profile': { available: false },
    };
    await dt.readVerdicts(mount);
    const say = (id) => $(`[data-dgx-verdict="${id}"]`, mount).textContent;
    expect(say('pressure')).toBe('Under strain now');
    expect(say('failed')).toBe('2 failed');
    expect(say('kernel')).toBe('');
    expect(say('boot')).toBe('');
    const [, unsupported] = dt.VERDICTS.pressure;
    expect(unsupported({ psi_supported: false })).toBe('');
    expect(dt.VERDICTS.failed[1]({ available: false })).toBe('');
    expect(dt.VERDICTS.kernel[1]({ dmesg_available: true, entry_count: 0 })).toBe('None');
    await dt.readVerdicts(null); // no page: nothing read
  });
});

describe('the services that failed', () => {
  it('are a page of their own for an administrator, and stay a list here for a helper', async () => {
    const go = vi.fn();
    vi.stubGlobal('openManagementSection', go);
    account.admin = true;
    $('[data-diag-tool="failed"]', drawList()).click();
    expect(go).toHaveBeenCalledWith('settings/system/services');
    expect($('.dgs')).toBeNull();
    account.admin = false;
    answers = { '/api/system/machine/failed-units': { available: true, failed_count: 0, units: [], boot_errors: [] } };
    $('[data-diag-tool="failed"]').click();
    await vi.waitFor(() => expect($('[data-dgs-refresh]')?.hidden).toBe(false));
    expect(go).toHaveBeenCalledTimes(1);
    vi.unstubAllGlobals();
  });
});

describe('the side sheet', () => {
  it('opens a tool beside the page, refreshes it, and closes with X, giving focus back', async () => {
    const mount = drawList();
    answers = { '/api/system/machine/failed-units': { available: true, failed_count: 0, units: [], boot_errors: [] } };
    const row = $('[data-diag-tool="failed"]', mount);
    $('[data-dgx-verdict="failed"]', row).textContent = 'None';
    row.click();
    await vi.waitFor(() => expect($('[data-dgs-refresh]')?.hidden).toBe(false));
    const sheet = $('.dgs');
    expect(sheet.parentElement?.classList.contains('management-window-body')).toBe(true);
    expect(sheet.getAttribute('role')).toBe('dialog');
    expect($('#dgs-title', sheet).textContent).toBe('Services that failed');
    expect($('[data-dgs-sub]', sheet).textContent).toBe('None');
    expect(row.classList.contains('is-open')).toBe(true);
    expect(sheet.textContent).toContain('No failed systemd units');
    expect(sheet.querySelector('[data-hfu-close], dialog')).toBeNull(); // no dialog of its own any more
    $('[data-dgs-refresh]', sheet).click();
    await flush();
    expect(gets.filter((u) => u.startsWith('/api/system/machine/failed-units'))).toHaveLength(2);
    $('[data-dgs-close]', sheet).click();
    expect(document.querySelector('.dgs')).toBeNull();
    expect(row.classList.contains('is-open')).toBe(false);
    expect(document.activeElement).toBe(row);
  });

  it('closes with Escape and when another Settings page opens; one sheet at a time', async () => {
    const mount = drawList();
    answers = {
      '/api/system/machine/pressure': { psi_supported: false, memory: {}, swaps: [] },
      '/api/system/machine/vmstat': { available: false },
    };
    await dt.openDiagTool('pressure', { from: $('[data-diag-tool="pressure"]', mount) });
    await dt.openDiagTool('vmstat', { from: $('[data-diag-tool="vmstat"]', mount) });
    expect(document.querySelectorAll('.dgs')).toHaveLength(1);
    expect($('.dgs').dataset.diagSheet).toBe('vmstat');
    $('.dgs').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(document.querySelector('.dgs')).toBeNull();
    await dt.openDiagTool('pressure');
    expect(document.querySelector('.dgs')).not.toBeNull();
    $('.dgs').dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }));
    expect(document.querySelector('.dgs')).not.toBeNull();
    KibotoEventBus.emit('mgmt:page-shown');
    expect(document.querySelector('.dgs')).toBeNull();
    expect(await dt.openDiagTool('nothing')).toBeNull();
  });

  it('draws Scheduled jobs as the timers and the cron jobs together, both read again by Refresh', async () => {
    answers = {
      '/api/system/machine/timers': { available: true, timers: [] },
      '/api/system/machine/cron': { available: true, jobs: [] },
    };
    const sheet = /** @type {HTMLElement} */ (await dt.openDiagTool('sched'));
    expect(sheet.querySelectorAll('.dgs-part')).toHaveLength(2);
    expect(gets).toEqual(['/api/system/machine/timers', '/api/system/machine/cron']);
    $('[data-dgs-refresh]', sheet).click();
    await flush();
    expect(gets).toHaveLength(4);
  });

  it('says why when a tool cannot be drawn', async () => {
    const real = dt.TOOLS.clock[2];
    dt.TOOLS.clock[2] = [() => Promise.reject(new Error('chunk failed'))];
    try {
      const sheet = /** @type {HTMLElement} */ (await dt.openDiagTool('clock'));
      expect($('[role="alert"]', sheet).textContent).toBe('chunk failed');
      expect($('[data-dgs-refresh]', sheet).hidden).toBe(true);
    } finally {
      dt.TOOLS.clock[2] = real;
    }
  });

  it('Make a file for support downloads the same file About makes', async () => {
    const spy = support.downloadDiagnosticsBundle;
    drawList();
    $('#dgx-support-file').click();
    await vi.waitFor(() => expect(spy).toHaveBeenCalledTimes(1));
    dt.wireDiagList($('#machine-diag-mount')); // wired once
    $('#dgx-support-file').click();
    await vi.waitFor(() => expect(spy).toHaveBeenCalledTimes(2));
  });
});

describe('where it opens from', () => {
  it('Diagnostics draws the list when its page opens, then reads the verdicts; other pages read none', async () => {
    const { loadMovedPage } = await import('../components/management/moved-pages.js');
    answers = {
      '/api/system/machine/pressure': { psi_supported: true, psi: { memory: { some: { avg60: 1 } } } },
      '/api/system/machine/failed-units': { available: true, failed_count: 1 },
      '/api/system/machine/kernel-diagnostics': { dmesg_available: true, entry_count: 0 },
      '/api/system/machine/boot-profile': { available: true, total_ms: 9000 },
      '/api/system/machine': { managed: true, clock: {}, ssh: {} },
    };
    loadMovedPage('mgmt-pane-sys-time');
    await vi.waitFor(() => expect($('#machine-diag-mount [data-diag-tool="failed"]')).not.toBeNull());
    await flush();
    expect(gets).toEqual(['/api/system/machine']); // the list is drawn, nothing more is read
    loadMovedPage('mgmt-pane-sys-diag');
    await vi.waitFor(() => expect($('[data-dgx-verdict="failed"]').textContent).toBe('1 failed'));
    expect($('[data-dgx-verdict="boot"]').textContent).toBe('9 s');
    $('[data-diag-tool="pressure"]').click(); // the list's rows open the sheet
    await vi.waitFor(() => expect($('.dgs #dgs-title')?.textContent).toBe('Memory under strain'));
  });

  it("the Network page's Network check opens the same sheet", async () => {
    document.body.insertAdjacentHTML('beforeend', '<button id="btn-net-diagnostics">Network check</button>');
    answers = { '/api/network/diagnostics/interfaces': { interfaces: [] } };
    const { initNetworkControls } = await import('../components/management/network.js');
    initNetworkControls();
    $('#btn-net-diagnostics').click();
    await vi.waitFor(() => expect($('.dgs')?.dataset.diagSheet).toBe('net'));
    expect($('#dgs-title').textContent).toBe('Network check');
    await vi.waitFor(() => expect(gets).toContain('/api/network/diagnostics/interfaces'));
    expect($('.dgs [data-nd-close], .dgs #nd-refresh')).toBeNull();
  });
});
