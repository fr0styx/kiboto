// Which sidebar entry stands for the open page (SET-12).
// A page with tabs can have an entry per tab ("Users" and "Backup" are tabs of one page). Only
// opening a page chose the entry, so a click on the Users tab left "Settings" highlighted.
import { markCurrent } from '../tab-a11y.js';
import { NO_ACCESS } from '../../hide-marks.js';

const ENTRIES = '.mgmt-sidebar-item';

/** The entry of a page: the one for its tab when there is one, else the page's own. */
export function entryFor(sectionId, paneId, root = document) {
  const items = Array.from(root.querySelectorAll(ENTRIES));
  const el = /** @param {Element} b */ (b) => /** @type {HTMLElement} */ (b);
  // an entry may stand for more panes than the one it opens (Front panel: the screen, light and copy
  // button tabs, setcv-e)
  const also = (b, id) => (el(b).dataset.mgmtAlso || '').split(' ').includes(id);
  const ofPane = (id) =>
    id ? items.find((b) => el(b).dataset.mgmtPane === id) || items.find((b) => also(b, id)) : undefined;
  return (
    ofPane(paneId) ||
    holderEntry(paneId, ofPane, root) ||
    items.find((b) => el(b).dataset.mgmtTarget === sectionId && !el(b).dataset.mgmtPane) ||
    null
  );
}

/** A part of a page (the pools on Drives and pools, setui-b; a card of one of Backup's pages, setcv-e):
 *  the entry of the nearest part, page or pane around it that has one. */
function holderEntry(paneId, ofPane, root) {
  for (
    let n = paneId && root.getElementById ? root.getElementById(paneId)?.parentElement : null;
    n;
    n = n.parentElement
  ) {
    const hit = n.id ? ofPane(n.id) : undefined;
    if (hit) return hit;
  }
  return undefined;
}

/** Highlights the entry of the open page and returns it. */
export function highlightEntry(sectionId, paneId, root = document) {
  const current = entryFor(sectionId, paneId, root);
  const items = root.querySelectorAll(ENTRIES);
  markCurrent(items, (b) => b === current);
  items.forEach((b) => b.classList.toggle('active', b === current));
  return current;
}

/** Whether this person's rights hide the page: it is then not opened, whatever asked for it
 *  (a link, an alert, the page remembered from before a reload). */
export function mayNotOpen(sectionId, paneId, root = document) {
  return Boolean(entryFor(sectionId, paneId, root)?.hasAttribute(NO_ACCESS));
}

/** Where Settings opens for someone whose rights hide the Overview: their first entry in the sidebar
 *  (kidview); null while the Overview is theirs. */
export function homeEntry(root = document) {
  const overview = root.querySelector(`${ENTRIES}[data-mgmt-target="management-hub-view"]`);
  if (!overview?.hasAttribute(NO_ACCESS)) return null;
  const items = /** @type {HTMLElement[]} */ (Array.from(root.querySelectorAll(ENTRIES)));
  return items.find((b) => b !== overview && !b.hidden && b.dataset.mgmtTarget && !b.dataset.mgmtAction) || null;
}
