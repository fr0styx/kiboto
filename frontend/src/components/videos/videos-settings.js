/**
 * Video settings: everything about Videos on one page, opened by the Settings button at the top right
 * of the Videos window. Two groups, so nobody mistakes a household setting for their own:
 *
 * - For the household: Folders (everyone sees the folders they may open; people who manage Kib add,
 *   read and sort them, videos-library.js), Online details & artwork and Age limits & family (for
 *   administrators, videos-online.js), Sharing at home (DLNA and casting live in Settings →
 *   Network; Watch together starts from the player), and Converting videos (administrators: Use the
 *   graphics chip, videos-gpu.js).
 * - For you: Playback and subtitles (the player's own choices, kept with the account so they follow
 *   the person to every device: player/prefs.js), your own TMDb and OpenSubtitles keys (drawn here by
 *   management/media-online.js; they were in My account until setui-b), your age
 *   limit when an administrator set one, and Watch together.
 *
 * Then Privacy, in plain words, for everyone. A setting that lives in another app is a short row with
 * a button that opens that place, never a copy. GET /api/videos/library (and, for administrators,
 * GET /api/videos/online and /api/videos/ratings) feed it; none of them reads a folder, so opening the
 * page wakes no drive.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { bindLibrary, foldersHtml } from './videos-library.js';
import { bindOnline, limitsHtml, loadOnline, subsHtml, tmdbHtml } from './videos-online.js';
import { loadPrefs, savePrefs, SUB_BGS, SUB_POSITIONS, SUB_SIZES } from '../player/prefs.js';
import { showToast } from '../../toast.js';
import { bindOfflineSettings, capHtml, copiesHtml } from './videos-offline.js';
import { bindGpu, gpuHtml } from './videos-gpu.js';

export const QUALITIES = ['auto', 'original', '1080', '720', 'phone'];

/** Where each "Open" button leads: [Settings section, pane or the card to scroll to]. */
export const PLACES = /** @type {Record<string, [string, string]>} */ ({
  kib: ['mgmt-sec-ai', 'mgmt-pane-ai-index'],
  dlna: ['mgmt-sec-network', 'dlna-card'],
  cast: ['mgmt-sec-network', 'cast-card'],
});

const COUNTRY = () => ({
  US: t('vonl.c_us', 'United States'),
  GB: t('vonl.c_gb', 'United Kingdom'),
  DE: t('vonl.c_de', 'Germany'),
  FR: t('vonl.c_fr', 'France'),
  ES: t('vonl.c_es', 'Spain'),
});

/** The library and, for whoever may set them, the household's online settings and age limits; the
 *  copies to watch offline while they are on (and for administrators, who turn them on). */
export async function loadSettings(get) {
  const lib = (await get('/api/videos/library')) || {};
  const caps = { online: Boolean(lib.can_set_online), limits: Boolean(lib.can_set_limits) };
  const [extra, offline, gpu] = await Promise.all([
    caps.online || caps.limits ? loadOnline(get, caps) : { online: null, ratings: null },
    lib.offline_on || caps.online
      ? Promise.resolve()
          .then(() => get('/api/videos/offline'))
          .catch(() => null)
      : null,
    caps.online
      ? Promise.resolve()
          .then(() => get('/api/videos/gpu'))
          .catch(() => null)
      : null,
  ]);
  return { lib, online: extra.online, ratings: extra.ratings, offline: offline || null, gpu: gpu || null };
}

/** Opens the place in Settings a row points to; false when Settings is not there (tests, sign-out). */
export function openPlace(name, w = /** @type {any} */ (window)) {
  const place = PLACES[name];
  if (!place || typeof w.openManagementSection !== 'function') return false;
  w.openManagementSection(place[0], place[1]);
  return true;
}

function placeButton(name, label) {
  return html`<button type="button" class="btn-pill-toggle is-small" data-vset-place="${name}">${label}</button>`;
}

/** A row for a setting that lives elsewhere: what it is, and a button to it (or none). */
function rowHtml(key, title, text, button = '') {
  return html`<li class="vset-row" data-vset-row="${key}">
    <div class="vset-row-text"><h5 class="vapp-h">${title}</h5><p class="vapp-note is-top">${text}</p></div>
    ${button ? html`<div class="vset-row-act">${button}</div>` : ''}
  </li>`;
}

