/**
 * What Calendar's window draws (calcv-a), from the state calendar-app.js keeps: the week (or one
 * day) as an hour grid with the all-day row, the month, the list, the little month and the
 * calendars on the left, and the tasks and the chosen day's notes on the right. Pure markup:
 * calendar-app.js puts it in and handles the clicks.
 */
import { t } from '../../i18n.js';
import { html } from '../../html.js';
import { clockTime, currentLocale, hourLabel } from '../../format.js';
import { icon } from './cal-icons.js';
import {
  HOUR_PX,
  andList,
  calName,
  colourClass,
  dateOf,
  dayLong,
  isoWeek,
  layoutDay,
  minutesOf,
  monthKeys,
  monthName,
  weekKeys,
  weekdayNarrow,
  weekdayShort,
} from './cal-model.js';

/** The person's calendars by id, with the feeds and the holidays as calendars of their own. */
export function calendarsOf(state) {
  const map = new Map();
  for (const c of state.data?.calendars || []) map.set(c.id, c);
  for (const f of state.feedList || [])
    map.set(`feed:${f.id}`, { id: `feed:${f.id}`, kind: 'feed', name: f.name, colour: feedColour(f) });
  map.set('holidays', { id: 'holidays', kind: 'holidays', name: '', colour: 'slate' });
  return map;
}

export function feedColour(f) {
  const c = String(f?.color || f?.feed_color || '');
  return ['teal', 'slate', 'amber', 'violet', 'green', 'coral', 'blue'].includes(c) ? c : 'green';
}

/** Everything to draw, as entries: events (every date), feed events and holidays, the hidden left out. */
export function entriesOf(state) {
  const hidden = state.hidden || new Set();
  const cals = calendarsOf(state);
  const out = [];
  for (const e of state.data?.events || []) {
    if (hidden.has(e.calendar) && !e.invited) continue;
    const cal = cals.get(e.calendar);
    // a friend's box that shares only when it is busy sends no title (Friends' Kiboto F8)
    const title = e.busy ? t('calx.busy', 'Busy') : e.title;
    out.push({ ...e, title, kind: 'event', colour: cal?.colour || 'teal', calLabel: calName(cal) });
  }
  for (const f of state.feeds || []) {
    if (hidden.has(`feed:${f.feed_id}`)) continue;
    const cal = cals.get(`feed:${f.feed_id}`);
    out.push({
      ...f,
      kind: 'feed',
      id: `feed-${f.id}`,
      end_date: f.date,
      end_time: f.end_time || '',
      colour: cal?.colour || 'green',
      calLabel: f.feed_name || '',
    });
  }
  if (state.data?.prefs?.holidays !== 'off' && !hidden.has('holidays')) {
    for (const [day, list] of Object.entries(state.holidays || {}))
      for (const h of /** @type {any[]} */ (list))
        out.push({
          kind: 'holiday',
          id: `hol-${day}-${h.name}`,
          title: h.name || h.localName,
          date: day,
          end_date: day,
          time: '',
          colour: 'slate',
          calLabel: t('calx.holidays', 'Public holidays'),
        });
  }
  return out;
}

/** The entries that touch a day. */
export function onDay(entries, key) {
  return entries.filter((e) => e.date <= key && (e.end_date || e.date) >= key);
}

const timeRange = (e) =>
  e.time ? `${clockTime(e.time)}${e.end_time ? ` – ${clockTime(e.end_time)}` : ''}` : t('calx.all_day', 'All day');

/* ---------- the hour grid: a week or one day ---------- */

function dayHead(key, today) {
  const on = key === today;
  return html`<button type="button" class="calx-dhead${on ? ' is-today' : ''}" data-calx-day="${key}" title="${dayLong(key)}"${on ? html` aria-current="date"` : ''}><span class="calx-dname">${weekdayShort(key)}</span><span class="calx-dnum">${dateOf(key).getDate()}</span></button>`;
}

/** An invitation not answered yet (or a maybe): drawn faded and marked Invited (owner, 14 Dec). */
export const asked = (e) => Boolean(e?.invited) && ['', 'maybe'].includes(e.invited.answer || '');

/** "Invited · " before what an invitation says. */
const invitedMark = (e) => (asked(e) ? `${t('calx.invited_mark', 'Invited')} · ` : '');

