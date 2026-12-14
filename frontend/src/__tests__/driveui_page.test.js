// Drive Health redesign, a drive's page as a short story: the verdict, the signs that matter in
// plain words (never a promise), the temperature with asleep stretches "not read", checks with an
// inline "This wakes the drive", the technical details folded (activity now and NVMe wear moved in
// from Storage > Disks), "Light up Bay N", a sleeping drive's details in the reader's language,
// actions only for the rights that may use them, and the replace guide as a stepper.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), request: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn(), makeDraggable: vi.fn() }));
vi.mock('../components/drive-check.js', () => ({ mountDriveCheck: vi.fn(async () => false) }));

const { api } = await import('../api.js');
const signs = await import('../components/drive-health-signs.js');
const charts = await import('../components/drive-charts.js');
const dh = await import('../components/drive-health.js');
const rg = await import('../components/drive-replace-guide.js');
const { mountDriveCheck } = await import('../components/drive-check.js');

const flush = async (n = 4) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};
const NOW = 1765000000;
const DAY = 86400;

describe('the signs that matter', () => {
  it('reads Seagate’s packed timeout counter as its low part', () => {
    expect(signs.counterValue('188', 0)).toBe(0);
    expect(signs.counterValue('188', 4295032833)).toBe(1); // 0x1_0001_0001
    expect(signs.counterValue('5', 8)).toBe(8);
    expect(signs.counterValue('5', 'x')).toBe(null);
  });

  it('says how a counter moved over the week, only when it moved', () => {
    const attr = {
      raw: 8,
      points: [
        [NOW - 10 * DAY, 2],
        [NOW - 7 * DAY, 4],
        [NOW - DAY, 8],
      ],
    };
    expect(signs.weekAgo('5', attr, NOW)).toEqual([4, NOW - 7 * DAY]);
    expect(signs.weekAgo('5', { raw: 4, points: [[NOW - 7 * DAY, 4]] }, NOW)).toBe(null);
    expect(signs.weekAgo('5', null, NOW)).toBe(null);
  });

  it('lists the hard drive counters in plain words, with a calm line that promises nothing more', () => {
    const values = { 5: { raw: 0 }, 197: { raw: 0 }, 199: { raw: 0 }, 194: { raw: 40 } };
    const rows = signs.signRows(values, {}, false, NOW);
    expect(rows.map((r) => r.id)).toEqual(['5', '197', '199']);
    const out = String(signs.signsHtml(rows));
    expect(out).toContain('Damaged spots moved aside');
    expect(out).toContain('Cable hiccups');
    expect(out).toContain('No warning signs in these readings.');
    expect(out).toContain('Some drives fail with no sign at all');
    expect(out).not.toMatch(/healthy|will not fail|safe/i);
  });

  it('marks a counter above zero and says what it was a week ago', () => {
    const attrs = { 5: { raw: 8, points: [[NOW - 7 * DAY, 4]] } };
    const rows = signs.signRows({ 5: { raw: 8 } }, attrs, false, NOW);
    expect(rows[0].level).toBe('watch');
    const out = String(signs.signsHtml(rows));
    expect(out).toContain('is-watch');
    expect(out).toMatch(/was 4 on/);
    expect(out).not.toContain('No warning signs in these readings.');
  });

  it('uses the NVMe health log for an NVMe drive, and waits for a reading otherwise', () => {
    const rows = signs.signRows(
      { 'nvme.media_errors': { raw: 0 }, 'nvme.critical_warning': { raw: 0 }, 5: { raw: 1 } },
      {},
      true
    );
    expect(rows.map((r) => r.id)).toEqual(['nvme.media_errors', 'nvme.critical_warning']);
    expect(String(signs.signsHtml([]))).toContain('Shown after the drive has been read while awake');
  });
});

