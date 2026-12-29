/**
 * Notification settings › Alerts (notifui-3), for administrators and for the whole household: which of
 * Kiboto's alerts there are, from which level and after how many minutes each one tells, whether it stands in
 * Needs you or only in History, and alerts of the household's own on the readings the Monitor has.
 *
 * The server (GET/PUT /api/notifications/alerts, services/alert_choices.py) holds one set of data with
 * Monitor › Alert levels and says what is true: every change is sent at once and the page is drawn from the
 * answer. Nothing here touches the fans, switching off when too hot, the light bar or the safe shutdown.
 */
import { api } from '../../api.js';
import { formatNumber } from '../../format.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { alertSentence } from '../management/notifications.js';
import { icon, PATHS } from './icons.js';
import '../../styles/notif-alerts-lazy.css';
// words of its own (frontend/scripts/locale-parts.mjs)
await loadTexts('notifalerts');

export const ALERTS_API = '/api/notifications/alerts';
const FIRST = 5; // Kiboto's alerts shown before "Show all"
const MINUTES = [1, 2, 5, 10, 15, 30, 60, 120];
const KEPT_EVERY = 5; // minutes: how often Kiboto stores the readings

const DRAWN = {
  thermo: 'M14 14.8V5a2 2 0 0 0-4 0v9.8a4 4 0 1 0 4 0z M12 9v8',
  fan: 'M12 12a3 3 0 0 0 0-8c-2 0-3 2-1.5 4.5z M12 12a3 3 0 0 0-7 4c1 1.7 3.2 1.6 4.6-.8z M12 12a3 3 0 0 0 7 4c1-1.7 0-3.6-2.9-3.7z',
  pool: 'M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6 M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3',
  pen: 'M4 20h4L19 9l-4-4L4 16z',
  memory: 'M3 7h18v9H3z M7 16v3 M12 16v3 M17 16v3 M7 10v3 M12 10v3 M17 10v3',
  cpu: 'M7 7h10v10H7z M10 3v4 M14 3v4 M10 17v4 M14 17v4 M3 10h4 M3 14h4 M17 10h4 M17 14h4',
  card: 'M6 3h8l4 4v14H6z M10 3v4 M13 3v4',
  plus: 'M12 5v14 M5 12h14',
};
const ico = (/** @type {string} */ name) =>
  name in PATHS
    ? icon(name)
    : html`<svg class="ncx-svg" viewBox="0 0 24 24" aria-hidden="true"><path d="${/** @type {any} */ (DRAWN)[name]}"/></svg>`;

/** Kiboto's alerts: the icon, the name, and when it tells where that is not a level. */
const ALERTS = /** @type {Record<string, [string, () => string, (() => string)?]>} */ ({
  cpu_temp: ['thermo', () => t('nalt.a_cpu_temp', 'The processor gets too hot')],
  drive_temp: ['drive', () => t('nalt.a_drive_temp', 'A drive gets too hot')],
  fan_stop: ['fan', () => t('nalt.a_fan_stop', 'A fan stops'), () => t('nalt.at_once', 'At once')],
  app_trouble: [
    'app',
    () => t('nalt.a_app_trouble', 'An app stops or keeps restarting'),
    () => t('nalt.as_seen', 'As soon as it is seen'),
  ],
  backup_ok: ['backup', () => t('nalt.a_backup_ok', 'A backup finished'), () => t('nalt.each_time', 'Each time')],
  backup_failed: ['backup', () => t('nalt.a_backup_failed', 'A backup failed'), () => t('nalt.each_time', 'Each time')],
  pool_full: ['pool', () => t('nalt.a_pool_full', 'A pool is filling up')],
  docker_down: [
    'app',
    () => t('nalt.a_docker_down', 'Docker stops answering'),
    () => t('nalt.two_minutes', 'After two minutes'),
  ],
  copy_failed: ['card', () => t('nalt.a_copy_failed', 'A card copy failed'), () => t('nalt.each_time', 'Each time')],
  copy_ok: ['card', () => t('nalt.a_copy_ok', 'A card copy finished'), () => t('nalt.each_time', 'Each time')],
  app_updates: [
    'update',
    () => t('nalt.a_app_updates', 'New versions of apps'),
    () => t('nalt.when_some', 'When there are some'),
  ],
  memory: ['memory', () => t('nalt.a_memory', 'Memory is nearly full')],
  cpu_load: ['cpu', () => t('nalt.a_cpu_load', 'The processor is busy')],
  fan_slow: ['fan', () => t('nalt.a_fan_slow', 'A fan turns slowly')],
});

const ALWAYS = /** @type {Record<string, [string, () => string]>} */ ({
  drive_failing: ['drive', () => t('nalt.w_drive', 'A drive is failing')],
  pool_trouble: ['pool', () => t('nalt.w_pool', 'A pool lost a copy or was not found')],
  signin: ['lock', () => t('nalt.w_signin', 'A strange sign-in')],
  power_cut: ['bolt', () => t('nalt.w_power', 'The power goes out')],
  too_hot: ['thermo', () => t('nalt.w_hot', 'So hot that Kiboto switches itself off')],
});

const READINGS = /** @type {Record<string, [string, () => string]>} */ ({
  cpu_temp: ['thermo', () => t('nalt.r_cpu_temp', 'Processor temperature')],
  drive_temp: ['drive', () => t('nalt.r_drive_temp', 'Drive temperature')],
  cpu_load: ['cpu', () => t('nalt.r_cpu_load', 'Processor load')],
  memory: ['memory', () => t('nalt.r_memory', 'Memory in use')],
  pool_full: ['pool', () => t('nalt.r_pool_full', 'Pool fullness')],
  fan: ['fan', () => t('nalt.r_fan', 'Fan speed')],
});

/** What is lost when an alert that History keeps anyway is off. */
const LOST = /** @type {Record<string, () => string>} */ ({
  backup_failed: () =>
    t(
      'nalt.lost_backup',
      'While this is off, nobody hears that your files are no longer backed up. It stays in History.'
    ),
  copy_failed: () =>
    t(
      'nalt.lost_copy',
      'While this is off, nobody hears that photos or videos are still only on the card. It stays in History.'
    ),
  fan_stop: () => t('nalt.lost_fan', 'While this is off, nobody hears that a fan stands still. It stays in History.'),
});

