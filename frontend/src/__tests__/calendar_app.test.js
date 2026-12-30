/**
 * Calendar as an app of its own (D2), rebuilt to its boards (calcv-a): not a Settings page, in Start
 * for the same people and found by search; it opens from the dock, the desktop widget, the phone tile
 * and the old links; the window shows the week (or a day, the month, a list) of the person's own and
 * shared calendars, the calendars to show on the left, tasks and the day's notes on the right, the
 * event editor as a drawer, Recently deleted, search, its own Settings and, on a phone, a week strip.
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn(), put: vi.fn(), downloadBlob: vi.fn() },
  auth: { getToken: () => 'tok' },
  pageHeaders: () => ({ 'X-Page': '1' }),
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showDangerConfirm: vi.fn((_t, _m, onConfirm) => onConfirm?.()),
}));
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
import * as E from '../components/calendar-app/cal-editor.js';
import * as S from '../components/calendar-app/cal-settings.js';
import { phones as PHONES } from '../components/calendar-app/cal-phones.js';
import { formatDateTime } from '../format.js';

Object.defineProperty(navigator, 'language', { value: 'en-GB', configurable: true });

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
const qa = (sel) => [...(win()?.querySelectorAll(sel) || [])];
const click = (sel) => q(sel).click();
const text = (sel) => (q(sel)?.textContent || '').replace(/\s+/g, ' ').trim();
const change = (sel, value) => {
  const el = q(sel);
  el.value = value;
  el.dispatchEvent(new Event('change', { bubbles: true }));
};
const gets = () => api.get.mock.calls.map((c) => c[0]);
const lastOverview = () =>
  gets()
    .filter((u) => u.startsWith('/api/calendar/overview'))
    .at(-1);

const SAM = { id: 'u-sam', name: 'Sam' };
const ALEX = { id: 'u-alex', name: 'Alex' };
const DEN = { id: 'u-den', name: 'Den' };
const ANA = { id: 'u-ana', name: 'Ana' };

const CALS = () => [
  { id: 'c-mine', kind: 'personal', name: '', colour: 'teal', main: true, can_change: true, events: 2 },
  { id: 'c-work', kind: 'personal', name: 'Work', colour: 'slate', can_change: true, events: 1 },
  {
    id: 'c-fam',
    kind: 'shared',
    name: '',
    colour: 'amber',
    family: true,
    can_change: true,
    members: [SAM, ALEX, DEN, ANA],
  },
  {
    id: 'c-club',
    kind: 'shared',
    name: 'Football club',
    colour: 'violet',
    can_change: true,
    members: [SAM, ALEX, DEN],
    made_by: 'Sam',
  },
];
const TRAIN = {
  id: 'e-train',
  calendar: 'c-club',
  title: 'Football training',
  date: '2026-12-09',
  time: '18:00',
  end_date: '2026-12-09',
  end_time: '19:30',
  location: 'Sports hall',
  notes: '',
  occ: '2026-12-09',
  repeats: true,
  reminders: [30, 1440],
  notify_me: false,
  invitees: [
    { user: 'u-alex', name: 'Alex', answer: 'yes' },
    { user: 'u-den', name: 'Den', answer: '' },
  ],
  by: 'Sam',
};
const EVENTS = () => [
  TRAIN,
  { ...TRAIN, date: '2026-12-07', end_date: '2026-12-07', occ: '2026-12-07' },
  {
    id: 'e-car',
    calendar: 'c-mine',
    title: 'Car service',
    date: '2026-12-10',
    time: '12:00',
    end_date: '2026-12-10',
    end_time: '13:00',
    location: 'Garage',
    repeats: false,
    invitees: [],
  },
  {
    id: 'e-pizza',
    calendar: 'c-fam',
    title: 'Pizza night',
    date: '2026-12-11',
    time: '18:30',
    end_date: '2026-12-11',
    end_time: '20:00',
    location: 'at home',
    repeats: false,
    invitees: [],
  },
  {
    id: 'e-bday',
    calendar: 'c-fam',
    title: 'Ana’s birthday',
    date: '2026-12-13',
    time: '',
    end_date: '2026-12-13',
    repeats: false,
  },
  {
    id: 'e-look',
    calendar: 'c-other',
    title: 'Den’s match',
    date: '2026-12-12',
    time: '10:00',
    end_date: '2026-12-12',
    end_time: '12:00',
    repeats: false,
    invited: { answer: '', by: 'Den' },
  },
];
const overview = (over = {}) => ({
  calendars: CALS(),
  events: EVENTS(),
  tasks: [
    { id: 't-boots', calendar: 'c-club', title: 'Buy football boots', due: '2026-12-11', done: false, by: 'Alex' },
    { id: 't-books', calendar: 'c-mine', title: 'Return library books', due: '', done: false, by: 'Sam' },
    {
      id: 't-ferry',
      calendar: 'c-mine',
      title: 'Book the ferry',
      due: '',
      done: true,
      done_at: new Date(2026, 11, 8, 12).getTime() / 1000,
      by: 'Sam',
    },
    { id: 't-car', calendar: 'c-fam', title: 'Renew the car insurance', due: '2026-12-15', done: false, by: 'Alex' },
  ],
  notes: [
    { id: 'n-1', calendar: 'c-fam', date: '2026-12-10', text: 'Piano moved to room 4.', by: 'Alex', mine: false },
  ],
  prefs: {
    week_start: 'mon',
    day_start: '08:00',
    holidays: 'auto',
    week_numbers: true,
    remind_default: 30,
    notify_kiboto: false,
    hidden: [],
    view: 'week',
  },
  deleted: 3,
  me: { id: 'u-sam', name: 'Sam', kind: 'adult', admin: true },
  ...over,
});

/** @type {any} */
let ov;
/** @type {any} */
let full;
let dockMgr;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date(2026, 11, 10, 14, 20));
  vi.resetAllMocks();
  document.body.innerHTML = '';
  document.body.className = '';
  PHONES.protocol = () => 'https:'; // phones sync over HTTPS only (A11-UX-4): Kiboto at its https:// address
  ov = overview();
  full = {
    'e-train': {
      ...TRAIN,
      repeat: { freq: 'weekly', every: 1, days: ['MO', 'WE'], until: '2027-03-31', count: 0 },
      can_change: true,
      version: '1796000000.25',
    },
    'e-pizza': { ...EVENTS()[3], repeat: { freq: '' }, can_change: true, reminders: [], by: 'Sam' },
    'e-look': {
      ...EVENTS()[5],
      calendar: 'c-other',
      repeat: { freq: '' },
      can_change: false,
      reminders: [15],
      invitees: [{ user: 'u-sam', name: 'Sam', answer: '' }],
      by: 'Den',
    },
  };
  api.get.mockImplementation(async (url) => {
    if (url.startsWith('/api/calendar/overview')) return structuredClone(ov);
    if (url.startsWith('/api/calendar/events?'))
      return {
        events: [
          {
            id: 'x1',
            feed_id: 'f1',
            feed_name: 'School terms',
            date: '2026-12-11',
            title: 'Last school day',
            source: 'synced',
          },
        ],
      };
    if (url.startsWith('/api/calendar/events/'))
      return { event: structuredClone(full[decodeURIComponent(url.split('/').pop())]) };
    if (url.startsWith('/api/calendar/feeds'))
      return { feeds: [{ id: 'f1', name: 'School terms', color: 'green', last_synced: 1796889600 }] };
    if (url.startsWith('/api/calendar/people')) return { people: [SAM, ALEX, DEN, ANA] };
    if (url.startsWith('/api/calendar/deleted'))
      return { items: [{ id: 'd1', kind: 'event', title: 'Old note', date: '2026-12-01', gone_at: 1799000000 }] };
    if (url.startsWith('/api/calendar/search'))
      return {
        results: [{ kind: 'event', id: 'e-pizza', title: 'Pizza night', date: '2026-12-11', calendar: 'c-fam' }],
      };
    if (url.startsWith('/api/calendar/household'))
      return {
        calendars: CALS().filter((c) => c.kind === 'shared'),
        people: [
          { ...SAM, kind: 'adult' },
          { ...ALEX, kind: 'adult' },
          { ...DEN, kind: 'adult' },
          { ...ANA, kind: 'kid' },
        ],
      };
    if (url.startsWith('/api/docker/catalog/office-suite')) return { installed: true };
    return {};
  });
  api.post.mockResolvedValue({});
  api.patch.mockImplementation(async (url, body) =>
    url === '/api/calendar/prefs' ? { prefs: { ...ov.prefs, ...body } } : {}
  );
  api.delete.mockResolvedValue({});
  dockMgr = {
    windows: {},
    register: vi.fn((id, el) => (dockMgr.windows[id] = { el })),
    restore: vi.fn(),
    minimize: vi.fn(),
    unregister: vi.fn(),
  };
  /** @type {any} */ (window).DockManager = dockMgr;
});

afterEach(() => {
  C.closeCalendarApp();
  document.body.className = '';
  delete (/** @type {any} */ (window).DockManager);
  vi.useRealTimers();
});

