/**
 * The Notification Center's panel (notifcv-a), drawn into #notif-center-panel the first time the bell
 * opens: "Needs you" as cards, one for each thing however often it was reported, with their own buttons (try a backup again, open Drive health, silence
 * it with the ••• (silence.js), "This was me" or sign out a new device), what was read folded by app under
 * "Earlier, by app", the quiet strip ("Quiet now" until the person's quiet hours end), Mark all read,
 * the person's notification settings, and the way to Activity. On a phone it is the Alerts tab's page:
 * Needs you and By app as two parts, round buttons, and a swipe left for Silence and Done.
 *
 * Loaded only when the bell opens. What it needs of the page's first-load code (the bell's list and
 * read marks, the entries' words, the routes) comes in `ctx` from components/dock/notifications.js,
 * so this chunk imports none of the small first-load helpers (memory: first-load chunk split).
 *
 * notifcv-d: the person's own news (a folder shared with them, files through their upload link) is in
 * the same list, marked `mine`, as one line under Files; reading it marks it read on every device.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { loadTexts, t, getLanguage } from '../../i18n.js';
import { showActionToast, showToast } from '../../toast.js';
import { formatDate, formatNumber, formatTime } from '../../format.js';
import { backupAdvice } from '../backup-advice.js';
import { wireTablists } from '../tab-a11y.js';
import { PATHS, icon } from './icons.js';
import {
  closeSilenceMenu,
  markMenuButton,
  openSilenceMenu,
  sentences,
  silenceButton,
  silencedHtml,
  silencedName,
  silenceOf,
} from './silence.js';
import '../../styles/notif-lazy.css';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('notif');

export { PATHS, icon };

/** The apps of the bell and the For me table: their name, icon and tint (the server's notif_prefs.APPS). */
export const APPS = () => ({
  signins: { name: t('actlog.cat.signins', 'Sign-ins'), icon: 'lock', tint: 'sign' },
  calendar: { name: t('mgmt.sidebar_calendar', 'Calendar'), icon: 'cal', tint: 'cal' },
  files: { name: t('mgmt.sidebar_files', 'Files'), icon: 'files', tint: 'file' },
  kib: { name: t('kibw.title', 'Kib'), icon: 'kib', tint: 'kib' },
  backup: { name: t('mgmt.sidebar_backup', 'Backup'), icon: 'backup', tint: 'ok' },
  drives: { name: t('dh.title', 'Drive Health'), icon: 'drive', tint: 'warn' },
  power: { name: t('notifc.app_power', 'Power and hardware'), icon: 'bolt', tint: 'warn' },
  apps: { name: t('dock.containers', 'Apps'), icon: 'app', tint: 'app' },
  cameras: { name: t('alerts.ev_camera', 'Cameras'), icon: 'camera', tint: 'cal' },
  other: { name: 'Kiboto', icon: 'update', tint: 'ok' },
});

/** The person's notification choices from their account (Settings › For me), with the defaults. */
export function myChoices(user = /** @type {any} */ (globalThis).kibotoUser) {
  const prefs = (user && (user.preferences || user.user?.preferences)) || {};
  const n = prefs.notif && typeof prefs.notif === 'object' ? prefs.notif : {};
  return {
    apps: { ...(n.apps || {}) },
    quiet: { on: false, start: '22:00', end: '07:00', days: 'every', until: 0, ...(n.quiet || {}) },
    summary: n.summary === 'daily' ? 'daily' : 'each',
    summary_hour: Number.isInteger(n.summary_hour) ? n.summary_hour : 8,
    tz: n.tz || '',
    kinds: { ...(n.kinds || {}) },
    backup: n.backup === 'failed' ? 'failed' : 'all',
    lang: n.lang || '',
  };
}

/** Saves the person's choices with their account (and in the copy this page holds); resolves the new ones. */
export async function saveChoices(changes, user = /** @type {any} */ (globalThis).kibotoUser) {
  const next = { ...myChoices(user), ...changes };
  await api.put('/api/auth/me/preferences', { notif: next });
  if (user) {
    const holder = user.preferences ? user : user.user?.preferences ? user.user : user;
    holder.preferences = { ...(holder.preferences || {}), notif: next };
  }
  return next;
}

/** The next moment a clock time ("07:00") comes, in seconds. */
export function nextAt(hhmm, now = Date.now()) {
  const [h, m] = String(hhmm || '07:00')
    .split(':')
    .map((x) => Number(x) || 0);
  const d = new Date(now);
  d.setHours(h, m, 0, 0);
  if (d.getTime() <= now) d.setDate(d.getDate() + 1);
  return Math.floor(d.getTime() / 1000);
}

/** Whether "Quiet now" holds. */
export const quietNow = (choices, now = Date.now()) => Number(choices.quiet.until || 0) * 1000 > now;

