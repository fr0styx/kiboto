/** notifui-1: repeats of one thing are one card with a count, and every place that counts agrees; Mark
 *  read reads the whole card on every device; the panel closes by its ×, a press beside it, Esc and the
 *  bell, and the bell has the focus back. Time is frozen. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const answers = {};
vi.mock('../api.js', async (orig) => {
  const api = {
    get: vi.fn(async (path) => {
      if (path in answers) return answers[path];
      throw new Error('not here');
    }),
    put: vi.fn(async () => ({})),
    post: vi.fn(async () => ({ changed: 1 })),
  };
  return { ...(await orig()), api, default: api };
});
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn() }));

const { api } = await import('../api.js');
const { state } = await import('../state.js');
const { KibotoEventBus } = await import('../event-bus.js');
const bell = await import('../components/dock/notifications.js');
const center = await import('../components/notif-center/center.js');
const { generatePreviewForWindow } = await import('../components/dock/dock-hover-preview.js');
const { eventView } = await import('../event-view.js');
const { alertsTile } = await import('../components/management/settings-home.js');
const { updatePhoneAlertsBadge } = await import('../components/phone-shell.js');
const { initWindowKeyboardShortcuts } = await import('../components/dock/shortcuts.js');

const NOW = new Date(2026, 11, 28, 20, 0).getTime() / 1000;
const PREFS = '/api/auth/me/preferences';
const [HOT, JELLY, IMMICH, SDA, SDB] = ['a', 'b', 'c', 'd', 'e'].map((c) => c.repeat(16));
let nextId = 1;
const entry = (group, ago, more = {}) => ({
  id: nextId++,
  ts: NOW - ago,
  level: 'warning',
  title: 'Something',
  message: '',
  group,
  ...more,
});
/** How an old box wrote one hot processor: the event, and its alert a second later. */
const hotPair = (ago, temp) => [
  entry(HOT, ago, {
    level: 'error',
    kind: 'cpu_hot.crit',
    link: 'hardware',
    title: 'CPU Thermal Critical',
    details: { title_key: 'alert.cpu_hot.crit.title', msg_key: 'alert.cpu_hot.crit.msg', params: { temp } },
  }),
  entry(HOT, ago - 1, {
    level: 'critical',
    kind: 'cpu_hot.crit',
    link: 'hardware',
    title: 'Kiboto Alert: CPU Thermal Critical',
    details: { title_key: 'alert.cpu_hot.crit.title', msg_key: 'alert.cpu_hot.crit.msg', params: { temp } },
  }),
];
const app = (group, name, ago) => entry(group, ago, { link: 'apps', title: `${name} keeps restarting` });
const drive = (group, dev, ago) => entry(group, ago, { link: 'drives', title: `Drive ${dev} is running hot` });

const w = /** @type {any} */ (globalThis);
const flush = () => new Promise((r) => setTimeout(r, 0));
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const cards = () =>
  [...document.querySelectorAll('.ncx-card')].map((c) => [
    c.querySelector('.ncx-card-title')?.firstChild?.textContent?.trim(),
    c.querySelector('.ncx-times')?.textContent || '',
  ]);

async function open(events, preferences = {}) {
  w.kibotoUser = { username: 'sam', role_id: 'superadmin', scopes: ['*'], preferences };
  state.latestStats = { events };
  document.body.innerHTML = `<button id="before">x</button><p id="page">page</p>
    <div id="os-dock"><button class="dock-notif-btn"><span id="dock-notif-badge"></span></button></div>
    <button id="phone-alerts-btn"><span id="phone-alerts-badge"></span></button>
    <div id="global-toast-container"><span id="note">note</span></div>
    <div role="dialog" aria-modal="true"><button id="ask">ok</button></div>
    <div id="notif-center-panel" style="display:none"><div id="notif-center-list"></div></div>`;
  bell.followReader(w.kibotoUser);
  w.toggleNotificationCenter();
  await vi.waitFor(() => expect($('#notif-center-list').childElementCount).toBeGreaterThan(0));
  await flush();
}
const press = (el) => el.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }));
const isOpen = () => $('#notif-center-panel').style.display === 'flex';

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW * 1000);
  vi.clearAllMocks();
  localStorage.clear();
  nextId = 1;
  bell.closeNotificationCenter?.();
  bell.resetCheckedEventsState();
  for (const k of Object.keys(answers)) delete answers[k];
  document.body.className = '';
});
afterEach(() => {
  vi.useRealTimers();
  delete w.kibotoUser;
});

