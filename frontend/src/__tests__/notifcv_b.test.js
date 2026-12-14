/** notifcv-b: the Notification Center's Settings, part 2: Files' own kinds and Backup's failures only,
 *  the hour of the daily summary, Find a setting, each device with the app (paused, waiting, a kid's
 *  phone an adult adds), Activity's link to the one sign-in e-mail switch, and the app's check-in.
 *  Time is frozen. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import fs from 'node:fs';
import { webcrypto } from 'node:crypto';

const answers = {};
vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(async (path) => {
      if (path in answers) return answers[path];
      throw new Error('not here');
    }),
    put: vi.fn(async () => ({})),
    post: vi.fn(async () => ({})),
    delete: vi.fn(async () => ({})),
  },
}));
const toast = vi.fn();
vi.mock('../toast.js', () => ({ showToast: (...a) => toast(...a), showDangerConfirm: vi.fn() }));
vi.mock('../components/management/admin-panes.js', () => ({ loadNotificationsPane: vi.fn() }));
vi.mock('../management-dom.js', async (orig) => ({ ...(await orig()), ensureManagementDom: vi.fn(async () => {}) }));

const { api } = await import('../api.js');
const settings = await import('../components/notif-center/settings.js');
const push = await import('../components/push-card.js');

const NOW = Date.UTC(2026, 11, 14, 11, 0);
const ADMIN = { username: 'sam', role_id: 'superadmin', scopes: ['*'], preferences: {} };
const MEMBER = { username: 'alex', role_id: 'share_user', scopes: ['shares:read'], preferences: {} };
const KID = { username: 'den', role_id: 'kid', scopes: ['shares:read'], preferences: {} };
const w = /** @type {any} */ (globalThis);
const lastNotif = () => vi.mocked(api.put).mock.calls.at(-1)?.[1]?.notif;

async function open(user, view = '') {
  w.kibotoUser = structuredClone(user);
  document.body.innerHTML = '';
  return settings.openNotifSettings(view);
}

function tick(win, sel) {
  return /** @type {HTMLInputElement} */ (win.querySelector(sel));
}

function change(el) {
  el.dispatchEvent(new Event('change', { bubbles: true }));
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
  vi.clearAllMocks();
  for (const k of Object.keys(answers)) delete answers[k];
});
afterEach(() => {
  vi.useRealTimers();
  delete w.kibotoUser;
});