function allDayChip(e) {
  const tag = e.kind === 'event' ? 'button' : 'span';
  const words = `${invitedMark(e)}${e.title}`;
  // the calendar's name in words too: its colour alone can match another's (A11-UX-24)
  const named = [words, e.calLabel].filter(Boolean).join(', ');
  const attrs =
    e.kind === 'event'
      ? html` type="button" data-calx-ev="${e.id}" data-occ="${e.occ || ''}" aria-label="${named}"`
      : '';
  return html`<${tag}${attrs} class="calx-chip ${colourClass(e.colour)}${asked(e) ? ' is-asked' : ''}" title="${named}">${words}</${tag}>`;
}

function block(p) {
  const e = p.ev;
  // a short one says when it starts; the place only when there is room
  const sub =
    invitedMark(e) + (p.height < 45 ? clockTime(e.time) : [timeRange(e), e.location].filter(Boolean).join(' · '));
  const label = [asked(e) ? t('calx.invited_mark', 'Invited') : '', e.title, timeRange(e), e.location, e.calLabel]
    .filter(Boolean)
    .join(', ');
  const body = html`<span class="calx-ev-t"><span class="calx-ev-name">${e.title}</span>${e.repeats ? icon('repeat', 'calx-ev-rep') : ''}</span><span class="calx-ev-s">${sub}</span>`;
  const pos = html`data-top="${p.top}" data-h="${p.height}" data-col="${p.col}" data-cols="${p.cols}"`;
  if (e.kind !== 'event')
    return html`<div class="calx-ev is-ro ${colourClass(e.colour)}" ${pos} title="${label}">${body}</div>`;
  return html`<button type="button" class="calx-ev ${colourClass(e.colour)}${asked(e) ? ' is-asked' : ''}" data-calx-ev="${e.id}" data-occ="${e.occ || ''}" ${pos} aria-label="${label}" title="${label}">${body}</button>`;
}

/**
 * @param {any} state
 * @param {string[]} keys the days shown (seven, or one)
 * @param {string} today
 * @param {number} nowMin minutes since midnight, for the line that says now
 */
export function gridHtml(state, keys, today, nowMin) {
  const entries = entriesOf(state);
  const hours = Array.from({ length: 24 }, (_, h) => h);
  const allDay = keys.map((k) =>
    onDay(entries, k).filter((e) => !e.time || (e.date !== k && (e.end_date || e.date) !== k))
  );
  const cols = keys.map((k, i) => {
    const placed = layoutDay(
      onDay(entries, k).filter((e) => e.time && !allDay[i].includes(e)),
      k,
      0
    );
    const now =
      k === today ? html`<div class="calx-now" data-top="${(nowMin * HOUR_PX) / 60}" aria-hidden="true"></div>` : '';
    return html`<div class="calx-col${k === today ? ' is-today' : ''}" data-calx-slot="${k}">${placed.map(block)}${now}</div>`;
  });
  return html`<div class="calx-grid" data-days="${keys.length}">
    <div class="calx-heads"><span class="calx-corner"></span>${keys.map((k) => dayHead(k, today))}</div>
    <div class="calx-allday"><span class="calx-alllabel">${t('calx.all_day', 'All day')}</span>${allDay.map((list) => html`<div class="calx-allcell">${list.map(allDayChip)}</div>`)}</div>
    <div class="calx-scroll" data-calx-scroll tabindex="0" role="region" aria-label="${t('calx.day_hours', 'Hours of the day')}" data-i18n-aria-label="calx.day_hours">
      <div class="calx-hours" aria-hidden="true">${hours.map((h) => html`<span class="calx-hour">${hourLabel(h)}</span>`)}</div>
      ${cols}
    </div>
  </div>`;
}

/* ---------- the month ---------- */

export function monthHtml(state, today) {
  const entries = entriesOf(state);
  const startsOn = state.data?.prefs?.week_start || 'mon';
  const keys = monthKeys(state.day, startsOn);
  const month = state.day.slice(0, 7);
  const heads = keys.slice(0, 7).map((k) => html`<span class="calx-mhead">${weekdayShort(k)}</span>`);
  const cells = keys.map((k) => {
    const list = onDay(entries, k).sort((a, b) => (a.time || '').localeCompare(b.time || ''));
    const more =
      list.length > 3
        ? html`<span class="calx-more">${t('calx.more', 'More: {n}', { n: list.length - 3 })}</span>`
        : '';
    return html`<div class="calx-mcell${k.slice(0, 7) !== month ? ' is-other' : ''}${k === today ? ' is-today' : ''}">
      <button type="button" class="calx-mday" data-calx-day="${k}" aria-label="${dayLong(k)}">${dateOf(k).getDate()}</button>
      ${list.slice(0, 3).map((e) => allDayChip({ ...e, title: e.time ? `${clockTime(e.time)} ${e.title}` : e.title }))}${more}
    </div>`;
  });
  return html`<div class="calx-month"><div class="calx-mheads">${heads}</div><div class="calx-mgrid">${cells}</div></div>`;
}

