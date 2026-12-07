/** Desktop icons sit on one grid: the gap beside an icon is the gap below it, in the first layout,
 * after Align to grid, after Sort by name and when a drop on another icon moves it to a free slot.
 * Spots saved on the older, narrower grid move onto this one once, without two icons overlapping. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { KibotoEventBus } from '../event-bus.js';
import {
  ICON_W,
  ICON_H,
  ICON_GAP,
  PITCH_X,
  PITCH_Y,
  GRID_MARK,
  colLeft,
  rowTop,
  snapToGrid,
  migrateSaved,
  stampGrid,
} from '../components/dock/icon-grid.js';

const STORE = 'kiboto_desktop_icon_positions_v3';
const IDS = [
  'management-desktop-icon',
  'containers-desktop-icon',
  'vm-desktop-icon',
  'fm-desktop-icon',
  'rb-desktop-icon',
  'photos-desktop-icon',
  'videos-desktop-icon',
];
const spot = (id) => {
  const el = document.getElementById(id);
  return { left: parseInt(el.style.left, 10), top: parseInt(el.style.top, 10) };
};
const saved = () => JSON.parse(localStorage.getItem(STORE) || '{}');

function desktop(ids = IDS) {
  document.body.innerHTML = `<div id="desktop-icons-container">${ids
    .map((id) => `<div class="chassis-hero-box" id="${id}"><span class="icon-text">${id}</span></div>`)
    .join('')}</div>`;
}

/** The empty space between two icons that are neighbours on one row or in one column. */
function gaps(spots) {
  const across = [];
  const down = [];
  for (const a of spots) {
    for (const b of spots) {
      if (a.top === b.top && b.left > a.left && b.left - a.left <= PITCH_X) across.push(b.left - (a.left + ICON_W));
      if (a.left === b.left && b.top > a.top && b.top - a.top <= PITCH_Y) down.push(b.top - (a.top + ICON_H));
    }
  }
  return { across, down };
}

const overlap = (a, b) =>
  a.left < b.left + ICON_W && b.left < a.left + ICON_W && a.top < b.top + ICON_H && b.top < a.top + ICON_H;

// jsdom lays nothing out: an icon's box is where its left/top put it, at the size of the CSS box
function boxesFromStyle() {
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function () {
    const left = parseInt(this.style.left, 10) || 0;
    const top = parseInt(this.style.top, 10) || 0;
    return /** @type {DOMRect} */ ({
      left,
      top,
      width: ICON_W,
      height: ICON_H,
      right: left + ICON_W,
      bottom: top + ICON_H,
      x: left,
      y: top,
    });
  });
}

beforeEach(() => {
  localStorage.removeItem(STORE);
  Object.defineProperty(window, 'innerHeight', { value: 1000, configurable: true });
  Object.defineProperty(window, 'innerWidth', { value: 1600, configurable: true });
});
afterEach(() => vi.restoreAllMocks());

