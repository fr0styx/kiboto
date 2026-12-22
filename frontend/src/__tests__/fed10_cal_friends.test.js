/**
 * Friends' calendars, finished (Friends' Kiboto, ADR 0028 fed-10): an event here invites a friend's box
 * and shows what its people answered; an event of a friend's calendar that invites this box is answered
 * here; tasks and day notes of a friend's calendar read and change per the share's level; Move to
 * calendar sends the other changes first, then moves the whole event to or from a friend's box.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn(), put: vi.fn(), downloadBlob: vi.fn() },
  auth: { getToken: () => 'tok' },
  pageHeaders: () => ({ 'X-Page': '1' }),
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ makeDraggable: vi.fn(), bringToFront: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import * as C from '../components/calendar-app/calendar-app.js';
import * as E from '../components/calendar-app/cal-editor.js';
import * as X from '../components/calendar-app/cal-fedx.js';
import { asideHtml, agendaHtml } from '../components/calendar-app/cal-views.js';

Object.defineProperty(navigator, 'language', { value: 'en-GB', configurable: true });

const ME = { id: 'u-den', name: 'Den', admin: false };
const CELLAR = { id: 'p-cellar', name: 'cellar' };
const MINE = {
  id: 'c-mine',
  kind: 'personal',
  name: '',
  colour: 'teal',
  main: true,
  can_change: true,
  boxes: [CELLAR],
};
const SAM = {
  id: 'c-sam',
  kind: 'friend',
  name: 'Sam',
  box: 'attic',
  detail: 'full',
  colour: 'blue',
  can_change: true,
};
const LOOK = {
  id: 'c-look',
  kind: 'friend',
  name: 'Jo',
  box: 'attic',
  detail: 'full',
  colour: 'green',
  can_change: false,
};
const PARTY = {
  id: 'e-party',
  calendar: 'c-sam',
  title: 'Garden party',
  date: '2026-12-12',
  time: '15:00',
  end_date: '2026-12-12',
  end_time: '18:00',
  location: 'Our garden',
  notes: '',
  repeats: false,
  invitees: [],
  can_change: true,
  version: 'v1',
  invited: { answer: '', by: '' },
  box_answers: [{ person: 'Jo', answer: 'maybe' }],
};
const TEA = {
  id: 'e-tea',
  calendar: 'c-mine',
  title: 'Tea',
  date: '2026-12-10',
  time: '16:00',
  end_date: '2026-12-10',
  end_time: '17:00',
  location: '',
  notes: '',
  repeats: false,
  reminders: [30],
  invitees: [],
  can_change: true,
  organizer: true,
  version: 'v7',
  boxes: [],
};
const OV = () => ({
  me: ME,
  prefs: { week_start: 'mon', view: 'week', day_start: '08:00' },
  calendars: [MINE, SAM, LOOK],
  events: [PARTY, TEA],
  tasks: [
    { id: 't-chairs', calendar: 'c-sam', title: 'Bring the folding chairs', due: '2026-12-12', done: false },
    { id: 't-look', calendar: 'c-look', title: 'Look only', due: '2026-12-10', done: false },
  ],
  notes: [{ id: 'n-gate', calendar: 'c-sam', date: '2026-12-10', text: 'Gate code', by: 'Sam', box: 'attic' }],
});

const win = () => document.getElementById(C.WIN_ID);
const q = (sel) => /** @type {any} */ (win()?.querySelector(sel));
const text = (sel) => (q(sel)?.textContent || '').replace(/\s+/g, ' ').trim();
const change = (sel, value) => {
  const el = q(sel);
  el.value = value;
  el.dispatchEvent(new Event('change', { bubbles: true }));
};
let full = {};

beforeEach(() => {
  vi.clearAllMocks();
  full = { 'e-party': structuredClone(PARTY), 'e-tea': structuredClone(TEA) };
  api.get.mockImplementation(async (url) => {
    if (url.startsWith('/api/calendar/overview')) return OV();
    if (url.startsWith('/api/calendar/events/')) return { event: structuredClone(full[url.split('/').pop()]) };
    if (url.startsWith('/api/calendar/people')) return { people: [ME] };
    return {};
  });
  api.post.mockResolvedValue({});
  api.patch.mockResolvedValue({});
  api.delete.mockResolvedValue({});
  /** @type {any} */ (window).DockManager = {
    windows: {},
    register: vi.fn(),
    restore: vi.fn(),
    minimize: vi.fn(),
    unregister: vi.fn(),
  };
});

