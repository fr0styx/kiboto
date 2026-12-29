/**
 * The keyboard's place in a list that is drawn anew (services-page.js, services-log.js): the button that had
 * the focus is found again by what it does, a line of the log by its time; else the list itself has it.
 */
const KEYS = ['data-svl-do', 'data-svl-restart', 'data-svl-log', 'data-svl-at'];
/** A button that another one takes the place of. */
const NOW_IS = { busiest: 'whole', whole: 'busiest' };

/** Where the keyboard is inside `box`; null when it is elsewhere. */
export function placeIn(box) {
  const el = document.activeElement;
  if (!el || !box.contains(el)) return null;
  const key = KEYS.find((k) => el.hasAttribute(k));
  if (!key) return { find: [] };
  const value = el.getAttribute(key) || '';
  return { find: [value, NOW_IS[value]].filter(Boolean).map((v) => `[${key}="${CSS.escape(v)}"]`) };
}

/** Gives the keyboard back, unless the person went on to something else meanwhile (`anyway`: where it is goes). */
export function backTo(box, place, anyway = false) {
  if (!place || !box) return;
  const now = document.activeElement;
  if (!anyway && now && now !== document.body && now !== box) return;
  const same = place.find
    .map((sel) => /** @type {HTMLButtonElement | null} */ (box.querySelector(sel)))
    .find((el) => el && !el.disabled);
  if (!same) box.tabIndex = -1;
  (same || box).focus({ preventScroll: true });
}

/** Draws `box` anew with the keyboard where it was. */
export function redraw(box, draw) {
  const place = placeIn(box);
  draw();
  backTo(box, place);
}
