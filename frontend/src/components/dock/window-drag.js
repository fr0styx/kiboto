// Window stacking, dragging and resizing.
// Part of dock.js, split out by ARC-5.

import { DockManager } from './dock-manager.js';
import {
  applyWindowSnap,
  evaluateSnapZone,
  getSnapGeometry,
  getWorkspaceInsets,
  readPreferredRect,
  resolveCanonicalWindowId,
  restoreSnapMaxBounds,
  toggleWindowMaximize,
} from './snap.js';
import { applySavedBounds, saveOpenWindowsState, saveWindowBounds } from './window-state.js';
import { COMPACT_MAX, isCompact } from '../../device.js';
import { KibotoEventBus } from '../../event-bus.js';
import { prefersReducedMotion } from '../../motion.js';

/**
 * Kiboto Dock & Window Manager
 * Handles floating modal registration, minimize/restore, dragging, and z-index depth stacking.
 */

export let activeWindowZIndex = 1000;

export const OVERLAY_SELECTOR =
  '#console-modal-overlay, #management-modal-overlay, #container-inspector-overlay, #smart-modal-overlay, #stack-inspector-overlay, #stack-picker-overlay, #app-deploy-modal-overlay, #modal-new-cloud-remote, #vm-console-overlay, .smart-modal-backdrop';

export const INNER_WIN_SELECTOR =
  '#console-window, #management-window, .chassis-front-panel, .mgmt-app-window, .container-inspector-window, #container-inspector-window, .smart-modal-window, #smart-modal-window, #stack-inspector-window, #stack-picker-window, #app-deploy-modal-window, #cloud-remote-window, .cloud-remote-window, .vm-modal-window';

const DESKTOP_APP_OVERLAY_SELECTOR = `${OVERLAY_SELECTOR.replace(', .smart-modal-backdrop', '')}, #file-manager-window, #container-inspector-window, #stack-inspector-window, #stack-picker-window, #app-deploy-modal-window, #modal-vm-edit, #modal-vm-create, #modal-vm-snapshots`;

function isNotificationPanel(el) {
  if (!el) return false;
  return el.id === 'notif-center-panel' || Boolean(el.closest?.('#notif-center-panel'));
}

/** Advances the desktop z-index counter to stay strictly above all deterministically restored windows. */
export function syncActiveWindowZIndex(topZ) {
  const n = Number(topZ);
  if (!Number.isFinite(n)) return activeWindowZIndex;
  if (n > activeWindowZIndex) activeWindowZIndex = Math.trunc(n);
  return activeWindowZIndex;
}

/**
 * Stamps deterministic z-index onto BOTH winEl and any parent .smart-modal-backdrop / overlay wrapper
 * (and inner window child when passed an overlay). Strictly excludes #notif-center-panel (z-index: 9999).
 */
export function applyDeterministicZIndex(winEl, z) {
  if (!winEl || isNotificationPanel(winEl)) return false;
  const num = Number(z);
  if (!Number.isFinite(num)) return false;
  const zStr = String(Math.trunc(num));
  winEl.style.zIndex = zStr;

  const parentOverlay = winEl.closest?.(OVERLAY_SELECTOR);
  if (parentOverlay && parentOverlay !== winEl) {
    parentOverlay.style.zIndex = zStr;
  }
  const childWin = winEl.querySelector?.(INNER_WIN_SELECTOR);
  if (childWin && childWin !== winEl) {
    childWin.style.zIndex = zStr;
  }
  syncActiveWindowZIndex(num);
  return true;
}

let _interactCount = 0;
let _dragCount = 0;
let _resizeCount = 0;
// Pointer gestures commit explicitly. The native corner relies on ResizeObserver.
const pointerResizes = new WeakSet();
const POST_RESIZE_CLICK_EVENTS = new Set(['pointerup', 'lostpointercapture', 'pointercancel']);
let _disarmPostResizeClick = null;
let _focusSaveQueued = false;

// When an edge resize ends on capture loss or outside the frame, browsers can fire
// a trailing click on the shared modal backdrop; swallow that one pointer click.
function suppressPostResizeClick() {
  _disarmPostResizeClick?.();
  let timer = 0;
  const disarm = () => {
    if (_disarmPostResizeClick === disarm) _disarmPostResizeClick = null;
    clearTimeout(timer);
    window.removeEventListener('click', onClick, true);
    window.removeEventListener('pointerdown', disarm, true);
  };
  const onClick = (e) => {
    if (e.detail === 0) return;
    disarm();
    e.stopImmediatePropagation();
    e.preventDefault();
  };
  _disarmPostResizeClick = disarm;
  window.addEventListener('click', onClick, true);
  window.addEventListener('pointerdown', disarm, true);
  timer = setTimeout(disarm, 0);
  return disarm;
}

// Dock restore caches the floating rectangle. A later maximize must capture the user's new bounds.
function clearFloatingCache(dragEl) {
  delete dragEl.dataset.preferredRect;
  dragEl._preSnapWidth = null;
  dragEl._preSnapHeight = null;
}

