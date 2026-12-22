/** Why a light machine could not be made or did not start (lxcui-1): root's words told apart into
 *  plain sentences, the details sheet with its technical text, Copy, Try again and Delete, opened
 *  from the tile's red line (also by keyboard), and Try again with the same settings. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showConfirmToast, showToast } from '../toast.js';
import { copyText } from '../utils.js';
import { initVmManager } from '../components/vm-manager.js';
import { vmState } from '../components/vm/state.js';
import {
  failureKind,
  failureWords,
  makeAgain,
  openWhy,
  technicalOf,
  whyHtml,
  whyLineHtml,
} from '../components/vm/lxc-why.js';
import { drawContainers, runLight } from '../components/vm/lxc-cards.js';
import {
  downloadWords,
  expressChecks,
  imageTiles,
  memorySteps,
  nearestStep,
  networkWords,
  poolSpaceWords,
  progressHtml,
} from '../components/vm/lxc-new.js';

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

vi.mock('../utils.js', async (orig) => ({ ...(await orig()), copyText: vi.fn() }));

const ROOT_TOOL =
  'lxc-create failed: ERROR: Missing required tool: xz\nlxc-create: debian-1: lxccontainer.c: create_run_template: 1628 Failed to create container from template';
const BAD = {
  name: 'debian-1',
  distro: 'debian',
  release: 'trixie',
  state: 'failed',
  error: ROOT_TOOL,
  cpus: 2,
  memory_mb: 1024,
  network: 'nat',
  pool: '/mnt/tank',
  shares: [{ path: '/mnt/tank/media', target: 'media', read_only: true }],
  nesting: false,
  autostart: true,
  ips: [],
};
const OFF = { ...BAD, name: 'db', state: 'stopped', error: '' };
const CHOICES = {
  images: [
    { distro: 'debian', release: 'trixie', label: 'Debian 13 (trixie)', serial: '20261220_05:24' },
    { distro: 'alpine', release: '3.21', label: 'Alpine 3.21', serial: '20261220_01:00' },
  ],
  pools: [{ pool: 'tank', path: '/mnt/tank' }],
};

const flush = async (n = 8) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const click = (sel) => $(sel).click();

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockReset();
  api.get.mockImplementation((url) => {
    if (url === '/api/containers/choices') return Promise.resolve(CHOICES);
    if (url === '/api/containers') return Promise.resolve({ here: true, on: true, containers: [BAD, OFF] });
    return Promise.resolve([]);
  });
  api.post.mockReset();
  api.post.mockResolvedValue({});
  api.delete.mockReset();
  api.delete.mockResolvedValue({ deleted: true, kept: '' });
  copyText.mockReset();
  copyText.mockResolvedValue(undefined);
  document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
  window._vmManagerInitialized = false;
  vmState.loaded = false;
  vmState.list = [];
  vmState.lxc = null;
  vmState.lxcNames = [];
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
});

afterEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = undefined;
  delete (/** @type {any} */ (window).matchMedia);
});

