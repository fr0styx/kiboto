// Monitor › Alert levels (later-monitor): an administrator's own warning and critical levels per
// reading, minutes, a switch per reading, and dashed level lines on the History charts.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import axe from 'axe-core';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn(), post: vi.fn() } }));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn((_title, _msg, onConfirm) => onConfirm?.()),
  showDangerConfirm: vi.fn(),
}));

const { api } = await import('../api.js');
const { showConfirmToast } = await import('../toast.js');
const levels = await import('../components/monitor-app/alert-levels.js');

const reading = (id, over = {}) => {
  const base = {
    cpu_temp: { warn: 75, crit: 85, unit: '°C', below: false, lo: 30, hi: 110 },
    drive_temp: { warn: null, crit: null, unit: '°C', below: false, lo: 20, hi: 100 },
    cpu_load: { warn: 65, crit: 85, unit: '%', below: false, lo: 1, hi: 100 },
    memory: { warn: 78, crit: 90, unit: '%', below: false, lo: 1, hi: 100 },
    pool_full: { warn: 85, crit: 95, unit: '%', below: false, lo: 1, hi: 100 },
    fan: { warn: null, crit: null, unit: 'RPM', below: true, lo: 0, hi: 20000 },
  }[id];
  return { id, on: false, minutes: 5, kiboto: { warn: base.warn, crit: base.crit }, ...base, ...over };
};
const PAGE = (over = {}) => ({
  readings: ['cpu_temp', 'drive_temp', 'cpu_load', 'memory', 'pool_full', 'fan'].map((id) => reading(id, over[id])),
  drives: [
    { id: 'SER-A', dev: 'sda', name: 'sda', asleep: false, warn: 50, crit: 55, kiboto: { warn: 50, crit: 55 } },
    { id: 'SER-B', dev: 'nvme0n1', name: 'nvme0n1', asleep: true, warn: 70, crit: 75, kiboto: { warn: 70, crit: 75 } },
  ],
  minutes_default: 5,
  minutes_max: 120,
});

const set = (host, sel, value) => {
  const el = host.querySelector(sel);
  if (el.type === 'checkbox') el.checked = value;
  else el.value = String(value);
};

