// Drive Health redesign, the home page: drives named by their bay, verdict words drawn as the
// owner chose (outline for "Keep an eye on it", a red outline for "Replace soon", filled red for
// failing or too hot, a moon for a sleeping drive), the household sentence, the last check, the
// rights check, and a window that follows Appearance's glass.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), request: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn(), makeDraggable: vi.fn() }));
vi.mock('../components/drive-check.js', () => ({ mountDriveCheck: vi.fn(async () => false) }));

const { api } = await import('../api.js');
const home = await import('../components/drive-health-home.js');
const dh = await import('../components/drive-health.js');

const flush = async (n = 4) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};
const NOW = 1765000000;

const BAYS = {
  bays: [
    { slot_index: 1, is_populated: true, disk: { dev: 'sda' } },
    { slot_index: 2, is_populated: true, disk: { dev: 'sdb' } },
    { slot_index: 3, is_populated: true, disk: { dev: 'sdc' } },
    { slot_index: 4, is_populated: false, disk: null },
  ],
  nvme_slots: [{ slot_index: 1, disk: { dev: 'nvme0n1' } }],
};
const D = {
  ok: {
    dev: 'sda',
    verdict: 'ok',
    label_key: 'ok',
    label: 'Healthy',
    kind: 'hdd',
    capacity_bytes: 8e12,
    temp: 38,
    role: 'data',
  },
  soonAsleep: {
    dev: 'sdb',
    verdict: 'soon',
    label_key: 'soon_replace',
    label: 'Replace soon',
    summary: 'The drive keeps replacing worn-out sectors',
    kind: 'hdd',
    capacity_bytes: 8e12,
    temp: 41,
    asleep: true,
    reading_ts: NOW - 3600,
  },
  watch: {
    dev: 'sdc',
    verdict: 'watch',
    label_key: 'watch',
    label: 'Keep an eye on it',
    summary: 'Runs warm',
    kind: 'hdd',
    temp: 47,
  },
  nvme: {
    dev: 'nvme0n1',
    verdict: 'ok',
    label_key: 'ok',
    label: 'Healthy',
    kind: 'nvme',
    capacity_bytes: 1e12,
    temp: 52,
  },
  usb: {
    dev: 'sdd',
    model: 'USB Disk',
    verdict: 'unknown',
    label_key: 'unknown',
    label: 'Not read yet',
    error: 'no answer',
  },
};
const ALL = [D.soonAsleep, D.watch, D.ok, D.nvme, D.usb];

