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
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t, applyTranslations, SUPPORTED_LANGUAGES } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { makeDraggable, bringToFront } from '../dock.js';
import { ensureManagementDom } from '../../management-dom.js';
import { APPS, icon, myChoices, saveChoices } from './center.js';

export const WIN_ID = 'notif-settings-window';
const DOCK_ID = 'notif-settings';
const HOUSE_PANE = 'mgmt-pane-notifications';
const PERSONAL = ['signins', 'calendar', 'files', 'kib'];
const HOUSEHOLD = ['backup', 'drives', 'power', 'apps', 'cameras', 'other'];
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
  files: t('notifc.d_files', 'Shared with me, upload links'),
  kib: t('notifc.d_kib', 'Finished reading, answers ready'),
  backup: t('notifc.d_backup', 'Failed or finished'),
  drives: t('notifc.d_drives', 'Failing drives, space running out'),
  power: t('notifc.d_power', 'Power cuts, heat, fans'),
  apps: t('notifc.d_apps', 'Crashes, restarts'),
  cameras: t('notifc.d_cameras', 'What Frigate sees'),
  other: t('notifc.d_other', 'Updates, card copies, health'),
});

function tableHtml(choices, user = me()) {
  const apps = APPS();
  const kid = isKid(user);
  const box = (app, way, on) => {
    const why = lockedWhy(app, way, kid);
    const name = {
      bell: t('notifc.col_bell', 'In the bell'),
      phone: t('notifc.col_phone', 'Phone'),
      email: t('notifc.col_email', 'E-mail'),
    }[way];
    return html`<td><input type="checkbox" class="ncs-tick" data-ncs-app="${app}" data-ncs-way="${way}" aria-label="${apps[app].name}: ${name}"${on && !(why && way !== 'bell') ? ' checked' : ''}${why ? html` disabled title="${why}"` : ''}></td>`;
  };
  const described = DESCRIBE();
  const sub = (app) => {
    const what = described[app] || '';
    const who = HOUSEHOLD.includes(app) ? t('notifc.admins', 'Admins') : '';
    return html`<span class="ncs-app-d">${[what, who].filter(Boolean).join(' · ')}</span>`;
  };
  return html`<table class="ncs-table">
    <thead><tr><th scope="col">${t('notifc.col_what', 'What')}</th><th scope="col">${t('notifc.col_bell', 'In the bell')}</th><th scope="col">${t('notifc.col_phone', 'Phone')}</th><th scope="col">${t('notifc.col_email', 'E-mail')}</th></tr></thead>
    <tbody>${rowsFor(user).map((app) => {
      const r = rowOf(choices, app);
      return html`<tr><th scope="row"><span class="ncs-app"><span class="ncx-gic is-${apps[app].tint}">${icon(apps[app].icon)}</span><span class="ncs-app-t"><span class="ncs-app-n">${apps[app].name}</span>${sub(app)}</span></span></th>${box(app, 'bell', r.bell)}${box(app, 'phone', r.phone)}${box(app, 'email', r.email)}</tr>`;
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

function oftenHtml(choices) {
  const radio = (v, words) =>
    html`<label class="ncs-radio"><input type="radio" name="ncs-summary" data-ncs="summary" value="${v}"${choices.summary === v ? ' checked' : ''}> ${words}</label>`;
  return html`<section class="ncs-card" aria-labelledby="ncs-often-h"><h3 id="ncs-often-h" class="ncs-h">${t('alerts.digest_title', 'How often')}</h3>
    ${radio('each', t('notifc.each', 'Each one as it happens'))}${radio('daily', t('notifc.daily', 'One summary a day, at 08:00'))}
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
  </section>`;
}

/** For me: the table, quiet hours, how often, where. */
export async function drawForMe(box) {
  const choices = myChoices();
  const kid = isKid();
  const mine = kid ? { route: {} } : await api.get('/api/notifications/notifications/me').catch(() => ({ route: {} }));
  box.innerHTML = html`<div class="ncs-grid">
    <section class="ncs-card ncs-g-table" aria-labelledby="ncs-table-h"><h3 id="ncs-table-h" class="ncs-h">${t('notifc.table_title', 'What reaches me where')}</h3>${tableHtml(choices)}</section>
    <div class="ncs-g-mid">${quietHtml(choices)}${oftenHtml(choices)}</div>
    <div class="ncs-g-where">${whereHtml(choices, mine.route || {}, kid)}</div></div>`;
  /** @type {any} */ (box)._route = mine.route || {};
  import('../push-card.js').then((m) => m.renderPushCard()).catch(() => {});
}

/** Reads the For me part into the choices to save. */
export function readForMe(box, choices = myChoices()) {
  const apps = { ...choices.apps };
  box.querySelectorAll('.ncs-tick').forEach((el) => {
    const input = /** @type {HTMLInputElement} */ (el);
    const app = input.dataset.ncsApp || '';
    if (input.disabled && input.dataset.ncsWay !== 'bell') return;
    apps[app] = { ...rowOf(choices, app), ...(apps[app] || {}), [input.dataset.ncsWay || '']: input.checked };
  });
  const val = (k) => /** @type {HTMLInputElement | null} */ (box.querySelector(`[data-ncs="${k}"]`))?.value;
  const sw = box.querySelector('[data-ncs="quiet-on"]');
  const summary = /** @type {HTMLInputElement | null} */ (box.querySelector('[data-ncs="summary"]:checked'));
  return {
    apps,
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
      <div class="ncx-seg ncs-tabs" role="tablist" aria-label="${t('notifc.settings', 'Notification settings')}" data-i18n-aria-label="notifc.settings">${tab('me', 'setb.for_me', 'For me')}${tab('house', 'setb.household', 'Household')}</div>
      <span class="ncx-grow"></span>
      <span class="ncs-saved">${icon('check')}${t('notifc.saved_at_once', 'Changes save at once')}</span>
      <button type="button" class="ncx-sec" data-ncs="test">${t('notifc.test_me', 'Send me a test')}</button>
    </div>
    <div class="ncs-body" data-scrollable="true">
      <div id="ncs-me" class="ncs-view" role="tabpanel" data-ncs-pane="me"></div>
      <div id="ncs-house" class="ncs-view" role="tabpanel" data-ncs-pane="house" hidden>
        <p class="ncx-note ncs-house-note">${t('notifc.house_note', 'Alerts about the NAS itself. Only administrators can change these; others don’t see this part.')}</p>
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
    if (act === 'quiet-on') {
      const on = el.closest('[data-ncs]')?.getAttribute('aria-checked') !== 'true';
      el.closest('[data-ncs]')?.setAttribute('aria-checked', on ? 'true' : 'false');
      return void saveForMe(/** @type {HTMLElement} */ (w.querySelector('#ncs-me')));
    }
  });
  const meBox = /** @type {HTMLElement} */ (win.querySelector('#ncs-me'));
  meBox.addEventListener('change', (ev) => {
    const form = /** @type {HTMLElement} */ (ev.target).closest('[data-ncs-ways]');
    if (form) return void saveWays(/** @type {HTMLFormElement} */ (form), meBox);
    saveForMe(meBox);
  });
  meBox.addEventListener('submit', (ev) => ev.preventDefault());
  /** @type {any} */ (win).pageBack = () => false;
  makeDraggable(win, win.querySelector('.os-window-header'));
  win.addEventListener('mousedown', () => bringToFront(w));
  return win;
}

/** Shows For me or Household (Household only for those who change the household's alerts). */
export async function showView(win, asked) {
  const house = managesAlerts();
  const view = asked === 'house' && house ? 'house' : 'me';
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
  else await drawHousehold(box);
  applyTranslations(box);
  return view;
}

/**
 * Opens the settings (or brings them forward).
 * @param {string} [view] 'me' or 'house'; the default is For me
 */
export async function openNotifSettings(view = '') {
  const win = ensureWindow();
  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]) d.register(DOCK_ID, win, '#i-bell', t('notifc.settings', 'Notification settings'));
    d.restore(DOCK_ID);
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  win.style.display = 'flex';
  bringToFront(win);
  await showView(win, view);
  return win;
}
