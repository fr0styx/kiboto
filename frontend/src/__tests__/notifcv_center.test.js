/** notifcv-a: the Notification Center's panel (Needs you, Earlier by app, quiet hours, the phone's
 *  two parts and swipe) and its own Settings (For me, Household). Time is frozen. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const answers = {};
vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(async (path) => {
      if (path in answers) return answers[path];
      throw new Error('not here');
    }),
    put: vi.fn(async () => ({})),
    post: vi.fn(async () => ({ sent: { phone: true, ntfy: false, email: true } })),
  },
}));
const toast = vi.fn();
vi.mock('../toast.js', () => ({ showToast: (...a) => toast(...a), showDangerConfirm: vi.fn() }));
vi.mock('../components/push-card.js', () => ({ renderPushCard: vi.fn() }));
const loadNotificationsPane = vi.fn(() => true);
vi.mock('../components/management/admin-panes.js', () => ({ loadNotificationsPane }));
vi.mock('../management-dom.js', async (orig) => ({ ...(await orig()), ensureManagementDom: vi.fn(async () => {}) }));

const { api } = await import('../api.js');
const { state } = await import('../state.js');
const bell = await import('../components/dock/notifications.js');
const center = await import('../components/notif-center/center.js');
const settings = await import('../components/notif-center/settings.js');

const NOW = Date.UTC(2026, 11, 13, 20, 0) / 1000; // a Sunday evening
const BACKUP = {
  id: 1,
  ts: NOW - 600,
  level: 'error',
  title: 'Backup failed: Photos',
  message: 'disk full',
  link: 'backup',
  details: { alert: 'backup', params: { job_id: 'j7' } },
};
const DRIVE = {
  id: 2,
  ts: NOW - 1200,
  level: 'warning',
  title: 'Drive sdb runs warm',
  message: '52 °C',
  link: 'drives',
  details: { alert: 'smart' },
};
const APP = { id: 3, ts: NOW - 3000, level: 'warning', title: 'Jellyfin restarted', link: 'apps' };
const ADMIN = { username: 'sam', role_id: 'superadmin', scopes: ['*'], preferences: {} };
const MEMBER = { username: 'alex', role_id: 'share_user', scopes: ['shares:read'], preferences: {} };
const KID = { username: 'den', role_id: 'kid', scopes: ['shares:read'], preferences: {} };
const w = /** @type {any} */ (globalThis);
const flush = () => new Promise((r) => setTimeout(r, 0));

/** The bell's panel open, with these entries. */
async function panelWith(events, user = ADMIN) {
  w.kibotoUser = structuredClone(user);
  state.latestStats = { events };
  document.body.innerHTML =
    '<span id="dock-notif-badge"></span><div id="notif-center-panel" style="display:flex"><div id="notif-center-list"></div></div>';
  await bell.renderNotificationCenter();
  return /** @type {HTMLElement} */ (document.getElementById('notif-center-panel'));
}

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

