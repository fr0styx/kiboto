/**
 * A menu entry that names a card inside a longer page (You › Your data, Security › Company sign-in, a
 * search result) opens on that card: the cards above it, and the card itself, are drawn after the page
 * opens and would push it away again, so it stays at the top until they are, or until the person
 * scrolls or uses the page themselves.
 */
const WAIT_MS = 4000;
const USED = ['wheel', 'touchstart', 'pointerdown', 'keydown'];

/** The card being kept in view; a new page ends the last one's. */
let _stop = () => {};

/**
 * @param {Element} card what the entry names
 * @param {Element | null} pane the page's scroller
 * @returns {() => void} ends it
 */
export function landOn(card, pane) {
  _stop();
  const page = card.closest('.mgmt-detail-card') || card.parentElement;
  if (!pane || !page || typeof ResizeObserver !== 'function') return _stop;
  const watch = new ResizeObserver(() => {
    if (!card.isConnected) stop();
    else card.scrollIntoView({ block: 'start' });
  });
  const stop = () => {
    clearTimeout(timer);
    watch.disconnect();
    for (const used of USED) pane.removeEventListener(used, stop);
    if (_stop === stop) _stop = () => {};
  };
  const timer = setTimeout(stop, WAIT_MS);
  for (const used of USED) pane.addEventListener(used, stop, { passive: true });
  watch.observe(page);
  _stop = stop;
  return stop;
}

/** Ends the last page's watch: the next one opens at its own top. */
export const leaveCard = () => _stop();
