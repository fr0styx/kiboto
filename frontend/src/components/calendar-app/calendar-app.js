/**
 * Calendar, an app of its own (D2; rebuilt in calcv-a to its boards): the week (or a day, the
 * month, a list) of the person's own calendars, the shared ones they are in, their links and the
 * public holidays; the little month and the calendars to show on the left; tasks and the chosen
 * day's notes on the right; the event editor as a drawer; its own Settings; on a phone, a week
 * strip over the days' agenda. It opens from Start, the dock, the desktop's calendar widget, the
 * phone's Calendar tile and links (#/calendar, #/calendar/<day> from a reminder, #/calendar/f<id> a
 * file on an event, from a phone's calendar: cal-files.js). The server
 * decides who sees and changes what (backend/api/calendar_app.py). Loaded the first time it
 * opens, never with the page.
 */
import { loadTexts, t } from '../../i18n.js';
import { KibotoEventBus } from '../../event-bus.js';
import { setStateHooks, applyPendingAppState } from '../dock/app-state-registry.js';
import { html } from '../../html.js';
import { formatDate } from '../../format.js';
import { api } from '../../api.js';
import { readSwr, writeSwr, isSwrSame } from '../../app-swr.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { canOpen, currentUser } from '../../route-access.js';
import { makeDraggable, bringToFront } from '../dock.js';
import { getActiveCountry, getHolidaysForYear } from '../widgets.js';
import { icon } from './cal-icons.js';
import { parseQuickEvent } from './calendar-nlp.js';
import { bindGridDrag } from './cal-drag.js';
import {
  COLOURS,
  DAY_RE,
  HOUR_PX,
  addDays,
  calName,
  colourClass,
  dateOf,
  dayLong,
  keyOf,
  minutesOf,
  monthName,
  rangeFor,
  rangeTitle,
  stepKey,
  weekKeys,
  weekStart,
  weekdayShort,
} from './cal-model.js';
import {
  agendaHtml,
  asideHtml,
  calendarsOf,
  canDeleteLayer,
  canRecolourLayer,
  canRenameLayer,
  changeable,
  entriesOf,
  gridHtml,
  monthHtml,
  navHtml,
  onDay,
  placeBlocks,
  weekLine,
} from './cal-views.js';
import * as E from './cal-editor.js';
import * as S from './cal-settings.js';
import * as P from './cal-phones.js';
import * as F from './cal-files.js';
import '../../styles/calendar-app-lazy.css';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('calendar');

export const WIN_ID = 'calendar-window';
export const DOCK_ID = 'calendar';
export const ICON = '#i-calendar';
export const VIEWS = /** @type {const} */ (['day', 'week', 'month', 'list']);
const FILE_LINK = /^f[0-9a-f]{16}$/;

/** What the window shows and what it read. */
export const state = {
  view: 'week',
  day: '',
  mini: '',
  page: /** @type {'main'|'settings'} */ ('main'),
  settingsTab: 'me',
  /** @type {any} */ data: null,
  /** @type {any[]} */ feeds: [],
  /** @type {any[]} */ feedList: [],
  /** @type {Record<string, any[]>} */ holidays: {},
  /** @type {Set<string>} */ hidden: new Set(),
  allTasks: false,
  noteFor: '',
  /** @type {'' | 'editor' | 'deleted' | 'search' | 'layers'} */ layer: '',
  /** @type {any[] | null} */ deleted: null,
  /** @type {any[] | null} */ results: null,
  q: '',
  nlp: '',
  /** @type {any} */ menu: null,
  /** @type {any} */ layerMenu: null,
  quickAddCal: false,
  sheetRecolour: '',
  phoneCount: 0, // the person's phone passwords while phones sync (the sidebar's foot)
  seq: 0,
};

const dm = () => /** @type {any} */ (window).DockManager;
const title = () => t('mgmt.sidebar_calendar', 'Calendar');
const win = () => document.getElementById(WIN_ID);
const $ = (/** @type {string} */ sel) => /** @type {any} */ (win()?.querySelector(sel));
export const onPhone = () => document.body.classList.contains('phone-shell');

const PH_BANNER_DISMISS_KEY = 'kb_cal_phbanner_dismissed';
let _phBannerDismissed = null;
function isPhBannerDismissed() {
  if (_phBannerDismissed !== null) return _phBannerDismissed;
  try {
    _phBannerDismissed = window.localStorage?.getItem(PH_BANNER_DISMISS_KEY) === '1';
  } catch {
    _phBannerDismissed = false;
  }
  return _phBannerDismissed;
}
function dismissPhBanner() {
  _phBannerDismissed = true;
  try {
    window.localStorage?.setItem(PH_BANNER_DISMISS_KEY, '1');
  } catch {
    /* storage unavailable */
  }
}

function clearPhoneHeader() {
  /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(WIN_ID);
}

function syncPhoneHeader() {
  const ps = /** @type {any} */ (globalThis).kibotoPhoneShell;
  const w = win();
  if (!ps?.setHeader || !onPhone() || !w || !w.classList.contains('open')) return;
  if (state.page === 'settings') {
    ps.setHeader({
      pageId: WIN_ID,
      title: t('calx.cals_settings', 'Calendars and settings'),
      onBack: () => closeSettings(),
      actions: [],
    });
    return;
  }
  const hasSubLayer = Boolean(F.pick.open || state.layer || state.menu);
  ps.setHeader({
    pageId: WIN_ID,
    title: state.day ? monthName(state.day) : title(),
    onBack: hasSubLayer ? () => /** @type {any} */ (w).pageBack?.() : null,
    actions: [
      {
        id: 'cal-search',
        iconHref: '#i-search',
        ariaLabel: t('calx.search', 'Search events and tasks'),
        onClick: () => {
          state.layer = state.layer === 'search' ? '' : 'search';
          render();
          $('[data-calx-q]')?.focus();
        },
      },
      {
        id: 'cal-settings',
        iconHref: '#i-sliders',
        ariaLabel: t('calx.cals_settings', 'Calendars and settings'),
        onClick: () => openSettings(),
      },
    ],
  });
}
const today = () => keyOf(new Date());

/* ---------- reading ---------- */

/** The days the window asks for: the view's, or on a phone the strip's two weeks. */
export function loadRange() {
  const startsOn = state.data?.prefs?.week_start || 'mon';
  if (onPhone()) {
    const first = weekStart(state.day, startsOn);
    return [first, addDays(first, 13)];
  }
  return rangeFor(state.view, state.day, startsOn);
}

/** @returns {Record<string, any[]>} */
function holidaysFor(start, end) {
  /** @type {Record<string, any[]>} */
  const out = {};
  if (state.data?.prefs?.holidays === 'off') return out;
  let country;
  try {
    country = getActiveCountry();
  } catch {
    return out;
  }
  for (const y of new Set([start.slice(0, 4), end.slice(0, 4)])) {
    const map = getHolidaysForYear(Number(y), country) || {};
    for (const [k, list] of Object.entries(map)) if (k >= start && k <= end) out[k] = list;
  }
  return out;
}

function writeCalendarSwr(start, end, overview, events, feeds) {
  if (!overview || typeof overview !== 'object') return;
  const bundle = { overview, events, feeds, start, end };
  writeSwr(`calendar:overview:${start}:${end}`, bundle);
  const tdy = today();
  if (start <= tdy && tdy <= end) {
    const existingDef = readSwr('calendar:overview:default');
    if (
      !existingDef?.data?.start ||
      !existingDef?.data?.end ||
      (start <= existingDef.data.start && end >= existingDef.data.end)
    ) {
      writeSwr('calendar:overview:default', bundle);
    }
  }
}

/** Reads the days shown: the overview, the links' events and the links. */
export async function load({ fromSwr = null } = {}) {
  const seq = ++state.seq;
  const [start, end] = loadRange();
  const prevSnap = fromSwr ? structuredClone(fromSwr) : null;
  /** @type {any} */
  let loadErr = null;
  const [data, feeds, feedList] = await Promise.all([
    api.get(`/api/calendar/overview?start=${start}&end=${end}`),
    api.get(`/api/calendar/events?start_date=${start}&end_date=${end}`).catch(() => null),
    api.get('/api/calendar/feeds').catch(() => null),
    P.phones.data ? null : P.loadPhones(), // once: the sidebar says how many phones sync
  ]).catch((err) => {
    loadErr = err;
    showToast(err?.message || t('calx.not_read', 'Calendar could not be read just now.'), 'error');
    return [null, null, null];
  });
  if (seq !== state.seq || !win()) return false;
  if (loadErr && (loadErr.status === 401 || loadErr.status === 403)) {
    state.data = null;
    state.feeds = [];
    state.feedList = [];
    state.holidays = holidaysFor(start, end);
    render({ keepEditorLayer: true });
    return false;
  }
  if (data) {
    const fresh = !state.data;
    state.data = data;
    if (fresh) {
      state.hidden = new Set(data.prefs?.hidden || []);
      if (!onPhone() && VIEWS.includes(data.prefs?.view)) state.view = data.prefs.view;
    }
    writeCalendarSwr(start, end, data, feeds, feedList);
    if (feeds) {
      state.feeds = (feeds.events || []).filter((e) => e.source === 'synced');
    } else if (!fromSwr) {
      state.feeds = [];
    }
    if (feedList) {
      state.feedList = feedList.feeds || [];
    } else if (!fromSwr) {
      state.feedList = [];
    }
  } else if (!state.data) {
    state.feeds = (feeds?.events || []).filter((e) => e.source === 'synced');
    state.feedList = feedList?.feeds || [];
  }
  state.holidays = holidaysFor(start, end);
  if (data && data.prefs && loadRange().join() !== [start, end].join()) return load(); // the week start changed the days
  if (!data && prevSnap) {
    return false;
  }
  const ph = P.phones.data;
  const nextPhoneCount = ph?.on ? (ph.passwords || []).length : 0;
  if (
    prevSnap &&
    isSwrSame(prevSnap, {
      overview: state.data,
      feeds: state.feeds,
      feedList: state.feedList,
      holidays: state.holidays,
      phoneCount: nextPhoneCount,
    })
  ) {
    return true;
  }
  render({ keepEditorLayer: true });
  return true;
}