describe('repeats of one thing', () => {
  const night = () => [
    ...hotPair(600, 84),
    ...hotPair(4000, 88),
    ...hotPair(9000, 81),
    app(JELLY, 'Jellyfin', 700),
    app(JELLY, 'Jellyfin', 1700),
    app(IMMICH, 'Immich', 800),
    drive(SDA, 'sda', 900),
    drive(SDB, 'sdb', 900),
  ];

  it('are one card with how often; two apps and two drives stay two', async () => {
    await open(night());
    expect(cards()).toEqual([
      ['The processor got hot', '3 times today'], // six entries, written in pairs
      ['Jellyfin keeps restarting', '2 times today'],
      ['Immich keeps restarting', ''],
      ['Drive sda is running hot', ''],
      ['Drive sdb is running hot', ''],
    ]);
    const hot = $('.ncx-card');
    expect(hot.textContent).toContain('The highest was 88\u00a0°C.');
    expect(hot.textContent).toMatch(/The first time was at 0?5:30/);
    expect(hot.classList.contains('is-strong')).toBe(false); // amber: the box looks after itself
  });

  it('every place that counts says the same number', async () => {
    const said = {};
    const off = [
      KibotoEventBus.on('notif:unread', (n) => (said.title = n)),
      KibotoEventBus.on('notif:counts', (c) => updatePhoneAlertsBadge(c)),
    ];
    await open(night());
    expect($('.ncx-pill').textContent).toBe('Needs you: 5');
    expect($('#dock-notif-badge').textContent).toBe('5');
    expect($('.dock-notif-btn').getAttribute('aria-label')).toContain('5');
    expect($('#phone-alerts-badge').textContent).toBe('5');
    expect(said.title).toBe(5);
    expect(bell.unreadCount()).toBe(5);
    const preview = generatePreviewForWindow({
      id: 'notif',
      bellCards: bell.bellCards,
      eventView,
      formatTime: () => '',
    });
    expect(preview?.textContent).toContain('5 in all');
    expect(alertsTile(state.latestStats.events, NOW).big).toBe('5 alerts this week');
    for (const stop of off) if (typeof stop === 'function') stop();
  });

  it('a sign-in that needs a look counts on the bell as in the pill', async () => {
    await open([app(JELLY, 'Jellyfin', 700)]);
    const device = (key) => ({ key, device: 'Firefox on Linux', address: '192.0.2.7', ts: NOW - 60 });
    answers['/api/notifications/notifications/me/news'] = {
      items: [],
      signins: { new_devices: [device('s:1'), device('s:2')], wrong_passwords: null },
    };
    await bell.loadMyNews(true);
    expect($('#dock-notif-badge').textContent).toBe('3');
    await vi.waitFor(() => expect($('.ncx-pill').textContent).toBe('Needs you: 3'));
  });

  it('since when, where the first was not today, and the level where all had the same', () => {
    const held = (ago, max) => entry(HOT, ago, { kind: 'cpu_hot.crit', details: { params: { level: '80', max } } });
    const { times, sub } = center.repeatWords([held(100, '83'), held(3 * 86400, '88.5')], 'x', NOW * 1000);
    expect(times).toMatch(/^2 times since .*25/);
    expect(sub).toBe('80\u00a0°C or more, 88.5\u00a0°C at the most.');
    expect(center.repeatWords([held(100, '83')], 'as it is', NOW * 1000)).toEqual({ times: '', sub: 'as it is' });
    expect(center.timesOf([entry(JELLY, 5, { count: 4 }), entry(JELLY, 9)])).toBe(5);
  });

  it('Mark read reads the whole card, here and with the account; a newer report is a card again', async () => {
    const events = [...hotPair(600, 84), ...hotPair(4000, 88), app(JELLY, 'Jellyfin', 700)];
    await open(events);
    $(`[data-ncx-act="read"][data-key="${HOT}"]`).click();
    expect(cards()).toEqual([['Jellyfin keeps restarting', '']]);
    expect($('#dock-notif-badge').textContent).toBe('1');
    expect(api.put).toHaveBeenCalledWith(PREFS, { events_read: { [HOT]: NOW - 599 } });
    expect(events.slice(0, 4).every((e) => bell.isEventChecked(e))).toBe(true);
    state.latestStats = { events: [...hotPair(60, 90), ...events] };
    await bell.renderNotificationCenter();
    expect(cards()[0]).toEqual(['The processor got hot', '']); // the new one alone, not those read
  });

  it('what another device read is read here with the next look at the account', async () => {
    const events = [...hotPair(600, 84), app(JELLY, 'Jellyfin', 700), app(IMMICH, 'Immich', 5000)];
    await open(events, { events_read: { [JELLY]: NOW - 700 } });
    expect(cards().map((c) => c[0])).toEqual(['The processor got hot', 'Immich keeps restarting']);
    answers['/api/notifications/notifications/me/news'] = {
      items: [],
      events_seen: NOW - 5000,
      events_read: { [HOT]: NOW - 599 },
    };
    await bell.loadMyNews(true);
    await vi.waitFor(() => expect(cards()).toEqual([]));
    expect($('#dock-notif-badge').textContent).toBe('');
  });

  it('put off for a week the whole card is gone, and a newer report shows at once', async () => {
    const events = [drive(SDA, 'sda', 900), drive(SDA, 'sda', 1900)];
    await open(events);
    $('[data-ncx-act="week"]').click();
    await vi.waitFor(() => expect(cards()).toEqual([]));
    expect(vi.mocked(api.put).mock.calls[0][1].notif.snooze).toEqual({ [`${SDA}@${NOW - 900}`]: NOW + 7 * 86400 });
    state.latestStats = { events: [drive(SDA, 'sda', 60), ...events] };
    await bell.renderNotificationCenter();
    expect(cards()).toHaveLength(1);
  });

  it('entries the server did not group are never put together', () => {
    const [a, b] = [entry(undefined, 5, { title: 'One' }), entry(undefined, 6, { title: 'One' })];
    expect(bell.foldEvents([a, b])).toHaveLength(2);
  });

  it('read repeats are one row under Earlier', async () => {
    await open([app(JELLY, 'Jellyfin', 700), app(JELLY, 'Jellyfin', 1700)]);
    $('[data-ncx="read-all"]').click();
    $('[data-ncx-grp="apps"]').click();
    expect($('.ncx-count').textContent).toBe('1');
    expect(document.querySelectorAll('.ncx-grp-row')).toHaveLength(1);
    expect($('.ncx-grp-row').textContent).toContain('2 times today');
    $('[data-ncx-grp="apps"]').click();
  });
});

