/** Light machines (LXC containers, Kiboto OS): the Machines settings switch, "New machine" asking
 *  which kind only when they are on for an administrator, the new light machine's form and its
 *  settings, and their tiles in the library with a "Container" badge and their actions. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { initVmManager, loadVmDashboard, applySearch, refreshLight } from '../components/vm-manager.js';
import { api } from '../api.js';
import { showConfirmToast, showDangerConfirm, showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { householdHtml, openVmSettings, closeVmSettings } from '../components/vm/settings-page.js';
import { lightCard } from '../components/vm/lxc-settings.js';
import { html } from '../html.js';
import {
  bodyOf,
  codeOf,
  formHtml,
  formProblem,
  formState,
  memoryWords,
  nameProblem,
  openLightForm,
  openNewChoice,
  readForm,
  refusalWords,
  shareRows,
  suggestName,
  systemName,
  systemStepHtml,
  targetFor,
} from '../components/vm/lxc-form.js';
import {
  drawContainers,
  keptWords,
  lightBadge,
  lightCardHtml,
  lightItems,
  lightLine,
  lightMain,
  refreshContainers,
  runLight,
} from '../components/vm/lxc-cards.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true) },
}));

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

vi.mock('../components/vm/create-wizard.js', () => ({ openVmCreateWizard: vi.fn() }));
import { openVmCreateWizard } from '../components/vm/create-wizard.js';

const CHOICES = {
  images: [
    { distro: 'debian', release: 'trixie', label: 'Debian 13 (trixie)', serial: '20261218_05:24' },
    { distro: 'alpine', release: '3.21', label: 'Alpine 3.21', serial: '20261218_01:00' },
  ],
  images_error: '',
  pools: [
    { pool: 'tank', path: '/mnt/tank', space: { free: 500 * 1024 ** 3 } },
    { pool: 'Den', path: '/mnt/den' },
  ],
  networks: [
    { id: 'nat', kind: 'nat' },
    { id: 'br0', kind: 'home' },
  ],
  host_threads: 8,
  memory_mb_max: 16384,
  shares: [
    { path: '/mnt/tank/media', name: 'media' },
    { path: '/mnt/tank/photos', name: 'family photos' },
  ],
};

const WEB = {
  name: 'web-1',
  distro: 'debian',
  release: 'trixie',
  state: 'running',
  error: '',
  cpus: 2,
  memory_mb: 1024,
  network: 'nat',
  network_view: { mode: 'nat', bridge: null, chosen: 'nat', fell_back: false },
  pool: '/mnt/tank',
  shares: [{ path: '/mnt/tank/media', target: 'media', read_only: true }],
  nesting: false,
  autostart: false,
  ips: ['192.0.2.12'],
};
const OFF = { ...WEB, name: 'db', distro: 'alpine', release: '3.21', state: 'stopped', ips: [], shares: [] };
const NEW = { ...OFF, name: 'fresh', state: 'creating' };
const BAD = { ...OFF, name: 'broken', state: 'failed', error: 'The download was not signed.' };

let answer = { here: true, on: true, containers: [WEB, OFF] };
let house = { settings: { containers: false, network: 'private' }, containers_here: true };

function routes(url) {
  if (url === '/api/containers') return Promise.resolve(answer);
  if (url === '/api/containers/choices') return Promise.resolve(CHOICES);
  if (url === '/api/vms/household') return Promise.resolve(house);
  if (url === '/api/vms/telemetry') return Promise.resolve({ kvm: { state: 'active' } });
  return Promise.resolve([]);
}
const flush = async (n = 6) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const input = (sel) => /** @type {HTMLInputElement} */ (document.querySelector(sel));
const click = (sel) => $(sel).click();

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockReset();
  api.get.mockImplementation(routes);
  api.post.mockReset();
  api.post.mockResolvedValue({ ...NEW });
  api.patch.mockReset();
  api.patch.mockResolvedValue({ ...WEB });
  api.delete.mockReset();
  api.delete.mockResolvedValue({ deleted: true, kept: '' });
  api.put.mockReset();
  document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
  window._vmManagerInitialized = false;
  vmState.loaded = false;
  vmState.list = [];
  vmState.lxc = null;
  vmState.lxcNames = [];
  vmState.homeForNew = false;
  answer = { here: true, on: true, containers: [WEB, OFF] };
  house = { settings: { containers: false, network: 'private' }, containers_here: true };
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
});

afterEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = undefined;
  vi.useRealTimers();
});

