/**
 * The top of a film's, episode's or show's page (vidui-b) and what online details add to it: the
 * cached TMDb backdrop behind the header under a scrim that is dark in every theme (so the words on
 * it stay readable in light themes too), the poster at the left, the title in the display size, one
 * line of facts (year · length · age rating · genres), the plot, one primary button, at most two
 * more and a "⋯" for the rest; TMDb's credit line under the page. The details come from the NAS's
 * own cache (GET /api/videos/item and /api/videos/show), which the household fills from TMDb in the
 * background once an administrator set a key; the page never asks the internet itself.
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { signedUrl } from '../../signed-url.js';

/** The backdrop behind the header, when TMDb or local fanart gave one ('' otherwise). */
export function backdropHtml(url) {
  return url
    ? html`<span class="vapp-backdrop" aria-hidden="true"><img class="vapp-backdrop-img" src="${signedUrl(url)}" alt="" decoding="async"></span>`
    : '';
}

/** Soft ambient colour wash from the poster when no separate backdrop exists. */
export function ambientHtml(url) {
  return url
    ? html`<span class="vapp-ambient" aria-hidden="true"><img class="vapp-ambient-img" src="${signedUrl(url)}" alt="" decoding="async"></span>`
    : '';
}

/**
 * The facts line: the plain facts joined by dots, the age rating and the picture size ("1080p") as
 * small badges, then the genres.
 */
export function metaLineHtml(facts, rating, genres, size = '') {
  const list = (genres || []).slice(0, 4);
  const plain = (facts || []).filter(Boolean);
  if (!plain.length && !rating && !size && !list.length) return '';
  const parts = [
    ...plain.map((f) => html`<span>${f}</span>`),
    rating
      ? html`<span class="vapp-rating" title="${t('vmeta.rating', 'Age rating')}" data-i18n-title="vmeta.rating">${rating}</span>`
      : '',
    size ? html`<span class="vapp-rating is-size">${size}</span>` : '',
    list.length ? html`<span class="vapp-genres">${list.join(' · ')}</span>` : '',
  ].filter(Boolean);
  return html`<p class="vapp-metaline">${parts.map((p, i) => html`${i ? html` <span class="vapp-dotsep" aria-hidden="true">·</span> ` : ''}${p}`)}</p>`;
}

/**
 * The header. h: {backdrop, poster, blur (an unwatched episode's own frame while Hide spoilers is
 * on), title, line (the episode's "S2 E4 · title"), facts, rating, size, genres, extra, plot,
 * actions, after}.
 */
export function headHtml(h) {
  const ambient = !h.backdrop && h.poster && !h.blur ? h.poster : '';
  return html`<header class="vapp-head${h.backdrop ? ' has-art' : ambient ? ' has-ambient' : ''}">
    ${h.backdrop ? backdropHtml(h.backdrop) : ambientHtml(ambient)}
    <div class="vapp-hero">
      <span class="vapp-poster is-hero${h.art === 'frame' ? ' is-frame' : ''}${h.blur ? ' is-spoiler' : ''}" aria-hidden="true">
        ${h.poster ? html`<img class="vapp-img" src="${signedUrl(h.poster)}" alt="" decoding="async">` : ''}
        <svg class="vapp-ph" viewBox="0 0 24 24"><use href="#i-video"/></svg>
      </span>
      <div class="vapp-hero-text">
        <h3 class="vapp-title">${h.title}</h3>
        ${h.line ? html`<p class="vapp-epline">${h.line}</p>` : ''}
        ${metaLineHtml(h.facts, h.rating, h.genres, h.size)}
        ${h.extra || ''}
        ${h.plot || ''}
        <div class="vapp-actions is-head">${h.actions}</div>
        ${h.after || ''}
      </div>
    </div>
  </header>`;
}

/** The "⋯" button at the end of a header's buttons; `attr` names what it opens. */
export function moreButtonHtml(attr) {
  return html`<button type="button" class="vapp-hbtn is-icon" ${attr} aria-haspopup="menu" aria-label="${t('vdet.more', 'More actions')}" data-i18n-aria-label="vdet.more" title="${t('vdet.more', 'More actions')}" data-i18n-title="vdet.more"><svg class="vapp-more-ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg></button>`;
}

/** TMDb's terms ask for this line wherever its data shows. */
export function creditHtml(source) {
  if (source === 'tmdb') {
    return html`<p class="vapp-note vapp-credit">${t(
      'vmeta.credit',
      'Details and pictures from TMDb. This product uses the TMDB API but is not endorsed or certified by TMDB.'
    )}</p>`;
  }
  if (source === 'tvmaze') {
    return html`<p class="vapp-note vapp-credit">${t(
      'vmeta.tvmaze_credit',
      'Details and pictures from TVmaze (CC BY-SA).'
    )}</p>`;
  }
  return '';
}
