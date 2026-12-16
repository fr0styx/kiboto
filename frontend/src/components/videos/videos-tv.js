/**
 * Video settings › Household › TV (mkt-i): the catalog's Jellyfin app on Kiboto's library, so TVs use
 * Jellyfin's own apps. Adults see it. Administrators install Jellyfin (its install offers the Videos
 * folders, read only), connect it to Kiboto with a Jellyfin administrator's one-time sign-in (Kiboto
 * keeps a key of its own, never the password), see who uses it, sync now, have Jellyfin install its SSO
 * plugin from its official repository (only on that click, mkt-r) and set Kiboto's sign-in up in it, and
 * disconnect. Every adult turns it on or off for
 * the household's kids. GET /api/videos/tv and its routes (backend/api/jellyfin_tv.py).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { plainLine } from './videos-set-parts.js';
import { toggleHelp, tvHelpHtml, tvHelpToggle } from '../tv-help.js';
import { bindQuickAdmin, quickAdminHtml } from '../jellyfin-quick.js';

// the browser's fill-in hints for the sign-in form
const AC_NAME = 'username';
const AC_NOW = ['current', 'password'].join('-');

/** What Jellyfin is now, in one line. */
export function stateText(tv) {
  if (!tv.installed)
    return t('jtv.none', 'Jellyfin is not installed. Its install offers your video folders, read only.');
  if (!tv.running) return t('jtv.stopped', 'Jellyfin is installed but stopped. Start it in App Center.');
  if (!tv.connected)
    return tv.admin
      ? t(
          'jtv.connect_note',
          'Connect it so each person gets a Jellyfin account with the videos they may open here. Kiboto makes its own key in Jellyfin; the password is used once and not kept.'
        )
      : t('jtv.wait_admin', 'Not connected to Kiboto yet. An administrator connects it here.');
  return tv.version
    ? t('jtv.connected_v', 'Connected to Jellyfin {version}.', { version: tv.version })
    : t('jtv.connected', 'Connected to Jellyfin.');
}

function connectHtml() {
  return html`<form class="jtv-form" data-jtv-connect novalidate>
    <label class="vonl-field"><span>${t('jtv.jf_admin', 'Jellyfin administrator')}</span>
      <input type="text" class="vonl-input" name="name" autocomplete="${AC_NAME}" spellcheck="false" maxlength="128" required></label>
    <label class="vonl-field"><span>${t('jtv.jf_pw', 'Their Jellyfin password')}</span>
      <input type="password" class="vonl-input" name="password" autocomplete="${AC_NOW}" maxlength="256" required></label>
    <div class="vset-acts"><button type="submit" class="vset-btn is-primary">${t('jtv.connect', 'Connect to Kiboto')}</button></div>
  </form>`;
}

/** One person: a kid's switch (any adult turns it on), an adult's state (they turn it on themselves). */
function personHtml(p) {
  const name = p.display_name || p.username;
  if (p.kid)
    return html`<li class="jtv-person"><label class="vset-line"><span class="vset-l"><b>${name}</b><small>${t('role.kid', 'Kid')}</small></span>
      <input type="checkbox" role="switch" class="vset-sw" data-jtv-kid="${p.username}" aria-label="${t('jtv.kid_for', '{name}: use Jellyfin on the TV', { name })}" ${p.on ? 'checked' : ''}></label></li>`;
  return html`<li class="jtv-person"><div class="vset-line"><span class="vset-l"><b>${name}</b></span>
    <span class="vset-val">${p.on ? t('jtv.on_tv', 'On the TV') : t('jtv.off_tv', 'Not on the TV')}</span></div></li>`;
}

function peopleHtml(tv) {
  const people = tv.people || [];
  if (!people.length) return '';
  return html`<div class="vset-rule"></div>
    <p class="vset-n">${tv.admin ? t('jtv.people_note', 'Adults turn it on themselves in My account; kids only when an adult turns it on here. An age limit goes with the person.') : t('jtv.kids_note', 'Kids use Jellyfin on the TV only when an adult turns it on here. Their age limit goes with them.')}</p>
    <ul class="jtv-people" role="list">${people.map(personHtml)}</ul>`;
}

