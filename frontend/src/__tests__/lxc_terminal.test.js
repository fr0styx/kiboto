/**
 * Light machines' tiles (lxc-cards.js, lxc-desktop.js): the terminal opens in the Terminal app, Screen and the
 * desktop's actions, the Memory card's line; and the "Ask my password" switch (lxc-term-setting.js).
 */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { vmState } from '../components/vm/state.js';
import { drawContainers, lightItems, runLight } from '../components/vm/lxc-cards.js';
import { desktopItems, openAddDesktop } from '../components/vm/lxc-desktop.js';
import { flipAsk, withAsk } from '../components/vm/lxc-term-setting.js';
import { askElevationPassword } from '../components/elevation-password.js';
import { openVmConsole } from '../components/vm/console.js';
import { showToast } from '../toast.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn() },
}));
vi.mock('../components/elevation-password.js', () => ({
  askElevationPassword: vi.fn(),
  needsPassword: (err) => err.error === 'elevation_needs_password',
}));
vi.mock('../components/vm/console.js', async (actual) => ({ ...(await actual()), openVmConsole: vi.fn() }));
vi.mock('../toast.js', async (actual) => ({ ...(await actual()), showToast: vi.fn() }));

const $ = (sel) => document.querySelector(sel);
const lab = {
  name: 'lab',
  distro: 'debian',
  release: '13',
  terminal: true,
  state: 'running',
  cpus: 2,
  memory_mb: 1024,
  ips: ['192.0.2.12'],
  network_view: { mode: 'bridge', bridge: 'br0' },
  stats: { cpu_pct: 5.3, memory_bytes: 64 * 2 ** 20, limit_bytes: 512 * 2 ** 20 },
};
const desk = (d) => ({
  ...lab,
  desktop: { state: 'on', user: 'sam', step: 6, steps: 0, code: '', error: '', can: true, rdp: '', ...d },
});
const draw = (...containers) => drawContainers({ here: true, on: true, containers });
let opened;
let offOpen;
beforeEach(() => {
  vi.resetAllMocks();
  document.body.innerHTML =
    '<div id="vm-grid"></div><div id="vm-ct-grid"></div><div id="vm-summary"></div><div id="vm-empty-state"></div><div id="vm-mem-used"></div><div id="vm-mem-free"></div><div id="vm-mem-split"></div><div id="vm-seg-running"></div>';
  vmState.list = [];
  vmState.telemetry = {
    memory_budget: { total_host_ram_gb: 32, allocated_vm_ram_gb: 0, safe_max_vm_ram_gb: 28, safe_headroom_gb: 13 },
  };
  opened = [];
  offOpen = KibotoEventBus.on('app:open', (d) => opened.push(d));
});

afterEach(() => {
  offOpen?.();
  document.getElementById('vmlxd-add')?.remove();
  vmState.lightMachines = [];
  vmState.list = [];
  vmState.telemetry = null;
});

it('counts only confirmed states and says what full and light machines take, leaving out a zero part', () => {
  draw(lab);
  expect($('#vm-empty-state').hidden).toBe(true);
  expect($('#vm-mem-used').textContent).toBe('64 MB');
  expect($('#vm-mem-free').textContent).toBe('13 GB');
  expect($('#vm-mem-split').textContent).toBe('Light machines use 64 MB');
  expect($('.vmlx-usage').textContent).toBe('CPU 5.3% · RAM 64 MB of 512 MB');
  const node = $('[data-ct="lab"]');
  vmState.list = [{ state: 'stopped' }, { state: 'running', ram_gb: 4 }, { template: true, state: 'stopped' }];
  Object.assign(vmState.telemetry.memory_budget, { allocated_vm_ram_gb: 4, given_back_gb: 1 });
  draw(
    { ...lab, stats: { ...lab.stats, memory_bytes: 256 * 2 ** 20 } },
    { name: 'off', state: 'stopped' },
    { name: 'new', state: 'creating' },
    { name: 'bad', state: 'unknown' }
  );
  expect($('#vm-summary').textContent).toBe('2 running2 off');
  expect($('[data-ct="lab"]')).toBe(node);
  expect($('#vm-mem-used').textContent).toBe('3.25 GB');
  expect($('#vm-mem-split').textContent).toBe('Full machines hold 3 GB · Light machines use 256 MB');
  expect($('#vm-mem-split').textContent).not.toContain('VMs');
  draw({ ...lab, stats: {} });
  expect($('#vm-mem-used').textContent).toBe('—');
  vmState.list = [];
  draw();
  expect($('#vm-empty-state').hidden).toBe(false);
});