function sectionHtml(id, title, body) {
  return html`<section class="vset-sec" id="vset-${id}" data-vset-sec="${id}" aria-labelledby="vset-${id}-h" tabindex="-1">
    <h4 class="vset-h" id="vset-${id}-h">${title}</h4>
    <div class="vset-body" data-vset-body="${id}">${body}</div>
  </section>`;
}

function groupHtml(id, title, note, sections) {
  if (!sections.length) return '';
  return html`<div class="vset-group is-${id}" role="group" aria-labelledby="vset-g-${id}">
    <div class="vset-group-head"><h3 class="vset-group-h" id="vset-g-${id}">${title}</h3><p class="vapp-note is-top">${note}</p></div>
    ${sections.map((s) => sectionHtml(s.id, s.title, s.body))}
  </div>`;
}

const watchRow = () =>
  rowHtml(
    'together',
    t('vset.together', 'Watch together'),
    t(
      'vset.together_text',
      'Starts from the Watch together button in the player: each film gets its own link, guests watch and chat, and only the host pauses and seeks. Letting people outside the home join is a switch of each session, for administrators.'
    )
  );

function sharingBody() {
  return html`<ul class="vset-rows" role="list">
    ${rowHtml(
      'dlna',
      t('vset.dlna', 'TVs and consoles at home (DLNA)'),
      t(
        'vset.dlna_text',
        'Kiboto’s media server for TVs on the home network. Off until you turn it on; TVs see only the folders picked there, never hidden, app or encrypted folders.'
      ),
      placeButton('dlna', t('vset.open_network', 'Open in Settings → Network'))
    )}
    ${rowHtml(
      'cast',
      t('vset.cast', 'Cast to TVs and speakers'),
      t(
        'vset.cast_text',
        'Lets the player’s Cast button find Chromecast, DLNA and AirPlay devices at home. Newer Apple TVs are paired there once.'
      ),
      placeButton('cast', t('vset.open_network', 'Open in Settings → Network'))
    )}
    ${watchRow()}
  </ul>`;
}

function familyRow() {
  return rowHtml(
    'family',
    t('vset.family', 'Family lists'),
    t(
      'vset.family_text',
      'Adults make family lists from Home with “New family list…”. Each person sees only the videos in it they may open.'
    ),
    html`<button type="button" class="btn-pill-toggle is-small" data-vapp-go="home">${t('vset.open_home', 'Go to Home')}</button>`
  );
}

/** "Up to PG-13 (United States)" and whether unrated videos show, for the person's own limit. */
export function ownLimitText(lim) {
  if (!lim) return '';
  const rating = t('vonl.up_to', 'Up to {rating}', { rating: lim.rating || `${lim.max_age}+` });
  const where = COUNTRY()[lim.country] || lim.country;
  return lim.unrated
    ? t('vset.limit_unrated', '{limit} ({country}). Videos without a rating show too.', {
        limit: rating,
        country: where,
      })
    : t('vset.limit_rated', '{limit} ({country}). Videos without a rating are hidden.', {
        limit: rating,
        country: where,
      });
}

function yourBody(lib) {
  const rows = [];
  if (lib.adult)
    rows.push(
      html`<li class="vset-row" data-vset-row="accounts"><div class="vset-row-text">
        <h5 class="vapp-h">${t('vset.own_accounts', 'Your own TMDb and OpenSubtitles accounts')}</h5>
        <p class="vapp-note is-top">${t('vset.own_accounts_here', 'Use your own keys for posters and subtitles in the player, instead of or as well as the household’s. Only you use them.')}</p>
        <div data-vset-own-online></div></div></li>`
    );
  if (lib.my_limit)
    rows.push(
      html`<li class="vset-row" data-vset-row="limit"><div class="vset-row-text"><h5 class="vapp-h">${t('vset.your_limit', 'Your age limit')}</h5>
        <p class="vapp-note is-top" data-vset-limit>${ownLimitText(lib.my_limit)} ${t('vset.limit_who', 'An administrator set it; only they can change it.')}</p></div></li>`
    );
  if (lib.adult && !lib.can_set_online) rows.push(watchRow());
  return rows.length ? html`<ul class="vset-rows" role="list">${rows}</ul>` : '';
}

