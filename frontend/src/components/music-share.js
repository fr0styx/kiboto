// Kiboto's own music server, music-7: shared household playlists. Drawn into the spots music-own.js leaves,
// once its words (their own part, musplist) have loaded:
// - My account › Music ([data-mplists], while the server is on and the person may use it): the person's own
//   playlists (made in a player), each with a switch that shares it with the household (off until they
//   turn it on). Everyone else then sees it in their player, read only, with only the songs their own folder
//   rights let them hear.
// - Settings › Apps › Music ([data-mplshared], administrators, while the server is on): the playlists people
//   share, by name and owner only (never a song, a count or a cover), each with "Stop sharing".
// What each person's own players play now (getNowPlaying) is told to players only; nothing is drawn here.
// PUT /api/music/own/playlists/{id} (backend/api/music_own.py).
import { api } from '../api.js';
import { formatNumber } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import '../styles/music-share-lazy.css';

await loadTexts('musplist');

const failedText = (err) => t('voff.err_other', 'Could not do that: {error}', { error: err?.message || '' });

const row = (label, lines, end = '') =>
  html`<div class="mus-row"><span class="mus-row-text"><span class="mus-row-l">${label}</span>${lines}</span>${end}</div>`;
const line = (text) => html`<span class="mus-row-n">${text}</span>`;

/** Shows what happened in a spot's status line (bad: in the error colour). */
function say(spot, sel, text, bad = false) {
  const el = spot.querySelector(sel);
  if (!el) return;
  el.textContent = text;
  el.classList.toggle('is-err', bad);
}

// --- Settings › Apps › Music: the shared playlists (administrators) --------------------------------

/** The section. o = GET /api/music/own. */
export function sharedHtml(o) {
  const lists = o.shared_playlists || [];
  const stop = t('mplist.stop', 'Stop sharing');
  const rows = lists.map((p) =>
    row(
      p.name,
      line(t('mplist.by', 'Shared by {owner}', { owner: p.owner })),
      html`<button type="button" class="vset-btn" data-mplist-stop="${p.id}" aria-label="${`${stop}: ${p.name}`}">${stop}</button>`
    )
  );
  const how = t(
    'mplist.how_note',
    'People share their own playlists in My account › Music or in their player. Everyone else hears only the songs their own folder rights let them hear, and only the owner changes a playlist.'
  );
  return html`<section class="mus-sec" aria-labelledby="mus-plist-h" data-mplist-sec>
    <h3 class="mus-sec-h" id="mus-plist-h" tabindex="-1">${t('mplist.title', 'Shared playlists')}</h3>
    <div class="mus-group">
      ${rows}
      ${row(
        lists.length ? t('mplist.how', 'How sharing works') : t('mplist.none', 'No shared playlists yet'),
        html`${line(how)}<span class="mus-row-n" role="status" aria-live="polite" data-mplist-said></span>`
      )}
    </div>
  </section>`;
}

function fillShared(spot, o, http, onState) {
  const draw = (next) => {
    spot.innerHTML = String(sharedHtml(next));
  };
  draw(o);
  spot.onclick = async (e) => {
    const el = /** @type {HTMLElement} */ (e.target).closest?.('[data-mplist-stop]');
    if (!el) return;
    el.setAttribute('disabled', '');
    try {
      const next = await http.put(`/api/music/own/playlists/${encodeURIComponent(el.dataset.mplistStop || '')}`, {
        shared: false,
      });
      onState(next);
      draw(next);
      say(spot, '[data-mplist-said]', t('mplist.stopped', 'Stopped sharing. Its owner keeps the playlist.'));
      /** @type {HTMLElement | null} */ (spot.querySelector('[data-mplist-stop]') || spot.querySelector('h3'))?.focus();
    } catch (err) {
      el.removeAttribute('disabled');
      say(spot, '[data-mplist-said]', failedText(err), true);
    }
  };
}

// --- My account › Music: the person's own playlists ------------------------------------------------

/** The person's part. o = GET /api/music/own. */
export function listsHtml(o) {
  const lists = o.playlists || [];
  const rows = lists.map(
    (p) => html`<li class="jtv-person"><div class="vset-line"><span class="vset-l"><b>${p.name}</b></span>
      <span class="vset-val">${t('mplist.songs', 'Songs: {n}', { n: formatNumber(p.songs || 0) })} · ${p.shared ? t('mplist.on', 'Shared with the household') : t('mplist.off', 'Only you')}</span>
      <input type="checkbox" role="switch" class="jtv-sw" data-mplist-own="${p.id}" aria-label="${t('mplist.share_for', 'Share with the household: {name}', { name: p.name })}" ${p.shared ? 'checked' : ''}></div></li>`
  );
  return html`<div class="acc-row"><div class="acc-row-text"><div class="acc-row-title">${t('mplist.mine', 'My playlists')}</div>
      <div class="acc-row-sub">${t('mplist.mine_note', 'Playlists you make in a player. Share one and everyone at home sees it in their player, read only, with only the songs their own folder rights let them hear.')}</div></div></div>
    ${rows.length ? html`<ul class="jtv-people" role="list">${rows}</ul>` : html`<p class="kb-sub">${t('mplist.mine_none', 'No playlists yet. Make one in your player and it shows up here.')}</p>`}
    <p class="jtv-said" role="status" aria-live="polite" data-mplists-said></p>`;
}

function fillLists(spot, o, http, onState) {
  const draw = (next) => {
    spot.innerHTML = String(listsHtml(next));
  };
  draw(o);
  spot.onchange = async (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (!el.matches?.('[data-mplist-own]')) return;
    const id = el.dataset.mplistOwn || '';
    const shared = el.checked;
    el.disabled = true;
    try {
      const next = await http.put(`/api/music/own/playlists/${encodeURIComponent(id)}`, { shared });
      onState(next);
      draw(next);
      say(
        spot,
        '[data-mplists-said]',
        shared
          ? t('mplist.shared', 'Shared. Everyone else sees it with only the songs they may hear.')
          : t('mplist.unshared', 'No longer shared. Only you see it.')
      );
      /** @type {HTMLElement | null} */ (spot.querySelector(`[data-mplist-own="${CSS.escape(id)}"]`))?.focus();
    } catch (err) {
      el.checked = !shared;
      el.disabled = false;
      say(spot, '[data-mplists-said]', failedText(err), true);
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
  for (const spot of /** @type {NodeListOf<HTMLElement>} */ (
    root.querySelectorAll('[data-mplshared],[data-mplists]')
  )) {
    if ('mplshared' in spot.dataset) {
      if (o.admin) fillShared(spot, o, http, onState);
    } else if (o.may_use) fillLists(spot, o, http, onState);
  }
}
