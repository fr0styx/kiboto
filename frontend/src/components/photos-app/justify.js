// Photos' justified rows: each photo keeps its shape and every row fills the width at about one
// height, like the big photo apps. Pure layout, no DOM: ratios + width + target height in, rows out.
// A row is never drawn taller than its thumbnails allow (at most MAX_SCALE their size), and the last
// row of a day keeps the target height instead of being stretched across the width.

export const GAP = 4;
/** The long edge of an older thumbnail in Kib's index (and of one whose edge is not known). Newer ones
 * are 512 px and say so (`thumb_edge`): a row is never much taller than its photos' thumbnails allow. */
export const THUMB_EDGE = 224;
export const MAX_SCALE = 1.3;
const SHAPE = 4 / 3; // a photo whose size the index does not know

/** The row height Photos aims for in a window this wide: ~200 px, ~150 px from 520 px, ~110 px below. */
export function targetHeight(/** @type {number} */ windowWidth) {
  if (windowWidth > 960) return 200;
  if (windowWidth >= 520) return 150;
  return 110;
}

/** The long edge of a photo's thumbnail: the one the index recorded, else THUMB_EDGE. */
export function edgeOf(/** @type {{thumb_edge?: number}|null|undefined} */ p) {
  const e = Number(p?.thumb_edge) || 0;
  return e > 0 ? e : THUMB_EDGE;
}

/** A photo's width / height from the index; 4:3 when either is missing or 0. Extremes are held in. */
export function ratioOf(/** @type {{width?: number, height?: number}|null|undefined} */ p) {
  const w = Number(p?.width) || 0;
  const h = Number(p?.height) || 0;
  if (w <= 0 || h <= 0) return SHAPE;
  return Math.min(Math.max(w / h, 0.25), 5);
}

/** The tallest a row may be with a photo of this shape in it: its thumbnail drawn at most MAX_SCALE. */
export function tallest(/** @type {number} */ ratio, edge = THUMB_EDGE) {
  return MAX_SCALE * (ratio >= 1 ? edge / ratio : edge);
}

/**
 * @typedef {{start: number, end: number, height: number, widths: number[], last: boolean}} Row
 * start/end index the ratios (end not included); widths are whole pixels.
 */

/** One row of ratios[start..end) at `height`, its widths rounded so a full row ends at the width exactly. */
function row(
  /** @type {number[]} */ ratios,
  /** @type {number} */ start,
  /** @type {number} */ end,
  /** @type {number} */ height,
  /** @type {{width: number, gap: number, last: boolean}} */ o
) {
  const h = Math.max(1, height);
  const widths = ratios.slice(start, end).map((r) => Math.max(1, Math.round(r * h)));
  if (!o.last && widths.length) {
    // a full row: the rounding is evened out on its last photo
    const used = widths.reduce((a, b) => a + b, 0) + o.gap * (widths.length - 1);
    widths[widths.length - 1] = Math.max(1, widths[widths.length - 1] + Math.round(o.width) - used);
  }
  return { start, end, height: Math.round(h), widths, last: o.last };
}

/**
 * The rows for photos of these shapes in a box `width` wide, aiming at `target` px tall. A row closes
 * when one more photo would make it shorter than the target, or without that photo when that is
 * nearer the target or when that photo's thumbnail would be drawn past MAX_SCALE its size.
 * `opts.edges` gives each photo's thumbnail edge (edgeOf); `opts.edge` one for all (THUMB_EDGE).
 * @param {number[]} ratios @param {number} width @param {number} target
 * @param {{gap?: number, edge?: number, edges?: number[]}} [opts]
 * @returns {Row[]}
 */
export function justify(ratios, width, target, opts = {}) {
  const gap = opts.gap ?? GAP;
  const one = opts.edge ?? THUMB_EDGE;
  const edgeAt = (/** @type {number} */ i) => opts.edges?.[i] || one;
  const w = Math.max(1, width);
  const o = { width: w, gap, last: false };
  /** @type {Row[]} */ const rows = [];
  const fill = (/** @type {number} */ sum, /** @type {number} */ n) => (w - gap * (n - 1)) / sum;
  let start = 0;
  let sum = 0;
  let cap = Infinity; // the tallest the row may be for the photos in it so far
  for (let i = 0; i < ratios.length; i++) {
    const before = { cap, h: i > start ? fill(sum, i - start) : Infinity };
    sum += ratios[i];
    cap = Math.min(cap, tallest(ratios[i], edgeAt(i)));
    const h = fill(sum, i - start + 1);
    if (h > target) continue;
    // the row without this photo (never an empty one) needs no photo drawn past its size
    const fits = i > start && before.h <= before.cap;
    const nearer = before.h - Math.min(target, before.cap) < Math.min(target, cap) - h;
    if (h > cap && !fits) continue; // this photo cannot be drawn so tall: more photos make the row lower
    if (fits && (h > cap || nearer)) {
      // the row closes without this photo, and this photo starts the next
      rows.push(row(ratios, start, i, before.h, o));
      start = i;
      sum = ratios[i];
      cap = tallest(ratios[i], edgeAt(i));
      if (fill(sum, 1) > Math.min(target, cap)) continue;
    }
    rows.push(row(ratios, start, i + 1, fill(sum, i - start + 1), o));
    start = i + 1;
    sum = 0;
    cap = Infinity;
  }
  if (start < ratios.length) rows.push(row(ratios, start, ratios.length, Math.min(target, cap), { ...o, last: true }));
  return rows;
}

/** About how tall `n` photos lay out before they are loaded (from the counts alone): rows of the target. */
export function estimate(
  /** @type {number} */ n,
  /** @type {number} */ width,
  /** @type {number} */ target,
  square = false
) {
  if (n <= 0) return 0;
  const perRow = Math.max(1, (Math.max(1, width) + GAP) / ((square ? 1 : SHAPE) * target + GAP));
  return Math.ceil(n / perRow) * (target + GAP);
}
