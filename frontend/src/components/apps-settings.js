/**
 * App Center → Settings (appui-b): one page with a back button. "For me" first (only the person's
 * own account, on every device), then "Household" (App managers and administrators change it):
 * new versions, where apps come from, where their data lives, registry sign-ins, alerts, upkeep,
 * and for administrators who can open each app. Every value is read from the server; a password
 * is written and never shown again.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { appsDockerNetsHtml, installAppsDockerNets } from './apps-docker-nets.js';

const POLICIES = ['notify', 'auto', 'off'];

/** The words of a default for new versions. */
export function policyWords(p) {
  if (p === 'auto')
    return [
      t('apset.pol_auto', 'Install them by themselves'),
      t('apset.pol_auto_note', 'Each app is backed up first and can go back for 7 days.'),
    ];
  if (p === 'off')
    return [t('apset.pol_off', "Don't look for them"), t('apset.pol_off_note', 'Apps stay on the version they have.')];
  return [t('apset.pol_notify', 'Tell me only'), t('apset.pol_notify_note', 'You choose when an app is updated.')];
}

/** "04:00" for an hour of the day. */
export const hourText = (h) => `${String(h).padStart(2, '0')}:00`;

const row = (name, note, control) =>
  html`<div class="aps-set-line"><span class="aps-set-words"><span class="aps-set-name">${name}</span><span class="aps-set-note">${note}</span></span>${control}</div>`;

function meHtml() {
  const view = (v, words) =>
    html`<button type="button" role="radio" class="aps-seg" data-aps-view="${v}" aria-checked="false" tabindex="-1">${words}</button>`;
  return html`<section class="aps-set-me" aria-labelledby="aps-set-me">
    <div class="aps-set-me-head"><h3 class="aps-set-title" id="aps-set-me">${t('aps.set_me', 'For me')}</h3>
      <span class="aps-set-note">${t('apset.me_note', 'Only your account. Follows you to every device.')}</span></div>
    ${row(
      t('apps.show_details', 'Show Docker details'),
      t('apset.details_note', 'Installed shows every container with its image and ports, and the tools for experts.'),
      html`<input type="checkbox" role="switch" id="aps-set-details" class="aps-switch" aria-label="${t('apps.show_details', 'Show Docker details')}" data-i18n-aria-label="apps.show_details">`
    )}
    ${row(
      t('apset.view', 'Show my apps as'),
      t('apset.view_note', 'On every device you sign in to.'),
      html`<div class="aps-segs" role="radiogroup" id="aps-set-view" aria-label="${t('apset.view', 'Show my apps as')}" data-i18n-aria-label="apset.view">${view('table', t('apv.view_table', 'List'))}${view('cards', t('apv.view_cards', 'Cards'))}</div>`
    )}
  </section>`;
}

function updatesHtml() {
  const hours = [html`<option value="">${t('apset.hour_any', 'Every 24 hours')}</option>`];
  for (let h = 0; h < 24; h++) hours.push(html`<option value="${h}">${hourText(h)}</option>`);
  const choice = (p) => {
    const [name, note] = policyWords(p);
    return html`<label class="aps-set-choice"><input type="radio" name="aps-set-policy" value="${p}"><span><span class="aps-set-name">${name}</span><span class="aps-set-note">${note}</span></span></label>`;
  };
  return html`<section class="aps-set-card" aria-labelledby="aps-set-upd">
    <h4 class="aps-set-card-title" id="aps-set-upd">${t('apset.updates', 'New versions')}</h4>
    <div role="radiogroup" class="aps-set-choices" aria-labelledby="aps-set-upd">${POLICIES.map(choice)}</div>
    <p class="aps-set-note">${t('apset.updates_note', 'An app with its own "Update automatically" does that instead.')}</p>
    <label class="aps-set-line" for="aps-set-hour"><span class="aps-set-words"><span class="aps-set-name">${t('apset.hour', 'Look for new versions at')}</span></span>
      <select id="aps-set-hour" class="aps-set-select">${hours}</select></label>
    <p class="aps-set-note" id="aps-set-wayback"></p>
  </section>`;
}