afterEach(() => {
  C.closeCalendarApp();
  delete (/** @type {any} */ (window).DockManager);
});

async function opened() {
  C.openCalendarApp({ day: '2026-12-10' });
  await vi.waitFor(() => expect(q('.calx-grid')).not.toBeNull());
  await vi.waitFor(() => expect(E.ext.x).not.toBeNull()); // a friend's calendar is here: cal-fedx loads
}

async function editing(id) {
  await C.openEditor(id);
  await vi.waitFor(() => expect(q('[data-calx-drawer]')).not.toBeNull());
}

describe('an event of a friend’s calendar that invites this box', () => {
  it('shows what the people here answered and sends the person’s own answer to the friend’s box', async () => {
    await opened();
    await editing('e-party');
    expect(text('[data-calx-people-host]')).toContain('attic asks people here to answer');
    expect(text('[data-calx-people-host]')).toContain('Jo');
    expect(text('[data-calx-people-host]')).toContain('Your answer goes to attic with your name.');
    expect(q('[data-calx-field="invite"]')).toBeNull(); // nobody from here is invited into a friend's calendar
    api.post.mockResolvedValueOnce({
      event: { ...PARTY, invited: { answer: 'yes', by: '' }, box_answers: [{ person: 'Den', answer: 'yes' }] },
    });
    q('[data-calx-answer="yes"]').click();
    await vi.waitFor(() => expect(q('[data-calx-answer="yes"]')?.getAttribute('aria-pressed')).toBe('true'));
    expect(api.post).toHaveBeenCalledWith('/api/calendar/events/e-party/answer', { answer: 'yes' });
    expect(text('[data-calx-people-host]')).toContain('Den (you)');
  });

  it('shows the answers but no choice when the person may only look', () => {
    X.init(E.kit);
    const out = String(X.askedHtml({ ...PARTY, can_change: false }, SAM, true, ME));
    expect(out).toContain('Jo');
    expect(out).not.toContain('data-calx-answer');
  });
});

describe('inviting a friend’s box from here', () => {
  it('offers the boxes the calendar is shared with to change, and saves the box with the event', async () => {
    await opened();
    await editing('e-tea');
    const opts = [...q('[data-calx-field="invite"]').querySelectorAll('optgroup option')];
    expect(opts.map((o) => o.textContent)).toEqual(['Everyone on cellar']);
    change('[data-calx-field="invite"]', 'box:p-cellar');
    expect(text('[data-calx-people-host]')).toContain('Friend’s box · its people answer there');
    expect(text('[data-calx-people-host]')).toContain('People on a friend’s box answer from their box.');
    api.patch.mockResolvedValueOnce({ event: { ...TEA, version: 'v8' } });
    q('[data-calx="save"]').click();
    await vi.waitFor(() => expect(api.patch).toHaveBeenCalled());
    expect(api.patch.mock.calls[0]).toEqual(['/api/calendar/events/e-tea', { boxes: ['p-cellar'], version: 'v7' }]);
  });

  it('lists the box’s people with their answers, and takes the box off again', () => {
    X.init(E.kit);
    const f = { boxes: [{ id: 'p-cellar', name: 'cellar', answers: [{ person: 'jo', answer: 'yes' }] }] };
    const rows = X.boxRows(f, false).map(String).join('');
    expect(rows).toContain('Everyone on cellar');
    expect(rows).toContain('On cellar');
    expect(rows).toContain('data-calx-unbox="p-cellar"');
    expect(X.boxRows(f, true).map(String).join('')).not.toContain('data-calx-unbox');
    expect(String(X.boxOptions(f, MINE))).toBe(''); // invited already: nothing left to offer
    E.draft.form = { ...f };
    const btn = document.createElement('button');
    btn.dataset.calxUnbox = 'p-cellar';
    expect(E.clickInDrawer(btn)).toBe(true);
    expect(E.draft.form.boxes).toEqual([]);
    expect(E.bodyOf({ ...E.newForm({ data: { calendars: [MINE] } }, '2026-12-10'), boxes: [CELLAR] }).boxes).toEqual([
      'p-cellar',
    ]);
  });
});

