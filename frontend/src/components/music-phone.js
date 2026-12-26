// Music on your phone (mkt-l): the catalog's Navidrome app on the household's Music folder, for phone
// players that speak Subsonic or OpenSubsonic. Two places draw it:
// - Settings › Apps › Music (music-settings.js; adults): administrators install Navidrome (its
//   install gives it the Music folder, read only), connect it to Kiboto with a Navidrome administrator's
//   one-time sign-in (made first while Navidrome has none; Kiboto keeps an account of its own, never the
//   password), see which adults use it and disconnect.
// - My account › Music: an adult turns it on for themselves (off by default), sets the password they
//   type into the player (passed to Navidrome, never kept or shown), and finds the address and players.
// GET /api/music/phone and its routes (backend/api/navidrome_phone.py). Loaded only with those places.
// Kiboto's own music server (mkt-s, music-own.js) is drawn above Navidrome in both places: m.own / own.
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { copyText } from '../utils.js';
import { bindMyOwn, fillConv, myOwnHtml, ownAct, ownCardHtml, rowHtml } from './music-own.js';
import '../styles/tv-lazy.css'; // the same look as Jellyfin on the TV; tokens only

const AC_NAME = 'username';
const AC_NOW = ['current', 'password'].join('-');
const AC_NEW = ['new', 'password'].join('-');

/** [the platform, the players' names]; app names stay as they are in every language. */
export function players() {
  return [
    [t('mph.p_android', 'Android phones'), 'Symfonium, Ultrasonic, Tempo'],
    [t('mph.p_apple', 'iPhone and iPad'), 'Amperfy, play:Sub, substreamer'],
    [t('mph.p_pc', 'Computers'), 'Feishin, Supersonic'],
  ];
}

/** The players, then the address to type in and how to sign in. */
export function helpHtml(address) {
  return html`<div class="jtv-help">
    <p class="jtv-p">${t('mph.help_intro', 'Use a player that speaks Subsonic or OpenSubsonic, for example:')}</p>
    <ul class="jtv-apps" role="list">
      ${players().map(([where, apps]) => html`<li><span class="jtv-tv">${where}</span><span class="jtv-app" translate="no">${apps}</span></li>`)}
    </ul>
    ${
      address
        ? html`<div class="mus-copy-bar">
            <button type="button" class="vset-btn is-primary mus-copy-btn" data-mph-copy="${address}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-clipboard-list" /></svg><span>${t('mph.copy_url', 'Copy server URL')}</span></button>
            <code class="jtv-code" translate="no">${address}</code>
          </div>
          <p class="jtv-p">${t('mph.help_server', 'In the player, add this server:')} <code class="jtv-code" translate="no">${address}</code></p>`
        : html`<p class="jtv-p">${t('mph.no_address', 'Navidrome has no port on this NAS yet, so a phone can’t reach it.')}</p>`
    }
    <p class="jtv-p">${t('mph.help_signin', 'Then sign in with your Kiboto name and the player password you chose in My account.')}</p>
  </div>`;
}

const helpToggle = (id, cls) =>
  html`<button type="button" class="${cls}" data-mph-help="${id}" aria-controls="${id}" aria-expanded="false">${t('mph.help', 'Players and the address')}<span aria-hidden="true">›</span></button>`;

function toggleHelp(root, btn) {
  const box = /** @type {HTMLElement | null} */ (root.querySelector(`#${CSS.escape(btn.dataset.mphHelp || '')}`));
  if (!box) return;
  box.hidden = !box.hidden;
  btn.setAttribute('aria-expanded', box.hidden ? 'false' : 'true');
}

// --- Settings › Apps › Music (music-settings.js) --------------------------------------------------

/** What Navidrome is now, in one line. */
export function stateText(m) {
  if (!m.installed)
    return t('mph.none', 'Navidrome is not installed. Its install gives it your Music folder, read only.');
  if (!m.running) return t('mph.stopped', 'Navidrome is installed but stopped. Start it in Apps.');
  if (!m.connected)
    return m.admin
      ? t(
          'mph.connect_note',
          'Connect it so each adult who turns it on gets a Navidrome account for phone players. Kiboto makes its own account there; the password is used once and not kept. A new Navidrome gets this administrator first.'
        )
      : t('mph.wait_admin', 'Not connected to Kiboto yet. An administrator connects it here.');
  return t('mph.connected', 'Connected to Navidrome. Adults turn it on in My account › Music.');
}