function placesHtml() {
  return html`<section class="aps-set-card" aria-labelledby="aps-set-src">
      <h4 class="aps-set-card-title" id="aps-set-src">${t('apset.sources', 'Where apps come from')}</h4>
      <p class="aps-set-note">${t('apset.sources_note', 'Kiboto checked every app of its own catalog. It has not checked apps from other sources.')}</p>
      <div id="aps-community-mount"></div>
    </section>
    <section class="aps-set-card" aria-labelledby="aps-set-data">
      <h4 class="aps-set-card-title" id="aps-set-data">${t('apset.data', 'Where app data lives')}</h4>
      <p class="aps-set-path" id="aps-set-folder"></p>
      <p class="aps-set-note">${t('apset.data_note', 'Kiboto chose this folder. Each app keeps its settings and data in a folder of its own there.')}</p>
    </section>`;
}

function registriesHtml() {
  const field = (id, label, type = 'text', auto = 'off') =>
    html`<label class="aps-set-field" for="${id}"><span class="aps-set-note">${label}</span><input id="${id}" type="${type}" autocomplete="${auto}" class="aps-set-input"></label>`;
  return html`<section class="aps-set-card" aria-labelledby="aps-set-reg">
    <h4 class="aps-set-card-title" id="aps-set-reg">${t('apset.regs', 'Registry sign-ins')}</h4>
    <p class="aps-set-note">${t('apset.regs_note', 'For private images and Docker Hub’s download limit. Used when Kiboto looks for and fetches new versions. A saved password is never shown again.')}</p>
    <ul class="aps-set-regs" id="aps-set-regs"></ul>
    <form class="aps-set-reg-form" id="aps-set-reg-form">
      ${field('aps-reg-host', t('apset.reg_host', 'Registry (for example ghcr.io)'))}
      ${field('aps-reg-user', t('apset.reg_user', 'User name'), 'text', 'username')}
      ${field('aps-reg-pass', t('apset.reg_pass', 'Password or access token'), 'password', 'new-password')}
      <button type="submit" class="btn-pill-toggle">${t('apset.reg_save', 'Save sign-in')}</button>
    </form>
  </section>`;
}

function alertsHtml() {
  const kinds = [
    t('apset.al_crash', 'An app crashes, keeps restarting or Docker stops answering'),
    t('apset.al_new', 'New versions of your apps'),
    t('apset.al_held', 'App updates that wait for your password'),
    t('apset.al_db', 'A database that needs an upgrade'),
    t('apset.al_git', 'Apps that follow a Git repository'),
    t('apset.al_guard', 'An app’s data guard'),
  ];
  return html`<section class="aps-set-card aps-set-admin" aria-labelledby="aps-set-al">
    <h4 class="aps-set-card-title" id="aps-set-al">${t('apset.alerts', 'Alerts about apps')}</h4>
    <p class="aps-set-note">${t('apset.alerts_note', 'One switch in Settings › Notifications covers all of these:')}</p>
    <ul class="aps-set-kinds">${kinds.map((k) => html`<li>${k}</li>`)}</ul>
    <button type="button" class="aps-set-link" data-aps-goto="mgmt-pane-notifications"><span class="aps-set-link-title">${t('apset.alerts_go', 'Open Notifications')}</span></button>
  </section>`;
}

function upkeepHtml() {
  return html`<section class="aps-set-card" aria-labelledby="aps-set-keep">
    <h4 class="aps-set-card-title" id="aps-set-keep">${t('apset.upkeep', 'Upkeep')}</h4>
    <div class="aps-set-btns">
      <button type="button" class="btn-pill-toggle" id="btn-cw-restore">${t('apv.restore', 'Restore an app')}</button>
      <button type="button" class="btn-pill-toggle aps-set-experts" id="btn-cw-prune">${t('apset.prune', 'Free up space…')}</button>
      <button type="button" class="btn-pill-toggle aps-set-experts" id="btn-cw-stacks">${t('cw.stacks', 'Compose stacks')}</button>
    </div>
    <p class="aps-set-note aps-set-experts">${t('apset.prune_note', 'Free up space removes images and leftovers no app uses. You choose what goes first.')}</p>
    <div class="aps-set-experts">${appsDockerNetsHtml()}</div>
  </section>`;
}

