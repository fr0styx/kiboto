/** vmcv-b: the Virtual Machines settings page as its board (VMSettings). Cards for every machine,
 *  each value from the server (GET /api/vms/household and the switches' own routes); an
 *  administrator changes them, anyone else sees them with the controls off. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { closeVmSettings, householdHtml, mayShareScreens, openVmSettings } from '../components/vm/settings-page.js';

const plansOpened = vi.hoisted(() => vi.fn());
const pageOpened = vi.hoisted(() => vi.fn());
const orderOpened = vi.hoisted(() => vi.fn());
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
vi.mock('../components/vm/backup-plans.js', () => ({ openPlanEditor: plansOpened }));
vi.mock('../components/start-order.js', () => ({ openStartOrder: orderOpened }));
vi.mock('../components/vm/page.js', () => ({
  closeMachinePage: vi.fn(),
  hideOtherPages: vi.fn(),
  setLibraryHidden: (hidden) => {
    /** @type {HTMLElement} */ (document.getElementById('vm-lib')).hidden = hidden;
  },
  openMachinePage: pageOpened,
}));

const ADMIN = { scopes: ['*'] };
const LOOKER = { scopes: ['vms:read'] };
const LINK = { id: 's1', mode: 'view', expires_at: 1900000000, created_by_name: 'Sam' };
const as = (user) => {
  /** @type {any} */ (globalThis).kibotoUser = user;
};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const settings = () => ({
  memory: 'auto',
  memory_gb: 0,
  network: 'private',
  start_none: false,
  shutdown_wait_s: 120,
  clipboard: false,
  backup_plan: '',
  auto_snapshots: false,
});
const HOUSE = () => ({
  settings: settings(),
  choices: { shutdown_wait_s: [60, 120, 180, 300, 600] },
  memory: { total_gb: 32, kept_gb: 3.2, auto_kept_gb: 3.2, machines_gb: 28.8, mode: 'auto' },
  home_network: true,
  places: { machines: '/mnt/fast/vms', images: '/mnt/fast/vms/isos' },
  starts: [
    { id: 'vm-a', name: 'Den', then_wait_s: 30, ready: false },
    { id: 'vm-b', name: 'Office PC', then_wait_s: 0, ready: false },
  ],
  makers: [{ id: 'superadmin', name: 'SuperAdmin' }],
  users: [
    { id: 'superadmin', name: 'SuperAdmin' },
    { id: 'helpers', name: 'Helpers' },
  ],
  plans: [],
  advanced: { uplinks: ['eth0'], bridges: ['br0'], cards_kept: 1 },
});
const server = { desktop: {}, share: {}, house: HOUSE(), plans: {} };

beforeEach(() => {
  vi.clearAllMocks();
  for (const m of [api.get, api.put, api.delete]) m.mockReset();
  server.desktop = { enabled: true, running: true };
  server.share = { allowed: true, live: 1 };
  server.house = HOUSE();
  server.plans = { plans: [{ id: 'p1', machines: [{ id: 'vm-a', last_ok: 1 }] }], available: true, targets: {} };
  api.get.mockImplementation(async (url) => {
    if (url === '/api/vm-desktop') return server.desktop;
    if (url === '/api/console-share/settings') return server.share;
    if (url === '/api/vms/vm-a/console-shares') return { allowed: true, links: [LINK] };
    if (url === '/api/vms/kvm/diagnose') return { substate: 'active' };
    if (url === '/api/vms/household') return server.house;
    if (url === '/api/vms/backup-plans') return server.plans;
    if (url === '/api/vms/backups') return { backups: [] };
    return { links: [] };
  });
  api.put.mockImplementation(async (url, body) => {
    if (url === '/api/vm-desktop') server.desktop = { enabled: body.on, running: body.on };
    else if (url === '/api/vms/household') {
      server.house = { ...server.house, settings: { ...server.house.settings, ...body } };
      return server.house;
    } else server.share = { allowed: body.allowed, live: 0 };
    return {};
  });
  api.delete.mockResolvedValue({ status: 'ok' });
  document.body.innerHTML = `<button id="btn-vm-settings"></button><div id="vm-telemetry-header"></div>
    <div id="vm-lib"><div id="vm-grid"></div></div><div id="vm-page" hidden></div><div id="vm-settings" hidden></div>`;
  vmState.list = [
    { id: 'vm-a', name: 'Den' },
    { id: 'vm-b', name: 'Office PC' },
  ];
  vmState.backups = null;
  vmState.isos = [{ name: 'a.iso' }, { name: 'b.iso' }];
  vmState.telemetry = { kvm: { substate: 'module_missing' }, iso_dir: '/pool/vms/isos' };
  as(ADMIN);
});
afterEach(() => {
  closeVmSettings();
  as(undefined);
});