const num = (/** @type {any} */ v) =>
  v === null || v === undefined || String(v).trim() === '' || !Number.isFinite(Number(v)) ? null : Number(v);
const withUnit = (/** @type {number} */ v, /** @type {string} */ unit) =>
  `${formatNumber(Number(v), { maximumFractionDigits: 1 })}\u00a0${unit}`;
// no line break inside "for 10 minutes": it moves to the next line as a whole
const together = (/** @type {string} */ words) => words.replace(/ /g, '\u00a0');
const minutesWords = (/** @type {number} */ n) =>
  together(t('nalt.minutes', '{count, plural, one {# minute} other {# minutes}}', { count: n }));
const forWords = (/** @type {number} */ n) =>
  n > 0 ? together(t('nalt.for', 'for {time}', { time: minutesWords(n) })) : t('nalt.at_once', 'At once');

/** "Over 75 °C, critical from 85 °C", or what there is of it. */
export function levelWords(/** @type {any} */ levels, /** @type {any} */ spec, below = !!spec.below) {
  const warn = num(levels.warn);
  const crit = num(levels.crit);
  if (warn === null && crit === null) return t('nalt.no_level', 'No level set yet');
  if (warn === null) return t('nalt.only_crit', 'Critical from {crit}', { crit: withUnit(Number(crit), spec.unit) });
  const words = { warn: withUnit(warn, spec.unit) };
  if (crit === null) return below ? t('nalt.under', 'Under {warn}', words) : t('nalt.over', 'Over {warn}', words);
  const both = { ...words, crit: withUnit(crit, spec.unit) };
  return below
    ? t('nalt.under_crit', 'Under {warn}, critical from {crit}', both)
    : t('nalt.over_crit', 'Over {warn}, critical from {crit}', both);
}

/** The levels all drives share, or null when they differ (or there is no drive). */
export function sharedDriveLevels(/** @type {any[]} */ drives) {
  const [one, ...rest] = drives || [];
  return one && rest.every((d) => num(d.warn) === num(one.warn) && num(d.crit) === num(one.crit))
    ? { warn: one.warn, crit: one.crit }
    : null;
}

/** The levels a row goes by; null for drives with different ones. */
const levelsOf = (/** @type {any} */ a, /** @type {any} */ data) =>
  a.reading === 'drive_temp' ? sharedDriveLevels(data.drives) : a.levels;

/** When an alert tells, in the line under its name. */
export function whenWords(/** @type {any} */ a, /** @type {any} */ data) {
  if (!a.reading) return ALERTS[a.id][2]?.() || '';
  const levels = levelsOf(a, data);
  const first = levels
    ? levelWords(levels, data.specs[a.reading])
    : t('nalt.each_drive', 'Each drive has its own levels');
  const none = levels && num(levels.warn) === null && num(levels.crit) === null;
  return none ? first : `${first} · ${forWords(a.levels.minutes)}`;
}

const TAGS = {
  need: () => t('nalt.needs_you', 'Needs you'),
  news: () => t('nalt.news', 'News'),
  hist: () => t('nalt.history_only', 'History only'),
};
const tagOf = (/** @type {any} */ a) => (a.where === 'history' ? 'hist' : a.news ? 'news' : 'need');
const tag = (/** @type {'need' | 'news' | 'hist'} */ kind) =>
  html`<span class="nal-tag is-${kind}">${TAGS[kind]()}</span>`;
const sw = (/** @type {string} */ act, /** @type {boolean} */ on, /** @type {string} */ name, off = false) =>
  html`<button type="button" role="switch" class="ncx-sw" data-nal="${act}" aria-checked="${on ? 'true' : 'false'}" aria-label="${name}"${off ? ' disabled' : ''}><span></span></button>`;

function minutesSelect(/** @type {number} */ now, /** @type {any} */ attrs, least = 1) {
  const all = [...new Set([...(least === 0 ? [0] : []), ...MINUTES, now])].sort((a, b) => a - b);
  return html`<select ${attrs} aria-label="${t('nalt.for_at_least', 'For at least')}">${all.map(
    (m) =>
      html`<option value="${m}"${m === now ? ' selected' : ''}>${m ? minutesWords(m) : t('nalt.no_wait', 'No waiting')}</option>`
  )}</select>`;
}

const field = (
  /** @type {string} */ key,
  /** @type {any} */ value,
  /** @type {any} */ spec,
  /** @type {string} */ label,
  drive = ''
) =>
  html`<span class="nal-num"><input type="number" inputmode="decimal" step="1" min="${spec.lo}" max="${spec.hi}" data-nal-level="${key}"${drive ? html` data-nal-drive="${drive}"` : ''} value="${num(value) === null ? '' : String(num(value))}" aria-label="${label}"><small aria-hidden="true">${spec.unit}</small></span>`;

/** The levels of a reading as a sentence with fields in it; each drive has a line of its own. */
function levelsForm(/** @type {any} */ a, /** @type {any} */ data) {
  const spec = data.specs[a.reading];
  const warnName = t('nalt.warn', 'Warning level');
  const critName = t('nalt.crit', 'Critical level');
  const tell = spec.below
    ? t('nalt.tell_under', 'Tell me when it is under')
    : t('nalt.tell_over', 'Tell me when it is over');
  const pair = (/** @type {any} */ l, drive = '', name = '') => html`
    <span class="nal-bit">${drive ? '' : tell} ${field('warn', l.warn, spec, name ? `${name}: ${warnName}` : warnName, drive)}</span>
    <span class="nal-bit">${t('nalt.and_crit', 'and as critical from')} ${field('crit', l.crit, spec, name ? `${name}: ${critName}` : critName, drive)}</span>`;
  const time = html`<span class="nal-bit">${t('nalt.for_least', 'for at least')} ${minutesSelect(a.levels.minutes, html`data-nal-minutes`, a.levels.minutes ? 1 : 0)}</span>`;
  if (a.reading !== 'drive_temp') return html`<div class="nal-say">${pair(a.levels)}${time}</div>`;
  return html`${data.drives.map(
    (/** @type {any} */ d) =>
      html`<div class="nal-say"><b class="nal-drive">${d.name}</b><span class="nal-bit">${tell}</span>${pair(d, d.id, d.name)}</div>`
  )}<div class="nal-say">${time}</div>`;
}