describe('the panel', () => {
  it('shows what needs you as cards with their own buttons, newest first', async () => {
    const panel = await panelWith([APP, DRIVE, BACKUP]);
    const cards = [...panel.querySelectorAll('.ncx-card')];
    expect(cards.map((c) => c.querySelector('.ncx-card-title')?.textContent)).toEqual([
      'Backup failed: Photos',
      'Drive sdb runs warm',
      'Jellyfin restarted',
    ]);
    expect(panel.querySelector('.ncx-pill')?.textContent).toBe('Needs you: 3');
    const acts = (i) => [...cards[i].querySelectorAll('[data-ncx-act]')].map((b) => b.getAttribute('data-ncx-act'));
    expect(acts(0)).toEqual(['retry', 'open']); // a failed backup: Try again first
    expect(cards[0].classList.contains('is-strong')).toBe(true);
    expect(acts(1)).toEqual(['open', 'week']); // a drive: put off for a week
    expect(acts(2)).toEqual(['open', 'read']);
    expect(cards[1].querySelector('.ncx-card-sub b')?.textContent).toBe('Drive Health');
  });

  it('a failed backup with a reason gives its advice and the button that fits (jobscv-b)', async () => {
    const full = { ...BACKUP, details: { alert: 'backup', params: { job_id: 'j7', reason: 'target_full' } } };
    let panel = await panelWith([full]);
    const card = () => /** @type {HTMLElement} */ (panel.querySelector('.ncx-card'));
    const acts = () =>
      [...card().querySelectorAll('[data-ncx-act]')].map((b) => [b.getAttribute('data-ncx-act'), b.textContent]);
    expect(acts()[0]).toEqual(['open', 'Free up space']);
    expect(card().textContent).toContain('Free up space there, then run it again.');
    const net = { ...BACKUP, details: { alert: 'backup', params: { job_id: 'j7', reason: 'network' } } };
    panel = await panelWith([net]);
    expect(acts()[0]).toEqual(['retry', 'Retry now']);
    panel = await panelWith([{ ...BACKUP, details: { alert: 'backup', params: { job_id: 'j7', reason: 'other' } } }]);
    expect(acts()[0]).toEqual(['retry', 'Try again']);
  });

  it('puts what failed before what only needs a look, however old', async () => {
    const panel = await panelWith([DRIVE, { ...BACKUP, id: 9, ts: NOW - 9000 }]);
    const titles = [...panel.querySelectorAll('.ncx-card-title')].map((c) => c.textContent);
    expect(titles).toEqual(['Backup failed: Photos', 'Drive sdb runs warm']);
  });

  it('Try again runs the backup job again, only for those who may', async () => {
    let panel = await panelWith([BACKUP]);
    /** @type {HTMLElement} */ (panel.querySelector('[data-ncx-act="retry"]')).click();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/backup/schedule/j7/run', {}));
    await vi.waitFor(() => expect(bell.isEventChecked(BACKUP)).toBe(true));
    bell.resetCheckedEventsState();
    panel = await panelWith([BACKUP], MEMBER);
    expect(panel.querySelector('[data-ncx-act="retry"]')).toBeNull();
    expect(panel.querySelector('[data-ncx-act="open"]')?.classList.contains('is-primary')).toBe(true);
  });

  it('a failed retry says why and leaves the card', async () => {
    vi.mocked(api.post).mockRejectedValueOnce(new Error('The job is running'));
    const panel = await panelWith([BACKUP]);
    /** @type {HTMLElement} */ (panel.querySelector('[data-ncx-act="retry"]')).click();
    await vi.waitFor(() => expect(toast).toHaveBeenCalledWith('The job is running', 'error'));
    expect(bell.isEventChecked(BACKUP)).toBe(false);
  });

  it('Remind me next week puts the drive warning off with the account, and the badge leaves it out', async () => {
    const panel = await panelWith([DRIVE]);
    /** @type {HTMLElement} */ (panel.querySelector('[data-ncx-act="week"]')).click();
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    const sent = vi.mocked(api.put).mock.calls[0];
    expect(sent[0]).toBe('/api/auth/me/preferences');
    const key = bell.getEventKey(DRIVE);
    expect(sent[1].notif.snooze[key]).toBe(NOW + 7 * 86400);
    expect(bell.hiddenFromBell(DRIVE)).toBe(true);
    bell.updateNotificationBadge();
    expect(document.getElementById('dock-notif-badge')?.textContent).not.toBe('1');
    await vi.waitFor(() => expect(panel.querySelector('.ncx-card')).toBeNull());
  });

  it('an app taken out of the bell does not show, and an unknown entry is Kiboto’s own', async () => {
    const user = { ...ADMIN, preferences: { notif: { apps: { apps: { bell: false } } } } };
    const panel = await panelWith([APP, DRIVE], user);
    expect([...panel.querySelectorAll('.ncx-card-title')].map((e) => e.textContent)).toEqual(['Drive sdb runs warm']);
    expect(bell.appOfEvent({})).toBe('other');
    expect(bell.appOfEvent({ details: { alert: 'ups' } })).toBe('power');
    expect(bell.appOfEvent({ link: 'shares' })).toBe('files');
  });

  it('Mark all read moves everything under Earlier, by app, and a group folds open', async () => {
    const panel = await panelWith([APP, DRIVE, BACKUP]);
    /** @type {HTMLElement} */ (panel.querySelector('[data-ncx="read-all"]')).click();
    expect(panel.querySelector('.ncx-card')).toBeNull();
    expect(panel.querySelector('.ncx-empty')?.textContent).toContain('Nothing needs a look');
    const groups = [...panel.querySelectorAll('.ncx-grp-name')].map((e) => e.textContent);
    expect(groups).toEqual(['Backup', 'Drive Health', 'Apps']);
    /** @type {HTMLElement} */ (panel.querySelector('[data-ncx-grp="apps"]')).click();
    expect(panel.querySelector('[data-ncx-grp="apps"]')?.getAttribute('aria-expanded')).toBe('true');
    expect(panel.querySelector('.ncx-grp-list')?.textContent).toContain('Jellyfin restarted');
  });

  it('the quiet strip turns quiet hours on with the account', async () => {
    const panel = await panelWith([]);
    expect(panel.querySelector('.ncx-quiet-t')?.textContent).toBe('Quiet from 22:00 to 07:00');
    expect(panel.querySelector('.ncx-quiet .ncx-note')?.textContent).toBe('Quiet hours are off');
    /** @type {HTMLElement} */ (panel.querySelector('[data-ncx="quiet-hours"]')).click();
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(vi.mocked(api.put).mock.calls[0][1].notif.quiet.on).toBe(true);
    await vi.waitFor(() =>
      expect(panel.querySelector('[data-ncx="quiet-hours"]')?.getAttribute('aria-checked')).toBe('true')
    );
  });

  it('Quiet now holds until the end of the quiet hours, and turns off again', async () => {
    const choices = center.myChoices({ preferences: {} });
    expect(center.quietNow(choices)).toBe(false);
    w.kibotoUser = { ...MEMBER, preferences: {} };
    expect(await center.toggleQuietNow()).toBe(true);
    const until = vi.mocked(api.put).mock.calls[0][1].notif.quiet.until;
    expect(until).toBe(center.nextAt('07:00'));
    expect(until).toBeGreaterThan(NOW);
    expect(center.quietNow(center.myChoices())).toBe(true);
    expect(await center.toggleQuietNow()).toBe(false);
    expect(center.quietNow(center.myChoices())).toBe(false);
  });

  it('the footer and the sliders lead to Activity and to the settings', async () => {
    const emit = vi.fn();
    const { KibotoEventBus } = await import('../event-bus.js');
    const spy = vi.spyOn(KibotoEventBus, 'emit').mockImplementation(emit);
    const panel = await panelWith([]);
    /** @type {HTMLElement} */ (panel.querySelector('[data-ncx="activity"]')).click();
    expect(emit).toHaveBeenCalledWith('app:open', { id: 'activity' });
    expect(panel.style.display).toBe('none');
    spy.mockRestore();
  });
});

