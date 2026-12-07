/**
 * What online details add to a film's or show's page (Videos P2): a backdrop banner, the age
 * rating, the genres and TMDb's credit line. The details come from the NAS's own cache
 * (GET /api/videos/item and /api/videos/show), which the household fills from TMDb in the
 * background once an administrator set a key; the page never asks the internet itself.
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { signedUrl } from '../../signed-url.js';

/** The banner above the page, when TMDb gave a backdrop. */
export function bannerHtml(url) {
  return url
    ? html`<div class="vapp-banner" aria-hidden="true"><img class="vapp-banner-img" src="${signedUrl(url)}" alt="" decoding="async"></div>`
    : '';
}

/** The rating badge and the genres, on one line ('' when there are neither). */
export function tagsHtml(rating, genres) {
  const list = (genres || []).slice(0, 4);
  if (!rating && !list.length) return '';
  return html`<p class="vapp-tags">
    ${rating ? html`<span class="vapp-rating" title="${t('vmeta.rating', 'Age rating')}" data-i18n-title="vmeta.rating">${rating}</span>` : ''}
    ${list.length ? html`<span class="vapp-genres">${list.join(' · ')}</span>` : ''}
  </p>`;
}

/** TMDb's terms ask for this line wherever its data shows. */
export function creditHtml(source) {
  if (source !== 'tmdb') return '';
  return html`<p class="vapp-note vapp-credit">${t(
    'vmeta.credit',
    'Details and pictures from TMDb. This product uses the TMDB API but is not endorsed or certified by TMDB.'
  )}</p>`;
}
