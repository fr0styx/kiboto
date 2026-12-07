// The desktop's icon grid: one icon box and one gap, so an icon beside another sits as far from it as
// an icon above or below. Every placement reads it from here: the first layout, Align to grid, Sort
// by name, a drop on another icon, a free spot for a new icon or shortcut, and saved spots.

/** The icon box: .chassis-desktop-icon in styles/05-studio-stage.css (width and height). */
export const ICON_W = 136;
export const ICON_H = 92;
/** The gap between two icons, sideways and down alike. */
export const ICON_GAP = 20;
export const PITCH_X = ICON_W + ICON_GAP;
export const PITCH_Y = ICON_H + ICON_GAP;
/** The first slot: the left edge of the screen and the bottom of the top bar. */
export const ORIGIN_X = 24;
export const ORIGIN_Y = 77;
/** Kept with the saved spots: the column pitch they were saved on. */
export const GRID_MARK = '@grid';
const UNMARKED_PITCH_X = 140; // spots saved before the mark was kept

export const colLeft = (col) => ORIGIN_X + col * PITCH_X;
export const rowTop = (row) => ORIGIN_Y + row * PITCH_Y;
export const colOf = (left, pitch = PITCH_X) => Math.max(0, Math.round((left - ORIGIN_X) / pitch));
export const rowOf = (top) => Math.max(0, Math.round((top - ORIGIN_Y) / PITCH_Y));

/** The grid slot nearest to a spot, inside a screen whose last top-left corner is maxLeft, maxTop. */
export function snapToGrid(left, top, maxLeft = Infinity, maxTop = Infinity) {
  const lastCol = Math.max(0, Math.floor((maxLeft - ORIGIN_X) / PITCH_X));
  const lastRow = Math.max(0, Math.floor((maxTop - ORIGIN_Y) / PITCH_Y));
  return { left: colLeft(Math.min(lastCol, colOf(left))), top: rowTop(Math.min(lastRow, rowOf(top))) };
}

/** Marks saved spots as being on this grid (before they are written). */
export function stampGrid(saved) {
  saved[GRID_MARK] = PITCH_X;
  return saved;
}

const isSpot = (v) => v && typeof v.left === 'number' && typeof v.top === 'number';

/** Spots saved on another column pitch, moved once onto this grid: each keeps its column and row
 *  (counted on the grid it was saved on), and two that land on one slot are parted down the column.
 *  Returns whether anything changed; the spots are changed in place. */
export function migrateSaved(saved) {
  const mark = saved[GRID_MARK];
  if (mark === PITCH_X) return false;
  const ids = Object.keys(saved).filter((id) => id !== GRID_MARK && isSpot(saved[id]));
  if (!ids.length) return false;
  const pitch = typeof mark === 'number' && mark > 0 ? mark : UNMARKED_PITCH_X;
  const taken = new Set();
  ids.forEach((id) => {
    const col = colOf(saved[id].left, pitch);
    let row = rowOf(saved[id].top);
    while (taken.has(`${col},${row}`)) row += 1;
    taken.add(`${col},${row}`);
    saved[id] = { left: colLeft(col), top: rowTop(row) };
  });
  stampGrid(saved);
  return true;
}