function scheduleFocusStateSave() {
  if (_focusSaveQueued) return;
  _focusSaveQueued = true;
  const run = () => {
    _focusSaveQueued = false;
    saveOpenWindowsState();
  };
  if (typeof queueMicrotask === 'function') queueMicrotask(run);
  else Promise.resolve().then(run);
}

/**
 * Ref-counts active drag/resize sessions on `document.body` and broadcasts `window:interact`.
 * @param {'drag' | 'resize'} kind
 */
export function beginWindowInteract(kind) {
  _interactCount += 1;
  if (kind === 'drag') _dragCount += 1;
  else if (kind === 'resize') _resizeCount += 1;
  if (typeof document !== 'undefined' && document.body) {
    document.body.classList.add('kb-window-interacting');
    if (kind === 'drag') document.body.classList.add('kb-window-dragging');
    else if (kind === 'resize') document.body.classList.add('kb-window-resizing');
  }
  if (_interactCount === 1) {
    KibotoEventBus.emit('window:interact', { active: true });
  }
}

/** @param {'drag' | 'resize'} kind */
export function endWindowInteract(kind) {
  if (_interactCount > 0) _interactCount -= 1;
  if (kind === 'drag' && _dragCount > 0) _dragCount -= 1;
  else if (kind === 'resize' && _resizeCount > 0) _resizeCount -= 1;
  if (typeof document !== 'undefined' && document.body) {
    if (_dragCount === 0) document.body.classList.remove('kb-window-dragging');
    if (_resizeCount === 0) document.body.classList.remove('kb-window-resizing');
    if (_interactCount === 0) document.body.classList.remove('kb-window-interacting');
  }
  if (_interactCount === 0) {
    KibotoEventBus.emit('window:interact', { active: false });
  }
}

export function bringToFront(windowEl) {
  if (!windowEl) return;
  // Confirmations and prompts sit in their own layer above their backdrop
  if (windowEl.dataset?.dialogChrome === 'alert') return;
  // Strictly exclude #notif-center-panel so it retains its CSS z-index: 9999 and never enters desktop zOrder
  if (isNotificationPanel(windowEl)) return;

  const isDesktopApp = Boolean(
    windowEl.matches?.(
      `${DESKTOP_WINDOW_SELECTOR}, ${DESKTOP_APP_OVERLAY_SELECTOR}, .chassis-front-panel, .management-window, .mgmt-app-window, .app-deploy-window`
    ) || windowEl.closest?.(DESKTOP_APP_OVERLAY_SELECTOR)
  );

  // Protect standalone modal backdrops & modal dialogs from being demoted into window z-index layer
  if (
    !isDesktopApp &&
    (windowEl.classList.contains('smart-modal-window') ||
      windowEl.closest('.smart-modal-backdrop') ||
      windowEl.classList.contains('modal-container') ||
      windowEl.closest('.modal-backdrop'))
  ) {
    const backdrop = windowEl.closest('.smart-modal-backdrop') || windowEl.closest('.modal-backdrop');
    if (backdrop) {
      backdrop.style.zIndex = 'var(--z-modal-backdrop, 9000)';
    }
    windowEl.style.zIndex = 'var(--z-modal, 9100)';
    return;
  }

  let foundId = null;
  if (window.DockManager) {
    Object.keys(window.DockManager.windows).forEach((id) => {
      const wEl = window.DockManager.windows[id]?.el;
      if (
        wEl === windowEl ||
        (wEl && wEl.contains && wEl.contains(windowEl)) ||
        (wEl && windowEl && windowEl.contains && windowEl.contains(wEl))
      ) {
        foundId = id;
      }
    });
  }

  // Fast-path guard: if already at top z-index and active, do not churn DOM or GPU layers
  const curZ = parseInt(windowEl.style.zIndex || '0', 10);
  const targetWin = windowEl.querySelector?.(INNER_WIN_SELECTOR) || windowEl;
  const isAlreadyActive = targetWin?.classList?.contains('active-window');
  const isTopZ = curZ === activeWindowZIndex;

  if (isTopZ && isAlreadyActive && (!window.DockManager || window.DockManager.activeId === foundId)) {
    return;
  }

  activeWindowZIndex++;
  if (activeWindowZIndex >= 4900) {
    // Linear re-normalization: sort open windows by their existing z-index and re-index from base 1000
    const openWins = Object.values(window.DockManager?.windows || {})
      .map((w) => w?.el)
      .filter((el) => Boolean(el) && !isNotificationPanel(el))
      .sort((a, b) => parseInt(a.style.zIndex || '1000', 10) - parseInt(b.style.zIndex || '1000', 10));

    let baseZ = 1000;
    openWins.forEach((el) => {
      const curZStr = String(baseZ++);
      el.style.zIndex = curZStr;
      const inner = el.querySelector?.(INNER_WIN_SELECTOR);
      if (inner) inner.style.zIndex = curZStr;
    });
    activeWindowZIndex = baseZ;
  }

  applyDeterministicZIndex(windowEl, activeWindowZIndex);

  if (window.DockManager) {
    if (foundId) {
      if (typeof window.DockManager.setActiveId === 'function') {
        window.DockManager.setActiveId(foundId);
      } else {
        window.DockManager.activeId = foundId;
      }
      scheduleFocusStateSave();
    }
  }

  // Update active-window class for specular border highlight without stripping .dock-item active state
  try {
    document.querySelectorAll('.active-window:not(.dock-item)').forEach((w) => {
      w.classList.remove('active-window');
    });
    if (targetWin && targetWin.classList) targetWin.classList.add('active-window');
  } catch (e) {}
}

