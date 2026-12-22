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
    expect(box.querySelector('.dh-banner-text strong').textContent).toMatch(
      /^These drives need a look: Bay 2\b|^Bay 2 needs a look\.$/
    );
    expect(box.textContent).not.toContain('Replace soon: Bay 2.');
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

  it('a sled says its size, kind and pool and draws its state; the legend draws every light with its word', () => {
    const ctx = { drives: DRIVES, bays: home.bayIndex(BAYS), pools: home.poolIndex(POOLS) };
    const box = document.createElement('div');
    box.innerHTML = String(home.baysHtml(DRIVES, BAYS, ctx.bays, ctx)) + String(home.legendHtml());
    const bay2 = box.querySelector('.dhf-sled[data-dh-dev="sdb"]');
    expect(bay2.tagName).toBe('BUTTON');
    expect(bay2.querySelector('.dhf-size').textContent).toBe('8 TB');
    expect(bay2.querySelector('.dhf-kind').textContent).toBe('Hard drive · Tank');
    expect(bay2.querySelector('.dhf-kind').getAttribute('title')).toBe('Hard drive · Tank · copy of Bay 1');
    expect(bay2.querySelector('.dhf-word').textContent).toBe('Replace soon');
    expect(bay2.querySelector('.dhf-word use').getAttribute('href')).toBe('#dhf-i-soon'); // the word beside its icon
    // asleep: the last reading with its time, no thermometer; the light dims and the moon shows (is-sleeping)
    expect(bay2.querySelector('.dhf-temp').textContent).toContain('41 °C at');
    expect(bay2.querySelector('.dhf-temp use')).toBeNull();
    expect(bay2.className).toContain('is-sleeping');
    expect(bay2.querySelector('.dhf-art use').getAttribute('href')).toBe('#dhf-sled'); // the part, not a copy
    const bay1 = box.querySelector('.dhf-sled[data-dh-dev="sda"]');
    expect(bay1.className).toContain('st-ok');
    expect(bay1.querySelector('.dhf-temp use').getAttribute('href')).toBe('#dhf-i-temp'); // awake: a thermometer
    expect(bay1.querySelector('.dhf-open').textContent).toBe('Open Bay 1 ›');
    expect(bay1.getAttribute('aria-label')).toBe('Bay 1: 8 TB hard drive · Tank · copy of Bay 2. Healthy. 38 °C');
    expect(box.querySelector('.dhf-sled[data-dh-dev="sdc"]').className).toContain('st-watch');
    expect([...box.querySelectorAll('.dh-legend-list li')].map((li) => [li.className, li.textContent])).toEqual([
      ['st-ok', 'Healthy'],
      ['st-watch', 'Keep an eye on it'],
      ['st-soon', 'Replace soon'],
      ['st-sleep', 'Asleep'],
      ['st-cant', 'Can’t read'],
    ]);
    expect(box.querySelector('.dh-legend .st-sleep .dhf-moonic')).not.toBeNull(); // Asleep told by its moon too
  });

  it('the M.2 sticks sit by pool under a bracket that names it; a hot one shows its heat; USB disks beside', () => {
    const long = 'Family Photos and Home Videos Cache Pool'; // 40 characters, as real pool names run
    const config = {
      bays: [{ slot_index: 1, is_populated: false, disk: null }],
      nvme_slots: [
        { slot_index: 1, disk: { dev: 'nvme0n1' } },
        { slot_index: 2, disk: { dev: 'nvme1n1' } },
        { slot_index: 3, disk: { dev: 'nvme2n1' } },
        { slot_index: 4, disk: { dev: 'nvme3n1' } },
      ],
    };
    const nvme = (dev, size, temp = 34) => ({
      dev,
      serial: dev,
      verdict: 'ok',
      label_key: 'ok',
      label: 'Healthy',
      kind: 'nvme',
      capacity_bytes: size,
      temp,
    });
    const usb = { dev: 'sdu', model: 'Portable 5TB', transport: 'usb', verdict: 'unknown', capacity_bytes: 5e12 };
    const drives = [
      nvme('nvme0n1', 1e12),
      nvme('nvme1n1', 256e9),
      nvme('nvme2n1', 1e12, 72),
      nvme('nvme3n1', 1e12),
      usb,
    ];
    const pools = home.poolIndex({
      pools: [
        {
          name: long,
          pool_type: 'btrfs',
          fs_profile: 'raid1',
          members: [{ device: 'nvme0n1p1' }, { device: 'nvme2n1p1' }],
        },
        { name: 'Boot Pool', pool_type: 'zfs_pool', fs_profile: 'single', members: [{ device: 'nvme1n1p3' }] },
      ],
    });
    const bays = home.bayIndex(config);
    const box = document.createElement('div');
    box.innerHTML = String(home.baysHtml(drives, config, bays, { pools, limits: { nvme: [70, 80] } }));
    const groups = [...box.querySelectorAll('.dhf-inside > .dhf-pool')];
    // slots 1 and 3 are one mirror: side by side under its bracket, slot 2 under its own, slot 4 in none
    expect(groups.map((g) => [...g.querySelectorAll('.dhf-stick')].map((b) => b.dataset.dhDev))).toEqual([
      ['nvme0n1', 'nvme2n1'],
      ['nvme1n1'],
      ['nvme3n1'],
    ]);
    const bracket = groups[0].querySelector('.dhf-bracket b');
    expect(bracket.textContent).toBe(`${long} · mirrored`);
    expect(bracket.getAttribute('title')).toBe(bracket.textContent); // a cut name is there in full
    expect(groups[2].className).toContain('no-pool');
    expect(groups[2].querySelector('.dhf-bracket')).toBeNull();
    expect(groups[2].textContent).toContain('Not in a pool');
    const hot = box.querySelector('.dhf-stick[data-dh-dev="nvme2n1"]');
    expect(hot.querySelector('use[href="#dhf-heat"]')).not.toBeNull(); // 72 °C, warning at 70
    expect(hot.querySelector('.dhf-temp').textContent).toBe('72 °C · running hot');
    expect(hot.getAttribute('aria-label')).toBe(
      `M.2 slot 3: 1 TB NVMe drive · ${long} · copy of M.2 slot 1. Healthy. 72 °C`
    );
    expect(box.querySelector('.dhf-stick[data-dh-dev="nvme0n1"] use[href="#dhf-heat"]')).toBeNull();
    const card = box.querySelector('.dhf-usblist .dhf-usb');
    expect(card.dataset.dhDev).toBe('sdu');
    expect(card.className).toContain('st-cant');
    expect(card.textContent).toContain('USB disk · 5 TB');
    expect(card.textContent).toContain('No readings over USB');
    expect(box.querySelector('.dhf-under').className).toContain('is-both');
  });

  it('a phone draws the small sleds: number, size, the verdict icon with the short temperature', () => {
    const ctx = { drives: DRIVES, bays: home.bayIndex(BAYS), pools: home.poolIndex(POOLS), phone: true };
    const box = document.createElement('div');
    box.innerHTML = String(home.baysHtml(DRIVES, BAYS, ctx.bays, ctx));
    expect(box.querySelector('.dhf').className).toContain('is-phone');
    const mini = box.querySelector('.dhf-mini[data-dh-dev="sda"]');
    expect(mini.querySelector('.dhf-no').textContent).toBe('1');
    expect(mini.querySelector('.dhf-word').textContent).toBe('38°');
    expect(mini.querySelector('.dhf-art use').getAttribute('href')).toBe('#dhf-mini');
    expect(box.querySelector('.dhf-count')).toBeNull();
  });

  it('no bay map: every drive gets a sled by its model under "Your drives"; NVMe drives go inside', () => {
    const drives = [
      { ...D.ok, model: 'Big Disk' },
      { dev: 'nvme0n1', model: 'Fast Stick', kind: 'nvme', verdict: 'ok', label_key: 'ok', label: 'Healthy' },
    ];
    const box = document.createElement('div');
    box.innerHTML = String(home.baysHtml(drives, null, new Map(), {}));
    expect(box.querySelector('h4').textContent).toBe('Your drives');
    expect([...box.querySelectorAll('.dhf-sled .dhf-name')].map((n) => n.textContent)).toEqual(['Big Disk']);
    expect(box.querySelector('.dhf-stick').textContent).toContain('Fast Stick');
    expect(box.querySelector('.dhf-bays').className).toContain('dhf-cols-1');
  });

  it('a sled keeps a long pool or bay name in a title; a long verdict word marks the sled', () => {
    const long = 'Films, Music and Backups (Main Array 01)';
    const config = {
      bays: [
        { slot_index: 1, is_populated: true, custom_label: 'Parity', disk: { dev: 'sda' } },
        { slot_index: 2, is_populated: true, disk: { dev: 'sdc' } },
      ],
      nvme_slots: [],
    };
    const pools = home.poolIndex({
      pools: [{ name: long, pool_type: 'unraid_array', fs_profile: '', members: [{ device: 'sda' }] }],
    });
    const box = document.createElement('div');
    box.innerHTML = String(home.baysHtml([D.ok, D.warm], config, home.bayIndex(config), { pools }));
    const sled = box.querySelector('.dhf-sled[data-dh-dev="sda"]');
    expect(sled.querySelector('.dhf-kind').getAttribute('title')).toBe(`Hard drive · ${long}`);
    expect(sled.querySelector('.dhf-name').getAttribute('title')).toBe('Parity');
    expect(sled.className).not.toContain('is-long');
    expect(box.querySelector('.dhf-sled[data-dh-dev="sdc"]').className).toContain('is-long'); // "Keep an eye on it"
  });
});

