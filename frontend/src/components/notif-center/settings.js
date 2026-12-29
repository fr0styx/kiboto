/**
 * The Notification Center's own Settings (notifcv-a): a window opened from the panel's sliders button,
 * from Settings › Apps and from every old way into Settings' Notifications pages.
 *
 * For me: what reaches this person where (a row per app, In the bell / Phone / E-mail), their quiet
 * hours (off unless they turn them on; a failing drive, a power cut or a strange sign-in still comes),
 * one summary a day or each as it happens, and where they get them: this device's push, their own
 * ntfy topic and e-mail, the language. Saved with their account (PUT /api/auth/me/preferences, notif).
 * Household (administrators): the household's channels, kinds of alert and reports. That part keeps
 * its markup and code from Settings (management/notifications.js); the window takes the pane in.
 * The server checks every right itself: this window only decides what to draw.
 *
 * notifcv-b: Files' own kinds under its row (Hide kinds), Backup's failures only (Change), the hour of
 * the daily summary, each of the person's devices with the Kiboto app (paused or getting pushes; a
 * kid's phone waits for an adult to add it), the kids' phones an adult adds, and Find a setting.
 * notifui-2: Silenced for me, what the ••• of a card silenced, with Tell me again.
 * notifui-3: Alerts, between the two, for administrators: which alerts there are and when each tells the
 * household, and alerts of their own (alerts.js). What they silenced for themselves stands there too; for
 * everybody else it stays at the end of For me.
 * notifcv-c: each of Files' kinds has its own bell tick too (the bell leaves out what is unticked).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { hourLabel } from '../../format.js';
import { loadTexts, t, applyTranslations, SUPPORTED_LANGUAGES } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { makeDraggable, bringToFront } from '../dock.js';
import { setStateHooks, peekPendingAppState, applyPendingAppState } from '../dock/app-state-registry.js';
import { ensureManagementDom } from '../../management-dom.js';
import { APPS, icon, myChoices, saveChoices } from './center.js';
import { centerContext as bell } from '../dock/notifications.js';
import { maySilence, silencedCard } from './silence.js';
import { deviceName } from '../push-card.js';
import { wireTablists } from '../tab-a11y.js';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('notif');

export const WIN_ID = 'notif-settings-window';
const DOCK_ID = 'notif-settings';
const HOUSE_PANE = 'mgmt-pane-notifications';
const SILENCED_API = '/api/notifications/notifications/me/silenced';
const PERSONAL = ['signins', 'calendar', 'files', 'kib'];
const HOUSEHOLD = ['backup', 'drives', 'power', 'apps', 'cameras', 'other'];
/** Files' own kinds, each a row under Files (the server's notif_prefs.SUBKINDS). */
const KINDS = ['files_shared', 'files_upload'];
const VIEWS = ['me', 'alerts', 'house'];
let kindsShown = true;
let findWords = '';
const dm = () => /** @type {any} */ (window).DockManager;
const me = () => /** @type {any} */ (globalThis).kibotoUser;
const scopesOf = (user = me()) => user?.scopes || user?.user?.scopes || [];

/** Whether the person sees alerts about the NAS itself (the server's notif_prefs.may_get). */
export const seesSystem = (user = me()) => scopesOf(user).some((s) => ['*', 'system:view', 'audit:read'].includes(s));
/** Whether the person may change the household's alerts (PUT /api/notifications/config). */
export const managesAlerts = (user = me()) => scopesOf(user).some((s) => ['*', 'system:config'].includes(s));
/** A kid: everything in the bell only (a parent adds their phone). */
export const isKid = (user = me()) => String(user?.role_id || user?.user?.role_id || '') === 'kid';

/** The apps this person has a row for, in the table's order. */
export const rowsFor = (user = me()) => (seesSystem(user) ? [...PERSONAL, ...HOUSEHOLD] : PERSONAL);

/** A row's ticks: the person's own, else the defaults (Kib only in the bell; nothing by e-mail). */
export function rowOf(choices, app) {
  const saved = choices.apps[app] || {};
  return {
    bell: app === 'signins' ? true : saved.bell !== false,
    phone: app === 'kib' ? false : (saved.phone ?? true),
    email: app === 'kib' ? false : !!saved.email,
  };
}

/** A kind's ticks: its own, else its app's row (notifcv-c: the bell too). */
export function kindOf(choices, kind) {
  const app = rowOf(choices, 'files');
  const own = choices.kinds?.[kind] || {};
  return { bell: own.bell ?? app.bell, phone: own.phone ?? app.phone, email: own.email ?? app.email };
}

/** Why a box cannot be changed ('' when it can). */
export function lockedWhy(app, way, kid = isKid()) {
  if (app === 'signins' && way === 'bell') return t('notifc.lock_signins', 'Sign-ins always show in the bell.');
  if (app === 'kib' && way !== 'bell') return t('notifc.lock_kib', 'Kib’s answers wait for you in the bell.');
  if (kid && way !== 'bell')
    return t('notifc.lock_kid', 'Kids get these in the bell only; a parent can add their phone.');
  return '';
}

