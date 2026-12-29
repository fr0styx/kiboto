/** Calendar's sums (calcv-a): weeks and months, the days a view asks for, where events sit in a day, repeats and reminders in words. */
import { describe, it, expect } from 'vitest';
import * as M from '../components/calendar-app/cal-model.js';
import {
  calSub,
  calendarsOf,
  canDeleteLayer,
  canRecolourLayer,
  canRenameLayer,
  changeable,
  entriesOf,
  feedColour,
  weekLine,
} from '../components/calendar-app/cal-views.js';

Object.defineProperty(navigator, 'language', { value: 'en-GB', configurable: true });

describe('days, weeks and months', () => {
  it('a week starts on Monday or Sunday; a month is six weeks from the week of the 1st', () => {
    expect(M.weekStart('2026-12-10')).toBe('2026-12-07');
    expect(M.weekStart('2026-12-10', 'sun')).toBe('2026-12-06');
    expect(M.weekStart('2026-12-13')).toBe('2026-12-07');
    expect(M.monthKeys('2026-12-10')[0]).toBe('2026-11-30');
    expect(M.monthKeys('2026-12-10')).toHaveLength(42);
    expect(M.monthKeys('2026-02-14', 'sun')[0]).toBe('2026-02-01');
  });

  it('ISO week numbers across the turn of the year', () => {
    expect(M.isoWeek('2026-12-10')).toBe(50);
    expect(M.isoWeek('2026-12-31')).toBe(53);
    expect(M.isoWeek('2027-01-04')).toBe(1);
    expect(M.isoWeek('2021-01-03')).toBe(53);
    expect(weekLine('week', '2026-12-10')).toBe('Week 50');
    expect(weekLine('month', '2026-12-10')).toBe('');
  });

  it('the days each view asks for, and one step back or on', () => {
    expect(M.rangeFor('day', '2026-12-10')).toEqual(['2026-12-10', '2026-12-10']);
    expect(M.rangeFor('week', '2026-12-31')).toEqual(['2026-12-28', '2027-01-03']);
    expect(M.rangeFor('month', '2026-12-10')).toEqual(['2026-11-30', '2027-01-10']);
    expect(M.rangeFor('list', '2026-12-10')).toEqual(['2026-12-10', '2027-01-09']);
    expect(M.stepKey('week', '2026-12-31', 1)).toBe('2027-01-07');
    expect(M.stepKey('month', '2026-01-31', 1)).toBe('2026-02-01');
    expect(M.stepKey('day', '2026-03-01', -1)).toBe('2026-02-28');
    expect(M.stepKey('list', '2026-12-01', 1)).toBe('2027-01-01');
  });

  it('the title of a span in the language’s own way', () => {
    expect(M.rangeTitle('week', '2026-12-10')).toBe('7 – 13 December 2026');
    expect(M.rangeTitle('week', '2026-12-31')).toBe('28 Dec 2026 – 3 Jan 2027');
    expect(M.rangeTitle('month', '2026-12-10')).toBe('December 2026');
    expect(M.rangeTitle('day', '2026-12-10')).toMatch(/^Thu,? 10 Dec 2026$/);
    expect(M.minutesOf('7:05')).toBe(425);
    expect(M.minutesOf('soon')).toBe(0);
    expect(M.todayKey(new Date(2026, 0, 2, 9))).toBe('2026-01-02');
  });
});

describe('where events sit in a day', () => {
  it('side by side when they overlap, the full width when not; a night spills to the next day', () => {
    const ev = (id, time, end, date = '2026-12-10', end_date = date) => ({ id, time, end_time: end, date, end_date });
    const out = M.layoutDay(
      [
        ev('a', '09:00', '10:00'),
        ev('b', '09:30', '11:00'),
        ev('c', '10:30', '11:00'),
        ev('d', '12:00', '12:05'),
        ev('n', '22:00', '02:00', '2026-12-09', '2026-12-10'),
      ],
      '2026-12-10',
      0
    );
    const by = Object.fromEntries(out.map((p) => [p.ev.id, p]));
    expect(by.n).toMatchObject({ top: 0, col: 0 }); // started the day before
    expect(by.a).toMatchObject({ col: 0, cols: 2, top: 450, height: 48 });
    expect(by.b).toMatchObject({ col: 1, cols: 2 });
    expect(by.c).toMatchObject({ col: 0, cols: 2 });
    expect(by.d).toMatchObject({ col: 0, cols: 1, height: 20 }); // never too small to click
  });
});