describe('technical details moved in from Storage > Disks', () => {
  it('says the activity now in words', () => {
    expect(signs.ioWords({ read_mb_s: 12.34, write_mb_s: 0.4, busy_percent: 3.2 })).toBe(
      'Reading 12.3 MB/s · writing 0.4 MB/s · busy 3 %'
    );
    expect(signs.ioWords(null)).toBe('');
    expect(String(signs.ioHtml(null))).toContain('did not report');
    expect(String(signs.ioHtml({ total_read_bytes: 1e9, total_write_bytes: 0 }))).toContain(
      'Since the machine started'
    );
  });

  it('reads the activity from the kernel counters, for this drive only', async () => {
    document.body.innerHTML = String(signs.ioSectionHtml());
    api.get.mockResolvedValueOnce({ disks: [{ name: 'sdb', read_mb_s: 1, write_mb_s: 2, busy_percent: 5 }] });
    await signs.mountIo(document.getElementById('dh-io'), 'sdb');
    expect(api.get).toHaveBeenLastCalledWith('/api/storage/disks/io');
    expect(document.querySelector('.dh-io-body').textContent).toContain('Reading 1.0 MB/s');
    api.get.mockRejectedValueOnce(new Error('down'));
    await signs.mountIo(document.getElementById('dh-io'), 'sdb');
    expect(document.querySelector('.dh-io-body').textContent).toContain('Could not read the activity now.');
  });

  it('shows an NVMe drive’s wear from its controller, else from its last reading', async () => {
    const rows = [
      {
        controller: 'nvme0',
        serial: 'N1',
        percentage_used: 3,
        available_spare_pct: 100,
        media_errors: 0,
        firmware: '1.0',
        link_speed: '8.0 GT/s',
        link_width: 'x4',
      },
    ];
    expect(signs.controllerOf(rows, 'nvme0n1')).toBe(rows[0]);
    expect(signs.controllerOf(rows, 'nvme1n1', 'N1')).toBe(rows[0]);
    expect(signs.controllerOf(rows, 'nvme1n1')).toBe(null);
    const fromCtrl = String(signs.wearHtml(null, rows[0]));
    expect(fromCtrl).toContain('Rated life used');
    expect(fromCtrl).toContain('8.0 GT/s x4');
    const fromReading = String(
      signs.wearHtml({ percentage_used: 5, available_spare: 90, spare_threshold: 10, tbw_tb: 12 })
    );
    expect(fromReading).toContain('90 % (it warns below 10 %)');
    expect(fromReading).toContain('12 TB');
    expect(signs.wearHtml(null)).toBe('');
    document.body.innerHTML = '<section id="w"></section>';
    api.get.mockResolvedValueOnce({ controllers: rows });
    await signs.mountWear(document.getElementById('w'), 'nvme0n1', '', null);
    expect(document.getElementById('w').textContent).toContain('PCIe link');
    api.get.mockRejectedValueOnce(new Error('403'));
    await signs.mountWear(document.getElementById('w'), 'nvme0n1', '', { percentage_used: 7 });
    expect(document.getElementById('w').textContent).toContain('7 %');
  });

  it('the Disks page no longer has its own Live I/O and NVMe wear dialogs; its expert tools are on Drives and pools', async () => {
    const { readFileSync, existsSync } = await import('node:fs');
    const path = await import('node:path');
    const page = readFileSync(path.resolve(__dirname, '../windows/management-window.html'), 'utf8');
    expect(page).not.toContain('btn-disk-io-live');
    expect(page).not.toContain('btn-nvme-health');
    expect(page).not.toContain('id="mgmt-pane-storage-disks"'); // the hidden inventory went (setui-b)
    expect(page.indexOf('id="btn-block-topology"')).toBeGreaterThan(page.indexOf('id="storage-experts"'));
    expect(page).toContain('id="btn-block-topology"'); // partitions, RAID and LUKS stay for experts
    expect(existsSync(path.resolve(__dirname, '../components/disk-io-dialog.js'))).toBe(false);
  });
});

describe('the temperature chart', () => {
  it('cuts the line where readings stop, and shades those stretches "not read"', () => {
    const pts = [
      [NOW - 6 * 3600, 35],
      [NOW - 5 * 3600, 36],
      [NOW - 2 * 3600, 34],
      [NOW - 3600, 35],
    ];
    expect(charts.splitRuns(pts, 7200).map((r) => r.length)).toEqual([2, 2]);
    expect(charts.splitRuns(pts, 0)).toHaveLength(1);
    const svg = charts.timeChart(pts, { title: 'Temperature', unit: '°C', days: 1, now: NOW, gap: 7200 });
    const root = svg.querySelector ? svg : svg.firstChild;
    expect(root.querySelectorAll('.dh-chart-line')).toHaveLength(2);
    expect(root.querySelectorAll('.dh-tc-gap').length).toBeGreaterThanOrEqual(1);
    const plain = charts.timeChart(pts, { title: 'Temperature', unit: '°C', days: 1, now: NOW });
    expect((plain.querySelector ? plain : plain.firstChild).querySelectorAll('.dh-tc-gap')).toHaveLength(0);
  });
});

const ATTRS = { 5: { raw: 0, points: [] }, 197: { raw: 0, points: [] }, 199: { raw: 0, points: [] } };
const DRIVE = {
  dev: 'sdb',
  serial: 'S-B',
  model: 'Example 8T',
  verdict: 'soon',
  label_key: 'soon_replace',
  label: 'Replace soon',
  kind: 'hdd',
  capacity_bytes: 8e12,
  temp: 40,
  role: 'data',
};
const BAYS = { bays: [{ slot_index: 2, is_populated: true, disk: { dev: 'sdb' } }], nvme_slots: [] };