/* ---------- the list (and the phone's agenda) ---------- */

function agendaRow(e) {
  const sub = invitedMark(e) + [e.calLabel, e.location].filter(Boolean).join(' · ');
  const time = e.time
    ? html`<span class="calx-at"><span>${clockTime(e.time)}</span><span>${clockTime(e.end_time)}</span></span>`
    : html`<span class="calx-at"><span>${t('calx.all_day', 'All day')}</span></span>`;
  const inner = html`${time}<span class="calx-cbar ${colourClass(e.colour)}" aria-hidden="true"></span><span class="calx-what"><span class="calx-what-t">${e.title}</span><span class="calx-what-s">${sub}</span></span>`;
  if (e.kind !== 'event') return html`<li class="calx-row is-ro">${inner}</li>`;
  return html`<li><button type="button" class="calx-row" data-calx-ev="${e.id}" data-occ="${e.occ || ''}">${inner}</button></li>`;
}

function taskRow(task, cals) {
  const cal = cals.get(task.calendar);
  const ro = cal?.kind === 'friend' && !cal.can_change; // a friend's calendar to look at only (fed-10)
  return html`<li class="calx-row is-task"><button type="button" class="calx-tick${task.done ? ' is-done' : ''}" role="checkbox" aria-checked="${task.done ? 'true' : 'false'}" data-calx-tick="${task.id}" aria-label="${task.title}"${ro ? ' disabled' : ''}>${task.done ? icon('check') : ''}</button><span class="calx-what"><span class="calx-what-t">${task.title}</span><span class="calx-what-s">${t('calx.task_in', 'Task · {cal}', { cal: calName(cal) })}${cal?.kind === 'friend' ? ` · ${t('calx.from_box', 'From {box}', { box: cal.box || '' })}` : ''}</span></span></li>`;
}

/** Day by day from `from`, for `days` days: events, then the tasks due that day. */
export function agendaHtml(state, from, days, today) {
  const entries = entriesOf(state);
  const cals = calendarsOf(state);
  const parts = [];
  for (let i = 0; i < days; i += 1) {
    const d = dateOf(from);
    d.setDate(d.getDate() + i);
    const k = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    const list = onDay(entries, k).sort((a, b) => (a.time || '').localeCompare(b.time || ''));
    // tasks due that day; those with no day under today
    const tasks = (state.data?.tasks || []).filter(
      (tk) => (tk.due === k || (!tk.due && k === today)) && !tk.done && !state.hidden?.has(tk.calendar)
    );
    if (!list.length && !tasks.length) continue;
    const when =
      k === today
        ? t('calx.today_is', 'Today · {day}', { day: dayLong(k) })
        : k === addOne(today)
          ? t('calx.tomorrow_is', 'Tomorrow · {day}', { day: dayLong(k) })
          : dayLong(k);
    parts.push(
      html`<section class="calx-aday${k === today ? ' is-today' : ''}" aria-label="${when}"><h3 class="calx-ahead">${when}</h3><ul class="calx-alist">${list.map(agendaRow)}${tasks.map((tk) => taskRow(tk, cals))}</ul></section>`
    );
  }
  if (!parts.length) return html`<p class="calx-empty">${t('calx.nothing_ahead', 'Nothing in these days.')}</p>`;
  return html`${parts}`;
}

