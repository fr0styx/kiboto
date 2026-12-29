/**
 * The Logs view of Settings › System › Services and logs (services-page.js): problems folded, or every
 * line; bars over the time; a word to find; one line opened in a side sheet; live; and a file to save.
 * Backed by GET /api/system/machine/log (one look of about three seconds; it says where to go on) and
 * GET /api/system/machine/log/file.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { formatNumber } from '../../format.js';
import { KibotoEventBus } from '../../event-bus.js';
import { showConfirmToast, showToast } from '../../toast.js';
import { copyText } from '../../utils.js';
import { stateBlock } from '../state-block.js';
import {
  PARTS,
  clock,
  day,
  dayWord,
  hour,
  midnight,
  moment,
  partChoice,
  partName,
  sameDay,
  whyOf,
} from './services-words.js';

await loadTexts('svclog');

const SECOND = 1e6;
const DAY = 86400 * SECOND;
const SLOT = 600; // the server counts problems per ten minutes
const BARS = 42;
const FEW_BARS = 6;
const LIVE_EVERY = 5000;
const LIVE_LONGEST = 15 * 60 * 1000;
const LIVE_ROWS = 200;
const BUSY_TRIES = 4; // two looks run at once on the server; another page's may be one of them
const TYPING = 600;
const MORE_LOOKS = 20; // about a minute; then it asks again

const LOG = '/api/system/machine/log';
const now = () => Date.now() * 1000;

const icon = (d) => html`<svg class="svl-ic" viewBox="0 0 24 24" aria-hidden="true"><path d="${d}" /></svg>`;
const FIND = 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-4-4';
const DOWN = 'M12 4v11M7 10l5 5 5-5M5 20h14';
const CLOSE = 'M6 6l12 12M18 6L6 18';
const SHIELD = 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z';
const WAVES =
  'M12 13a1 1 0 1 0 0-2 1 1 0 0 0 0 2zM8 8a6 6 0 0 0 0 8M16 8a6 6 0 0 1 0 8M5 5a10 10 0 0 0 0 14M19 5a10 10 0 0 1 0 14';

/**
 * The times to choose from: id -> [its name, since when, "no problems ...", the next larger one].
 * @type {Record<string, { name: () => string, since: () => number, none: () => string, all: () => string, wider: string }>}
 */
const TIMES = {
  hour: {
    name: () => t('svl.t_hour', 'Last hour'),
    since: () => now() - 3600 * SECOND,
    none: () => t('svl.none_hour', 'No problems in the last hour'),
    all: () => t('svl.all_hour', 'That is everything of the last hour.'),
    wider: 'today',
  },
  today: {
    name: () => t('svl.today', 'Today'),
    since: () => midnight(now()),
    none: () => t('svl.none_today', 'No problems since midnight'),
    all: () => t('svl.all_today', 'That is everything since midnight.'),
    wider: 'yesterday',
  },
  yesterday: {
    name: () => t('svl.t_yesterday', 'Since yesterday'),
    since: () => midnight(midnight(now()) - DAY / 2),
    none: () => t('svl.none_yesterday', 'No problems since yesterday'),
    all: () => t('svl.all_yesterday', 'That is everything since yesterday.'),
    wider: 'week',
  },
  week: {
    name: () => t('svl.t_week', 'Last 7 days'),
    since: () => now() - 7 * DAY,
    none: () => t('svl.none_week', 'No problems in the last 7 days'),
    all: () => t('svl.all_week', 'That is everything of the last 7 days.'),
    wider: 'month',
  },
  month: {
    name: () => t('svl.t_month', 'Last 30 days'),
    since: () => now() - 30 * DAY,
    none: () => t('svl.none_month', 'No problems in the last 30 days'),
    all: () => t('svl.all_month', 'That is everything of the last 30 days.'),
    wider: 'ever',
  },
  ever: {
    name: () => t('svl.t_ever', 'All the log has'),
    since: () => 0,
    none: () => t('svl.none_ever', 'No problems in the log'),
    all: () => t('svl.all_ever', 'That is everything the log has.'),
    wider: '',
  },
};

const NUMBERS = /0x[0-9a-fA-F]+|\b[0-9a-f]{8,}\b|\d+/g;

/** What makes two problems the same, as the server folds them within one look (journal_log.fold). */
export const foldKey = (row) => `${row.who}\n${row.text.slice(0, 400).replace(NUMBERS, '#')}`;