describe('a drive’s page', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="desktop"></div>';
    vi.clearAllMocks();
    dh._test.reset();
    window.openDriveCheck = vi.fn();
    window.openDriveReplace = vi.fn();
  });
  afterEach(() => {
    dh._test.reset();
    delete globalThis.kibotoUser;
    delete window.openDriveCheck;
    delete window.openDriveReplace;
  });

  function route({ drive = DRIVE, detail = {} } = {}) {
    api.request.mockResolvedValue({ ok: true, json: async () => BAYS });
    api.get.mockImplementation(async (url) => {
      if (url.startsWith('/api/drives/health')) return { drives: [drive], checked_at: NOW };
      if (url.startsWith('/api/disk_detail'))
        return { is_standby: false, metrics: {}, drive_health: drive, serial: 'S-B', ...detail };
      if (url.startsWith('/api/disk/smart_tests')) return { active_test: null, history: [] };
      if (url.startsWith('/api/drives/attributes')) return { attributes: ATTRS };
      if (url.startsWith('/api/drives/history')) return { history: { samples: 0 }, life: null };
      if (url.startsWith('/api/storage/disks/io')) return { disks: [] };
      throw Object.assign(new Error('Not Found'), { status: 404 });
    });
  }
  const page = () => document.getElementById('dh-detail');

  it('tells the story in order: verdict, signs, temperature, checks, then the folded details', async () => {
    route();
    await dh.openDriveHealth('sdb');
    await flush(6);
    const p = page();
    expect(p.querySelector('#dh-detail-title').textContent).toBe('Bay 2 · 8 TB hard drive');
    expect(p.querySelector('.dh-pill').textContent).toContain('Replace soon');
    const order = ['#dh-signs', '#dh-history', '#dh-checks', '#dh-readings-details'].map((s) =>
      [...p.querySelectorAll('*')].indexOf(p.querySelector(s))
    );
    expect(order).toEqual([...order].sort((a, b) => a - b));
    expect(p.querySelector('#dh-signs').textContent).toContain('No warning signs in these readings.');
    expect(p.querySelector('#dh-readings-details').open).toBe(false);
    expect(p.querySelector('[data-dh-find]').textContent).toBe('Light up Bay 2');
    // the replace guide shows for a drive whose verdict says so; the new-drive check does not
    expect(p.querySelector('[data-dh-hook="replace"]').hidden).toBe(false);
    expect(p.querySelector('[data-dh-hook="check"]').hidden).toBe(true);
    // the technical details read the activity now only when opened
    expect(api.get.mock.calls.some(([u]) => u === '/api/storage/disks/io')).toBe(false);
    const tech = p.querySelector('#dh-readings-details');
    tech.open = true;
    tech.dispatchEvent(new Event('toggle'));
    await flush();
    expect(api.get.mock.calls.some(([u]) => u === '/api/storage/disks/io')).toBe(true);
    p.querySelector('[data-dh-io]').click();
    await flush();
    expect(api.get.mock.calls.filter(([u]) => u === '/api/storage/disks/io')).toHaveLength(2);
  });

  it('shows "Check a new drive" only for a drive that is not in use, never the replace guide for a healthy one', async () => {
    mountDriveCheck.mockResolvedValueOnce(true);
    route({ drive: { ...DRIVE, verdict: 'ok', label_key: 'ok', label: 'Healthy' } });
    await dh.openDriveHealth('sdb');
    await flush(6);
    expect(page().querySelector('[data-dh-hook="replace"]').hidden).toBe(true);
    expect(page().querySelector('[data-dh-hook="check"]').hidden).toBe(false);
  });

  it('a sleeping drive: its details in the reader’s language, never the server’s English placeholders', async () => {
    route({
      drive: { ...DRIVE, asleep: true },
      detail: {
        is_standby: true,
        model: 'SATA HDD (Standby)',
        serial: 'Hidden while in standby',
        power_on_hours: 'Unknown (Standby)',
        raw: 'Device is in low-power STANDBY mode',
        temp: 31,
      },
    });
    await dh.openDriveHealth('sdb');
    await flush(6);
    const text = page().textContent;
    expect(text).not.toMatch(/Standby|STANDBY|Hidden while in standby/);
    expect(text).toContain('its own numbers are read again the next time it is awake');
    expect(api.get.mock.calls.some(([u]) => u.includes('wake=true'))).toBe(false);
  });

  it('a Viewer sees no button that the server would refuse', async () => {
    globalThis.kibotoUser = { scopes: ['storage:read', 'hardware:read'] };
    route({
      drive: {
        ...DRIVE,
        findings: [
          { code: 'reallocated_growing', severity: 'soon', kind: 'replace', title: 't', detail: 'd', action: 'a' },
        ],
      },
    });
    await dh.openDriveHealth('sdb');
    await flush(6);
    const p = page();
    for (const sel of ['[data-dh-test]', '[data-dh-wake]', '[data-dh-find]', '[data-dh-ack]', '[data-dh-notes]'])
      expect(p.querySelector(sel), sel).toBeNull();
    expect(p.querySelector('[data-dh-hook="replace"]').hidden).toBe(true);
  });

  it('a storage admin gets the checks, the light and the notes', async () => {
    globalThis.kibotoUser = { scopes: ['storage:*'] };
    route();
    await dh.openDriveHealth('sdb');
    await flush(6);
    const p = page();
    expect(p.querySelector('[data-dh-test="short"]').textContent).toBe('Quick check · 2 min');
    expect(p.querySelector('[data-dh-test="long"]').textContent).toBe('Full check · hours');
    expect(p.querySelector('[data-dh-find]')).not.toBeNull();
    expect(p.querySelector('[data-dh-notes]')).not.toBeNull();
  });
});

