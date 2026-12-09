/**
 * The "···" menu of an app: a bottom sheet on phones, tablets and touch screens, and a small menu
 * beside the button on a desktop (the sheet's styles load only on small and touch screens, so on a
 * desktop it was drawn as loose buttons along the bottom edge). Same items either way:
 * {title, subtitle, items: [{icon, label, onClick, destructive, keys, checked, group, key}], onCancel}: `keys`
 * is the item's shortcut (aria-keyshortcuts), `checked` makes it a checkbox item that is on or off;
 * items of another `group` than the one before start after a separator; `key` names the item
 * (data-key) for tests and journeys.
 */
import { showBottomSheet } from '../toast.js';
// device.js's RESPONSIVE_QUERY, written here so this lazy module does not pull a first-load helper apart
const RESPONSIVE_QUERY = '(max-width: 1024px), (pointer: coarse)';

let _open = null;

/** A desktop: a wide window and a mouse (and not the dock's "mobile mode"). */
export function desktopMenus() {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  const b = document.body;
  if (b && (b.classList.contains('mobile-mode') || b.classList.contains('phone-shell'))) return false;
  return !window.matchMedia(RESPONSIVE_QUERY).matches;
}

export function closeAppMenu(cancelled = false) {
  const was = _open;
  _open = null;
  if (!was) return;
  was.menu.remove();
  document.removeEventListener('pointerdown', was.outside, true);
  window.removeEventListener('resize', was.resize);
  if (cancelled) was.opts.onCancel?.();
  was.anchor?.focus?.();
}

function place(menu, anchor) {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const box = menu.getBoundingClientRect();
  const r = anchor && anchor.isConnected ? anchor.getBoundingClientRect() : null;
  let left = r ? r.right - box.width : (vw - box.width) / 2;
  let top = r ? r.bottom + 4 : (vh - box.height) / 2;
  if (r && top + box.height > vh - 8) top = Math.max(8, r.top - box.height - 4); // no room below: above it
  left = Math.max(8, Math.min(left, vw - box.width - 8));
  top = Math.max(8, Math.min(top, vh - box.height - 8));
  menu.style.left = `${Math.round(left)}px`;
  menu.style.top = `${Math.round(top)}px`;
}

/**
 * Opens the menu of an app.
 * @param {HTMLElement | null} anchor the button it opens from (focus goes back to it)
 * @param {{ title?: string, subtitle?: string, items: Array<any>, onCancel?: () => unknown }} opts
 */
export function openAppMenu(anchor, opts) {
  if (!desktopMenus()) return showBottomSheet(/** @type {any} */ (opts));
  closeAppMenu();
  const menu = document.createElement('div');
  menu.className = 'cw-menu';
  menu.setAttribute('role', 'menu');
  if (opts.title) menu.setAttribute('aria-label', opts.title);
  if (opts.title || opts.subtitle) {
    const head = document.createElement('div');
    head.className = 'cw-menu-head';
    const title = document.createElement('div');
    title.className = 'cw-menu-title';
    title.textContent = opts.title || '';
    head.append(title);
    if (opts.subtitle) {
      const sub = document.createElement('div');
      sub.className = 'cw-menu-sub';
      sub.textContent = opts.subtitle;
      head.append(sub);
    }
    menu.append(head);
  }
  const buttons = [];
  let group;
  for (const item of opts.items || []) {
    if (buttons.length && item.group !== group) {
      const sep = document.createElement('div');
      sep.className = 'cw-menu-sep';
      sep.setAttribute('role', 'separator');
      menu.append(sep);
    }
    group = item.group;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `cw-menu-item${item.destructive ? ' is-danger' : ''}`;
    btn.setAttribute('role', typeof item.checked === 'boolean' ? 'menuitemcheckbox' : 'menuitem');
    if (typeof item.checked === 'boolean') btn.setAttribute('aria-checked', String(item.checked));
    if (item.keys) btn.setAttribute('aria-keyshortcuts', item.keys);
    if (item.key) btn.dataset.key = item.key;
    if (item.icon) {
      const icon = document.createElement('span');
      icon.className = 'cw-menu-icon';
      icon.setAttribute('aria-hidden', 'true');
      icon.textContent = item.icon;
      btn.append(icon);
    }
    const label = document.createElement('span');
    label.textContent = item.label;
    btn.append(label);
    btn.addEventListener('click', () => {
      closeAppMenu();
      item.onClick?.();
    });
    buttons.push(btn);
    menu.append(btn);
  }
  menu.addEventListener('keydown', (e) => {
    const at = buttons.indexOf(/** @type {HTMLButtonElement} */ (document.activeElement));
    const go = (i) => buttons[(i + buttons.length) % buttons.length]?.focus();
    if (e.key === 'ArrowDown') go(at + 1);
    else if (e.key === 'ArrowUp') go(at - 1);
    else if (e.key === 'Home') go(0);
    else if (e.key === 'End') go(buttons.length - 1);
    else if (e.key === 'Escape' || e.key === 'Tab') return closeAppMenu(true);
    else return;
    e.preventDefault();
  });
  document.body.append(menu);
  place(menu, anchor);
  const outside = (e) => {
    if (!menu.contains(/** @type {Node} */ (e.target))) closeAppMenu(true);
  };
  const resize = () => closeAppMenu(true);
  _open = { menu, anchor, opts, outside, resize };
  // only while this menu is still the open one: a menu closed before this tick left a listener
  // behind that closed every later menu on any press, inside it too
  setTimeout(() => _open?.menu === menu && document.addEventListener('pointerdown', outside, true), 0);
  window.addEventListener('resize', resize);
  buttons[0]?.focus();
  return menu;
}
