/**
 * Dragging a pinned tile to a new place in Start's Pinned grid (stage 6a), with a mouse or a
 * trackpad. The press becomes a drag after a few pixels; a bar beside a tile marks where it will go,
 * Escape puts it back, and the click that ends the drag opens nothing. A touch keeps its long press,
 * which opens the menu.
 *
 * The same moves without dragging (WCAG 2.5.7): the tile's menu (Move left, Move right, Move to
 * start) and Alt+Shift+arrow keys, both in start-panel.js. The marker never animates, so reduced
 * motion has nothing to turn off (start-lazy.css).
 */

/** How far the pointer moves before a press becomes a drag. */
const START_PX = 6;
const PINNED = '[data-nav="pinned"] .kb-start-tile';

/** @type {null | {tile: HTMLElement, panel: HTMLElement, x: number, y: number, moving: boolean, to: number, from: number, rtl: boolean, tiles: HTMLElement[], rects: Array<{left: number, right: number, top: number, bottom: number}>, rafId: number, pendingX: number, pendingY: number, hasPending: boolean, end: () => void}} */
let _drag = null;

/** Whether a tile is being dragged now. */
export function isDragging() {
  return Boolean(_drag?.moving);
}

function tilesOf(panel) {
  return /** @type {HTMLElement[]} */ (Array.from(panel.querySelectorAll(PINNED)));
}

function clearMarks(panel) {
  panel
    .querySelectorAll('.kb-start-drop-before, .kb-start-drop-after')
    .forEach((el) => el.classList.remove('kb-start-drop-before', 'kb-start-drop-after'));
}

/**
 * The tile under the point, or the nearest one, and whether the drop goes after it.
 * @param {HTMLElement[]} tiles
 * @param {number} x
 * @param {number} y
 * @param {boolean} rtl
 */
export function dropTarget(tiles, x, y, rtl = false) {
  let best = null;
  let bestD = Infinity;
  for (const tile of tiles) {
    const r = tile.getBoundingClientRect();
    const inside = x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
    const d = inside ? -1 : Math.hypot(x - (r.left + r.right) / 2, y - (r.top + r.bottom) / 2);
    if (d < bestD) {
      bestD = d;
      best = { tile, after: rtl ? x < (r.left + r.right) / 2 : x > (r.left + r.right) / 2 };
    }
  }
  return best;
}

/** Drop target using pre-cached tile rects (avoids per-move layout thrashing). */
function cachedDropTarget(tiles, rects, x, y, rtl = false) {
  let best = null;
  let bestD = Infinity;
  for (let i = 0; i < tiles.length; i++) {
    const r = rects[i];
    const inside = x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
    const d = inside ? -1 : Math.hypot(x - (r.left + r.right) / 2, y - (r.top + r.bottom) / 2);
    if (d < bestD) {
      bestD = d;
      best = { tile: tiles[i], idx: i, after: rtl ? x < (r.left + r.right) / 2 : x > (r.left + r.right) / 2 };
    }
  }
  return best;
}

/** The place the dragged tile goes to for the pointer at (x, y), and the marker beside its target. */
function track(x, y) {
  if (!_drag) return;
  const { panel, tile, from, tiles, rects, rtl } = _drag;
  const hit = cachedDropTarget(tiles, rects, x, y, rtl);
  clearMarks(panel);
  _drag.to = from;
  if (!hit || hit.tile === tile) return;
  let to = hit.idx + (hit.after ? 1 : 0);
  if (from < to) to -= 1;
  _drag.to = to;
  if (to !== from) hit.tile.classList.add(hit.after ? 'kb-start-drop-after' : 'kb-start-drop-before');
}

/**
 * Lets the person drag pinned tiles in `panel`.
 * @param {HTMLElement} panel
 * @param {{move: (key: string, to: number) => void}} hooks move: saves the new order and draws it
 */