describe('Files’ kinds and Backup', () => {
  it('Files has its two kinds under it, which Hide kinds folds away', async () => {
    const win = await open(MEMBER);
    const kinds = [...win.querySelectorAll('.ncs-kind')];
    expect(kinds.map((r) => r.textContent?.trim())).toEqual([
      'Someone shares a folder with me',
      'Files came in through my upload link',
    ]);
    const bell = tick(win, '[data-ncs-kind="files_shared"][data-ncs-way="bell"]');
    expect(!bell.disabled && bell.checked).toBe(true); // notifcv-c: a bell tick of its own
    const fold = /** @type {HTMLElement} */ (win.querySelector('[data-ncs="kinds"]'));
    expect(fold.textContent).toBe('Hide kinds');
    fold.click();
    expect(kinds.every((r) => /** @type {HTMLElement} */ (r).hidden)).toBe(true);
    expect(fold.textContent).toBe('Show kinds');
    expect(fold.getAttribute('aria-expanded')).toBe('false');
    fold.click();
    expect(kinds.some((r) => /** @type {HTMLElement} */ (r).hidden)).toBe(false);
  });

  it('a kind keeps its own ticks; ticking Files ticks its kinds too', async () => {
    const win = await open(MEMBER);
    const upload = tick(win, '[data-ncs-kind="files_upload"][data-ncs-way="phone"]');
    upload.checked = false;
    change(upload);
    await vi.waitFor(() =>
      expect(lastNotif()?.kinds?.files_upload).toEqual({ bell: true, phone: false, email: false })
    );
    expect(lastNotif().apps.files).toEqual({ bell: true, phone: true, email: false }); // the row stays
    const files = tick(win, '[data-ncs-app="files"][data-ncs-way="email"]:not([data-ncs-kind])');
    files.checked = true;
    change(files);
    expect(tick(win, '[data-ncs-kind="files_shared"][data-ncs-way="email"]').checked).toBe(true);
    await vi.waitFor(() => expect(lastNotif()?.kinds?.files_shared?.email).toBe(true));
    expect(lastNotif().apps.files.email).toBe(true);
    expect(settings.kindOf({ apps: {}, kinds: {} }, 'files_shared')).toEqual({ bell: true, phone: true, email: false });
  });

  it('a kind has its own bell tick: it starts as Files, saves alone, follows Files, and the bell obeys', async () => {
    const off = { ...MEMBER, preferences: { notif: { apps: { files: { bell: false, phone: true, email: false } } } } };
    const win = await open(off);
    const shared = tick(win, '[data-ncs-kind="files_shared"][data-ncs-way="bell"]');
    expect(shared.checked).toBe(false); // it starts with the Files row's tick
    shared.checked = true;
    change(shared);
    await vi.waitFor(() => expect(lastNotif()?.kinds?.files_shared?.bell).toBe(true));
    expect(lastNotif().apps.files.bell).toBe(false); // the row stays
    expect(lastNotif().kinds.files_upload.bell).toBe(false);
    const files = tick(win, '[data-ncs-app="files"][data-ncs-way="bell"]:not([data-ncs-kind])');
    files.checked = true;
    change(files);
    expect(tick(win, '[data-ncs-kind="files_upload"][data-ncs-way="bell"]').checked).toBe(true);
    await vi.waitFor(() => expect(lastNotif()?.kinds?.files_upload?.bell).toBe(true));
    expect(
      settings.kindOf({ apps: { files: { bell: true } }, kinds: { files_upload: { bell: false } } }, 'files_upload')
        .bell
    ).toBe(false);
    const bell = await import('../components/dock/notifications.js');
    const upload = { id: 7, level: 'warning', kind: 'files_received', link: 'files', title: 'Files received' };
    const choose = (kinds, files = true) => ({ apps: { files: { bell: files } }, kinds });
    expect(bell.subKindOf(upload)).toBe('files_upload');
    expect(bell.subKindOf({ details: { alert: 'files_shared' } })).toBe('files_shared');
    expect(bell.subKindOf({ kind: 'constructor' })).toBe('');
    expect(bell.hiddenFromBell(upload, choose({ files_upload: { bell: false } }))).toBe(true);
    expect(bell.hiddenFromBell(upload, choose({ files_shared: { bell: false } }))).toBe(false);
    expect(bell.hiddenFromBell(upload, choose({ files_upload: { bell: true } }, false))).toBe(false); // its own wins
    expect(bell.hiddenFromBell(upload, choose({}, false))).toBe(true); // else the Files row
    expect(bell.hiddenFromBell({ ...upload, kind: 'fm_copy' }, choose({ files_upload: { bell: false } }))).toBe(false);
  });

  it('Backup › Change switches between every backup and failures only', async () => {
    const win = await open(ADMIN);
    const row = () => /** @type {HTMLElement} */ (win.querySelector('[data-ncs="backup"]')).closest('tr');
    expect(row()?.textContent).toContain('Failed or finished');
    /** @type {HTMLElement} */ (win.querySelector('[data-ncs="backup"]')).click();
    await vi.waitFor(() => expect(lastNotif()?.backup).toBe('failed'));
    await vi.waitFor(() => expect(row()?.textContent).toContain('Failed only'));
    /** @type {HTMLElement} */ (win.querySelector('[data-ncs="backup"]')).click();
    await vi.waitFor(() => expect(lastNotif()?.backup).toBe('all'));
  });
});

describe('the daily summary’s hour', () => {
  it('picking an hour means one summary a day, at that hour, in this browser’s zone', async () => {
    const win = await open(MEMBER);
    const hour = /** @type {HTMLSelectElement} */ (win.querySelector('[data-ncs="summary-hour"]'));
    expect(hour.value).toBe('8');
    expect(hour.options[19].textContent).toBe('19:00');
    hour.value = '19';
    change(hour);
    await vi.waitFor(() => expect(lastNotif()).toMatchObject({ summary: 'daily', summary_hour: 19 }));
    expect(lastNotif().tz).toBe(Intl.DateTimeFormat().resolvedOptions().timeZone);
    expect(tick(win, '[data-ncs="summary"][value="daily"]').checked).toBe(true);
  });
});