describe('Drive Health home: words and looks', () => {
  afterEach(() => {
    delete globalThis.kibotoUser;
  });

  it('names a drive by its bay, else its model, never by sdb', () => {
    const bays = home.bayIndex(BAYS);
    expect(home.driveName(D.ok, bays)).toBe('Bay 1');
    expect(home.driveName(D.nvme, bays)).toBe('M.2 slot 1');
    expect(home.driveName(D.usb, bays)).toBe('USB Disk');
    expect(home.driveName({ dev: 'sde', model: 'Unknown' }, bays)).toBe('sde');
    expect(home.kindWord(D.ok)).toBe('8 TB hard drive');
    expect(home.kindWord(D.nvme)).toBe('1 TB NVMe drive');
    expect(home.kindWord({ kind: 'ssd', capacity_bytes: 2e12 })).toBe('2 TB SSD');
    expect(home.kindWord({ dev: 'nvme1n1' })).toBe('NVMe drive');
  });

  it('draws each verdict as chosen: amber outline, red outline, filled red for failing or too hot, moon when asleep', () => {
    expect(home.look(D.watch).cls).toBe('is-watch');
    expect(home.look(D.soonAsleep)).toEqual({ cls: 'is-soon', word: 'Replace soon', asleep: true });
    expect(home.look({ ...D.ok, asleep: true })).toEqual({ cls: 'is-asleep', word: 'Asleep', asleep: true });
    expect(home.look({ ...D.watch, findings: [{ code: 'too_hot' }] }).cls).toBe('is-now');
    expect(home.look({ verdict: 'now', label: 'Replace now' }).cls).toBe('is-now');
    expect(home.look(D.usb)).toEqual({ cls: 'is-unknown', word: 'Can’t read', asleep: false });
    const pill = String(home.pillHtml(D.soonAsleep));
    expect(pill).toContain('dh-moon');
    expect(pill).toContain('Replace soon');
    // a sleeping drive with a problem keeps its word and says when it was last read
    expect(home.tempWords(D.soonAsleep)).toMatch(/^41 °C at \d\d:\d\d/);
    expect(home.tempWords(D.ok)).toBe('38 °C');
  });

  it('says which drives need a look, worst first, as the board does (a USB disk that cannot be read is no warning)', () => {
    const bays = home.bayIndex(BAYS);
    expect(home.householdSentence(ALL, bays)).toBe(
      'These drives need a look: Bay 2, Bay 3, and USB Disk. Nothing else shows a warning sign.'
    );
    // a disk plugged in by USB that can't be read is no warning sign (its case hides the readings), as its chip says
    expect(home.householdSentence([D.ok, D.watch, { ...D.usb, transport: 'usb' }], bays)).toBe(
      'Bay 3 needs a look. Nothing else shows a warning sign.'
    );
    expect(home.householdClass(ALL)).toBe('is-soon');
    expect(home.householdSentence([D.ok], bays)).toBe('The drive shows no warning signs.');
    expect(home.householdClass([D.ok])).toBe('is-ok');
  });

  it('says when the drives were last read, from the newest awake reading', () => {
    expect(
      home.lastChecked({ checked_at: NOW }, [{ reading_ts: NOW - 600 }, { reading_ts: NOW - 60, asleep: true }])
    ).toBe(NOW - 600);
    expect(home.lastChecked({ checked_at: NOW }, [])).toBe(NOW);
    expect(home.checkedWords(NOW - 10, NOW)).toBe('Checked just now');
    expect(home.checkedWords(NOW - 600, NOW)).toBe('Checked 10 min ago');
    expect(home.checkedWords(NOW - 3 * 3600, NOW)).toMatch(/^Checked at /);
    expect(home.checkedWords(NOW - 3 * 86400, NOW)).toMatch(/^Checked on /);
    expect(home.asleepWords(ALL)).toBe('1 asleep, left asleep');
  });

  it('allows an action only to the rights the server checks', () => {
    expect(home.may(home.RIGHTS.test)).toBe(true); // the account is not known yet
    globalThis.kibotoUser = { scopes: ['storage:read', 'hardware:read'] }; // a Viewer
    expect(home.may(home.RIGHTS.test)).toBe(false);
    expect(home.may(home.RIGHTS.locate)).toBe(false);
    globalThis.kibotoUser = { scopes: ['storage:*'] }; // a storage admin
    expect(home.may(home.RIGHTS.test)).toBe(true);
    expect(home.may(home.RIGHTS.alerts)).toBe(false);
    globalThis.kibotoUser = { scopes: ['*'] };
    expect(home.may(home.RIGHTS.alerts)).toBe(true);
  });

  it('draws the front of the NAS: a sled per bay, an empty slot, the M.2 stick inside, a drive in no bay after the bays', () => {
    const bays = home.bayIndex(BAYS);
    const box = document.createElement('div');
    box.innerHTML = home.homeHtml({
      drives: ALL,
      config: BAYS,
      bays,
      limits: { hdd: [45, 55], nvme: [70, 75] },
      notes: {},
    });
    const sleds = [...box.querySelectorAll('.dh-home-bays .dhf-bays > li > *')];
    expect(sleds.map((t) => t.querySelector('.dhf-name').textContent)).toEqual([
      'Bay 1',
      'Bay 2',
      'Bay 3',
      'Bay 4',
      'USB Disk', // in no bay, not NVMe, not on USB: a sled after the bays, by its model
    ]);
    // a sleeping drive with a problem keeps its word and its red light, with the moon of a sleeping drive
    expect(sleds[1].className).toContain('st-soon');
    expect(sleds[1].className).toContain('is-sleeping');
    expect(sleds[1].getAttribute('data-dh-dev')).toBe('sdb');
    expect(sleds[1].getAttribute('aria-label')).toMatch(
      /^Bay 2: 8 TB hard drive\. Replace soon\. The drive keeps replacing worn-out sectors\. 41 °C at \d\d:\d\d/
    );
    expect(sleds[2].querySelector('.dhf-temp').className).toContain('is-hot'); // 47 °C, warning at 45
    expect(sleds[3].className).toContain('is-empty');
    expect(sleds[3].tagName).toBe('DIV'); // an empty bay opens nothing
    const stick = box.querySelector('.dhf-inside .dhf-stick');
    expect(stick.getAttribute('data-dh-dev')).toBe('nvme0n1');
    expect(stick.textContent).toContain('Slot 1 · 1 TB NVMe drive');
    expect(box.querySelector('.dhf-count').textContent).toBe('Bays in use: 3 of 4');
    expect(box.querySelector('.dh-legend').textContent).toContain('Keep an eye on it');
    expect(box.textContent).toContain('Temperature now');
    const rows = [...box.querySelectorAll('.dh-temp-row:not(.is-none)')];
    expect(rows[rows.length - 1].className).toContain('is-asleep'); // sleeping drives last, greyed
    // a drive that shares no temperature says so, last
    expect(box.querySelector('.dh-temp-row.is-none').textContent).toContain('not shared');
    expect(rows.find((r) => r.textContent.includes('Bay 3')).className).toContain('is-watch'); // 47 °C, warning at 45
  });

  it('says what changed lately across the drives, by name', () => {
    const box = document.createElement('div');
    box.innerHTML = home.changesHtml(
      [
        { ts: NOW - 100, kind: 'verdict', name: 'Bay 2', text: 'Now Replace soon' },
        { ts: NOW - 50000, kind: 'test', name: 'Bay 1', text: 'Short test passed' },
      ],
      new Map(),
      (e) => e.text
    );
    const items = [...box.querySelectorAll('.dh-change')];
    expect(items[0].textContent).toContain('Bay 2');
    expect(items[0].textContent).toContain('Now Replace soon');
    expect(items[0].className).toContain('is-verdict');
    expect(String(home.changesHtml([], new Map(), () => ''))).toContain('Nothing has changed in the last 30 days.');
  });
});