/** The quiet strip's words: [title, note]. */
export function quietWords(choices) {
  const q = choices.quiet;
  return [
    t('notifc.quiet_from', 'Quiet from {start} to {end}', { start: q.start, end: q.end }),
    q.on
      ? t('notifc.quiet_note', 'Phone and e-mail stay silent, except urgent ones.')
      : t('notifc.quiet_off', 'Quiet hours are off'),
  ];
}

const time = (ts) => formatTime(new Date(Number(ts) * 1000), undefined, '');
const sameDay = (ts, now) => new Date(ts * 1000).toDateString() === new Date(now).toDateString();
/** When something was last reported: the time, with its day when that is not today. */
export const whenOf = (ts, now = Date.now()) =>
  !ts || sameDay(ts, now)
    ? time(ts)
    : formatDate(new Date(ts * 1000), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });

/** What a message says after its first sentence: what to do about it. */
const afterFirst = (/** @type {string} */ text) =>
  String(text || '').match(/(?:[.!?]\s+|[。！？]\s*)(\S.*)$/s)?.[1] || '';

/** A tint by an entry's level: red for a problem, amber for a look. */
const tintOf = (look, app) => (look === 'error' ? 'bad' : look === 'warning' ? 'warn' : APPS()[app]?.tint || 'ok');

/** A person's own news reads as one line, its sentence ("Sam shared “House projects” with you"); [title, sub].
 *  An invitation keeps its two: "Sam invited you: Football training" over when it is. */
export function wordsOf(e, view) {
  if (!e?.mine || !view.message || e.details?.alert === 'calendar_invite') return [view.title, view.message];
  return [String(view.message).replace(/[.。]$/, ''), ''];
}

/** Whether the person may start a backup job again (the scopes POST /api/backup/schedule/{id}/run checks). */
export function mayRunBackups(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = user?.scopes || user?.user?.scopes || [];
  return ['*', 'backup:write', 'backup:manage', 'system:config'].some((s) => scopes.includes(s));
}

/** Whether the person may restart this machine (the scope POST /api/system/night-restart checks). */
const mayRestart = (user = /** @type {any} */ (globalThis).kibotoUser) =>
  (user?.scopes || user?.user?.scopes || []).some((/** @type {string} */ s) => ['*', 'system:power'].includes(s));

/** The temperature an entry tells, or NaN: the highest of its spell, else the one read. */
const degreesOf = (/** @type {any} */ e) => {
  const p = e?.details?.params || {};
  return parseFloat(p.max ?? p.temp ?? (String(p.value || '').includes('°C') ? p.value : ''));
};

/** How often what a card is about was reported. An alert of the processor or a fan used to be written twice,
 *  as an event and as the alert ("Kiboto Alert: …"): of such a pair one counts. */
export function timesOf(events) {
  const once = events.filter((/** @type {any} */ e) => !/^Kiboto (Alert|Warning): /.test(e.title || ''));
  return (once.length ? once : events).reduce((n, /** @type {any} */ e) => n + (Number(e.count) || 1), 0);
}

/** A card's words for what was reported more than once: { times: "42 times today", sub }. For heat, the
 *  highest it got, then what the message advises. The first time, where it was today; else the pill has the day. */
export function repeatWords(events, sub, now = Date.now()) {
  const n = timesOf(events);
  if (n < 2) return { times: '', sub };
  const first = Math.min(...events.map((/** @type {any} */ e) => Number(e.ts) || 0));
  const today = sameDay(first, now);
  const highest = Math.max(...events.map(degreesOf).filter(Number.isFinite));
  const levels = new Set(events.map((/** @type {any} */ e) => parseFloat(e.details?.params?.level)));
  const [level] = levels;
  const words = [sub];
  if (Number.isFinite(highest)) {
    const max = formatNumber(highest);
    words[0] =
      levels.size === 1 && level <= highest
        ? t('notifc.heat_over', '{level} °C or more, {max} °C at the most.', { level: formatNumber(level), max })
        : t('notifc.heat_max', 'The highest was {max} °C.', { max });
    words.push(afterFirst(sub));
  }
  if (today) words.push(t('notifc.first_at', 'The first time was at {time}.', { time: time(first) }));
  return {
    times: today
      ? t('notifc.times_today', '{n, plural, one {# time} other {# times}} today', { n })
      : t('notifc.times_since', '{n, plural, one {# time} other {# times}} since {date}', {
          n,
          date: formatDate(new Date(first * 1000), { day: 'numeric', month: 'short' }),
        }),
    sub: sentences('', ...words).replaceAll(' °', '\u00a0°'), // a number and its unit stay on one line
  };
}