/** What each row covers. */
const DESCRIBE = () => ({
  signins: t('notifc.d_signins', 'Wrong passwords, new devices'),
  calendar: t('notifc.d_calendar', 'Reminders, invitations'),
  kib: t('notifc.d_kib', 'Finished reading, answers ready'),
  backup: t('notifc.d_backup', 'Failed or finished'),
  drives: t('notifc.d_drives', 'Failing drives, space running out'),
  power: t('notifc.d_power', 'Power cuts, heat, fans'),
  apps: t('notifc.d_apps', 'Crashes, restarts'),
  cameras: t('notifc.d_cameras', 'What Frigate sees'),
  other: t('notifc.d_other', 'Updates, card copies, health'),
});

/** The names of Files' own kinds. */
const KIND_NAMES = () => ({
  files_shared: t('notifc.k_shared', 'Someone shares a folder with me'),
  files_upload: t('notifc.k_upload', 'Files came in through my upload link'),
});

const WAY_NAMES = () => ({
  bell: t('notifc.col_bell', 'In the bell'),
  phone: t('notifc.col_phone', 'Phone'),
  email: t('notifc.col_email', 'E-mail'),
});

/** The line under a row's name: what it covers, who sees it, and Files' and Backup's own buttons. */
function subHtml(app, choices) {
  if (app === 'files')
    return html`<button type="button" class="ncs-link" data-ncs="kinds" aria-expanded="${kindsShown ? 'true' : 'false'}">${kindsShown ? t('notifc.hide_kinds', 'Hide kinds') : t('notifc.show_kinds', 'Show kinds')}</button>`;
  const what =
    app === 'backup' && choices.backup === 'failed' ? t('notifc.failed_only', 'Failed only') : DESCRIBE()[app] || '';
  const who = HOUSEHOLD.includes(app) && app !== 'backup' ? t('notifc.admins', 'Admins') : '';
  const words = html`<span class="ncs-app-d">${[what, who].filter(Boolean).join(' · ')}</span>`;
  if (app !== 'backup') return words;
  return html`${words}<button type="button" class="ncs-link" data-ncs="backup">${t('myac.change', 'Change')}</button>`;
}

function tableHtml(choices, user = me()) {
  const apps = APPS();
  const kid = isKid(user);
  const ways = WAY_NAMES();
  const box = (app, way, on, kind = '') => {
    const why = lockedWhy(app, way, kid);
    const name = kind
      ? KIND_NAMES()[kind]
      : app === 'files'
        ? t('notifc.files_row', 'Files and sharing')
        : apps[app].name;
    const off = why && way !== 'bell';
    // the label around the tick is its touch target: 44 px on a phone, the tick itself stays small
    return html`<td><label class="ncs-hit"><input type="checkbox" class="ncs-tick" data-ncs-app="${app}" data-ncs-way="${way}"${kind ? html` data-ncs-kind="${kind}"` : ''} aria-label="${name}: ${ways[way]}"${on && !off ? ' checked' : ''}${why ? html` disabled title="${why}"` : ''}><span class="ncs-way-label" aria-hidden="true">${ways[way]}</span></label></td>`;
  };
  const kinds = () =>
    KINDS.map((kind) => {
      const r = kindOf(choices, kind);
      return html`<tr class="ncs-kind"${kindsShown ? '' : ' hidden'}><th scope="row"><span class="ncs-app-n">${KIND_NAMES()[kind]}</span></th>${box('files', 'bell', r.bell, kind)}${box('files', 'phone', r.phone, kind)}${box('files', 'email', r.email, kind)}</tr>`;
    });
  return html`<table class="ncs-table">
    <thead><tr><th scope="col">${t('notifc.col_what', 'What')}</th><th scope="col">${ways.bell}</th><th scope="col">${ways.phone}</th><th scope="col">${ways.email}</th></tr></thead>
    <tbody>${rowsFor(user).map((app) => {
      const r = rowOf(choices, app);
      const name = app === 'files' ? t('notifc.files_row', 'Files and sharing') : apps[app].name;
      return html`<tr><th scope="row"><span class="ncs-app"><span class="ncx-gic is-${apps[app].tint}">${icon(apps[app].icon)}</span><span class="ncs-app-t"><span class="ncs-app-n">${name}</span>${subHtml(app, choices)}</span></span></th>${box(app, 'bell', r.bell)}${box(app, 'phone', r.phone)}${box(app, 'email', r.email)}</tr>${app === 'files' ? kinds() : ''}`;
    })}</tbody></table>
    <p class="ncx-note">${t('notifc.table_note', 'Phones that sync the calendar ring by themselves; Phone here adds Kiboto’s own push.')}</p>`;
}

