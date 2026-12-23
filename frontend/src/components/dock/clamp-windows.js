// 4-edge multi-display window clamping and snapped-window re-projection.

import { isCompact } from '../../device.js';
import { KibotoEventBus } from '../../event-bus.js';
import { NAVBAR_OFFSET, getSnapGeometry, getWorkspaceInsets } from '../dock.js';

export const CLAMP_WINDOW_SELECTOR = '.os-window, #management-window, .smart-modal-window';

const OVERLAY_ANCESTOR =
  '.smart-modal-backdrop, .modal-overlay, #management-modal-overlay, #console-modal-overlay, #container-inspector-overlay, #stack-inspector-overlay, #app-deploy-modal-overlay';

function isHiddenWindow(win) {
  if (!win || !win.isConnected) return true;
  if (win.id === 'global-toast-container' || win.id === 'notif-center-panel') return true;
  if (win.classList.contains('window-minimized')) return true;
  if (typeof getComputedStyle === 'function' && getComputedStyle(win).display === 'none') return true;
  const overlay = win.closest?.(OVERLAY_ANCESTOR);
  if (overlay && overlay !== win) {
    if (overlay.classList.contains('window-minimized')) return true;
    if (typeof getComputedStyle === 'function' && getComputedStyle(overlay).display === 'none') return true;
  }
  return false;
}

function parsePx(val) {
  if (typeof val !== 'string' || !val.endsWith('px')) return NaN;
  const n = parseFloat(val);
  return Number.isFinite(n) ? Math.round(n) : NaN;
}

/**
 * Clamps every visible desktop window (.os-window, #management-window, .smart-modal-window)
 * inside all 4 workspace edges and re-projects all [data-snapped] windows without mutating saved preferredRect.
 */
export function clampAllWindowsIntoView(options = {}) {
  if (typeof document === 'undefined' || isCompact()) return;
  const grab = Number.isFinite(options.grab) ? options.grab : 96;
  const {
    winW,
    winH,
    left: insetLeft,
    top: insetTop,
    right: insetRight,
    bottom: insetBottom,
    availW,
    availH,
  } = getWorkspaceInsets();
  const bar = document.querySelector('.suite-navbar, #suite-navbar');
  const barBottom = bar ? Math.round(bar.getBoundingClientRect().bottom) : 0;
  const navbarH = Math.max(insetTop, barBottom > 0 ? barBottom : NAVBAR_OFFSET);

  // Phase 1: Read all window geometries before mutating any inline styles (zero layout thrashing).
  /** @type {Array<{ win: HTMLElement, snapped?: any, nextW?: number, nextH?: number, nextLeft?: number, nextTop?: number }>} */
  const writes = [];

  document.querySelectorAll(CLAMP_WINDOW_SELECTOR).forEach((node) => {
    const win = /** @type {HTMLElement} */ (node);
    if (isHiddenWindow(win)) return;

    // Re-project snapped/maximized windows against live viewport & dock insets (non-destructive)
    const snapZone = win.dataset.snapped;
    if (snapZone) {
      const geom = getSnapGeometry(snapZone);
      if (geom) writes.push({ win, snapped: geom });
      return;
    }

    // Exempt scaled fixed-aspect bezel when maximized
    if (win.id === 'console-window' && win.dataset.maximized === 'true') return;

    const r = win.getBoundingClientRect();
    const stW = parsePx(win.style.width);
    const stH = parsePx(win.style.height);
    let w = r.width > 0 ? Math.round(r.width) : Number.isFinite(stW) ? stW : win.offsetWidth || 0;
    let h = r.height > 0 ? Math.round(r.height) : Number.isFinite(stH) ? stH : win.offsetHeight || 0;
    if (w <= 0 || h <= 0) return;

    let nextW;
    let nextH;
    // Shrink oversized floating dimensions in projected style only (never mutating preferredRect / storage)
    if (win.id !== 'console-window') {
      if (w > availW) {
        w = Math.max(240, Math.round(availW));
        nextW = w;
      }
      if (h > availH) {
        h = Math.max(200, Math.round(availH));
        nextH = h;
      }
    }

    const stL = parsePx(win.style.left);
    const stT = parsePx(win.style.top);
    const curLeft = Number.isFinite(stL) ? stL : Math.round(r.left);
    const curTop = Number.isFinite(stT) ? stT : Math.round(r.top);

    const minLeft = Math.round(insetLeft - w + grab);
    const maxLeft = Math.max(minLeft, Math.round(winW - insetRight - grab));
    let nextLeft = curLeft;
    if (nextLeft < minLeft) {
      nextLeft = minLeft;
    } else if (nextLeft > maxLeft) {
      nextLeft = Math.min(maxLeft, Math.max(insetLeft, Math.round(winW - insetRight - w)));
    }

    const minTop = navbarH;
    const maxTop = Math.max(minTop, Math.round(winH - insetBottom - grab));
    let nextTop = curTop;
    if (nextTop < minTop) nextTop = minTop;
    else if (nextTop > maxTop) nextTop = maxTop;

    const posChanged = nextLeft !== curLeft || nextTop !== curTop;
    if (nextW !== undefined || nextH !== undefined || posChanged) {
      writes.push({
        win,
        nextW,
        nextH,
        nextLeft: posChanged ? nextLeft : undefined,
        nextTop: posChanged ? nextTop : undefined,
      });
    }
  });

  // Phase 2: Apply all clamped / snapped styles in a single pure write pass.
  for (let i = 0; i < writes.length; i++) {
    const item = writes[i];
    const { win } = item;
    if (item.snapped) {
      const geom = item.snapped;
      win.style.position = 'fixed';
      win.style.transform = 'none';
      win.style.left = `${geom.left}px`;
      win.style.top = `${geom.top}px`;
      win.style.width = `${geom.width}px`;
      win.style.height = `${geom.height}px`;
      continue;
    }
    if (item.nextW !== undefined) win.style.width = `${item.nextW}px`;
    if (item.nextH !== undefined) win.style.height = `${item.nextH}px`;
    if (item.nextLeft !== undefined && item.nextTop !== undefined) {
      win.style.transform = 'none';
      win.style.left = `${item.nextLeft}px`;
      win.style.top = `${item.nextTop}px`;
    }
  }
}

let _clampingBound = false;
export function initWindowClamping() {
  if (_clampingBound || typeof window === 'undefined') return;
  _clampingBound = true;
  let resizeRaf = 0;
  let resizePending = false;
  const onResize = () => {
    if (resizeRaf) {
      resizePending = true;
      return;
    }
    clampAllWindowsIntoView();
    if (typeof requestAnimationFrame === 'function') {
      resizeRaf = requestAnimationFrame(() => {
        resizeRaf = 0;
        if (resizePending) {
          resizePending = false;
          clampAllWindowsIntoView();
        }
      });
    }
  };
  window.addEventListener('resize', onResize);
  KibotoEventBus.on?.('dock:geometry-changed', () => clampAllWindowsIntoView());
}
