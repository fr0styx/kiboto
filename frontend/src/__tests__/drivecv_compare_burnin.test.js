// Drive Health redesign, boards DrivesCompare and DriveBurnIn: every drive side by side (the drawn front,
// stand-outs, the table worst score first, a sleeping drive's last reading) and the full new-drive check as
// a stepper in the window (step 0 the choice, the running step with its grid, a paused check). Everything
// comes from stored readings and the check's own record: no drive is read or woken here.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), request: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn(), makeDraggable: vi.fn() }));
vi.mock('../components/drive-check.js', () => ({ mountDriveCheck: vi.fn(async () => false) }));

const { api } = await import('../api.js');
const CMP = await import('../components/drive-health-compare.js');
const BI = await import('../components/drive-burn-in.js');
const dh = await import('../components/drive-health.js');

const NOW = new Date('2026-12-14T15:00:00Z');
const at = (h, m) => Date.UTC(2026, 11, 14, h, m) / 1000;
const Y = 8766;
const USUAL = { times: 1, band: 'typical' };
const ok = { verdict: 'ok', label_key: 'ok', label: 'Healthy' };
const watch = { verdict: 'watch', label_key: 'watch', label: 'Keep an eye on it' };
const DRIVES = [
  {
    dev: 'sdb',
    kind: 'hdd',
    capacity_bytes: 8e12,
    serial: 'B1',
    model: 'Iron 8',
    temp: 36,
    score: 81,
    risk: USUAL,
    power_on_hours: 5.2 * Y,
    warranty: { ends: '2026-03-31' },
    ...ok,
  },
  {
    dev: 'sdc',
    kind: 'hdd',
    capacity_bytes: 8e12,
    serial: 'B2',
    model: 'Iron 8',
    temp: 31,
    asleep: true,
    reading_ts: at(2, 10),
    score: 88,
    risk: USUAL,
    power_on_hours: 3 * Y,
    warranty: { ends: '2027-11-30' },
    ...ok,
  },
  {
    dev: 'sdd',
    kind: 'ssd',
    capacity_bytes: 1e12,
    serial: 'B4',
    model: 'MX 1T',
    temp: 44,
    score: 62,
    risk: { times: 1.8, band: 'high' },
    wear_pct: 38,
    power_on_hours: 2.1 * Y,
    ...watch,
  },
  {
    dev: 'nvme1n1',
    kind: 'nvme',
    capacity_bytes: 1e12,
    serial: 'M2',
    model: 'SN 1T',
    temp: 71,
    score: 70,
    risk: USUAL,
    wear_pct: 12,
    power_on_hours: 1.4 * Y,
    ...watch,
  },
  {
    dev: 'sde',
    kind: 'hdd',
    transport: 'usb',
    capacity_bytes: 5e12,
    serial: 'U1',
    model: 'Elements',
    temp: null,
    verdict: 'unknown',
    label_key: null,
    label: '',
  },
];
const BAYS = new Map([
  ['sdb', { label: 'Bay 1' }],
  ['sdc', { label: 'Bay 2' }],
  ['sdd', { label: 'Bay 4' }],
  ['nvme1n1', { label: 'M.2 slot 2' }],
]);
const POOLS = new Map([
  ['sdb', { name: 'Tank' }],
  ['sdd', { name: 'Apps' }],
]);
const LIMITS = { hdd: [50, 55], nvme: [70, 80] };
const extra = {
  bays: BAYS,
  pools: POOLS,
  limits: LIMITS,
  front: '<section class="dhf"><button type="button" data-dh-dev="sdb">Bay 1</button></section>',
};

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
});
afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
  document.body.innerHTML = '';
});

const rowNames = (box) => [...box.querySelectorAll('tbody tr')].map((r) => r.querySelector('th strong').textContent);
const cellOf = (box, name, key) =>
  [...box.querySelectorAll('tbody tr')]
    .find((r) => r.querySelector('th strong').textContent === name)
    .querySelector(`.dh-cmp-${key}`);

