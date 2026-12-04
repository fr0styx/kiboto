/**
 * Keyboard focus for the viewer: moved into it when it opens, kept inside it with Tab, and given
 * back to whatever opened it when it closes. Dialogs the viewer opens on top (rename, confirm,
 * the share link) live outside it and keep their own focus.
 */

const FOCUSABLE =
  'button:not([disabled]):not([hidden]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** @param {HTMLElement} root */
function focusables(root) {
  return /** @type {HTMLElement[]} */ (Array.from(root.querySelectorAll(FOCUSABLE))).filter(
    (el) => !el.closest('[hidden]') && el.getClientRects().length > 0 // drawn (also inside a fixed overlay)
  );
}

/**
 * @param {HTMLElement} overlay the viewer's overlay
 * @param {HTMLElement|null} first where focus goes when it opens
 * @returns {() => void} call on close: stops the trap and gives focus back
 */
export function holdFocus(overlay, first) {
  const opener = /** @type {HTMLElement|null} */ (
    document.activeElement instanceof HTMLElement ? document.activeElement : null
  );
  const onKey = (/** @type {KeyboardEvent} */ e) => {
    if (e.key !== 'Tab') return;
    const items = focusables(overlay);
    if (!items.length) return;
    const i = items.indexOf(/** @type {HTMLElement} */ (document.activeElement));
    e.preventDefault();
    const next = e.shiftKey ? (i <= 0 ? items.length - 1 : i - 1) : i === -1 || i === items.length - 1 ? 0 : i + 1;
    items[next].focus();
  };
  overlay.addEventListener('keydown', onKey);
  try {
    (first || overlay).focus({ preventScroll: true });
  } catch (_) {
    // an element that can't take focus: the overlay keeps it
  }
  return () => {
    overlay.removeEventListener('keydown', onKey);
    if (opener && opener.isConnected && opener !== document.body) {
      try {
        opener.focus({ preventScroll: true });
      } catch (_) {
        // the opener went away
      }
    }
  };
}

/** True when focus sits in another dialog opened over the viewer (rename, confirm, a menu sheet). */
export function focusInOtherDialog(/** @type {HTMLElement|null} */ overlay) {
  const a = document.activeElement;
  if (!a || !overlay || overlay.contains(a)) return false;
  return Boolean(
    a.closest('[role="dialog"], [role="alertdialog"], dialog, #confirm-toast-modal, .mobile-bottom-sheet')
  );
}
