// Drive health part 2 (drivecv-b): Settings › For me (°C or °F everywhere in Drive health, Technical
// details open by themselves, the charts' starting range), a switch per kind of drive alert under
// "All drive alerts", Find a setting; and Storage's links to Drive health in place of its own
// locate buttons, live read/write and NVMe wear (decision D4). Nothing here reads or wakes a drive.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), request: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn(), makeDraggable: vi.fn(), DockManager: {} }));
vi.mock('../components/drive-check.js', () => ({ mountDriveCheck: vi.fn(async () => false) }));

const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { KibotoEventBus } = await import('../event-bus.js');
const prefs = await import('../components/drive-health-prefs.js');
const home = await import('../components/drive-health-home.js');
const hist = await import('../components/drive-health-history.js');
const tests = await import('../components/drive-health-tests.js');
const readings = await import('../components/drive-health-readings.js');
const report = await import('../components/drive-health-report.js');
const cmp = await import('../components/drive-health-compare.js');
const summary = await import('../components/drive-health-summary.js');
const print = await import('../components/drive-health-print.js');
const dh = await import('../components/drive-health.js');
const chassis = await import('../components/chassis-visualizer.js');

const flush = async (n = 8) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};
const NOW = 1765000000;
const DRIVES = [
  { dev: 'sda', verdict: 'ok', label_key: 'ok', label: 'Healthy', kind: 'hdd', capacity_bytes: 8e12, temp: 38 },
  { dev: 'nvme0n1', verdict: 'ok', label_key: 'ok', label: 'Healthy', kind: 'nvme', temp: 52 },
];

const me = (drives) => ({ scopes: ['*'], preferences: drives ? { drives } : {} });

describe('For me: the person’s own unit, fold and range', () => {
  afterEach(() => {
    delete globalThis.kibotoUser;
    vi.clearAllMocks();
  });

  it('reads the defaults, then the account’s own choices', () => {
    expect(prefs.myDrivePrefs()).toEqual({ unit: 'c', technical: false, range: 1 });
    globalThis.kibotoUser = { user: { preferences: { drives: { unit: 'f' } } } };
    expect(prefs.myDrivePrefs()).toEqual({ unit: 'f', technical: false, range: 1 });
  });

  it('says temperatures in °C or °F, sentences included', () => {
    expect(prefs.degrees(41)).toBe('41 °C');
    globalThis.kibotoUser = me({ unit: 'f' });
    expect(prefs.degrees(41)).toBe('106 °F');
    expect(prefs.fromUnit(122)).toBe(50);
    expect(prefs.unitText('Temperature: 33–41 °C, average 37,5 °C')).toBe('Temperature: 91–106 °F, average 100 °F');
    expect(prefs.unitText('38→41 °C')).toBe('100→106 °F');
    expect(prefs.unitText('No unit here 12')).toBe('No unit here 12');
    expect(home.tempWords({ temp: 41 })).toBe('106 °F');
    expect(tests.testRowsHtml([{ passed: true, tempStart: 38, tempEnd: 41 }])).toContain('100→106 °F');
    const card = readings.readingCards({ 194: { raw: 41 } }).find((c) => c.id === '194');
    expect(card.meaning).toBe('106 °F now.');
    expect(card.normal).toBe('Hard drives: 77 to 113 °F. NVMe drives: up to about 158 °F.');
    expect(report.notesRows({ temp_limit: 50 })).toEqual([['Warm above', '122 °F']]);
    // what the server says about heat, findings, the saved report and the printed one
    expect(summary.reasonText({ text_key: 'dh.tl.hot', text: '', params: { temp: '48', limit: 45 } })).toBe(
      'Reached 118 °F (warm from 113 °F)'
    );
    expect(summary.reasonText({ text_key: 'dh.tr.temp', text: '', params: { d: '6', from: '38', to: '44' } })).toBe(
      'It runs 11 °F warmer this week than before (100 → 111 °F on average)'
    );
    expect(report.findingText({ code: 'too_hot', params: { temp: 56, limit: 55 } }, 'detail')).toBe(
      '133 °F now; it should stay below 131 °F.'
    );
    const ctx = {
      drive: { dev: 'sda', temp: 41 },
      detail: null,
      tests: null,
      history: { samples: 2, temp: { min: 30, max: 40, avg: 35 }, counters: {} },
      notes: { temp_limit: 50 },
      now: new Date(NOW * 1000),
    };
    const text = report.driveReportText(ctx);
    expect(text).toContain('106 °F');
    expect(text).toContain('122 °F');
    expect(text).toContain('86–104 °F');
    const page = print.reportPageHtml(ctx);
    expect(page).toContain('106 °F');
    expect(page).toContain('86–104 °F');
    expect(page).not.toContain('°C');
    expect(
      cmp.compareTable([{ dev: 'sda', temp: 41, label: 'Healthy', verdict: 'ok' }], {}, vi.fn()).textContent
    ).toContain('106 °F');
  });

  it('saves the whole set with the account, and puts it back when the save is refused', async () => {
    globalThis.kibotoUser = me({ unit: 'c', technical: false, range: 1 });
    api.put.mockResolvedValueOnce({});
    await prefs.saveMyDrives({ unit: 'f' });
    expect(api.put).toHaveBeenCalledWith('/api/auth/me/preferences', {
      drives: { unit: 'f', technical: false, range: 1 },
    });
    expect(prefs.myDrivePrefs().unit).toBe('f');
    api.put.mockRejectedValueOnce(new Error('no'));
    await expect(prefs.saveMyDrives({ range: 30 })).rejects.toThrow('no');
    expect(prefs.myDrivePrefs().range).toBe(1);
  });

  it('the temperature chart follows the unit and the charts start at the chosen range', async () => {
    globalThis.kibotoUser = me({ unit: 'f', range: 90 });
    const body = hist.historyBody(
      {
        samples: 2,
        temp: {
          min: 30,
          max: 40,
          avg: 35,
          points: [
            [NOW - 3600, 30],
            [NOW, 40],
          ],
        },
        counters: {},
      },
      { days: 1, limits: [{ value: 50, label: 'Warm', className: 'is-warm' }] }
    );
    expect(body.textContent).toContain('86–104 °F');
    expect(body.textContent).not.toContain('°C');
    const host = document.createElement('div');
    api.get.mockResolvedValue({ days: 90, history: null });
    await hist.mountHistory(host, { dev: 'sda', serial: '', limits: [], isCurrent: () => true });
    expect(api.get).toHaveBeenCalledWith('/api/drives/history?dev=sda&days=90');
    expect(host.querySelector('[data-dh-range="90"]').getAttribute('aria-pressed')).toBe('true');
  });
});