describe('the rules of the form', () => {
  it('takes the server’s names and suggests a free one', () => {
    expect(nameProblem('web-1')).toBe('');
    expect(nameProblem('a')).toBe('');
    for (const bad of ['', 'Web', '-web', 'web-', 'web_1', 'a'.repeat(41)]) expect(nameProblem(bad)).toMatch(/1 to 40/);
    expect(nameProblem('web-1', ['web-1'])).toMatch(/exists already/);
    expect(suggestName('debian', ['debian-1'])).toBe('debian-2');
    expect(suggestName('', [])).toBe('light-1');
    expect(suggestName('Rocky Linux!', [])).toBe('rocky-linux-1');
  });

  it('names systems, memory and the folder inside plainly', () => {
    expect(systemName({ distro: 'debian', release: 'trixie' })).toBe('Debian trixie');
    expect(systemName({ distro: 'rockylinux', release: '9' })).toBe('Rocky Linux 9');
    expect(systemName({ distro: 'gentoo' })).toBe('Gentoo');
    expect(systemName({})).toBe('');
    expect(memoryWords(512)).toBe('512 MB');
    expect(memoryWords(1536)).toBe('1.5 GB');
    expect(targetFor('family photos')).toBe('family-photos');
    expect(targetFor('..')).toBe('share');
  });

  it('starts a new one off: private network, no Docker, not with the NAS, the first system and pool', () => {
    vmState.lxcNames = ['debian-1'];
    const f = formState(CHOICES);
    expect(f).toMatchObject({ name: 'debian-2', image: 0, pool: '/mnt/tank', cpus: 2, memory_mb: 1024 });
    expect(f).toMatchObject({ network: 'nat', shares: [], nesting: false, autostart: false });
    vmState.homeForNew = true;
    expect(formState(CHOICES).network).toBe('br0'); // the household gives new machines the home network
    expect(formState({}).image).toBe(-1);
    const own = formState(CHOICES, { ...WEB, cpus: 99, memory_mb: 99999, nesting: true });
    expect(own).toMatchObject({ cpus: 8, memory_mb: 16384, network: 'nat', nesting: true });
    expect(own.shares).toEqual([{ path: '/mnt/tank/media', target: 'media', read_only: true }]);
  });

  it('takes Companion’s one place, Kiboto’s data folder (path ""), and sends it', () => {
    const one = { ...CHOICES, pools: [{ pool: 'data', path: '', space: null }] };
    const f = formState(one);
    expect(f.pool).toBe('');
    expect(formProblem(f, one, true)).toBe('');
    expect(bodyOf(f, one, true).pool).toBe('');
    expect(formProblem(f, { ...one, pools: [] }, true)).toBe('Choose a pool for its disk first.');
    const div = document.createElement('div');
    div.innerHTML = String(formHtml(f, one, true));
    const opt = /** @type {HTMLInputElement} */ (div.querySelector('input[name="vmlx-pool"]'));
    expect([opt.value, opt.checked]).toEqual(['', true]);
    expect(opt.closest('.vmlx-opt').textContent).toContain('Kiboto’s data folder');
    expect(opt.closest('.vmlx-opt').textContent).toContain('Free space not read yet');
  });

  it('lists the folders offered, read-only unless the light machine has one writable, and its own extra ones', () => {
    const f = formState(CHOICES, {
      ...WEB,
      shares: [
        { path: '/mnt/tank/photos', target: 'pics', read_only: false },
        { path: '/mnt/other/old', target: 'old', read_only: true },
      ],
    });
    expect(shareRows(f, CHOICES)).toEqual([
      { path: '/mnt/tank/media', name: 'media', on: false, target: 'media', ro: true },
      { path: '/mnt/tank/photos', name: 'family photos', on: true, target: 'pics', ro: false },
      { path: '/mnt/other/old', name: 'old', on: true, target: 'old', ro: true },
    ]);
  });

  it('refuses an unfinished form with words, and sends the contract’s fields', () => {
    const f = formState(CHOICES);
    expect(formProblem({ ...f, name: 'X' }, CHOICES, true)).toMatch(/lowercase/);
    expect(formProblem({ ...f, image: 5 }, CHOICES, true)).toBe('Choose a system first.');
    expect(formProblem({ ...f, pool: '' }, CHOICES, true)).toBe('Choose a pool for its disk first.');
    const two = [
      { path: '/a', target: 'x', read_only: true },
      { path: '/b', target: 'x', read_only: true },
    ];
    expect(formProblem({ ...f, shares: two }, CHOICES, true)).toMatch(/same name inside/);
    expect(formProblem({ ...f, shares: [{ path: '/a', target: '', read_only: true }] }, CHOICES, false)).toMatch(
      /a name inside/
    );
    expect(formProblem(f, CHOICES, true)).toBe('');
    expect(bodyOf({ ...f, image: 1 }, CHOICES, true)).toEqual({
      name: f.name,
      distro: 'alpine',
      release: '3.21',
      serial: '20261218_01:00',
      pool: '/mnt/tank',
      cpus: 2,
      memory_mb: 1024,
      network: 'nat',
      shares: [],
      nesting: false,
      autostart: false,
    });
    expect(Object.keys(bodyOf(f, CHOICES, false)).sort()).toEqual([
      'autostart',
      'cpus',
      'memory_mb',
      'nesting',
      'network',
      'shares',
    ]);
  });

  it('reads the server’s codes wherever they are', () => {
    // Kiboto's error body: {error: <slug>, detail: <English>, code: <HTTP status>}
    expect(codeOf({ body: { error: 'lxc_name_taken', detail: 'Taken.', code: 409 } })).toBe('lxc_name_taken');
    expect(codeOf({ body: { code: 409 } })).toBe('');
    expect(codeOf(null)).toBe('');
    expect(refusalWords({ body: { error: 'lxc_name_taken', code: 409 } })).toMatch(/exists already/);
    expect(refusalWords({ body: { error: 'lxc_off', code: 409 } })).toMatch(/turned off/);
    expect(refusalWords({ body: { error: 'lxc_refused', code: 400 }, detail: 'No room on tank.' })).toBe(
      'No room on tank.'
    );
  });
});

