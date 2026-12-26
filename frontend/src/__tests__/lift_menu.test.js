/** A "⋯" menu drawn inside a card is lifted above everything (lift-menu.js): a machine's menu was cut
 *  off by its card after two items. Where it goes, how it follows its button, and the VM menus' keys. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { dropMenu, inSight, liftMenu, menuPlace } from '../components/lift-menu.js';
import { bindMenu, menuHtml } from '../components/vm/menu.js';

const rect = (left, top, width, height) => ({
  left,
  top,
  width,
  height,
  right: left + width,
  bottom: top + height,
  x: left,
  y: top,
  toJSON: () => ({}),
});

describe('menuPlace: where a lifted menu goes', () => {
  const btn = { top: 100, bottom: 132 };

  it('keeps the side and width it had in the card, under its button, when there is room', () => {
    expect(menuPlace({ left: 40, width: 230 }, btn, 120, 1000, 700)).toEqual({
      left: 40,
      width: 230,
      top: 136,
      maxHeight: 0,
    });
  });

  it('opens above its button when the screen ends below it', () => {
    const low = { top: 600, bottom: 632 };
    expect(menuPlace({ left: 40, width: 230 }, low, 250, 1000, 700)).toEqual({
      left: 40,
      width: 230,
      top: 600 - 4 - 250,
      maxHeight: 0,
    });
  });

  it('stays inside the screen on the right and the left, and is never wider than the screen', () => {
    expect(menuPlace({ left: 900, width: 230 }, btn, 100, 1000, 700).left).toBe(1000 - 230 - 8);
    expect(menuPlace({ left: -50, width: 230 }, btn, 100, 1000, 700).left).toBe(8);
    expect(menuPlace({ left: 0, width: 500 }, btn, 100, 320, 700)).toMatchObject({ left: 8, width: 304 });
  });

  it('too tall for either side: the roomier side, with a scrollbar', () => {
    const mid = { top: 300, bottom: 332 };
    expect(menuPlace({ left: 10, width: 200 }, mid, 900, 1000, 700)).toEqual({
      left: 10,
      width: 200,
      top: 336,
      maxHeight: 700 - 8 - 336,
    });
    const lower = { top: 500, bottom: 532 };
    expect(menuPlace({ left: 10, width: 200 }, lower, 900, 1000, 700)).toEqual({
      left: 10,
      width: 200,
      top: 8,
      maxHeight: 500 - 4 - 8,
    });
  });

  it('a tiny screen: all of its height', () => {
    expect(menuPlace({ left: 0, width: 200 }, { top: 40, bottom: 72 }, 400, 300, 150)).toEqual({
      left: 8,
      width: 200,
      top: 8,
      maxHeight: 134,
    });
  });
});

describe('liftMenu and dropMenu', () => {
  /** @type {any} */
  let shown;
  beforeEach(() => {
    shown = new Set();
    HTMLElement.prototype.showPopover = vi.fn(function () {
      if (shown.has(this)) throw new DOMException('open', 'InvalidStateError');
      shown.add(this);
    });
    HTMLElement.prototype.hidePopover = vi.fn(function () {
      shown.delete(this);
    });
    vi.spyOn(window, 'innerWidth', 'get').mockReturnValue(1000);
    vi.spyOn(window, 'innerHeight', 'get').mockReturnValue(700);
  });
  afterEach(() => {
    delete HTMLElement.prototype.showPopover;
    delete HTMLElement.prototype.hidePopover;
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  function card() {
    document.body.innerHTML = `<div class="card"><button id="b">⋯</button><div id="m" role="menu"><button role="menuitem">A</button></div></div>`;
    const btn = /** @type {HTMLElement} */ (document.getElementById('b'));
    const menu = /** @type {HTMLElement} */ (document.getElementById('m'));
    btn.getBoundingClientRect = () => rect(300, 600, 32, 32);
    menu.getBoundingClientRect = () => rect(102, 636, 230, 0); // right-aligned under the button in the card
    Object.defineProperty(menu, 'scrollHeight', { value: 150, configurable: true });
    return { btn, menu };
  }

  it('lifts the menu into the top layer beside its button, above it when there is no room below', () => {
    const { btn, menu } = card();
    expect(liftMenu(menu, btn, () => {})).toBe(true);
    expect(menu.getAttribute('popover')).toBe('manual');
    expect(shown.has(menu)).toBe(true);
    expect(menu.style.position).toBe('fixed');
    expect([menu.style.left, menu.style.top, menu.style.width]).toEqual(['102px', `${600 - 4 - 150}px`, '230px']);
    dropMenu(menu);
    expect(shown.has(menu)).toBe(false);
    expect([menu.style.position, menu.style.left, menu.style.top, menu.style.width]).toEqual(['', '', '', '']);
    dropMenu(menu); // twice is harmless
    expect(HTMLElement.prototype.hidePopover).toHaveBeenCalledTimes(1);
  });

  it('leaves the menu as the stylesheet draws it where the browser has no popovers', () => {
    const { btn, menu } = card();
    delete HTMLElement.prototype.showPopover;
    expect(liftMenu(menu, btn, () => {})).toBe(false);
    expect(menu.hasAttribute('popover')).toBe(false);
    expect(menu.style.position).toBe('');
  });

  it('follows its button when the list under it scrolls, and closes once the button is out of sight', async () => {
    const nextFrame = () => new Promise((r) => requestAnimationFrame(() => r(undefined)));
    const { btn, menu } = card();
    const list = /** @type {HTMLElement} */ (document.querySelector('.card'));
    list.style.overflow = 'auto';
    list.getBoundingClientRect = () => rect(0, 0, 1000, 700);
    const close = vi.fn(() => dropMenu(menu));
    liftMenu(menu, btn, close);
    btn.getBoundingClientRect = () => rect(300, 200, 32, 32); // the list scrolled up
    list.dispatchEvent(new Event('scroll'));
    await nextFrame();
    expect(close).not.toHaveBeenCalled();
    expect(menu.style.top).toBe('236px');
    menu.dispatchEvent(new Event('scroll')); // scrolling inside the menu itself changes nothing
    await nextFrame();
    expect(menu.style.top).toBe('236px');
    btn.getBoundingClientRect = () => rect(300, -100, 32, 32); // gone above the list's edge
    list.dispatchEvent(new Event('scroll'));
    await nextFrame();
    expect(close).toHaveBeenCalledTimes(1);
    expect(inSight(btn)).toBe(false);
  });
});