export const DESKTOP_WINDOW_SELECTOR =
  '#console-window, #management-window, #file-manager-window, .file-manager-window, #notif-center-panel, .container-inspector-window, #container-inspector-window, #stack-inspector-window, #stack-picker-window, #app-deploy-modal-window, #cloud-remote-window, .cloud-remote-window, .os-window, .vm-modal-window';

const NATIVE_RESIZE_WIN_SELECTOR = '.os-window, .management-window';

const NATIVE_RESIZE_IGNORE_SELECTOR =
  '.window-resizer-grip, [data-resize-grip], button, a, input, select, textarea, [role="button"]';

function trackNativeCssResize(e, windowEl) {
  if (e.button !== 0 || isCompact()) return;
  if (e.target?.closest?.(NATIVE_RESIZE_IGNORE_SELECTOR)) return;
  const target = windowEl.matches?.(NATIVE_RESIZE_WIN_SELECTOR)
    ? windowEl
    : e.target?.closest?.(NATIVE_RESIZE_WIN_SELECTOR);
  if (!target || target.dataset?.snapped || target.classList.contains('maximized')) return;
  const rect = target.getBoundingClientRect?.();
  if (!rect || rect.width <= 0 || rect.height <= 0) return;
  if (
    e.clientX >= rect.right - 28 &&
    e.clientX <= rect.right &&
    e.clientY >= rect.bottom - 28 &&
    e.clientY <= rect.bottom
  ) {
    target.classList.add('window-resizing');
    beginWindowInteract('resize');
    let ended = false;
    const onMoveReleaseCheck = (ev) => {
      if ((ev.buttons & 1) === 0) stopNativeResize();
    };
    const stopNativeResize = () => {
      if (ended) return;
      ended = true;
      target.classList.remove('window-resizing');
      endWindowInteract('resize');
      window.removeEventListener('pointerup', stopNativeResize);
      window.removeEventListener('mouseup', stopNativeResize);
      window.removeEventListener('pointercancel', stopNativeResize);
      window.removeEventListener('pointermove', onMoveReleaseCheck);
      window.removeEventListener('blur', stopNativeResize);
      window.removeEventListener('contextmenu', stopNativeResize);
      target.removeEventListener('lostpointercapture', stopNativeResize);
    };
    window.addEventListener('pointerup', stopNativeResize);
    window.addEventListener('mouseup', stopNativeResize);
    window.addEventListener('pointercancel', stopNativeResize);
    window.addEventListener('pointermove', onMoveReleaseCheck);
    window.addEventListener('blur', stopNativeResize);
    window.addEventListener('contextmenu', stopNativeResize);
    target.addEventListener('lostpointercapture', stopNativeResize);
  }
}

export const handleWindowActivation = (e) => {
  // If the click directly targeted an overlay backdrop, do not activate it as a window
  if (e.target?.matches?.(`${OVERLAY_SELECTOR}, #modal-vm-edit, #modal-vm-create`)) {
    return;
  }
  const windowEl = e.target.closest?.(DESKTOP_WINDOW_SELECTOR);
  if (windowEl) {
    bringToFront(windowEl);
    if (document.activeElement?.classList?.contains('chassis-hero-box')) {
      try {
        /** @type {HTMLElement} */ (document.activeElement).blur();
      } catch (_) {}
    }
    trackNativeCssResize(e, windowEl);
  } else if (e.target.closest?.('#desktop') && !e.target.closest?.(DESKTOP_WINDOW_SELECTOR)) {
    // User clicked on empty desktop wallpaper or desktop icons/widgets
    document.querySelectorAll('.active-window:not(.dock-item)').forEach((w) => w.classList.remove('active-window'));
    if (window.DockManager) {
      if (typeof window.DockManager.setActiveId === 'function') {
        window.DockManager.setActiveId(null);
      } else {
        window.DockManager.activeId = null;
      }
    }
  }
};

if (typeof document !== 'undefined') {
  document.addEventListener('pointerdown', handleWindowActivation, { capture: true });
}

export function getOrCreateSnapGhost() {
  let ghost = document.getElementById('window-snap-ghost');
  if (!ghost) {
    ghost = document.createElement('div');
    ghost.id = 'window-snap-ghost';
    ghost.className = 'window-snap-ghost';
    ghost.setAttribute('aria-hidden', 'true');
    const badge = document.createElement('div');
    badge.className = 'snap-ghost-indicator';
    ghost.appendChild(badge);
    document.body.appendChild(ghost);
  } else if (!ghost.querySelector('.snap-ghost-indicator')) {
    const badge = document.createElement('div');
    badge.className = 'snap-ghost-indicator';
    ghost.appendChild(badge);
  }
  return ghost;
}

