/**
 * Calendar's sums (calcv-a), with no page in them: days as YYYY-MM-DD keys, the week and month a
 * day belongs to (the week starting on Monday or Sunday, the person's choice), the days a view
 * asks the server for, where a timed event sits in a day's column (side by side when they
 * overlap), a repeat in words, a reminder in words, and the colours of calendars.
 */
import { t } from '../../i18n.js';
import { currentLocale } from '../../format.js';

export const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
/** The calendars' colours: the theme's own tokens (calendar-app-lazy.css .calc-<name>). */
export const COLOURS = ['teal', 'slate', 'amber', 'violet', 'green', 'coral', 'blue'];
export const LAYER_IDS = /** @type {const} */ ({
  BIRTHDAYS: 'layer:birthdays',
  PAPERS: 'layer:papers',
  TASKS: 'layer:tasks',
  HOLIDAYS: 'holidays',
});
export const LAYER_DEFAULT_COLOURS = /** @type {Record<string, string>} */ ({
  'layer:birthdays': 'coral',
  'layer:papers': 'violet',
  'layer:tasks': 'blue',
  holidays: 'slate',
});
/** Reminder choices in minutes before the start, as the server accepts them. */
export const REMIND_CHOICES = [0, 5, 10, 15, 30, 60, 120, 1440, 2880, 10080];
export const WEEKDAYS = ['MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU'];
export const HOUR_PX = 50;

const pad = (n) => String(n).padStart(2, '0');

