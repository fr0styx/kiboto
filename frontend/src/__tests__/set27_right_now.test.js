import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import indexHtml from '../../index.html?raw';

const lazyCss = readFileSync(resolve(__dirname, '..', 'styles/management-lazy.css'), 'utf8');
import { KibotoEventBus } from '../event-bus.js';
import { api } from '../api.js';
import {
  topApps,
  rightNowSentences,
  renderRightNow,
  installRightNow,
  runningJobs,
  refreshJobs,
  coresOf,
  shareOf,
  appUse,
  appLabel,
  loadCatalogNames,
  rightNowTiles,
  hottest,
  rate,
} from '../components/right-now.js';

const inspector = vi.hoisted(() => vi.fn());
vi.mock('../components/container-modal.js', () => ({ openContainerInspector: inspector }));

const DOCKER = [
  { name: 'jellyfin', state: 'running', cpu_pct: 61.2, mem_used: 512 * 1024 * 1024 },
  { name: 'kiboto', state: 'running', cpu_pct: 90, kiboto_own: true },
  { name: 'immich', state: 'running', cpu_pct: 3.1, mem_used: 900 * 1024 * 1024 },
  { name: 'old', state: 'exited', cpu_pct: 0 },
];

describe('Activity -> Right now (SET-27 Activity 3)', () => {
  it('lists the apps using the processor most, without Kiboto itself', () => {
    expect(topApps(DOCKER).map((c) => c.name)).toEqual(['jellyfin', 'immich']);
    expect(topApps(null)).toEqual([]);
  });

  it('says quiet, busy with which app, or just busy; memory and drives', () => {
    expect(rightNowSentences({ cpu: { util: 5 } })).toEqual(['Quiet.']);
    expect(rightNowSentences({ cpu: { util: 80 }, docker: DOCKER })[0]).toBe(
      'The processor is busy: jellyfin is using most of it.'
    );
    expect(rightNowSentences({ cpu: { util: 80 }, docker: [] })[0]).toBe('The processor is busy (80%).');
    expect(rightNowSentences({ cpu: { util: 5 }, mem: { pct: 95 } })).toContain('Memory is nearly full.');
    expect(rightNowSentences({ cpu: { util: 5 }, disks: [{ standby: true }, { standby: true }] })).toContain(
      'The drives are asleep.'
    );
    expect(rightNowSentences({ cpu: { util: 5 }, disks: [{ standby: false }, { standby: false }] })).toContain(
      'All 2 drives are awake.'
    );
    expect(
      rightNowSentences({ cpu: { util: 5 }, disks: [{ standby: false }, { standby: true }, { is_nvme: true }] })
    ).toContain('1 drive awake, 1 asleep.');
  });

  it('draws the sentence and the apps, and keeps current while on screen', () => {
    document.body.innerHTML = '<section id="right-now" hidden></section>';
    const mount = /** @type {HTMLElement} */ (document.getElementById('right-now'));
    expect(renderRightNow(mount, { cpu: { util: 80 }, docker: DOCKER }, [])).toBe(true); // no jobs: another test may have read some
    expect(mount.hidden).toBe(false);
    expect(mount.textContent).toContain('Apps by use');
    expect(mount.querySelectorAll('li').length).toBe(2);
    expect(mount.textContent).toContain('512 MB');
    expect(renderRightNow(null)).toBe(false);
    expect(installRightNow(mount)).toBe(true);
    Object.defineProperty(mount, 'offsetParent', { get: () => document.body });
    KibotoEventBus.emit('stats:updated', { cpu: { util: 1 } });
    expect(mount.textContent).toContain('Quiet.');
    expect(installRightNow(null)).toBe(false);
  });

  describe('running jobs (SET-27 rest)', () => {
    afterEach(() => {
      vi.restoreAllMocks();
      delete globalThis.openJobsCentre;
    });
    const JOBS = {
      active: [
        { id: '1', title: 'Backup', status: 'running', percent: 40 },
        { id: '2', title: 'Drive test', title_id: 'jobs.kind_smart_test', status: 'queued' },
        { id: '3', title: 'Scrub', status: 'running', percent: 66.7 },
        { id: '4', title: 'Old', status: 'done', percent: 100 },
      ],
      history: [],
    };

    it('keeps the running, waiting and paused jobs, most advanced first', () => {
      expect(runningJobs(JOBS).map((j) => j.id)).toEqual(['3', '1', '2']);
      expect(runningJobs(null)).toEqual([]);
      expect(runningJobs({ active: 'x' })).toEqual([]);
    });

    it('lists them with progress and opens the Jobs list', () => {
      document.body.innerHTML = '<section id="right-now" hidden></section>';
      const mount = /** @type {HTMLElement} */ (document.getElementById('right-now'));
      const open = vi.fn();
      globalThis.openJobsCentre = open;
      renderRightNow(mount, { cpu: { util: 1 } }, runningJobs(JOBS));
      expect(mount.textContent).toContain('3 jobs running');
      expect(mount.textContent).toContain('Scrub');
      expect(mount.textContent).toContain('67%');
      expect(mount.textContent).toContain('Waiting');
      /** @type {HTMLButtonElement} */ (mount.querySelector('.right-now-open')).click();
      expect(open).toHaveBeenCalled();
      renderRightNow(mount, { cpu: { util: 1 } }, []);
      expect(mount.textContent).not.toContain('running');
    });

    it('asks the server at most every 15 seconds and keeps the list on a failure', async () => {
      const get = vi.spyOn(api, 'get').mockResolvedValue(JOBS);
      const t0 = Date.now() + 60_000; // later than any fetch an earlier test started
      const first = await refreshJobs(t0);
      expect(first.length).toBe(3);
      await refreshJobs(t0 + 5_000);
      expect(get).toHaveBeenCalledTimes(1);
      get.mockRejectedValueOnce(new Error('down'));
      expect((await refreshJobs(t0 + 20_000)).length).toBe(3);
      expect(get).toHaveBeenCalledTimes(2);
    });
  });
});