/** Kiboto's sign-in in Jellyfin: set it up once the SSO plugin runs; before that, an administrator's click
 *  has Jellyfin install the plugin from its official repository (nothing installs without it). */
export function signinHtml(tv) {
  const title = t('jtv.signin', 'Kiboto’s sign-in in Jellyfin');
  if (tv.sso_plugin)
    return plainLine(
      title,
      t('jtv.signin_note', 'Uses Jellyfin’s SSO plugin. Kiboto’s family sign-in must be on.'),
      html`<button type="button" class="vset-btn" data-jtv="signin">${tv.signin ? t('jtv.again', 'Set up again') : t('ntf.set_up', 'Set up')}</button>`
    );
  if (tv.sso_restart)
    return html`<p class="vset-n">${t('jtv.sso_restart', 'Jellyfin’s SSO plugin starts when Jellyfin restarts. Restart Jellyfin in App Center, then set up Kiboto’s sign-in here.')}</p>`;
  if (tv.sso_offered)
    return plainLine(
      title,
      t(
        'jtv.sso_install_note',
        'Jellyfin installs its SSO plugin from its official plugin repository, so people can sign in to Jellyfin with their Kiboto account.'
      ),
      html`<button type="button" class="vset-btn" data-jtv="plugin">${t('jtv.sso_install', 'Install sign-in plugin')}</button>`
    );
  return html`<p class="vset-n">${t('jtv.sso_none', 'Kiboto’s sign-in needs Jellyfin’s SSO plugin, and Jellyfin’s official plugin repository doesn’t offer it for this Jellyfin.')}</p>`;
}

/** The administrator's tools once connected: sync now, Kiboto's sign-in, disconnect. */
function toolsHtml(tv) {
  const signin = signinHtml(tv);
  return html`<p class="vset-n">${t('jtv.sync_note', 'Watched and where each person stopped stay the same in Videos and Jellyfin, every few minutes, while the drives are awake.')}</p>
    ${signin}
    <div class="vset-acts">
      <button type="button" class="vset-btn" data-jtv="sync">${t('sync2.run', 'Sync now')}</button>
      <button type="button" class="vset-btn" data-jtv="disconnect">${t('immich.disconnect', 'Disconnect')}</button>
    </div>`;
}

/** The card's body. tv = GET /api/videos/tv. */
export function tvHtml(tv) {
  const ok = tv.connected && tv.running;
  const state = html`<p class="vset-state${ok && !tv.problem ? ' is-ok' : ''}" role="status" aria-live="polite">${ok && !tv.problem ? html`<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12l5 5 9-10"/></svg>` : ''}<span>${tv.problem || stateText(tv)}</span></p>`;
  let main = html``;
  if (tv.admin && !tv.installed)
    main = html`<div class="vset-acts"><button type="button" class="vset-btn is-primary" data-jtv="install">${t('jtv.install', 'Install Jellyfin')}</button></div>`;
  else if (tv.admin && !tv.running)
    main = html`<div class="vset-acts"><button type="button" class="vset-btn" data-jtv="apps">${t('pcb.open_apps', 'Open App Center')}</button></div>`;
  else if (tv.admin && !tv.connected) main = connectHtml();
  else if (tv.admin) main = toolsHtml(tv);
  return html`${state}${main}${quickAdminHtml(tv)}
    <p class="vset-said" role="status" aria-live="polite" data-jtv-said></p>
    ${tv.installed && tv.connected ? peopleHtml(tv) : ''}
    ${tv.installed ? html`<div class="vset-rule"></div>${tvHelpToggle('jtv-vset-help', 'vset-link')}<div class="vset-more" id="jtv-vset-help" hidden>${tvHelpHtml(tv.address)}</div>` : ''}`;
}

/** "Synced: 2 to Kiboto, 3 to Jellyfin." and how many wait for a sleeping drive. */
export function syncedText(r) {
  const said = t('jtv.synced', 'Synced: {kiboto} to Kiboto, {jellyfin} to Jellyfin.', {
    kiboto: r.to_kiboto || 0,
    jellyfin: r.to_jellyfin || 0,
  });
  return r.waiting ? `${said} ${t('jtv.waiting', 'Waiting for a drive to wake: {n}.', { n: r.waiting })}` : said;
}