const seg = (/** @type {string} */ where, /** @type {boolean} */ news, off = false) => {
  const one = (/** @type {string} */ v, /** @type {string} */ words) =>
    html`<button type="button" role="radio" class="ncx-seg-btn" data-nal-where="${v}" aria-checked="${v === where ? 'true' : 'false'}" tabindex="${v === where ? '0' : '-1'}"${off ? ' disabled' : ''}>${words}</button>`;
  return html`<div class="ncx-seg nal-seg" role="radiogroup" aria-label="${t('nalt.then', 'Then')}">
    ${one('tell', news ? t('nalt.as_news', 'Tell as news') : t('nalt.show_needs', 'Show in Needs you'))}${one('history', t('nalt.only_history', 'Only write in History'))}</div>`;
};

/** How often it told somebody in the last 24 hours: the same entries as the count on its card. */
export function toldWords(/** @type {number} */ n, history = false) {
  if (!n) return t('nalt.told_none', 'Not once in the last 24 hours.');
  return history
    ? t('nalt.written', '{count, plural, one {Written # time} other {Written # times}} in the last 24 hours.', {
        count: n,
      })
    : t('nalt.told', '{count, plural, one {It told you # time} other {It told you # times}} in the last 24 hours.', {
        count: n,
      });
}

function editHtml(/** @type {any} */ a, /** @type {any} */ data) {
  const notes = [toldWords(a.told, a.where === 'history')];
  if (['cpu_temp', 'drive_temp'].includes(a.id))
    notes.push(t('nalt.protects', 'The fans, switching off when too hot and the light bar never wait for this.'));
  if (a.keeps) notes.push(LOST[a.id]());
  if (a.news) notes.push(t('nalt.news_note', 'As news it also goes to phones and by e-mail.'));
  const held = a.send_held === 'drives';
  // news is told or not: its phones and e-mail go with that
  const send =
    a.news || a.where === 'history'
      ? ''
      : html`<label class="nal-ck">${sw('send', a.send, t('nalt.also', 'Also to phones and by e-mail'), held || !a.on)}<span aria-hidden="true">${t('nalt.also', 'Also to phones and by e-mail')}</span></label>`;
  return html`<div class="nal-edit" id="nal-edit-${a.id}">
    ${a.reading ? levelsForm(a, data) : ''}
    <div class="nal-say">${a.keeps ? '' : seg(a.where, a.news, !a.on)}${send}<span class="ncx-grow"></span>${
      a.reading && a.levels.own
        ? html`<button type="button" class="ncx-sec" data-nal="kiboto">${t('nalt.kibotos_own', 'Use Kiboto’s own')}</button>`
        : ''
    }</div>
    ${held ? html`<p class="ncx-note">${t('nalt.held', 'All drive alerts are off in Drive health’s settings.')} <button type="button" class="ncs-link" data-action="open-drive-health-settings">${t('nalt.open_drives', 'Open Drive health settings')}</button></p>` : ''}
    <p class="nal-err" role="alert" hidden></p>
    <p class="ncx-note">${notes.join(' ')} <span data-nal-would></span></p>
  </div>`;
}

/** `rest`: one of the rows behind "Show all", there for Find a setting. */
function rowHtml(/** @type {any} */ a, /** @type {any} */ data, /** @type {boolean} */ open, rest = false) {
  const [ic, name] = ALERTS[a.id];
  const words = name();
  const change = t('nalt.change', 'Change: {name}', { name: words });
  return html`<li class="nal-item${open ? ' is-open' : ''}${rest ? ' is-rest' : ''}" data-nal-id="${a.id}"><div class="nal-row${a.on ? '' : ' is-off'}">
    <span class="nal-ic">${ico(ic)}</span>
    <span class="nal-t"><b>${words}</b><span class="ncx-note">${whenWords(a, data)}</span></span>
    <span class="nal-acts">${a.on ? tag(tagOf(a)) : a.keeps ? tag('hist') : ''}<button type="button" class="ncx-ico" data-nal="edit" aria-expanded="${open ? 'true' : 'false'}"${open ? html` aria-controls="nal-edit-${a.id}"` : ''} title="${change}" aria-label="${change}">${ico('pen')}</button>${sw('on', a.on, words)}</span></div>
    ${open ? editHtml(a, data) : ''}</li>`;
}

const targetName = (/** @type {any} */ o) =>
  o.reading === 'fan' && o.target ? t('nalt.fan_n', 'Fan {n}', { n: o.target }) : o.target_name;

/** "Media · over 85 % · for 10 minutes" under an own alert's name. */
export function ownWords(/** @type {any} */ o, /** @type {any} */ data) {
  const what = targetName(o) || READINGS[o.reading][1]();
  return [what, levelWords({ warn: o.level }, data.specs[o.reading], o.below), forWords(o.minutes)].join(' · ');
}

function ownRow(/** @type {any} */ o, /** @type {any} */ data) {
  const change = t('nalt.change', 'Change: {name}', { name: o.name });
  return html`<li class="nal-item" data-nal-own="${o.id}"><div class="nal-row${o.on ? '' : ' is-off'}">
    <span class="nal-ic">${ico(READINGS[o.reading][0])}</span>
    <span class="nal-t"><b>${o.name}</b><span class="ncx-note">${ownWords(o, data)}</span></span>
    <span class="nal-acts">${o.on ? tag(o.where === 'history' ? 'hist' : 'need') : ''}<button type="button" class="ncx-ico" data-nal="own-edit" title="${change}" aria-label="${change}">${ico('pen')}</button>${sw('own-on', o.on, o.name)}</span></div></li>`;
}

/** Nobody is told: "Send alerts" is off or no service is set up, no phone, nobody at an address of their own. */
const nobodyTold = (/** @type {any} */ told) => !!told && !told.services && !told.phones && !told.people;
const openHouse = () =>
  html`<button type="button" class="ncs-link" data-ncs-house>${t('nalt.open_house', 'Open Household')}</button>`;