const PREF_NAMES = () => ({
  subSize: {
    s: t('player.size_s', 'Small'),
    m: t('player.size_m', 'Medium'),
    l: t('player.size_l', 'Large'),
    xl: t('player.size_xl', 'Extra large'),
  },
  subBg: {
    shadow: t('player.bg_shadow', 'Shadow'),
    box: t('player.bg_box', 'Dark box'),
    none: t('player.bg_none', 'None'),
  },
  subPos: {
    bottom: t('player.pos_bottom', 'Bottom'),
    raised: t('player.pos_raised', 'Higher'),
    top: t('player.pos_top', 'Top'),
  },
  quality: {
    auto: t('player.q_auto', 'Automatic'),
    original: t('player.q_original', 'Original'),
    1080: '1080p',
    720: '720p',
    phone: t('player.q_phone', 'Phone (small)'),
  },
});

function prefSelect(name, label, values, current) {
  const names = PREF_NAMES()[name];
  return html`<label class="vonl-field is-inline vset-pref"><span>${label}</span>
    <select class="vapp-select" data-vset-pref="${name}">
      ${values.map((v) => html`<option value="${v}" ${String(current) === v ? 'selected' : ''}>${names[v]}</option>`)}
    </select></label>`;
}

/** The person's player choices; p = player/prefs.js loadPrefs(). */
export function playbackHtml(p) {
  return html`<div class="vonl-card">
    <p class="vapp-note is-top">${t('vset.play_note', 'These follow you to every device. The player also remembers the languages, volume and speed you pick last.')}</p>
    <div class="vset-prefs">
      ${prefSelect('subSize', t('vset.sub_size', 'Subtitle size'), SUB_SIZES, p.subSize)}
      ${prefSelect('subBg', t('vset.sub_bg', 'Subtitle background'), SUB_BGS, p.subBg)}
      ${prefSelect('subPos', t('vset.sub_pos', 'Subtitle position'), SUB_POSITIONS, p.subPos)}
      ${prefSelect('quality', t('vset.quality', 'Quality when the NAS converts a video'), QUALITIES, p.quality || 'auto')}
    </div>
    <label class="vonl-check"><input type="checkbox" data-vset-pref="surround" ${p.surround ? 'checked' : ''}> ${t('player.surround', 'Keep surround sound (5.1)')}</label>
    <label class="vonl-check"><input type="checkbox" data-vset-pref="night" ${p.night ? 'checked' : ''}> ${t('vset.night', 'Night mode: quieter loud scenes, clearer voices')}</label>
    <p class="vonl-status" role="status" aria-live="polite" data-vset-pref-said></p>
  </div>`;
}

/** Keeps one player choice (the select's or the box's value) with the person's account. */
export function savePref(el, save = savePrefs) {
  const name = el.dataset.vsetPref || '';
  if (name === 'surround' || name === 'night')
    return save({ [name]: Boolean(/** @type {HTMLInputElement} */ (el).checked) });
  if (name === 'quality') return save({ quality: el.value === 'auto' ? null : el.value });
  return save({ [name]: el.value });
}

/** For administrators, once fpcalc may run here: finding intros (vidcv-f), off until turned on. */
export function introsHtml(ix) {
  return html`<div class="vonl-card">
    <label class="vonl-check"><input type="checkbox" data-vset-intros ${ix.on ? 'checked' : ''}> ${t('vset.intros', 'Find intros in TV shows')}</label>
    <p class="vapp-note is-top">${t('vset.intros_text', 'Kiboto compares the first ten minutes of the episodes of each season, one season at a time and only while their drive is awake, and offers Skip intro where they share an opening. Anyone who may watch an episode can also mark its intro from its page.')}</p>
    <p class="vonl-status" role="status" aria-live="polite" data-vset-intros-said>${ix.on ? t('vset.intros_found', 'Intros found: {n}', { n: ix.found || 0 }) : ''}</p>
  </div>`;
}

/** Turns finding intros on or off from its box; the box goes back when the NAS refuses. */
export async function saveIntros(el, http = api) {
  const said = el.closest('.vonl-card')?.querySelector('[data-vset-intros-said]');
  try {
    await http.put('/api/videos/intros', { on: el.checked });
    if (said) said.textContent = t('vonl.saved', 'Saved.');
  } catch (err) {
    el.checked = !el.checked;
    if (said) said.textContent = /** @type {any} */ (err)?.message || '';
  }
}

/** The person's own way of browsing: Hide spoilers (off unless they turn it on). view = their Videos view. */
export function browseHtml(view) {
  return html`<div class="vonl-card">
    <label class="vonl-check"><input type="checkbox" data-vset-view="spoilers" ${view && view.spoilers ? 'checked' : ''}> ${t('vset.spoilers', 'Hide spoilers: blur the pictures and hide the plots of episodes you have not watched yet')}</label>
    <p class="vonl-status" role="status" aria-live="polite" data-vset-view-said></p>
  </div>`;
}

