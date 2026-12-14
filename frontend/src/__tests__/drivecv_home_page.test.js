// Drive health to its boards (DrivesHome, DriveDetail): which pool a drive is in and whether another
// drive holds a full copy of it, the banner with "See Bay 2", the next automatic check, the
// temperature bars with their warning tick, and a drive's page with its head, verdict card,
// columns and folds. Nothing here wakes a drive: every read is a stored one.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), request: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({
  bringToFront: vi.fn(),
  makeDraggable: vi.fn(),
  applyWindowSnap: vi.fn((el, zone) => (el.dataset.snapped = zone)),
  restoreWindowSnap: vi.fn((el) => (el.dataset.snapped = '')),
}));
vi.mock('../components/drive-check.js', () => ({ mountDriveCheck: vi.fn(async () => false) }));

const { api } = await import('../api.js');
const dock = await import('../components/dock.js');
const home = await import('../components/drive-health-home.js');
const dh = await import('../components/drive-health.js');

const flush = async (n = 4) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};
// Monday 14 Dec 2026, 10:00 UTC
const NOW = Date.UTC(2026, 11, 14, 10, 0, 0) / 1000;

const BAYS = {
  bays: [
    { slot_index: 1, is_populated: true, disk: { dev: 'sda' } },
    { slot_index: 2, is_populated: true, disk: { dev: 'sdb' } },
    { slot_index: 3, is_populated: true, disk: { dev: 'sdc' } },
  ],
  nvme_slots: [],
};
const POOLS = {
  pools: [
    {
      name: 'Tank',
      pool_type: 'zfs_pool',
      fs_profile: 'mirror',
      members: [{ device: 'sda' }, { device: '/dev/sdb1' }],
    },
    { name: 'Media', pool_type: 'btrfs', fs_profile: 'single', members: [{ device: 'sdc' }] },
  ],
};
const D = {
  ok: {
    dev: 'sda',
    serial: 'A',
    verdict: 'ok',
    label_key: 'ok',
    label: 'Healthy',
    kind: 'hdd',
    capacity_bytes: 8e12,
    temp: 38,
  },
  soon: {
    dev: 'sdb',
    serial: 'B',
    model: 'WD Red Plus 8TB',
    verdict: 'soon',
    label_key: 'soon_replace',
    label: 'Replace soon',
    summary: 'It moved damaged spots aside',
    findings: [{ code: 'reallocated_growing', severity: 'soon', action: 'Order a new drive this week.' }],
    kind: 'hdd',
    capacity_bytes: 8e12,
    temp: 41,
    asleep: true,
    reading_ts: NOW - 3600,
    power_on_hours: 37000,
  },
  warm: {
    dev: 'sdc',
    serial: 'C',
    verdict: 'watch',
    label_key: 'watch',
    label: 'Keep an eye on it',
    kind: 'hdd',
    temp: 47,
  },
};
const DRIVES = [D.soon, D.warm, D.ok];

describe('Drive health: pools and copies', () => {
  it('knows each drive’s pool, and which drive holds a full copy of a mirror half', () => {
    const pools = home.poolIndex(POOLS);
    expect(pools.get('sdb')).toEqual({ name: 'Tank', copies: true, others: ['sda'] }); // a partition counts as its drive
    expect(pools.get('sdc')).toEqual({ name: 'Media', copies: false, others: [] });
    expect(home.poolIndex(null).size).toBe(0);
    expect(
      home.poolIndex({ pools: [{ name: 'R', pool_type: 'md_raid1', members: [{ device: 'sdx' }] }] }).get('sdx').copies
    ).toBe(true);
    expect(
      home.poolIndex({ pools: [{ name: 'Z', fs_profile: 'raidz1', members: [{ device: 'sdx' }] }] }).get('sdx').copies
    ).toBe(false);
    const ctx = { drives: DRIVES, bays: home.bayIndex(BAYS), pools };
    expect(home.poolWords(D.ok, ctx)).toBe('Tank · copy of Bay 2');
    expect(home.poolWords(D.warm, ctx)).toBe('Media');
    expect(home.poolWords({ dev: 'sdz', role: 'cache' }, { ...ctx, pools: new Map() })).toBe('cache');
    // Bay 1 shows no warning sign: the files of Bay 2 are safe for now; not the other way round
    expect(home.safeWords(D.soon, ctx)).toBe('Your files are safe for now: Bay 1 holds a full copy of Bay 2.');
    expect(home.safeWords(D.ok, ctx)).toBe('');
    expect(home.safeWords(D.warm, ctx)).toBe('');
  });
});

