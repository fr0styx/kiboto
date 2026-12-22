// Kiboto's own music server, music-8: the one-time import from Navidrome and each person's online extras.
// Drawn into the spots music-own.js leaves in Settings › Apps › Music, once its words (their own part,
// musext) have loaded:
// - [data-mimport] (administrators, while the server is on): Bring over from Navidrome. Kiboto copies the
//   installed Navidrome app's database and brings over each person's playlists, stars, play counts and
//   ratings (a person here with the same user name); Navidrome itself is not changed. Says where Navidrome's
//   data is, or why there is none, and what the last import brought over and what it did not find. Safe to
//   run again.
// - [data-mextras] (a person who may use the server, never a kid): Online extras for their own players,
//   off until they turn it on: artist and album notes from MusicBrainz, missing album covers from the
//   Cover Art Archive and lyrics from LRCLIB; only names are sent.
// GET/POST /api/music/own/import, PUT /api/music/own/extras (backend/api/music_own.py).
import { api } from '../api.js';
import { formatDateTime, formatNumber } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import '../styles/music-extras-lazy.css';

await loadTexts('musext');

const POLL_MS = 2000;
const POLL_MAX = 900; // half an hour of looks, then the page stops asking (the import goes on)

/** Why Navidrome's data is not there (or why the import stopped), in the reader's language. */
const REASONS = {
  music_import_not_installed: () =>
    t('mext.r_not_installed', 'Navidrome is not installed, so there is nothing to bring over.'),
  music_import_no_docker: () => t('mext.r_no_docker', 'Docker does not answer, so Navidrome can’t be found.'),
  music_import_no_data: () => t('mext.r_no_data', 'Navidrome’s data folder could not be found.'),
  music_import_no_database: () =>
    t('mext.r_no_database', 'Navidrome has no library yet: its data folder holds no database.'),
  music_import_unreadable: () => t('mext.r_unreadable', 'Kiboto can’t read Navidrome’s database.'),
  music_import_too_big: () => t('mext.r_too_big', 'Navidrome’s database is too large to bring over.'),
  music_import_damaged: () => t('mext.r_damaged', 'The copy of Navidrome’s database could not be read. Try again.'),
  music_import_running: () => t('mext.r_running', 'An import from Navidrome is running already.'),
  music_import_failed: () => t('mext.r_failed', 'The import stopped before it was done. Try again.'),
  music_extras_not_for_kids: () => t('mext.r_kids', 'Online extras are not for kids’ accounts.'),
};
const reasonText = (code, fallback = '') => (REASONS[code] ? REASONS[code]() : fallback);
const failedText = (err) =>
  reasonText(err?.error, t('voff.err_other', 'Could not do that: {error}', { error: err?.message || '' }));

const row = (label, lines, end = '', cls = '') =>
  html`<div class="mus-row ${cls}"><span class="mus-row-text"><span class="mus-row-l">${label}</span>${lines}</span>${end}</div>`;
const line = (text, cls = '') => html`<span class="mus-row-n ${cls}">${text}</span>`;

/** A folder as words: "/mnt/user/appdata/navidrome" reads "appdata › navidrome". */
export function folderWords(path) {
  const parts = String(path || '')
    .split('/')
    .filter(Boolean);
  const from = parts[0] === 'mnt' && parts.length > 2 ? 2 : 0;
  return parts.slice(from).join(' › ');
}

// --- Settings › Apps › Music: Bring over from Navidrome (administrators) -----------------------------

/** One person's line of the last import. */
export function personLine(p) {
  const made = (p.playlists_made || 0) + (p.playlists_updated || 0);
  const bits = [
    t('mext.p_lists', 'Playlists: {n}', { n: formatNumber(made) }),
    t('mext.p_stars', 'Stars: {n}', { n: formatNumber(p.stars || 0) }),
    t('mext.p_plays', 'Play counts: {n}', { n: formatNumber(p.plays || 0) }),
    t('mext.p_ratings', 'Ratings: {n}', { n: formatNumber(p.ratings || 0) }),
  ];
  return bits.join(' · ');
}

