/**
 * Mouse and touch on the picture: drag to pan (only when zoomed, and only as far as the picture
 * goes), pinch to zoom around the point between the fingers, double-tap to zoom, and on a picture
 * at fit: swipe sideways for the next photo, down to close, up for the details.
 */
import { clampPan, zoomAt, canPan } from './pan-zoom.js';

/**
 * @typedef {import('./pan-zoom.js').View} View
 * @typedef {import('./pan-zoom.js').Box} Box
 * @param {HTMLElement} el the viewport
 * @param {{view: () => View, box: () => Box, setView: (v: View) => void, onSwipe: (dir: number) => void,
 *   onSwipeDown: () => void, onSwipeUp: () => void, onDoubleTap: (cx: number, cy: number) => void,
 *   ignore?: (target: HTMLElement) => boolean}} h
 * @returns {() => void} removes the listeners
 */
export function attachPictureGestures(el, h) {
  /** @type {Map<number, {x: number, y: number}>} */
  const pts = new Map();
  /** @type {null | {x: number, y: number, t: number, view: View, pan: boolean, touch: boolean, id: number}} */
  let one = null;
  /** @type {null | {d: number, mx: number, my: number, view: View}} */
  let pinch = null;
  let lastTap = { t: 0, x: 0, y: 0 };
  let moveRaf = 0;
  let moveDirty = false;
  /** @type {{cx: number, cy: number} | null} */
  let cachedCentre = null;

  const centre = () => {
    const r = el.getBoundingClientRect();
    return { cx: r.left + r.width / 2, cy: r.top + r.height / 2 };
  };
  const cancelMoveRaf = () => {
    if (moveRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(moveRaf);
    moveRaf = 0;
  };
  const applyMove = () => {
    moveRaf = 0;
    if (!moveDirty) return;
    moveDirty = false;
    if (pinch && pts.size >= 2 && pinch.d > 0) {
      const [a, b] = [...pts.values()];
      const d = Math.hypot(a.x - b.x, a.y - b.y);
      const mx = (a.x + b.x) / 2;
      const my = (a.y + b.y) / 2;
      const { cx, cy } = cachedCentre || centre();
      const box = h.box();
      // zoom around where the fingers started, then follow the fingers as they move together
      const z = zoomAt(pinch.view, d / pinch.d, pinch.mx - cx, pinch.my - cy, box);
      h.setView(clampPan({ zoom: z.zoom, panX: z.panX + (mx - pinch.mx), panY: z.panY + (my - pinch.my) }, box));
      return;
    }
    if (one && one.pan) {
      const p = pts.get(one.id);
      if (!p) return;
      h.setView(
        clampPan(
          { zoom: one.view.zoom, panX: one.view.panX + (p.x - one.x), panY: one.view.panY + (p.y - one.y) },
          h.box()
        )
      );
    }
  };
  const startOne = (/** @type {PointerEvent} */ e) => {
    const view = h.view();
    one = {
      x: e.clientX,
      y: e.clientY,
      t: Date.now(),
      view,
      pan: canPan(view, h.box()),
      touch: e.pointerType !== 'mouse',
      id: e.pointerId,
    };
  };

  const down = (/** @type {PointerEvent} */ e) => {
    if (h.ignore && h.ignore(/** @type {HTMLElement} */ (e.target))) return;
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pts.size === 1) {
      cachedCentre = centre();
      startOne(e);
      if (one && (one.pan || one.touch)) {
        try {
          el.setPointerCapture(e.pointerId);
        } catch (_) {
          // capture is a nicety
        }
      }
      if (one && one.pan) el.classList.add('is-grabbing');
    } else if (pts.size === 2 && e.pointerType !== 'mouse') {
      if (moveDirty) {
        cancelMoveRaf();
        applyMove();
      }
      cachedCentre = centre();
      const [a, b] = [...pts.values()];
      pinch = { d: Math.hypot(a.x - b.x, a.y - b.y), mx: (a.x + b.x) / 2, my: (a.y + b.y) / 2, view: h.view() };
      one = null;
    }
  };

  const move = (/** @type {PointerEvent} */ e) => {
    if (!pts.has(e.pointerId)) return;
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (!(pinch && pts.size >= 2 && pinch.d > 0) && !(one && one.pan && e.pointerId === one.id)) return;
    moveDirty = true;
    if (moveRaf) return;
    if (typeof requestAnimationFrame === 'function') moveRaf = requestAnimationFrame(applyMove);
    else applyMove();
  };

  const up = (/** @type {PointerEvent} */ e) => {
    if (!pts.has(e.pointerId)) return;
    if (moveDirty) {
      cancelMoveRaf();
      if (e.type !== 'pointercancel') applyMove();
      else moveDirty = false;
    } else {
      cancelMoveRaf();
    }
    pts.delete(e.pointerId);
    el.classList.remove('is-grabbing');
    if (pinch) {
      if (pts.size < 2) pinch = null;
      if (pts.size === 1) {
        // the finger left on the glass carries on panning from here
        const [id, p] = [...pts.entries()][0];
        const view = h.view();
        one = { x: p.x, y: p.y, t: Date.now(), view, pan: canPan(view, h.box()), touch: true, id };
      }
      if (pts.size === 0) cachedCentre = null;
      return;
    }
    if (!one || e.pointerId !== one.id || e.type === 'pointercancel') {
      one = null;
      if (pts.size === 0) cachedCentre = null;
      return;
    }
    const dx = e.clientX - one.x;
    const dy = e.clientY - one.y;
    const dt = Date.now() - one.t;
    const s = one;
    one = null;
    cachedCentre = null;
    if (!s.touch) return;
    if (Math.abs(dx) < 10 && Math.abs(dy) < 10 && dt < 300) {
      const now = Date.now();
      if (now - lastTap.t < 320 && Math.hypot(e.clientX - lastTap.x, e.clientY - lastTap.y) < 40) {
        const { cx, cy } = centre();
        h.onDoubleTap(e.clientX - cx, e.clientY - cy);
        lastTap = { t: 0, x: 0, y: 0 };
      } else lastTap = { t: now, x: e.clientX, y: e.clientY };
      return;
    }
    if (s.pan || dt > 800) return;
    if (Math.abs(dx) > 60 && Math.abs(dy) < Math.abs(dx) * 0.6) h.onSwipe(dx < 0 ? 1 : -1);
    else if (dy > 90 && Math.abs(dx) < dy * 0.6) h.onSwipeDown();
    else if (dy < -90 && Math.abs(dx) < -dy * 0.6) h.onSwipeUp();
  };

  el.addEventListener('pointerdown', down);
  el.addEventListener('pointermove', move);
  el.addEventListener('pointerup', up);
  el.addEventListener('pointercancel', up);
  return () => {
    cancelMoveRaf();
    moveDirty = false;
    pts.clear();
    one = null;
    pinch = null;
    cachedCentre = null;
    el.removeEventListener('pointerdown', down);
    el.removeEventListener('pointermove', move);
    el.removeEventListener('pointerup', up);
    el.removeEventListener('pointercancel', up);
  };
}
