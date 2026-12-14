/** Public holidays in Calendar's week, per country, and the day in the app's language. */
import { describe, it, expect, vi, beforeAll, afterAll, afterEach } from 'vitest';

vi.stubGlobal(
  'fetch',
  vi.fn(() => Promise.reject(new Error('offline')))
);
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
const { setLanguage } = await import('../i18n.js');
const W = await import('../components/widgets.js');
const C = await import('../components/calendar-app/calendar-app.js');
const { dayLong } = await import('../components/calendar-app/cal-model.js');

const allDay = () => document.querySelector('#calendar-window .calx-allday')?.textContent || '';
async function day(country, key) {
  W.saveWidgetConfig({ calendarCountry: country });
  C.closeCalendarApp();
  C.openCalendarApp({ day: key });
  await vi.waitFor(() => expect(document.querySelector('#calendar-window .calx-allday')).not.toBeNull());
  return allDay();
}

describe('holidays in the week', () => {
  beforeAll(() => localStorage.clear());
  afterAll(() => vi.unstubAllGlobals());
  afterEach(() => C.closeCalendarApp());

  it.each([
    ['US', '2026-01-19', 'Martin Luther King'],
    ['US', '2026-05-25', 'Memorial Day'],
    ['US', '2026-11-26', 'Thanksgiving'],
    ['DE', '2026-04-03', 'Good Friday'],
    ['GB', '2026-08-31', 'Summer Bank Holiday'],
    ['GB', '2026-12-26', 'Boxing Day'],
    ['FR', '2026-05-14', 'Ascension'],
    ['FR', '2026-07-14', 'Bastille Day'],
    ['ES', '2026-10-12', 'National Day of Spain'],
    ['CA', '2026-07-01', 'Canada Day'],
    ['CA', '2026-10-12', 'Thanksgiving'],
    ['AU', '2026-06-08', "King's Birthday"],
    ['JP', '2026-01-12', 'Coming of Age Day'],
  ])('%s %s is %s', async (country, key, name) => {
    expect(await day(country, key)).toContain(name);
  });

  it('an ordinary week has none; another country gets the common ones', async () => {
    expect((await day('US', '2026-03-03')).replace('All day', '')).toBe('');
    expect(await day('ZZ', '2026-12-25')).toContain('Christmas Day');
    expect(await day('ZZ', '2026-05-01')).toContain("International Workers' Day");
  });

  it('China has its built-in holidays too', async () => {
    expect((await day('CN', '2026-10-01')).replace('All day', '').length).toBeGreaterThan(0);
  });

  it('writes the day in the app language', async () => {
    await setLanguage('de');
    try {
      expect(dayLong('2026-04-03')).toContain('Freitag');
      expect(dayLong('2026-04-03')).toContain('Apr');
    } finally {
      await setLanguage('en');
    }
  });
});
