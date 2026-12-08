/**
 * Calendar as an app of its own (D2): the month or a week, the chosen day with its notes, tasks,
 * reminders and events, the editor (a reminder included: calendar-remind.js), and the outside
 * calendars (feeds) behind the gear. It was a Settings page; it opens from Start, the dock, the
 * desktop's calendar widget, the phone's Calendar tile and links (#/calendar, and #/calendar/<day>
 * from a reminder's notification). Each person sees and changes only their own items
 * (backend/api/calendar.py). Loaded the first time it opens, never with the page.
 */
import { t } from '../../i18n.js';
import { html } from '../../html.js';
import { api, auth, pageHeaders } from '../../api.js';
import { showToast } from '../../toast.js';
import { currentLocale } from '../../format.js';
import { makeDraggable, bringToFront } from '../dock.js';
import {
  eventRange,
  fetchCalendarEvents,
  getActiveCountry,
  getHolidaysForYear,
  monthTitle,
  toDateKey,
  weekdayInitials,
} from '../widgets.js';
import { remindBellHtml, remindOptionsHtml, remindValue, renderPushHint } from '../calendar-remind.js';
import '../../styles/calendar-app-lazy.css';

export const WIN_ID = 'calendar-window';
export const DOCK_ID = 'calendar';
export const ICON = '#i-calendar';
/** A feed's colour: the theme's own colours, so a feed follows the look (stored as the token). */
export const FEED_COLOURS = [
  ['var(--brand)', 'ui.sky_blue', 'Sky blue'],
  ['var(--ok2)', 'ui.emerald', 'Emerald'],
  ['var(--warn)', 'ui.amber', 'Amber'],
  ['var(--kb-danger-text)', 'ui.rose', 'Rose'],
];
const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;

/** What the window shows: the month or week around `cursor`, the chosen day, the agenda's filter,
 *  the person's items by day, their feeds, and the item open in the editor (null: a new one). */
export const state = {
  view: /** @type {'month'|'week'} */ ('month'),
  cursor: new Date(),
  day: '',
  filter: 'all',
  /** @type {Record<string, any[]>} */
  events: {},
  /** @type {any[]} */
  feeds: [],
  /** @type {any} */
  editing: null,
};

const dm = () => /** @type {any} */ (window).DockManager;
const title = () => t('mgmt.sidebar_calendar', 'Calendar');
const win = () => document.getElementById(WIN_ID);
const $ = (/** @type {string} */ sel) => /** @type {any} */ (win()?.querySelector(sel));

export function keyOf(date) {
  return toDateKey(date.getFullYear(), date.getMonth(), date.getDate());
}

export function dateOf(key) {
  const [y, m, d] = key.split('-').map(Number);
  return new Date(y, m - 1, d);
}

/** The seven days of the week that holds this day, Sunday first (as the month grid). */
export function weekDays(key) {
  const start = dateOf(key);
  start.setDate(start.getDate() - start.getDay());
  return Array.from({ length: 7 }, (_, i) =>
    keyOf(new Date(start.getFullYear(), start.getMonth(), start.getDate() + i))
  );
}

/* ---------- the window ---------- */

function ctl(act, cls, key, words) {
  return html`<button type="button" class="win-btn ${cls}" data-calw="${act}" title="${t(key, words)}" data-i18n-title="${key}" aria-label="${t(key, words)}" data-i18n-aria-label="${key}"></button>`;
}

function filterPill(filter, key, words) {
  return html`<button type="button" class="cal-filter-pill${filter === 'all' ? ' active' : ''}" data-calw-filter="${filter}" aria-pressed="${filter === 'all' ? 'true' : 'false'}">${t(key, words)}</button>`;
}