describe('all drives side by side', () => {
  it('puts the drawn front on top, the stand-outs, then the table worst score first', () => {
    const box = CMP.compareTable(DRIVES, {}, vi.fn(), 'score', false, extra);
    expect(box.querySelector('.dh-cmp-head h3').textContent).toBe('All drives side by side');
    expect(box.querySelector('.dh-cmp-head .dh-sub').textContent).toMatch(
      /nothing is read from the drives, and no drive is woken/
    );
    expect(box.querySelector('[data-dh-back]')).not.toBe(null);
    expect(box.querySelector('.dhf').compareDocumentPosition(box.querySelector('.dh-cmp-cards'))).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING
    );
    expect(rowNames(box)).toEqual(['Bay 4', 'M.2 slot 2', 'Bay 1', 'Bay 2', 'Elements']);
    expect(box.querySelector('.dh-cmp-count h4').textContent).toBe('5 drives');
    expect(box.querySelector('.dh-cmp-count .dh-hint').textContent).toMatch(/^Worst score first\./);
    expect(box.querySelector('tbody th .dh-cmp-sub').textContent).toBe('1 TB SSD · Apps');
  });

  it('names the four stand-outs and opens a drive from a card or a row, not from the front', () => {
    const pick = vi.fn();
    const box = CMP.compareTable(DRIVES, {}, pick, 'score', false, extra);
    const cards = [...box.querySelectorAll('.dh-cmp-card')].map((c) => c.textContent.replace(/\s+/g, ' ').trim());
    expect(cards).toEqual([
      'HottestM.2 slot 271 °C, over its 70 °C limit',
      'Wearing fastestBay 438 % used in 2.1 years: 1.8× usual',
      'OldestBay 1On for 5.2 years',
      'Warranty endedBay 1Since Mar 2026',
    ]);
    expect(box.querySelector('.dh-cmp-cline.is-crit')).not.toBe(null);
    /** @type {HTMLElement} */ (box.querySelector('.dh-cmp-card')).click();
    expect(pick).toHaveBeenLastCalledWith('nvme1n1');
    /** @type {HTMLElement} */ (cellOf(box, 'Bay 1', 'size')).click();
    expect(pick).toHaveBeenLastCalledWith('sdb');
    pick.mockClear();
    /** @type {HTMLElement} */ (box.querySelector('.dhf [data-dh-dev]')).click();
    expect(pick).not.toHaveBeenCalled();
  });

  it('tints what stands out and shows a sleeping drive’s last reading with its time', () => {
    const box = CMP.compareTable(DRIVES, {}, vi.fn(), 'score', false, extra);
    expect(cellOf(box, 'Bay 4', 'risk').className).toMatch(/is-out/);
    expect(cellOf(box, 'Bay 4', 'risk').textContent).toBe('1.8× usual');
    expect(cellOf(box, 'Bay 4', 'wear').className).toMatch(/is-out/);
    expect(cellOf(box, 'M.2 slot 2', 'temp').className).toMatch(/is-out is-hot/);
    expect(cellOf(box, 'M.2 slot 2', 'temp').querySelector('.dh-tbar-tick').getAttribute('x')).toBe('80');
    expect(cellOf(box, 'Bay 1', 'age').className).toMatch(/is-out/);
    expect(cellOf(box, 'Bay 1', 'warranty').textContent).toBe('ended Mar 2026');
    expect(cellOf(box, 'Bay 2', 'warranty').textContent).toBe('until Nov 2027');
    expect(cellOf(box, 'Bay 2', 'health').textContent).toMatch(/Healthy\s*asleep, last 02:10/);
    expect(cellOf(box, 'Bay 2', 'temp').textContent).toMatch(/31 °C\s*at 02:10/);
    expect(cellOf(box, 'Bay 2', 'temp').className).toMatch(/is-asleep/);
    expect(cellOf(box, 'Bay 1', 'wear').textContent).toBe('Hard drive');
    expect(cellOf(box, 'Elements', 'temp').textContent).toBe('no reading');
    expect(cellOf(box, 'Elements', 'health').textContent).toMatch(/Can’t read/);
    expect(cellOf(box, 'Elements', 'warranty').textContent).toBe('unknown');
    expect(cellOf(box, 'Bay 4', 'health').querySelector('.is-pill')).not.toBe(null);
  });

  it('keeps one kind with the filter and sorts again on a header, keeping the focus there', () => {
    const box = CMP.compareTable(DRIVES, {}, vi.fn(), 'score', false, extra);
    document.body.append(box);
    const kinds = [...box.querySelectorAll('[data-cmp-kind]')].map((b) => b.textContent);
    expect(kinds).toEqual(['All 5', 'Hard drives', 'SSDs']);
    /** @type {HTMLElement} */ (box.querySelector('[data-cmp-kind="ssd"]')).click();
    expect(rowNames(box)).toEqual(['Bay 4', 'M.2 slot 2']);
    expect(box.querySelector('[data-cmp-kind="ssd"]').getAttribute('aria-pressed')).toBe('true');
    expect(document.activeElement).toBe(box.querySelector('[data-cmp-kind="ssd"]'));
    expect(box.querySelector('.dh-cmp-cards').textContent).not.toMatch(/Oldest Bay 1/);
    /** @type {HTMLElement} */ (box.querySelector('[data-cmp-kind="hdd"]')).click();
    expect(rowNames(box)).toEqual(['Bay 1', 'Bay 2', 'Elements']);
    /** @type {HTMLElement} */ (box.querySelector('[data-cmp-sort="temp"]')).click();
    expect(rowNames(box)).toEqual(['Bay 1', 'Bay 2', 'Elements']);
    expect(box.querySelector('th[aria-sort]').textContent).toBe('Temperature ↓');
    expect(document.activeElement).toBe(box.querySelector('[data-cmp-sort="temp"]'));
    expect(box.querySelector('.dh-cmp-count .dh-hint').textContent).not.toMatch(/Worst score first/);
  });

  it('falls back to the worst verdict first without scores, and shows no filter for one kind', () => {
    const plain = DRIVES.filter((d) => d.kind === 'hdd').map(({ score, risk, ...d }) => d);
    const box = CMP.compareTable(plain, {}, vi.fn(), 'score', false, extra);
    expect(box.querySelector('th[aria-sort]').textContent).toBe('Health ↓');
    expect(box.querySelector('[data-cmp-kind]')).toBe(null);
    expect([...box.querySelectorAll('thead th')].map((th) => th.textContent)).not.toContain('Score');
    expect(box.querySelector('.dh-cmp-legend').textContent).not.toMatch(/like new/);
  });

  it('words warranties, last readings and kinds', () => {
    expect(CMP.warrantyEnded('2026-12-14')).toBe(false);
    expect(CMP.warrantyEnded('2026-12-13')).toBe(true);
    expect(CMP.warrantyEnded('soon')).toBe(false);
    expect(CMP.warrantyShort('')).toBe('unknown');
    expect(CMP.lastWhen(at(2, 10), NOW.getTime() / 1000)).toMatch(/^02:10/);
    expect(CMP.lastWhen(at(2, 10) - 86400, NOW.getTime() / 1000)).toMatch(/^(13 Dec|Dec 13), 02:10/);
    expect(CMP.kindOf({ dev: 'nvme0n1' })).toBe('ssd');
    expect(CMP.kindOf({ kind: 'hdd' })).toBe('hdd');
    expect(CMP.kindOf({ dev: 'sdz' })).toBe('');
    expect(CMP.standOuts([], {})).toEqual({ hot: null, wear: null, old: null, ended: null });
  });
});