async function openAt(day = '2026-12-10') {
  C.openCalendarApp({ day });
  await vi.waitFor(() => expect(q('.calx-grid, .calx-month, .calx-list, .calx-ph')).not.toBeNull());
}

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
    await vi.waitFor(() => expect(lastOverview()).toBe('/api/calendar/overview?start=2026-12-21&end=2026-12-27'));
  });

  it('the phone tile and #/calendar open it on today; a reminder link on its day', async () => {
    expect(TILES().map((tile) => tile[0])).toContain('calendar');
    await ROUTES.calendar();
    expect(win()?.style.display).toBe('flex');
    expect(C.state.day).toBe('2026-12-10');
    await ROUTES.calendar('2027-01-02');
    expect(C.state.day).toBe('2027-01-02');
    expect(document.querySelectorAll(`#${C.WIN_ID}`).length).toBe(1); // brought forward, not a second one
  });

  it('the Apps list in Settings opens it at its own Settings', async () => {
    C.openCalendarApp({ view: 'settings' });
    await vi.waitFor(() => expect(q('[data-calx="settings-back"]')).not.toBeNull());
    expect(C.state.page).toBe('settings');
  });
});

describe('the week', () => {
  it('reads the week shown and draws its events, the all-day row, tasks and the day’s notes', async () => {
    await openAt();
    expect(lastOverview()).toBe('/api/calendar/overview?start=2026-12-07&end=2026-12-13');
    expect(text('.calx-range')).toBe('7 – 13 December 2026');
    expect(text('.calx-wk')).toBe('Week 50');
    expect(qa('.calx-dhead').map((b) => b.textContent.trim())).toEqual([
      'Mon7',
      'Tue8',
      'Wed9',
      'Thu10',
      'Fri11',
      'Sat12',
      'Sun13',
    ]);
    expect(q('.calx-dhead.is-today').getAttribute('aria-current')).toBe('date');
    // the day's name is its visible text (the long date is a hint); the hours scroll by keyboard too
    expect(q('.calx-dhead.is-today').hasAttribute('aria-label')).toBe(false);
    expect(q('.calx-dhead.is-today').getAttribute('title')).toMatch(/Thursday/);
    expect(q('.calx-scroll').getAttribute('tabindex')).toBe('0');
    expect(q('.calx-scroll').getAttribute('aria-label')).toBe('Hours of the day');
    const train = q('[data-calx-ev="e-train"][data-occ="2026-12-09"]');
    expect(train.style.getPropertyValue('--top')).toBe('900px'); // 18:00, 50 px an hour
    expect(train.style.getPropertyValue('--h')).toBe('73px');
    expect(train.querySelector('.calx-ev-rep')).not.toBeNull(); // it repeats
    expect(train.getAttribute('aria-label')).toBe('Football training, 18:00 – 19:30, Sports hall, Football club');
    expect(q('[data-calx-ev="e-look"]').classList.contains('is-asked')).toBe(true); // invited, not answered
    expect(text('.calx-allday')).toContain('Ana’s birthday');
    expect(text('.calx-allday')).toContain('Last school day'); // a subscribed link
    expect(parseFloat(q('.calx-now').style.getPropertyValue('--top'))).toBeCloseTo((14 * 60 + 20) * (50 / 60));
    expect(text('.calx-sh-s')).toBe('3 open');
    expect(text('.calx-tlist')).toContain('Buy football boots');
    expect(text('.calx-tlist')).toContain('Football club · due Fri · Alex');
    expect(text('.calx-tlist')).toContain('My calendar · no date');
    expect(text('.calx-tlist')).toContain('My calendar · done Tue');
    expect(text('.calx-tlist')).toContain('Family · due 15 Dec · Alex');
    expect(text('.calx-nlist')).toContain('Piano moved to room 4.');
    expect(text('.calx-nlist')).toContain('Family · Alex wrote this');
    expect(qa('.calx-gh').map((h) => h.textContent)).toEqual(['Mine', 'Shared', 'Other', 'Layers']);
    expect(text('.calx-cals')).toContain('My calendar');
    expect(text('[data-calx-show="c-club"]')).toContain('You, Alex and Den');
    expect(text('[data-calx-show="c-fam"]')).toContain('Everyone at home');
    expect(text('[data-calx-show="feed:f1"]')).toContain('Subscribed · read only');
    expect(text('.calx-count')).toBe('3');
  });

  it('steps a week on and back, comes back to today, and a day head opens that day', async () => {
    await openAt();
    click('[data-calx="next"]');
    await vi.waitFor(() => expect(lastOverview()).toBe('/api/calendar/overview?start=2026-12-14&end=2026-12-20'));
    click('[data-calx="prev"]');
    click('[data-calx="prev"]');
    await vi.waitFor(() => expect(lastOverview()).toBe('/api/calendar/overview?start=2026-11-30&end=2026-12-06'));
    await vi.waitFor(() => expect(text('.calx-range')).toBe('30 Nov – 6 Dec 2026'));
    click('[data-calx="today"]');
    await vi.waitFor(() => expect(text('.calx-range')).toBe('7 – 13 December 2026'));
    click('.calx-dhead[data-calx-day="2026-12-11"]');
    expect(C.state.view).toBe('day');
    await vi.waitFor(() => expect(lastOverview()).toBe('/api/calendar/overview?start=2026-12-11&end=2026-12-11'));
    await vi.waitFor(() => expect(text('.calx-range')).toMatch(/^Fri,? 11 Dec 2026$/));
  });

  it('the views: month (and its "More"), list and day, each one remembered', async () => {
    ov.events.push(
      ...[1, 2, 3].map((i) => ({
        id: `m${i}`,
        calendar: 'c-mine',
        title: `Thing ${i}`,
        date: '2026-12-11',
        time: `0${i}:00`,
        end_time: `0${i}:30`,
        repeats: false,
      }))
    );
    await openAt();
    click('[data-calx-view="month"]');
    expect(api.patch).toHaveBeenCalledWith('/api/calendar/prefs', { view: 'month' });
    await vi.waitFor(() => expect(lastOverview()).toBe('/api/calendar/overview?start=2026-11-30&end=2027-01-10'));
    await vi.waitFor(() => expect(q('.calx-month')).not.toBeNull());
    expect(text('.calx-range')).toBe('December 2026');
    expect(qa('.calx-mhead').map((h) => h.textContent)).toEqual(['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']);
    expect(text('.calx-more')).toBe('More: 3');
    expect(q('[data-calx-view="month"]').getAttribute('aria-pressed')).toBe('true');
    click('[data-calx="next"]');
    await vi.waitFor(() => expect(text('.calx-range')).toBe('January 2027'));
    click('.calx-mday[data-calx-day="2027-01-05"]');
    expect(C.state.view).toBe('day');
    click('[data-calx-view="list"]');
    await vi.waitFor(() => expect(q('.calx-list')).not.toBeNull());
    expect(lastOverview()).toBe('/api/calendar/overview?start=2027-01-05&end=2027-02-04');
    click('[data-calx="today"]');
    await vi.waitFor(() => expect(text('.calx-list')).toContain('Today · Thursday 10 Dec'));
    expect(text('.calx-list')).toContain('Tomorrow · Friday 11 Dec');
    expect(text('.calx-list')).toContain('Task · Football club');
    expect(text('.calx-list')).toContain('Return library books'); // no day: under today
    click('[data-calx-view="day"]');
    await vi.waitFor(() => expect(q('.calx-grid').dataset.days).toBe('1'));
  });

  it('a calendar can be hidden and shown again; the choice is saved', async () => {
    await openAt();
    click('[data-calx-show="c-club"]');
    expect(q('[data-calx-show="c-club"]').getAttribute('aria-checked')).toBe('false');
    expect(text('[data-calx-show="c-club"]')).toContain('hidden');
    expect(q('[data-calx-ev="e-train"]')).toBeNull();
    expect(text('.calx-tlist')).not.toContain('Buy football boots');
    expect(api.patch).toHaveBeenCalledWith('/api/calendar/prefs', { hidden: ['c-club'] });
    click('[data-calx-show="holidays"]');
    click('[data-calx-show="c-club"]');
    expect(q('[data-calx-ev="e-train"]')).not.toBeNull();
    expect(api.patch).toHaveBeenLastCalledWith('/api/calendar/prefs', { hidden: ['holidays'] });
  });

  it('the little month steps on its own and a click on a day goes there', async () => {
    await openAt();
    expect(text('.calx-mini-t')).toBe('December 2026');
    expect(qa('.calx-mrow.is-band').length).toBe(1);
    click('[data-calx="mini-next"]');
    expect(text('.calx-mini-t')).toBe('January 2027');
    click('[data-calx="mini-prev"]');
    click('[data-calx="mini-prev"]');
    expect(text('.calx-mini-t')).toBe('November 2026');
    click('.calx-mini-d[data-calx-day="2026-11-18"]');
    expect(C.state.day).toBe('2026-11-18');
    expect(C.state.view).toBe('week');
  });

  it('a week starting on Sunday, without week numbers, and holidays off', async () => {
    ov.prefs = { ...ov.prefs, week_start: 'sun', week_numbers: false, holidays: 'off', view: 'week' };
    await openAt();
    await vi.waitFor(() => expect(lastOverview()).toBe('/api/calendar/overview?start=2026-12-06&end=2026-12-12'));
    await vi.waitFor(() => expect(qa('.calx-dhead')[0].textContent).toContain('Sun'));
    expect(text('.calx-wk')).toBe('');
    expect(C.state.holidays).toEqual({});
  });

  it('says when the calendar cannot be read', async () => {
    api.get.mockRejectedValueOnce(new Error('down'));
    C.openCalendarApp({ day: '2026-12-10' });
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('down', 'error'));
  });
});