describe('root’s words, told apart', () => {
  it('knows the failures of making one, and the start’s own', () => {
    const cases = [
      [ROOT_TOOL, 'tool'],
      ['sh: 1: xz: not found', 'tool'],
      ['write error: No space left on device', 'space'],
      ['A newer image of that system came out; choose it again', 'newer'],
      ['debian/sid is not in the signed image list', 'gone'],
      ['gpg: BAD signature from "Linux Containers"', 'signature'],
      ['urlopen error [Errno -3] Temporary failure in name resolution', 'offline'],
      ['HTTP Error 503: Service Unavailable', 'server'],
      ['The read operation timed out', 'server'],
      ['A light machine named web is already on that pool (kept from before)', 'kept'],
      ['A light machine named web is already there', 'taken'],
      ['32 light machines fit on one NAS', 'full'],
      ['/mnt/tank/old is not a shared folder here', 'folder'],
      ['lxc-start: web: network.c: Failed to create veth pair', 'network'],
      ['lxc-start: web: cgroups/cgfsng.c: Permission denied', 'rights'],
      ['something nobody has seen before', ''],
    ];
    for (const [text, kind] of cases) expect([text, failureKind(text)]).toEqual([text, kind]);
    // the downloads' failures come only from making one: a start's words are its own
    expect(failureKind('HTTP Error 503', 'start')).toBe('');
    expect(failureKind('Permission denied', 'start')).toBe('rights');
  });

  it('says each in a sentence with what to do, and an unknown one plainly', () => {
    expect(failureWords(ROOT_TOOL).what).toBe('This Kiboto is missing a tool that light machines need: xz.');
    expect(failureWords('Missing required tool').what).toBe('This Kiboto is missing a tool that light machines need.');
    expect(failureWords('No space left', 'create', { pool: 'tank' }).fix).toContain('on tank');
    expect(failureWords('No space left').fix).toBe('Free some space, or make it on another pool.');
    expect(failureWords('odd').what).toBe('Kiboto could not make it.');
    expect(failureWords('odd', 'start').what).toBe('Kiboto could not start it.');
    for (const text of [
      'newer image of that system came out',
      'not in the signed image list',
      'bad signature',
      'getaddrinfo failed',
      'connection refused',
      'already on that pool (kept from before)',
      'is already there',
      'light machines fit on one NAS',
      'is not a plain folder',
      'lxcbr0 is down',
      'newuidmap failed',
    ]) {
      const w = failureWords(text);
      expect([text, !!w.kind, w.what.length > 10, w.fix.length > 10]).toEqual([text, true, true, true]);
    }
  });

  it('draws the tile’s line as a button, and the details with root’s words to select', () => {
    const div = document.createElement('div');
    div.innerHTML = String(whyLineHtml(BAD, ROOT_TOOL));
    const line = div.querySelector('button.vmlx-why');
    expect(line.getAttribute('aria-haspopup')).toBe('dialog');
    expect(line.dataset.ctAct).toBe('why');
    div.innerHTML = String(whyHtml(BAD, ROOT_TOOL, 'create', true));
    expect(div.querySelector('.vmlx-why-state').textContent).toBe('debian-1 could not be made');
    expect(div.querySelector('pre.vmlx-why-pre').textContent).toBe(ROOT_TOOL);
    expect(div.querySelector('pre.vmlx-why-pre').getAttribute('tabindex')).toBe('0');
    div.innerHTML = String(whyHtml(BAD, '', 'start'));
    expect(div.querySelector('pre')).toBeNull();
    expect(div.querySelector('.vmlx-why-state')).toBeNull();
    expect(technicalOf({ body: { detail: 'root said' } })).toBe('root said');
    expect(technicalOf(new Error('plain'))).toBe('plain');
  });
});

describe('the details sheet', () => {
  it('copies root’s words, and says so when it could not', async () => {
    openWhy(BAD, { text: ROOT_TOOL });
    expect($('#modal-vm-lxc-why')).not.toBeNull();
    expect($('[data-why="retry"]')).toBeNull();
    expect($('[data-why="delete"]')).toBeNull();
    expect(document.activeElement).toBe($('[data-why="close"]'));
    click('[data-why="copy"]');
    await flush();
    expect(copyText).toHaveBeenCalledWith(ROOT_TOOL);
    expect(showToast).toHaveBeenCalledWith('The technical details are copied.', 'success');
    copyText.mockRejectedValueOnce(new Error('no'));
    click('[data-why="copy"]');
    await flush();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('could not be copied'), 'error');
    click('[data-why="close"]');
    expect($('#modal-vm-lxc-why')).toBeNull();
  });

  it('tries again and closes, or stays open with what went wrong; deletes', async () => {
    const retry = vi.fn().mockRejectedValueOnce(new Error('The pool is full.')).mockResolvedValueOnce(undefined);
    const remove = vi.fn();
    openWhy(BAD, { text: ROOT_TOOL, retry, remove });
    expect(document.activeElement).toBe($('[data-why="retry"]'));
    click('[data-why="retry"]');
    await flush();
    expect($('.vmlx-why-said').hidden).toBe(false);
    expect($('.vmlx-why-said').textContent).toBe('The pool is full.');
    click('[data-why="retry"]');
    await flush();
    expect($('#modal-vm-lxc-why')).toBeNull();
    openWhy(BAD, { text: ROOT_TOOL, retry, remove });
    click('[data-why="delete"]');
    expect(remove).toHaveBeenCalled();
    expect($('#modal-vm-lxc-why')).toBeNull();
  });

  it('is a sheet that names the machine on a phone', () => {
    /** @type {any} */ (window).matchMedia = () => ({ matches: true, addEventListener() {} });
    openWhy(BAD, { text: ROOT_TOOL, when: 'start' });
    expect($('#modal-vm-lxc-why .vmlx-why-state').textContent).toBe('debian-1 did not start');
  });
});

describe('Try again with the same settings', () => {
  it('forgets the failed one and makes it again from the newest build', async () => {
    await makeAgain(BAD);
    expect(api.delete).toHaveBeenCalledWith('/api/containers/debian-1?keep_disk=false');
    expect(api.post).toHaveBeenCalledWith('/api/containers', {
      name: 'debian-1',
      distro: 'debian',
      release: 'trixie',
      serial: '20261220_05:24',
      pool: '/mnt/tank',
      cpus: 2,
      memory_mb: 1024,
      network: 'nat',
      shares: [{ path: '/mnt/tank/media', target: 'media', read_only: true }],
      nesting: false,
      autostart: true,
    });
  });

  it('says why it can’t: the system is gone, or the server refused', async () => {
    await expect(makeAgain({ ...BAD, release: 'sid' })).rejects.toThrow('no longer offers');
    expect(api.delete).not.toHaveBeenCalled();
    api.post.mockRejectedValueOnce(Object.assign(new Error('409'), { body: { error: 'lxc_name_taken', code: 409 } }));
    await expect(makeAgain(BAD)).rejects.toThrow();
    api.get.mockRejectedValueOnce(new Error('offline'));
    await expect(makeAgain(BAD)).rejects.toThrow();
  });
});

