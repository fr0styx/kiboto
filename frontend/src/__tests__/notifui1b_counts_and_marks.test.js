/** notifui-1b: the bell counts the person's own sign-ins from the start and lets go of what was dealt with
 *  on another device; an answer for the person before is dropped; a read mark that was not saved is sent
 *  again. Time is frozen. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const NEWS = '/api/notifications/notifications/me/news';
const PREFS = '/api/auth/me/preferences';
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
const i18n = await import('../i18n.js');

const NOW = new Date(2026, 11, 28, 20, 0).getTime() / 1000;
const JELLY = 'b'.repeat(16);
const IMMICH = 'c'.repeat(16);
const app = (group, ago) => ({ id: group + ago, ts: NOW - ago, level: 'warning', title: `App ${group[0]}`, group });
const device = (key) => ({ key, device: 'Firefox on Linux', address: '192.0.2.7', ts: NOW - 60, session: 'x' });
const news = (more = {}) => ({ items: [], events_seen: 0, events_read: {}, ...more });

const w = /** @type {any} */ (globalThis);
const flush = () => new Promise((r) => setTimeout(r, 0));
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const badge = () => $('#dock-notif-badge').textContent;
const saves = () => vi.mocked(api.put).mock.calls.filter((c) => c[0] === PREFS);

async function signIn(username, events = [], preferences = {}) {
  w.kibotoUser = { username, role_id: 'superadmin', scopes: ['*'], preferences };
  state.latestStats = { events };
  document.body.innerHTML = `<div id="os-dock"><button class="dock-notif-btn"><span id="dock-notif-badge"></span></button></div>
    <div id="notif-center-panel" style="display:none"><div id="notif-center-list"></div></div>`;
  bell.followReader(w.kibotoUser);
  await flush();
}
async function openPanel() {
  w.toggleNotificationCenter();
  await vi.waitFor(() => expect($('#notif-center-list').childElementCount).toBeGreaterThan(0));
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW * 1000);
  vi.clearAllMocks();
  localStorage.clear();
  bell.closeNotificationCenter();
  bell.resetCheckedEventsState();
  for (const k of Object.keys(answers)) delete answers[k];
  vi.spyOn(console, 'warn').mockImplementation(() => {});
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  delete w.kibotoUser;
});

describe('the person’s own sign-ins', () => {
  it('count before the panel was ever opened, and the panel shows the same number with no request more', async () => {
    answers[NEWS] = news({
      signins: { new_devices: [device('s:1')], wrong_passwords: { key: 'w:4', count: 5, ts: NOW } },
    });
    let icon;
    const off = KibotoEventBus.on('notif:unread', (n) => (icon = n));
    await signIn('sam', [app(JELLY, 700)]);
    expect([badge(), icon, bell.unreadCount()]).toEqual(['3', 3, 3]);
    await openPanel();
    expect($('.ncx-pill').textContent).toBe('Needs you: 3');
    expect(document.querySelectorAll('.ncx-card')).toHaveLength(3);
    expect(vi.mocked(api.get).mock.calls.every((c) => c[0] === NEWS)).toBe(true);
    if (typeof off === 'function') off();
  });

  it('dealt with on another device, it goes here with the next look, the panel open or not', async () => {
    answers[NEWS] = news({ signins: { new_devices: [device('s:1'), device('s:2')] } });
    await signIn('sam');
    expect(badge()).toBe('2');
    answers[NEWS] = news({ signins: { new_devices: [device('s:2')] } });
    await bell.loadMyNews(true);
    expect(badge()).toBe('1');
    await openPanel();
    answers[NEWS] = news({ signins: { new_devices: [] } });
    await bell.loadMyNews(true);
    await vi.waitFor(() => expect(document.querySelectorAll('.ncx-card')).toHaveLength(0));
    expect(badge()).toBe('');
  });

  it('This was me takes it out of the panel and the number at once', async () => {
    answers[NEWS] = news({ signins: { new_devices: [device('s:1')] } });
    await signIn('sam');
    await openPanel();
    $('[data-ncx-act="ok"]').click();
    await vi.waitFor(() => expect(document.querySelectorAll('.ncx-card')).toHaveLength(0));
    expect(badge()).toBe('');
    expect(saves()[0][1].activity.ok).toEqual(['s:1']);
  });
});

it('an answer for the person who was signed in before is dropped', async () => {
  let done;
  vi.mocked(api.get).mockImplementationOnce(() => new Promise((r) => (done = r)));
  await signIn('ann', [app(JELLY, 700)]);
  answers[NEWS] = news();
  await signIn('bob', [app(JELLY, 700)]);
  expect(badge()).toBe('1');
  done(news({ events_seen: NOW, signins: { new_devices: [device('s:1')] } }));
  await flush();
  expect(badge()).toBe('1');
});

