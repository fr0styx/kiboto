// Photos' "Keep my edits in a file beside each photo" (the PhotosViewerEdits boards): with it on, the
// viewer's Details give a photo a title, a caption, keywords, stars and a colour label, each saved as it
// changes (viewer.js saveMarks, PUT /api/fs/photo/marks). The line under them says where the edits go:
// the file beside the photo, where other photo apps read them, or Kiboto alone for a folder the person
// can't change (in the warning colour). Loaded with its own words only when the person turned it on.
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { colourWord } from '../fm-labels.js';
import '../../styles/photo-edits-lazy.css';

await loadTexts('phedits');

export const LABELS = ['red', 'yellow', 'green', 'blue', 'purple']; // the five XMP labels every photo app knows
const STAR = raw(
  '<svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M12 3l2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9z"/></svg>'
);

/** Keywords as typed ("beach, Ana & Tom") as a list, each once. */
export function keywordsOf(/** @type {string} */ text) {
  return [
    ...new Set(
      String(text || '')
        .split(',')
        .map((w) => w.trim())
        .filter(Boolean)
    ),
  ];
}

/** Where the edits go, said under them. */
export function whereHtml(/** @type {any} */ marks) {
  if (marks?.kept_in === 'kiboto')
    return html`<p class="pa-ed-note is-warn" role="note">${t('phed.kept_kiboto', 'You can’t change this folder, so your edits are kept in Kiboto, for you only.')}</p>`;
  return html`<p class="pa-ed-note">${t('phed.kept_file', 'Kept in a file beside the photo, where other photo apps see them.')}</p>`;
}

const field = (
  /** @type {string} */ key,
  /** @type {string} */ label,
  /** @type {string} */ value,
  /** @type {string} */ hint,
  max = 500
) =>
  html`<label class="pa-vi-field"><span class="pa-vi-k">${label}</span>
    <input type="text" class="pa-input" data-ed="${key}" maxlength="${String(max)}" value="${value}" placeholder="${hint}" /></label>`;

/** The edits of one photo, to change (`canMark`) or only to read. */
export function marksHtml(/** @type {any} */ marks, canMark = true) {
  const m = marks || {};
  const rating = Number(m.rating) || 0;
  const tags = (Array.isArray(m.tags) ? m.tags : []).join(', ');
  if (!canMark) {
    const line = (/** @type {string} */ k, /** @type {string} */ v) =>
      v ? html`<div class="pa-vi-fact"><span class="pa-vi-k">${k}</span><span class="pa-vi-v">${v}</span></div>` : '';
    return html`<div class="pa-ed">${line(t('phed.title', 'Title'), String(m.title || ''))}${line(t('phed.caption', 'Caption'), String(m.caption || ''))}${line(t('phed.words', 'Keywords'), tags)}${line(t('phed.stars', 'Stars'), rating ? '★'.repeat(rating) : '')}</div>`;
  }
  const stars = [1, 2, 3, 4, 5].map(
    (n) =>
      html`<button type="button" class="pa-ed-star${n <= rating ? ' is-on' : ''}" data-ed-rate="${String(n)}" aria-pressed="${String(n <= rating)}" aria-label="${t('phed.stars_n', 'Stars: {n}', { n })}" title="${t('phed.stars_n', 'Stars: {n}', { n })}">${STAR}</button>`
  );
  const swatches = ['', ...LABELS].map((c) => {
    const words = c ? colourWord(c) : t('phed.no_colour', 'No colour');
    const on = c === String(m.label || '');
    return html`<button type="button" class="pa-ed-swatch${on ? ' is-on' : ''}" data-colour="${c}" data-ed-label="${c}" aria-pressed="${String(on)}" aria-label="${words}" title="${words}"></button>`;
  });
  return html`<div class="pa-ed">
    ${field('title', t('phed.title', 'Title'), String(m.title || ''), t('phed.add_title', 'Add a title'))}
    ${field('caption', t('phed.caption', 'Caption'), String(m.caption || ''), t('phed.add_caption', 'Add a caption'), 2000)}
    ${field('tags', t('phed.words', 'Keywords'), tags, t('phed.words_hint', 'Keywords, with a comma between'), 1000)}
    <div class="pa-vi-field"><span class="pa-vi-k" id="pa-ed-stars-k">${t('phed.stars', 'Stars')}</span>
      <div class="pa-ed-row" role="group" aria-labelledby="pa-ed-stars-k">${stars}<button type="button" class="pa-ed-clear" data-ed-rate="0">${t('phed.no_stars', 'No stars')}</button></div></div>
    <div class="pa-vi-field"><span class="pa-vi-k" id="pa-ed-colour-k">${t('phed.colour', 'Colour label')}</span>
      <div class="pa-ed-row" role="group" aria-labelledby="pa-ed-colour-k">${swatches}</div></div>
    ${whereHtml(m)}
  </div>`;
}

/** Draws the edits in `slot` and saves each change with `save` (a field when it is left, a star or a
 *  colour at once). */
export function drawMarks(
  /** @type {HTMLElement} */ slot,
  /** @type {any} */ d,
  /** @type {((change: any) => void)|undefined} */ save
) {
  slot.innerHTML = marksHtml(d.marks, Boolean(d.canMark) && typeof save === 'function');
  if (!save) return;
  slot.querySelectorAll('[data-ed]').forEach((el) => {
    const input = /** @type {HTMLInputElement} */ (el);
    input.addEventListener('change', () => {
      const key = input.dataset.ed || '';
      save({ [key]: key === 'tags' ? keywordsOf(input.value) : input.value.trim() });
    });
  });
  const press = (/** @type {string} */ sel, /** @type {(b: HTMLElement) => boolean} */ on) =>
    slot.querySelectorAll(sel).forEach((b) => {
      b.classList.toggle('is-on', on(/** @type {HTMLElement} */ (b)));
      b.setAttribute('aria-pressed', String(on(/** @type {HTMLElement} */ (b))));
    });
  slot.querySelectorAll('[data-ed-rate]').forEach((el) =>
    el.addEventListener('click', () => {
      const n = Number(/** @type {HTMLElement} */ (el).dataset.edRate) || 0;
      press('.pa-ed-star', (b) => Number(b.dataset.edRate) <= n);
      save({ rating: n });
    })
  );
  slot.querySelectorAll('[data-ed-label]').forEach((el) =>
    el.addEventListener('click', () => {
      const c = /** @type {HTMLElement} */ (el).dataset.edLabel || '';
      press('.pa-ed-swatch', (b) => (b.dataset.edLabel || '') === c);
      save({ label: c || null });
    })
  );
}