function editorHtml() {
  const kind = (v, key, words) => html`<option value="${v}">${t(key, words)}</option>`;
  return html`<form class="calw-editor" data-calw-editor novalidate>
    <div class="calw-row">
      <input class="calw-in calw-grow" type="text" name="title" maxlength="256" required placeholder="${t('ui.add_a_note_reminder_or', 'Add a note, reminder, or task for this day...')}" aria-label="${t('ui.add_a_note_reminder_or', 'Add a note, reminder, or task for this day...')}" data-i18n-aria-label="ui.add_a_note_reminder_or" />
      <input class="calw-in calw-mono" type="time" name="time" value="12:00" aria-label="${t('cal.note_time', 'Time')}" data-i18n-aria-label="cal.note_time" />
      <select class="calw-in" name="type" aria-label="${t('cal.note_kind', 'Note type')}" data-i18n-aria-label="cal.note_kind">
        ${kind('note', 'wid.note_type_note', 'Note')}${kind('reminder', 'wid.note_type_reminder', 'Reminder')}${kind('task', 'wid.note_type_task', 'Task')}${kind('event', 'wid.note_type_event', 'Event')}
      </select>
    </div>
    <div class="calw-row">
      <input class="calw-in calw-grow" type="text" name="description" maxlength="2048" placeholder="${t('ui.optional_details_description', 'Optional details / description...')}" aria-label="${t('ui.optional_details_description', 'Optional details / description...')}" data-i18n-aria-label="ui.optional_details_description" />
      <input class="calw-in" type="text" name="category" maxlength="64" placeholder="${t('ui.category_e_g_work_maintenance', 'Category (e.g. Work, Maintenance)')}" aria-label="${t('ui.category_e_g_work_maintenance', 'Category (e.g. Work, Maintenance)')}" data-i18n-aria-label="ui.category_e_g_work_maintenance" />
    </div>
    <div class="calw-row">
      <label class="calw-label">${t('calw.day', 'Day')} <input class="calw-in calw-mono" type="date" name="date" required /></label>
      <label class="calw-label" title="${t('calr.all_day_hint', 'Without a time, the reminder counts from 9:00 that day.')}" data-i18n-title="calr.all_day_hint">${t('calr.remind_label', 'Remind me')}
        <select class="calw-in" name="remind">${remindOptionsHtml()}</select></label>
      <span class="calw-spacer"></span>
      <button type="button" class="btn-pill-toggle is-small" data-calw="cancel-edit" hidden>${t('mw.cancel', 'Cancel')}</button>
      <button type="submit" class="btn-pill-toggle is-primary is-small" data-calw-save>${t('cal.add_note', '+ Add')}</button>
    </div>
  </form>`;
}

function feedsHtml() {
  const colour = ([v, key, words]) => html`<option value="${v}">${t(key, words)}</option>`;
  return html`<aside class="calw-feeds" id="calw-feeds" aria-labelledby="calw-feeds-title" hidden>
    <div class="calw-feeds-head">
      <h3 class="calw-h" id="calw-feeds-title">${t('cal.synced_feeds', 'Calendar feeds (Google, iCal)')}</h3>
      <div class="calw-row">
        <button type="button" class="btn-pill-toggle is-small" data-calw="sync" title="${t('ui.sync_external_calendar_feeds_now', 'Sync external calendar feeds now')}" data-i18n-title="ui.sync_external_calendar_feeds_now">${t('cal.sync_now', 'Sync feeds')}</button>
        <button type="button" class="btn-pill-toggle is-small" data-calw="export" title="${t('ui.export_all_notes_and_events', 'Export all notes and events to .ics')}" data-i18n-title="ui.export_all_notes_and_events">${t('cal.export_ics', 'Export .ics')}</button>
      </div>
    </div>
    <div class="calw-feedlist" data-calw-feedlist></div>
    <button type="button" class="btn-pill-toggle is-small" data-calw="add-feed" aria-expanded="false" aria-controls="calw-feed-form">${t('mw.add_feed', 'Add feed')}</button>
    <form class="calw-feed-form" id="calw-feed-form" data-calw-feedform hidden novalidate>
      <input class="calw-in" type="text" name="name" maxlength="128" placeholder="${t('ui.feed_name_e_g_google', 'Feed Name (e.g. Google Calendar)')}" aria-label="${t('ui.feed_name_e_g_google', 'Feed Name (e.g. Google Calendar)')}" data-i18n-aria-label="ui.feed_name_e_g_google" />
      <input class="calw-in" type="url" name="url" maxlength="1024" placeholder="https://calendar.google.com/calendar/ical/.../basic.ics" aria-label="${t('calw.feed_url', 'Calendar address (.ics)')}" data-i18n-aria-label="calw.feed_url" />
      <div class="calw-row">
        <select class="calw-in" name="color" aria-label="${t('calw.feed_colour', 'Colour')}" data-i18n-aria-label="calw.feed_colour">${FEED_COLOURS.map(colour)}</select>
        <span class="calw-spacer"></span>
        <button type="button" class="btn-pill-toggle is-small" data-calw="cancel-feed">${t('mw.cancel', 'Cancel')}</button>
        <button type="submit" class="btn-pill-toggle is-primary is-small" data-calw-feedsave>${t('ui.connect_sync', 'Connect & sync')}</button>
      </div>
      <p class="kb-sub">${t('mw.to_sync_google_calendar_in_google', 'To sync Google Calendar: In Google Calendar Settings > Integrate calendar > Copy "Secret address in iCal format" (.ics) URL.')}</p>
    </form>
  </aside>`;
}

