/**
 * Calendar as an app of its own (D2): no longer a Settings page, in Start for the same people and
 * found by search; it opens from the dock, the desktop widget, the phone tile and the old links; the
 * window has the month and a week, the day's items with the editor, and the outside calendars
 * behind the gear.
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn(), put: vi.fn() },
  auth: { getToken: () => 'tok' },
  pageHeaders: () => ({ 'X-Page': '1' }),
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ makeDraggable: vi.fn(), bringToFront: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import { APPS, appById } from '../app-registry.js';
import { ROUTES } from '../router.js';
import { canOpen, hasScope } from '../route-access.js';
import { KibotoEventBus } from '../event-bus.js';
import { search, visibleApps } from '../components/start/start-model.js';
import { PAGES } from '../components/spotlight-pages.js';
import { spotlightAppItem } from '../components/spotlight.js';
import { TILES } from '../components/phone-shell.js';
import { KNOWN_APPS } from '../components/dock/apps.js';
import * as C from '../components/calendar-app/calendar-app.js';

const MW = fs.readFileSync(path.resolve(__dirname, '../windows/management-window.html'), 'utf8');
const ROLES = {
  superadmin: ['*'],
  storage_admin: ['storage:*', 'shares:*', 'hardware:read', 'backup:read', 'system:view', 'logs:read'],
  share_user: ['shares:read', 'shares:user_write', 'system:view', 'ai:knowledge:read'],
  guest: ['shares:read'],
  kid: ['shares:read', 'shares:user_write'],
  auditor: ['system:view', 'hardware:read', 'logs:read', 'audit:read', 'storage:read'],
};
const gates = (role) => ({
  user: { id: `u-${role}`, role_id: role, scopes: ROLES[role], ai: { chat: false } },
  canOpen,
  hasScope,
  advancedOn: () => false,
  hasLcd: () => false,
});

const win = () => document.getElementById(C.WIN_ID);
const q = (sel) => /** @type {any} */ (win()?.querySelector(sel));
const click = (sel) => q(sel).click();
const settle = () => new Promise((r) => setTimeout(r, 0));

/** @type {any[]} */
let items;
/** @type {any[]} */
let feeds;
let dockMgr;

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
  items = [];
  feeds = [];
  api.get.mockImplementation(async (url) => {
    if (url.startsWith('/api/push/devices')) return [{ id: 'phone' }];
    if (url.startsWith('/api/calendar/events')) return { events: items };
    if (url.startsWith('/api/calendar/feeds')) return { feeds };
    return {};
  });
  api.post.mockResolvedValue({});
  api.patch.mockResolvedValue({});
  api.delete.mockResolvedValue({});
  dockMgr = {
    windows: {},
    register: vi.fn((id) => (dockMgr.windows[id] = {})),
    restore: vi.fn(),
    minimize: vi.fn(),
    unregister: vi.fn(),
  };
  /** @type {any} */ (window).DockManager = dockMgr;
});

afterEach(() => {
  C.closeCalendarApp();
  delete (/** @type {any} */ (window).DockManager);
});

describe('Calendar is an app, not a Settings page', () => {
  it('has no Settings page, sidebar entry or Settings search entry', () => {
    expect(appById('calendar')).toMatchObject({ kind: 'app', route: 'calendar', windowId: 'calendar' });
    expect(MW).not.toContain('mgmt-sec-calendar');
    expect(MW).not.toContain('data-i18n="mgmt.sidebar_calendar"');
    expect(PAGES.map((p) => p[0])).not.toContain('calendar');
  });

  it('is in Start for exactly the people its route lets in, a kid among them', () => {
    for (const role of Object.keys(ROLES)) {
      const ids = visibleApps(APPS, gates(role)).map((a) => a.id);
      expect(ids.includes('calendar'), role).toBe(canOpen('calendar', gates(role).user));
    }
    expect(visibleApps(APPS, gates('kid')).map((a) => a.id)).toContain('calendar');
  });

  it('search finds it by its name and by what people call it', () => {
    const entries = APPS.map((a) => ({ id: a.id, name: a.title(), keys: a.keywords || [] }));
    expect(search('Calendar', entries, 'en')[0].id).toBe('calendar');
    expect(search('agenda', entries, 'en').map((e) => e.id)).toContain('calendar');
    expect(search('appointments', entries, 'en').map((e) => e.id)).toContain('calendar');
    const sp = spotlightAppItem('calendar');
    expect(sp).toMatchObject({ title: 'Calendar', route: 'calendar', category: 'app' });
    const emit = vi.spyOn(KibotoEventBus, 'emit');
    sp.run();
    expect(emit).toHaveBeenCalledWith('app:open', { id: 'calendar' });
  });
});

