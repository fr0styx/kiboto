/**
 * Real full screen (the Fullscreen API) for the viewer, where the browser offers it. Without it
 * (an iPhone, a test page) the viewer still fills the window as before.
 */

/** @returns {Element|null} */
export function fullscreenElement() {
  const d = /** @type {any} */ (document);
  return document.fullscreenElement || d.webkitFullscreenElement || null;
}

/** @param {HTMLElement} el */
export function canFullscreen(el) {
  const e = /** @type {any} */ (el);
  return Boolean(el && (typeof e.requestFullscreen === 'function' || typeof e.webkitRequestFullscreen === 'function'));
}

let _onExit = /** @type {null | (() => void)} */ (null);
let _listening = false;

function onChange() {
  if (!fullscreenElement() && _onExit) {
    const cb = _onExit;
    _onExit = null;
    cb();
  }
}

/**
 * Enters or leaves full screen with the viewer. onExit runs when the person leaves it another way
 * (Escape, the browser's own control), so the viewer can follow.
 * @param {HTMLElement|null} el @param {boolean} on @param {() => void} [onExit]
 */
export function syncFullscreen(el, on, onExit) {
  if (!el) return;
  const e = /** @type {any} */ (el);
  const d = /** @type {any} */ (document);
  if (!_listening && typeof document.addEventListener === 'function') {
    document.addEventListener('fullscreenchange', onChange);
    document.addEventListener('webkitfullscreenchange', onChange);
    _listening = true;
  }
  try {
    if (on && !fullscreenElement() && canFullscreen(el)) {
      _onExit = onExit || null;
      const p = e.requestFullscreen ? e.requestFullscreen() : e.webkitRequestFullscreen();
      if (p && typeof p.catch === 'function') p.catch(() => (_onExit = null));
    } else if (!on && fullscreenElement()) {
      _onExit = null;
      const p = document.exitFullscreen ? document.exitFullscreen() : d.webkitExitFullscreen?.();
      if (p && typeof p.catch === 'function') p.catch(() => {});
    }
  } catch (_) {
    // refused (no user gesture, an iframe without permission): the window-filling view stays
  }
}