/**
 * The cards of Needs you: the bell's unread entries, one card for those about the same thing, and the
 * person's own sign-in items.
 * @param {any[]} events the bell's entries that need a look and are not silenced, newest first
 * @param {any} ctx the first-load helpers (isEventChecked, foldEvents, eventView, eventPlace, appOfEvent, getEventKey)
 * @param {any[]} signins attention items (my-activity.js attentionItems)
 */
export function needsCards(events, ctx, signins = []) {
  const apps = APPS();
  const out = [];
  for (const s of signins)
    out.push({
      key: `signin:${s.key}`,
      look: 'sign',
      icon: s.kind === 'device' ? s.icon || 'phone' : 'lock',
      app: apps.signins.name,
      title: s.title,
      sub: s.sub,
      time: '',
      signin: s,
      silence: silenceOf(null, s, s.title),
      acts:
        s.kind === 'device'
          ? [
              { act: 'ok', label: t('actv.was_me', 'This was me') },
              ...(s.session ? [{ act: 'signout', label: t('notifc.sign_out', 'Sign it out'), danger: true }] : []),
            ]
          : [
              { act: 'ok', label: t('actv.that_was_me', 'That was me') },
              { act: 'password', label: t('actv.change_pw', 'Change password') },
            ],
    });
  for (const all of ctx.foldEvents(events.filter((/** @type {any} */ e) => !ctx.isEventChecked(e)))) {
    const e = all[0]; // the newest report speaks for the card
    const view = ctx.eventView(e);
    const app = ctx.appOfEvent(e);
    const place = ctx.eventPlace(e);
    const job = e?.details?.params?.job_id;
    const acts = [];
    // a failed backup's reason gives its advice and the button that fits it (jobscv-b)
    const advice = app === 'backup' && view.look === 'error' ? backupAdvice(e?.details?.params?.reason || '') : null;
    if (advice?.act === 'open') acts.push({ act: 'open', label: advice.label, primary: true });
    else if (app === 'backup' && job && view.look === 'error' && mayRunBackups())
      acts.push({
        act: 'retry',
        label: advice?.label || t('common.try_again', 'Try again'),
        primary: true,
        job: String(job),
      });
    const night = String(e.kind || '').startsWith('update_night_'); // a restart at 03:00 (night-restart.js)
    // told beforehand: whoever may restart this machine can call it off here
    const callOff = e.kind === 'update_night_planned' && mayRestart();
    if (callOff)
      acts.push({
        act: 'night-off',
        label: t('notifc.night_off', 'Don’t restart tonight'),
        short: t('notifc.night_off_short', 'Not tonight'),
      });
    if (!acts.some((a) => a.act === 'open'))
      acts.push({
        act: 'open',
        label: place.label,
        short: t('dock.open_app', 'Open'),
        primary: !acts.length,
      });
    acts.push({
      act: 'read',
      label: t('notifc.mark_read', 'Mark read'),
      short: t('notifc.mark_read_short', 'Mark read'),
    });
    const [title, plain] = wordsOf(e, view);
    const { times, sub } = repeatWords(all, plain);
    const hot = String(e.kind || '').startsWith('cpu_hot.'); // the box looks after itself: a look, not a failure
    out.push({
      key: e.group || ctx.getEventKey(e),
      look: hot ? 'warn' : tintOf(view.look, app),
      strong: view.look === 'error' && !hot,
      icon: night ? 'moon' : apps[app]?.icon || 'app',
      app: apps[app]?.name || place.name,
      title,
      times,
      sub: advice && !String(sub).includes(advice.todo) ? sentences(sub, advice.todo) : sub,
      time: whenOf(view.when),
      event: e,
      events: all,
      silence: silenceOf(e, null, title),
      acts: acts.slice(0, 2),
    });
  }
  return out.sort((a, b) => Number(Boolean(b.strong)) - Number(Boolean(a.strong))); // what failed comes first
}

/** Earlier, by app: what was read, repeats as one row, in groups by app, the newest group first. */
export function earlierGroups(events, ctx) {
  const apps = APPS();
  const groups = new Map();
  const read = events.filter((/** @type {any} */ e) => ctx.isEventChecked(e));
  for (const all of ctx.foldEvents(read).slice(0, 50)) {
    const e = all[0];
    const app = ctx.appOfEvent(e);
    if (!groups.has(app)) groups.set(app, { app, ...apps[app], items: [] });
    const view = ctx.eventView(e);
    groups.get(app).items.push({
      key: ctx.getEventKey(e),
      title: wordsOf(e, view)[0],
      times: repeatWords(all, '').times,
      time: whenOf(view.when),
      event: e,
    });
  }
  return [...groups.values()];
}

