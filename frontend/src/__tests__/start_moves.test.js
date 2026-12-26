// Moving pins in Start (stage 6a, behind its switch): the order is the person's, kept in the pins
// store; stored pins that are not shown keep their places. On a desktop a pinned tile moves by its
// menu (Move left, Move right, Move to start), by Alt+Shift+arrow keys and by dragging it with a
// mouse; focus stays on the moved tile and the status line says where it is now. Add to desktop is
// offered only for an app that is not on the desktop yet.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import axe from 'axe-core';

vi.mock('../components/auth.js', () => ({ lockDesktop: vi.fn(), switchUser: vi.fn(), logout: vi.fn() }));
vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api, apiFetch: vi.fn(), setSessionUserProvider: vi.fn() };
});

const { APPS, APP_GROUPS } = await import('../app-registry.js');
const { canOpen, hasScope } = await import('../route-access.js');
const panel = await import('../components/start/start-panel.js');
const model = await import('../components/start/start-model.js');
const reorder = await import('../components/start/start-reorder.js');
const { PINS_STORE } = model;

// an adult with every right: every administrator role, guests and children get the compact view
const OWNER = { id: 'u1', role_id: 'share_user', display_name: 'Robin', scopes: ['*'], ai: { chat: true } };

let opened = [];
let button;
let onDesk = () => false;
function ctx(over = {}) {
  return {
    button,
    apps: APPS,
    groups: APP_GROUPS,
    user: () => OWNER,
    canOpen,
    hasScope,
    advancedOn: () => true,
    hasLcd: () => false,
    open: (id) => opened.push(id),
    pinDock: vi.fn(),
    isDockPinned: () => false,
    canPinDock: () => true,
    addToDesktop: vi.fn(),
    onDesktop: (entry) => onDesk(entry),
    ...over,
  };
}
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const pinned = () => $$('[data-nav="pinned"] .kb-start-tile').map((b) => b.dataset.key);
const tile = (k) => $(`[data-nav="pinned"] .kb-start-tile[data-key="${k}"]`);
const status = () => $('.kb-start-status').textContent;
const key = (el, k, extra = {}) =>
  el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...extra }));
const menuFor = (el) => {
  el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
  return $$('.cw-menu [role="menuitem"]');
};
const labels = (items) => items.map((b) => b.textContent);
const nameOf = (k) => APPS.find((a) => a.id === k).title();

window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });

beforeEach(() => {
  panel.close();
  localStorage.clear();
  document.documentElement.className = '';
  document.body.innerHTML =
    '<div id="os-dock-container" class="os-dock-container dock-pos-bottom"><div id="os-dock"><button id="kb-start-btn" class="dock-item">Start</button></div></div>';
  document.getElementById('kb-start')?.remove();
  button = $('#kb-start-btn');
  opened = [];
  onDesk = () => false;
});
afterEach(() => panel.close());

describe('movePin (the model)', () => {
  it('moves among the pins shown; stored pins that are not shown keep their places', () => {
    localStorage.setItem(PINS_STORE, JSON.stringify(['a', 'gone', 'b', 'c', 'd']));
    const visible = new Set(['a', 'b', 'c', 'd']);
    expect(model.movePin('a', 2, 'superadmin', visible)).toBe(2);
    expect(JSON.parse(localStorage.getItem(PINS_STORE))).toEqual(['b', 'gone', 'c', 'a', 'd']);
    expect(model.movePin('d', 0, 'superadmin', visible)).toBe(0);
    expect(JSON.parse(localStorage.getItem(PINS_STORE))).toEqual(['d', 'gone', 'b', 'c', 'a']);
    expect(model.movePin('a', 99, 'superadmin', visible)).toBe(3); // past the end: the last place
    expect(model.movePin('gone', 0, 'superadmin', visible)).toBe(-1); // not shown: not moved
  });

  it('a move that changes nothing does not turn the role’s pins into the person’s own', () => {
    const visible = new Set(model.defaultPins('superadmin'));
    expect(model.movePin('fm', 0, 'superadmin', visible)).toBe(0);
    expect(localStorage.getItem(PINS_STORE)).toBeNull();
    expect(model.movePin('fm', 1, 'superadmin', visible)).toBe(1);
    expect(JSON.parse(localStorage.getItem(PINS_STORE)).slice(0, 2)).toEqual(['photos', 'fm']);
  });
});