describe('Drive health phone: Needs a look and the other drives (DrivesFrontPhone)', () => {
  // the board's drives: Bay 1 healthy, Bay 2 asleep, Bay 4 an SSD to keep an eye on, three M.2 sticks (slot 2
  // running hot), a USB disk whose case hides its readings
  const ok = { verdict: 'ok', label_key: 'ok', label: 'Healthy' };
  const watch = { verdict: 'watch', label_key: 'watch', label: 'Keep an eye on it' };
  const CONFIG = {
    bays: [1, 2, 3, 4].map((n) => ({
      slot_index: n,
      is_populated: n !== 3,
      disk: n !== 3 ? { dev: `sd${'abcd'[n - 1]}` } : null,
    })),
    nvme_slots: [1, 2, 3].map((n) => ({ slot_index: n, disk: { dev: `nvme${n - 1}n1` } })),
  };
  const BOARD = [
    { dev: 'sda', kind: 'hdd', capacity_bytes: 8e12, temp: 36, ...ok },
    { dev: 'sdb', kind: 'hdd', capacity_bytes: 8e12, temp: 31, asleep: true, reading_ts: NOW - 3600, ...ok },
    { dev: 'sdd', kind: 'ssd', capacity_bytes: 1e12, temp: 44, summary: 'Wearing faster than usual', ...watch },
    { dev: 'nvme0n1', kind: 'nvme', capacity_bytes: 1e12, temp: 41, ...ok },
    { dev: 'nvme1n1', kind: 'nvme', capacity_bytes: 1e12, temp: 71, summary: 'Running hot.', ...watch },
    { dev: 'nvme2n1', kind: 'nvme', capacity_bytes: 256e9, temp: 38, ...ok },
    { dev: 'sde', model: 'Elements 5TB', transport: 'usb', verdict: 'unknown', capacity_bytes: 5e12 },
  ];
  const POOLS3 = home.poolIndex({
    pools: [
      { name: 'Apps', pool_type: 'btrfs', fs_profile: 'single', members: [{ device: 'sdd1' }] },
      {
        name: 'Den (Cache Pool)',
        pool_type: 'btrfs',
        fs_profile: 'raid1',
        members: [{ device: 'nvme0n1p1' }, { device: 'nvme1n1p1' }],
      },
    ],
  });
  const draw = (drives, config = CONFIG, ctx = { pools: POOLS3, limits: { nvme: [70, 80] } }) => {
    const box = document.createElement('div');
    box.innerHTML = String(home.looksHtml(drives, config, home.bayIndex(config), ctx));
    return box;
  };
  const heads = (box) => [...box.querySelectorAll('.dhl h4')].map((h) => h.textContent);

  it('a card per drive that needs a look, worst first, each with its picture, word, reason and temperature', () => {
    const soon = {
      ...BOARD[0],
      verdict: 'soon',
      label_key: 'soon_replace',
      label: 'Replace soon',
      summary: 'Moved spots',
    };
    const box = draw([soon, ...BOARD.slice(1)]);
    expect(heads(box)).toEqual(['Needs a look', 'The other 4']);
    const cards = [...box.querySelectorAll('.dhl-card')];
    expect(cards.map((c) => c.dataset.dhDev)).toEqual(['sda', 'sdd', 'nvme1n1']); // Replace soon first, then by place
    expect(cards.every((c) => c.tagName === 'BUTTON' && c.getAttribute('aria-label'))).toBe(true);
    const [bay1, bay4, slot2] = cards;
    expect(bay1.className).toContain('st-soon');
    expect(bay1.querySelector('.dhl-word use').getAttribute('href')).toBe('#dhf-i-soon');
    expect(bay4.querySelector('.dhl-pic use').getAttribute('href')).toBe('#dhf-mini'); // the small sled
    expect(bay4.querySelector('.dhl-name').textContent).toBe('Bay 4 · 1 TB SSD · Apps');
    expect(bay4.querySelector('.dhl-word').textContent).toBe('Keep an eye on it');
    expect(bay4.querySelector('.dhl-why').textContent).toBe('Wearing faster than usual · 44 °C');
    // the hot stick: the stick with its heat, the temperature past its limit in the word's colour
    expect(slot2.querySelector('.dhl-pic use[href="#dhf-heat"]')).not.toBeNull();
    expect(slot2.querySelector('.dhl-name').textContent).toBe('M.2 slot 2 · 1 TB · Den (Cache Pool)');
    expect(slot2.querySelector('.dhl-why').textContent).toBe('Running hot · 71 °C, limit 70 °C');
    expect(slot2.querySelector('.dhl-deg').className).toContain('is-hot');
    expect(slot2.querySelector('.dhl-deg').textContent).toBe('71 °C'); // the reading in the word's colour, the limit plain
    expect(slot2.getAttribute('aria-label')).toBe(
      'M.2 slot 2: 1 TB NVMe drive · Den (Cache Pool) · copy of M.2 slot 1. Keep an eye on it. Running hot. 71 °C'
    );
  });

  it('the other drives as chips in the order they sit: light, name, word; the USB disk that hides its readings too', () => {
    const box = draw(BOARD);
    expect(heads(box)).toEqual(['Needs a look', 'The other 5']);
    const chips = [...box.querySelectorAll('.dhl-chip')];
    expect(
      chips.map((c) => [c.querySelector('.dhl-chip-name').textContent, c.querySelector('.dhl-chip-word').textContent])
    ).toEqual([
      ['Bay 1', 'Healthy'],
      ['Bay 2', 'Asleep'],
      ['Slot 1', 'Healthy'],
      ['Slot 3', 'Healthy'],
      ['USB', 'Can’t read'],
    ]);
    expect(chips[1].querySelector('.dhf-moonic')).not.toBeNull(); // asleep: the moon by its light
    expect(chips[0].querySelector('.dhf-moonic')).toBeNull();
    expect(chips.every((c) => c.querySelector('.dhf-lens'))).toBe(true);
    expect(chips[4].className).toContain('st-cant');
    expect(chips[4].getAttribute('aria-label')).toBe('USB · Elements 5TB: 5 TB drive. Can’t read'); // starts with what it shows
    // every drive is on the phone once, as a card or a chip
    const devs = [...box.querySelectorAll('[data-dh-dev]')].map((b) => b.dataset.dhDev).sort();
    expect(devs).toEqual(BOARD.map((d) => d.dev).sort());
  });

  it('a drive that cannot be read is news unless it is a USB disk; a USB disk with a warning sign gets a card', () => {
    const lost = { dev: 'sda', kind: 'hdd', error: 'no answer', verdict: 'unknown' };
    const usb = { ...BOARD[6], ...watch, summary: 'Errors over its cable' };
    const box = draw([lost, usb, { dev: 'sdz', model: 'Other USB', transport: 'usb', ...ok }]);
    const cards = [...box.querySelectorAll('.dhl-card')];
    expect(cards.map((c) => c.dataset.dhDev)).toEqual(['sde', 'sda']); // Keep an eye on it before Can't read
    expect(cards[0].querySelector('.dhl-pic use').getAttribute('href')).toBe('#dhf-usb');
    expect(cards[1].querySelector('.dhl-word').textContent).toBe('Can’t read');
    // two USB disks: each chip goes by its name, not "USB"
    expect(box.querySelector('.dhl-chip .dhl-chip-name').textContent).toBe('Other USB');
    expect(heads(box)).toEqual(['Needs a look', 'The other drive']);
  });

  it('a sleeping drive with a warning sign keeps its word and the moon; a running self-test says Testing', () => {
    const box = draw([
      { ...BOARD[2], asleep: true, reading_ts: NOW - 600 },
      { ...BOARD[0], active_test: { test_type: 'short' } },
    ]);
    const card = box.querySelector('.dhl-card');
    expect(card.className).toContain('st-watch');
    expect(card.className).toContain('is-sleeping'); // the light keeps its colour; the drawing gets the moon
    expect(card.querySelector('.dhl-why').textContent).toMatch(/^Wearing faster than usual · 44 °C at \d\d:50/);
    const chip = box.querySelector('.dhl-chip');
    expect(chip.querySelector('.dh-asleep').textContent).toBe('Testing');
    expect(chip.getAttribute('aria-label')).toMatch(/\. Testing$/);
  });

  it('all healthy: no "Needs a look", the chips read "All drives: N"; long names keep a title', () => {
    const long = 'Films, Music and Backups (Main Array 01)';
    const config = {
      bays: [{ slot_index: 1, is_populated: true, custom_label: long, disk: { dev: 'sda' } }],
      nvme_slots: [],
    };
    const fine = BOARD.slice(0, 2);
    let box = draw(fine);
    expect(heads(box)).toEqual(['All drives: 2']);
    expect(box.querySelector('.dhl-card')).toBeNull();
    box = draw([BOARD[0]], config);
    expect(heads(box)).toEqual(['All drives: 1']);
    const name = box.querySelector('.dhl-chip-name');
    expect(name.textContent).toBe(long);
    expect(name.getAttribute('title')).toBe(long);
    expect(String(home.looksHtml([], null, new Map()))).toBe('');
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
    // its own class: on a phone it keeps its words on a line under the name (lookfix-6)
    expect(pane.querySelector('.dh-dhead > .dh-hooks > .dh-light[data-dh-find]')).not.toBeNull();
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
    expect(pane.querySelector('.dhf-sled[data-dh-dev="sda"] .dhf-kind').getAttribute('title')).toBe(
      'Hard drive · Tank · copy of Bay 2'
    );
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
