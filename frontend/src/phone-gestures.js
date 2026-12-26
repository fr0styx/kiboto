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

const SWIPE_LAYER_SELECTOR =
  '#hw-drawer.open, dialog[open], .smart-modal-backdrop.open, .os-window.open:not(.window-minimized), .file-manager-window.open:not(.window-minimized), #management-window.open, #notif-center-panel.open, #containers-manager-window.open, #phone-alerts-page.open';
const SWIPE_SPRING_EASE = 'transform 200ms cubic-bezier(0.2, 0.9, 0.3, 1)';
const SWIPE_SETTLE_FALLBACK_MS = 260;

function reducedMotion() {
  return Boolean(typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches);
}

function isLayerClosed(/** @type {HTMLElement} */ el) {
  if (!el.isConnected || el.hidden || el.style.display === 'none') return true;
  if (el.classList.contains('window-minimized') || el.classList.contains('window-closing')) return true;
  const st = window.getComputedStyle?.(el);
  if (st && (st.display === 'none' || st.visibility === 'hidden')) return true;
  if (el.tagName === 'DIALOG') return !el.hasAttribute('open');
  return !el.classList.contains('open');
}

/** Finds the top swipeable phone layer for interactive edge-swipe visual feedback. */
function resolveSwipeTarget(/** @type {Element | null} */ eventTarget) {
  // Never drag an underlying window while the bottom sheet is open (mobile-sheet.js owns the sheet)
  if (document.querySelector('#mobile-bottom-sheet.open')) return null;
  const closest = /** @type {HTMLElement | null} */ (eventTarget?.closest?.(SWIPE_LAYER_SELECTOR) || null);
  if (closest) return closest;
  let best = /** @type {HTMLElement | null} */ (null);
  let bestZ = -1;
  document.querySelectorAll(SWIPE_LAYER_SELECTOR).forEach((node) => {
    const el = /** @type {HTMLElement} */ (node);
    const st = window.getComputedStyle?.(el);
    if (st && (st.display === 'none' || st.visibility === 'hidden')) return;
    const z = parseInt(st?.zIndex || '0', 10) || 0;
    if (z >= bestZ) {
      bestZ = z;
      best = el;
    }
  });
  return best;
}

/**
 * Installs iOS left-edge swipe-back on document with 60fps interactive translate3d drag feedback.
 * Returns an unsubscribe function.
 * @param {{ canBack: () => boolean, onBack: () => void, getTarget?: () => HTMLElement | null }} handlers
 * @returns {() => void}
 */
