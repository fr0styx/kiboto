// Drive health leftovers (drivecv-d): the SSD limits in Settings (life left, data written), a year's
// charts from the daily summary (each day's highest and lowest temperature, wear, data written), and
// the replacement guide's take-out steps and rebuild time. Nothing here reads or wakes a drive.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), request: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/chassis-visualizer.js', () => ({ triggerLocateDisk: vi.fn(async () => {}) }));

const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const C = await import('../components/drive-charts.js');
const H = await import('../components/drive-health-history.js');
const S = await import('../components/drive-health-settings.js');
const rg = await import('../components/drive-replace-guide.js');

const NOW = 1765000000;
const DAY = 86400;
const flush = async (n = 6) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};

describe('a year of charts', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(NOW * 1000);
  });
  afterEach(() => {
    vi.useRealTimers();
    delete globalThis.kibotoUser;
  });

  it('offers 1 year beside Today, 30 and 90 days, in the switch and in For me', () => {
    expect(H.RANGES).toEqual([1, 30, 90, 365]);
    expect(H.rangeWord(365)).toBe('1 year');
    expect(H.rangeWord(1)).toBe('Today');
    const box = document.createElement('div');
    box.innerHTML = H.rangeSwitchHtml(365);
    const pressed = [...box.querySelectorAll('[data-dh-range]')].map((b) => [
      b.textContent,
      b.getAttribute('aria-pressed'),
    ]);
    expect(pressed).toEqual([
      ['Today', 'false'],
      ['30 days', 'false'],
      ['90 days', 'false'],
      ['1 year', 'true'],
    ]);
    box.innerHTML = String(S.forMeHtml({ unit: 'c', technical: false, range: 365 }));
    const year = /** @type {HTMLInputElement} */ (box.querySelector('input[name="dh-range"][value="365"]'));
    expect(year.checked).toBe(true);
    expect(year.nextElementSibling.textContent).toBe('1 year');
  });

  it('draws each day’s highest and lowest temperature, and the wear and data written per day', () => {
    const days = [300, 200, 199, 2, 1];
    const h = {
      daily: true,
      samples: days.length,
      days: 299,
      temp: {
        points: days.map((d, i) => [NOW - d * DAY, 40 + i]),
        low: days.map((d, i) => [NOW - d * DAY, 30 + i]),
        min: 30,
        max: 44,
        avg: 37,
        now: 44,
      },
      counters: {},
      wear: [
        [NOW - 300 * DAY, 4],
        [NOW - DAY, 6],
      ],
      written: [
        [NOW - 300 * DAY, 30.5],
        [NOW - DAY, 41.2],
      ],
    };
    const box = H.historyBody(h, {
      days: 365,
      width: 600,
      limits: [{ value: 50, label: 'Warm', className: 'is-warm' }],
    });
    expect(box.textContent).toContain('A year shows each day’s highest and lowest temperature.');
    const temp = box.querySelector('.dh-tchart.is-temp');
    expect(temp.querySelectorAll('.dh-chart-line.is-low').length).toBe(2); // two runs: a gap of 197 days between
    expect(temp.querySelectorAll('.dh-tc-gap').length).toBeGreaterThan(0); // the days without a row
    expect(temp.querySelector('.dh-tc-readout').textContent).toContain('44 °C');
    const titles = [...box.querySelectorAll('figcaption')].map((c) => c.textContent);
    expect(titles).toContain('Rated writes used: 4% to 6%');
    expect(titles.some((x) => x.startsWith('Data written: 41.2 TB in all, 10.7 TB'))).toBe(true);
    // the stored values' 90 days are not used for a year
    const wearOnly = H.historyBody(
      { ...h, wear: [], written: [] },
      { days: 365, attrs: { 'nvme.percentage_used': { points: [[NOW - DAY, 9]] } } }
    );
    expect([...wearOnly.querySelectorAll('figcaption')].map((c) => c.textContent).join()).not.toContain('Rated writes');
  });

  it('ticks a year by about two months and keeps the low line inside the drawing', () => {
    const ticks = C.dayTicks(NOW - 365 * DAY, NOW, 7);
    expect(ticks.length).toBeGreaterThan(3);
    expect(ticks.length).toBeLessThanOrEqual(7);
    const fig = C.timeChart(
      [
        [NOW - 3 * DAY, 40],
        [NOW - 2 * DAY, 41],
      ],
      {
        title: 'x',
        unit: '°C',
        days: 365,
        now: NOW,
        low: [
          [NOW - 3 * DAY, 20],
          [NOW - 2 * DAY, 22],
          [NOW - 900 * DAY, 1], // outside the year: left out
        ],
      }
    );
    const ys = [...fig.querySelectorAll('.dh-tc-tick')].map((n) => n.textContent).filter((x) => x.endsWith('°C'));
    expect(Number(ys[0].replace(/\D+$/, ''))).toBeLessThanOrEqual(20); // the scale reaches the lowest reading
    expect(fig.querySelector('.dh-chart-line.is-low').getAttribute('d')).toMatch(/^M[\d.]+ [\d.]+ L/);
  });
});