describe('Move to calendar', () => {
  it('moves an event to a friend’s calendar after saving its other changes', async () => {
    await opened();
    await editing('e-tea');
    expect(q('[data-calx-field="calendar"]').getAttribute('aria-label')).toBe('Move to calendar');
    change('[data-calx-field="calendar"]', 'c-sam');
    expect(text('[data-calx-drawer]')).toContain('Moves to attic when you save');
    expect(q('.calx-hint.is-warn')?.textContent).toContain('Its reminders stay behind');
    q('[data-calx-field="title"]').value = 'Tea with the neighbours';
    q('[data-calx-field="title"]').dispatchEvent(new Event('change', { bubbles: true }));
    api.patch.mockResolvedValueOnce({ event: { ...TEA, version: 'v8' } });
    q('[data-calx="save"]').click();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(api.patch.mock.calls[0]).toEqual([
      '/api/calendar/events/e-tea',
      { title: 'Tea with the neighbours', version: 'v7' },
    ]);
    expect(api.post).toHaveBeenCalledWith('/api/calendar/events/e-tea/move', { calendar: 'c-sam', version: 'v8' });
  });

  it('moves out of a friend’s calendar with nothing else to send, and says why a move is refused', async () => {
    await opened();
    await editing('e-party');
    change('[data-calx-field="calendar"]', 'c-mine');
    expect(text('[data-calx-drawer]')).toContain('Moves here when you save');
    api.post.mockRejectedValueOnce({ error: 'fedcal_move_people' });
    q('[data-calx="save"]').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
    expect(api.patch).not.toHaveBeenCalled();
    expect(api.post).toHaveBeenCalledWith('/api/calendar/events/e-party/move', { calendar: 'c-mine', version: 'v1' });
    expect(showToast.mock.calls[0][0]).toContain('Take the people, friends’ boxes and files off');
  });

  it('only a move across boxes is a step of its own', () => {
    X.init(E.kit);
    expect(X.across(MINE, SAM)).toBe(true);
    expect(X.across(SAM, MINE)).toBe(true);
    expect(X.across(MINE, { ...MINE, id: 'c-work', main: false })).toBe(false);
    expect(X.across(SAM, SAM)).toBe(false);
    expect(X.across(undefined, SAM)).toBe(false);
    expect(String(X.moveHint(MINE, { ...MINE, id: 'c-work' }))).toBe('');
    expect(X.refusal({ error: 'calendar_not_invited' })).toBe('This event does not invite this box.');
    expect(X.refusal({ body: { error: 'fedcal_bad_box' } })).toContain('not shared with that box');
    expect(X.refusal({ error: 'other' })).toBe('');
  });
});

describe('tasks and day notes of a friend’s calendar', () => {
  const state = () => ({ data: OV(), hidden: new Set(), day: '2026-12-10', noteFor: '2026-12-10' });

  it('names the box, and ticks or deletes only where the calendar may be changed', () => {
    const out = String(asideHtml(state(), '2026-12-10'));
    expect(out).toContain('Sam · From attic');
    expect(out).toContain('data-calx-deltask="t-chairs"');
    expect(out).not.toContain('data-calx-deltask="t-look"');
    expect(out).toMatch(/data-calx-tick="t-look"[^>]*disabled/);
    expect(String(agendaHtml(state(), '2026-12-10', 3, '2026-12-10'))).toMatch(/data-calx-tick="t-look"[^>]*disabled/);
    // a note from a friend's box says which box; its form offers the friend's calendar too
    expect(out).toContain('From attic');
    expect(out).toMatch(/<select name="calendar"[^>]*>.*value="c-sam"/s);
  });

  it('adds a task to the calendar picked', async () => {
    await opened();
    const form = q('[data-calx-taskform]');
    form.querySelector('input').value = 'Bring cake';
    form.querySelector('select').value = 'c-sam';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(api.post).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/api/calendar/tasks', { title: 'Bring cake', calendar: 'c-sam' });
  });

  it('offers no calendar for a task while no friend’s calendar may be changed', () => {
    const s = state();
    s.data.calendars = [MINE, LOOK];
    expect(String(asideHtml(s, '2026-12-10'))).not.toContain('calx-tsel');
  });
});

describe('what is sent about friends’ boxes', () => {
  it('sends boxes only while the event has, or had, any', () => {
    const form = E.newForm({ data: { calendars: [MINE] } }, '2026-12-10');
    expect(E.bodyOf(form)).not.toHaveProperty('boxes');
    const had = E.formOf({ ...TEA, boxes: [{ id: 'p-cellar', name: 'cellar', answers: [] }] });
    expect(E.bodyOf(had).boxes).toEqual(['p-cellar']);
    had.boxes = [];
    expect(E.changedBody(E.bodyOf(E.formOf({ ...TEA, boxes: [CELLAR] })), E.bodyOf(had))).toEqual({ boxes: [] });
  });
});