function quietHtml(choices) {
  const q = choices.quiet;
  return html`<section class="ncs-card" aria-labelledby="ncs-quiet-h">
    <div class="ncs-card-head">${icon('moon', 'ncx-svg ncx-moon')}<h3 id="ncs-quiet-h" class="ncs-h">${t('notifc.quiet_title', 'Quiet hours')}</h3>
      <button type="button" role="switch" class="ncx-sw" data-ncs="quiet-on" aria-checked="${q.on ? 'true' : 'false'}" aria-labelledby="ncs-quiet-h"><span></span></button></div>
    <div class="ncs-fields">
      <label>${t('notifc.from', 'From')}<input type="time" data-ncs="quiet-start" value="${q.start}"></label>
      <label>${t('notifc.to', 'To')}<input type="time" data-ncs="quiet-end" value="${q.end}"></label>
      <label>${t('notifc.on_days', 'On')}<select data-ncs="quiet-days">
        <option value="every"${q.days === 'every' ? ' selected' : ''}>${t('notifc.every_day', 'Every day')}</option>
        <option value="school"${q.days === 'school' ? ' selected' : ''}>${t('notifc.school_nights', 'School nights')}</option></select></label>
    </div>
    <p class="ncx-note">${t('notifc.quiet_desc', 'Phone and e-mail wait until morning. A failing drive, a power cut or a strange sign-in still comes at once.')}</p>
  </section>`;
}

/** "08:00" for 8 ("8 AM" on the 12-hour clock). */
const hourText = (h) => hourLabel(h);

function oftenHtml(choices) {
  const radio = (v, words) =>
    html`<input type="radio" name="ncs-summary" data-ncs="summary" value="${v}"${choices.summary === v ? ' checked' : ''}> ${words}`;
  const hours = Array.from(
    { length: 24 },
    (_, h) => html`<option value="${h}"${choices.summary_hour === h ? ' selected' : ''}>${hourText(h)}</option>`
  );
  return html`<section class="ncs-card" aria-labelledby="ncs-often-h"><h3 id="ncs-often-h" class="ncs-h">${t('alerts.digest_title', 'How often')}</h3>
    <label class="ncs-radio">${radio('each', t('notifc.each', 'Each one as it happens'))}</label>
    <div class="ncs-radio"><label class="ncs-radio">${radio('daily', t('notifc.summary_at', 'One summary a day, at'))}</label>
      <select data-ncs="summary-hour" data-i18n-aria-label="notifc.summary_hour" aria-label="${t('notifc.summary_hour', 'The hour of the daily summary')}">${hours}</select></div>
    <p class="ncx-note">${t('notifc.urgent_note', 'Urgent ones still come at once.')}</p></section>`;
}

function whereHtml(choices, route, kid) {
  const langs = SUPPORTED_LANGUAGES.map(
    (l) =>
      html`<option value="${l.code}" lang="${l.code}"${choices.lang === l.code ? ' selected' : ''}>${l.name}</option>`
  );
  return html`<section class="ncs-card" aria-labelledby="ncs-where-h"><h3 id="ncs-where-h" class="ncs-h">${t('notifc.where_title', 'Where you get them')}</h3>
    <div id="push-device-card" class="ncs-push"></div>
    ${
      kid
        ? html`<p class="ncx-note">${t('notifc.lock_kid', 'Kids get these in the bell only; a parent can add their phone.')}</p>`
        : html`<form class="ncs-fields" data-ncs-ways>
      <label>${t('notifc.ntfy', 'Or through the ntfy app (your topic)')}<input name="ntfy_topic" maxlength="64" placeholder="my-phone" value="${route.ntfy_topic || ''}"></label>
      <label>${t('notifc.email', 'E-mail address (empty: the one on your account)')}<input name="email" type="email" value="${route.email || ''}"></label>
    </form>`
    }
    <label class="ncs-row">${t('alerts.language', 'Write alerts in')}<select data-ncs="lang"><option value="">${t('notifc.my_language', 'My language')}</option>${langs}</select></label>
    <div class="ncs-kids" data-ncs-kids hidden></div>
  </section>`;
}

/** An adult's list of the kids' phones with the Kiboto app: each one added (Calendar and folders
 *  shared with the kid reach it) or waiting for an adult. */
export function kidsHtml(kids) {
  const rows = kids.flatMap((k) =>
    k.devices.map((d) => {
      const name = `${k.display_name || k.username} · ${deviceName(d.ua)}`;
      const on = Boolean(d.linked_by);
      const words = on ? t('push.remove', 'Remove') : t('icon.add', 'Add');
      return html`<li class="ncs-kid"><span class="ncs-kid-t"><b>${name}</b><span class="ncx-note">${
        on
          ? t('push.kid_added', 'Added by {name}: Calendar and shared folders', { name: d.linked_by })
          : t('push.kid_wait', 'Waiting for an adult to add it')
      }</span></span><button type="button" class="ncx-sec" data-ncs-kid="${k.username}" data-ncs-dev="${d.id}" data-ncs-on="${on ? '1' : ''}" aria-label="${words}: ${name}">${words}</button></li>`;
    })
  );
  return html`<h4 class="ncs-h">${t('notifc.kids_phones', 'Kids’ phones')}</h4><ul class="ncs-kids-list">${rows}</ul>`;
}

