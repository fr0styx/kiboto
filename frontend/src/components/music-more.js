// Kiboto's own music server, music-6: music keys, the library's folders and one's own Music folder. Drawn
// into the spots music-own.js leaves, once its words (their own part, musmore) have loaded:
// - Settings › Apps › Music ([data-mfold], administrators, while the server is on): the library's
//   folders. The shared folders called Music are always in it; an administrator adds any shared folder
//   or a folder inside one (through the folder browser, never a typed path) and removes an added one,
//   whose songs then leave the library. People's own Music folders are not listed here.
// - My account › Music ([data-mmine], while the server is on and the person may use it): music keys for
//   players that sign in with an API key (OpenSubsonic), each shown once, listed and removable beside the
//   phone passwords; and the person's own Music folder, off until they turn it on, heard only by them.
// POST /api/music/own/folders, POST/DELETE /api/music/own/keys, PUT /api/music/own/home
// (backend/api/music_own.py).
import { api } from '../api.js';
import { formatDateTime, formatNumber } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import '../styles/music-more-lazy.css';

await loadTexts('musmore');

/** Why the server refused, in the reader's language (the server's own codes), else its words. */
const REASONS = {
  music_folder_pick: () => t('mmore.r_pick', 'Choose a shared folder, or a folder inside one.'),
  music_folder_link: () => t('mmore.r_link', 'A link can’t be added. Choose the folder it leads to.'),
  music_folder_private: () =>
    t('mmore.r_private', 'Private folders can’t be added. Each person turns on their own Music folder in My account.'),
  music_folder_system: () => t('mmore.r_system', 'Kiboto’s own folders and encrypted folders can’t be added.'),
  music_folder_missing: () => t('mmore.r_missing', 'That folder is not there.'),
  music_folder_inside: (p) => t('mmore.r_inside', 'This folder is in the library already, in {name}.', p),
  music_folder_holds: (p) =>
    t('mmore.r_holds', '{name} is inside this folder and in the library already. Remove it first.', p),
  music_folders_full: (p) => t('mmore.r_full', 'At most {n} added folders. Remove one first.', p),
  music_keys_full: () => t('mmore.r_keys_full', 'At most 20 music keys each. Remove one you no longer use first.'),
  music_no_own_folder: () =>
    t('mmore.r_no_own', 'There is no folder named Music in your own folder yet. Make one in Files, then turn this on.'),
};
const failedText = (err) => {
  const reason = REASONS[err?.error];
  if (reason) return reason({ name: '', n: 0, ...(err?.body?.params || {}) });
  return t('voff.err_other', 'Could not do that: {error}', { error: err?.message || '' });
};

/** A folder's place as words: its share and the folders below it ("Media › Concerts"), as the server
 *  names them; from the path alone ("/mnt/user/Docs/Concerts" reads "Docs › Concerts") when it does not. */
export function placeWords(path, place = undefined) {
  if (Array.isArray(place) && place.length) return place.join(' › ');
  const parts = String(path || '')
    .split('/')
    .filter(Boolean);
  const from = parts[0] === 'mnt' && parts.length > 2 ? 2 : 0;
  return parts.slice(from).join(' › ');
}

const row = (label, lines, end = '') =>
  html`<div class="mus-row"><span class="mus-row-text"><span class="mus-row-l">${label}</span>${lines}</span>${end}</div>`;
const line = (text) => html`<span class="mus-row-n">${text}</span>`;

// --- Settings › Apps › Music: the library's folders (administrators) -----------------------------

