import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn() },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
}));
vi.mock('../components/dock.js', () => ({
  bringToFront: vi.fn(),
  makeDraggable: vi.fn(),
}));

const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { KibotoEventBus } = await import('../event-bus.js');
const dh = await import('../components/drive-health.js');
const home = await import('../components/drive-health-home.js');
const { statusHtml } = await import('../components/management/overview.js');
const { setLanguage } = await import('../i18n.js');

const flush = () => new Promise((r) => setTimeout(r, 0));
// the phone's home under the drawn front: the Needs a look cards and the other drives' chips
const looks = (drives) =>
  Object.assign(document.createElement('div'), { innerHTML: String(home.looksHtml(drives, null, new Map())) });

const FINDING_NOW = {
  code: 'unreadable_sectors',
  key: 'unreadable_sectors',
  params: { n: 8 },
  severity: 'now',
  kind: 'replace',
  title: 'Parts of the disk could not be read',
  detail: '8 sectors could not be read back. Files there may already be damaged.',
  action:
    'Copy what matters on it to another drive or a backup now. Run a long self-test, and plan to replace the drive.',
};
const DRIVES = {
  drives: [
    {
      dev: 'sdc',
      model: 'Old Disk',
      role: 'data',
      verdict: 'now',
      label: 'Replace now',
      summary: '8 sectors could not be read',
      findings: [FINDING_NOW],
      asleep: false,
      temp: 41,
    },
    {
      dev: 'sdb',
      model: 'Sleepy Disk',
      role: 'parity',
      verdict: 'ok',
      label: 'Healthy',
      summary: 'No sign of trouble.',
      findings: [],
      asleep: true,
      reading_ts: 1700000000,
    },
  ],
  counts: { now: 1, ok: 1 },
};

function routeGet(overrides = {}) {
  api.get.mockImplementation(async (url) => {
    if (url.startsWith('/api/drives/health')) return overrides.drives || DRIVES;
    if (url.startsWith('/api/disk/smart_tests')) return overrides.tests || { active_test: null, history: [] };
    if (url.startsWith('/api/disk_detail'))
      return (
        overrides.detail || {
          model: 'Old Disk',
          serial: 'X1',
          is_standby: false,
          metrics: { pending: 8 },
          raw: 'smartctl output',
        }
      );
    throw new Error(`unexpected ${url}`);
  });
}