/** While phones sync, how often the open window looks for changes made elsewhere (ADR 0026). */
export const LIVE_MS = 20000;
let liveTimer = 0;
/** @type {(() => void) | null} */
let _cleanupDrag = null;

/** Something is being looked at or typed: a drawer, a menu, Settings or a field. */
function busy() {
  const a = document.activeElement;
  const typing = !!a && !!win()?.contains(a) && a.matches('input, textarea, select');
  return state.page !== 'main' || !!state.layer || !!state.menu || !!state.layerMenu || state.quickAddCal || typing;
}

/**
 * A phone (or someone else at home) changed the calendars: while phones sync and the window shows
 * its page with nothing open over it, the days shown are read again and drawn only when they changed.
 * @returns {Promise<boolean>} whether a change was drawn
 */
export async function liveTick() {
  const w = win();
  if (!w || !state.data?.phones || document.hidden || w.classList.contains('window-minimized') || busy()) return false;
  const seq = state.seq;
  const [start, end] = loadRange();
  const data = await api.get(`/api/calendar/overview?start=${start}&end=${end}`).catch(() => null);
  if (!data || seq !== state.seq || !win() || busy()) return false;
  if (JSON.stringify(data) === JSON.stringify(state.data)) return false;
  state.data = data;
  render();
  return true;
}

/* ---------- drawing ---------- */

function barHtml() {
  const view = (v, key, words) =>
    html`<button type="button" class="calx-seg-b${state.view === v ? ' is-on' : ''}" data-calx-view="${v}" aria-pressed="${state.view === v ? 'true' : 'false'}">${t(key, words)}</button>`;
  const startsOn = state.data?.prefs?.week_start || 'mon';
  const weekNo = state.data?.prefs?.week_numbers === false ? '' : weekLine(state.view, state.day);
  return html`<div class="calx-bar">
    <button type="button" class="calx-new" data-calx="new">${icon('plus')}<span>${t('calx.new_event', 'New event')}</span></button>
    <button type="button" class="calx-btn" data-calx="today">${t('mw.today', 'Today')}</button>
    <button type="button" class="calx-ib" data-calx="prev" aria-label="${t('calx.back_in_time', 'Earlier')}" data-i18n-aria-label="calx.back_in_time" title="${t('calx.back_in_time', 'Earlier')}" data-i18n-title="calx.back_in_time">${icon('left')}</button>
    <button type="button" class="calx-ib" data-calx="next" aria-label="${t('calx.on_in_time', 'Later')}" data-i18n-aria-label="calx.on_in_time" title="${t('calx.on_in_time', 'Later')}" data-i18n-title="calx.on_in_time">${icon('right')}</button>
    <h2 class="calx-range" aria-live="polite">${rangeTitle(state.view, state.day, startsOn)}</h2><span class="calx-wk">${weekNo}</span>
    <span class="calx-grow"></span>
    <div class="calx-seg" role="group" aria-label="${t('calw.views', 'Show')}" data-i18n-aria-label="calw.views">${view('day', 'calx.v_day', 'Day')}${view('week', 'calw.week', 'Week')}${view('month', 'calw.month', 'Month')}${view('list', 'calx.v_list', 'List')}</div>
    <div class="calx-findwrap"><label class="calx-search">${icon('search')}<input type="search" data-calx-q value="${state.q}" placeholder="${t('calx.search', 'Search events and tasks')}" aria-label="${t('calx.search', 'Search events and tasks')}" data-i18n-aria-label="calx.search" autocomplete="off" /></label><div class="calx-results" data-calx-results hidden></div></div>
    <button type="button" class="calx-ib" data-calx="settings" aria-label="${t('calx.settings_of', 'Calendar settings')}" data-i18n-aria-label="calx.settings_of" title="${t('calx.settings_of', 'Calendar settings')}" data-i18n-title="calx.settings_of">${icon('gear')}</button>
  </div>`;
}

function mainHtml() {
  const k = today();
  const startsOn = state.data?.prefs?.week_start || 'mon';
  if (state.view === 'month') return monthHtml(state, k);
  if (state.view === 'list') return html`<div class="calx-list">${agendaHtml(state, state.day, 31, k)}</div>`;
  const keys = state.view === 'day' ? [state.day] : weekKeys(state.day, startsOn);
  const now = new Date();
  return gridHtml(state, keys, k, now.getHours() * 60 + now.getMinutes());
}

function quickAddPreviewHtml(raw) {
  const parsed = parseQuickEvent(raw);
  if (!parsed.valid) return '';
  const bits = [];
  bits.push(html`<span class="calx-nlp-pill is-title">${parsed.title}</span>`);
  bits.push(html`<span class="calx-nlp-pill">${parsed.date}</span>`);
  if (!parsed.all_day && parsed.time) {
    bits.push(html`<span class="calx-nlp-pill">${parsed.time}–${parsed.end_time}</span>`);
  } else {
    bits.push(html`<span class="calx-nlp-pill">${t('calx.all_day', 'All day')}</span>`);
  }
  if (parsed.repeat?.freq) {
    const repText = parsed.repeat.days?.length
      ? `${parsed.repeat.freq} (${parsed.repeat.days.join(', ')})`
      : parsed.repeat.freq;
    bits.push(html`<span class="calx-nlp-pill is-rep">${repText}</span>`);
  }
  if (parsed.location) {
    bits.push(html`<span class="calx-nlp-pill is-loc">${parsed.location}</span>`);
  }
  return html`<div class="calx-nlp-preview" aria-live="polite">
    <div class="calx-nlp-pills">${bits}</div>
    <button type="button" class="calx-btn is-sm" data-calx="nlp-edit">${t('calx.nlp_edit', 'Edit details')}</button>
  </div>`;
}

function quickAddBarHtml() {
  if (!changeable(state).length) return '';
  const preview = state.nlp.trim() ? quickAddPreviewHtml(state.nlp) : '';
  return html`<div class="calx-nlp-wrap">
    <form class="calx-nlp-form" data-calx-nlpform>
      <label class="calx-nlp-label">
        ${icon('plus')}
        <input
          type="text"
          class="calx-nlp-input"
          name="quick"
          maxlength="240"
          value="${state.nlp}"
          data-calx-nlp
          placeholder="${t('calx.nlp_placeholder', "Quick add: e.g. Dentist tomorrow 3pm, Dinner Fri 7pm-9pm at Mario's")}"
          aria-label="${t('calx.nlp_aria', 'Quick add event in plain English')}"
          autocomplete="off"
        />
      </label>
      <button
        type="submit"
        class="calx-btn is-sm is-primary"
        data-calx-nlp-submit
        title="${t('calx.nlp_add_tip', 'Create event from quick add text')}"
        ${state.nlp.trim() ? '' : 'disabled'}
      >
        ${t('calx.add', 'Add')}
      </button>
    </form>
    <div data-calx-nlp-preview>${preview}</div>
  </div>`;
}

function desktopHtml() {
  return html`${barHtml()}${quickAddBarHtml()}<div class="calx-body"><nav class="calx-nav" aria-label="${t('calx.calendars', 'Calendars')}" data-i18n-aria-label="calx.calendars">${navHtml(state, today())}</nav><main class="calx-main" data-calx-main>${mainHtml()}</main><aside class="calx-aside" aria-label="${t('calx.tasks_notes', 'Tasks and notes')}" data-i18n-aria-label="calx.tasks_notes">${asideHtml(state, today())}</aside></div><div class="calx-layer" data-calx-layer></div>`;
}

