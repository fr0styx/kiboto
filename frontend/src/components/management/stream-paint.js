/**
 * Drawing a streamed answer at most every 100 ms (A11-PERF-9). Kib's reply arrives a token at a time;
 * drawing the whole reply again for each one re-read the text from the start and made the page measure
 * itself for every token (a phone spent up to a third of its time on it). The first token is drawn at
 * once, so the answer starts showing as soon as it starts; the next ones are drawn together, ten times a
 * second at most.
 */

export const PAINT_EVERY_MS = 100;

/**
 * @param {() => void} paint draws what has arrived so far
 * @param {() => number} [now] the clock (tests)
 * @returns {{queue: () => void, flush: () => void, cancel: () => void}} queue: something new arrived;
 *   flush: draw now what waits; cancel: forget what waits (the element it would draw into is gone)
 */
export function framePainter(paint, now = () => Date.now()) {
  let last = -Infinity;
  /** @type {ReturnType<typeof setTimeout> | null} */
  let waiting = null;
  const run = () => {
    if (waiting) clearTimeout(waiting);
    waiting = null;
    last = now();
    paint();
  };
  return {
    queue() {
      if (waiting) return;
      const wait = PAINT_EVERY_MS - (now() - last);
      if (wait <= 0) run();
      else waiting = setTimeout(run, wait);
    },
    flush() {
      if (waiting) run();
    },
    cancel() {
      if (waiting) clearTimeout(waiting);
      waiting = null;
    },
  };
}

/** Adds streamed thinking text to `el` as it comes: text, with a line break element for each new line
 *  (as escaping the whole text and replacing it showed it), without touching what is there. */
export function appendLines(/** @type {HTMLElement} */ el, /** @type {string} */ text) {
  const parts = text.split('\n');
  parts.forEach((part, i) => {
    if (i) el.appendChild(document.createElement('br'));
    if (part) el.appendChild(document.createTextNode(part));
  });
}
