// Drive Health redesign, its own Settings: "Never wake a sleeping drive to check" locked on, how
// often awake drives are read (said, not chosen), the automatic checks with "Skip drives that are
// asleep" locked, strictness, copy to a spare, alerts and the monthly report, the temperature
// limits per kind of drive, and a link to Power for drive sleep. Each part only for the rights
// the server checks; the drive page and Settings > Notifications no longer carry them.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), request: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn(), makeDraggable: vi.fn() }));
vi.mock('../components/drive-check.js', () => ({ mountDriveCheck: vi.fn(async () => false) }));

const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const S = await import('../components/drive-health-settings.js');
const dh = await import('../components/drive-health.js');

const flush = async (n = 6) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};
const NOW = 1765000000;
const NOTIFY = {
  enabled: true,
  notify_on_smart: true,
  drive_digest: false,
  hdd_temp_threshold: 48,
  smtp_password: '••••',
};
const SCHEDULE = {
  short_test_interval: 'weekly',
  short_test_day: 6,
  short_test_hour: 2,
  extended_test_interval: 'disabled',
};
const HEALTH = {
  drives: [{ dev: 'sda', verdict: 'ok', label_key: 'ok', label: 'Healthy', kind: 'hdd', temp: 35 }],
  checked_at: NOW,
  limits: { hdd: [48, 55], nvme: [70, 80] },
  intervals: { hdd: 45, nvme: 60, idle: 1800 },
};

describe('the words', () => {
  it('says how often awake drives are read', () => {
    expect(S.everyWords(45)).toBe('about every minute');
    expect(S.everyWords(1800)).toBe('every 30 min');
    expect(S.everyWords(0)).toBe('');
    expect(S.readingWords(HEALTH.intervals)).toBe(
      'Awake drives are read about every minute. A hard drive with nothing to do is read every 30 min, so it can fall asleep.'
    );
    expect(S.readingWords({ hdd: 300, nvme: 600, idle: 0 })).toBe('Awake drives are read every 5 min.');
    expect(S.readingWords(null)).toBe('');
  });

  it('shows the limits per kind, editable only for whoever may', () => {
    const shown = String(S.limitsHtml(HEALTH.limits, false));
    expect(shown).toContain('48 °C');
    expect(shown).toContain('80 °C');
    expect(shown).not.toContain('<input');
    const edit = String(S.limitsHtml(HEALTH.limits, true));
    expect(edit).toContain('data-dh-temp="hdd" data-dh-temp-i="0"');
    expect(edit).toContain('value="48"');
  });
});

