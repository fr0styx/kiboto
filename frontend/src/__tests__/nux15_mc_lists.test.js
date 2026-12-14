/** NUX-15: the lists drawn by widgets.js and the Calendar app use classes, not inline styles. */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.stubGlobal(
  'fetch',
  vi.fn(() => Promise.reject(new Error('offline')))
);
const W = await import('../components/widgets.js');
const V = await import('../components/calendar-app/cal-views.js');

describe("Mission Control's lists from widgets.js", () => {
  beforeEach(() => {
    localStorage.clear();
    document.body.innerHTML = `
      <div id="modal-clock-timezone"><input id="tz-search-input"><div id="tz-items-list" tabindex="0" role="listbox"></div></div>
      <div id="modal-tz-preview-time"></div><div id="modal-tz-preview-date"></div>
      <button id="btn-tz-fmt-12"></button><button id="btn-tz-fmt-24"></button>`;
  });

  it('a week with nothing in it says so in the list, and draws nothing with inline styles', () => {
    const state = {
      day: '2026-03-03',
      data: { calendars: [], events: [], tasks: [], prefs: { holidays: 'off' } },
      hidden: new Set(),
    };
    const list = document.createElement('div');
    list.innerHTML = String(V.agendaHtml(state, '2026-03-03', 7, '2026-03-03'));
    expect(list.querySelector('.calx-empty')).not.toBeNull();
    const grid = document.createElement('div');
    state.data.events = [
      { id: 'e', calendar: 'c', title: 'Dentist', date: '2026-03-04', time: '09:30', end_time: '10:00' },
    ];
    grid.innerHTML = String(V.gridHtml(state, ['2026-03-04'], '2026-03-04', 600));
    expect(grid.querySelector('[style]')).toBeNull(); // the place comes from data attributes
    V.placeBlocks(grid);
    expect(/** @type {HTMLElement} */ (grid.querySelector('.calx-ev')).style.getPropertyValue('--top')).toBe('475px');
  });

  it('a time zone search with no match says so', () => {
    W.saveWidgetConfig({ clockTimezone: 'auto', clockFormat: '24' });
    W.resetTimezoneChoice();
    W.setupTimezoneModalEvents();
    const input = document.getElementById('tz-search-input');
    input.value = 'zzzz-nowhere';
    input.dispatchEvent(new Event('input'));
    const list = document.getElementById('tz-items-list');
    expect(list.querySelector('.tzl-empty')).not.toBeNull();
  });
});