/** One line above the rows while no e-mail and no other service is told, and who is told all the same. */
function sendingHtml(/** @type {any} */ told) {
  if (!told || told.services) return '';
  return html`<p class="ncx-note nal-sending${nobodyTold(told) ? ' is-nobody' : ''}">${ico('belloff')}<span>${alertSentence({ enabled: false, told })[0]} ${openHouse()}</span></p>`;
}

function alwaysHtml(/** @type {any[]} */ always, /** @type {any} */ told) {
  const item = (/** @type {any} */ w, more = /** @type {any} */ ('')) =>
    html`<li>${ico(ALWAYS[w.id][0])}<span>${ALWAYS[w.id][1]()}</span>${more}</li>`;
  const known = always.filter((w) => ALWAYS[w.id]);
  const heard = known.filter((w) => w.reaches !== false);
  const unheard = known.filter((w) => w.reaches === false); // its switch would change nothing
  const all = heard.filter((w) => w.send);
  const quiet = heard.filter((w) => !w.send);
  return html`<div class="nal-always">
    ${
      all.length
        ? html`<div class="ncs-sil-head"><h4 class="ncs-h">${t('nalt.always', 'These always tell you')}</h4><span class="ncx-note">${t('nalt.always_note', 'Your data or your home may be at risk. You can silence one for yourself, for a week at most.')}</span></div>
    <ul class="nal-always-l">${all.map((w) => item(w))}</ul>`
        : ''
    }
    ${
      unheard.length
        ? html`<div class="ncs-sil-head"><h4 class="ncs-h nal-warn">${nobodyTold(told) ? t('nalt.nobody', 'Nobody hears of these now either') : t('nalt.nobody_some', 'Nobody hears of these now')}</h4><span class="ncx-note">${t('nalt.nobody_note', 'Your data or your home may be at risk.')} ${openHouse()}</span></div>
    <ul class="nal-always-l is-unheard">${unheard.map((w) => item(w))}</ul>`
        : ''
    }
    ${
      quiet.length
        ? html`<div class="ncs-sil-head"><h4 class="ncs-h nal-warn">${t('nalt.quiet_title', 'Only in Needs you')}</h4><span class="ncx-note">${t('nalt.quiet_note', 'Somebody turned phones and e-mail off for these.')}</span></div>
    <ul class="nal-always-l is-quiet">${quiet.map((w) => item(w, html`<button type="button" class="ncx-sec" data-nal-again="${w.id}" aria-label="${t('nalt.send_too', 'Send it to phones and by e-mail')}: ${ALWAYS[w.id][1]()}">${t('nalt.send_too', 'Send it to phones and by e-mail')}</button>`))}</ul>`
        : ''
    }
  </div>`;
}

/** The two cards of the page for what GET /api/notifications/alerts answered. */
export function pageHtml(/** @type {any} */ data, /** @type {{ open?: string, all?: boolean }} */ ui = {}) {
  const known = data.alerts.filter((/** @type {any} */ a) => ALERTS[a.id]);
  const full = data.own.length >= data.own_max;
  return html`<section class="ncs-card nal-card" aria-labelledby="nal-h">
    <div class="ncs-sil-head"><h3 id="nal-h" class="ncs-h" tabindex="-1">${t('nalt.kiboto', 'Kiboto’s alerts')}</h3><span class="ncx-note">${t('nalt.kiboto_note', 'For the whole household. Off: nobody hears of it, and it is not written down. History only: it is written down, and nobody gets a push or an e-mail. A failed backup, a failed card copy and a stopped fan stay in History even when they are off.')}</span></div>
    ${sendingHtml(data.sending)}
    <ul class="nal-list">${known.map((/** @type {any} */ a, /** @type {number} */ i) => rowHtml(a, data, ui.open === a.id, !ui.all && i >= FIRST))}</ul>
    <button type="button" class="ncx-link nal-more" data-nal="all" aria-expanded="${ui.all ? 'true' : 'false'}">${ui.all ? t('nalt.show_fewer', 'Show fewer') : t('nalt.show_all', 'Show all {n}', { n: known.length })}</button>
    ${alwaysHtml(data.always, data.sending)}</section>
  <section class="ncs-card nal-card" aria-labelledby="nal-own-h">
    <div class="nal-own-head"><div class="ncs-sil-head"><h3 id="nal-own-h" class="ncs-h">${t('nalt.own', 'My own alerts')}</h3><span class="ncx-note">${
      full
        ? t('nalt.own_full', 'There can be {n} at most.', { n: data.own_max })
        : data.own.length
          ? t('nalt.own_note', 'For all administrators.')
          : t('nalt.own_none', 'None yet. Make one when a reading should tell you at a level of your own.')
    }</span></div><button type="button" class="ncx-btn is-primary" data-nal="new"${full ? ' disabled' : ''}>${ico('plus')}${t('nalt.new', 'New alert')}</button></div>
    ${data.own.length ? html`<ul class="nal-list">${data.own.map((/** @type {any} */ o) => ownRow(o, data))}</ul>` : ''}</section>`;
}

/** What is wrong with a pair of levels, or ''. */
export function levelsError(
  /** @type {any} */ spec,
  /** @type {number | null} */ warn,
  /** @type {number | null} */ crit
) {
  for (const v of [warn, crit])
    if (v !== null && (v < spec.lo || v > spec.hi))
      return t('nalt.bad_range', 'A level must be from {lo} to {hi}.', {
        lo: formatNumber(spec.lo),
        hi: withUnit(spec.hi, spec.unit),
      });
  if (warn !== null && crit !== null && (spec.below ? warn < crit : warn > crit))
    return spec.below
      ? t('nalt.bad_below', 'The critical level must be at or under the first one.')
      : t('nalt.bad_order', 'The critical level must be at or over the first one.');
  return '';
}

/** How often such levels would have told somebody, by the stored readings; null where they cannot say. */
async function wouldTell(/** @type {any} */ ask, days = 1) {
  if (ask.minutes < KEPT_EVERY || !['cpu_temp', 'cpu_load', 'memory', 'drive_temp'].includes(ask.reading)) return null;
  const r = await api.post(`${ALERTS_API}/would-tell`, { ...ask, days }).catch(() => null);
  return Number.isInteger(r?.times) ? r.times : null;
}

