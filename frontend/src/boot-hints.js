// What the first frame of a refresh needs before any module has run (instant refresh): where the desktop
// icons were drawn, the icons this person's rights hide, and which top-bar buttons show. The head
// script in index.html reads it before the first paint, for the person whose desktop this browser
// holds (kiboto_desktop_owner) and, for the icons, the same window size. Layout facts only, never a
// reading; a value that is wrong for a moment is put right by the code that decides it, as before.

import { KibotoEventBus } from './event-bus.js';

const STORE = 'kiboto_boot_hints'; // gitleaks:allow (a storage key name)
const OWNER = 'kiboto_desktop_owner'; // gitleaks:allow (a storage key name)

/** @returns {Storage | null} */
function store() {
  try {
    return globalThis.localStorage || null;
  } catch {
    return null;
  }
}

/** The hints kept for the person this browser holds now ({} for anyone else, or none). */
export function readHints() {
  const s = store();
  try {
    const owner = s?.getItem(OWNER);
    const h = JSON.parse(s?.getItem(STORE) || 'null');
    return owner && h && typeof h === 'object' && h.u === owner ? h : {};
  } catch {
    return {};
  }
}

function write(change) {
  const s = store();
  const owner = s?.getItem(OWNER);
  if (!s || !owner) return;
  const was = readHints();
  const next = { ...was, ...change, u: owner };
  const text = JSON.stringify(next);
  if (text === JSON.stringify({ ...was, u: owner })) return;
  try {
    s.setItem(STORE, text);
  } catch {
    /* storage full or off: the next refresh draws from the defaults */
  }
}

/** A top-bar part (hw: the Hardware button, ups: the UPS pill) shows or not: the head script shows it
 *  from the start of the next refresh, until the code that decides it does. Lazy modules say so with
 *  the boot:shown event, so they need not import this first-load module. */
export function noteShown(name, shown) {
  const on = (readHints().on || []).filter((/** @type {string} */ n) => n !== name);
  write({ on: shown ? [...on, name].sort() : on });
}
/** The drawn height of a part whose size follows the machine (the drive temperatures grid). */
export function noteTall(id, px) {
  write({ tall: { ...readHints().tall, [id]: px } });
}

KibotoEventBus.on('boot:tall', (/** @type {{id: string, px: number}} */ e) => noteTall(e.id, e.px));
KibotoEventBus.on('boot:shown', (/** @type {{name: string, shown: boolean}} */ e) => noteShown(e.name, e.shown));

/** Where the desktop icons are drawn at this window size, and the ones hidden from this person. */
export function noteIcons(at, hide) {
  write({ w: globalThis.innerWidth, h: globalThis.innerHeight, at, hide: [...hide].sort() });
}
