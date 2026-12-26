/**
 * The Videos window's tiles and Home's rows (vidui-a): every tile has its title and one line of
 * facts under the picture ("2019 · 1 h 52 min", "S4 E2 · 18 min left", "S1 E7–E9 added"), each on
 * one line with the whole text in the tooltip. A row is tall (2:3) only when every tile in it has a
 * real poster (the NAS says so: `art` "poster"); anything with only a frame grab makes the whole row
 * wide (16:9), so a frame is never cropped to a poster's shape and shapes never mix. A tile without
 * a picture, or whose picture its sleeping drive can't give, shows a title card: the name on a
 * neutral surface with a small sign of what it is. Home opens with the first Up next video as a
 * banner (art on the right behind a dark scrim, Resume and details; never plays or turns by itself)
 * and a line about the library: folders, videos, drives asleep, what Kib reads now.
 */
import { formatDate, formatTime } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { signedUrl } from '../../signed-url.js';
import { clock } from './videos-detail.js';
import { seLabel } from './videos-show.js';

/** The name without its extension, for a card. */
export function shownName(name) {
  return String(name || '').replace(/\.[^.]+$/, '') || String(name || '');
}

/** 0–100 in steps of 10, for the bar's width (CSS picks it by data-pct). */
export function pctStep(position, duration) {
  if (!duration || !position) return 0;
  return Math.max(10, Math.min(100, Math.round((position / duration) * 10) * 10));
}

/** The person's place in a video (a card's `progress`, or the Up next row's own fields). */
export function placeOf(item) {
  return item.progress || (item.position != null ? item : null);
}

/** "18 min left", or '' when it is not started, finished or its length is unknown. */
export function leftText(p) {
  if (!p || !p.duration || p.finished) return '';
  const left = Math.max(1, Math.ceil((p.duration - (p.position || 0)) / 60));
  return t('vapp.min_left', '{n} min left', { n: left });
}

/** "1 h 52 min" or "48 min"; '' for an unknown length. */
export function runtime(secs) {
  const mins = Math.round(Number(secs || 0) / 60);
  if (!mins) return '';
  const h = Math.floor(mins / 60);
  return h ? t('vdet.hours', '{h} h {m} min', { h, m: mins % 60 }) : t('vdet.minutes', '{n} min', { n: mins });
}

/**
 * When a home video was taken, in words: {day: "12 May 2024", time: "10:15" or ''} from the NAS's
 * `taken` ("2024-05-12" or "2024-05-12T10:15", the camera's own clock, so shown as it is).
 */
export function takenWords(item) {
  const m = /^(\d{4}-\d{2}-\d{2})(?:T(\d{2}:\d{2}))?/.exec(String((item && item.taken) || ''));
  if (!m) return { day: '', time: '' };
  const utc = { timeZone: 'UTC' };
  return {
    day: formatDate(`${m[1]}T12:00:00Z`, { day: 'numeric', month: 'long', year: 'numeric', ...utc }, ''),
    time: m[2] ? formatTime(`${m[1]}T${m[2]}:00Z`, { hour: '2-digit', minute: '2-digit', ...utc }, '') : '',
  };
}

/**
 * What a card calls a video: a film's title, a show's name for an episode, a home video whose name a
 * camera made up by the day it was taken, else the file's name.
 */
export function cardTitle(item) {
  if (item.kind === 'episode' && item.show) return item.show;
  if (item.kind === 'film' && item.title) return item.title;
  if (item.kind === 'home' && item.auto_name) return takenWords(item).day || shownName(item.name);
  return shownName(item.name);
}

/** A home video's line under its tile: the time (or the day, when the title is its name) and its length. */
function homeLine(item, p) {
  const when = takenWords(item);
  const dated = item.auto_name && when.day;
  const length = leftText(p) || runtime(p && p.duration);
  const first = (dated ? when.time : when.day) || (length ? t('vhome.home_video', 'Home video') : '');
  return [first, length].filter(Boolean).join(' · ');
}