describe('the panel on a phone', () => {
  it('has two parts, round buttons and a swipe for Snooze and Done', async () => {
    document.body.className = 'phone-shell';
    w.kibotoUser = structuredClone(ADMIN);
    state.latestStats = { events: [DRIVE, APP] };
    document.body.innerHTML =
      '<div id="notif-center-panel" style="display:flex"><div id="notif-center-list"></div></div>';
    document.body.className = 'phone-shell';
    await bell.renderNotificationCenter();
    const panel = /** @type {HTMLElement} */ (document.getElementById('notif-center-panel'));
    expect(panel.classList.contains('is-phone')).toBe(true);
    expect(panel.querySelector('.ncx-ico.is-round[data-ncx="read-all"]')).not.toBeNull();
    expect(panel.querySelector('[data-ncx-part="needs"]')?.textContent).toContain('2');
    expect(panel.querySelector('.ncx-hint')?.textContent).toContain('Swipe left');
    // a card dragged left stays open on Snooze and Done
    const card = /** @type {HTMLElement} */ (panel.querySelector('.ncx-card-wrap > .ncx-card'));
    const at = (type, x, y = 10) =>
      card.dispatchEvent(Object.assign(new Event(type, { bubbles: true }), { clientX: x, clientY: y }));
    const wrap = /** @type {HTMLElement} */ (card.parentElement);
    // short words on a phone's buttons, and Snooze a button too, not only under a swipe (A11-UX-13)
    expect([...card.querySelectorAll('[data-ncx-act]')].map((b) => b.textContent)).toEqual([
      'Open',
      'Next week',
      'Snooze',
    ]);
    at('pointerdown', 300);
    at('pointermove', 200);
    expect(wrap.classList.contains('is-dragging')).toBe(true); // Snooze and Done show underneath while it moves
    at('pointerup', 200);
    expect(wrap.classList.contains('is-dragging')).toBe(false);
    expect(wrap.classList.contains('is-open')).toBe(true);
    expect(/** @type {HTMLElement} */ (wrap.querySelector('.ncx-swipe-btn')).tabIndex).toBe(0);
    // Done marks it read
    /** @type {HTMLElement} */ (wrap.querySelector('[data-ncx-act="read"]')).click();
    expect(bell.isEventChecked(DRIVE)).toBe(true);
    // By app shows what was read
    /** @type {HTMLElement} */ (panel.querySelector('[data-ncx-part="apps"]')).click();
    expect(/** @type {HTMLElement} */ (panel.querySelector('[data-part="needs"]')).hidden).toBe(true);
    expect(panel.querySelector('.ncx-grp-name')?.textContent).toBe('Drive Health');
  });
});

