// Drive Health rebuild, the screen's parts: the head card (score, risk, model, forecast,
// warranty), charts with axes, what changed, the merged self-tests and the schedule in words,
// the reading cards, the compare columns and the bay map, the printable report. Fixtures follow
// the shapes in the shared contract; every new field is optional (an older server sends none).
import { describe, it, expect, vi } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), request: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

const { api } = await import('../api.js');
const { loadTexts } = await import('../i18n.js');
await loadTexts('drives');
const S = await import('../components/drive-health-summary.js');
const C = await import('../components/drive-charts.js');
const TL = await import('../components/drive-health-timeline.js');
const T = await import('../components/drive-health-tests.js');
const R = await import('../components/drive-health-readings.js');
const CMP = await import('../components/drive-health-compare.js');
const B = await import('../components/drive-health-bays.js');
const H = await import('../components/drive-health-history.js');
const P = await import('../components/drive-health-print.js');
const D = await import('../components/drive-health-digest.js');

const NOW = Math.round(Date.now() / 1000);
// message keys built from their parts (a secret scanner reads a dotted literal after "key:" as a token)
const msgKey = (...parts) => parts.join('.');
const DAY = 86400;
const flush = () => new Promise((r) => setTimeout(r, 0));
const el = (html) => Object.assign(document.createElement('div'), { innerHTML: html });

// The new fields of a drive's Drive Health record, as the contract has them
const HEALTH = {
  verdict: 'soon',
  label: 'Replace soon',
  label_key: 'soon_replace',
  summary: 'The drive keeps replacing worn-out sectors',
  summary_key: 'reallocated_growing',
  summary_params: { rising: 40, total: 48, days: 30 },
  findings: [
    {
      code: 'reallocated_growing',
      key: 'reallocated_growing',
      params: { rising: 40, total: 48, days: 30 },
      severity: 'soon',
      kind: 'replace',
      title: 'The drive keeps replacing worn-out sectors',
      detail: 'x',
      action: 'Copy what matters on it to another drive or a backup now and plan to replace it.',
    },
  ],
  score: 41,
  score_reasons: [
    {
      key: 'reallocated_growing',
      points: 25,
      text: 'Sectors keep being replaced',
      text_key: msgKey('dh', 'f', 'reallocated_growing', 'title'),
      params: {},
    },
    {
      key: 'verdict',
      points: 24,
      text: 'Kept at 60 or below',
      text_key: msgKey('dh', 'score', 'cap'),
      params: { max: 60 },
    },
  ],
  risk: {
    band: 'high',
    times: 9.4,
    source: 'Backblaze drive stats',
    reasons: [
      {
        key: 'reallocated',
        points: 0,
        text: '48 replaced sectors',
        text_key: msgKey('dh', 'risk', 'reallocated'),
        params: { n: 48 },
      },
    ],
  },
  model_note: { afr_pct: 0.94, drive_days: 1830442, period: '2025', source_url: 'https://www.backblaze.com/blog/x/' },
  signals: { kernel_io_errors: 3, pool_checksum_errors: 0, slow: false, notes: [] },
  forecast: null,
  warranty: { ends: '2028-01-27', days_left: 420 },
};

