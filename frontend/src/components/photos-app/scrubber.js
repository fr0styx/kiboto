// Photos' date scrubber: a slim rail on the right edge of the timeline with the years down it, the year
// shown at the top in accent. It widens on hover or drag, a label with the month and year follows the pointer, and dragging or clicking
// jumps there. It is a slider for the keyboard (up/down a month, Page Up/Down a year, Home/End) and
// is built from the months' counts alone, so it never waits for a thumbnail. On a phone it is a grab
// tab that shows the month while dragging (photos-app-lazy.css).
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** @typedef {{key: string, top: number, height: number}} Place  a month and where it sits in the timeline */

const MIN_GAP = 18; // year labels never closer than this (px on the rail)

/**
 * The year labels on a rail `rail` px tall for months laid out over `total` px: the first month of
 * each year, a label left out when it would sit closer than MIN_GAP to the one kept before it.
 * @param {Place[]} months @param {number} total @param {number} rail
 * @returns {{year: string, y: number, i: number}[]}
 */
export function yearMarks(months, total, rail, gap = MIN_GAP) {
  /** @type {{year: string, y: number, i: number}[]} */ const out = [];
  let last = -Infinity;
  let year = null;
  months.forEach((m, i) => {
    const y = m.key.slice(0, 4);
    if (y === year) return;
    year = y;
    const at = total > 0 ? (m.top / total) * rail : 0;
    if (at - last < gap || at > rail - 8) return;
    out.push({ year: y, y: Math.round(at), i });
    last = at;
  });
  return out;
}

/**
 * The month a key moves to from month `i`: up/down one month, Page Up/Down to the same place in the
 * year before or after (the nearest month there), Home/End the first and last. null for other keys.
 * @param {string} key @param {number} i @param {string[]} keys the months' keys ("2026-10"), in the timeline's order
 */
export function scrubKey(key, i, keys) {
  const last = keys.length - 1;
  if (last < 0) return null;
  if (key === 'ArrowUp' || key === 'ArrowLeft') return Math.max(0, i - 1);
  if (key === 'ArrowDown' || key === 'ArrowRight') return Math.min(last, i + 1);
  if (key === 'Home') return 0;
  if (key === 'End') return last;
  if (key !== 'PageUp' && key !== 'PageDown') return null;
  const step = key === 'PageUp' ? -1 : 1;
  const year = keys[i]?.slice(0, 4);
  let j = i;
  while (j >= 0 && j <= last && keys[j].slice(0, 4) === year) j += step;
  if (j < 0) return 0;
  if (j > last) return last;
  // the year before or after: the month there nearest to this one
  const target = keys[j].slice(0, 4);
  const month = Number(keys[i].slice(5, 7));
  const off = (/** @type {number} */ k) => Math.abs(Number(keys[k].slice(5, 7)) - month);
  let best = j;
  for (let k = j; k >= 0 && k <= last && keys[k].slice(0, 4) === target; k += step) if (off(k) < off(best)) best = k;
  return best;
}

/** The rail's markup, empty until mounted. */
export function scrubberHtml() {
  return html`<div class="pa-scrub" role="slider" tabindex="0" aria-orientation="vertical" data-pa-rail
      data-i18n-aria-label="photos.scrub" aria-label="${t('photos.scrub', 'Jump to a date')}" aria-valuemin="0" aria-valuemax="0" aria-valuenow="0">
    <span class="pa-scrub-years" aria-hidden="true" data-pa-years></span>
    <span class="pa-scrub-thumb" aria-hidden="true" data-pa-thumb></span>
    <span class="pa-scrub-bubble" aria-hidden="true" data-pa-bubble hidden></span>
  </div>`;
}

/**
 * Puts the scrubber to work in `host`.
 * @param {HTMLElement} host
 * @param {{months: () => Place[], total: () => number, title: (key: string) => string,
 *   jump: (y: number) => void, toMonth: (i: number) => void, signal: AbortSignal}} api
 */
