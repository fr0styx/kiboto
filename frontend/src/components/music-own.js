// Kiboto's own music server (mkt-s): phone players that speak Subsonic sign in to Kiboto itself at /rest/.
// Two places draw it, both inside Music on your phone (music-phone.js):
// - Settings › Apps › Music (music-settings.js): the household switch (administrators; off by default),
//   how many songs the Music folders hold, the last look through them and "Look for new music".
// - My account › Music: while it is on, the person's music phone passwords (shown once, listed,
//   removable) and what to type into the player.
// Both leave a spot for converted songs (music-4, music-conv.js, loaded with its words by fillConv), and
// the settings card one for how the library keeps up with the folders (music-5, music-watch.js, by fillWatch).
// music-6 (music-more.js, by fillMore): the settings card's Music folders (administrators), and My account's
// music keys and the person's own Music folder.
// music-7 (music-share.js, by fillShare): the settings card's shared playlists (administrators), and My
// account's own playlists, each shared with the household or not.
// music-8 (music-extras.js, by fillExtras): the settings card's Bring over from Navidrome (administrators)
// and the person's own Online extras (never a kid).
// GET/PUT /api/music/own and its routes (backend/api/music_own.py). Loaded only with those places.
import { api } from '../api.js';
import { formatDateTime, formatNumber } from '../format.js';
import { html } from '../html.js';
import { t } from '../i18n.js';

// --- Settings › Apps › Music: sections of rows, as the Settings boards draw them -----------------

/** One row of the settings' board: the label and its lines on the left, `end` (a control) on the right. */
export function rowHtml(label, lines, end = '') {
  return html`<div class="mus-row"><span class="mus-row-text"><span class="mus-row-l">${label}</span>${lines}</span>${end}</div>`;
}

/** A line under a row's label; `status`: the line that says what changed (a live region). */
export const lineHtml = (text, status = false) =>
  status
    ? html`<span class="mus-row-n" role="status" aria-live="polite" data-mown-state>${text}</span>`
    : html`<span class="mus-row-n">${text}</span>`;

/** The settings' section for this server. o = GET /api/music/own (null when it could not be read). */
export function ownCardHtml(o) {
  if (!o) return '';
  const label = t('mown.title', 'Kiboto’s own music server');
  const off = t('mown.off', 'Off: Kiboto gives phone players no answer.');
  const sw = o.admin
    ? html`<input type="checkbox" role="switch" class="sth-switch jtv-sw" data-mown-switch aria-label="${label}" ${o.on ? 'checked' : ''}>`
    : '';
  const note = o.admin
    ? t(
        'mown.note',
        'Phone players sign in to Kiboto itself, with nothing to install. They play the shared folders called Music and any folders an administrator adds, as each person’s folder rights allow.'
      )
    : o.on
      ? t('mown.on', 'On. Make a music phone password in My account › Music.')
      : off;
  const rows = [
    rowHtml(
      t('mown.serve', 'Open to phone players'),
      html`${lineHtml(note)}${o.admin && !o.on ? lineHtml(off, true) : ''}`,
      sw
    ),
  ];
  if (o.on && o.admin) {
    const state = (o.folders || []).length
      ? t('mown.counts', 'Songs: {songs} · albums: {albums}', {
          songs: formatNumber(o.songs || 0),
          albums: formatNumber(o.albums || 0),
        })
      : t('mown.no_folder', 'No shared folder is called Music yet.');
    const scanned = o.scanned_at
      ? lineHtml(t('mown.scanned', 'Last looked through: {when}', { when: formatDateTime(o.scanned_at * 1000) }))
      : '';
    const busy = o.scanning
      ? html`disabled title="${t('mown.scanning', 'Kiboto is looking through the Music folders now.')}" data-i18n-title="mown.scanning"`
      : '';
    rows.push(
      rowHtml(
        t('mown.library', 'Music library'),
        html`${lineHtml(state, true)}${scanned}`,
        html`<button type="button" class="vset-btn" data-mown="scan" ${busy}>${t('mown.scan', 'Look for new music')}</button>`
      ),
      html`<div class="mus-spot" data-mwatch></div><div class="mus-spot" data-mconv="admin"></div>`
    );
  }
  return html`<section class="mus-sec" aria-labelledby="mus-own-h">
    <h3 class="mus-sec-h" id="mus-own-h">${label}</h3>
    <div class="mus-group">${rows}</div>
  </section>${o.on && o.admin ? html`<div class="mus-spot" data-mfold></div><div class="mus-spot" data-mplshared></div><div class="mus-spot" data-mimport></div>` : ''}${o.on && o.may_extras ? html`<div class="mus-spot" data-mextras></div>` : ''}`;
}

/**
 * What a click or change in the card's part does: the switch and "Look for new music". Returns the new
 * state (null when nothing was done). http: the API.
 */
export async function ownAct(el, http = api) {
  if (el.matches('[data-mown-switch]'))
    return http.put('/api/music/own', { on: /** @type {HTMLInputElement} */ (el).checked });
  if (el.dataset.mown === 'scan') return http.post('/api/music/own/scan', {});
  return null;
}

// --- My account › Music ---------------------------------------------------------------------------

