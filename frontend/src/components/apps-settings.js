/**
 * App Center → Settings (appui-b; as its board since appcv-a): one page with a back button, the
 * For me / Household switch and "Find a setting". "For me" first (only the person's own account, on
 * every device), then "Household" (App managers and administrators change it) in four columns:
 * Updates and Clean up · where apps come from and where their data lives · who may install and the
 * network · what the admins are told and an Advanced list (registry sign-ins as one row that opens
 * its form). Every value is read from the server; a setting Kiboto does not have is not drawn as a
 * switch, only as a link to where it lives. A password is written and never shown again.
 * appcv-b: the switches and selects the board draws, each one a setting the code follows (defaults
 * are what Kiboto did before): the person's own app alerts, the days the old version is kept, the
 * cleanup (admins), Kiboto's own catalog, Ask to install, the Apps firewall tick (admins) and the
 * five kinds of news about apps the household hears.
 * appcv-c: who may install (administrators and app managers, or adults too), who a new app opens for,
 * where new apps can be reached from and Kiboto's sign-in in front of new apps; administrators
 * change these four, and apps already installed keep what they have.
 * appcv-d: Add a source…, what can be freed now, the Docker address range, the grace time on power
 * loss and stopping apps while backing up (apps-settings-more.js).
 * appcv-g: where apps installed from now on keep their data, and the shared folders an install
 * offers them (apps-settings-place.js; administrators change both).
 */
import { api } from '../api.js';
import { html, raw } from '../html.js';
import { iconSvg } from './apps-icons.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { formatDateTime, hourLabel } from '../format.js';
import { scrollMotion } from '../utils.js';
import { appsDockerNetsHtml, installAppsDockerNets } from './apps-docker-nets.js';
import {
  bindMore,
  freeableHtml,
  moreCardsHtml,
  moreRowsHtml,
  renderMore,
  showAddedSources,
  showMore,
  sourcesAddHtml,
} from './apps-settings-more.js';
import { bindPlace, offeredHtml, placeNote } from './apps-settings-place.js';

const POLICIES = ['notify', 'auto', 'off'];

/** The words of a default for new versions. */
export function policyWords(p) {
  if (p === 'auto')
    return [
      t('apset.pol_auto', 'Install them by themselves'),
      t('apset.pol_auto_note', 'Each app is backed up first and can go back to the version before.'),
    ];
  if (p === 'off')
    return [t('apset.pol_off', "Don't look for them"), t('apset.pol_off_note', 'Apps stay on the version they have.')];
  return [t('apset.pol_notify', 'Tell me only'), t('apset.pol_notify_note', 'You choose when an app is updated.')];
}

/** "04:00" for an hour of the day ("4 AM" on the 12-hour clock). */
export const hourText = (h) => hourLabel(h);