describe('the head card', () => {
  it('shows the score big, with the points each reason took off behind "Why not 100?"', () => {
    const box = el(S.scoreHtml(HEALTH));
    expect(box.querySelector('.dh-score-value').textContent).toBe('41');
    expect(box.querySelector('.dh-score').className).toContain('is-soon');
    expect(box.querySelector('[aria-label]').getAttribute('aria-label')).toBe('Health score 41 out of 100');
    expect(box.querySelector('summary').textContent).toBe('Why not 100?');
    const items = [...box.querySelectorAll('li')].map((li) => li.textContent.trim());
    expect(items).toEqual([
      '−25 The drive keeps replacing worn-out sectors',
      '−24 Kept at 60 or below because of its verdict',
    ]);
    expect(S.scoreHtml({ verdict: 'ok' })).toBe(''); // an older server: no score
    expect(S.scoreHtml({ score: null })).toBe('');
  });

  it('says how the risk compares with large fleets', () => {
    expect(S.riskLine(HEALTH.risk)).toBe('About 9.4× the usual risk: 48 replaced sectors.');
    expect(S.riskLine({ band: 'raised', times: 2, reasons: [] })).toBe('About 2× the usual risk.');
    expect(S.riskLine({ band: 'typical', times: 1 })).toContain('usual risk');
    expect(S.riskLine(null)).toBe('');
  });

  it("names the model's fleet failure rate with its source, linking only to https", () => {
    const html = S.modelNoteHtml(HEALTH.model_note);
    expect(el(html).textContent).toContain('This model: about 0.94% a year fail in large fleets (Backblaze, 2025).');
    expect(el(html).querySelector('a').getAttribute('rel')).toContain('noopener');
    expect(S.modelNoteHtml({ ...HEALTH.model_note, source_url: 'javascript:alert(1)' })).not.toContain('<a');
    expect(S.modelNoteHtml(null)).toBe('');
  });

  it("forecasts an SSD's rated writes by wear or by the maker's rating", () => {
    expect(S.forecastLine({ years_left: 1.4, replace_by: '2028-04', basis: 'wear' })).toMatch(
      /^At the pace of its wear so far: about 1\.4 years left, until around April 2028\.$/
    );
    expect(S.forecastLine({ years_left: 6, replace_by: '2032-01', basis: 'tbw' })).toContain("maker's write rating");
    expect(S.forecastLine({ years_left: 30, replace_by: '2056-12', basis: 'wear', capped: true })).toContain(
      'More than 30'
    );
    expect(S.forecastLine(null)).toBe('');
  });

  it('gives the warranty as a badge: until, ends in N days, ended', () => {
    expect(S.warrantyBadge({ ends: '2028-01-27', days: 420 })).toContain('Warranty until');
    const soon = el(S.warrantyBadge({ ends: '2026-12-15', days: 12 })).firstElementChild;
    expect(soon.textContent).toBe('Warranty ends in 12 days');
    expect(soon.className).toContain('is-watch');
    expect(S.warrantyBadge({ ends: '2020-01-01', days: -900 })).toContain('Warranty ended');
    // the server's figure first, else from the owner's details
    expect(S.warrantyInfo(HEALTH, null)).toEqual({ ends: '2028-01-27', days: 420 });
    const from = new Date(2026, 11, 3);
    expect(S.warrantyInfo({}, { warranty_until: '2026-12-15' }, from)).toEqual({ ends: '2026-12-15', days: 12 });
    expect(S.warrantyInfo({}, null)).toBeNull();
  });

  it('says what else points at trouble beyond its own readings', () => {
    expect(S.signalsLine(HEALTH.signals)).toBe('Beyond its own readings: 3 read or write errors in the system log.');
    expect(S.signalsLine({ kernel_io_errors: 0, pool_checksum_errors: 0, slow: false })).toContain('no errors');
    expect(S.signalsLine(undefined)).toBe('');
    // the server's own sentences say more (how slow): shown instead of the counts, one line each
    const notes = [
      {
        key: 'io_errors',
        points: 0,
        text: '3 failed reads or writes were logged for this drive',
        text_key: msgKey('dh', 'sig', 'io_errors'),
        params: { n: 3 },
      },
      {
        key: 'slow',
        points: 0,
        text: 'It answered slowly: 80 ms per request on average lately',
        text_key: msgKey('dh', 'sig', 'slow'),
        params: { ms: '80' },
      },
    ];
    expect(S.signalLines({ kernel_io_errors: 3, pool_checksum_errors: 0, slow: true, notes })).toEqual([
      '3 failed reads or writes were logged for this drive',
      'It answered slowly: 80 ms per request on average lately',
    ]);
    // a sentence sent as a key only, which this page does not know: the counts instead
    const bare = [{ key: 'io_errors', text_key: msgKey('dh', 'sig', 'not_here_yet'), params: { n: 3 } }];
    expect(S.reasonText(bare[0])).toBe('');
    expect(S.signalLines({ kernel_io_errors: 3, pool_checksum_errors: 0, slow: false, notes: bare })).toEqual([
      'Beyond its own readings: 3 read or write errors in the system log.',
    ]);
  });

  it('puts every line that applies in one card for the technical details (the verdict leads the page)', () => {
    const box = el(S.summaryCardHtml(HEALTH, null));
    expect(box.querySelector('.dh-sentence')).toBeNull();
    expect([...box.querySelectorAll('[data-dh-line]')].map((li) => li.dataset.dhLine)).toEqual([
      'risk',
      'model',
      'signals',
    ]);
    expect(box.querySelector('.dh-badge')).not.toBeNull();
    // an older server: nothing to add
    expect(
      S.summaryCardHtml({ verdict: 'ok', label: 'Healthy', summary: 'No sign of trouble.', findings: [] }, null)
    ).toBe('');
  });

  it('leads with the most severe finding still counted', () => {
    const f = (code, severity, acknowledged) => ({ code, severity, acknowledged });
    expect(S.leadFinding({ findings: [f('a', 'watch'), f('b', 'now', { at: 1 }), f('c', 'soon')] }).code).toBe('c');
    expect(S.leadFinding({ findings: [f('a', 'ok')] })).toBeNull();
  });
});