describe('the Settings', () => {
  it('For me: a row per app the person gets, Kib in the bell only, sign-ins always in the bell', async () => {
    w.kibotoUser = structuredClone(MEMBER);
    answers['/api/notifications/notifications/me'] = { route: { ntfy_topic: 'alex-phone', email: '' } };
    const win = await settings.openNotifSettings();
    const rows = [...win.querySelectorAll('#ncs-me tbody tr')].map((r) => r.querySelector('.ncs-app-n')?.textContent);
    expect(rows).toEqual([
      'Sign-ins',
      'Calendar',
      'Files and sharing',
      'Someone shares a folder with me',
      'Files came in through my upload link',
      'Kib',
    ]);
    // each row says what it covers; the household's rows say who gets them
    expect(win.querySelector('#ncs-me tbody tr .ncs-app-d')?.textContent).toBe('Wrong passwords, new devices');
    const box = (app, way) =>
      /** @type {HTMLInputElement} */ (win.querySelector(`[data-ncs-app="${app}"][data-ncs-way="${way}"]`));
    expect(box('signins', 'bell').disabled).toBe(true);
    expect(box('signins', 'bell').title).toBe('Sign-ins always show in the bell.');
    expect(box('kib', 'phone').disabled && !box('kib', 'phone').checked).toBe(true);
    expect(box('files', 'email').checked).toBe(false);
    expect(/** @type {HTMLElement} */ (win.querySelector('.ncs-tabs')).hidden).toBe(true); // no Household
    expect(/** @type {HTMLInputElement} */ (win.querySelector('[name="ntfy_topic"]')).value).toBe('alex-phone');
  });

  it('every tick sits in a label that is its touch target, and a tap on the label ticks it', async () => {
    w.kibotoUser = { ...MEMBER, preferences: {} };
    const win = await settings.openNotifSettings();
    const ticks = [...win.querySelectorAll('#ncs-me .ncs-tick')];
    expect(ticks.length).toBeGreaterThan(0);
    expect(ticks.every((el) => el.parentElement?.matches('label.ncs-hit') && el.closest('td'))).toBe(true);
    const files = /** @type {HTMLInputElement} */ (win.querySelector('[data-ncs-app="files"][data-ncs-way="email"]'));
    expect(files.checked).toBe(false);
    /** @type {HTMLElement} */ (files.parentElement).click();
    expect(files.checked).toBe(true);
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
  });

  it('each change saves at once with the account', async () => {
    w.kibotoUser = { ...MEMBER, preferences: {} };
    const win = await settings.openNotifSettings();
    const files = /** @type {HTMLInputElement} */ (win.querySelector('[data-ncs-app="files"][data-ncs-way="email"]'));
    files.checked = true;
    files.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    const notif = vi.mocked(api.put).mock.calls[0][1].notif;
    expect(notif.apps.files).toEqual({ bell: true, phone: true, email: true });
    vi.mocked(api.put).mockClear();
    /** @type {HTMLElement} */ (win.querySelector('[data-ncs="quiet-on"]')).click();
    const days = /** @type {HTMLSelectElement} */ (win.querySelector('[data-ncs="quiet-days"]'));
    days.value = 'school';
    days.dispatchEvent(new Event('change', { bubbles: true }));
    const daily = /** @type {HTMLInputElement} */ (win.querySelector('[data-ncs="summary"][value="daily"]'));
    daily.checked = true;
    daily.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => {
      const last = vi.mocked(api.put).mock.calls.at(-1)?.[1].notif;
      expect(last?.quiet).toMatchObject({ on: true, days: 'school' });
      expect(last?.summary).toBe('daily');
    });
  });

  it('the ntfy topic and e-mail keep the route’s other choices', async () => {
    w.kibotoUser = structuredClone(MEMBER);
    answers['/api/notifications/notifications/me'] = {
      route: { ntfy_topic: '', email: '', min_level: 'critical', events: ['camera'] },
    };
    const win = await settings.openNotifSettings();
    const topic = /** @type {HTMLInputElement} */ (win.querySelector('[name="ntfy_topic"]'));
    topic.value = 'alex-phone';
    topic.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/api/notifications/notifications/me', {
        ntfy_topic: 'alex-phone',
        email: '',
        min_level: 'critical',
        events: ['camera'],
      })
    );
  });

  it('a kid gets the bell only, with the reason on every other box', async () => {
    w.kibotoUser = structuredClone(KID);
    const win = await settings.openNotifSettings();
    const phone = /** @type {HTMLInputElement} */ (
      win.querySelector('[data-ncs-app="calendar"][data-ncs-way="phone"]')
    );
    expect(phone.disabled).toBe(true);
    expect(phone.title).toContain('a parent can add their phone');
    expect(win.querySelector('[data-ncs-ways]')).toBeNull();
    expect(api.get).not.toHaveBeenCalledWith('/api/notifications/notifications/me');
  });

  it('Send me a test says where it went', async () => {
    w.kibotoUser = structuredClone(MEMBER);
    const win = await settings.openNotifSettings();
    /** @type {HTMLElement} */ (win.querySelector('[data-ncs="test"]')).click();
    await vi.waitFor(() => expect(toast).toHaveBeenCalledWith('A test went to: Phone, E-mail', 'success'));
    vi.mocked(api.post).mockResolvedValueOnce({ sent: {} });
    await settings.sendMeATest();
    expect(toast).toHaveBeenLastCalledWith(expect.stringContaining('Nothing to send to yet'), 'info');
  });

  it('Household: an administrator gets the household’s alerts, taken in from Settings', async () => {
    w.kibotoUser = structuredClone(ADMIN);
    document.body.innerHTML =
      '<div id="mgmt-sec-system-group"><div id="mgmt-pane-notifications" style="display:none"><button class="notif-cfg-btn" data-channel="ntfy">Set up</button></div></div>';
    const win = await settings.openNotifSettings('house');
    expect(win.dataset.view).toBe('house');
    const pane = /** @type {HTMLElement} */ (document.getElementById('mgmt-pane-notifications'));
    expect(pane.parentElement?.id).toBe('ncs-house');
    expect(pane.style.display).toBe('block');
    expect(loadNotificationsPane).toHaveBeenCalled();
    expect(/** @type {HTMLElement} */ (win.querySelector('.ncs-tabs')).hidden).toBe(false);
    // For me again by its tab
    /** @type {HTMLElement} */ (win.querySelector('[data-ncs-view="me"]')).click();
    await flush();
    expect(win.dataset.view).toBe('me');
  });

  it('someone who may not change the household’s alerts gets For me when Household is asked for', async () => {
    w.kibotoUser = structuredClone(MEMBER);
    const win = await settings.openNotifSettings('house');
    expect(win.dataset.view).toBe('me');
    expect(settings.rowsFor({ scopes: ['system:view'] })).toContain('drives');
    expect(settings.managesAlerts({ scopes: ['system:view'] })).toBe(false);
  });
});