describe('Right now at a glance', () => {
  it('shows processor, memory, drives and load as figures, with bars that warn when nearly full', () => {
    document.body.innerHTML = '<section id="right-now" hidden></section>';
    const mount = /** @type {HTMLElement} */ (document.getElementById('right-now'));
    renderRightNow(
      mount,
      {
        cpu: { util: 12.4, load_avg: [1, 2, 3] },
        mem: { pct: 93, used_gb: 29.8, total_gb: 32 },
        disks: [{ standby: false }, { standby: true }, { is_nvme: true }],
      },
      []
    );
    const tiles = [...mount.querySelectorAll('.right-now-tile')].map((t) => t.textContent);
    expect(tiles[0]).toBe('Processor12%');
    expect(tiles[1]).toBe('Memory93%29.8 of 32 GB');
    expect(tiles[2]).toBe('Drives1 / 2awake');
    expect(mount.querySelector('.right-now-tile .right-now-bar.is-bad')).not.toBeNull();
    expect(mount.querySelector('.right-now-line .right-now-dot')).not.toBeNull();
  });

  it('puts jobs and apps side by side, the button styled like the rest of Kiboto', () => {
    document.body.innerHTML = '<section id="right-now" hidden></section>';
    const mount = /** @type {HTMLElement} */ (document.getElementById('right-now'));
    globalThis.openJobsCentre = () => {};
    renderRightNow(mount, { cpu: { util: 1 }, docker: DOCKER }, [
      { id: 'j', title: 'Parity check', status: 'running', percent: 8 },
    ]);
    expect(mount.querySelectorAll('.right-now-cols > .right-now-panel').length).toBe(2);
    expect(mount.querySelector('.right-now-open').classList.contains('btn-pill-toggle')).toBe(true);
    expect(mount.querySelector('.right-now-jobs .right-now-bar')).not.toBeNull();
    delete globalThis.openJobsCentre;
  });
});