/** The kids' phones part, for an adult whose household has kids with the app (hidden otherwise). */
export async function drawKids(box) {
  const host = /** @type {HTMLElement | null} */ (box.querySelector('[data-ncs-kids]'));
  if (!host || isKid() || ['guest', 'kid'].includes(String(me()?.role_id || ''))) return false;
  const kids = await api.get('/api/push/kids').catch(() => []);
  const any = Array.isArray(kids) && kids.some((k) => k.devices?.length);
  host.hidden = !any;
  host.innerHTML = any ? kidsHtml(kids) : '';
  return any;
}

/** Adds a kid's phone, or takes it off again. */
export async function linkKid(btn, box) {
  const kid = btn.dataset.ncsKid || '';
  const dev = btn.dataset.ncsDev || '';
  try {
    await api.put(`/api/push/kids/${encodeURIComponent(kid)}/devices/${encodeURIComponent(dev)}`, {
      linked: !btn.dataset.ncsOn,
    });
  } catch (err) {
    showToast(/** @type {any} */ (err)?.message || String(err), 'error');
  }
  return drawKids(box);
}

/** For me: the table, quiet hours, how often, where. */
export async function drawForMe(box) {
  const choices = myChoices();
  const kid = isKid();
  const mine = kid ? { route: {} } : await api.get('/api/notifications/notifications/me').catch(() => ({ route: {} }));
  box.innerHTML = html`<div class="ncs-grid">
    <section class="ncs-card ncs-g-table" aria-labelledby="ncs-table-h"><h3 id="ncs-table-h" class="ncs-h">${t('notifc.table_title', 'What reaches me where')}</h3>${tableHtml(choices)}</section>
    <div class="ncs-g-mid">${quietHtml(choices)}${oftenHtml(choices)}</div>
    <div class="ncs-g-where">${whereHtml(choices, mine.route || {}, kid)}</div></div>
    ${maySilence() && !managesAlerts() ? html`<section class="ncs-card ncs-silenced" aria-labelledby="ncs-sil-h"></section>` : ''}`;
  /** @type {any} */ (box)._route = mine.route || {};
  /** @type {any} */ (box)._drawn = Promise.allSettled([
    drawSilenced(box),
    import('../push-card.js').then((m) => m.renderPushCard()),
    drawKids(box),
  ]);
  const win = box.closest('.ncs');
  if (win && findWords) findSetting(/** @type {HTMLElement} */ (win), findWords);
}

/** Alerts: the household's alerts, and what this administrator silenced for themselves. */
export async function drawAlertsView(box) {
  if (!box.querySelector('[data-ncs-alerts]')) {
    const silenced = maySilence()
      ? html`<section class="ncs-card ncs-silenced" aria-labelledby="ncs-sil-h"></section>`
      : '';
    box.innerHTML = String(html`<div class="ncs-view" data-ncs-alerts></div>${silenced}`);
  }
  const page = box.querySelector('[data-ncs-alerts]');
  const again = () => {
    const win = box.closest('.ncs');
    if (win && findWords) findSetting(/** @type {HTMLElement} */ (win), findWords);
  };
  const drawn = Promise.allSettled([drawSilenced(box), import('./alerts.js').then((m) => m.drawAlerts(page, again))]);
  /** @type {any} */ (box)._drawn = drawn;
  await drawn;
}

/** Silenced for me: what the ••• of a card silenced, with Tell me again. */
export async function drawSilenced(box) {
  const card = box.querySelector('.ncs-silenced');
  if (!card) return;
  card.innerHTML = silencedCard(undefined, bell);
  const r = await api.get(SILENCED_API).catch(() => null);
  card.innerHTML = silencedCard(r ? r.items || [] : null, bell);
}

/** Tell me again: a silence ends now. */
async function tellAgain(group, box) {
  try {
    const r = await api.delete(`${SILENCED_API}/${group}`);
    bell.setSilenced(r?.silenced);
    bell.updateNotificationBadge();
  } catch {
    showToast(t('notifc.not_saved', 'That could not be saved. Try again.'), 'error');
  }
  await drawSilenced(box);
  /** @type {HTMLElement | null} */ (box.querySelector('[data-ncs-again], #ncs-sil-h'))?.focus();
}