describe('Drive Health', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.clearAllMocks();
    dh._test.reset();
  });
  afterEach(() => dh._test.reset());

  it('sums up the drives in one sentence, worst news first, by name', () => {
    expect(dh.overallHtml({ drives: [] })).toContain('No drives found');
    const one = dh.overallHtml(DRIVES);
    expect(one).toContain('Needs attention now: Old Disk.');
    expect(one).toContain('Nothing else shows a warning sign.');
    expect(one).toContain('is-now');
    const fine = DRIVES.drives.map((d) => ({ ...d, verdict: 'ok', findings: [] }));
    expect(dh.overallHtml({ drives: fine })).toContain('No drive shows warning signs.');
    const bays = new Map([['sdc', { label: 'Bay 3', dev: 'sdc' }]]);
    expect(dh.overallHtml(DRIVES, bays)).toContain('Needs attention now: Bay 3.');
  });

  it('shows each drive with its verdict word and marks sleeping ones without waking them', () => {
    const box = looks(DRIVES.drives);
    const chip = box.querySelector('.dhl-chip[data-dh-dev="sdb"]');
    expect(chip.className).toContain('st-sleep');
    expect(chip.querySelector('.dhl-chip-word').textContent).toBe('Asleep');
    expect(chip.querySelector('.dhf-moonic')).not.toBeNull();
    expect(chip.getAttribute('aria-label')).toContain('No warning signs when last checked');
    expect(box.textContent).not.toContain('sdb'); // a drive goes by its bay or model, not its device name
    expect(box.textContent).toContain('Sleepy Disk');
    expect(box.querySelector('.dhl-card[data-dh-dev="sdc"]').textContent).toContain('Replace now');
  });

  it('gives every finding a reason, what to do and a button that does it', () => {
    const html = dh.findingHtml(FINDING_NOW);
    expect(html).toContain('What to do:');
    expect(html).toContain('data-dh-test="long"');
    expect(dh.findingHtml({ ...FINDING_NOW, code: 'too_hot', kind: 'cooling' })).toContain('data-dh-open="fans"');
    expect(dh.findingHtml({ ...FINDING_NOW, code: 'cable_errors', kind: 'cable' })).toContain('data-dh-open="bays"');
    expect(dh.findingHtml({ ...FINDING_NOW, code: 'old_drive', kind: 'info' })).not.toContain('<button');
  });

  it('escapes text that comes from the drive', () => {
    const box = looks([{ ...DRIVES.drives[0], model: '<img src=x onerror=alert(1)>' }]);
    expect(box.querySelector('img')).toBeNull();
    expect(box.querySelector('.dhl-name').textContent).toContain('<img src=x onerror=alert(1)>');
  });

  it('opens on the overview, lists all drives, and a drive opens with its details', async () => {
    routeGet();
    await dh.openDriveHealth();
    const win = document.getElementById('drive-health-window');
    expect(win.hidden).toBe(false);
    // the phone's list: Old Disk needs a look (a card), Sleepy Disk is the other (a chip)
    expect(
      [...win.querySelectorAll('#dh-list [data-dh-dev]')].map((b) => [b.className.split(' ')[0], b.dataset.dhDev])
    ).toEqual([
      ['dhl-card', 'sdc'],
      ['dhl-chip', 'sdb'],
    ]);
    expect(win.querySelector('#dh-overall').textContent).toContain('Needs attention now: Old Disk.');
    expect(win.querySelector('#dh-detail').dataset.view).toBe('home');
    expect(win.querySelector('[data-dh-nav="home"]').getAttribute('aria-current')).toBe('page');
    expect(api.get.mock.calls.some(([u]) => u.startsWith('/api/disk_detail'))).toBe(false);
    await dh.selectDrive('sdc');
    const detail = win.querySelector('#dh-detail');
    expect(detail.textContent).toContain('8 sectors could not be read');
    expect(detail.textContent).toContain('smartctl output');
    expect(api.get).toHaveBeenCalledWith('/api/disk_detail?dev=sdc');
  });

  it('reads the history once for About and the open temperature and history section', async () => {
    routeGet();
    const plain = api.get.getMockImplementation();
    api.get.mockImplementation(async (url, opts) => {
      if (url.startsWith('/api/drives/history'))
        return { history: { samples: 0 }, life: { age_years: 1.5, wear_pct: 12, years_left: 3.6 } };
      if (url.startsWith('/api/storage/smart/schedule')) return null;
      return plain(url, opts);
    });
    await dh.openDriveHealth('sdc');
    for (let i = 0; i < 5; i++) await flush();
    const win = document.getElementById('drive-health-window');
    expect(api.get).toHaveBeenCalledWith('/api/drives/history?dev=sdc&days=30');
    expect(win.querySelector('#dh-about').textContent).toContain('3.6 years left');
    // the temperature card is drawn at once (today's readings); About keeps the 30-day read
    const card = win.querySelector('#dh-history');
    expect(card.querySelector('.dh-history-body').textContent).toContain('No readings stored yet');
    expect(api.get.mock.calls.filter(([u]) => u === '/api/drives/history?dev=sdc&days=30')).toHaveLength(1);
    expect(api.get).toHaveBeenCalledWith('/api/drives/history?dev=sdc&days=1');
  });

  it('leaves a sleeping drive asleep when the wake is not confirmed', async () => {
    routeGet({ detail: { model: 'Sleepy Disk', is_standby: true, metrics: {}, raw: '' } });
    await dh.openDriveHealth('/dev/sdb');
    const cancelled = Object.assign(new Error('Cancelled'), { error: 'cancelled' });
    // a check on a sleeping drive asks first, in place: "This wakes the drive"
    document.querySelector('[data-dh-test="short"]').click();
    await new Promise((r) => setTimeout(r, 0));
    const box = document.querySelector('#dh-wake-confirm');
    expect(box.hidden).toBe(false);
    expect(box.textContent).toContain('This wakes the drive');
    expect(api.post).not.toHaveBeenCalled();
    box.querySelector('[data-dh-wake-no]').click();
    expect(box.hidden).toBe(true);
    expect(api.post).not.toHaveBeenCalled();
    expect(showToast).not.toHaveBeenCalled(); // no error for choosing not to wake it
    // "Wake and check" sends the server's confirmation with the request, no second question
    api.post.mockResolvedValueOnce({ status: 'started' });
    document.querySelector('[data-dh-test="long"]').click();
    box.querySelector('[data-dh-wake-go]').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.post).toHaveBeenCalledWith(
      '/api/disk/smart_test',
      { dev: 'sdb', test_type: 'long' },
      { confirmed: true }
    );
    showToast.mockClear();
    api.get.mockImplementation(async (url) => {
      if (url.includes('wake=true')) throw cancelled;
      if (url.startsWith('/api/disk/smart_tests')) return { active_test: null, history: [] };
      return { model: 'Sleepy Disk', is_standby: true, metrics: {}, raw: '' };
    });
    document.querySelector('[data-dh-wake]').click();
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
    // the detail is read again without waking the drive (the history after it comes from storage)
    const details = api.get.mock.calls.map(([u]) => u).filter((u) => u.startsWith('/api/disk_detail'));
    expect(details[details.length - 1]).toBe('/api/disk_detail?dev=sdb');
    expect(document.querySelector('#dh-detail').textContent).not.toContain('Could not read this drive');
  });

  it('shows the last readings at once and then the fresh ones', async () => {
    const fresh = { ...DRIVES, drives: DRIVES.drives.map((d) => ({ ...d, temp: 44 })), stale: false };
    api.get.mockImplementation(async (url) => {
      if (url === '/api/drives/health') return { ...DRIVES, stale: true };
      if (url === '/api/drives/health?refresh=1') return fresh;
      if (url.startsWith('/api/disk/smart_tests')) return { active_test: null, history: [] };
      if (url.startsWith('/api/disk_detail')) return { model: 'Old Disk', is_standby: false, metrics: {}, raw: '' };
      throw new Error(`unexpected ${url}`);
    });
    await dh.openDriveHealth('sdc');
    await new Promise((r) => setTimeout(r, 0));
    const urls = api.get.mock.calls.map(([u]) => u).filter((u) => u.startsWith('/api/drives/health'));
    expect(urls).toEqual(['/api/drives/health', '/api/drives/health?refresh=1']);
    expect(document.querySelector('#dh-list').textContent).toContain('44');
  });

  it('shows a sleeping drive from its last reading and wakes it only on request', async () => {
    routeGet({ detail: { model: 'Sleepy Disk', is_standby: true, metrics: {} } });
    await dh.openDriveHealth('/dev/sdb');
    const win = document.getElementById('drive-health-window');
    expect(api.get).toHaveBeenCalledWith('/api/disk_detail?dev=sdb');
    expect(api.get.mock.calls.some(([u]) => u.includes('wake=true'))).toBe(false);
    expect(win.querySelector('.dh-asleep-chip').textContent).toContain('Asleep · readings from');
    win.querySelector('[data-dh-wake]').click();
    await flush();
    expect(api.get).toHaveBeenCalledWith('/api/disk_detail?dev=sdb&wake=true');
  });

  it('starts a long test from a finding and says it keeps running', async () => {
    routeGet();
    api.post.mockResolvedValue({ status: 'started' });
    await dh.openDriveHealth('sdc');
    document.querySelector('.dh-finding [data-dh-test="long"]').click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/disk/smart_test', { dev: 'sdc', test_type: 'long' });
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('keeps running'), 'success');
  });

  it('shows a running test with its progress and greys out the test buttons', async () => {
    routeGet({
      tests: {
        active_test: { test_type: 'long', percent_remaining: 70 },
        history: [
          { ts: 1700000000, status: 'Completed without error', test_type: 'short' },
          { ts: 1690000000, status: 'Completed: read failure', test_type: 'long', passed: 0 },
        ],
      },
    });
    await dh.openDriveHealth('sdc');
    const detail = document.getElementById('dh-detail');
    expect(detail.querySelector('.dh-progress').textContent).toContain('70% left');
    expect(detail.querySelector('.dh-test-buttons [data-dh-test="short"]').disabled).toBe(true);
    const rows = detail.querySelectorAll('.dh-tests .dh-test');
    expect(rows[0].className).toContain('is-ok');
    expect(rows[0].textContent).toContain('Passed');
    expect(rows[1].className).toContain('is-now');
    expect(rows[1].textContent).toContain('read failure');
  });

  it('says so when the drives cannot be read, and Try again reads them again', async () => {
    api.get.mockRejectedValue(new Error('down'));
    await dh.openDriveHealth();
    expect(document.getElementById('dh-list').textContent).toContain('Could not read the drives');
    expect(document.getElementById('dh-detail').textContent).toContain('Could not read the drives');
    routeGet();
    document.querySelector('#dh-list [data-dh-retry]').click();
    for (let i = 0; i < 3; i++) await flush();
    expect(api.get).toHaveBeenCalledWith('/api/drives/health?refresh=1');
    expect(document.querySelectorAll('#dh-list [data-dh-dev]').length).toBe(2);
  });

  it('opens from everything that opened the old S.M.A.R.T. window', async () => {
    routeGet();
    const { initDriveHealthLazy } = await import('../direct-loaders.js');
    initDriveHealthLazy();
    KibotoEventBus.emit('modal:smart:open', { dev: '/dev/sdc', forceWake: true });
    await flush();
    await flush();
    expect(api.get).toHaveBeenCalledWith('/api/disk_detail?dev=sdc');
  });

  it('closes and stops checking', async () => {
    routeGet();
    await dh.openDriveHealth();
    dh.closeDriveHealth();
    expect(document.getElementById('drive-health-window').hidden).toBe(true);
  });

  it('puts its verdicts on the Overview and the phone, opening Drive Health', () => {
    const html = statusHtml({
      ok: false,
      items: [
        {
          id: 'drive:sdc',
          level: 'warning',
          kind: 'drive_attention',
          subject: 'sdc',
          detail: 'The drive is too hot',
          open: 'drives',
        },
      ],
    });
    expect(html).toContain('Drive sdc needs attention: The drive is too hot.');
    expect(html).toContain('data-ov-open="drives"');
  });

  it('has its own desktop icon that opens it', async () => {
    const { readFileSync } = await import('node:fs');
    const path = await import('node:path');
    const page = readFileSync(path.resolve(__dirname, '../../index.html'), 'utf8');
    const icon = page.match(/<div[^>]*id="dh-desktop-icon"[^>]*>/)?.[0] || '';
    expect(icon).toContain('data-action="open-drive-health"');
    expect(page).toContain('<use href="#i-disk"/>');
    const { installDomActions } = await import('../dom-actions.js');
    routeGet();
    const { initDriveHealthLazy } = await import('../direct-loaders.js');
    initDriveHealthLazy();
    document.body.insertAdjacentHTML('beforeend', '<div id="dh-desktop-icon" data-action="open-drive-health"></div>');
    installDomActions();
    document.getElementById('dh-desktop-icon').click();
    await flush();
    await flush();
    expect(document.getElementById('drive-health-window')?.hidden).toBe(false);
  });

  it('takes a free spot on a desktop someone already arranged, moving none of their icons', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    const ids = [
      'management-desktop-icon',
      'containers-desktop-icon',
      'vm-desktop-icon',
      'fm-desktop-icon',
      'rb-desktop-icon',
      'dh-desktop-icon',
      'photos-desktop-icon',
    ];
    document.body.innerHTML = `<div id="desktop-icons-container">${ids.map((id) => `<div class="chassis-hero-box" id="${id}"><span class="icon-text">${id}</span></div>`).join('')}</div>`;
    const saved = {
      'management-desktop-icon': { left: 24, top: 77 },
      'containers-desktop-icon': { left: 24, top: 189 },
      'vm-desktop-icon': { left: 24, top: 301 },
      'fm-desktop-icon': { left: 24, top: 413 },
      'rb-desktop-icon': { left: 24, top: 525 },
      'photos-desktop-icon': { left: 24, top: 637 },
    };
    localStorage.setItem('kiboto_desktop_icon_positions_v3', JSON.stringify(saved));
    Object.defineProperty(window, 'innerHeight', { value: 1200, configurable: true });
    Object.defineProperty(window, 'innerWidth', { value: 1600, configurable: true });
    initDraggableDesktopIcons();
    const pos = (id) => [document.getElementById(id).style.left, document.getElementById(id).style.top].join(',');
    expect(pos('photos-desktop-icon')).toBe('24px,637px');
    expect(pos('dh-desktop-icon')).not.toBe('24px,637px');
    expect(new Set(ids.map(pos)).size).toBe(ids.length);
  });
});