describe('the alert levels view', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="host"></div>';
    vi.mocked(api.put).mockReset();
    vi.mocked(showConfirmToast).mockClear();
  });

  it("lists every reading off, with Kiboto's levels, and each drive's own levels", async () => {
    const host = document.getElementById('host');
    levels.mountView(host, PAGE());
    const rows = [...host.querySelectorAll('[data-mal-row]')].map((r) => r.getAttribute('data-mal-row'));
    expect(rows).toEqual(['cpu_temp', 'drive_temp', 'cpu_load', 'memory', 'pool_full', 'fan']);
    expect([...host.querySelectorAll('.mal-switch')].every((s) => !s.checked)).toBe(true);
    expect(host.querySelector('[data-mal-row="cpu_temp"]').textContent).toContain("Kiboto's levels: 75 and 85 °C");
    expect(host.querySelector('[data-mal-row="pool_full"]').textContent).toContain('each pool');
    expect(host.querySelector('[data-mal-row="fan"]').textContent).toContain('A stopped fan is always told at once');
    expect(host.querySelector('[data-mal-r="cpu_temp"][data-mal-k="warn"]').value).toBe('75');
    expect(host.querySelector('[data-mal-r="fan"][data-mal-k="warn"]').value).toBe('');
    const drives = [...host.querySelectorAll('[data-mal-drive]')].map((r) => r.textContent.replace(/\s+/g, ' ').trim());
    expect(drives[0]).toContain('sda');
    expect(drives[1]).toContain('asleep');
    expect(host.querySelector('[data-mal-d="SER-B"][data-mal-k="crit"]').value).toBe('75');
    const { violations } = await axe.run(host);
    expect(violations).toEqual([]);
  });

  it('says what Notifications › Alerts chose for a reading, and opens it (notifui-3)', () => {
    const host = document.getElementById('host');
    levels.mountView(host, PAGE({ cpu_temp: { off: true }, memory: { on: true, history: true } }));
    const row = (id) => host.querySelector(`[data-mal-row="${id}"]`).textContent;
    expect(row('cpu_temp')).toContain('Turned off in Notifications › Alerts');
    expect(row('memory')).toContain('Only written in History');
    expect(row('pool_full')).not.toContain('Notifications ›');
    // off here is not silence: Kiboto's own alert goes on, where there is one and nobody turned it off
    for (const id of ['drive_temp', 'pool_full']) expect(row(id)).toContain('· Kiboto still tells you');
    for (const id of ['cpu_temp', 'cpu_load', 'memory', 'fan']) expect(row(id)).not.toContain('still tells');
    expect(host.querySelector('[data-mal-act="alerts"]')).not.toBeNull();
  });

  it('escapes drive serials and reading ids in input attributes (XSS regression)', () => {
    const host = document.getElementById('host');
    const evilSerial = '"><img src=x onerror=alert(1)>';
    const data = PAGE();
    data.drives.push({
      id: evilSerial,
      dev: 'sdb',
      name: evilSerial,
      asleep: false,
      warn: 48,
      crit: 58,
      kiboto: { warn: 50, crit: 55 },
    });
    levels.mountView(host, data);
    expect(host.querySelector('img')).toBeNull();
    const warnInput = /** @type {HTMLInputElement | null} */ (
      host.querySelector(`[data-mal-d="${CSS.escape(evilSerial)}"][data-mal-k="warn"]`)
    );
    expect(warnInput).not.toBeNull();
    expect(warnInput.getAttribute('data-mal-d')).toBe(evilSerial);
    expect(warnInput.value).toBe('48');
    warnInput.value = '49';
    const { body, error } = levels.readForm(host, data);
    expect(error).toBeUndefined();
    expect(body.drives[evilSerial]).toEqual({ warn: 49, crit: 58 });
  });

  it('saves what the form says: switches, levels, minutes, and only the drives that changed', async () => {
    const host = document.getElementById('host');
    const saved = PAGE({ cpu_temp: { on: true, warn: 70, crit: 80, minutes: 3 } });
    vi.mocked(api.put).mockResolvedValue(saved);
    const onSaved = vi.fn();
    levels.mountView(host, PAGE(), { onSaved });
    set(host, '[data-mal-on="cpu_temp"]', true);
    set(host, '[data-mal-r="cpu_temp"][data-mal-k="warn"]', 70);
    set(host, '[data-mal-r="cpu_temp"][data-mal-k="crit"]', 80);
    set(host, '[data-mal-r="cpu_temp"][data-mal-k="minutes"]', 3);
    set(host, '[data-mal-d="SER-A"][data-mal-k="warn"]', 48);
    host.querySelector('[data-mal-act="save"]').click();
    await vi.waitFor(() => expect(onSaved).toHaveBeenCalledWith(saved));
    const [url, body] = vi.mocked(api.put).mock.calls[0];
    expect(url).toBe('/api/monitor/alert-levels');
    expect(body.readings.cpu_temp).toEqual({ on: true, warn: 70, crit: 80, minutes: 3 });
    expect(body.readings.memory).toEqual({ on: false, warn: 78, crit: 90, minutes: 5 });
    expect(body.readings.drive_temp).toEqual({ on: false, warn: null, crit: null, minutes: 5 });
    expect(body.drives).toEqual({ 'SER-A': { warn: 48, crit: 55 } });
    expect(host.querySelector('[data-mal-on="cpu_temp"]').checked).toBe(true);
  });

  it('says what is wrong instead of saving levels that cannot be kept', () => {
    const host = document.getElementById('host');
    levels.mountView(host, PAGE());
    const tryWith = (sel, value) => {
      levels.mountView(host, PAGE());
      set(host, sel, value);
      host.querySelector('[data-mal-act="save"]').click();
      return host.querySelector('.mal-error')?.textContent || '';
    };
    expect(tryWith('[data-mal-r="memory"][data-mal-k="warn"]', 95)).toContain(
      'Memory: the warning level must be under the critical one.'
    );
    expect(tryWith('[data-mal-r="cpu_temp"][data-mal-k="crit"]', 200)).toContain('from 30 to 110');
    expect(tryWith('[data-mal-r="cpu_load"][data-mal-k="minutes"]', 0)).toContain('1 to 120 minutes');
    expect(tryWith('[data-mal-d="SER-A"][data-mal-k="warn"]', 60)).toContain('sda: the warning level');
    levels.mountView(host, PAGE());
    set(host, '[data-mal-on="fan"]', true);
    host.querySelector('[data-mal-act="save"]').click();
    expect(host.querySelector('.mal-error').textContent).toContain('before turning it on');
    // what was typed stays, so it can be put right
    expect(host.querySelector('[data-mal-on="fan"]').checked).toBe(true);
    expect(levels.readForm(host, PAGE()).error).toBeTruthy();
    levels.mountView(host, PAGE());
    set(host, '[data-mal-r="fan"][data-mal-k="warn"]', 300);
    set(host, '[data-mal-r="fan"][data-mal-k="crit"]', 600);
    expect(levels.readForm(host, PAGE()).error).toContain('the warning speed must be over the critical one');
    expect(api.put).not.toHaveBeenCalled();
  });

  it('goes back to the defaults after asking, and closes', async () => {
    const host = document.getElementById('host');
    vi.mocked(api.put).mockResolvedValue(PAGE());
    const onClose = vi.fn();
    levels.mountView(host, PAGE({ memory: { on: true } }), { onClose });
    host.querySelector('.mal-head [data-mal-act="reset"]').click();
    expect(showConfirmToast).toHaveBeenCalled();
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/monitor/alert-levels', { reset: true }));
    await vi.waitFor(() => expect(host.querySelector('[data-mal-on="memory"]').checked).toBe(false));
    host.querySelector('[data-mal-act="close"]').click();
    expect(onClose).toHaveBeenCalled();
  });
});