/** Adds a look's folded rows to those before it: one row for the same message, at its last time. */
export function mergeFolded(rows, news) {
  const by = new Map(rows.map((r) => [foldKey(r), r]));
  const out = [...rows];
  for (const row of news) {
    const same = by.get(foldKey(row));
    if (!same) {
      by.set(foldKey(row), row);
      out.push(row);
      continue;
    }
    const last = row.at > same.at ? row : same;
    const n = same.n + row.n;
    const first = Math.min(same.first, row.first);
    Object.assign(same, { at: last.at, text: last.text, level: Math.min(same.level, row.level), n, first });
  }
  return out.sort((a, b) => b.at - a.at);
}

/** The bars: how many problems in each part of the time, and which part has the most. */
export function barsOf(slots, since, until) {
  const seconds = Math.max(SLOT, (until - since) / SECOND);
  const step = Math.ceil(seconds / BARS / SLOT) * SLOT;
  const from = Math.floor(since / SECOND / SLOT) * SLOT;
  const count = Math.max(1, Math.ceil((until / SECOND - from) / step));
  const values = Array.from({ length: count }, () => 0);
  for (const [at, n] of slots) {
    const i = Math.floor((at - from) / step);
    if (i >= 0 && i < count) values[i] += n;
  }
  const top = Math.max(...values);
  return { from, step, values, top, busiest: top ? values.indexOf(top) : -1 };
}

/** What the view shows and what it was asked for. One view at a time, so one of these. */
const view = {
  service: '',
  level: 'problems',
  time: 'today',
  find: '',
  /** @type {[number, number] | null} a bar that was tapped: only its time */
  only: null,
  since: 0,
  until: 0,
  /** @type {any[]} */
  rows: [],
  /** @type {Map<number, number>} */
  slots: new Map(),
  before: 0,
  skip: 0,
  ended: false,
  asked: 0, // each question's number: an answer to an older one is dropped
};
/** @type {{ timer: any, until: number, newest: number } | null} */
let live = null;
/** @type {any} the page's data and its way back to the Services view */
let page = {};
/** @type {HTMLElement | null} */
let host = null;

const folded = () => view.level === 'problems';
const el = (id) => /** @type {any} */ (host?.querySelector(`#${id}`));
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** One look; asked again for a moment when two others are looking. */
async function look(asked) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(asked)) if (value) query.set(key, String(value));
  for (let left = BUSY_TRIES; ; left--) {
    try {
      return await api.get(`${LOG}?${query}`);
    } catch (err) {
      if (/** @type {any} */ (err)?.error !== 'log_busy' || left <= 1) throw err;
      await wait(700);
    }
  }
}

/** The text with what was searched for marked. */
export function marked(text, find) {
  const word = find.trim();
  if (!word) return text;
  const parts = text.split(new RegExp(`(${word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')})`, 'gi'));
  return parts.map((p, i) => (i % 2 ? html`<mark class="svl-mark">${p}</mark>` : p));
}

const textOf = (row) =>
  row.long ? t('svl.too_long', 'This line has more than 4,000 characters and is left out.') : row.text;
const times = (n) => t('svl.times', '{n, plural, one {# time} other {# times}}', { n });

/** How serious, as a word: the colour alone says nothing. */
function levelTag(level) {
  if (level <= 3) return html`<span class="svl-tag" data-tone="crit">${t('svl.error', 'Error')}</span>`;
  if (level === 4) return html`<span class="svl-tag" data-tone="warn">${t('svl.warning', 'Warning')}</span>`;
  return html`<span class="svl-tag">${t('svl.note', 'Note')}</span>`;
}

function lineHtml(row, i, isNew) {
  const said = clock(row.at);
  const [, at, seconds, rest] = /^(.*\d)(:\d\d)(\D*)$/.exec(said) || ['', said, '', '']; // 2:05:09 PM too
  return html`<li>
    <button type="button" class="svl-line${isNew ? ' is-new' : ''}" data-svl-line="${i}" aria-haspopup="dialog">
      <span class="svl-at">${at}<span class="svl-secs">${seconds}</span>${rest}</span>${levelTag(row.level)}<strong class="svl-who">${partName(row.part, row.who)}</strong>
      <span class="svl-text">${marked(textOf(row).slice(0, 600), view.find)}</span>
      ${row.n > 1 ? html`<span class="svl-times">${times(row.n)}</span>` : ''}
    </button>
  </li>`;
}

function rowsHtml() {
  // the day stands above its lines as soon as the list holds more than today
  const days = view.rows.some((r) => !sameDay(r.at, now()));
  return html`<ul class="svl-lines">
    ${view.rows.map((row, i) => {
      const head = days && (i === 0 || !sameDay(row.at, view.rows[i - 1].at));
      return html`${head ? html`<li class="svl-day">${dayWord(row.at)}</li>` : ''}${lineHtml(row, i, live && row.isNew)}`;
    })}
  </ul>`;
}

