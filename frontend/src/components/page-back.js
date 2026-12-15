// The phone's own Back inside a window (A11-UX-6): phone-shell.js calls the window's pageBack first
// and closes the window only when it says nothing was left to step back from. A window whose inner
// pages have an on-screen Back (a show in Videos, an album in Photos, a machine's page) presses that
// same button, so both Backs go the same step.

/** True when nothing hides the button: not itself, nor a part of the window it sits in. */
function shown(/** @type {HTMLElement} */ el) {
  if (el.closest('[hidden]') || /** @type {HTMLButtonElement} */ (el).disabled) return false;
  return typeof el.checkVisibility === 'function' ? el.checkVisibility() : true;
}

/**
 * Gives `win` a pageBack that presses its first shown on-screen Back (`selector`), after `first`
 * (a step the window takes itself, such as closing its own settings) has had its say.
 * @param {HTMLElement} win
 * @param {string} selector
 * @param {() => boolean} [first]
 */
export function pageBackByButton(win, selector, first) {
  /** @type {any} */ (win).pageBack = () => {
    if (first?.()) return true;
    const back = Array.from(win.querySelectorAll(selector)).find((el) => shown(/** @type {HTMLElement} */ (el)));
    if (!back) return false;
    /** @type {HTMLElement} */ (back).click();
    return true;
  };
}