describe('the ways in', () => {
  it('the dock and app:open open the window, registered in the dock', async () => {
    expect(KNOWN_APPS.calendar.getTitle()).toBe('Calendar');
    await KNOWN_APPS.calendar.launch();
    expect(win()).not.toBeNull();
    expect(dockMgr.register).toHaveBeenCalledWith('calendar', win(), '#i-calendar', 'Calendar');
    C.closeCalendarApp();
    KibotoEventBus.emit('app:open', { id: 'calendar' });
    await vi.waitFor(() => expect(win()).not.toBeNull());
  });

  it('the desktop widget opens it at the day clicked', async () => {
    const { openCalendarModal } = await import('../components/widgets.js');
    await openCalendarModal('2026-12-24');
    expect(C.state.day).toBe('2026-12-24');
    expect(q('[data-calw-month]').textContent).toBe('December 2026');
  });

  it('the phone tile and #/calendar open it on today; a reminder link on its day', async () => {
    expect(TILES().map((tile) => tile[0])).toContain('calendar');
    await ROUTES.calendar();
    expect(win()?.style.display).toBe('flex');
    expect(C.state.day).toBe(C.keyOf(new Date()));
    await ROUTES.calendar('2027-01-02');
    expect(C.state.day).toBe('2027-01-02');
    expect(document.querySelectorAll(`#${C.WIN_ID}`).length).toBe(1); // brought forward, not a second one
  });
});