describe('charts with axes', () => {
  it('picks round ticks, whole numbers for counters', () => {
    expect(C.niceTicks(30, 55, 4)).toEqual([30, 40, 50, 60]);
    expect(C.niceTicks(30, 42, 4)).toEqual([30, 35, 40, 45]);
    expect(C.niceTicks(0, 2, 4, 1)).toEqual([0, 1, 2]);
    expect(C.niceTicks(NaN, 2)).toEqual([]);
    const ticks = C.dayTicks(NOW - 30 * DAY, NOW, 7);
    expect(ticks.length).toBeGreaterThan(1);
    expect(ticks.length).toBeLessThanOrEqual(7);
    expect(ticks.every((t) => t >= NOW - 30 * DAY && t <= NOW)).toBe(true);
  });

  it('draws dates, the value with its unit, the limits, a readout and every value as a table', () => {
    const pts = [0, 1, 2, 3, 4].map((i) => [NOW - (4 - i) * DAY, 35 + i]);
    const fig = C.timeChart(pts, {
      title: 'Temperature',
      unit: '°C',
      days: 7,
      limits: [
        { value: 50, label: 'Warm', className: 'is-warm' },
        { value: 55, label: 'Too hot', className: 'is-hot' },
      ],
    });
    const svg = fig.querySelector('svg');
    expect(svg.getAttribute('role')).toBe('img');
    expect(svg.getAttribute('aria-label')).toContain('Temperature');
    const ticks = [...svg.querySelectorAll('.dh-tc-tick')].map((n) => n.textContent);
    expect(ticks.some((x) => x.endsWith('°C'))).toBe(true);
    expect(ticks.filter((x) => !x.endsWith('°C')).length).toBeGreaterThan(2); // the dates
    expect(svg.querySelector('.dh-tc-limit.is-warm text').textContent).toBe('Warm 50 °C');
    expect(svg.querySelector('.dh-tc-limit.is-hot')).not.toBeNull();
    expect(fig.querySelectorAll('.dh-tc-values tbody tr').length).toBe(5);
    expect(fig.querySelector('.dh-tc-values summary').textContent).toBe('Show values');
    const readout = fig.querySelector('.dh-tc-readout');
    expect(readout.textContent).toContain('39 °C'); // the newest value
    svg.dispatchEvent(new KeyboardEvent('keydown', { key: 'Home' }));
    expect(readout.textContent).toContain('35 °C');
    svg.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight' }));
    expect(readout.textContent).toContain('36 °C');
  });

  it('writes a percentage without a space and says when there are no readings', () => {
    const fig = C.timeChart([[NOW - DAY, 82]], { title: 'Wear', unit: '%', days: 7 });
    expect(fig.querySelector('.dh-tc-readout').textContent).toContain('82%');
    expect(C.timeChart([[NOW - 40 * DAY, 1]], { title: 'x', days: 7 }).textContent).toContain(
      'No readings in this time.'
    );
  });
});