describe('the form’s markup', () => {
  const box = (markup) => {
    const div = document.createElement('div');
    div.innerHTML = String(markup);
    document.body.appendChild(div);
    return div;
  };

  it('draws the systems as tiles with their version, a note and the download, and what Kiboto will do', () => {
    const el = box(systemStepHtml(formState(CHOICES), CHOICES));
    const tiles = [...el.querySelectorAll('[data-image]')];
    expect(tiles.map((b) => b.querySelector('strong').textContent)).toEqual(['Debian', 'Alpine']);
    expect(tiles.map((b) => b.querySelector('.vmcr-ver').textContent)).toEqual(['13 (trixie)', '3.21']);
    expect(tiles.map((b) => b.getAttribute('aria-pressed'))).toEqual(['true', 'false']);
    expect(tiles[1].querySelector('.vmcr-note').textContent).toBe('Tiny, starts in a blink · About 3 MB');
    expect([...el.querySelectorAll('.vmcr-will li')].map((li) => li.textContent)).toEqual([
      'Download Debian 13 (trixie) (about 100 MB)',
      'Check its signature, so only the genuine image is used',
      'Unpack it onto tank',
      'Leave it off, ready to start from its tile',
    ]);
    expect(el.querySelector('[style]')).toBeNull();
  });

  it('has the name, pool, size, network, folders, and Advanced folded with Docker off', () => {
    const el = box(formHtml(formState(CHOICES), CHOICES, true));
    expect(el.querySelector('#vmlx-name')).not.toBeNull();
    expect(el.querySelector('#vmlx-name-rule').textContent).toContain('Lowercase letters');
    expect(
      [...el.querySelectorAll('input[name="vmlx-pool"]')].map((i) => i.closest('.vmlx-opt').textContent.trim())
    ).toEqual(['tank500 GB free', 'DenFree space not read yet']);
    expect(el.querySelector('input[name="vmlx-pool"]:checked').value).toBe('/mnt/tank');
    // memory moves in steps: 256 MB, 512 MB, 1, 2, 4, 8 GB, 16 GB (the most), at 1 GB
    const mem = input('#vmlx-mem');
    expect(mem.dataset.steps).toBe('256,512,1024,2048,4096,8192,16384');
    expect([mem.value, $('#vmlx-mem-out').textContent]).toEqual(['2', '1 GB']);
    expect([...el.querySelectorAll('.vmlx-size .vmlx-marks')[1].children].map((m) => m.textContent)).toEqual([
      '',
      '512 MB',
      '1 GB',
      '2 GB',
      '4 GB',
      '8 GB',
      '16 GB',
    ]);
    expect(input('#vmlx-cpu').max).toBe('8');
    expect([...el.querySelectorAll('input[name="vmlx-net"]')].map((i) => i.value)).toEqual(['nat', 'br0']);
    expect(el.querySelector('input[name="vmlx-net"]:checked').value).toBe('nat');
    expect(el.textContent).toContain('Private network');
    const adv = /** @type {HTMLDetailsElement} */ (el.querySelector('details.vmlx-adv'));
    expect(adv.open).toBe(false);
    expect(/** @type {HTMLInputElement} */ (el.querySelector('#vmlx-nesting')).checked).toBe(false);
    expect(adv.textContent).toContain('weakens the wall');
    expect(/** @type {HTMLInputElement} */ (el.querySelector('#vmlx-auto')).checked).toBe(false);
    // a folder offered is not given yet; when ticked it is read-only unless changed
    const rows = el.querySelectorAll('[data-share-row]');
    expect(rows.length).toBe(2);
    expect(/** @type {HTMLInputElement} */ (rows[0].querySelector('[data-share-on]')).checked).toBe(false);
    expect(/** @type {HTMLElement} */ (rows[0].querySelector('.vmlx-share-more')).hidden).toBe(true);
    expect(/** @type {HTMLInputElement} */ (rows[0].querySelector('[data-share-ro]')).checked).toBe(true);
    expect(rows[1].querySelector('.vmlx-path').getAttribute('title')).toBe('/mnt/tank/photos');
    expect(el.querySelector('[style]')).toBeNull();
  });

  it('says plainly when the list of systems could not be read', () => {
    const none = { ...CHOICES, images: [], images_error: 'The signature did not match.' };
    const el = box(systemStepHtml(formState(none), none));
    expect(el.querySelector('[role="alert"]').textContent).toBe(
      'The list of systems could not be read: The signature did not match.'
    );
    expect(el.querySelector('[data-image]')).toBeNull();
  });

  it('shows no name, system or pool in a light machine’s settings, and says changes come at the next start', () => {
    const el = box(formHtml(formState(CHOICES, { ...WEB, nesting: true }), CHOICES, false));
    expect(el.querySelector('#vmlx-name')).toBeNull();
    expect(el.querySelector('#vmlx-image')).toBeNull();
    expect(el.textContent).toContain('Changes apply the next time it starts.');
    expect(/** @type {HTMLDetailsElement} */ (el.querySelector('details.vmlx-adv')).open).toBe(true);
  });

  it('reads back what is on screen', () => {
    const f = formState(CHOICES);
    const el = box(html`${systemStepHtml(f, CHOICES)}${formHtml(f, CHOICES, true)}`);
    input('#vmlx-name').value = ' web-2 ';
    el.querySelector('[data-image="0"]').setAttribute('aria-pressed', 'false');
    el.querySelector('[data-image="1"]').setAttribute('aria-pressed', 'true');
    input('input[name="vmlx-pool"][value="/mnt/den"]').checked = true;
    input('#vmlx-cpu').value = '4';
    input('#vmlx-mem').value = '3';
    input('input[name="vmlx-net"][value="br0"]').checked = true;
    const row = el.querySelectorAll('[data-share-row]')[1];
    /** @type {HTMLInputElement} */ (row.querySelector('[data-share-on]')).checked = true;
    /** @type {HTMLInputElement} */ (row.querySelector('[data-share-ro]')).checked = false;
    input('#vmlx-nesting').checked = true;
    input('#vmlx-auto').checked = true;
    expect(readForm(el, f)).toMatchObject({
      name: 'web-2',
      image: 1,
      pool: '/mnt/den',
      cpus: 4,
      memory_mb: 2048,
      network: 'br0',
      shares: [{ path: '/mnt/tank/photos', target: 'family-photos', read_only: false }],
      nesting: true,
      autostart: true,
    });
  });
});