const change = (el, value) => {
  if (typeof value === 'boolean') /** @type {HTMLInputElement} */ (el).checked = value;
  else /** @type {HTMLInputElement} */ (el).value = value;
  el.dispatchEvent(new Event('change', { bubbles: true }));
};

describe('the board’s cards', () => {
  it('draws the eight cards in four columns with the server’s values', async () => {
    await openVmSettings();
    const cols = document.querySelectorAll('.vmset-grid > .vmset-col');
    expect(cols).toHaveLength(4);
    const cards = [...document.querySelectorAll('[data-card]')].map((c) => /** @type {HTMLElement} */ (c).dataset.card);
    expect(cards).toEqual(['memory', 'where', 'network', 'shutdown', 'start', 'who', 'screen', 'backups']);
    const text = $('#vm-settings').textContent || '';
    expect(text).toContain('3.2 GB: 2 GB or a tenth');
    expect(text).toContain('Machines up to 28.8 GB');
    expect($('.vmset-bar').getAttribute('aria-label')).toBe(
      'The NAS keeps 3.2 GB, machines may use up to 28.8 GB of 32 GB'
    );
    expect($('.vmset-bar-nas').style.width).toBe('10%');
    expect(text).toContain('fast › vms');
    expect(text).toContain('Images: 2');
    expect(text).toContain('A running machine keeps its pool’s drives awake.');
    expect(text).toContain('Kiboto never restarts the NAS by itself.');
    const order = [...document.querySelectorAll('.vmset-order li')].map((li) =>
      li.textContent?.replace(/\s+/g, ' ').trim()
    );
    expect(order).toEqual(['1Denthen wait 30 s', '2Office PC']);
    expect(text).toContain('Administrator');
    expect(text).toContain('Administrator, Helpers');
    expect(/** @type {HTMLInputElement} */ ($('input[data-house="network"][value="private"]')).checked).toBe(true);
    expect(/** @type {HTMLSelectElement} */ ($('select[data-house="shutdown_wait_s"]')).value).toBe('120');
  });

  it('"Save them as they are" is a working choice, off until chosen (vmcv-c)', async () => {
    await openVmSettings();
    const save = /** @type {HTMLInputElement} */ ($('input[name="vmset-shutdown_mode"][value="save"]'));
    expect(save.disabled).toBe(false);
    expect(save.checked).toBe(false);
    expect(/** @type {HTMLInputElement} */ ($('input[name="vmset-shutdown_mode"][value="shutdown"]')).checked).toBe(
      true
    );
    expect($('[data-card="shutdown"]').textContent).toContain('One that can’t be saved is shut down instead.');
    change(save, true);
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vms/household', { shutdown_mode: 'save' }));
  });

  it('every household control saves its own value', async () => {
    await openVmSettings();
    change($('input[data-house="network"][value="home"]'), true);
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vms/household', { network: 'home' }));
    await vi.waitFor(() =>
      expect(/** @type {HTMLInputElement} */ ($('input[data-house="network"][value="home"]')).checked).toBe(true)
    );
    change($('select[data-house="shutdown_wait_s"]'), '300');
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vms/household', { shutdown_wait_s: 300 }));
    change($('input[data-house="start_none"]'), true);
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vms/household', { start_none: true }));
    change($('input[data-house="clipboard"]'), true);
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vms/household', { clipboard: true }));
    await vi.waitFor(() => expect($('#vm-settings').textContent).toContain('On for new machines.'));
    change($('input[data-house="auto_snapshots"]'), true);
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vms/household', { auto_snapshots: true }));
    expect(showToast).toHaveBeenCalledWith('Saved.', 'success');
  });

  it('Make new machines: Administrators or every adult (vmcv-c)', async () => {
    await openVmSettings();
    const who = $('[data-card="who"]');
    expect(/** @type {HTMLSelectElement} */ ($('select[data-house="makers"]')).value).toBe('admins');
    expect(who.textContent).toContain('Also anyone whose role lets them: Administrator.');
    change($('select[data-house="makers"]'), 'adults');
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vms/household', { makers: 'adults' }));
    await vi.waitFor(() =>
      expect($('[data-card="who"]').textContent).toContain('Every adult may make, start and change machines.')
    );
  });

  it('Show advanced: CPU kept for the NAS, and what new machines get for scaling and keyboard (vmcv-c)', async () => {
    server.house = {
      ...HOUSE(),
      settings: { ...settings(), cpu_kept: 12, screen_scale: 'fit', keyboard_layout: '' },
      choices: { shutdown_wait_s: [60, 120], host_threads: 4 },
    };
    await openVmSettings();
    change($('input[data-set="advanced"]'), true);
    const cpu = /** @type {HTMLSelectElement} */ ($('select[data-house="cpu_kept"]'));
    // Automatic, 1 to 3 of the NAS's 4 threads, and a kept value above that still shows
    expect([...cpu.options].map((o) => o.value)).toEqual(['0', '1', '2', '3', '12']);
    expect(cpu.value).toBe('12');
    change(cpu, '2');
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vms/household', { cpu_kept: 2 }));
    change($('select[data-house="screen_scale"]'), 'actual');
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vms/household', { screen_scale: 'actual' }));
    const kbd = /** @type {HTMLSelectElement} */ ($('select[data-house="keyboard_layout"]'));
    expect(kbd.options[0].textContent).toBe('The language of whoever opens it');
    change(kbd, 'de');
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vms/household', { keyboard_layout: 'de' }));
    expect($('[data-card="advanced"]').textContent).toContain('Machines made before keep their own.');
    change($('input[data-set="advanced"]'), false);
  });

  it('a fixed amount of memory asks how much, and keeps it', async () => {
    await openVmSettings();
    expect(document.querySelector('input[data-house="memory_gb"]')).toBeNull();
    change($('input[data-house="memory"][value="fixed"]'), true);
    await vi.waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/api/vms/household', { memory: 'fixed', memory_gb: 3.2 })
    );
    const amount = await vi.waitFor(() => {
      const el = /** @type {HTMLInputElement} */ ($('input[data-house="memory_gb"]'));
      expect(el).not.toBeNull();
      return el;
    });
    expect(amount.max).toBe('31');
    change(amount, '0');
    change(amount, '6');
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vms/household', { memory_gb: 6 }));
    expect(api.put).not.toHaveBeenCalledWith('/api/vms/household', { memory_gb: 0 });
  });

  it('a refused change says why and draws the server’s value again', async () => {
    await openVmSettings();
    api.put.mockRejectedValueOnce(new Error('Nope'));
    change($('input[data-house="start_none"]'), true);
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Not changed: Nope', 'error'));
    await vi.waitFor(() =>
      expect(/** @type {HTMLInputElement} */ ($('input[data-house="start_none"]')).checked).toBe(false)
    );
  });

  it('with no home network bridge the home choice says so and is off', async () => {
    server.house = { ...HOUSE(), home_network: false };
    await openVmSettings();
    const home = /** @type {HTMLInputElement} */ ($('input[data-house="network"][value="home"]'));
    expect(home.disabled).toBe(true);
    expect($('#vm-settings').textContent).toContain('no home network bridge yet');
  });

  it('Edit order opens the one start order of apps and machines; no machine says so', async () => {
    server.house = {
      ...HOUSE(),
      starts: [
        { id: 'vm-a', name: 'Den', then_wait_s: 0, ready: true },
        { id: 'vm-b', name: 'Office PC', then_wait_s: 0, ready: false },
      ],
    };
    await openVmSettings();
    expect($('.vmset-order').textContent).toContain('then wait until it is ready');
    $('button[data-set="order"]').click();
    await vi.waitFor(() => expect(orderOpened).toHaveBeenCalled());
    server.house = { ...HOUSE(), starts: [] };
    await openVmSettings();
    expect($('#vm-settings').textContent).toContain('No machine starts with the NAS.');
  });
});