/** @param {{ left: number, top: number, width: number, height: number, label?: string }} geom */
export function showSnapGhost(geom) {
  if (!geom) return;
  const ghost = getOrCreateSnapGhost();
  const badge = ghost.querySelector('.snap-ghost-indicator');
  Object.assign(ghost.style, {
    width: `${geom.width}px`,
    height: `${geom.height}px`,
    transform: `translate3d(${geom.left}px, ${geom.top}px, 0px)`,
  });
  if (badge && geom.label !== undefined) badge.textContent = geom.label;
  ghost.classList.add('visible');
}

export function hideSnapGhost() {
  const ghost = typeof document !== 'undefined' ? document.getElementById('window-snap-ghost') : null;
  if (ghost) ghost.classList.remove('visible');
}

export /** True when focus came from the keyboard; previews then open on focus, never when the app moves focus. */
function keyboardFocused(el) {
  try {
    return el.matches(':focus-visible');
  } catch (_) {
    return true; // a browser without :focus-visible: keep the old behaviour
  }
}

const setCap = (el, id) => {
  try {
    el.setPointerCapture?.(id);
  } catch {}
};
const relCap = (el, id) => {
  try {
    if (el.hasPointerCapture?.(id)) el.releasePointerCapture(id);
  } catch {}
};

const DRAG_THRESHOLD_PX = 4;

