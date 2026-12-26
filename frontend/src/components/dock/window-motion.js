// GPU-only WAAPI window lifecycle & FLIP motion primitives.
// Zero layout-property transitions; synchronous no-op in reduced-motion, hydration, or jsdom.

import { prefersReducedMotion } from '../../motion.js';
import { windowSession } from './window-state.js';

/** @type {WeakMap<Element, { anim: Animation, cleanup: () => void }>} */
const _active = new WeakMap();

const EASE_OUT = 'cubic-bezier(0.22, 1, 0.36, 1)';
const EASE_IN = 'cubic-bezier(0.4, 0, 1, 1)';
const EASE_MIN = 'cubic-bezier(0.4, 0, 0.2, 1)';

/**
 * @param {string} [winId]
 * @returns {'none' | 'eco' | 'full'}
 */
export function windowMotionMode(winId = '') {
  if (prefersReducedMotion()) return 'none';
  const dockWs = typeof window !== 'undefined' ? /** @type {any} */ (window).DockManager?.windowSession : null;
  if (
    windowSession?.phase === 'HYDRATING' ||
    windowSession?.phase === 'BOOT_SHELLS' ||
    dockWs?.phase === 'HYDRATING' ||
    dockWs?.phase === 'BOOT_SHELLS'
  ) {
    return 'none';
  }
  if (winId && (windowSession?.isRestoring?.(winId) || dockWs?.isRestoring?.(winId))) {
    return 'none';
  }
  if (typeof Element === 'undefined' || typeof Element.prototype.animate !== 'function') return 'none';
  if (typeof document !== 'undefined' && document.body?.dataset?.performanceMode === 'eco') return 'eco';
  return 'full';
}

/**
 * Cancels any in-flight WAAPI animation on `el` and cleans up its transient classes/styles.
 * Cancelled close/minimize animations do NOT invoke their `onDone` callbacks.
 * @param {Element | null | undefined} el
 */
export function cancelWindowAnimation(el) {
  if (!el) return;
  const entry = _active.get(el);
  if (!entry) return;
  _active.delete(el);
  try {
    entry.anim.onfinish = null;
    entry.anim.oncancel = null;
    entry.anim.cancel();
  } catch {}
  entry.cleanup();
}

/**
 * @param {HTMLElement} el
 * @param {Keyframe[]} keyframes
 * @param {KeyframeAnimationOptions} timing
 * @param {{ onDone?: () => void, extraCleanup?: () => void, minimizing?: boolean, closing?: boolean }} [hooks]
 * @returns {Animation | null}
 */
function runAnim(el, keyframes, timing, hooks = {}) {
  cancelWindowAnimation(el);
  el.classList.add('window-animating');
  if (hooks.minimizing) el.classList.add('window-minimizing');
  if (hooks.closing) el.classList.add('window-closing');
  const cleanup = () => {
    el.classList.remove('window-animating');
    if (hooks.minimizing) el.classList.remove('window-minimizing');
    if (hooks.closing) el.classList.remove('window-closing');
    hooks.extraCleanup?.();
  };
  let anim;
  try {
    anim = el.animate(keyframes, timing);
  } catch {
    cleanup();
    hooks.onDone?.();
    return null;
  }
  if (!anim) {
    cleanup();
    hooks.onDone?.();
    return null;
  }
  const entry = { anim, cleanup };
  _active.set(el, entry);
  anim.onfinish = () => {
    if (_active.get(el) !== entry) return;
    _active.delete(el);
    cleanup();
    hooks.onDone?.();
  };
  anim.oncancel = () => {
    if (_active.get(el) !== entry) return;
    _active.delete(el);
    cleanup();
  };
  return anim;
}

/** @param {HTMLElement} el */
function baseTransformOf(el) {
  const tf = el.style?.transform;
  return tf && tf !== 'none' ? tf : '';
}

/**
 * Computes (dx, dy) from `el` center to its dock button center (works for bottom, left, and top dock).
 * @param {HTMLElement} el
 * @param {string} [dockId]
 */
function dockTargetDelta(el, dockId) {
  const winRect = el.getBoundingClientRect?.();
  if (!winRect || winRect.width <= 0 || winRect.height <= 0) return { dx: 0, dy: 140 };
  const normId =
    dockId && (dockId === 'fm' || dockId.startsWith('fm-') || dockId.startsWith('file-manager-window')) ? 'fm' : dockId;
  const dock = typeof document !== 'undefined' ? document.getElementById('os-dock') : null;
  let target = null;
  if (dock && normId) {
    const items = dock.querySelectorAll('.dock-item[data-window-id]');
    for (let i = 0; i < items.length; i++) {
      if (/** @type {HTMLElement} */ (items[i]).dataset.windowId === normId) {
        target = items[i];
        break;
      }
    }
  }
  const anchor = target || dock;
  const aRect = anchor?.getBoundingClientRect?.();
  if (!aRect || (aRect.width <= 0 && aRect.height <= 0)) return { dx: 0, dy: 140 };
  return {
    dx: Math.round(aRect.left + aRect.width / 2 - (winRect.left + winRect.width / 2)),
    dy: Math.round(aRect.top + aRect.height / 2 - (winRect.top + winRect.height / 2)),
  };
}

/**
 * Measures `el` before and after `applyFinalBounds()`, then plays a compositor-only FLIP transform.
 * @param {HTMLElement | null | undefined} el
 * @param {() => void} applyFinalBounds
 * @param {{ duration?: number, easing?: string }} [opts]
 * @returns {Animation | null}
 */