describe('Find a setting', () => {
  it('shows only the rows and cards whose words hold what was typed, and keeps it after a redraw', async () => {
    const win = await open(MEMBER);
    const find = /** @type {HTMLInputElement} */ (win.querySelector('[data-ncs-find]'));
    expect(find.placeholder).toBe('Find a setting');
    find.value = 'upload';
    find.dispatchEvent(new Event('input', { bubbles: true }));
    const shown = [...win.querySelectorAll('#ncs-me tbody tr:not(.ncs-miss)')].map((r) => r.textContent?.trim());
    expect(shown).toEqual(['Files came in through my upload link']);
    expect(
      /** @type {HTMLElement} */ (win.querySelector('#ncs-me .ncs-g-mid > *')).classList.contains('ncs-miss')
    ).toBe(true);
    await settings.drawForMe(/** @type {HTMLElement} */ (win.querySelector('#ncs-me')));
    expect(win.querySelectorAll('#ncs-me tbody tr:not(.ncs-miss)')).toHaveLength(1);
    find.value = '';
    find.dispatchEvent(new Event('input', { bubbles: true }));
    expect(win.querySelectorAll('#ncs-me .ncs-miss')).toHaveLength(0);
  });
});

describe('the kids’ phones', () => {
  const KIDS = [
    {
      username: 'den',
      display_name: 'Den',
      devices: [
        { id: 'a1a1a1a1a1a1a1a1', ua: 'Mozilla/5.0 (iPhone) Version/18 Safari/605.1', created: 1, linked_by: '' },
        { id: 'b2b2b2b2b2b2b2b2', ua: 'Mozilla/5.0 (Linux; Android 15) Chrome/131', created: 1, linked_by: 'sam' },
      ],
    },
    { username: 'ana', display_name: 'Ana', devices: [] },
  ];

  it('an adult sees each kid’s phone, added or waiting, and adds one', async () => {
    answers['/api/push/kids'] = KIDS;
    const win = await open(MEMBER);
    const box = /** @type {HTMLElement} */ (win.querySelector('[data-ncs-kids]'));
    await vi.waitFor(() => expect(box.hidden).toBe(false));
    const rows = [...box.querySelectorAll('.ncs-kid')];
    expect(rows.map((r) => r.querySelector('b')?.textContent)).toEqual([
      'Den · Safari on iOS',
      'Den · Chrome on Android',
    ]);
    expect(rows[0].textContent).toContain('Waiting for an adult to add it');
    expect(rows[1].textContent).toContain('Added by sam: Calendar and shared folders');
    const add = /** @type {HTMLElement} */ (rows[0].querySelector('button'));
    expect(add.getAttribute('aria-label')).toBe('Add: Den · Safari on iOS');
    add.click();
    await vi.waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/api/push/kids/den/devices/a1a1a1a1a1a1a1a1', { linked: true })
    );
    /** @type {HTMLElement} */ (rows[1].querySelector('button')).click();
    await vi.waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/api/push/kids/den/devices/b2b2b2b2b2b2b2b2', { linked: false })
    );
  });

  it('a kid, and a household without kids’ phones, see no such part; a refusal is said', async () => {
    answers['/api/push/kids'] = KIDS;
    const kidWin = await open(KID);
    expect(/** @type {HTMLElement} */ (kidWin.querySelector('[data-ncs-kids]')).hidden).toBe(true);
    expect(api.get).not.toHaveBeenCalledWith('/api/push/kids');
    answers['/api/push/kids'] = [{ username: 'ana', devices: [] }];
    const box = document.createElement('div');
    box.innerHTML = '<div data-ncs-kids hidden></div>';
    w.kibotoUser = structuredClone(MEMBER);
    expect(await settings.drawKids(box)).toBe(false);
    vi.mocked(api.put).mockRejectedValueOnce(new Error('Only an adult in the household adds a kid’s phone.'));
    const btn = document.createElement('button');
    btn.dataset.ncsKid = 'den';
    btn.dataset.ncsDev = 'a1a1a1a1a1a1a1a1';
    await settings.linkKid(btn, box);
    expect(toast).toHaveBeenCalledWith('Only an adult in the household adds a kid’s phone.', 'error');
  });
});