/** Find a setting: shows only the rows and cards of the open part whose words hold what was typed. */
export function findSetting(win, words) {
  findWords = words;
  const q = words.trim().toLocaleLowerCase();
  win.toggleAttribute('data-finding', Boolean(q)); // Alerts: the rows behind "Show all" too
  const view = win.querySelector(`#ncs-${VIEWS.includes(win.dataset.view || '') ? win.dataset.view : 'me'}`);
  view
    ?.querySelectorAll('.ncs-table tbody tr, .nal-item, .ncs-card, .ncs-g-mid > *, .mgmt-detail-body > *')
    .forEach((el) => {
      const hit = !q || Boolean(el.textContent?.toLocaleLowerCase().includes(q));
      /** @type {HTMLElement} */ (el).classList.toggle('ncs-miss', !hit);
    });
}

/** Reads the For me part into the choices to save. */
export function readForMe(box, choices = myChoices()) {
  const apps = { ...choices.apps };
  box.querySelectorAll('.ncs-tick').forEach((el) => {
    const input = /** @type {HTMLInputElement} */ (el);
    const app = input.dataset.ncsApp || '';
    if ((input.disabled && input.dataset.ncsWay !== 'bell') || input.dataset.ncsKind) return;
    apps[app] = { ...rowOf(choices, app), ...(apps[app] || {}), [input.dataset.ncsWay || '']: input.checked };
  });
  const kinds = { ...(choices.kinds || {}) };
  box.querySelectorAll('.ncs-tick[data-ncs-kind]').forEach((el) => {
    const input = /** @type {HTMLInputElement} */ (el);
    const kind = input.dataset.ncsKind || '';
    if (input.disabled && input.dataset.ncsWay !== 'bell') return;
    kinds[kind] = { ...kindOf(choices, kind), ...(kinds[kind] || {}), [input.dataset.ncsWay || '']: input.checked };
  });
  const val = (k) => /** @type {HTMLInputElement | null} */ (box.querySelector(`[data-ncs="${k}"]`))?.value;
  const sw = box.querySelector('[data-ncs="quiet-on"]');
  const summary = /** @type {HTMLInputElement | null} */ (box.querySelector('[data-ncs="summary"]:checked'));
  const hour = Number(val('summary-hour'));
  return {
    apps,
    kinds,
    summary_hour: Number.isInteger(hour) && hour >= 0 && hour < 24 ? hour : choices.summary_hour,
    tz: Intl.DateTimeFormat().resolvedOptions().timeZone || '',
    quiet: {
      ...choices.quiet,
      on: sw?.getAttribute('aria-checked') === 'true',
      start: val('quiet-start') || choices.quiet.start,
      end: val('quiet-end') || choices.quiet.end,
      days: val('quiet-days') === 'school' ? 'school' : 'every',
    },
    summary: summary?.value === 'daily' ? 'daily' : 'each',
    lang: val('lang') || '',
  };
}

/** Files' row ticked or unticked: its kinds follow (each can then be changed on its own). */
function cascade(box, input) {
  box.querySelectorAll(`.ncs-tick[data-ncs-kind][data-ncs-way="${input.dataset.ncsWay}"]`).forEach((el) => {
    /** @type {HTMLInputElement} */ (el).checked = input.checked;
  });
}

/** Hide kinds / Show kinds under Files. */
export function showKinds(box, shown) {
  kindsShown = shown;
  box.querySelectorAll('.ncs-kind').forEach((row) => {
    /** @type {HTMLElement} */ (row).hidden = !shown;
  });
  const btn = box.querySelector('[data-ncs="kinds"]');
  if (btn) {
    btn.setAttribute('aria-expanded', shown ? 'true' : 'false');
    btn.textContent = shown ? t('notifc.hide_kinds', 'Hide kinds') : t('notifc.show_kinds', 'Show kinds');
  }
}

/** Backup › Change: failures only, or every backup that ran. */
export async function changeBackup(box) {
  const now = myChoices();
  await saveChoices({ backup: now.backup === 'failed' ? 'all' : 'failed' }).catch(() =>
    showToast(t('notifc.not_saved', 'That could not be saved. Try again.'), 'error')
  );
  return drawForMe(box);
}

let saving = Promise.resolve();
async function saveForMe(box) {
  const changes = readForMe(box);
  saving = saving
    .then(() => saveChoices(changes))
    .then(
      () => {},
      () => showToast(t('notifc.not_saved', 'That could not be saved. Try again.'), 'error')
    );
  return saving;
}

async function saveWays(form, box) {
  const f = new FormData(form);
  const route = /** @type {any} */ (box)._route || {};
  try {
    await api.put('/api/notifications/notifications/me', {
      ntfy_topic: String(f.get('ntfy_topic') || ''),
      email: String(f.get('email') || ''),
      min_level: route.min_level || 'warning',
      events: route.events || [],
    });
  } catch (err) {
    showToast(/** @type {any} */ (err)?.message || String(err), 'error');
  }
}

/** Household: the household's alerts, taken out of Settings' markup into the window (once). */
export async function drawHousehold(box) {
  await ensureManagementDom();
  const pane = document.getElementById(HOUSE_PANE);
  if (!pane) return false;
  if (pane.parentElement !== box) box.appendChild(pane);
  pane.style.display = 'block';
  wireHousehold(pane);
  const panes = await import('../management/admin-panes.js');
  panes.loadNotificationsPane();
  return true;
}

