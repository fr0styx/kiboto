// The Timeline's Years and Months zooms and its tools: one tile per year (a cover, the year, how many),
// per month a small mosaic of up to five photos with its name, places and count, and the bar over the
// view with the zoom control, the count and the view options (Square tiles). Everything here comes
// from the months' counts and the covers Kib's index keeps: no month's photos are loaded for it.
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatDate } from '../../format.js';
import { coverUrl } from './api.js';

/** @typedef {{key: string, count: number, places: string[], covers: number[], edges?: number[]}} MonthInfo  edges: each cover's picture edge */

/** "October 2026" (or the year alone, or "No date"), in the reader's language. */
export function monthTitle(/** @type {string} */ key) {
  if (!key) return t('photos.no_date', 'No date');
  if (key.length === 4) return key;
  return formatDate(`${key.slice(0, 7)}-15T12:00:00`, { year: 'numeric', month: 'long' }, key);
}

/** The month's name alone ("October"), for a card under its year. */
const monthName = (/** @type {string} */ key) =>
  key.length >= 7 ? formatDate(`${key.slice(0, 7)}-15T12:00:00`, { month: 'long' }, key) : monthTitle(key);

const count = (/** @type {number} */ n) => t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n });

/** The years of these months, in their order: how many photos, the first cover, the months' places. */
export function yearsOf(/** @type {MonthInfo[]} */ months) {
  /** @type {{year: string, count: number, cover: number|null, edge: number, places: string[]}[]} */ const out = [];
  for (const m of months) {
    const year = m.key.slice(0, 4);
    let y = out[out.length - 1];
    if (!y || y.year !== year) {
      y = { year, count: 0, cover: null, edge: 0, places: [] };
      out.push(y);
    }
    y.count += m.count;
    if (y.cover === null && m.covers.length) {
      y.cover = m.covers[0];
      y.edge = m.edges?.[0] || 0;
    }
    for (const p of m.places) if (!y.places.includes(p)) y.places.push(p);
  }
  return out;
}

const blank = html`<span class="pa-zpic pa-zblank" aria-hidden="true"></span>`;

/** Years: one tile per year. */
export function yearsHtml(/** @type {MonthInfo[]} */ months) {
  return html`<ul class="pa-years" role="list">${yearsOf(months).map(
    (y) => html`<li><button type="button" class="pa-year" data-year="${y.year}">
      ${y.cover !== null ? html`<img class="pa-zpic" src="${coverUrl(y.cover, y.edge)}" alt="" loading="lazy" decoding="async" />` : blank}
      <span class="pa-year-n">${y.year || t('photos.no_date', 'No date')}</span>
      <span class="pa-year-count">${count(y.count)}</span>
    </button></li>`
  )}</ul>`;
}

/** Months: under each year, a card per month with its mosaic. */
export function monthsHtml(/** @type {MonthInfo[]} */ months) {
  return yearsOf(months).map(
    (y) => html`<section class="pa-mon-year">
      <h2 class="pa-mon-y">${y.year || t('photos.no_date', 'No date')}</h2>
      <ul class="pa-months" role="list">${months
        .filter((m) => m.key.slice(0, 4) === y.year)
        .map(
          (
            m
          ) => html`<li><button type="button" class="pa-month" data-month="${m.key}" aria-label="${`${monthTitle(m.key)}, ${count(m.count)}`}">
            <span class="pa-mosaic" data-n="${Math.min(m.covers.length, 5)}" aria-hidden="true">${
              m.covers.length
                ? m.covers
                    .slice(0, 5)
                    .map(
                      (id, k) =>
                        html`<img src="${coverUrl(id, m.edges?.[k])}" alt="" loading="lazy" decoding="async" />`
                    )
                : blank
            }</span>
            <span class="pa-month-name">${monthName(m.key)}</span>
            ${m.places.length ? html`<span class="pa-month-places">${m.places.join(', ')}</span>` : ''}
            <span class="pa-month-count">${count(m.count)}</span>
          </button></li>`
        )}</ul>
    </section>`
  );
}

/** The bar over the Timeline: Years · Months · Days, how many photos, and the view options. */
export function zoomToolsHtml(/** @type {string} */ zoom, /** @type {number} */ total, /** @type {boolean} */ square) {
  const btn = (/** @type {string} */ id, /** @type {string} */ words) =>
    html`<button type="button" class="pa-zoom-btn" data-zoom="${id}" aria-pressed="${String(zoom === id)}">${words}</button>`;
  return html`<div class="pa-zoom" role="group" data-i18n-aria-label="photos.zoom" aria-label="${t('photos.zoom', 'Zoom level')}">
      ${btn('years', t('photos.zoom_years', 'Years'))}${btn('months', t('photos.zoom_months', 'Months'))}${btn('days', t('photos.zoom_days', 'Days'))}
    </div>
    <span class="pa-count pa-tools-count">${count(total)}</span>
    <div class="pa-vopts">
      <button type="button" class="pa-icon-btn" data-pa-vopts aria-haspopup="true" aria-expanded="false"
        data-i18n-title="photos.view_options" data-i18n-aria-label="photos.view_options"
        title="${t('photos.view_options', 'View options')}" aria-label="${t('photos.view_options', 'View options')}">
        <svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-sliders-horizontal" /></svg>
      </button>
      <div class="pa-vmenu" role="menu" data-pa-vmenu hidden>
        <button type="button" class="pa-vmenu-item" role="menuitemcheckbox" data-pa-square aria-checked="${String(square)}">
          <span class="pa-vmenu-check" aria-hidden="true"></span><span>${t('photos.square', 'Square tiles')}</span>
        </button>
      </div>
    </div>`;
}