describe('the tile’s menu', () => {
  it('Move left, Move right, Move to start: only those that apply, with their shortcuts', () => {
    panel.toggleStart(ctx(), { opener: button });
    const keys = pinned();
    expect(keys.length).toBeGreaterThan(3);
    const first = menuFor(tile(keys[0]));
    expect(labels(first)).toContain('Move right');
    expect(labels(first)).not.toContain('Move left');
    expect(labels(first)).not.toContain('Move to start');
    document.body.click();
    const last = menuFor(tile(keys[keys.length - 1]));
    expect(labels(last)).toEqual(expect.arrayContaining(['Move left', 'Move to start']));
    expect(labels(last)).not.toContain('Move right');
    expect(last.find((b) => b.textContent === 'Move left').getAttribute('aria-keyshortcuts')).toBe(
      'Alt+Shift+ArrowLeft'
    );
  });

  it('moves the pin, keeps focus on its tile and says its new place; the order is kept', () => {
    panel.toggleStart(ctx(), { opener: button });
    const keys = pinned();
    const k = keys[0];
    menuFor(tile(k))
      .find((b) => b.textContent === 'Move right')
      .click();
    expect(pinned().slice(0, 2)).toEqual([keys[1], k]);
    expect(document.activeElement).toBe(tile(k));
    expect(tile(k).tabIndex).toBe(0);
    expect(status()).toBe(`${nameOf(k)}, position 2 of ${keys.length}`);
    menuFor(tile(k))
      .find((b) => b.textContent === 'Move to start')
      .click();
    expect(pinned()[0]).toBe(k);
    expect(status()).toBe(`${nameOf(k)}, position 1 of ${keys.length}`);
    const last = keys[keys.length - 1];
    menuFor(tile(last))
      .find((b) => b.textContent === 'Move left')
      .click();
    expect(pinned().slice(-2)).toEqual([last, keys[keys.length - 2]]);
    panel.close();
    panel.toggleStart(ctx(), { opener: button }); // kept for the person
    expect(pinned().slice(-2)).toEqual([last, keys[keys.length - 2]]);
    expect(JSON.parse(localStorage.getItem(PINS_STORE))).toEqual(expect.arrayContaining(keys));
  });

  it('the same app in All apps has no Move items', () => {
    panel.toggleStart(ctx(), { opener: button });
    const k = pinned()[1];
    const all = menuFor($(`[data-nav="all"] .kb-start-tile[data-key="${k}"]`));
    expect(labels(all).some((l) => l.startsWith('Move'))).toBe(false);
  });

  it('in a right-to-left page, left and right are as seen', () => {
    panel.toggleStart(ctx(), { opener: button });
    $('#kb-start').style.direction = 'rtl';
    const keys = pinned();
    const first = menuFor(tile(keys[0]));
    expect(labels(first)).toContain('Move left'); // the first tile is on the right
    expect(labels(first)).not.toContain('Move right');
    first.find((b) => b.textContent === 'Move left').click();
    expect(pinned()[1]).toBe(keys[0]);
  });
});