/** What the last import did. last = the result. */
function lastHtml(last) {
  const people = (last.people || []).map((p) =>
    row(
      p.name,
      html`${line(personLine(p))}${p.missing ? line(t('mext.p_missing', 'Songs not found here: {n}', { n: formatNumber(p.missing) }), 'is-warn') : ''}${p.playlists_kept || p.playlists_gone ? line(t('mext.p_kept', 'Playlists changed or deleted here since were left as they are: {n}', { n: formatNumber((p.playlists_kept || 0) + (p.playlists_gone || 0)) })) : ''}`
    )
  );
  const m = last.matched || {};
  const nobody = last.nobody || [];
  const missing = last.missing || [];
  const songs = missing.map((s) => html`<li><b>${s.title}</b> · ${s.artist}${s.album ? html` · ${s.album}` : ''}</li>`);
  return html`${row(
    t('mext.last', 'Last brought over {when}', { when: formatDateTime((last.at || 0) * 1000) }),
    html`${line(
      t('mext.matched', 'Songs found by their place: {path} · by their tags: {tags} · not found: {missing}', {
        path: formatNumber(m.path || 0),
        tags: formatNumber(m.tags || 0),
        missing: formatNumber(m.missing || 0),
      })
    )}${people.length ? '' : line(t('mext.no_people', 'Nobody in Navidrome has a user name of a person here.'), 'is-warn')}`
  )}${people}${nobody.length ? row(t('mext.nobody', 'Not brought over'), line(t('mext.nobody_note', 'Navidrome accounts with no person of that user name here: {names}', { names: nobody.join(', ') }))) : ''}${
    songs.length
      ? html`<button type="button" class="mus-row mus-row-btn" aria-expanded="false" aria-controls="mexi-miss" data-mimport-more><span class="mus-row-text"><span class="mus-row-l">${t('mext.missing', 'Songs not found here')}</span><span class="mus-row-n">${t('mext.missing_note', 'These songs’ places in playlists, their stars and their play counts did not come over. Copy the songs into a Music folder, then bring it over again.')}</span></span><span class="mus-chev" aria-hidden="true">›</span></button>
        <div class="mus-pad" id="mexi-miss" hidden><ul class="mexi-miss">${songs}</ul></div>`
      : ''
  }`;
}

/** The section. st = GET /api/music/own/import. */
export function importHtml(st) {
  const running = Boolean(st.running);
  let where;
  if (running) where = line(t('mext.running', 'Bringing it over now. This page shows the result when it is done.'));
  else if (st.found)
    where = line(t('mext.found', 'Navidrome’s data: {folder}', { folder: folderWords(st.folder) }), 'is-ok');
  else where = line(reasonText(st.why, st.message || ''));
  const why = running
    ? html`disabled title="${t('mext.running_btn', 'Kiboto is bringing it over now.')}" data-i18n-title="mext.running_btn"`
    : html`disabled title="${t('mext.not_found_btn', 'Navidrome’s data was not found.')}" data-i18n-title="mext.not_found_btn"`;
  const btn = html`<button type="button" class="vset-btn" data-mimport-go ${running || !st.found ? why : ''}>${t('mext.go', 'Bring over')}</button>`;
  return html`<section class="mus-sec" aria-labelledby="mus-imp-h" data-mimport-sec>
    <h3 class="mus-sec-h" id="mus-imp-h" tabindex="-1">${t('mext.import', 'Bring over from Navidrome')}</h3>
    <div class="mus-group">
      ${row(
        t('mext.what', 'Playlists, stars, play counts and ratings'),
        html`${line(t('mext.what_note', 'For each person whose user name here is the same as in Navidrome. Songs are matched by their place, then by their tags. Kiboto reads a copy; Navidrome itself is not changed.'))}${where}${st.error && !running ? line(reasonText(st.error, ''), 'is-err') : ''}<span class="mus-row-n" role="status" aria-live="polite" data-mimport-said></span>`,
        btn
      )}
      ${st.last ? lastHtml(st.last) : ''}
      ${row(t('mext.again', 'Safe to run again'), line(t('mext.again_note', 'Nothing is brought over twice. Playlists brought over are not shared; their owners can share them in My account › Music.')))}
    </div>
  </section>`;
}