const button = (act, words, main = false) =>
  html`<button type="button" class="btn-pill-toggle${main ? ' is-primary' : ''}" data-svl-do="${act}">${words}</button>`;

/** "Yesterday too", "Last 7 days": the button to the next larger time. */
function widerButton(main = false) {
  const next = view.only ? '' : TIMES[view.time].wider;
  if (!next) return '';
  return button('wider', next === 'yesterday' ? t('svl.yesterday_too', 'Yesterday too') : TIMES[next].name(), main);
}

function footHtml() {
  let said;
  let act = '';
  if (live)
    said = t('svl.live_foot', 'The list keeps the newest {value} lines while it is live.', { value: LIVE_ROWS });
  else if (view.ended) {
    said = view.only ? t('svl.all_only', 'That is everything of this time.') : TIMES[view.time].all();
    if (folded()) said += ` ${t('svl.once', 'The same message is shown once, at its last time.')}`;
    act = widerButton();
  } else if (folded()) {
    said = t('svl.looked_to', 'Looked back to {when}. This machine wrote a lot.', { when: moment(view.before) });
    act = button('more', t('svl.look_further', 'Look further'));
  } else {
    said = view.find
      ? t('svl.more_with', 'There are more lines with “{word}” before this.', { word: view.find })
      : t('svl.more_lines', 'There are more lines before this.');
    act = button('more', t('svl.show_more', 'Show more'));
  }
  return html`<div class="svl-foot"><span class="svl-note">${said}</span>${act}</div>`;
}

/** Nothing to list: nothing was found, or not yet, or all is well. */
function emptyHtml() {
  const word = view.find;
  if (!view.ended) {
    const title = word
      ? t('svl.not_yet', 'Nothing with “{word}” back to {when}', { word, when: moment(view.before) })
      : t('svl.not_yet_any', 'No problems back to {when}', { when: moment(view.before) });
    const note = t(
      'svl.stopped_looking',
      'This machine wrote a lot, so Kiboto stopped after 3 seconds. Look further goes on from there.'
    );
    return html`<div class="svl-empty">
      <strong>${title}</strong><p>${note}</p>
      <div class="svl-acts">${button('more', t('svl.look_further', 'Look further'), true)}</div>
    </div>`;
  }
  if (!word) {
    const none = folded() && !view.only;
    return html`<div class="svl-empty">
      <strong>${none ? TIMES[view.time].none() : t('svl.no_lines', 'Nothing was written in this time')}</strong>
      <div class="svl-acts">${folded() ? button('all', t('svl.show_all', 'Show everything')) : ''}${widerButton()}</div>
    </div>`;
  }
  const title = folded()
    ? t('svl.no_problem_with', 'No problem mentions “{word}”', { word })
    : t('svl.nothing_with', 'Nothing with “{word}”', { word });
  const note = folded()
    ? t('svl.maybe_older', 'It may stand in an older line, or in one that is only a note.')
    : t('svl.maybe_older_only', 'It may stand in an older line.');
  return html`<div class="svl-empty">
    ${icon(FIND)}<strong>${title}</strong><p>${note}</p>
    <div class="svl-acts">
      ${folded() ? button('all', t('svl.look_all', 'Look in everything'), true) : ''}${widerButton(!folded())}
    </div>
  </div>`;
}

/** The time of a bar: "14:00 to 14:30", with the day when the bars show more than one. */
function spanWords(from, to) {
  const long = view.until - view.since > 26 * 3600 * SECOND;
  if (to - from >= DAY * 0.9) return sameDay(from, to - SECOND) ? day(from) : `${day(from)} – ${day(to - SECOND)}`;
  const words = t('svl.span', '{from} to {to}', { from: hour(from), to: hour(Math.min(to, view.until)) });
  return long ? `${day(from)}, ${words}` : words;
}