describe('SSD limits in Settings', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.clearAllMocks();
  });

  it('shows the limits, with inputs only for those who may change them', () => {
    const box = document.createElement('div');
    box.innerHTML = String(S.ssdLimitsHtml({ life_warn_pct: 20, written_tb_warn: null }, true));
    expect(box.querySelector('h4').textContent).toBe('SSD limits');
    const life = /** @type {HTMLInputElement} */ (box.querySelector('#dh-set-life'));
    expect([life.value, life.min, life.max]).toEqual(['20', '10', '50']);
    const tbw = /** @type {HTMLInputElement} */ (box.querySelector('#dh-set-tbw'));
    expect([tbw.value, tbw.placeholder]).toEqual(['', 'Off']);
    expect(box.querySelector('label[for="dh-set-life"]').textContent).toBe('Warn when life left is at');
    box.innerHTML = String(S.ssdLimitsHtml({ life_warn_pct: 25, written_tb_warn: 600 }, false));
    expect(box.querySelector('input')).toBeNull();
    expect(box.textContent).toContain('25 %');
    expect(box.textContent).toContain('600 TB');
    box.innerHTML = String(S.ssdLimitsHtml({ life_warn_pct: 20, written_tb_warn: null }, false));
    expect(box.querySelector('tr:last-child td').textContent.trim()).toBe('Off');
  });

  it('saves a change at once, kept within bounds, and judges the drives again', async () => {
    const host = document.createElement('div');
    host.hidden = true;
    document.body.append(host);
    api.get.mockResolvedValue({ life_warn_pct: 20, written_tb_warn: null });
    api.put.mockImplementation(async (_url, body) => ({ ...body, defaults: {} }));
    const onSaved = vi.fn();
    await S.mountSsdLimits(host, true, onSaved);
    expect(host.hidden).toBe(false);
    const life = /** @type {HTMLInputElement} */ (host.querySelector('#dh-set-life'));
    life.value = '70';
    life.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(api.put).toHaveBeenLastCalledWith(S.SSD_URL, { life_warn_pct: 50, written_tb_warn: null });
    expect(onSaved).toHaveBeenCalledTimes(1);
    expect(/** @type {HTMLInputElement} */ (host.querySelector('#dh-set-life')).value).toBe('50');
    const tbw = /** @type {HTMLInputElement} */ (host.querySelector('#dh-set-tbw'));
    tbw.value = '600';
    tbw.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(api.put).toHaveBeenLastCalledWith(S.SSD_URL, { life_warn_pct: 50, written_tb_warn: 600 });
    const empty = /** @type {HTMLInputElement} */ (host.querySelector('#dh-set-tbw'));
    empty.value = '';
    empty.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(api.put).toHaveBeenLastCalledWith(S.SSD_URL, { life_warn_pct: 50, written_tb_warn: null });
    // a refused save says so and shows what is kept
    api.put.mockRejectedValueOnce(new Error('Not allowed'));
    const again = /** @type {HTMLInputElement} */ (host.querySelector('#dh-set-life'));
    again.value = '30';
    again.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(showToast).toHaveBeenLastCalledWith('Could not change that: Not allowed', 'error');
    expect(/** @type {HTMLInputElement} */ (host.querySelector('#dh-set-life')).value).toBe('50');
    // other inputs are not this card's business
    const other = document.createElement('input');
    host.append(other);
    other.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(api.put).toHaveBeenCalledTimes(4);
  });

  it('stays hidden on a server without the setting', async () => {
    const host = document.createElement('div');
    host.hidden = true;
    api.get.mockRejectedValue(new Error('404'));
    await S.mountSsdLimits(host, true);
    expect(host.hidden).toBe(true);
    await S.mountSsdLimits(null, true);
  });

  it('says how long readings are kept: 90 days, then one a day for a year', () => {
    const box = document.createElement('div');
    box.innerHTML = String(S.settingsHtml({ intervals: null, limits: {}, schedule: null }));
    expect(box.querySelector('#dh-set-sleep').textContent).toContain('90 days, then one a day for a year');
    expect(box.querySelector('#dh-set-ssd').hidden).toBe(true); // filled once the server answers
  });
});

