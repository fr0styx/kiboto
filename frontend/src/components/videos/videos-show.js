/**
 * A TV show's page in the Videos window (vidui-b, mediacv-a): the backdrop behind the header, its
 * poster, name, facts (with the picture size the indexer read, "1080p") and plot, one big button for
 * the next episode (Resume S1 E4 · 18 min left / Play S1 E1), Mark season as watched beside it and a
 * "⋯"; the season tabs (Specials last); the season's episodes as rows between lines, each with its own
 * 16:9 picture, number and title, length and air date, TMDb's summary, a progress bar, and a coloured
 * word on the right: Watched, minutes left or New. Hide spoilers (a person's own switch, off by
 * default) blurs the pictures of episodes not watched yet and hides their summaries. From GET
 * /api/videos/show (the NAS's index and the person's places, no folder listed).
 */
import { formatDate } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { creditHtml, headHtml, moreButtonHtml } from './videos-meta.js';
import { signedUrl } from '../../signed-url.js';

/** "S1 E4" (or "S1" when the episode has no number). */
export function seLabel(item) {
  if (!item) return '';
  const s = item.season ?? '';
  return item.episode != null ? t('vshow.se', 'S{s} E{e}', { s, e: item.episode }) : t('vshow.s', 'S{s}', { s });
}

export function seasonName(n) {
  return Number(n) === 0 ? t('vshow.specials', 'Specials') : t('vshow.season', 'Season {n}', { n });
}

/** "18 min left" for a started episode ('' when it is not started, finished or its length is unknown). */
function minsLeft(p) {
  if (!p || !p.duration || p.finished || !p.position) return '';
  return t('vapp.min_left', '{n} min left', { n: Math.max(1, Math.ceil((p.duration - p.position) / 60)) });
}

/** The big button's words for the episode to play next. */
export function nextLabel(show) {
  const ep = show && show.next;
  if (!ep) return '';
  if (show.next_how === 'resume')
    return [t('vshow.resume', 'Resume {se}', { se: seLabel(ep) }), minsLeft(ep.progress)].filter(Boolean).join(' · ');
  if (show.next_how === 'again') return t('vshow.again', 'Play {se} again', { se: seLabel(ep) });
  return t('vshow.play', 'Play {se}', { se: seLabel(ep) });
}

function pct(p) {
  if (!p || !p.duration || !p.position || p.finished) return 0;
  return Math.max(10, Math.min(100, Math.round((p.position / p.duration) * 10) * 10));
}

/** "48 min" or "1 h 2 min" for a length the person's place knows ('' when it is unknown). */
function lengthOf(secs) {
  const m = Math.round(Number(secs || 0) / 60);
  if (!m) return '';
  return m >= 60
    ? t('vdet.hours', '{h} h {m} min', { h: Math.floor(m / 60), m: m % 60 })
    : t('vdet.minutes', '{n} min', { n: m });
}

/** "12 Mar 2023" from TMDb's air date ("2023-03-12"; the day as it is, whatever the time zone). */
export function airedText(day) {
  return /^\d{4}-\d{2}-\d{2}$/.test(String(day || ''))
    ? formatDate(`${day}T12:00:00Z`, { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }, '')
    : '';
}

/** The coloured word at the right of a row: Watched, minutes left or New (none for the rest). */
export function stateOf(ep) {
  const p = ep.progress || null;
  if (p && p.finished) return { cls: 'is-done', text: t('vapp.watched', 'Watched') };
  const left = pct(p) ? minsLeft(p) : '';
  if (left) return { cls: 'is-left', text: left };
  return ep.new ? { cls: 'is-new', text: t('vshow.new', 'New') } : null;
}

/**
 * One episode's row: its own 16:9 picture (the cached frame; a plain tile when its drive sleeps and
 * none is cached, never a fresh read), "4 · title" with its length (the person's place, else what the
 * indexer read) and air date, TMDb's summary under it, a progress bar, and the state word.
 * `spoilers`: the person hides spoilers, so an episode not watched yet has its picture blurred under
 * "Not seen yet" and its summary hidden.
 */