/** The same in words for an own alert: of a week, or of the last day where the readings go back no further. */
async function wouldWords(/** @type {any} */ ask, history = false) {
  const week = await wouldTell(ask, 7);
  if (week !== null)
    return history
      ? t(
          'nalt.wrote_week',
          'It would {count, plural, =0 {not have been written once} one {have been written # time} other {have been written # times}} in the last 7 days, by the readings kept every 5 minutes.',
          { count: week }
        )
      : t(
          'nalt.would_week',
          'It would {count, plural, =0 {not have told you once} one {have told you # time} other {have told you # times}} in the last 7 days, by the readings kept every 5 minutes.',
          { count: week }
        );
  const day = await wouldTell(ask);
  if (day === null) return '';
  return history
    ? t(
        'nalt.wrote_day',
        'It would {count, plural, =0 {not have been written once} one {have been written # time} other {have been written # times}} in the last 24 hours, by the readings kept every 5 minutes.',
        { count: day }
      )
    : t(
        'nalt.would_day',
        'It would {count, plural, =0 {not have told you once} one {have told you # time} other {have told you # times}} in the last 24 hours, by the readings kept every 5 minutes.',
        { count: day }
      );
}

/** A name to start from, until the person gives their own. */
const suggested = (/** @type {string} */ reading) =>
  ({
    cpu_temp: () => t('nalt.n_cpu_temp', 'Processor stays hot'),
    drive_temp: () => t('nalt.n_drive_temp', 'Drive stays hot'),
    cpu_load: () => t('nalt.n_cpu_load', 'Processor stays busy'),
    memory: () => t('nalt.n_memory', 'Memory is nearly full'),
    pool_full: () => t('nalt.n_pool_full', 'Pool is filling up'),
    fan: () => t('nalt.n_fan', 'Fan turns slowly'),
  })[reading]?.() || '';
const START = /** @type {Record<string, [number, number]>} */ ({
  cpu_temp: [85, 1],
  drive_temp: [50, 5],
  cpu_load: [90, 10],
  memory: [90, 10],
  pool_full: [85, 0],
  fan: [400, 5],
});
const leastMinutes = (/** @type {string} */ reading) => (['pool_full', 'drive_temp'].includes(reading) ? 0 : 1);

/** What an own alert will do, as [the part to stress, the rest]. */
export function sentence(/** @type {any} */ o, /** @type {any} */ data) {
  const words = {
    what: targetName(o) || READINGS[o.reading][1](),
    level: withUnit(o.level, data.specs[o.reading].unit),
    time: minutesWords(o.minutes),
  };
  const when = o.minutes
    ? o.below
      ? t('nalt.s_under', '{what} under {level} for {time}.', words)
      : t('nalt.s_over', '{what} over {level} for {time}.', words)
    : o.below
      ? t('nalt.s_under_now', '{what} under {level}, at once.', words)
      : t('nalt.s_over_now', '{what} over {level}, at once.', words);
  const back = t('nalt.s_back', 'It says so once more when it is back to normal.');
  let then = t('nalt.s_need', 'The administrators see it in Needs you.');
  if (o.where === 'history')
    then = t('nalt.s_history', 'It is only written in History. Nobody gets a push or an e-mail.');
  else if (o.push && o.email)
    then = t(
      'nalt.s_both',
      'The administrators see it in Needs you and get a push. It also goes out by e-mail and your other services.'
    );
  else if (o.push) then = t('nalt.s_push', 'The administrators see it in Needs you and get a push.');
  else if (o.email)
    then = t(
      'nalt.s_email',
      'The administrators see it in Needs you. It also goes out by e-mail and your other services.'
    );
  return [when, then, back];
}

/** What the choice of one drive, pool or fan is called, and all of them (in German and French by what it is). */
const WHICH = /** @type {Record<string, [() => string, () => string]>} */ ({
  drive_temp: [() => t('nalt.which_drive', 'Which drive'), () => t('nalt.any_drive', 'Any drive')],
  pool_full: [() => t('nalt.which_pool', 'Which pool'), () => t('nalt.any_pool', 'Any pool')],
  fan: [() => t('nalt.which_fan', 'Which fan'), () => t('nalt.any_fan', 'Any fan')],
});

function dialogHtml(/** @type {any} */ o, /** @type {any} */ data) {
  const spec = data.specs[o.reading];
  const opt = (/** @type {any} */ v, /** @type {string} */ words, /** @type {boolean} */ on) =>
    html`<option value="${v}"${on ? ' selected' : ''}>${words}</option>`;
  const of = data.targets[o.reading] || [];
  // one that is gone (a drive taken out) stays the choice until another is picked
  const targets =
    o.target && !of.some((/** @type {any} */ x) => x.id === o.target)
      ? [...of, { id: o.target, name: o.target_name }]
      : of;
  const ck = (/** @type {string} */ act, /** @type {boolean} */ on, /** @type {string} */ words) =>
    html`<label class="nal-ck">${sw(act, on, words)}<span aria-hidden="true">${words}</span></label>`;
  const title = o.id ? t('nalt.edit_title', 'Change the alert') : t('nalt.new', 'New alert');
  return html`<form class="nal-form" novalidate>
    <header class="nal-dh"><h2 id="nal-dlg-h">${title}</h2><button type="button" class="ncx-ico" data-nal="cancel" aria-label="${t('diagnostics.close_btn', 'Close')}">${ico('close')}</button></header>
    <div class="nal-db">
      <label class="nal-f">${t('nalt.when', 'When')}<select data-nal-o="reading">${Object.keys(READINGS).map((r) => opt(r, READINGS[r][1](), r === o.reading))}</select></label>
      ${targets.length ? html`<label class="nal-f">${WHICH[o.reading][0]()}<select data-nal-o="target">${opt('', WHICH[o.reading][1](), !o.target)}${targets.map((/** @type {any} */ x) => opt(x.id, targetName({ reading: o.reading, target: x.id, target_name: x.name }), x.id === o.target))}</select></label>` : ''}
      <div class="nal-f3">
        <label class="nal-f">${t('nalt.is', 'Is')}<select data-nal-o="below">${opt('', t('nalt.is_over', 'over'), !o.below)}${opt('1', t('nalt.is_under', 'under'), o.below)}</select></label>
        <label class="nal-f">${t('nalt.level', 'Level')}<span class="nal-num"><input type="number" inputmode="decimal" step="1" min="${spec.lo}" max="${spec.hi}" data-nal-o="level" value="${o.level ?? ''}"><small aria-hidden="true">${spec.unit}</small></span></label>
        <label class="nal-f">${t('nalt.for_at_least', 'For at least')}${minutesSelect(o.minutes, html`data-nal-o="minutes"`, leastMinutes(o.reading))}</label>
      </div>
      <div class="nal-f"><span>${t('nalt.then', 'Then')}</span>${seg(o.where, false)}</div>
      ${o.where === 'history' ? '' : html`<div class="nal-cks">${ck('push', o.push, t('nalt.push', 'Push to phones'))}${ck('email', o.email, t('nalt.email', 'E-mail and other services'))}</div>`}
      <label class="nal-f">${t('nalt.name', 'Name')}<input type="text" data-nal-o="name" maxlength="${data.name_max}" value="${o.name}" autocomplete="off"></label>
      <p class="nal-err" role="alert" hidden></p>
      <p class="sr-only" role="status" data-nal-said></p>
      <div class="nal-box"><p data-nal-say></p><p class="ncx-note" data-nal-would></p></div>
      <div class="nal-dacts">${o.id ? html`<button type="button" class="ncx-btn is-danger" data-nal="delete">${t('nalt.delete', 'Delete')}</button>` : ''}<span class="ncx-grow"></span><button type="button" class="ncx-btn" data-nal="cancel">${t('nalt.cancel', 'Cancel')}</button><button type="submit" class="ncx-btn is-primary">${t('nalt.save', 'Save alert')}</button></div>
    </div></form>`;
}