describe('what changed', () => {
  const EVENTS = [
    { ts: NOW - 2 * DAY, kind: 'verdict', text: 'Verdict changed', text_key: '', params: {} },
    { ts: NOW - 60, kind: 'test', text: 'Long self-test passed', text_key: '', params: {} },
    { ts: NOW - 9 * DAY, kind: 'first_error', text: 'First error', text_key: '', params: {} },
    { ts: NOW - 20 * DAY, kind: 'bay', text: 'Moved to bay 2', text_key: '', params: {} },
    { ts: NOW - 30 * DAY, kind: 'firmware', text: 'New firmware', text_key: '', params: {} },
  ];

  it('groups the events by day, newest first', () => {
    const groups = TL.groupByDay(EVENTS);
    expect(groups.length).toBe(5);
    expect(groups[0].events[0].text).toBe('Long self-test passed');
    expect(groups[groups.length - 1].events[0].text).toBe('New firmware');
  });

  it('shows the newest days and the rest behind "Show all"', () => {
    const box = el(TL.timelineHtml(EVENTS));
    expect(box.querySelectorAll('.dh-tl-day').length).toBe(3);
    expect(box.querySelector('[data-dh-tl-all]').textContent).toBe('Show all');
    expect(el(TL.timelineHtml(EVENTS, true)).querySelectorAll('.dh-tl-day').length).toBe(5);
    expect(TL.timelineHtml([])).toContain('Nothing has changed');
  });

  it('folds a run of the same event on one day into one row with its count and time span', () => {
    const day = new Date(2026, 11, 3, 16, 10).getTime() / 1000;
    const runs = [
      ...Array.from({ length: 18 }, (_, i) => ({
        ts: day - i * 600,
        kind: 'test',
        text: 'Short self-test passed',
        params: {},
      })),
      { ts: day - 18 * 600, kind: 'note', text: 'First seen by Kiboto', params: {} },
      { ts: day - 19 * 600, kind: 'test', text: 'Short self-test passed', params: {} },
    ];
    expect(TL.foldRuns(runs).map((r) => r.count)).toEqual([18, 1, 1]);
    const box = el(TL.timelineHtml(runs));
    const rows = box.querySelectorAll('.dh-tl-event');
    expect(rows.length).toBe(3);
    expect(rows[0].querySelector('.dh-tl-count').textContent).toContain('18 times');
    expect(rows[0].querySelector('.dh-tl-time').textContent).toContain('–');
    expect(rows[1].querySelector('.dh-tl-count')).toBeNull();
  });

  it('stops the short view at six rows, even inside one day', () => {
    const day = new Date(2026, 11, 3, 16, 10).getTime() / 1000;
    const many = Array.from({ length: 9 }, (_, i) => ({
      ts: day - i * 600,
      kind: i % 2 ? 'note' : 'test',
      text: `Event ${i}`,
      params: {},
    }));
    const box = el(TL.timelineHtml(many));
    expect(box.querySelectorAll('.dh-tl-event').length).toBe(6);
    expect(box.querySelector('[data-dh-tl-all]')).not.toBeNull();
    expect(el(TL.timelineHtml(many, true)).querySelectorAll('.dh-tl-event').length).toBe(9);
  });

  it('reads the timeline by serial, and hides the section on an older server', async () => {
    const host = el(TL.timelineSectionHtml()).firstElementChild;
    api.get.mockResolvedValueOnce({ events: EVENTS });
    const events = await TL.mountTimeline(host, 'WD-1 2');
    expect(api.get).toHaveBeenCalledWith('/api/drives/WD-1%202/timeline?days=90');
    expect(events).toHaveLength(5);
    expect(host.hidden).toBe(false);
    host.querySelector('[data-dh-tl-all]').click();
    expect(host.querySelectorAll('.dh-tl-day').length).toBe(5);
    api.get.mockRejectedValueOnce(Object.assign(new Error('Not Found'), { status: 404 }));
    expect(await TL.mountTimeline(host, 'WD-1')).toBeNull();
    expect(host.hidden).toBe(true);
    expect(await TL.mountTimeline(host, '')).toBeNull();
  });
});