describe('closing the panel', () => {
  const one = () => [app(JELLY, 'Jellyfin', 700)];

  it('has its title, settings and × in the head, Mark all read on the Needs you line', async () => {
    await open(one());
    const head = $('.ncx-head');
    expect(head.querySelector('.ncx-h')?.textContent).toBe('Notifications');
    expect([...head.querySelectorAll('button')].map((b) => b.getAttribute('aria-label'))).toEqual([
      'Notification settings',
      'Close',
    ]);
    expect($('.ncx-shr').textContent).toContain('Mark all read');
    $('[data-ncx="read-all"]').click();
    expect($('[data-ncx="read-all"]')).toBeNull(); // nothing left to mark: no button that does nothing
  });

  it('× closes it and the bell has the focus', async () => {
    await open(one());
    $('[data-ncx="close"]').click();
    expect(isOpen()).toBe(false);
    expect(document.activeElement).toBe($('.dock-notif-btn'));
  });

  it('a press beside it closes it, and what was pressed still gets the press and the focus', async () => {
    await open(one());
    const pressed = vi.fn();
    $('#before').addEventListener('pointerdown', pressed);
    press($('#before'));
    $('#before').focus(); // as the browser does after the press
    expect(isOpen()).toBe(false);
    expect(pressed).toHaveBeenCalledTimes(1);
    expect(pressed.mock.calls[0][0].defaultPrevented).toBe(false);
    await flush();
    expect(document.activeElement).toBe($('#before'));
  });

  it('a press on the empty page leaves the focus on the bell', async () => {
    await open(one());
    press($('#page'));
    await flush();
    expect(isOpen()).toBe(false);
    expect(document.activeElement).toBe($('.dock-notif-btn'));
  });

  it('a press in the panel, on the bell, in a note or a question of its own leaves it open', async () => {
    await open(one());
    for (const sel of ['.ncx-card', '.dock-notif-btn', '#note', '#ask']) press($(sel));
    expect(isOpen()).toBe(true);
    w.toggleNotificationCenter(); // the bell's click
    expect(isOpen()).toBe(false);
    press($('#page')); // closed: nothing listens any more
    expect(isOpen()).toBe(false);
  });

  it('Esc closes it and gives the bell the focus', async () => {
    initWindowKeyboardShortcuts();
    await open(one());
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    expect(isOpen()).toBe(false);
    expect(document.activeElement).toBe($('.dock-notif-btn'));
  });

  it('a phone keeps its own way back: no ×, and a press elsewhere does not close the page', async () => {
    document.body.className = 'phone-shell';
    await open(one());
    expect($('[data-ncx="close"]')).toBeNull();
    press($('#page'));
    expect(isOpen()).toBe(true);
  });

  it('is drawn anew when the window crosses into the phone’s layout and back', async () => {
    await open(one());
    document.body.classList.add('phone-shell');
    await vi.waitFor(() => expect($('[data-ncx="close"]')).toBeNull());
    document.body.classList.remove('phone-shell');
    await vi.waitFor(() => expect($('[data-ncx="close"]')).not.toBeNull());
  });

  it('writes no place of its own: the stylesheet alone keeps it at the window’s edge', async () => {
    await open(one());
    for (const p of ['position', 'left', 'top', 'right', 'bottom', 'width', 'height'])
      expect($('#notif-center-panel').style.getPropertyValue(p), p).toBe('');
  });
});