describe('a read mark that could not be saved', () => {
  it('goes with the next one, and is not sent again once it was saved', async () => {
    const events = [app(JELLY, 700), app(IMMICH, 800)];
    await signIn('sam', events);
    vi.mocked(api.put).mockRejectedValueOnce(new Error('offline'));
    bell.markRead([events[0]]);
    await flush();
    bell.markRead([events[1]]);
    await flush();
    expect(saves()[1][1]).toEqual({ events_read: { [JELLY]: NOW - 700, [IMMICH]: NOW - 800 } });
    bell.markRead([app(IMMICH, 5)]);
    await flush();
    expect(saves()[2][1]).toEqual({ events_read: { [IMMICH]: NOW - 5 } });
  });

  it('goes by itself with the next look at the news: a card, Mark all read and the own news', async () => {
    const mine = { id: 'me-1', ts: NOW - 5, title: 'Files received', message: 'x', group: 'd'.repeat(16) };
    answers[NEWS] = news({ items: [mine] });
    await signIn('sam', [app(JELLY, 700)]);
    vi.mocked(api.put).mockRejectedValueOnce(new Error('offline'));
    vi.mocked(api.post).mockRejectedValueOnce(new Error('offline'));
    bell.markAllRead();
    await flush();
    answers[NEWS] = news({ items: [{ ...mine, id: 'me-2', ts: NOW + 9, group: 'e'.repeat(16) }, mine] });
    await bell.loadMyNews(true);
    expect(bell.unreadCount()).toBe(1); // what came since is not read with it
    await flush();
    expect(saves().map((c) => c[1])).toEqual([{ events_seen: NOW - 5 }, { events_seen: NOW - 5 }]);
    expect(vi.mocked(api.post).mock.calls.map((c) => c[1])).toEqual([{ all: true }, { ids: ['me-1'] }]);
    await bell.loadMyNews(true);
    expect(saves()).toHaveLength(2);
  });

  it('is never sent for the next person', async () => {
    await signIn('ann', [app(JELLY, 700)]);
    vi.mocked(api.put).mockRejectedValueOnce(new Error('offline'));
    bell.markRead([app(JELLY, 700)]);
    await flush();
    answers[NEWS] = news();
    await signIn('bob', [app(JELLY, 700)]);
    expect(saves()).toHaveLength(1);
  });
});

describe('the words of a card', () => {
  const heat = (ago, max, more = {}) => ({
    ...app('d'.repeat(16), ago),
    kind: 'cpu_hot.crit',
    details: { params: { level: '80', max } },
    ...more,
  });
  const two = [heat(100, '83'), heat(900, '88')];

  it('heat reported more than once keeps the advice after its numbers', () => {
    const said = 'It was at 80 °C or more for a minute; the highest was 88.5 °C. Check the fans and the airflow.';
    expect(center.repeatWords(two, said, NOW * 1000).sub).toMatch(
      /^80\u00a0°C or more, 88\u00a0°C at the most\. Check the fans and the airflow\. The first time was at /
    );
    // the drive's, and a message with nothing to advise
    const drive = 'Drive sdb reached 47°C. Check that the fans run and the vents are free.';
    expect(center.repeatWords(two, drive, NOW * 1000).sub).toContain('most. Check that the fans run');
    expect(center.repeatWords(two, 'It is at 72.5 °C.', NOW * 1000).sub).toMatch(/at the most\. The first time/);
  });

  it('Chinese has no space between two sentences', async () => {
    const zh = '已持续一分钟达到 80 °C 或更高，最高 88 °C。请检查风扇和通风。';
    await i18n.setLanguage('zh');
    const { sub } = center.repeatWords(two, zh, NOW * 1000);
    await i18n.setLanguage('en');
    expect(sub).toContain('。请检查风扇和通风。');
    expect(sub).not.toMatch(/。\s/);
  });

  it('a last report from another day says which, in the card and under Earlier', async () => {
    const [old, read] = [app(JELLY, 86400 + 600), app(IMMICH, 2 * 86400)];
    await signIn('sam', [old, read]);
    bell.markRead([read]);
    await openPanel();
    expect($('.ncx-card .ncx-mono').textContent).toMatch(/Dec 27.*7:50/);
    $('[data-ncx-grp]').click();
    expect($('.ncx-grp-row .ncx-mono').textContent).toMatch(/Dec 26.*8:00/);
    expect(center.whenOf(NOW - 600, NOW * 1000)).toMatch(/^0?7:50/);
  });
});

it('the bell keeps its number in its spoken name when the page is translated again', async () => {
  await signIn('sam', [app(JELLY, 700)]);
  const btn = $('.dock-notif-btn');
  btn.setAttribute('data-i18n-aria-label', 'dock.notifications');
  bell.updateNotificationBadge();
  i18n.applyTranslations(document.body);
  expect(btn.getAttribute('aria-label')).toBe('Notifications, 1 unread');
});

describe('Mark read by the keyboard', () => {
  it('goes to the next card, then to the panel: never to a button a second Enter would press', async () => {
    await signIn('sam', [app(JELLY, 100), app(IMMICH, 200)]);
    await openPanel();
    const press = async () => {
      const btn = $('.ncx-card [data-ncx-act="read"]');
      btn.focus();
      btn.click();
      await flush();
    };
    await press();
    expect(document.activeElement).toBe($(`li[data-key="${IMMICH}"]`));
    bell.renderNotificationCenter(); // the next numbers of the page do not take it away
    await flush();
    expect(document.activeElement).toBe($(`li[data-key="${IMMICH}"]`));
    await press();
    expect(document.activeElement).toBe($('#notif-center-panel'));
  });
});