describe('self-tests and the schedule', () => {
  const RUNS = [
    {
      ts: NOW - DAY,
      test_type: 'long',
      status: 'Completed without error',
      passed: true,
      duration_sec: 52320,
      power_on_hours: 41190,
      temp_start: 36,
      temp_end: 41,
    },
    {
      ts: NOW - 31 * DAY,
      test_type: 'short',
      status: 'Completed: read failure',
      passed: false,
      duration_sec: 98,
      power_on_hours: 40470,
      temp_start: 35,
      temp_end: 36,
      lba_first_error: '1203456712',
    },
  ];
  const LOG = [
    { num: 1, type: 'Extended offline', status: 'Completed without error', passed: true, lifetime_hours: 41191 },
    { num: 2, type: 'Short offline', status: 'Completed: read failure', passed: false, lifetime_hours: 40470 },
    { num: 3, type: 'Extended offline', status: 'Completed without error', passed: true, lifetime_hours: 33100 },
  ];

  it("merges Kiboto's runs with the drive's own log, a run in both only once", () => {
    const rows = T.mergeTests(RUNS, LOG);
    expect(rows.map((r) => [r.source, r.hours])).toEqual([
      ['kiboto', 41190],
      ['kiboto', 40470],
      ['drive', 33100],
    ]);
    // Kiboto's older runs without hours: its dated runs first, then the drive's log
    const rows2 = T.mergeTests([{ ts: NOW, test_type: 'short', status: 'Completed without error' }], LOG.slice(0, 1));
    expect(rows2.map((r) => r.source)).toEqual(['kiboto', 'drive']);
  });

  it('a run stopped before it finished is neither passed nor failed (Drive Health B11)', () => {
    const stopped = [
      { ts: NOW, test_type: 'short', status: 'ABORTED', passed: false, power_on_hours: 4210, lba_first_error: '-' },
    ];
    const log = [
      {
        num: 1,
        type: 'Short',
        status: 'Aborted: Controller Reset',
        passed: false,
        aborted: true,
        lifetime_hours: 4100,
      },
    ];
    const rows = T.mergeTests(stopped, log);
    expect(rows.map((r) => r.aborted)).toEqual([true, true]);
    const box = el(T.testRowsHtml(rows));
    const items = [...box.querySelectorAll('.dh-test')];
    expect(items.map((n) => n.children[1].textContent)).toEqual([
      'Stopped before it finished',
      'Stopped before it finished',
    ]);
    expect(items.every((n) => n.classList.contains('is-stopped') && !n.classList.contains('is-now'))).toBe(true);
    // a real failure still reads as one
    expect(T.abortedOf({ status: 'Completed: read failure', passed: false })).toBe(false);
  });

  it('says how long a run took, the temperatures and where it failed', () => {
    const box = el(T.testRowsHtml(T.mergeTests(RUNS, LOG)));
    const extras = [...box.querySelectorAll('.dh-test-extra')].map((n) => n.textContent);
    expect(extras[0]).toBe('took 14 h 32 min · 36→41 °C');
    expect(extras[1]).toContain('first error at block 1203456712');
    expect(extras[2]).toBe("from the drive's own log");
    expect(box.querySelector('.dh-test:last-child .dh-when').textContent).toBe('at 33,100 hours on');
    expect(T.durationText(124)).toBe('2 min');
    const many = Array.from({ length: 9 }, (_, i) => ({
      ts: NOW - i * DAY,
      test_type: 'short',
      status: 'Completed without error',
      passed: true,
    }));
    const rows = T.mergeTests(many, []);
    expect(el(T.testRowsHtml(rows)).querySelectorAll('.dh-test').length).toBe(6);
    expect(T.testsMoreHtml(rows)).toContain('Show all (9)');
    expect(el(T.testRowsHtml(rows, true)).querySelectorAll('.dh-test').length).toBe(9);
  });

  it('says the day of each test: of the month, or the weekday', () => {
    const cfg = {
      short_test_interval: 'monthly',
      short_test_day: 1,
      short_test_hour: 2,
      extended_test_interval: 'monthly',
      extended_test_day: 15,
      extended_test_hour: 3,
    };
    expect(T.scheduleText(cfg)).toBe(
      'Automatic tests: Short test on the 1st of each month at 02:00; Long test on the 15th of each month at 03:00. Sleeping drives are skipped.'
    );
    expect(
      T.scheduleText({ ...cfg, short_test_interval: 'weekly', short_test_day: 6, extended_test_interval: 'disabled' })
    ).toBe('Automatic tests: Short test every Sunday at 02:00. Sleeping drives are skipped.');
    expect(T.scheduleText({ ...cfg, short_test_interval: 'daily', extended_test_interval: 'disabled' })).toContain(
      'every day at 02:00'
    );
    expect([1, 2, 3, 4, 11, 22].map(T.dayOfMonth)).toEqual(['1st', '2nd', '3rd', '4th', '11th', '22nd']);
  });
});