describe('Apps by use counts the processor like the rest of the page', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    delete globalThis.kibotoUser;
  });
  // Docker counts 100 % per core: on 8 cores these two use 4.8 and 3.9 cores beside a 70 % processor
  const BUSY = {
    cpu: { util: 70, cores: 8 },
    docker: [
      { id: 'a1', name: 'jellyfin', state: 'running', cpu_pct: 475.7, mem_used: 512 * 1024 * 1024 },
      { id: 'b2', name: 'immich', state: 'running', cpu_pct: 385.3 },
    ],
  };

  it("shows each app's share of the whole processor, and the cores only from one core up", () => {
    expect(coresOf(BUSY)).toBe(8);
    expect(coresOf({ cpu: {} })).toBe(1);
    expect(shareOf(BUSY.docker[0], 8)).toBeCloseTo(59.46, 2);
    expect(shareOf({ cpu_pct: 900 }, 4)).toBe(100);
    expect(appUse(BUSY.docker[0], 8)).toBe('59.5% · ≈ 4.8 cores · 512 MB');
    expect(appUse({ cpu_pct: 60 }, 8)).toBe('7.5%');
    expect(appUse({ cpu_pct: 100 }, 8)).toBe('12.5% · ≈ 1.0 core');
  });

  it('draws the bars to that share, not full for every busy app', () => {
    document.body.innerHTML = '<section id="right-now" hidden></section>';
    const mount = /** @type {HTMLElement} */ (document.getElementById('right-now'));
    renderRightNow(mount, BUSY, []);
    const bars = [...mount.querySelectorAll('.right-now-rows .right-now-bar')].map((b) =>
      /** @type {HTMLElement} */ (b).style.getPropertyValue('--pct')
    );
    expect(bars.map((b) => Math.round(parseFloat(b)))).toEqual([59, 48]);
    expect(mount.textContent).toContain('≈ 3.9 cores');
  });

  it('says an app is using most of the processor only when its share is', () => {
    expect(rightNowSentences(BUSY)[0]).toBe('The processor is busy: jellyfin is using most of it.');
    const one = { cpu: { util: 70, cores: 8 }, docker: [{ name: 'plex', state: 'running', cpu_pct: 60 }] };
    expect(rightNowSentences(one)[0]).toBe('The processor is busy (70%).');
  });

  it("names an app by its App Center name, or Docker's made-up name with its image", async () => {
    expect(appLabel({ name: 'peaceful_robinson', image: 'kiboto:test' })).toBe('peaceful_robinson · kiboto:test');
    expect(appLabel({ name: 'peaceful_robinson', image: 'docker.io/library/nginx:1.27' })).toBe(
      'peaceful_robinson · nginx:1.27'
    );
    expect(appLabel({ name: 'web_app', stack: 'shop', image: 'nginx' })).toBe('web_app');
    expect(appLabel({ name: 'paperless', image: 'paperless-ngx' })).toBe('paperless');
    const names = new Map([['jellyfin/jellyfin', 'Jellyfin']]);
    expect(appLabel({ name: 'jf', kiboto_app: true, image: 'jellyfin/jellyfin:10.10' }, names)).toBe('Jellyfin');
    expect(appLabel({ name: 'jf', kiboto_app: true, image: 'other/thing' }, names)).toBe('jf');

    const get = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ templates: [{ name: 'Jellyfin', image: 'jellyfin/jellyfin:latest' }, { image: '' }] });
    document.body.innerHTML = '<section id="right-now" hidden></section>';
    const mount = /** @type {HTMLElement} */ (document.getElementById('right-now'));
    const stats = {
      cpu: { util: 1, cores: 4 },
      docker: [{ id: 'c3', name: 'jf', kiboto_app: true, state: 'running', cpu_pct: 4, image: 'jellyfin/jellyfin' }],
    };
    renderRightNow(mount, stats, []);
    await vi.waitFor(() =>
      expect(mount.querySelector('.right-now-apps .right-now-name')?.textContent).toBe('Jellyfin')
    );
    expect(get).toHaveBeenCalledWith('/api/docker/catalog');
    await loadCatalogNames(); // asked once
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("opens an app's details from its row, for someone who manages the apps", async () => {
    document.body.innerHTML = '<section id="right-now" hidden></section>';
    const mount = /** @type {HTMLElement} */ (document.getElementById('right-now'));
    renderRightNow(mount, BUSY, []);
    const row = /** @type {HTMLButtonElement} */ (mount.querySelector('button.right-now-row'));
    expect(row.getAttribute('aria-label')).toBe('Details of jellyfin');
    row.click();
    await vi.waitFor(() => expect(inspector).toHaveBeenCalledWith('a1', 'jellyfin'));
    globalThis.kibotoUser = { scopes: ['files:read'] };
    renderRightNow(mount, BUSY, []);
    expect(mount.querySelector('button.right-now-row')).toBeNull();
    expect(mount.querySelectorAll('.right-now-rows li').length).toBe(2);
  });
});