function privacyBody() {
  const points = [
    t(
      'vset.p_titles',
      'TMDb is sent only the titles and years Kiboto reads from file and folder names, never a file or a path.'
    ),
    t(
      'vset.p_folders',
      'Nothing is written into your video folders: details, pictures and subtitles found online stay in Kiboto’s own data folder.'
    ),
    t(
      'vset.p_drives',
      'Opening Videos and this page wakes no sleeping drive. Folders are read while their drives are awake.'
    ),
    t(
      'vset.p_tvs',
      'TVs at home never see hidden, app or encrypted folders, and a video in an open encrypted folder is never copied to the system disk.'
    ),
  ];
  return html`<ul class="vset-points" role="list">${points.map((p) => html`<li>${p}</li>`)}</ul>`;
}

/** The sections this person sees, in order: [{id, title, body}] per group. */
export function sectionsFor(d) {
  const lib = d.lib || {};
  const house = [{ id: 'folders', title: t('vset.folders', 'Folders'), body: foldersHtml(lib) }];
  if (d.online)
    house.push({
      id: 'online',
      title: t('vset.online', 'Online details and artwork'),
      body: html`<div class="vonl">${tmdbHtml(d.online)}${subsHtml(d.online)}</div>`,
    });
  if (d.ratings)
    house.push({
      id: 'limits',
      title: t('vset.limits', 'Age limits and family'),
      body: html`<div class="vonl">${limitsHtml(d.ratings)}<ul class="vset-rows" role="list">${familyRow()}</ul></div>`,
    });
  if (lib.can_set_online)
    house.push({ id: 'sharing', title: t('vset.sharing', 'Sharing at home'), body: sharingBody() });
  if (lib.can_set_online && lib.intros && lib.intros.ready)
    house.push({ id: 'intros', title: t('player.skip_intro', 'Skip intro'), body: introsHtml(lib.intros) });
  if (d.offline && d.offline.can_set)
    house.push({ id: 'offline', title: t('voff.sec_house', 'Copies to watch offline'), body: capHtml(d.offline) });
  if (d.gpu && d.gpu.chip) house.push({ id: 'gpu', title: t('vgpu.title', 'Converting videos'), body: gpuHtml(d.gpu) });
  const you = [
    { id: 'playback', title: t('vset.playback', 'Playback and subtitles'), body: playbackHtml(d.prefs || loadPrefs()) },
    { id: 'browse', title: t('vset.browsing', 'Browsing'), body: browseHtml(d.view) },
  ];
  if (d.offline && d.offline.enabled)
    you.push({ id: 'saved', title: t('voff.sec_you', 'Saved for offline'), body: copiesHtml(d.offline) });
  const own = yourBody(lib);
  if (own) you.push({ id: 'yours', title: t('vset.yours', 'Your account'), body: own });
  return { house, you };
}

/** The whole page. d = loadSettings()'s {lib, online, ratings}. */
export function settingsHtml(d) {
  const lib = (d && d.lib) || {};
  const { house, you } = sectionsFor(d || {});
  const admin = Boolean(lib.can_set_online || lib.can_set_limits || lib.can_manage);
  const all = [...house, ...you, { id: 'privacy', title: t('vset.privacy', 'Privacy') }];
  return html`<div class="vset">
    <p class="vapp-note is-top vset-intro">${
      admin
        ? t(
            'vset.intro_admin',
            'Household settings apply to everyone and only administrators change them. What is under “For you” is yours alone.'
          )
        : t('vset.intro', 'Whoever runs this NAS sets the household’s part. What is under “For you” is yours alone.')
    }</p>
    <nav class="vset-nav" aria-label="${t('vset.on_page', 'On this page')}" data-i18n-aria-label="vset.on_page">
      ${all.map((s) => html`<button type="button" class="vset-jump" data-vset-jump="${s.id}">${s.title}</button>`)}
    </nav>
    ${groupHtml(
      'house',
      t('vset.house', 'For the household'),
      admin
        ? t('vset.house_note', 'Changes here apply to everyone on this NAS.')
        : t('vset.house_note_ro', 'Set by whoever runs this NAS. You see the folders you may open.'),
      house
    )}
    ${groupHtml('you', t('vset.you', 'For you'), t('vset.you_note', 'Only your account. Nobody else sees or changes these.'), you)}
    ${sectionHtml('privacy', t('vset.privacy', 'Privacy'), privacyBody())}
  </div>`;
}