const GUIDE = {
  dev: 'sdb',
  model: 'Tired 8T',
  serial: 'OLD1',
  size_bytes: 8e12,
  verdict: 'soon',
  bay: { kind: 'bay', slot: 2, label: '' },
  pool: { id: 'tank', name: 'Tank' },
  replaceable: true,
  managed: true,
  redundancy: { key: 'one_left', can_lose: 1 },
  others: [{ dev: 'sda', verdict: 'ok', bay: { kind: 'bay', slot: 1, label: '' } }],
  spares: [],
  checked_at: NOW,
  take_out: { how: 'hot_swap', host_says: true },
  rebuild: { low_s: 22500, high_s: 45000, bytes: 4e12, basis: 'check' },
};

describe('the replacement guide: taking it out, and the rebuild’s time', () => {
  it('says a time as a range with "about"', () => {
    expect(rg.aboutRange(22500, 45000)).toBe('about 6–13 h');
    expect(rg.aboutRange(1200, 2400)).toBe('about 20–40 min');
    expect(rg.aboutRange(30, 40)).toBe('about 1–2 min');
    expect(rg.aboutRange(3 * DAY, 5 * DAY)).toBe('about 3–5 days');
    expect(rg.aboutRange(7200, 7300)).toBe('about 2–3 h'); // always two ends
  });

  it('says how long the rebuild takes and what that comes from', () => {
    expect(rg.rebuildSaid(GUIDE)).toBe(
      'The rebuild takes about 6–13 h. From the 4 TB it copies and how fast the pool’s drives read in their last full check.'
    );
    expect(rg.rebuildSaid({ ...GUIDE, rebuild: { ...GUIDE.rebuild, basis: 'usual' } })).toContain(
      'the usual speed of this kind of drive'
    );
    expect(rg.rebuildSaid({ ...GUIDE, rebuild: null })).toBe('');
    expect(rg.stepLines(GUIDE).rebuild).toBe('about 6–13 h');
    expect(rg.stepLines({ ...GUIDE, rebuild: null }).rebuild).toBe('');
  });

  it('takes the drive out while this Kiboto runs only where the host says so', () => {
    const box = document.createElement('div');
    box.innerHTML = String(rg.takeOutHtml(GUIDE));
    expect(box.querySelector('ol').dataset.rgHow).toBe('hot_swap');
    expect([...box.querySelectorAll('li')].map((li) => li.textContent)).toEqual([
      'Pull Bay 2 while this Kiboto runs: the host says its port can be swapped live.',
      'Slide the new drive in.',
    ]);
    expect(box.textContent).toContain('Don’t pull Bay 1: the pool’s files are kept there.');
    expect(rg.stepLines(GUIDE).swap).toBe('While this Kiboto runs');
    for (const [take, first] of [
      [{ how: 'power_off', host_says: false }, 'the host says its port cannot be swapped while it runs'],
      [{ how: 'power_off', host_says: null }, 'the host does not say its port can be swapped while it runs'],
      [undefined, 'the host does not say its port can be swapped while it runs'],
    ]) {
      box.innerHTML = String(rg.takeOutHtml({ ...GUIDE, take_out: take, others: [] }));
      const steps = [...box.querySelectorAll('li')].map((li) => li.textContent);
      expect(steps[0]).toContain(first);
      expect(steps.slice(1)).toEqual(['Pull Bay 2 and slide the new drive in.', 'Start this Kiboto again.']);
      expect(box.textContent).not.toContain('Don’t pull');
    }
    expect(rg.stepLines({ ...GUIDE, take_out: { how: 'power_off' } }).swap).toBe('After a shutdown');
  });

  it('puts the take-out on the swap step and the time on the rebuild step', () => {
    const box = document.createElement('div');
    box.innerHTML = String(rg.bodyHtml(GUIDE, null, 4));
    const swap = box.querySelector('[data-rg-key="swap"]');
    expect(swap.textContent).toContain('With no free bay, take the old one out first.');
    expect(swap.querySelector('.rg-take-out')).not.toBeNull();
    expect(box.querySelector('[data-rg-key="rebuild"] .rg-rebuild-time').textContent).toContain('about 6–13 h');
    // a drive in no pool: only how it comes out
    box.innerHTML = String(rg.bodyHtml({ ...GUIDE, pool: null, rebuild: null, others: [] }, null, 4));
    expect(box.querySelector('[data-rg-key="swap"] .rg-take-out')).not.toBeNull();
    expect(box.querySelector('.rg-rebuild-time')).toBeNull();
  });
});