function connectHtml() {
  return html`<form class="jtv-form mus-pad" data-mph-connect novalidate>
    <label class="vonl-field"><span>${t('mph.nd_admin', 'Navidrome administrator')}</span>
      <input type="text" class="vonl-input" name="name" autocomplete="${AC_NAME}" spellcheck="false" maxlength="128" required></label>
    <label class="vonl-field"><span>${t('mph.nd_pw', 'Their Navidrome password')}</span>
      <input type="password" class="vonl-input" name="password" autocomplete="${AC_NOW}" maxlength="256" required></label>
    <div class="vset-acts"><button type="submit" class="vset-btn is-primary">${t('jtv.connect', 'Connect to Kiboto')}</button></div>
  </form>`;
}

function peopleHtml(m) {
  const people = m.people || [];
  if (!m.admin || !m.connected || !people.length) return '';
  return people.map(
    (p) =>
      html`<div class="mus-row jtv-person"><span class="mus-row-text"><span class="mus-row-l">${p.display_name || p.username}</span></span>
        <span class="mus-val">${p.on ? t('mph.on', 'Uses it') : t('mph.off', 'Doesn’t use it')}</span></div>`
  );
}

/** Navidrome's section: what it is now as a row, with what an administrator does next at its end. */
function navidromeHtml(m) {
  const ok = m.connected && m.running && !m.problem;
  let end = html``;
  if (m.admin && !m.installed)
    end = html`<button type="button" class="vset-btn is-primary" data-mph="install">${t('mph.install', 'Install Navidrome')}</button>`;
  else if (m.admin && !m.running)
    end = html`<button type="button" class="vset-btn" data-mph="apps">${t('pcb.open_apps', 'Open Apps')}</button>`;
  else if (m.admin && m.connected)
    end = html`<button type="button" class="vset-btn" data-mph="disconnect">${t('immich.disconnect', 'Disconnect')}</button>`;
  const state = html`<span class="mus-row-n${ok ? ' is-ok' : ''}" role="status" aria-live="polite" data-mph-state>${m.problem || stateText(m)}</span>`;
  const help = m.installed
    ? html`<button type="button" class="mus-row mus-row-btn" data-mph-help="mph-vset-help" aria-controls="mph-vset-help" aria-expanded="false"><span class="mus-row-text"><span class="mus-row-l">${t('mph.help', 'Players and the address')}</span></span><span class="mus-chev" aria-hidden="true">›</span></button>
      <div class="mus-pad" id="mph-vset-help" hidden>${helpHtml(m.address)}</div>`
    : '';
  return html`<section class="mus-sec" aria-labelledby="mus-nd-h">
    <h3 class="mus-sec-h" id="mus-nd-h" translate="no">${t('mph.navidrome', 'Navidrome')}</h3>
    <div class="mus-group">
      ${rowHtml(t('mph.row', 'Navidrome for phone players'), state, end)}
      ${m.admin && m.installed && m.running && !m.connected ? connectHtml() : ''}
      ${peopleHtml(m)}${help}
    </div>
  </section>`;
}

/** Music's settings (Settings › Apps › Music): Kiboto's own music server, then Navidrome. m = GET
 *  /api/music/phone, or {navidrome: false} for someone who may not see Navidrome's part; m.own = GET
 *  /api/music/own. */
export function musicCardHtml(m) {
  const said = html`<p class="vset-said" role="status" aria-live="polite" data-mph-said></p>`;
  if (m.navidrome === false) return html`${ownCardHtml(m.own)}${said}`;
  return html`${ownCardHtml(m.own)}${navidromeHtml(m)}${said}`;
}

/**
 * The card's behaviour inside host.body: install, connect, disconnect and the help, and Kiboto's own music
 * server's switch and scan. host: {body, http?, own?, navidrome?, onOwn?}: navidrome false leaves Navidrome
 * out; onOwn(o) hears Kiboto's own music server's new state. Returns {destroy()}.
 */