describe('Drive health home, to the board', () => {
  afterEach(() => vi.useRealTimers());

  it('banners the household with whether the files are safe and a button to the drive that needs a look', () => {
    const ctx = { drives: DRIVES, bays: home.bayIndex(BAYS), pools: home.poolIndex(POOLS) };
    const box = document.createElement('div');
    box.innerHTML = String(home.bannerHtml(ctx));
    expect(box.querySelector('.dh-banner').className).toContain('is-soon');
    expect(box.textContent).toContain('Replace soon: Bay 2.');
    expect(box.textContent).toContain('Bay 1 holds a full copy of Bay 2.');
    const see = box.querySelector('[data-dh-dev]');
    expect(see.textContent).toBe('See Bay 2');
    expect(see.getAttribute('data-dh-dev')).toBe('sdb');
    // all well: no button
    box.innerHTML = String(home.bannerHtml({ drives: [D.ok], bays: new Map(), pools: new Map() }));
    expect(box.querySelector('[data-dh-dev]')).toBeNull();
    expect(home.byNeed(DRIVES).map((d) => d.dev)).toEqual(['sdb', 'sdc', 'sda']);
  });

  it('plans the next automatic check from the schedule, never in the past', () => {
    const monthly = { every: 'monthly', day: 15, day_kind: 'month_day', hour: 3 };
    expect(new Date(home.nextRun(monthly, NOW) * 1000).getDate()).toBe(15);
    expect(home.nextRun(monthly, NOW)).toBeGreaterThan(NOW);
    const weekly = { every: 'weekly', day: 0, day_kind: 'weekday', hour: 2 }; // Mondays
    const w = new Date(home.nextRun(weekly, NOW) * 1000);
    expect(w.getDay()).toBe(1);
    expect(home.nextRun(weekly, NOW) - NOW).toBeGreaterThan(6 * 86400 - 86400); // today's 02:00 is gone
    expect(home.nextRun({ every: 'daily', hour: 23 }, NOW) - NOW).toBeLessThan(86400);
    expect(home.nextRun({ every: 'disabled' }, NOW)).toBeNull();
    expect(home.nextRun(null, NOW)).toBeNull();
  });

  it('says the last quick check, a full check owed by a sleeping drive, and the next one', () => {
    const sched = {
      last_short_run: NOW - 13 * 86400,
      long_owed: { sdb: NOW - 86400, gone: NOW },
      short_test_when: { every: 'monthly', day: 1, hour: 2 },
      extended_test_when: { every: 'monthly', day: 15, hour: 3 },
    };
    const box = document.createElement('div');
    box.innerHTML = String(home.checksHtml(sched, DRIVES, home.bayIndex(BAYS), NOW));
    const lines = [...box.querySelectorAll('.dh-auto li')].map((li) => li.textContent.trim());
    expect(lines[0]).toMatch(/^Quick check on /);
    expect(lines[1]).toBe('Asleep at the last full check: Bay 2. Each is checked once it is awake.');
    expect(lines[2]).toMatch(/^Full check next on .*15.*Drives asleep then are skipped, never woken\.$/);
    // only quick checks planned
    box.innerHTML = String(
      home.checksHtml(
        { short_test_when: { every: 'daily', hour: 2 }, extended_test_when: { every: 'disabled' } },
        [],
        new Map(),
        NOW
      )
    );
    expect(box.textContent).toContain('Quick check next on');
    box.innerHTML = String(home.checksHtml({}, [], new Map(), NOW));
    expect(box.textContent).toContain('never woken');
    expect(String(home.checksHtml(null))).toBe('');
  });

  it('draws a temperature bar per drive with a tick at its warning limit', () => {
    const box = document.createElement('div');
    box.innerHTML = String(home.tempsHtml(DRIVES, home.bayIndex(BAYS), { hdd: [50, 55] }, {}));
    expect(box.textContent).toContain('tick = warning limit');
    const warm = [...box.querySelectorAll('.dh-temp-row')].find((r) => r.textContent.includes('Bay 3'));
    // top of the scale: the too-hot limit + 5 = 60 °C; 47 °C is 78.3 %, the 50 °C limit 83.3 %
    expect(warm.querySelector('.dh-tbar-fill').getAttribute('width')).toBe('78.3');
    expect(warm.querySelector('.dh-tbar-tick').getAttribute('x')).toBe('83.3');
    expect(warm.className).toContain('is-ok'); // under its limit
  });

  it('a caddy says its kind, its pool and that it sleeps; the legend names every colour', () => {
    const ctx = { drives: DRIVES, bays: home.bayIndex(BAYS), pools: home.poolIndex(POOLS) };
    const box = document.createElement('div');
    box.innerHTML = String(home.baysHtml(DRIVES, BAYS, ctx.bays, ctx)) + String(home.legendHtml());
    const bay2 = box.querySelector('.dh-caddy[data-dh-dev="sdb"]');
    expect(bay2.querySelector('.dh-tile-kind').textContent).toBe('8 TB hard drive');
    expect(bay2.querySelector('.dh-tile-role').textContent).toBe('Tank · copy of Bay 1');
    expect(bay2.querySelector('.dh-tile-note').textContent).toContain('Asleep');
    expect(bay2.querySelector('.dh-temp').textContent).toContain('41 °C at');
    expect(box.querySelector('.dh-caddy[data-dh-dev="sda"] .dh-therm')).not.toBeNull(); // awake: a thermometer
    expect([...box.querySelectorAll('.dh-legend-list li')].map((li) => li.textContent)).toEqual([
      'Healthy',
      'Keep an eye on it',
      'Replace soon',
      'Asleep',
      'Can’t read',
    ]);
  });

  it('an M.2 strip says its slot, then the drive over its pool, whole words, with the full pool name as a title', () => {
    const long = 'Family Photos and Home Videos Cache Pool'; // 40 characters, as real pool names run
    const config = {
      bays: [{ slot_index: 1, is_populated: false, disk: null }],
      nvme_slots: [
        { slot_index: 1, disk: { dev: 'nvme0n1' } },
        { slot_index: 2, disk: { dev: 'nvme1n1' } },
      ],
    };
    const nvme = (dev, size) => ({
      dev,
      serial: dev,
      verdict: 'ok',
      label_key: 'ok',
      label: 'Healthy',
      kind: 'nvme',
      capacity_bytes: size,
      temp: 34,
    });
    const drives = [
      nvme('nvme0n1', 1e12),
      nvme('nvme1n1', 1e12),
      { dev: 'sdq', model: 'Loose Disk', verdict: 'ok', label: 'Healthy' },
    ];
    const pools = home.poolIndex({
      pools: [
        {
          name: long,
          pool_type: 'btrfs',
          fs_profile: 'raid1',
          members: [{ device: 'nvme0n1p1' }, { device: 'nvme1n1p1' }],
        },
      ],
    });
    const bays = home.bayIndex(config);
    const box = document.createElement('div');
    box.innerHTML = String(home.baysHtml(drives, config, bays, { pools }));
    const strip = box.querySelector('.dh-strip[data-dh-dev="nvme0n1"]');
    expect(strip.querySelector('.dh-strip-where').textContent).toBe('Inside · M.2 slot 1');
    // the drive and its pool are two lines of their own, not one run squeezed beside the pill
    expect(strip.querySelector('.dh-strip-kind').textContent).toBe('1 TB NVMe drive');
    const role = strip.querySelector('.dh-strip-role');
    expect(role.textContent).toBe(`${long} · copy of M.2 slot 2`);
    expect(role.getAttribute('title')).toBe(role.textContent); // a clamped name is still there in full
    expect(strip.querySelector('.dh-strip-name').textContent).toBe(`1 TB NVMe drive ${long} · copy of M.2 slot 2`); // read with a space
    // a drive in no bay goes by its model, with nothing on the slot's side
    const bare = box.querySelector('.dh-strip[data-dh-dev="sdq"]');
    expect(bare.className).toContain('is-bare');
    expect(bare.querySelector('.dh-strip-where')).toBeNull();
    expect(bare.querySelector('.dh-strip-kind').textContent).toBe('Loose Disk');
    expect(bare.querySelector('.dh-strip-role')).toBeNull();
    expect(strip.className).not.toContain('is-bare');
  });

  it('a phone card shows a thermometer by an awake drive’s temperature and a moon by a sleeping one’s', () => {
    const box = document.createElement('ul');
    box.innerHTML = dh.driveCardHtml(D.ok, false, new Map()) + dh.driveCardHtml(D.soon, false, new Map());
    const [awake, asleep] = [...box.querySelectorAll('.dh-card-side')];
    expect(awake.querySelector('.dh-therm')).not.toBeNull();
    expect(awake.textContent).toContain('38 °C');
    expect(asleep.querySelector('.dh-therm')).toBeNull();
    expect(asleep.querySelector('.dh-temp .dh-moon')).not.toBeNull();
  });

  it('a caddy keeps a long pool or bay name in a title', () => {
    const long = 'Films, Music and Backups (Main Array 01)';
    const config = {
      bays: [{ slot_index: 1, is_populated: true, custom_label: 'Parity', disk: { dev: 'sda' } }],
      nvme_slots: [],
    };
    const pools = home.poolIndex({
      pools: [{ name: long, pool_type: 'unraid_array', fs_profile: '', members: [{ device: 'sda' }] }],
    });
    const box = document.createElement('div');
    box.innerHTML = String(home.baysHtml([D.ok], config, home.bayIndex(config), { pools }));
    const caddy = box.querySelector('.dh-caddy[data-dh-dev="sda"]');
    expect(caddy.querySelector('.dh-tile-role').getAttribute('title')).toBe(long);
    expect(caddy.querySelector('.dh-tile-bay').getAttribute('title')).toBe('Parity');
  });
});