export function windowHtml() {
  const legend = (cls, key, words) =>
    html`<span class="calw-legend-item"><span class="calw-dot ${cls}" aria-hidden="true"></span>${t(key, words)}</span>`;
  return html`<div id="${WIN_ID}" class="os-window calendar-window" role="dialog" aria-labelledby="calw-title">
    <div class="os-window-header">
      <div class="os-window-title"><svg class="ic calw-ic" aria-hidden="true"><use href="${ICON}"/></svg><span id="calw-title" data-i18n="mgmt.sidebar_calendar">${title()}</span></div>
      <div class="os-window-controls">${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}</div>
    </div>
    <div class="calw-bar">
      <div class="calw-row">
        <button type="button" class="btn-icon calw-step" data-calw="prev" title="${t('cal.prev_month', 'Previous month')}" data-i18n-title="cal.prev_month" aria-label="${t('cal.prev_month', 'Previous month')}" data-i18n-aria-label="cal.prev_month"><span aria-hidden="true">◀</span></button>
        <button type="button" class="btn-pill-toggle is-small" data-calw="today">${t('mw.today', 'Today')}</button>
        <button type="button" class="btn-icon calw-step" data-calw="next" title="${t('cal.next_month', 'Next month')}" data-i18n-title="cal.next_month" aria-label="${t('cal.next_month', 'Next month')}" data-i18n-aria-label="cal.next_month"><span aria-hidden="true">▶</span></button>
        <h2 class="calw-month" data-calw-month aria-live="polite"></h2>
      </div>
      <div class="calw-row" role="group" aria-label="${t('calw.views', 'Show')}" data-i18n-aria-label="calw.views">
        <button type="button" class="cal-filter-pill active" data-calw-view="month" aria-pressed="true">${t('calw.month', 'Month')}</button>
        <button type="button" class="cal-filter-pill" data-calw-view="week" aria-pressed="false">${t('calw.week', 'Week')}</button>
        <button type="button" class="btn-pill-toggle is-small calw-gear" data-calw="feeds" aria-expanded="false" aria-controls="calw-feeds" title="${t('calw.feeds', 'Outside calendars')}" data-i18n-title="calw.feeds"><svg class="ic" aria-hidden="true"><use href="#i-management"/></svg><span>${t('calw.feeds', 'Outside calendars')}</span></button>
      </div>
    </div>
    <div class="calw-body">
      <section class="calw-main" aria-labelledby="calw-title">
        <div class="modal-calendar-grid calw-grid" data-calw-grid></div>
        <div class="calw-legend">${legend('is-note', 'mw.note_reminder', 'Note / reminder')}${legend('is-task', 'wid.note_type_task', 'Task')}${legend('is-synced', 'mw.synced_feed', 'Synced feed')}${legend('is-holiday', 'wid.legend_holiday', 'Holiday')}</div>
      </section>
      <section class="calw-day" aria-labelledby="calw-day-title">
        <div class="calw-day-head">
          <div><h3 class="calw-h" id="calw-day-title" data-calw-daytitle></h3><div class="kb-sub" data-calw-daysub></div></div>
          <div class="calw-row" role="group" aria-label="${t('calw.filter', 'Show on this day')}" data-i18n-aria-label="calw.filter">
            ${filterPill('all', 'mw.all', 'All')}${filterPill('note', 'mw.notes', 'Notes')}${filterPill('reminder', 'mw.reminders', 'Reminders')}${filterPill('task', 'mw.tasks', 'Tasks')}${filterPill('synced', 'mw.synced', 'Synced')}
          </div>
        </div>
        ${editorHtml()}
        <div class="cal-push-hint calw-hint" data-calw-hint role="status" hidden></div>
        <div class="calw-agenda" data-calw-agenda></div>
      </section>
      ${feedsHtml()}
    </div>
  </div>`;
}

/* ---------- drawing ---------- */

function dayCellHtml(key, opts) {
  const items = state.events[key] || [];
  const cls = [
    'cal-day',
    opts.other ? 'cal-other-month' : '',
    key === keyOf(new Date()) ? 'cal-today' : '',
    key === state.day ? 'cal-selected' : '',
    opts.holiday ? 'cal-holiday' : '',
    items.length ? 'has-notes' : '',
    items.some((e) => e.type === 'task') ? 'has-task' : '',
  ]
    .filter(Boolean)
    .join(' ');
  const label = new Intl.DateTimeFormat(currentLocale(), { weekday: 'long', day: 'numeric', month: 'long' }).format(
    dateOf(key)
  );
  return html`<button type="button" class="${cls}" data-date-key="${key}" aria-pressed="${key === state.day ? 'true' : 'false'}" aria-label="${label}">${dateOf(key).getDate()}</button>`;
}