function phoneHtml() {
  const startsOn = state.data?.prefs?.week_start || 'mon';
  const entries = entriesOf(state);
  const k = today();
  const strip = weekKeys(state.day, startsOn).map((d) => {
    const colours = [...new Set(onDay(entries, d).map((e) => e.colour))].slice(0, 3);
    const on = d === state.day;
    return html`<button type="button" class="calx-sday${on ? ' is-on' : ''}${d === k ? ' is-today' : ''}" data-calx-day="${d}" aria-pressed="${on ? 'true' : 'false'}" aria-label="${dayLong(d)}"><span>${weekdayShort(d)}</span><strong>${dateOf(d).getDate()}</strong><span class="calx-sdots" aria-hidden="true">${colours.map((c) => html`<i class="calx-dot calc-${c}"></i>`)}</span></button>`;
  });
  const find =
    state.layer === 'search'
      ? html`<div class="calx-phfind"><label class="calx-search">${icon('search')}<input type="search" data-calx-q value="${state.q}" placeholder="${t('calx.search', 'Search events and tasks')}" aria-label="${t('calx.search', 'Search events and tasks')}" data-i18n-aria-label="calx.search" autocomplete="off" /></label><div class="calx-results" data-calx-results hidden></div></div>`
      : '';
  const allLayers = [...calendarsOf(state).values()];
  const hiddenCount = state.hidden.size;
  const layersBtn = html`<button type="button" class="calx-phcal is-layers${hiddenCount ? ' has-hidden' : ''}" data-calx="ph-layers" aria-haspopup="dialog">${icon('layers', 'calx-phcal-ic')}<span>${t('calx.g_layers', 'Layers')}${hiddenCount ? ` (${hiddenCount})` : ''}</span></button>`;
  const calChips = allLayers.map((c) => {
    const shown = !state.hidden.has(c.id);
    const ic = c.layerIcon ? icon(c.layerIcon, 'calx-phcal-ic') : '';
    return html`<button type="button" class="calx-phcal${shown ? ' is-on' : ''}" data-calx-show="${c.id}" aria-pressed="${shown ? 'true' : 'false'}"><i class="calx-dot ${colourClass(c.colour)}" aria-hidden="true"></i>${ic}<span>${calName(c)}</span></button>`;
  });
  return html`<div class="calx-ph">
    <div class="calx-phtop"><h2>${title()}</h2>
      <button type="button" class="calx-round" data-calx="ph-search" aria-label="${t('calx.search', 'Search events and tasks')}" data-i18n-aria-label="calx.search" aria-pressed="${state.layer === 'search' ? 'true' : 'false'}">${icon('search')}</button>
      <button type="button" class="calx-round" data-calx="settings" aria-label="${t('calx.cals_settings', 'Calendars and settings')}" data-i18n-aria-label="calx.cals_settings">${icon('sliders')}</button></div>
    ${find}
    ${html`<div class="calx-phcals" role="group" aria-label="${t('calx.calendars', 'Calendars')}">${layersBtn}${calChips}</div>`}
    <div class="calx-phmonth"><strong>${monthName(state.day)}</strong>
      <button type="button" class="calx-round is-flat" data-calx="prev" aria-label="${t('calx.prev_week', 'Week before')}" data-i18n-aria-label="calx.prev_week">${icon('left')}</button>
      <button type="button" class="calx-round is-flat" data-calx="next" aria-label="${t('calx.next_week', 'Week after')}" data-i18n-aria-label="calx.next_week">${icon('right')}</button></div>
    <div class="calx-strip" role="group" aria-label="${t('calx.this_week', 'This week')}" data-i18n-aria-label="calx.this_week">${strip}</div>
    <form class="calx-phtask" data-calx-taskform>
      <input class="calx-in" name="title" maxlength="256" placeholder="${t('calx.add_task_ph', 'Add a task…')}" aria-label="${t('calx.add_task_ph', 'Add a task…')}" />
      <button type="submit" class="calx-btn is-sm">${t('calx.add', 'Add')}</button>
    </form>
    <div class="calx-agenda" data-calx-main>${agendaHtml(state, state.day, 7, k)}</div>
    ${
      isPhBannerDismissed()
        ? ''
        : html`<div class="calx-phbanner">${icon('phone')}<span>${t('calx.ph_banner', 'Want these in this phone’s own calendar app, with its alerts?')}</span><button type="button" class="calx-link" data-calx="phones">${t('calx.set_up', 'Set up')}</button><button type="button" class="calx-ib calx-phbanner-close" data-calx="dismiss-phbanner" aria-label="${t('common.close', 'Close')}" title="${t('common.close', 'Close')}">${icon('x')}</button></div>`
    }
    <button type="button" class="calx-fab" data-calx="new" aria-label="${t('calx.new_event', 'New event')}" data-i18n-aria-label="calx.new_event">${icon('plus')}</button>
    <div class="calx-layer" data-calx-layer></div>
  </div>`;
}

/** The card for calendars shared with friends' boxes (ADR 0028 F8): its own module and words, loaded
 *  when Settings opens; shown only while Friends' Kiboto is on. */
function drawFriends(app) {
  const mount = /** @type {HTMLElement | null} */ (app.querySelector('[data-calx-fedcal]'));
  if (!mount) return;
  import('./cal-friends.js')
    .then((m) => m.renderFriends(mount, state, load))
    .then(() => mount.isConnected && S.applyFind(app))
    .catch(() => {});
}

/** Draws the page the window is on, keeping the hour grid where it was scrolled. */
export function render({ keepEditorLayer = false } = {}) {
  const app = $('[data-calx-app]');
  if (!app) return;
  const scroller = app.querySelector('[data-calx-scroll]');
  const top = scroller ? scroller.scrollTop : null;
  const focusSel = activeSelector();
  const activeEl = /** @type {HTMLInputElement | HTMLTextAreaElement | null} */ (
    document.activeElement && app.contains(document.activeElement) ? document.activeElement : null
  );
  const selStart = activeEl && typeof activeEl.selectionStart === 'number' ? activeEl.selectionStart : null;
  const selEnd = activeEl && typeof activeEl.selectionEnd === 'number' ? activeEl.selectionEnd : null;
  const qEl = /** @type {HTMLInputElement | null} */ (app.querySelector('[data-calx-q]'));
  if (qEl && qEl.value !== state.q) {
    state.q = qEl.value;
  }
  const existingLayer = keepEditorLayer && state.layer === 'editor' ? app.querySelector('[data-calx-layer]') : null;
  const preservedLayer = existingLayer && existingLayer.querySelector('[data-calx-drawer]') ? existingLayer : null;
  app.classList.toggle('is-phone', onPhone());
  app.classList.toggle('is-settings', state.page === 'settings');
  const ph = P.phones.data;
  state.phoneCount = ph?.on ? (ph.passwords || []).length : 0;
  if (state.page === 'settings') {
    app.innerHTML = String(S.settingsHtml(state));
    S.applyFind(app);
    P.fillPhoneQr(app);
    drawFriends(app);
  } else {
    app.innerHTML = String(onPhone() ? phoneHtml() : desktopHtml());
    placeBlocks(app);
    const grid = app.querySelector('[data-calx-scroll]');
    if (grid) grid.scrollTop = top ?? minutesOf(state.data?.prefs?.day_start || '08:00') * (HOUR_PX / 60);
  }
  if (preservedLayer) {
    const freshLayer = app.querySelector('[data-calx-layer]');
    if (freshLayer) freshLayer.replaceWith(preservedLayer);
  } else {
    renderLayer();
  }
  syncPhoneHeader();
  if (focusSel) {
    const refocus = /** @type {HTMLInputElement | HTMLTextAreaElement | null} */ (app.querySelector(focusSel));
    if (refocus) {
      refocus.focus();
      if (selStart !== null && selEnd !== null && typeof refocus.setSelectionRange === 'function') {
        try {
          refocus.setSelectionRange(selStart, selEnd);
        } catch {
          /* input type may not support selection range */
        }
      }
    }
  }
}

function activeSelector() {
  const a = /** @type {HTMLElement | null} */ (document.activeElement);
  if (!a || !win()?.contains(a)) return '';
  for (const attr of [
    'data-calx',
    'data-calx-view',
    'data-calx-day',
    'data-calx-show',
    'data-calx-field',
    'data-calx-pref',
    'data-calx-stab',
    'data-calx-form',
    'data-calx-phone',
  ]) {
    const v = a.getAttribute(attr);
    if (v !== null) return `[${attr}="${CSS.escape(v)}"]`;
  }
  if (a.hasAttribute('data-calx-q')) return '[data-calx-q]';
  if (a.hasAttribute('data-calx-find')) return '[data-calx-find]';
  return '';
}

function deletedHtml() {
  const items = state.deleted || [];
  const kind = (k) =>
    k === 'task' ? t('calx.task', 'Task') : k === 'note' ? t('calx.note', 'Note') : t('calx.event', 'Event');
  const gone = (s) => formatDate(new Date(s * 1000), { day: 'numeric', month: 'short' }, '');
  return html`<div class="calx-scrim" data-calx="close-layer"></div><aside class="calx-drawer is-narrow" role="dialog" aria-modal="true" aria-labelledby="calx-del-h">
    <div class="calx-dhd"><h3 id="calx-del-h" class="calx-dtitle">${t('calx.recently_deleted', 'Recently deleted')}</h3><button type="button" class="calx-ib calx-dclose" data-calx="close-layer" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn">${icon('x')}</button></div>
    <div class="calx-dbody">${
      items.length
        ? html`<ul class="calx-slist">${items.map((i) => html`<li class="calx-srow"><span class="calx-sn"><strong>${i.title}</strong><span class="calx-hint">${kind(i.kind)}${i.date ? ` · ${dayLong(i.date)}` : ''} · ${t('calx.gone_on', 'gone for good on {day}', { day: gone(i.gone_at) })}</span></span><button type="button" class="calx-btn" data-calx-restore="${i.id}">${t('calx.restore', 'Put back')}</button></li>`)}</ul>`
        : html`<p class="calx-empty">${t('calx.nothing_deleted', 'Nothing was deleted in the last 30 days.')}</p>`
    }
      <p class="calx-hint">${t('calx.kept_30', 'Kept 30 days, up to 5,000 per person, then gone for good.')}</p></div></aside>`;
}

function menuHtml() {
  const m = state.menu;
  return html`<div class="calx-menu" role="menu" data-calx-menu data-top="${m.y}" data-left="${m.x}"><button type="button" class="calx-mi" role="menuitem" data-calx="menu-open">${t('calx.open', 'Open')}</button><button type="button" class="calx-mi" role="menuitem" data-calx="menu-skip">${t('calx.take_out', 'Take this date out')}</button></div>`;
}