/**
 * New alert, or changing one of the household's own.
 * @param {any} data the page's data @param {any} own the alert to change, or null @param {(page: any) => void} done
 */
export function openOwnDialog(data, own, done) {
  document.getElementById('nal-dlg')?.remove();
  const dlg = /** @type {HTMLDialogElement} */ (document.createElement('dialog'));
  dlg.id = 'nal-dlg';
  dlg.className = 'nal-dlg';
  dlg.setAttribute('aria-labelledby', 'nal-dlg-h');
  const o = own
    ? { ...own }
    : {
        reading: 'cpu_temp',
        target: '',
        target_name: '',
        below: false,
        level: 85,
        minutes: 1,
        where: 'tell',
        push: true,
        email: false,
        name: suggested('cpu_temp'),
      };
  let asked = 0;
  let sure = false;
  let busy = false;
  const fail = (/** @type {string} */ words) => {
    const p = /** @type {HTMLElement} */ (dlg.querySelector('.nal-err'));
    p.textContent = words;
    p.hidden = !words;
  };
  const wrong = () => {
    const spec = data.specs[o.reading];
    if (o.level === null) return t('nalt.need_level', 'Give the alert a level.');
    return levelsError(spec, o.level, null) || (o.name.trim() ? '' : t('nalt.need_name', 'Give the alert a name.'));
  };
  const say = async () => {
    const box = /** @type {HTMLElement} */ (dlg.querySelector('.nal-box'));
    const bad = o.level === null || Boolean(levelsError(data.specs[o.reading], o.level, null));
    box.hidden = bad;
    dlg.querySelector('[data-nal-o="level"]')?.setAttribute('aria-invalid', bad ? 'true' : 'false');
    if (bad) return;
    const [when, then, back] = sentence(o, data);
    /** @type {HTMLElement} */ (dlg.querySelector('[data-nal-say]')).innerHTML = String(
      html`<b>${when}</b> ${then} ${back}`
    );
    const would = /** @type {HTMLElement} */ (dlg.querySelector('[data-nal-would]'));
    would.textContent = '';
    const mine = ++asked;
    const words = await wouldWords(
      {
        reading: o.reading,
        warn: o.level,
        minutes: o.minutes,
        below: o.below,
        target: o.target,
      },
      o.where === 'history'
    );
    if (mine === asked) would.textContent = words;
  };
  const draw = (focus = '') => {
    dlg.innerHTML = String(dialogHtml(o, data));
    /** @type {HTMLElement | null} */ (focus ? dlg.querySelector(focus) : null)?.focus();
    void say();
  };
  const send = async (/** @type {() => Promise<any>} */ call) => {
    if (busy) return;
    busy = true;
    try {
      const page = await call();
      dlg.close();
      done(page);
    } catch (err) {
      fail(/** @type {any} */ (err)?.message || String(err));
    } finally {
      busy = false;
    }
  };
  dlg.addEventListener('close', () => dlg.remove());
  const read = (/** @type {Event} */ ev) => {
    const el = /** @type {HTMLInputElement} */ (ev.target);
    const key = el.dataset.nalO;
    if (!key) return;
    fail('');
    if (key === 'reading') {
      const named = o.name && o.name !== suggested(o.reading);
      const [level, minutes] = START[el.value];
      Object.assign(o, {
        reading: el.value,
        target: '',
        target_name: '',
        below: data.specs[el.value].below,
        level,
        minutes,
      });
      if (!named) o.name = suggested(el.value);
      return draw('[data-nal-o="reading"]');
    }
    if (key === 'level') o.level = num(el.value);
    else if (key === 'minutes') o.minutes = Number(el.value);
    else if (key === 'below') o.below = el.value === '1';
    else if (key === 'name') o.name = el.value;
    else if (key === 'target') {
      o.target = el.value;
      o.target_name =
        (data.targets[o.reading] || []).find((/** @type {any} */ x) => x.id === el.value)?.name || o.target_name;
      if (!el.value) o.target_name = '';
    }
    if (key !== 'name') void say();
  };
  dlg.addEventListener('input', (ev) => {
    if (/** @type {HTMLElement} */ (ev.target).tagName === 'INPUT') read(ev);
  });
  dlg.addEventListener('change', (ev) => {
    if (/** @type {HTMLElement} */ (ev.target).tagName === 'SELECT') read(ev);
    const el = /** @type {HTMLElement} */ (ev.target);
    if (el.dataset.nalO === 'level') fail(o.level === null ? '' : levelsError(data.specs[o.reading], o.level, null));
  });
  dlg.addEventListener('keydown', segKeys);
  dlg.addEventListener('click', (ev) => {
    const el = /** @type {HTMLElement} */ (ev.target);
    const where = /** @type {HTMLElement | null} */ (el.closest('[data-nal-where]'))?.dataset.nalWhere;
    if (where) {
      o.where = where;
      return draw(`[data-nal-where="${where}"]`);
    }
    const btn = /** @type {HTMLElement | null} */ (el.closest('[data-nal]'));
    const act = btn?.dataset.nal;
    if (act === 'cancel') return dlg.close();
    if (act === 'push' || act === 'email') {
      o[act] = !o[act];
      return draw(`[data-nal="${act}"]`);
    }
    if (act === 'delete' && btn) {
      if (sure) return void send(() => api.delete(`${ALERTS_API}/own/${own.id}`));
      sure = true;
      btn.textContent = t('nalt.delete_sure', 'Delete it for good');
      /** @type {HTMLElement} */ (dlg.querySelector('[data-nal-said]')).textContent = btn.textContent;
    }
  });
  dlg.addEventListener('submit', (ev) => {
    ev.preventDefault();
    const bad = wrong();
    if (bad) {
      fail(bad);
      return void (
        /** @type {HTMLElement | null} */ (
          dlg.querySelector(o.name.trim() ? '[data-nal-o="level"]' : '[data-nal-o="name"]')
        )?.focus()
      );
    }
    const { id, told: _told, ...body } = o;
    void send(() => (id ? api.put(`${ALERTS_API}/own/${id}`, body) : api.post(`${ALERTS_API}/own`, body)));
  });
  document.body.append(dlg);
  draw();
  dlg.showModal();
  return dlg;
}