describe('Drive Health home: the window', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = '';
    vi.clearAllMocks();
    dh._test.reset();
  });
  afterEach(() => dh._test.reset());

  function route(health = { drives: ALL, checked_at: NOW, limits: { hdd: [50, 55], nvme: [70, 75] } }) {
    api.request.mockResolvedValue({ ok: true, json: async () => BAYS });
    api.get.mockImplementation(async (url) => {
      if (url.startsWith('/api/drives/health')) return health;
      if (url.includes('/timeline'))
        return { events: [{ ts: NOW - 100, kind: 'verdict', text: 'Verdict went to Replace soon' }] };
      if (url.startsWith('/api/storage/smart/schedule'))
        return { short_interval: 'monthly', short_day: 1, short_hour: 2, long_interval: 'off' };
      if (url.startsWith('/api/disk_detail')) return { is_standby: false, metrics: {}, drive_health: D.ok };
      if (url.startsWith('/api/disk/smart_tests')) return { active_test: null, history: [] };
      throw Object.assign(new Error('Not Found'), { status: 404 });
    });
  }

  it('opens on the overview: bays by name, what changed, the checks, labelled title-bar buttons', async () => {
    route({ drives: ALL.map((d) => ({ ...d, serial: `S-${d.dev}` })), checked_at: NOW, limits: null });
    await dh.openDriveHealth();
    await flush();
    const win = document.getElementById('drive-health-window');
    const pane = win.querySelector('#dh-detail');
    expect(pane.dataset.view).toBe('home');
    expect(pane.querySelector('.dh-home-bays').textContent).toContain('Bay 2');
    expect(pane.textContent).toContain('What changed lately');
    expect(pane.querySelector('.dh-change-who').textContent).toBe('Bay 2');
    expect(pane.textContent).toContain('Automatic checks');
    expect(pane.textContent).toContain('never woken');
    expect(win.querySelector('#dh-list').textContent).not.toMatch(/\bsd[a-d]\b/);
    // the phone's list has its own What changed lately (its own heading id: no clash with the page's)
    expect(win.querySelector('#dh-list .dh-changes-card').getAttribute('aria-labelledby')).toBe('dhl-changes-h');
    expect(win.querySelector('#dh-list .dh-change-who').textContent).toBe('Bay 2');
    // the page's own head: its title, when the drives were read, its buttons; the window's title bar
    // keeps only the window buttons, the green one included
    expect(pane.querySelector('#dh-detail-title').textContent).toBe('Drives');
    expect(pane.querySelector('[data-dh-act="refresh"]').textContent).toContain('Check awake drives');
    expect(pane.querySelector('[data-dh-act="export"]').textContent).toContain('Save a report');
    expect(pane.querySelector('.dh-phead-fresh').textContent).toMatch(/^Checked .* · 1 asleep, left asleep$/);
    expect(win.querySelector('.os-window-header .dh-hbtn')).toBeNull();
    expect(win.querySelector('#drive-health-max')).not.toBeNull();
    expect(win.querySelector('#drive-health-title').textContent).toBe('Drive Health');
    // a sled opens the drive; Overview comes back
    expect(win.querySelector('.dhf-defs #dhf-sled')).not.toBeNull(); // the drawing's parts, once per window
    pane.querySelector('.dhf-sled[data-dh-dev="sda"]').click();
    await flush();
    expect(pane.dataset.view).toBe('drive');
    win.querySelector('[data-dh-nav="home"]').click();
    await flush();
    expect(pane.dataset.view).toBe('home');
  });

  it('"Check awake drives" reads them again without waking any, and says so while it runs', async () => {
    route();
    await dh.openDriveHealth();
    let release;
    const plain = api.get.getMockImplementation();
    api.get.mockImplementation((url, o) =>
      url === '/api/drives/health?refresh=1' ? new Promise((r) => (release = () => r({ drives: ALL }))) : plain(url, o)
    );
    const btn = document.querySelector('#dh-detail [data-dh-act="refresh"]');
    btn.click();
    await flush(1);
    expect(btn.disabled).toBe(true);
    expect(btn.textContent).toContain('Checking…');
    release();
    await flush();
    const again = document.querySelector('#dh-detail [data-dh-act="refresh"]'); // the page is drawn again
    expect(again.disabled).toBe(false);
    expect(again.textContent).toContain('Check awake drives');
    const urls = api.get.mock.calls.map(([u]) => u);
    expect(urls.some((u) => u.includes('wake'))).toBe(false);
  });

  it('a drive whose page fails to load says so with Try again', async () => {
    route();
    await dh.openDriveHealth();
    const plain = api.get.getMockImplementation();
    api.get.mockImplementation(async (url, o) => {
      if (url.startsWith('/api/disk_detail')) throw new Error('down');
      return plain(url, o);
    });
    await dh.selectDrive('sda');
    const pane = document.getElementById('dh-detail');
    expect(pane.textContent).toContain('Could not read this drive.');
    api.get.mockImplementation(plain);
    pane.querySelector('[data-dh-retry="detail"]').click();
    await flush();
    expect(pane.textContent).not.toContain('Could not read this drive.');
  });

  it('follows the glass of every window: no solid first-load background for it', async () => {
    const { readFileSync } = await import('node:fs');
    const path = await import('node:path');
    const first = readFileSync(path.resolve(__dirname, '../styles/25-mobile-ergonomics.css'), 'utf8');
    expect(first).not.toContain('drive-health-window');
    const own = readFileSync(path.resolve(__dirname, '../styles/62-drive-health.css'), 'utf8');
    expect(own).toMatch(/\.drive-health-window > \.os-window-header \{ background: transparent;/);
    expect(own).not.toContain('!important');
  });
});