function cardHtml(c, phone) {
  const btn = (a) =>
    html`<button type="button" class="ncx-btn${a.primary ? ' is-primary' : ''}${a.danger ? ' is-danger' : ''}" data-ncx-act="${a.act}" data-key="${c.key}"${a.job ? html` data-job="${a.job}"` : ''}>${phone ? a.short || a.label : a.label}</button>`;
  const body = html`<span class="ncx-ic is-${c.look}">${icon(c.icon)}</span>
    <span class="ncx-card-main">
      <span class="ncx-card-title">${c.title}${c.times ? html` <span class="ncx-times">${c.times}</span>` : ''}</span>
      <span class="ncx-card-sub"><b>${c.app}</b>${c.time ? html` · <span class="ncx-mono">${c.time}</span>` : ''}${c.sub ? html` · ${c.sub}` : ''}</span>
      <span class="ncx-acts">${c.acts.map(btn)}</span>
    </span>${silenceButton(c)}`;
  if (!phone) return html`<li class="ncx-card${c.strong ? ' is-strong' : ''}" data-key="${c.key}">${body}</li>`;
  // a phone: the card slides left over Silence (its menu; the ••• does the same) and Done
  return html`<li class="ncx-card-wrap" data-key="${c.key}">
    <span class="ncx-swipe" aria-hidden="true">
      ${silenceButton(c, true)}
      <button type="button" class="ncx-swipe-btn is-done" data-ncx-act="read" data-key="${c.key}" tabindex="-1">${icon('check')}${t('common.done', 'Done')}</button>
    </span>
    <div class="ncx-card${c.strong ? ' is-strong' : ''}">${body}</div>
  </li>`;
}

function groupHtml(g, open) {
  const last = g.items[0];
  return html`<li class="ncx-grp-item">
    <button type="button" class="ncx-grp" data-ncx-grp="${g.app}" aria-expanded="${open ? 'true' : 'false'}">
      <span class="ncx-gic is-${g.tint}">${icon(g.icon)}</span>
      <span class="ncx-grp-main"><span class="ncx-grp-name">${g.name}</span><span class="ncx-note ncx-one">${last.title}</span></span>
      <span class="ncx-count">${g.items.length}</span>
      ${icon('chevron', 'ncx-svg ncx-chev')}
    </button>
    ${
      open
        ? html`<ul class="ncx-grp-list">${g.items.map(
            (i) =>
              html`<li><button type="button" class="ncx-grp-row" data-ncx-open="${i.key}"><span>${i.title}${i.times ? html` <span class="ncx-dim">· ${i.times}</span>` : ''}</span><span class="ncx-mono ncx-dim">${i.time}</span></button></li>`
          )}</ul>`
        : ''
    }
  </li>`;
}

