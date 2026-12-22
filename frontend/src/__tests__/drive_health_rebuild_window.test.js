// Drive Health rebuild, the window: the head card from the new fields, a small status region read
// out to screen readers (not the whole pane), the hooks for the new-drive check and the replace
// flow, the phone's list and drive views with Back, the weekday picker and the report dialog.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), request: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn(), makeDraggable: vi.fn() }));
vi.mock('../components/drive-check.js', () => ({ mountDriveCheck: vi.fn(async () => false) }));

const { api } = await import('../api.js');
const dh = await import('../components/drive-health.js');
const { scheduleFormHtml, readScheduleForm, mountScheduleEditor } =
  await import('../components/drive-health-schedule.js');
const { openReportDialog } = await import('../components/drive-health-report.js');

const NOW = Math.round(Date.now() / 1000);
const flush = async (n = 4) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};

const DRIVE = {
  dev: 'sdb',
  model: 'WDC WD80EFZZ',
  serial: 'WD-1',
  role: 'data',
  verdict: 'soon',
  label: 'Replace soon',
  label_key: 'soon_replace',
  summary: 'The drive keeps replacing worn-out sectors',
  findings: [],
  score: 41,
  risk: { band: 'high', times: 9.4, reasons: [] },
};
const HEALTH = {
  ...DRIVE,
  findings: [
    { code: 'a_new_rule', severity: 'soon', kind: 'replace', title: 't', detail: 'd', action: 'Copy it now.' },
  ],
  score_reasons: [{ key: 'x', points: 25, text: 'Sectors keep being replaced', text_key: '', params: {} }],
  model_note: { afr_pct: 0.94, drive_days: 1830442, period: '2025', source_url: 'https://www.backblaze.com/' },
  forecast: null,
  signals: { kernel_io_errors: 0, pool_checksum_errors: 0, slow: false, notes: [] },
  warranty: { ends: '2026-12-15', days_left: 12 },
};

function route({ tests = { active_test: null, history: [] }, timeline = { events: [] } } = {}) {
  api.get.mockImplementation(async (url) => {
    if (url.startsWith('/api/drives/health'))
      return {
        drives: [DRIVE, { ...DRIVE, dev: 'sda', serial: 'S-2', verdict: 'ok', score: 96 }],
        counts: { soon: 1, ok: 1 },
      };
    if (url.startsWith('/api/disk_detail'))
      return {
        model: DRIVE.model,
        serial: 'WD-1',
        is_standby: false,
        metrics: { realloc: 48 },
        self_test_log: [],
        drive_health: HEALTH,
        raw: 'raw',
      };
    if (url.startsWith('/api/disk/smart_tests')) return typeof tests === 'function' ? tests() : tests;
    if (url.includes('/timeline')) return timeline;
    if (url.startsWith('/api/drives/history')) return { days: 30, history: { samples: 0 }, life: {} };
    if (url.startsWith('/api/storage/smart/schedule')) return null;
    throw Object.assign(new Error('Not Found'), { status: 404 });
  });
}