function layerMenuHtml() {
  const m = state.layerMenu;
  const cal = m ? calendarsOf(state).get(m.id) : null;
  if (!cal) return '';
  const showAll = state.hidden.size
    ? html`<button type="button" class="calx-mi" role="menuitem" data-calx="show-all-layers">${t('calx.show_all_layers', 'Show all layers')}</button>`
    : '';
  const swatches = canRecolourLayer(cal)
    ? html`<div class="calx-lmenu-sec"><span class="calx-lmenu-lab">${t('calx.recolour', 'Colour')}</span><div class="calx-swatches">${COLOURS.map(
        (c) =>
          html`<button type="button" class="calx-swatch ${colourClass(c)}${cal.colour === c ? ' is-on' : ''}" data-calx-lcolour="${c}" data-layer-id="${cal.id}" aria-label="${c}" aria-pressed="${cal.colour === c ? 'true' : 'false'}"></button>`
      )}</div></div>`
    : '';
  const renamePart = canRenameLayer(cal)
    ? m.renaming
      ? html`<form class="calx-lrename" data-calx-lrename data-layer-id="${cal.id}"><input class="calx-in" name="name" maxlength="${cal.kind === 'feed' ? 128 : 64}" required value="${calName(cal)}" aria-label="${t('calx.cal_name', 'Name')}" /><div class="calx-formrow"><button type="button" class="calx-btn is-sm" data-calx="close-layer">${t('mw.cancel', 'Cancel')}</button><button type="submit" class="calx-btn is-sm is-primary">${t('calx.save', 'Save')}</button></div></form>`
      : html`<button type="button" class="calx-mi" role="menuitem" data-calx="lrename-open">${t('calx.rename', 'Rename')}</button>`
    : '';
  const delPart = canDeleteLayer(cal)
    ? html`<button type="button" class="calx-mi is-danger" role="menuitem" data-calx-ldelete="${cal.id}">${t('calx.delete', 'Delete')}</button>`
    : '';
  return html`<div class="calx-scrim is-clear" data-calx="close-layer"></div>
    <div class="calx-menu calx-lmenu" role="menu" data-calx-menu data-calx-lmenu data-top="${m.y}" data-left="${m.x}">
      <button type="button" class="calx-mi" role="menuitem" data-calx-solo="${cal.id}">${t('calx.only_this_layer', 'Only this layer')}</button>
      ${showAll}${swatches}${renamePart}${delPart}
    </div>`;
}

function layersSheetHtml() {
  const cals = [...calendarsOf(state).values()];
  const row = (c) => {
    const on = !state.hidden.has(c.id);
    const name = calName(c);
    const ic = c.layerIcon ? icon(c.layerIcon, 'calx-cal-ic') : '';
    const recol = canRecolourLayer(c);
    const expanded = recol && state.sheetRecolour === c.id;
    return html`<li class="calx-sheet-item">
      <div class="calx-sheet-row">
        <button type="button" class="calx-cal" role="checkbox" aria-checked="${on ? 'true' : 'false'}" data-calx-show="${c.id}"><span class="calx-box ${colourClass(c.colour)}${on ? ' is-on' : ''}" aria-hidden="true">${on ? icon('check') : ''}</span><span class="calx-cal-n"><span class="calx-cal-t">${ic}${name}</span></span></button>
        <button type="button" class="calx-btn is-sm" data-calx-solo="${c.id}">${t('calx.solo', 'Solo')}</button>
        ${recol ? html`<button type="button" class="calx-ib is-small" data-calx-recolor-toggle="${c.id}" aria-expanded="${expanded ? 'true' : 'false'}" aria-label="${t('calx.recolour', 'Colour')}" title="${t('calx.recolour', 'Colour')}"><span class="calx-dot is-big ${colourClass(c.colour)}" aria-hidden="true"></span></button>` : ''}
      </div>
      ${expanded ? html`<div class="calx-swatches is-sheet">${COLOURS.map((col) => html`<button type="button" class="calx-swatch ${colourClass(col)}${c.colour === col ? ' is-on' : ''}" data-calx-lcolour="${col}" data-layer-id="${c.id}" aria-label="${col}" aria-pressed="${c.colour === col ? 'true' : 'false'}"></button>`)}</div>` : ''}
    </li>`;
  };
  const mine = cals.filter((c) => c.kind === 'personal');
  const shared = cals.filter((c) => c.kind === 'shared');
  const other = cals.filter((c) => c.kind === 'feed' || c.kind === 'friend');
  const layers = cals.filter((c) => c.kind === 'layer' || c.kind === 'holidays');
  const group = (key, words, list) =>
    list.length ? html`<h4 class="calx-gh">${t(key, words)}</h4><ul class="calx-cals">${list.map(row)}</ul>` : '';
  const qadd = state.quickAddCal
    ? html`<form class="calx-qadd" data-calx-qadd>
        <input class="calx-in" name="name" maxlength="64" required placeholder="${t('calx.cal_name', 'Name')}" aria-label="${t('calx.cal_name', 'Name')}" />
        <div class="calx-swatches" role="radiogroup" aria-label="${t('calw.feed_colour', 'Colour')}">${COLOURS.map(
          (c, i) =>
            html`<label class="calx-cpick ${colourClass(c)}"><input type="radio" name="colour" value="${c}"${i === 0 ? ' checked' : ''} aria-label="${c}" /><span aria-hidden="true"></span></label>`
        )}</div>
        <div class="calx-formrow"><button type="button" class="calx-btn is-sm" data-calx="quick-add-cancel">${t('mw.cancel', 'Cancel')}</button><button type="submit" class="calx-btn is-sm is-primary">${t('calx.add', 'Add')}</button></div>
      </form>`
    : '';
  return html`<div class="calx-scrim" data-calx="close-layer"></div>
    <aside class="calx-drawer is-narrow calx-lsheet" role="dialog" aria-modal="true" aria-labelledby="calx-layers-h" data-calx-lsheet>
      <div class="calx-dhd"><h3 id="calx-layers-h" class="calx-dtitle">${t('calx.g_layers', 'Layers')}</h3><button type="button" class="calx-ib calx-dclose" data-calx="close-layer" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn">${icon('x')}</button></div>
      <div class="calx-dbody">
        <div class="calx-formrow is-start">
          <button type="button" class="calx-btn is-sm" data-calx="quick-add-cal">${icon('plus')}<span>${t('calx.new_calendar', 'New calendar')}</span></button>
          ${state.hidden.size ? html`<button type="button" class="calx-btn is-sm" data-calx="show-all-layers">${t('calx.show_all_layers', 'Show all layers')}</button>` : ''}
        </div>
        ${qadd}${group('calx.g_mine', 'Mine', mine)}${group('calx.g_shared', 'Shared', shared)}${group('calx.g_other', 'Other', other)}${group('calx.g_layers', 'Layers', layers)}
      </div>
    </aside>`;
}

/** The drawer, Recently deleted, layers sheet or menu over the page. */
let _peopleReq = 0;

export function renderLayer() {
  const layer = $('[data-calx-layer]');
  if (!layer) return;
  const focusSel = layer.contains(document.activeElement) ? activeSelector() : '';
  if (state.layer === 'editor' && E.draft.form) layer.innerHTML = String(E.drawerHtml(state));
  else if (state.layer === 'deleted') layer.innerHTML = String(deletedHtml());
  else if (state.layer === 'layers') layer.innerHTML = String(layersSheetHtml());
  else if (state.layerMenu) layer.innerHTML = String(layerMenuHtml());
  else if (state.menu) layer.innerHTML = String(menuHtml());
  else layer.innerHTML = '';
  layer.classList.toggle('is-open', Boolean(layer.firstElementChild));
  const menu = /** @type {HTMLElement | null} */ (layer.querySelector('[data-calx-menu]'));
  if (menu) {
    menu.style.setProperty('--top', `${menu.dataset.top}px`);
    menu.style.setProperty('--left', `${menu.dataset.left}px`);
  }
  syncPhoneHeader();
  if (focusSel) /** @type {HTMLElement | null} */ (layer.querySelector(focusSel))?.focus();
}

/* ---------- doing ---------- */

export async function openEditor(id = '', occ = '', day = '', time = '', endTime = '', prefill = null) {
  if (id) {
    try {
      await E.loadDraft(state, id, occ);
    } catch (err) {
      showToast(err?.message || t('calx.not_read', 'Calendar could not be read just now.'), 'error');
      return false;
    }
  } else {
    if (!changeable(state).length) return false;
    E.newDraft(state, day || state.day, time, endTime, prefill);
  }
  E.draft.back = /** @type {HTMLElement | null} */ (document.activeElement);
  const reqId = ++_peopleReq;
  const draftForm = E.draft.form;
  E.draft.people = [];
  state.layer = 'editor';
  state.menu = null;
  renderLayer();
  /** @type {HTMLElement | null} */ (
    $('[data-calx-drawer] [data-calx-field="title"]') || $('[data-calx-drawer] .calx-dclose')
  )?.focus();
  // Populate people & mail eligibility asynchronously without blocking editor open
  api
    .get('/api/calendar/people')
    .then((r) => {
      if (reqId !== _peopleReq || state.layer !== 'editor' || E.draft.form !== draftForm) return;
      E.draft.mail = r?.mail || 'ok';
      E.draft.people = r?.people || [];
      const host = $('[data-calx-people-host]');
      if (host && !host.contains(document.activeElement)) {
        host.innerHTML = String(E.peopleHostHtml(state));
      }
    })
    .catch(() => {});
  return true;
}

function closeLayer() {
  const back = E.draft.back;
  F.closePick();
  state.layer = '';
  state.menu = null;
  state.layerMenu = null;
  state.quickAddCal = false;
  state.sheetRecolour = '';
  state.layerMenu = null;
  state.sheetRecolour = '';
  E.draft.form = null;
  renderLayer();
  if (back && document.contains(back)) back.focus();
}

async function showDeleted() {
  const res = await api.get('/api/calendar/deleted').catch(() => null);
  state.deleted = res?.items || [];
  state.layer = 'deleted';
  renderLayer();
  /** @type {HTMLElement | null} */ ($('[data-calx-layer] .calx-dclose'))?.focus();
}

async function restore(id) {
  try {
    await api.post(`/api/calendar/deleted/${encodeURIComponent(id)}/restore`, {});
    showToast(t('calx.put_back', 'Put back.'), 'success');
  } catch (err) {
    showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
  }
  state.deleted = (await api.get('/api/calendar/deleted').catch(() => null))?.items || [];
  await load();
}

function goTo(day) {
  if (!DAY_RE.test(day)) return;
  state.day = day;
  state.mini = day;
  load();
}

function step(by) {
  const view = onPhone() ? 'week' : state.view;
  goTo(stepKey(view, state.day, by));
}

function setView(view) {
  if (!VIEWS.includes(view)) return;
  state.view = view;
  if (state.data) S.savePref(state, 'view', view);
  load();
}