/** The panel's whole content. */
export function centerHtml({ cards, groups, choices, phone = false, part = 'needs', open = new Set(), silenced = [] }) {
  const n = cards.length;
  const [qTitle, qNote] = quietWords(choices);
  const quiet = quietNow(choices);
  const until = choices.quiet.end || '07:00';
  const needs = n
    ? html`<ul class="ncx-cards">${cards.map((c) => cardHtml(c, phone))}</ul>`
    : html`<p class="ncx-empty">${t('notif.nothing_to_look_at', 'Nothing needs a look. Everything that happened is in History.')}</p>`;
  const earlier = groups.length
    ? html`<ul class="ncx-grps">${groups.map((g) => groupHtml(g, open.has(g.app)))}</ul>`
    : html`<p class="ncx-empty">${t('notifc.earlier_none', 'Nothing read yet.')}</p>`;
  const settingsBtn = html`<button type="button" class="ncx-ico" data-ncx="settings" title="${t('notifc.settings', 'Notification settings')}" data-i18n-title="notifc.settings" aria-label="${t('notifc.settings', 'Notification settings')}" data-i18n-aria-label="notifc.settings">${icon('sliders')}</button>`;
  const head = phone
    ? html`<header class="ncx-head"><h2 class="ncx-h" id="notif-center-title">${t('notifc.title', 'Notifications')}</h2>
        <button type="button" class="ncx-ico is-round" data-ncx="read-all" title="${t('notif.mark_all_read', 'Mark all read')}" data-i18n-title="notif.mark_all_read" aria-label="${t('notif.mark_all_read', 'Mark all read')}" data-i18n-aria-label="notif.mark_all_read">${icon('checks')}</button>
        ${settingsBtn}</header>`
    : html`<header class="ncx-head"><h2 class="ncx-h" id="notif-center-title">${t('notifc.title', 'Notifications')}</h2>
        ${n ? html`<span class="ncx-pill">${t('notifc.need_you', 'Needs you: {n}', { n })}</span>` : ''}
        <span class="ncx-push"></span>${settingsBtn}
        <button type="button" class="ncx-ico" data-ncx="close" title="${t('common.close', 'Close')}" data-i18n-title="common.close" aria-label="${t('common.close', 'Close')}" data-i18n-aria-label="common.close">${icon('close')}</button></header>`;
  const readAll = cards.some((/** @type {any} */ c) => !c.signin)
    ? html`<button type="button" class="ncx-link" data-ncx="read-all">${t('notif.mark_all_read', 'Mark all read')}</button>`
    : '';
  const strip = phone
    ? html`<div class="ncx-quiet">${icon('moon', 'ncx-svg ncx-moon')}<span class="ncx-quiet-t">${qTitle}</span>
        <button type="button" class="ncx-link" data-ncx="quiet" aria-pressed="${quiet ? 'true' : 'false'}" title="${t('notifc.quiet_until', 'Quiet now until {time}', { time: until })}">${quiet ? t('notifc.quiet_stop', 'Not quiet') : t('notifc.quiet_now', 'Quiet now')}</button></div>`
    : html`<div class="ncx-quiet">${icon('moon', 'ncx-svg ncx-moon')}
        <span class="ncx-quiet-text"><span class="ncx-quiet-t">${qTitle}</span><span class="ncx-note">${qNote}</span></span>
        <button type="button" role="switch" class="ncx-sw" data-ncx="quiet-hours" aria-checked="${choices.quiet.on ? 'true' : 'false'}" aria-label="${t('notifc.quiet_title', 'Quiet hours')}" data-i18n-aria-label="notifc.quiet_title"><span></span></button></div>`;
  const tabs = phone
    ? html`<div class="ncx-seg" role="tablist" aria-label="${t('notifc.title', 'Notifications')}" data-i18n-aria-label="notifc.title">
        <button type="button" role="tab" class="ncx-seg-btn" data-ncx-part="needs" aria-selected="${part === 'needs' ? 'true' : 'false'}">${t('notifc.needs_you', 'Needs you')}${n ? html` <span class="ncx-num">${n}</span>` : ''}</button>
        <button type="button" role="tab" class="ncx-seg-btn" data-ncx-part="apps" aria-selected="${part === 'apps' ? 'true' : 'false'}">${t('notifc.by_app', 'By app')}</button></div>`
    : '';
  const needsPart = html`<section class="ncx-part" data-part="needs"${phone && part !== 'needs' ? html` hidden` : ''}>
      ${phone ? '' : html`<div class="ncx-shr"><h3 class="ncx-sh is-needs">${t('notifc.needs_you', 'Needs you')}</h3>${readAll}</div>`}${needs}
      ${phone && n ? html`<p class="ncx-hint">${t('notifc.swipe_hint', 'Swipe left for Silence and Done; every row also opens on a tap.')}</p>` : ''}
    </section>`;
  const earlierPart = html`<section class="ncx-part" data-part="apps">
      <h3 class="ncx-sh">${t('notifc.earlier', 'Earlier, by app')}</h3>${earlier}${silencedHtml(silenced)}</section>`;
  const foot = html`<footer class="ncx-foot"><span class="ncx-note">${phone ? t('notifc.foot_phone', 'Everything that happened stays in History.') : t('notifc.foot', 'What you read moves to Earlier. Everything that happened stays in History.')}</span>
      <button type="button" class="ncx-link" data-ncx="activity">${t('notifc.open_activity', 'Open History ›')}</button></footer>`;
  return html`${head}${strip}${tabs}<div class="ncx-body" data-scrollable="true">${needsPart}${earlierPart}</div>${foot}`;
}

// what the panel holds between draws: the phone's part, the open groups
const view = { part: 'needs', open: new Set(), sig: '' };
/** @type {any} Activity's words for a sign-in that needs a look; loaded when there is one */
let activity = null;
const isPhone = () => document.body.classList.contains('phone-shell');

/** Before a draw: what the cards of the person's own sign-ins are made with, when there are any. */
export async function readySignins(ctx) {
  const { new_devices: devices, wrong_passwords: wrong } = ctx.openSignins();
  if (!activity && (devices.length || wrong)) activity = await import('../my-activity.js').catch(() => null);
}

/** The person's own sign-ins that need a look (Activity's Needs a look), the ones the bell counts. */
const signinItems = (ctx) =>
  activity ? activity.attentionItems(ctx.openSignins(), [], { plain: activity.isKid() }) : [];

/**
 * Draws the panel (again only when what it shows changed, so a hover or a press is not lost).
 * @param {HTMLElement} panel #notif-center-panel
 * @param {any} ctx the first-load helpers (components/dock/notifications.js centerContext)
 * @param {{ force?: boolean }} [opts]
 */