/** The person's part (while the server is on and they may use it). */
export function myOwnHtml(o, origin = window.location.origin) {
  if (!o || !o.on || !o.may_use) return '';
  const rows = (o.passwords || []).map(
    (p) => html`<li class="jtv-person"><div class="vset-line"><span class="vset-l"><b>${p.name}</b></span>
      <span class="vset-val">${p.last_used_at ? t('mown.used', 'Last used {when}', { when: formatDateTime(p.last_used_at * 1000) }) : ''}</span>
      <button type="button" class="btn-pill-toggle is-small" data-mown-remove="${p.token_id}" aria-label="${`${t('push.remove', 'Remove')}: ${p.name}`}">${t('push.remove', 'Remove')}</button></div></li>`
  );
  return html`<div class="acc-row"><div class="acc-row-text"><div class="acc-row-title">${t('mown.players', 'Music players on Kiboto')}</div>
      <div class="acc-row-sub">${t('mown.how', 'In the player, add {address} with your user name {user} and a music phone password. Each phone gets its own.', { address: origin, user: o.user })}</div></div></div>
    ${rows.length ? html`<ul class="jtv-people" role="list">${rows}</ul>` : html`<p class="kb-sub">${t('mown.none', 'No music phone passwords yet.')}</p>`}
    <form class="jtv-form" data-mown-add novalidate>
      <label class="jtv-field"><span>${t('calx.phone_name', 'Name of the phone')}</span>
        <input type="text" class="tz-select-input" name="name" maxlength="64" required></label>
      <div class="jtv-acts"><button type="submit" class="btn-pill-toggle">${t('mown.make', 'Make a music phone password')}</button></div>
    </form>
    <p class="jtv-said" role="status" aria-live="polite" data-mown-made></p>
    <div class="mus-spot" data-mmine></div>
    <div class="mus-spot" data-mplists></div>
    <div data-mconv="mine"></div>`;
}

/**
 * Draws the converted-songs spots inside root (music-4): music-conv.js and its words load only when there
 * is one. onState(o) hears a new state after a change. Resolves to whether anything was drawn.
 */
export function fillConv(root, o, http = api, onState = undefined) {
  fillWatch(root, o);
  fillMore(root, o, http, onState);
  fillShare(root, o, http, onState);
  fillExtras(root, o, http, onState);
  if (!root || !o || !o.on || !root.querySelector('[data-mconv]')) return Promise.resolve(false);
  return import('./music-conv.js')
    .then((m) => {
      m.fill(root, o, http, onState);
      return true;
    })
    .catch(() => false);
}

/**
 * Draws the settings card's spot for how the library keeps up with the Music folders (music-5):
 * music-watch.js and its words load only when there is one. Resolves to whether anything was drawn.
 */
export function fillWatch(root, o) {
  if (!root || !o || !o.on || !o.admin || !root.querySelector('[data-mwatch]')) return Promise.resolve(false);
  return import('./music-watch.js')
    .then((m) => {
      m.fill(root, o);
      return true;
    })
    .catch(() => false);
}

/**
 * Draws the music-6 spots inside root (music-more.js and its words load only when there is one): the
 * settings card's Music folders (administrators) and My account's music keys and own Music folder.
 * Resolves to whether anything was drawn.
 */
export function fillMore(root, o, http = api, onState = undefined) {
  if (!root || !o || !o.on || !root.querySelector('[data-mfold],[data-mmine]')) return Promise.resolve(false);
  return import('./music-more.js')
    .then((m) => {
      m.fill(root, o, http, onState);
      return true;
    })
    .catch(() => false);
}

/**
 * Draws the music-7 spots inside root (music-share.js and its words load only when there is one): the
 * settings card's shared playlists (administrators) and My account's own playlists. Resolves to whether
 * anything was drawn.
 */
export function fillShare(root, o, http = api, onState = undefined) {
  if (!root || !o || !o.on || !root.querySelector('[data-mplshared],[data-mplists]')) return Promise.resolve(false);
  return import('./music-share.js')
    .then((m) => {
      m.fill(root, o, http, onState);
      return true;
    })
    .catch(() => false);
}

/**
 * Draws the music-8 spots inside root (music-extras.js and its words load only when there is one): the
 * settings card's Bring over from Navidrome (administrators) and the person's Online extras. Resolves to
 * whether anything was drawn.
 */
export function fillExtras(root, o, http = api, onState = undefined) {
  if (!root || !o || !o.on || !root.querySelector('[data-mimport],[data-mextras]')) return Promise.resolve(false);
  return import('./music-extras.js')
    .then((m) => m.fill(root, o, http, onState))
    .then(() => true)
    .catch(() => false);
}

/**
 * Wires the person's part inside mount (once): make and remove music phone passwords. draw(o) draws the
 * section again with a new state.
 */
export function bindMyOwn(mount, draw, http = api) {
  if (mount.dataset.mownBound) return;
  mount.dataset.mownBound = '1';
  const said = (text) => {
    const el = mount.querySelector('[data-mown-made]');
    if (el) el.textContent = text;
  };
  const failed = (err) => said(t('voff.err_other', 'Could not do that: {error}', { error: err?.message || '' }));
  mount.addEventListener('submit', async (e) => {
    const form = /** @type {HTMLFormElement} */ (e.target);
    if (!form.matches?.('[data-mown-add]')) return;
    e.preventDefault();
    const input = /** @type {HTMLInputElement} */ (form.elements.namedItem('name'));
    const name = input.value.trim();
    if (!name) return said(t('mown.need_name', 'Give the phone a name.'));
    try {
      const made = await http.post('/api/music/own/passwords', { name });
      draw(await http.get('/api/music/own'));
      said(t('mown.made', 'Type this in the player now; it is not shown again: {code}', { code: made.password }));
    } catch (err) {
      failed(err);
    }
  });
  mount.addEventListener('click', async (e) => {
    const el = /** @type {HTMLElement} */ (e.target).closest?.('[data-mown-remove]');
    if (!el) return;
    el.setAttribute('disabled', '');
    try {
      await http.delete(`/api/music/own/passwords/${encodeURIComponent(el.dataset.mownRemove || '')}`);
      draw(await http.get('/api/music/own'));
    } catch (err) {
      el.removeAttribute('disabled');
      failed(err);
    }
  });
}
