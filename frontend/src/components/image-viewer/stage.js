/** Markup of the picture area: arrows, the picture, badges, labels and the strip (built once per window). */
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { ICONS } from '../viewer-kit.js';
import { IV_ICONS } from './icons.js';

export function stageHtml() {
  const prev = escapeHtml(t('preview.prev', 'Previous (Left Arrow)'));
  const next = escapeHtml(t('preview.next', 'Next (Right Arrow)'));
  return `
    <button type="button" class="quicklook-nav-btn quicklook-prev-btn" id="ql-nav-prev" title="${prev}" aria-label="${prev}" hidden>${ICONS.prev}</button>
    <div class="quicklook-viewport" id="quicklook-viewport">
      <img class="quicklook-img" id="quicklook-img" alt="" draggable="false" decoding="async" />
      <div class="iv-badges" id="iv-badges"></div>
      <span class="iv-res-chip" id="iv-res-chip" hidden></span>
      <div class="iv-hint" id="iv-hint" role="status" hidden></div>
    </div>
    <button type="button" class="quicklook-nav-btn quicklook-next-btn" id="ql-nav-next" title="${next}" aria-label="${next}" hidden>${ICONS.next}</button>
    <div class="quicklook-filmstrip" id="quicklook-filmstrip" hidden></div>
    <div class="sr-only" id="iv-live" aria-live="polite" aria-atomic="true"></div>`;
}

/** The badge of a pair on the picture: RAW+JPEG says so, Live plays, Burst opens up. */
export function badgesHtml(/** @type {any} */ pair, /** @type {string} */ word) {
  if (!pair) return '';
  if (pair.kind === 'raw_jpeg') return `<span class="iv-badge">${escapeHtml(word)}</span>`;
  if (pair.kind === 'burst') {
    const label = t('iv.burst_show', 'Burst of {n}: show all', { n: pair.members.length });
    return `<button type="button" class="iv-badge is-button" data-badge="burst">${IV_ICONS.layers}<span>${escapeHtml(label)}</span></button>`;
  }
  const label = t('iv.live_play', 'Live: hold or point here to play');
  return `<button type="button" class="iv-badge is-button iv-motion-btn" data-badge="live" title="${escapeHtml(label)}" aria-label="${escapeHtml(label)}">${IV_ICONS.live}<span>${escapeHtml(word)}</span></button>`;
}
