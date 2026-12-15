// Drive Health after the first trial: a read-only person is not offered a drive check the server
// refuses, every size is decimal like the drive's own "22 TB", and on a phone the title bar's
// buttons sit in a bar under it, 44 px each, with the window's own buttons folded away.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), request: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn(), makeDraggable: vi.fn() }));

const { api } = await import('../api.js');
const dc = await import('../components/drive-check.js');
const signs = await import('../components/drive-health-signs.js');
const dh = await import('../components/drive-health.js');

const flush = async (n = 6) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};
const NOW = 1765000000;
const FREE = { dev: 'sdc', free: true, check: null, last: null, burn_in: null, certificates: [] };

describe('the new-drive check asks for the right the server asks for', () => {
  afterEach(() => {
    document.body.innerHTML = '';
    vi.clearAllMocks();
  });

  it('offers the check of a free drive only to whoever may start one', async () => {
    api.get.mockResolvedValue({ drives: [FREE] });
    const box = document.createElement('section');
    document.body.append(box);
    expect(await dc.mountDriveCheck(box, 'sdc', { canRun: false })).toBe(false);
    expect(box.hidden).toBe(true);
    expect(box.querySelector('[data-dc-act]')).toBeNull();
    expect(await dc.mountDriveCheck(box, 'sdc', { canRun: true })).toBe(true);
    expect([...box.querySelectorAll('[data-dc-act]')].map((b) => b.dataset.dcAct)).toEqual(['start', 'full']);
    expect(await dc.mountDriveCheck(box, 'sdc')).toBe(true); // as before for callers that do not say
  });

  it('shows a running check and its result to a read-only person, without Stop', async () => {
    const running = { ...FREE, check: { state: 'running', read_bytes: 5e11, size_bytes: 1e12, speed_bps: 180e6 } };
    api.get.mockResolvedValue({ drives: [running] });
    const box = document.createElement('section');
    document.body.append(box);
    expect(await dc.mountDriveCheck(box, 'sdc', { canRun: false })).toBe(true);
    expect(box.querySelector('[data-dc-act="stop"]')).toBeNull();
    expect(box.querySelector('#dc-progress').textContent).toContain('180 MB/s');
    await dc.mountDriveCheck(box, 'sdc', { canRun: true });
    expect(box.querySelector('[data-dc-act="stop"]')).not.toBeNull();
  });
});

describe('every size in Drive Health is decimal, like the drive’s own capacity', () => {
  it('activity totals and NVMe lifetime figures', () => {
    expect(String(signs.ioHtml({ total_read_bytes: 1e12, total_write_bytes: 2.2e13 }))).toContain(
      '1 TB read, 22 TB written'
    );
    const wear = String(signs.wearHtml(null, { controller: 'nvme0', bytes_written: 2.2e13, bytes_read: 1e12 }));
    expect(wear).toContain('22 TB');
    expect(wear).toContain('1 TB');
    expect(wear).not.toContain('GB');
  });

  it('the new-drive check’s numbers', () => {
    expect(dc.factsSaid({ read_bytes: 1e12, size_bytes: 1e12, unreadable: 0, slowest_bps: 90e6 })).toContain(
      'Read 1 TB of 1 TB'
    );
    expect(dc.progressSaid({ read_bytes: 1, size_bytes: 2, speed_bps: 180e6 })).toContain('180 MB/s');
  });

  it('no Drive Health file formats a size in binary units any more', async () => {
    const { readFileSync } = await import('node:fs');
    const path = await import('node:path');
    const files = [
      'drive-check.js',
      'drive-health.js',
      'drive-health-signs.js',
      'drive-health-compare.js',
      'drive-health-print.js',
      'drive-health-report.js',
      'drive-health-values.js',
    ];
    for (const f of files) {
      const src = readFileSync(path.resolve(__dirname, '../components', f), 'utf8');
      const calls = src.match(/formatBytes\((?:[^()]|\([^()]*\))*\)/g) || [];
      for (const c of calls) expect(c, `${f}: ${c}`).toContain('si: true');
    }
  });
});

