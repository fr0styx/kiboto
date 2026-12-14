/** notifcv-d: the person's own news in the bell (a folder shared with them, files through their upload
 *  link): read from their account, counted in the badge with the household's entries, shown as one line
 *  under Files, by the kind's own bell tick, and read on every device. Time is frozen. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const answers = {};
vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(async (path) => {
      if (path in answers) return answers[path];
      throw new Error('not here');
    }),
    put: vi.fn(async () => ({})),
    post: vi.fn(async () => ({ changed: 1 })),
  },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn() }));
vi.mock('../components/push-card.js', () => ({ renderPushCard: vi.fn() }));

const { api } = await import('../api.js');
const { state } = await import('../state.js');
const bell = await import('../components/dock/notifications.js');
const center = await import('../components/notif-center/center.js');

const NOW = Date.UTC(2026, 11, 14, 9, 0) / 1000;
const NEWS = '/api/notifications/notifications/me/news';
const READ = '/api/notifications/notifications/me/news/read';
const SHARED = {
  id: 'me-aa01',
  ts: NOW - 600,
  level: 'info',
  link: 'files',
  title: 'A folder was shared with you',
  message: 'Sam shared “House projects” with you.',
  read: false,
  details: {
    alert: 'files_shared',
    title_key: 'alert.folder_shared.title',
    msg_key: 'alert.folder_shared.msg',
    params: { by: 'Sam', folder: 'House projects' },
  },
};
const UPLOAD = {
  id: 'me-bb02',
  ts: NOW - 7200,
  level: 'info',
  link: 'files',
  title: 'Files received',
  message: 'A file (2,048 bytes) arrived in Scans through your send-me-files link.',
  read: true,
  details: { alert: 'files_upload' },
};
const DRIVE = { id: 2, ts: NOW - 1200, level: 'warning', title: 'Drive sdb runs warm', link: 'drives' };
const ALEX = { username: 'alex', role_id: 'share_user', scopes: ['shares:read'], preferences: {} };
const w = /** @type {any} */ (globalThis);
const flush = () => new Promise((r) => setTimeout(r, 0));

async function signedIn(items, user = ALEX, events = [DRIVE]) {
  answers[NEWS] = { items: structuredClone(items) };
  w.kibotoUser = structuredClone(user);
  state.latestStats = events ? { events } : {};
  document.body.innerHTML =
    '<span id="dock-notif-badge"></span><div id="notif-center-panel" style="display:flex"><div id="notif-center-list"></div></div>';
  bell.followReader(w.kibotoUser);
  await flush();
  await flush();
  return /** @type {HTMLElement} */ (document.getElementById('notif-center-panel'));
}

const badge = () => /** @type {HTMLElement} */ (document.getElementById('dock-notif-badge')).textContent;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW * 1000);
  vi.clearAllMocks();
  localStorage.clear();
  bell.resetCheckedEventsState();
  for (const k of Object.keys(answers)) delete answers[k];
  document.body.className = '';
});
afterEach(() => {
  vi.useRealTimers();
  delete w.kibotoUser;
});