/** "S4 E2" with the episode's own name when it has one. */
function episodeWords(item) {
  const name = item.title && item.title !== shownName(item.name) ? item.title : '';
  return [seLabel(item), name].filter(Boolean).join(' · ');
}

/**
 * A tile's second line: "S4 E2 · 18 min left" or "S1 E3 · Title", "Next: S1 E7 · Title",
 * "2019 · 41 min left" or "2019 · 1 h 52 min", "Home video · 2 min left"; `fallback` (the folder)
 * when there is nothing better.
 */
export function metaLine(item, fallback = '') {
  const p = placeOf(item);
  const left = leftText(p);
  if (!item.kind) return left || fallback;
  if (item.kind === 'episode') {
    if (item.next) return t('vhome.next_ep', 'Next: {ep}', { ep: episodeWords(item) });
    return left ? [seLabel(item), left].join(' · ') : episodeWords(item);
  }
  if (item.kind === 'film') {
    const length = left || (p && p.finished ? runtime(p.duration) : '');
    return [item.year ? String(item.year) : '', length].filter(Boolean).join(' · ') || fallback;
  }
  if (item.kind === 'home') return homeLine(item, p) || fallback;
  return left ? [t('vhome.home_video', 'Home video'), left].join(' · ') : fallback;
}

/** "S1 E7–E9 added", "S1 E7 – S2 E2 added", "S4 E3 added" (a show's new episodes). */
export function addedLine(group) {
  const a = group.first || {};
  const b = group.last || {};
  if (group.count <= 1 || (a.season === b.season && a.episode === b.episode))
    return t('vhome.added_one', '{ep} added', { ep: seLabel(a) });
  const to = a.season === b.season && b.episode != null ? t('vhome.ep_only', 'E{e}', { e: b.episode }) : seLabel(b);
  const sep = a.season === b.season ? '–' : ' – ';
  return t('vhome.added_range', '{from}{sep}{to} added', { from: seLabel(a), sep, to });
}

/** The row's shape: tall (2:3) only when every tile has a real poster, else wide (16:9). */
export function rowShape(items) {
  const list = (items || []).filter(Boolean);
  const tall = list.length && list.every((i) => i.art === 'poster' && (i.kind === 'film' || i.kind === 'show'));
  return tall ? 'tall' : 'wide';
}

const TYPE_ICON = { film: '/zi-sprite.svg#zi-video', episode: '/zi-sprite.svg#zi-tv', show: '/zi-sprite.svg#zi-tv' };

/**
 * Whether Hide spoilers keeps this tile's picture from view (A11-QA-11): an episode not watched yet
 * (a show's new episodes while some are not) whose picture is a frame of the video itself, not a
 * poster or TMDb's wide picture; as on the show page, it is blurred under "Not seen yet".
 */
export function spoilerFrame(item, src, spoilers) {
  if (!spoilers || !src || src === item.backdrop_url || item.art !== 'frame') return false;
  if (item.kind === 'show') return Boolean(item.unwatched);
  const p = placeOf(item);
  return item.kind === 'episode' && !(p && p.finished);
}

/** The picture part of a tile: the art (a wide tile takes the wide picture first), the title card
 * under it (what shows while there is none, or when its drive sleeps), the chips and the bar;
 * `spoilers`: the person hides spoilers (spoilerFrame). */
function artHtml(item, title, shape, extra, spoilers = false, eager = false) {
  const src = shape === 'wide' ? item.backdrop_url || item.poster_url : item.poster_url;
  const icon = TYPE_ICON[item.kind] || '/zi-sprite.svg#zi-camera';
  const secret = spoilerFrame(item, src, spoilers);
  const imgLoad = eager ? html`loading="eager" fetchpriority="high"` : html`loading="lazy"`;
  return html`<span class="vapp-poster${shape === 'wide' ? ' is-wide' : ''}${src ? '' : ' is-plain'}${secret ? ' is-spoiler' : ''}" aria-hidden="true">
    <span class="vapp-tcard"><svg class="zi vapp-tcard-ic" focusable="false"><use href="${icon}"/></svg><span class="vapp-tcard-title">${title}</span></span>
    ${src ? html`<img class="vapp-img" src="${signedUrl(src)}" alt="" ${imgLoad} decoding="async">` : ''}
    ${secret ? html`<span class="vapp-unseen">${t('vshow.unseen', 'Not seen yet')}</span>` : ''}
    ${extra}
  </span>`;
}

