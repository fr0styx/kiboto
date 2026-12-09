/**
 * A TV show's page in the Videos window (vidui-b): the backdrop behind the header, its poster, name,
 * facts and plot, one big button for the next episode (Resume S1 E4 / Play S1 E1) and a "⋯" with
 * Mark season as watched; the season tabs (Specials last); the season's episodes as rows with their
 * own 16:9 picture, title, length, a progress bar and a watched tick. Hide spoilers (a person's own
 * switch, off by default) blurs the pictures of episodes not watched yet. From GET /api/videos/show
 * (the NAS's index and the person's places, no folder listed).
 */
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

/** The big button's words for the episode to play next. */
export function nextLabel(show) {
  const ep = show && show.next;
  if (!ep) return '';
  if (show.next_how === 'resume') return t('vshow.resume', 'Resume {se}', { se: seLabel(ep) });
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

/**
 * One episode's row: its own 16:9 picture (the cached frame; a plain tile when its drive sleeps and
 * none is cached, never a fresh read), "4 · title", its length when known, minutes left with a
 * progress bar, or a watched tick. `spoilers`: the person hides spoilers, so an episode not watched
 * yet has its picture blurred under "Not seen yet".
 */
export function episodeHtml(ep, spoilers = false) {
  const p = ep.progress || null;
  const done = Boolean(p && p.finished);
  const bar = pct(p);
  const title = ep.ep_title || (ep.episode != null ? t('vshow.episode', 'Episode {n}', { n: ep.episode }) : ep.name);
  const left =
    p && p.duration && !done && bar
      ? t('vapp.min_left', '{n} min left', { n: Math.max(1, Math.ceil((p.duration - (p.position || 0)) / 60)) })
      : '';
  const secret = spoilers && !done;
  const still = ep.still_url || ep.poster_url;
  const facts = [seLabel(ep), lengthOf(p && p.duration), done ? t('vapp.watched', 'Watched') : left];
  return html`<li class="vapp-ep${done ? ' is-done' : ''}" data-vapp-item="${ep.path}" data-vapp-kind="episode">
    <button type="button" class="vapp-ep-main" data-vapp-open="${ep.path}" data-vapp-name="${ep.name}">
      <span class="vapp-poster is-wide is-ep${still ? '' : ' is-plain'}${secret ? ' is-spoiler' : ''}" aria-hidden="true">
        ${still ? html`<img class="vapp-img" src="${signedUrl(still)}" alt="" loading="lazy" decoding="async">` : ''}
        <svg class="vapp-ph" viewBox="0 0 24 24"><use href="#i-video"/></svg>
        ${secret ? html`<span class="vapp-unseen">${t('vshow.unseen', 'Not seen yet')}</span>` : ''}
        ${bar ? html`<span class="vapp-bar"><span class="vapp-fill" data-pct="${bar}"></span></span>` : ''}
      </span>
      <span class="vapp-ep-text">
        <span class="vapp-ep-title">${ep.episode != null ? html`<span class="vapp-ep-no">${ep.episode} · </span>` : ''}${title}</span>
        <span class="vapp-sub">${facts.filter(Boolean).join(' · ')}</span>
      </span>
      ${done ? html`<svg class="vapp-tick" viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 5 5 9-10"/></svg>` : ''}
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
  const actions = html`${show.next ? html`<button type="button" class="vapp-hbtn is-primary" data-vapp-open="${show.next.path}" data-vapp-name="${show.next.name}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-play"/></svg>${nextLabel(show)}</button>` : ''}
    ${moreButtonHtml('data-vapp-show-more')}`;
  return html`<div class="vapp-show">
    ${headHtml({
      backdrop: show.backdrop_url,
      poster: show.poster_url,
      title: show.name,
      facts,
      rating: show.rating,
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
      <label class="vapp-spoil"><input type="checkbox" data-vapp-spoilers ${spoilers ? 'checked' : ''}> ${t('vshow.hide_spoilers', 'Hide spoilers')}</label>
    </div>
    <ol class="vapp-episodes" role="list" aria-label="${seasonName(current.season)}">${current.episodes.map((e) => episodeHtml(e, spoilers))}</ol>
    ${creditHtml(show.source)}
  </div>`;
}

/** The season that opens first: the next episode's, else the first. */
export function firstSeason(show) {
  return show && show.next ? show.next.season : show?.seasons?.[0]?.season;
}
