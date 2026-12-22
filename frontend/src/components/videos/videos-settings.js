/**
 * Video settings (the VideosSettings board): opened by the gear at the top right of the Videos
 * window, a page of its own with the house settings header (Back, Settings, For me | Household,
 * "Changes save at once", the library's state and Find a setting), then two parts as cards in a grid:
 *
 * - For me, only the person's own: Subtitles (size, background, position, and how styled subtitles
 *   show), Playback (quality, surround, night mode, skipping intros by themselves), Browsing and
 *   offline (Hide spoilers, their copies to watch offline) and Your account (their age limit when an
 *   administrator set one, their own TMDb and OpenSubtitles keys, drawn by management/media-online.js).
 *   The player's choices are kept with the account, so they follow the person (player/prefs.js).
 * - Household, the same for everyone: Folders (everyone sees the folders they may open; people who
 *   manage Kib add, read and sort them, videos-library.js), Online details and Age limits and family
 *   (administrators, videos-online.js), Converting videos (videos-gpu.js), Skip intro (finding intros
 *   by comparing episodes, on unless an administrator turned it off) and Sharing at home (Watch
 *   together, DLNA and casting, which live in Settings → Network, and the room for offline copies),
 *   and TV for adults: Jellyfin on Kiboto's library for the TV apps (videos-tv.js, mkt-i), and Music on
 *   your phone: a line to Music's own settings (Settings › Apps › Music, music-settings.js), where
 *   Kiboto's own music server and Navidrome are set.
 *   "What Videos sends and keeps" opens the privacy points with TMDb's and TVmaze's credits.
 *
 * A setting that lives in another app is a line with a link to that place, never a copy.
 * GET /api/videos/library (and, for administrators, the online settings, age limits, the graphics
 * chip, DLNA and casting) feed it; none of them reads a folder, so opening the page wakes no drive.
 */
import { api } from '../../api.js';
import { formatBytes, formatNumber } from '../../format.js';
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { bindLibrary, foldersHtml, readingText } from './videos-library.js';
import { bindOnline, limitsHtml, loadOnline, onlineHtml } from './videos-online.js';
import { loadPrefs, savePrefs, SUB_BGS, SUB_POSITIONS, SUB_SIZES, SUB_STYLES } from '../player/prefs.js';
import { showToast } from '../../toast.js';
import { bindOfflineSettings, copiesHtml, roomHtml } from './videos-offline.js';
import { bindGpu, gpuHtml } from './videos-gpu.js';
import { card, line, newBadge, plainLine, toggleButton } from './videos-set-parts.js';
import { bindTv, tvHtml } from './videos-tv.js';

export const QUALITIES = ['auto', 'original', '1080', '720', 'phone'];