describe('the replace guide, one step at a time', () => {
  const GUIDE = {
    dev: 'sda',
    serial: 'OLD1',
    model: 'Tired 8T',
    size_bytes: 8e12,
    verdict: 'soon',
    bay: { kind: 'bay', slot: 3, label: '', mapped: true },
    pool: { id: 'tank', name: 'tank' },
    replaceable: true,
    managed: true,
    redundancy: { key: 'one_left', can_lose: 1 },
    others: [
      { dev: 'sdb', verdict: 'ok', bay: { kind: 'bay', slot: 1 } },
      { dev: 'sdc', verdict: 'watch', bay: null },
    ],
    spares: [],
    used_drives: 0,
    progress: { running: false, percent: null },
    checked_at: NOW,
  };

  it('names the seven steps and shows one', () => {
    const box = document.createElement('div');
    box.innerHTML = String(rg.bodyHtml(GUIDE));
    const names = [...box.querySelectorAll('.rg-stepper-btn')].map((b) => b.textContent.replace(/\s+/g, ' ').trim());
    expect(names).toEqual([
      '1 Back up',
      '2 Check the others',
      '3 Size rules',
      '4 Light up the bay',
      '5 Swap',
      '6 Pick the new drive',
      '7 Rebuild',
    ]);
    const shown = [...box.querySelectorAll('.rg-step')].filter((s) => !s.hidden);
    expect(shown).toHaveLength(1);
    expect(shown[0].dataset.rgKey).toBe('backup');
    expect(box.querySelector('[aria-current="step"]').dataset.rgStep).toBe('0');
  });

  it('checks the pool’s other drives and warns when another one is weak too', () => {
    const box = document.createElement('div');
    box.innerHTML = String(rg.bodyHtml(GUIDE, null, 1));
    const step = box.querySelector('[data-rg-key="others"]');
    expect(step.hidden).toBe(false);
    expect(step.textContent).toContain('Bay 1');
    expect(step.textContent).toContain('Another drive of this pool shows warning signs too');
    box.innerHTML = String(rg.bodyHtml({ ...GUIDE, others: [GUIDE.others[0]] }, null, 1));
    expect(box.querySelector('[data-rg-key="others"]').textContent).toContain('show no warning signs');
    box.innerHTML = String(rg.bodyHtml({ ...GUIDE, pool: null, others: [] }, null, 2));
    expect(box.querySelector('[data-rg-key="size"]').textContent).toContain('8 TB or more');
  });

  it('opens on the rebuild while one runs, and Next and Back move between the steps', async () => {
    expect(rg.firstStep({ ...GUIDE, progress: { running: true, percent: 40 } })).toBe(6);
    expect(rg.firstStep(GUIDE)).toBe(0);
    api.get.mockImplementation(async (url) => {
      if (url.includes('/replace-guide')) return GUIDE;
      return { drives: [] };
    });
    const dlg = await rg.openReplaceGuide('sda');
    const visible = () => [...dlg.querySelectorAll('.rg-step')].find((s) => !s.hidden).dataset.rgKey;
    expect(visible()).toBe('backup');
    dlg.querySelector('.rg-nav .is-primary').click();
    expect(visible()).toBe('others');
    dlg.querySelector('.rg-stepper-btn[data-rg-step="3"]').click();
    expect(visible()).toBe('bay');
    expect(document.activeElement.id).toBe('rg-h-bay');
    dlg.querySelector('.rg-nav .btn-pill-toggle:not(.is-primary)').click();
    expect(visible()).toBe('size');
    dlg.querySelector('[data-rg-close]').click();
  });
});