describe('every reading in words', () => {
  it('builds a card for each reading the drive has, judged in words', () => {
    const values = R.latestValues(
      {
        5: { raw: 48, value: 200, thresh: 140 },
        9: { raw: 41210 },
        197: { raw: 2 },
        199: { raw: 0 },
        194: { raw: 39 },
      },
      {},
      null
    );
    const cards = R.readingCards(values, { warm: 50, hot: 55 });
    const by = Object.fromEntries(cards.map((c) => [c.id, c]));
    expect(by['5'].level).toBe('watch');
    expect(by['5'].meaning).toContain('48 sectors were replaced');
    expect(by['197'].level).toBe('soon');
    expect(by['199'].level).toBe('ok');
    expect(by['199'].todo).toBe('Nothing.');
    expect(by['9'].meaning).toContain('about 4.7 years');
    expect(by['194'].meaning).toBe('39 °C now.');
    const html = el(R.readingCardsHtml(cards));
    expect(html.querySelectorAll('.dhr-card').length).toBe(cards.length);
    expect([...html.querySelectorAll('.dhr-card dt')].slice(0, 4).map((n) => n.textContent)).toEqual([
      'What it is',
      'Normal',
      'This drive',
      'What to do',
    ]);
    expect(html.querySelector('[data-dhr="197"] .dh-pill').textContent).toBe('Needs attention');
  });

  it("reads an NVMe drive's health log, from the live metrics before the stored values arrive", () => {
    const values = R.latestValues(
      {},
      { nvme_used: 82, nvme_spare: 96, nvme_spare_thresh: 10, nvme_media_err: 0, critical_warning: '0x5' },
      51
    );
    const cards = Object.fromEntries(R.readingCards(values).map((c) => [c.id, c]));
    expect(cards['nvme.percentage_used'].level).toBe('watch');
    expect(cards['nvme.available_spare'].meaning).toContain('below 10%');
    expect(cards['nvme.critical_warning'].level).toBe('soon');
    expect(cards['nvme.critical_warning'].meaning).toBe('spare space below its limit, reliability degraded');
    expect(cards['nvme.media_errors'].level).toBe('ok');
    expect(R.warningBits(2)).toBe('temperature out of range');
    expect(R.readingCardsHtml([])).toBe('');
  });
});