describe('making and changing a light machine', () => {
  it('creates one with POST /api/containers and says it takes a minute', async () => {
    const done = vi.fn();
    await openLightForm({ onDone: done });
    expect($('#modal-vm-lxc').textContent).toContain('New light machine');
    // first the systems and the Express setup; Customize first shows the rest
    expect($('[data-lx-step="1"]').getAttribute('aria-current')).toBe('step');
    expect($('.vmcr-x-slot').textContent).toContain('debian-1');
    expect($('[data-lx="back"]').hidden).toBe(true);
    click('[data-lx="customize"]');
    expect($('[data-lx-step="2"]').getAttribute('aria-current')).toBe('step');
    expect($('[data-lx="customize"]').hidden).toBe(true);
    input('#vmlx-name').value = 'web-2';
    input('#vmlx-mem').value = '1';
    input('#vmlx-mem').dispatchEvent(new Event('input', { bubbles: true }));
    expect($('#vmlx-mem-out').textContent).toBe('512 MB');
    input('#vmlx-cpu').value = '1';
    input('#vmlx-cpu').dispatchEvent(new Event('input', { bubbles: true }));
    expect($('#vmlx-cpu-out').textContent).toBe('1 processor');
    click('[data-lx="go"]');
    await flush();
    expect(api.post).toHaveBeenCalledWith(
      '/api/containers',
      expect.objectContaining({ name: 'web-2', distro: 'debian', memory_mb: 512, cpus: 1, nesting: false })
    );
    expect(showToast).toHaveBeenCalledWith('web-2 is being made. It is ready in a minute or two.', 'success');
    expect($('#modal-vm-lxc')).toBeNull();
    expect(done).toHaveBeenCalled();
  });

  it('keeps the form open with the problem: a bad name before sending, a taken one after', async () => {
    await openLightForm();
    click('[data-lx="customize"]');
    input('#vmlx-name').value = 'Web 2';
    input('#vmlx-name').dispatchEvent(new Event('input', { bubbles: true }));
    // said as it is typed, with the rule in words
    expect(input('#vmlx-name').getAttribute('aria-invalid')).toBe('true');
    expect($('#vmlx-name-rule .vmlx-name-bad')).not.toBeNull();
    click('[data-lx="go"]');
    await flush();
    expect(api.post).not.toHaveBeenCalled();
    expect($('.vmx-wiz-problem').hidden).toBe(false);
    input('#vmlx-name').value = 'web-1';
    api.post.mockRejectedValueOnce(Object.assign(new Error('409'), { body: { error: 'lxc_name_taken', code: 409 } }));
    click('[data-lx="go"]');
    await flush();
    expect($('.vmx-wiz-problem').textContent).toMatch(/exists already/);
    expect(/** @type {HTMLButtonElement} */ ($('[data-lx="go"]')).disabled).toBe(false);
    click('[data-lx="back"]');
    expect($('[data-image]')).not.toBeNull();
  });

  it('creates straight from the first step, and picks a name for the system chosen', async () => {
    await openLightForm();
    click('[data-image="1"]');
    expect($('[data-image="1"]').getAttribute('aria-pressed')).toBe('true');
    expect($('.vmcr-x-slot').textContent).toContain('alpine-1');
    expect($('.vmcr-x-slot').textContent).toContain('tank has 500 GB free');
    click('[data-lx="go"]');
    await flush();
    expect(api.post).toHaveBeenCalledWith(
      '/api/containers',
      expect.objectContaining({ name: 'alpine-1', distro: 'alpine', release: '3.21', pool: '/mnt/tank' })
    );
  });

  it('shows a folder’s name inside and Read-only only once it is switched on', async () => {
    await openLightForm();
    click('[data-lx="customize"]');
    const row = $('[data-share-row="1"]');
    const on = /** @type {HTMLInputElement} */ (row.querySelector('[data-share-on]'));
    on.click();
    expect(/** @type {HTMLElement} */ (row.querySelector('.vmlx-share-more')).hidden).toBe(false);
    expect(row.classList.contains('is-on')).toBe(true);
    expect(document.activeElement).toBe(row.querySelector('[data-share-target]'));
    on.click();
    expect(/** @type {HTMLElement} */ (row.querySelector('.vmlx-share-more')).hidden).toBe(true);
  });

  it('says so when the choices cannot be read, and opens nothing', async () => {
    api.get.mockImplementation((url) =>
      url === '/api/containers/choices' ? Promise.reject(new Error('Not on this system')) : routes(url)
    );
    expect(await openLightForm()).toBeNull();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('Not on this system'), 'error');
  });

  it('changes one’s settings with PATCH and says when they apply', async () => {
    const done = vi.fn();
    await openLightForm({ ct: WEB, onDone: done });
    expect($('#modal-vm-lxc').textContent).toContain('Settings of web-1');
    input('#vmlx-auto').checked = true;
    click('[data-lx="go"]');
    await flush();
    expect(api.patch).toHaveBeenCalledWith(
      '/api/containers/web-1',
      expect.objectContaining({
        autostart: true,
        shares: [{ path: '/mnt/tank/media', target: 'media', read_only: true }],
      })
    );
    expect(showToast).toHaveBeenCalledWith('Saved. The changes apply the next time web-1 starts.', 'success');
    expect(done).toHaveBeenCalled();
  });

  it('asks which kind of machine and opens that one', () => {
    const open = { vm: vi.fn(), light: vi.fn() };
    openNewChoice(open);
    expect($('#modal-vm-kind').textContent).toContain('Light machine (container)');
    click('#modal-vm-kind [data-kind="light"]');
    expect(open.light).toHaveBeenCalled();
    expect($('#modal-vm-kind')).toBeNull();
    openNewChoice(open);
    click('#modal-vm-kind [data-kind="vm"]');
    expect(open.vm).toHaveBeenCalled();
    // the board's head: its title and a ✕, no window buttons; the title names the dialog
    openNewChoice(open);
    const kindWin = $('#modal-vm-kind .smart-modal-window');
    expect(kindWin.getAttribute('aria-labelledby')).toBe('modal-vm-kind-title');
    expect($('#modal-vm-kind-title').textContent).toBe('New machine');
    expect($('#modal-vm-kind .smart-modal-header')).toBeNull();
    click('#modal-vm-kind .vmx-close');
    expect($('#modal-vm-kind')).toBeNull();
  });
});