export function installEdgeSwipeBack({ canBack, onBack, getTarget }) {
  const ctrl = new AbortController();
  const { signal } = ctrl;
  /** @type {{ id: number | undefined, x: number, y: number, target: HTMLElement | null, visualActive: boolean, pendingDx: number } | null} */
  let track = null;
  let dragRaf = 0;
  /** @type {(() => void) | null} */
  let activeSettleCleanup = null;

  const cancelDragRaf = () => {
    if (dragRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(dragRaf);
    dragRaf = 0;
  };

  const clearInlineStyles = (/** @type {HTMLElement | null} */ el) => {
    if (!el) return;
    el.style.transition = '';
    el.style.transform = '';
    el.style.willChange = '';
    el.removeAttribute('data-kb-edge-swiping');
  };

  const settleTarget = (/** @type {HTMLElement | null} */ el, /** @type {'spring' | 'immediate'} */ mode) => {
    activeSettleCleanup?.();
    activeSettleCleanup = null;
    if (!el) return;
    if (mode === 'immediate' || reducedMotion()) {
      clearInlineStyles(el);
      return;
    }
    let done = false;
    /** @type {ReturnType<typeof setTimeout> | null} */
    let fallbackTimer = null;
    const finish = () => {
      if (done) return;
      done = true;
      if (fallbackTimer) {
        clearTimeout(fallbackTimer);
        fallbackTimer = null;
      }
      el.removeEventListener('transitionend', onEnd);
      clearInlineStyles(el);
      if (activeSettleCleanup === finish) activeSettleCleanup = null;
    };
    const onEnd = (/** @type {TransitionEvent} */ ev) => {
      if (ev.target === el && (!ev.propertyName || ev.propertyName === 'transform')) finish();
    };
    activeSettleCleanup = finish;
    el.addEventListener('transitionend', onEnd);
    fallbackTimer = setTimeout(finish, SWIPE_SETTLE_FALLBACK_MS);
    el.style.transition = SWIPE_SPRING_EASE;
    el.style.transform = 'translate3d(0px, 0, 0)';
  };

  const applyDragFrame = () => {
    dragRaf = 0;
    if (!track || !track.target || reducedMotion()) return;
    const dx = Math.max(0, Math.round(track.pendingDx));
    if (!track.visualActive) {
      track.visualActive = true;
      track.target.setAttribute('data-kb-edge-swiping', '');
      track.target.style.willChange = 'transform';
      track.target.style.transition = 'none';
    }
    track.target.style.transform = `translate3d(${dx}px, 0, 0)`;
  };

  const abortTrack = (/** @type {'spring' | 'immediate'} */ mode = 'spring') => {
    cancelDragRaf();
    const cur = track;
    track = null;
    if (cur?.visualActive && cur.target) settleTarget(cur.target, mode);
  };

  document.addEventListener(
    'pointerdown',
    (e) => {
      abortTrack('immediate');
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
      const target = typeof getTarget === 'function' ? getTarget() : resolveSwipeTarget(tEl);
      track = { id: e.pointerId, x: e.clientX, y: e.clientY, target, visualActive: false, pendingDx: 0 };
    },
    { passive: true, signal }
  );

  document.addEventListener(
    'pointermove',
    (e) => {
      if (!track || (track.id !== undefined && e.pointerId !== track.id)) return;
      const dx = e.clientX - track.x;
      const dy = e.clientY - track.y;
      if (Math.abs(dy) > 20 && Math.abs(dx) <= 2 * Math.abs(dy)) {
        abortTrack('spring');
        return;
      }
      if (!track.target || reducedMotion()) return;
      if (dx > 6 && (track.visualActive || Math.abs(dx) > Math.abs(dy))) {
        track.pendingDx = dx;
        if (!dragRaf) {
          if (typeof requestAnimationFrame === 'function') dragRaf = requestAnimationFrame(applyDragFrame);
          else applyDragFrame();
        }
      } else if (track.visualActive && dx <= 0) {
        track.pendingDx = 0;
        if (!dragRaf) {
          if (typeof requestAnimationFrame === 'function') dragRaf = requestAnimationFrame(applyDragFrame);
          else applyDragFrame();
        }
      }
    },
    { passive: true, signal }
  );

  document.addEventListener(
    'pointerup',
    (e) => {
      if (!track || (track.id !== undefined && e.pointerId !== track.id)) return;
      cancelDragRaf();
      const cur = track;
      const dx = e.clientX - cur.x;
      const dy = e.clientY - cur.y;
      track = null;
      if (dx > EDGE_SWIPE_MIN_DX && Math.abs(dx) > 2 * Math.abs(dy)) {
        onBack();
        if (cur.visualActive && cur.target) {
          if (isLayerClosed(cur.target)) clearInlineStyles(cur.target);
          else settleTarget(cur.target, 'spring');
        }
      } else if (cur.visualActive && cur.target) {
        settleTarget(cur.target, 'spring');
      }
    },
    { passive: true, signal }
  );

  document.addEventListener(
    'pointercancel',
    () => {
      abortTrack('spring');
    },
    { passive: true, signal }
  );

  window.addEventListener(
    'blur',
    () => {
      abortTrack('immediate');
    },
    { passive: true, signal }
  );

  return () => {
    abortTrack('immediate');
    activeSettleCleanup?.();
    activeSettleCleanup = null;
    ctrl.abort();
  };
}
