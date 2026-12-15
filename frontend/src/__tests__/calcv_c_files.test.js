/**
 * Files on Calendar events (calcv-c, the CalendarEvent board): the editor lists an event's files under
 * the notes (the folders of one the person may open, the name only of one they may not, "moved or
 * deleted" for one that is gone), "Attach a file" opens Kiboto's own picker over the places Files
 * opens to the person, and the event is saved with the files it had by id and the new ones by path;
 * a file opens in the file viewer through the server; a phone's link (#/calendar/f<id>) opens it.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn(), put: vi.fn() },
  auth: { getToken: () => 'tok' },
  pageHeaders: () => ({}),
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ makeDraggable: vi.fn(), bringToFront: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import { routeFromHash, argFromHash } from '../router.js';
import * as C from '../components/calendar-app/calendar-app.js';
import * as E from '../components/calendar-app/cal-editor.js';
import { whereWords, fileRefusal } from '../components/calendar-app/cal-files.js';

Object.defineProperty(navigator, 'language', { value: 'en-GB', configurable: true });

const win = () => document.getElementById(C.WIN_ID);
const q = (sel) => /** @type {any} */ (win()?.querySelector(sel));
const qa = (sel) => [...(win()?.querySelectorAll(sel) || [])];
const click = (sel) => q(sel).click();
const text = (sel) => (q(sel)?.textContent || '').replace(/\s+/g, ' ').trim();

const PLAN = {
  id: 'a1b2c3d4e5f60718',
  name: 'Training plan.pdf',
  folders: ['Household', 'Football'],
  mine: false,
  can_open: true,
  state: 'ok',
};
const LOCKED = { id: '0011223344556677', name: 'Dentist.pdf', can_open: false };
const GONE = {
  id: '8899aabbccddeeff',
  name: 'Old kit list.pdf',
  folders: ['Plans'],
  mine: true,
  can_open: true,
  state: 'gone',
};
const CALS = [
  { id: 'c-mine', kind: 'personal', name: '', colour: 'teal', main: true, can_change: true },
  {
    id: 'c-fam',
    kind: 'shared',
    name: '',
    colour: 'amber',
    family: true,
    can_change: true,
    members: [{ id: 'u-sam', name: 'Sam' }],
  },
  { id: 'c-other', kind: 'shared', name: 'Club', colour: 'violet', can_change: false, members: [] },
];
const EV = {
  id: 'e-train',
  calendar: 'c-fam',
  title: 'Football training',
  date: '2026-12-09',
  time: '18:00',
  end_date: '2026-12-09',
  end_time: '19:30',
  location: '',
  notes: 'Bring water',
  repeats: false,
  invitees: [],
  by: 'Sam',
};
const overview = () => ({
  calendars: CALS,
  events: [
    EV,
    { ...EV, id: 'e-look', calendar: 'c-other', title: 'Match', date: '2026-12-10', end_date: '2026-12-10' },
  ],
  tasks: [],
  notes: [],
  prefs: {
    week_start: 'mon',
    day_start: '08:00',
    holidays: 'off',
    week_numbers: false,
    remind_default: 30,
    notify_kiboto: true,
    hidden: [],
    view: 'week',
  },
  deleted: 0,
  me: { id: 'u-sam', name: 'Sam', kind: 'adult', admin: false },
});