describe('Drive Health Settings', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="desktop"></div>';
    vi.clearAllMocks();
    dh._test.reset();
  });
  afterEach(() => {
    dh._test.reset();
    delete globalThis.kibotoUser;
    delete window.openManagementSection;
  });

  function route() {
    api.request.mockResolvedValue({ ok: true, json: async () => ({ bays: [], nvme_slots: [] }) });
    api.get.mockImplementation(async (url) => {
      if (url.startsWith('/api/drives/health')) return HEALTH;
      if (url.startsWith('/api/storage/smart/schedule')) return SCHEDULE;
      if (url.startsWith('/api/notifications/config')) return { ...NOTIFY };
      if (url.startsWith('/api/drives/strictness')) return { mode: 'home' };
      if (url.startsWith('/api/drives/spare-copy/settings')) return { auto: false, may_change: true };
      if (url.startsWith('/api/disk_detail')) return { is_standby: false, metrics: {}, drive_health: HEALTH.drives[0] };
      if (url.startsWith('/api/disk/smart_tests')) return { active_test: null, history: [] };
      throw Object.assign(new Error('Not Found'), { status: 404 });
    });
    api.post.mockImplementation(async (_url, body) => ({ status: 'ok', config: body }));
  }
  const pane = () => document.getElementById('dh-detail');

  it('an administrator finds every household setting in one place, the never-wake promise locked on', async () => {
    route();
    await dh.openDriveHealth();
    await flush();
    document.querySelector('[data-dh-nav="settings"]').click();
    await flush();
    const p = pane();
    expect(p.dataset.view).toBe('settings');
    expect(document.querySelector('[data-dh-nav="settings"]').getAttribute('aria-current')).toBe('page');
    const lock = p.querySelector('#dh-set-read input[type="checkbox"]');
    expect(lock.checked).toBe(true);
    expect(lock.disabled).toBe(true);
    expect(p.querySelector('#dh-set-read').textContent).toContain('Never wake a sleeping drive to check');
    expect(p.querySelector('#dh-set-read').textContent).toContain(
      'A hard drive with nothing to do is read every 30 min'
    );
    const skip = p.querySelector('#dh-set-checks .dh-set-lock input');
    expect(skip.checked && skip.disabled).toBe(true);
    expect(p.querySelector('#dh-set-sched details').open).toBe(true);
    expect(p.querySelector('#dh-set-sched-line').textContent).not.toBe('');
    expect(p.querySelector('#dh-set-strict').hidden).toBe(false);
    expect(p.querySelector('#dh-set-spare h4').textContent).toBe('Copy to a spare');
    expect(p.querySelector('[data-dh-set="notify_on_smart"]').checked).toBe(true);
    expect(p.querySelector('[data-dh-set="drive_digest"]').checked).toBe(false);
    expect(p.querySelector('[data-dh-temp="hdd"]').value).toBe('48');
    window.openManagementSection = vi.fn();
    // drive sleep is set on Storage's page (it left Power)
    p.querySelector('[data-dh-set-sleep]').click();
    expect(window.openManagementSection).toHaveBeenCalledWith('settings/storage');
    p.querySelector('[data-dh-set-notif]').click();
    expect(window.openManagementSection).toHaveBeenLastCalledWith('mgmt-sec-notifications', 'mgmt-pane-notifications');
    // nothing here reads a drive
    expect(api.get.mock.calls.some(([u]) => u.includes('wake') || u.startsWith('/api/disk_detail'))).toBe(false);
  });

  it('saves an alert switch with the rest of the notification settings kept, and a warning level per kind', async () => {
    route();
    await dh.openDriveHealth(null, 'settings');
    await flush();
    const p = pane();
    expect(p.dataset.view).toBe('settings');
    const digest = p.querySelector('[data-dh-set="drive_digest"]');
    digest.checked = true;
    digest.dispatchEvent(new Event('change'));
    await flush();
    const [url, body] = api.post.mock.calls.at(-1);
    expect(url).toBe('/api/notifications/config');
    expect(body).toMatchObject({ enabled: true, notify_on_smart: true, drive_digest: true, smtp_password: '••••' });
    const warn = p.querySelector('[data-dh-temp="hdd"]');
    warn.value = '99';
    warn.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    // kept below "too hot", saved per kind on the server (no longer with the notification settings)
    expect(api.put).toHaveBeenLastCalledWith('/api/drives/temp-limits', { kind: 'hdd', warn: 54, hot: 55 });
    expect(p.querySelector('[data-dh-temp="hdd"]').value).toBe('54');
    // the drives are read again (never woken) so the bars use the new level
    expect(api.get.mock.calls.some(([u]) => u === '/api/drives/health?refresh=1')).toBe(true);
    // a refused save puts the switch back
    api.post.mockRejectedValueOnce(new Error('Forbidden'));
    const smart = p.querySelector('[data-dh-set="notify_on_smart"]');
    smart.checked = false;
    smart.dispatchEvent(new Event('change'));
    await flush();
    expect(smart.checked).toBe(true);
    expect(showToast).toHaveBeenLastCalledWith(expect.stringContaining('Forbidden'), 'error');
  });

  it('someone who may change only the notification settings sees those, not the storage ones', async () => {
    globalThis.kibotoUser = { scopes: ['storage:read', 'system:config'] };
    route();
    await dh.openDriveHealth(null, 'settings');
    await flush();
    const p = pane();
    expect(p.querySelector('#dh-set-checks')).toBeNull();
    expect(p.querySelector('#dh-set-strict')).toBeNull();
    expect(p.querySelector('[data-dh-set="notify_on_smart"]')).not.toBeNull();
  });

  it('a Viewer gets no Settings at all, also when asked for it', async () => {
    globalThis.kibotoUser = { scopes: ['storage:read', 'hardware:read'] };
    route();
    await dh.openDriveHealth(null, 'settings');
    await flush();
    expect(document.querySelector('[data-dh-nav="settings"]')).toBeNull();
    expect(pane().dataset.view).toBe('home');
  });

  it('a drive’s page keeps only the schedule line, with the way to Settings', async () => {
    route();
    await dh.openDriveHealth('sda');
    await flush();
    const p = pane();
    for (const gone of ['#dh-schedule-edit', '#dh-digest', '#dh-strict', '#dh-spare-auto'])
      expect(p.querySelector(gone), gone).toBeNull();
    expect(p.querySelector('#dh-schedule').textContent).not.toBe('');
    p.querySelector('.dh-schedule [data-dh-nav="settings"]').click();
    await flush();
    expect(p.dataset.view).toBe('settings');
  });

  it('the strictness changed in Settings judges the drives again without leaving Settings', async () => {
    route();
    api.put.mockResolvedValue({ mode: 'careful' });
    await dh.openDriveHealth(null, 'settings');
    await flush();
    const careful = pane().querySelector('input[name="dh-strict"][value="careful"]');
    careful.checked = true;
    careful.dispatchEvent(new Event('change'));
    await flush();
    expect(api.put).toHaveBeenCalledWith('/api/drives/strictness', { mode: 'careful' });
    expect(pane().dataset.view).toBe('settings');
  });
});

describe('Settings > Notifications', () => {
  it('leads to Drive Health’s Settings, which open from anywhere by name', async () => {
    const { readIndexHtml } = await import('./helpers/read-index-html.js');
    const page = readIndexHtml();
    expect(page).toContain('id="notif-open-drive-settings" data-action="open-drive-health-settings"');
    const { KibotoEventBus } = await import('../event-bus.js');
    const emit = vi.spyOn(KibotoEventBus, 'emit').mockImplementation(() => true);
    const { _actionsForTesting } = await import('../dom-actions.js');
    _actionsForTesting['open-drive-health-settings']();
    expect(emit).toHaveBeenCalledWith('modal:smart:open', { view: 'settings' });
    emit.mockRestore();
  });
});
