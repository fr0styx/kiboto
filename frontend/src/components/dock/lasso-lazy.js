import { isCompact } from '../../device.js';

const EXCLUDED_SELECTOR =
  '.smart-modal-window, .smart-modal-backdrop, .os-window, #console-window, #console-modal-overlay, ' +
  '#notif-center-panel, .notif-center-window, #management-window, .management-window, #management-modal-overlay, ' +
  '#file-manager-window, .file-manager-window, #container-inspector-window, .container-inspector-window, ' +
  '#container-inspector-overlay, #user-profile-flyout, .user-profile-flyout, .os-context-menu, ' +
  '#os-dock-container, .suite-navbar, .slide-drawer, .chassis-hero-box, .desktop-widget, ' +
  '#kb-start, .window-resizer-grip, [data-window-id]';

let _lassoMod = null;

export function initDesktopLasso() {
  if (typeof window === 'undefined' || document._desktopLassoInitialized) return;
  document._desktopLassoInitialized = true;
  document.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || isCompact()) return;
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (typeof target?.closest === 'function' && target.closest(EXCLUDED_SELECTOR)) {
      if (!target.closest('.chassis-hero-box')) {
        document
          .querySelectorAll('.desktop-icon-selected')
          .forEach((el) => el.classList.remove('desktop-icon-selected'));
      }
      return;
    }
    if (_lassoMod) {
      _lassoMod.startDesktopLasso(e);
      return;
    }
    // Always clear selection synchronously on empty-desktop press, even if pointerup arrives before lasso.js loads
    document.querySelectorAll('.desktop-icon-selected').forEach((el) => el.classList.remove('desktop-icon-selected'));
    let released = false;
    const onCancel = () => {
      released = true;
    };
    const unbind = () => {
      document.removeEventListener('pointerup', onCancel);
      document.removeEventListener('pointercancel', onCancel);
      window.removeEventListener('blur', onCancel);
      window.removeEventListener('contextmenu', onCancel);
    };
    document.addEventListener('pointerup', onCancel, { once: true });
    document.addEventListener('pointercancel', onCancel, { once: true });
    window.addEventListener('blur', onCancel, { once: true });
    window.addEventListener('contextmenu', onCancel, { once: true });
    import('./lasso.js')
      .then((m) => {
        _lassoMod = m;
        unbind();
        if (!released) m.startDesktopLasso(e);
      })
      .catch(() => {
        unbind();
      });
  });
}
