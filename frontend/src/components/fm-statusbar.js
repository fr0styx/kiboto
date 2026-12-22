/**
 * The status bar under Files' list (filesui-b): "24 items · 3 selected · 412 MB", the free space of
 * the place the folder is in ("My files: 162 GB free", from the last reading: nothing is woken),
 * and room for the transfers that run now (fm-transfer-tray.js).
 */
import { t } from '../i18n.js';
import { formatBytes } from '../format.js';
import { freeText, placeOf } from './fm-places.js';
import { iconSize, saveFilesView } from './fm-view-prefs.js';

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

/** Sets the icon view's tile size on the window (the list and compact views keep their rows). */
export function applyIconSize(fm, size = fm.iconSize) {
  fm.iconSize = iconSize(size);
  fm.windowEl?.style.setProperty('--fm-icon-size', `${fm.iconSize}px`);
  const slider = /** @type {HTMLInputElement | null} */ (fm.statusBar?.querySelector('.fm-size-slider'));
  if (slider && Number(slider.value) !== fm.iconSize) slider.value = String(fm.iconSize);
  return fm.iconSize;
}

/**
 * The status bar's size slider (shown in the icon view): the tiles grow and shrink as it moves, and
 * the size is kept with the person's view when it is let go.
 * @param {any} fm
 * @param {AbortSignal} [signal]
 */
export function installSizeSlider(fm, signal) {
  const slider = /** @type {HTMLInputElement | null} */ (fm.statusBar?.querySelector('.fm-size-slider'));
  applyIconSize(fm);
  if (!slider) return;
  const opts = signal ? { signal } : undefined;
  slider.addEventListener('input', () => applyIconSize(fm, slider.value), opts);
  slider.addEventListener(
    'change',
    () => saveFilesView({ ...fm.filesView(), icon_size: applyIconSize(fm, slider.value) }),
    opts
  );
}

/** Fills the window's status bar; hidden on Home, where there is no folder to count. */
export function renderStatus(fm) {
  const bar = /** @type {HTMLElement | null} */ (fm.statusBar);
  if (!bar) return;
  const count = bar.querySelector('.fm-status-count');
  const space = bar.querySelector('.fm-status-space');
  const listed = (fm.fileList || []).filter((f) => f.name !== '..').length;
  // the server's total counts the ".." row it lists first; the status bar counts items only
  const up = (fm.allEntries || []).some((/** @type {any} */ f) => f?.name === '..') ? 1 : 0;
  const total = fm.isSearching ? listed : Math.max(listed, (Number(fm.total) || 0) - up);
  if (count)
    count.textContent = fm.atHome
      ? ''
      : fm.locked && !total
        ? t('fmstat.locked', 'Nothing to show while it is locked')
        : countText({ total, selected: fm.selectedPaths.size, bytes: selectedBytes(fm) });
  if (space) space.textContent = fm.atHome ? '' : spaceText(fm.currentPath);
}
