/**
 * Calendars shared with friends' boxes (Friends' Kiboto, ADR 0028 F8): the card in Calendar's
 * Settings (shown only while Friends' Kiboto is on), sharing busy only or full details, to look at or
 * to change, stopping a share, picking who here sees a friend's calendar; and how a friend's
 * calendar and its busy-only events read in the window.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import * as F from '../components/calendar-app/cal-friends.js';
import { calSub, entriesOf, friendSub } from '../components/calendar-app/cal-views.js';
import { formOf } from '../components/calendar-app/cal-editor.js';

const FRIEND = { id: 'f1', name: 'cellar', sharing: true };
const MINE = { id: 'c-mine', kind: 'personal', name: '', main: true };
const FAMILY = { id: 'c-fam', kind: 'shared', name: '', family: true };
const SHARE = {
  id: 's1',
  calendar: 'c-mine',
  peer: 'f1',
  box: 'cellar',
  name: 'Sam',
  detail: 'busy',
  level: 'read',
  allowed: true,
};
const IN = {
  id: 'c-in',
  name: 'Holiday',
  box: 'attic',
  detail: 'full',
  theirs: 'write',
  level: 'read',
  ours: 'read',
  everyone: false,
  members: [],
};
const DATA = (more = {}) => ({
  on: true,
  friends: [FRIEND],
  shareable: [MINE, FAMILY],
  shares: [],
  incoming: [IN],
  ...more,
});
const PEOPLE = [
  { id: 'u-den', name: 'Den', kind: 'adult' },
  { id: 'u-kit', name: 'Kit', kind: 'kid' },
];

function answer(data) {
  api.get.mockImplementation(async (url) => (url === '/api/calendar/people' ? { people: PEOPLE } : data));
}

async function mounted(data, admin = true) {
  answer(data);
  F.fc.data = null;
  F.fc.form = '';
  const mount = document.createElement('div');
  mount.hidden = true;
  document.body.replaceChildren(mount);
  const changed = vi.fn(async () => {});
  await F.renderFriends(mount, { data: { me: { admin } } }, changed);
  return { mount, changed };
}

const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  vi.clearAllMocks();
  api.post.mockResolvedValue({});
  api.patch.mockResolvedValue({});
  api.delete.mockResolvedValue({});
});

describe('the friends card in Calendar Settings', () => {
  it('stays hidden while Friends’ Kiboto is off, with no friend, or when the server cannot be read', async () => {
    expect((await mounted({ on: false, friends: [], shareable: [], shares: [] })).mount.hidden).toBe(true);
    expect((await mounted(DATA({ friends: [], incoming: [] }), false)).mount.hidden).toBe(true);
    api.get.mockRejectedValue(new Error('away'));
    F.fc.data = null;
    const mount = document.createElement('div');
    mount.hidden = true;
    await F.renderFriends(mount, { data: { me: { admin: true } } }, vi.fn());
    expect(mount.hidden).toBe(true);
  });

  it('shares busy only by default, and full details to change only when both are picked', async () => {
    const { mount, changed } = await mounted(DATA());
    expect(mount.hidden).toBe(false);
    /** @type {HTMLElement} */ (mount.querySelector('[data-fc="share"]')).click();
    let form = /** @type {HTMLFormElement} */ (mount.querySelector('[data-fc-form="share"]'));
    expect(form).not.toBeNull();
    expect([...form.querySelectorAll('select[name="calendar"] option')].map((o) => o.textContent)).toEqual([
      'My calendar',
      'Family',
    ]);
    /** @type {HTMLInputElement} */ (form.querySelector('input[name="write"]')).checked = true; // busy: ignored
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await flush();
    expect(api.post).toHaveBeenLastCalledWith('/api/calendar/friends/shares', {
      calendar: 'c-mine',
      peer: 'f1',
      name: '',
      detail: 'busy',
      level: 'read',
    });
    expect(changed).toHaveBeenCalled();
    /** @type {HTMLElement} */ (mount.querySelector('[data-fc="share"]')).click();
    form = /** @type {HTMLFormElement} */ (mount.querySelector('[data-fc-form="share"]'));
    /** @type {HTMLInputElement} */ (form.querySelector('input[value="full"]')).checked = true;
    /** @type {HTMLInputElement} */ (form.querySelector('input[name="write"]')).checked = true;
    /** @type {HTMLInputElement} */ (form.querySelector('input[name="name"]')).value = ' Sam ';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await flush();
    expect(api.post).toHaveBeenLastCalledWith('/api/calendar/friends/shares', {
      calendar: 'c-mine',
      peer: 'f1',
      name: 'Sam',
      detail: 'full',
      level: 'write',
    });
  });

  it('says why one cannot share yet, with the button off and its reason', async () => {
    const { mount } = await mounted(DATA({ friends: [{ ...FRIEND, sharing: false }] }));
    const btn = /** @type {HTMLButtonElement} */ (mount.querySelector('[data-fc="share"]'));
    expect(btn.disabled).toBe(true);
    expect(btn.title).toContain('Away from home');
  });

  it('lists what is shared and stops a share', async () => {
    const { mount, changed } = await mounted(
      DATA({ shares: [SHARE, { ...SHARE, id: 's2', allowed: false, detail: 'full', level: 'write' }] })
    );
    const rows = [...mount.querySelectorAll('.calx-slist')[0].querySelectorAll('li')].map((li) => li.textContent);
    expect(rows[0]).toContain('My calendar → cellar');
    expect(rows[0]).toContain('Busy only');
    expect(rows[1]).toContain('they can change events');
    expect(rows[1]).toContain('off for now');
    /** @type {HTMLElement} */ (mount.querySelector('[data-fc-stop="s1"]')).click();
    await flush();
    await flush();
    expect(api.delete).toHaveBeenCalledWith('/api/calendar/friends/shares/s1');
    expect(changed).toHaveBeenCalled();
  });

  it('lets an administrator pick who sees a friend’s calendar here; others never see that part', async () => {
    const { mount } = await mounted(DATA());
    expect(mount.textContent).toContain('Nobody here sees it yet');
    /** @type {HTMLElement} */ (mount.querySelector('[data-fc-people="c-in"]')).click();
    const form = /** @type {HTMLFormElement} */ (mount.querySelector('[data-fc-form="people"]'));
    expect(
      [...form.querySelectorAll('input[name="member"]')].map((i) => /** @type {HTMLInputElement} */ (i).value)
    ).toEqual(['u-den', 'u-kit']);
    /** @type {HTMLInputElement} */ (form.querySelector('input[value="u-den"]')).checked = true;
    /** @type {HTMLInputElement} */ (form.querySelector('input[name="write"]')).checked = true;
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await flush();
    expect(api.patch).toHaveBeenCalledWith('/api/calendar/friends/incoming/c-in', {
      members: ['u-den'],
      everyone: false,
      level: 'write',
    });
    /** @type {HTMLElement} */ (mount.querySelector('[data-fc="sync"]')).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/calendar/friends/sync', {});
    api.get.mockClear();
    const other = await mounted(DATA({ shares: [SHARE] }), false);
    expect(other.mount.querySelector('[data-fc-people]')).toBeNull();
    expect(api.get).not.toHaveBeenCalledWith('/api/calendar/people');
  });

  it('shows the server’s reason when a change is refused, and keeps the form', async () => {
    const { mount } = await mounted(DATA());
    api.post.mockRejectedValueOnce(new Error('Sharing with that box is not allowed here.'));
    /** @type {HTMLElement} */ (mount.querySelector('[data-fc="share"]')).click();
    const form = /** @type {HTMLFormElement} */ (mount.querySelector('[data-fc-form="share"]'));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await flush();
    expect(showToast).toHaveBeenCalledWith('Sharing with that box is not allowed here.', 'error');
    expect(mount.querySelector('[data-fc-form="share"]')).not.toBeNull();
    api.delete.mockRejectedValueOnce(new Error('gone'));
    F.fc.data = DATA({ shares: [SHARE] });
    /** @type {HTMLElement} */ (mount.querySelector('[data-fc="cancel"]')).click();
    /** @type {HTMLElement} */ (mount.querySelector('[data-fc-stop="s1"]')).click();
    await flush();
    expect(showToast).toHaveBeenLastCalledWith('gone', 'error');
  });
});

describe('a friend’s calendar in the window', () => {
  it('says whose box it comes from and what one may do', () => {
    expect(friendSub({ kind: 'friend', box: 'attic', detail: 'busy' })).toBe('From attic · busy only');
    expect(friendSub({ kind: 'friend', box: 'attic', detail: 'full', can_change: false })).toBe(
      'From attic · read only'
    );
    expect(calSub({ kind: 'friend', box: 'attic', detail: 'full', can_change: true }, {})).toBe('From attic');
  });

  it('shows busy-only events as Busy, in the list and in the editor', () => {
    const state = {
      data: {
        calendars: [{ id: 'c-in', kind: 'friend', box: 'attic', detail: 'busy', colour: 'blue' }],
        events: [{ id: 'e1', calendar: 'c-in', title: '', busy: true, date: '2026-12-08' }],
      },
    };
    expect(entriesOf(state).find((e) => e.id === 'e1')?.title).toBe('Busy');
    expect(formOf({ id: 'e1', title: '', busy: true, date: '2026-12-08' }).title).toBe('Busy');
  });
});