/** The household part's buttons (Set up, Test, Send a test) and the channel dialog. */
function wireHousehold(pane) {
  if (pane.dataset.ncsWired) return;
  pane.dataset.ncsWired = '1';
  const mod = () => import('../management/notifications.js');
  pane.addEventListener('click', (ev) => {
    const el = /** @type {HTMLElement} */ (ev.target);
    const cfg = /** @type {HTMLElement | null} */ (el.closest('.notif-cfg-btn'));
    const test = /** @type {HTMLElement | null} */ (el.closest('.notif-test-btn'));
    if (cfg) mod().then((m) => m.openChannelConfigModal(cfg.dataset.channel));
    else if (test) mod().then((m) => m.testSingleChannel(test.dataset.channel));
    else if (el.closest('#btn-send-test-alert')) mod().then((m) => m.testAllNotificationChannels());
  });
  const save = document.getElementById('btn-save-channel-modal');
  if (save && !save.dataset.ncsWired) {
    save.dataset.ncsWired = '1';
    save.addEventListener('click', () => mod().then((m) => m.saveCurrentChannelModal()));
  }
  const close = document.getElementById('btn-close-channel-modal');
  if (close && !close.dataset.ncsWired) {
    close.dataset.ncsWired = '1';
    close.addEventListener('click', () => {
      const m = document.getElementById('modal-notification-channel');
      if (m) m.style.display = 'none';
    });
  }
}

/** Send me a test: a push, the person's own ntfy topic and their e-mail, whichever they have. */
export async function sendMeATest() {
  try {
    const { sent } = await api.post('/api/notifications/notifications/me/test', {});
    const ways = Object.entries(sent || {})
      .filter(([, ok]) => ok)
      .map(
        ([w]) =>
          ({ phone: t('notifc.col_phone', 'Phone'), ntfy: 'ntfy', email: t('notifc.col_email', 'E-mail') })[w] || w
      );
    showToast(
      ways.length
        ? t('notifc.test_sent', 'A test went to: {ways}', { ways: ways.join(', ') })
        : t('notifc.test_none', 'Nothing to send to yet: turn on this device or add your ntfy topic or e-mail.'),
      ways.length ? 'success' : 'info'
    );
  } catch (err) {
    showToast(/** @type {any} */ (err)?.message || String(err), 'error');
  }
}

function windowHtml() {
  const ctl = (act, cls, key, words) =>
    html`<button type="button" class="win-btn ${cls}" data-ncs="${act}" title="${t(key, words)}" aria-label="${t(key, words)}"></button>`;
  const tab = (v, key, words) =>
    html`<button type="button" role="tab" class="ncx-seg-btn" data-ncs-view="${v}" aria-selected="false" aria-controls="ncs-${v}">${t(key, words)}</button>`;
  return html`<div id="${WIN_ID}" class="os-window ncs" role="dialog" aria-labelledby="ncs-title">
    <div class="os-window-header">
      <div class="os-window-title"><svg class="ic" aria-hidden="true"><use href="#i-bell"/></svg><span id="ncs-title">${t('notifc.title', 'Notifications')}</span></div>
      <div class="os-window-controls">${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}</div>
    </div>
    <div class="ncs-bar">
      <button type="button" class="ncx-ico" data-ncs="back" title="${t('notifc.back', 'Back to the notifications')}" data-i18n-title="notifc.back" aria-label="${t('notifc.back', 'Back to the notifications')}" data-i18n-aria-label="notifc.back">${icon('back')}</button>
      <h2 class="ncx-h">${t('actv.settings', 'Settings')}</h2>
      <div class="ncx-seg ncs-tabs" role="tablist" aria-label="${t('notifc.settings', 'Notification settings')}" data-i18n-aria-label="notifc.settings">${tab('me', 'setb.for_me', 'For me')}${tab('alerts', 'notifc.alerts', 'Alerts')}${tab('house', 'setb.household', 'Household')}</div>
      <span class="ncs-saved">${icon('check')}${t('notifc.saved_at_once', 'Changes save at once')}</span>
      <span class="ncx-grow"></span>
      <button type="button" class="ncx-sec" data-ncs="test">${t('notifc.test_me', 'Send me a test')}</button>
      <label class="ncs-find">${icon('search')}<input type="search" data-ncs-find data-i18n-placeholder="actv.find_setting" placeholder="${t('actv.find_setting', 'Find a setting')}" data-i18n-aria-label="actv.find_setting" aria-label="${t('actv.find_setting', 'Find a setting')}"></label>
    </div>
    <div class="ncs-body" data-scrollable="true">
      <div id="ncs-me" class="ncs-view" role="tabpanel" data-ncs-pane="me"></div>
      <div id="ncs-alerts" class="ncs-view" role="tabpanel" data-ncs-pane="alerts" hidden></div>
      <div id="ncs-house" class="ncs-view" role="tabpanel" data-ncs-pane="house" hidden>
        <p class="ncx-note ncs-house-note">${t('notifc.house_note', 'Alerts about this Kiboto itself. Only administrators can change these; others don’t see this part.')}</p>
      </div>
    </div>
  </div>`;
}

