/**
 * Phone-only iOS left-edge swipe-back gesture (Wave 4).
 * Loaded lazily by phone-shell.js when phone mode is enabled so desktop first load pays 0 B.
 */
export const EDGE_SWIPE_ZONE_PX = 20;
export const EDGE_SWIPE_MIN_DX = 60;

const NON_TEXT_INPUTS = new Set(['button', 'submit', 'reset', 'checkbox', 'radio', 'range', 'color', 'file', 'hidden']);

/** @param {Element | null | undefined} el */
export function isEdgeSwipeBlockedElement(el) {
  if (!el || el.nodeType !== 1) return false;
  const h = /** @type {HTMLElement} */ (el);
  if (
    h.tagName === 'CANVAS' ||
    h.tagName === 'TEXTAREA' ||
    h.tagName === 'SELECT' ||
    h.getAttribute('role') === 'slider'
  )
    return true;
  if (h.classList?.contains('xterm-helper-textarea')) return true;
  if (h.tagName === 'INPUT') {
    const type = (h.getAttribute('type') || 'text').toLowerCase();
    return !NON_TEXT_INPUTS.has(type);
  }
  if (h.hasAttribute('contenteditable') && (h.getAttribute('contenteditable') || '').toLowerCase() !== 'false') {
    return true;
  }
  return Boolean(h.isContentEditable);
}

/** @param {Element | null | undefined} target */
export function insideHorizontalScroller(target) {
  for (
    let el = /** @type {HTMLElement | null} */ (target);
    el && el !== document.body && el.nodeType === 1;
    el = el.parentElement
  ) {
    if (el.scrollWidth > el.clientWidth + 1) {
      const ox = window.getComputedStyle?.(el)?.overflowX || '';
      if (ox === 'auto' || ox === 'scroll' || el.hasAttribute('data-more')) return true;
    }
  }
  return false;
}

/**
 * Installs iOS left-edge swipe-back on document. Returns an unsubscribe function.
 * @param {{ canBack: () => boolean, onBack: () => void }} handlers
 * @returns {() => void}
 */
export function installEdgeSwipeBack({ canBack, onBack }) {
  const ctrl = new AbortController();
  const { signal } = ctrl;
  /** @type {{ id: number | undefined, x: number, y: number } | null} */
  let track = null;

  document.addEventListener(
    'pointerdown',
    (e) => {
      track = null;
      if (e.isPrimary === false) return;
      if (!document.body.classList.contains('phone-shell')) return;
      if (e.button !== undefined && e.button !== 0) return;
      if (e.clientX > EDGE_SWIPE_ZONE_PX) return;
      if (!canBack()) return;
      const tEl = /** @type {Element | null} */ (e.target);
      if (isEdgeSwipeBlockedElement(document.activeElement)) return;
      if (
        tEl &&
        (isEdgeSwipeBlockedElement(tEl) ||
          tEl.closest(
            'input, textarea, select, canvas, .xterm, [role="slider"], [contenteditable]:not([contenteditable="false"])'
          ))
      ) {
        return;
      }
      if (insideHorizontalScroller(tEl)) return;
      track = { id: e.pointerId, x: e.clientX, y: e.clientY };
    },
    { passive: true, signal }
  );

  document.addEventListener(
    'pointermove',
    (e) => {
      if (!track || (track.id !== undefined && e.pointerId !== track.id)) return;
      const dx = e.clientX - track.x;
      const dy = e.clientY - track.y;
      if (Math.abs(dy) > 20 && Math.abs(dx) <= 2 * Math.abs(dy)) track = null;
    },
    { passive: true, signal }
  );

  document.addEventListener(
    'pointerup',
    (e) => {
      if (!track || (track.id !== undefined && e.pointerId !== track.id)) return;
      const dx = e.clientX - track.x;
      const dy = e.clientY - track.y;
      track = null;
      if (dx > EDGE_SWIPE_MIN_DX && Math.abs(dx) > 2 * Math.abs(dy)) {
        onBack();
      }
    },
    { passive: true, signal }
  );

  document.addEventListener(
    'pointercancel',
    () => {
      track = null;
    },
    { passive: true, signal }
  );

  return () => {
    track = null;
    ctrl.abort();
  };
}