describe('Drive Health window, rebuilt', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = '';
    vi.clearAllMocks();
    dh._test.reset();
    delete window.openDriveCheck;
    delete window.openDriveReplace;
  });
  afterEach(() => dh._test.reset());

  it('opens a drive with its sentence, what to do, score, model note and warranty badge', async () => {
    route();
    await dh.openDriveHealth('sdb');
    const pane = document.getElementById('dh-detail');
    expect(pane.querySelector('.dh-sentence').textContent).toBe('The drive keeps replacing worn-out sectors');
    expect(pane.querySelector('.dh-todo').textContent).toContain('Copy it now.');
    expect(pane.querySelector('.dh-score-value').textContent).toBe('41');
    expect(pane.querySelector('[data-dh-line="model"]').textContent).toContain('0.94%');
    expect(pane.querySelector('.dh-badge').textContent).toBe('Warranty ends in 12 days');
    expect(document.querySelector('.dhl-card .dhl-word').textContent).toBe('Replace soon'); // the word, no second score
    expect(api.get).toHaveBeenCalledWith('/api/disk/smart_tests?dev=sdb&limit=50');
  });

  it('reads out only a small status region, and only when the same drive changes', async () => {
    let active = null;
    route({ tests: () => ({ active_test: active, history: [] }) });
    await dh.openDriveHealth('sdb');
    const pane = document.getElementById('dh-detail');
    const status = document.getElementById('dh-status');
    expect(pane.hasAttribute('aria-live')).toBe(false);
    expect(status.getAttribute('role')).toBe('status');
    expect(status.getAttribute('aria-live')).toBe('polite');
    expect(status.textContent).toBe(''); // opening a drive is not news
    active = { test_type: 'short', percent_remaining: 90 };
    api.post.mockResolvedValue({});
    document.querySelector('.dh-test-buttons [data-dh-test="short"]').click();
    await flush();
    expect(status.textContent).toBe('WDC WD80EFZZ: Replace soon. A short test is running');
    expect(dh.statusText({ dev: 'sda' }, { label: 'Healthy' }, null)).toBe('sda: Healthy');
  });

  it('shows the check and replace buttons once their flows are there, and calls them with the drive', async () => {
    route();
    await dh.openDriveHealth('sdb');
    await flush();
    const hook = (k) => document.querySelector(`[data-dh-hook="${k}"]`);
    expect(hook('check').hidden).toBe(true);
    expect(hook('replace').hidden).toBe(true);
    window.openDriveCheck = vi.fn();
    window.openDriveReplace = vi.fn();
    // shown only where they apply: "Replace" for a drive whose verdict says so, the check for a new drive
    dh.syncHooks(document.getElementById('dh-detail'));
    expect(hook('check').hidden).toBe(true);
    expect(hook('replace').hidden).toBe(true);
    dh.syncHooks(document.getElementById('dh-detail'), { check: true, replace: true });
    expect(hook('check').hidden).toBe(false);
    expect(hook('replace').hidden).toBe(false);
    hook('check').click();
    hook('replace').click();
    // with its name, kind, readings and the temperature limits, for the stepper in the window
    expect(window.openDriveCheck).toHaveBeenCalledWith(
      'sdb',
      expect.objectContaining({ name: expect.any(String), limits: null })
    );
    // with the front of this Kiboto for its bay step (drawn with the guide's marks) and the free bay
    expect(window.openDriveReplace).toHaveBeenCalledWith('sdb', {
      bays: expect.any(Function),
      free: expect.any(String),
    });
  });

  it('shows the timeline when the server has one, and none on an older server', async () => {
    route({
      timeline: { events: [{ ts: NOW - 60, kind: 'test', text: 'Long self-test passed', text_key: '', params: {} }] },
    });
    await dh.openDriveHealth('sdb');
    await flush();
    const tl = document.getElementById('dh-timeline');
    expect(tl.hidden).toBe(false);
    expect(tl.textContent).toContain('Long self-test passed');
    dh._test.reset();
    route({ timeline: null });
    api.get.mockImplementation(
      (
        (plain) => async (url) =>
          url.includes('/timeline') ? Promise.reject(new Error('Not Found')) : plain(url)
      )(api.get.getMockImplementation())
    );
    await dh.openDriveHealth('sdb');
    await flush();
    expect(document.getElementById('dh-timeline').hidden).toBe(true);
  });

  it('on a phone: the list first, a drive as its own view, Back returns to the list', async () => {
    document.body.classList.add('phone-shell');
    route();
    await dh.openDriveHealth();
    const win = document.getElementById('drive-health-window');
    expect(win.classList.contains('dh-show-detail')).toBe(false);
    document.querySelector('[data-dh-dev="sdb"]').click();
    await flush();
    expect(win.classList.contains('dh-show-detail')).toBe(true);
    expect(document.activeElement.id).toBe('dh-detail-title');
    expect(win.pageBack()).toBe(true); // the phone's own Back: to the list first
    expect(win.classList.contains('dh-show-detail')).toBe(false);
    expect(document.activeElement.dataset.dhDev).toBe('sdb');
    expect(win.pageBack()).toBe(false); // then it closes the window as any page
    document.querySelector('[data-dh-dev="sdb"]').click();
    await flush();
    document.querySelector('#dh-detail [data-dh-back]').click();
    expect(win.classList.contains('dh-show-detail')).toBe(false);
  });

  it('a drive asked for (from the Storage page) opens on its view', async () => {
    document.body.classList.add('phone-shell');
    route();
    await dh.openDriveHealth('/dev/sdb');
    expect(document.getElementById('drive-health-window').classList.contains('dh-show-detail')).toBe(true);
  });

  it('prints the chosen drive from the page, reading its stored values first', async () => {
    route();
    await dh.openDriveHealth('sdb');
    await flush();
    document.querySelector('.dh-menu-list [data-dh-print]').click();
    // the print page loads lazily: wait for it rather than for a fixed number of ticks (slow under load)
    const frame = await vi.waitFor(
      () => {
        const f = document.getElementById('dh-print-frame');
        if (!f || !f.srcdoc) throw new Error('no print frame yet');
        return f;
      },
      { timeout: 5000 }
    );
    expect(api.get).toHaveBeenCalledWith('/api/drives/attributes?serial=WD-1&days=30');
    expect(frame.srcdoc).toContain('Replaced sectors (5)'); // the cards, from the live metrics
    frame.remove();
  });
});

