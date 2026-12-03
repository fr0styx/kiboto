// The Apps rebuild (3 Dec), the "···" menu on a desktop: a bottom sheet in mobile mode, the menu's
// head, every key it answers, closing from outside or on a resize, and where it is placed.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { showBottomSheet } from '../toast.js';
import { openAppMenu, closeAppMenu, desktopMenus } from '../components/app-menu.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const rect = (r) =>
  /** @type {DOMRect} */ ({ x: 0, y: 0, top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, toJSON() {}, ...r });
const key = (menu, k) => {
  const e = new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true });
  menu.dispatchEvent(e);
  return e;
};
const tick = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  vi.clearAllMocks();
  document.body.className = '';
  document.body.innerHTML = '';
  window.matchMedia = /** @type {any} */ (() => ({ matches: false }));
});
afterEach(() => {
  closeAppMenu();
  delete window.matchMedia;
  vi.restoreAllMocks();
});

describe('where the menu shows', () => {
  it('a desktop has a wide window and a mouse, and is not in mobile mode', () => {
    expect(desktopMenus()).toBe(true);
    document.body.classList.add('mobile-mode');
    expect(desktopMenus()).toBe(false);
    document.body.className = 'phone-shell';
    expect(desktopMenus()).toBe(false);
    openAppMenu(null, { title: 'web', items: [] });
    expect(showBottomSheet).toHaveBeenCalledWith({ title: 'web', items: [] });
    document.body.className = '';
    window.matchMedia = /** @type {any} */ (() => ({ matches: true })); // a touch screen
    expect(desktopMenus()).toBe(false);
  });
});

describe('the desktop menu', () => {
  const items = () => [
    { icon: '▶', label: 'Start', onClick: vi.fn() },
    { label: 'Log', onClick: vi.fn() },
    { icon: '🗑', label: 'Remove', destructive: true },
  ];

  it('has a head with the title and a line under it, and items with and without icons', () => {
    const menu = openAppMenu(null, { title: 'web', subtitle: 'nginx:1.27', items: items() });
    expect(menu.getAttribute('aria-label')).toBe('web');
    expect(menu.querySelector('.cw-menu-title')?.textContent).toBe('web');
    expect(menu.querySelector('.cw-menu-sub')?.textContent).toBe('nginx:1.27');
    const btns = [...menu.querySelectorAll('[role="menuitem"]')];
    expect(btns.map((b) => b.querySelectorAll('.cw-menu-icon').length)).toEqual([1, 0, 1]);
    expect(btns[2].className).toContain('is-danger');
    // an item without onClick only closes the menu
    /** @type {HTMLElement} */ (btns[2]).click();
    expect(document.querySelector('.cw-menu')).toBeNull();
  });

  it('a menu without a title has no head; a second one replaces the first', () => {
    const first = openAppMenu(null, { subtitle: 'only a line', items: items() });
    expect(first.querySelector('.cw-menu-title')?.textContent).toBe('');
    expect(first.hasAttribute('aria-label')).toBe(false);
    const second = openAppMenu(null, { items: items() });
    expect(first.isConnected).toBe(false);
    expect(second.querySelector('.cw-menu-head')).toBeNull();
    expect(document.querySelectorAll('.cw-menu')).toHaveLength(1);
  });

  it('answers the arrow keys, Home and End, and wraps around', () => {
    const menu = openAppMenu(null, { title: 'web', items: items() });
    const at = () => document.activeElement?.textContent;
    expect(at()).toContain('Start');
    key(menu, 'ArrowUp');
    expect(at()).toContain('Remove'); // wrapped to the last
    key(menu, 'Home');
    expect(at()).toContain('Start');
    expect(key(menu, 'End').defaultPrevented).toBe(true);
    expect(at()).toContain('Remove');
    key(menu, 'ArrowDown');
    expect(at()).toContain('Start');
    expect(key(menu, 'a').defaultPrevented).toBe(false); // any other key is the browser's
    expect(document.querySelector('.cw-menu')).not.toBeNull();
  });

  it('Escape and Tab close it as cancelled and give focus back to its button', () => {
    const anchor = document.createElement('button');
    document.body.append(anchor);
    const onCancel = vi.fn();
    let menu = openAppMenu(anchor, { title: 'web', items: items(), onCancel });
    key(menu, 'Escape');
    expect(document.querySelector('.cw-menu')).toBeNull();
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(document.activeElement).toBe(anchor);
    menu = openAppMenu(anchor, { title: 'web', items: items() });
    key(menu, 'Tab'); // no onCancel: still closes
    expect(document.querySelector('.cw-menu')).toBeNull();
    closeAppMenu(true); // nothing open: nothing to do
  });

  it('closes on a click outside it (not inside) and on a resize', async () => {
    const onCancel = vi.fn();
    const menu = openAppMenu(null, { title: 'web', items: items(), onCancel });
    await tick(); // the outside listener comes one tick later, so the opening click does not close it
    menu.querySelector('.cw-menu-title')?.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    expect(document.querySelector('.cw-menu')).not.toBeNull();
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    expect(document.querySelector('.cw-menu')).toBeNull();
    expect(onCancel).toHaveBeenCalledTimes(1);
    openAppMenu(null, { title: 'web', items: items(), onCancel });
    window.dispatchEvent(new Event('resize'));
    expect(document.querySelector('.cw-menu')).toBeNull();
    expect(onCancel).toHaveBeenCalledTimes(2);
  });

  it('a menu closed at once leaves no listener behind that would close the next one', async () => {
    key(openAppMenu(null, { title: 'first', items: items() }), 'Escape');
    await tick();
    const next = openAppMenu(null, { title: 'next', items: items() });
    await tick();
    next.querySelector('[role="menuitem"]')?.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    expect(next.isConnected).toBe(true);
  });

  it('sits under its button, or above it near the bottom edge, and stays inside the window', () => {
    vi.spyOn(window, 'innerWidth', 'get').mockReturnValue(1000);
    vi.spyOn(window, 'innerHeight', 'get').mockReturnValue(800);
    const anchor = document.createElement('button');
    document.body.append(anchor);
    const menuBox = rect({ width: 200, height: 150 });
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function () {
      return this === anchor ? anchorBox : menuBox;
    });
    let anchorBox = rect({ top: 100, bottom: 130, left: 500, right: 560 });
    let menu = openAppMenu(anchor, { title: 'web', items: items() });
    expect([menu.style.left, menu.style.top]).toEqual(['360px', '134px']);
    anchorBox = rect({ top: 700, bottom: 730, left: 900, right: 990 });
    menu = openAppMenu(anchor, { title: 'web', items: items() });
    expect([menu.style.left, menu.style.top]).toEqual(['790px', '546px']); // above it
    anchorBox = rect({ top: 2, bottom: 30, left: 0, right: 40 });
    menu = openAppMenu(anchor, { title: 'web', items: items() });
    expect(menu.style.left).toBe('8px'); // kept off the left edge
    anchor.remove(); // a button that is gone: the middle of the window
    menu = openAppMenu(anchor, { title: 'web', items: items() });
    expect([menu.style.left, menu.style.top]).toEqual(['400px', '325px']);
  });
});