describe('each device with the app', () => {
  it('says what it gets', () => {
    expect(push.deviceState({ paused: false })).toBe('Gets pushes');
    expect(push.deviceState({ paused: true, waiting: 3 })).toBe('Paused');
    expect(push.deviceState({ waiting: 2 })).toBe('Gets pushes · Waiting for the app: 2');
    expect(push.deviceState({}, true)).toBe('Waiting for an adult to add it');
    expect(push.deviceState({ linked_by: 'sam' }, true)).toBe('Added by sam: Calendar and shared folders');
  });

  it('a switch pauses it and lets it get pushes again', async () => {
    w.kibotoUser = structuredClone(MEMBER);
    vi.mocked(api.get).mockResolvedValueOnce([
      {
        id: 'c3c3c3c3c3c3c3c3',
        ua: 'Mozilla/5.0 (iPhone) Safari/605.1',
        created: 1764460800,
        paused: false,
        waiting: 0,
      },
    ]);
    const host = document.createElement('div');
    document.body.append(host);
    await push.renderPushDevices(host, null);
    const sw = /** @type {HTMLElement} */ (host.querySelector('.push-pause'));
    expect(sw.getAttribute('aria-checked')).toBe('true');
    expect(sw.getAttribute('aria-label')).toBe('Gets pushes: Safari on iOS');
    expect(host.querySelector('.push-device-state')?.classList.contains('is-on')).toBe(true);
    sw.click();
    await vi.waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/api/push/devices/c3c3c3c3c3c3c3c3', { paused: true })
    );
    vi.mocked(api.put).mockRejectedValueOnce(new Error('That device was not found among yours.'));
    sw.click();
    await vi.waitFor(() => expect(toast).toHaveBeenCalledWith('That device was not found among yours.', 'error'));
  });
});

describe('Activity’s e-mail about a new device', () => {
  it('is a way to the Sign-ins tick in the Notification Center', async () => {
    const activity = await import('../components/activity-settings.js');
    const win = await activity.openNotifForMe();
    expect(win.id).toBe('notif-settings-window');
    expect(win.dataset.view).toBe('me');
  });
});

describe('the app checks in', () => {
  function worker({ endpoint = 'https://push.example/x', messages = [], ok = true } = {}) {
    const src = fs.readFileSync('frontend/public/sw.js', 'utf8');
    const shown = [];
    const posted = [];
    const self = {
      addEventListener() {},
      location: { origin: 'http://x' },
      crypto: webcrypto,
      caches: { open: async () => ({ match: async () => ({ text: async () => 'page-key' }) }) },
      registration: {
        pushManager: { getSubscription: async () => (endpoint ? { endpoint } : null) },
        showNotification: async (title, opts) => shown.push([title, opts.tag, opts.data.url]),
      },
    };
    const fetchImpl = async (url, init) => {
      posted.push([url, JSON.parse(init.body), init.headers['X-Kiboto-Page']]);
      return { ok, json: async () => ({ messages }) };
    };
    const api = new Function('self', 'fetch', 'caches', `${src}; return { checkIn, deviceId };`)(
      self,
      fetchImpl,
      self.caches
    );
    return { ...api, shown, posted };
  }

  it('asks for what waits for this device and shows it, at most once a minute unless a push came', async () => {
    const msg = { id: 'm1', title: 'Backup failed', body: 'x', url: '/#/backup' };
    const sw = worker({ messages: [msg] });
    const id = await sw.deviceId('https://push.example/x');
    expect(id).toMatch(/^[0-9a-f]{16}$/);
    expect(await sw.checkIn(false, 1_000_000)).toBe(1);
    expect(sw.posted).toEqual([['/api/push/check-in', { device: id }, 'page-key']]);
    expect(sw.shown).toEqual([['Backup failed', 'm1', '/#/backup']]);
    expect(await sw.checkIn(false, 1_030_000)).toBe(0); // half a minute later: not again
    expect(await sw.checkIn(true, 1_030_000)).toBe(1); // after a push: at once
  });

  it('does nothing without notifications on this device, or when the NAS refuses', async () => {
    expect(await worker({ endpoint: '' }).checkIn(true)).toBe(0);
    const refused = worker({ ok: false });
    expect(await refused.checkIn(true)).toBe(0);
    expect(refused.shown).toEqual([]);
  });
});