async function toggleShown(id) {
  if (state.hidden.has(id)) state.hidden.delete(id);
  else state.hidden.add(id);
  render();
  await S.savePref(state, 'hidden', [...state.hidden]);
}

async function soloLayer(id) {
  const all = [...calendarsOf(state).keys()];
  state.hidden = new Set(all.filter((k) => k !== id));
  state.layerMenu = null;
  render();
  await S.savePref(state, 'hidden', [...state.hidden]);
}

async function showAllLayers() {
  state.hidden = new Set();
  state.layerMenu = null;
  render();
  await S.savePref(state, 'hidden', []);
}

async function recolourLayer(id, colour) {
  const cal = calendarsOf(state).get(id);
  if (!cal || !canRecolourLayer(cal)) return;
  try {
    if (cal.kind === 'personal') {
      await api.patch(`/api/calendar/calendars/${encodeURIComponent(cal.id)}`, { colour });
      state.layerMenu = null;
      state.sheetRecolour = '';
      await load();
    } else if (cal.kind === 'feed') {
      await api.patch(`/api/calendar/feeds/${encodeURIComponent(cal.feedId)}`, { color: colour });
      const prevLc = state.data?.prefs?.layer_colours || {};
      if (id in prevLc) {
        const cleaned = { ...prevLc };
        delete cleaned[id];
        await S.savePref(state, 'layer_colours', cleaned);
      }
      state.layerMenu = null;
      state.sheetRecolour = '';
      await load();
    } else {
      const next = { ...(state.data?.prefs?.layer_colours || {}), [id]: colour };
      await S.savePref(state, 'layer_colours', next);
      state.layerMenu = null;
      state.sheetRecolour = '';
      render();
    }
  } catch (err) {
    showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
  }
}

async function renameLayer(id, name) {
  const cal = calendarsOf(state).get(id);
  const clean = name.trim();
  if (!cal || !clean || !canRenameLayer(cal)) return;
  try {
    if (cal.kind === 'personal') {
      await api.patch(`/api/calendar/calendars/${encodeURIComponent(cal.id)}`, { name: clean });
    } else if (cal.kind === 'feed') {
      await api.patch(`/api/calendar/feeds/${encodeURIComponent(cal.feedId)}`, { name: clean });
    }
    state.layerMenu = null;
    await load();
  } catch (err) {
    showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
  }
}

function deleteLayer(id) {
  const cal = calendarsOf(state).get(id);
  if (!cal || !canDeleteLayer(cal)) return;
  state.layerMenu = null;
  renderLayer();
  const name = calName(cal) || t('calx.calendar', 'this calendar');
  showDangerConfirm(
    t('calx.delete_cal_title', 'Delete calendar?'),
    t('calx.delete_cal_msg', 'Delete "{name}"? Its events stay in Recently deleted for 30 days.', { name }),
    async () => {
      try {
        await api.delete(`/api/calendar/calendars/${encodeURIComponent(cal.id)}`);
        showToast(t('calx.cal_deleted', 'Calendar deleted. Its events stay in Recently deleted for 30 days.'), 'info');
        await load();
      } catch (err) {
        showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
      }
    }
  );
}

async function tick(id) {
  const task = (state.data?.tasks || []).find((x) => x.id === id);
  if (!task) return;
  try {
    await api.patch(`/api/calendar/tasks/${encodeURIComponent(id)}`, { done: !task.done });
  } catch (err) {
    showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
  }
  await load();
}

async function removeItem(kind, id) {
  try {
    await api.delete(`/api/calendar/${kind}/${encodeURIComponent(id)}`);
    showToast(t('calx.deleted_toast', 'Deleted. It stays in Recently deleted for 30 days.'), 'info');
  } catch (err) {
    showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
  }
  await load();
}

async function search(q) {
  state.q = q;
  const box = $('[data-calx-results]');
  if (!box) return;
  if (q.trim().length < 2) {
    box.hidden = true;
    return;
  }
  const res = await api.get(`/api/calendar/search?q=${encodeURIComponent(q.trim())}`).catch(() => null);
  if (state.q !== q) return;
  const cals = calendarsOf(state);
  const items = res?.results || [];
  box.innerHTML = String(
    items.length
      ? html`<ul role="list">${items.map((r) => html`<li><button type="button" class="calx-hit" data-calx-hit="${r.kind}" data-id="${r.id}" data-date="${r.date || ''}"><strong>${r.title}</strong><span class="calx-hint">${[r.date ? dayLong(r.date) : '', cals.get(r.calendar) ? (r.kind === 'task' ? t('calx.task', 'Task') : '') : ''].filter(Boolean).join(' · ')}</span></button></li>`)}</ul>`
      : html`<p class="calx-empty">${t('calx.no_hits', 'Nothing found.')}</p>`
  );
  box.hidden = false;
}

async function openHit(btn) {
  const date = btn.dataset.date || '';
  state.q = '';
  if (DAY_RE.test(date)) {
    state.day = date;
    state.mini = date;
    await load();
  }
  if (btn.dataset.calxHit === 'event') openEditor(btn.dataset.id || '', '', date);
}

async function openSettings(tab = 'me') {
  state.page = 'settings';
  state.settingsTab = tab;
  state.layer = '';
  P.phones.made = null; // a phone password is shown once: never again after Settings closed
  P.phones.form = false;
  await S.loadHousehold(state);
  render();
  if (tab === 'house') $('#calx-sec-house')?.scrollIntoView({ block: 'start' });
  /** @type {HTMLElement | null} */ ($('[data-calx="settings-back"]'))?.focus();
}

function closeSettings() {
  state.page = 'main';
  S.ui.form = '';
  S.ui.find = '';
  P.phones.made = null;
  render();
  /** @type {HTMLElement | null} */ ($('[data-calx="settings"]'))?.focus();
}

function slotTime(col, ev) {
  const rect = col.getBoundingClientRect();
  const min = Math.max(0, Math.min(23 * 60 + 30, Math.floor(((ev.clientY - rect.top) / HOUR_PX) * 2) * 30));
  return `${String(Math.floor(min / 60)).padStart(2, '0')}:${String(min % 60).padStart(2, '0')}`;
}

async function afterSave(ok) {
  if (!ok) return;
  const unhideCal = E.draft.unhideOnSave ? E.draft.form?.calendar || '' : '';
  closeLayer();
  if (unhideCal && state.hidden.has(unhideCal)) {
    state.hidden.delete(unhideCal);
    await S.savePref(state, 'hidden', [...state.hidden]);
  }
  await load();
}

/** Where the cursor goes after a files button in the editor: the picker's first row, or back to Attach. */
function focusFiles(act) {
  const inPicker = F.pick.open && act !== 'open' && act !== 'remove';
  const sel = inPicker
    ? '[data-calf-picker] .calf-row, [data-calf-picker] .calf-pclose'
    : '[data-calx-drawer] [data-calf="pick"], [data-calx-drawer] .calf-open, [data-calx-drawer] [data-calx-field="notes"]';
  /** @type {HTMLElement | null} */ ($(sel))?.focus();
}

/** Clicks in the drawer, Recently deleted and the menu. */
async function onLayerClick(el, act) {
  const fileBtn = /** @type {HTMLElement | null} */ (el.closest('[data-calf]'));
  if (fileBtn && state.layer === 'editor' && E.draft.form) {
    const what = fileBtn.dataset.calf || '';
    if (await F.onFilesClick(fileBtn, E.draft.form)) {
      renderLayer();
      focusFiles(what);
    }
    return undefined;
  }
  if (act === 'close-editor' || act === 'close-layer') return closeLayer();
  if (act === 'show-all-layers') return showAllLayers();
  if (act === 'quick-add-cal') {
    state.quickAddCal = !state.quickAddCal;
    renderLayer();
    return $('[data-calx-qadd] input[name="name"]')?.focus();
  }
  if (act === 'quick-add-cancel') {
    state.quickAddCal = false;
    return renderLayer();
  }
  if (act === 'lrename-open' && state.layerMenu) {
    state.layerMenu = { ...state.layerMenu, renaming: true };
    renderLayer();
    return $('[data-calx-lrename] input[name="name"]')?.focus();
  }
  const soloBtn = /** @type {HTMLElement | null} */ (el.closest('[data-calx-solo]'));
  if (soloBtn) return soloLayer(soloBtn.dataset.calxSolo || '');
  const lcolBtn = /** @type {HTMLElement | null} */ (el.closest('[data-calx-lcolour]'));
  if (lcolBtn) return recolourLayer(lcolBtn.dataset.layerId || '', lcolBtn.dataset.calxLcolour || '');
  const ldelBtn = /** @type {HTMLElement | null} */ (el.closest('[data-calx-ldelete]'));
  if (ldelBtn) return deleteLayer(ldelBtn.dataset.calxLdelete || '');
  const recTog = /** @type {HTMLElement | null} */ (el.closest('[data-calx-recolor-toggle]'));
  if (recTog) {
    const lid = recTog.dataset.calxRecolorToggle || '';
    state.sheetRecolour = state.sheetRecolour === lid ? '' : lid;
    return renderLayer();
  }
  const sheetShow = /** @type {HTMLElement | null} */ (el.closest('[data-calx-show]'));
  if (sheetShow) return toggleShown(sheetShow.dataset.calxShow || '');
  if (act === 'save') return afterSave(await E.saveDraft());
  if (act === 'delete') return afterSave(await E.deleteDraft());
  if (act === 'menu-open') return openEditor(state.menu.id, state.menu.occ);
  if (act === 'menu-skip') {
    const m = state.menu;
    state.menu = null;
    renderLayer();
    try {
      await api.delete(`/api/calendar/events/${encodeURIComponent(m.id)}?scope=one&occ=${m.occ}`);
      showToast(t('calx.taken_out', 'That date is taken out. It stays in the other dates.'), 'info');
    } catch (err) {
      showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
    }
    return load();
  }
  const restoreBtn = /** @type {HTMLElement | null} */ (el.closest('[data-calx-restore]'));
  if (restoreBtn) return restore(restoreBtn.dataset.calxRestore || '');
  const ans = /** @type {HTMLElement | null} */ (el.closest('[data-calx-answer]'));
  if (ans && E.draft.ev) {
    const ok = await E.answer(ans.dataset.calxAnswer).then(
      () => true,
      (err) => showToast(err?.message || '', 'error')
    );
    if (ok) load(); // a yes shows it plain, a no takes it out of the views behind
    return renderLayer();
  }
  if (state.layer === 'editor' && E.clickInDrawer(el)) renderLayer();
  return undefined;
}

