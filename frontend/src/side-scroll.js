/**
 * A row that scrolls sideways says so. The row gets data-more="end", "start", "both" or "" and
 * the style sheet shows an arrow at the edge where more is hidden (61-touch.css). Kept current
 * while the row scrolls, changes size, or its buttons come and go.
 */

/** Which sides of a row hide more: 'end', 'start', 'both' or ''. */
export function sidesWithMore(row) {
  const max = row.scrollWidth - row.clientWidth;
  if (max <= 4) return '';
  const start = row.scrollLeft > 4;
  const end = max - row.scrollLeft > 4;
  if (start && end) return 'both';
  return end ? 'end' : 'start';
}

/** Watches a row; returns a function that stops watching. A row is watched once. */
export function watchSideScroll(row) {
  if (!row || row.dataset.sideWatch) return () => {};
  row.dataset.sideWatch = '1';
  // a row of buttons carries the arrow as one of its items; anything else (a wide table in a box)
  // gets it laid over its top corner
  if (!String(getComputedStyle(row).display).includes('flex')) row.dataset.moreBlock = '1';
  let sayRaf = 0;
  let stopped = false;
  const say = () => {
    sayRaf = 0;
    if (stopped) return;
    const more = sidesWithMore(row);
    if (row.dataset.more !== more) row.dataset.more = more;
  };
  const scheduleSay = () => {
    if (sayRaf || stopped) return;
    if (typeof requestAnimationFrame === 'function') sayRaf = requestAnimationFrame(say);
    else say();
  };
  row.addEventListener('scroll', scheduleSay, { passive: true });
  const sized = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(scheduleSay);
  // the row and each thing in it: a button shown by a switch elsewhere on the page changes size,
  // and with it how much there is to scroll, without anything changing in the row itself
  const follow = () => {
    sized?.observe(row);
    for (const child of row.children) sized?.observe(child);
  };
  follow();
  const changed = new MutationObserver(() => {
    follow();
    say();
  });
  changed.observe(row, {
    childList: true,
    subtree: true,
    characterData: true,
    attributes: true,
    attributeFilter: ['style', 'class', 'hidden'],
  });
  say();
  return () => {
    stopped = true;
    if (sayRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(sayRaf);
    sayRaf = 0;
    row.removeEventListener('scroll', scheduleSay);
    sized?.disconnect();
    changed.disconnect();
    delete row.dataset.sideWatch;
    delete row.dataset.more;
    delete row.dataset.moreBlock;
  };
}

/** The rows and boxes in Settings that scroll sideways on a narrow screen; the wide tables too (U7: a
 * phone showed a table cut off at its right edge with nothing saying it went on). */
export const SIDE_SCROLLERS =
  '.mgmt-inner-tabs, .srep-box, .srep-box-2, #network-vlan-table-wrap, .kb-datatable-wrap, .users-table-wrap, [data-side-scroll]';

/** Watches every such row inside `root`, also those drawn later. Returns a function that stops looking for new ones. */
export function watchSideScrollIn(root, selector = SIDE_SCROLLERS) {
  if (!root) return () => {};
  const look = () => {
    for (const row of root.querySelectorAll(selector)) watchSideScroll(row);
  };
  look();
  const added = new MutationObserver(look);
  added.observe(root, { childList: true, subtree: true });
  return () => added.disconnect();
}

/** The wide tables that become cards on a phone (U7): each row a card, each cell headed by its column. */
export const CARD_TABLES = '.kb-datatable-wrap > table, .users-table-wrap > table';

/** Gives each body cell its column's heading (data-label) and marks the table (data-cards); a
 * cell that spans columns (a "nothing here" row) gets none. Returns how many cells it labelled. */
export function labelCells(table) {
  const heads = [...table.querySelectorAll(':scope > thead > tr:first-child > th')].map((th) =>
    (th.textContent || '').replace(/\s+/g, ' ').trim()
  );
  if (!heads.length) return 0;
  table.dataset.cards = '';
  let n = 0;
  for (const row of table.querySelectorAll(':scope > tbody > tr')) {
    let col = 0;
    for (const cell of row.children) {
      const span = Number(cell.getAttribute('colspan')) || 1;
      const label = span === 1 ? heads[col] || '' : '';
      if (label) {
        if (cell.getAttribute('data-label') !== label) cell.setAttribute('data-label', label);
        n += 1;
      } else if (cell.hasAttribute('data-label')) cell.removeAttribute('data-label');
      col += span;
    }
  }
  return n;
}

/** Labels every such table inside `root` and keeps the labels current as rows are drawn or the
 * language changes. Returns a function that stops. */
export function watchTableCardsIn(root, selector = CARD_TABLES) {
  if (!root) return () => {};
  let queued = false;
  const look = () => {
    queued = false;
    for (const table of root.querySelectorAll(selector)) labelCells(/** @type {HTMLTableElement} */ (table));
  };
  look();
  const changed = new MutationObserver((records) => {
    // its own labels change attributes only; rows and headings drawn again change the children
    if (queued || !records.some((r) => r.type === 'childList' || r.type === 'characterData')) return;
    queued = true;
    queueMicrotask(look);
  });
  changed.observe(root, { childList: true, subtree: true, characterData: true });
  return () => changed.disconnect();
}