export function makeDraggable(dragEl, handleEl, customId) {
  if (!dragEl) return;
  // A dedicated VM console fills its tab and shares the floating console's storage key.
  if (dragEl.matches('.vm-console-standalone, body.vm-console-direct #vm-console-window')) return;
  handleEl = handleEl || dragEl;
  handleEl.style.cursor = 'move';

  const winId = resolveCanonicalWindowId(dragEl, customId);
  if (winId && !dragEl.dataset.windowId) {
    dragEl.dataset.windowId = winId;
  }

  if (winId) {
    applySavedBounds(dragEl, winId);
  }

  if (dragEl._draggableInitialized) {
    return dragEl._cleanupDraggable;
  }
  dragEl._draggableInitialized = true;
  const removeEdges = installResizeEdges(dragEl, winId);

  // Observe resizing to persist dimensions — gated against snapped/compact/pre-hydration states
  let ro = null;
  if (window.ResizeObserver && winId) {
    let resizeTimer = null;
    const canPersistResize = (checkComputed = false) =>
      !isCompact() &&
      !dragEl.dataset.snapped &&
      dragEl.dataset.chromeMax !== '1' &&
      !dragEl.classList.contains('is-maximized') &&
      !dragEl.classList.contains('maximized') &&
      !pointerResizes.has(dragEl) &&
      !dragEl.matches('.ci-embedded, .vmx-dlg, .window-minimized') &&
      dragEl.dataset.kbHydrated !== '0' &&
      dragEl.isConnected &&
      dragEl.style.display !== 'none' &&
      (!checkComputed || typeof getComputedStyle !== 'function' || getComputedStyle(dragEl).display !== 'none');

    ro = new ResizeObserver(() => {
      if (!canPersistResize(false)) return;
      // The native grip changes inline dimensions. Maximize can precede the debounced save.
      if (
        (dragEl._preSnapWidth && dragEl.style.width !== dragEl._preSnapWidth) ||
        (dragEl._preSnapHeight && dragEl.style.height !== dragEl._preSnapHeight)
      )
        clearFloatingCache(dragEl);
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => {
        if (!canPersistResize(true)) return;
        const rect = dragEl.getBoundingClientRect();
        if (rect.width > 50 && rect.height > 50 && winId !== 'copy-toast') {
          // The observer also fires when a window first appears after a reload. Keep
          // its size without making this the last active tab. Pointer-up saves user resizes.
          saveWindowBounds(
            winId,
            {
              width: Math.round(rect.width),
              height: Math.round(rect.height),
            },
            { passive: true }
          );
        }
      }, 250);
    });
    ro.observe(dragEl);
    dragEl._resizeObserver = ro;
  }

  let startX = 0,
    startY = 0,
    initialMouseX = 0,
    initialMouseY = 0;
  let activeSnap = null;

  handleEl.style.touchAction = 'none';
  const onPointerDown = (e) => {
    if (
      e.button !== 0 ||
      e.target.closest('button') ||
      e.target.closest('.os-window-controls') ||
      e.target.closest('input') ||
      e.target.closest('.modal-ctrl-btn') ||
      e.target.closest('[data-no-drag]') // something to tap inside the title row (the File Explorer's path on a phone)
    )
      return;
    bringToFront(dragEl);
    if (isCompact()) {
      // Mobile & touch swipe-to-dismiss gesture
      const touchStartY = e.clientY;
      let currentDy = 0;
      const pointerId = e.pointerId;
      setCap(handleEl, pointerId);

      const isLeftPinnedMobile =
        dragEl.classList.contains('os-window') ||
        dragEl.classList.contains('file-manager-window') ||
        dragEl.classList.contains('vm-manager-window') ||
        dragEl.classList.contains('containers-manager-window') ||
        (window.innerWidth <= COMPACT_MAX && !dragEl.style.left?.includes('50%'));
      const hasTranslateX50 =
        !isLeftPinnedMobile &&
        Boolean((dragEl.style.transform || '').includes('translateX(-50%)') || dragEl.style.left === '50%');
      const xPrefix = hasTranslateX50 ? 'translateX(-50%) ' : '';

      dragEl.classList.add('window-dragging');
      beginWindowInteract('drag');
      let swipeEnded = false;
      let swipeRaf = 0;

      const onTouchMove = (eMove) => {
        const dy = eMove.clientY - touchStartY;
        if (dy > 0) {
          currentDy = dy;
          if (!swipeRaf) {
            swipeRaf = requestAnimationFrame(() => {
              swipeRaf = 0;
              dragEl.style.transition = 'none';
              dragEl.style.transform = `${xPrefix}translateY(${Math.round(currentDy * 0.75)}px)`;
              dragEl.style.opacity = String(Math.max(0.3, 1 - currentDy / 300));
            });
          }
        }
      };

      const onTouchEnd = () => {
        if (swipeEnded) return;
        swipeEnded = true;
        if (swipeRaf) {
          cancelAnimationFrame(swipeRaf);
          swipeRaf = 0;
        }
        endWindowInteract('drag');
        window.removeEventListener('pointermove', onTouchMove);
        window.removeEventListener('pointerup', onTouchEnd);
        window.removeEventListener('pointercancel', onTouchEnd);
        window.removeEventListener('blur', onTouchEnd);
        window.removeEventListener('contextmenu', onTouchEnd);
        handleEl.removeEventListener('lostpointercapture', onTouchEnd);
        relCap(handleEl, pointerId);

        const resetSwipe = () => {
          dragEl.classList.remove('window-dragging');
          for (const p of ['transform', 'opacity', 'transition']) dragEl.style.removeProperty(p);
        };
        const dismissNow = () => {
          resetSwipe();
          if (winId && DockManager.windows[winId]?.el) {
            DockManager.minimize(winId);
          } else {
            const closeBtn = dragEl.querySelector(
              '.close-btn, .modal-close, .modal-ctrl-btn, #console-close, #management-close'
            );
            if (closeBtn) closeBtn.click();
            else dragEl.style.setProperty('display', 'none', 'important');
          }
        };
        if (currentDy >= 70) {
          if (prefersReducedMotion()) {
            dismissNow();
            return;
          }
          dragEl.style.transition = 'transform 0.22s cubic-bezier(0.16, 1, 0.3, 1), opacity 0.22s ease';
          dragEl.style.transform = `${xPrefix}translateY(260px)`;
          dragEl.style.opacity = '0';
          setTimeout(dismissNow, 220);
        } else if (currentDy > 0) {
          if (prefersReducedMotion()) {
            resetSwipe();
            return;
          }
          dragEl.style.transition = 'transform 0.2s cubic-bezier(0.16, 1, 0.3, 1), opacity 0.2s ease';
          dragEl.style.transform = hasTranslateX50 ? 'translateX(-50%) translateY(0)' : 'translateY(0)';
          dragEl.style.opacity = '1';
          setTimeout(resetSwipe, 200);
        } else {
          resetSwipe();
        }
      };

      window.addEventListener('pointermove', onTouchMove);
      window.addEventListener('pointerup', onTouchEnd);
      window.addEventListener('pointercancel', onTouchEnd);
      window.addEventListener('blur', onTouchEnd);
      window.addEventListener('contextmenu', onTouchEnd);
      handleEl.addEventListener('lostpointercapture', onTouchEnd);
      return;
    }
    e.preventDefault();

    getOrCreateSnapGhost();
    activeSnap = null;

    const vpW = window.innerWidth;
    const initialRect = dragEl.getBoundingClientRect();
    startX = initialRect.left;
    startY = initialRect.top;
    initialMouseX = e.clientX;
    initialMouseY = e.clientY;
    const wasSnapped = Boolean(dragEl.dataset.snapped);
    const wasConsoleMax = Boolean(dragEl.dataset.maximized);
    let didDrag = false;
    let interactActive = false;
    let curDx = 0;
    let curDy = 0;
    let lastClientX = initialMouseX;
    let lastClientY = initialMouseY;
    let dragRaf = 0;

    const pointerId = e.pointerId;
    setCap(handleEl, pointerId);

    const updateSnapGhost = (clientX, clientY) => {
      const zone = evaluateSnapZone(clientX, clientY);
      if (zone === activeSnap) return;
      activeSnap = zone || null;
      if (activeSnap) {
        const geom = getSnapGeometry(activeSnap);
        if (geom) showSnapGhost(geom);
      } else {
        hideSnapGhost();
      }
    };

    const flushDragFrame = () => {
      dragRaf = 0;
      dragEl.style.transform = `translate3d(${Math.round(curDx)}px, ${Math.round(curDy)}px, 0px)`;
      updateSnapGhost(lastClientX, lastClientY);
    };

    const drag = (eMove) => {
      eMove.preventDefault();
      const rawDx = eMove.clientX - initialMouseX;
      const rawDy = eMove.clientY - initialMouseY;
      if (!didDrag) {
        if (Math.hypot(rawDx, rawDy) <= DRAG_THRESHOLD_PX) return;
        didDrag = true;
        interactActive = true;
        beginWindowInteract('drag');

        if (wasConsoleMax) {
          const cMax = document.getElementById('console-max');
          if (cMax) cMax.click();
        }
        if (wasSnapped) {
          const pref = readPreferredRect(dragEl, winId);
          dragEl.dataset.snapped = '';
          dragEl.classList.remove('is-maximized', 'maximized');
          restoreSnapMaxBounds(dragEl);
          delete dragEl.dataset.preferredRect;
          const targetW = pref?.width || parseFloat(dragEl._preSnapWidth) || dragEl.offsetWidth || 500;
          const targetH = pref?.height || parseFloat(dragEl._preSnapHeight) || 0;
          if (targetW > 0) dragEl.style.width = `${Math.round(targetW)}px`;
          if (targetH > 0) dragEl.style.height = `${Math.round(targetH)}px`;
          dragEl._preSnapWidth = null;
          dragEl._preSnapHeight = null;
          startX = Math.max(8, Math.min(vpW - targetW - 8, Math.round(eMove.clientX - targetW / 2)));
          startY = Math.max(48, Math.round(eMove.clientY - 20));
          initialMouseX = eMove.clientX;
          initialMouseY = eMove.clientY;
          KibotoEventBus.emit('window:state-changed', { id: winId, action: 'unsnap' });
        }

        curDx = eMove.clientX - initialMouseX;
        curDy = eMove.clientY - initialMouseY;
        lastClientX = eMove.clientX;
        lastClientY = eMove.clientY;
        Object.assign(dragEl.style, {
          transition: 'none',
          position: 'fixed',
          left: `${Math.round(startX)}px`,
          top: `${Math.round(startY)}px`,
          transform: `translate3d(${Math.round(curDx)}px, ${Math.round(curDy)}px, 0px)`,
          margin: '0',
          bottom: 'auto',
          right: 'auto',
        });
        dragEl.classList.add('window-dragging');
        updateSnapGhost(lastClientX, lastClientY);
        return;
      }

      curDx = eMove.clientX - initialMouseX;
      curDy = eMove.clientY - initialMouseY;
      lastClientX = eMove.clientX;
      lastClientY = eMove.clientY;
      if (!dragRaf) {
        dragRaf = requestAnimationFrame(flushDragFrame);
      }
    };

    let dragEnded = false;
    const stopDrag = () => {
      if (dragEnded) return;
      dragEnded = true;
      if (dragRaf) {
        cancelAnimationFrame(dragRaf);
        dragRaf = 0;
      }
      dragEl.classList.remove('window-dragging');
      if (interactActive) {
        interactActive = false;
        endWindowInteract('drag');
      }
      hideSnapGhost();
      window.removeEventListener('pointermove', drag);
      window.removeEventListener('pointerup', stopDrag);
      window.removeEventListener('pointercancel', stopDrag);
      window.removeEventListener('blur', stopDrag);
      window.removeEventListener('contextmenu', stopDrag);
      handleEl.removeEventListener('lostpointercapture', stopDrag);
      relCap(handleEl, pointerId);

      if (!didDrag) {
        dragEl.style.removeProperty('transition');
        return;
      }

      activeSnap = evaluateSnapZone(lastClientX, lastClientY) || null;
      // Keep the Settings title bar controls reachable even when its wide
      // default window is dragged to the right edge of the desktop.
      let finalLeft = Math.round(startX + curDx);
      if (!activeSnap && dragEl.id === 'management-window') {
        finalLeft = Math.min(finalLeft, Math.max(0, window.innerWidth - dragEl.offsetWidth));
      }
      const finalTop = Math.round(startY + curDy);
      // Keep transition:none while committing translate3d -> left/top/transform:none
      // so any CSS transform transition on the window can never animate a 2x drop overshoot.
      dragEl.style.left = `${finalLeft}px`;
      dragEl.style.top = `${finalTop}px`;
      dragEl.style.transform = 'none';
      const finalRect = dragEl.getBoundingClientRect();
      dragEl.style.removeProperty('transition');

      if (activeSnap) {
        applyWindowSnap(dragEl, activeSnap, winId);
        KibotoEventBus.emit('window:state-changed', { id: winId, action: 'snap', zone: activeSnap });
      } else if (winId) {
        dragEl.dataset.snapped = '';
        clearFloatingCache(dragEl);
        const styleL = parseFloat(dragEl.style.left);
        const styleT = parseFloat(dragEl.style.top);
        const styleW = parseFloat(dragEl.style.width);
        const styleH = parseFloat(dragEl.style.height);
        saveWindowBounds(winId, {
          left: Number.isFinite(styleL) ? Math.round(styleL) : Math.round(finalRect.left),
          top: Number.isFinite(styleT) ? Math.round(styleT) : Math.round(finalRect.top),
          width: finalRect.width > 0 ? Math.round(finalRect.width) : Math.round(styleW || 0),
          height: finalRect.height > 0 ? Math.round(finalRect.height) : Math.round(styleH || 0),
          preferredRect: null,
          snapped: '',
        });
        saveOpenWindowsState();
      }
    };

    window.addEventListener('pointermove', drag);
    window.addEventListener('pointerup', stopDrag);
    window.addEventListener('pointercancel', stopDrag);
    window.addEventListener('blur', stopDrag);
    window.addEventListener('contextmenu', stopDrag);
    handleEl.addEventListener('lostpointercapture', stopDrag);
  };

  const onDblClick = (e) => {
    if (
      e.target.closest('button') ||
      e.target.closest('.os-window-controls') ||
      e.target.closest('input') ||
      e.target.closest('.modal-ctrl-btn')
    )
      return;
    if (isCompact()) return;
    toggleWindowMaximize(dragEl, winId);
    KibotoEventBus.emit('window:state-changed', { id: winId, action: 'maximize-toggle' });
  };

  handleEl.addEventListener('pointerdown', onPointerDown);
  handleEl.addEventListener('dblclick', onDblClick);

  const cleanup = () => {
    handleEl.removeEventListener('pointerdown', onPointerDown);
    handleEl.removeEventListener('dblclick', onDblClick);
    if (ro) {
      try {
        ro.disconnect();
      } catch (_) {}
      ro = null;
    }
    removeEdges?.();
    dragEl._draggableInitialized = false;
    dragEl._cleanupDraggable = null;
  };
  dragEl._cleanupDraggable = cleanup;
  return cleanup;
}