/** Clicks in Settings. */
async function onSettingsClick(el, act) {
  if (act === 'settings-back') return closeSettings();
  if (act === 'sform-cancel') {
    S.ui.form = '';
    return render();
  }
  if (act === 'export') {
    const sel = /** @type {HTMLSelectElement | null} */ ($('[data-calx-export-cal]'));
    return S.exportIcs(sel?.value || '');
  }
  if (act === 'import-ics') {
    /** @type {HTMLInputElement | null} */ ($('[data-calx-import-file]'))?.click();
    return undefined;
  }
  if (act === 'office-copy') return (await S.copyOffice(el.closest('[data-calx]'))) ? load() : undefined;
  const phoneBtn = /** @type {HTMLElement | null} */ (el.closest('[data-calx-phone]'));
  if (phoneBtn) {
    if (await P.onPhoneClick(phoneBtn)) render();
    return /** @type {HTMLElement | null} */ ($('[data-calx-phoneform] input'))?.focus();
  }
  if (act === 'away') return /** @type {any} */ (window).openManagementSection?.('mgmt-sec-away');
  const tab = /** @type {HTMLElement | null} */ (el.closest('[data-calx-stab]'));
  if (tab) {
    state.settingsTab = tab.dataset.calxStab || 'me';
    render();
    return $(state.settingsTab === 'house' ? '#calx-sec-house' : '#calx-sec-me')?.scrollIntoView({ block: 'start' });
  }
  const form = /** @type {HTMLElement | null} */ (el.closest('[data-calx-form]'));
  if (form) {
    const want = form.dataset.calxForm || '';
    S.ui.form = S.ui.form === want ? '' : want;
    render();
    return /** @type {HTMLElement | null} */ ($('[data-calx-sform] input, [data-calx-sform] button'))?.focus();
  }
  const pref = /** @type {HTMLElement | null} */ (el.closest('[data-calx-pref]'));
  if (pref) {
    const raw = pref.dataset.value;
    const value = raw === 'true' ? true : raw === 'false' ? false : raw;
    if (await S.savePref(state, pref.dataset.calxPref || '', value)) render();
    return undefined;
  }
  const ownDel = /** @type {HTMLElement | null} */ (el.closest('[data-calx-delown]'));
  if (ownDel) {
    const calId = ownDel.dataset.calxDelown || '';
    const name = ownDel.dataset.calxCalname || t('calx.calendar', 'this calendar');
    showDangerConfirm(
      t('calx.delete_cal_title', 'Delete calendar?'),
      t('calx.delete_cal_msg', 'Delete "{name}"? Its events stay in Recently deleted for 30 days.', { name }),
      async () => {
        try {
          await api.delete(`/api/calendar/calendars/${encodeURIComponent(calId)}`);
          showToast(
            t('calx.cal_deleted', 'Calendar deleted. Its events stay in Recently deleted for 30 days.'),
            'info'
          );
          S.ui.form = '';
          await load();
        } catch (err) {
          showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
        }
      }
    );
    return undefined;
  }
  const feed = /** @type {HTMLElement | null} */ (el.closest('[data-calx-delfeed]'));
  if (feed) {
    const feedId = feed.dataset.calxDelfeed || '';
    const fObj = (state.feedList || []).find((x) => x.id === feedId);
    showDangerConfirm(
      t('calx.remove_feed_title', 'Remove subscribed link?'),
      t('calx.remove_feed_msg', 'Remove "{name}" from your calendars?', { name: fObj?.name || feedId }),
      async () => {
        try {
          await api.delete(`/api/calendar/feeds/${encodeURIComponent(feedId)}`);
          await load();
        } catch (err) {
          showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
        }
      }
    );
    return undefined;
  }
  const shared = /** @type {HTMLElement | null} */ (el.closest('[data-calx-delshared]'));
  if (shared) {
    const calId = shared.dataset.calxDelshared || '';
    const cObj = (S.ui.household?.calendars || []).find((x) => x.id === calId);
    showDangerConfirm(
      t('calx.delete_shared_title', 'Delete shared calendar?'),
      t('calx.delete_shared_msg', 'Delete "{name}"? Its events stay in Recently deleted for 30 days.', {
        name: cObj?.name || calId,
      }),
      async () => {
        try {
          await api.delete(`/api/calendar/shared/${encodeURIComponent(calId)}`);
          S.ui.form = '';
          await S.loadHousehold(state);
          await load();
        } catch (err) {
          showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
        }
      }
    );
    return undefined;
  }
  return undefined;
}

async function onClick(ev) {
  const el = /** @type {HTMLElement} */ (ev.target);
  const act = /** @type {HTMLElement | null} */ (el.closest('[data-calx]'))?.dataset.calx || '';
  if (el.matches('.calx-datef input')) {
    try {
      /** @type {HTMLInputElement} */ (el).showPicker?.();
    } catch {
      /* the browser opens it its own way */
    }
  }
  if (act === 'min') return hide('min');
  if (act === 'close') return closeCalendarApp();
  if (act === 'nlp-edit') {
    const parsed = parseQuickEvent(state.nlp);
    if (parsed.valid) {
      state.nlp = '';
      return openEditor('', '', parsed.date, parsed.time, parsed.end_time, parsed);
    }
    return undefined;
  }
  if (el.closest('[data-calx-layer]')) return onLayerClick(el, act);
  if (state.menu || state.layerMenu) {
    state.menu = null;
    state.layerMenu = null;
    renderLayer();
  }
  if (act === 'deleted') return showDeleted();
  if (act === 'settings') return openSettings();
  if (act === 'dismiss-phbanner') {
    dismissPhBanner();
    return render();
  }
  if (act === 'phones') {
    await openSettings();
    return $('[data-calx-card~="phones"]')?.scrollIntoView({ block: 'start' });
  }
  if (state.page === 'settings') return onSettingsClick(el, act);
  if (act === 'new') return openEditor('', '', state.day);
  if (act === 'today') return goTo(today());
  if (act === 'prev') return step(-1);
  if (act === 'next') return step(1);
  if (act === 'mini-prev' || act === 'mini-next') {
    state.mini = stepKey('month', state.mini, act === 'mini-prev' ? -1 : 1);
    return render();
  }
  if (act === 'show-all-layers') return showAllLayers();
  if (act === 'quick-add-cal') {
    state.quickAddCal = !state.quickAddCal;
    render();
    return $('[data-calx-qadd] input[name="name"]')?.focus();
  }
  if (act === 'quick-add-cancel') {
    state.quickAddCal = false;
    return render();
  }
  if (act === 'ph-layers') {
    state.layer = 'layers';
    state.layerMenu = null;
    state.quickAddCal = false;
    state.sheetRecolour = '';
    renderLayer();
    return $('[data-calx-lsheet] [data-calx="close-layer"]')?.focus();
  }
  if (act === 'ph-search') {
    state.layer = state.layer === 'search' ? '' : 'search';
    render();
    return $('[data-calx-q]')?.focus();
  }
  if (act === 'all-tasks') {
    state.allTasks = !state.allTasks;
    return render();
  }
  if (act === 'note-add' || act === 'note-cancel') {
    state.noteFor = act === 'note-add' ? state.day : '';
    render();
    return $(act === 'note-add' ? '[data-calx-noteform] textarea' : '[data-calx="note-add"]')?.focus();
  }
  return onPageClick(el, ev);
}

function onPageClick(el, ev) {
  const hit = /** @type {HTMLElement | null} */ (el.closest('[data-calx-hit]'));
  if (hit) return openHit(hit);
  const view = /** @type {HTMLElement | null} */ (el.closest('[data-calx-view]'))?.dataset.calxView;
  if (view) return setView(view);
  const contactBtn = /** @type {HTMLElement | null} */ (el.closest('[data-calx-open-contact]'));
  if (contactBtn) {
    KibotoEventBus.emit('app:open', {
      id: 'contacts',
      arg: {
        contactId: contactBtn.dataset.calxOpenContact || '',
        book: contactBtn.dataset.calxBook || '',
        cardName: contactBtn.dataset.calxCard || '',
      },
    });
    return undefined;
  }
  const paperBtn = /** @type {HTMLElement | null} */ (el.closest('[data-calx-open-paper]'));
  if (paperBtn) {
    KibotoEventBus.emit('app:open', {
      id: 'papers',
      arg: { paperId: paperBtn.dataset.calxOpenPaper || '' },
    });
    return undefined;
  }
  const layerMenuBtn = /** @type {HTMLElement | null} */ (el.closest('[data-calx-layermenu]'));
  if (layerMenuBtn) {
    const id = layerMenuBtn.dataset.calxLayermenu || '';
    const host = /** @type {HTMLElement | null} */ ($('[data-calx-layer]'));
    const hBox = host ? host.getBoundingClientRect() : { left: 0, top: 0, width: 800, height: 600 };
    const bBox = layerMenuBtn.getBoundingClientRect();
    const x = Math.max(8, Math.min(Math.round(bBox.right - hBox.left + 4), Math.max(8, Math.round(hBox.width - 230))));
    const y = Math.max(8, Math.min(Math.round(bBox.top - hBox.top), Math.max(8, Math.round(hBox.height - 260))));
    state.layerMenu = { id, x, y, renaming: false };
    renderLayer();
    $('[data-calx-lmenu] button')?.focus();
    return undefined;
  }
  const evBtn = /** @type {HTMLElement | null} */ (el.closest('[data-calx-ev]'));
  if (evBtn) return openEditor(evBtn.dataset.calxEv || '', evBtn.dataset.occ || '');
  const day = /** @type {HTMLElement | null} */ (el.closest('[data-calx-day]'))?.dataset.calxDay;
  if (day) {
    const fromHead = Boolean(el.closest('.calx-dhead, .calx-mday')) && !onPhone();
    if (fromHead) state.view = 'day';
    return goTo(day);
  }
  const show = /** @type {HTMLElement | null} */ (el.closest('[data-calx-show]'))?.dataset.calxShow;
  if (show) return toggleShown(show);
  const tickId = /** @type {HTMLElement | null} */ (el.closest('[data-calx-tick]'))?.dataset.calxTick;
  if (tickId) return tick(tickId);
  const delTask = /** @type {HTMLElement | null} */ (el.closest('[data-calx-deltask]'))?.dataset.calxDeltask;
  if (delTask) return removeItem('tasks', delTask);
  const delNote = /** @type {HTMLElement | null} */ (el.closest('[data-calx-delnote]'))?.dataset.calxDelnote;
  if (delNote) return removeItem('day-notes', delNote);
  const col = /** @type {HTMLElement | null} */ (el.closest('[data-calx-slot]'));
  if (col && el === col) return openEditor('', '', col.dataset.calxSlot || '', slotTime(col, ev));
  return undefined;
}