it('opens the terminal in the Terminal app with its button, never on the tile, a menu or a stopped machine', () => {
  draw({ ...lab, state: 'stopped' });
  runLight('lab', 'terminal');
  expect($('[data-ct-act="terminal"]')).toBeNull();
  expect(opened).toEqual([]);
  draw(lab);
  expect(lightItems(lab).map((i) => i.cmd)).toContain('stop');
  const twice = (selector) => $(selector).dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
  twice('.vmx-menu-btn');
  expect(opened).toEqual([]);
  twice('.vmx-screen'); // the tile opens its settings now, as a virtual machine's opens its page
  expect(opened).toEqual([]);
  $('[data-ct-act="terminal"]').click();
  expect(opened).toEqual([{ id: 'terminal', arg: { light: 'lab' } }]);
  expect(document.getElementById('vm-light-terminal')).toBeNull(); // the bare dialog is gone
  expect(api.post).not.toHaveBeenCalled();
});

it('offers a desktop only on running Debian and Ubuntu machines, and says why elsewhere', () => {
  expect(desktopItems(lab).map((i) => i.cmd)).toEqual(['desktop-add']);
  expect(desktopItems({ ...lab, distro: 'ubuntu' }).map((i) => i.cmd)).toEqual(['desktop-add']);
  const alpine = desktopItems({ ...lab, distro: 'alpine' });
  expect(alpine).toEqual([
    expect.objectContaining({ disabled: true, hint: 'Only Debian and Ubuntu machines can have one.' }),
  ]);
  expect(desktopItems({ ...lab, state: 'stopped' })).toEqual([]);
  expect(desktopItems(desk({})).map((i) => i.cmd)).toEqual(['desktop-remove']);
  expect(desktopItems(desk({ state: 'adding', step: 2 }))).toEqual([]);
  expect(lightItems(lab).map((i) => i.cmd)).toEqual(expect.arrayContaining(['desktop-add', 'settings']));
});

it('shows Screen first with a desktop, the Remote Desktop address on the home network, and Screen only otherwise', async () => {
  draw(desk({ rdp: '192.0.2.12:3389' }));
  const buttons = [...document.querySelectorAll('.vmx-actions button')].map((b) => b.textContent);
  expect(buttons).toEqual(['Screen', 'Open terminal']);
  expect($('.vmlxd-rdp').textContent).toContain('192.0.2.12:3389');
  expect($('.vmlxd-rdp').textContent).toContain('from your home network');
  const writeText = vi.fn(async () => {});
  vi.stubGlobal('navigator', { clipboard: { writeText } });
  $('[data-ct-act="desktop-copy"]').click();
  await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith('192.0.2.12:3389'));
  vi.unstubAllGlobals();
  api.post.mockResolvedValueOnce({ permit: 'p1' }); // the password remembered or not asked (lxcsec2.test.js)
  $('[data-ct-act="screen"]').click();
  await vi.waitFor(() =>
    expect(openVmConsole).toHaveBeenCalledWith('lxc-lab', 'lab', 'gui', { light: 'lab', permit: expect.any(Function) })
  );

  draw(desk({ rdp: '' }), { ...lab, name: 'web', network_view: { mode: 'nat' }, desktop: { state: 'none' } });
  expect($('[data-ct="lab"] .vmlxd-nat').textContent).toContain("can't reach the private network");
  expect($('[data-ct="lab"] .vmlxd-rdp')).toBeNull();
  expect($('[data-ct="web"] [data-ct-act="screen"]')).toBeNull();
  expect($('[data-ct="web"] .vmlxd-nat')).toBeNull();
});