function adminHtml() {
  const goto = (pane, title, where) =>
    html`<li><button type="button" class="aps-set-link" data-aps-goto="${pane}"><span class="aps-set-link-title">${title}</span><span class="aps-set-note">${where}</span></button></li>`;
  return html`<section class="aps-set-card aps-set-admin aps-set-wide" aria-labelledby="aps-set-acc">
      <h4 class="aps-set-card-title" id="aps-set-acc">${t('apset.access', 'Who can open each app')}</h4>
      <p class="aps-set-note">${t('apset.access_note', 'Change it on an app’s own Settings. Apps not listed are for administrators only, at home.')}</p>
      <div id="aps-set-access" class="aps-set-access"></div>
    </section>
    <section class="aps-set-card" aria-labelledby="aps-set-ask">
      <h4 class="aps-set-card-title" id="aps-set-ask">${t('apset.ask', 'Who may install')}</h4>
      <p class="aps-set-note">${t('apset.ask_note', 'Administrators and app managers install apps. Other adults may ask for one: the request reaches you as a notification, and you approve or decline it here. Kids and guests can’t ask.')}</p>
    </section>
    <section class="aps-set-card aps-set-admin" aria-labelledby="aps-set-else">
      <h4 class="aps-set-card-title" id="aps-set-else">${t('aps.set_elsewhere', 'Elsewhere in Settings')}</h4>
      <ul class="aps-set-links">
        ${goto('mgmt-pane-security', t('ascan.title', 'Known weaknesses in app images'), t('aps.set_in_security', 'Settings › Security'))}
        ${goto('mgmt-pane-network-wireguard', t('pa.title', 'Apps from anywhere'), t('aps.set_in_away', 'Settings › Away from home'))}
      </ul>
    </section>`;
}

/** The page's markup; every value is filled in by renderAppsSettings. */
export function settingsHtml() {
  return html`<div class="aps-settings-body" data-scrollable="true">
    <div class="aps-set-head">
      <button type="button" class="aps-set-back" data-aps-back aria-label="${t('apset.back', 'Back to Installed')}" data-i18n-aria-label="apset.back" title="${t('apset.back', 'Back to Installed')}" data-i18n-title="apset.back"><span aria-hidden="true">‹</span></button>
      <h2 class="aps-set-h">${t('aps.tab_settings', 'Settings')}</h2>
    </div>
    ${meHtml()}
    <div class="aps-set-home" data-aps-manage>
      <div class="aps-set-home-head"><h3 class="aps-set-title" id="aps-set-home">${t('aps.set_home', 'Household')}</h3>
        <span class="aps-set-note">${t('apset.home_note', 'Applies to everyone. Administrators and app managers change these.')}</span></div>
      <div class="aps-set-grid">${updatesHtml()}${placesHtml()}${registriesHtml()}${upkeepHtml()}${alertsHtml()}${adminHtml()}</div>
    </div>
  </div>`;
}

/** The registries signed in to: their address and user, "saved", and Forget. Never a password. */
export function registriesListHtml(regs) {
  if (!regs.length) return html`<li class="aps-set-note">${t('apset.regs_none', 'None yet.')}</li>`;
  return regs.map(
    (r) =>
      html`<li class="aps-set-reg"><span class="aps-set-words"><span class="aps-set-name">${r.registry}</span><span class="aps-set-note">${t('apset.reg_saved', '{user} · password saved', { user: r.username })}</span></span>
        <button type="button" class="btn-pill-toggle is-small" data-aps-forget="${r.registry}">${t('apset.reg_forget', 'Forget')}</button></li>`
  );
}

