// @vitest-environment jsdom
// Helper accounts (mkt-g): the People rows, the dialogs, the helper's own note and Activity's mark.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', async (importOriginal) => ({
  .../** @type {object} */ (await importOriginal()),
  api: { get: vi.fn(), post: vi.fn() },
}));
vi.mock('../toast.js', async (importOriginal) => ({
  .../** @type {object} */ (await importOriginal()),
  showToast: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

import { api } from '../api.js';
import { showToast, showDangerConfirm } from '../toast.js';
import { timeLeft, helperMark, lengthName, LENGTHS, DEFAULT_LENGTH } from '../components/helper-time.js';
import { personMarks, personRowHtml } from '../components/people-rows.js';
import {
  addHelperHtml,
  moreTimeHtml,
  lengthsHtml,
  openAddHelper,
  openMoreTime,
  askEndHelper,
  wireHelpers,
} from '../components/people-helpers.js';
import { noteHtml, showHelperNote } from '../components/helper-note.js';
import { whoLine } from '../components/activity-rows.js';
import { signinSentence } from '../components/history-signins.js';
import { formatRole } from '../components/role-names.js';

const NOW = 1_800_000_000;
const den = {
  id: 'h1',
  username: 'helper-den',
  display_name: 'Den',
  role_id: 'helper',
  status: 'active',
  helper_ends: NOW + 5 * 3600,
};

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(NOW * 1000);
  document.body.innerHTML = '';
  vi.mocked(api.post).mockReset();
  vi.mocked(api.get).mockReset();
  vi.mocked(showToast).mockReset();
  vi.mocked(showDangerConfirm).mockReset();
});
afterEach(() => vi.useRealTimers());

describe('how long a helper still has', () => {
  it('coarse: days and hours, hours, or minutes', () => {
    expect(timeLeft(5 * 3600 + 120)).toBe('5 hr');
    expect(timeLeft(2 * 86400 + 4 * 3600)).toBe('2 days 4 hr');
    expect(timeLeft(3 * 86400)).toBe('3 days');
    expect(timeLeft(90)).toBe('2 min');
    expect(timeLeft(-5)).toBe('1 min');
    expect(timeLeft(86400 - 60)).toBe('1 day'); // 24 hours just given
    expect(timeLeft(23 * 3600 + 1000)).toBe('23 hr');
  });
  it('the four lengths, 24 hours first chosen', () => {
    expect(LENGTHS).toEqual(['1h', '24h', '3d', '7d']);
    expect(DEFAULT_LENGTH).toBe('24h');
    expect(lengthName('7d')).toBe('7 days (the longest)');
    expect(lengthName('30d')).toBe('30d');
    expect(lengthsHtml()).toContain('<option value="24h" selected>24 hours</option>');
  });
  it('the mark: ends in, or over', () => {
    expect(helperMark(NOW + 3600, NOW)).toBe('Helper · ends in 1 hr');
    expect(helperMark(NOW - 1, NOW)).toBe('Helper · time is over');
    expect(helperMark(undefined, NOW)).toBe('Helper · time is over');
  });
});

describe('a helper in People', () => {
  it('the row says Helper and how long, with More time and End now beside it', () => {
    expect(personMarks(den, '')).toEqual(['Helper · ends in 5 hr']);
    const html = personRowHtml(den, { me: { id: 'a' }, roleName: formatRole('helper'), quotaText: '' });
    expect(html).toContain('@helper-den · Helper');
    expect(html).toContain('data-helper-more="h1"');
    expect(html).toContain('data-helper-end="h1"');
    // the actions are beside the row's button, never inside it
    expect(html.indexOf('</button>\n    <span class="person-actions helper-actions">')).toBeGreaterThan(0);
  });
  it('an ended helper can get more time but has nothing to end', () => {
    const html = personRowHtml(
      { ...den, helper_ends: NOW - 60 },
      { me: null, roleName: formatRole('helper'), quotaText: '' }
    );
    expect(html).toContain('Helper · time is over');
    expect(html).toContain('data-helper-more');
    expect(html).not.toContain('data-helper-end');
  });
  it('other people get no helper mark nor actions', () => {
    const sam = { id: 'u1', username: 'sam', role_id: 'share_user', status: 'active' };
    expect(personMarks(sam, '')).toEqual([]);
    expect(personRowHtml(sam, { me: null, roleName: formatRole('helper'), quotaText: '' })).not.toContain(
      'data-helper'
    );
  });
});

describe('Add a helper', () => {
  it('asks name, how long and a note, and says what a helper may do', () => {
    const html = addHelperHtml();
    expect(html).toContain('data-hlp-name');
    expect(html).toContain('data-hlp-length');
    expect(html).toContain('data-hlp-note');
    expect(html).toContain('They can&#039;t open anyone&#039;s files or photos');
  });

  it('adds one and shows the sign-in name and password once', async () => {
    vi.mocked(api.post).mockResolvedValue({
      helper: { ...den, ends_at: NOW + 86400 },
      password: 'abcde-fghjk-mnpqr-stuvw-xyz23',
    });
    const done = vi.fn();
    const { form } = openAddHelper(done);
    /** @type {HTMLInputElement} */ (form.querySelector('[data-hlp-name]')).value = '  Den ';
    /** @type {HTMLInputElement} */ (form.querySelector('[data-hlp-note]')).value = 'router';
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(done).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/api/helpers', { name: 'Den', length: '24h', note: 'router' });
    expect(form.textContent).toContain('helper-den');
    expect(form.textContent).toContain('abcde-fghjk-mnpqr-stuvw-xyz23');
    expect(form.textContent).toContain('The password is shown only now.');
    /** @type {HTMLElement} */ (form.querySelector('[data-hlp-close]')).click();
    expect(document.querySelector('.ap-backdrop')).toBeNull();
  });

  it('wants a name first', async () => {
    const { form } = openAddHelper(null);
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Write the helper’s name first.', 'error'));
    expect(api.post).not.toHaveBeenCalled();
  });

  it('says what the server refused', async () => {
    vi.mocked(api.post).mockRejectedValue(new Error('Give the helper a name.'));
    const { form } = openAddHelper(null);
    /** @type {HTMLInputElement} */ (form.querySelector('[data-hlp-name]')).value = 'Den';
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Give the helper a name.', 'error'));
  });
});

describe('More time and End now', () => {
  it('more time from now', async () => {
    expect(moreTimeHtml('Den')).toContain('More time for Den');
    vi.mocked(api.post).mockResolvedValue({ ...den, ends_at: NOW + 3 * 86400 });
    const done = vi.fn();
    const { form } = openMoreTime(den, done);
    /** @type {HTMLSelectElement} */ (form.querySelector('[data-hlp-length]')).value = '3d';
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(done).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/api/helpers/h1/more-time', { length: '3d' });
    expect(document.querySelector('.ap-backdrop')).toBeNull();
  });

  it('end now, after asking', async () => {
    vi.mocked(api.post).mockResolvedValue({});
    const done = vi.fn();
    askEndHelper(den, done);
    const [title, , onOk, , opts] = vi.mocked(showDangerConfirm).mock.calls[0];
    expect(title).toBe('End Den’s access now?');
    expect(opts).toEqual({ okText: 'End now' });
    await onOk();
    expect(api.post).toHaveBeenCalledWith('/api/helpers/h1/end', {});
    expect(done).toHaveBeenCalled();
    vi.mocked(api.post).mockRejectedValue(new Error('nope'));
    await onOk();
    expect(showToast).toHaveBeenLastCalledWith('Error: nope', 'error');
  });

  it('wires the button beside Add a person, once, and each row', () => {
    document.body.innerHTML = '<div><button id="btn-add-user">Add a person</button></div><ul id="rows"></ul>';
    const rows = /** @type {HTMLElement} */ (document.getElementById('rows'));
    rows.innerHTML = personRowHtml(den, { me: null, roleName: formatRole('helper'), quotaText: '' });
    wireHelpers(rows, { h1: den }, () => {});
    wireHelpers(rows, { h1: den }, () => {});
    const add = document.querySelectorAll('#btn-add-helper');
    expect(add.length).toBe(1);
    expect(add[0].nextElementSibling?.id).toBe('btn-add-user');
    /** @type {HTMLElement} */ (rows.querySelector('[data-helper-end]')).click();
    expect(showDangerConfirm).toHaveBeenCalled();
    /** @type {HTMLElement} */ (rows.querySelector('[data-helper-more]')).click();
    expect(document.querySelector('.hlp-dialog')?.textContent).toContain('More time for Den');
    /** @type {HTMLElement} */ (add[0]).click();
    expect(document.querySelectorAll('.hlp-dialog').length).toBe(2);
  });
});

describe("the helper's own note", () => {
  it('until when, and what they may do', () => {
    const html = noteHtml(NOW + 2 * 3600, NOW);
    expect(html).toContain('You are signed in as a helper for 2 hr more');
    expect(html).toContain('You can look around, change settings and restart apps.');
    expect(noteHtml(NOW - 1, NOW)).toContain('Your time as a helper is over.');
  });
  it('shows for a helper only, counts down and hides', async () => {
    vi.mocked(api.get).mockResolvedValue({ role_id: 'share_user' });
    expect(await showHelperNote()).toBeNull();
    vi.mocked(api.get).mockResolvedValue({ role_id: 'helper', helper_ends: NOW + 2 * 3600 });
    const note = await showHelperNote();
    expect(note?.getAttribute('role')).toBe('status');
    expect(document.getElementById('helper-note')?.textContent).toContain('2 hr more');
    vi.setSystemTime((NOW + 3600 - 90) * 1000);
    vi.advanceTimersByTime(60_000);
    expect(document.getElementById('helper-note')?.textContent).toContain('1 hr more');
    /** @type {HTMLElement} */ (document.querySelector('[data-helper-note-close]')).click();
    expect(document.getElementById('helper-note')).toBeNull();
  });
});

describe('Activity marks what a helper did', () => {
  it('who line and the security log words', () => {
    expect(whoLine({ person: 'helper-den', helper: true, address: '192.0.2.4' })).toBe(
      'helper-den · as a helper · 192.0.2.4'
    );
    expect(whoLine({ person: 'sam', address: '192.0.2.4' })).toBe('sam · 192.0.2.4');
    expect(formatRole('helper')).toBe('Helper');
    expect(signinSentence({ event_type: 'helper.refused', actor_username: 'helper-den' })).toBe(
      'helper-den tried something a helper may not do and was stopped'
    );
  });
});