let full;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date(2026, 11, 10, 14, 20));
  vi.resetAllMocks();
  document.body.innerHTML = '';
  full = {
    'e-train': { ...EV, repeat: { freq: '' }, reminders: [], can_change: true, files: [PLAN, LOCKED, GONE] },
    'e-look': {
      ...EV,
      id: 'e-look',
      calendar: 'c-other',
      repeat: { freq: '' },
      reminders: [],
      can_change: false,
      files: [PLAN, LOCKED],
    },
  };
  api.get.mockImplementation(async (url) => {
    if (url.startsWith('/api/calendar/overview')) return structuredClone(overview());
    if (url.startsWith('/api/calendar/events/')) return { event: structuredClone(full[url.split('/').pop()]) };
    if (url.startsWith('/api/calendar/files/'))
      return { path: '/mnt/user/Household/Football/Training plan.pdf', name: 'Training plan.pdf' };
    if (url.startsWith('/api/fs/roots'))
      return {
        home: { name: 'sam', path: '/mnt/user/homes/sam' },
        household: [{ name: 'Household', path: '/mnt/user/Household', level: 'read' }],
      };
    if (url.startsWith('/api/browse?path=%2Fmnt%2Fuser%2FHousehold%2FFootball'))
      return { dirs: [{ name: 'Match list.pdf', path: '/mnt/user/Household/Football/Match list.pdf', is_dir: false }] };
    if (url.startsWith('/api/browse?path=%2Fmnt%2Fuser%2FHousehold'))
      return { dirs: [{ name: 'Football', path: '/mnt/user/Household/Football', is_dir: true }] };
    if (url.startsWith('/api/calendar/phones')) return { on: false, passwords: [] };
    return {};
  });
  api.patch.mockResolvedValue({});
  /** @type {any} */ (window).openFilePreviewModal = vi.fn();
});

afterEach(() => {
  C.closeCalendarApp();
  delete (/** @type {any} */ (window).openFilePreviewModal);
  vi.useRealTimers();
});

async function openEvent(id) {
  C.openCalendarApp({ day: '2026-12-10' });
  await vi.waitFor(() => expect(q(`[data-calx-ev="${id}"]`)).not.toBeNull());
  click(`[data-calx-ev="${id}"]`);
  await vi.waitFor(() => expect(q('[data-calx-drawer] .calf-files')).not.toBeNull());
}

describe('files under the notes', () => {
  it('one that opens shows its folders; one that does not, its name only; one gone says so', async () => {
    await openEvent('e-train');
    const rows = qa('.calf-file').map((r) => r.textContent.replace(/\s+/g, ' ').trim());
    expect(rows[0]).toBe('Training plan.pdf· Files › Household › Football');
    expect(rows[1]).toBe('Dentist.pdfYou can’t open this file');
    expect(rows[2]).toBe('Old kit list.pdfThis file was moved or deleted');
    expect(qa('.calf-file')[1].querySelector('.calf-open')).toBeNull();
    expect(text('[data-calx-drawer]')).toContain('People in this calendar who can’t open a file see its name only.');
    expect(q('[data-calf="pick"]').textContent.trim()).toBe('Attach a file');
    expect(qa('[data-calf="remove"]').map((b) => b.getAttribute('aria-label'))).toEqual([
      'Take Training plan.pdf off this event',
      'Take Dentist.pdf off this event',
      'Take Old kit list.pdf off this event',
    ]);
  });

  it('opens a file through the server in the file viewer; a refusal reads in words', async () => {
    await openEvent('e-train');
    click('.calf-open');
    await vi.waitFor(() =>
      expect(window.openFilePreviewModal).toHaveBeenCalledWith(
        '/mnt/user/Household/Football/Training plan.pdf',
        'Training plan.pdf'
      )
    );
    expect(api.get).toHaveBeenCalledWith('/api/calendar/files/a1b2c3d4e5f60718');
    api.get.mockImplementationOnce(async () => {
      throw Object.assign(new Error('x'), { status: 404, error: 'calendar_file_gone' });
    });
    click('.calf-open');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('This file was moved or deleted', 'error'));
    await vi.waitFor(() => expect(text('.calf-file')).toContain('This file was moved or deleted'));
  });

  it('someone who may only look sees the files but cannot attach or take one off', async () => {
    await openEvent('e-look');
    expect(qa('.calf-file')).toHaveLength(2);
    expect(q('[data-calf="pick"]')).toBeNull();
    expect(q('[data-calf="remove"]')).toBeNull();
  });
});