function fillImport(spot, http) {
  let looks = 0;
  const draw = (st) => {
    spot.innerHTML = String(importHtml(st));
  };
  const say = (text, bad = false) => {
    const el = spot.querySelector('[data-mimport-said]');
    if (!el) return;
    el.textContent = text;
    el.classList.toggle('is-err', bad);
  };
  const look = async () => {
    if (!spot.isConnected) return;
    try {
      const st = await http.get('/api/music/own/import');
      draw(st);
      if (st.running && looks++ < POLL_MAX) setTimeout(look, POLL_MS);
      else if (!st.running && looks) {
        say(st.error ? reasonText(st.error, '') : t('mext.done', 'Done. See what came over below.'), Boolean(st.error));
        /** @type {HTMLElement | null} */ (spot.querySelector('#mus-imp-h'))?.focus();
      }
    } catch (err) {
      say(failedText(err), true);
    }
  };
  spot.onclick = async (e) => {
    const el = /** @type {HTMLElement} */ (e.target).closest?.('[data-mimport-go],[data-mimport-more]');
    if (!el) return;
    if ('mimportMore' in el.dataset) {
      const open = el.getAttribute('aria-expanded') !== 'true';
      el.setAttribute('aria-expanded', String(open));
      spot.querySelector('#mexi-miss')?.toggleAttribute('hidden', !open);
      return;
    }
    el.setAttribute('disabled', '');
    try {
      draw(await http.post('/api/music/own/import', {}));
      looks = 1;
      setTimeout(look, POLL_MS);
    } catch (err) {
      el.removeAttribute('disabled');
      say(failedText(err), true);
    }
  };
  spot.innerHTML = String(
    html`<section class="mus-sec" aria-labelledby="mus-imp-h"><h3 class="mus-sec-h" id="mus-imp-h">${t('mext.import', 'Bring over from Navidrome')}</h3></section>`
  );
  return http
    .get('/api/music/own/import')
    .then((st) => {
      draw(st);
      if (st.running) setTimeout(look, POLL_MS);
    })
    .catch(() => {
      spot.innerHTML = '';
    });
}

// --- Settings › Apps › Music: online extras (each person, never a kid) ------------------------------

/** The section. o = GET /api/music/own. */
export function extrasHtml(o) {
  const label = t('mext.extras_l', 'Online extras for my players');
  return html`<section class="mus-sec" aria-labelledby="mus-ext-h" data-mextras-sec>
    <h3 class="mus-sec-h" id="mus-ext-h">${t('mext.extras', 'Online extras')}</h3>
    <div class="mus-group">
      ${row(
        label,
        html`${line(t('mext.extras_note', 'Artist and album notes from MusicBrainz, covers for albums without one from the Cover Art Archive, and lyrics from LRCLIB, in your own players.'))}${line(o.extras ? t('mext.extras_on', 'On for you.') : t('mext.extras_off', 'Off: your players get only what is in your music.'), o.extras ? 'is-ok' : '')}<span class="mus-row-n" role="status" aria-live="polite" data-mextras-said></span>`,
        html`<input type="checkbox" role="switch" class="jtv-sw" data-mextras-switch aria-label="${label}" ${o.extras ? 'checked' : ''}>`
      )}
      ${row(t('mext.sent', 'What is sent'), line(t('mext.sent_note', 'Only artist, album and song names. Never your name, your files or where they are, and nothing about music in your own folder. Answers are kept on this Kiboto, so each is asked once. Not for kids.')))}
    </div>
  </section>`;
}

function fillExtras(spot, o, http, onState) {
  const draw = (next) => {
    spot.innerHTML = String(extrasHtml(next));
  };
  draw(o);
  spot.onchange = async (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (!el.matches?.('[data-mextras-switch]')) return;
    const on = el.checked;
    el.disabled = true;
    try {
      const next = await http.put('/api/music/own/extras', { on });
      onState(next);
      draw(next);
      /** @type {HTMLElement | null} */ (spot.querySelector('[data-mextras-switch]'))?.focus();
    } catch (err) {
      el.checked = !on;
      el.disabled = false;
      const said = spot.querySelector('[data-mextras-said]');
      if (said) {
        said.textContent = failedText(err);
        said.classList.add('is-err');
      }
    }
  };
}

/**
 * Draws every spot inside root and wires it. onState(o) hears a new state after a change. http: the API
 * (tests pass their own). Resolves once the import's state is drawn.
 * @param {ParentNode} root
 * @param {any} o
 * @param {any} [http]
 * @param {(o: any) => void} [onState]
 */
export function fill(root, o, http = api, onState = () => {}) {
  const waits = [];
  for (const spot of /** @type {NodeListOf<HTMLElement>} */ (root.querySelectorAll('[data-mimport],[data-mextras]'))) {
    if ('mimport' in spot.dataset) {
      if (o.admin) waits.push(fillImport(spot, http));
    } else if (o.may_extras) fillExtras(spot, o, http, onState);
  }
  return Promise.all(waits);
}