/** The section. o = GET /api/music/own. */
export function foldersHtml(o) {
  const songs = (f) => t('mmore.songs', 'Songs: {n}', { n: formatNumber(f.songs || 0) });
  const rows = (o.library_folders || []).map((f) =>
    f.kind === 'added'
      ? row(
          f.name,
          line(`${placeWords(f.path, f.place)} · ${songs(f)}`),
          html`<button type="button" class="vset-btn" data-mfold-remove="${f.path}" aria-label="${`${t('push.remove', 'Remove')}: ${f.name}`}">${t('push.remove', 'Remove')}</button>`
        )
      : row(f.name, line(`${t('mmore.named', 'Shared folder called Music: always in the library')} · ${songs(f)}`))
  );
  return html`<section class="mus-sec" aria-labelledby="mus-fold-h" data-mfold-sec>
    <h3 class="mus-sec-h" id="mus-fold-h">${t('mmore.folders', 'Music folders')}</h3>
    <div class="mus-group">
      ${rows}
      ${row(
        t('mmore.add', 'Add a folder'),
        html`${line(t('mmore.add_note', 'Any shared folder, or a folder inside one. Each person hears what their folder rights open there.'))}<span class="mus-row-n" role="status" aria-live="polite" data-mfold-said></span>`,
        html`<button type="button" class="vset-btn" data-mfold-add>${t('mmore.choose', 'Choose a folder…')}</button>`
      )}
      ${row(t('mmore.own_title', 'People’s own Music folders'), line(t('mmore.own_note', 'Each person can add the Music folder in their own folder, in My account › Music. Only they hear it, and it is not listed here.')))}
    </div>
  </section>`;
}

function fillFolders(spot, o, http, onState) {
  const draw = (next) => {
    spot.innerHTML = String(foldersHtml(next));
  };
  const say = (text, bad = false) => {
    const el = spot.querySelector('[data-mfold-said]');
    if (!el) return;
    el.textContent = text;
    el.classList.toggle('is-err', bad);
  };
  const send = async (body, done, focus) => {
    try {
      const next = await http.post('/api/music/own/folders', body);
      onState(next);
      draw(next);
      say(done);
      /** @type {HTMLElement | null} */ (spot.querySelector(focus))?.focus();
    } catch (err) {
      say(failedText(err), true);
    }
  };
  draw(o);
  spot.onclick = (e) => {
    const el = /** @type {HTMLElement} */ (e.target).closest?.('[data-mfold-add],[data-mfold-remove]');
    if (!el) return;
    if (el.dataset.mfoldRemove) {
      send(
        { action: 'remove', path: el.dataset.mfoldRemove },
        t('mmore.removed', 'Removed. Its songs leave the library.'),
        '[data-mfold-add]'
      );
      return;
    }
    const browse = /** @type {any} */ (window).openFolderBrowser;
    if (typeof browse !== 'function') {
      say(t('mmore.no_browser', 'The folder browser could not open. Try again.'), true);
      return;
    }
    browse('/mnt/user/', (picked) => {
      const path = String(picked || '').replace(/\/+$/, '');
      if (path)
        send(
          { action: 'add', path },
          t('mmore.added', 'Added. Kiboto looks through it now; its songs show up in a minute or two.'),
          '[data-mfold-add]'
        );
    });
  };
}

// --- My account › Music: music keys and one's own Music folder ----------------------------------------

/** The person's part. o = GET /api/music/own. */
export function mineHtml(o) {
  const keys = (o.keys || []).map(
    (k) => html`<li class="jtv-person"><div class="vset-line"><span class="vset-l"><b>${k.name}</b></span>
      <span class="vset-val">${k.last_used_at ? t('mmore.used', 'Last used {when}', { when: formatDateTime(k.last_used_at * 1000) }) : ''}</span>
      <button type="button" class="btn-pill-toggle is-small" data-mkey-remove="${k.token_id}" aria-label="${`${t('push.remove', 'Remove')}: ${k.name}`}">${t('push.remove', 'Remove')}</button></div></li>`
  );
  const home = o.home || {};
  const own = t('mmore.mine', 'My own Music folder');
  const homeNote = home.on
    ? t('mmore.mine_on', 'On: the {folder} folder in your own folder is in your music. Only you hear it. Songs: {n}', {
        folder: home.folder || 'Music',
        n: formatNumber(home.songs || 0),
      })
    : t(
        'mmore.mine_off',
        'Off. Turn it on to add the Music folder in your own folder to your music. Only you hear it.'
      );
  return html`<div class="acc-row"><div class="acc-row-text"><div class="acc-row-title">${t('mmore.keys', 'Music keys')}</div>
      <div class="acc-row-sub">${t('mmore.keys_how', 'For players that sign in with an API key (OpenSubsonic): paste the key in the player, with no user name or password. Each phone gets its own.')}</div></div></div>
    ${keys.length ? html`<ul class="jtv-people" role="list">${keys}</ul>` : html`<p class="kb-sub">${t('mmore.keys_none', 'No music keys yet.')}</p>`}
    <form class="jtv-form" data-mkey-add novalidate>
      <label class="jtv-field"><span>${t('calx.phone_name', 'Name of the phone')}</span>
        <input type="text" class="tz-select-input" name="name" maxlength="64" required></label>
      <div class="jtv-acts"><button type="submit" class="btn-pill-toggle">${t('mmore.make_key', 'Make a music key')}</button></div>
    </form>
    <p class="jtv-said mmore-key" role="status" aria-live="polite" data-mkey-said></p>
    <div class="acc-row"><div class="acc-row-text"><div class="acc-row-title">${own}</div>
      <div class="acc-row-sub">${homeNote}</div></div>
      <input type="checkbox" role="switch" class="jtv-sw" data-mhome aria-label="${own}" ${home.on ? 'checked' : ''}></div>
    <p class="jtv-said" role="status" aria-live="polite" data-mhome-said></p>`;
}