const RUN = {
  key: 'S5',
  dev: 'sdf',
  serial: 'S5',
  model: 'Pro 12',
  size_bytes: 12e12,
  erase: true,
  steps: ['smart_before', 'test_1', 'read', 'write', 'verify', 'test_2', 'smart_after'],
  step: 2,
  step_pct: 46,
  state: 'running',
  started: at(9, 12),
  speeds: { read: 212e6 },
  eta_secs: 31 * 3600,
  before: { counts: { 5: 0, 187: 0, 197: 0, 198: 0, 199: 0 }, taken: at(9, 12) },
  tests: [{ step: 'test_1', result: 'passed', lba: '-' }],
  read: { unreadable: 0, bad_places: [] },
};
const FREE = {
  dev: 'sdf',
  size_bytes: 12e12,
  free: true,
  in_use: null,
  check: null,
  serial: 'S5',
  model: 'Pro 12',
  burn_in: null,
  certificates: [],
  erase: { ok: true, why: '', confirm: 'S5', confirm_kind: 'serial' },
};
const CTX = { name: 'Bay 5', kind: '12 TB hard drive', reading: () => ({ temp: 38 }), limits: LIMITS };
const view = (drive, ui = {}) => {
  const host = document.createElement('div');
  host.innerHTML = String(BI.viewHtml(drive, ui, CTX));
  return host;
};