/** Scrolls the page (only Videos' own content area) to a section and moves focus there. */
export function jumpToSection(body, id) {
  const sec = /** @type {HTMLElement | null} */ (body.querySelector(`[data-vset-sec="${CSS.escape(id)}"]`));
  if (!sec) return false;
  body.scrollTop = Math.max(0, sec.getBoundingClientRect().top - body.getBoundingClientRect().top + body.scrollTop - 8);
  sec.focus({ preventScroll: true });
  return true;
}

/**
 * The page's behaviour inside host.body: the folder buttons and the online settings (their own
 * modules), the "On this page" jumps and the buttons to other places. While Kib reads, only the
 * Folders section is read again, so a key half typed into another section is not lost.
 * host: {body, get, data, reload(), onView?(patch)} (onView keeps a change to the person's Videos
 * view, such as Hide spoilers); returns {destroy()}.
 */
export function bindSettings(host) {
  let lib = /** @type {any} */ (null);
  let alive = true;

  async function reloadFolders() {
    let fresh;
    try {
      fresh = await host.get('/api/videos/library');
    } catch {
      return;
    }
    const box = /** @type {HTMLElement | null} */ (host.body.querySelector('[data-vset-body="folders"]'));
    if (!alive || !fresh || !box) return;
    const had = /** @type {HTMLElement | null} */ (document.activeElement);
    const again = had && box.contains(had) ? focusKey(had) : '';
    box.innerHTML = String(foldersHtml(fresh));
    if (again) /** @type {HTMLElement | null} */ (box.querySelector(again))?.focus();
    lib?.update(fresh);
  }

  lib = bindLibrary({ body: host.body, reload: reloadFolders });
  lib.update(host.data && host.data.lib);
  const online = bindOnline({ body: host.body, reload: host.reload });
  const offline = bindOfflineSettings({ body: host.body, reload: host.reload, say: showToast });
  const gpu = bindGpu({ body: host.body });
  const own = host.body.querySelector('[data-vset-own-online]'); // your own keys (setui-b: from My account)
  if (own)
    import('../management/media-online.js')
      .then((m) => m.installMediaOnline(/** @type {HTMLElement} */ (own)))
      .catch(() => {});

  function onClick(e) {
    const el = /** @type {HTMLElement} */ (e.target).closest?.('[data-vset-jump],[data-vset-place]');
    if (!el || !host.body.contains(el)) return;
    const d = /** @type {HTMLElement} */ (el).dataset;
    if (d.vsetJump) jumpToSection(host.body, d.vsetJump);
    else if (d.vsetPlace) openPlace(d.vsetPlace);
  }

  function onChange(e) {
    const el = /** @type {HTMLSelectElement} */ (e.target);
    if (el.matches?.('[data-vset-view]')) {
      host.onView?.({
        [el.dataset.vsetView || '']: /** @type {HTMLInputElement} */ (/** @type {unknown} */ (el)).checked,
      });
      const said = host.body.querySelector('[data-vset-view-said]');
      if (said) said.textContent = t('vonl.saved', 'Saved.');
      return;
    }
    if (el.matches?.('[data-vset-intros]')) return void saveIntros(/** @type {any} */ (el));
    if (!el.matches?.('[data-vset-pref]')) return;
    savePref(el);
    const said = host.body.querySelector('[data-vset-pref-said]');
    if (said) said.textContent = t('vonl.saved', 'Saved.');
  }

  host.body.addEventListener('click', onClick);
  host.body.addEventListener('change', onChange);
  return {
    destroy() {
      alive = false;
      lib?.destroy();
      online.destroy();
      offline.destroy();
      gpu.destroy();
      host.body.removeEventListener('click', onClick);
      host.body.removeEventListener('change', onChange);
    },
  };
}

/** A selector that finds the same control after the section is drawn again. */
function focusKey(el) {
  for (const name of ['vlibKind', 'vlibRead', 'vlibRemove']) {
    const v = el.dataset?.[name];
    if (v) return `[data-${name.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)}="${CSS.escape(v)}"]`;
  }
  if (el.matches?.('[data-vlib-add]')) return '[data-vlib-add]';
  if (el.matches?.('[data-vlib-read-all]')) return '[data-vlib-read-all]';
  return '';
}