function drawBars() {
  const box = el('svl-bars');
  if (!box) return;
  const shown = folded() && !live && view.slots.size > 0;
  box.hidden = !shown;
  if (!shown) return;
  const oldest = Math.min(...view.slots.keys()) * SECOND;
  const since = view.since || oldest;
  const { from, step, values, top, busiest } = barsOf(view.slots, since, view.until);
  if (values.length < FEW_BARS && !view.only) return void (box.hidden = true); // just after midnight
  const at = (i) => [(from + i * step) * SECOND, (from + (i + 1) * step) * SECOND];
  const [a, b] = at(busiest);
  const some = [0, 1 / 3, 2 / 3].map((f) => (from + Math.round((values.length * f * step) / SLOT) * SLOT) * SECOND);
  const long = view.until - since > 26 * 3600 * SECOND;
  const problems = t('svl.problems_of', 'Problems: {time}', { time: TIMES[view.time].name() });
  const spans = values.map((_, i) => at(i));
  const chosen = view.only;
  box.innerHTML = String(html`<div class="svl-bars-head">
      <span class="svl-h">${problems}</span>
      ${
        chosen
          ? html`<button type="button" class="svl-only" data-svl-do="whole" aria-label="${t('svl.whole', 'Show the whole time again')}">${spanWords(...chosen)} ${icon(CLOSE)}</button>`
          : html`<button type="button" class="svl-most" data-svl-do="busiest">${t('svl.most', 'Most: {span}', { span: spanWords(a, b) })}</button>`
      }
    </div>
    <div class="svl-chart" role="img" aria-label="${t('svl.most', 'Most: {span}', { span: spanWords(a, b) })}">
      ${values.map((n, i) => html`<span data-n="${n}" data-i="${i}" title="${n ? `${spanWords(...spans[i])}: ${formatNumber(n)}` : ''}"></span>`)}
    </div>
    <div class="svl-axis" aria-hidden="true">
      ${some.map((x) => html`<span>${long ? day(x) : hour(x)}</span>`)}<span>${t('svl.axis_now', 'Now, {time}', { time: hour(view.until) })}</span>
    </div>`);
  const unseen = view.ended ? 0 : view.before; // older than what was looked at: not known, not zero
  for (const bar of /** @type {NodeListOf<HTMLElement>} */ (box.querySelectorAll('.svl-chart > span'))) {
    const n = Number(bar.dataset.n);
    const [x, y] = spans[Number(bar.dataset.i)];
    bar.style.height = `${n ? Math.max(8, Math.round((100 * n) / top)) : 4}%`;
    bar.classList.toggle('is-most', chosen ? x === chosen[0] : n === top);
    bar.classList.toggle('is-unseen', !chosen && y <= unseen);
  }
  // each time stands under its bar; "Now" stands at the end (services-lazy.css)
  const whole = values.length * step * SECOND;
  box.querySelectorAll('.svl-axis > span:not(:last-child)').forEach((mark, i) => {
    /** @type {HTMLElement} */ (mark).style.left = `${Math.round((1000 * (some[i] - from * SECOND)) / whole) / 10}%`;
  });
  box.querySelector('.svl-chart').onclick = (e) => {
    // a bar is narrower than a finger: the nearest one with something in it counts
    const rect = e.currentTarget.getBoundingClientRect();
    const i = Math.floor(((e.clientX - rect.left) / Math.max(1, rect.width)) * values.length);
    const near = values.map((n, k) => [Math.abs(k - i), n, k]).filter(([d, n]) => n && d <= 2);
    const hit = near.sort((p, q) => p[0] - q[0])[0];
    if (hit) narrow(at(hit[2]));
  };
  box.querySelector('[data-svl-do="busiest"]')?.addEventListener('click', () => narrow(at(busiest)));
  box.querySelector('[data-svl-do="whole"]')?.addEventListener('click', () => fresh());
}

/** Shows only one bar's time; the bars stay as they are. */
function narrow(span) {
  view.only = span;
  return start();
}

function drawList() {
  const list = el('svl-list');
  if (!list) return;
  list.innerHTML = String(view.rows.length ? html`${rowsHtml()}${footHtml()}` : live ? footHtml() : emptyHtml());
  list.removeAttribute('aria-busy');
}

function drawBar() {
  if (!host) return;
  host
    .querySelectorAll('[data-svl-level]')
    .forEach((b) =>
      b.setAttribute('aria-pressed', String(/** @type {HTMLElement} */ (b).dataset.svlLevel === view.level))
    );
  el('svl-part').value = view.service;
  el('svl-time').value = view.time;
  el('svl-live').setAttribute('aria-pressed', String(Boolean(live)));
  const status = el('svl-status');
  status.hidden = !live;
  if (live)
    status.innerHTML = String(
      html`<span class="svl-dot" data-tone="live" aria-hidden="true"></span><span
          ><strong>${t('svl.live', 'Live')}.</strong> ${t(
            'svl.live_note',
            'New lines appear on top. It stops when you leave this page, and by itself at {time}.',
            { time: hour(live.until * 1000) }
          )}</span
        >`
    );
  const elsewhere = {
    docker: t('svl.not_apps', 'What an app itself writes is in App Center, on the app’s page.'),
    smbd: t('svl.not_files', 'Who opened which shared file is in the Activity app.'),
  }[view.service];
  const note = el('svl-elsewhere');
  note.hidden = !elsewhere;
  note.textContent = elsewhere || '';
}

