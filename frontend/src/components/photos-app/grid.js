// The Photos app's grid: photos by day, each a button with its small picture. A photo on a drive
// that sleeps is an "asleep" placeholder (its picture from Kib's index when there is one) and
// opening it asks first, because that wakes the drive. Opening uses the picture viewer.
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { formatDate } from '../../format.js';
import { showConfirmToast } from '../../toast.js';
import { thumbUrl } from './api.js';

/**
 * @typedef {{path: string, name: string, file_id?: number|null, thumb?: boolean, asleep?: boolean,
 *   mtime?: number, size?: number, dominant?: string, taken_at?: string|null, place?: string}} Photo
 * @typedef {{date: string, count?: number, items: Photo[]}} Day
 */

/** A day's heading: "Saturday, 1 June 2023", or "No date". */
export function dayTitle(/** @type {string} */ day) {
  if (!day) return t('photos.no_date', 'No date');
  return formatDate(`${day}T12:00:00`, { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' }, day);
}

/** One photo's button; `chosen` (a set of paths) turns the grid into a picker. */
export function tileHtml(
  /** @type {Photo} */ p,
  /** @type {number} */ i,
  /** @type {Set<string>|null} */ chosen = null
) {
  const src = thumbUrl(p);
  const label = p.asleep ? t('photos.tile_asleep', '{name}, on a drive that is asleep', { name: p.name }) : p.name;
  const pressed = chosen ? raw(` aria-pressed="${chosen.has(p.path)}"`) : '';
  const cls = `pa-tile${p.asleep ? ' is-asleep' : ''}${chosen?.has(p.path) ? ' is-chosen' : ''}`;
  const picture = src
    ? html`<img src="${src}" alt="" loading="lazy" decoding="async" />`
    : html`<span class="pa-tile-blank" aria-hidden="true"></span>`;
  const badge = p.asleep ? html`<span class="pa-asleep" aria-hidden="true">${t('photos.asleep', 'Asleep')}</span>` : '';
  return html`<button type="button" class="${cls}" data-i="${i}" aria-label="${label}" title="${p.name}"${pressed}>
    ${picture}${badge}
  </button>`;
}

/** The days as headed groups of tiles; data-i counts through all of them from `start`. */
export function daysHtml(/** @type {Day[]} */ days, start = 0, /** @type {Set<string>|null} */ chosen = null) {
  let i = start;
  return days.map((d) => {
    const count = d.count ?? d.items.length;
    const tiles = d.items.map((p) => tileHtml(p, i++, chosen));
    return html`<section class="pa-day">
      <h3 class="pa-day-title">
        ${dayTitle(d.date)}
        <span class="pa-day-count">${t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n: count })}</span>
      </h3>
      <div class="pa-grid">${tiles}</div>
    </section>`;
  });
}

/** Every photo of the days, in order (the order data-i counts in). */
export const flatten = (/** @type {Day[]} */ days) => days.flatMap((d) => d.items);

/** A next page added to the days already shown: a day cut by the page edge stays one day. */
export function mergeDays(/** @type {Day[]} */ shown, /** @type {Day[]} */ more) {
  const out = shown.map((d) => ({ ...d, items: [...d.items] }));
  for (const d of more) {
    const last = out[out.length - 1];
    if (last && last.date === d.date) last.items.push(...d.items);
    else out.push({ ...d, items: [...d.items] });
  }
  return out;
}

/** Each tile's placeholder takes the photo's main colour (from the index), set as a CSS value. */
export function paintTiles(/** @type {HTMLElement} */ root, /** @type {Photo[]} */ items) {
  root.querySelectorAll('.pa-tile[data-i]').forEach((el) => {
    const p = items[Number(/** @type {HTMLElement} */ (el).dataset.i)];
    if (p && /^#[0-9a-f]{6}$/i.test(p.dominant || '')) {
      /** @type {HTMLElement} */ (el).style.setProperty('--pa-dominant', /** @type {string} */ (p.dominant));
    }
  });
}

/** Opens the photo in the picture viewer, next/previous through the others shown (not asleep). */
async function viewerOpen(/** @type {Photo} */ p, /** @type {Photo[]} */ list) {
  const files = list.map((x) => ({ path: x.path, name: x.name, mtime: x.mtime, size: x.size }));
  const m = await import('../file-preview-modal.js');
  return m.openFilePreviewModal(p.path, p.name, null, files);
}

/**
 * Opens photo i of `items`; one on a sleeping drive first asks (opening it wakes the drive).
 * @returns {Promise<boolean>} whether it opened now
 */
export async function openPhoto(/** @type {Photo[]} */ items, /** @type {number} */ i, opener = viewerOpen) {
  const p = items[i];
  if (!p) return false;
  const go = () =>
    opener(
      p,
      items.filter((x) => !x.asleep || x === p)
    );
  if (!p.asleep) {
    await go();
    return true;
  }
  showConfirmToast(
    t('photos.asleep_title', 'This drive is asleep'),
    t('photos.asleep_open', 'This photo is on a drive that is asleep. Opening it wakes the drive. Open it?'),
    () => {
      go();
    },
    null,
    { okText: t('photos.asleep_wake', 'Wake and open') }
  );
  return false;
}