// Install once per floating app, including windows created after desktop startup.
// Keep the browser's bottom-right grip and the title-bar buttons outside these strips.
function installResizeEdges(win, id) {
  if (
    !win.matches(
      '.os-window, .management-window, .file-manager-window, .container-inspector-window, .cloud-remote-window, .mgmt-app-window, .vm-modal-window, .fbm-size, .event-detail-window, #smart-modal-overlay > .smart-modal-window, #stack-inspector-window, #stack-picker-window, #app-deploy-modal-window'
    ) ||
    win.matches('.kb-window-shell, #console-window, #copy-toast, #notif-center-panel')
  )
    return;
  const cleanups = ['left', 'right', 'top', 'bottom'].map((edge) => {
    const grip = document.createElement('span');
    grip.className = 'kb-resize-edge';
    grip.dataset.edge = edge;
    grip.setAttribute('aria-hidden', 'true');
    win.appendChild(grip);
    const dispose = makeResizable(win, grip, id, { edge });
    return () => {
      dispose?.();
      grip.remove();
    };
  });
  return () => cleanups.forEach((fn) => fn());
}

export function makeResizable(dragEl, resizerEl, customId, options = {}) {
  if (!dragEl || !resizerEl) return;
  const winId = resolveCanonicalWindowId(dragEl, customId);
  const { edge } = options;
  const left = edge === 'left';
  const top = edge === 'top';
  const horizontal = !edge || left || edge === 'right';
  const vertical = !edge || top || edge === 'bottom';
  let stop = null;
  let disarmClickGuard = null;

  resizerEl.style.touchAction = 'none';
  resizerEl.dataset.resizeGrip = '';

  const floating = () =>
    dragEl.isConnected &&
    !isCompact() &&
    !dragEl.dataset.snapped &&
    dragEl.dataset.chromeMax !== '1' &&
    !dragEl.matches(
      '.window-dragging, .maximized, .is-maximized, .window-minimized, .ci-embedded, .vmx-dlg, .pa-has-viewer'
    ) &&
    !document.fullscreenElement?.contains(dragEl);

  const start = (e) => {
    if (e.button !== 0 || e.isPrimary === false || stop || !floating() || dragEl.classList.contains('window-resizing'))
      return;
    const css = getComputedStyle(dragEl);
    if (edge && css.resize === 'none') return;
    e.preventDefault();
    e.stopPropagation();
    bringToFront(dragEl);

    const startX = e.clientX;
    const startY = e.clientY;
    const rect = dragEl.getBoundingClientRect();
    const startW = rect.width;
    const startH = rect.height;
    const minW = Math.min(startW, options.minWidth || parseFloat(css.minWidth) || 320);
    const minH = Math.min(startH, options.minHeight || parseFloat(css.minHeight) || 240);
    const workspace = getWorkspaceInsets();
    const maxW = Math.max(startW, left ? rect.right - workspace.left : workspace.winW - rect.left - workspace.right);
    const maxH = Math.max(startH, top ? rect.bottom - workspace.top : workspace.winH - rect.top - workspace.bottom);

    pointerResizes.add(dragEl);
    dragEl.classList.add('window-resizing');
    beginWindowInteract('resize');
    dragEl.style.transition = 'none';
    const prevUserSelect = document.body.style.userSelect;
    document.body.style.userSelect = 'none';

    const pointerId = e.pointerId;
    setCap(resizerEl, pointerId);

    let pendingW = startW;
    let pendingH = startH;
    let hasResized = false;
    let resizeRaf = 0;

    const { position, transform, margin, left: x, top: y, right, bottom, width, height } = dragEl.style;
    const original = { position, transform, margin, left: x, top: y, right, bottom, width, height };
    const applyResize = () => {
      if (!floating()) return;
      // Pin the opposite side, including when CSS clamps a size to a responsive max.
      // Normalize centred windows only after movement. No layout reads per frame.
      if (edge) {
        Object.assign(dragEl.style, {
          position: 'fixed',
          transform: 'none',
          margin: '0',
          left: left ? 'auto' : `${rect.left}px`,
          top: top ? 'auto' : `${rect.top}px`,
          right: left ? `${window.innerWidth - rect.right}px` : 'auto',
          bottom: top ? `${window.innerHeight - rect.bottom}px` : 'auto',
        });
      }
      dragEl.style.width = `${pendingW}px`;
      dragEl.style.height = `${pendingH}px`;
    };

    const onPointerMove = (eMove) => {
      if (eMove.pointerId !== pointerId) return;
      if (isCompact()) return onPointerUp(eMove);
      eMove.preventDefault();
      const dx = horizontal ? eMove.clientX - startX : 0;
      const dy = vertical ? eMove.clientY - startY : 0;
      if (!hasResized && !dx && !dy) return;
      pendingW = Math.max(minW, Math.min(maxW, startW + (left ? -dx : dx)));
      pendingH = Math.max(minH, Math.min(maxH, startH + (top ? -dy : dy)));
      hasResized = true;
      if (!resizeRaf) {
        resizeRaf = requestAnimationFrame(() => {
          resizeRaf = 0;
          applyResize();
        });
      }
    };

    const cancelOnEscape = (key) => {
      if (key.key !== 'Escape') return;
      if (hasResized && floating()) Object.assign(dragEl.style, original);
      hasResized = false;
      onPointerUp();
    };
    let resizeEnded = false;
    const onPointerUp = (event) => {
      if (resizeEnded || (event?.pointerId != null && event.pointerId !== pointerId)) return;
      resizeEnded = true;
      stop = null;
      if (resizeRaf) {
        cancelAnimationFrame(resizeRaf);
        resizeRaf = 0;
      }
      // A dialog can close without unmounting while it still owns pointer capture.
      const before = hasResized && floating() ? dragEl.getBoundingClientRect() : null;
      let finalRect = null;
      if (before && before.width > 0 && before.height > 0) {
        applyResize();
        const bounds = dragEl.getBoundingClientRect();
        if (bounds.width > 0 && bounds.height > 0) finalRect = bounds;
      }
      if (edge && finalRect) {
        Object.assign(dragEl.style, {
          left: `${finalRect.left}px`,
          top: `${finalRect.top}px`,
          right: 'auto',
          bottom: 'auto',
          width: `${finalRect.width}px`,
          height: `${finalRect.height}px`,
        });
      }
      pointerResizes.delete(dragEl);
      dragEl.classList.remove('window-resizing');
      dragEl.style.removeProperty('transition');
      endWindowInteract('resize');
      document.body.style.userSelect = prevUserSelect;
      window.removeEventListener('pointermove', onPointerMove);
      window.removeEventListener('pointerup', onPointerUp);
      window.removeEventListener('pointercancel', onPointerUp);
      window.removeEventListener('blur', onPointerUp);
      window.removeEventListener('contextmenu', onPointerUp);
      window.removeEventListener('keydown', cancelOnEscape, true);
      resizerEl.removeEventListener('lostpointercapture', onPointerUp);
      relCap(resizerEl, pointerId);
      if (edge && POST_RESIZE_CLICK_EVENTS.has(event?.type)) {
        disarmClickGuard = suppressPostResizeClick();
      }

      if (finalRect) clearFloatingCache(dragEl);
      if (winId && finalRect) {
        saveWindowBounds(winId, {
          preferredRect: null,
          left: Math.round(finalRect.left),
          top: Math.round(finalRect.top),
          width: Math.round(finalRect.width),
          height: Math.round(finalRect.height),
        });
        saveOpenWindowsState();
      }
    };

    stop = onPointerUp;
    window.addEventListener('keydown', cancelOnEscape, true);
    window.addEventListener('pointermove', onPointerMove);
    window.addEventListener('pointerup', onPointerUp);
    window.addEventListener('pointercancel', onPointerUp);
    window.addEventListener('blur', onPointerUp);
    window.addEventListener('contextmenu', onPointerUp);
    resizerEl.addEventListener('lostpointercapture', onPointerUp);
  };
  resizerEl.addEventListener('pointerdown', start);
  return () => {
    resizerEl.removeEventListener('pointerdown', start);
    delete resizerEl.dataset.resizeGrip;
    stop?.();
    disarmClickGuard?.();
    disarmClickGuard = null;
  };
}