export function renderCenter(panel, ctx, opts = {}) {
  if (!panel) return;
  const mount = /** @type {HTMLElement} */ (panel.querySelector('#notif-center-list'));
  if (!mount) return;
  panel.classList.add('ncx');
  const phone = isPhone();
  panel.classList.toggle('is-phone', phone);
  const choices = myChoices();
  const events = ctx.bellEvents().filter((e) => !ctx.hiddenFromBell(e));
  const cards = needsCards(events, ctx, signinItems(ctx));
  const silenced = Object.entries(ctx.silenced())
    .map(([group, s]) => ({ ...s, group }))
    .sort((a, b) => b.at - a.at)
    .map((s) => ({ ...s, name: silencedName(s, ctx) }));
  const groups = earlierGroups(events, ctx);
  const sig = JSON.stringify([
    getLanguage(),
    phone,
    view.part,
    [...view.open],
    cards.map((c) => [c.key, c.time, c.title, c.times, c.sub, c.acts.length]),
    groups.map((g) => [g.app, g.items.map((/** @type {any} */ i) => [i.key, i.times, i.time])]),
    choices.quiet,
    silenced.map((s) => [s.group, s.until]),
  ]);
  wire(panel, ctx);
  if (!opts.force && sig === view.sig && mount.childElementCount) return;
  view.sig = sig;
  const focused = document.activeElement;
  const had = focused && mount.contains(focused) ? dataKey(focused) : null;
  const at = cardsIn(mount).findIndex((li) => li.contains(focused));
  mount.innerHTML = centerHtml({ cards, groups, choices, phone, part: view.part, open: view.open, silenced });
  wireTablists(mount); // a phone's Needs you and By app by the arrow keys too
  if (had !== null) refocus(panel, mount, had, at);
  /** @type {any} */ (mount)._cards = cards;
  /** @type {any} */ (mount)._groups = groups;
  markMenuButton(panel);
}

/** A control's data-* words: the same control after a redraw has the same ones. */
const dataKey = (/** @type {Element} */ el) =>
  Array.from(el.attributes)
    .filter((a) => a.name.startsWith('data-') && !a.name.startsWith('data-i18n') && a.name !== 'data-tab-a11y')
    .map((a) => `${a.name}=${a.value}`)
    .join(' ');

const cardsIn = (/** @type {HTMLElement} */ mount) =>
  /** @type {HTMLElement[]} */ (Array.from(mount.querySelectorAll('li[data-key]')));

/** A redraw under a pressed button gives the focus back to it. When it went with its card (marked read),
 *  the card now in its place has the focus, or the panel when none is left: never another button, which a
 *  second Enter would press. */
function refocus(panel, mount, /** @type {string} */ key, /** @type {number} */ at) {
  const cards = cardsIn(mount);
  const all = /** @type {HTMLElement[]} */ (
    Array.from(mount.querySelectorAll('button:not([tabindex="-1"]), a[href], [tabindex="0"], li[data-key]'))
  );
  const to = all.find((el) => dataKey(el) === key) || (at < 0 ? null : cards[Math.min(at, cards.length - 1)]) || panel;
  if (to === panel || cards.includes(to)) to.tabIndex = -1;
  to.focus({ preventScroll: to === panel });
}

function findCard(panel, key) {
  const mount = /** @type {any} */ (panel.querySelector('#notif-center-list'));
  return (mount?._cards || []).find((/** @type {any} */ c) => c.key === key) || null;
}

function findEvent(panel, key) {
  const mount = /** @type {any} */ (panel.querySelector('#notif-center-list'));
  for (const g of mount?._groups || []) for (const i of g.items) if (i.key === key) return i.event;
  return findCard(panel, key)?.event || null;
}

/** Silences what a card is about for the time picked in its menu (services/my_silences.py). A household
 *  alert leaves the bell; the person's own news is read, which keeps it under Earlier. */
async function silenceCard(ctx, card, span) {
  const { group } = card.silence;
  const r = await api.put(`/api/notifications/notifications/me/silenced/${group}`, { span });
  ctx.setSilenced(r?.silenced);
  if (card.event?.mine) ctx.markRead(card.events);
}

/** Why an alert was not silenced: there can be only so many at a time (the server's 409), and where they are. */
function notSilenced(ctx, err) {
  if (err?.status !== 409) return showToast(t('notifc.not_saved', 'That could not be saved. Try again.'), 'error');
  showActionToast(
    t('notifc.sil_full', 'Your list of silenced alerts is full. Turn one back on first: Settings, Silenced for me.'),
    t('notifc.sil_full_open', 'Open the list'),
    () => {
      ctx.close({ focus: false });
      return openSettings('silenced');
    },
    10000,
    'error'
  );
}

/** "Quiet now" on (until the person's quiet hours end, 07:00 unless they chose otherwise) or off. */
export async function toggleQuietNow(choices = myChoices()) {
  const on = !quietNow(choices);
  const quiet = { ...choices.quiet, until: on ? nextAt(choices.quiet.end || '07:00') : 0 };
  await saveChoices({ quiet });
  return on;
}

/** Opens the person's notification settings (the Notification Center's own Settings window). */
export function openSettings(view = '') {
  return import('./settings.js').then((m) => m.openNotifSettings(view));
}