/**
 * One video's tile. opts.detail: the tile opens the detail page (films, episodes) instead of
 * playing; opts.letter: the A–Z letter it sorts under; opts.shape: 'wide' (16:9) or 'tall' (2:3,
 * the default); opts.spoilers: the person hides spoilers (Home's rows, A11-QA-11). `sub` is the
 * second line when the video's kind gives none better.
 */
export function cardHtml(
  item,
  sub = '',
  opts = /** @type {{detail?: boolean, letter?: string, shape?: string, spoilers?: boolean, eager?: boolean}} */ ({})
) {
  const p = placeOf(item);
  const pct = p && !p.finished ? pctStep(p.position, p.duration) : 0;
  const name = cardTitle(item);
  const meta = metaLine(item, sub);
  const chips = html`${item.next ? html`<span class="vapp-new">${t('vhome.next_badge', 'Next')}</span>` : ''}
    ${p && p.finished ? html`<span class="vapp-done">${t('vapp.watched', 'Watched')}</span>` : ''}
    ${pct ? html`<span class="vapp-bar"><span class="vapp-fill" data-pct="${pct}"></span></span>` : ''}`;
  return html`<li class="vapp-item" data-vapp-item="${item.path}" ${opts.letter ? html`data-vapp-letter-of="${opts.letter}"` : ''}>
    <button type="button" class="vapp-card" ${opts.detail ? html`data-vapp-detail="${item.path}"` : html`data-vapp-open="${item.path}" data-vapp-name="${item.name}"`} title="${[name, meta].filter(Boolean).join(' · ')}">
      ${artHtml(item, name, opts.shape || 'tall', chips, opts.spoilers, Boolean(opts.eager))}
      <span class="vapp-name">${name}</span>
      ${meta ? html`<span class="vapp-sub">${meta}</span>` : ''}
    </button>
    <button type="button" class="vapp-more" data-vapp-more="${item.path}" aria-label="${t('vmark.more_for', 'More for {name}', { name })}">⋯</button>
  </li>`;
}

/** A show's tile in TV shows and search: tall with its poster, wide in a grid of frame grabs. */
export function showCardHtml(s, letter = '', shape = 'tall', eager = false) {
  const facts = [
    t('vshow.count_eps', '{n, plural, one {# episode} other {# episodes}}', { n: s.count || 0 }),
    s.watched ? t('vshow.watched_of', '{n} of {total} watched', { n: s.watched, total: s.count }) : '',
  ].filter(Boolean);
  const done = s.count && s.watched >= s.count;
  const chips = done ? html`<span class="vapp-done">${t('vapp.watched', 'Watched')}</span>` : '';
  return html`<li class="vapp-item" ${letter ? html`data-vapp-letter-of="${letter}"` : ''}>
    <button type="button" class="vapp-card" data-vapp-show="${s.key}" title="${[s.name, ...facts].join(' · ')}">
      ${artHtml({ ...s, kind: 'show' }, s.name, shape, chips, false, Boolean(eager))}
      <span class="vapp-name">${s.name}</span>
      <span class="vapp-sub">${facts.join(' · ')}</span>
    </button>
  </li>`;
}

/** A show's new episodes on Home: the show's picture, "3 new" while some are not watched yet;
 * `spoilers`: the person hides spoilers, so a frame of an unwatched episode is blurred. */
export function newShowHtml(g, spoilers = false, eager = false) {
  const added = addedLine(g);
  const chips = g.unwatched
    ? html`<span class="vapp-new">${t('vhome.new_n', '{n} new', { n: g.unwatched })}</span>`
    : '';
  return html`<li class="vapp-item">
    <button type="button" class="vapp-card" data-vapp-show="${g.key}" title="${g.name} · ${added}">
      ${artHtml({ ...g, kind: 'show' }, g.name, 'wide', chips, spoilers, Boolean(eager))}
      <span class="vapp-name">${g.name}</span>
      <span class="vapp-sub">${added}</span>
    </button>
  </li>`;
}