describe('the desktop icon grid', () => {
  it('has one gap, sideways and down, and the same box as the CSS', () => {
    expect(PITCH_X - ICON_W).toBe(ICON_GAP);
    expect(PITCH_Y - ICON_H).toBe(ICON_GAP);
    expect(PITCH_Y).toBe(112); // the column is as before
    const css = readFileSync(resolve(__dirname, '../styles/05-studio-stage.css'), 'utf8');
    const rule = css.match(/\.chassis-hero-box\.chassis-desktop-icon,[^{]*\{([^}]*)\}/)[1];
    expect(rule).toContain(`width: ${ICON_W}px;`);
    expect(rule).toContain(`height: ${ICON_H}px;`);
  });

  it('snaps a spot to the nearest slot inside the screen', () => {
    expect(snapToGrid(colLeft(2) + 40, rowTop(1) - 30)).toEqual({ left: colLeft(2), top: rowTop(1) });
    expect(snapToGrid(5000, 5000, colLeft(3) + 10, rowTop(4) + 10)).toEqual({ left: colLeft(3), top: rowTop(4) });
    expect(snapToGrid(0, 0)).toEqual({ left: colLeft(0), top: rowTop(0) });
  });

  it('spaces the first layout evenly sideways and down', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    desktop();
    initDraggableDesktopIcons();
    expect(spot('management-desktop-icon')).toEqual({ left: colLeft(0), top: rowTop(0) });
    expect(spot('photos-desktop-icon')).toEqual({ left: colLeft(1), top: rowTop(0) });
    const { across, down } = gaps(IDS.map(spot));
    expect(across.length).toBeGreaterThan(0);
    expect(down.length).toBeGreaterThan(0);
    for (const g of [...across, ...down]) expect(g).toBe(ICON_GAP);
    expect(saved()[GRID_MARK]).toBe(PITCH_X); // what it saved is marked as on this grid
  });

  it('aligns icons someone placed off the grid onto it, with the same gaps', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    const placed = {
      'fm-desktop-icon': { left: colLeft(1) + 30, top: rowTop(0) + 20 },
      'rb-desktop-icon': { left: colLeft(1) - 25, top: rowTop(1) + 35 },
      'photos-desktop-icon': { left: colLeft(2) + 12, top: rowTop(0) - 40 + 50 },
    };
    localStorage.setItem(STORE, JSON.stringify(stampGrid({ ...placed })));
    const ids = ['management-desktop-icon', 'fm-desktop-icon', 'rb-desktop-icon', 'photos-desktop-icon'];
    desktop(ids);
    initDraggableDesktopIcons();
    expect(spot('fm-desktop-icon')).toEqual(placed['fm-desktop-icon']); // a chosen spot is kept as it is
    boxesFromStyle();
    /** @type {any} */ (window).alignDesktopGrid();
    expect(spot('fm-desktop-icon')).toEqual({ left: colLeft(1), top: rowTop(0) });
    expect(spot('rb-desktop-icon')).toEqual({ left: colLeft(1), top: rowTop(1) });
    expect(spot('photos-desktop-icon')).toEqual({ left: colLeft(2), top: rowTop(0) });
    const { across, down } = gaps(ids.map(spot));
    expect(across).toEqual([ICON_GAP, ICON_GAP]);
    expect(down).toEqual([ICON_GAP]);
  });

  it('sorts by name down the grid, starting a column when the screen is full', async () => {
    Object.defineProperty(window, 'innerHeight', { value: 500, configurable: true });
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    desktop();
    initDraggableDesktopIcons();
    /** @type {any} */ (window).sortDesktopIcons();
    const spots = IDS.map(spot);
    for (const s of spots) expect(snapToGrid(s.left, s.top)).toEqual(s);
    expect(spot('management-desktop-icon')).toEqual({ left: colLeft(0), top: rowTop(0) });
    expect(spots.filter((s) => s.left === colLeft(1)).length).toBeGreaterThan(0);
    for (const g of [...gaps(spots).across, ...gaps(spots).down]) expect(g).toBe(ICON_GAP);
  });

  it('moves an icon dropped on another to a free slot, as far from its neighbours as they are apart', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    const ids = ['management-desktop-icon', 'containers-desktop-icon', 'photos-desktop-icon'];
    desktop(ids);
    initDraggableDesktopIcons();
    boxesFromStyle();
    const el = document.getElementById('management-desktop-icon');
    const from = spot('management-desktop-icon');
    const to = spot('photos-desktop-icon');
    el.dispatchEvent(
      new PointerEvent('pointerdown', {
        pointerType: 'mouse',
        button: 0,
        clientX: from.left + 5,
        clientY: from.top + 5,
      })
    );
    document.dispatchEvent(
      new PointerEvent('pointermove', { clientX: to.left + 5 + 3, clientY: to.top + 5 + 2, cancelable: true })
    );
    document.dispatchEvent(new PointerEvent('pointerup', {}));
    // the drop landed on Photos: it takes the next free slot down that column
    expect(spot('management-desktop-icon')).toEqual({ left: colLeft(1), top: rowTop(1) });
    expect(saved()['management-desktop-icon']).toEqual({ left: colLeft(1), top: rowTop(1) });
    const { across, down } = gaps(ids.map(spot));
    expect(across).toEqual([ICON_GAP]); // beside App Center
    expect(down).toEqual([ICON_GAP]); // under Photos
  });
});