/** A select styled as the board's dropdown: the native control inside, a chevron drawn beside it. */
const selectWrap = (select) => html`<span class="aps-select">${select}${iconSvg('chevron', 'aps-select-ic')}</span>`;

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
    ${row(
      t('acv.tell_me', 'Tell me about my apps'),
      t('acv.tell_me_note', 'App alerts in your bell and on your phone. Notifications has more choices.'),
      html`<input type="checkbox" role="switch" id="aps-set-tellme" class="aps-switch" aria-label="${t('acv.tell_me', 'Tell me about my apps')}" data-i18n-aria-label="acv.tell_me">`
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
    <h4 class="aps-set-card-title" id="aps-set-upd">${t('mgmt.docker_filter_updates', 'Updates')}</h4>
    <div role="radiogroup" class="aps-set-choices" aria-labelledby="aps-set-upd">${POLICIES.map(choice)}</div>
    <p class="aps-set-note">${t('apset.own_auto_note', 'An app with its own "Update automatically" does that instead.')}</p>
    <label class="aps-set-line" for="aps-set-hour"><span class="aps-set-words"><span class="aps-set-name">${t('apset.hour', 'Look for new versions at')}</span></span>
      ${selectWrap(html`<select id="aps-set-hour" class="aps-set-select">${hours}</select>`)}</label>
    <div class="aps-set-kv"><span class="aps-set-name">${t('acv.backup_first', 'Back up its data first')}</span><span class="aps-set-val">${t('acv.always', 'Always')}</span></div>
    <label class="aps-set-line" for="aps-set-keep"><span class="aps-set-words"><span class="aps-set-name">${t('acv.keep_old', 'Keep the old version')}</span></span>
      ${selectWrap(html`<select id="aps-set-keep" class="aps-set-select" data-aps-pref="keep_days"><option value="1">${t('acv.keep_1', '1 day')}</option><option value="7">${t('acv.keep_7', '7 days')}</option><option value="30">${t('acv.keep_30', '30 days')}</option></select>`)}</label>
  </section>`;
}

function placesHtml() {
  return html`<section class="aps-set-card" aria-labelledby="aps-set-src">
      <h4 class="aps-set-card-title" id="aps-set-src">${t('apset.sources', 'Where apps come from')}</h4>
      <div class="aps-set-line" id="aps-set-catalog-line" hidden><span class="aps-set-words"><span class="aps-set-name" id="aps-set-catalog-l">${t('acv.catalog', 'Kiboto catalog')}</span><span class="aps-set-note" id="aps-set-catalog-n"></span></span>
        <input type="checkbox" role="switch" id="aps-set-catalog" class="aps-switch" aria-labelledby="aps-set-catalog-l"></div>
      <div id="aps-community-mount"></div>
      <p class="aps-set-warnbox">${iconSvg('warn', 'aps-set-warn-ic')}<span>${t('apset.sources_note', 'Kiboto checked every app of its own catalog. It has not checked apps from other sources.')}</span></p>
      ${sourcesAddHtml()}
      <p class="aps-set-note aps-set-when" id="aps-set-src-when" hidden></p>
    </section>
    <section class="aps-set-card" aria-labelledby="aps-set-data">
      <h4 class="aps-set-card-title" id="aps-set-data">${t('apset.data', 'Where app data lives')}</h4>
      <div class="aps-set-place">${iconSvg('M3 6h18v12H3z M7 14h4', 'aps-set-place-ic')}<span class="aps-set-words"><span class="aps-set-name aps-set-path" id="aps-set-folder"></span><span class="aps-set-note" id="aps-set-folder-where"></span></span>
        <button type="button" class="aps-pill aps-set-admin aps-set-place-btn" data-aps-place-change aria-expanded="false" aria-controls="aps-set-place-pick">${t('apsplace.change', 'Change…')}</button></div>
      <div class="aps-set-pick" id="aps-set-place-pick" hidden></div>
      <p class="aps-set-note">${t('apsplace.note', 'For apps installed from now on. Apps already here stay where they are.')}</p>
      <p class="aps-set-note" id="aps-set-place-away" hidden>${t('apsplace.away', 'The pool picked is not here now: new apps go to Kiboto’s own place until it is back.')}</p>
      <p class="aps-set-note aps-set-offered" id="aps-set-offered"></p>
      <button type="button" class="aps-set-go aps-set-admin" data-aps-offered aria-expanded="false" aria-controls="aps-set-offer-edit">${t('apsplace.offer_change', 'Change what is offered')}${iconSvg('chevron', 'aps-set-go-ic')}</button>
      <div class="aps-set-pick" id="aps-set-offer-edit" hidden></div>
    </section>`;
}

/** The data place in words: its own name (the folder's last part), and the whole place as the line
 *  under it for whoever needs it. */
export function placeWords(folder) {
  const path = String(folder || '').replace(/\/+$/, '');
  if (!path) return { name: t('apset.data_unknown', 'Not known yet.'), where: '' };
  const parts = path.split('/').filter(Boolean);
  const name = parts[parts.length - 1] || path;
  return {
    name,
    where: parts.length > 1 ? t('acv.data_in', 'In {path}', { path: `/${parts.slice(0, -1).join('/')}` }) : '',
  };
}

function registriesHtml() {
  const field = (id, label, type = 'text', auto = 'off') =>
    html`<label class="aps-set-field" for="${id}"><span class="aps-set-note">${label}</span><input id="${id}" type="${type}" autocomplete="${auto}" class="aps-set-input"></label>`;
  return html`<section class="aps-set-card aps-set-regs-card" id="aps-set-regs-card" aria-labelledby="aps-set-reg" hidden>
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

/** The household's news about apps, one switch each (app_center_prefs.ALERTS); all on until changed. */
export const ALERT_KINDS = () => [
  ['crash', t('acv.al_crash', 'An app crashes or keeps restarting')],
  ['updates', t('apset.al_new', 'New versions of your apps')],
  ['password', t('apset.al_held', 'App updates that wait for your password')],
  ['guard', t('acv.al_guard', 'An app’s folders could not be put back after an update')],
  ['git', t('apset.al_git', 'Apps that follow a Git repository')],
];

function alertsHtml() {
  const line = ([kind, words]) =>
    html`<div class="aps-set-line"><span class="aps-set-words"><span class="aps-set-name" id="aps-set-al-${kind}">${words}</span></span>
      <input type="checkbox" role="switch" class="aps-switch" data-aps-alert="${kind}" aria-labelledby="aps-set-al-${kind}" checked></div>`;
  return html`<section class="aps-set-card aps-set-admin" aria-labelledby="aps-set-al">
    <h4 class="aps-set-card-title" id="aps-set-al">${t('acv.tell_admins', 'Tell the admins when')}</h4>
    <div class="aps-set-alerts">${ALERT_KINDS().map(line)}</div>
    <p class="aps-set-note">${t('acv.alerts_arrive', 'How they arrive (bell, email, phone):')}</p>
    <button type="button" class="aps-set-go" data-aps-goto="mgmt-pane-notifications">${t('acv.notifications_go', 'Notifications')}${iconSvg('chevron', 'aps-set-go-ic')}</button>
  </section>`;
}

/** Clean up (administrators, appcv-b): tidying up on removal, the schedule for unused images (only
 *  while the apps' drive is awake), and Free up space… now. */
function upkeepHtml() {
  const every = (v, words) => html`<option value="${v}">${words}</option>`;
  return html`<section class="aps-set-card aps-set-admin" aria-labelledby="aps-set-clean">
    <h4 class="aps-set-card-title" id="aps-set-clean">${t('acv.clean_up', 'Clean up')}</h4>
    ${row(
      t('acv.tidy', 'Tidy up when removing an app'),
      t('acv.tidy_note', 'Its downloaded app files go too.'),
      html`<input type="checkbox" role="switch" id="aps-set-tidy" class="aps-switch" data-aps-pref="tidy_on_remove" aria-label="${t('acv.tidy', 'Tidy up when removing an app')}" data-i18n-aria-label="acv.tidy">`
    )}
    <label class="aps-set-line" for="aps-set-cleanup"><span class="aps-set-words"><span class="aps-set-name">${t('acv.unused', 'Unused images')}</span></span>
      ${selectWrap(html`<select id="aps-set-cleanup" class="aps-set-select" data-aps-pref="image_cleanup">${every('off', t('acv.clean_off', 'When I ask'))}${every('daily', t('acv.clean_daily', 'Every day, 04:00'))}${every('weekly', t('acv.clean_weekly', 'Sundays, 04:00'))}</select>`)}</label>
    <p class="aps-set-note aps-set-moon">${iconSvg('M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z', 'aps-set-moon-ic')}<span>${t('acv.clean_awake', 'Only while the Apps disk is already awake.')}</span></p>
    <p class="aps-set-note">${t('apset.prune_note', 'Free up space removes images and leftovers no app uses. You choose what goes first.')}</p>
    <div class="aps-set-btns aps-set-free-row">${freeableHtml()}<button type="button" class="aps-pill" id="btn-cw-prune">${t('apset.prune', 'Free up space…')}</button></div>
  </section>`;
}

const opt = (v, words) => html`<option value="${v}">${words}</option>`;

/** A select of the household's choices about access (appcv-c): administrators change it, others see it. */
const accessSelect = (id, field, label, options) =>
  html`<label class="aps-set-line aps-set-stack" for="${id}"><span class="aps-set-words"><span class="aps-set-name">${label}</span></span>
      ${selectWrap(html`<select id="${id}" class="aps-set-select" data-aps-pref="${field}" data-aps-admin-only>${options}</select>`)}</label>`;

/** Who may install (administrators and app managers, or adults too), whether others may ask, who a
 *  new app opens for, and the table of who can open each app, opened from its link (administrators). */
function whoHtml() {
  return html`<section class="aps-set-card" aria-labelledby="aps-set-ask">
      <h4 class="aps-set-card-title" id="aps-set-ask">${t('apset.ask', 'Who may install')}</h4>
      ${accessSelect(
        'aps-set-install',
        'install_by',
        t('acv.install_apps', 'Install apps'),
        html`${opt('admins', t('acv.install_who', 'Administrators and app managers'))}${opt('adults', t('fmcfg.who_adults', 'Adults'))}`
      )}
      ${row(
        t('acv.may_ask', 'Others may ask for an app'),
        t('acv.may_ask_note', 'Adults who don’t install apps. Requests reach you as a notification.'),
        html`<input type="checkbox" role="switch" id="aps-set-may-ask" class="aps-switch" data-aps-pref="others_may_ask" aria-label="${t('acv.may_ask', 'Others may ask for an app')}" data-i18n-aria-label="acv.may_ask" checked>`
      )}
      ${accessSelect(
        'aps-set-new-open',
        'new_open',
        t('acv.new_open', 'A new app opens for'),
        html`${opt('admins', t('appaccess.who_admins', 'Only administrators'))}${opt('everyone', t('apset.who_all', 'Everyone'))}`
      )}
      <p class="aps-set-note">${t('acv.new_note', 'For apps installed from now on. Apps already here keep theirs; change one on its own Settings.')}</p>
      <button type="button" class="aps-set-go aps-set-admin" data-aps-access aria-expanded="false" aria-controls="aps-set-access-card">${t('acv.see_access', 'See who can open each app')}${iconSvg('chevron', 'aps-set-go-ic')}</button>
    </section>`;
}

/** The network: where new apps can be reached from, the firewall's Apps tick, Kiboto's sign-in in
 *  front of new apps, and where public links live (Settings › Away from home). */
function networkHtml() {
  return html`<section class="aps-set-card aps-set-admin" aria-labelledby="aps-set-net">
      <h4 class="aps-set-card-title" id="aps-set-net">${t('acv.network', 'Network')}</h4>
      ${accessSelect(
        'aps-set-new-reach',
        'new_reach',
        t('acv.new_reach', 'New apps can be reached from'),
        html`${opt('home', t('appaccess.home', 'Home only'))}${opt('private', t('appaccess.private', 'Your private network'))}`
      )}
      <div class="aps-set-line" id="aps-set-outside-line" hidden><span class="aps-set-words"><span class="aps-set-name" id="aps-set-outside-l">${t('acv.outside', 'Outside may reach app ports')}</span><span class="aps-set-note">${t('acv.outside_note', 'Opens their ports in the firewall.')}</span></span>
        <input type="checkbox" role="switch" id="aps-set-outside" class="aps-switch" aria-labelledby="aps-set-outside-l"></div>
      ${row(
        t('acv.sign_in_front', 'Kiboto sign-in in front'),
        t('acv.sign_in_front_note', 'For new apps. Safer, but some phone apps and links stop working.'),
        html`<input type="checkbox" role="switch" id="aps-set-sign-in" class="aps-switch" data-aps-pref="new_sign_in" data-aps-admin-only aria-label="${t('acv.sign_in_front', 'Kiboto sign-in in front')}" data-i18n-aria-label="acv.sign_in_front" checked>`
      )}
      <p class="aps-set-note" id="aps-set-sign-in-fw" hidden>${t('appaccess.why.no_firewall', "This needs Kiboto's firewall turned on, under Security.")}</p>
      <button type="button" class="aps-set-go" data-aps-goto="mgmt-pane-network-wireguard">${t('acv.away_go', 'Public links: Away from home')}${iconSvg('chevron', 'aps-set-go-ic')}</button>
    </section>`;
}

/** Advanced: one row each, opening where it lives. */
function advancedHtml() {
  return html`<section class="aps-set-card" aria-labelledby="aps-set-adv">
      <h4 class="aps-set-card-title" id="aps-set-adv">${t('acv.advanced', 'Advanced')}</h4>
      <ul class="aps-set-advs">
        <li><button type="button" class="aps-set-adv" data-aps-regs aria-expanded="false" aria-controls="aps-set-regs-card"><span class="aps-set-adv-t">${t('apset.regs', 'Registry sign-ins')}</span><span class="aps-set-adv-v" id="aps-set-regs-n"></span>${iconSvg('chevron', 'aps-set-go-ic')}</button></li>
        ${moreRowsHtml('range')}
        <li><button type="button" class="aps-set-adv" id="btn-cw-restore"><span class="aps-set-adv-t">${t('apv.restore', 'Restore an app')}</span>${iconSvg('chevron', 'aps-set-go-ic')}</button></li>
        <li><button type="button" class="aps-set-adv" data-aps-order><span class="aps-set-adv-t">${t('acv.start_order', 'Start order of apps and machines')}</span>${iconSvg('chevron', 'aps-set-go-ic')}</button></li>
        <li class="aps-set-experts"><button type="button" class="aps-set-adv" id="btn-cw-stacks"><span class="aps-set-adv-t">${t('cw.stacks', 'Compose stacks')}</span>${iconSvg('chevron', 'aps-set-go-ic')}</button></li>
        <li class="aps-set-admin"><button type="button" class="aps-set-adv" data-aps-goto="mgmt-pane-security"><span class="aps-set-adv-t">${t('ascan.title', 'Known weaknesses in app images')}</span><span class="aps-set-adv-v">${t('aps.set_in_security', 'Settings › Security')}</span>${iconSvg('chevron', 'aps-set-go-ic')}</button></li>
        ${moreRowsHtml('rest')}
      </ul>
      <div class="aps-set-experts">${raw(appsDockerNetsHtml())}</div>
    </section>`;
}

function accessHtml() {
  return html`<section class="aps-set-card aps-set-admin aps-set-wide" id="aps-set-access-card" aria-labelledby="aps-set-acc" hidden>
      <h4 class="aps-set-card-title" id="aps-set-acc">${t('apset.access', 'Who can open each app')}</h4>
      <p class="aps-set-note">${t('apset.access_note', 'Change it on an app’s own Settings. Apps not listed are for administrators only, at home.')}</p>
      <div id="aps-set-access" class="aps-set-access"></div>
    </section>`;
}

/** The page's markup; every value is filled in by renderAppsSettings. */
export function settingsHtml() {
  const part = (id, words) =>
    html`<button type="button" class="aps-seg" data-aps-part="${id}" aria-pressed="${String(id === 'home')}">${words}</button>`;
  return html`<div class="aps-settings-body" data-scrollable="true">
    <div class="aps-set-head">
      <button type="button" class="aps-set-back" data-aps-back aria-label="${t('apset.back', 'Back to Installed')}" data-i18n-aria-label="apset.back" title="${t('apset.back', 'Back to Installed')}" data-i18n-title="apset.back">${iconSvg('back', 'aps-ic')}</button>
      <h2 class="aps-set-h">${t('aps.tab_settings', 'Settings')}</h2>
      <div class="aps-segs aps-set-parts" data-aps-manage role="group" aria-label="${t('aps.tab_settings', 'Settings')}" data-i18n-aria-label="aps.tab_settings">${part('me', t('aps.set_me', 'For me'))}${part('home', t('aps.set_home', 'Household'))}</div>
      <label class="aps-set-find">${iconSvg('search', 'aps-search-ic')}<input type="search" id="aps-set-find" class="aps-set-input" autocomplete="off" placeholder="${t('acv.find_setting', 'Find a setting')}" aria-label="${t('acv.find_setting', 'Find a setting')}" data-i18n-aria-label="acv.find_setting"></label>
    </div>
    ${meHtml()}
    <div class="aps-set-home" data-aps-manage>
      <div class="aps-set-home-head"><h3 class="aps-set-title" id="aps-set-home">${t('aps.set_home', 'Household')}</h3>
        <span class="aps-set-note">${t('apset.home_note', 'Applies to everyone. Administrators and app managers change these.')}</span></div>
      <div class="aps-set-grid">
        <div class="aps-set-col">${updatesHtml()}${upkeepHtml()}</div>
        <div class="aps-set-col">${placesHtml()}</div>
        <div class="aps-set-col">${whoHtml()}${networkHtml()}</div>
        <div class="aps-set-col">${alertsHtml()}${advancedHtml()}${registriesHtml()}${moreCardsHtml()}</div>
        ${accessHtml()}
      </div>
      <p class="aps-set-none" id="aps-set-none" hidden>${t('acv.find_none', 'No setting matches.')}</p>
    </div>
  </div>`;
}

/** Words without their spaces and hyphens, so "backup" finds "Back up" and "sign in" finds "sign-in". */
const squash = (s) =>
  String(s || '')
    .toLowerCase()
    .replace(/[\s\u2010-\u2014-]+/g, '');

/** Everything a card says: its text, and the names and values of its controls that are not text
 *  (a switch's label for screen readers, a field's value), setcv-f. */
export function cardWords(card) {
  const more = [...card.querySelectorAll('[aria-label], [title], input:not([type="password"])')].map(
    (el) =>
      `${el.getAttribute('aria-label') || ''} ${el.getAttribute('title') || ''} ${
        el instanceof HTMLInputElement && el.type !== 'checkbox' && el.type !== 'radio' ? el.value : ''
      }`
  );
  return squash(`${card.textContent || ''} ${more.join(' ')}`);
}

/** Find a setting: the cards whose words hold the search stay, the rest step aside. */
export function findSetting(win, query) {
  const q = squash(query);
  let shown = 0;
  for (const card of win.querySelectorAll(
    '#aps-settings .aps-set-grid .aps-set-card:not([id="aps-set-regs-card"]):not([id="aps-set-access-card"]):not([data-aps-sub])'
  )) {
    const hit = !q || cardWords(card).includes(q);
    card.classList.toggle('aps-set-miss', !hit);
    if (hit) shown += 1;
  }
  const none = /** @type {HTMLElement | null} */ (win.querySelector('#aps-set-none'));
  if (none) none.hidden = shown > 0;
  return shown;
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

const reachWords = () => ({
  home: t('apset.at_home', 'At home'),
  private: t('apset.at_private', 'Private network'),
  public: t('apset.at_public', 'Public link'),
});

/** Who may open an app ("Everyone", "Administrators", the people and groups picked). */
function whoWords(r) {
  if (r.who === 'everyone') return t('apset.who_all', 'Everyone');
  if (r.who === 'some')
    return [...(r.people || []), ...(r.groups || [])].join(', ') || t('apset.who_admins', 'Administrators');
  return t('apset.who_admins', 'Administrators');
}

/** An app's access in a few words for its panel: who, and from where ("Everyone · At home"). */
export function accessWords(r) {
  return `${whoWords(r)} · ${reachWords()[r.mode] || r.mode}`;
}

/** Who can open and who looks after each app, from the server's overview and the apps installed. */
export function accessTableHtml(names, overview) {
  const reach = reachWords();
  const who = whoWords;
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

/** The person's own row "Apps" of the Notification Center (notif_prefs: bell and phone unless changed). */
export function myAppAlerts(user = /** @type {any} */ (globalThis).kibotoUser) {
  const prefs = (user && (user.preferences || user.user?.preferences)) || {};
  const row = prefs.notif?.apps?.apps;
  return row && typeof row === 'object' ? row : { bell: true, phone: true, email: false };
}

/** Whether "Tell me about my apps" is on: the row sends somewhere. */
export const tellsMe = (row) => Boolean(row.bell || row.phone || row.email);

/** The person's own switches as they are now. */
export function showMine(win, { details, view }) {
  const box = /** @type {HTMLInputElement | null} */ (win.querySelector('#aps-set-details'));
  if (box) box.checked = Boolean(details);
  const tell = /** @type {HTMLInputElement | null} */ (win.querySelector('#aps-set-tellme'));
  if (tell) tell.checked = tellsMe(myAppAlerts());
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
  const val = (sel, v) => {
    const el = /** @type {HTMLInputElement | null} */ (win.querySelector(sel));
    if (el && v !== undefined)
      el.type === 'checkbox' ? (el.checked = Boolean(v)) : (el.value = el.dataset.apsWas = String(v));
  };
  val('#aps-set-keep', s.keep_days ?? s.way_back_days);
  val('#aps-set-tidy', s.tidy_on_remove);
  val('#aps-set-cleanup', s.image_cleanup);
  val('#aps-set-may-ask', s.others_may_ask);
  val('#aps-set-install', s.install_by);
  val('#aps-set-new-open', s.new_open);
  val('#aps-set-new-reach', s.new_reach);
  val('#aps-set-sign-in', s.new_sign_in);
  for (const [kind] of ALERT_KINDS())
    val(`[data-aps-alert="${kind}"]`, s.alerts ? s.alerts[kind] !== false : undefined);
  showPlace(win, s);
  showRegistries(win, s.registries || []);
  showMore(win, s);
}

/** Where new apps keep their data (the pool's name, its free space and folder) and what an install
 *  offers them (appcv-g); an older server sends only Kiboto's own place. */
export function showPlace(win, s) {
  const path = s.new_data_folder || s.data_folder;
  const place = placeWords(path);
  const folder = win.querySelector('#aps-set-folder');
  if (folder) {
    folder.textContent = s.new_data_name || place.name;
    folder.setAttribute('title', path || '');
  }
  const where = win.querySelector('#aps-set-folder-where');
  if (where) where.textContent = placeNote(s, place.where);
  const away = /** @type {HTMLElement | null} */ (win.querySelector('#aps-set-place-away'));
  if (away) away.hidden = !s.new_data_away;
  const offered = win.querySelector('#aps-set-offered');
  if (offered && Array.isArray(s.offered)) offered.innerHTML = String(offeredHtml(s.offered));
  const edit = win.querySelector('[data-aps-offered]');
  if (edit) /** @type {any} */ (edit)._offered = s.offered || [];
}

/** The list of sign-ins, and their count on Advanced's row. */
function showRegistries(win, regs) {
  const list = win.querySelector('#aps-set-regs');
  if (list) list.innerHTML = String(html`${registriesListHtml(regs)}`);
  const n = win.querySelector('#aps-set-regs-n');
  if (n) n.textContent = regs.length ? String(regs.length) : '';
}

/** Opens or closes a card a row or link shows (registry sign-ins, who can open each app). */
function toggleCard(win, btn, id) {
  const card = /** @type {HTMLElement | null} */ (win.querySelector(`#${id}`));
  if (!card) return;
  card.hidden = !card.hidden;
  btn.setAttribute('aria-expanded', String(!card.hidden));
  if (!card.hidden) card.scrollIntoView?.({ block: 'nearest' });
}

/** For me / Household: the part shown at the top, and the switch marked. */
function showPart(win, part) {
  for (const b of win.querySelectorAll('[data-aps-part]'))
    b.setAttribute('aria-pressed', String(/** @type {HTMLElement} */ (b).dataset.apsPart === part));
  const target = win.querySelector(part === 'home' ? '#aps-settings .aps-set-home' : '#aps-settings .aps-set-me');
  target?.scrollIntoView?.({ block: 'start', behavior: scrollMotion() });
}

/** "Tell me about my apps": the person's "Apps" row in the Notification Center, all off or on as
 *  Kiboto starts it (bell and phone; their e-mail tick kept). */
async function saveTellMe(input) {
  const was = myAppAlerts();
  const next = input.checked
    ? { bell: true, phone: true, email: Boolean(was.email) }
    : { bell: false, phone: false, email: false };
  try {
    const m = await import('./notif-center/center.js');
    await m.saveChoices({ apps: { ...m.myChoices().apps, apps: next } });
    showToast(t('apset.saved', 'Saved.'), 'success');
  } catch (err) {
    input.checked = !input.checked;
    showToast(err instanceof Error ? err.message : String(err), 'error');
  }
}

/** A household switch or select of app_center_prefs, saved at once; put back when refused. */
async function savePref(el) {
  const input = /** @type {HTMLInputElement} */ (el);
  const field = input.dataset.apsPref || '';
  const num = field === 'keep_days' || field === 'power_grace';
  const value = input.type === 'checkbox' ? input.checked : num ? Number(input.value) : input.value;
  const saved = await saveHousehold({ [field]: value });
  if (input.type === 'checkbox') {
    if (!saved) input.checked = !input.checked;
  } else if (!saved && input.dataset.apsWas !== undefined) input.value = input.dataset.apsWas;
  else input.dataset.apsWas = input.value;
}

async function saveAlert(el) {
  const input = /** @type {HTMLInputElement} */ (el);
  if (!(await saveHousehold({ alerts: { [input.dataset.apsAlert || '']: input.checked } })))
    input.checked = !input.checked;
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
    showRegistries(win, res?.registries || []);
    showToast(t('apset.reg_done', 'The sign-in is saved.'), 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : String(err), 'error');
  }
}

async function onRegistryForget(win, registry) {
  try {
    const res = await api.delete(`/api/docker/app-center/registries/${encodeURIComponent(registry)}`);
    showRegistries(win, res?.registries || []);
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
 *   restore: () => unknown, prune: () => unknown, stacks: () => unknown, reloadCatalog?: () => unknown }} hooks
 */
export function bindAppsSettings(win, hooks) {
  const panel = win && win.querySelector('#aps-settings');
  if (!panel || /** @type {any} */ (panel)._apsBound) return;
  /** @type {any} */ (panel)._apsBound = true;
  installAppsDockerNets(panel);
  bindMore(win, /** @type {HTMLElement} */ (panel), hooks);
  bindPlace(win, /** @type {HTMLElement} */ (panel), (s) => s && showPlace(win, s));
  panel
    .querySelector('#aps-set-details')
    ?.addEventListener('change', (e) => hooks.onDetails(/** @type {HTMLInputElement} */ (e.target).checked));
  panel.addEventListener('keydown', (e) => onViewKeys(e, hooks));
  panel.addEventListener('change', (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (el.name === 'aps-set-policy') saveHousehold({ default_policy: el.value });
    if (el.id === 'aps-set-hour')
      saveHousehold(el.value === '' ? { every_day: true } : { check_hour: Number(el.value) });
    if (el.dataset?.apsPref) savePref(el);
    if (el.dataset?.apsAlert) saveAlert(el);
    if (el.id === 'aps-set-tellme') saveTellMe(el);
    if (el.id === 'aps-set-catalog') saveCatalog(el, hooks);
    if (el.id === 'aps-set-outside') saveOutside(el);
  });
  const find = /** @type {HTMLInputElement | null} */ (panel.querySelector('#aps-set-find'));
  find?.addEventListener('input', () => findSetting(win, find.value));
  panel.querySelector('#aps-set-reg-form')?.addEventListener('submit', (e) => {
    e.preventDefault();
    onRegistrySave(win, /** @type {HTMLFormElement} */ (e.target));
  });
  const clicks = {
    '[data-aps-back]': () => hooks.onBack(),
    '[data-aps-view]': (b) => hooks.onView(b.dataset.apsView),
    '[data-aps-forget]': (b) => onRegistryForget(win, b.dataset.apsForget),
    '[data-aps-goto]': (b) => /** @type {any} */ (window).openManagementSection?.(b.dataset.apsGoto),
    '[data-aps-regs]': (b) => toggleCard(win, b, 'aps-set-regs-card'),
    '[data-aps-access]': (b) => toggleCard(win, b, 'aps-set-access-card'),
    '[data-aps-part]': (b) => showPart(win, b.dataset.apsPart),
    '[data-aps-order]': () => import('./start-order.js').then((m) => m.openStartOrder()),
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

/** Kiboto's own catalog as a switch with its count, and when the community apps were last fetched. */
export function showSources(win, sources) {
  const own = sources.find((x) => x.id === 'builtin');
  const line = /** @type {HTMLElement | null} */ (win.querySelector('#aps-set-catalog-line'));
  if (line && own) {
    line.hidden = false;
    /** @type {HTMLInputElement} */ (win.querySelector('#aps-set-catalog')).checked = own.enabled !== false;
    const n = win.querySelector('#aps-set-catalog-n');
    if (n) n.textContent = t('acv.catalog_note', 'Apps checked by Kiboto: {count}', { count: own.item_count || 0 });
  }
  const other = sources.find((x) => x.id !== 'builtin' && x.enabled && x.last_synced);
  const when = /** @type {HTMLElement | null} */ (win.querySelector('#aps-set-src-when'));
  if (when) {
    when.hidden = !other;
    when.textContent = other ? t('acv.src_updated', 'Updated {when}', { when: formatDateTime(other.last_synced) }) : '';
  }
}

async function saveCatalog(input, hooks) {
  try {
    await api.post('/api/docker/catalog/sources/builtin/toggle', { enabled: input.checked });
    showToast(t('apset.saved', 'Saved.'), 'success');
    hooks.reloadCatalog?.();
  } catch (err) {
    input.checked = !input.checked;
    showToast(err instanceof Error ? err.message : String(err), 'error');
  }
}

/** "Outside may reach app ports": the Apps tick of the firewall (Settings › Security), shown where
 *  Kiboto runs the firewall; while it is off every port is open, so the switch waits for it. */
export function showOutside(win, fw) {
  const line = /** @type {HTMLElement | null} */ (win.querySelector('#aps-set-outside-line'));
  const input = /** @type {HTMLInputElement | null} */ (win.querySelector('#aps-set-outside'));
  if (!line || !input) return;
  line.hidden = !fw?.possible;
  input.checked = fw?.outside?.apps === true;
  input.disabled = !fw?.enabled;
  input.title = fw?.enabled ? '' : t('acv.fw_off', 'Turn on the firewall in Settings › Security first.');
  /** @type {any} */ (input)._fw = fw;
  const needs = /** @type {HTMLElement | null} */ (win.querySelector('#aps-set-sign-in-fw'));
  if (needs) needs.hidden = Boolean(fw?.enabled && fw?.possible);
}

/** The household's choices about access are an administrator's: others see them, unchangeable. */
export function lockAccess(win, admin) {
  for (const el of /** @type {NodeListOf<HTMLInputElement>} */ (win.querySelectorAll('[data-aps-admin-only]'))) {
    el.disabled = !admin;
    el.title = admin ? '' : t('actv.admins_only', 'Only administrators can change this.');
  }
}

async function saveOutside(input) {
  const fw = input._fw || {};
  try {
    const next = await api.put('/api/security/firewall', {
      enabled: Boolean(fw.enabled),
      outside: { apps: input.checked },
    });
    input._fw = next;
    showToast(t('apset.saved', 'Saved.'), 'success');
  } catch (err) {
    input.checked = !input.checked;
    showToast(err instanceof Error ? err.message : String(err), 'error');
  }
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
  lockAccess(win, ctx.admin);
  const mount = win.querySelector('#aps-community-mount');
  import('./catalog-community.js') // the community catalog's and Kiboto picks' switches, off by default (C11, mkt-p)
    .then((m) =>
      Promise.all([m.renderCommunitySwitch(ctx.reloadCatalog, mount), m.renderPicksSwitch(ctx.reloadCatalog, mount)])
    )
    .catch(() => {});
  const reads = [
    api.get('/api/docker/app-center/settings').then((s) => showHousehold(win, s)),
    api.get('/api/docker/catalog/sources').then((list) => {
      showSources(win, Array.isArray(list) ? list : []);
      if (ctx.admin) showAddedSources(win, Array.isArray(list) ? list : []);
    }),
    ...renderMore(win),
  ];
  if (ctx.admin) reads.push(api.get('/api/security/firewall').then((fw) => showOutside(win, fw)));
  if (ctx.admin)
    reads.push(
      api.get('/api/docker/app-center/access').then((o) => {
        const box = win.querySelector('#aps-set-access');
        if (box) box.innerHTML = String(accessTableHtml(ctx.names, o || {}));
      })
    );
  await Promise.all(reads.map((p) => p.catch(() => {}))); // an older server: the page keeps its words
}