describe('words', () => {
  it('repeats', () => {
    expect(M.repeatSentence(null)).toBe('Does not repeat');
    expect(M.repeatSentence({ freq: 'daily' })).toBe('Every day');
    expect(M.repeatSentence({ freq: 'daily', every: 3 })).toBe('Every 3 days');
    expect(M.repeatSentence({ freq: 'weekly', every: 2, days: ['MO', 'WE', 'FR'] })).toBe(
      'Every 2 weeks on Monday, Wednesday and Friday'
    );
    expect(M.repeatSentence({ freq: 'weekly' })).toBe('Every week');
    expect(M.repeatSentence({ freq: 'monthly', count: 4 })).toBe('Every month, 4 times');
    expect(M.repeatSentence({ freq: 'monthly', every: 6 })).toBe('Every 6 months');
    expect(M.repeatSentence({ freq: 'yearly', until: '2030-01-01' })).toBe('Every year, until 1 Jan 2030');
    expect(M.repeatSentence({ freq: 'yearly', every: 2 })).toBe('Every 2 years');
    expect(M.repeatSentence({ freq: 'weekly', custom: true })).toBe('Custom repeat (kept as is)');
  });

  it('reminders, an all-day event’s from 09:00', () => {
    expect(M.REMIND_CHOICES.map((m) => M.remindText(m))).toEqual([
      'At the time',
      '5 minutes before',
      '10 minutes before',
      '15 minutes before',
      '30 minutes before',
      '1 hour before',
      '2 hours before',
      '1 day before',
      '2 days before',
      '1 week before',
    ]);
    expect(M.remindText(0, true)).toBe('On the day, at 09:00');
    expect(M.remindText(1440, true)).toBe('1 day before, at 09:00');
    expect(M.remindText(2880, true)).toBe('2 days before, at 09:00');
    expect(M.remindText(7)).toBe('');
  });

  it('a reminder some days before at a time (calcv-b), for timed and all-day events', () => {
    expect(M.remindAt('1d@09:00')).toEqual({ days: 1, time: '09:00' });
    expect(M.remindAt('7d@23:59')).toEqual({ days: 7, time: '23:59' });
    for (const bad of ['0d@09:00', '8d@09:00', '1d@24:00', '1d@9:00', 1440, null]) expect(M.remindAt(bad)).toBeNull();
    expect(M.remindText('1d@09:00')).toBe('1 day before, at 09:00');
    expect(M.remindText('3d@18:30', true)).toBe('3 days before, at 18:30');
    expect(M.daysBefore(1)).toBe('1 day before');
    // earliest first, as the server keeps them
    expect(['2d@18:00', 1440, '1d@09:00', 30].sort((a, b) => M.remindOrder(a) - M.remindOrder(b))).toEqual([
      30,
      1440,
      '1d@09:00',
      '2d@18:00',
    ]);
  });

  it('answers, faces and names', () => {
    expect(M.answerLine([{ answer: 'yes' }, { answer: 'no' }, { answer: 'maybe' }, {}])).toBe(
      '1 going · 1 maybe · 1 can’t come · 1 not answered'
    );
    expect(M.initials(' den')).toBe('D');
    expect(M.initials('')).toBe('?');
    expect(M.colourClass('pink')).toBe('calc-teal');
    expect(M.faceClass('u-alex')).toBe(M.faceClass('u-alex'));
    expect(M.calName(null)).toBe('');
    expect(M.calName({ main: true })).toBe('My calendar');
    expect(M.calName({ family: true })).toBe('Family');
    expect(M.weekdayShort('2026-12-10')).toBe('Thu');
    expect(M.dayLong('2026-12-10')).toBe('Thursday 10 Dec');
  });
});

