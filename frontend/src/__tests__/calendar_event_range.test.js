/** The calendar asks for the days it shows: across the turn of the year too (December once asked
 *  for "2026-13-28", which the server compared as text and so left out January's events; January
 *  asked from "2026-00-01"). */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(async () => ({ events: [], feeds: [] })), post: vi.fn(), put: vi.fn(), patch: vi.fn() },
  auth: { getToken: () => '' },
  pageHeaders: () => ({}),
}));
vi.mock('../components/dock.js', () => ({ makeDraggable: vi.fn(), bringToFront: vi.fn() }));

import { api } from '../api.js';
import { eventRange } from '../components/widgets.js';
import { closeCalendarApp, openCalendarApp } from '../components/calendar-app/calendar-app.js';

const calls = (prefix) => api.get.mock.calls.map((c) => c[0]).filter((u) => u.startsWith(prefix));

describe('the days the calendar asks events for', () => {
  beforeEach(() => api.get.mockClear());

  it('the desktop widget rolls into the next year in December and the last one in January', () => {
    expect(eventRange(2026, 11)).toEqual(['2026-11-01', '2027-01-28']);
    expect(eventRange(2026, 0)).toEqual(['2025-12-01', '2026-02-28']);
    expect(eventRange(2026, 5)).toEqual(['2026-05-01', '2026-07-28']);
  });

  it('asks the server for real dates for a week across the new year and the weeks after', async () => {
    document.body.innerHTML = '';
    openCalendarApp({ day: '2026-12-30' });
    expect(calls('/api/calendar/overview')).toEqual(['/api/calendar/overview?start=2026-12-28&end=2027-01-03']);
    expect(calls('/api/calendar/events')).toEqual(['/api/calendar/events?start_date=2026-12-28&end_date=2027-01-03']);
    await vi.waitFor(() => expect(document.querySelector('[data-calx="next"]')).not.toBeNull());
    const btn = (act) => /** @type {HTMLElement} */ (document.querySelector(`[data-calx="${act}"]`));
    btn('next').click();
    await vi.waitFor(() =>
      expect(calls('/api/calendar/overview').at(-1)).toBe('/api/calendar/overview?start=2027-01-04&end=2027-01-10')
    );
    btn('prev').click();
    btn('prev').click();
    await vi.waitFor(() =>
      expect(calls('/api/calendar/overview').at(-1)).toBe('/api/calendar/overview?start=2026-12-21&end=2026-12-27')
    );
    closeCalendarApp();
  });
});