export function wireReorder(panel, hooks) {
  panel.addEventListener('dragstart', (e) => {
    if (/** @type {Element} */ (e.target)?.closest?.('[data-nav="pinned"]')) e.preventDefault(); // a logo's own drag
  });
  panel.addEventListener('pointerdown', (e) => {
    if (e.pointerType !== 'mouse' || e.button !== 0 || _drag) return;
    const tile = /** @type {HTMLElement | null} */ (/** @type {Element} */ (e.target).closest?.(PINNED));
    if (!tile) return;
    const tiles = tilesOf(panel);
    const from = tiles.indexOf(tile);
    const rects = tiles.map((el) => {
      const r = el.getBoundingClientRect();
      return { left: r.left, right: r.right, top: r.top, bottom: r.bottom };
    });
    const rtl = getComputedStyle(tile).direction === 'rtl';
    const flushMove = () => {
      if (!_drag) return;
      _drag.rafId = 0;
      if (!_drag.hasPending) return;
      _drag.hasPending = false;
      track(_drag.pendingX, _drag.pendingY);
    };
    const move = (/** @type {PointerEvent} */ m) => {
      if (!_drag) return;
      if (!_drag.moving) {
        if (Math.hypot(m.clientX - _drag.x, m.clientY - _drag.y) < START_PX) return;
        _drag.moving = true;
        tile.classList.add('kb-start-dragging');
        panel.classList.add('kb-start-drag-on');
      }
      m.preventDefault(); // no text selection while dragging
      _drag.pendingX = m.clientX;
      _drag.pendingY = m.clientY;
      _drag.hasPending = true;
      if (_drag.rafId) return;
      if (typeof requestAnimationFrame === 'function') {
        _drag.rafId = requestAnimationFrame(flushMove);
      } else {
        flushMove();
      }
    };
    const up = (/** @type {PointerEvent} */ u) => {
      const was = _drag;
      if (!was) return;
      if (was.rafId && typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(was.rafId);
        was.rafId = 0;
      }
      if (was.moving) track(u.clientX, u.clientY);
      const { moving, to } = was;
      was.end();
      if (!moving) return; // a plain click: it opens the app as before
      // the click that ends the drag opens nothing; the new order is drawn after it
      const swallow = (/** @type {Event} */ c) => {
        c.preventDefault();
        c.stopPropagation();
      };
      window.addEventListener('click', swallow, true);
      setTimeout(() => {
        window.removeEventListener('click', swallow, true);
        if (to !== from) hooks.move(tile.dataset.key || '', to);
      }, 0);
    };
    const key = (/** @type {KeyboardEvent} */ k) => {
      if (k.key !== 'Escape' || !_drag) return;
      k.preventDefault();
      k.stopPropagation(); // puts the tile back; Start stays open
      _drag.end();
    };
    const cancel = () => _drag?.end();
    const end = () => {
      if (_drag?.rafId && typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(_drag.rafId);
        _drag.rafId = 0;
      }
      tile.classList.remove('kb-start-dragging');
      panel.classList.remove('kb-start-drag-on');
      clearMarks(panel);
      document.removeEventListener('pointermove', move, true);
      document.removeEventListener('pointerup', up, true);
      document.removeEventListener('pointercancel', cancel, true);
      window.removeEventListener('keydown', key, true);
      window.removeEventListener('blur', cancel);
      _drag = null;
    };
    _drag = {
      tile,
      panel,
      x: e.clientX,
      y: e.clientY,
      moving: false,
      to: from,
      from,
      rtl,
      tiles,
      rects,
      rafId: 0,
      pendingX: e.clientX,
      pendingY: e.clientY,
      hasPending: false,
      end,
    };
    document.addEventListener('pointermove', move, true);
    document.addEventListener('pointerup', up, true);
    document.addEventListener('pointercancel', cancel, true);
    window.addEventListener('keydown', key, true);
    window.addEventListener('blur', cancel);
  });
}

/** Ends a drag without moving anything (Start closing). */
export function cancelDrag() {
  _drag?.end();
}