describe('Attach a file', () => {
  it('the picker lists the places Files opens, goes down to a file and adds it; saved by id and path', async () => {
    await openEvent('e-train');
    click('[data-calf="remove"][data-i="2"]');
    await vi.waitFor(() => expect(qa('.calf-file')).toHaveLength(2));
    click('[data-calf="pick"]');
    await vi.waitFor(() => expect(q('[data-calf-picker]')).not.toBeNull());
    expect(q('[data-calf-picker]').getAttribute('role')).toBe('dialog');
    expect(qa('.calf-row').map((b) => b.textContent.trim())).toEqual(['My files', 'Household']);
    expect(text('.calf-pnote')).toBe(
      'Only the places you can open are here. The event keeps a link to the file, never a copy.'
    );
    click('[data-calf="place"][data-i="1"]');
    await vi.waitFor(() => expect(qa('.calf-row').map((b) => b.textContent.trim())).toEqual(['Football']));
    click('[data-calf="dir"]');
    await vi.waitFor(() => expect(text('.calf-crumbs')).toBe('Files › Household › Football'));
    click('[data-calf="up"]');
    await vi.waitFor(() => expect(text('.calf-crumbs')).toBe('Files › Household'));
    click('[data-calf="dir"]');
    await vi.waitFor(() => expect(q('[data-calf="file"]')).not.toBeNull());
    click('[data-calf="file"]');
    await vi.waitFor(() => expect(q('[data-calf-picker]')).toBeNull());
    expect(qa('.calf-file').at(-1).textContent.replace(/\s+/g, ' ').trim()).toBe(
      'Match list.pdf· Files › Household › Football'
    );
    click('[data-calx="save"]');
    await vi.waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith(
        expect.stringContaining('/api/calendar/events/e-train'),
        expect.objectContaining({
          files: [{ id: PLAN.id }, { id: LOCKED.id }, { path: '/mnt/user/Household/Football/Match list.pdf' }],
        })
      )
    );
  });

  it('Escape and Close shut the picker, not the drawer; ten files hide Attach', async () => {
    await openEvent('e-train');
    click('[data-calf="pick"]');
    await vi.waitFor(() => expect(q('[data-calf-picker]')).not.toBeNull());
    win().dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(q('[data-calf-picker]')).toBeNull();
    expect(q('[data-calx-drawer]')).not.toBeNull();
    click('[data-calf="pick"]');
    await vi.waitFor(() => expect(q('[data-calf="pick-close"]')).not.toBeNull());
    click('[data-calf="pick-close"]');
    await vi.waitFor(() => expect(q('[data-calf-picker]')).toBeNull());
    expect(q('[data-calx-drawer]')).not.toBeNull();
    E.draft.form.files = Array.from({ length: 10 }, (_, i) => ({ ...PLAN, id: `${i}`.padStart(16, '0') }));
    C.renderLayer();
    expect(q('[data-calf="pick"]')).toBeNull();
  });

  it('a place that cannot be read says so; nothing to open says so', async () => {
    await openEvent('e-train');
    const base = api.get.getMockImplementation();
    api.get.mockImplementation(async (url) =>
      url.startsWith('/api/fs/roots') ? { home: null, household: [] } : base(url)
    );
    click('[data-calf="pick"]');
    await vi.waitFor(() => expect(text('[data-calf-picker] .calf-pbody')).toBe('There is no place here you can open.'));
  });
});

describe('words and links', () => {
  it('the folders of a file read as Files names them; deep ones are shortened', () => {
    expect(whereWords({ folders: ['Household', 'Football'], mine: false })).toBe('Files › Household › Football');
    expect(whereWords({ folders: ['Plans'], mine: true })).toBe('Files › My files › Plans');
    expect(whereWords({ folders: ['a', 'b', 'c', 'd', 'e'], mine: false })).toBe('Files › a › … › d › e');
    expect(fileRefusal({ error: 'calendar_too_many_files' })).toBe('At most 10 files on one event.');
    expect(fileRefusal({ error: 'other' })).toBe('');
  });

  it('a phone’s link to a file opens Calendar and the file, after signing in', async () => {
    expect(routeFromHash('#/calendar/fa1b2c3d4e5f60718')).toBe('calendar');
    expect(argFromHash('#/calendar/fa1b2c3d4e5f60718')).toBe('fa1b2c3d4e5f60718');
    expect(routeFromHash('#/calendar/fnothex')).toBeNull();
    C.openCalendarApp({ day: 'fa1b2c3d4e5f60718' });
    await vi.waitFor(() => expect(window.openFilePreviewModal).toHaveBeenCalled());
    expect(api.get).toHaveBeenCalledWith('/api/calendar/files/a1b2c3d4e5f60718');
  });
});