export function mountScrubber(host, api) {
  host.innerHTML = String(scrubberHtml());
  const rail = /** @type {HTMLElement} */ (host.querySelector('[data-pa-rail]'));
  const years = /** @type {HTMLElement} */ (host.querySelector('[data-pa-years]'));
  const thumb = /** @type {HTMLElement} */ (host.querySelector('[data-pa-thumb]'));
  const bubble = /** @type {HTMLElement} */ (host.querySelector('[data-pa-bubble]'));
  const opts = { signal: api.signal };
  thumb.style.top = '0';
  bubble.style.top = '0';
  let railHeight = rail.clientHeight || 0;
  const ro =
    typeof ResizeObserver === 'function'
      ? new ResizeObserver((entries) => {
          const h = entries[0]?.contentRect?.height || rail.clientHeight || 0;
          if (h > 0) railHeight = h;
        })
      : null;
  ro?.observe(rail);
  const height = () => {
    if (railHeight > 0) return railHeight;
    const h = rail.clientHeight;
    if (h > 0) railHeight = h;
    return railHeight || 400;
  };
  let now = 0;
  let dragging = false;
  let dragTop = /** @type {number | null} */ (null);
  let activePointerId = /** @type {number | null} */ (null);
  let lastYear = /** @type {string | null} */ (null);
  let moveRaf = 0;
  let pendingClientY = 0;
  let hasPendingMove = false;
  const cancelMoveRaf = () => {
    if (moveRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(moveRaf);
    moveRaf = 0;
  };
  api.signal.addEventListener(
    'abort',
    () => {
      ro?.disconnect();
      cancelMoveRaf();
      dragging = false;
      dragTop = null;
    },
    { once: true }
  );

  const monthAt = (/** @type {number} */ y) => {
    const list = api.months();
    let i = 0;
    while (i < list.length - 1 && list[i + 1].top <= y) i++;
    return i;
  };
  const yAt = (/** @type {number} */ clientY) => {
    const top = dragTop !== null ? dragTop : rail.getBoundingClientRect().top;
    return Math.min(Math.max(clientY - top, 0), height());
  };
  const show = (/** @type {number} */ y) => {
    const list = api.months();
    const at = (y / height()) * api.total();
    const m = list[monthAt(at)];
    if (!m) return at;
    bubble.textContent = api.title(m.key);
    bubble.style.transform = `translate3d(0, ${Math.round(y)}px, 0) translateY(-50%)`;
    bubble.hidden = false;
    return at;
  };
  const dragAt = (/** @type {number} */ clientY) => {
    api.jump(show(yAt(clientY)));
  };

  rail.addEventListener(
    'pointerdown',
    (e) => {
      cancelMoveRaf();
      dragging = true;
      hasPendingMove = false;
      activePointerId = e.pointerId !== undefined ? e.pointerId : null;
      dragTop = rail.getBoundingClientRect().top;
      rail.classList.add('is-dragging');
      try {
        if (activePointerId !== null) rail.setPointerCapture?.(activePointerId);
      } catch (_) {}
      dragAt(e.clientY);
      e.preventDefault();
    },
    opts
  );
  rail.addEventListener(
    'pointermove',
    (e) => {
      pendingClientY = e.clientY;
      hasPendingMove = true;
      if (moveRaf) return;
      const run = () => {
        moveRaf = 0;
        if (api.signal.aborted || !hasPendingMove) return;
        hasPendingMove = false;
        if (dragging) dragAt(pendingClientY);
        else show(yAt(pendingClientY));
      };
      if (typeof requestAnimationFrame === 'function') moveRaf = requestAnimationFrame(run);
      else run();
    },
    opts
  );
  const end = (/** @type {Event} */ e) => {
    cancelMoveRaf();
    const shouldFlush = dragging && hasPendingMove && e?.type !== 'pointercancel' && e?.type !== 'blur';
    hasPendingMove = false;
    if (shouldFlush) dragAt(pendingClientY);
    const pid = activePointerId;
    activePointerId = null;
    dragging = false;
    dragTop = null;
    try {
      if (pid !== null) rail.releasePointerCapture?.(pid);
    } catch (_) {}
    rail.classList.remove('is-dragging');
    bubble.hidden = true;
  };
  rail.addEventListener('pointerup', end, opts);
  rail.addEventListener('pointercancel', end, opts);
  rail.addEventListener('lostpointercapture', end, opts);
  rail.addEventListener('pointerleave', (e) => !dragging && end(e), opts);
  window.addEventListener('blur', (e) => dragging && end(e), opts);
  rail.addEventListener(
    'keydown',
    (e) => {
      const to = scrubKey(
        e.key,
        now,
        api.months().map((m) => m.key)
      );
      if (to === null) return;
      e.preventDefault();
      api.toMonth(to);
    },
    opts
  );

  return {
    /** Draws the year labels again (the months' places changed). */
    marks() {
      const list = api.months();
      lastYear = null;
      rail.setAttribute('aria-valuemax', String(Math.max(0, list.length - 1)));
      years.innerHTML = String(
        html`${yearMarks(list, api.total(), height()).map(
          (m) =>
            html`<span class="pa-scrub-year" data-y="${m.y}" data-year="${m.year}">${m.year || t('photos.no_date', 'No date')}</span>`
        )}`
      );
      years.querySelectorAll('[data-y]').forEach((el) => {
        /** @type {HTMLElement} */ (el).style.top = `${/** @type {HTMLElement} */ (el).dataset.y}px`;
      });
    },
    /** The month shown at the top is month i, the view's top at y of the timeline's total. */
    at(/** @type {number} */ i, /** @type {number} */ y) {
      const list = api.months();
      now = i;
      const m = list[i];
      rail.setAttribute('aria-valuenow', String(i));
      if (m) rail.setAttribute('aria-valuetext', api.title(m.key));
      const year = m ? m.key.slice(0, 4) : '';
      if (year !== lastYear) {
        lastYear = year;
        years.querySelectorAll('[data-year]').forEach((el) => {
          el.classList.toggle('is-now', /** @type {HTMLElement} */ (el).dataset.year === year);
        });
      }
      const total = api.total();
      thumb.style.transform = `translate3d(0, ${Math.round(total > 0 ? (y / total) * height() : 0)}px, 0)`;
    },
  };
}