describe('a light machine’s tile', () => {
  it('says its state with a tone and words', () => {
    expect(lightBadge(WEB)).toEqual({ text: 'Running', tone: 'ok' });
    expect(lightBadge(OFF)).toEqual({ text: 'Off', tone: 'plain' });
    expect(lightBadge(NEW)).toEqual({ text: 'Being made', tone: 'warn' });
    expect(lightBadge(BAD)).toEqual({ text: 'Could not be made', tone: 'crit' });
    expect(lightBadge({ state: 'unknown' }).tone).toBe('warn');
  });

  it('shows the address while it runs, and the network', () => {
    expect(lightLine(WEB)).toBe('192.0.2.12 · private network');
    expect(lightLine(OFF)).toBe('private network');
    expect(lightLine({ ...WEB, network: 'br0', network_view: { mode: 'bridge', bridge: 'br0' } })).toBe(
      '192.0.2.12 · On your home network (br0)'
    );
  });

  it('offers what its state allows: no snapshots or backups, a desktop only when added', () => {
    const cmds = (ct) => lightItems(ct).map((i) => i.cmd);
    expect(cmds(WEB)).toEqual(['restart', 'force_off', 'desktop-add', 'settings', 'delete-why']);
    expect(cmds(OFF)).toEqual(['settings', 'delete']);
    expect(cmds(NEW)).toEqual([]);
    expect(cmds(BAD)).toEqual(['delete']);
    expect(cmds({ state: 'unknown' })).toEqual(['start', 'stop', 'force_off', 'settings', 'delete-why']);
    expect(String(lightMain(OFF))).toContain('data-ct-act="start"');
    expect(String(lightMain(WEB))).toContain('data-ct-act="stop"');
    expect(String(lightMain(BAD))).toContain('is-danger');
    expect(lightMain(NEW)).toBe('');
  });

  it('looks like a machine’s tile with a Container badge', () => {
    const div = document.createElement('div');
    div.innerHTML = String(lightCardHtml(WEB));
    const card = div.firstElementChild;
    expect(card.classList.contains('vmx-card')).toBe(true);
    expect(card.querySelector('.vmlx-badge').textContent).toBe('Container');
    expect(card.querySelector('.vmx-sub').textContent).toBe('Debian trixie2 CPU · 1 GB');
    expect(card.textContent).not.toMatch(/screen|Snapshot|Backup/i);
    div.innerHTML = String(lightCardHtml(NEW));
    expect(div.querySelector('progress')).not.toBeNull();
    expect([...div.querySelectorAll('.vmlx-psteps li')].map((li) => li.dataset.state)).toEqual(['now', 'now', 'next']);
    expect(div.querySelector('.vmlx-psteps').textContent).toContain('Download about 3 MB');
    div.innerHTML = String(lightCardHtml({ ...NEW, stage: 'unpack' }));
    expect([...div.querySelectorAll('.vmlx-psteps li')].map((li) => li.dataset.state)).toEqual(['done', 'done', 'now']);
    div.innerHTML = String(lightCardHtml(BAD));
    const why = div.querySelector('.vmx-problem.vmlx-why');
    expect(why.tagName).toBe('BUTTON');
    expect(why.textContent).toContain('The download did not pass its signature check');
    expect(why.textContent).toContain('Show details');
    div.innerHTML = String(lightCardHtml(OFF, false));
    expect(div.textContent).toContain('turned off in Machines settings');
    expect(div.querySelector('.vmx-menu-wrap, .vmx-main')).toBeNull();
  });
});