function holidaysAround(year) {
  const country = getActiveCountry();
  return {
    ...getHolidaysForYear(year - 1, country),
    ...getHolidaysForYear(year, country),
    ...getHolidaysForYear(year + 1, country),
  };
}

/** The month around the cursor: from the Sunday before the 1st to the Saturday after the last day. */
export function monthKeys(year, month) {
  const first = new Date(year, month, 1);
  const start = new Date(year, month, 1 - first.getDay());
  const last = new Date(year, month + 1, 0);
  const cells = first.getDay() + last.getDate() + ((7 - ((first.getDay() + last.getDate()) % 7)) % 7);
  return Array.from({ length: cells }, (_, i) =>
    keyOf(new Date(start.getFullYear(), start.getMonth(), start.getDate() + i))
  );
}

function renderMonth(grid) {
  const y = state.cursor.getFullYear();
  const m = state.cursor.getMonth();
  const holidays = holidaysAround(y);
  const heads = weekdayInitials().map((d) => html`<div class="cal-weekday" aria-hidden="true">${d}</div>`);
  const cells = monthKeys(y, m).map((key) =>
    dayCellHtml(key, { other: dateOf(key).getMonth() !== m, holiday: (holidays[key] || []).length > 0 })
  );
  grid.classList.remove('is-week');
  grid.innerHTML = html`${heads}${cells}`;
}

function renderWeek(grid) {
  const days = weekDays(state.day);
  const holidays = holidaysAround(dateOf(state.day).getFullYear());
  const col = (key) => {
    const items = state.events[key] || [];
    const list = items
      .slice(0, 4)
      .map(
        (it) =>
          html`<li class="calw-week-item${it.completed ? ' is-done' : ''}">${it.time ? html`<span class="calw-mono">${it.time}</span> ` : ''}${it.title}</li>`
      );
    const more =
      items.length > 4 ? html`<li class="kb-sub">${t('calw.more', '+{n} more', { n: items.length - 4 })}</li>` : '';
    return html`<div class="calw-week-col">${dayCellHtml(key, { holiday: (holidays[key] || []).length > 0 })}<ul class="calw-week-list">${list}${more}</ul></div>`;
  };
  const heads = weekdayInitials().map((d) => html`<div class="cal-weekday" aria-hidden="true">${d}</div>`);
  grid.classList.add('is-week');
  grid.innerHTML = html`${heads}${days.map(col)}`;
}