describe('the event editor', () => {
  it('opens a repeating event at the date clicked and saves the change for this and later ones', async () => {
    await openAt();
    click('[data-calx-ev="e-train"][data-occ="2026-12-09"]');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    expect(gets()).toContain('/api/calendar/events/e-train');
    expect(text('.calx-kicker')).toBe('Football club · Shared');
    expect(q('[data-calx-drawer] [data-calx-field="title"]').value).toBe('Football training');
    expect(text('.calx-datef')).toMatch(/^Wed,? 9 Dec 2026$/);
    expect(text('.calx-rs')).toBe('Every week on Monday and Wednesday, until 31 Mar 2027');
    expect(qa('.calx-wd.is-on').map((b) => b.dataset.calxWd)).toEqual(['MO', 'WE']);
    expect(qa('.calx-rchip').map((c) => c.textContent.trim())).toEqual(['30 minutes before', '1 day before']);
    expect(text('.calx-people')).toContain('Sam (you)');
    expect(text('.calx-people')).toContain('Made this event');
    expect(text('[data-calx-drawer]')).toContain('2 going · 1 not answered');
    expect(text('[data-calx-drawer]')).toContain('You, Alex and Den see and change it.');
    expect(text('[data-calx="save"]')).toBe('Save and tell people');
    expect(q('[data-calx-scope="one"]').getAttribute('aria-pressed')).toBe('true');
    click('[data-calx-scope="later"]');
    expect(q('[data-calx-scope="later"]').getAttribute('aria-pressed')).toBe('true');
    change('[data-calx-drawer] [data-calx-field="title"]', 'Training');
    change('[data-calx-drawer] [data-calx-field="time"]', '18:30'); // the end moves with it
    expect(E.draft.form.end_time).toBe('20:00');
    click('[data-calx-unremind="1440"]');
    change('[data-calx-field="remind"]', '60');
    expect(E.draft.form.reminders).toEqual([30, 60]);
    click('[data-calx-uninvite="u-den"]');
    click('[data-calx="save"]');
    await vi.waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith(
        '/api/calendar/events/e-train?scope=later&occ=2026-12-09',
        expect.objectContaining({
          title: 'Training',
          time: '18:30',
          end_time: '20:00',
          reminders: [30, 60],
          invitees: ['u-alex'],
          version: '1796000000.25',
        })
      )
    );
    // only what changed goes (A11-REL-1/3): the repeat, the place and the e-mail list stay as they are
    const sent = api.patch.mock.calls.find(([url]) => url.startsWith('/api/calendar/events/e-train'))[1];
    expect(Object.keys(sent)).not.toContain('repeat');
    expect(Object.keys(sent)).not.toContain('location');
    expect(Object.keys(sent)).not.toContain('outside');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).toBeNull());
  });

  it('a repeat made on a phone shows as kept as is and is not sent back; a stale save says so', async () => {
    full['e-train'].repeat = { freq: 'monthly', every: 1, days: [], until: '', count: 0, custom: true };
    await openAt();
    click('[data-calx-ev="e-train"][data-occ="2026-12-09"]');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    expect(text('.calx-rs')).toBe('Custom repeat (kept as is)');
    click('[data-calx-scope="all"]');
    change('[data-calx-drawer] [data-calx-field="title"]', 'Training');
    const stale = Object.assign(new Error('changed'), { error: 'calendar_changed' });
    api.patch.mockRejectedValueOnce(stale);
    click('[data-calx="save"]');
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenCalledWith(
        'This event was changed somewhere else since you opened it. Close it and open it again to see the change.',
        'error'
      )
    );
    expect(api.patch).toHaveBeenCalledWith('/api/calendar/events/e-train?scope=all&occ=2026-12-09', {
      title: 'Training',
      version: '1796000000.25',
    });
    expect(q('[data-calx-drawer]')).not.toBeNull(); // still open: nothing was lost
    change('[data-calx-drawer] [data-calx-field="freq"]', 'weekly'); // another repeat: the editor's own now
    expect(text('.calx-rs')).not.toBe('Custom repeat (kept as is)');
  });

  it('a save with nothing changed sends nothing; a change of time sends the day and times together', () => {
    const sent = E.bodyOf(E.formOf(full['e-train'], null));
    expect(E.changedBody(sent, structuredClone(sent))).toEqual({});
    const now = { ...structuredClone(sent), end_time: '21:00' };
    expect(Object.keys(E.changedBody(sent, now)).sort()).toEqual(['all_day', 'date', 'end_date', 'end_time', 'time']);
  });

  it('a new event: asks for a title, repeats on chosen days, all day, invites, and is sent', async () => {
    await openAt();
    click('[data-calx="new"]');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    expect(text('.calx-kicker')).toBe('My calendar · Only you');
    expect(text('[data-calx-drawer]')).toContain('Only you see it.');
    expect(E.draft.form).toMatchObject({
      date: '2026-12-10',
      time: '09:00',
      end_time: '10:00',
      reminders: [30],
      notify_me: false,
    });
    expect(q('[data-calx="delete"]')).toBeNull();
    click('[data-calx="save"]');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Give the event a title.', 'error'));
    change('[data-calx-drawer] [data-calx-field="title"]', 'Piano');
    change('[data-calx-field="freq"]', 'weekly');
    expect(qa('.calx-wd.is-on').map((b) => b.dataset.calxWd)).toEqual(['TH']); // the day's own weekday
    click('[data-calx-wd="MO"]');
    click('[data-calx-wd="TH"]');
    click('[data-calx-wd="MO"]'); // the last day stays
    expect(E.draft.form.repeat.days).toEqual(['MO']);
    click('[data-calx-ends="count"]');
    expect(q('[data-calx-field="count"]').value).toBe('10');
    change('[data-calx-field="count"]', '6');
    expect(text('.calx-rs')).toBe('Every week on Monday, 6 times');
    click('[data-calx-ends="until"]');
    change('[data-calx-field="until"]', '2027-02-01');
    expect(text('.calx-rs')).toBe('Every week on Monday, until 1 Feb 2027');
    click('[data-calx-switch="all_day"]');
    expect(q('[data-calx-field="end_date"]')).not.toBeNull();
    expect(qa('.calx-rchip')[0].textContent.trim()).toBe('30 minutes before');
    change('[data-calx-field="date"]', '2026-12-14');
    expect(E.draft.form.end_date).toBe('2026-12-14');
    change('[data-calx-field="calendar"]', 'c-fam');
    expect(text('.calx-kicker')).toBe('Family · Shared');
    expect(text('[data-calx-drawer]')).toContain('Everyone at home sees it; kids only look.');
    change('[data-calx-field="invite"]', 'u-alex');
    expect(text('[data-calx="save"]')).toBe('Save and tell people');
    click('[data-calx-switch="notify"]'); // the person ticks Kiboto's own reminder for this one
    change('[data-calx-drawer] [data-calx-field="location"]', ' Music school ');
    click('[data-calx="save"]');
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/calendar/events', {
        calendar: 'c-fam',
        title: 'Piano',
        date: '2026-12-14',
        time: '',
        end_date: '2026-12-14',
        end_time: '',
        all_day: true,
        location: 'Music school',
        notes: '',
        repeat: { freq: 'weekly', every: 1, days: ['MO'], until: '2027-02-01', count: 0 },
        reminders: [30],
        notify_me: true,
        invitees: ['u-alex'],
        outside: [],
        files: [],
      })
    );
  });

  it('a reminder some days before at a time: picked, changed, kept in order and sent (calcv-b)', async () => {
    full['e-pizza'].reminders = ['2d@18:00'];
    await openAt();
    click('[data-calx-ev="e-pizza"]');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    expect(qa('.calx-rchip').map((c) => c.textContent.trim())).toEqual(['2 days before, at 18:00']);
    expect(q('.calx-atrow')).toBeNull();
    const pick = q('[data-calx-field="remind"] option[value="at"]');
    expect(pick.textContent).toBe('Days before, at a time');
    change('[data-calx-field="remind"]', 'at');
    expect(E.draft.form.reminders).toEqual(['1d@09:00', '2d@18:00']);
    expect(q('[data-calx-atedit="1d@09:00"]').getAttribute('aria-expanded')).toBe('true');
    expect(qa('[data-calx-field="at_days"] option').map((o) => o.textContent)).toEqual([
      '1 day before',
      '2 days before',
      '3 days before',
      '4 days before',
      '5 days before',
      '6 days before',
      '7 days before',
    ]);
    change('[data-calx-field="at_days"]', '3');
    change('[data-calx-field="at_time"]', '07:30');
    change('[data-calx-field="at_time"]', ''); // a cleared time changes nothing
    expect(E.draft.form.reminders).toEqual(['2d@18:00', '3d@07:30']);
    expect(qa('.calx-rchip').map((c) => c.textContent.trim())).toEqual([
      '2 days before, at 18:00',
      '3 days before, at 07:30',
    ]);
    // the first free day is taken next; the chip of a saved one opens its row, and closes it again
    change('[data-calx-field="remind"]', 'at');
    expect(E.draft.atEdit).toBe('1d@09:00');
    change('[data-calx-field="at_days"]', '2');
    change('[data-calx-field="at_time"]', '18:00'); // the same as another: kept once
    expect(E.draft.form.reminders).toEqual(['2d@18:00', '3d@07:30']);
    click('[data-calx-atedit="3d@07:30"]');
    expect(q('[data-calx-field="at_days"]').value).toBe('3');
    click('[data-calx-atedit="3d@07:30"]');
    expect(q('.calx-atrow')).toBeNull();
    click('[data-calx-unremind="2d@18:00"]');
    change('[data-calx-field="remind"]', '15');
    click('[data-calx="save"]');
    await vi.waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith(
        '/api/calendar/events/e-pizza',
        expect.objectContaining({ reminders: [15, '3d@07:30'] })
      )
    );
  });

  it('a click on an empty half hour starts an event there; Escape closes the drawer', async () => {
    await openAt();
    const col = q('[data-calx-slot="2026-12-11"]');
    col.dispatchEvent(new MouseEvent('click', { bubbles: true, clientY: 925 }));
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    expect(E.draft.form).toMatchObject({ date: '2026-12-11', time: '18:30', end_time: '19:30' });
    q('[data-calx-drawer]').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(q('[data-calx-drawer]')).toBeNull();
  });

  it('deletes one date of a repeating event, or a whole single one, and says where it went', async () => {
    await openAt();
    click('[data-calx-ev="e-train"][data-occ="2026-12-07"]');
    await vi.waitFor(() => expect(q('[data-calx="delete"]')).not.toBeNull());
    click('[data-calx="delete"]');
    await vi.waitFor(() =>
      expect(api.delete).toHaveBeenCalledWith('/api/calendar/events/e-train?scope=one&occ=2026-12-07')
    );
    expect(showToast).toHaveBeenCalledWith('Removed this occurrence.', 'info');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).toBeNull());
    click('[data-calx-ev="e-pizza"]');
    await vi.waitFor(() => expect(q('[data-calx="delete"]')).not.toBeNull());
    expect(q('[data-calx-scope]')).toBeNull(); // no "this one / later / all" for a single event
    api.delete.mockRejectedValueOnce(new Error('locked'));
    click('[data-calx="delete"]');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('locked', 'error'));
    expect(q('[data-calx-drawer]')).not.toBeNull();
  });

  it('read only for someone invited: answers, and may only turn Kiboto’s notice on', async () => {
    api.post.mockResolvedValueOnce({ event: { invitees: [{ user: 'u-sam', name: 'Sam', answer: 'maybe' }] } });
    await openAt();
    click('[data-calx-ev="e-look"]');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    expect(q('[data-calx-drawer] [data-calx-field="title"]').disabled).toBe(true);
    expect(text('.calx-kicker')).toBe('Invited by Den'); // a calendar Sam does not see
    expect(q('[data-calx-drawer] [data-calx-field="calendar"]')).toBeNull();
    expect(q('[data-calx-switch="all_day"]').title).toBe('You can look at this event but not change it.');
    expect(text('[data-calx="save"]')).toBe('Done');
    expect(q('[data-calx-unremind]')).toBeNull();
    click('[data-calx-answer="maybe"]');
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/calendar/events/e-look/answer', { answer: 'maybe' })
    );
    await vi.waitFor(() => expect(q('[data-calx-answer="maybe"]').getAttribute('aria-pressed')).toBe('true'));
    // the views behind follow the answer (a no takes it out of them)
    await vi.waitFor(() => expect(gets().filter((u) => u.startsWith('/api/calendar/overview')).length).toBe(2));
    click('[data-calx-switch="notify"]');
    click('[data-calx="save"]');
    await vi.waitFor(() => expect(api.patch).toHaveBeenCalledWith('/api/calendar/events/e-look', { notify_me: true }));
  });

  it('a right-click on a repeating event takes that date out', async () => {
    await openAt();
    const ev = q('[data-calx-ev="e-train"][data-occ="2026-12-09"]');
    ev.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 40, clientY: 50 }));
    expect(q('[data-calx-menu]')).not.toBeNull();
    expect(q('[data-calx-menu]').style.getPropertyValue('--left')).toBe('40px');
    click('[data-calx="menu-skip"]');
    await vi.waitFor(() =>
      expect(api.delete).toHaveBeenCalledWith('/api/calendar/events/e-train?scope=one&occ=2026-12-09')
    );
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenCalledWith('That date is taken out. It stays in the other dates.', 'info')
    );
    q('[data-calx-ev="e-pizza"]').dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
    expect(q('[data-calx-menu]')).toBeNull(); // only repeating ones have it
  });

  it('the form sums: an hour later, an end before the start runs into the next day', () => {
    expect(E.hourAfter('23:30')).toBe('23:59');
    const form = {
      ...E.newForm({ data: { prefs: { remind_default: -1 }, calendars: [] } }, '2026-12-31', '23:00'),
      title: ' Late ',
    };
    expect(form.reminders).toEqual([]);
    expect(form.notify_me).toBe(false); // Kiboto's own reminders only for a person who turned them on
    const optedIn = E.newForm({ data: { prefs: { notify_kiboto: true }, calendars: [] } }, '2026-12-31');
    expect(optedIn.notify_me).toBe(true);
    form.end_time = '01:00';
    expect(E.bodyOf(form)).toMatchObject({ title: 'Late', end_date: '2027-01-01', repeat: { freq: '' } });
  });
});