/**
 * One of Home's rows: a real heading with a short note on how the row is built ("Grouped by show"),
 * See all when there is a whole list, the tiles in one line that scrolls on its own (videos-rows.js:
 * one Tab stop, arrow keys inside, arrow buttons on hover).
 */
export function rowHtml(
  key,
  title,
  cards,
  opts = /** @type {{shape?: string, more?: string, moreText?: string, note?: string}} */ ({})
) {
  if (!cards.length) return '';
  return html`<section class="vapp-section" aria-labelledby="vapp-h-${key}">
    <div class="vapp-section-head">
      <h2 class="vapp-h is-row" id="vapp-h-${key}">${title}</h2>
      ${opts.note ? html`<p class="vapp-row-note">${opts.note}</p>` : ''}
      ${opts.more ? html`<button type="button" class="vapp-link" data-vapp-go="${opts.more}">${opts.moreText || t('vhome.see_all', 'See all')}</button>` : ''}
    </div>
    <div class="vapp-rowwrap">
      <ul class="vapp-row is-${opts.shape || 'wide'}" role="list" data-vapp-row="${key}">${cards}</ul>
      <button type="button" class="vapp-arrow is-start" data-vapp-scroll="-1" tabindex="-1" aria-label="${t('vhome.row_prev', 'Earlier in {row}', { row: title })}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-arrow-right"/></svg></button>
      <button type="button" class="vapp-arrow is-end" data-vapp-scroll="1" tabindex="-1" aria-label="${t('vhome.row_next', 'More in {row}', { row: title })}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-arrow-right"/></svg></button>
    </div>
  </section>`;
}

/** The Up next banner's words for its button: "Resume S4 E2", "Play S1 E7", "Resume at 41:12", "Play". */
function resumeWords(item) {
  const p = placeOf(item);
  const started = p && !p.finished && (p.position || 0) > 0;
  if (item.kind === 'episode')
    return started
      ? t('vshow.resume', 'Resume {se}', { se: seLabel(item) })
      : t('vshow.play', 'Play {se}', { se: seLabel(item) });
  return started ? t('vdet.resume_at', 'Resume at {time}', { time: clock(p.position) }) : t('vdet.play', 'Play');
}

/**
 * The banner at the top of Home: the first Up next video, its art on the right two thirds behind a
 * dark scrim (dark in every theme, so its words stay readable on light ones too), its title, one
 * line of facts, one line of plot when known, Resume and details. No autoplay, no turning pages;
 * none when nothing waits; under 520 px (the VideosPhone board) it is a card: the art on top, the
 * title, the facts and a wide Resume, and Up next starts with the video after it. `spoilers`: the
 * person hides spoilers, so an episode not watched yet shows no plot and no frame of itself (A11-QA-11).
 */