describe('the full new-drive check as a stepper', () => {
  it('starts at step 0 with the two ways as radio cards; erasing asks for the serial inline', () => {
    const host = view(FREE);
    expect(host.querySelector('#bi-title').textContent).toBe('Full new-drive check: Bay 5');
    expect([...host.querySelectorAll('.bi-rail .rg-stepper-n')].map((n) => n.textContent.trim())).toEqual([
      '0',
      '1',
      '2',
      '3',
      '4',
      '5',
    ]);
    expect(host.querySelector('.bi-rail [aria-current="step"]').textContent).toMatch(/Choose how to check/);
    expect(host.querySelector('input[value="read"]').checked).toBe(true);
    expect(host.querySelector('#bi-confirm')).toBe(null);
    expect(host.querySelector('[data-bi-act="start"]')).not.toBe(null);
    const erasing = view(FREE, { erase: true });
    expect(erasing.querySelectorAll('.bi-rail li').length).toBe(8);
    expect(erasing.querySelector('.bi-how #bi-confirm')).not.toBe(null);
    expect(erasing.querySelector('[data-bi-act="erase"]').hasAttribute('disabled')).toBe(true);
    const companion = view({ ...FREE, erase: { ok: false, why: 'edition' } });
    expect(companion.querySelector('input[value="erase"]').disabled).toBe(true);
    expect(companion.textContent).toMatch(/for Kiboto OS only/);
  });

  it('shows the running step: the list, the percent, the grid from the percent, speed and temperature', () => {
    const host = view({ ...FREE, burn_in: RUN });
    const lines = [...host.querySelectorAll('.bi-rail .rg-rail-line')].map((l) => l.textContent);
    expect(lines[0]).toMatch(/^Noted at 09:12/);
    expect(lines.slice(1, 4)).toEqual([
      'Passed.',
      '46 % · nothing unreadable so far',
      'Erases the drive. You chose this.',
    ]);
    expect(host.querySelector('.rg-head').textContent).toMatch(/Step 3 of 7/);
    expect(host.querySelector('.rg-head [data-bi-act="stop"]')).not.toBe(null);
    expect(host.querySelector('.bi-big').textContent).toMatch(/46 %\s*of this step · ends in about 8/);
    expect(host.querySelectorAll('.bi-grid rect').length).toBe(140);
    expect(host.querySelectorAll('.bi-grid rect.is-done').length).toBe(64);
    expect(host.querySelectorAll('.bi-grid rect.is-now').length).toBe(1);
    expect(host.querySelector('.bi-stats').textContent).toMatch(/Reading at\s*212 MB\/s/);
    expect(host.querySelector('.bi-stats').textContent).toMatch(/Drive is at\s*38 °C pauses at 52 °C/);
    expect(host.querySelector('.bi-side').textContent).toMatch(/At 52 °C it stops/);
    expect(host.querySelector('.bi-side').textContent).toMatch(/Bay 5 stays out of use/);
    expect([...host.querySelectorAll('.bi-counters li .dh-hint:first-child')].map((n) => n.textContent)).toEqual([
      'Replaced sectors',
      'Sectors waiting to be replaced',
      'Unreadable sectors',
      'Errors it could not correct',
      'Cable transfer errors',
    ]);
    expect(host.querySelector('.bi-left').textContent).toMatch(/About 1d 7h 0m left in all/);
    expect(host.querySelector('[data-bi-close].is-primary').textContent).toBe('Close, keep checking');
    expect(host.querySelector('[data-bi-act="discard"]')).toBe(null);
  });

  it('marks places it could not read, and counters that grew', () => {
    const bad = { ...RUN, read: { unreadable: 2, bad_places: [0, 6e12] }, after: { counts: { 5: 3 } } };
    const host = view({ ...FREE, burn_in: bad });
    expect(host.querySelectorAll('.bi-grid rect.is-bad').length).toBe(2);
    expect(host.querySelector('.bi-rail .is-current .rg-rail-line').textContent).toBe(
      '46 % · Places it couldn’t read: 2'
    );
    expect(host.querySelector('.bi-counters .is-grew').textContent).toMatch(/3\s*before 0/);
    expect(BI.railLine({ ...RUN, step: 6, tests: [{ step: 'test_2', result: 'not_run' }] }, 'test_2', 5)).toBe(
      'The drive would not run it.'
    );
    expect(BI.railLine({ ...RUN, step: 6 }, 'read', 2)).toBe('');
  });

  it('a paused check says why, asks for the serial while erasing is ahead and offers Discard', () => {
    const paused = { ...RUN, state: 'paused', why: 'too_hot', why_params: { temp: 53 } };
    const host = view({ ...FREE, burn_in: paused });
    expect(host.querySelector('.rg-head [data-bi-act="resume"]')).not.toBe(null);
    expect(host.querySelector('.bi-paused').textContent).toMatch(/reached 53 °C/);
    expect(host.querySelector('#bi-confirm')).not.toBe(null);
    expect(host.querySelector('.bi-stats').textContent).not.toMatch(/Reading at/);
    expect(host.querySelector('.bi-ends .is-warn.is-on').textContent).toMatch(/reached 53 °C/);
    expect(host.querySelector('.bi-discard').textContent).toMatch(/Forgets this check, so Bay 5 can be used again/);
    const later = view({ ...FREE, burn_in: { ...paused, step: 5 } });
    expect(later.querySelector('#bi-confirm')).toBe(null);
  });

  it('says when the drive cannot be checked this way', () => {
    expect(view(null).textContent).toMatch(/not connected now/);
    expect(view({ ...FREE, free: false }).textContent).toMatch(/This drive is in use/);
    expect(view({ ...FREE, check: { dev: 'sdf' } }).textContent).toMatch(/plain read check runs/);
  });
});