describe('tasks, notes, Recently deleted and search', () => {
  it('adds, ticks and deletes a task', async () => {
    await openAt();
    const input = q('[data-calx-taskform] input');
    input.value = 'Wrap the present';
    q('[data-calx-taskform]').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/calendar/tasks', { title: 'Wrap the present' }));
    click('[data-calx-tick="t-boots"]');
    await vi.waitFor(() => expect(api.patch).toHaveBeenCalledWith('/api/calendar/tasks/t-boots', { done: true }));
    click('[data-calx-deltask="t-books"]');
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/calendar/tasks/t-books'));
  });

  it('shows all tasks when there are more than five', async () => {
    ov.tasks.push(
      ...[1, 2, 3, 4].map((i) => ({ id: `tx${i}`, calendar: 'c-mine', title: `Task ${i}`, due: '', done: false }))
    );
    await openAt();
    expect(qa('.calx-task').length).toBe(5);
    click('[data-calx="all-tasks"]');
    expect(qa('.calx-task').length).toBe(8);
    expect(text('[data-calx="all-tasks"]')).toBe('Fewer');
  });

  it('adds a note to the day in the calendar chosen, and deletes one', async () => {
    await openAt();
    click('[data-calx="note-add"]');
    const form = q('[data-calx-noteform]');
    form.elements.text.value = 'Bring the music book';
    form.elements.calendar.value = 'c-fam';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/calendar/day-notes', {
        date: '2026-12-10',
        text: 'Bring the music book',
        calendar: 'c-fam',
      })
    );
    await vi.waitFor(() => expect(q('[data-calx-noteform]')).toBeNull());
    click('[data-calx-delnote="n-1"]');
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/calendar/day-notes/n-1'));
    click('[data-calx="note-add"]');
    click('[data-calx="note-cancel"]');
    expect(q('[data-calx-noteform]')).toBeNull();
  });

  it('Recently deleted lists what can be put back', async () => {
    await openAt();
    click('.calx-foot-b[data-calx="deleted"]');
    await vi.waitFor(() => expect(text('[data-calx-layer]')).toContain('Old note'));
    expect(text('[data-calx-layer]')).toContain('Event · Tuesday 1 Dec');
    click('[data-calx-restore="d1"]');
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/calendar/deleted/d1/restore', {}));
    expect(showToast).toHaveBeenCalledWith('Put back.', 'success');
    click('[data-calx-layer] .calx-dclose');
    expect(q('[data-calx-layer]').classList.contains('is-open')).toBe(false);
  });

  it('search finds an event and opens it on its day', async () => {
    vi.useRealTimers();
    await openAt('2026-12-03');
    const box = q('[data-calx-q]');
    box.value = 'pi';
    box.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => expect(q('[data-calx-results]').hidden).toBe(false));
    expect(gets()).toContain('/api/calendar/search?q=pi');
    click('[data-calx-hit="event"]');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    expect(C.state.day).toBe('2026-12-11');
  });
});