async function onSubmit(ev) {
  const form = /** @type {HTMLFormElement} */ (ev.target);
  ev.preventDefault();
  if (form.matches('[data-calx-nlpform]')) {
    const parsed = parseQuickEvent(state.nlp);
    const main = changeable(state)[0];
    if (!parsed.valid || !main) return;
    const payload = {
      calendar: main.id,
      title: parsed.title,
      date: parsed.date,
      end_date: parsed.end_date,
      all_day: parsed.all_day,
      time: parsed.all_day ? '' : parsed.time,
      end_time: parsed.all_day ? '' : parsed.end_time,
      location: parsed.location || '',
      ...(parsed.repeat?.freq ? { repeat: parsed.repeat } : {}),
    };
    try {
      await api.post('/api/calendar/events', payload);
      state.nlp = '';
      showToast(t('calx.nlp_created', 'Added "{title}".', { title: parsed.title }), 'success');
      await load();
    } catch (err) {
      showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
    }
    return;
  }
  if (form.matches('[data-calx-taskform]')) {
    const input = /** @type {HTMLInputElement} */ (form.elements.namedItem('title'));
    const text = input.value.trim();
    if (!text) return;
    try {
      await api.post('/api/calendar/tasks', { title: text });
      input.value = '';
    } catch (err) {
      showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
    }
    await load();
    $('[data-calx-taskform] input')?.focus();
  } else if (form.matches('[data-calx-noteform]')) {
    const text = /** @type {HTMLTextAreaElement} */ (form.elements.namedItem('text')).value.trim();
    const calendar = /** @type {HTMLSelectElement} */ (form.elements.namedItem('calendar')).value;
    if (!text) return;
    try {
      await api.post('/api/calendar/day-notes', { date: state.day, text, calendar });
      state.noteFor = '';
    } catch (err) {
      showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
    }
    await load();
  } else if (form.matches('[data-calx-phoneform]')) {
    if (await P.submitPhone(form)) render();
    /** @type {HTMLElement | null} */ ($('[data-calx-made]') ? $('[data-calx-phone="copy"]') : null)?.focus();
  } else if (form.matches('[data-calx-qadd]')) {
    const nameEl = /** @type {HTMLInputElement | null} */ (form.elements.namedItem('name'));
    const name = nameEl?.value?.trim() || '';
    const colour =
      /** @type {HTMLInputElement | null} */ (form.querySelector('input[name="colour"]:checked'))?.value || 'teal';
    if (!name) return;
    try {
      await api.post('/api/calendar/calendars', { name, colour });
      state.quickAddCal = false;
      await load();
    } catch (err) {
      showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
    }
  } else if (form.matches('[data-calx-lrename]')) {
    const nameEl = /** @type {HTMLInputElement | null} */ (form.elements.namedItem('name'));
    await renameLayer(form.dataset.layerId || '', nameEl?.value || '');
  } else if (form.matches('[data-calx-sform]')) {
    if (await S.submitForm(form)) {
      await S.loadHousehold(state);
      await load();
    }
  }
}

let searchTimer = 0;

function onInput(ev) {
  const el = /** @type {HTMLElement} */ (ev.target);
  if (el.hasAttribute('data-calx-nlp')) {
    state.nlp = /** @type {HTMLInputElement} */ (el).value;
    const host = $('[data-calx-nlp-preview]');
    if (host) host.innerHTML = state.nlp.trim() ? String(quickAddPreviewHtml(state.nlp)) : '';
    const subBtn = /** @type {HTMLButtonElement | null} */ ($('[data-calx-nlp-submit]'));
    if (subBtn) subBtn.disabled = !parseQuickEvent(state.nlp).valid;
    return;
  }
  if (el.hasAttribute('data-calx-q')) {
    clearTimeout(searchTimer);
    const q = /** @type {HTMLInputElement} */ (el).value;
    state.q = q;
    searchTimer = /** @type {any} */ (setTimeout(() => search(q), 250));
  } else if (
    el.dataset.calxField &&
    ['title', 'where', 'notes'].includes(el.dataset.calxField) &&
    state.layer === 'editor' &&
    E.draft.form
  ) {
    E.draft.form[el.dataset.calxField] = /** @type {HTMLInputElement} */ (el).value;
  } else if (el.hasAttribute('data-calx-find')) {
    S.ui.find = /** @type {HTMLInputElement} */ (el).value;
    const app = $('[data-calx-app]');
    if (app) S.applyFind(app);
  }
}

async function onChange(ev) {
  const el = /** @type {HTMLElement} */ (ev.target);
  if (el.hasAttribute('data-calx-import-file')) {
    const input = /** @type {HTMLInputElement} */ (el);
    const file = input.files?.[0];
    input.value = '';
    if (!file) return;
    const calSel = /** @type {HTMLSelectElement | null} */ ($('[data-calx-import-cal]'));
    const text = await file.text();
    if (await S.importIcsText(text, calSel?.value || '')) await load();
    return;
  }
  if (el.dataset.calxField && state.layer === 'editor') {
    if (E.readField(el)) renderLayer();
    return;
  }
  const sel = el.dataset.calxPrefsel;
  if (sel) {
    const v = /** @type {HTMLSelectElement} */ (el).value;
    S.savePref(state, sel, sel === 'remind_default' ? Number(v) : v).then((ok) => ok && load());
  }
}

function onKey(ev) {
  if (ev.key === 'Escape') {
    if (F.pick.open) {
      ev.stopPropagation();
      F.closePick();
      renderLayer();
      focusFiles('pick-close');
    } else if (
      state.layer === 'editor' ||
      state.layer === 'deleted' ||
      state.layer === 'layers' ||
      state.layer === 'search' ||
      state.menu ||
      state.layerMenu
    ) {
      ev.stopPropagation();
      closeLayer();
    } else if (state.quickAddCal) {
      ev.stopPropagation();
      state.quickAddCal = false;
      render();
    } else if (state.page === 'settings') {
      ev.stopPropagation();
      closeSettings();
    }
    return;
  }

  if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
  const target = /** @type {HTMLElement | null} */ (ev.target);
  if (target && (/^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName) || target.isContentEditable)) return;
  if (state.layer === 'editor' || state.layer === 'deleted' || state.page === 'settings' || F.pick.open) return;

  const k = ev.key.toLowerCase();
  if (k === 't') {
    ev.preventDefault();
    goTo(today());
  } else if (k === 'd') {
    ev.preventDefault();
    setView('day');
  } else if (k === 'w') {
    ev.preventDefault();
    setView('week');
  } else if (k === 'm') {
    ev.preventDefault();
    setView('month');
  } else if (k === 'a') {
    ev.preventDefault();
    setView('list');
  } else if (k === 'j') {
    ev.preventDefault();
    step(1);
  } else if (k === 'k') {
    ev.preventDefault();
    step(-1);
  } else if (k === 'c') {
    ev.preventDefault();
    void openEditor('', '', state.day);
  } else if (ev.key === '/') {
    ev.preventDefault();
    if (onPhone() && state.layer !== 'search') {
      state.layer = 'search';
      render();
    }
    const qInput = /** @type {HTMLInputElement | null} */ ($('[data-calx-q]'));
    qInput?.focus();
    qInput?.select?.();
  }
}

function onContext(ev) {
  const btn = /** @type {HTMLElement | null} */ (
    /** @type {HTMLElement} */ (ev.target).closest('.calx-ev[data-calx-ev]')
  );
  const one =
    btn &&
    (state.data?.events || []).find((e) => e.id === btn.dataset.calxEv && e.repeats && e.occ === btn.dataset.occ);
  if (!btn || !one) return;
  const cal = (state.data?.calendars || []).find((c) => c.id === one.calendar);
  if (!cal?.can_change) return;
  ev.preventDefault();
  const host = /** @type {HTMLElement} */ ($('[data-calx-layer]'));
  const box = host.getBoundingClientRect();
  state.menu = { id: one.id, occ: one.occ, x: ev.clientX - box.left, y: ev.clientY - box.top };
  renderLayer();
  /** @type {HTMLElement | null} */ ($('[data-calx-menu] button'))?.focus();
}

/* ---------- opening and closing ---------- */