describe('Drive health window, to the boards', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = '';
    vi.clearAllMocks();
    dh._test.reset();
    window.openDriveReplace = vi.fn();
    globalThis.kibotoUser = { scopes: ['*'] };
  });
  afterEach(() => {
    dh._test.reset();
    delete window.openDriveReplace;
    delete globalThis.kibotoUser;
  });

  function route() {
    api.request.mockResolvedValue({ ok: true, json: async () => BAYS });
    api.get.mockImplementation(async (url) => {
      if (url.startsWith('/api/drives/health')) return { drives: DRIVES, checked_at: NOW };
      if (url.startsWith('/api/storage/pools')) return POOLS;
      if (url.includes('/timeline')) return { events: [] };
      if (url.startsWith('/api/storage/smart/schedule'))
        return { extended_test_when: { every: 'monthly', day: 15, hour: 3 }, short_test_when: { every: 'disabled' } };
      if (url.startsWith('/api/disk_detail')) return { is_standby: true, metrics: {}, drive_health: D.soon };
      if (url.startsWith('/api/disk/smart_tests')) return { active_test: null, history: [] };
      if (url.startsWith('/api/drives/history')) return { history: { samples: 0 }, life: null };
      if (url.startsWith('/api/drives/attributes')) return { attributes: {} };
      throw Object.assign(new Error('Not Found'), { status: 404 });
    });
  }

  it('a drive’s page: back, its name, model, age and pool, its actions, the verdict card, two columns, two folds', async () => {
    route();
    await dh.openDriveHealth('sdb');
    await flush(6);
    const pane = document.getElementById('dh-detail');
    expect(pane.querySelector('#dh-detail-title').textContent).toBe('Bay 2 · 8 TB hard drive');
    expect(pane.querySelector('.dh-sub').textContent).toBe(
      'WD Red Plus 8TB · in use 4 years · in Tank, a mirror with Bay 1'
    );
    expect(pane.querySelector('[data-dh-find]').textContent).toBe('Light up Bay 2');
    expect(pane.querySelector('.dh-menu-list [data-dh-report]')).not.toBeNull();
    expect(pane.querySelector('[data-dh-hook="replace"]').hidden).toBe(false);
    const verdict = pane.querySelector('.dh-verdict');
    expect(verdict.querySelector('.dh-pill').textContent).toContain('Replace soon');
    expect(verdict.querySelector('.dh-sentence').textContent).toBe('It moved damaged spots aside');
    expect(verdict.querySelector('.dh-safe').textContent).toBe(
      'Your files are safe for now: Bay 1 holds a full copy of Bay 2.'
    );
    expect(verdict.querySelector('.dh-asleep-chip').textContent).toContain('Asleep · readings from');
    expect(pane.querySelector('.dh-cols #dh-signs')).not.toBeNull();
    expect(pane.querySelector('.dh-cols #dh-history')).not.toBeNull();
    expect(pane.querySelector('.dh-cols #dh-checks')).not.toBeNull();
    expect(pane.querySelectorAll('.dh-folds > details')).toHaveLength(2);
    expect(pane.querySelector('#dh-schedule').textContent).toMatch(
      /^Next full check: .*Skipped if Bay 2 is asleep then\.$/
    );
    // the page read stored values only: nothing woke the drive
    expect(api.get.mock.calls.some(([u]) => u.includes('wake'))).toBe(false);
    // the menu closes once an item is chosen
    const menu = pane.querySelector('.dh-menu');
    menu.open = true;
    pane.querySelector('.dh-menu-list [data-dh-report]').click();
    expect(menu.open).toBe(false);
    // Back on a desktop returns to the overview
    pane.querySelector('[data-dh-back]').click();
    await flush();
    expect(pane.dataset.view).toBe('home');
    expect(pane.querySelector('#dh-detail-title').textContent).toBe('Drives');
    expect(pane.querySelector('.dh-caddy[data-dh-dev="sda"] .dh-tile-role').textContent).toBe('Tank · copy of Bay 2');
  });

  it('the green button fills the desktop and gives the window its size back', async () => {
    route();
    await dh.openDriveHealth();
    const win = document.getElementById('drive-health-window');
    win.querySelector('#drive-health-max').click();
    expect(dock.applyWindowSnap).toHaveBeenCalledWith(win, 'maximize', 'drive-health');
    win.querySelector('#drive-health-max').click();
    expect(dock.restoreWindowSnap).toHaveBeenCalledWith(win, 'drive-health');
  });

  it('the next check on a drive’s page: the quick one when it comes first, else the schedule in words', () => {
    const quick = {
      short_test_when: { every: 'daily', hour: 23 },
      extended_test_when: { every: 'monthly', day: 15, hour: 3 },
    };
    expect(dh.nextCheckWords(quick, 'Bay 2', NOW)).toMatch(/^Next quick check: .*Skipped if Bay 2 is asleep then\.$/);
    expect(
      dh.nextCheckWords({ short_test_interval: 'disabled', extended_test_interval: 'disabled' }, 'Bay 2', NOW)
    ).toBe(dh.scheduleText({ short_test_interval: 'disabled', extended_test_interval: 'disabled' }));
  });
});