/** Who can open and who looks after each app, from the server's overview and the apps installed. */
export function accessTableHtml(names, overview) {
  const reach = {
    home: t('apset.at_home', 'At home'),
    private: t('apset.at_private', 'Private network'),
    public: t('apset.at_public', 'Public link'),
  };
  const who = (r) => {
    if (r.who === 'everyone') return t('apset.who_all', 'Everyone');
    if (r.who === 'some') return [...r.people, ...r.groups].join(', ') || t('apset.who_admins', 'Administrators');
    return t('apset.who_admins', 'Administrators');
  };
  const rows = names.map((name) => {
    const r = overview.apps?.[name] ||
      overview.default || {
        mode: 'home',
        who: 'admins',
        people: [],
        groups: [],
        look_after: { people: [], groups: [] },
      };
    const care = [...(r.look_after?.people || []), ...(r.look_after?.groups || [])].join(', ') || '—';
    return html`<tr><th scope="row">${name}</th><td>${who(r)}</td><td>${care}</td><td>${reach[r.mode] || r.mode}</td></tr>`;
  });
  return html`<table class="aps-set-table"><thead><tr><th scope="col">${t('apset.col_app', 'Installed app')}</th><th scope="col">${t('apset.col_open', 'Who can open it')}</th><th scope="col">${t('apset.col_care', 'Who looks after it')}</th><th scope="col">${t('apset.col_reach', 'Reached from')}</th></tr></thead><tbody>${rows}</tbody></table>`;
}

/** The person's own switches as they are now. */
export function showMine(win, { details, view }) {
  const box = /** @type {HTMLInputElement | null} */ (win.querySelector('#aps-set-details'));
  if (box) box.checked = Boolean(details);
  for (const b of win.querySelectorAll('[data-aps-view]')) {
    const on = /** @type {HTMLElement} */ (b).dataset.apsView === view;
    b.setAttribute('aria-checked', String(on));
    b.setAttribute('tabindex', on ? '0' : '-1');
  }
}

/** The household's values, from GET /api/docker/app-center/settings. */
export function showHousehold(win, s) {
  for (const r of /** @type {NodeListOf<HTMLInputElement>} */ (win.querySelectorAll('input[name="aps-set-policy"]')))
    r.checked = r.value === s.default_policy;
  const hour = /** @type {HTMLSelectElement | null} */ (win.querySelector('#aps-set-hour'));
  if (hour) hour.value = s.check_hour == null ? '' : String(s.check_hour);
  const back = win.querySelector('#aps-set-wayback');
  if (back)
    back.textContent = t(
      'apset.wayback',
      'After an update, an app can go back to the version before for {days} days.',
      { days: s.way_back_days }
    );
  const folder = win.querySelector('#aps-set-folder');
  if (folder) folder.textContent = s.data_folder || t('apset.data_unknown', 'Not known yet.');
  const regs = win.querySelector('#aps-set-regs');
  if (regs) regs.innerHTML = String(html`${registriesListHtml(s.registries || [])}`);
}

async function saveHousehold(body) {
  try {
    const s = await api.put('/api/docker/app-center/settings', body);
    showToast(t('apset.saved', 'Saved.'), 'success');
    return s;
  } catch (err) {
    showToast(err instanceof Error ? err.message : String(err), 'error');
    return null;
  }
}

async function onRegistrySave(win, form) {
  const val = (id) => /** @type {HTMLInputElement} */ (form.querySelector(id));
  const pass = val('#aps-reg-pass');
  try {
    const res = await api.put('/api/docker/app-center/registries', {
      registry: val('#aps-reg-host').value.trim(),
      username: val('#aps-reg-user').value.trim(),
      password: pass.value,
    });
    pass.value = ''; // written once, never kept on the page
    const regs = win.querySelector('#aps-set-regs');
    if (regs) regs.innerHTML = String(html`${registriesListHtml(res?.registries || [])}`);
    showToast(t('apset.reg_done', 'The sign-in is saved.'), 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : String(err), 'error');
  }
}