describe('the library with light machines', () => {
  it('opens an LXC shortcut on the requested card even after an earlier search', async () => {
    initVmManager();
    $('#vm-search').value = 'no-match';
    window.openVmManager(undefined, 'web-1');
    await vi.waitFor(() => expect(document.activeElement?.getAttribute('data-ct')).toBe('web-1'));
    expect($('#vm-search').value).toBe('');
    expect($('#vm-ct-grid [data-ct="web-1"]').hidden).toBe(false);
    expect(api.post).not.toHaveBeenCalled();
  });
  it('shows them after the machines for an administrator, and the search finds them', async () => {
    initVmManager();
    await loadVmDashboard();
    await vi.waitFor(() => expect(document.querySelectorAll('#vm-ct-grid [data-ct]').length).toBe(2));
    expect($('#vm-ct-grid').hidden).toBe(false);
    expect(vmState.lxc).toEqual({ here: true, on: true });
    expect(vmState.lxcNames).toEqual(['web-1', 'db']);
    const box = input('#vm-search');
    box.value = 'alpine';
    applySearch();
    expect($('#vm-ct-grid [data-ct="db"]').hidden).toBe(false);
    expect($('#vm-ct-grid [data-ct="web-1"]').hidden).toBe(true);
    // the 10-second refresh reads them again once some are shown
    api.get.mockClear();
    await refreshLight();
    await vi.waitFor(() => expect(api.get).toHaveBeenCalledWith('/api/containers'));
  });

  it('asks which kind on New machine only while they are on, else opens the virtual machine’s flow', async () => {
    initVmManager();
    await loadVmDashboard();
    await vi.waitFor(() => expect($('#vm-ct-grid [data-ct]')).not.toBeNull());
    click('#btn-vm-create');
    await vi.waitFor(() => expect($('#modal-vm-kind')).not.toBeNull());
    click('#modal-vm-kind [data-kind="vm"]');
    expect(openVmCreateWizard).toHaveBeenCalledTimes(1);
    answer = { here: true, on: false, containers: [] };
    await loadVmDashboard();
    await flush();
    expect($('#vm-ct-grid').hidden).toBe(true);
    click('#btn-vm-create');
    await flush();
    expect($('#modal-vm-kind')).toBeNull();
    expect(openVmCreateWizard).toHaveBeenCalledTimes(2);
  });

  it('never asks for them for someone who is not an administrator, nor elsewhere than Kiboto OS', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:manage'] };
    initVmManager();
    await loadVmDashboard();
    await flush();
    expect(api.get).not.toHaveBeenCalledWith('/api/containers');
    expect(vmState.lxc).toBeNull();
    click('#btn-vm-create');
    expect(openVmCreateWizard).toHaveBeenCalledTimes(1);
    /** @type {any} */ (globalThis).kibotoUser = undefined; // not known yet: not asked either
    await loadVmDashboard();
    await flush();
    expect(api.get).not.toHaveBeenCalledWith('/api/containers');
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
    answer = { here: false, on: false, containers: [] };
    await loadVmDashboard();
    await flush();
    expect(vmState.lxc).toEqual({ here: false, on: false });
    expect($('#vm-ct-grid [data-ct]')).toBeNull();
  });

  it('reads the list again while one is being made, and stops when it is ready', async () => {
    initVmManager();
    vmState.window.style.display = 'block';
    vi.useFakeTimers();
    drawContainers({ here: true, on: true, containers: [NEW] });
    expect($('#vm-ct-grid [data-ct="fresh"] progress')).not.toBeNull();
    answer = { here: true, on: true, containers: [{ ...NEW, state: 'stopped' }] };
    await vi.advanceTimersByTimeAsync(4100);
    expect(api.get).toHaveBeenCalledWith('/api/containers');
    expect($('#vm-ct-grid [data-ct="fresh"] progress')).toBeNull();
    api.get.mockClear();
    await vi.advanceTimersByTimeAsync(10000);
    expect(api.get).not.toHaveBeenCalled();
  });

  it('keeps a tile whose state did not change, and leaves the tiles alone when a read fails', async () => {
    initVmManager();
    drawContainers({ here: true, on: true, containers: [WEB] });
    const before = $('#vm-ct-grid [data-ct="web-1"]');
    drawContainers({ here: true, on: true, containers: [WEB] });
    expect($('#vm-ct-grid [data-ct="web-1"]')).toBe(before);
    api.get.mockRejectedValueOnce(new Error('down'));
    expect(await refreshContainers()).toBeNull();
    expect($('#vm-ct-grid [data-ct="web-1"]')).toBe(before);
    drawContainers({ here: false, containers: [WEB] });
    expect($('#vm-ct-grid').hidden).toBe(true);
  });
});