export function episodeHtml(ep, spoilers = false) {
  const p = ep.progress || null;
  const done = Boolean(p && p.finished);
  const bar = pct(p);
  const title = ep.ep_title || (ep.episode != null ? t('vshow.episode', 'Episode {n}', { n: ep.episode }) : ep.name);
  const secret = spoilers && !done;
  const still = ep.still_url || ep.poster_url;
  const facts = [lengthOf((p && p.duration) || ep.secs), airedText(ep.aired)].filter(Boolean).join(' · ');
  const state = stateOf(ep);
  const summary = !ep.summary
    ? ''
    : secret
      ? html`<span class="vapp-ep-plot is-hidden">${t('vshow.summary_hidden', 'Summary hidden until you watch it.')}</span>`
      : html`<span class="vapp-ep-plot">${ep.summary}</span>`;
  return html`<li class="vapp-ep${done ? ' is-done' : ''}" data-vapp-item="${ep.path}" data-vapp-kind="episode">
    <button type="button" class="vapp-ep-main" data-vapp-open="${ep.path}" data-vapp-name="${ep.name}">
      <span class="vapp-poster is-wide is-ep${still ? '' : ' is-plain'}${secret ? ' is-spoiler' : ''}" aria-hidden="true">
        ${still ? html`<img class="vapp-img" src="${signedUrl(still)}" alt="" loading="lazy" decoding="async">` : ''}
        <svg class="vapp-ph" viewBox="0 0 24 24"><use href="#i-video"/></svg>
        ${secret ? html`<span class="vapp-unseen">${t('vshow.unseen', 'Not seen yet')}</span>` : ''}
        ${bar ? html`<span class="vapp-bar"><span class="vapp-fill" data-pct="${bar}"></span></span>` : ''}
      </span>
      <span class="vapp-ep-text">
        <span class="vapp-ep-line"><span class="vapp-ep-title">${ep.episode != null ? html`<span class="vapp-ep-no">${ep.episode} · </span>` : ''}${title}</span>${facts ? html`<span class="vapp-sub">${facts}</span>` : ''}</span>
        ${summary}
      </span>
      ${state ? html`<span class="vapp-ep-state ${state.cls}">${state.text}</span>` : ''}
    </button>
    <button type="button" class="vapp-more" data-vapp-more="${ep.path}" aria-label="${t('vmark.more_for', 'More for {name}', { name: title })}">⋯</button>
  </li>`;
}

/** What the show page's "⋯" holds: marking the season shown as watched or not. */
export function showEntries(show, season) {
  const cur = (show.seasons || []).find((s) => String(s.season) === String(season)) || (show.seasons || [])[0];
  const eps = (cur && cur.episodes) || [];
  const done = eps.length > 0 && eps.every((e) => e.progress && e.progress.finished);
  return [
    done
      ? { act: 'season-unwatched', label: t('vshow.season_unwatched', 'Mark season as not watched') }
      : { act: 'season-watched', label: t('vshow.season_watched', 'Mark season as watched') },
  ];
}

/**
 * The whole page; `season` is the season shown (the next episode's, else the first); `spoilers`:
 * the person hides spoilers (their Video settings, or the switch above the episodes).
 */
export function showHtml(show, season, spoilers = false) {
  const seasons = show.seasons || [];
  const current = seasons.find((s) => String(s.season) === String(season)) || seasons[0] || { episodes: [] };
  const all = seasons.flatMap((s) => s.episodes);
  const watched = all.filter((e) => e.progress && e.progress.finished).length;
  const facts = [
    show.year,
    t('vshow.seasons', '{n, plural, one {# season} other {# seasons}}', {
      n: seasons.filter((s) => s.season !== 0).length || seasons.length,
    }),
    t('vshow.watched_of', '{n} of {total} watched', { n: watched, total: all.length }),
  ];
  const mark = showEntries(show, current.season)[0];
  const actions = html`${show.next ? html`<button type="button" class="vapp-hbtn is-primary" data-vapp-open="${show.next.path}" data-vapp-name="${show.next.name}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-play"/></svg>${nextLabel(show)}</button>` : ''}
    ${current.episodes.length ? html`<button type="button" class="vapp-hbtn" data-vapp-season-mark="${mark.act.replace('season-', '')}">${mark.label}</button>` : ''}
    ${moreButtonHtml('data-vapp-show-more')}`;
  return html`<div class="vapp-show">
    ${headHtml({
      backdrop: show.backdrop_url,
      poster: show.poster_url,
      art: show.art,
      title: show.name,
      facts,
      rating: show.rating,
      size: show.resolution,
      genres: show.genres,
      plot: show.plot ? html`<p class="vapp-plot">${show.plot}</p>` : '',
      actions,
    })}
    <div class="vapp-eps-head">
      ${
        seasons.length > 1
          ? html`<div class="vapp-seasons" role="tablist" aria-label="${t('vshow.seasons_label', 'Seasons')}" data-i18n-aria-label="vshow.seasons_label">
            ${seasons.map(
              (s) =>
                html`<button type="button" role="tab" class="vapp-season" aria-selected="${s === current ? 'true' : 'false'}" tabindex="${s === current ? '0' : '-1'}" data-vapp-season="${s.season}">${seasonName(s.season)}</button>`
            )}
          </div>`
          : html`<h4 class="vapp-h">${seasonName(current.season)}</h4>`
      }
      <label class="vapp-spoil"><input type="checkbox" role="switch" class="vset-sw" data-vapp-spoilers ${spoilers ? 'checked' : ''}> ${t('vshow.hide_spoilers_long', "Hide spoilers for episodes you haven't seen")}</label>
    </div>
    <ol class="vapp-episodes" role="list" aria-label="${seasonName(current.season)}">${current.episodes.map((e) => episodeHtml(e, spoilers))}</ol>
    ${creditHtml(show.source)}
  </div>`;
}

/** The season that opens first: the next episode's, else the first. */
export function firstSeason(show) {
  return show && show.next ? show.next.season : show?.seasons?.[0]?.season;
}