describe('desktop icons on a low window', () => {
  it('an icon pushed up from below the window takes a free place, not one a few pixels into the icon above', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    const ids = [
      'management-desktop-icon',
      'containers-desktop-icon',
      'fm-desktop-icon',
      'rb-desktop-icon',
      'dh-desktop-icon',
      'videos-desktop-icon',
    ];
    document.body.innerHTML = `<div id="desktop-icons-container">${ids.map((id) => `<div class="chassis-hero-box" id="${id}"><span class="icon-text">${id}</span></div>`).join('')}</div>`;
    localStorage.removeItem('kiboto_desktop_icon_positions_v3');
    // the lowest place is 608 here: 83 px under the Recycle Bin's 525, which is 92 px tall
    Object.defineProperty(window, 'innerHeight', { value: 770, configurable: true });
    Object.defineProperty(window, 'innerWidth', { value: 1366, configurable: true });
    initDraggableDesktopIcons();
    const pos = (id) => [document.getElementById(id).style.left, document.getElementById(id).style.top].join(',');
    expect(pos('rb-desktop-icon')).toBe('24px,525px');
    expect(pos('dh-desktop-icon')).toBe('180px,77px');
    expect(pos('videos-desktop-icon')).toBe('180px,189px');
  });
});

describe("Drive Health in the reader's language", () => {
  afterEach(async () => {
    await setLanguage('en');
  });

  it('shows findings, labels, summaries and the Overview line from their message keys', async () => {
    await setLanguage('de');
    const warm = {
      code: 'warm',
      key: 'warm',
      params: { temp: '55', limit: 50 },
      severity: 'watch',
      kind: 'cooling',
      title: 'The drive runs warm',
      detail: 'x',
      action: 'y',
    };
    const html = dh.findingHtml(warm);
    expect(html).toContain('Das Laufwerk läuft warm');
    expect(html).toContain('Jetzt 55 °C; unter 50 °C ist besser');
    const card = looks([
      {
        dev: 'sdc',
        verdict: 'now',
        label: 'Replace now',
        label_key: 'now_replace',
        summary: 'Parts of the disk could not be read',
        summary_key: 'unreadable_sectors',
        summary_params: { n: 3 },
      },
    ]).textContent;
    expect(card).toContain('Jetzt austauschen');
    expect(card).toContain('Teile der Platte konnten nicht gelesen werden');
    const ov = statusHtml({
      ok: false,
      items: [
        {
          kind: 'drive_attention',
          level: 'warning',
          subject: 'sdc',
          detail: 'The drive is too hot',
          detail_key: 'dh.f.too_hot.title',
          detail_params: {},
          open: 'drives',
        },
      ],
    });
    expect(ov).toContain('Das Laufwerk ist zu heiß');
  });

  it('falls back to the server text for a message it does not know', async () => {
    await setLanguage('de');
    expect(dh.findingHtml({ code: 'brand_new', title: 'A new rule', detail: 'd', action: 'a' })).toContain(
      'A new rule'
    );
    expect(
      looks([{ dev: 'sdc', verdict: 'watch', label: 'Keep an eye on it', summary: 'Server words' }]).textContent
    ).toContain('Server words');
  });
});