/** A new question: the time from now on, the whole of it. */
function fresh() {
  view.only = null;
  view.slots = new Map();
  view.until = now();
  view.since = TIMES[view.time].since();
  return start();
}

function start() {
  view.rows = [];
  view.ended = false;
  view.before = view.only ? view.only[1] : view.until;
  view.skip = 0;
  drawBar();
  return further();
}

/**
 * Looks on from where the last look ended.
 * @param {number} [looks] so many looks at most, until one finds something: "Look further" goes on by
 *   itself, and the list says how far back it is
 */
async function further(looks = 1) {
  const mine = ++view.asked;
  const list = el('svl-list');
  if (!list) return;
  const first = !view.rows.length;
  if (first && looks === 1)
    list.replaceChildren(stateBlock('loading', { text: t('svl.looking', 'Looking through the log…') }));
  else list.setAttribute('aria-busy', 'true');
  const more = /** @type {HTMLButtonElement | null} */ (list.querySelector('[data-svl-do="more"]'));
  if (more) {
    more.disabled = true;
    more.textContent = t('svl.looking', 'Looking through the log…');
  }
  const { service, level, find, before, skip } = view;
  const since = view.only ? view.only[0] : view.since;
  let said;
  try {
    said = await look({ service, level, since: Math.floor(since), before: Math.floor(before), skip, find });
  } catch (err) {
    if (mine !== view.asked) return;
    const why = whyOf(err);
    const text = t('svl.log_failed', 'The log could not be read: {why}', { why });
    list.removeAttribute('aria-busy');
    if (first) list.replaceChildren(stateBlock('failed', { text, retry: () => further() }));
    else {
      showToast(text, 'error');
      drawList();
    }
    return;
  }
  if (mine !== view.asked) return;
  const had = view.rows.length;
  view.rows = folded() ? mergeFolded(view.rows, said.rows) : [...view.rows, ...said.rows];
  view.before = said.before;
  view.skip = said.skip;
  view.ended = said.ended;
  if (!view.only) for (const [at, n] of said.slots) view.slots.set(at, (view.slots.get(at) || 0) + n);
  drawBars();
  drawList();
  if (looks > 1 && !view.ended && view.rows.length === had && isShown()) {
    await further(looks - 1);
    return;
  }
  // the keyboard goes on where the button was: at the first line that came
  if (!first && !folded()) /** @type {HTMLElement | null} */ (list.querySelector(`[data-svl-line="${had}"]`))?.focus();
}

/* ---- live: asks again every five seconds, while the page is looked at ---- */

const isShown = () => {
  if (!host?.isConnected || host.dataset.view !== 'logs') return false;
  return typeof host.checkVisibility === 'function' ? host.checkVisibility() : true;
};

/** Stops the live list; `off`: the button was pressed or its time is over, so the page says so. */
export function stopLive(off = false) {
  if (!live) return;
  clearTimeout(live.timer);
  live = null;
  if (off && isShown()) {
    drawBar();
    drawList();
  }
}

async function startLive() {
  view.level = 'all';
  view.only = null;
  live = { timer: 0, until: Date.now() + LIVE_LONGEST, newest: now() };
  view.time = 'today';
  const asked = live;
  view.slots = new Map();
  view.until = now();
  view.since = TIMES.today.since();
  drawBars();
  await start();
  if (live !== asked) return;
  asked.newest = view.rows[0]?.at || asked.newest;
  drawBar();
  next();
}

function next() {
  if (live) live.timer = setTimeout(tick, LIVE_EVERY);
}

/** One look at what is new. A page that is gone stops it; one in the background only waits. */
export async function tick() {
  const asked = live;
  if (!asked) return;
  if (!isShown()) {
    stopLive();
    return;
  }
  if (Date.now() >= asked.until) {
    stopLive(true);
    return;
  }
  if (!document.hidden) {
    try {
      const { service, level, find } = view;
      const said = await look({
        service,
        level,
        since: asked.newest + 1,
        before: Math.max(now(), asked.newest + 1),
        find,
      });
      if (live !== asked) return;
      if (said.rows.length) {
        asked.newest = said.rows[0].at;
        for (const r of view.rows) r.isNew = false;
        view.rows = [...said.rows.map((r) => ({ ...r, isNew: true })), ...view.rows].slice(0, LIVE_ROWS);
        drawList();
      }
    } catch {
      if (live !== asked) return; // it is asked again in five seconds; the next answer has it all
    }
  }
  next();
}

/* ---- one line, opened ---- */

/** @type {{ sheet: HTMLElement, from: HTMLElement | null, off: any } | null} */
let open = null;