export function keyOf(d) {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** The day at noon (never across a daylight-saving change by accident). */
export function dateOf(key) {
  const [y, m, d] = String(key).split('-').map(Number);
  return new Date(y, m - 1, d, 12);
}

export function addDays(key, n) {
  const d = dateOf(key);
  d.setDate(d.getDate() + n);
  return keyOf(d);
}

export function todayKey(now = new Date()) {
  return keyOf(now);
}

/** The first day of the week that holds `key`: Monday, or Sunday when the person chose it. */
export function weekStart(key, startsOn = 'mon') {
  const d = dateOf(key);
  const back = startsOn === 'sun' ? d.getDay() : (d.getDay() + 6) % 7;
  return addDays(key, -back);
}

export function weekKeys(key, startsOn = 'mon') {
  const first = weekStart(key, startsOn);
  return Array.from({ length: 7 }, (_, i) => addDays(first, i));
}

/** Six weeks from the week that holds the 1st: the month grid. */
export function monthKeys(key, startsOn = 'mon') {
  const first = weekStart(`${key.slice(0, 7)}-01`, startsOn);
  return Array.from({ length: 42 }, (_, i) => addDays(first, i));
}

/** The ISO week number (Monday weeks: week 1 holds the year's first Thursday). */
export function isoWeek(key) {
  const d = dateOf(key);
  const thursday = new Date(d.getFullYear(), d.getMonth(), d.getDate() + 3 - ((d.getDay() + 6) % 7), 12);
  const jan4 = new Date(thursday.getFullYear(), 0, 4, 12);
  return 1 + Math.round(((thursday.getTime() - jan4.getTime()) / 86400000 - 3 + ((jan4.getDay() + 6) % 7)) / 7);
}

/** The first and last day a view shows: [start, end], both included. */
export function rangeFor(view, key, startsOn = 'mon') {
  if (view === 'day') return [key, key];
  if (view === 'month') {
    const days = monthKeys(key, startsOn);
    return [days[0], days[41]];
  }
  if (view === 'list') return [key, addDays(key, 30)];
  const days = weekKeys(key, startsOn);
  return [days[0], days[6]];
}

/** The day one step back or on in a view. */
export function stepKey(view, key, by) {
  if (view === 'day') return addDays(key, by);
  if (view === 'list') return addDays(key, 31 * by);
  if (view === 'month') {
    const d = dateOf(`${key.slice(0, 7)}-01`);
    d.setMonth(d.getMonth() + by);
    return keyOf(d);
  }
  return addDays(key, 7 * by);
}

export function minutesOf(hhmm) {
  const m = /^(\d{1,2}):(\d{2})$/.exec(String(hhmm || ''));
  return m ? Number(m[1]) * 60 + Number(m[2]) : 0;
}

const fmt = (opts) => new Intl.DateTimeFormat(currentLocale(), opts);

/** "Mon", "Tue": the weekday's short name. */
export function weekdayShort(key) {
  return fmt({ weekday: 'short' }).format(dateOf(key)).replace('.', '');
}

/** "M", "T": the weekday's narrowest name (一 二 in Chinese, where the short one is 周一, A11-UX-10). */
export function weekdayNarrow(key) {
  return fmt({ weekday: 'narrow' }).format(dateOf(key));
}

/** "Thursday 10 Dec" */
export function dayLong(key) {
  return fmt({ weekday: 'long', day: 'numeric', month: 'short' }).format(dateOf(key));
}

/** "Wed 9 Dec 2026" */
export function dayFull(key) {
  return fmt({ weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }).format(dateOf(key));
}

/** "31 Mar 2027" */
export function dayShort(key) {
  return fmt({ day: 'numeric', month: 'short', year: 'numeric' }).format(dateOf(key));
}

/** "December 2026" */
export function monthName(key) {
  return fmt({ month: 'long', year: 'numeric' }).format(dateOf(key));
}

/** The toolbar's title: "7 – 13 December 2026", "December 2026", or the day. */
export function rangeTitle(view, key, startsOn = 'mon') {
  if (view === 'month') return monthName(key);
  if (view === 'day') return dayFull(key);
  const [a, b] = rangeFor(view, key, startsOn);
  const da = dateOf(a);
  const db = dateOf(b);
  // the language's own way to write a span ("7 – 13 December 2026", "December 7 – 13, 2026")
  const f = fmt({ day: 'numeric', month: da.getMonth() === db.getMonth() ? 'long' : 'short', year: 'numeric' });
  return f.formatRange(da, db).replace(/\s?–\s?/, ' – ');
}

/**
 * Where each timed event of one day sits: top and height in pixels from `fromHour`, and the
 * column it takes when it overlaps others (cols: how many share that time).
 * @param {any[]} events with time, end_time, date, end_date
 * @param {string} key the day
 * @param {number} fromHour the first hour shown
 */
export function layoutDay(events, key, fromHour = 8) {
  const items = events
    .filter((e) => e.time)
    .map((e) => {
      const start = e.date === key ? minutesOf(e.time) : 0;
      const ends = (e.end_date || e.date) === key ? minutesOf(e.end_time || e.time) : 24 * 60;
      return { ev: e, start, end: Math.max(ends, start + 15) };
    })
    .sort((a, b) => a.start - b.start || b.end - a.end);
  /** @type {{ev:any,start:number,end:number,col:number,cols:number,top:number,height:number}[]} */
  const out = [];
  let group = [];
  let groupEnd = -1;
  const close = () => {
    const cols = Math.max(1, ...group.map((g) => g.col + 1));
    group.forEach((g) => (g.cols = cols));
    group = [];
  };
  for (const it of items) {
    if (it.start >= groupEnd) {
      close();
      groupEnd = -1;
    }
    const taken = new Set(group.filter((g) => g.end > it.start).map((g) => g.col));
    let col = 0;
    while (taken.has(col)) col += 1;
    const placed = {
      ...it,
      col,
      cols: 1,
      top: ((it.start - fromHour * 60) * HOUR_PX) / 60,
      height: Math.max(((it.end - it.start) * HOUR_PX) / 60 - 2, 20),
    };
    group.push(placed);
    out.push(placed);
    groupEnd = Math.max(groupEnd, it.end);
  }
  close();
  return out;
}

/** Weekday names for a repeat ("Monday and Wednesday"). */
function dayNames(days) {
  const base = dateOf('2026-12-07'); // a Monday
  const long = fmt({ weekday: 'long' });
  const names = days.map((d) =>
    long.format(new Date(base.getFullYear(), base.getMonth(), base.getDate() + WEEKDAYS.indexOf(d), 12))
  );
  return andList(names);
}

/** "Mon, Wed and Fri" in the reader's language: 周一、周三和周五 in Chinese (A11-UX-23). */
export function andList(names) {
  if (names.length < 2) return names.join('');
  return new Intl.ListFormat(currentLocale(), { style: 'long', type: 'conjunction' }).format(names);
}

/** A repeat in words: "Every week on Monday and Wednesday, until 31 Mar 2027". */
export function repeatSentence(rep) {
  if (!rep || !rep.freq) return t('calx.rep_none', 'Does not repeat');
  if (rep.custom) return t('calx.rep_custom', 'Custom repeat (kept as is)');
  const every = Number(rep.every) || 1;
  let text;
  if (rep.freq === 'daily')
    text =
      every > 1
        ? t('calx.rep_days_n', 'Every {n, plural, one {# day} other {# days}}', { n: every })
        : t('calx.rep_daily', 'Every day');
  else if (rep.freq === 'weekly') {
    const head =
      every > 1
        ? t('calx.rep_weeks_n', 'Every {n, plural, one {# week} other {# weeks}}', { n: every })
        : t('calx.rep_weekly', 'Every week');
    text = rep.days?.length ? t('calx.rep_on', '{every} on {days}', { every: head, days: dayNames(rep.days) }) : head;
  } else if (rep.freq === 'monthly')
    text =
      every > 1
        ? t('calx.rep_months_n', 'Every {n, plural, one {# month} other {# months}}', { n: every })
        : t('calx.rep_monthly', 'Every month');
  else
    text =
      every > 1
        ? t('calx.rep_years_n', 'Every {n, plural, one {# year} other {# years}}', { n: every })
        : t('calx.rep_yearly', 'Every year');
  if (rep.until) return t('calx.rep_until', '{rule}, until {day}', { rule: text, day: dayShort(rep.until) });
  if (rep.count)
    return t('calx.rep_count', '{rule}, {n, plural, one {# time} other {# times}}', { rule: text, n: rep.count });
  return text;
}

/** (days before, "HH:MM") of an "N days before, at HH:MM" reminder ("1d@09:00", 1 to 7 days), else null. */
export function remindAt(value) {
  const m = /^([1-7])d@((?:[01]\d|2[0-3]):[0-5]\d)$/.exec(typeof value === 'string' ? value : '');
  return m ? { days: Number(m[1]), time: m[2] } : null;
}

/** Earliest first, as the server keeps them: a day-and-time reminder as if the event were at noon. */
export function remindOrder(value) {
  const at = remindAt(value);
  return at ? at.days * 1440 + 720 - minutesOf(at.time) : Number(value);
}

/** "2 days before" */
export function daysBefore(n) {
  return t('calx.rm_days', '{n, plural, one {# day before} other {# days before}}', { n });
}

/** A reminder in words; an all-day event's count from 09:00 of its day. */
export function remindText(minutes, allDay = false) {
  const at =
    remindAt(minutes) || (allDay && (minutes === 1440 || minutes === 2880) && { days: minutes / 1440, time: '09:00' });
  if (at) return t('calx.rm_at', '{days}, at {time}', { days: daysBefore(at.days), time: at.time });
  if (allDay && minutes === 0) return t('calx.rm_day_9', 'On the day, at 09:00');
  switch (minutes) {
    case 0:
      return t('calr.at_start', 'At the time');
    case 5:
      return t('calr.m5', '5 minutes before');
    case 10:
      return t('calx.rm_10', '10 minutes before');
    case 15:
      return t('calr.m15', '15 minutes before');
    case 30:
      return t('calr.m30', '30 minutes before');
    case 60:
      return t('calr.h1', '1 hour before');
    case 120:
      return t('calx.rm_2h', '2 hours before');
    case 1440:
      return t('calr.d1', '1 day before');
    case 2880:
      return daysBefore(2);
    case 10080:
      return t('calx.rm_1w', '1 week before');
    default:
      return '';
  }
}

/** "2 going · 1 maybe · 1 not yet" */
export function answerLine(invitees) {
  const n = (a) => invitees.filter((i) => (i.answer || '') === a).length;
  const parts = [];
  if (n('yes')) parts.push(t('calx.n_going', '{n} going', { n: n('yes') }));
  if (n('maybe')) parts.push(t('calx.n_maybe', '{n} maybe', { n: n('maybe') }));
  if (n('no')) parts.push(t('calx.n_no', '{n} can’t come', { n: n('no') }));
  if (n('')) parts.push(t('calx.n_unanswered', '{n} not answered', { n: n('') }));
  return parts.join(' · ');
}

export function initials(name) {
  const s = String(name || '').trim();
  return s ? s[0].toUpperCase() : '?';
}

/** A calendar's colour class (unknown names fall back to teal). */
export function colourClass(name) {
  return `calc-${COLOURS.includes(name) ? name : 'teal'}`;
}

/** A person's face colour, the same each time for the same id. */
export function faceClass(id) {
  let h = 0;
  for (const ch of String(id || '')) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return colourClass(['teal', 'amber', 'violet', 'green', 'blue', 'coral'][h % 6]);
}

/** Resolves a layer's colour, preferring the user's saved `prefs.layer_colours` override. */
export function layerColour(state, id, fallback = 'slate') {
  const custom = state?.data?.prefs?.layer_colours?.[id];
  if (COLOURS.includes(custom)) return custom;
  return COLOURS.includes(fallback) ? fallback : 'slate';
}

/** A calendar or built-in layer's name to show in the person's language. */
export function calName(cal) {
  if (!cal) return '';
  if (cal.main) return t('calx.my_calendar', 'My calendar');
  if (cal.family) return t('calx.family', 'Family');
  if (cal.kind === 'holidays' || cal.id === LAYER_IDS.HOLIDAYS) return t('calx.holidays', 'Public holidays');
  if (cal.id === LAYER_IDS.BIRTHDAYS) return t('calx.layer_birthdays', 'Birthdays');
  if (cal.id === LAYER_IDS.PAPERS) return t('calx.layer_papers', 'Paper expiries');
  if (cal.id === LAYER_IDS.TASKS) return t('calx.layer_tasks', 'Due tasks');
  return cal.name || '';
}
