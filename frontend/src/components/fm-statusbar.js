/**
 * The status bar under Files' list (filesui-b): "24 items · 3 selected · 412 MB", the free space of
 * the place the folder is in ("My files: 162 GB free", from the last reading: nothing is woken),
 * and room for the transfers that run now (fm-transfer-tray.js).
 */
import { t } from '../i18n.js';
import { formatBytes } from '../format.js';
import { freeText, placeOf } from './fm-places.js';

/**
 * The counts in words: the items in the folder, then what is selected and its size.
 * @param {{ total: number, selected: number, bytes: number }} n
 */
export function countText({ total, selected, bytes }) {
  const parts = [t('fmstat.items', '{n, plural, one {# item} other {# items}}', { n: Math.max(0, total || 0) })];
  if (selected > 0) parts.push(t('fmstat.selected', '{n} selected', { n: selected }));
  if (selected > 0 && bytes > 0) parts.push(formatBytes(bytes));
  return parts.join(' · ');
}

/** "My files: 162 GB free" for the place `path` is in, or '' when its space was never read. */
export function spaceText(path) {
  const place = placeOf(path);
  const free = place ? freeText(place.place) : '';
  return free ? t('fmstat.space', '{place}: {free}', { place: place?.name || '', free }) : '';
}

/** What the selected files weigh together (folders count once their size is known elsewhere). */
export function selectedBytes(fm) {
  let bytes = 0;
  for (const f of fm.fileList || []) {
    if (fm.selectedPaths.has(f.path) && !f.is_dir && typeof f.size === 'number') bytes += f.size;
  }
  return bytes;
}

/** Fills the window's status bar; hidden on Home, where there is no folder to count. */
export function renderStatus(fm) {
  const bar = /** @type {HTMLElement | null} */ (fm.statusBar);
  if (!bar) return;
  const count = bar.querySelector('.fm-status-count');
  const space = bar.querySelector('.fm-status-space');
  const listed = (fm.fileList || []).filter((f) => f.name !== '..').length;
  const total = fm.isSearching ? listed : Math.max(listed, Number(fm.total) || 0);
  if (count)
    count.textContent = fm.atHome
      ? ''
      : countText({ total, selected: fm.selectedPaths.size, bytes: selectedBytes(fm) });
  if (space) space.textContent = fm.atHome ? '' : spaceText(fm.currentPath);
}