it('shows the steps while a desktop is added, and why it failed with Try again', () => {
  draw(desk({ state: 'adding', step: 3, steps: 6 }));
  expect($('.vmlxd-phead').textContent).toContain('Step 3 of 6');
  expect($('[aria-current="step"]').textContent).toBe('Installing the desktop');
  expect(document.querySelectorAll('.vmlxd-steps li[data-state="done"]')).toHaveLength(2);
  expect($('[data-ct-act="screen"]')).toBeNull();
  draw(desk({ state: 'failed', code: 'no_network', was: 'add' }));
  expect($('[data-ct="lab"]').dataset.desktop).toBe('failed');
  expect($('.vmlxd-fail').textContent).toContain(
    'Could not add a desktop: lab could not reach its package servers. Check its network and try again.'
  );
  $('.vmlxd-fail [data-ct-act="desktop-add"]').click();
  expect($('#vmlxd-add')).not.toBeNull();
});

it('adds a desktop for a named user, never root, with matching passwords', async () => {
  const done = vi.fn();
  api.post.mockImplementation((url) => Promise.resolve(url.endsWith('/permit') ? { permit: 'p1' } : { job_id: 'j1' }));
  openAddDesktop(lab, done);
  expect($('#vmlxd-add .smart-modal-title').textContent).toBe('Add a desktop to lab');
  expect($('#vmlxd-add').textContent).toContain('from its own Debian packages');
  const set = (name, v) => {
    $(`#vmlxd-add [name="${name}"]`).value = v;
  };
  const add = () => $('#vmlxd-add [data-act="add"]').click();
  set('user', 'root');
  add();
  expect($('#vmlxd-add [role="alert"]').textContent).toContain('not root');
  set('user', 'sam');
  set('pw', 'one');
  set('pw2', 'two');
  add();
  expect($('#vmlxd-add [role="alert"]').textContent).toBe('The two passwords are not the same.');
  expect(api.post).not.toHaveBeenCalled();
  set('pw2', 'one');
  add();
  await vi.waitFor(() => expect(done).toHaveBeenCalled());
  expect(api.post).toHaveBeenCalledWith('/api/containers/lab/desktop', { user: 'sam', password: 'one', permit: 'p1' });
  expect($('#vmlxd-add')).toBeNull();
});

it('puts the password switch in the Light machines card for an administrator and asks the password to turn it off', async () => {
  const card = (id, title, body) => `<section data-card="${id}">${body}</section>`;
  const lightCard = (house, admin, h) => h.card('light', 'Light machines', '<p>switch</p>');
  const house = { containers_here: true, settings: { containers: true } };
  document.body.innerHTML = withAsk(lightCard, true)(house, true, { card });
  expect($('[data-set="light-ask"]').checked).toBe(true);
  expect($('#vmset-light-ask-label').textContent).toBe(
    'Ask my password for a light machine’s terminal, desktop and Screen'
  );
  expect(withAsk(lightCard, true)(house, false, { card })).not.toContain('light-ask');
  expect(withAsk(lightCard, null)(house, true, { card })).not.toContain('light-ask');
  expect(withAsk(lightCard, true)({ ...house, settings: {} }, true, { card })).not.toContain('light-ask');

  const input = $('[data-set="light-ask"]');
  input.checked = false;
  api.put.mockRejectedValueOnce({ error: 'elevation_needs_password', body: {} });
  askElevationPassword.mockResolvedValueOnce(null); // cancelled
  expect(await flipAsk(input)).toBe(false);
  expect(input.checked).toBe(true);
  input.checked = false;
  api.put.mockRejectedValueOnce({ error: 'elevation_needs_password', body: {} });
  askElevationPassword.mockImplementationOnce((body, send) => send({ current_password: 'example', mfa_code: '' }));
  api.put.mockResolvedValueOnce({ ask_password: false });
  expect(await flipAsk(input)).toBe(true);
  expect(api.put).toHaveBeenLastCalledWith('/api/terminal/light/settings', {
    ask_password: false,
    current_password: 'example',
    mfa_code: '',
  });
  expect(showToast).toHaveBeenLastCalledWith(
    'Light machine terminals, desktops and Screen no longer ask the password.',
    'success'
  );
});