/** The arrow keys move between the two choices of a segment, as in every radio group. */
function segKeys(/** @type {KeyboardEvent} */ ev) {
  if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(ev.key)) return;
  const here = /** @type {HTMLElement} */ (ev.target).closest('[data-nal-where]');
  const other = /** @type {HTMLElement | undefined} */ (
    Array.from(here?.parentElement?.querySelectorAll('[data-nal-where]') || []).find((b) => b !== here)
  );
  if (!other) return;
  ev.preventDefault();
  other.focus();
  other.click();
}

/** The selector of a control of the page, to find it again after the page was drawn anew. */
function placeOf(/** @type {HTMLElement} */ el) {
  const row = /** @type {HTMLElement | null} */ (el.closest('[data-nal-id], [data-nal-own]'));
  const names = ['nal', 'nalLevel', 'nalDrive', 'nalMinutes', 'nalWhere', 'nalAgain'].filter((k) => k in el.dataset);
  if (!names.length) return '';
  const attr = (/** @type {HTMLElement} */ of, /** @type {string} */ k) =>
    `[data-${k.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)}="${CSS.escape(of.dataset[k] || '')}"]`;
  const inRow = row ? `${attr(row, 'nalId' in row.dataset ? 'nalId' : 'nalOwn')} ` : '';
  return inRow + names.map((k) => attr(el, k)).join('');
}

/**
 * Draws the page into `box` and keeps it: every change goes to the server and the answer is drawn.
 * @param {HTMLElement} box
 * @param {() => void} [drawn] after each drawing (Find a setting filters it again)
 */