describe('a light machine’s actions', () => {
  beforeEach(() => {
    initVmManager();
    drawContainers({ here: true, on: true, containers: [WEB, OFF, BAD] });
    showConfirmToast.mockImplementation((_t, _m, ok, _c, opts) => ok(opts?.tick ? { ticked: true } : undefined));
    showDangerConfirm.mockImplementation((_t, _m, ok) => ok());
  });

  it('starts from its main button', async () => {
    click('#vm-ct-grid [data-ct="db"] [data-ct-act="start"]');
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/containers/db/start', {});
  });

  it('shuts down, turns off now and restarts after asking', async () => {
    runLight('web-1', 'stop');
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/containers/web-1/stop', { force: false });
    runLight('web-1', 'force_off');
    await flush();
    expect(showDangerConfirm).toHaveBeenCalled();
    expect(api.post).toHaveBeenCalledWith('/api/containers/web-1/stop', { force: true });
    runLight('web-1', 'restart');
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/containers/web-1/restart', {});
  });

  it('says why an action was refused', async () => {
    api.post.mockRejectedValueOnce(Object.assign(new Error('409'), { body: { error: 'lxc_off', code: 409 } }));
    runLight('db', 'start');
    await flush();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('turned off'), 'error');
  });

  it('deletes with "Keep its disk" and says where the disk stays', async () => {
    api.delete.mockResolvedValueOnce({ deleted: true, kept: '/mnt/tank/lxc/broken' });
    click('#vm-ct-grid [data-ct="broken"] [data-ct-act="delete"]');
    await flush();
    const opts = showConfirmToast.mock.calls.at(-1)[4];
    expect(opts.typeToConfirm).toBe('broken');
    expect(opts.tick.label).toBe('Keep its disk');
    expect(opts.tick.note(true)).toBe('Its disk stays on its pool.');
    expect(opts.tick.note(false)).toBe('');
    expect(api.delete).toHaveBeenCalledWith('/api/containers/broken?keep_disk=true');
    expect(showToast).toHaveBeenCalledWith('broken was deleted. Its disk stays in /mnt/tank/lxc/broken.', 'success');
    expect(keptWords('')).toBe('Its disk stays on its pool.');
  });

  it('deletes the disk too when it is not kept, and says when deleting failed', async () => {
    showConfirmToast.mockImplementation((_t, _m, ok) => ok({ ticked: false }));
    runLight('db', 'delete');
    await flush();
    expect(api.delete).toHaveBeenCalledWith('/api/containers/db?keep_disk=false');
    expect(showToast).toHaveBeenCalledWith('db was deleted.', 'success');
    api.delete.mockRejectedValueOnce(new Error('busy'));
    runLight('db', 'delete');
    await flush();
    expect(showToast).toHaveBeenCalledWith('Delete failed: busy', 'error');
  });

  it('opens its settings from the menu, and does nothing while light machines are off', async () => {
    runLight('web-1', 'settings');
    await vi.waitFor(() => expect($('#modal-vm-lxc-settings')).not.toBeNull());
    $('#modal-vm-lxc-settings [data-lxs="cancel"]').click();
    drawContainers({ here: true, on: false, containers: [WEB] });
    runLight('web-1', 'start');
    runLight('nobody', 'start');
    await flush();
    expect(api.post).not.toHaveBeenCalled();
  });
});