function hide(win, how) {
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  if (how === 'close') dm()?.unregister?.(DOCK_ID);
  else dm()?.minimize?.(DOCK_ID);
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  document.body.insertAdjacentHTML('beforeend', String(windowHtml()));
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  const w = win;
  wireTablists(win); // For me, Alerts and Household by the arrow keys too (A11-UX-24)
  win.addEventListener('click', (ev) => {
    const el = /** @type {HTMLElement} */ (ev.target);
    const act = /** @type {HTMLElement | null} */ (el.closest('[data-ncs]'))?.dataset.ncs;
    const v = /** @type {HTMLElement | null} */ (el.closest('[data-ncs-view]'))?.dataset.ncsView;
    if (v) return void showView(w, v);
    if (act === 'min' || act === 'close') return hide(w, act);
    if (act === 'back') {
      hide(w, 'close');
      return void (/** @type {any} */ (window).toggleNotificationCenter?.());
    }
    if (act === 'test') return void sendMeATest();
    const meBox = /** @type {HTMLElement} */ (w.querySelector('#ncs-me'));
    if (act === 'kinds') return showKinds(meBox, !kindsShown);
    if (act === 'backup') return void changeBackup(meBox);
    const kid = /** @type {HTMLElement | null} */ (el.closest('[data-ncs-kid]'));
    if (kid) return void linkKid(kid, meBox);
    const again = /** @type {HTMLElement | null} */ (el.closest('[data-ncs-again]'))?.dataset.ncsAgain;
    if (again) return void tellAgain(again, el.closest('[data-ncs-pane]'));
    if (el.closest('#notif-open-alerts')) return void showView(w, 'alerts');
    if (el.closest('[data-ncs-house]')) {
      /** @type {HTMLElement | null} */ (w.querySelector('.ncs-tabs [data-ncs-view="house"]'))?.focus();
      return void showView(w, 'house');
    }
    if (act === 'quiet-on') {
      const on = el.closest('[data-ncs]')?.getAttribute('aria-checked') !== 'true';
      el.closest('[data-ncs]')?.setAttribute('aria-checked', on ? 'true' : 'false');
      return void saveForMe(/** @type {HTMLElement} */ (w.querySelector('#ncs-me')));
    }
  });
  const meBox = /** @type {HTMLElement} */ (win.querySelector('#ncs-me'));
  meBox.addEventListener('change', (ev) => {
    const el = /** @type {HTMLInputElement} */ (ev.target);
    const form = el.closest('[data-ncs-ways]');
    if (form) return void saveWays(/** @type {HTMLFormElement} */ (form), meBox);
    if (el.dataset.ncs === 'summary-hour') {
      const daily = /** @type {HTMLInputElement | null} */ (meBox.querySelector('[data-ncs="summary"][value="daily"]'));
      if (daily) daily.checked = true; // picking the hour means one summary a day
    }
    if (el.dataset.ncsApp === 'files' && !el.dataset.ncsKind) cascade(meBox, el);
    saveForMe(meBox);
  });
  win
    .querySelector('[data-ncs-find]')
    ?.addEventListener('input', (ev) => findSetting(w, /** @type {HTMLInputElement} */ (ev.target).value));
  meBox.addEventListener('submit', (ev) => ev.preventDefault());
  /** @type {any} */ (win).pageBack = () => false;
  makeDraggable(win, win.querySelector('.os-window-header'), DOCK_ID);
  win.addEventListener('mousedown', () => bringToFront(w));
  return win;
}

/** Shows For me, Alerts or Household (these two only for those who change the household's alerts). What is
 *  silenced (`silenced`) stands on Alerts for them, and on For me for everybody else. */
export async function showView(win, asked) {
  const house = managesAlerts();
  const wanted = asked === 'silenced' ? 'alerts' : asked;
  const view = house && VIEWS.includes(wanted) ? wanted : 'me';
  win.dataset.view = view;
  const tabs = /** @type {HTMLElement} */ (win.querySelector('.ncs-tabs'));
  tabs.hidden = !house;
  win
    .querySelectorAll('[data-ncs-view]')
    .forEach((b) => b.setAttribute('aria-selected', b.getAttribute('data-ncs-view') === view ? 'true' : 'false'));
  win.querySelectorAll('[data-ncs-pane]').forEach((p) => {
    /** @type {HTMLElement} */ (p).hidden = p.getAttribute('data-ncs-pane') !== view;
  });
  const box = /** @type {HTMLElement} */ (win.querySelector(`#ncs-${view}`));
  if (view === 'me') await drawForMe(box);
  else if (view === 'alerts') await drawAlertsView(box);
  else await drawHousehold(box);
  applyTranslations(box);
  return view;
}