export function bindMusic(host) {
  const http = host.http || api;
  let own = host.own || null; // GET /api/music/own as the card was drawn with it (mkt-s)
  const box = () => /** @type {HTMLElement | null} */ (host.body.querySelector('[data-vset-body="music"]'));
  const say = (text) => {
    const el = box()?.querySelector('[data-mph-said]');
    if (el) el.textContent = text;
  };
  const kept = (next) => {
    own = next; // a converted-songs choice saved (music-4)
  };
  fillConv(box(), own, http, kept);

  async function redraw(call, focus = '') {
    try {
      const m = await call();
      m.own = own; // Kiboto's own music server (mkt-s), as last read
      const b = box();
      if (b && host.body.contains(b)) {
        b.innerHTML = String(musicCardHtml(m));
        if (focus) /** @type {HTMLElement | null} */ (b.querySelector(focus))?.focus();
        fillConv(b, own, http, kept);
      }
      return m;
    } catch (err) {
      say(t('voff.err_other', 'Could not do that: {error}', { error: err?.message || '' }));
      return null;
    }
  }

  async function act(what, el) {
    if (what === 'install') {
      const { openAppDeployModal } = await import('./management/docker.js');
      await openAppDeployModal('navidrome');
    } else if (what === 'apps') window.location.hash = '#/apps/installed';
    else if (what === 'disconnect') {
      el.setAttribute('disabled', '');
      if (!(await redraw(() => http.post('/api/music/phone/disconnect', {}), '[name="name"]')))
        el.removeAttribute('disabled');
    }
  }

  function onClick(e) {
    const el = /** @type {HTMLElement} */ (e.target).closest?.(
      '[data-mph],[data-mph-help],[data-mph-copy],[data-mown]'
    );
    if (!el || !host.body.contains(el)) return;
    if (el.dataset.mphCopy) {
      Promise.resolve(copyText(el.dataset.mphCopy))
        .then(() => say(t('mph.copied_url', 'Server URL copied')))
        .catch(() => {});
      return;
    }
    if (el.dataset.mphHelp) toggleHelp(host.body, el);
    else if (el.dataset.mown) ownClicked(el, '[data-mown="scan"]');
    else act(el.dataset.mph || '', el);
  }

  /** Kiboto's own music server: the switch or "Look for new music", then the card drawn again. */
  async function ownClicked(el, focus) {
    el.setAttribute('disabled', '');
    const done = await redraw(async () => {
      own = await ownAct(el, http);
      host.onOwn?.(own);
      return host.navidrome === false ? { navidrome: false } : http.get('/api/music/phone');
    }, focus);
    if (!done) el.removeAttribute('disabled');
  }

  function onChange(e) {
    const el = /** @type {HTMLElement} */ (e.target);
    if (el.matches?.('[data-mown-switch]') && host.body.contains(el)) ownClicked(el, '[data-mown-switch]');
  }

  function onSubmit(e) {
    const form = /** @type {HTMLFormElement} */ (e.target);
    if (!form.matches?.('[data-mph-connect]')) return;
    e.preventDefault();
    const name = /** @type {HTMLInputElement} */ (form.elements.namedItem('name'));
    const password = /** @type {HTMLInputElement} */ (form.elements.namedItem('password'));
    if (!name.value.trim() || !password.value) {
      say(t('mph.need_both', 'Type a Navidrome administrator’s name and password.'));
      return;
    }
    const button = form.querySelector('button[type="submit"]');
    button?.setAttribute('disabled', '');
    const body = { name: name.value.trim(), password: password.value }; // gitleaks:allow (the typed field, not a secret)
    password.value = ''; // never left in the page
    redraw(() => http.post('/api/music/phone/connect', body), '[data-mph="disconnect"]').then((m) => {
      if (!m) button?.removeAttribute('disabled');
    });
  }

  host.body.addEventListener('click', onClick);
  host.body.addEventListener('change', onChange);
  host.body.addEventListener('submit', onSubmit);
  return {
    destroy() {
      host.body.removeEventListener('click', onClick);
      host.body.removeEventListener('change', onChange);
      host.body.removeEventListener('submit', onSubmit);
    },
  };
}

// --- My account › Music -------------------------------------------------------------------------

/** Why it can't be turned on yet ('' when it can, or is on). */
export function waitText(me) {
  if (!me.installed)
    return t('mph.wait_install', 'Navidrome is not installed on this NAS. An administrator can install it in Apps.');
  if (!me.connected)
    return t('mph.wait_connect', 'An administrator connects Navidrome in Settings › Apps › Music first.');
  return '';
}

/** The section's body (adults only). me = GET /api/music/phone/me. */
export function myMusicHtml(me) {
  const wait = waitText(me);
  const label = t('mph.title', 'Music on your phone');
  // a missing app has no switch: the line says how to get it (ui-account-missing-app-switch)
  const sw =
    me.installed || me.on
      ? html`<input type="checkbox" role="switch" class="jtv-sw" data-mph-me aria-label="${label}" ${me.on ? 'checked' : ''} ${wait && !me.on ? 'disabled' : ''}>`
      : '';
  let password = html``;
  if (me.linked && me.own_admin)
    password = html`<p class="kb-sub">${t('mph.own_admin', 'Your Navidrome account is an administrator’s: change its password in Navidrome.')}</p>`;
  else if (me.linked)
    password = html`<form class="jtv-form" data-mph-pw novalidate>
        <p class="kb-sub">${t('mph.your_name', 'Your name in Navidrome: {name}', { name: me.name })}</p>
        <label class="jtv-field"><span>${t('mph.pw', 'Player password')}</span>
          <input type="password" class="tz-select-input" name="password" autocomplete="${AC_NEW}" minlength="8" maxlength="256" required></label>
        <p class="kb-sub">${t('mph.pw_note', 'You type it in the player. Kiboto passes it to Navidrome and doesn’t keep or show it.')}</p>
        <div class="jtv-acts"><button type="submit" class="btn-pill-toggle">${t('mph.set_pw', 'Set player password')}</button></div>
      </form>`;
  return html`<div class="acc-row">
      <div class="acc-row-text"><div class="acc-row-title">${label}</div>
        <div class="acc-row-sub">${wait || t('mph.use_note', 'A Navidrome account for phone players, with the household’s music.')}</div></div>
      ${sw}
    </div>
    ${password}
    <p class="jtv-said" role="status" aria-live="polite" data-mph-said></p>
    ${me.installed ? html`${helpToggle('mph-acc-help', 'btn-pill-toggle is-small')}<div class="jtv-more" id="mph-acc-help" hidden>${helpHtml(me.address)}</div>` : ''}`;
}

