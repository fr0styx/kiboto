import { isCompact } from '../../device.js';
// Selecting several desktop icons with a lasso.
// Part of dock.js, split out by ARC-5.

const EXCLUDED_SELECTOR =
  '.smart-modal-window, .smart-modal-backdrop, .os-window, #console-window, #console-modal-overlay, ' +
  '#notif-center-panel, .notif-center-window, #management-window, .management-window, #management-modal-overlay, ' +
  '#file-manager-window, .file-manager-window, #container-inspector-window, .container-inspector-window, ' +
  '#container-inspector-overlay, #user-profile-flyout, .user-profile-flyout, .os-context-menu, ' +
  '#os-dock-container, .suite-navbar, .slide-drawer, .chassis-hero-box, .desktop-widget, ' +
  '#kb-start, .window-resizer-grip, [data-window-id]';

export function startDesktopLasso(e) {
  if (e.button !== 0) return;
  if (isCompact()) return;
  const target = /** @type {HTMLElement | null} */ (e.target);
  if (typeof target?.closest === 'function' && target.closest(EXCLUDED_SELECTOR)) {
    if (!target.closest('.chassis-hero-box')) {
      document.querySelectorAll('.desktop-icon-selected').forEach((el) => el.classList.remove('desktop-icon-selected'));
    }
    return;
  }

  e.preventDefault();
  document.querySelectorAll('.desktop-icon-selected').forEach((el) => el.classList.remove('desktop-icon-selected'));

  const prevUserSelect = document.body.style.userSelect;
  document.body.style.userSelect = 'none';

  let isLassoing = true;
  const startX = e.clientX;
  const startY = e.clientY;

  // Cache all desktop icon bounding rects once on pointerdown to avoid per-move layout thrashing.
  const iconEntries = Array.from(document.querySelectorAll('.chassis-hero-box')).map((icon) => ({
    el: icon,
    rect: icon.getBoundingClientRect(),
  }));
  /** @type {Set<Element>} */
  const selectedSet = new Set();

  let lassoEl = document.createElement('div');
  lassoEl.id = 'desktop-lasso-rect';
  lassoEl.style.transform = `translate3d(${startX}px, ${startY}px, 0px)`;
  lassoEl.style.width = '0px';
  lassoEl.style.height = '0px';
  document.body.appendChild(lassoEl);

  let currentX = startX;
  let currentY = startY;
  let lassoRaf = 0;

  const flushLasso = () => {
    lassoRaf = 0;
    if (!isLassoing || !lassoEl) return;
    const left = Math.min(startX, currentX);
    const top = Math.min(startY, currentY);
    const width = Math.abs(currentX - startX);
    const height = Math.abs(currentY - startY);

    lassoEl.style.transform = `translate3d(${Math.round(left)}px, ${Math.round(top)}px, 0px)`;
    lassoEl.style.width = `${Math.round(width)}px`;
    lassoEl.style.height = `${Math.round(height)}px`;

    const right = left + width;
    const bottom = top + height;
    for (let i = 0; i < iconEntries.length; i++) {
      const { el, rect: iRect } = iconEntries[i];
      const overlaps = !(right < iRect.left || left > iRect.right || bottom < iRect.top || top > iRect.bottom);
      const wasSelected = selectedSet.has(el);
      if (overlaps !== wasSelected) {
        if (overlaps) {
          selectedSet.add(el);
          el.classList.add('desktop-icon-selected');
        } else {
          selectedSet.delete(el);
          el.classList.remove('desktop-icon-selected');
        }
      }
    }
  };

  const onPointerMove = (mEvt) => {
    if (!isLassoing || !lassoEl) return;
    currentX = mEvt.clientX;
    currentY = mEvt.clientY;
    if (!lassoRaf) {
      lassoRaf = requestAnimationFrame(flushLasso);
    }
  };

  const onPointerUp = () => {
    if (lassoRaf) {
      cancelAnimationFrame(lassoRaf);
      lassoRaf = 0;
    }
    isLassoing = false;
    document.body.style.userSelect = prevUserSelect;
    if (lassoEl) {
      lassoEl.remove();
      lassoEl = null;
    }
    document.removeEventListener('pointermove', onPointerMove);
    document.removeEventListener('pointerup', onPointerUp);
    document.removeEventListener('pointercancel', onPointerUp);
    window.removeEventListener('blur', onPointerUp);
    window.removeEventListener('contextmenu', onPointerUp);
  };

  document.addEventListener('pointermove', onPointerMove);
  document.addEventListener('pointerup', onPointerUp);
  document.addEventListener('pointercancel', onPointerUp);
  window.addEventListener('blur', onPointerUp);
  window.addEventListener('contextmenu', onPointerUp);
}

export function initDesktopLasso() {
  if (typeof window === 'undefined' || document._desktopLassoInitialized) return;
  document.addEventListener('pointerdown', startDesktopLasso);
  document._desktopLassoInitialized = true;
}