describe('Drive health Settings, part 2', () => {
  let saved;
  beforeEach(() => {
    document.body.innerHTML = '<div id="desktop"></div>';
    vi.clearAllMocks();
    dh._test.reset();
    globalThis.kibotoUser = me(null);
    saved = {
      notify_on_smart: false,
      drive_alert_verdict: true,
      drive_alert_check: true,
      drive_alert_hot: true,
      drive_alert_life: true,
      drive_alert_list: false,
      drive_digest: false,
      hdd_temp_threshold: 50,
    };
    api.request.mockResolvedValue({ ok: true, json: async () => ({ bays: [] }) });
    api.get.mockImplementation(async (url) => {
      if (url.startsWith('/api/drives/health')) return { drives: DRIVES, checked_at: NOW, limits: { hdd: [50, 55] } };
      if (url.startsWith('/api/notifications/config')) return { ...saved };
      throw Object.assign(new Error('Not Found'), { status: 404 });
    });
    api.post.mockImplementation(async (_url, body) => {
      saved = { ...body };
      return { config: saved };
    });
    api.put.mockResolvedValue({});
  });
  afterEach(() => {
    dh._test.reset();
    delete globalThis.kibotoUser;
  });

  const open = async () => {
    await dh.openDriveHealth(null, 'settings');
    await flush();
    return /** @type {HTMLElement} */ (document.getElementById('dh-detail'));
  };

  it('draws For me above the household, with For me / Household and Find a setting in the head', async () => {
    const p = await open();
    const head = p.querySelector('.dh-set-head');
    expect([...head.querySelectorAll('[data-dh-part]')].map((b) => b.textContent)).toEqual(['For me', 'Household']);
    expect(head.querySelector('#dh-set-find').getAttribute('placeholder')).toBe('Find a setting');
    const mine = p.querySelector('#dh-set-me');
    expect(mine.textContent).toContain('Temperatures in');
    expect(/** @type {HTMLInputElement} */ (mine.querySelector('input[name="dh-unit"]:checked')).value).toBe('c');
    expect(/** @type {HTMLInputElement} */ (mine.querySelector('input[name="dh-range"]:checked')).value).toBe('1');
    expect(
      mine.compareDocumentPosition(p.querySelector('.dh-set-grid')) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
    // the part buttons say which part is shown
    const mePart = /** @type {HTMLElement} */ (head.querySelector('[data-dh-part="me"]'));
    expect(mePart.getAttribute('aria-pressed')).toBe('false'); // as the board: Household
    mePart.click();
    expect(mePart.getAttribute('aria-pressed')).toBe('true');
    expect(head.querySelector('[data-dh-part="house"]').getAttribute('aria-pressed')).toBe('false');
  });

  it('a switch per kind of alert under All drive alerts; the kinds rest while it is off', async () => {
    const p = await open();
    const all = /** @type {HTMLInputElement} */ (p.querySelector('[data-dh-set="notify_on_smart"]'));
    const kinds = /** @type {HTMLInputElement[]} */ ([...p.querySelectorAll('[data-dh-kind]')]);
    expect(all.closest('label').textContent.trim()).toBe('All drive alerts');
    expect(kinds.map((k) => k.closest('label').textContent.trim())).toEqual([
      'A drive’s verdict gets worse',
      'A check fails',
      'A drive gets too hot',
      'An SSD has less than 10 % life left',
      'A drive goes missing or a new one appears',
    ]);
    expect(kinds.map((k) => k.checked)).toEqual([true, true, true, true, false]); // as the board: the last off
    expect(kinds.every((k) => k.disabled)).toBe(true);
    expect(p.querySelector('#dh-set-kinds').classList.contains('is-resting')).toBe(true);
    all.checked = true;
    all.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(saved.notify_on_smart).toBe(true);
    expect(kinds.every((k) => !k.disabled)).toBe(true);
    kinds[2].checked = false;
    kinds[2].dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(saved.drive_alert_hot).toBe(false);
    expect(saved.drive_alert_check).toBe(true); // the rest as they were
  });

  it('the wear and drive-list kinds save like the others (drivecv-c)', async () => {
    saved.notify_on_smart = true;
    const p = await open();
    const list = /** @type {HTMLInputElement} */ (p.querySelector('[data-dh-set="drive_alert_list"]'));
    const life = /** @type {HTMLInputElement} */ (p.querySelector('[data-dh-set="drive_alert_life"]'));
    expect([list.disabled, life.disabled]).toEqual([false, false]);
    list.checked = true;
    list.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(saved.drive_alert_list).toBe(true);
    life.checked = false;
    life.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect([saved.drive_alert_life, saved.drive_alert_list, saved.drive_alert_hot]).toEqual([false, true, true]);
  });

  it('an older server without the kinds shows only All drive alerts', async () => {
    delete saved.drive_alert_hot;
    saved.notify_on_smart = true;
    const p = await open();
    const hot = p.querySelector('[data-dh-set="drive_alert_hot"]').closest('label');
    expect(hot.hasAttribute('hidden')).toBe(true);
    expect(/** @type {HTMLInputElement} */ (p.querySelector('[data-dh-set="drive_alert_check"]')).disabled).toBe(false);
  });

  it('°F turns the limits table to °F, saved with the account; the limits are still kept in °C', async () => {
    const p = await open();
    const f = /** @type {HTMLInputElement} */ (p.querySelector('input[name="dh-unit"][value="f"]'));
    f.checked = true;
    f.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(api.put).toHaveBeenCalledWith('/api/auth/me/preferences', {
      drives: { unit: 'f', technical: false, range: 1 },
    });
    const warn = /** @type {HTMLInputElement} */ (p.querySelector('[data-dh-temp="hdd"][data-dh-temp-i="0"]'));
    expect(warn.value).toBe('122');
    expect(/** @type {HTMLInputElement} */ (p.querySelector('[data-dh-temp="hdd"][data-dh-temp-i="1"]')).value).toBe(
      '131'
    );
    warn.value = '129';
    warn.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(api.put).toHaveBeenCalledWith('/api/drives/temp-limits', { kind: 'hdd', warn: 54, hot: 55 });
    // a refused save says so and shows the choice as it was
    api.put.mockRejectedValueOnce(new Error('offline'));
    const tech = /** @type {HTMLInputElement} */ (p.querySelector('#dh-set-tech'));
    tech.checked = true;
    tech.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(showToast).toHaveBeenLastCalledWith(expect.stringContaining('offline'), 'error');
    expect(/** @type {HTMLInputElement} */ (p.querySelector('#dh-set-tech')).checked).toBe(false);
  });

  it('the range and the fold are saved as chosen', async () => {
    const p = await open();
    const r30 = /** @type {HTMLInputElement} */ (p.querySelector('input[name="dh-range"][value="30"]'));
    r30.checked = true;
    r30.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(prefs.myDrivePrefs().range).toBe(30);
    const tech = /** @type {HTMLInputElement} */ (p.querySelector('#dh-set-tech'));
    tech.checked = true;
    tech.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(prefs.myDrivePrefs().technical).toBe(true);
  });

  it('Find a setting keeps the cards that hold the words and says when none does', async () => {
    const p = await open();
    const find = /** @type {HTMLInputElement} */ (p.querySelector('#dh-set-find'));
    find.value = 'too hot';
    find.dispatchEvent(new Event('input'));
    const shown = [...p.querySelectorAll('.dh-set-grid > .dh-set:not([hidden]):not(.is-miss)')].map((c) => c.id);
    expect(shown).toContain('dh-set-alerts');
    expect(shown).not.toContain('dh-set-read');
    expect(p.querySelector('#dh-set-me').classList.contains('is-miss')).toBe(true);
    expect(p.querySelector('#dh-set-none').hidden).toBe(true);
    find.value = 'zzzz';
    find.dispatchEvent(new Event('input'));
    expect(p.querySelector('#dh-set-none').hidden).toBe(false);
    expect(p.querySelector('#dh-set-house').classList.contains('is-miss')).toBe(true);
    find.value = '';
    find.dispatchEvent(new Event('input'));
    expect(p.querySelectorAll('.is-miss')).toHaveLength(0);
  });

  it('Technical details open by themselves for whoever chose so', () => {
    globalThis.kibotoUser = me({ technical: true });
    const box = document.createElement('div');
    box.innerHTML = dh.detailHtml(DRIVES[0], { drive_health: DRIVES[0], temp: 38, metrics: {} }, null);
    expect(box.querySelector('#dh-readings-details').open).toBe(true);
    globalThis.kibotoUser = me({ technical: false, unit: 'f' });
    box.innerHTML = dh.detailHtml(DRIVES[0], { drive_health: DRIVES[0], temp: 38, metrics: {} }, null);
    expect(box.querySelector('#dh-readings-details').open).toBe(false);
    expect(box.querySelector('.dh-readings').textContent).toContain('100 °F');
  });
});

describe('Storage links to Drive health (D4)', () => {
  let opened;
  const onOpen = (e) => opened.push(/** @type {CustomEvent} */ (e).detail);
  beforeEach(() => {
    opened = [];
    KibotoEventBus.addEventListener('modal:smart:open', onOpen);
    document.body.innerHTML = '';
    vi.clearAllMocks();
  });
  afterEach(() => KibotoEventBus.removeEventListener('modal:smart:open', onOpen));

  it('a bay and an M.2 slot open Drive health on their drive; no light, no wear figure here', () => {
    const c = document.createElement('div');
    document.body.append(c);
    chassis.renderChassisTwin(c, [
      { name: 'sda', model: 'IronWolf 8TB', temp: 38 },
      { name: 'nvme0n1', model: 'SN770', temp: 41, percentage_used: 3 },
    ]);
    const links = [...c.querySelectorAll('.bay-locate-btn')];
    expect(links.map((b) => b.textContent.trim())).toEqual(['Open Drive health', 'Open Drive health']);
    expect(links[0].getAttribute('aria-label')).toBe('Open Drive health (Bay 1)');
    expect(c.textContent).not.toContain('Endurance used');
    links[1].click();
    expect(opened).toEqual(['nvme0n1']);
    expect(api.post).not.toHaveBeenCalled(); // no /api/disk/locate from here
  });

  it('a pool’s drive opens Drive health on the drive its partition is on; no live counters', async () => {
    const c = document.createElement('div');
    document.body.append(c);
    chassis.renderStructuredPoolsTopology(c, {
      pools: [
        {
          id: 'bk',
          name: 'Backups',
          fs_type: 'ext4',
          members: [{ device: 'sdg1', num_reads: 5, num_writes: 7, size_bytes: 1e12 }],
        },
      ],
    });
    expect(c.textContent).not.toMatch(/R: .* · W: /);
    const b = /** @type {HTMLElement} */ (c.querySelector('.btn-locate-topo'));
    expect(b.textContent.trim()).toBe('Open Drive health');
    b.click();
    expect(opened).toEqual(['sdg']);
    expect(chassis.diskOf('nvme0n1p2')).toBe('nvme0n1');
    expect(chassis.diskOf('nvme0n1')).toBe('nvme0n1');
    expect(chassis.diskOf('md0')).toBe('md0');
  });
});