export function closeLine() {
  if (!open) return;
  const { sheet, from, off } = open;
  open = null;
  off?.();
  sheet.remove();
  from?.classList.remove('is-open');
  if (from?.isConnected) from.focus();
}

const NEAR = 6; // so many lines before and after the opened one

/** What all services wrote just before and just after a time. */
async function around(at) {
  const older = await look({ level: 'all', since: at - 60 * SECOND, before: at });
  let newer = [];
  for (const secs of [60, 5, 1]) {
    const said = await look({ level: 'all', since: at + 1, before: at + secs * SECOND });
    if (!said.ended) continue; // more than one look holds: the lines next to this one are not among them
    newer = said.rows;
    break;
  }
  return [...newer.slice(-NEAR), ...older.rows.slice(0, NEAR)];
}

const nearHtml = (rows, row) =>
  rows.map((r) => {
    const me = r.who === row.who && foldKey(r) === foldKey(row);
    return html`<li class="${me ? 'is-this' : ''}">
      <span class="svl-near-head"><span class="svl-at">${clock(r.at)}</span><strong>${partName(r.part, r.who)}</strong></span>
      <span class="svl-near-text">${textOf(r)}</span>
    </li>`;
  });

const fact = (name, value) => html`<div class="svl-fact"><dt>${name}</dt><dd>${value}</dd></div>`;

export async function openLine(row, from = null) {
  closeLine();
  const phone = Boolean(window.matchMedia?.('(max-width: 768px)').matches);
  const name = partName(row.part, row.who);
  const known = Boolean(row.part);
  const sheet = document.createElement('aside');
  sheet.className = 'dgs svl-sheet';
  sheet.setAttribute('role', 'dialog');
  sheet.setAttribute('aria-labelledby', 'svl-sheet-title');
  if (phone) sheet.setAttribute('aria-modal', 'true'); // over the whole page there: Back closes it first
  const again = row.n > 1;
  sheet.innerHTML = String(html`<header class="dgs-head">
      <div class="dgs-words">
        <h2 class="dgs-title" id="svl-sheet-title" tabindex="-1">${name}</h2>
        <p class="dgs-sub svl-sheet-sub">${levelTag(row.level)} ${dayWord(row.at)}, ${clock(row.at)}</p>
      </div>
      <button type="button" class="dgs-x" data-dgs-close aria-label="${t('common.close', 'Close')}">${icon(CLOSE)}</button>
    </header>
    <div class="dgs-body svl-sheet-body">
      <pre class="svl-code" tabindex="0">${textOf(row)}</pre>
      <dl class="svl-facts">
        ${again ? fact(t('svl.how_often', 'How often'), times(row.n)) : ''}
        ${again ? fact(t('svl.first', 'First'), sameDay(row.first, row.at) ? clock(row.first) : `${day(row.first)}, ${clock(row.first)}`) : ''}
        ${fact(t('svl.service', 'Service'), PARTS[row.part] ? unitOf(row.part) : row.who || name)}
      </dl>
      <section class="sth-box svl-near" aria-label="${t('svl.around', 'What happened around it')}">
        <h3 class="svl-h">${t('svl.around', 'What happened around it')}</h3>
        <div data-near="last"></div>
        <div data-near="first" hidden></div>
      </section>
    </div>
    <footer class="svl-sheet-foot">
      <button type="button" class="btn-pill-toggle" data-line="copy">${t('svl.copy', 'Copy')}</button>
      ${known ? html`<button type="button" class="btn-pill-toggle" data-line="only">${t('svl.only_part', 'Only this part')}</button>` : ''}
      ${known && row.part !== 'kernel' ? html`<button type="button" class="btn-pill-toggle is-primary" data-line="service">${t('svl.to_service', 'To the service')}</button>` : ''}
    </footer>`);
  const home =
    from?.closest('.management-window-body') || document.querySelector('.management-window-body') || document.body;
  home.appendChild(sheet);
  open = { sheet, from, off: KibotoEventBus.once('mgmt:page-shown', closeLine) };
  from?.classList.add('is-open');
  const on = (what, run) => sheet.querySelector(what)?.addEventListener('click', run);
  on('[data-dgs-close]', closeLine);
  on('[data-line="copy"]', async () => {
    try {
      await copyText(`${day(row.at)}, ${clock(row.at)}  ${name}: ${textOf(row)}${again ? ` (${times(row.n)})` : ''}`);
      showToast(t('svl.copied', 'Copied.'), 'success');
    } catch {
      showToast(t('svl.not_copied', 'The line could not be copied.'), 'error');
    }
  });
  on('[data-line="only"]', () => {
    closeLine();
    view.service = row.part;
    fresh();
  });
  on('[data-line="service"]', () => {
    closeLine();
    page.toService?.(row.part);
  });
  sheet.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    e.stopPropagation();
    closeLine();
  });
  /** @type {HTMLElement} */ (sheet.querySelector('#svl-sheet-title')).focus();
  await drawNear(sheet, row);
}

