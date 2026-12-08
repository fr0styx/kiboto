/** Calendar reminders (D2): the "Remind me" control, the bell, the line about devices without
 *  notifications, and where a reminder's notification leads (Calendar on its day). */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import fs from 'node:fs';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn(), put: vi.fn() },
  auth: { getToken: () => '' },
  pageHeaders: () => ({}),
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
const pushCard = vi.hoisted(() => ({ pushSupport: vi.fn(() => ({ ok: true })), enablePush: vi.fn(async () => {}) }));
vi.mock('../components/push-card.js', () => pushCard);

import { api } from '../api.js';
import { showToast } from '../toast.js';
import {
  REMIND_CHOICES,
  remindBellHtml,
  remindLabel,
  remindOptionsHtml,
  remindValue,
  renderPushHint,
} from '../components/calendar-remind.js';
import { dayFromHash, onWorkerMessage, routeFromHash, ROUTES } from '../router.js';

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
});

describe('the Remind me control', () => {
  it('offers no reminder first, then the server’s choices', () => {
    const sel = document.createElement('select');
    sel.innerHTML = remindOptionsHtml(15);
    expect([...sel.options].map((o) => o.value)).toEqual(['', '0', '5', '15', '30', '60', '1440']);
    expect(sel.value).toBe('15');
    expect(sel.options[0].textContent).toBe('No reminder');
    sel.innerHTML = remindOptionsHtml();
    expect(sel.value).toBe('');
    expect(REMIND_CHOICES.map(remindLabel)).toEqual([
      'At the time',
      '5 minutes before',
      '15 minutes before',
      '30 minutes before',
      '1 hour before',
      '1 day before',
    ]);
  });

  it('sends minutes, or null for none', () => {
    expect(remindValue('')).toBeNull();
    expect(remindValue(undefined)).toBeNull();
    expect(remindValue('0')).toBe(0);
    expect(remindValue('1440')).toBe(1440);
    expect(remindValue('7')).toBeNull();
  });

  it('puts a bell on an item with a reminder, a dimmed one when it was missed', () => {
    expect(remindBellHtml({ remind_minutes: null })).toBe('');
    expect(remindBellHtml({})).toBe('');
    const box = document.createElement('div');
    box.innerHTML = String(remindBellHtml({ remind_minutes: 60 }));
    const bell = box.querySelector('.cag-bell');
    expect(bell?.getAttribute('title')).toBe('Reminder: 1 hour before');
    expect(bell?.classList.contains('is-missed')).toBe(false);
    box.innerHTML = String(remindBellHtml({ remind_minutes: 0, remind_state: 'missed' }));
    expect(box.querySelector('.cag-bell.is-missed')?.getAttribute('aria-label')).toBe(
      'Reminder missed: Kiboto was off'
    );
  });
});

describe('a person without notifications on any device', () => {
  it('is told, and can turn them on here', async () => {
    const host = document.createElement('div');
    api.get.mockResolvedValue([]);
    expect(await renderPushHint(host)).toBe(true);
    expect(host.hidden).toBe(false);
    expect(host.textContent).toContain('No device has them yet.');
    const btn = /** @type {HTMLButtonElement} */ (host.querySelector('button'));
    expect(btn.textContent).toBe('Turn on notifications on this device');
    btn.click();
    await vi.waitFor(() => expect(host.hidden).toBe(true));
    expect(pushCard.enablePush).toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith('Notifications turned on', 'success');
  });

  it('says why when turning them on fails, and offers no button where the browser cannot', async () => {
    const host = document.createElement('div');
    api.get.mockResolvedValue([]);
    pushCard.enablePush.mockRejectedValueOnce(new Error('Blocked'));
    await renderPushHint(host);
    host.querySelector('button')?.click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Blocked', 'error'));
    pushCard.pushSupport.mockReturnValueOnce({ ok: false });
    await renderPushHint(host);
    expect(host.querySelector('button')).toBeNull();
    expect(host.hidden).toBe(false);
  });

  it('stays hidden when a device has them, or the list cannot be read', async () => {
    const host = document.createElement('div');
    api.get.mockResolvedValue([{ id: 'a', ua: 'x' }]);
    expect(await renderPushHint(host)).toBe(false);
    expect(host.hidden).toBe(true);
    api.get.mockRejectedValue(new Error('offline'));
    expect(await renderPushHint(host)).toBe(false);
    expect(await renderPushHint(null)).toBe(false);
  });
});