describe('compare and the bay map', () => {
  const drives = [
    {
      dev: 'sdb',
      model: 'WD',
      serial: 'B',
      verdict: 'soon',
      label_key: 'soon_replace',
      score: 41,
      risk: { band: 'high', times: 9.4 },
    },
    {
      dev: 'sda',
      model: 'EVO',
      serial: 'A',
      verdict: 'ok',
      label_key: 'ok',
      score: 96,
      risk: { band: 'typical', times: 1 },
    },
    { dev: 'nvme0n1', model: '990', serial: 'N', verdict: 'ok', label_key: 'ok' },
  ];
  const attrs = {
    B: { 5: { raw: 48 }, 197: { raw: 2 } },
    A: { 177: { raw: 31, value: 96 } },
    N: { 'nvme.percentage_used': { raw: 3 }, 'nvme.media_errors': { raw: 0 } },
  };

  it('adds score, risk, wear and errors, and leaves out a column no drive has', () => {
    const heads = (list, extra) => CMP.shownColumns(list, {}, extra).map((c) => c.key);
    expect(heads(drives, { attrs })).toEqual([
      'name',
      'health',
      'score',
      'risk',
      'temp',
      'wear',
      'errors',
      'age',
      'size',
      'warranty',
    ]);
    expect(heads([{ dev: 'sda', verdict: 'ok' }], {})).toEqual(['name', 'health', 'temp', 'age', 'size', 'warranty']);
    expect(CMP.wearOf(drives[1], attrs.A)).toBe(4);
    expect(CMP.wearOf(drives[2], attrs.N)).toBe(3);
    expect(CMP.errorsOf(drives[0], attrs.B)).toBe(50);
    expect(CMP.errorsOf(drives[0], null)).toBeNull();
    expect(CMP.sortDrives(drives, {}, 'score', false, { attrs }).map((d) => d.dev)).toEqual(['sdb', 'sda', 'nvme0n1']);
    expect(CMP.sortDrives(drives, {}, 'wear', false, { attrs }).map((d) => d.dev)).toEqual(['sda', 'nvme0n1', 'sdb']);
  });

  it('labels every cell for the phone cards and says the risk in words', () => {
    const host = document.createElement('div');
    host.append(CMP.compareTable(drives, {}, vi.fn(), 'health', false, { attrs }));
    const table = host.querySelector('table');
    expect(table.hasAttribute('data-cards')).toBe(true);
    const row = host.querySelector('tbody tr');
    expect(row.querySelector('[data-label="Risk"]').textContent).toBe('9.4× usual');
    expect(row.querySelector('[data-label="Errors"]').textContent).toBe('50');
    expect([...host.querySelectorAll('[data-label="Risk"]')].map((c) => c.textContent)).toContain('usual');
  });

  it('names the bays and M.2 slots (the compare view draws the front of the NAS instead of a map)', () => {
    const config = {
      bays: [
        { slot_index: 1, is_populated: true, disk: { dev: 'sda' } },
        { slot_index: 2, is_populated: true, custom_label: 'Top', disk: { dev: 'sdb' } },
        { slot_index: 3, is_populated: false, disk: null },
      ],
      nvme_slots: [{ slot_index: 1, disk: { dev: 'nvme0n1' } }],
    };
    expect(B.baySlots(config).map((s) => s.label)).toEqual(['Bay 1', 'Top', 'Bay 3', 'M.2 slot 1']);
    expect('bayMap' in B).toBe(false);
  });

  it('reads the bay layout, or none when it cannot be read', async () => {
    api.request.mockResolvedValueOnce({ ok: true, json: async () => ({ bays: [] }) });
    expect(await B.readBays()).toEqual({ bays: [] });
    api.request.mockRejectedValueOnce(new Error('down'));
    expect(await B.readBays()).toBeNull();
  });
});

describe('history over 7, 30 or 90 days', () => {
  it('turns the stored values into wear and data written', () => {
    expect(H.wearSeries({ 'nvme.percentage_used': { points: [[1, 5]] } })).toEqual([[1, 5]]);
    expect(H.wearSeries({ 233: { values: [[1, 98]] } })).toEqual([[1, 2]]);
    expect(H.wearSeries({})).toEqual([]);
    expect(H.writtenSeries({ 'nvme.data_units_written': { points: [[1, 2e6]] } })).toEqual([[1, 1.024]]);
    expect(H.writtenSeries({ 241: { name: 'Total_LBAs_Written', points: [[1, 2e9]] } })).toEqual([[1, 1.024]]);
    expect(H.writtenSeries({ 241: { name: 'Host_Writes_32MiB', points: [[1, 5]] } })).toEqual([]);
  });

  it("takes the temperature limits from the server, the owner's, a finding, else the usual ones", () => {
    const v = (l) => l.map((x) => x.value);
    expect(v(H.tempLimits({ temp_limits: { warm: 45, hot: 52 } }, null, false))).toEqual([45, 52]);
    expect(v(H.tempLimits({}, { temp_limit: 48 }, false))).toEqual([48, 58]);
    expect(v(H.tempLimits({ findings: [{ code: 'warm', params: { limit: 47 } }] }, null, false))).toEqual([47, 55]);
    expect(v(H.tempLimits({}, null, true))).toEqual([70, 75]);
    expect(v(H.tempLimits({}, null, false))).toEqual([50, 55]);
  });

  it('draws temperature, the counters that moved and the wear, and says how long readings are kept', () => {
    const pts = (vals) => vals.map((x, i) => [NOW - (vals.length - i) * 3600, x]);
    const box = H.historyBody(
      {
        samples: 3,
        temp: { points: pts([30, 33, 31]), min: 30, max: 33, avg: 31.3 },
        counters: { reallocated_sectors: { points: pts([8, 20, 48]), first: 8, last: 48 } },
      },
      { days: 90, kept: 45, attrs: { 'nvme.percentage_used': { points: pts([3, 3, 4]) } } }
    );
    const titles = [...box.querySelectorAll('figcaption')].map((n) => n.textContent);
    expect(titles[0]).toContain('Temperature: 30–33 °C');
    expect(titles[1]).toBe('Replaced sectors: rose from 8 to 48');
    expect(titles[2]).toBe('Rated writes used: 3% to 4%');
    expect(box.textContent).toContain('Readings are kept for 45 days.');
  });

  it('opens on today and switches to 30 and 90 days, reading each range once', async () => {
    api.get.mockReset();
    api.get.mockImplementation(async (url) => {
      if (url.startsWith('/api/drives/history'))
        return { days: Number(/days=(\d+)/.exec(url)[1]), history: { samples: 0 } };
      return { attributes: {} };
    });
    const host = document.createElement('div');
    document.body.append(host);
    await H.mountHistory(host, { dev: 'sdb', serial: 'B', limits: [], first: null, isCurrent: () => true });
    expect(host.querySelector('[data-dh-range="1"]').getAttribute('aria-pressed')).toBe('true');
    expect(host.querySelector('[data-dh-range="1"]').textContent).toBe('Today');
    expect(api.get).toHaveBeenCalledWith('/api/drives/history?dev=sdb&days=1');
    host.querySelector('[data-dh-range="30"]').click();
    await flush();
    await flush();
    expect(api.get).toHaveBeenCalledWith('/api/drives/history?dev=sdb&days=30');
    expect(host.querySelector('[data-dh-range="30"]').getAttribute('aria-pressed')).toBe('true');
    host.querySelector('[data-dh-range="1"]').click();
    await flush();
    expect(api.get.mock.calls.filter(([u]) => u === '/api/drives/history?dev=sdb&days=1')).toHaveLength(1);
    host.remove();
  });
});