const unitOf = (part) => page.services?.services?.find((s) => s.id === part)?.unit || part;

async function drawNear(sheet, row) {
  const last = /** @type {HTMLElement} */ (sheet.querySelector('[data-near="last"]'));
  const first = /** @type {HTMLElement} */ (sheet.querySelector('[data-near="first"]'));
  last.replaceChildren(stateBlock('loading'));
  const list = (rows) => html`<ul class="svl-near-rows">${nearHtml(rows, row)}</ul>`;
  try {
    last.innerHTML = String(list(await around(row.at)));
    if (!(row.n > 1) || row.at - row.first < 60 * SECOND) return;
    const rows = await around(row.first);
    const when = sameDay(row.first, row.at) ? clock(row.first) : `${day(row.first)}, ${clock(row.first)}`;
    first.innerHTML = String(
      html`<h4 class="svl-near-first">${t('svl.around_first', 'Around the first time, {when}', { when })}</h4>${list(rows)}`
    );
    first.hidden = false;
  } catch (err) {
    const why = whyOf(err);
    last.replaceChildren(stateBlock('failed', { text: why, retry: () => drawNear(sheet, row) }));
  }
}

/* ---- the file ---- */

/** Where the file comes from: what is shown now, or everything of the time. */
export function fileUrl(everything) {
  const query = new URLSearchParams();
  const [since, before] = view.only || [view.since, live ? now() : view.until];
  if (since) query.set('since', String(Math.floor(since)));
  query.set('before', String(Math.floor(before)));
  query.set('level', everything ? 'all' : view.level);
  if (!everything && view.service) query.set('service', view.service);
  if (!everything && view.find) query.set('find', view.find);
  return `${LOG}/file?${query}`;
}

function askSave() {
  const time = view.only ? spanWords(...view.only) : TIMES[view.time].name();
  const shown = [
    time,
    view.service ? partChoice(view.service) : t('svl.all_parts', 'All parts'),
    folded() ? t('svl.problems', 'Problems') : t('svl.everything', 'Everything'),
    view.find ? `“${view.find}”` : '',
  ]
    .filter(Boolean)
    .join(' · ');
  showConfirmToast(
    t('svl.save_title', 'Save the log as a file'),
    '',
    async () => {
      try {
        await api.downloadBlob(fileUrl(everything), 'kiboto-log.txt', { timeout: 0 });
      } catch (err) {
        const why = whyOf(err);
        showToast(t('svl.not_saved', 'The file was not saved: {why}', { why }), 'error');
      }
    },
    undefined,
    { destructive: false, okText: t('svl.save_ok', 'Save the file') }
  );
  let everything = false;
  const box = document.createElement('div');
  box.className = 'svl-save';
  const choice = (value, title, note) => html`<label class="svl-choice">
    <input type="radio" name="svl-save" value="${value}" ${value === 'shown' ? 'checked' : ''} />
    <span><strong>${title}</strong><span class="svl-note">${note}</span></span>
  </label>`;
  box.innerHTML = String(html`<p>${t('svl.save_intro', 'A text file, to this device.')}</p>
    <fieldset class="svl-choices">
      <legend class="sr-only">${t('svl.save_what', 'What to save')}</legend>
      ${choice('shown', t('svl.save_shown', 'What is shown now'), shown)}
      ${choice(
        'all',
        t('svl.save_all', 'Everything of this time'),
        t('svl.save_all_note', '{time}: all parts, with all notes, up to the newest 50,000 lines', { time })
      )}
    </fieldset>
    <p class="svl-careful">${t(
      'svl.save_careful',
      'Read the file before you give it to someone. Passwords and keys that Kiboto recognizes are hidden. Names of people, addresses, file names and the commands somebody typed are in it.'
    )}</p>`);
  box.addEventListener('change', (e) => {
    everything = /** @type {HTMLInputElement} */ (e.target).value === 'all';
  });
  document.getElementById('confirm-toast-msg')?.replaceChildren(box);
}

/* ---- the view ---- */