describe('the VM menus, lifted', () => {
  beforeEach(() => {
    HTMLElement.prototype.showPopover = vi.fn();
    HTMLElement.prototype.hidePopover = vi.fn();
  });
  afterEach(() => {
    delete HTMLElement.prototype.showPopover;
    delete HTMLElement.prototype.hidePopover;
    document.body.innerHTML = '';
  });

  it('opens above everything, the arrows move, Escape closes it and gives the focus back', () => {
    document.body.innerHTML = String(
      menuHtml({
        id: 'vmx-more-v1',
        label: '⋯',
        icon: true,
        items: [
          { cmd: 'clone', label: 'Make a copy' },
          { cmd: 'export', label: 'Export' },
          { cmd: 'delete', label: 'Delete', danger: true },
        ],
      })
    );
    // an open popover is shown; jsdom's cascade lets its own [popover] rule hide one the stub opened
    document.body.insertAdjacentHTML(
      'afterbegin',
      '<style>.vmx-menu:not([hidden]) { display: flex !important; }</style>'
    );
    const wrap = /** @type {HTMLElement} */ (document.querySelector('.vmx-menu-wrap'));
    const btn = /** @type {HTMLElement} */ (wrap.querySelector('.vmx-menu-btn'));
    const menu = /** @type {HTMLElement} */ (wrap.querySelector('.vmx-menu'));
    const picked = vi.fn();
    bindMenu(wrap, picked);
    btn.click();
    expect(menu.hidden).toBe(false);
    expect(HTMLElement.prototype.showPopover).toHaveBeenCalledTimes(1);
    expect(menu.getAttribute('popover')).toBe('manual');
    expect(/** @type {HTMLElement} */ (document.activeElement).dataset.cmd).toBe('clone');
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    expect(/** @type {HTMLElement} */ (document.activeElement).dataset.cmd).toBe('export');
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }));
    expect(/** @type {HTMLElement} */ (document.activeElement).dataset.cmd).toBe('delete');
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(menu.hidden).toBe(true);
    expect(HTMLElement.prototype.hidePopover).toHaveBeenCalledTimes(1);
    expect(menu.style.position).toBe('');
    expect(document.activeElement).toBe(btn);
    btn.click();
    /** @type {HTMLElement} */ (menu.querySelector('[data-cmd="delete"]')).click();
    expect(picked).toHaveBeenCalledWith('delete');
    expect(HTMLElement.prototype.hidePopover).toHaveBeenCalledTimes(2);
  });
});