describe('screen and sharing', () => {
  it('Remote desktop and share links can be turned off from the page', async () => {
    await openVmSettings();
    const desktop = /** @type {HTMLInputElement} */ ($('input[data-set="desktop"]'));
    expect(desktop.checked).toBe(true);
    change(desktop, false);
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vm-desktop', { on: false }));
    await vi.waitFor(() =>
      expect(/** @type {HTMLInputElement} */ ($('input[data-set="desktop"]')).checked).toBe(false)
    );
    change($('input[data-set="share"]'), false);
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/console-share/settings', { allowed: false }));
    expect(showToast).toHaveBeenCalledWith('Turned off.', 'success');
  });

  it('lists each live link with Stop it', async () => {
    await openVmSettings();
    const row = $('[data-links-vm="vm-a"]');
    expect(row.textContent).toContain('Den: a link made by Sam works until');
    expect(document.querySelector('[data-links-vm="vm-b"]')).toBeNull();
    /** @type {HTMLElement} */ (row.querySelector('button[data-stop="s1"]')).click();
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/vms/vm-a/console-shares/s1'));
  });

  it('Remote desktop that is on but not running says it starts again when asked', async () => {
    server.desktop = { enabled: true, running: false };
    await openVmSettings();
    expect($('[data-card="screen"]').textContent).toContain('On, but not running yet');
  });
});