describe('the window', () => {
  it('shows the month with its weekday heads and the chosen day', async () => {
    items = [{ id: 'n1', date: '2026-12-24', title: 'Bake', type: 'task', time: '10:00' }];
    C.openCalendarApp({ day: '2026-12-24' });
    await vi.waitFor(() => expect(q('[data-calw-agenda]').textContent).toContain('Bake'));
    expect(q('[data-calw-grid]').querySelectorAll('.cal-weekday').length).toBe(7);
    expect(C.monthKeys(2026, 11)).toHaveLength(35);
    expect(C.monthKeys(2026, 11)[0]).toBe('2026-11-29');
    const day = q('[data-date-key="2026-12-24"]');
    expect(day.classList.contains('cal-selected')).toBe(true);
    expect(day.classList.contains('has-task')).toBe(true);
    expect(q('[data-calw-daysub]').textContent).toBe('1 item on this day');
    expect(q('.calw-legend').textContent).toContain('Holiday');
  });

  it('a week view: seven days with their items, a week back or on', async () => {
    const many = Array.from({ length: 6 }, (_, i) => ({ id: `w${i}`, date: '2026-12-23', title: `Item ${i}` }));
    items = [...many, { id: 'd', date: '2026-12-21', title: 'Done', completed: true, time: '08:00' }];
    C.openCalendarApp({ day: '2026-12-24' });
    await settle();
    click('[data-calw-view="week"]');
    await vi.waitFor(() => expect(q('[data-calw-grid]').classList.contains('is-week')).toBe(true));
    expect(C.weekDays('2026-12-24')).toEqual([
      '2026-12-20',
      '2026-12-21',
      '2026-12-22',
      '2026-12-23',
      '2026-12-24',
      '2026-12-25',
      '2026-12-26',
    ]);
    await vi.waitFor(() => expect(q('[data-calw-grid]').querySelectorAll('.calw-week-col').length).toBe(7));
    expect(q('[data-calw-view="week"]').getAttribute('aria-pressed')).toBe('true');
    expect(q('[data-calw="prev"]').getAttribute('aria-label')).toBe('Previous week');
    expect(q('[data-calw-grid]').textContent).toContain('+2 more');
    expect(q('.calw-week-item.is-done').textContent).toContain('08:00');
    click('[data-calw="next"]');
    expect(C.state.day).toBe('2026-12-31');
    click('[data-calw="next"]'); // into January: the month's items are read again
    expect(C.state.day).toBe('2027-01-07');
    await vi.waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('/api/calendar/events?start_date=2026-12-01&end_date=2027-02-28')
    );
    click('[data-calw-view="month"]');
    expect(q('[data-calw-grid]').classList.contains('is-week')).toBe(false);
    expect(q('[data-calw="prev"]').getAttribute('aria-label')).toBe('Previous month');
  });

  it('a click on a day chooses it; Today comes back; the filter narrows the day', async () => {
    items = [
      { id: 'a', date: '2026-12-10', title: 'Note one', type: 'note' },
      { id: 'b', date: '2026-12-10', title: 'Feed one', type: 'event', source: 'synced', feed_name: 'Work' },
    ];
    C.openCalendarApp({ day: '2026-12-24' });
    await settle();
    click('[data-date-key="2026-12-10"]');
    expect(C.state.day).toBe('2026-12-10');
    expect(q('[data-calw-editor]').elements.date.value).toBe('2026-12-10');
    click('[data-calw-filter="synced"]');
    expect(q('[data-calw-agenda]').textContent).toContain('Feed one');
    expect(q('[data-calw-agenda]').textContent).not.toContain('Note one');
    expect(q('[data-calw-filter="synced"]').getAttribute('aria-pressed')).toBe('true');
    expect(q('[data-calw-agenda] .cag-badge-warn').textContent).toBe('Work');
    click('[data-calw-filter="note"]');
    expect(q('[data-calw-agenda]').textContent).toContain('Note one');
    click('[data-calw="today"]');
    expect(C.state.day).toBe(C.keyOf(new Date()));
  });

  it('an item opens in the editor and saves as a change; a task ticks; an item deletes', async () => {
    items = [
      { id: 'n 1', date: '2026-12-24', title: 'Bake', type: 'reminder', time: '14:30', remind_minutes: 60 },
      { id: 't1', date: '2026-12-24', title: 'Wrap', type: 'task' },
    ];
    C.openCalendarApp({ day: '2026-12-24' });
    await vi.waitFor(() => expect(q('[data-calw-edit]')).not.toBeNull());
    click('[data-item-id="n 1"] [data-calw-edit]');
    const f = q('[data-calw-editor]').elements;
    expect(f.title.value).toBe('Bake');
    expect(f.remind.value).toBe('60');
    expect(q('[data-calw-save]').textContent).toBe('Save changes');
    expect(q('[data-calw="cancel-edit"]').hidden).toBe(false);
    f.title.value = 'Bake bread';
    f.date.value = '2026-12-23';
    expect(await C.saveEditor()).toBe(true);
    expect(api.patch).toHaveBeenCalledWith(
      '/api/calendar/notes/n%201',
      expect.objectContaining({ title: 'Bake bread', date: '2026-12-23', remind_minutes: 60 })
    );
    expect(showToast).toHaveBeenCalledWith('Changes saved', 'success');
    expect(C.state.day).toBe('2026-12-23'); // the day it moved to
    expect(q('[data-calw-save]').textContent).toBe('+ Add');

    click('[data-date-key="2026-12-24"]');
    await vi.waitFor(() => expect(q('[data-item-id="t1"] .cal-task-check')).not.toBeNull());
    const box = q('[data-item-id="t1"] .cal-task-check');
    box.checked = true;
    box.click();
    box.checked = true;
    await vi.waitFor(() => expect(api.patch).toHaveBeenCalledWith('/api/calendar/notes/t1', expect.anything()));
    api.patch.mockRejectedValueOnce(new Error('offline'));
    q('[data-item-id="t1"] .cal-task-check').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Failed to update task: offline', 'error'));

    click('[data-item-id="t1"] [data-calw-del]');
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/calendar/notes/t1'));
    api.delete.mockRejectedValueOnce(new Error('gone'));
    click('[data-item-id="n 1"] [data-calw-del]');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Failed to delete note: gone', 'error'));
    click('[data-item-id="n 1"] [data-calw-edit]');
    click('[data-calw="cancel-edit"]');
    expect(C.state.editing).toBeNull();
  });

  it('asks for a title, and says when saving fails', async () => {
    C.openCalendarApp({ day: '2026-12-24' });
    expect(await C.saveEditor()).toBe(false);
    expect(showToast).toHaveBeenCalledWith('Please enter a title for the note/reminder', 'warning');
    q('[data-calw-editor]').elements.title.value = 'x';
    api.post.mockRejectedValueOnce(new Error('full'));
    expect(await C.saveEditor()).toBe(false);
    expect(showToast).toHaveBeenCalledWith('Failed to add note: full', 'error');
  });
});