function hide(how) {
  clearPhoneHeader();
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
  clearInterval(liveTimer);
  liveTimer = 0;
  clearTimeout(searchTimer);
  searchTimer = 0;
  w.remove(); // the next open reads everything again
  state.data = null;
  state.layer = '';
  state.menu = null;
  state.page = 'main';
  state.q = '';
  state.nlp = '';
  if (_cleanupDrag) {
    _cleanupDrag();
    _cleanupDrag = null;
  }
  state.hidden = new Set();
  state.feedList = [];
  state.settingsTab = 'me';
  S.ui.form = '';
  S.ui.find = '';
  E.draft.form = null;
  F.closePick();
  _phBannerDismissed = null;
}

export function windowHtml() {
  const ctl = (act, cls, key, words) =>
    html`<button type="button" class="win-btn ${cls}" data-calx="${act}" title="${t(key, words)}" aria-label="${t(key, words)}"></button>`;
  return html`<div id="${WIN_ID}" class="os-window calendar-window" role="dialog" aria-labelledby="calx-title" tabindex="-1">
    <div class="os-window-header">
      <div class="os-window-title"><svg class="ic calx-wic" aria-hidden="true"><use href="${ICON}"/></svg><span id="calx-title">${title()}</span></div>
      <div class="os-window-controls">${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}</div>
    </div>
    <div class="calx-app" data-calx-app></div>
  </div>`;
}

function ensureWindow() {
  let w = win();
  if (w) return w;
  document.body.insertAdjacentHTML('beforeend', String(windowHtml()));
  w = /** @type {HTMLElement} */ (win());
  w.addEventListener('click', onClick);
  w.addEventListener('submit', onSubmit);
  w.addEventListener('input', onInput);
  w.addEventListener('change', onChange);
  w.addEventListener('keydown', onKey);
  w.addEventListener('contextmenu', onContext);
  const persistGridTimeChange = async (evId, occ, day, startTime, endTime) => {
    const events = Array.isArray(state.data?.events) ? state.data.events : [];
    const target = events.find((e) => e.id === evId && (!occ || e.occ === occ));
    if (!target) return;
    const prev = { date: target.date, end_date: target.end_date, time: target.time, end_time: target.end_time };
    target.date = day;
    target.end_date = day;
    target.time = startTime;
    target.end_time = endTime;
    render();
    try {
      const q = target.repeats && occ ? `?scope=one&occ=${encodeURIComponent(occ)}` : '';
      await api.patch(`/api/calendar/events/${encodeURIComponent(evId)}${q}`, {
        date: day,
        end_date: day,
        time: startTime,
        end_time: endTime,
        all_day: false,
      });
      await load();
    } catch (err) {
      Object.assign(target, prev);
      render();
      showToast(err?.message || t('calx.not_saved', 'That could not be saved.'), 'error');
    }
  };
  _cleanupDrag = bindGridDrag(w, {
    isEditable: (evId) => {
      const evObj = (state.data?.events || []).find((e) => e.id === evId);
      if (!evObj || evObj.busy) return false;
      if (evObj.end_date && evObj.date && evObj.end_date !== evObj.date) return false;
      const cal = (state.data?.calendars || []).find((c) => c.id === evObj.calendar);
      return Boolean(cal?.can_change);
    },
    onCreateRange: (day, startTime, endTime) => {
      void openEditor('', '', day, startTime, endTime);
    },
    onMoveEvent: persistGridTimeChange,
    onResizeEvent: persistGridTimeChange,
  });
  w.addEventListener('dragover', (ev) => {
    if (ev.dataTransfer?.types?.includes('Files')) ev.preventDefault();
  });
  w.addEventListener('drop', async (ev) => {
    const files = Array.from(ev.dataTransfer?.files || []);
    const icsFile = files.find((f) => f.name.toLowerCase().endsWith('.ics') || f.type === 'text/calendar');
    if (!icsFile) return;
    ev.preventDefault();
    const text = await icsFile.text();
    if (await S.importIcsText(text)) await load();
  });
  // the phone's own Back: the drawer, then Settings, then the window
  /** @type {any} */ (w).pageBack = () => {
    if (F.pick.open) {
      F.closePick();
      renderLayer();
      return true;
    }
    if (state.layer || state.menu || state.layerMenu) {
      closeLayer();
      return true;
    }
    if (state.page === 'settings') {
      closeSettings();
      return true;
    }
    return false;
  };
  makeDraggable(w, w.querySelector('.os-window-header'), DOCK_ID);
  // a phone has its own top bar and Back; the window's title row (forced visible by the phone styles) goes
  if (onPhone()) w.querySelector('.os-window-header')?.remove();
  w.addEventListener('mousedown', (ev) => {
    bringToFront(w);
    const tgt = /** @type {HTMLElement | null} */ (ev.target);
    const interactive = tgt?.closest?.('button, a, input, textarea, select, [tabindex], [contenteditable]');
    if (!interactive || interactive === w) {
      w.focus({ preventScroll: true });
    }
  });
  return w;
}

async function importIcsFromNasPath(importPath) {
  if (!importPath) return;
  try {
    const res = await api.post('/api/calendar/import-file', { path: String(importPath) });
    const evCount = Number(res?.events || 0);
    const taskCount = Number(res?.tasks || 0);
    if (evCount || taskCount) {
      showToast(
        t(
          'calx.import_done',
          'Imported {events, plural, one {# event} other {# events}} and {tasks, plural, one {# task} other {# tasks}}.',
          { events: evCount, tasks: taskCount }
        ),
        'success'
      );
    } else if (Number(res?.already || 0)) {
      showToast(t('calx.import_already', 'Those events are already in this calendar.'), 'info');
    } else {
      showToast(t('calx.import_none', 'No events or tasks were found in that .ics file.'), 'warning');
    }
    await load();
  } catch (err) {
    showToast(err?.message || t('calx.import_failed', 'Could not import .ics file.'), 'error');
  }
}

/**
 * Opens Calendar (or brings it forward), at a day when one is given (a reminder's link, a day
 * clicked on the desktop widget), at its Settings, or importing an `.ics` file from Files.
 * @param {{ day?: string, view?: string, importPath?: string, action?: string }} [opts]
 */
export function openCalendarApp(opts = {}) {
  const user = currentUser();
  if (user && !canOpen('calendar', user)) return null;
  const fresh = !win();
  const w = ensureWindow();
  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]?.el) d.register(DOCK_ID, w, ICON, title());
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = closeCalendarApp; // the dock's own Close
    d.restore(DOCK_ID);
  }
  w.classList.remove('window-minimized');
  w.classList.add('open');
  w.style.removeProperty('display');
  w.style.display = 'flex';
  bringToFront(w);
  syncPhoneHeader();
  const day = opts?.day && DAY_RE.test(opts.day) ? opts.day : fresh || !state.day ? today() : state.day;
  if (fresh) {
    state.view = 'week';
    state.page = 'main';
    state.layer = '';
    state.data = null;
    state.q = '';
    state.phoneCount = 0;
    P.phones.data = null; // whoever opens it now: their own phones
  }
  state.day = day;
  state.mini = day;
  if (!opts?.day && !opts?.view) applyPendingAppState(DOCK_ID);
  let swrSnap = null;
  if (!state.data) {
    const [start, end] = loadRange();
    let swr = readSwr(`calendar:overview:${start}:${end}`);
    if (!swr?.data?.overview) {
      const def = readSwr('calendar:overview:default');
      if (
        def?.data?.overview &&
        (!def.data.start ||
          !def.data.end ||
          (def.data.start <= start && def.data.end >= end) ||
          (def.data.start <= state.day && state.day <= def.data.end))
      ) {
        swr = def;
      }
    }
    if (swr?.data?.overview) {
      state.data = swr.data.overview;
      if (fresh) {
        state.hidden = new Set(state.data.prefs?.hidden || []);
        if (!onPhone() && VIEWS.includes(state.data.prefs?.view)) state.view = state.data.prefs.view;
      }
      state.feeds = (swr.data.events?.events || []).filter((e) => e.source === 'synced');
      state.feedList = swr.data.feeds?.feeds || [];
      const [rStart, rEnd] = loadRange();
      state.holidays = holidaysFor(rStart, rEnd);
      const ph = P.phones.data;
      state.phoneCount = ph?.on ? (ph.passwords || []).length : 0;
      swrSnap = {
        overview: state.data,
        feeds: state.feeds,
        feedList: state.feedList,
        holidays: state.holidays,
        phoneCount: Number(state.phoneCount || 0),
      };
      render();
    }
  }
  const ready = load({ fromSwr: swrSnap });
  if (!liveTimer) liveTimer = window.setInterval(liveTick, LIVE_MS);
  if (opts?.view === 'settings') ready.then(() => openSettings());
  if (opts?.action === 'new') ready.then(() => openEditor('', '', state.day));
  // a phone's link to a file on an event (#/calendar/f<id>): the file opens over Calendar
  const link = String(opts?.day || '');
  if (FILE_LINK.test(link)) ready.then(() => F.openLinked(link.slice(1)));
  if (typeof opts?.importPath === 'string' && opts.importPath.trim()) {
    ready.then(() => importIcsFromNasPath(opts.importPath.trim()));
  }
  return w;
}
setStateHooks(DOCK_ID, {
  serializeState: () => ({
    v: 1,
    view: String(state.view || 'week'),
    day: String(state.day || ''),
    page: String(state.page || 'main'),
    layer: String(state.layer || ''),
    q: String(state.q || '').slice(0, 120),
  }),
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object') return;
    if (typeof snap.view === 'string' && snap.view) state.view = snap.view;
    if (typeof snap.day === 'string' && DAY_RE.test(snap.day)) {
      state.day = snap.day;
      state.mini = snap.day;
    }
    if (typeof snap.page === 'string') state.page = snap.page;
    if (typeof snap.layer === 'string') state.layer = snap.layer;
    if (typeof snap.q === 'string') state.q = snap.q.slice(0, 120);
    if (win()?.classList?.contains('open')) load();
  },
});