describe('an icon let go under Getting started', () => {
  it('takes the next free slot instead of hiding under the panel, out of reach', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    const ids = ['management-desktop-icon', 'containers-desktop-icon'];
    desktop(ids);
    const card = document.createElement('div');
    card.className = 'getting-started-card';
    document.body.appendChild(card);
    initDraggableDesktopIcons();
    const panel = { left: 196, top: 72, right: 576, bottom: 472, width: 380, height: 400 };
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function () {
      if (this === card) return /** @type {DOMRect} */ (panel);
      const left = parseInt(this.style.left, 10) || 0;
      const top = parseInt(this.style.top, 10) || 0;
      return /** @type {DOMRect} */ ({
        left,
        top,
        width: ICON_W,
        height: ICON_H,
        right: left + ICON_W,
        bottom: top + ICON_H,
      });
    });
    const el = document.getElementById('management-desktop-icon');
    const dropAt = (left, top) => {
      const from = spot('management-desktop-icon');
      el.dispatchEvent(
        new PointerEvent('pointerdown', {
          pointerType: 'mouse',
          button: 0,
          clientX: from.left + 5,
          clientY: from.top + 5,
        })
      );
      const move = { clientX: left + 5, clientY: top + 5, cancelable: true };
      document.dispatchEvent(new PointerEvent('pointermove', move));
      document.dispatchEvent(new PointerEvent('pointerup', {}));
    };
    dropAt(colLeft(2), rowTop(1));
    const at = spot('management-desktop-icon');
    expect(at).toEqual({ left: colLeft(2), top: rowTop(4) }); // down its column, the first slot below the panel
    expect(at.top).toBeGreaterThanOrEqual(panel.bottom);
    expect(saved()['management-desktop-icon']).toEqual(at);
    card.hidden = true; // with the panel closed, the spot is kept
    dropAt(colLeft(2), rowTop(1));
    expect(spot('management-desktop-icon')).toEqual({ left: colLeft(2), top: rowTop(1) });
  });
});

