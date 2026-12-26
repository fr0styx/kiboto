import { state } from './state.js';
import { t } from './i18n.js';
import { prefersReducedMotion } from './motion.js';

export const SHEET_VELOCITY_THRESHOLD = 0.5;
export const SHEET_DISMISS_RATIO = 0.3;
const INTERACTIVE =
  'input,textarea,select,option,button,a,label,summary,[role="slider"],[role="button"],[contenteditable]';

const evY = (e) =>
  typeof e.clientY === 'number' ? e.clientY : (e.touches?.[0] || e.changedTouches?.[0])?.clientY || 0;
const evT = (e) => (typeof e.timeStamp === 'number' && e.timeStamp > 0 ? e.timeStamp : Date.now());

function mk(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

/**
 * Velocity-aware swipe-to-dismiss with upward rubber-band resistance & live backdrop fade.
 * @param {HTMLElement | null} sheetEl
 * @param {() => void} onDismiss
 * @param {{ handles?: (Element | null | undefined)[], backdrop?: HTMLElement | null, backdropHost?: HTMLElement | null, dismissRatio?: number, minDismissPx?: number, velocityThreshold?: number, rubberBandFactor?: number, maxOverDragPx?: number }} [opts]
 * @returns {() => void}
 */
export function attachSheetSwipe(sheetEl, onDismiss, opts = {}) {
  if (!sheetEl) return () => {};
  const {
    handles = null,
    backdrop = null,
    backdropHost = null,
    dismissRatio = SHEET_DISMISS_RATIO,
    minDismissPx = 70,
    velocityThreshold = SHEET_VELOCITY_THRESHOLD,
    rubberBandFactor = 0.25,
    maxOverDragPx = 48,
  } = opts;
  const list = Array.isArray(handles) ? /** @type {HTMLElement[]} */ (handles.filter(Boolean)) : [];
  const targets = list.length ? list : [sheetEl];
  const ctrl = new AbortController();
  const { signal } = ctrl;
  let drag = false,
    fromScrollBody = false,
    captured = false,
    pid = /** @type {number | undefined} */ (undefined),
    capTarget = /** @type {any} */ (null),
    y0 = 0,
    t0 = 0,
    ly = 0,
    lt = 0,
    dy = 0,
    vy = 0,
    sheetHeight = 0,
    moveRaf = 0,
    pendingRaw = 0;

  const setOp = (v) => {
    if (v) {
      sheetEl.style.setProperty('--kb-sheet-backdrop-opacity', v);
      backdropHost?.style.setProperty('--kb-sheet-backdrop-opacity', v);
    } else {
      sheetEl.style.removeProperty('--kb-sheet-backdrop-opacity');
      backdropHost?.style.removeProperty('--kb-sheet-backdrop-opacity');
    }
    if (backdrop) backdrop.style.opacity = v;
  };
  const cancelMoveRaf = () => {
    if (moveRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(moveRaf);
    moveRaf = 0;
  };
  const clear = () => {
    cancelMoveRaf();
    sheetEl.style.transition = '';
    sheetEl.style.transform = '';
    setOp('');
  };
  const applyMoveFrame = () => {
    moveRaf = 0;
    if (!drag) return;
    const raw = pendingRaw;
    if (raw !== 0 && sheetEl.style.transition !== 'none') sheetEl.style.transition = 'none';
    if (raw < 0) {
      sheetEl.style.transform = `translate3d(0, ${-Math.min(maxOverDragPx, Math.round(-raw * rubberBandFactor))}px, 0)`;
      setOp('');
      return;
    }
    sheetEl.style.transform = `translate3d(0, ${Math.round(raw)}px, 0)`;
    setOp(Math.max(0, Math.min(1, 1 - raw / (sheetHeight > 0 ? sheetHeight : 280))).toFixed(3));
  };

  const onDown = (e) => {
    if (e.button !== undefined && e.button !== 0) return;
    const targetEl = e.target instanceof Element ? e.target : null;
    const curEl = e.currentTarget instanceof Element ? e.currentTarget : null;
    const isBodyTarget = Boolean(curEl?.matches?.('.sheet-content, .mp-overflow-list'));
    const checkInteractive = !list.length || curEl === sheetEl || isBodyTarget;
    let scrollableOrigin = isBodyTarget && Boolean(curEl && curEl.scrollHeight > curEl.clientHeight + 1);
    if (targetEl) {
      if (checkInteractive && targetEl.closest(INTERACTIVE)) return;
      for (let el = targetEl; el; el = el === sheetEl ? null : el.parentElement) {
        if (el.scrollHeight > el.clientHeight + 1) {
          if (el.scrollTop > 0) return;
          scrollableOrigin = true;
        }
      }
    }
    cancelMoveRaf();
    drag = true;
    fromScrollBody = scrollableOrigin;
    captured = false;
    pid = e.pointerId;
    capTarget = e.currentTarget;
    y0 = ly = evY(e);
    t0 = lt = evT(e);
    dy = vy = pendingRaw = 0;
    sheetHeight = sheetEl.getBoundingClientRect?.().height || 0;
  };

  const onMove = (e) => {
    if (!drag) return;
    const y = evY(e),
      now = evT(e),
      raw = y - y0,
      dt = now - lt;
    // Inside a scrollable body at scrollTop === 0, an upward drag scrolls the list instead of rubber-banding
    if (fromScrollBody && raw < 0) {
      drag = false;
      fromScrollBody = false;
      clear();
      return;
    }
    if (!captured && raw > 6 && pid !== undefined) {
      captured = true;
      try {
        capTarget?.setPointerCapture?.(pid);
      } catch {}
    }
    if (dt >= 4) {
      vy = (y - ly) / dt;
      ly = y;
      lt = now;
    } else if (now - t0 >= 8) {
      vy = raw / (now - t0);
    }
    dy = raw < 0 ? 0 : raw;
    pendingRaw = raw;
    if (!moveRaf) {
      if (typeof requestAnimationFrame === 'function') moveRaf = requestAnimationFrame(applyMoveFrame);
      else applyMoveFrame();
    }
  };

  const onEnd = (e) => {
    if (!drag) return;
    cancelMoveRaf();
    drag = false;
    fromScrollBody = false;
    const wasCaptured = captured;
    const prevTarget = capTarget;
    const prevPid = pid;
    captured = false;
    capTarget = null;
    if (wasCaptured && prevPid !== undefined && prevTarget) {
      try {
        prevTarget.releasePointerCapture?.(prevPid);
      } catch {}
    }
    const now = evT(e);
    if (now - lt > 100) vy = 0;
    else if (now - t0 >= 8 && dy > 0) vy = Math.max(vy, dy / (now - t0));
    const h = sheetHeight > 0 ? sheetHeight : sheetEl.getBoundingClientRect?.().height || 0;
    if (
      e.type !== 'pointercancel' &&
      e.type !== 'blur' &&
      (dy > (h > 0 ? h * dismissRatio : minDismissPx) || (dy >= 16 && vy > velocityThreshold))
    ) {
      sheetEl.style.transition = '';
      setOp('');
      onDismiss?.();
      sheetEl.style.transform = '';
      return;
    }
    clear();
  };

  for (const el of targets) {
    el.addEventListener('pointerdown', onDown, { signal });
    el.addEventListener('pointermove', onMove, { signal });
    el.addEventListener('pointerup', onEnd, { signal });
    el.addEventListener('pointercancel', onEnd, { signal });
    el.addEventListener('lostpointercapture', onEnd, { signal });
  }
  window.addEventListener('blur', onEnd, { signal });
  return () => {
    cancelMoveRaf();
    drag = false;
    ctrl.abort();
  };
}

/** @param {HTMLDialogElement | null} dlg @param {() => void} [onClosed] */
export function closeSheetDialog(dlg, onClosed) {
  if (!dlg) return;
  const finish = () => {
    dlg.removeAttribute('data-closing');
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    else dlg.removeAttribute('open');
    onClosed?.();
  };
  if (prefersReducedMotion() || !dlg.open) return finish();
  dlg.setAttribute('data-closing', '');
  const anims = typeof dlg.getAnimations === 'function' ? dlg.getAnimations({ subtree: true }) : [];
  if (!anims.length) return finish();
  Promise.race([Promise.allSettled(anims.map((a) => a.finished)), new Promise((r) => setTimeout(r, 260))]).then(() => {
    if (dlg.hasAttribute('data-closing')) finish();
  });
}

/**
 * Mobile action bottom sheet (#mobile-bottom-sheet) powered by unified attachSheetSwipe.
 * @param {{ title?: string, subtitle?: string, items?: Array<any>, onCancel?: (() => void) | null, onReplace?: (() => void) | null }} opts
 */
export function showBottomSheet({ title, subtitle, items = [], onCancel = null, onReplace = null }) {
  if (
    state.isLcdDirect ||
    (typeof window !== 'undefined' && window.location.search.includes('mode=lcd')) ||
    document.body?.classList.contains('lcd-direct') ||
    !document.body
  )
    return;

  let backdrop = document.getElementById('mobile-sheet-backdrop');
  if (!backdrop) {
    backdrop = mk('div', 'mobile-sheet-backdrop');
    backdrop.id = 'mobile-sheet-backdrop';
    document.body.appendChild(backdrop);
  }
  let sheet = document.getElementById('mobile-bottom-sheet');
  if (!sheet) {
    sheet = mk('div', 'mobile-bottom-sheet');
    sheet.id = 'mobile-bottom-sheet';
    sheet.setAttribute('role', 'dialog');
    sheet.setAttribute('aria-modal', 'true');
    sheet.setAttribute('aria-labelledby', 'mobile-sheet-title');
    document.body.appendChild(sheet);
  }

  const handleBar = mk('div', 'sheet-handle-bar');
  handleBar.appendChild(mk('div', 'sheet-drag-handle'));
  const headerBar = mk('div', 'sheet-header');
  const titleEl = mk('div', 'sheet-title', title || 'Actions');
  titleEl.id = 'mobile-sheet-title';
  headerBar.appendChild(titleEl);
  if (subtitle) headerBar.appendChild(mk('div', 'sheet-subtitle', subtitle));

  const content = mk('div', 'sheet-content');
  const footer = mk('div', 'sheet-footer');
  const cancelBtn = /** @type {HTMLButtonElement} */ (mk('button', 'sheet-cancel-btn', t('common.cancel', 'Cancel')));
  cancelBtn.type = 'button';
  cancelBtn.id = 'sheet-cancel-btn';
  footer.appendChild(cancelBtn);

  sheet.replaceChildren(handleBar, headerBar, content, footer);

  const s = /** @type {any} */ (sheet);
  if (typeof s._onReplace === 'function') {
    const prevReplace = s._onReplace;
    s._onReplace = null;
    prevReplace();
  }
  s._onReplace = typeof onReplace === 'function' ? onReplace : null;
  const stopRaf = () => {
    if (typeof cancelAnimationFrame === 'function') {
      if (s._raf1) cancelAnimationFrame(s._raf1);
      if (s._raf2) cancelAnimationFrame(s._raf2);
    }
    s._raf1 = s._raf2 = 0;
  };
  clearTimeout(s._hide);
  s._hide = 0;
  if (s._onHideEnd) {
    sheet.removeEventListener('transitionend', s._onHideEnd);
    s._onHideEnd = null;
  }
  stopRaf();
  sheet.removeAttribute('data-closing');
  backdrop.style.display = 'block';
  backdrop.style.opacity = '';
  sheet.style.display = 'flex';
  sheet.style.transform = '';
  sheet.style.transition = '';

  const prevFocus = /** @type {HTMLElement | null} */ (document.activeElement);
  let closed = false;
  const reveal = () => {
    if (closed) return;
    backdrop.classList.add('open');
    sheet.classList.add('open');
    /** @type {HTMLElement | null} */ (sheet.querySelector('button'))?.focus({ preventScroll: true });
  };
  if (prefersReducedMotion()) reveal();
  else {
    s._raf1 = requestAnimationFrame(() => {
      s._raf1 = 0;
      s._raf2 = requestAnimationFrame(() => {
        s._raf2 = 0;
        reveal();
      });
    });
  }

  if (s._onKeyDown) {
    document.removeEventListener('keydown', s._onKeyDown);
    s._onKeyDown = null;
  }

  const cleanup = () => {
    if (closed) return;
    closed = true;
    s._onReplace = null;
    clearTimeout(s._hide);
    s._hide = 0;
    stopRaf();
    s._detachSwipe?.();
    s._detachSwipe = null;
    sheet.setAttribute('data-closing', '');
    backdrop.classList.remove('open');
    backdrop.style.opacity = '';
    sheet.classList.remove('open');
    sheet.style.transform = '';
    sheet.style.transition = '';
    const hide = () => {
      if (s._hide) {
        clearTimeout(s._hide);
        s._hide = 0;
      }
      if (s._onHideEnd) {
        sheet.removeEventListener('transitionend', s._onHideEnd);
        s._onHideEnd = null;
      }
      sheet.removeAttribute('data-closing');
      backdrop.style.display = 'none';
      sheet.style.display = 'none';
    };
    if (prefersReducedMotion()) hide();
    else {
      const onHideEnd = (/** @type {TransitionEvent} */ ev) => {
        if (
          ev.target === sheet &&
          (!ev.propertyName || ev.propertyName === 'transform' || ev.propertyName === 'opacity')
        ) {
          hide();
        }
      };
      s._onHideEnd = onHideEnd;
      sheet.addEventListener('transitionend', onHideEnd);
      s._hide = setTimeout(hide, 200);
    }
    document.removeEventListener('keydown', onKeyDown);
    s._onKeyDown = null;
    if (prevFocus && typeof prevFocus.focus === 'function' && document.contains(prevFocus)) prevFocus.focus();
  };

  const onCancelClick = () => {
    if (closed) return;
    cleanup();
    onCancel?.();
  };

  const onKeyDown = (e) => {
    if (e.key === 'Escape') return onCancelClick();
    if (e.key !== 'Tab') return;
    const focusables = [...sheet.querySelectorAll('button:not([disabled]),[tabindex]:not([tabindex="-1"])')];
    if (!focusables.length) return;
    const first = /** @type {HTMLElement} */ (focusables[0]);
    const last = /** @type {HTMLElement} */ (focusables[focusables.length - 1]);
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };
  s._onKeyDown = onKeyDown;

  const SVG_NS = 'http://www.w3.org/2000/svg';
  items.forEach((item, idx) => {
    const btn = /** @type {HTMLButtonElement} */ (
      mk('button', `sheet-action-item${item.destructive ? ' destructive' : ''}`)
    );
    btn.type = 'button';
    btn.dataset.index = String(idx);
    if (item.id) btn.dataset.sheetItem = String(item.id);
    const iconWrap = mk('span', 'sheet-action-icon');
    iconWrap.setAttribute('aria-hidden', 'true');
    if (item.iconHref) {
      const svg = document.createElementNS(SVG_NS, 'svg');
      svg.setAttribute('class', 'ic');
      svg.setAttribute('aria-hidden', 'true');
      const use = document.createElementNS(SVG_NS, 'use');
      use.setAttribute('href', item.iconHref);
      svg.appendChild(use);
      iconWrap.appendChild(svg);
    } else {
      iconWrap.textContent = item.icon || '•';
    }
    const labelEl = mk('span', 'sheet-action-label', item.label || '');
    if (item.i18nKey) labelEl.dataset.i18n = item.i18nKey;
    const middle = item.subtitle
      ? (() => {
          const textWrap = mk('span', 'sheet-action-text');
          textWrap.append(labelEl, mk('span', 'sheet-action-sub', item.subtitle));
          return textWrap;
        })()
      : labelEl;
    btn.append(iconWrap, middle, mk('span', 'sheet-action-arrow', '›'));
    btn.onclick = () => {
      cleanup();
      item.onClick?.();
    };
    content.appendChild(btn);
  });

  s._detachSwipe?.();
  s._detachSwipe = attachSheetSwipe(sheet, onCancelClick, { handles: [handleBar, headerBar, content], backdrop });
  backdrop.onclick = onCancelClick;
  cancelBtn.onclick = onCancelClick;
  document.addEventListener('keydown', onKeyDown);
}

export const openMobileSheet = showBottomSheet;
