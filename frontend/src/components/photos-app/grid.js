// The Photos app's grid: photos by day, each a button with its small picture. A photo on a drive
// that sleeps shows the small copy Kib's index keeps (a plain placeholder when there is none), and
// opening it asks first, because that wakes the drive. One notice over the view says so, not a
// badge on every tile; a tile is marked only when some photos shown sleep and others do not.
// Opening uses Photos' own viewer (viewer.js).
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { formatDate } from '../../format.js';
import { showConfirmToast } from '../../toast.js';
import { thumbUrl } from './api.js';
import { isPicture } from '../image-viewer/formats.js';
import { movingAttr, movingBadgeHtml } from './moving.js';

/**
 * @typedef {{path: string, name: string, file_id?: number|null, thumb?: boolean, asleep?: boolean,
 *   mtime?: number, size?: number, dominant?: string, taken_at?: string|null, place?: string,
 *   thumb_edge?: number, raw?: RawFile|null, burst?: {key: string, count: number}|null}} Photo
 *   `burst`: the first photo of a burst the Timeline stacks (later-bursts), and how many it holds
 * @typedef {{path: string, name: string, file_id?: number|null, size?: number, mtime?: number}} RawFile
 *   the RAW file kept beside a JPEG or HEIC of the same shot (they are one photo)
 * @typedef {{date: string, count?: number, items: Photo[]}} Day
 */

