/**
 * Contacts on phones (CardDAV, mkt-c): Calendar's Household settings carry a second switch, "Let phones
 * sync contacts", beside "Let phones sync calendars"; while it is on, the phones card says how the
 * iPhone set-up file, DAVx⁵ and a computer add the contacts, and the phone passwords say they open
 * contacts too. With only contacts on, a phone password can still be made and the set-up file fetched.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn(), downloadBlob: vi.fn() },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import * as P from '../components/calendar-app/cal-phones.js';

const AT = Date.UTC(2026, 11, 14, 9, 30) / 1000;

function draw(markup) {
  const box = document.createElement('div');
  box.innerHTML = String(markup);
  return box;
}

function data(on, contacts, passwords = []) {
  return { on, contacts, user: 'sam', path: '/dav/', passwords };
}

beforeEach(() => {
  vi.clearAllMocks();
  P.phones.protocol = () => 'https:';
  P.phones.made = null;
  P.phones.form = false;
});

describe('the household switches', () => {
  it('draws the contacts switch beside the calendars one, each with its own state', () => {
    P.phones.data = data(true, false);
    const box = draw(P.phonesSwitch());
    const cal = box.querySelector('[data-calx-phone="switch"]');
    const con = box.querySelector('[data-calx-phone="contacts"]');
    expect(cal.getAttribute('aria-checked')).toBe('true');
    expect(con.getAttribute('aria-checked')).toBe('false');
    expect(con.getAttribute('aria-label')).toBe('Let phones sync contacts');
    expect(box.textContent).toContain('a Household address book that adults change and kids only look at');
  });

  it('turns contacts on and off for the household and reads the switches again', async () => {
    P.phones.data = data(false, false);
    api.patch.mockResolvedValue({ on: true });
    api.get.mockResolvedValue(data(false, true));
    const btn = draw(P.phonesSwitch()).querySelector('[data-calx-phone="contacts"]');
    expect(await P.onPhoneClick(btn)).toBe(true);
    expect(api.patch).toHaveBeenCalledWith('/api/calendar/phones/contacts', { on: true });
    expect(api.get).toHaveBeenCalledWith('/api/calendar/phones');
    expect(P.phones.data.contacts).toBe(true);
    expect(draw(P.phonesSwitch()).querySelector('[data-calx-phone="contacts"]').classList).toContain('is-on');
  });

  it('says so when the switch could not be changed', async () => {
    P.phones.data = data(true, true);
    api.patch.mockRejectedValue(new Error('Not allowed'));
    api.get.mockResolvedValue(data(true, true));
    const btn = draw(P.phonesSwitch()).querySelector('[data-calx-phone="contacts"]');
    await P.onPhoneClick(btn);
    expect(api.patch).toHaveBeenCalledWith('/api/calendar/phones/contacts', { on: false });
    expect(showToast).toHaveBeenCalledWith('Not allowed', 'error');
  });
});

describe('the phones card', () => {
  it('with contacts on: the set-up help names them and the passwords open them too', () => {
    P.phones.data = data(true, true, [
      { token_id: 't1', name: 'Kitchen tablet', last_used_at: AT, last_used_ip: '192.0.2.5' },
      { token_id: 't2', name: 'Sam’s iPhone', last_used_at: null },
    ]);
    const box = draw(P.phonesCard());
    const hints = [...box.querySelectorAll('[data-calx-contacts]')].map((p) => p.textContent);
    expect(hints).toEqual([
      'While phones sync contacts, the set-up file adds them too.',
      'Contacts: in DAVx⁵ also tick My contacts and Household. On a computer (Thunderbird, macOS Contacts), add a CardDAV account at the address above with your user name and a phone password.',
    ]);
    const text = box.textContent;
    expect(text).toContain('Calendar and contacts · used');
    expect(text).toContain('from 192.0.2.5');
    expect(text).toContain('Calendar and contacts · not used yet');
    expect(text).toContain('A phone password opens your calendars, tasks and contacts only');
    expect(box.querySelector('[data-calx-card]').dataset.calxCard).toContain('carddav');
  });

  it('with calendars only: no contacts help, the words of before', () => {
    P.phones.data = data(true, false, [{ token_id: 't1', name: 'Kitchen tablet', last_used_at: null }]);
    const box = draw(P.phonesCard());
    expect(box.querySelector('[data-calx-contacts]')).toBeNull();
    expect(box.textContent).toContain('Calendar only · not used yet');
    expect(box.textContent).toContain('A phone password opens your calendars and tasks only');
  });

  it('with contacts alone: a password can be made and the set-up file fetched', () => {
    P.phones.data = data(false, true);
    const box = draw(P.phonesCard());
    expect(box.querySelector('[data-calx-phone="add"]').disabled).toBe(false);
    expect(box.querySelector('[data-calx-phone="profile"]').disabled).toBe(false);
    expect(box.textContent).not.toContain('Phones don’t sync here yet');
  });

  it('with both off: nothing can be made, and the reason is on the button', () => {
    P.phones.data = data(false, false);
    const add = draw(P.phonesCard()).querySelector('[data-calx-phone="add"]');
    expect(add.disabled).toBe(true);
    expect(add.title).toContain('Phones don’t sync here yet');
  });
});