async function onAct(panel, ctx, btn) {
  const act = btn.dataset.ncxAct || '';
  const key = btn.dataset.key || '';
  const card = findCard(panel, key);
  const redraw = () => renderCenter(panel, ctx, { force: true });
  const done = () => {
    if (card?.events) ctx.markRead(card.events);
    ctx.updateNotificationBadge();
    redraw();
  };
  if (act === 'silence') {
    if (!card?.silence) return;
    return openSilenceMenu(panel, btn, card.silence, {
      phone: isPhone(),
      pick: (/** @type {string} */ span) =>
        silenceCard(ctx, card, span)
          .catch((err) => notSilenced(ctx, err))
          .then(() => {
            ctx.updateNotificationBadge();
            redraw();
          }),
    });
  }
  if (card?.signin) return signinAct(act, card.signin, ctx, redraw);
  if (act === 'open') {
    done();
    ctx.close({ focus: false }); // the page it opens takes the focus
    return card?.event ? ctx.eventPlace(card.event).open() : undefined;
  }
  if (act === 'read') return done();
  if (act === 'night-off') {
    if (btn.getAttribute('aria-disabled')) return;
    btn.setAttribute('aria-disabled', 'true'); // disabled it would lose the focus, and done() moves that on
    try {
      await api.post('/api/system/night-restart', { tonight: false });
      document.dispatchEvent(new CustomEvent('kiboto:night-restart')); // Updates may be open behind this
      showToast(t('notifc.night_is_off', 'This machine does not restart tonight.'), 'success');
      done();
    } catch (err) {
      btn.removeAttribute('aria-disabled');
      showToast(
        /** @type {any} */ (err)?.message || t('notifc.not_saved', 'That could not be saved. Try again.'),
        'error'
      );
    }
    return;
  }
  if (act === 'retry') {
    btn.disabled = true;
    try {
      await api.post(`/api/backup/schedule/${encodeURIComponent(btn.dataset.job || '')}/run`, {});
      showToast(t('notifc.backup_again', 'The backup started again. You will hear when it finishes.'), 'success');
      done();
    } catch (err) {
      btn.disabled = false;
      showToast(/** @type {any} */ (err)?.message || t('notifc.not_started', 'The backup could not start.'), 'error');
    }
  }
}

/** This was me, Sign it out, Change password: Activity's own steps for a sign-in that needs a look. */
async function signinAct(act, item, ctx, redraw) {
  const mine = await import('../my-activity.js');
  if (act === 'ok') {
    const keys = String(item.key).split(' ').filter(Boolean);
    const keep = [...keys, ...mine.myPrefs().ok.filter((/** @type {string} */ k) => !keys.includes(k))].slice(0, 40);
    const saved = mine.saveMyPrefs({ ok: keep }); // in the copy this page holds at once: the bell counts by it
    ctx.updateNotificationBadge();
    redraw();
    return saved.catch(() => {});
  }
  if (act === 'signout')
    return mine
      .signOutSession(item.session || '', item.device || '', () => {
        ctx.loadMyNews(true);
      })
      .catch(() => showToast(t('users.sign_out_failed', 'That device could not be signed out. Try again.'), 'error'));
  if (act === 'password') return mine.goTo('password');
}

function wire(panel, ctx) {
  if (panel.dataset.ncxWired) return;
  panel.dataset.ncxWired = '1';
  panel.addEventListener('click', (ev) => {
    const el = /** @type {HTMLElement} */ (ev.target);
    const act = /** @type {HTMLElement | null} */ (el.closest('[data-ncx-act]'));
    if (act) return void onAct(panel, ctx, act);
    const what = /** @type {HTMLElement | null} */ (el.closest('[data-ncx]'))?.dataset.ncx;
    const redraw = () => renderCenter(panel, ctx, { force: true });
    if (what === 'read-all') {
      ctx.markAllRead();
      ctx.updateNotificationBadge();
      return redraw();
    }
    // a hidden Dock would come up for the bell's focus, and stay, after a click with the mouse
    if (what === 'close') return ctx.close({ focus: !(ev.detail && document.querySelector('.dock-autohide')) });
    if (what === 'settings') {
      ctx.close({ focus: false });
      return void openSettings();
    }
    if (what === 'silenced') {
      ctx.close({ focus: false });
      return void openSettings('silenced');
    }
    if (what === 'activity') {
      ctx.close({ focus: false });
      return ctx.openApp('activity');
    }
    if (what === 'quiet-hours')
      return void saveChoices({ quiet: { ...myChoices().quiet, on: !myChoices().quiet.on } })
        .then(redraw)
        .catch(() => showToast(t('notifc.not_saved', 'That could not be saved. Try again.'), 'error'));
    if (what === 'quiet')
      return void toggleQuietNow()
        .then(redraw)
        .catch(() => showToast(t('notifc.not_saved', 'That could not be saved. Try again.'), 'error'));
    const part = /** @type {HTMLElement | null} */ (el.closest('[data-ncx-part]'))?.dataset.ncxPart;
    if (part) {
      view.part = part;
      return redraw();
    }
    const grp = /** @type {HTMLElement | null} */ (el.closest('[data-ncx-grp]'))?.dataset.ncxGrp;
    if (grp) {
      if (view.open.has(grp)) view.open.delete(grp);
      else view.open.add(grp);
      return redraw();
    }
    const openKey = /** @type {HTMLElement | null} */ (el.closest('[data-ncx-open]'))?.dataset.ncxOpen;
    if (openKey) {
      const e = findEvent(panel, openKey);
      if (e) /** @type {any} */ (window).openEventDetailModal?.(e);
      return;
    }
    // a phone: a tap on a card opens the entry
    const wrap = /** @type {HTMLElement | null} */ (el.closest('.ncx-card-wrap'));
    if (wrap && !el.closest('button')) {
      const e = findCard(panel, wrap.dataset.key || '')?.event;
      if (e) /** @type {any} */ (window).openEventDetailModal?.(e);
    }
  });
  wireSwipe(panel);
  /** @type {any} */ (panel).pageBack = () => closeSilenceMenu(); // a phone's Back closes the menu first
  // the browser window crossed into or out of the phone's layout with the panel open: drawn for it at once
  new MutationObserver(() => {
    if (panel.style.display !== 'none' && isPhone() !== panel.classList.contains('is-phone')) renderCenter(panel, ctx);
  }).observe(document.body, { attributes: true, attributeFilter: ['class'] });
}