export async function drawAlerts(box, drawn = () => {}) {
  const ui = { open: '', all: false, wants: '', ...(/** @type {any} */ (box)._ui || {}) };
  /** @type {any} */ (box)._ui = ui;
  /** @type {any} */
  let data = await api.get(ALERTS_API).catch(() => null);
  const draw = (focus = '') => {
    if (!data) {
      box.innerHTML = String(
        html`<section class="ncs-card"><p class="ncx-note">${t('nalt.unread', 'The alerts could not be read. Open this page again.')}</p></section>`
      );
      return;
    }
    // the person may be in the next field already, and have typed there, when the answer to the last one comes
    const at = /** @type {HTMLInputElement | null} */ (
      box.contains(document.activeElement) ? document.activeElement : null
    );
    const kept = at?.dataset.nalLevel && at.value !== at.defaultValue ? at.value : null;
    const here = at && placeOf(at);
    box.innerHTML = String(pageHtml(data, ui));
    if (here && box.querySelector(here)) focus = here;
    const next = /** @type {HTMLInputElement | null} */ (focus ? box.querySelector(focus) : null);
    if (next && kept !== null && focus === here) next.value = kept;
    next?.focus({ preventScroll: true });
    drawn();
    void would();
  };
  const alertNow = (/** @type {string} */ id) => data.alerts.find((/** @type {any} */ a) => a.id === id);
  const would = async () => {
    const a = ui.open ? alertNow(ui.open) : null;
    const levels = a?.reading ? levelsOf(a, data) : null;
    if (!levels || (num(levels.warn) === null && num(levels.crit) === null)) return;
    const times = await wouldTell({
      reading: a.reading,
      warn: num(levels.warn),
      crit: num(levels.crit),
      minutes: a.levels.minutes,
    });
    if (times === null || times === a.told) return; // the same number twice says nothing
    const at = box.querySelector(`#nal-edit-${a.id} [data-nal-would]`);
    if (at)
      at.textContent = t(
        'nalt.would_these',
        'With these levels it would {count, plural, =0 {not have been once} one {have been # time} other {have been # times}}, by the readings kept every 5 minutes.',
        { count: times }
      );
  };
  const fail = (/** @type {string} */ id, /** @type {string} */ words) => {
    if (id && ui.open !== id) {
      ui.open = id; // the reason stands in its edit part
      if (!data.alerts.slice(0, FIRST).some((/** @type {any} */ a) => a.id === id)) ui.all = true;
      draw(`[data-nal-id="${id}"] [data-nal="on"]`);
    }
    const p = /** @type {HTMLElement | null} */ (id ? box.querySelector(`#nal-edit-${id} .nal-err`) : null);
    if (p) {
      p.textContent = words;
      p.hidden = !words;
    } else if (words) import('../../toast.js').then((m) => m.showToast(words, 'error'));
  };
  let last = Promise.resolve();
  const send = (/** @type {() => Promise<any>} */ call, focus = '', id = '') => {
    last = last.then(async () => {
      try {
        data = await call();
        draw(focus);
      } catch (err) {
        fail(id, /** @type {any} */ (err)?.message || String(err));
      }
    });
    /** @type {any} */ (box)._saving = last;
    return last;
  };
  const put = (/** @type {string} */ id, /** @type {any} */ body, focus = '') =>
    send(() => api.put(`${ALERTS_API}/${id}`, body), focus, id);

  /** The levels in the open edit part, sent as they stand once they make sense. */
  const saveLevels = (/** @type {string} */ id, /** @type {HTMLElement} */ el) => {
    const a = alertNow(id);
    const turnOn = ui.wants === id;
    const edit = /** @type {HTMLElement} */ (box.querySelector(`#nal-edit-${id}`));
    const spec = data.specs[a.reading];
    const val = (/** @type {string} */ k, drive = '') =>
      num(
        /** @type {HTMLInputElement | null} */ (
          Array.from(edit.querySelectorAll(`[data-nal-level="${k}"]`)).find(
            (i) => (/** @type {HTMLElement} */ (i).dataset.nalDrive || '') === drive
          )
        )?.value
      );
    const minutes = Number(/** @type {HTMLSelectElement} */ (edit.querySelector('[data-nal-minutes]')).value);
    /** @type {any} */
    const body = { levels: minutes ? { minutes } : {} };
    let bad = '';
    if (a.reading === 'drive_temp') {
      body.drives = {};
      for (const d of data.drives) {
        const [warn, crit] = [val('warn', d.id), val('crit', d.id)];
        const err = levelsError(spec, warn, crit);
        if (err) bad ||= `${d.name}: ${err}`;
        if (warn !== num(d.warn) || crit !== num(d.crit)) body.drives[d.id] = { warn, crit };
      }
    } else {
      const [warn, crit] = [val('warn'), val('crit')];
      bad = levelsError(spec, warn, crit);
      if (!bad && warn === null && crit === null && (a.on || turnOn))
        bad = t('nalt.need_one', 'Give at least one level.');
      Object.assign(body.levels, { warn, crit });
    }
    fail(id, bad);
    if (bad) return;
    if (turnOn) body.on = true; // its switch was used before it had a level
    ui.wants = '';
    void put(id, body, placeOf(el));
  };

  box.onchange = (ev) => {
    const el = /** @type {HTMLElement} */ (ev.target);
    const id = /** @type {HTMLElement | null} */ (el.closest('[data-nal-id]'))?.dataset.nalId;
    if (!id || !(el.dataset.nalLevel || el.dataset.nalMinutes !== undefined)) return;
    el.dataset.nalSent = /** @type {HTMLInputElement} */ (el).value;
    saveLevels(id, el);
  };
  // a field typed in while the page was drawn anew has no change event of its own when it is left
  /** @type {any} */ (box)._leave?.abort();
  const leave = (/** @type {any} */ (box)._leave = new AbortController());
  const onLeave = (/** @type {Event} */ ev) => {
    const el = /** @type {HTMLInputElement} */ (ev.target);
    if (el.dataset?.nalLevel && el.value !== el.defaultValue && el.dataset.nalSent !== el.value) box.onchange?.(ev);
  };
  box.addEventListener('focusout', onLeave, { signal: leave.signal });
  box.onkeydown = segKeys;
  box.onclick = (ev) => {
    const el = /** @type {HTMLElement} */ (ev.target);
    if (!data) return;
    const again = /** @type {HTMLElement | null} */ (el.closest('[data-nal-again]'))?.dataset.nalAgain;
    if (again) return void send(() => api.put(`${ALERTS_API}/${again}`, { send: true }), '#nal-h');
    const id = /** @type {HTMLElement | null} */ (el.closest('[data-nal-id]'))?.dataset.nalId || '';
    const row = `[data-nal-id="${id}"]`;
    const where = /** @type {HTMLElement | null} */ (el.closest('[data-nal-where]'))?.dataset.nalWhere;
    if (where) return void (where === alertNow(id).where || put(id, { where }, `${row} [data-nal-where="${where}"]`));
    const act = /** @type {HTMLElement | null} */ (el.closest('[data-nal]'))?.dataset.nal;
    if (act === 'all') {
      ui.all = !ui.all;
      return draw('[data-nal="all"]');
    }
    if (act === 'edit') {
      ui.open = ui.open === id ? '' : id;
      ui.wants = ''; // closed without a level: a level given later turns nothing on
      return draw(`${row} [data-nal="edit"]`);
    }
    if (act === 'on') {
      const a = alertNow(id);
      if (
        !a.on &&
        a.reading &&
        a.reading !== 'drive_temp' &&
        num(a.levels.warn) === null &&
        num(a.levels.crit) === null
      ) {
        ui.wants = id;
        fail(id, t('nalt.need_one', 'Give at least one level.'));
        return /** @type {HTMLElement | null} */ (box.querySelector(`${row} [data-nal-level]`))?.focus();
      }
      if (a.on && a.keeps) ui.open = id; // what nobody hears of now stands in its edit part
      return void put(id, { on: !a.on }, `${row} [data-nal="on"]`);
    }
    if (act === 'send') return void put(id, { send: !alertNow(id).send }, `${row} [data-nal="send"]`);
    if (act === 'kiboto') return void put(id, { kiboto: true }, `${row} [data-nal="edit"]`);
    const ownId = /** @type {HTMLElement | null} */ (el.closest('[data-nal-own]'))?.dataset.nalOwn;
    const own = data.own.find((/** @type {any} */ o) => o.id === ownId);
    if (act === 'own-on')
      return void send(
        () => api.put(`${ALERTS_API}/own/${own.id}`, { on: !own.on }),
        `[data-nal-own="${own.id}"] [data-nal="own-on"]`
      );
    if (act === 'new' || act === 'own-edit')
      openOwnDialog(data, own || null, (page) => {
        data = page;
        const there = own && page.own.some((/** @type {any} */ o) => o.id === own.id);
        draw(there ? `[data-nal-own="${own.id}"] [data-nal="own-edit"]` : '[data-nal="new"]');
      });
  };
  draw();
}