describe('the level lines on the History charts', () => {
  it('marks only the readings that are on, with their words', () => {
    expect(levels.marksFor(PAGE(), 'cpu-temp')).toEqual([]);
    expect(levels.marksFor(null, 'cpu-temp')).toEqual([]);
    const on = PAGE({
      cpu_temp: { on: true },
      memory: { on: true },
      drive_temp: { on: true },
      fan: { on: true, warn: 400, crit: null },
    });
    expect(levels.marksFor(on, 'cpu-temp')).toEqual([
      { value: 75, level: 'warn', label: 'Warning 75 °C' },
      { value: 85, level: 'crit', label: 'Critical 85 °C' },
    ]);
    expect(levels.marksFor(on, 'cpu-mem').map((m) => m.label)).toEqual(['Memory warning 78 %', 'Memory critical 90 %']);
    // the drives' lowest levels: the first line a drive would cross
    expect(levels.marksFor(on, 'drive-temps').map((m) => m.value)).toEqual([50, 55]);
    expect(levels.marksFor(on, 'fans')).toEqual([{ value: 400, level: 'warn', label: 'Warning 400 RPM' }]);
    expect(levels.marksFor(on, 'network')).toEqual([]);
  });
});

describe('Monitor with alert levels', () => {
  const SUMMARY = (isAdmin) => ({
    capabilities: { is_admin: isAdmin, can_view_apps: false, can_view_connections: false, can_disconnect_smb: false },
    stats: { cpu: { util: 10, temp: 50 }, mem: { pct: 40 }, disks: [] },
  });
  const HISTORY = [
    { ts: 1700000000, cpu_util: 15, cpu_temp: 60, mem_pct: 45, disks: [] },
    { ts: 1700000060, cpu_util: 22, cpu_temp: 62, mem_pct: 49, disks: [] },
  ];
  let admin = true;
  let page = PAGE();

  beforeEach(() => {
    document.body.innerHTML = '';
    admin = true;
    page = PAGE();
    window.DockManager = { windows: {}, register: vi.fn(), restore: vi.fn(), minimize: vi.fn(), unregister: vi.fn() };
    vi.mocked(api.get).mockReset();
    vi.mocked(api.put).mockReset();
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url.startsWith('/api/monitor/summary')) return SUMMARY(admin);
      if (url.startsWith('/api/history')) return HISTORY;
      if (url === '/api/monitor/alert-levels') return page;
      return {};
    });
  });

  afterEach(async () => {
    const mod = await import('../components/monitor-app/monitor-app.js');
    mod.closeMonitorApp();
  });

  it('gives administrators an Alert levels button that opens the view over the tabs and closes it again', async () => {
    const mod = await import('../components/monitor-app/monitor-app.js');
    await mod.openMonitorApp({ tab: 'overview' });
    const win = document.getElementById(mod.WIN_ID);
    const btn = await vi.waitFor(() => {
      const b = win.querySelector('[data-mon-action="alert-levels"]');
      expect(b).not.toBeNull();
      return b;
    });
    btn.click();
    const host = win.querySelector('#mon-alerts-root');
    await vi.waitFor(() => expect(host.hidden).toBe(false));
    expect(win.querySelector('#mon-panel-root').hidden).toBe(true);
    expect(host.querySelector('[data-mal-row="cpu_temp"]')).not.toBeNull();
    expect(win.querySelector('[data-mon-action="alert-levels"]').getAttribute('aria-pressed')).toBe('true');
    host.querySelector('[data-mal-act="close"]').click();
    expect(host.hidden).toBe(true);
    expect(win.querySelector('#mon-panel-root').hidden).toBe(false);
    // a tab closes it too
    win.querySelector('[data-mon-action="alert-levels"]').click();
    await vi.waitFor(() => expect(host.hidden).toBe(false));
    win.querySelector('[data-mon-tab="processes"]').click();
    await vi.waitFor(() => expect(host.hidden).toBe(true));
  });

  it('shows no button to people who are not administrators', async () => {
    admin = false;
    const mod = await import('../components/monitor-app/monitor-app.js');
    await mod.openMonitorApp({ tab: 'overview' });
    const win = document.getElementById(mod.WIN_ID);
    await vi.waitFor(() => expect(win.querySelector('[data-mon-action="refresh-all"]')).not.toBeNull());
    expect(win.querySelector('[data-mon-action="alert-levels"]')).toBeNull();
  });

  it('draws a dashed line for each level that is on in History, and none while every reading is off', async () => {
    const mod = await import('../components/monitor-app/monitor-app.js');
    await mod.openMonitorApp({ tab: 'history' });
    const win = document.getElementById(mod.WIN_ID);
    await vi.waitFor(() => expect(win.querySelector('[data-mon-chart="cpu-temp"]')).not.toBeNull());
    expect(win.querySelectorAll('.mon-chart-mark')).toHaveLength(0);
    mod.closeMonitorApp();

    page = PAGE({ cpu_temp: { on: true } });
    await mod.openMonitorApp({ tab: 'history' });
    const again = document.getElementById(mod.WIN_ID);
    await vi.waitFor(() =>
      expect(again.querySelectorAll('[data-mon-chart="cpu-temp"] .mon-chart-mark')).toHaveLength(2)
    );
    const chart = again.querySelector('[data-mon-chart="cpu-temp"]');
    expect([...chart.querySelectorAll('.mon-chart-mark-label')].map((e) => e.textContent)).toEqual([
      'Critical 85 °C',
      'Warning 75 °C',
    ]);
    expect(chart.getAttribute('aria-label')).toContain('Warning 75 °C');
    // the same words in the legend, which narrow windows show in their place
    expect([...chart.querySelectorAll('.mon-legend-mark')].map((e) => e.textContent.trim())).toEqual([
      'Warning 75 °C',
      'Critical 85 °C',
    ]);
    // the scale reaches the critical level even when the readings stay far under it
    expect(chart.querySelector('.mon-chart-axis').textContent).toBe('94°C');
    expect(again.querySelectorAll('[data-mon-chart="cpu-mem"] .mon-chart-mark')).toHaveLength(0);
  });

  it('renders active channels, sends test alert, and guards in-flight busy and closed host', async () => {
    document.body.innerHTML = '<div id="host"></div>';
    const host = document.getElementById('host');
    const data = { ...PAGE(), can_change: true, channels: ['Discord', 'ntfy'] };
    let resolvePut;
    vi.mocked(api.put).mockImplementation(
      () =>
        new Promise((r) => {
          resolvePut = r;
        })
    );
    vi.mocked(api.post).mockResolvedValue({ status: 'ok', tested_channels: { ntfy: true } });

    levels.mountView(host, data);
    expect(host.querySelector('.mal-channels')?.textContent).toContain('Discord');
    expect(host.querySelector('.mal-channels')?.textContent).toContain('ntfy');

    // Send test alert calls POST /api/notifications/test
    host.querySelector('[data-mal-act="test"]').click();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/notifications/test', {}));

    // In-flight busy guard prevents duplicate save requests; hiding host suppresses stale completion
    const saveBtn = host.querySelector('[data-mal-act="save"]');
    saveBtn.click();
    saveBtn.click();
    expect(api.put).toHaveBeenCalledTimes(1);
    host.hidden = true;
    resolvePut(data);
    await Promise.resolve();
    host.hidden = false;
    expect((await axe.run(host)).violations).toEqual([]);
  });
});