/** A phone: a card dragged left shows Silence and Done; let go past half of them and it stays open. */
export function wireSwipe(panel) {
  let start = null;
  let moveRaf = 0;
  const OPEN = -168;
  const cancelMoveRaf = () => {
    if (moveRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(moveRaf);
    moveRaf = 0;
  };
  const applySwipeFrame = () => {
    moveRaf = 0;
    if (!start) return;
    const x = Math.round(Math.min(0, Math.max(OPEN, start.base + start.dx)));
    start.card.style.transform = `translate3d(${x}px, 0, 0)`;
  };
  const end = (ev) => {
    if (!start) return;
    cancelMoveRaf();
    const { card, base, dx, pointerId, captured } = start;
    start = null;
    window.removeEventListener('blur', end);
    if (captured && pointerId !== undefined) {
      try {
        card.releasePointerCapture?.(pointerId);
      } catch (_) {}
    }
    const cancelled = ev?.type === 'pointercancel' || ev?.type === 'blur';
    const open = cancelled ? base < OPEN / 2 : base + dx < OPEN / 2;
    card.style.transform = '';
    card.parentElement?.classList.remove('is-dragging');
    card.parentElement?.classList.toggle('is-open', open);
    card.parentElement?.querySelectorAll('.ncx-swipe-btn').forEach((b) => {
      /** @type {HTMLElement} */ (b).tabIndex = open ? 0 : -1;
    });
  };
  panel.addEventListener('pointerdown', (ev) => {
    const card = /** @type {HTMLElement | null} */ (
      /** @type {HTMLElement} */ (ev.target).closest('.ncx-card-wrap > .ncx-card')
    );
    if (!card || /** @type {HTMLElement} */ (ev.target).closest('button')) return;
    if (start) end({ type: 'pointercancel' });
    cancelMoveRaf();
    start = {
      card,
      x: ev.clientX,
      y: ev.clientY,
      base: card.parentElement?.classList.contains('is-open') ? OPEN : 0,
      dx: 0,
      pointerId: ev.pointerId,
      captured: false,
    };
    window.addEventListener('blur', end);
  });
  panel.addEventListener('pointermove', (ev) => {
    if (!start) return;
    if (start.pointerId !== undefined && ev.pointerId !== undefined && ev.pointerId !== start.pointerId) return;
    const dx = ev.clientX - start.x;
    if (Math.abs(ev.clientY - start.y) > Math.abs(dx) && !start.dx) {
      cancelMoveRaf();
      window.removeEventListener('blur', end);
      start = null; // a scroll
      return;
    }
    start.dx = dx;
    if (!start.captured && Math.abs(dx) > 4 && start.pointerId !== undefined) {
      start.captured = true;
      try {
        start.card.setPointerCapture?.(start.pointerId);
      } catch (_) {}
    }
    start.card.parentElement?.classList.add('is-dragging'); // shows Silence and Done underneath
    if (moveRaf) return;
    if (typeof requestAnimationFrame === 'function') moveRaf = requestAnimationFrame(applySwipeFrame);
    else applySwipeFrame();
  });
  panel.addEventListener('pointerup', end);
  panel.addEventListener('pointercancel', end);
  panel.addEventListener('lostpointercapture', end);
}