function fillMine(spot, o, http, onState) {
  const draw = (next) => {
    spot.innerHTML = String(mineHtml(next));
  };
  const say = (sel, text, bad = false) => {
    const el = spot.querySelector(sel);
    if (!el) return;
    el.textContent = text;
    el.classList.toggle('is-err', bad);
  };
  const again = async (focus) => {
    const next = await http.get('/api/music/own');
    onState(next);
    draw(next);
    /** @type {HTMLElement | null} */ (spot.querySelector(focus))?.focus();
  };
  draw(o);
  spot.onsubmit = async (e) => {
    const form = /** @type {HTMLFormElement} */ (e.target);
    if (!form.matches?.('[data-mkey-add]')) return;
    e.preventDefault();
    const input = /** @type {HTMLInputElement} */ (form.elements.namedItem('name'));
    const name = input.value.trim();
    if (!name) return say('[data-mkey-said]', t('mmore.need_name', 'Give the phone a name.'), true);
    try {
      const made = await http.post('/api/music/own/keys', { name });
      await again('[data-mkey-add] input');
      say(
        '[data-mkey-said]',
        t('mmore.made', 'Paste this key in the player now; it is not shown again: {key}', { key: made.key })
      );
    } catch (err) {
      say('[data-mkey-said]', failedText(err), true);
    }
  };
  spot.onclick = async (e) => {
    const el = /** @type {HTMLElement} */ (e.target).closest?.('[data-mkey-remove]');
    if (!el) return;
    el.setAttribute('disabled', '');
    try {
      await http.delete(`/api/music/own/keys/${encodeURIComponent(el.dataset.mkeyRemove || '')}`);
      await again('[data-mkey-add] input');
    } catch (err) {
      el.removeAttribute('disabled');
      say('[data-mkey-said]', failedText(err), true);
    }
  };
  spot.onchange = async (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (!el.matches?.('[data-mhome]')) return;
    el.disabled = true;
    try {
      const next = await http.put('/api/music/own/home', { on: el.checked });
      onState(next);
      draw(next);
      /** @type {HTMLElement | null} */ (spot.querySelector('[data-mhome]'))?.focus();
    } catch (err) {
      el.checked = !el.checked;
      el.disabled = false;
      say('[data-mhome-said]', failedText(err), true);
    }
  };
}

/**
 * Draws every spot inside root and wires it. onState(o) hears a new state after a change. http: the API
 * (tests pass their own).
 * @param {ParentNode} root
 * @param {any} o
 * @param {any} [http]
 * @param {(o: any) => void} [onState]
 */
export function fill(root, o, http = api, onState = () => {}) {
  for (const spot of /** @type {NodeListOf<HTMLElement>} */ (root.querySelectorAll('[data-mfold],[data-mmine]'))) {
    if ('mfold' in spot.dataset) {
      if (o.admin) fillFolders(spot, o, http, onState);
    } else if (o.may_use) fillMine(spot, o, http, onState);
  }
}