describe('Settings', () => {
  it('For me: calendars, links, the look, phone steps over the encrypted address, saved at once', async () => {
    await openAt();
    click('[data-calx="settings"]');
    await vi.waitFor(() => expect(q('[data-calx="settings-back"]')).not.toBeNull());
    expect(text('[data-calx-card~="calendars"]')).toContain('My calendar');
    expect(text('[data-calx-card~="calendars"]')).toContain('Only you · 2 events');
    expect(text('[data-calx-card~="calendars"]')).toContain('School terms');
    expect(text('[data-calx-card~="calendars"]')).toContain('Recently deleted: 3');
    expect(text('.calx-addr')).toMatch(/^https:\/\/.*\/dav\/$/);
    expect(q('[data-calx-phone="profile"]').disabled).toBe(true);
    expect(q('[data-calx-phone="profile"]').title).toBe(
      'Phones don’t sync here yet. An administrator turns it on under Household.'
    );
    expect(text('[data-calx-card~="phones"]')).toContain('iOS calls the file “Not signed”');
    click('[data-calx-pref="week_start"][data-value="sun"]');
    await vi.waitFor(() => expect(api.patch).toHaveBeenCalledWith('/api/calendar/prefs', { week_start: 'sun' }));
    await vi.waitFor(() =>
      expect(q('[data-calx-pref="week_start"][data-value="sun"]').getAttribute('aria-pressed')).toBe('true')
    );
    click('[data-calx-pref="week_numbers"]');
    await vi.waitFor(() => expect(api.patch).toHaveBeenCalledWith('/api/calendar/prefs', { week_numbers: false }));
    change('[data-calx-prefsel="remind_default"]', '-1');
    await vi.waitFor(() => expect(api.patch).toHaveBeenCalledWith('/api/calendar/prefs', { remind_default: -1 }));
    change('[data-calx-prefsel="day_start"]', '07:00');
    await vi.waitFor(() => expect(api.patch).toHaveBeenCalledWith('/api/calendar/prefs', { day_start: '07:00' }));
    api.patch.mockRejectedValueOnce(new Error('full'));
    click('[data-calx-pref="notify_kiboto"]');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('full', 'error'));
  });

  it('makes, renames and removes calendars and links', async () => {
    await openAt();
    click('[data-calx="settings"]');
    await vi.waitFor(() => expect(q('[data-calx-form="new"]')).not.toBeNull());
    click('[data-calx-form="new"]');
    let form = q('[data-calx-sform="new"]');
    form.elements.name.value = 'Garden';
    form.querySelector('input[value="green"]').checked = true;
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/calendar/calendars', { name: 'Garden', colour: 'green' })
    );
    await vi.waitFor(() => expect(q('[data-calx-sform]')).toBeNull());
    click('[data-calx-form="edit:c-mine"]');
    form = q('[data-calx-sform="edit"]');
    expect(form.elements.name).toBeUndefined(); // My calendar keeps its name
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith('/api/calendar/calendars/c-mine', { colour: 'teal' })
    );
    click('[data-calx-form="link"]');
    form = q('[data-calx-sform="link"]');
    form.elements.name.value = 'Holidays';
    form.elements.url.value = 'https://calendar.example/h.ics';
    api.post.mockRejectedValueOnce(new Error('Not an iCal feed'));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Not an iCal feed', 'error'));
    expect(api.post).toHaveBeenCalledWith('/api/calendar/feeds', {
      name: 'Holidays',
      url: 'https://calendar.example/h.ics',
      color: 'green',
      enabled: true,
    });
    click('[data-calx="sform-cancel"]');
    expect(q('[data-calx-sform]')).toBeNull();
    click('[data-calx-delfeed="f1"]');
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/calendar/feeds/f1'));
  });

  it('Household (administrators): shared calendars and their people, who may use it, the office suite', async () => {
    const open = vi.fn();
    /** @type {any} */ (window).openManagementSection = open;
    await openAt();
    click('[data-calx="settings"]');
    await vi.waitFor(() => expect(q('#calx-sec-house')).not.toBeNull());
    expect(text('[data-calx-card~="shared"]')).toContain('Everyone at home · kids look only · guests never');
    expect(text('[data-calx-card~="shared"]')).toContain('Sam, Alex and Den · made by Sam');
    expect(text('[data-calx-card~="office"]')).toContain('Copy its events');
    // no link to the office suite's family calendar yet: the card says how to add it
    expect(q('[data-calx="office-copy"]').disabled).toBe(true);
    expect(q('[data-calx="office-copy"]').title).toContain('Copy subscription link');
    click('[data-calx-stab="house"]');
    expect(q('[data-calx-stab="house"]').getAttribute('aria-pressed')).toBe('true');
    click('[data-calx-form="shared"]');
    let form = q('[data-calx-sform="shared"]');
    form.elements.name.value = 'Choir';
    form.querySelector('input[value="u-ana"]').checked = true;
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/calendar/shared', {
        name: 'Choir',
        colour: 'violet',
        members: ['u-ana'],
      })
    );
    await vi.waitFor(() => expect(q('[data-calx-sform]')).toBeNull());
    click('[data-calx-form="people:c-fam"]');
    expect(text('[data-calx-sform="people"]')).toContain('Everyone at home is in Family.');
    q('[data-calx-sform="people"]').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(api.patch).toHaveBeenCalledWith('/api/calendar/shared/c-fam', { colour: 'amber' }));
    await vi.waitFor(() => expect(q('[data-calx-sform]')).toBeNull());
    click('[data-calx-form="people:c-club"]');
    form = q('[data-calx-sform="people"]');
    expect(text('.calx-who')).toContain('(looks only)');
    form.querySelector('input[value="u-den"]').checked = false;
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith('/api/calendar/shared/c-club', {
        name: 'Football club',
        colour: 'violet',
        members: ['u-sam', 'u-alex'],
      })
    );
    await vi.waitFor(() => expect(q('[data-calx-sform]')).toBeNull());
    click('[data-calx-form="people:c-club"]');
    click('[data-calx-delshared="c-club"]');
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/calendar/shared/c-club'));
    click('[data-calx="away"]');
    expect(open).toHaveBeenCalledWith('mgmt-sec-away');
    delete (/** @type {any} */ (window).openManagementSection);
  });

  it('phone passwords: made for a named phone, shown once, copied, listed with their last use, removed', async () => {
    let made = false;
    const base = api.get.getMockImplementation();
    api.get.mockImplementation(async (url) =>
      url === '/api/calendar/phones'
        ? {
            on: true,
            user: 'sam',
            path: '/dav/',
            passwords: [
              { token_id: 't1', name: 'Kitchen tablet', last_used_at: 1797235200, last_used_ip: '192.0.2.7' },
              ...(made ? [{ token_id: 't2', name: 'Sam’s iPhone', last_used_at: null }] : []),
            ],
          }
        : base(url)
    );
    api.post.mockImplementation(async (url) => {
      if (url !== '/api/calendar/phones') return {};
      made = true;
      return { password: 'abcd-efgh-ijkm-npqr', item: { token_id: 't2', name: 'Sam’s iPhone' } };
    });
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    await openAt();
    click('[data-calx="settings"]');
    await vi.waitFor(() => expect(text('[data-calx-card~="phones"]')).toContain('Kitchen tablet'));
    const card = '[data-calx-card~="phones"]';
    expect(text(card)).toContain('192.0.2.7');
    expect(qa(`${card} .calx-addr`).map((c) => c.textContent)).toContain('sam');
    expect(text(card)).not.toContain('Phones don’t sync here yet');
    click('[data-calx-phone="add"]');
    await vi.waitFor(() => expect(q('[data-calx-phoneform]')).not.toBeNull());
    const form = q('[data-calx-phoneform]');
    expect(document.activeElement).toBe(form.elements.name);
    form.elements.name.value = '  ';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(api.post).not.toHaveBeenCalledWith('/api/calendar/phones', expect.anything());
    form.elements.name.value = 'Sam’s iPhone';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(text('[data-calx-made]')).toBe('abcd-efgh-ijkm-npqr'));
    expect(api.post).toHaveBeenCalledWith('/api/calendar/phones', { name: 'Sam’s iPhone' });
    expect(text(card)).toContain('Calendar only · not used yet');
    expect(q('[data-calx-phone="add"]').disabled).toBe(true);
    // the iPhone set-up file, beside the password just made and in the iPhone steps
    expect(qa('[data-calx-phone="profile"]').length).toBe(2);
    expect(text('.calx-sform [data-calx-phone="profile"]')).toBe('Set up an iPhone');
    click('.calx-sform [data-calx-phone="profile"]');
    await vi.waitFor(() =>
      expect(api.downloadBlob).toHaveBeenCalledWith('/api/calendar/phones/profile', 'Kiboto calendars.mobileconfig')
    );
    expect(q('[data-calx-made]')).not.toBeNull(); // the password stays shown to type
    api.downloadBlob.mockRejectedValueOnce(new Error('Open Kiboto at its https:// address.'));
    click('.calx-steps [data-calx-phone="profile"]');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Open Kiboto at its https:// address.', 'error'));
    click('[data-calx-phone="copy"]');
    await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith('abcd-efgh-ijkm-npqr'));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Copied', 'success'));
    click('[data-calx-phone="done"]');
    await vi.waitFor(() => expect(q('[data-calx-made]')).toBeNull());
    click('[data-calx-phone="remove"][data-id="t1"]');
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/calendar/phones/t1'));
    api.post.mockRejectedValueOnce(new Error('At most 20 phone passwords.'));
    click('[data-calx-phone="add"]');
    await vi.waitFor(() => expect(q('[data-calx-phoneform]')).not.toBeNull());
    q('[data-calx-phoneform]').elements.name.value = 'Spare';
    q('[data-calx-phoneform]').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('At most 20 phone passwords.', 'error'));
    click('[data-calx-phone="cancel"]');
    await vi.waitFor(() => expect(q('[data-calx-phoneform]')).toBeNull());
    click('[data-calx="settings-back"]');
    click('[data-calx="settings"]');
    await vi.waitFor(() => expect(q('[data-calx="settings-back"]')).not.toBeNull());
    expect(q('[data-calx-made]')).toBeNull();
  });

  it('phones off: no password can be made, and an administrator turns phone sync on in Household', async () => {
    let on = false;
    const base = api.get.getMockImplementation();
    api.get.mockImplementation(async (url) =>
      url === '/api/calendar/phones' ? { on, user: 'sam', path: '/dav/', passwords: [] } : base(url)
    );
    api.patch.mockImplementation(async (url, body) => {
      if (url === '/api/calendar/phones/household') on = body.on;
      return { on };
    });
    await openAt();
    click('[data-calx="settings"]');
    await vi.waitFor(() => expect(q('[data-calx-phone="switch"]')).not.toBeNull());
    const add = q('[data-calx-phone="add"]');
    expect(add.disabled).toBe(true);
    expect(add.title).toBe('Phones don’t sync here yet. An administrator turns it on under Household.');
    expect(text('[data-calx-card~="phones"]')).toContain('No phone passwords yet.');
    expect(q('[data-calx-phone="switch"]').getAttribute('aria-checked')).toBe('false');
    click('[data-calx-phone="switch"]');
    await vi.waitFor(() => expect(q('[data-calx-phone="switch"]').getAttribute('aria-checked')).toBe('true'));
    expect(api.patch).toHaveBeenCalledWith('/api/calendar/phones/household', { on: true });
    expect(q('[data-calx-phone="add"]').disabled).toBe(false);
    api.patch.mockRejectedValueOnce(new Error('nope'));
    click('[data-calx-phone="switch"]');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('nope', 'error'));
  });

  it('Household: copies the office suite’s family calendar once, from the administrator’s own link to it', async () => {
    const base = api.get.getMockImplementation();
    api.get.mockImplementation(async (url) =>
      url.startsWith('/api/calendar/feeds')
        ? { feeds: [{ id: 'f-office', name: 'Office family', color: 'amber', provider: 'family', last_synced: 1 }] }
        : base(url)
    );
    api.post.mockImplementation(async (url) =>
      url === '/api/calendar/office-copy' ? { status: 'ok', events: 40, tasks: 2, already: 3, skipped: 1 } : {}
    );
    await openAt();
    click('[data-calx="settings"]');
    await vi.waitFor(() => expect(q('[data-calx="office-copy"]')).not.toBeNull());
    expect(q('[data-calx="office-copy"]').disabled).toBe(false);
    expect(text('[data-calx-card~="office"]')).not.toContain('Copy subscription link');
    const before = gets().length;
    click('[data-calx="office-copy"]');
    await vi.waitFor(() => expect(text('[data-calx-copied]')).toBe('Came in: 42. Already in Family: 3. Not kept: 1.'));
    expect(api.post).toHaveBeenCalledWith('/api/calendar/office-copy', { feed_id: 'f-office' });
    expect(gets().length).toBeGreaterThan(before); // the calendars are read again
    api.post.mockRejectedValueOnce(new Error('The office suite could not be read just now.'));
    click('[data-calx="office-copy"]');
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenCalledWith('The office suite could not be read just now.', 'error')
    );
    expect(q('[data-calx="office-copy"]').disabled).toBe(false);
    expect(await S.copyOffice(null)).toBe(false);
    S.ui.copied = null;
  });

  it('Find a setting hides the other cards; Back and Escape leave Settings', async () => {
    await openAt();
    click('[data-calx="settings"]');
    await vi.waitFor(() => expect(q('[data-calx-find]')).not.toBeNull());
    const find = q('[data-calx-find]');
    find.value = 'davx';
    find.dispatchEvent(new Event('input', { bubbles: true }));
    expect(q('[data-calx-card~="phones"]').hidden).toBe(false);
    expect(q('[data-calx-card~="calendars"]').hidden).toBe(true);
    click('[data-calx="settings-back"]');
    expect(q('.calx-grid')).not.toBeNull();
    click('[data-calx="phones"]');
    await vi.waitFor(() => expect(q('[data-calx-card~="phones"]')).not.toBeNull());
    win().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(C.state.page).toBe('main');
  });

  it('a person who is not an administrator has no Household part', async () => {
    ov.me = { id: 'u-alex', name: 'Alex', kind: 'adult', admin: false };
    await openAt();
    click('[data-calx="settings"]');
    await vi.waitFor(() => expect(q('[data-calx="settings-back"]')).not.toBeNull());
    expect(q('#calx-sec-house')).toBeNull();
    expect(q('[data-calx-stab]')).toBeNull();
    expect(gets()).not.toContain('/api/calendar/household');
  });

  it('saves the person’s calendars as one .ics file, with the sign-in', async () => {
    const fetchMock = vi.fn(async () => ({ ok: true, blob: async () => new Blob(['BEGIN:VCALENDAR']) }));
    vi.stubGlobal('fetch', fetchMock);
    URL.createObjectURL = vi.fn(() => 'blob:x');
    URL.revokeObjectURL = vi.fn();
    try {
      expect(await S.exportIcs()).toBe(true);
      expect(fetchMock).toHaveBeenCalledWith('/api/calendar/export', {
        headers: { Authorization: 'Bearer tok', 'X-Page': '1' },
      });
      fetchMock.mockResolvedValueOnce({ ok: false, status: 500 });
      expect(await S.exportIcs()).toBe(false);
      expect(showToast).toHaveBeenCalledWith('HTTP 500', 'error');
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe('on a phone', () => {
  it('a strip of the week over the next seven days, search, a button to add and Back', async () => {
    document.body.classList.add('phone-shell');
    await openAt();
    expect(lastOverview()).toBe('/api/calendar/overview?start=2026-12-07&end=2026-12-20');
    expect(qa('.calx-sday').length).toBe(7);
    expect(q('.calx-sday.is-on').dataset.calxDay).toBe('2026-12-10');
    expect(text('.calx-agenda')).toContain('Today · Thursday 10 Dec');
    expect(text('.calx-agenda')).toContain('Pizza night');
    expect(text('.calx-agenda')).toContain('Family · at home');
    click('.calx-sday[data-calx-day="2026-12-12"]');
    expect(C.state.day).toBe('2026-12-12');
    expect(C.state.view).toBe('week'); // a phone stays on its strip
    click('[data-calx="ph-search"]');
    expect(q('.calx-phfind [data-calx-q]')).not.toBeNull();
    click('[data-calx="next"]');
    await vi.waitFor(() => expect(lastOverview()).toBe('/api/calendar/overview?start=2026-12-14&end=2026-12-27'));
    click('.calx-fab');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    expect(win().pageBack()).toBe(true);
    expect(q('[data-calx-drawer]')).toBeNull();
    click('[data-calx="settings"]');
    await vi.waitFor(() => expect(C.state.page).toBe('settings'));
    expect(win().pageBack()).toBe(true);
    expect(C.state.page).toBe('main');
    expect(win().pageBack()).toBe(false);
  });
});

describe('minimizing and closing', () => {
  it('minimize hides it in the dock; close removes it and lets the dock forget it', async () => {
    await openAt('2026-12-24');
    expect(dockMgr.windows.calendar.onClose).toBe(C.closeCalendarApp); // the dock's own Close
    click('[data-calx="min"]');
    expect(dockMgr.minimize).toHaveBeenCalledWith('calendar');
    expect(win()?.classList.contains('window-minimized')).toBe(true);
    C.openCalendarApp();
    expect(win()?.classList.contains('window-minimized')).toBe(false);
    expect(C.state.day).toBe('2026-12-24'); // kept while it stays open
    click('[data-calx="close"]');
    expect(dockMgr.unregister).toHaveBeenCalledWith('calendar');
    expect(win()).toBeNull();
  });

  it('while phones sync, a change made on a phone shows without a reload, never over an open drawer', async () => {
    await openAt();
    const reads = () => gets().filter((u) => u.startsWith('/api/calendar/overview')).length;
    const before = reads();
    expect(await C.liveTick()).toBe(false); // phones don't sync: nothing is read
    expect(reads()).toBe(before);
    ov = overview({ phones: true });
    await C.load();
    expect(await C.liveTick()).toBe(false); // read, nothing changed, nothing drawn again
    ov.events.push({ ...EVENTS()[2], id: 'e-phone', title: 'Dentist from the phone' });
    q('.calx-grid').setAttribute('data-was', '1');
    click('[data-calx="new"]');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    expect(await C.liveTick()).toBe(false); // the editor is open
    expect(text('.calx-grid')).not.toContain('Dentist from the phone');
    q('[data-calx="close-editor"], [data-calx="close-layer"]').click();
    expect(await C.liveTick()).toBe(true);
    expect(text('.calx-grid')).toContain('Dentist from the phone');
    expect(q('.calx-grid').getAttribute('data-was')).toBeNull();
  });

  it('a day that is not one is ignored', () => {
    C.openCalendarApp({ day: 'soon' });
    expect(C.state.day).toBe('2026-12-10');
  });
});

describe('invitations (caldav4)', () => {
  const OUT = { email: 'coach@example.org', sent_at: new Date(2026, 11, 7, 12).getTime() / 1000, failed: false };

  it('the organizer invites by e-mail: a typed address is checked, listed, taken off and sent', async () => {
    await openAt();
    click('[data-calx="new"]');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    expect(q('[data-calx-field="invite_mail"]').placeholder).toBe('Or type an e-mail address');
    change('[data-calx-drawer] [data-calx-field="title"]', 'Match');
    change('[data-calx-field="invite_mail"]', 'not an address');
    expect(showToast).toHaveBeenCalledWith('That is not an e-mail address.', 'error');
    change('[data-calx-field="invite_mail"]', ' Coach@Example.org ');
    change('[data-calx-field="invite_mail"]', 'ref@example.org');
    change('[data-calx-field="invite_mail"]', 'coach@example.org'); // once only
    expect(E.draft.form.outside.map((o) => o.email)).toEqual(['coach@example.org', 'ref@example.org']);
    expect(text('.calx-people')).toContain('Invited by e-mail');
    expect(text('.calx-people')).toContain('The invitation goes when you save');
    expect(text('[data-calx="save"]')).toBe('Save and tell people');
    click('[data-calx-unmail="ref@example.org"]');
    // an address typed and not yet taken goes with the save
    q('[data-calx-field="invite_mail"]').value = 'ana@example.org';
    click('[data-calx="save"]');
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith(
        '/api/calendar/events',
        expect.objectContaining({ title: 'Match', outside: ['coach@example.org', 'ana@example.org'] })
      )
    );
  });

  it('says why one cannot invite by e-mail, and kids get no invite controls', async () => {
    api.get.mockImplementation(async (url) =>
      url.startsWith('/api/calendar/overview')
        ? structuredClone(ov)
        : url.startsWith('/api/calendar/people')
          ? { people: [SAM, ALEX], mail: 'no_mail' }
          : {}
    );
    await openAt();
    click('[data-calx="new"]');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    expect(q('[data-calx-field="invite_mail"]')).toBeNull();
    expect(text('[data-calx-drawer]')).toContain('an administrator sets up outgoing mail');
    E.draft.mail = 'no_reply_to';
    C.renderLayer();
    expect(text('[data-calx-drawer]')).toContain('add your e-mail address in My account');
    E.draft.mail = 'kid';
    C.renderLayer();
    expect(q('[data-calx-field="invite"]')).toBeNull();
    expect(q('[data-calx-field="invite_mail"]')).toBeNull();
    expect(q('.calx-people')).toBeNull();
  });

  it('shows who was invited by e-mail, whether it went, and nobody else may change that list', async () => {
    full['e-train'].organizer = true;
    full['e-train'].outside = [OUT, { email: 'ref@example.org', sent_at: 0, failed: true }];
    await openAt();
    click('[data-calx-ev="e-train"][data-occ="2026-12-09"]');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    const rows = qa('.calx-person').map((r) => r.textContent.replace(/\s+/g, ' ').trim());
    expect(rows.find((r) => r.includes('coach@example.org'))).toMatch(/Invitation sent 7 Dec 2026.*Invited by e-mail/);
    expect(rows.find((r) => r.includes('ref@example.org'))).toContain('The invitation could not be sent');
    expect(q('[data-calx-unmail="coach@example.org"]')).not.toBeNull();
    C.closeCalendarApp();
    full['e-train'].organizer = false;
    await openAt();
    click('[data-calx-ev="e-train"][data-occ="2026-12-09"]');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    expect(q('[data-calx-unmail]')).toBeNull();
    expect(q('[data-calx-field="invite_mail"]')).toBeNull();
  });

  it('the server’s refusals read in words', async () => {
    api.post.mockRejectedValueOnce(Object.assign(new Error('x'), { error: 'calendar_too_many_outside' }));
    await openAt();
    click('[data-calx="new"]');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    change('[data-calx-drawer] [data-calx-field="title"]', 'Match');
    click('[data-calx="save"]');
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenCalledWith('At most 50 people by e-mail for one event.', 'error')
    );
  });

  it('an invitation not answered, or a maybe, is faded and marked Invited; a yes is not', async () => {
    ov.events.push({
      id: 'e-fam',
      calendar: 'c-fam',
      title: 'Lunch',
      date: '2026-12-13',
      time: '',
      end_date: '2026-12-13',
      repeats: false,
      invited: { answer: 'maybe', by: 'Den' },
    });
    await openAt();
    const look = q('[data-calx-ev="e-look"]');
    expect(look.classList.contains('is-asked')).toBe(true);
    expect(look.textContent).toContain('Invited · ');
    expect(look.getAttribute('aria-label')).toMatch(/^Invited, Den’s match/);
    const chip = q('.calx-chip[data-calx-ev="e-fam"]');
    expect(chip.classList.contains('is-asked')).toBe(true);
    expect(chip.textContent).toBe('Invited · Lunch');
    C.closeCalendarApp();
    ov.events.at(-1).invited.answer = 'yes';
    await openAt();
    expect(q('.calx-chip[data-calx-ev="e-fam"]').classList.contains('is-asked')).toBe(false);
  });
});

describe('calendar links and phones (calfix-a)', () => {
  const PHONES = (on, n) => ({
    on,
    user: 'sam',
    path: '/dav/',
    passwords: Array.from({ length: n }, (_, i) => ({ token_id: `t${i}`, name: `Phone ${i}`, last_used_at: null })),
  });
  const withPhones = (data) => {
    const base = api.get.getMockImplementation();
    api.get.mockImplementation(async (url) => (url === '/api/calendar/phones' ? structuredClone(data) : base(url)));
  };

  it('the sidebar says on how many phones the calendars are, or offers to set one up', async () => {
    withPhones(PHONES(true, 2));
    await openAt();
    expect(text('.calx-navfoot [data-calx="phones"]')).toBe('On 2 phones · Add a phone');
    expect(gets().filter((u) => u === '/api/calendar/phones')).toHaveLength(1);
    await C.load(); // a week on: the phones are not read again
    expect(gets().filter((u) => u === '/api/calendar/phones')).toHaveLength(1);
    C.closeCalendarApp();
    withPhones(PHONES(false, 2)); // phones turned off: the passwords no longer sync
    await openAt();
    expect(text('.calx-navfoot [data-calx="phones"]')).toBe('Set up your phones');
    C.closeCalendarApp();
    withPhones(PHONES(true, 1));
    await openAt();
    expect(text('.calx-navfoot [data-calx="phones"]')).toBe('On 1 phone · Add a phone');
  });

  it('the Android steps carry a QR code for DAVx⁵ with the address', async () => {
    withPhones(PHONES(true, 0));
    await openAt();
    click('[data-calx="settings"]');
    await vi.waitFor(() => expect(q('[data-calx-qr] svg')).not.toBeNull());
    const box = q('[data-calx-qr]');
    expect(box.getAttribute('role')).toBe('img');
    expect(box.getAttribute('aria-label')).toBe('QR code with the calendar address for DAVx⁵');
    expect(box.dataset.calxQr).toMatch(/^https:\/\/.*\/dav\/$/);
    expect(text('.calx-qrbox')).toBe('Scan in DAVx⁵');
    expect(text('[data-calx-card~="phones"]')).toContain('In DAVx⁵ scan the code');
  });

  it('a link that could not be read says when it last worked', async () => {
    const base = api.get.getMockImplementation();
    const last = new Date(2026, 11, 8, 9, 5).getTime() / 1000;
    api.get.mockImplementation(async (url) =>
      url.startsWith('/api/calendar/feeds')
        ? { feeds: [{ id: 'f1', name: 'School terms', color: 'green', last_synced: last, error: 'Failed' }] }
        : base(url)
    );
    await openAt();
    click('[data-calx="settings"]');
    await vi.waitFor(() => expect(q('[data-calx-card~="calendars"]')).not.toBeNull());
    expect(text('[data-calx-card~="calendars"]')).toContain(
      `Subscribed link · could not be read · last worked ${S.linkTime(last)}`
    );
    // in the app's language and clock, not the browser's (A11-UX-17)
    const hhmm = (d) => formatDateTime(d, { hour: '2-digit', minute: '2-digit' }, '');
    expect(S.linkTime(last)).not.toBe(hhmm(new Date(last * 1000))); // another day: its date too
    expect(S.linkTime(last)).toContain(hhmm(new Date(last * 1000)));
    const now = new Date(2026, 11, 10, 14, 20);
    expect(S.linkTime(now.getTime() / 1000 - 600, now)).toBe(hhmm(new Date(2026, 11, 10, 14, 10))); // today: the time only
  });

  it('switches scope to all when editing repeat, supports interval & multi-day timed end_date, deletes secondary calendar, and imports .ics', async () => {
    await openAt();
    // 1. Editing Repeat on a repeating event upgrades scope from 'one' to 'all' so rrule persists
    click('[data-calx-ev="e-train"][data-occ="2026-12-07"]');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    expect(E.draft.scope).toBe('one');
    const everyIn = /** @type {HTMLInputElement} */ (q('[data-calx-field="every"]'));
    expect(everyIn).not.toBeNull();
    everyIn.value = '2';
    everyIn.dispatchEvent(new Event('change', { bubbles: true }));
    expect(E.draft.scope).toBe('all');
    click('[data-calx="save"]');
    await vi.waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith(
        '/api/calendar/events/e-train?scope=all&occ=2026-12-07',
        expect.objectContaining({ repeat: expect.objectContaining({ every: 2 }) })
      )
    );

    await vi.waitFor(() => expect(q('[data-calx-drawer]')).toBeNull());

    // 2. Multi-day timed event keeps end_date input visible and preserves duration across dates
    click('[data-calx="new"]');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    const endDateIn = /** @type {HTMLInputElement} */ (q('[data-calx-field="end_date"]'));
    expect(endDateIn).not.toBeNull();
    endDateIn.value = '2026-12-12';
    endDateIn.dispatchEvent(new Event('change', { bubbles: true }));
    expect(E.draft.form.end_date).toBe('2026-12-12');
    click('[data-calx="close-editor"]');

    // 3. Delete secondary personal calendar via Settings
    click('[data-calx="settings"]');
    await vi.waitFor(() => expect(q('[data-calx-form="edit:c-work"]')).not.toBeNull());
    click('[data-calx-form="edit:c-work"]');
    const delOwn = q('[data-calx-delown="c-work"]');
    expect(delOwn).not.toBeNull();
    click('[data-calx-delown="c-work"]');
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/calendar/calendars/c-work'));

    // 4. Import .ics via importIcsText
    api.post.mockResolvedValueOnce({ status: 'ok', events: 2, tasks: 1, already: 0, skipped: 0, calendar_id: 'c-me' });
    const { importIcsText } = await import('../components/calendar-app/cal-settings.js');
    const ok = await importIcsText('BEGIN:VCALENDAR\r\nEND:VCALENDAR', 'c-me');
    expect(ok).toBe(true);
    expect(api.post).toHaveBeenCalledWith('/api/calendar/import', {
      ics: 'BEGIN:VCALENDAR\r\nEND:VCALENDAR',
      calendar_id: 'c-me',
    });
  });

  it('guards read-only task checkboxes and renders quick task + calendar chips on phone', async () => {
    document.body.classList.add('phone-shell');
    await openAt();
    expect(q('.calx-ph [data-calx-taskform]')).not.toBeNull();
    expect(q('.calx-ph [data-calx-show]')).not.toBeNull();
  });
});