describe('the Now tiles say what a number means', () => {
  const texts = (stats) => rightNowTiles(stats).map((t) => t.textContent);

  it('gives the load its cores, coloured by the load on each core', () => {
    const busy = rightNowTiles({ cpu: { util: 50, cores: 8, load_avg: [6.84, 5, 4] } }).find((t) =>
      t.classList.contains('right-now-load')
    );
    expect(busy?.textContent).toBe('Load6.84on 8 cores5 and 15 min: 5.00 · 4.00');
    expect(busy?.querySelector('.right-now-bar')?.className).toBe('right-now-bar is-warn'); // 0.86 a core
    expect(busy?.hasAttribute('data-advanced-only')).toBe(false); // for everyone (8 Dec)
    const calm = rightNowTiles({ cpu: { util: 5, cores: 8, load_avg: [2, 1, 1] } }).find((t) =>
      t.classList.contains('right-now-load')
    );
    expect(calm?.querySelector('.right-now-bar')?.className).toBe('right-now-bar'); // 2 on 8 cores is calm
    expect(texts({ cpu: { util: 5, cores: 1, load_avg: [0.5, 0, 0] } }).pop()).toContain('on 1 core');
  });

  it('adds the network now and the hottest reading, and says which', () => {
    const stats = {
      cpu: { util: 5, temp: 48 },
      net: { rx_rate: 1258291, tx_rate: 2048 },
      disks: [
        { name: 'sda', temp: 51, standby: false },
        { name: 'sdb', temp: 60, standby: true },
        { name: 'nvme0n1', temp: 44, is_nvme: true },
      ],
    };
    const all = rightNowTiles(stats);
    const net = all.find((t) => t.textContent?.startsWith('Network'));
    expect(net?.textContent).toBe('Network↓ 1.2 MB/s↑ 2.0 KB/s');
    expect(net?.getAttribute('aria-label')).toBe('Network: in 1.2 MB/s, out 2.0 KB/s');
    expect(texts(stats)).toContain('Hottest51 °CDrive sda');
    expect(hottest({ cpu: { temp: 70 }, disks: [{ name: 'sda', temp: 51 }] })?.what).toBe('Processor');
    expect(hottest({ cpu: {}, disks: [{ standby: true, temp: 40 }] })).toBeNull();
    expect(rate(0)).toBe('0 B/s');
    expect(rate(500)).toBe('500 B/s');
    expect(texts({ cpu: { util: 5 }, net: {} }).some((x) => x.startsWith('Network'))).toBe(false);
  });

  it("shows Kib's accelerator only when the stats measure one", () => {
    const gpu = { present: true, util_pct: 37.4 };
    expect(texts({ ai_accelerator: 'gpu', gpu })).toContain('Graphics processor37%used by Kib');
    expect(texts({ ai_accelerator: 'npu', npu: { present: true, util_pct: 5 } })).toContain(
      'AI processor5%used by Kib'
    );
    expect(texts({ ai_accelerator: '', gpu })).toEqual([]);
    expect(texts({ ai_accelerator: 'gpu', gpu: { present: true, util_pct: null } })).toEqual([]);
    expect(texts({ ai_accelerator: 'npu', npu: { present: false, util_pct: 3 } })).toEqual([]);
  });

  it('keeps the drives tile, in a grid that wraps', () => {
    const all = texts({
      cpu: { util: 5, temp: 40, cores: 4, load_avg: [1, 1, 1] },
      mem: { pct: 20 },
      net: { rx_rate: 1, tx_rate: 1 },
      disks: [{ name: 'sda', standby: false, temp: 30 }],
    });
    expect(all.map((x) => x.split(/[0-9↓]/)[0])).toEqual([
      'Processor',
      'Memory',
      'Network',
      'Hottest',
      'Drives',
      'Load',
    ]);
  });
});

describe('Right now reads top to bottom', () => {
  it('Now, then the jobs, then the apps by use, one under the other', () => {
    document.body.innerHTML = '<section id="right-now" hidden></section>';
    const mount = /** @type {HTMLElement} */ (document.getElementById('right-now'));
    renderRightNow(mount, { cpu: { util: 1 }, docker: DOCKER }, [
      { id: 'j', title: 'Parity check', status: 'running', percent: 8 },
    ]);
    const parts = [...mount.children].map((c) => c.className);
    expect(parts).toEqual(['right-now-line', 'right-now-tiles', 'right-now-cols']);
    const panels = [...mount.querySelectorAll('.right-now-cols > .right-now-panel')];
    expect(panels.map((p) => p.classList.contains('right-now-jobs'))).toEqual([true, false]);
    expect(panels[1].classList.contains('right-now-apps')).toBe(true);
    // one column at every width: side by side, the apps read before the jobs below them
    expect(lazyCss).toMatch(/\.right-now-cols \{ display: grid; grid-template-columns: minmax\(0, 1fr\);/);
  });

  it('a reload on History brings the page back on Performance, not on System', () => {
    // the early script up to the style it adds, its open blocks closed: the CSS it builds is asserted
    let src = indexHtml.slice(indexHtml.indexOf('var owRaw'), indexHtml.indexOf('if (subCss) {'));
    src += '}'.repeat(src.split('{').length - src.split('}').length);
    const store = {
      kiboto_open_windows_v1: JSON.stringify({
        windows: { management: { open: true, activePane: 'mgmt-pane-events' } },
      }),
    };
    const css = new Function('localStorage', `${src}\nreturn subCss;`)({ getItem: (k) => store[k] ?? null });
    expect(css).toContain('#mgmt-sec-activity { display: block !important; }');
    expect(css).toContain('#mgmt-pane-events { display: block !important; }');
    expect(css).not.toContain('#mgmt-sec-system-group {');
  });
});
