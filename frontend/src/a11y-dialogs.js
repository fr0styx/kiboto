/**
 * Restores keyboard focus to the element that opened any native <dialog> via showModal()
 * once that dialog closes, preventing focus from dropping to document.body across all inspectors.
 */

const _openers = new WeakMap();
let _installed = false;

/** @param {HTMLElement | null} opener */
function _restoreFocus(opener) {
  if (!opener || !opener.isConnected || typeof opener.focus !== 'function') return;
  const active = document.activeElement;
  if (!active || active === document.body || active === document.documentElement) {
    try {
      opener.focus({ preventScroll: true });
    } catch {
      opener.focus();
    }
  }
}

export function installDialogFocusRestore() {
  if (_installed || typeof window === 'undefined' || typeof document === 'undefined') return;
  _installed = true;

  const proto = typeof HTMLDialogElement !== 'undefined' ? HTMLDialogElement.prototype : null;
  if (proto && typeof proto.showModal === 'function') {
    const origShowModal = proto.showModal;
    proto.showModal = function showModalWithFocusRestore(...args) {
      const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      if (opener && opener !== document.body) _openers.set(this, opener);
      return origShowModal.apply(this, args);
    };
  }

  document.addEventListener(
    'close',
    (ev) => {
      const dlg = ev.target;
      if (!(dlg instanceof HTMLElement) || dlg.tagName !== 'DIALOG') return;
      const opener = _openers.get(dlg);
      if (opener) {
        _openers.delete(dlg);
        queueMicrotask(() => _restoreFocus(opener));
      }
    },
    true
  );
}