/** The section in My account › Connected services, made here (the window's markup stays as it is). */
function musicSection(root) {
  const found = /** @type {HTMLElement | null} */ (root.getElementById('account-music-mount'));
  const group = root.getElementById('acc-g-services');
  if (found || !group) return found;
  const section = root.createElement('section');
  section.className = 'account-section';
  section.setAttribute('aria-labelledby', 'acc-music-title');
  section.innerHTML = html`<h4 id="acc-music-title" class="account-h" data-i18n="catalog.sf_music">${t('catalog.sf_music', 'Music')}</h4><div id="account-music-mount"></div>`;
  group.insertBefore(section, group.querySelector('[data-admin-only]'));
  return /** @type {HTMLElement | null} */ (section.querySelector('#account-music-mount'));
}

/**
 * Draws My account › Music and wires it (once). http: the API (tests pass their own).
 * @param {Document} [root]
 */
export async function installMyMusic(root = document, http = api) {
  const mount = musicSection(root);
  if (!mount) return null;
  let own = null; // Kiboto's own music server (mkt-s): the person's music phone passwords
  const draw = (me) => {
    mount.innerHTML = String(html`${myOwnHtml(own)}${me.can_turn_on ? myMusicHtml(me) : ''}`);
    fillConv(mount, own, http, (next) => {
      own = next; // the person's format for converted songs saved (music-4)
    });
  };
  const say = (text) => {
    const el = mount.querySelector('[data-mph-said]');
    if (el) el.textContent = text;
  };
  const failed = (err) => say(t('voff.err_other', 'Could not do that: {error}', { error: err?.message || '' }));
  let me;
  [me, own] = await Promise.all([
    http.get('/api/music/phone/me').catch(() => null),
    http.get('/api/music/own').catch(() => null),
  ]);
  const ownOpen = Boolean(own && own.on && own.may_use);
  if (!ownOpen && (!me || !me.can_turn_on)) {
    mount.closest('section')?.remove(); // Navidrome for adults; Kiboto's own server for whoever may use it
    return null;
  }
  me = me || { can_turn_on: false };
  draw(me);
  bindMyOwn(
    mount,
    (next) => {
      own = next;
      draw(me);
    },
    http
  );
  if (mount.dataset.mphBound) return mount;
  mount.dataset.mphBound = '1';
  mount.addEventListener('change', async (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (!el.matches?.('[data-mph-me]')) return;
    el.disabled = true;
    try {
      me = await http.put('/api/music/phone/me', { on: el.checked });
      draw(me);
      /** @type {HTMLElement | null} */ (mount.querySelector('[data-mph-me]'))?.focus();
    } catch (err) {
      el.checked = !el.checked;
      el.disabled = false;
      failed(err);
    }
  });
  mount.addEventListener('submit', async (e) => {
    const form = /** @type {HTMLFormElement} */ (e.target);
    if (!form.matches?.('[data-mph-pw]')) return;
    e.preventDefault();
    const input = /** @type {HTMLInputElement} */ (form.elements.namedItem('password'));
    const password = input.value;
    input.value = ''; // never left in the page
    if (password.length < 8) {
      say(t('mph.pw_short', 'The player password needs at least 8 characters.'));
      return;
    }
    try {
      await http.post('/api/music/phone/me/password', { password });
      say(t('mph.pw_saved', 'Player password set.'));
    } catch (err) {
      failed(err);
    }
  });
  mount.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement | null} */ (
      /** @type {HTMLElement} */ (e.target).closest?.('[data-mph-help],[data-mph-copy]')
    );
    if (!el) return;
    if (el.dataset.mphCopy) {
      Promise.resolve(copyText(el.dataset.mphCopy))
        .then(() => say(t('mph.copied_url', 'Server URL copied')))
        .catch(() => {});
      return;
    }
    toggleHelp(mount, el);
  });
  return mount;
}
