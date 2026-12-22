/**
 * Places in the player's controls that other modules fill: "together" (Watch together), "cast"
 * (Cast to a TV) and "pickers" (the browser's own AirPlay or Remote Playback). The player leaves an
 * empty, hidden slot for each; a module that offers the feature registers a filler, which gets the
 * slot and the player's small API when a player opens (or at once, for players already open). Without a filler the slot stays hidden, so the player looks as before.
 *
 *   import { registerPlayerSlot } from './player/slots.js';
 *   registerPlayerSlot('cast', (slot, player) => {
 *     slot.append(castButton());             // the slot is shown once filled
 *     return () => {};                       // optional: undone when the player closes
 *   });
 *
 * player: {path, name, kind, media, root, now(), duration(), seekTo(s), playing(), play(), pause(), announce(text),
 *          useSource(url|null, at)}
 */
export const SLOTS = ['together', 'cast', 'pickers'];

/** @type {Map<string, (slot: HTMLElement, player: any) => (void | (() => void))>} */
const _fillers = new Map();
/** @type {Set<{root: HTMLElement, player: any, undo: Array<() => void>}>} */
const _open = new Set();

function fill(entry, name) {
  const slot = /** @type {HTMLElement | null} */ (entry.root.querySelector(`[data-kbp-slot="${name}"]`));
  const filler = _fillers.get(name);
  if (!slot || !filler || slot.dataset.filled) return;
  try {
    const undo = filler(slot, entry.player);
    slot.dataset.filled = '1';
    slot.hidden = !slot.hasChildNodes(); // a filler may decline (Watch together for a song)
    if (typeof undo === 'function') entry.undo.push(undo);
  } catch (err) {
    console.warn(`The player's ${name} button could not be added:`, err);
  }
}

/** A module offers a feature in every player; returns a function that takes it away from new players. */
export function registerPlayerSlot(name, filler) {
  if (!SLOTS.includes(name) || typeof filler !== 'function') return () => {};
  _fillers.set(name, filler);
  _open.forEach((entry) => fill(entry, name));
  return () => {
    if (_fillers.get(name) === filler) _fillers.delete(name);
  };
}

/** The player opened: fill its slots. Returns what the player calls when it closes. */
export function attachSlots(root, player) {
  const entry = { root, player, undo: [] };
  _open.add(entry);
  SLOTS.forEach((name) => fill(entry, name));
  return () => {
    _open.delete(entry);
    entry.undo.forEach((fn) => {
      try {
        fn();
      } catch (err) {
        console.warn('A player button could not be removed:', err);
      }
    });
  };
}

/** The empty slots' markup (ui.js puts it among the controls). */
export function slotMarkup() {
  return SLOTS.map((n) => `<span class="kbp-slot" data-kbp-slot="${n}" hidden></span>`).join('');
}