function addOne(key) {
  const d = dateOf(key);
  d.setDate(d.getDate() + 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

/* ---------- the left side: the little month and the calendars ---------- */

export function miniHtml(state, today) {
  const startsOn = state.data?.prefs?.week_start || 'mon';
  const keys = monthKeys(state.mini, startsOn);
  const month = state.mini.slice(0, 7);
  const week = state.view === 'week' ? new Set(weekKeys(state.day, startsOn)) : new Set([state.day]);
  const rows = [];
  for (let r = 0; r < 6; r += 1) {
    const days = keys.slice(r * 7, r * 7 + 7);
    const band = days.some((k) => week.has(k)) && state.view === 'week';
    rows.push(
      html`<div class="calx-mrow${band ? ' is-band' : ''}">${days.map(
        (k) =>
          html`<button type="button" class="calx-mini-d${k.slice(0, 7) !== month ? ' is-other' : ''}${k === today ? ' is-today' : ''}${!band && week.has(k) ? ' is-on' : ''}" data-calx-day="${k}" aria-label="${dayLong(k)}">${dateOf(k).getDate()}</button>`
      )}</div>`
    );
  }
  const heads = keys.slice(0, 7).map((k) => html`<span>${weekdayNarrow(k)}</span>`);
  return html`<div class="calx-mini">
    <div class="calx-mini-top"><span class="calx-mini-t">${monthName(state.mini)}</span>
      <button type="button" class="calx-ib is-small" data-calx="mini-prev" aria-label="${t('cal.prev_month', 'Previous month')}" data-i18n-aria-label="cal.prev_month">${icon('left')}</button>
      <button type="button" class="calx-ib is-small" data-calx="mini-next" aria-label="${t('cal.next_month', 'Next month')}" data-i18n-aria-label="cal.next_month">${icon('right')}</button></div>
    <div class="calx-mini-h" aria-hidden="true">${heads}</div>${rows}
  </div>`;
}

/** Who sees a calendar, in a few words. */
/** A friend's calendar (Friends' Kiboto F8): whose box it comes from, and what one may do with it. */
export function friendSub(cal) {
  const how =
    cal.detail === 'busy' ? t('calx.only_busy', 'busy only') : cal.can_change ? '' : t('calx.read_only', 'read only');
  return [t('calx.from_box', 'From {box}', { box: cal.box || '' }), how].filter(Boolean).join(' · ');
}

export function calSub(cal, state) {
  const me = state.data?.me || {};
  if (cal.kind === 'feed') return t('calx.sub_feed', 'Subscribed · read only');
  if (cal.kind === 'holidays') return t('calx.sub_holidays', 'From your time zone');
  if (cal.kind === 'personal') return t('calx.only_you', 'Only you');
  if (cal.kind === 'friend') return friendSub(cal);
  if (cal.family)
    return me.kind === 'kid'
      ? t('calx.look_only', 'Everyone at home · look only')
      : t('calx.everyone', 'Everyone at home');
  const names = (cal.members || []).map((m) => (m.id === me.id ? t('calx.you', 'You') : m.name));
  if (!names.length) return '';
  return andList(names);
}

function calRow(cal, state) {
  const on = !state.hidden?.has(cal.id);
  const name = cal.kind === 'holidays' ? t('calx.holidays', 'Public holidays') : calName(cal);
  const sub = calSub(cal, state) + (on ? '' : ` · ${t('calx.hidden', 'hidden')}`);
  return html`<li><button type="button" class="calx-cal" role="checkbox" aria-checked="${on ? 'true' : 'false'}" data-calx-show="${cal.id}"><span class="calx-box ${colourClass(cal.colour)}${on ? ' is-on' : ''}" aria-hidden="true">${on ? icon('check') : ''}</span><span class="calx-cal-n"><span class="calx-cal-t">${name}</span><span class="calx-cal-s">${sub}</span></span></button></li>`;
}

/** The sidebar's foot (CalendarWeek board): "On 2 phones · Add a phone", or "Set up your phones". */
export function phonesWords(n) {
  if (!n) return t('calx.set_up_phones', 'Set up your phones');
  return n === 1
    ? t('calx.on_one_phone', 'On 1 phone · Add a phone')
    : t('calx.on_phones', 'On {value} phones · Add a phone', { value: n });
}

export function navHtml(state, today) {
  const cals = [...calendarsOf(state).values()];
  const group = (key, words, list) =>
    list.length
      ? html`<h3 class="calx-gh">${t(key, words)}</h3><ul class="calx-cals">${list.map((c) => calRow(c, state))}</ul>`
      : '';
  const mine = cals
    .filter((c) => c.kind === 'personal')
    .sort((a, b) => Number(Boolean(b.main)) - Number(Boolean(a.main)));
  const shared = cals
    .filter((c) => c.kind === 'shared')
    .sort((a, b) => Number(Boolean(b.family)) - Number(Boolean(a.family)));
  const other = cals.filter((c) => c.kind === 'holidays' || c.kind === 'feed' || c.kind === 'friend');
  const deleted = state.data?.deleted || 0;
  const phones = state.phoneCount || 0; // the person's phone passwords, while phones sync
  return html`${miniHtml(state, today)}
    <div class="calx-groups">${group('calx.g_mine', 'Mine', mine)}${group('calx.g_shared', 'Shared', shared)}${group('calx.g_other', 'Other', other)}</div>
    <div class="calx-navfoot">
      <button type="button" class="calx-link" data-calx="phones">${icon('phone')}<span class="calx-phword">${phonesWords(phones)}</span></button>
      <button type="button" class="calx-foot-b" data-calx="deleted">${icon('trash')}<span>${t('calx.recently_deleted', 'Recently deleted')}</span><span class="calx-count">${deleted}</span></button>
    </div>`;
}

/* ---------- the right side: tasks and the day's notes ---------- */

function dueText(task, today, startsOn = 'mon') {
  if (task.done) {
    if (!task.done_at) return t('calx.done', 'done');
    const d = new Date(task.done_at * 1000);
    return t('calx.done_on', 'done {day}', {
      day: weekdayShort(
        `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
      ),
    });
  }
  if (!task.due) return t('calx.no_date', 'no date');
  if (task.due === today) return t('calx.due_today', 'due today');
  // this week by its weekday ("due Fri"), further off by its date ("due 15 Dec")
  const thisWeek = task.due > today && task.due <= weekKeys(today, startsOn)[6];
  return t('calx.due_on', 'due {day}', { day: thisWeek ? weekdayShort(task.due) : dayMonth(task.due) });
}

const dayMonth = (key) =>
  new Intl.DateTimeFormat(currentLocale(), { day: 'numeric', month: 'short' }).format(dateOf(key));

export function asideHtml(state, today) {
  const cals = calendarsOf(state);
  const me = state.data?.me || {};
  const tasks = (state.data?.tasks || []).filter((tk) => !state.hidden?.has(tk.calendar));
  const open = tasks.filter((tk) => !tk.done).sort((a, b) => (a.due || '9999').localeCompare(b.due || '9999'));
  const done = tasks.filter((tk) => tk.done);
  const shown = state.allTasks ? [...open, ...done] : [...open.slice(0, 4), ...done.slice(0, 1)];
  const taskLi = (tk) => {
    const cal = cals.get(tk.calendar);
    const who = tk.by && tk.by !== me.name && cal?.kind === 'shared' ? ` · ${tk.by}` : '';
    // a friend's calendar (fed-10): named with its box; ticked and deleted only where it may be changed
    const box = cal?.kind === 'friend' ? ` · ${t('calx.from_box', 'From {box}', { box: cal.box || '' })}` : '';
    const ro = cal?.kind === 'friend' && !cal.can_change;
    return html`<li class="calx-task${tk.done ? ' is-done' : ''}"><button type="button" class="calx-tick${tk.done ? ' is-done' : ''}" role="checkbox" aria-checked="${tk.done ? 'true' : 'false'}" data-calx-tick="${tk.id}" aria-label="${tk.title}"${ro ? ' disabled' : ''}>${tk.done ? icon('check') : ''}</button>
      <span class="calx-task-n"><span class="calx-task-t">${tk.title}</span><span class="calx-task-s"><span class="calx-dot ${colourClass(cal?.colour)}" aria-hidden="true"></span>${calName(cal)}${box} · ${dueText(tk, today, state.data?.prefs?.week_start)}${who}</span></span>
      ${ro ? '' : html`<button type="button" class="calx-ib is-small calx-task-x" data-calx-deltask="${tk.id}" aria-label="${t('calx.delete_task', 'Delete this task')}" data-i18n-aria-label="calx.delete_task" title="${t('calx.delete_task', 'Delete this task')}" data-i18n-title="calx.delete_task">${icon('x')}</button>`}</li>`;
  };
  const day = state.day;
  const notes = (state.data?.notes || []).filter((n) => n.date === day && !state.hidden?.has(n.calendar));
  const noteCard = (n) => {
    const cal = cals.get(n.calendar);
    const by = n.box
      ? t('calx.from_box', 'From {box}', { box: n.box })
      : n.mine
        ? t('calx.you_wrote', 'You wrote this')
        : t('calx.wrote', '{name} wrote this', { name: n.by });
    return html`<li class="calx-note"><p class="calx-note-t">${n.text}</p><span class="calx-task-s"><span class="calx-dot ${colourClass(cal?.colour)}" aria-hidden="true"></span>${calName(cal)} · ${by}</span>
      ${cal?.can_change ? html`<button type="button" class="calx-ib is-small calx-task-x" data-calx-delnote="${n.id}" aria-label="${t('calx.delete_note', 'Delete this note')}" data-i18n-aria-label="calx.delete_note" title="${t('calx.delete_note', 'Delete this note')}" data-i18n-title="calx.delete_note">${icon('x')}</button>` : ''}</li>`;
  };
  const noteForm =
    state.noteFor === day
      ? html`<form class="calx-noteform" data-calx-noteform><textarea name="text" rows="3" maxlength="2048" required aria-label="${t('calx.note_text', 'The note')}" data-i18n-aria-label="calx.note_text"></textarea>
        <div class="calx-formrow"><select name="calendar" aria-label="${t('calx.which_cal', 'Which calendar')}" data-i18n-aria-label="calx.which_cal">${changeable(
          state
        ).map((c) => html`<option value="${c.id}">${calName(c)}</option>`)}</select>
        <button type="button" class="calx-btn" data-calx="note-cancel">${t('mw.cancel', 'Cancel')}</button><button type="submit" class="calx-btn is-primary">${t('calx.add', 'Add')}</button></div></form>`
      : html`<button type="button" class="calx-dashed" data-calx="note-add">${t('calx.add_note', 'Add a note to this day')}</button>`;
  return html`<section class="calx-tasks" aria-labelledby="calx-tasks-h">
      <div class="calx-sh"><h3 id="calx-tasks-h">${t('calx.tasks', 'Tasks')}</h3><span class="calx-sh-s">${t('calx.n_open', '{n} open', { n: open.length })}</span>
        ${open.length + done.length ? html`<button type="button" class="calx-link is-end" data-calx="all-tasks" aria-pressed="${state.allTasks ? 'true' : 'false'}">${state.allTasks ? t('calx.fewer_tasks', 'Fewer') : t('calx.all_tasks', 'All tasks')}</button>` : ''}</div>
      <form class="calx-addtask" data-calx-taskform>${icon('plus')}<input name="title" maxlength="256" placeholder="${t('calx.add_task', 'Add a task')}" aria-label="${t('calx.add_task', 'Add a task')}" data-i18n-aria-label="calx.add_task" />${taskPick(state)}</form>
      <ul class="calx-tlist">${shown.map(taskLi)}</ul>
    </section>
    <section class="calx-notes" aria-labelledby="calx-notes-h">
      <div class="calx-sh"><h3 id="calx-notes-h">${t('calx.notes', 'Notes')}</h3><span class="calx-sh-s">${dayLong(day)}</span></div>
      <ul class="calx-nlist">${notes.map(noteCard)}</ul>${noteForm}
    </section>
    <p class="calx-asfoot">${icon('bell')}<span>${t('calx.remind_foot', 'Your phones remind you. Kiboto reminds you too only if you turn it on in Settings.')}</span></p>`;
}

/** Which calendar a task goes into: offered only while a friend's calendar here may be changed (fed-10);
 *  otherwise a task goes into My calendar, as before. */
function taskPick(state) {
  const cals = changeable(state);
  if (!cals.some((c) => c.kind === 'friend')) return '';
  return html`<select name="calendar" class="calx-tsel" aria-label="${t('calx.which_cal', 'Which calendar')}" data-i18n-aria-label="calx.which_cal">${cals.map((c) => html`<option value="${c.id}">${calName(c)}</option>`)}</select>`;
}

/** The calendars the person may add to: My calendar first. */
export function changeable(state) {
  return (state.data?.calendars || [])
    .filter((c) => c.can_change)
    .sort(
      (a, b) =>
        Number(Boolean(b.main)) - Number(Boolean(a.main)) ||
        Number(b.kind === 'personal') - Number(a.kind === 'personal')
    );
}

/** The toolbar's week line: "Week 50". */
export function weekLine(view, day) {
  return view === 'week' || view === 'day' ? t('calx.week_n', 'Week {n}', { n: isoWeek(day) }) : '';
}

/** Puts each block and the now line where its data says (no inline style in the markup). */
export function placeBlocks(root) {
  root.querySelectorAll('[data-top]').forEach((el) => {
    const e = /** @type {HTMLElement} */ (el);
    e.style.setProperty('--top', `${e.dataset.top}px`);
    if (e.dataset.h) e.style.setProperty('--h', `${e.dataset.h}px`);
    if (e.dataset.cols) {
      e.style.setProperty('--col', e.dataset.col || '0');
      e.style.setProperty('--cols', e.dataset.cols);
    }
  });
}

export { minutesOf };
