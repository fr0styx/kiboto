import { isCompact } from '../../device.js';
// Selecting several desktop icons with a lasso.
// Part of dock.js, split out by ARC-5.

export function initDesktopLasso() {
  if (typeof window === 'undefined' || document._desktopLassoInitialized) return;

  let isLassoing = false;
  let startX = 0,
    startY = 0;
  let lassoEl = null;

  document.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    if (isCompact()) return;
    if (
      typeof (/** @type {HTMLElement} */ (e.target)?.closest) === 'function' &&
      /** @type {HTMLElement} */ (e.target).closest(
        '.smart-modal-window, .smart-modal-backdrop, .os-window, #console-window, #console-modal-overlay, ' +
          '#notif-center-panel, .notif-center-window, #management-window, .management-window, #management-modal-overlay, ' +
          '#file-manager-window, .file-manager-window, #container-inspector-window, .container-inspector-window, ' +
          '#container-inspector-overlay, #user-profile-flyout, .user-profile-flyout, .os-context-menu, ' +
          '#os-dock-container, .suite-navbar, .slide-drawer, .chassis-hero-box, .desktop-widget, ' +
          '#kb-start, .window-resizer-grip, [data-window-id]'
      )
    ) {
      if (
        typeof (/** @type {HTMLElement} */ (e.target)?.closest) === 'function' &&
        !(/** @type {HTMLElement} */ (e.target).closest('.chassis-hero-box'))
      ) {
        document
          .querySelectorAll('.desktop-icon-selected')
          .forEach((el) => el.classList.remove('desktop-icon-selected'));
      }
      return;
    }

    document.querySelectorAll('.desktop-icon-selected').forEach((el) => el.classList.remove('desktop-icon-selected'));

    isLassoing = true;
    startX = e.clientX;
    startY = e.clientY;

    // Cache all desktop icon bounding rects once on pointerdown to avoid per-move layout thrashing.
    const iconEntries = Array.from(document.querySelectorAll('.chassis-hero-box')).map((icon) => ({
      el: icon,
      rect: icon.getBoundingClientRect(),
    }));

    lassoEl = document.createElement('div');
    lassoEl.id = 'desktop-lasso-rect';
    lassoEl.style.left = `${startX}px`;
    lassoEl.style.top = `${startY}px`;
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

      lassoEl.style.left = `${left}px`;
      lassoEl.style.top = `${top}px`;
      lassoEl.style.width = `${width}px`;
      lassoEl.style.height = `${height}px`;

      const right = left + width;
      const bottom = top + height;
      for (let i = 0; i < iconEntries.length; i++) {
        const { el, rect: iRect } = iconEntries[i];
        const overlaps = !(right < iRect.left || left > iRect.right || bottom < iRect.top || top > iRect.bottom);
        el.classList.toggle('desktop-icon-selected', overlaps);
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
  });

  document._desktopLassoInitialized = true;
}
