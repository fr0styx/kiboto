/** The few words Photos' own modules show for Play on TV, bursts and photo rules (later-cast-slides,
 *  later-bursts): a locale part of their own (phlater), so Photos' part keeps its size. The slideshow,
 *  a burst's sheet and the rules each load their own words when opened (cast-slides.js, bursts.js,
 *  rules.js). Imports nothing of Photos: its modules import this. */
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';

await loadTexts('phlater');

const icon = (/** @type {string} */ name) =>
  html`<svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-${name}" /></svg>`;

/** "Play on TV": the button of a list's head and the selection bar. */
export const tvWords = () => t('phlater.tv', 'Play on TV');

/** A list's Play on TV button, while casting is on (overview.cast) and the list has photos. */
export function tvButtonHtml(/** @type {any} */ ov, /** @type {number} */ n) {
  if (!ov?.cast || !n) return '';
  return html`<button type="button" class="btn-pill-toggle is-small pa-head-tool pa-tv-btn" data-pa-tv>${icon('tv')}<span>${tvWords()}</span></button>`;
}

/** A stacked burst's tile: what a screen reader hears, and the count on the tile. */
export const burstLabel = (/** @type {number} */ n) =>
  t('phlater.burst', '{n, plural, one {Burst of # photo} other {Burst of # photos}}', { n });

export function burstBadgeHtml(/** @type {{burst?: {count: number}|null}} */ p) {
  if (!p.burst) return '';
  return html`<span class="pa-tile-burst" aria-hidden="true">${icon('files')}<span>${p.burst.count}</span></span>`;
}

/** Photo settings' card of bursts and rules (settings.js draws it; rules.js fills its list). */
export const burstsCardWords = () => ({
  title: t('phlater.card', 'Bursts and rules'),
  stack: t('phlater.stack', 'Stack bursts'),
  note: t('phlater.stack_note', 'A quick series of shots shows as one tile with a count.'),
});