describe('Alt+Shift+arrow keys', () => {
  it('move the focused pin one place; at an edge they say where it is; Home and End', () => {
    panel.toggleStart(ctx(), { opener: button });
    const keys = pinned();
    const k = keys[0];
    tile(k).focus();
    key(tile(k), 'ArrowLeft', { altKey: true, shiftKey: true }); // already first
    expect(pinned()).toEqual(keys);
    expect(status()).toBe(`${nameOf(k)}, position 1 of ${keys.length}`);
    const right = new KeyboardEvent('keydown', {
      key: 'ArrowRight',
      altKey: true,
      shiftKey: true,
      bubbles: true,
      cancelable: true,
    });
    document.activeElement.dispatchEvent(right);
    expect(right.defaultPrevented).toBe(true);
    expect(pinned()[1]).toBe(k);
    expect(document.activeElement).toBe(tile(k));
    expect(status()).toBe(`${nameOf(k)}, position 2 of ${keys.length}`);
    key(document.activeElement, 'End', { altKey: true, shiftKey: true });
    expect(pinned()[keys.length - 1]).toBe(k);
    key(document.activeElement, 'ArrowUp', { altKey: true, shiftKey: true }); // one column in jsdom: one up
    expect(pinned()[keys.length - 2]).toBe(k);
    key(document.activeElement, 'Home', { altKey: true, shiftKey: true });
    expect(pinned()[0]).toBe(k);
    expect(document.activeElement).toBe(tile(k));
  });

  it('do nothing on a tile of All apps, and plain arrows still only move focus', () => {
    panel.toggleStart(ctx(), { opener: button });
    const keys = pinned();
    tile(keys[0]).focus();
    key(tile(keys[0]), 'ArrowRight');
    expect(document.activeElement).toBe(tile(keys[1]));
    expect(pinned()).toEqual(keys);
    const inAll = $(`[data-nav="all"] .kb-start-tile[data-key="${keys[0]}"]`);
    inAll.focus();
    key(inAll, 'ArrowRight', { altKey: true, shiftKey: true });
    expect(pinned()).toEqual(keys);
  });
});