async function onRegistryForget(win, registry) {
  try {
    const res = await api.delete(`/api/docker/app-center/registries/${encodeURIComponent(registry)}`);
    const regs = win.querySelector('#aps-set-regs');
    if (regs) regs.innerHTML = String(html`${registriesListHtml(res?.registries || [])}`);
  } catch (err) {
    showToast(err instanceof Error ? err.message : String(err), 'error');
  }
}

/** Arrow keys move the choice inside List / Cards, as a radio group does. */
function onViewKeys(e, hooks) {
  const keys = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };
  if (!(e.key in keys) || !(e.target instanceof HTMLElement) || !e.target.dataset.apsView) return;
  const all = [...(e.target.parentElement?.querySelectorAll('[data-aps-view]') || [])];
  const next = /** @type {HTMLElement} */ (all[(all.indexOf(e.target) + keys[e.key] + all.length) % all.length]);
  e.preventDefault();
  next.focus();
  hooks.onView(next.dataset.apsView);
}

/**
 * Wires the page once.
 * @param {HTMLElement} win
 * @param {{ onBack: () => unknown, onDetails: (on: boolean) => unknown, onView: (v: string) => unknown,
 *   restore: () => unknown, prune: () => unknown, stacks: () => unknown }} hooks
 */
export function bindAppsSettings(win, hooks) {
  const panel = win && win.querySelector('#aps-settings');
  if (!panel || /** @type {any} */ (panel)._apsBound) return;
  /** @type {any} */ (panel)._apsBound = true;
  installAppsDockerNets(panel);
  panel
    .querySelector('#aps-set-details')
    ?.addEventListener('change', (e) => hooks.onDetails(/** @type {HTMLInputElement} */ (e.target).checked));
  panel.addEventListener('keydown', (e) => onViewKeys(e, hooks));
  panel.addEventListener('change', (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (el.name === 'aps-set-policy') saveHousehold({ default_policy: el.value });
    if (el.id === 'aps-set-hour')
      saveHousehold(el.value === '' ? { every_day: true } : { check_hour: Number(el.value) });
  });
  panel.querySelector('#aps-set-reg-form')?.addEventListener('submit', (e) => {
    e.preventDefault();
    onRegistrySave(win, /** @type {HTMLFormElement} */ (e.target));
  });
  const clicks = {
    '[data-aps-back]': () => hooks.onBack(),
    '[data-aps-view]': (b) => hooks.onView(b.dataset.apsView),
    '[data-aps-forget]': (b) => onRegistryForget(win, b.dataset.apsForget),
    '[data-aps-goto]': (b) => /** @type {any} */ (window).openManagementSection?.(b.dataset.apsGoto),
    '#btn-cw-restore': () => hooks.restore(),
    '#btn-cw-prune': () => hooks.prune(),
    '#btn-cw-stacks': () => hooks.stacks(),
  };
  panel.addEventListener('click', (e) => {
    if (!(e.target instanceof Element)) return;
    for (const [sel, fn] of Object.entries(clicks)) {
      const hit = e.target.closest(sel);
      if (hit) return fn(/** @type {HTMLElement} */ (hit));
    }
  });
}

/**
 * Fills the page: the person's own switches at once, the household's from the server.
 * @param {HTMLElement} win
 * @param {{ details: boolean, view: string, manage: boolean, admin: boolean, names: string[],
 *   reloadCatalog: () => unknown }} ctx
 */
export async function renderAppsSettings(win, ctx) {
  showMine(win, ctx);
  if (!ctx.manage) return;
  const mount = win.querySelector('#aps-community-mount');
  import('./catalog-community.js') // the community catalog's switch, off by default (C11)
    .then((m) => m.renderCommunitySwitch(ctx.reloadCatalog, mount))
    .catch(() => {});
  const reads = [api.get('/api/docker/app-center/settings').then((s) => showHousehold(win, s))];
  if (ctx.admin)
    reads.push(
      api.get('/api/docker/app-center/access').then((o) => {
        const box = win.querySelector('#aps-set-access');
        if (box) box.innerHTML = String(accessTableHtml(ctx.names, o || {}));
      })
    );
  await Promise.all(reads.map((p) => p.catch(() => {}))); // an older server: the page keeps its words
}
