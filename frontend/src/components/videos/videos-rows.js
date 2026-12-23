/**
 * How Home's rows behave (vidui-a): each row scrolls sideways on its own and says so (side-scroll.js
 * puts an arrow at the edge where more is hidden), with arrow buttons on hover on desktop; a row is
 * one Tab stop, the arrow keys (and Home, End) move inside it (a roving tabindex), Enter opens the
 * tile and the focused tile shows the focus ring. Only the row scrolls, never the page.
 */
import { watchSideScroll } from '../../side-scroll.js';

const KEYS = ['ArrowLeft', 'ArrowRight', 'Home', 'End'];

/** The rows (not the grids) in `root`. */
export function rowsIn(root) {
  return /** @type {HTMLElement[]} */ ([...root.querySelectorAll('.vapp-row:not(.is-grid)')]);
}

/**
 * A row's tiles that are drawn (on a phone Up next's first tile is the spotlight card above it and
 * is not drawn in the row); every tile when none has a layout yet.
 */
export function cardsOf(row) {
  const all = /** @type {HTMLElement[]} */ ([...row.querySelectorAll('.vapp-card')]);
  const shown = all.filter((c) => c.getClientRects().length > 0);
  return shown.length ? shown : all;
}

/** One Tab stop per row: the first tile (or the one last focused) takes it; the rest and every ⋯ wait. */
export function rove(row, current = null) {
  const cards = cardsOf(row);
  const on = current && cards.includes(current) ? current : cards[0];
  for (const c of cards) c.tabIndex = c === on ? 0 : -1;
  for (const m of row.querySelectorAll('.vapp-more')) /** @type {HTMLElement} */ (m).tabIndex = -1;
  return on;
}

/** Scrolls the row so the tile is whole in view (never the page: no scrollIntoView). */
export function keepInView(row, tile) {
  const r = row.getBoundingClientRect();
  const c = tile.getBoundingClientRect();
  const pad = 8;
  if (c.left < r.left) row.scrollLeft -= r.left - c.left + pad;
  else if (c.right > r.right) row.scrollLeft += c.right - r.right + pad;
}

const reduced = () =>
  typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

/** An arrow button: most of a row's width further, smoothly unless the person asked for less motion. */
export function scrollRow(row, dir) {
  const by = Math.max(120, Math.round(row.clientWidth * 0.85)) * dir;
  if (typeof row.scrollBy === 'function') row.scrollBy({ left: by, behavior: reduced() ? 'auto' : 'smooth' });
  else row.scrollLeft += by;
}

/** The arrow keys inside a row; returns true when it moved. */
export function moveIn(e) {
  if (!KEYS.includes(e.key) || e.altKey || e.ctrlKey || e.metaKey) return false;
  const card = /** @type {HTMLElement} */ (e.target).closest?.('.vapp-card');
  const row = /** @type {HTMLElement | null} */ (card?.closest('.vapp-row:not(.is-grid)') || null);
  if (!card || !row) return false;
  const cards = cardsOf(row);
  const i = cards.indexOf(/** @type {HTMLElement} */ (card));
  const rtl = getComputedStyle(row).direction === 'rtl';
  const step = { ArrowRight: rtl ? -1 : 1, ArrowLeft: rtl ? 1 : -1 }[e.key] || 0;
  const to =
    e.key === 'Home' ? 0 : e.key === 'End' ? cards.length - 1 : Math.max(0, Math.min(cards.length - 1, i + step));
  e.preventDefault();
  if (to === i) return true;
  const next = cards[to];
  rove(row, next);
  next.focus({ preventScroll: true });
  keepInView(row, next);
  return true;
}

/**
 * Sets up every row in `root` (after Home is drawn): the Tab stops, the side-scroll cue, the arrow
 * buttons and the keys. Returns a function that undoes it (before Home is drawn again).
 */
export function bindRows(root) {
  const rows = rowsIn(root);
  // Read pass first (rove reads getClientRects), then Write pass (watchSideScroll mutates data-more)
  for (const row of rows) rove(row);
  const stops = rows.map((row) => watchSideScroll(row));
  const onKey = (e) => moveIn(e);
  const onFocus = (e) => {
    const card = /** @type {HTMLElement} */ (e.target).closest?.('.vapp-card');
    const row = card?.closest('.vapp-row:not(.is-grid)');
    if (card && row) rove(row, /** @type {HTMLElement} */ (card));
  };
  const onClick = (e) => {
    const btn = /** @type {HTMLElement} */ (e.target).closest?.('[data-vapp-scroll]');
    const row = btn?.parentElement?.querySelector('.vapp-row');
    if (btn && row) scrollRow(/** @type {HTMLElement} */ (row), Number(btn.getAttribute('data-vapp-scroll')) || 1);
  };
  root.addEventListener('keydown', onKey);
  root.addEventListener('focusin', onFocus);
  root.addEventListener('click', onClick);
  return () => {
    stops.forEach((stop) => stop());
    root.removeEventListener('keydown', onKey);
    root.removeEventListener('focusin', onFocus);
    root.removeEventListener('click', onClick);
  };
}