describe('moving an icon without a mouse (OS10-UI-16)', () => {
  const ids = ['management-desktop-icon', 'containers-desktop-icon', 'photos-desktop-icon'];
  const pointer = (type, x, y, extra = {}) =>
    new PointerEvent(type, { clientX: x, clientY: y, bubbles: true, cancelable: true, ...extra });

  it('a finger held a moment picks the icon up; a quick swipe or tap does not', async () => {
    vi.useFakeTimers();
    try {
      const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
      desktop(ids);
      initDraggableDesktopIcons();
      boxesFromStyle();
      const el = document.getElementById('management-desktop-icon');
      const from = spot('management-desktop-icon');
      // a swipe: moved before the hold
      el.dispatchEvent(pointer('pointerdown', from.left + 5, from.top + 5, { pointerType: 'touch' }));
      document.dispatchEvent(pointer('pointermove', from.left + 60, from.top + 5));
      vi.advanceTimersByTime(1000);
      document.dispatchEvent(pointer('pointerup', from.left + 60, from.top + 5));
      expect(spot('management-desktop-icon')).toEqual(from);
      expect(el.classList.contains('dragging')).toBe(false);
      // held, then dragged to the third column
      el.dispatchEvent(pointer('pointerdown', from.left + 5, from.top + 5, { pointerType: 'touch' }));
      vi.advanceTimersByTime(600);
      expect(el.classList.contains('dragging')).toBe(true);
      document.dispatchEvent(pointer('pointermove', colLeft(3) + 5, rowTop(2) + 5));
      document.dispatchEvent(pointer('pointerup', colLeft(3) + 5, rowTop(2) + 5));
      expect(spot('management-desktop-icon')).toEqual({ left: colLeft(3), top: rowTop(2) });
      expect(saved()['management-desktop-icon']).toEqual({ left: colLeft(3), top: rowTop(2) });
      // a drag the browser takes back (pointercancel) puts the icon back
      el.dispatchEvent(pointer('pointerdown', colLeft(3) + 5, rowTop(2) + 5, { pointerType: 'mouse', button: 0 }));
      document.dispatchEvent(pointer('pointermove', colLeft(4) + 5, rowTop(2) + 5));
      document.dispatchEvent(pointer('pointercancel', 0, 0));
      expect(spot('management-desktop-icon')).toEqual({ left: colLeft(3), top: rowTop(2) });
    } finally {
      vi.useRealTimers();
    }
  });

  it('"Move" in the icon menu: the arrow keys move it a slot, Enter keeps it, Escape puts it back', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    desktop(ids);
    initDraggableDesktopIcons();
    boxesFromStyle();
    const el = document.getElementById('containers-desktop-icon');
    el.setAttribute('tabindex', '0');
    const from = spot('containers-desktop-icon');
    const key = (target, k) =>
      target.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }));
    const openMenu = () => {
      el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
      const menu = document.getElementById('desktop-ctx-menu');
      expect(menu.getAttribute('role')).toBe('menu');
      const items = [...menu.querySelectorAll('[role="menuitem"]')];
      items[0].focus();
      return { menu, items };
    };
    let { items } = openMenu();
    const move = items.findIndex((i) => i.id === 'ctx-move-icon');
    expect(move).toBeGreaterThan(0);
    for (let i = 0; i < move; i++) key(document.activeElement, 'ArrowDown');
    expect(document.activeElement.id).toBe('ctx-move-icon');
    key(document.activeElement, 'End');
    key(document.activeElement, 'Home');
    key(document.activeElement, 'ArrowUp'); // wraps to the last
    expect(document.activeElement).toBe(items.at(-1));
    for (let i = items.length - 1; i > move; i--) key(document.activeElement, 'ArrowUp');
    key(document.activeElement, 'Enter');
    expect(document.activeElement).toBe(el);
    expect(el.classList.contains('dragging')).toBe(true);
    key(el, 'ArrowRight');
    key(el, 'ArrowRight');
    key(el, 'ArrowDown');
    expect(spot('containers-desktop-icon')).toEqual({ left: from.left + 2 * PITCH_X, top: from.top + PITCH_Y });
    key(el, 'Enter');
    expect(el.classList.contains('dragging')).toBe(false);
    expect(saved()['containers-desktop-icon']).toEqual({ left: from.left + 2 * PITCH_X, top: from.top + PITCH_Y });
    // again, and Escape: back where it was
    ({ items } = openMenu());
    items.find((i) => i.id === 'ctx-move-icon').click();
    key(el, 'ArrowLeft');
    key(el, 'Escape');
    expect(spot('containers-desktop-icon')).toEqual({ left: from.left + 2 * PITCH_X, top: from.top + PITCH_Y });
    // Escape in the menu closes it and goes back to the icon
    openMenu();
    key(document.activeElement, 'Escape');
    expect(document.getElementById('desktop-ctx-menu').style.display).toBe('none');
    expect(document.activeElement).toBe(el);
  });
});