export function spotHtml(item, spoilers = false) {
  if (!item) return '';
  const p = placeOf(item);
  const pct = p && !p.finished ? pctStep(p.position, p.duration) : 0;
  const secret = Boolean(spoilers && item.kind === 'episode' && !(p && p.finished));
  const shown = item.backdrop_url || item.poster_url;
  const art = spoilerFrame(item, shown, spoilers) ? '' : shown;
  const title = cardTitle(item);
  const facts =
    item.kind === 'episode'
      ? [episodeWords(item), leftText(p)].filter(Boolean).join(' · ')
      : metaLine(item, item.kind === 'home' ? t('vhome.home_video', 'Home video') : '');
  const more =
    item.kind === 'episode' && item.show_key
      ? html`<button type="button" class="vapp-spot-btn" data-vapp-show="${item.show_key}">${t('vhome.show_details', 'Show details')}</button>`
      : html`<button type="button" class="vapp-spot-btn" data-vapp-detail="${item.path}">${t('vmark.details', 'Details')}</button>`;
  return html`<section class="vapp-spot" aria-labelledby="vapp-spot-title" data-vapp-spot>
    ${art ? html`<span class="vapp-spot-art" aria-hidden="true"><img class="vapp-spot-img" src="${signedUrl(art)}" alt="" fetchpriority="high" decoding="async"></span>` : ''}
    <div class="vapp-spot-text">
      <p class="vapp-spot-label">${t('vhome.spot_label', 'Up next for you')}</p>
      <h2 class="vapp-spot-title" id="vapp-spot-title">${title}</h2>
      ${facts ? html`<p class="vapp-spot-meta">${facts}</p>` : ''}
      ${
        !item.plot
          ? ''
          : secret
            ? html`<p class="vapp-spot-plot">${t('vshow.summary_hidden', 'Summary hidden until you watch it.')}</p>`
            : html`<p class="vapp-spot-plot">${item.plot}</p>`
      }
      <div class="vapp-spot-btns">
        <button type="button" class="vapp-spot-btn is-primary" data-vapp-open="${item.path}" data-vapp-name="${item.name}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-play"/></svg>${resumeWords(item)}</button>
        ${more}
      </div>
    </div>
    ${pct ? html`<span class="vapp-bar is-spot" aria-hidden="true"><span class="vapp-fill" data-pct="${pct}"></span></span>` : ''}
  </section>`;
}

/** The library line's sentences: folders and videos, what Kib reads, the drives asleep. */
export function statusWords(st) {
  const s = st || {};
  const r = s.reading || {};
  const asleep = s.asleep || [];
  const counts = [
    t('ait.n_folders', '{count, plural, one {# folder} other {# folders}}', { count: s.folders || 0 }),
    t('vapp.count', '{n, plural, one {# video} other {# videos}}', { n: s.videos || 0 }),
  ].join(' · ');
  const reading = !r.active
    ? ''
    : r.folder
      ? t('vlib.reading_in', 'Reading {folder}… Files read so far: {n}.', { folder: r.folder, n: r.files || 0 })
      : t('vlib.reading', 'Reading… Files read so far: {n}.', { n: r.files || 0 });
  const sleep = !asleep.length
    ? ''
    : asleep.length === 1
      ? t('vhome.asleep_one', '{folder} is on a sleeping drive: its new videos appear when the drive wakes.', {
          folder: asleep[0],
        })
      : t('vhome.asleep_n', 'Folders on sleeping drives: {n}. Their new videos appear when the drives wake.', {
          n: asleep.length,
        });
  return { counts, reading, sleep };
}

/**
 * The library line under the tabs: folders and videos, reading, drives asleep; Choose folders for
 * people who manage Kib (it opens Video settings, where folders are chosen), else a note to ask an
 * admin. Under 520 px it shrinks to a button with an icon and a count that opens the same words.
 */
export function statusHtml(st, canManage) {
  if (!st) return '';
  const w = statusWords(st);
  const asleep = (st.asleep || []).length;
  const act = canManage
    ? html`<button type="button" class="vapp-link vapp-status-act" data-vapp-go="settings">${t('kibs.choose', 'Choose folders')}</button>`
    : html`<span class="vapp-status-ask">${t('vhome.ask_admin', 'Ask an admin to add folders')}</span>`;
  return html`<div class="vapp-status" data-vapp-status>
    <p class="vapp-status-line">
      <span class="vapp-dot${st.reading && st.reading.active ? ' is-reading' : ''}" aria-hidden="true"></span>
      <span>${w.counts}</span>
      ${w.reading ? html`<span>${w.reading}</span>` : ''}
      ${w.sleep ? html`<span class="vapp-status-sleep"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-moon"/></svg>${w.sleep}</span>` : ''}
      ${act}
    </p>
    <button type="button" class="vapp-status-btn" data-vapp-status-open>
      <span class="sr-only">${t('vhome.status_label', 'Library status')}: ${[w.counts, w.reading, w.sleep].filter(Boolean).join(' ')}</span><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-${asleep ? 'moon' : 'folder'}"/></svg><span aria-hidden="true">${asleep || st.folders || 0}</span>
    </button>
  </div>`;
}