export function animateWindowRectFLIP(el, applyFinalBounds, opts = {}) {
  if (!el) {
    applyFinalBounds?.();
    return null;
  }
  cancelWindowAnimation(el);
  el.style.removeProperty('transition');
  const mode = windowMotionMode();
  if (mode === 'none') {
    applyFinalBounds?.();
    return null;
  }

  const oldRect = el.getBoundingClientRect();
  el.classList.add('window-animating');
  applyFinalBounds?.();
  const newRect = el.getBoundingClientRect();

  if (oldRect.width <= 0 || oldRect.height <= 0 || newRect.width <= 0 || newRect.height <= 0) {
    el.classList.remove('window-animating');
    return null;
  }

  const sx = oldRect.width / newRect.width;
  const sy = oldRect.height / newRect.height;
  const finalTf = baseTransformOf(el);
  const dx = finalTf
    ? oldRect.left + oldRect.width / 2 - (newRect.left + newRect.width / 2)
    : oldRect.left - newRect.left;
  const dy = finalTf
    ? oldRect.top + oldRect.height / 2 - (newRect.top + newRect.height / 2)
    : oldRect.top - newRect.top;

  if (Math.abs(dx) < 0.5 && Math.abs(dy) < 0.5 && Math.abs(sx - 1) < 0.005 && Math.abs(sy - 1) < 0.005) {
    el.classList.remove('window-animating');
    return null;
  }

  const prevOrigin = el.style.transformOrigin;
  el.style.transformOrigin = finalTf ? 'center center' : 'top left';
  const rDx = Math.round(dx * 10) / 10;
  const rDy = Math.round(dy * 10) / 10;
  const rSx = Math.round(sx * 10000) / 10000;
  const rSy = Math.round(sy * 10000) / 10000;
  // When finalTf is present (e.g. translate(-50%, -50%) scale(S)), place scale(sx, sy) to the RIGHT
  // of finalTf around center origin so finalTf's translation is never distorted by (sx, sy).
  const fromTf = finalTf
    ? `translate3d(${rDx}px, ${rDy}px, 0) ${finalTf} scale(${rSx}, ${rSy})`
    : `translate3d(${rDx}px, ${rDy}px, 0) scale(${rSx}, ${rSy})`;
  const toTf = finalTf || 'none';
  const duration = opts.duration ?? (mode === 'eco' ? 110 : 210);
  const easing = opts.easing ?? EASE_OUT;

  return runAnim(
    el,
    [{ transform: fromTf }, { transform: toTf }],
    { duration, easing },
    {
      extraCleanup: () => {
        if (prevOrigin) el.style.transformOrigin = prevOrigin;
        else el.style.removeProperty('transform-origin');
        el.style.removeProperty('transition');
      },
    }
  );
}

/** @param {HTMLElement | null | undefined} el */
export function animateWindowOpen(el) {
  if (!el) return null;
  cancelWindowAnimation(el);
  const mode = windowMotionMode();
  if (mode === 'none') return null;
  const base = baseTransformOf(el);
  const fromTf = `${base ? `${base} ` : ''}translate3d(0, 10px, 0) scale(0.96)`;
  return runAnim(
    el,
    [
      { opacity: 0, transform: fromTf },
      { opacity: 1, transform: base || 'none' },
    ],
    { duration: mode === 'eco' ? 100 : 180, easing: EASE_OUT }
  );
}

/**
 * @param {HTMLElement | null | undefined} el
 * @param {() => void} [onDone]
 */
export function animateWindowClose(el, onDone) {
  if (!el) {
    onDone?.();
    return null;
  }
  cancelWindowAnimation(el);
  const mode = windowMotionMode();
  if (mode === 'none') {
    onDone?.();
    return null;
  }
  const base = baseTransformOf(el);
  const toTf = `${base ? `${base} ` : ''}translate3d(0, 8px, 0) scale(0.95)`;
  return runAnim(
    el,
    [
      { opacity: 1, transform: base || 'none' },
      { opacity: 0, transform: toTf },
    ],
    { duration: mode === 'eco' ? 80 : 130, easing: EASE_IN },
    { onDone, closing: true }
  );
}

/**
 * @param {HTMLElement | null | undefined} el
 * @param {string} [dockId]
 * @param {() => void} [onDone]
 */
export function animateWindowMinimize(el, dockId, onDone) {
  if (!el) {
    onDone?.();
    return null;
  }
  cancelWindowAnimation(el);
  const mode = windowMotionMode();
  if (mode === 'none') {
    onDone?.();
    return null;
  }
  const { dx, dy } = dockTargetDelta(el, dockId);
  const base = baseTransformOf(el);
  const toTf = `translate3d(${dx}px, ${dy}px, 0) scale(0.18)${base ? ` ${base}` : ''}`;
  return runAnim(
    el,
    [
      { opacity: 1, transform: base || 'none' },
      { opacity: 0, transform: toTf },
    ],
    { duration: mode === 'eco' ? 100 : 180, easing: EASE_MIN },
    { onDone, minimizing: true }
  );
}

/**
 * @param {HTMLElement | null | undefined} el
 * @param {string} [dockId]
 */
export function animateWindowRestore(el, dockId) {
  if (!el) return null;
  cancelWindowAnimation(el);
  const mode = windowMotionMode();
  if (mode === 'none') return null;
  const { dx, dy } = dockTargetDelta(el, dockId);
  const base = baseTransformOf(el);
  const fromTf = `translate3d(${dx}px, ${dy}px, 0) scale(0.18)${base ? ` ${base}` : ''}`;
  return runAnim(
    el,
    [
      { opacity: 0, transform: fromTf },
      { opacity: 1, transform: base || 'none' },
    ],
    { duration: mode === 'eco' ? 110 : 200, easing: EASE_OUT }
  );
}