describe('in the Drive Health window', () => {
  beforeEach(() => dh._test.reset());

  it('fills the window, switches the choice, starts it and closes back to Drive Health', async () => {
    document.body.innerHTML = '<div id="drive-health-window"><div class="dh-body"></div></div>';
    const win = /** @type {HTMLElement} */ (document.getElementById('drive-health-window'));
    api.get.mockResolvedValue({ drives: [FREE] });
    api.post.mockResolvedValue({ status: 'started' });
    const root = await BI.openDriveCheck('sdf', CTX);
    expect(root.tagName).toBe('SECTION');
    expect(root.previousElementSibling?.className).toBe('dh-body');
    expect(win.classList.contains('dh-guiding')).toBe(true);
    const erase = /** @type {HTMLInputElement} */ (root.querySelector('input[value="erase"]'));
    erase.checked = true;
    erase.dispatchEvent(new Event('change', { bubbles: true }));
    expect(document.activeElement?.id).toBe('bi-confirm');
    const go = /** @type {HTMLButtonElement} */ (root.querySelector('[data-bi-act="erase"]'));
    const typed = /** @type {HTMLInputElement} */ (root.querySelector('#bi-confirm'));
    typed.value = 'S5';
    typed.dispatchEvent(new Event('input'));
    expect(go.disabled).toBe(false);
    go.click();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/drives/sdf/burn-in/erase', { confirm: 'S5' }));
    /** @type {HTMLElement} */ (root.querySelector('[data-bi-close]')).click();
    expect(root.isConnected).toBe(false);
    expect(win.classList.contains('dh-guiding')).toBe(false);
  });

  it('Drive Health hands the check its bay name, kind, readings and limits; compare draws the front', async () => {
    const health = {
      drives: [{ ...FREE, ...ok, kind: 'hdd', capacity_bytes: 12e12, temp: 38, serial: 'S5' }],
      limits: LIMITS,
    };
    api.get.mockImplementation(async (url) => {
      if (url.startsWith('/api/drives/health')) return health;
      if (url.includes('/timeline')) return { events: [] };
      if (url.startsWith('/api/drives/attributes')) return { attributes: {} };
      throw Object.assign(new Error('Not Found'), { status: 404 });
    });
    const open = vi.fn();
    /** @type {any} */ (window).openDriveCheck = open;
    await dh.openDriveHealth();
    await dh.showCompare();
    await vi.waitFor(() => expect(document.querySelector('.dh-compare .dhf')).not.toBe(null));
    expect(document.querySelector('.dh-bay-grid')).toBe(null);
    const hook = document.createElement('button');
    hook.dataset.dhHook = 'check';
    document.getElementById('drive-health-window')?.append(hook);
    dh.selectDrive('sdf');
    hook.click();
    expect(open).toHaveBeenCalledWith('sdf', expect.objectContaining({ kind: '12 TB hard drive', limits: LIMITS }));
    expect(open.mock.calls[0][1].reading()).toMatchObject({ temp: 38 });
    delete (/** @type {any} */ (window).openDriveCheck);
  });
});