describe('the Machines settings switch', () => {
  it('shows only on Kiboto OS, off by default, and changes only for administrators', () => {
    const div = document.createElement('div');
    div.innerHTML = String(householdHtml({ house, light: lightCard }, true, true));
    const sw = /** @type {HTMLInputElement} */ (div.querySelector('input[data-house="containers"]'));
    expect(sw.checked).toBe(false);
    expect(sw.disabled).toBe(false);
    expect(div.textContent).toContain('Light machines (containers)');
    div.innerHTML = String(householdHtml({ house, light: lightCard }, false, true));
    expect(/** @type {HTMLInputElement} */ (div.querySelector('input[data-house="containers"]')).disabled).toBe(true);
    div.innerHTML = String(
      householdHtml({ house: { ...house, containers_here: false }, light: lightCard }, true, true)
    );
    expect(div.querySelector('input[data-house="containers"]')).toBeNull();
  });

  const cardOf = (h, admin = true) => {
    const div = document.createElement('div');
    div.innerHTML = String(householdHtml({ house: h, light: lightCard }, admin, true));
    return /** @type {HTMLElement | null} */ (div.querySelector('[data-card="light"]'));
  };
  const OS = { settings: { containers: false }, containers_here: true, containers_edition: 'os', containers_why: '' };
  const CHECKS = ['userns', 'cgroup', 'apparmor', 'idmap_tools', 'lxc_tools', 'image', 'net_admin'];
  const COMPANION_OK = {
    ...OS,
    containers_edition: 'companion',
    containers_checks: CHECKS.map((id) => ({ id, ok: true })),
  };
  const COMPANION_BAD = {
    ...COMPANION_OK,
    containers_here: false,
    containers_why: 'companion_setup',
    containers_checks: CHECKS.map((id) => ({ id, ok: !['userns', 'apparmor', 'net_admin'].includes(id) })),
  };

  it('Kiboto OS: the switch, with no Companion note', () => {
    const el = cardOf(OS);
    expect(el.querySelector('input[data-house="containers"]')).not.toBeNull();
    expect(el.textContent).not.toContain('Companion');
    expect(el.querySelector('a')).toBeNull();
  });

  it('Kiboto OS without the tools: that they come with the next update, no switch', () => {
    const el = cardOf({ ...OS, containers_here: false, containers_why: 'tools_missing' });
    expect(el.querySelector('input[data-house="containers"]')).toBeNull();
    expect(el.textContent).toContain('come with the next update');
  });

  it('Companion whose checks pass: the switch and the note that its own isolation is loosened', () => {
    const el = cardOf(COMPANION_OK);
    expect(el.querySelector('input[data-house="containers"]')).not.toBeNull();
    expect(el.textContent).toContain('loosen the isolation of its own container');
    expect(el.querySelector('ul')).toBeNull();
  });

  it('Companion whose checks fail: the reason, the link and what is not working, no switch', () => {
    const el = cardOf(COMPANION_BAD);
    expect(el.querySelector('input[data-house="containers"]')).toBeNull();
    expect(el.textContent).toContain('Light machines need extra lines in your compose file.');
    const link = /** @type {HTMLAnchorElement} */ (el.querySelector('a'));
    expect(link.textContent).toBe('How to turn them on');
    expect(link.href).toBe(
      'https://github.com/fr0styx/kiboto/blob/main/docs/INSTALLATION.md#light-machines-in-companion'
    );
    expect(link.target).toBe('_blank');
    expect(link.rel).toBe('noopener');
    expect([...el.querySelectorAll('li')].map((li) => li.textContent)).toEqual([
      'User namespaces: not working',
      'AppArmor profile: not working',
      'Making network devices: not working',
    ]);
    // someone who is not an administrator sees nothing of it
    expect(cardOf(COMPANION_BAD, false)).toBeNull();
    // an unknown check keeps its id
    const odd = cardOf({ ...COMPANION_BAD, containers_checks: [{ id: 'seccomp', ok: false }] });
    expect(odd.querySelector('li').textContent).toBe('seccomp: not working');
  });

  it('elsewhere: nothing, as before', () => {
    expect(
      cardOf({ settings: {}, containers_here: false, containers_edition: 'other', containers_why: '' })
    ).toBeNull();
    expect(cardOf({ ...OS, containers_here: false, containers_why: 'not_supported' })).toBeNull();
    expect(cardOf({ settings: {} })).toBeNull();
  });

  it('the page loads the card (and its words) only when it has something to say', async () => {
    initVmManager();
    await openVmSettings();
    await vi.waitFor(() => expect($('#vm-settings [data-card="light"]')).not.toBeNull());
    closeVmSettings();
    house = { settings: { containers: false }, containers_here: false, containers_edition: 'companion' };
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:manage'] };
    await openVmSettings();
    await vi.waitFor(() => expect($('#vm-settings [data-card="who"]')).not.toBeNull());
    expect($('#vm-settings [data-card="light"]')).toBeNull();
    closeVmSettings();
  });

  it('turns them on with PUT /api/vms/household and reads the library again', async () => {
    initVmManager();
    await openVmSettings();
    const sw = input('#vm-settings input[data-house="containers"]');
    api.put.mockResolvedValueOnce({ settings: { ...house.settings, containers: true } });
    api.get.mockClear();
    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vms/household', { containers: true }));
    await vi.waitFor(() => expect(api.get).toHaveBeenCalledWith('/api/containers'));
    // the reply left containers_here out: the switch stays
    await vi.waitFor(() => expect(input('#vm-settings input[data-house="containers"]').checked).toBe(true));
    closeVmSettings();
  });
});
