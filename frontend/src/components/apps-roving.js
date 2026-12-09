/**
 * Installed's list by keyboard (appui-b, Apps problem 22): one Tab stop per app, the arrow keys
 * inside. Left and Right move between the app's own controls (its box, name, Open, main action,
 * "···"), Up and Down to the same control of the app above or below, Home and End to its first and
 * last. The control used last stays the app's Tab stop.
 */
const STOPS = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"])';

/** The app's controls a person can reach (not inside something hidden). */
export function stopsOf(row) {
  return /** @type {HTMLElement[]} */ ([...row.querySelectorAll(STOPS)]).filter(
    (el) => !el.closest('[hidden]') && (typeof el.checkVisibility !== 'function' || el.checkVisibility())
  );
}

/** Makes `el` its row's one Tab stop. */
function makeStop(row, el) {
  for (const s of stopsOf(row)) {
    s.tabIndex = s === el ? 0 : -1;
    if (s === el) s.dataset.roveOn = '1';
    else delete s.dataset.roveOn;
  }
}

/** After a render: each row keeps one Tab stop (the one used last, else its first control). */
export function rovingRows(root, rowSel) {
  for (const row of /** @type {NodeListOf<HTMLElement>} */ (root.querySelectorAll(rowSel))) {
    const stops = stopsOf(row);
    if (stops.length) makeStop(row, stops.find((s) => s.dataset.roveOn === '1') || stops[0]);
  }
}

function targetOf(e, root, rowSel, row, stops, i) {
  if (e.key === 'ArrowRight') return stops[i + 1];
  if (e.key === 'ArrowLeft') return stops[i - 1];
  if (e.key === 'Home') return stops[0];
  if (e.key === 'End') return stops[stops.length - 1];
  const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
  if (!step) return null;
  const rows = /** @type {HTMLElement[]} */ ([...root.querySelectorAll(rowSel)]).filter((r) => stopsOf(r).length);
  const next = rows[rows.indexOf(row) + step];
  if (!next) return null;
  const there = stopsOf(next);
  return there[Math.min(i, there.length - 1)];
}

/** Binds the arrow keys once on the list's root. */
export function bindRoving(root, rowSel) {
  if (!root || /** @type {any} */ (root)._apsRove) return;
  /** @type {any} */ (root)._apsRove = true;
  root.addEventListener('keydown', (e) => {
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || !(e.target instanceof HTMLElement)) return;
    const row = /** @type {HTMLElement | null} */ (e.target.closest(rowSel));
    if (!row || !root.contains(row)) return;
    const stops = stopsOf(row);
    const i = stops.indexOf(e.target);
    if (i < 0) return;
    const target = targetOf(e, root, rowSel, row, stops, i);
    if (!target) return;
    e.preventDefault();
    const to = /** @type {HTMLElement} */ (target.closest(rowSel));
    makeStop(to, target);
    target.focus();
  });
  root.addEventListener('focusin', (e) => {
    const row = e.target instanceof HTMLElement ? e.target.closest(rowSel) : null;
    if (row && stopsOf(/** @type {HTMLElement} */ (row)).includes(/** @type {HTMLElement} */ (e.target)))
      makeStop(/** @type {HTMLElement} */ (row), /** @type {HTMLElement} */ (e.target));
  });
}