describe('from the tile', () => {
  beforeEach(() => {
    initVmManager();
    drawContainers({ here: true, on: true, containers: [BAD, OFF] });
  });

  it('opens from the red line and from the card, and tries again from there', async () => {
    click('#vm-ct-grid [data-ct="debian-1"] .vmlx-why');
    expect($('#modal-vm-lxc-why').textContent).toContain('missing a tool');
    click('[data-why="close"]');
    click('#vm-ct-grid [data-ct="debian-1"] .vmx-card-head, #vm-ct-grid [data-ct="debian-1"]');
    expect($('#modal-vm-lxc-why')).not.toBeNull();
    click('[data-why="retry"]');
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/containers', expect.objectContaining({ name: 'debian-1' }));
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('debian-1 is being made'), 'success');
  });

  it('deletes from the sheet after asking', async () => {
    runLight('debian-1', 'why');
    click('[data-why="delete"]');
    expect(showConfirmToast).toHaveBeenCalled();
  });

  it('keeps a start that failed on the tile, and opens its details', async () => {
    api.post.mockRejectedValueOnce(
      Object.assign(new Error('502'), {
        body: { error: 'lxc_failed', detail: 'lxc-start: db: cgroups: Permission denied' },
      })
    );
    runLight('db', 'start');
    await flush();
    expect($('#modal-vm-lxc-why').textContent).toContain('did not start');
    expect($('#modal-vm-lxc-why').textContent).toContain('rights a light machine needs');
    expect($('#modal-vm-lxc-why [data-why="delete"]')).not.toBeNull();
    click('[data-why="close"]');
    expect($('#vm-ct-grid [data-ct="db"] .vmlx-why')).not.toBeNull();
    // Try again starts it: the red line goes
    click('#vm-ct-grid [data-ct="db"] .vmlx-why');
    click('[data-why="retry"]');
    await flush();
    expect(api.post).toHaveBeenLastCalledWith('/api/containers/db/start', {});
  });

  it('a refusal before starting stays a toast', async () => {
    api.post.mockRejectedValueOnce(Object.assign(new Error('409'), { body: { error: 'lxc_off', code: 409 } }));
    runLight('db', 'start');
    await flush();
    expect($('#modal-vm-lxc-why')).toBeNull();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('turned off'), 'error');
  });

  it('shows only the details while light machines are off', () => {
    drawContainers({ here: true, on: false, containers: [BAD] });
    runLight('debian-1', 'why');
    expect($('#modal-vm-lxc-why')).not.toBeNull();
    expect($('[data-why="retry"]')).toBeNull();
    expect($('[data-why="delete"]')).toBeNull();
  });
});

describe('the new light machine’s small parts', () => {
  it('sizes, tiles, memory steps, pools, networks and checks', () => {
    expect(downloadWords('alpine')).toBe('About 3 MB');
    expect(downloadWords('plan9', true)).toBe('about 100 MB');
    expect(imageTiles([{ distro: 'archlinux', release: 'current', label: 'Arch Linux' }])[0].version).toBe(
      'Rolling release'
    );
    expect(imageTiles(null)).toEqual([]);
    expect(memorySteps(6000)).toEqual([256, 512, 1024, 2048, 4096, 5120]);
    expect(memorySteps(4096, 1536)).toEqual([256, 512, 1024, 1536, 2048, 4096]);
    expect(nearestStep([256, 512, 1024], 900)).toBe(2);
    expect(poolSpaceWords({ space: { free: 2 * 1024 ** 3, total: 4 * 1024 ** 3, asleep: true } })).toBe(
      '2 GB free of 4 GB · Its drives are asleep'
    );
    expect(networkWords({ id: 'br1', kind: '' }).title).toBe('Bridge br1');
    const tight = expressChecks(CHOICES.images[0], { pool: 'tank', path: '/mnt/tank', space: { free: 1024 ** 3 } });
    expect(tight.map((c) => c.tone)).toContain('warn');
    const div = document.createElement('div');
    div.innerHTML = String(progressHtml({ distro: 'debian' }));
    expect(div.querySelector('[role="status"] progress').getAttribute('aria-label')).toBe(
      'Downloading and checking its system'
    );
  });
});
