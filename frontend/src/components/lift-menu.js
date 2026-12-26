/**
 * Lifts a menu that is drawn inside a card into the browser's top layer (a manual popover), so a
 * card, a list or a window that clips its overflow no longer cuts it off (a machine's "⋯" showed
 * two of its items). The menu stays in its place in the page, so its keys, clicks and the theme's
 * colours work as before; only where it is drawn changes. It keeps the side and the width the
 * stylesheet gives it next to its button, opens above the button when there is no room below, stays
 * inside the screen, follows its button when the list under it scrolls, and closes once the button
 * has scrolled out of sight. Where the browser has no popovers the menu stays as the stylesheet
 * draws it.
 */

const EDGE = 8; // the least room kept between a lifted menu and the screen's edges
const GAP = 4; // between the button and its menu

/**
 * Where a lifted menu goes: the side and width it had in its card (`want`), below its button when
 * it fits, else above, else on the roomier side with a scrollbar; always inside the screen.
 * @param {{ left: number, width: number }} want
 * @param {{ top: number, bottom: number }} anchor the button
 * @param {number} height the menu's full height
 * @param {number} vw the screen's width
 * @param {number} vh the screen's height
 * @returns {{ left: number, top: number, width: number, maxHeight: number }} maxHeight 0: no limit
 */
export function menuPlace(want, anchor, height, vw, vh) {
  const width = Math.max(0, Math.min(want.width, vw - 2 * EDGE));
  const left = Math.max(EDGE, Math.min(want.left, vw - width - EDGE));
  const below = vh - EDGE - (anchor.bottom + GAP);
  const above = anchor.top - GAP - EDGE;
  if (height <= below) return { left, width, top: anchor.bottom + GAP, maxHeight: 0 };
  if (height <= above) return { left, width, top: anchor.top - GAP - height, maxHeight: 0 };
  if (Math.max(below, above) < 120) return { left, width, top: EDGE, maxHeight: Math.max(0, vh - 2 * EDGE) };
  return below >= above
    ? { left, width, top: anchor.bottom + GAP, maxHeight: below }
    : { left, width, top: EDGE, maxHeight: above };
}

/** @typedef {{ btn: HTMLElement, dx: number, width: number, close: () => unknown }} Lifted */
/** @type {Map<HTMLElement, Lifted>} */
const lifted = new Map();
const PROPS = [
  'position',
  'margin',
  'right',
  'bottom',
  'left',
  'top',
  'width',
  'min-width',
  'max-height',
  'overflow-y',
  'color',
];

function place(/** @type {HTMLElement} */ menu, /** @type {Lifted} */ l) {
  const anchor = l.btn.getBoundingClientRect();
  const vw = window.innerWidth;
  menu.style.removeProperty('max-height');
  menu.style.width = `${Math.round(Math.max(0, Math.min(l.width, vw - 2 * EDGE)))}px`; // before its height is read
  const p = menuPlace({ left: anchor.left + l.dx, width: l.width }, anchor, menu.scrollHeight, vw, window.innerHeight);
  menu.style.left = `${Math.round(p.left)}px`;
  menu.style.top = `${Math.round(p.top)}px`;
  if (p.maxHeight) menu.style.maxHeight = `${Math.floor(p.maxHeight)}px`;
}

/** True while the button can be seen inside every box around it that clips (a scrolled list). */
export function inSight(/** @type {HTMLElement} */ btn) {
  if (!btn.isConnected) return false;
  const r = btn.getBoundingClientRect();
  if (!r.width || !r.height) return false;
  const x = (r.left + r.right) / 2;
  const y = (r.top + r.bottom) / 2;
  for (let el = btn.parentElement; el && el !== document.body; el = el.parentElement) {
    if (getComputedStyle(el).overflow === 'visible') continue;
    const c = el.getBoundingClientRect();
    if (x < c.left || x > c.right || y < c.top || y > c.bottom) return false;
  }
  return true;
}

let listening = false;
let followRaf = 0;
/** @type {Set<EventTarget | null>} */
const scrollTargets = new Set();
let sawNonScroll = false;

function detachListeners() {
  if (followRaf && typeof cancelAnimationFrame === 'function') {
    cancelAnimationFrame(followRaf);
    followRaf = 0;
  }
  scrollTargets.clear();
  sawNonScroll = false;
  if (!listening) return;
  listening = false;
  document.removeEventListener('scroll', scheduleFollow, true);
  window.removeEventListener('resize', scheduleFollow);
}

/** Scrolling under a lifted menu or a new screen size: it follows its button, or closes. */
function flushFollow() {
  followRaf = 0;
  const onlyScroll = !sawNonScroll && scrollTargets.size > 0;
  const targets = onlyScroll ? [...scrollTargets] : [];
  scrollTargets.clear();
  sawNonScroll = false;
  for (const [menu, l] of [...lifted]) {
    if (!menu.isConnected) {
      lifted.delete(menu);
      continue;
    }
    if (onlyScroll && targets.every((t) => t instanceof Node && menu.contains(t))) continue;
    if (inSight(l.btn)) place(menu, l);
    else l.close();
  }
  if (lifted.size === 0) detachListeners();
}

function scheduleFollow(/** @type {Event} */ e) {
  if (lifted.size === 0) {
    detachListeners();
    return;
  }
  if (e.type === 'scroll') scrollTargets.add(e.target);
  else sawNonScroll = true;
  if (followRaf) return;
  if (typeof requestAnimationFrame === 'function') followRaf = requestAnimationFrame(flushFollow);
  else flushFollow();
}

/**
 * Lifts an open menu (already shown where the stylesheet puts it) next to its button.
 * @param {HTMLElement} menu
 * @param {HTMLElement} btn the button it opens from
 * @param {() => unknown} close how its owner closes it (when its button scrolls out of sight)
 * @returns {boolean} false where the browser has no popovers or the menu has left the page
 */
export function liftMenu(menu, btn, close) {
  if (typeof menu.showPopover !== 'function' || !menu.isConnected) return false;
  const want = menu.getBoundingClientRect(); // the side and width the stylesheet gives it
  const anchor = btn.getBoundingClientRect();
  if (!menu.hasAttribute('popover')) menu.setAttribute('popover', 'manual');
  try {
    menu.showPopover();
  } catch {
    return false; // already open
  }
  const s = menu.style;
  s.position = 'fixed';
  s.margin = '0';
  s.right = 'auto';
  s.bottom = 'auto';
  s.minWidth = '0';
  s.overflowY = 'auto';
  s.color = 'inherit'; // not the popover's own default colour
  const l = { btn, dx: want.left - anchor.left, width: want.width, close };
  lifted.set(menu, l);
  place(menu, l);
  if (!listening) {
    listening = true;
    document.addEventListener('scroll', scheduleFollow, { capture: true, passive: true });
    window.addEventListener('resize', scheduleFollow, { passive: true });
  }
  return true;
}

/** Puts a lifted menu back into its card (before it is hidden or taken out). */
export function dropMenu(/** @type {HTMLElement} */ menu) {
  if (!lifted.delete(menu)) return;
  try {
    menu.hidePopover();
  } catch {
    /* closed already: it left the page */
  }
  for (const k of PROPS) menu.style.removeProperty(k);
  if (lifted.size === 0) detachListeners();
}