describe('a drive’s page and the phone', () => {
  const HEALTH = {
    drives: [{ dev: 'sdc', verdict: 'ok', label_key: 'ok', label: 'Healthy', kind: 'hdd', temp: 30 }],
    checked_at: NOW,
  };
  beforeEach(() => {
    document.body.innerHTML = '<div id="desktop"></div>';
    vi.clearAllMocks();
    dh._test.reset();
    api.request.mockResolvedValue({ ok: true, json: async () => ({ bays: [], nvme_slots: [] }) });
    api.get.mockImplementation(async (url) => {
      if (url.startsWith('/api/drives/health')) return HEALTH;
      if (url.startsWith('/api/drives/check')) return { drives: [FREE] };
      if (url.startsWith('/api/disk_detail')) return { is_standby: false, metrics: {}, drive_health: HEALTH.drives[0] };
      if (url.startsWith('/api/disk/smart_tests')) return { active_test: null, history: [] };
      throw Object.assign(new Error('Not Found'), { status: 404 });
    });
  });
  afterEach(() => {
    dh._test.reset();
    delete globalThis.kibotoUser;
  });

  it('a read-only person (auditor) gets no new-drive check on a free drive; an admin does', async () => {
    globalThis.kibotoUser = { scopes: ['storage:read', 'system:view'] };
    await dh.openDriveHealth('sdc');
    await flush();
    const box = document.getElementById('dh-newcheck');
    expect(box.hidden).toBe(true);
    expect(box.querySelector('[data-dc-act]')).toBeNull();
    dh._test.reset();
    globalThis.kibotoUser = { scopes: ['storage:admin'] };
    await dh.openDriveHealth('sdc');
    await flush();
    expect(document.querySelector('#dh-newcheck [data-dc-act="start"]')).not.toBeNull();
  });

  it('the phone’s bar under the title holds "Drives", the last check and "Check awake drives"', async () => {
    await dh.openDriveHealth();
    await flush();
    const bar = document.querySelector('.dh-phonebar');
    expect(bar.querySelector('#dh-phone-checked').textContent).toMatch(/^Checked/);
    let release;
    const plain = api.get.getMockImplementation();
    api.get.mockImplementation((url, o) =>
      url === '/api/drives/health?refresh=1' ? new Promise((r) => (release = () => r(HEALTH))) : plain(url, o)
    );
    bar.querySelector('[data-dh-act="refresh"]').click();
    await flush(1);
    const both = [...document.querySelectorAll('.dh-refresh')];
    expect(both).toHaveLength(2);
    expect(both.every((b) => b.disabled && b.textContent.includes('Checking…'))).toBe(true);
    release();
    await flush();
    expect(both.every((b) => !b.disabled && b.textContent.includes('Check awake drives'))).toBe(true);
    expect(api.get.mock.calls.some(([u]) => u.includes('wake'))).toBe(false);
  });

  it('on a phone the title bar keeps only the title; the close button stays in the page for Back', async () => {
    const { readFileSync } = await import('node:fs');
    const path = await import('node:path');
    const css = readFileSync(path.resolve(__dirname, '../styles/drive-health-lazy.css'), 'utf8');
    expect(css).toContain('.dh-phonebar { display: none; }');
    expect(css).toMatch(/phone-shell \.drive-health-window \.os-window-header \.dh-hbtn \{ display: none; \}/);
    expect(css).toMatch(
      /phone-shell \.drive-health-window \.os-window-controls \{ position: absolute; transform: scale\(0\); \}/
    );
    expect(css).toMatch(/phone-shell \.drive-health-window \.dh-hbtn \{ width: 44px; height: 44px;/);
    await dh.openDriveHealth();
    expect(document.querySelector('#drive-health-window .close-btn')).not.toBeNull();
  });
});

describe('inside the case', () => {
  it('the hover ring of an NVMe card stays below the pool\u2019s bracket and name', async () => {
    const { readFileSync } = await import('node:fs');
    const path = await import('node:path');
    const css = readFileSync(path.resolve(__dirname, '../styles/drive-health-lazy.css'), 'utf8');
    const hover = css.match(/\.dhf-stick:hover[^{]*\{([^}]*)\}/)[1];
    const ring = Number(hover.match(/outline: (\d+)px/)[1]);
    const gap = Number(hover.match(/outline-offset: (\d+)px/)[1]);
    const lift = Number(hover.match(/translateY\(-(\d+)px\)/)[1]);
    const room = Number(css.match(/\.dhf-sticks \{[^}]*padding: (\d+)px/)[1]);
    expect(room).toBeGreaterThanOrEqual(ring + gap + lift);
  });
});
