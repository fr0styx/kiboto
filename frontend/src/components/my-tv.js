// My account › TV (mkt-i): "Use on the TV" (off by default) gives the person a Jellyfin account with the
// videos they may open here, and their watched marks and places follow them. Adults turn it on for
// themselves; a kid's is turned on by an adult in Video settings. Once on, the person sets the password
// they type on the TV; Kiboto passes it to Jellyfin and neither keeps nor shows it.
// GET/PUT /api/videos/tv/me and POST /api/videos/tv/me/password (backend/api/jellyfin_tv.py).
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { toggleHelp, tvHelpHtml, tvHelpToggle } from './tv-help.js';
import { bindMyQuick, myQuickHtml } from './jellyfin-quick.js';

const AC_NEW = ['new', 'password'].join('-');

/** Why it can't be turned on yet ('' when it can, or is on). */
export function waitText(me) {
  if (!me.installed)
    return t('jtv.wait_install', 'Jellyfin is not installed on this Kiboto. An administrator can install it in Apps.');
  if (!me.connected) return t('jtv.wait_connect', 'An administrator connects Jellyfin in Cinema settings first.');
  if (me.kid_waits) return t('jtv.kid_wait', 'An adult turns this on for you in Cinema settings.');
  return '';
}

/** The section's body. me = GET /api/videos/tv/me. */
export function myTvHtml(me) {
  const wait = waitText(me);
  // a missing app has no switch: the line says how to get it (ui-account-missing-app-switch)
  const sw =
    me.can_turn_on && (me.installed || me.on)
      ? html`<input type="checkbox" role="switch" class="jtv-sw" data-jtv-me aria-label="${t('jtv.use', 'Use on the TV')}" data-i18n-aria-label="jtv.use" ${me.on ? 'checked' : ''} ${wait && !me.on ? 'disabled' : ''}>`
      : '';
  const password = me.linked
    ? html`<form class="jtv-form" data-jtv-pw novalidate>
        <p class="kb-sub">${t('jtv.your_name', 'Your name in Jellyfin: {name}', { name: me.name })}</p>
        <label class="jtv-field"><span>${t('jtv.tv_pw', 'TV password')}</span>
          <input type="password" class="tz-select-input" name="password" autocomplete="${AC_NEW}" minlength="8" maxlength="256" required></label>
        <p class="kb-sub">${t('jtv.tv_pw_note', 'You type it on the TV. Kiboto passes it to Jellyfin and doesn’t keep or show it.')}</p>
        <div class="jtv-acts"><button type="submit" class="btn-pill-toggle">${t('jtv.set_pw', 'Set TV password')}</button></div>
      </form>`
    : '';
  return html`<div class="acc-row">
      <div class="acc-row-text"><div class="acc-row-title">${t('jtv.use', 'Use on the TV')}</div>
        <div class="acc-row-sub">${wait || t('jtv.use_note', 'A Jellyfin account with the videos you may open here. Watched and where you stopped follow you.')}</div></div>
      ${sw}
    </div>
    ${myQuickHtml(me)}${password}
    <p class="jtv-said" role="status" aria-live="polite" data-jtv-said></p>
    ${me.installed ? html`${tvHelpToggle('jtv-acc-help', 'btn-pill-toggle is-small')}<div class="jtv-more" id="jtv-acc-help" hidden>${tvHelpHtml(me.address)}</div>` : ''}`;
}

/** The section in My account › Connected services, made here (the window's markup stays as small as it is). */
function tvSection(root) {
  const found = /** @type {HTMLElement | null} */ (root.getElementById('account-tv-mount'));
  const group = root.getElementById('acc-g-services');
  if (found || !group) return found;
  const section = root.createElement('section');
  section.className = 'account-section';
  section.setAttribute('aria-labelledby', 'acc-tv-title');
  section.innerHTML = html`<h4 id="acc-tv-title" class="account-h" data-i18n="actdev.tv">${t('actdev.tv', 'TV')}</h4><div id="account-tv-mount"></div>`;
  group.insertBefore(section, group.querySelector('[data-admin-only]'));
  return /** @type {HTMLElement | null} */ (section.querySelector('#account-tv-mount'));
}

/**
 * Draws My account › TV and wires it (once). http: the API (tests pass their own).
 * @param {Document} [root]
 */
export async function installMyTv(root = document, http = api) {
  const mount = tvSection(root);
  if (!mount) return null;
  const draw = (me) => {
    mount.innerHTML = String(myTvHtml(me));
  };
  const say = (text) => {
    const el = mount.querySelector('[data-jtv-said]');
    if (el) el.textContent = text;
  };
  const failed = (err) => say(t('voff.err_other', 'Could not do that: {error}', { error: err?.message || '' }));
  try {
    draw(await http.get('/api/videos/tv/me'));
  } catch (err) {
    mount.textContent = '';
    return null;
  }
  if (mount.dataset.jtvBound) return mount;
  mount.dataset.jtvBound = '1';
  bindMyQuick(mount, { http, draw, say, failed }); // Sign in on a TV with a code (mkt-u)
  mount.addEventListener('change', async (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (!el.matches?.('[data-jtv-me]')) return;
    el.disabled = true;
    try {
      draw(await http.put('/api/videos/tv/me', { on: el.checked }));
      /** @type {HTMLElement | null} */ (mount.querySelector('[data-jtv-me]'))?.focus();
    } catch (err) {
      el.checked = !el.checked;
      el.disabled = false;
      failed(err);
    }
  });
  mount.addEventListener('submit', async (e) => {
    const form = /** @type {HTMLFormElement} */ (e.target);
    if (!form.matches?.('[data-jtv-pw]')) return;
    e.preventDefault();
    const input = /** @type {HTMLInputElement} */ (form.elements.namedItem('password'));
    const password = input.value;
    input.value = ''; // never left in the page
    if (password.length < 8) {
      say(t('jtv.pw_short', 'The TV password needs at least 8 characters.'));
      return;
    }
    try {
      await http.post('/api/videos/tv/me/password', { password });
      say(t('jtv.pw_saved', 'TV password set.'));
    } catch (err) {
      failed(err);
    }
  });
  mount.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target).closest?.('[data-jtv-help]');
    if (el) toggleHelp(mount, /** @type {HTMLElement} */ (el));
  });
  return mount;
}
