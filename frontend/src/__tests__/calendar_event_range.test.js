/** The calendar asks for events from the month before to the month after: across the turn of the
 *  year too (December asked for "2026-13-28", which the server compared as text and so left out
 *  January's events; January asked from "2026-00-01"). */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(async () => ({ events: [], feeds: [] })), post: vi.fn(), put: vi.fn() },
}));

import { api } from '../api.js';
import { eventRange, initCalendarView } from '../components/widgets.js';

const eventCalls = () => api.get.mock.calls.map((c) => c[0]).filter((u) => u.startsWith('/api/calendar/events'));

describe('the days the calendar asks events for', () => {
  beforeEach(() => api.get.mockClear());

  it('rolls into the next year in December and the last one in January', () => {
    expect(eventRange(2026, 11)).toEqual(['2026-11-01', '2027-01-28']);
    expect(eventRange(2026, 0)).toEqual(['2025-12-01', '2026-02-28']);
    expect(eventRange(2026, 5)).toEqual(['2026-05-01', '2026-07-28']);
  });

  it('asks the server for real dates when the calendar opens in December and moves on to January', () => {
    document.body.innerHTML = `<div id="modal-calendar-notes" style="display:none">
      <button id="btn-modal-cal-prev"></button><button id="btn-modal-cal-next"></button></div>`;
    initCalendarView('2026-12-05');
    expect(eventCalls()).toContain('/api/calendar/events?start_date=2026-11-01&end_date=2027-01-28');
    document.getElementById('btn-modal-cal-next').click();
    expect(eventCalls().at(-1)).toBe('/api/calendar/events?start_date=2026-12-01&end_date=2027-02-28');
    document.getElementById('btn-modal-cal-prev').click();
    document.getElementById('btn-modal-cal-prev').click();
    expect(eventCalls().at(-1)).toBe('/api/calendar/events?start_date=2026-10-01&end_date=2026-12-28');
  });
});
