/**
 * A TV show's page in the Videos window: its poster and name, a big button for the next episode
 * (Play S1 E4 / Resume S1 E4), a season picker (Specials last), and the season's episodes with
 * watched ticks and progress. From GET /api/videos/show (the NAS's index and the person's places,
 * no folder listed).
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { bannerHtml, creditHtml, tagsHtml } from './videos-meta.js';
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

export function episodeHtml(ep) {
  const p = ep.progress || null;
  const done = Boolean(p && p.finished);
  const bar = pct(p);
  const title = ep.ep_title || (ep.episode != null ? t('vshow.episode', 'Episode {n}', { n: ep.episode }) : ep.name);
  const left =
    p && p.duration && !done && bar
      ? t('vapp.min_left', '{n} min left', { n: Math.max(1, Math.ceil((p.duration - (p.position || 0)) / 60)) })
      : '';
  return html`<li class="vapp-ep${done ? ' is-done' : ''}" data-vapp-item="${ep.path}" data-vapp-kind="episode">
    <button type="button" class="vapp-ep-main" data-vapp-open="${ep.path}" data-vapp-name="${ep.name}">
      <span class="vapp-ep-no" aria-hidden="true">${ep.episode != null ? ep.episode : '·'}</span>
      <span class="vapp-ep-text">
        <span class="vapp-ep-title">${title}</span>
        <span class="vapp-sub">${[seLabel(ep), done ? t('vapp.watched', 'Watched') : left].filter(Boolean).join(' · ')}</span>
        ${bar ? html`<span class="vapp-bar is-inline"><span class="vapp-fill" data-pct="${bar}"></span></span>` : ''}
      </span>
      ${done ? html`<svg class="vapp-tick" viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 5 5 9-10"/></svg>` : ''}
    </button>
    <button type="button" class="vapp-more" data-vapp-more="${ep.path}" aria-label="${t('vmark.more_for', 'More for {name}', { name: title })}">⋯</button>
  </li>`;
}

/** The whole page; `season` is the season shown (the next episode's, else the first). */
export function showHtml(show, season) {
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
  ].filter(Boolean);
  const seasonDone = current.episodes.length > 0 && current.episodes.every((e) => e.progress && e.progress.finished);
  return html`<div class="vapp-show">
    ${bannerHtml(show.backdrop_url)}
    <div class="vapp-hero">
      <span class="vapp-poster is-hero" aria-hidden="true">
        ${show.poster_url ? html`<img class="vapp-img" src="${signedUrl(show.poster_url)}" alt="" decoding="async">` : ''}
        <svg class="vapp-ph" viewBox="0 0 24 24"><use href="#i-video"/></svg>
      </span>
      <div class="vapp-hero-text">
        <h3 class="vapp-title">${show.name}</h3>
        <p class="vapp-sub">${facts.join(' · ')}</p>
        ${tagsHtml(show.rating, show.genres)}
        ${show.plot ? html`<p class="vapp-plot">${show.plot}</p>` : ''}
        <div class="vapp-actions">
          ${show.next ? html`<button type="button" class="btn-pill-toggle is-primary" data-vapp-open="${show.next.path}" data-vapp-name="${show.next.name}">${nextLabel(show)}</button>` : ''}
          <button type="button" class="btn-pill-toggle" data-vapp-season-mark="${seasonDone ? 'unwatched' : 'watched'}">${
            seasonDone
              ? t('vshow.season_unwatched', 'Mark season as not watched')
              : t('vshow.season_watched', 'Mark season as watched')
          }</button>
        </div>
      </div>
    </div>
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
    <ol class="vapp-episodes" role="list" aria-label="${seasonName(current.season)}">${current.episodes.map(episodeHtml)}</ol>
    ${creditHtml(show.source)}
  </div>`;
}

/** The season that opens first: the next episode's, else the first. */
export function firstSeason(show) {
  return show && show.next ? show.next.season : show?.seasons?.[0]?.season;
}