/**
 * The card's behaviour inside host.body: install, connect, sync, sign-in, disconnect, kids' switches and
 * the help. host: {body, http?}; returns {destroy()}.
 */
export function bindTv(host) {
  const http = host.http || api;
  const box = () => /** @type {HTMLElement | null} */ (host.body.querySelector('[data-vset-body="tv"]'));
  const say = (text) => {
    const el = box()?.querySelector('[data-jtv-said]');
    if (el) el.textContent = text;
  };
  const failed = (err) => say(t('voff.err_other', 'Could not do that: {error}', { error: err?.message || '' }));

  async function redraw(call, focus = '') {
    try {
      const tv = await call();
      const b = box();
      if (!b || !host.body.contains(b)) return tv;
      b.innerHTML = String(tvHtml(tv));
      if (focus) /** @type {HTMLElement | null} */ (b.querySelector(focus))?.focus();
      return tv;
    } catch (err) {
      failed(err);
      return null;
    }
  }

  async function act(what, el) {
    if (what === 'install') {
      const { openAppDeployModal } = await import('../management/docker.js');
      await openAppDeployModal('jellyfin');
      return;
    }
    if (what === 'apps') {
      window.location.hash = '#/apps/installed';
      return;
    }
    el.setAttribute('disabled', '');
    if (what === 'sync') {
      try {
        say(syncedText(await http.post('/api/videos/tv/sync', {})));
      } catch (err) {
        failed(err);
      }
      el.removeAttribute('disabled');
      return;
    }
    const urls = { signin: '/api/videos/tv/signin', plugin: '/api/videos/tv/signin/plugin' };
    const url = urls[what] || '/api/videos/tv/disconnect';
    const focus = what === 'plugin' ? '[data-jtv="sync"]' : `[data-jtv="${what}"]`; // the button is gone after
    if (!(await redraw(() => http.post(url, {}), focus))) el.removeAttribute('disabled');
  }

  function onClick(e) {
    const el = /** @type {HTMLElement} */ (e.target).closest?.('[data-jtv],[data-jtv-help]');
    if (!el || !host.body.contains(el)) return;
    if (el.dataset.jtvHelp) toggleHelp(host.body, el);
    else act(el.dataset.jtv || '', el);
  }

  function onSubmit(e) {
    const form = /** @type {HTMLFormElement} */ (e.target);
    if (!form.matches?.('[data-jtv-connect]')) return;
    e.preventDefault();
    const name = /** @type {HTMLInputElement} */ (form.elements.namedItem('name'));
    const password = /** @type {HTMLInputElement} */ (form.elements.namedItem('password'));
    if (!name.value.trim() || !password.value) {
      say(t('jtv.need_both', 'Type a Jellyfin administrator’s name and password.'));
      return;
    }
    const button = form.querySelector('button[type="submit"]');
    button?.setAttribute('disabled', '');
    const body = { name: name.value.trim(), password: password.value }; // gitleaks:allow (the typed field, not a secret)
    password.value = ''; // never left in the page
    redraw(() => http.post('/api/videos/tv/connect', body), '[data-jtv="sync"]').then((tv) => {
      if (!tv) button?.removeAttribute('disabled');
    });
  }

  function onChange(e) {
    const el = /** @type {HTMLInputElement} */ (e.target);
    const kid = el.dataset?.jtvKid;
    if (!kid) return;
    el.disabled = true;
    http
      .put(`/api/videos/tv/kids/${encodeURIComponent(kid)}`, { on: el.checked })
      .then(() => say(t('dhs.saved', 'Saved.')))
      .catch((err) => {
        el.checked = !el.checked;
        failed(err);
      })
      .finally(() => {
        el.disabled = false;
      });
  }

  host.body.addEventListener('click', onClick);
  host.body.addEventListener('submit', onSubmit);
  host.body.addEventListener('change', onChange);
  const quick = bindQuickAdmin(host.body, { http, redraw }); // Sign in on TVs with Kiboto (mkt-u)
  return {
    destroy() {
      quick.destroy();
      host.body.removeEventListener('click', onClick);
      host.body.removeEventListener('submit', onSubmit);
      host.body.removeEventListener('change', onChange);
    },
  };
}