describe('spots saved on the older grid', () => {
  // the older grid: columns 140 px apart, rows 112 px apart
  const old = {
    'management-desktop-icon': { left: 24, top: 77 },
    'fm-desktop-icon': { left: 24, top: 189 }, // on App Center's default slot
    'photos-desktop-icon': { left: 164, top: 77 }, // its old default
    'vm-desktop-icon': { left: 304, top: 189 },
    'rb-desktop-icon': { left: 444, top: 301 },
    'videos-desktop-icon': { left: 170, top: 90 }, // placed by hand almost on Photos
  };

  it('move onto the new grid once, keeping their columns and rows, none on another', async () => {
    localStorage.setItem(STORE, JSON.stringify(old));
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    desktop();
    initDraggableDesktopIcons();
    expect(spot('photos-desktop-icon')).toEqual({ left: colLeft(1), top: rowTop(0) });
    expect(spot('vm-desktop-icon')).toEqual({ left: colLeft(2), top: rowTop(1) });
    expect(spot('rb-desktop-icon')).toEqual({ left: colLeft(3), top: rowTop(2) });
    expect(spot('videos-desktop-icon')).toEqual({ left: colLeft(1), top: rowTop(1) }); // parted down the column
    const ids = Object.keys(old);
    const spots = IDS.map(spot); // the icons that had no saved spot too
    for (let i = 0; i < spots.length; i++) {
      for (let j = i + 1; j < spots.length; j++) expect(overlap(spots[i], spots[j])).toBe(false);
    }
    const kept = saved();
    expect(kept[GRID_MARK]).toBe(PITCH_X);
    for (const id of ids) expect(kept[id]).toEqual(spot(id));
    // Photos is back at its default: it is not counted as a spot someone chose
    expect(kept['photos-desktop-icon']).toEqual({ left: colLeft(1), top: rowTop(0) });
    // read again (the account's copy, another page): nothing moves twice
    const once = JSON.stringify(kept);
    KibotoEventBus.emit('desktop-prefs:applied', { keys: [STORE] });
    expect(saved()).toEqual(JSON.parse(once));
    expect(spot('rb-desktop-icon')).toEqual({ left: colLeft(3), top: rowTop(2) });
  });

  it('arriving from the account later move onto the grid too', async () => {
    const { initDraggableDesktopIcons } = await import('../components/dock/desktop-icons.js');
    desktop();
    initDraggableDesktopIcons();
    localStorage.setItem(STORE, JSON.stringify(old));
    KibotoEventBus.emit('desktop-prefs:applied', { keys: [STORE] });
    expect(spot('vm-desktop-icon')).toEqual({ left: colLeft(2), top: rowTop(1) });
    expect(saved()[GRID_MARK]).toBe(PITCH_X);
  });

  it('are left alone once marked, and an empty store needs no move', () => {
    const marked = stampGrid({ 'fm-desktop-icon': { left: 999, top: 555 } });
    expect(migrateSaved(marked)).toBe(false);
    expect(marked['fm-desktop-icon']).toEqual({ left: 999, top: 555 });
    expect(migrateSaved({})).toBe(false);
    // a store marked with another pitch is read on that pitch
    const other = { [GRID_MARK]: 200, 'fm-desktop-icon': { left: 24 + 2 * 200, top: 77 } };
    expect(migrateSaved(other)).toBe(true);
    expect(other['fm-desktop-icon']).toEqual({ left: colLeft(2), top: rowTop(0) });
  });
});

describe('a new desktop shortcut', () => {
  it('takes a free slot on the same grid, and marks a store it starts', async () => {
    Object.defineProperty(window, 'innerHeight', { value: 400, configurable: true });
    const { calculateNextAvailablePosition, addDesktopShortcut, SYSTEM_SHORTCUTS, _resetShortcutsForTesting } =
      await import('../components/desktop-shortcuts.js');
    _resetShortcutsForTesting();
    localStorage.removeItem('kiboto_custom_desktop_shortcuts_v1');
    document.body.innerHTML = `<div id="desktop-icons-container">${[0, 1, 2]
      .map(
        (r) =>
          `<div class="chassis-hero-box" id="i${r}" style="position:fixed;left:${colLeft(0)}px;top:${rowTop(r)}px"></div>`
      )
      .join('')}</div>`;
    expect(calculateNextAvailablePosition()).toEqual({ left: colLeft(1), top: rowTop(0) });
    const def = SYSTEM_SHORTCUTS.find((s) => s.id === 'storage-desktop-icon');
    expect(addDesktopShortcut(def)).toBe(true);
    const kept = saved();
    expect(kept[GRID_MARK]).toBe(PITCH_X);
    expect(kept['storage-desktop-icon']).toEqual({ left: colLeft(1), top: rowTop(0) });
  });
});