describe('what the views draw from', () => {
  it('links and holidays become calendars; hidden ones drop out; a kid sees Family as look only', () => {
    const state = {
      data: {
        calendars: [
          { id: 'a', kind: 'personal', main: true, colour: 'teal', can_change: true },
          { id: 'f', kind: 'shared', family: true, colour: 'amber', can_change: false },
          {
            id: 's',
            kind: 'shared',
            name: 'Choir',
            colour: 'blue',
            can_change: true,
            members: [{ id: 'k', name: 'Ana' }],
          },
        ],
        events: [
          { id: 'e1', calendar: 'f', title: 'Party', date: '2026-12-13' },
          { id: 'e2', calendar: 's', title: 'Hidden', date: '2026-12-13', invited: { answer: '' } },
        ],
        prefs: {},
        me: { id: 'k', kind: 'kid' },
      },
      feedList: [{ id: 'x', name: 'Terms', color: 'nope' }],
      feeds: [{ id: 1, feed_id: 'x', title: 'Last day', date: '2026-12-11' }],
      holidays: { '2026-12-25': [{ name: 'Christmas Day' }] },
      hidden: new Set(['s']),
    };
    const titles = entriesOf(state).map((e) => `${e.kind}:${e.title}:${e.colour}`);
    expect(titles).toEqual([
      'event:Party:amber',
      'event:Hidden:blue',
      'feed:Last day:green',
      'holiday:Christmas Day:slate',
    ]);
    expect(feedColour({ color: 'violet' })).toBe('violet');
    expect(calSub(state.data.calendars[1], state)).toBe('Everyone at home · look only');
    expect(calSub(state.data.calendars[2], state)).toBe('You');
    expect(calSub({ kind: 'shared', members: [] }, state)).toBe('');
    expect(changeable(state).map((c) => c.id)).toEqual(['a', 's']);
    state.hidden = new Set(['holidays']);
    expect(entriesOf(state).some((e) => e.kind === 'holiday')).toBe(false);
  });

  it('registers built-in overlay layers, respects layer_colours, and hides overlays cleanly', () => {
    const state = {
      data: {
        calendars: [
          { id: 'a', kind: 'personal', main: true, colour: 'teal', can_change: true },
          { id: 'w', kind: 'personal', name: 'Work', colour: 'blue', can_change: true },
        ],
        events: [],
        tasks: [
          { id: 't1', calendar: 'a', title: 'Pay tax', due: '2026-12-10', done: false },
          { id: 't2', calendar: 'a', title: 'Done one', due: '2026-12-10', done: true },
          { id: 't3', calendar: 'w', title: 'Hidden cal task', due: '2026-12-10', done: false },
        ],
        layers: {
          birthdays: [
            {
              id: 'b1',
              contact_id: 'c1',
              book: 'contacts',
              card_name: 'a.vcf',
              name: 'Ada',
              date: '2026-12-10',
              age: 30,
            },
            {
              id: 'b2',
              contact_id: 'c2',
              book: 'household',
              card_name: 'b.vcf',
              name: 'Bob',
              date: '2026-12-11',
              age: null,
            },
          ],
          papers: [{ id: 'p1', paper_id: 'pp1', title: 'Passport', sender: 'Gov', category: 'ID', date: '2026-12-12' }],
        },
        prefs: { layer_colours: { 'layer:birthdays': 'amber', holidays: 'coral' } },
        me: { id: 'u1', kind: 'adult' },
      },
      feedList: [{ id: 'f1', name: 'School', color: 'green' }],
      feeds: [],
      holidays: { '2026-12-25': [{ name: 'Christmas' }] },
      hidden: new Set(['w']),
    };
    const cals = calendarsOf(state);
    expect(cals.get(M.LAYER_IDS.BIRTHDAYS)?.colour).toBe('amber');
    expect(cals.get(M.LAYER_IDS.PAPERS)?.colour).toBe('violet');
    expect(cals.get(M.LAYER_IDS.TASKS)?.colour).toBe('blue');
    expect(cals.get(M.LAYER_IDS.HOLIDAYS)?.colour).toBe('coral');
    expect(M.calName(cals.get(M.LAYER_IDS.BIRTHDAYS))).toBe('Birthdays');
    expect(M.calName(cals.get(M.LAYER_IDS.PAPERS))).toBe('Paper expiries');
    expect(M.calName(cals.get(M.LAYER_IDS.TASKS))).toBe('Due tasks');
    expect(calSub(cals.get(M.LAYER_IDS.BIRTHDAYS), state)).toBe('From Contacts');
    expect(calSub(cals.get(M.LAYER_IDS.PAPERS), state)).toBe('From Papers');
    expect(calSub(cals.get(M.LAYER_IDS.TASKS), state)).toBe('Task due dates');
    expect(M.layerColour(state, 'layer:birthdays', 'coral')).toBe('amber');
    expect(M.layerColour(state, 'missing', 'nope')).toBe('slate');

    expect(canRecolourLayer(cals.get(M.LAYER_IDS.BIRTHDAYS))).toBe(true);
    expect(canRenameLayer(cals.get('w'))).toBe(true);
    expect(canRenameLayer(cals.get('a'))).toBe(false);
    expect(canRenameLayer(cals.get('feed:f1'))).toBe(true);
    expect(canDeleteLayer(cals.get('w'))).toBe(true);
    expect(canDeleteLayer(cals.get('a'))).toBe(false);

    const entries = entriesOf(state).map((e) => `${e.kind}:${e.title}:${e.colour}`);
    expect(entries).toEqual([
      'holiday:Christmas:coral',
      'birthday:Ada (30):amber',
      'birthday:Bob:amber',
      'paper:Passport:violet',
      'task:Pay tax:blue',
    ]);

    state.hidden = new Set(['w', M.LAYER_IDS.BIRTHDAYS, M.LAYER_IDS.PAPERS, M.LAYER_IDS.TASKS]);
    expect(entriesOf(state).map((e) => e.kind)).toEqual(['holiday']);
  });
});