describe('my own news in the bell', () => {
  it('is read from my account and counted in the badge with the household’s entries', async () => {
    await signedIn([SHARED, UPLOAD]);
    expect(api.get).toHaveBeenCalledWith(NEWS);
    expect(bell.bellEvents().map((e) => e.id)).toEqual(['me-aa01', 2, 'me-bb02']);
    expect(badge()).toBe('2'); // the drive warning and the unread share; the upload was read elsewhere
  });

  it('a kid without the household’s entries still gets a badge for their own news', async () => {
    await signedIn([SHARED], { ...ALEX, username: 'den', role_id: 'kid' }, null);
    expect(badge()).toBe('1');
  });

  it('shows as one line under Files, the sentence itself, with Open Files and Mark read', async () => {
    const panel = await signedIn([SHARED, UPLOAD]);
    await bell.renderNotificationCenter();
    const card = [...panel.querySelectorAll('.ncx-card')].find((c) => c.textContent.includes('House projects'));
    expect(card?.querySelector('.ncx-card-title')?.textContent).toBe('Sam shared “House projects” with you');
    expect(card?.querySelector('.ncx-card-sub b')?.textContent).toBe('Files');
    expect([...(card?.querySelectorAll('.ncx-btn') || [])].map((b) => b.textContent)).toEqual([
      'Open Files',
      'Mark read',
    ]);
    const files = panel.querySelector('[data-ncx-grp="files"]');
    expect(files?.textContent).toContain('A file (2,048 bytes) arrived in Scans through your send-me-files link');
  });

  it('Mark read marks it read on every device of mine', async () => {
    const panel = await signedIn([SHARED]);
    await bell.renderNotificationCenter();
    /** @type {HTMLElement} */ (panel.querySelector('.ncx-card [data-ncx-act="read"][data-key^="me-aa01"]')).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith(READ, { ids: ['me-aa01'] });
    expect(badge()).toBe('1');
    bell.markEventChecked(bell.bellEvents()[0]); // marked again: nothing more is sent
    expect(vi.mocked(api.post).mock.calls.filter((c) => c[0] === READ)).toHaveLength(1);
  });

  it('Mark all read covers both lists', async () => {
    await signedIn([SHARED]);
    expect(bell.markAllRead()).toBe(NOW - 600);
    expect(api.post).toHaveBeenCalledWith(READ, { all: true });
    expect(api.put).toHaveBeenCalledWith('/api/auth/me/preferences', { events_seen: NOW - 600 });
    bell.updateNotificationBadge();
    expect(/** @type {HTMLElement} */ (document.getElementById('dock-notif-badge')).style.display).toBe('none');
  });

  it('follows the kind’s own bell tick', async () => {
    await signedIn([SHARED], {
      ...ALEX,
      preferences: { notif: { kinds: { files_shared: { bell: false, phone: true, email: false } } } },
    });
    expect(badge()).toBe('1'); // only the drive warning
    expect(
      center.needsCards(
        bell.bellEvents().filter((e) => !bell.hiddenFromBell(e)),
        bell.centerContext
      )
    ).toHaveLength(1);
  });

  it('another person on this browser starts without the last one’s news', async () => {
    await signedIn([SHARED]);
    delete answers[NEWS]; // their own list cannot be read yet
    bell.followReader({ username: 'sam', preferences: {} });
    await flush();
    expect(bell.bellEvents().map((e) => e.id)).toEqual([2]);
  });

  it('is read again at most once a minute, and never on the front screen', async () => {
    await signedIn([SHARED]);
    vi.mocked(api.get).mockClear();
    bell.loadMyNews();
    expect(api.get).not.toHaveBeenCalled();
    vi.setSystemTime((NOW + 61) * 1000);
    await bell.loadMyNews();
    expect(api.get).toHaveBeenCalledTimes(1);
    state.isLcdDirect = true;
    await bell.loadMyNews(true);
    state.isLcdDirect = false;
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it('a household entry keeps its own words', () => {
    expect(center.wordsOf(DRIVE, { title: 'T', message: 'M' })).toEqual(['T', 'M']);
    expect(center.wordsOf({ mine: true }, { title: 'T', message: '' })).toEqual(['T', '']);
  });
});

describe('an invitation to an event in the bell (caldav4)', () => {
  const INVITE = {
    id: 'me-cc03',
    ts: NOW - 60,
    level: 'info',
    link: 'calendar',
    title: 'Sam invited you: Football training',
    message: 'Mon 7 Dec, 18:00',
    mine: true,
    details: {
      alert: 'calendar_invite',
      title_key: 'alert.cal_invite',
      params: { name: 'Sam', title: 'Football training' },
    },
  };

  it('sits under Calendar, keeps its two lines and leads to Calendar', async () => {
    const { eventPlace } = await import('../event-view.js');
    expect(bell.appOfEvent(INVITE)).toBe('calendar');
    expect(center.wordsOf(INVITE, { title: INVITE.title, message: INVITE.message })).toEqual([
      INVITE.title,
      INVITE.message,
    ]);
    expect(eventPlace(INVITE).route).toBe('calendar');
  });

  it('the e-mails it sent read as one Activity line', async () => {
    const { signinSentence } = await import('../components/history-signins.js');
    const row = { event_type: 'calendar.invite_mail', actor_username: 'sam', details: { count: 2 } };
    expect(signinSentence(row)).toBe('sam sent calendar invitations by e-mail');
  });
});