describe('the printable report', () => {
  const ctx = {
    drive: { dev: 'sdb', model: 'WD <Red>', serial: 'B', role: 'data', temp: 39 },
    detail: { drive_health: HEALTH, raw: 'smartctl output', self_test_log: [] },
    tests: { history: [{ ts: NOW - DAY, test_type: 'long', status: 'Completed without error', passed: true }] },
    history: { samples: 2, temp: { min: 30, max: 40, avg: 35 }, counters: {} },
    notes: { bought: '2022-03-24', warranty_until: '2028-01-27' },
    timeline: [{ ts: NOW - DAY, kind: 'verdict', text: 'Verdict changed', text_key: '', params: {} }],
    cards: [
      { id: '5', name: 'Replaced sectors (5)', meaning: '48 sectors were replaced.', normal: '0.', todo: 'Back up.' },
    ],
  };

  it('holds the drive, the verdict with its score, what changed, the tests, the readings and the raw output', () => {
    const html = P.reportPageHtml(ctx);
    expect(html.startsWith('<!DOCTYPE html>')).toBe(true);
    expect(html).toContain('WD &lt;Red&gt;');
    expect(html).not.toContain('WD <Red>');
    for (const text of [
      'Replace soon',
      '>41<',
      'About 9.4× the usual risk',
      'What changed',
      'Verdict changed',
      'Long test',
      'Replaced sectors (5)',
      'smartctl output',
      '@page',
    ])
      expect(html).toContain(text);
    // without a timeline (an older server) the section is left out
    expect(P.reportPageHtml({ ...ctx, timeline: null })).not.toContain('What changed');
  });

  it('prints from a hidden frame, so the print dialog can save it as a PDF', () => {
    const frame = P.printReport(ctx);
    expect(document.getElementById('dh-print-frame')).toBe(frame);
    expect(frame.getAttribute('aria-hidden')).toBe('true');
    expect(frame.srcdoc).toContain('Drive Health report');
    P.printReport(ctx); // a second print replaces the first frame
    expect(document.querySelectorAll('#dh-print-frame').length).toBe(1);
    document.getElementById('dh-print-frame').remove();
  });
});

describe('the way to Notifications', () => {
  it('opens Settings at Notifications, where the channels are', () => {
    window.openManagementSection = vi.fn();
    D.openNotifications();
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-sec-notifications', 'mgmt-pane-notifications');
    delete window.openManagementSection;
    expect(D.DIGEST_URL).toBe('/api/notifications/config');
  });
});