/** A day's heading: "Saturday, 1 June 2023", or "No date". */
export function dayTitle(/** @type {string} */ day) {
  if (!day) return t('photos.no_date', 'No date');
  if (day.length === 4) return day; // grouped by year
  if (day.length === 7) return formatDate(`${day}-15T12:00:00`, { year: 'numeric', month: 'long' }, day); // by month
  return formatDate(`${day}T12:00:00`, { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' }, day);
}

const MOON = '/zi-sprite.svg#zi-moon';
const PICTURE = '/zi-sprite.svg#zi-image';

/** An empty view, drawn like Kiboto's other empty lists (54-empty-state.css): an icon, the words, a next step. */
export function emptyHtml(/** @type {string} */ text, /** @type {any} */ action = '') {
  return html`<div class="empty-state pa-empty" role="status">
    <svg class="zi empty-state-icon" aria-hidden="true" focusable="false"><use href="${PICTURE}" /></svg>
    <div class="empty-state-body">${text}</div>
    ${action}
  </div>`;
}

/** Whether the photos shown sleep: none of them, all of them, or some (tiles then carry a mark). */
export function asleepState(/** @type {Photo[]} */ items) {
  const n = items.filter((p) => p.asleep).length;
  return { n, state: n === 0 ? 'none' : n === items.length ? 'all' : 'some' };
}

/** The one notice over a view whose photos (all or some) are on a drive that is asleep. */
export function asleepNoteHtml(/** @type {Photo[]} */ items) {
  const { state } = asleepState(items);
  if (state === 'none') return '';
  const text =
    state === 'all'
      ? t(
          'photos.asleep_all',
          'These photos are on a drive that is asleep. You see the small copies Kib keeps; opening a photo wakes the drive.'
        )
      : t(
          'photos.asleep_some',
          'Some photos here are on a drive that is asleep; each has a moon. You see the small copies Kib keeps; opening one wakes its drive.'
        );
  return html`<p class="pa-asleep-note" role="status">
    <svg class="zi pa-asleep-ic" aria-hidden="true" focusable="false"><use href="${MOON}" /></svg><span>${text}</span>
  </p>`;
}

/**
 * One photo's button; `chosen` (a set of paths) turns the grid into a picker, and `mark` puts a
 * small moon on a sleeping photo (only when the photos around it do not all sleep).
 */
/** The small "RAW" on a photo kept as a RAW + JPEG (or HEIC) pair; "" for a photo of one file. */
export const rawBadgeHtml = (/** @type {Photo} */ p) =>
  p.raw ? html`<span class="pa-tile-raw" aria-hidden="true">RAW</span>` : '';

/** A tile's words for a screen reader: its name, and whether a RAW file is kept beside it. */
export function tileLabel(/** @type {Photo} */ p) {
  const name = p.raw ? t('rawp.tile', '{name}, with a RAW file', { name: p.name }) : p.name;
  return p.asleep ? t('photos.tile_asleep', '{name}, on a drive that is asleep', { name }) : name;
}

/** A tile that may hold a moving picture carries its file's key (moving.js looks at it, plays it). */
export const movingAttrHtml = (/** @type {Photo} */ p) => {
  const key = movingAttr(p);
  return key ? html` data-mv="${key}"` : '';
};

export function tileHtml(
  /** @type {Photo} */ p,
  /** @type {number} */ i,
  /** @type {Set<string>|null} */ chosen = null,
  mark = false
) {
  const src = thumbUrl(p);
  const label = tileLabel(p);
  const pressed = chosen ? raw(` aria-pressed="${chosen.has(p.path)}"`) : '';
  const cls = `pa-tile${p.asleep ? ' is-asleep' : ''}${src ? '' : ' is-plain'}${chosen?.has(p.path) ? ' is-chosen' : ''}`;
  const eager = i >= 0 && i < 18;
  const picture = src
    ? eager
      ? html`<img src="${src}" alt="" loading="eager" fetchpriority="high" decoding="async" />`
      : html`<img src="${src}" alt="" loading="lazy" decoding="async" />`
    : '';
  const moon =
    mark && p.asleep
      ? html`<span class="pa-tile-mark" aria-hidden="true"><svg class="zi"><use href="${MOON}" /></svg></span>`
      : '';
  return html`<button type="button" class="${cls}" data-i="${i}" aria-label="${label}" title="${p.name}"${pressed}${movingAttrHtml(p)}>
    ${picture}<svg class="zi pa-tile-ph" aria-hidden="true" focusable="false"><use href="${PICTURE}" /></svg>${moon}${rawBadgeHtml(p)}${movingBadgeHtml(p)}<span class="pa-tcheck" aria-hidden="true"></span>
  </button>`;
}

/** The days as headed groups of tiles; data-i counts through all of them from `start`. Each day's
 *  circle (data-dsel-range="first-last") selects the day. */
export function daysHtml(/** @type {Day[]} */ days, start = 0, /** @type {Set<string>|null} */ chosen = null) {
  let i = start;
  const mark = asleepState(flatten(days)).state === 'some';
  return days.map((d) => {
    const count = d.count ?? d.items.length;
    const first = i;
    const tiles = d.items.map((p) => tileHtml(p, i++, chosen, mark));
    const title = dayTitle(d.date);
    const on = Boolean(chosen && d.items.length && d.items.every((p) => chosen.has(p.path)));
    const sel = t('phb.sel_day', 'Select {day}', { day: title });
    return html`<section class="pa-day">
      <h3 class="pa-day-title">
        <button type="button" class="pa-dsel" data-dsel-range="${first}-${i - 1}" aria-pressed="${String(on)}" aria-label="${sel}" title="${sel}"></button>
        ${title}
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

/**
 * A small picture that does not load leaves the tile's plain placeholder (like Videos' posters),
 * never a broken image.
 */
export function paintTiles(/** @type {HTMLElement} */ root, /** @type {Photo[]} */ _items = []) {
  root.querySelectorAll('.pa-tile[data-i] img').forEach((img) => {
    const plain = () => img.closest('.pa-tile')?.classList.add('is-plain');
    img.addEventListener('error', plain, { once: true });
  });
}

/**
 * Opens the photo in Photos' own viewer, next/previous through the others shown (not asleep); a
 * video plays in the video player, as in File Explorer.
 */
async function viewerOpen(/** @type {Photo} */ p, /** @type {Photo[]} */ list) {
  if (!isPicture(p.name)) {
    const files = list.map((x) => ({ path: x.path, name: x.name, mtime: x.mtime, size: x.size }));
    const m = await import('../file-preview-modal.js');
    return m.openFilePreviewModal(p.path, p.name, null, files);
  }
  const v = await import('./viewer.js');
  return v.openViewer(list, list.indexOf(p));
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