function renderBar() {
  const month = $('[data-calw-month]');
  const shown = state.view === 'week' ? dateOf(state.day) : state.cursor;
  if (month) month.textContent = monthTitle(shown.getFullYear(), shown.getMonth(), 'long');
  const week = state.view === 'week';
  const prev = $('[data-calw="prev"]');
  const next = $('[data-calw="next"]');
  const prevWords = week ? t('calw.prev_week', 'Previous week') : t('cal.prev_month', 'Previous month');
  const nextWords = week ? t('calw.next_week', 'Next week') : t('cal.next_month', 'Next month');
  prev?.setAttribute('aria-label', prevWords);
  prev?.setAttribute('title', prevWords);
  next?.setAttribute('aria-label', nextWords);
  next?.setAttribute('title', nextWords);
  win()
    ?.querySelectorAll('[data-calw-view]')
    .forEach((b) => {
      const on = /** @type {HTMLElement} */ (b).dataset.calwView === state.view;
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
}

export function renderGrid() {
  const grid = $('[data-calw-grid]');
  if (!grid) return;
  renderBar();
  if (state.view === 'week') renderWeek(grid);
  else renderMonth(grid);
}

function cardHtml(item) {
  const isTask = item.type === 'task';
  const synced = item.source === 'synced';
  const icon = synced ? '🌐' : item.type === 'reminder' ? '⏰' : item.type === 'event' ? '📅' : '📝';
  const name = synced
    ? html`<span class="cal-agenda-title cag-title">${item.title}</span>`
    : html`<button type="button" class="cal-agenda-title cag-title calw-edit" data-calw-edit title="${t('calw.edit', 'Change this item')}" data-i18n-title="calw.edit">${item.title}</button>`;
  const del = synced
    ? ''
    : html`<button type="button" class="btn-icon cag-del" data-calw-del title="${t('ui.delete_note', 'Delete note')}" data-i18n-title="ui.delete_note" aria-label="${t('ui.delete_note', 'Delete note')}" data-i18n-aria-label="ui.delete_note">🗑️</button>`;
  return html`<div class="cal-agenda-card${item.completed ? ' completed' : ''}" data-item-id="${item.id || ''}">
    ${isTask ? html`<input type="checkbox" class="cal-task-check cag-done" aria-label="${t('wid.note_type_task', 'Task')}: ${item.title}" ${item.completed ? 'checked' : ''} />` : html`<span class="cag-kind" aria-hidden="true">${icon}</span>`}
    <div class="cag-body">
      <div class="cag-head">${name}<div class="cag-tags">${remindBellHtml(item)}${item.time ? html`<span class="cag-time">${item.time}</span>` : ''}${synced ? html`<span class="cag-badge-warn">${item.feed_name || t('mw.synced', 'Synced')}</span>` : html`<span class="cag-badge">${item.category || 'General'}</span>`}${del}</div></div>
      ${item.description ? html`<div class="cag-note">${item.description}</div>` : ''}
    </div>
  </div>`;
}

export function renderAgenda() {
  const list = $('[data-calw-agenda]');
  if (!list) return;
  const key = state.day;
  const titleEl = $('[data-calw-daytitle]');
  if (titleEl) {
    titleEl.textContent = new Intl.DateTimeFormat(currentLocale(), {
      weekday: 'long',
      month: 'long',
      day: 'numeric',
      year: 'numeric',
    }).format(dateOf(key));
  }
  const all = state.events[key] || [];
  const sub = $('[data-calw-daysub]');
  if (sub)
    sub.textContent = t('w.agenda_n', '{n, plural, one {# item on this day} other {# items on this day}}', {
      n: all.length,
    });
  const items = all.filter(
    (it) => state.filter === 'all' || (state.filter === 'synced' ? it.source === 'synced' : it.type === state.filter)
  );
  const country = getActiveCountry();
  const holidays = getHolidaysForYear(dateOf(key).getFullYear(), country)[key] || [];
  const holiday = holidays.length
    ? html`<div class="cag-holiday"><span class="cag-holiday-icon" aria-hidden="true">🎉</span><div><div class="cag-holiday-name">${t('w.holiday_named', 'Public holiday: {name}', { name: holidays.map((h) => h.name || h.localName).join(' / ') })}</div><div class="cag-muted">${t('w.holiday_country', 'Public holiday in {country}', { country })}</div></div></div>`
    : '';
  const body = items.length
    ? items.map(cardHtml)
    : html`<div class="cag-empty"><div class="cag-empty-icon" aria-hidden="true">📝</div><div class="cag-empty-title">${t('cal.empty_agenda', 'No notes or reminders for this day.')}</div><div class="cag-empty-sub">${t('w.agenda_empty', 'Add a task, reminder or note in the box above.')}</div></div>`;
  list.innerHTML = html`${holiday}${body}`;
}

/** The feed's line: how many events and where they come from (NFEAT-7). */
export function feedMeta(feed) {
  const count = feed.event_count || 0;
  const source = feed.provider === 'family' ? t('w.feed_family', 'Family calendar') : 'iCal';
  return t('w.feed_meta', '{count, plural, one {# event} other {# events}} · {source}', { count, source });
}

export function renderFeeds() {
  const box = $('[data-calw-feedlist]');
  if (!box) return;
  if (!state.feeds.length) {
    box.innerHTML = html`<div class="cfl-empty">${t('w.no_feeds', 'No outside calendars yet. Choose "Add feed" to add a Google or Apple calendar.')}</div>`;
    return;
  }
  box.innerHTML = html`${state.feeds.map(
    (f) => html`<div class="cfl-row" data-feed-id="${f.id}">
      <div class="cfl-main"><span class="calw-dot" data-feed-colour aria-hidden="true"></span><div><div class="cfl-name">${f.name}</div><div class="cfl-sub">${feedMeta(f)}</div>${f.error ? html`<div class="cfl-sub calw-error">${f.error}</div>` : ''}</div></div>
      <button type="button" class="btn-icon cfl-del" data-calw-delfeed title="${t('ui.delete_feed', 'Delete feed')}" data-i18n-title="ui.delete_feed" aria-label="${t('ui.delete_feed', 'Delete feed')}: ${f.name}">🗑️</button>
    </div>`
  )}`;
  // the feed's own colour, set as a property (a stored token or an older feed's hex value)
  box.querySelectorAll('[data-feed-colour]').forEach((dot, i) => {
    /** @type {HTMLElement} */ (dot).style.background = String(state.feeds[i]?.color || 'var(--brand)');
  });
}

/* ---------- the server ---------- */

/** The person's items for the month around the cursor (and the week's days when they cross it). */
export async function loadEvents() {
  const shown = state.view === 'week' ? dateOf(state.day) : state.cursor;
  const [from, to] = eventRange(shown.getFullYear(), shown.getMonth());
  try {
    const data = await api.get(`/api/calendar/events?start_date=${from}&end_date=${to}`);
    /** @type {Record<string, any[]>} */
    const byDay = {};
    for (const ev of data?.events || []) {
      if (!ev.date) continue;
      (byDay[ev.date] ||= []).push(ev);
    }
    state.events = byDay;
  } catch (err) {
    console.warn('Could not read the calendar:', err);
  }
  renderGrid();
  renderAgenda();
}

export async function loadFeeds() {
  try {
    const data = await api.get('/api/calendar/feeds');
    state.feeds = Array.isArray(data?.feeds) ? data.feeds : [];
  } catch (err) {
    console.warn('Could not read the calendar feeds:', err);
  }
  renderFeeds();
}

/** The desktop widget's dots follow a change made here. */
function refreshWidget() {
  fetchCalendarEvents().catch?.(() => {});
}

/* ---------- the editor ---------- */

/** Opens an item in the editor (null: a new one on the chosen day). */
export function editItem(item) {
  const form = $('[data-calw-editor]');
  if (!form) return;
  state.editing = item;
  const f = form.elements;
  f.title.value = item?.title || '';
  f.time.value = item ? item.time || '' : '12:00';
  f.type.value = item?.type || 'note';
  f.description.value = item?.description || '';
  f.category.value = item?.category || '';
  f.date.value = item?.date || state.day;
  f.remind.value = item?.remind_minutes == null ? '' : String(item.remind_minutes);
  $('[data-calw-save]').textContent = item ? t('calw.save', 'Save changes') : t('cal.add_note', '+ Add');
  $('[data-calw="cancel-edit"]').hidden = !item;
  if (item) f.title.focus();
}

export async function saveEditor() {
  const form = $('[data-calw-editor]');
  if (!form) return false;
  const f = form.elements;
  const titleText = f.title.value.trim();
  if (!titleText) {
    showToast(t('toast.please_enter_a_title_for_the', 'Please enter a title for the note/reminder'), 'warning');
    f.title.focus();
    return false;
  }
  const date = DAY_RE.test(f.date.value) ? f.date.value : state.day;
  const body = {
    date,
    time: f.time.value || '',
    title: titleText,
    type: f.type.value || 'note',
    description: f.description.value.trim(),
    category: f.category.value.trim() || 'General',
    remind_minutes: remindValue(f.remind.value),
  };
  try {
    if (state.editing) {
      await api.patch(`/api/calendar/notes/${encodeURIComponent(state.editing.id)}`, body);
      showToast(t('calw.saved', 'Changes saved'), 'success');
    } else {
      await api.post('/api/calendar/notes', { ...body, completed: false });
      showToast(t('cal.note_added', 'Note added successfully'), 'success');
    }
  } catch (err) {
    showToast(
      t('toast.failed_add_note', 'Failed to add note: {error}', { error: /** @type {any} */ (err).message }),
      'error'
    );
    return false;
  }
  editItem(null);
  if (date !== state.day) selectDay(date);
  await loadEvents();
  refreshWidget();
  return true;
}

function itemById(id) {
  return (state.events[state.day] || []).find((it) => it.id === id) || null;
}

async function deleteItem(id) {
  try {
    await api.delete(`/api/calendar/notes/${encodeURIComponent(id)}`);
    showToast(t('toast.note_deleted', 'Note deleted'), 'info');
  } catch (err) {
    showToast(
      t('toast.failed_delete_note', 'Failed to delete note: {error}', { error: /** @type {any} */ (err).message }),
      'error'
    );
    return;
  }
  if (state.editing?.id === id) editItem(null);
  await loadEvents();
  refreshWidget();
}

async function toggleDone(id, box) {
  try {
    await api.patch(`/api/calendar/notes/${encodeURIComponent(id)}`, { completed: box.checked });
    const it = itemById(id);
    if (it) it.completed = box.checked;
    box.closest('.cal-agenda-card')?.classList.toggle('completed', box.checked);
  } catch (err) {
    box.checked = !box.checked;
    showToast(
      t('toast.failed_update_task', 'Failed to update task: {error}', { error: /** @type {any} */ (err).message }),
      'error'
    );
  }
}

/* ---------- the outside calendars ---------- */

function showFeeds(open) {
  const pane = $('#calw-feeds');
  if (!pane) return;
  pane.hidden = !open;
  $('[data-calw="feeds"]')?.setAttribute('aria-expanded', open ? 'true' : 'false');
  if (open) loadFeeds();
}

function showFeedForm(open) {
  const form = $('[data-calw-feedform]');
  if (!form) return;
  form.hidden = !open;
  $('[data-calw="add-feed"]')?.setAttribute('aria-expanded', open ? 'true' : 'false');
  if (open) form.elements.name.focus();
}

export async function addFeed() {
  const form = $('[data-calw-feedform]');
  if (!form) return false;
  const f = form.elements;
  const name = f.name.value.trim();
  const url = f.url.value.trim();
  if (!name || !url) {
    showToast(
      t('toast.please_enter_feed_name_and_valid', 'Please enter feed name and valid iCal (.ics) URL'),
      'warning'
    );
    return false;
  }
  const btn = $('[data-calw-feedsave]');
  btn.disabled = true;
  try {
    const res = await api.post('/api/calendar/feeds', {
      name,
      url,
      color: f.color.value,
      provider: 'google',
      enabled: true,
    });
    showToast(
      t('toast.connected_events_synced', 'Connected {name} ({event_count} events synced)', {
        name,
        event_count: res?.feed?.event_count || 0,
      }),
      'success'
    );
    form.reset();
    showFeedForm(false);
  } catch (err) {
    const e = /** @type {any} */ (err);
    showToast(
      t('toast.failed_connect_feed', 'Failed to connect feed: {error}', { error: e.body?.detail || e.message }),
      'error'
    );
    return false;
  } finally {
    btn.disabled = false;
  }
  await Promise.all([loadFeeds(), loadEvents()]);
  refreshWidget();
  return true;
}

async function deleteFeed(id) {
  try {
    await api.delete(`/api/calendar/feeds/${encodeURIComponent(id)}`);
    showToast(t('toast.calendar_feed_removed', 'Calendar feed removed'), 'info');
  } catch (err) {
    showToast(
      t('toast.failed_delete_feed', 'Failed to delete feed: {error}', { error: /** @type {any} */ (err).message }),
      'error'
    );
    return;
  }
  await Promise.all([loadFeeds(), loadEvents()]);
  refreshWidget();
}

async function syncFeeds(btn) {
  btn.disabled = true;
  try {
    const res = await api.post('/api/calendar/sync');
    showToast(
      t('toast.synced_feed_s_with_event_s', 'Synced {synced_feeds} feed(s) with {total_events} event(s)', {
        synced_feeds: (res?.feeds || []).length,
        total_events: res?.total_events || 0,
      }),
      'success'
    );
  } catch (err) {
    showToast(t('toast.sync_failed', 'Sync failed: {error}', { error: /** @type {any} */ (err).message }), 'error');
  } finally {
    btn.disabled = false;
  }
  await Promise.all([loadFeeds(), loadEvents()]);
}

export async function exportIcs() {
  try {
    const token = auth.getToken();
    const res = await fetch('/api/calendar/export', {
      headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...pageHeaders() },
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const url = URL.createObjectURL(await res.blob());
    const a = Object.assign(document.createElement('a'), {
      href: url,
      download: `kiboto_calendar_${keyOf(new Date())}.ics`,
    });
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    showToast(t('toast.calendar_exported_ics', 'Calendar exported (.ics)'), 'success');
    return true;
  } catch (err) {
    showToast(
      t('toast.failed_export_calendar', 'Failed to export calendar: {error}', {
        error: /** @type {any} */ (err).message,
      }),
      'error'
    );
    return false;
  }
}

/* ---------- moving around ---------- */

/** Chooses a day: the month (or week) follows it, the editor makes new items there. */
export function selectDay(key) {
  if (!DAY_RE.test(key)) return;
  const before = state.cursor;
  state.day = key;
  const d = dateOf(key);
  state.cursor = new Date(d.getFullYear(), d.getMonth(), 1);
  if (!state.editing) {
    const f = $('[data-calw-editor]')?.elements;
    if (f) f.date.value = key;
  }
  const moved = before.getFullYear() !== state.cursor.getFullYear() || before.getMonth() !== state.cursor.getMonth();
  renderGrid();
  renderAgenda();
  return moved;
}

/** One month (or week) back or on. */
export function step(by) {
  if (state.view === 'week') {
    const d = dateOf(state.day);
    d.setDate(d.getDate() + 7 * by);
    if (selectDay(keyOf(d))) loadEvents();
    return;
  }
  state.cursor = new Date(state.cursor.getFullYear(), state.cursor.getMonth() + by, 1);
  renderGrid();
  loadEvents();
}

function setView(view) {
  state.view = view === 'week' ? 'week' : 'month';
  renderGrid();
  loadEvents();
}

function onClick(ev) {
  const el = /** @type {HTMLElement} */ (ev.target);
  const act = /** @type {HTMLElement | null} */ (el.closest('[data-calw]'))?.dataset.calw;
  const day = /** @type {HTMLElement | null} */ (el.closest('[data-date-key]'))?.dataset.dateKey;
  const card = /** @type {HTMLElement | null} */ (el.closest('.cal-agenda-card'));
  const view = /** @type {HTMLElement | null} */ (el.closest('[data-calw-view]'))?.dataset.calwView;
  const filter = /** @type {HTMLElement | null} */ (el.closest('[data-calw-filter]'))?.dataset.calwFilter;
  if (act === 'min') return hide('min');
  if (act === 'close') return closeCalendarApp();
  if (act === 'prev') return step(-1);
  if (act === 'next') return step(1);
  if (act === 'today') {
    if (selectDay(keyOf(new Date())) || state.view === 'week') loadEvents();
    return;
  }
  if (act === 'feeds') return showFeeds(Boolean($('#calw-feeds')?.hidden));
  if (act === 'add-feed') return showFeedForm(Boolean($('[data-calw-feedform]')?.hidden));
  if (act === 'cancel-feed') return showFeedForm(false);
  if (act === 'cancel-edit') return editItem(null);
  if (act === 'sync') return syncFeeds(el.closest('button'));
  if (act === 'export') return exportIcs();
  if (view) return setView(view);
  if (filter) {
    state.filter = filter;
    win()
      ?.querySelectorAll('[data-calw-filter]')
      .forEach((b) => {
        const on = /** @type {HTMLElement} */ (b).dataset.calwFilter === filter;
        b.classList.toggle('active', on);
        b.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
    return renderAgenda();
  }
  if (day) {
    if (selectDay(day) || state.view === 'week') loadEvents();
    return;
  }
  const feedRow = /** @type {HTMLElement | null} */ (el.closest('[data-feed-id]'));
  if (feedRow && el.closest('[data-calw-delfeed]')) return deleteFeed(feedRow.dataset.feedId || '');
  if (!card?.dataset.itemId) return;
  const id = card.dataset.itemId;
  if (el.closest('[data-calw-del]')) return deleteItem(id);
  if (el.closest('[data-calw-edit]')) return editItem(itemById(id));
  if (el.classList.contains('cal-task-check')) return toggleDone(id, el);
}

/* ---------- opening and closing ---------- */

function hide(how) {
  const w = win();
  if (!w) return;
  w.classList.add('window-minimized');
  w.classList.remove('open');
  w.style.setProperty('display', 'none', 'important');
  const d = dm();
  if (!d) return;
  if (how === 'close') d.unregister?.(DOCK_ID);
  else d.minimize?.(DOCK_ID);
}

export function closeCalendarApp() {
  const w = win();
  if (!w) return;
  hide('close');
  w.remove(); // the next open reads everything again
  state.editing = null;
}

function ensureWindow() {
  let w = win();
  if (w) return w;
  document.body.insertAdjacentHTML('beforeend', windowHtml());
  w = /** @type {HTMLElement} */ (win());
  w.addEventListener('click', onClick);
  w.querySelector('[data-calw-editor]')?.addEventListener('submit', (ev) => {
    ev.preventDefault();
    saveEditor();
  });
  w.querySelector('[data-calw-feedform]')?.addEventListener('submit', (ev) => {
    ev.preventDefault();
    addFeed();
  });
  makeDraggable(w, w.querySelector('.os-window-header'));
  w.addEventListener('mousedown', () => bringToFront(w));
  return w;
}

/**
 * Opens Calendar (or brings it forward), at a day when one is given (a reminder's link, a day
 * clicked on the desktop widget).
 * @param {{ day?: string }} [opts]
 */
export function openCalendarApp(opts = {}) {
  const fresh = !win();
  const w = ensureWindow();
  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]) d.register(DOCK_ID, w, ICON, title());
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = closeCalendarApp; // the dock's own Close
    d.restore(DOCK_ID);
  }
  w.classList.remove('window-minimized');
  w.classList.add('open');
  w.style.removeProperty('display');
  w.style.display = 'flex';
  bringToFront(w);
  const day = opts?.day && DAY_RE.test(opts.day) ? opts.day : fresh || !state.day ? keyOf(new Date()) : state.day;
  if (fresh) {
    state.view = 'month';
    state.filter = 'all';
    state.events = {};
    state.cursor = new Date();
    editItem(null);
  }
  selectDay(day);
  loadEvents();
  renderPushHint($('[data-calw-hint]')).catch(() => {});
  return w;
}