describe('dragging with a mouse', () => {
  const W = 100;
  function layout() {
    $$('[data-nav="pinned"] .kb-start-tile').forEach((b, i) => {
      b.getBoundingClientRect = () => ({ left: i * W, right: i * W + 96, top: 0, bottom: 88, width: 96, height: 88 });
    });
  }
  const ptr = (el, type, x, init = {}) => {
    const e = new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: 40, button: 0, ...init });
    Object.defineProperty(e, 'pointerType', { value: init.pointerType || 'mouse' });
    el.dispatchEvent(e);
    return e;
  };

  it('a bar marks the place; the drop moves the pin, the click after it opens nothing', async () => {
    panel.toggleStart(ctx(), { opener: button });
    layout();
    const keys = pinned();
    const k = keys[0];
    ptr(tile(k), 'pointerdown', 50);
    ptr(document, 'pointermove', 52); // under the threshold: still a click
    expect(reorder.isDragging()).toBe(false);
    const nextFrame = () => new Promise((r) => requestAnimationFrame(() => r(undefined)));
    ptr(document, 'pointermove', 260); // over the third tile's right half
    await nextFrame();
    expect(reorder.isDragging()).toBe(true);
    expect(tile(k).classList.contains('kb-start-dragging')).toBe(true);
    expect(tile(keys[2]).classList.contains('kb-start-drop-after')).toBe(true);
    ptr(document, 'pointermove', 205); // its left half: before it
    await nextFrame();
    expect(tile(keys[2]).classList.contains('kb-start-drop-before')).toBe(true);
    expect(tile(keys[2]).classList.contains('kb-start-drop-after')).toBe(false);
    ptr(document, 'pointermove', 260);
    ptr(document, 'pointerup', 260);
    tile(k).click(); // the click the browser sends after the drag
    expect(opened).toEqual([]);
    await vi.waitFor(() => expect(pinned().slice(0, 3)).toEqual([keys[1], keys[2], k]));
    expect(document.activeElement).toBe(tile(k));
    expect(status()).toBe(`${nameOf(k)}, position 3 of ${keys.length}`);
    expect($$('.kb-start-drop-before, .kb-start-drop-after, .kb-start-dragging')).toHaveLength(0);
    tile(keys[1]).click(); // later clicks open apps again
    expect(opened).toEqual([keys[1]]);
  });

  it('dropped on itself or outside the grid, nothing moves; a plain click still opens the app', async () => {
    panel.toggleStart(ctx(), { opener: button });
    layout();
    const keys = pinned();
    ptr(tile(keys[1]), 'pointerdown', 150);
    ptr(document, 'pointermove', 170);
    expect(reorder.isDragging()).toBe(true);
    expect($$('.kb-start-drop-before, .kb-start-drop-after')).toHaveLength(0); // still over itself
    ptr(document, 'pointerup', 170);
    await new Promise((r) => setTimeout(r, 0));
    expect(pinned()).toEqual(keys);
    ptr(tile(keys[1]), 'pointerdown', 150);
    ptr(document, 'pointerup', 150);
    tile(keys[1]).click();
    expect(opened).toEqual([keys[1]]);
  });

  it('Escape puts it back and keeps Start open; a touch or the right button never drags', () => {
    panel.toggleStart(ctx(), { opener: button });
    layout();
    const keys = pinned();
    ptr(tile(keys[0]), 'pointerdown', 50);
    ptr(document, 'pointermove', 260);
    key(tile(keys[0]), 'Escape');
    expect(reorder.isDragging()).toBe(false);
    expect(panel.isOpen()).toBe(true);
    expect($$('.kb-start-drop-before, .kb-start-drop-after, .kb-start-dragging')).toHaveLength(0);
    ptr(document, 'pointerup', 260);
    expect(pinned()).toEqual(keys);
    ptr(tile(keys[0]), 'pointerdown', 50, { pointerType: 'touch' });
    ptr(document, 'pointermove', 260, { pointerType: 'touch' });
    expect(reorder.isDragging()).toBe(false);
    ptr(document, 'pointerup', 260, { pointerType: 'touch' });
    ptr(tile(keys[0]), 'pointerdown', 50, { button: 2 });
    ptr(document, 'pointermove', 260);
    expect(reorder.isDragging()).toBe(false);
  });

  it('closing Start ends a drag', () => {
    panel.toggleStart(ctx(), { opener: button });
    layout();
    ptr(tile(pinned()[0]), 'pointerdown', 50);
    ptr(document, 'pointermove', 260);
    panel.close();
    expect(reorder.isDragging()).toBe(false);
  });

  it('dropTarget: the tile under the point, else the nearest; after it past its middle (as seen)', () => {
    const t = (left) => ({ getBoundingClientRect: () => ({ left, right: left + 96, top: 0, bottom: 88 }) });
    const tiles = [t(0), t(100), t(200)];
    expect(reorder.dropTarget(tiles, 120, 40)).toEqual({ tile: tiles[1], after: false });
    expect(reorder.dropTarget(tiles, 180, 40)).toEqual({ tile: tiles[1], after: true });
    expect(reorder.dropTarget(tiles, 180, 40, true)).toEqual({ tile: tiles[1], after: false });
    expect(reorder.dropTarget(tiles, 900, 300).tile).toBe(tiles[2]);
    expect(reorder.dropTarget([], 1, 1)).toBeNull();
  });
});

describe('Add to desktop', () => {
  it('is offered only for an app that is not on the desktop yet', () => {
    onDesk = (entry) => entry.id === 'calendar';
    panel.toggleStart(ctx(), { opener: button });
    const menu = (k) => labels(menuFor($(`[data-nav="all"] .kb-start-tile[data-key="${k}"]`)));
    expect(menu('calendar')).not.toContain('Add to desktop');
    document.body.click();
    expect(menu('netmap')).toContain('Add to desktop');
  });
});

describe('accessibility', () => {
  it('axe finds nothing in the menu of a pinned tile and after a move', async () => {
    panel.toggleStart(ctx(), { opener: button });
    const k = pinned()[1];
    menuFor(tile(k));
    let res = await axe.run($('.cw-menu'), { rules: { 'color-contrast': { enabled: false } } });
    expect(res.violations.map((v) => v.id)).toEqual([]);
    $$('.cw-menu [role="menuitem"]')
      .find((b) => b.textContent === 'Move left')
      .click();
    res = await axe.run($('#kb-start'), { rules: { 'color-contrast': { enabled: false } } });
    expect(res.violations.map((v) => v.id)).toEqual([]);
  });
});