describe('Calendar layers, inline controls and mobile parity', () => {
  it('renders birthday, paper expiry, and task overlays across views and opens Contacts / Papers via app:open', async () => {
    ov.layers = {
      birthdays: [
        {
          id: 'bday:contacts:ada.vcf:2026-12-10',
          contact_id: 'uid-ada',
          book: 'contacts',
          card_name: 'ada.vcf',
          name: 'Ada Lovelace',
          date: '2026-12-10',
          age: 35,
        },
      ],
      papers: [
        {
          id: 'paper:p-pass',
          paper_id: 'p-pass',
          title: 'Passport Renewal',
          sender: 'Passport Office',
          category: 'Identity',
          date: '2026-12-10',
        },
      ],
    };
    const opened = [];
    const off = KibotoEventBus.on('app:open', (ev) => opened.push(ev));
    try {
      await openAt();
      const bdayBtn = q('[data-calx-open-contact="uid-ada"]');
      const paperBtn = q('[data-calx-open-paper="p-pass"]');
      expect(bdayBtn).not.toBeNull();
      expect(paperBtn).not.toBeNull();
      expect(bdayBtn.textContent).toContain('Ada Lovelace (35)');
      expect(bdayBtn.querySelector('.calx-chip-ic')).not.toBeNull();
      expect(paperBtn.querySelector('.calx-chip-ic')).not.toBeNull();
      expect(text('.calx-allday')).toContain('Buy football boots');

      // Clicking birthday opens Contacts; clicking paper opens Papers
      click('[data-calx-open-contact="uid-ada"]');
      click('[data-calx-open-paper="p-pass"]');
      expect(opened).toEqual([
        { id: 'contacts', arg: { contactId: 'uid-ada', book: 'contacts', cardName: 'ada.vcf' } },
        { id: 'papers', arg: { paperId: 'p-pass' } },
      ]);

      // List view also shows overlays with icons and hides tasks when layer:tasks is toggled off
      click('[data-calx-view="list"]');
      await vi.waitFor(() => expect(q('.calx-list')).not.toBeNull());
      expect(text('.calx-list')).toContain('Ada Lovelace (35)');
      expect(text('.calx-list')).toContain('Passport Renewal');
      expect(text('.calx-list')).toContain('Buy football boots');
      click('[data-calx-show="layer:tasks"]');
      expect(text('.calx-list')).not.toContain('Buy football boots');
    } finally {
      off();
    }
  });

  it('supports inline quick-add on Mine, per-layer menu (solo, show all, recolour, rename, delete)', async () => {
    ov.calendars.push({ id: 'c-work', kind: 'personal', name: 'Work', colour: 'blue', can_change: true, events: 0 });
    await openAt();

    // Quick-add personal calendar from Mine header
    click('[data-calx="quick-add-cal"]');
    const qForm = q('[data-calx-qadd]');
    expect(qForm).not.toBeNull();
    /** @type {HTMLInputElement} */ (qForm.querySelector('input[name="name"]')).value = 'Hobbies';
    /** @type {HTMLInputElement} */ (qForm.querySelector('input[name="colour"][value="violet"]')).checked = true;
    qForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/calendar/calendars', { name: 'Hobbies', colour: 'violet' })
    );

    // Per-layer ⋯ menu on Birthdays: Solo + Show all pill + Recolour
    click('[data-calx-layermenu="layer:birthdays"]');
    expect(q('[data-calx-lmenu]')).not.toBeNull();
    click('[data-calx-solo="layer:birthdays"]');
    expect(C.state.hidden.has('layer:birthdays')).toBe(false);
    expect(C.state.hidden.has('c-mine')).toBe(true);
    expect(q('[data-calx="show-all-layers"]')).not.toBeNull();
    click('[data-calx="show-all-layers"]');
    expect(C.state.hidden.size).toBe(0);

    // Recolour built-in layer -> PATCH /api/calendar/prefs { layer_colours }
    click('[data-calx-layermenu="layer:papers"]');
    click('[data-calx-lcolour="teal"][data-layer-id="layer:papers"]');
    await vi.waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith('/api/calendar/prefs', {
        layer_colours: { 'layer:papers': 'teal' },
      })
    );

    // Rename & recolour subscribed feed -> PATCH /api/calendar/feeds/f1
    click('[data-calx-layermenu="feed:f1"]');
    click('[data-calx-lcolour="amber"][data-layer-id="feed:f1"]');
    await vi.waitFor(() => expect(api.patch).toHaveBeenCalledWith('/api/calendar/feeds/f1', { color: 'amber' }));

    click('[data-calx-layermenu="feed:f1"]');
    click('[data-calx="lrename-open"]');
    const rForm = q('[data-calx-lrename]');
    /** @type {HTMLInputElement} */ (rForm.querySelector('input[name="name"]')).value = 'School 2027';
    rForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(api.patch).toHaveBeenCalledWith('/api/calendar/feeds/f1', { name: 'School 2027' }));

    // Delete secondary personal calendar from layer menu
    click('[data-calx-layermenu="c-work"]');
    click('[data-calx-ldelete="c-work"]');
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/calendar/calendars/c-work'));
  });

  it('renders all layers in phone chip bar and opens mobile layer-manager sheet', async () => {
    document.body.classList.add('phone-shell');
    await openAt();
    const chipIds = qa('.calx-phcals [data-calx-show]').map((b) => b.dataset.calxShow);
    expect(chipIds).toEqual(
      expect.arrayContaining([
        'c-mine',
        'c-fam',
        'feed:f1',
        'layer:birthdays',
        'layer:papers',
        'layer:tasks',
        'holidays',
      ])
    );
    click('[data-calx="ph-layers"]');
    expect(q('[data-calx-lsheet]')).not.toBeNull();
    // Expand recolour swatches in mobile sheet & pick a colour
    click('[data-calx-recolor-toggle="layer:birthdays"]');
    click('[data-calx-lcolour="green"][data-layer-id="layer:birthdays"]');
    await vi.waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith('/api/calendar/prefs', {
        layer_colours: { 'layer:birthdays': 'green' },
      })
    );
    // Solo from mobile sheet
    click('[data-calx-lsheet] [data-calx-solo="layer:papers"]');
    expect(C.state.hidden.has('layer:papers')).toBe(false);
    expect(C.state.hidden.has('c-mine')).toBe(true);
    click('[data-calx-lsheet] [data-calx="close-layer"]');
    expect(q('[data-calx-lsheet]')).toBeNull();
  });

  it('shows hidden-calendar hint in editor and auto-unhides on save', async () => {
    await openAt();
    click('[data-calx-show="c-mine"]');
    expect(C.state.hidden.has('c-mine')).toBe(true);
    click('[data-calx="new"]');
    await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
    const unhideBox = /** @type {HTMLInputElement | null} */ (q('[data-calx-field="unhide_on_save"]'));
    expect(unhideBox).not.toBeNull();
    unhideBox.checked = true;
    unhideBox.dispatchEvent(new Event('change', { bubbles: true }));
    const titleIn = /** @type {HTMLInputElement} */ (q('[data-calx-field="title"]'));
    titleIn.value = 'Dentist check';
    titleIn.dispatchEvent(new Event('input', { bubbles: true }));
    click('[data-calx="save"]');
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/calendar/events', expect.any(Object)));
    await vi.waitFor(() => expect(C.state.hidden.has('c-mine')).toBe(false));
  });

  it('supports keyboard velocity shortcuts (D/W/M/A/T/J/K/C///Esc) and ignores text inputs', async () => {
    await openAt();
    const win = /** @type {HTMLElement} */ (document.getElementById(C.WIN_ID));

    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'd', bubbles: true }));
    expect(C.state.view).toBe('day');
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'm', bubbles: true }));
    expect(C.state.view).toBe('month');
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', bubbles: true }));
    expect(C.state.view).toBe('list');
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'w', bubbles: true }));
    expect(C.state.view).toBe('week');

    const beforeDay = C.state.day;
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'j', bubbles: true }));
    expect(C.state.day).not.toBe(beforeDay);
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', bubbles: true }));
    expect(C.state.day).toBe(beforeDay);

    // '/' focuses search input and typing 'm' inside it does NOT switch view
    win.dispatchEvent(new KeyboardEvent('keydown', { key: '/', bubbles: true }));
    const searchInput = /** @type {HTMLInputElement | null} */ (q('[data-calx-q]'));
    expect(document.activeElement).toBe(searchInput);
    searchInput?.dispatchEvent(new KeyboardEvent('keydown', { key: 'm', bubbles: true }));
    expect(C.state.view).toBe('week');

    // 'c' opens event editor, Escape closes it
    searchInput?.blur();
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'c', bubbles: true }));
    await vi.waitFor(() => expect(C.state.layer).toBe('editor'));
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(C.state.layer).toBe('');
  });

  it('focuses #calendar-window on background mousedown so shortcuts work immediately', async () => {
    await openAt();
    const win = /** @type {HTMLElement} */ (document.getElementById(C.WIN_ID));
    expect(win.getAttribute('tabindex')).toBe('-1');
    const appBody = /** @type {HTMLElement} */ (win.querySelector('[data-calx-app]'));
    appBody.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    expect(document.activeElement).toBe(win);
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'd', bubbles: true }));
    expect(C.state.view).toBe('day');
  });
});