/**
 * The settings are the bell's own window: the dock's tile for them is taken out after each redraw, and the bell is
 * marked as their window instead (in front while they are), so the dock never shows two bells.
 * @param {HTMLElement | null} [dock]
 */
export function oneBell(dock = document.getElementById('os-dock')) {
  const tile = dock?.querySelector(`.dock-item[data-window-id="${DOCK_ID}"]:not(.dock-notif-btn)`);
  const bell = /** @type {HTMLElement | null | undefined} */ (dock?.querySelector('.dock-notif-btn'));
  if (!tile || !bell) return;
  bell.dataset.windowId = DOCK_ID; // the dock marks it in front with the window (setActiveId)
  bell.classList.toggle('active-window', tile.classList.contains('active-window'));
  const focused = document.activeElement === tile;
  if (tile.getAttribute('tabindex') === '0') bell.setAttribute('tabindex', '0'); // the dock's one Tab stop moves too
  tile.remove();
  if (focused) bell.focus({ preventScroll: true });
}

/** @type {MutationObserver | null} */
let bellWatch = null;
/** @type {HTMLElement | null} */
let bellDock = null;
function watchBell() {
  const dock = document.getElementById('os-dock');
  if (!dock) return;
  if (bellDock !== dock) {
    bellWatch?.disconnect();
    bellWatch = new MutationObserver(() => oneBell(dock));
    bellWatch.observe(dock, { childList: true });
    bellDock = dock;
  }
  oneBell(dock);
}

/**
 * Opens the settings (or brings them forward).
 * @param {string} [view] 'me', 'alerts', 'house' or 'silenced' (at what is silenced); the default is For me
 */
export async function openNotifSettings(view = '') {
  const win = ensureWindow();
  const list = view === 'silenced' ? showSilenced(win) : null;
  try {
    await openAt(win, view);
    await list?.show();
  } finally {
    list?.stop();
  }
  return win;
}

/** @param {HTMLElement} win @param {string} view */
async function openAt(win, view) {
  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]?.el) d.register(DOCK_ID, win, '#i-bell', t('notifc.settings', 'Notification settings'));
    d.restore(DOCK_ID);
    watchBell();
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  win.style.display = 'flex';
  bringToFront(win);
  if (!view && peekPendingAppState(DOCK_ID)) {
    await applyPendingAppState(DOCK_ID);
  } else {
    await showView(win, view);
  }
}

/** The next frame; a page in the background has none. */
const nextFrame = () => new Promise((done) => (requestAnimationFrame(done), setTimeout(done, 100)));

/**
 * Brings what is silenced in sight, with the focus on its heading: at once, and again when the cards above it
 * and its list are there. That takes a few frames: the window puts the focus on its own first button with the
 * next one (window-focus.js), and a card not drawn yet counts with a guessed height (content-visibility).
 * Not again once the person pressed something or scrolled: they went elsewhere.
 * @param {HTMLElement} win
 */
function showSilenced(win) {
  let left = false;
  const leave = (/** @type {Event} */ ev) => {
    left ||= !(/** @type {KeyboardEvent} */ (ev).repeat); // Enter held down on Change is not another key
  };
  const show = () => {
    const card = win.querySelector('.ncs-silenced'); // asked for each time: the page may have been drawn again
    if (left || !card) return;
    card.scrollIntoView({ block: 'start' });
    /** @type {HTMLElement | null} */ (card.querySelector('#ncs-sil-h'))?.focus({ preventScroll: true });
  };
  const own = ['pointerdown', 'keydown', 'wheel', 'touchmove']; // not `scroll`: showing the list does that too
  for (const kind of own) document.addEventListener(kind, leave, { capture: true, passive: true });
  const untilStill = async () => {
    show();
    await /** @type {any} */ (win.querySelector('.ncs-silenced')?.closest('[data-ncs-pane]'))?._drawn;
    for (let same = 0, last = '', n = 0; same < 3 && n < 40; n++) {
      await nextFrame();
      show();
      const body = win.querySelector('.ncs-body');
      const now = `${body?.scrollTop} ${body?.scrollHeight} ${body?.clientHeight}`;
      same = now === last ? same + 1 : 0;
      last = now;
    }
  };
  const stop = () => own.forEach((kind) => document.removeEventListener(kind, leave, true));
  return { show: untilStill, stop };
}

setStateHooks(DOCK_ID, {
  serializeState: () => {
    const win = document.getElementById(WIN_ID);
    const view = win?.dataset.view || 'me';
    return { v: 1, view, q: String(findWords || '').slice(0, 120) };
  },
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object') return;
    if (typeof snap.q === 'string') findWords = snap.q;
    const win = document.getElementById(WIN_ID);
    if (win) showView(win, typeof snap.view === 'string' ? snap.view : '');
  },
});