/** Where each link leads: [Settings section, pane or the card to scroll to]. */
export const PLACES = /** @type {Record<string, [string, string]>} */ ({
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

const quiet = (get, url) =>
  Promise.resolve()
    .then(() => get(url))
    .catch(() => null);

/** The library and, for whoever may set them, the household's online settings, age limits, the
 *  graphics chip and whether DLNA and casting are on; the copies to watch offline while they are on
 *  (and for administrators, who give them room); for adults, whether their own keys are set. */
export async function loadSettings(get) {
  const lib = (await get('/api/videos/library')) || {};
  const caps = { online: Boolean(lib.can_set_online), limits: Boolean(lib.can_set_limits) };
  const [extra, offline, gpu, dlna, cast, own, tv] = await Promise.all([
    caps.online || caps.limits ? loadOnline(get, caps) : { online: null, ratings: null },
    lib.offline_on || caps.online ? quiet(get, '/api/videos/offline') : null,
    caps.online ? quiet(get, '/api/videos/gpu') : null,
    caps.online ? quiet(get, '/api/dlna') : null,
    caps.online ? quiet(get, '/api/cast/settings') : null,
    lib.adult ? quiet(get, '/api/media/online') : null,
    lib.adult ? quiet(get, '/api/videos/tv') : null, // Jellyfin on the TV (mkt-i): adults
  ]);
  const on = (x) => (x && typeof x.enabled === 'boolean' ? x.enabled : null);
  return {
    lib,
    online: extra.online,
    ratings: extra.ratings,
    offline: offline || null,
    gpu: gpu || null,
    net: { dlna: on(dlna), cast: on(cast) },
    ownKeys: Boolean(own && ((own.tmdb && own.tmdb.key_set) || (own.opensubtitles && own.opensubtitles.key_set))),
    tv: tv || null,
    music: Boolean(lib.adult), // a line to Settings › Apps › Music (adults)
  };
}

/** Opens the place in Settings a link points to; false when Settings is not there (tests, sign-out). */
export function openPlace(name, w = /** @type {any} */ (window)) {
  const place = PLACES[name];
  if (!place || typeof w.openManagementSection !== 'function') return false;
  w.openManagementSection(place[0], place[1]);
  return true;
}

/** A switch; attr: its data attribute, written here (never text from the API). */
const sw = (attr, on) =>
  html`<input type="checkbox" role="switch" class="vset-sw" ${raw(attr)} ${on ? 'checked' : ''}>`;

/** Music on your phone: set in Music's own settings (Settings › Apps › Music), a dialog over this page. */
export function musicLine() {
  const where = [t('mgmt.title', 'Settings'), t('setx.apps', 'Apps'), t('catalog.sf_music', 'Music')].join(' › ');
  return plainLine(
    t('mown.title', 'Kiboto’s own music server'),
    '',
    html`<button type="button" class="vset-link" data-vset-place="music">${where}<span aria-hidden="true">›</span></button>`
  );
}

/** "On · Network ›" for DLNA and casting: their state and a link to where they are set. */
function placeLink(name, on) {
  const said =
    on == null
      ? t('mgmt.sidebar_network', 'Network')
      : on
        ? t('vsg.on_net', 'On · Network')
        : t('vsg.off_net', 'Off · Network');
  return html`<button type="button" class="vset-link" data-vset-place="${name}">${said}<span aria-hidden="true">›</span></button>`;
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

function prefSelect(name, values, current) {
  const names = PREF_NAMES()[name];
  return html`<select class="vapp-select vset-select" data-vset-pref="${name}">
      ${values.map((v) => html`<option value="${v}" ${String(current) === v ? 'selected' : ''}>${names[v]}</option>`)}
    </select>`;
}

/** Subtitles: size, background and position side by side, then how styled subtitles show. */
export function subtitlesHtml(p) {
  const pick = (name, label, values) =>
    html`<label class="vset-pick"><span>${label}</span>${prefSelect(name, values, p[name])}</label>`;
  const style = SUB_STYLES.includes(p.subStyle) ? p.subStyle : 'made';
  const styleNames = {
    made: t('vsg.style_made', 'As the film made them'),
    mine: t('vsg.style_mine', 'In my style'),
  };
  return html`<div class="vset-trio">
      ${pick('subSize', t('vsg.size', 'Size'), SUB_SIZES)}
      ${pick('subBg', t('vsg.background', 'Background'), SUB_BGS)}
      ${pick('subPos', t('player.position', 'Position'), SUB_POSITIONS)}
    </div>
    <div class="vset-stack" role="radiogroup" aria-labelledby="vset-style-l">
      <span class="vset-l" id="vset-style-l"><b>${t('vsg.styled', 'Styled subtitles')}${newBadge()}</b></span>
      <span class="vset-seg">${SUB_STYLES.map(
        (s) =>
          html`<label class="vset-seg-o"><input type="radio" name="vset-substyle" value="${s}" data-vset-pref="subStyle" ${s === style ? 'checked' : ''}><span>${styleNames[s]}</span></label>`
      )}</span>
    </div>`;
}

/** Playback: quality when converting, surround, night mode, skipping intros by themselves and all
 *  audio tracks in one stream. */
export function playbackHtml(p) {
  return html`${line(t('vsg.quality', 'Quality when converting'), '', prefSelect('quality', QUALITIES, p.quality || 'auto'))}
    ${line(t('player.surround', 'Keep surround sound (5.1)'), '', sw('data-vset-pref="surround"', p.surround))}
    ${line(t('vsg.night', 'Night mode: clearer voices'), '', sw('data-vset-pref="night"', p.night))}
    ${line(t('vsg.autoskip', 'Skip intros by themselves'), '', sw('data-vset-pref="autoSkip"', p.autoSkip), newBadge())}
    ${line(
      t('vsg.all_audio', 'All audio tracks in one stream'),
      t('vsg.all_audio_note', 'When this Kiboto converts a video, a new sound track starts at once.'),
      sw('data-vset-pref="allAudio"', p.allAudio),
      newBadge()
    )}`;
}

/** Keeps one player choice (the select's, the switch's or the chosen radio's value) with the account. */
export function savePref(el, save = savePrefs) {
  const name = el.dataset.vsetPref || '';
  if (name === 'surround' || name === 'night' || name === 'autoSkip' || name === 'allAudio')
    return save({ [name]: Boolean(/** @type {HTMLInputElement} */ (el).checked) });
  if (name === 'quality') return save({ quality: el.value === 'auto' ? null : el.value });
  return save({ [name]: el.value });
}

/** For administrators, once fpcalc may run here: finding intros by comparing episodes. */
export function introsHtml(ix) {
  return html`${line(
    t('vsg.intros', 'Find intros by comparing episodes'),
    t('vsg.intros_note', 'Only while their drive is awake. Anyone can also mark one by hand in the player.'),
    sw('data-vset-intros', ix.on)
  )}
    <p class="vset-said" role="status" aria-live="polite" data-vset-intros-said>${ix.on ? t('vset.intros_found', 'Intros found: {n}', { n: ix.found || 0 }) : ''}</p>`;
}

/** Turns finding intros on or off from its switch; the switch goes back when the NAS refuses. */
export async function saveIntros(el, http = api) {
  const said = el.closest('[data-vset-sec]')?.querySelector('[data-vset-intros-said]');
  try {
    await http.put('/api/videos/intros', { on: el.checked });
    if (said) said.textContent = t('vonl.saved', 'Saved.');
  } catch (err) {
    el.checked = !el.checked;
    if (said) said.textContent = /** @type {any} */ (err)?.message || '';
  }
}

/** Browsing (Hide spoilers, off unless turned on; view = their Videos view) and, while copies to
 *  watch offline are on, the person's copies behind Manage. */
export function browseHtml(view, offline) {
  const copies = offline && offline.enabled ? offline.copies || [] : null;
  const bytes = (copies || []).reduce((n, c) => n + (c.bytes || 0), 0);
  return html`${line(
    t('vshow.hide_spoilers', 'Hide spoilers'),
    t('vsg.spoilers_note', 'Of episodes you haven’t seen.'),
    sw('data-vset-view="spoilers"', view && view.spoilers)
  )}
    ${
      copies
        ? html`<div class="vset-rule"></div>
          ${plainLine(
            t('voff.sec_you', 'Saved for offline'),
            t('vsg.copies', 'Phone copies: {n} · {size}', {
              n: copies.length,
              size: formatBytes(bytes, { decimals: 1 }),
            }),
            toggleButton('vset-copies', html`${t('vsg.manage', 'Manage')}<span aria-hidden="true">›</span>`)
          )}
          <div class="vset-more" id="vset-copies" hidden>${copiesHtml(offline)}</div>`
        : ''
    }`;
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

/** Your account: the age limit an administrator set (or none), and an adult's own keys. */
function yourHtml(lib, ownKeys) {
  const lim = lib.my_limit;
  const limit = plainLine(
    t('vset.your_limit', 'Your age limit'),
    lim ? `${ownLimitText(lim)} ${t('vset.limit_who', 'An administrator set it; only they can change it.')}` : '',
    html`<span class="vset-val" data-vset-limit>${lim ? t('vonl.up_to', 'Up to {rating}', { rating: lim.rating || `${lim.max_age}+` }) : t('vonl.no_limit', 'No limit')}</span>`
  );
  if (!lib.adult) return limit;
  return html`${limit}<div class="vset-rule"></div>
    ${plainLine(
      t('vsg.own_keys', 'My own TMDb and subtitle keys'),
      t('vsg.own_note', 'Only you use them.'),
      toggleButton('vset-own', ownKeys ? t('myac.change', 'Change') : t('vsg.add', 'Add…'), 'vset-btn')
    )}
    <div class="vset-more" id="vset-own" hidden data-vset-own-online></div>`;
}

/** Sharing at home: Watch together, DLNA and casting (links to Network) and the room for copies. */
function sharingHtml(d) {
  const lib = d.lib || {};
  const together = plainLine(
    t('vset.together', 'Watch together'),
    t('vsg.together_note', 'Starts from its button in the player.'),
    ''
  );
  const net = d.net || {};
  // the room for copies goes with whoever may set it (the NAS says so), DLNA and casting with the online keys
  const room = d.offline && d.offline.can_set ? roomHtml(d.offline) : '';
  if (!lib.can_set_online) return html`${lib.adult ? together : ''}${room}`;
  return html`${together}
    ${plainLine(t('vsg.dlna', 'TVs and consoles (DLNA)'), '', placeLink('dlna', net.dlna))}
    ${plainLine(t('vsg.cast', 'Cast to TVs'), '', placeLink('cast', net.cast))}
    ${room}`;
}

function familyHtml(r) {
  return html`${limitsHtml(r)}
    <button type="button" class="vset-link" data-vapp-go="home">${t('vsg.family', 'Family lists: made from Home')}<span aria-hidden="true">›</span></button>`;
}

/** The cards this person sees, in order: [{id, title, body, col, badge?}] per part. A card's col is
 *  its column of the grid (cards of one column stack). */
export function sectionsFor(d) {
  const lib = d.lib || {};
  const p = d.prefs || loadPrefs();
  const offlineOn = Boolean(d.offline && d.offline.enabled);
  const you = [
    { id: 'subtitles', col: 0, title: t('video.subtitles', 'Subtitles'), body: subtitlesHtml(p) },
    { id: 'playback', col: 1, title: t('vsg.playback', 'Playback'), body: playbackHtml(p) },
    {
      id: 'browse',
      col: 2,
      title: offlineOn ? t('vsg.browse_offline', 'Browsing and offline') : t('vset.browsing', 'Browsing'),
      body: browseHtml(d.view, d.offline),
    },
    { id: 'yours', col: 3, title: t('vset.yours', 'Your account'), body: yourHtml(lib, d.ownKeys) },
  ];
  const house = [{ id: 'folders', col: 0, title: t('vset.folders', 'Folders'), body: foldersHtml(lib) }];
  if (d.online)
    house.push({ id: 'online', col: 1, title: t('vsg.online', 'Online details'), body: onlineHtml(d.online) });
  if (d.gpu && d.gpu.chip)
    house.push({ id: 'gpu', col: 2, title: t('vgpu.title', 'Converting videos'), body: gpuHtml(d.gpu) });
  if (lib.can_set_online && lib.intros && lib.intros.ready)
    house.push({
      id: 'intros',
      col: 2,
      title: t('player.skip_intro', 'Skip intro'),
      badge: newBadge(),
      body: introsHtml(lib.intros),
    });
  if (d.ratings)
    house.push({ id: 'limits', col: 3, title: t('vset.limits', 'Age limits and family'), body: familyHtml(d.ratings) });
  if (lib.adult || lib.can_set_online || (d.offline && d.offline.can_set))
    house.push({ id: 'sharing', col: 3, title: t('vset.sharing', 'Sharing at home'), body: sharingHtml(d) });
  if (d.tv) house.push({ id: 'tv', col: 2, title: t('actdev.tv', 'TV'), body: tvHtml(d.tv), badge: newBadge() });
  if (d.music)
    house.push({
      id: 'music',
      col: 2,
      title: t('mph.title', 'Music on your phone'),
      body: musicLine(),
    });
  return { house, you };
}

function gridHtml(cards) {
  const cols = [0, 1, 2, 3].map((c) => cards.filter((s) => s.col === c)).filter((c) => c.length);
  return html`<div class="vset-grid">${cols.map(
    (c) => html`<div class="vset-col">${c.map((s) => card(s.id, s.title, s.body, s.badge || ''))}</div>`
  )}</div>`;
}

function privacyHtml(d) {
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
      'Opening Cinema and this page wakes no sleeping drive. Folders are read while their drives are awake.'
    ),
    t(
      'vset.p_tvs',
      'TVs at home never see hidden, app or encrypted folders, and a video in an open encrypted folder is never copied to the system disk.'
    ),
  ];
  const tvmaze = Boolean(d.online && d.online.tmdb && d.online.tmdb.tvmaze);
  return html`<div class="vset-privacy" id="vset-privacy" data-vset-sec="privacy" hidden>
    <ul class="vset-points" role="list">${points.map((p) => html`<li>${p}</li>`)}</ul>
    <p class="vset-n">${t('vmeta.credit', 'Details and pictures from TMDb. This product uses the TMDB API but is not endorsed or certified by TMDB.')}${tvmaze ? html` ${t('vonl.tvmaze_credit', 'Episode names from TVmaze (CC BY-SA).')}` : ''}</p>
  </div>`;
}

/** The header's pill: what Kib does now, or how many folders and videos the library holds. */
export function pillText(lib) {
  const r = lib.reading || {};
  if (r.active || r.waiting) return readingText(lib);
  const folders = lib.folders || [];
  const videos = folders.reduce((n, f) => n + (f.count || 0), 0);
  // the plural's # is the bare number: shown with the reader's digit grouping (1,240)
  const many = (n, words) => words.replace(String(n), formatNumber(n));
  return `${many(folders.length, t('offsite.folders_n', '{n, plural, one {# folder} other {# folders}}', { n: folders.length }))} · ${many(
    videos,
    t('vapp.count', '{n, plural, one {# video} other {# videos}}', { n: videos })
  )}`;
}

function headHtml(lib) {
  const r = lib.reading || {};
  const part = (id, label, on) =>
    html`<button type="button" class="vset-part-b" data-vset-part="${id}" aria-pressed="${on ? 'true' : 'false'}">${label}</button>`;
  return html`<div class="vset-head">
    <button type="button" class="vset-back" data-vset-back aria-label="${t('vset.back', 'Back to videos')}" data-i18n-aria-label="vset.back" title="${t('vset.back', 'Back to videos')}" data-i18n-title="vset.back"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 18l-6-6 6-6"/></svg></button>
    <h3 class="vset-title">${t('mgmt.title', 'Settings')}</h3>
    <div class="vset-parts" role="group" aria-label="${t('vset.title', 'Cinema settings')}" data-i18n-aria-label="vset.title">${part('me', t('setb.for_me', 'For me'), true)}${part('house', t('setb.household', 'Household'), false)}</div>
    <span class="vset-saves"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12l5 5 9-10"/></svg>${t('kibs2.saves', 'Changes save at once')}</span>
    <span class="vset-grow"></span>
    <span class="vset-pill${r.active ? ' is-reading' : r.waiting ? ' is-waiting' : ''}" role="status" aria-live="polite" data-vset-pill>${pillText(lib)}</span>
    <label class="vset-find"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-search" /></svg><input type="search" data-vset-find placeholder="${t('kibs2.find', 'Find a setting')}" aria-label="${t('kibs2.find', 'Find a setting')}" data-i18n-aria-label="kibs2.find"></label>
  </div>`;
}

/** The whole page. d = loadSettings()'s {lib, online, ratings, offline, gpu, net, ownKeys}. */
export function settingsHtml(d) {
  const lib = (d && d.lib) || {};
  const { house, you } = sectionsFor(d || {});
  const admin = Boolean(lib.can_set_online || lib.can_set_limits || lib.can_manage);
  return html`<div class="vset">
    ${headHtml(lib)}
    <section class="vset-part is-me" id="vset-me" aria-labelledby="vset-me-h">
      <div class="vset-part-head"><h3 id="vset-me-h">${t('setb.for_me', 'For me')}</h3><small>${t('actv.for_me_sub', 'Only your account. Follows you to every device.')}</small></div>
      ${gridHtml(you)}
    </section>
    <section class="vset-part is-house" id="vset-house" aria-labelledby="vset-house-h">
      <div class="vset-part-head"><h3 id="vset-house-h">${t('setb.household', 'Household')}</h3><small>${
        admin
          ? t('actv.household_sub', 'Applies to everyone. Only administrators can change these.')
          : t('vset.house_note_ro', 'Set by whoever runs this Kiboto. You see the folders you may open.')
      }</small>
        ${toggleButton('vset-privacy', html`${t('vsg.privacy', 'What Cinema sends and keeps')}<span aria-hidden="true">›</span>`)}</div>
      ${privacyHtml(d || {})}
      ${gridHtml(house)}
    </section>
  </div>`;
}

/** Scrolls the page (only Videos' own content area) to a part or card and moves focus there. */
export function jumpToSection(body, id) {
  const sec = /** @type {HTMLElement | null} */ (
    body.querySelector(`[data-vset-sec="${CSS.escape(id)}"], #vset-${CSS.escape(id)}`)
  );
  if (!sec) return false;
  const head = /** @type {HTMLElement | null} */ (body.querySelector('.vset-head'));
  const top = sec.getBoundingClientRect().top - body.getBoundingClientRect().top + body.scrollTop;
  body.scrollTop = Math.max(0, top - (head ? head.offsetHeight : 0) - 8);
  if (!sec.hasAttribute('tabindex')) sec.setAttribute('tabindex', '-1');
  sec.focus({ preventScroll: true });
  return true;
}

/**
 * Find a setting: cards whose words do not match are left out (A11-UX-19: dimmed ones stayed focusable
 * but could not be read); the first that does is shown. Words nothing matches leave all shown.
 */
export function findSetting(body, words) {
  const q = String(words || '')
    .trim()
    .toLowerCase();
  let first = /** @type {HTMLElement | null} */ (null);
  const all = [...body.querySelectorAll('.vset-card')];
  const hits = all.filter((el) => !q || (el.textContent || '').toLowerCase().includes(q));
  all.forEach((el) => {
    el.classList.toggle('is-dim', hits.length > 0 && !hits.includes(el));
    if (q && !first && hits.includes(el)) first = /** @type {HTMLElement} */ (el);
  });
  /** @type {HTMLElement | null} */ (first)?.scrollIntoView?.({ block: 'nearest' });
  return first;
}

/** Shows or hides the part a toggle button names; the person's own keys are drawn the first time. */
function toggle(body, btn) {
  const box = /** @type {HTMLElement | null} */ (body.querySelector(`#${CSS.escape(btn.dataset.vsetToggle || '')}`));
  if (!box) return;
  box.hidden = !box.hidden;
  btn.setAttribute('aria-expanded', box.hidden ? 'false' : 'true');
  if (!box.hidden && box.matches('[data-vset-own-online]'))
    import('../management/media-online.js').then((m) => m.installMediaOnline(box)).catch(() => {});
}

/**
 * The page's behaviour inside host.body: the folder, online, offline and graphics chip parts (their
 * own modules), Back, the two parts of the header, Find a setting, the toggles and the links to
 * other places. While Kib reads, only the Folders card and the header's pill are read again, so a
 * key half typed into another card is not lost.
 * host: {body, get, data, reload(), back?(), onView?(patch)} (onView keeps a change to the person's
 * Videos view, such as Hide spoilers); returns {destroy()}.
 */
export function bindSettings(host) {
  let lib = /** @type {any} */ (null);
  let alive = true;
  // a focused control scrolls into view below the sticky head, not under it (A11-UX-20)
  const head = /** @type {HTMLElement | null} */ (host.body.querySelector('.vset-head'));
  if (head?.offsetHeight) host.body.style.scrollPaddingTop = `${head.offsetHeight}px`;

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
    const pill = host.body.querySelector('[data-vset-pill]');
    if (pill) pill.textContent = pillText(fresh);
    if (again) /** @type {HTMLElement | null} */ (box.querySelector(again))?.focus();
    lib?.update(fresh);
  }

  lib = bindLibrary({ body: host.body, reload: reloadFolders });
  lib.update(host.data && host.data.lib);
  const online = bindOnline({ body: host.body, reload: host.reload });
  const offline = bindOfflineSettings({ body: host.body, reload: host.reload, say: showToast });
  const gpu = bindGpu({ body: host.body });
  const tv = bindTv({ body: host.body });

  function onClick(e) {
    const el = /** @type {HTMLElement} */ (e.target).closest?.(
      '[data-vset-part],[data-vset-place],[data-vset-back],[data-vset-toggle]'
    );
    if (!el || !host.body.contains(el)) return;
    const d = /** @type {HTMLElement} */ (el).dataset;
    if (d.vsetPart) {
      host.body.querySelectorAll('[data-vset-part]').forEach((b) => {
        b.setAttribute(
          'aria-pressed',
          /** @type {HTMLElement} */ (b).dataset.vsetPart === d.vsetPart ? 'true' : 'false'
        );
      });
      jumpToSection(host.body, d.vsetPart);
    } else if (d.vsetPlace === 'music')
      import('../music-settings.js').then((m) => m.openMusicSettings()).catch(() => {});
    else if (d.vsetPlace) openPlace(d.vsetPlace);
    else if ('vsetBack' in d) host.back?.();
    else if (d.vsetToggle) toggle(host.body, el);
  }

  function onChange(e) {
    const el = /** @type {HTMLSelectElement} */ (e.target);
    if (el.matches?.('[data-vset-view]')) {
      host.onView?.({
        [el.dataset.vsetView || '']: /** @type {HTMLInputElement} */ (/** @type {unknown} */ (el)).checked,
      });
      return;
    }
    if (el.matches?.('[data-vset-intros]')) return void saveIntros(/** @type {any} */ (el));
    if (el.matches?.('[data-vset-pref]')) savePref(el);
  }

  function onInput(e) {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (el.matches?.('[data-vset-find]')) findSetting(host.body, el.value);
  }

  host.body.addEventListener('click', onClick);
  host.body.addEventListener('change', onChange);
  host.body.addEventListener('input', onInput);
  return {
    destroy() {
      alive = false;
      lib?.destroy();
      online.destroy();
      offline.destroy();
      gpu.destroy();
      tv.destroy();
      host.body.removeEventListener('click', onClick);
      host.body.removeEventListener('change', onChange);
      host.body.removeEventListener('input', onInput);
    },
  };
}

/** A selector that finds the same control after the Folders card is drawn again. */
function focusKey(el) {
  const v = el.dataset?.vlibMore;
  if (v) return `[data-vlib-more="${CSS.escape(v)}"]`;
  if (el.matches?.('[data-vlib-add]')) return '[data-vlib-add]';
  if (el.matches?.('[data-vlib-read-all]')) return '[data-vlib-read-all]';
  return '';
}