describe('the self-test schedule editor', () => {
  it('asks for the weekday when weekly, the day of the month when monthly', () => {
    const host = document.createElement('div');
    mountScheduleEditor(host, { short_test_interval: 'weekly', short_test_day: 6, short_test_hour: 2 }, vi.fn());
    const week = host.querySelector('[data-dhs-when="weekly"]');
    const month = host.querySelector('[data-dhs-when="monthly"]');
    expect(week.hidden).toBe(false);
    expect(month.hidden).toBe(true);
    expect(week.options[week.selectedIndex].textContent).toBe('Sunday');
    expect(readScheduleForm(host).short_test_day).toBe(6);
    const every = host.querySelector('[data-dhs="short_test_interval"]');
    every.value = 'monthly';
    every.dispatchEvent(new Event('change'));
    expect(week.hidden).toBe(true);
    expect(month.hidden).toBe(false);
    month.value = '9';
    expect(readScheduleForm(host)).toMatchObject({ short_test_interval: 'monthly', short_test_day: 9 });
    every.value = 'daily';
    every.dispatchEvent(new Event('change'));
    expect('short_test_day' in readScheduleForm(host)).toBe(false);
    expect(scheduleFormHtml({})).toContain('data-dhs-when="monthly"');
  });
});

describe('the report dialog', () => {
  it('offers a page to print, keeps Tab inside and gives focus back when closed', () => {
    const host = document.createElement('div');
    document.body.append(host);
    const opener = document.createElement('button');
    host.append(opener);
    opener.focus();
    const print = vi.fn();
    const current = { drive: { dev: 'sdb', model: 'WD' } };
    const wrap = openReportDialog(host, () => ({ drives: [], notes: {}, current, print }), 'drive');
    const page = wrap.querySelector('input[value="print"]');
    expect(page.disabled).toBe(false);
    page.checked = true;
    page.dispatchEvent(new Event('change'));
    expect(wrap.querySelector('.dh-field').hidden).toBe(true); // no folder to print
    const save = wrap.querySelector('.is-primary');
    expect(save.textContent).toBe('Print');
    // Tab from the last control comes back to the first
    const items = [...wrap.querySelectorAll('button, input')].filter((n) => !n.disabled && !n.closest('[hidden]'));
    items[items.length - 1].focus();
    host.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }));
    expect(document.activeElement).toBe(items[0]);
    save.click();
    expect(print).toHaveBeenCalled();
    expect(host.querySelector('.dh-dialog-wrap')).toBeNull();
    expect(document.activeElement).toBe(opener);
    // without a printable drive the choice is greyed out
    const none = openReportDialog(host, () => ({ drives: [], notes: {}, current: null }), 'all');
    expect(none.querySelector('input[value="print"]').disabled).toBe(true);
    host.remove();
  });
});