describe('backups', () => {
  it('with no plan: Use the recommended plan opens the editor filled in, and the plan becomes the one for new machines', async () => {
    await openVmSettings();
    expect($('[data-card="backups"]').textContent).toContain('None yet');
    expect($('[data-card="backups"]').textContent).toContain('1 machine has no backup ›');
    $('button[data-set="recommend"]').click();
    expect(plansOpened).toHaveBeenCalledTimes(1);
    const [plan, data, vm, after, draft] = plansOpened.mock.calls[0];
    expect(plan).toBeNull();
    expect(vm).toBeNull();
    expect(data.available).toBe(true);
    expect(draft).toMatchObject({ schedule: 'weekly', hour: 3, keep: { weekly: 4 }, vms: ['vm-a', 'vm-b'] });
    server.plans = { ...server.plans, plans: [{ id: 'aaaaaaaaaaaa', name: draft.name, machines: [] }] };
    await after({ name: draft.name });
    expect(api.put).toHaveBeenCalledWith('/api/vms/household', { backup_plan: 'aaaaaaaaaaaa' });
  });

  it('where plans can’t run, the button is off and says why', async () => {
    server.plans = { plans: [], available: false, why_not: 'Needs Kiboto OS.' };
    await openVmSettings();
    const btn = /** @type {HTMLButtonElement} */ ($('button[data-set="recommend"]'));
    expect(btn.disabled).toBe(true);
    expect(btn.title).toBe('Needs Kiboto OS.');
  });

  it('with plans: a select picks the plan new machines join; the no-backup line opens that machine', async () => {
    server.house = { ...HOUSE(), plans: [{ id: 'bbbbbbbbbbbb', name: 'Nightly' }] };
    await openVmSettings();
    change($('select[data-house="backup_plan"]'), 'bbbbbbbbbbbb');
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vms/household', { backup_plan: 'bbbbbbbbbbbb' }));
    await vi.waitFor(() => expect($('button[data-set="nobackup"]')).not.toBeNull());
    $('button[data-set="nobackup"]').click();
    expect(pageOpened).toHaveBeenCalledWith('vm-b', 'backups');
    expect($('#vm-settings').hidden).toBe(true);
  });
});

describe('header and rights', () => {
  it('Check again asks the server afresh and shows the new answer', async () => {
    await openVmSettings();
    expect($('#vmset-kvm').textContent).toContain('not loaded');
    expect($('#vmset-kvm').dataset.tone).toBe('warn');
    $('button[data-set="kvm"]').click();
    await vi.waitFor(() => expect($('#vmset-kvm').textContent).toContain('Fast: hardware virtualization is on'));
    expect(api.get).toHaveBeenCalledWith('/api/vms/kvm/diagnose');
  });

  it('Show advanced swaps the note for the host facts', async () => {
    vmState.telemetry = {
      kvm: { substate: 'active' },
      cpu_capacity: { host_threads: 8 },
      vhost_net: true,
      bridges: ['br0'],
    };
    await openVmSettings();
    expect(document.querySelector('[data-card="advanced"]')).toBeNull();
    expect($('.vmset-note').textContent).toContain('Show advanced');
    change($('input[data-set="advanced"]'), true);
    const adv = $('[data-card="advanced"]');
    expect(adv.textContent).toContain('Processor threads');
    expect(adv.textContent).toContain('eth0');
    expect(adv.textContent).toContain('Graphics and other cards kept for machines');
    expect(adv.textContent).toContain('USB rule');
    change($('input[data-set="advanced"]'), false);
    expect(document.querySelector('[data-card="advanced"]')).toBeNull();
  });

  it('an account that may only look sees the cards with every control off, and Back returns', async () => {
    as(LOOKER);
    expect(mayShareScreens()).toBe(false);
    await openVmSettings();
    const controls = [
      ...document.querySelectorAll('#vm-settings [data-house], #vm-settings input[data-set="desktop"]'),
    ];
    expect(controls.length).toBeGreaterThan(5);
    for (const c of controls) expect(/** @type {HTMLInputElement} */ (c).disabled).toBe(true);
    expect(/** @type {HTMLElement} */ (controls[0]).title).toBe('Only administrators can change this.');
    expect(api.get).not.toHaveBeenCalledWith('/api/console-share/settings');
    expect(document.querySelector('button[data-set="order"]')).toBeNull();
    expect(document.querySelector('button[data-set="recommend"]')).toBeNull();
    expect($('#vm-settings').textContent).toContain('You can look at the machines and these settings.');
    $('[data-set-back]').click();
    expect($('#vm-settings').hidden).toBe(true);
    expect($('#vm-lib').hidden).toBe(false);
  });

  it('before the server answers, the page says it is reading', () => {
    expect(String(householdHtml({}, true, true))).toContain('Reading the settings…');
  });
});