describe('the outside calendars behind the gear', () => {
  it('the gear shows them; a feed is added, synced, removed', async () => {
    feeds = [{ id: 'f1', name: 'Work', event_count: 2, color: 'var(--ok2)', error: 'Not reachable' }];
    C.openCalendarApp({ day: '2026-12-24' });
    const pane = q('#calw-feeds');
    expect(pane.hidden).toBe(true);
    click('[data-calw="feeds"]');
    expect(pane.hidden).toBe(false);
    expect(q('[data-calw="feeds"]').getAttribute('aria-expanded')).toBe('true');
    await vi.waitFor(() => expect(q('[data-calw-feedlist]').textContent).toContain('2 events · iCal'));
    expect(q('[data-feed-colour]').style.background).toBe('var(--ok2)');
    expect(q('.calw-error').textContent).toBe('Not reachable');

    click('[data-calw="add-feed"]');
    const form = q('[data-calw-feedform]');
    expect(form.hidden).toBe(false);
    expect(await C.addFeed()).toBe(false); // no name or address
    expect(showToast).toHaveBeenCalledWith('Please enter feed name and valid iCal (.ics) URL', 'warning');
    form.elements.name.value = 'School';
    form.elements.url.value = 'https://calendar.example/school.ics';
    api.post.mockResolvedValueOnce({ feed: { event_count: 4 } });
    expect(await C.addFeed()).toBe(true);
    expect(api.post).toHaveBeenCalledWith('/api/calendar/feeds', {
      name: 'School',
      url: 'https://calendar.example/school.ics',
      color: 'var(--brand)',
      provider: 'google',
      enabled: true,
    });
    expect(form.hidden).toBe(true);
    expect(showToast).toHaveBeenCalledWith('Connected School (4 events synced)', 'success');
    form.elements.name.value = 'Bad';
    form.elements.url.value = 'https://x.example/a.ics';
    api.post.mockRejectedValueOnce(Object.assign(new Error('x'), { body: { detail: 'Not an iCal feed' } }));
    expect(await C.addFeed()).toBe(false);
    expect(showToast).toHaveBeenCalledWith('Failed to connect feed: Not an iCal feed', 'error');
    click('[data-calw="cancel-feed"]');
    expect(form.hidden).toBe(true);

    api.post.mockResolvedValueOnce({ feeds: [{}, {}], total_events: 9 });
    click('[data-calw="sync"]');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Synced 2 feed(s) with 9 event(s)', 'success'));
    api.post.mockRejectedValueOnce(new Error('down'));
    click('[data-calw="sync"]');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Sync failed: down', 'error'));

    click('[data-feed-id="f1"] [data-calw-delfeed]');
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/calendar/feeds/f1'));
    api.delete.mockRejectedValueOnce(new Error('locked'));
    click('[data-feed-id="f1"] [data-calw-delfeed]');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Failed to delete feed: locked', 'error'));

    feeds = [];
    await C.loadFeeds();
    expect(q('.cfl-empty').textContent).toContain('No outside calendars yet');
    click('[data-calw="feeds"]');
    expect(pane.hidden).toBe(true);
  });

  it('exports everything as one .ics file, with the sign-in', async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, blob: async () => new Blob(['BEGIN:VCALENDAR']) }));
    vi.stubGlobal('fetch', fetchMock);
    URL.createObjectURL = vi.fn(() => 'blob:x');
    URL.revokeObjectURL = vi.fn();
    C.openCalendarApp({ day: '2026-12-24' });
    expect(await C.exportIcs()).toBe(true);
    expect(fetchMock).toHaveBeenCalledWith('/api/calendar/export', {
      headers: { Authorization: 'Bearer tok', 'X-Page': '1' },
    });
    expect(showToast).toHaveBeenCalledWith('Calendar exported (.ics)', 'success');
    fetchMock.mockResolvedValueOnce({ ok: false, status: 500 });
    expect(await C.exportIcs()).toBe(false);
    expect(showToast).toHaveBeenCalledWith('Failed to export calendar: HTTP 500', 'error');
    vi.unstubAllGlobals();
  });
});

describe('minimizing and closing', () => {
  it('minimize hides it in the dock; close removes it and lets the dock forget it', () => {
    C.openCalendarApp({ day: '2026-12-24' });
    expect(dockMgr.windows.calendar.onClose).toBe(C.closeCalendarApp); // the dock's own Close
    click('[data-calw="min"]');
    expect(dockMgr.minimize).toHaveBeenCalledWith('calendar');
    expect(win()?.classList.contains('window-minimized')).toBe(true);
    C.openCalendarApp();
    expect(win()?.classList.contains('window-minimized')).toBe(false);
    expect(C.state.day).toBe('2026-12-24'); // kept while it stays open
    click('[data-calw="close"]');
    expect(dockMgr.unregister).toHaveBeenCalledWith('calendar');
    expect(win()).toBeNull();
  });

  it('a day that is not one is ignored', () => {
    C.openCalendarApp({ day: 'soon' });
    expect(C.state.day).toBe(C.keyOf(new Date()));
    expect(C.selectDay('2026-13')).toBeUndefined();
    expect(C.dateOf('2026-02-03').getMonth()).toBe(1);
  });
});