describe('where a reminder leads', () => {
  it('reads a day only on Calendar links', () => {
    expect(routeFromHash('#/calendar/2026-12-24')).toBe('calendar');
    expect(dayFromHash('#/calendar/2026-12-24')).toBe('2026-12-24');
    expect(routeFromHash('#/calendar')).toBe('calendar');
    expect(dayFromHash('#/calendar')).toBe('');
    expect(routeFromHash('#/apps/2026-12-24')).toBeNull();
  });

  it('opens Calendar on the day when a notification is clicked while Kiboto is open', () => {
    const calendar = vi.spyOn(ROUTES, 'calendar').mockImplementation(() => Promise.resolve());
    expect(onWorkerMessage({ data: { type: 'kiboto:open', url: '/#/calendar/2026-12-24' } })).toBe(true);
    expect(calendar).toHaveBeenCalledWith('2026-12-24');
    expect(onWorkerMessage({ data: { type: 'other' } })).toBe(false);
    expect(onWorkerMessage({})).toBe(false);
    calendar.mockRestore();
  });

  it('the worker hands the link to the open page, or opens one', async () => {
    const src = fs.readFileSync('frontend/public/sw.js', 'utf8');
    /** @type {Record<string, Function>} */
    const on = {};
    const posted = [];
    const page = { url: 'http://x/', postMessage: (m) => posted.push(m), focus: vi.fn(async () => page) };
    const opened = [];
    let wins = [page];
    const self = {
      addEventListener: (name, fn) => (on[name] = fn),
      location: { origin: 'http://x' },
      clients: { matchAll: async () => wins, openWindow: async (u) => opened.push(u) },
    };
    new Function('self', 'caches', 'fetch', src)(self, {}, () => {});
    const click = async () => {
      let done;
      on.notificationclick({
        notification: { close() {}, data: { url: '/#/calendar/2026-12-24' } },
        waitUntil: (p) => (done = p),
      });
      await done;
    };
    await click();
    expect(posted).toEqual([{ type: 'kiboto:open', url: '/#/calendar/2026-12-24' }]);
    expect(page.focus).toHaveBeenCalled();
    wins = [];
    await click();
    expect(opened).toEqual(['/#/calendar/2026-12-24']);
  });
});

describe('the editor in Calendar', () => {
  it('saves the chosen reminder and shows the bell on the new item', async () => {
    const widgets = await import('../components/widgets.js');
    document.body.innerHTML = `
      <div id="modal-calendar-notes">
        <div id="modal-cal-month-title"></div><div id="modal-cal-grid"></div>
        <div id="modal-cal-selected-date-str"></div><div id="modal-cal-selected-sub"></div>
        <input id="cal-new-note-title" value="Bake"><input id="cal-new-note-time" value="14:30">
        <select id="cal-new-note-type"><option value="reminder">r</option></select>
        <input id="cal-new-note-desc"><input id="cal-new-note-category">
        <select id="cal-new-note-remind">${remindOptionsHtml(15)}</select>
        <button id="btn-cal-save-note"></button>
        <div id="cal-push-hint" hidden></div>
        <div id="modal-cal-agenda-list"></div>
      </div>`;
    api.get.mockImplementation(async (url) =>
      url.includes('/api/push/devices') ? [{ id: 'a' }] : { events: [], feeds: [] }
    );
    api.post.mockImplementation(async (_url, body) => ({ note: { id: 'n1', source: 'local', ...body } }));
    widgets.initCalendarView('2026-12-24');
    document.getElementById('btn-cal-save-note')?.click();
    await vi.waitFor(() => expect(document.querySelector('#modal-cal-agenda-list .cag-bell')).not.toBeNull());
    expect(api.post).toHaveBeenCalledWith(
      '/api/calendar/notes',
      expect.objectContaining({ remind_minutes: 15, date: '2026-12-24' })
    );
  });
});