function frame() {
  const failed = (page.services?.others || []).map((s) => [s.id, s.description || s.unit]);
  const parts = [
    ['', t('svl.all_parts', 'All parts')],
    ...(page.services?.services || Object.keys(PARTS).map((id) => ({ id }))).map((s) => [s.id, partChoice(s.id)]),
    ...(page.services?.whole_log === false ? [] : [['kernel', partName('kernel')]]),
    ...failed,
  ];
  if (view.service && !parts.some(([id]) => id === view.service)) parts.push([view.service, view.service]);
  const option = ([id, name]) => html`<option value="${id}">${name}</option>`;
  const level = (id, name) =>
    html`<button type="button" class="svl-seg-b" data-svl-level="${id}" aria-pressed="false">${name}</button>`;
  return html`<div class="svl-bar">
      <label class="svl-find">${icon(FIND)}<input
          type="search"
          class="svl-word"
          id="svl-find"
          maxlength="100"
          autocomplete="off"
          spellcheck="false"
          value="${view.find}"
          placeholder="${t('svl.find', 'Find in the log')}"
          aria-label="${t('svl.find', 'Find in the log')}"
      /></label>
      <div class="svl-seg" role="group" aria-label="${t('svl.how_serious', 'How serious')}">
        ${level('problems', t('svl.problems', 'Problems'))}${level('all', t('svl.everything', 'Everything'))}
      </div>
      <select id="svl-part" class="svl-select" aria-label="${t('svl.which_part', 'Which part')}">${parts.map(option)}</select>
      <select id="svl-time" class="svl-select" aria-label="${t('svl.which_time', 'Which time')}">
        ${Object.entries(TIMES).map(([id, time]) => option([id, time.name()]))}
      </select>
      <button type="button" class="btn-pill-toggle svl-tool" id="svl-live" aria-pressed="false">${icon(WAVES)}${t('svl.live', 'Live')}</button>
      <button type="button" class="btn-pill-toggle svl-tool" id="svl-save">${icon(DOWN)}${t('svl.save', 'Save…')}</button>
    </div>
    <p class="svl-note" id="svl-elsewhere" hidden></p>
    <div class="svl-status" id="svl-status" role="status" hidden></div>
    <section class="sth-box svl-bars" id="svl-bars" hidden></section>
    <section class="sth-box svl-list" id="svl-list" aria-label="${t('svl.log', 'Log')}"></section>
    <p class="svl-note svl-hidden">${icon(SHIELD)}<span>${t(
      'svl.hidden',
      'Passwords and keys that Kiboto recognizes are hidden. Names, addresses and file names are not.'
    )}</span></p>`;
}

function wire() {
  const changed = () => {
    stopLive();
    fresh();
  };
  let typing;
  const find = /** @type {HTMLInputElement} */ (el('svl-find'));
  const search = () => {
    clearTimeout(typing);
    if (find.value.trim() === view.find) return;
    view.find = find.value.trim();
    changed();
  };
  find.addEventListener('input', () => {
    clearTimeout(typing);
    typing = setTimeout(search, TYPING);
  });
  find.addEventListener('keydown', (e) => e.key === 'Enter' && search());
  el('svl-part').addEventListener('change', (e) => {
    view.service = e.target.value;
    changed();
  });
  el('svl-time').addEventListener('change', (e) => {
    view.time = e.target.value;
    changed();
  });
  host?.querySelectorAll('[data-svl-level]').forEach((b) =>
    b.addEventListener('click', () => {
      view.level = /** @type {HTMLElement} */ (b).dataset.svlLevel || 'problems';
      changed();
    })
  );
  el('svl-live').addEventListener('click', () => (live ? stopLive(true) : startLive()));
  el('svl-save').addEventListener('click', askSave);
  el('svl-list').addEventListener('click', (e) => {
    const line = e.target.closest('[data-svl-line]');
    if (line) openLine(view.rows[Number(line.dataset.svlLine)], line);
    const act = e.target.closest('[data-svl-do]')?.dataset.svlDo;
    if (act === 'more') further(MORE_LOOKS);
    if (act === 'all') view.level = 'all';
    if (act === 'wider') view.time = TIMES[view.time].wider;
    if (act === 'all' || act === 'wider') fresh();
  });
}

/**
 * Draws the Logs view.
 * @param {HTMLElement} into
 * @param {{ service?: string, services?: any, toService?: (id: string) => void }} [opts] service: show only
 *   this one's; services: what the page knows about them; toService: opens it in the Services view
 */
export async function renderLog(into, { service = '', services = null, toService } = {}) {
  stopLive();
  closeLine();
  host = into;
  page = { services, toService };
  // one service's log starts at the last days: it may have written nothing today
  Object.assign(view, { service, level: 'problems', time: service ? 'week' : 'today', find: '' });
  host.innerHTML = String(frame());
  wire();
  const asked = view.asked;
  await fresh();
  // no problem there: what it wrote at all says more than an empty list
  if (service && view.asked === asked + 1 && view.ended && !view.rows.length) {
    view.level = 'all';
    await fresh();
  }
}
