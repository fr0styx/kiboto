/**
 * The viewer's "More" menu: every action in one list, so on a phone (where the toolbar has room
 * for a few buttons) nothing is out of reach. A drop-down on a computer, a sheet from the bottom
 * on a phone (image-viewer.css). Arrow keys move, Escape closes and gives focus back.
 */
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';

/**
 * @typedef {{id: string, label: string, icon?: string, onSelect: () => void, pressed?: boolean,
 *   danger?: boolean, hidden?: boolean}} MenuItem
 */

let _close = /** @type {null | (() => void)} */ (null);

export function closeMenu() {
  if (_close) _close();
}

/** The menu's markup: its title, one button per item, Cancel. @param {any[]} shown @param {string} title */
function menuHtml(shown, title) {
  return (
    `<div class="iv-menu-title" aria-hidden="true">${escapeHtml(title)}</div>` +
    shown
      .map(
        (i, n) =>
          `<button type="button" role="${i.pressed === undefined ? 'menuitem' : 'menuitemcheckbox'}" class="iv-menu-item${i.danger ? ' is-danger' : ''}" data-n="${n}" tabindex="-1"${i.pressed === undefined ? '' : ` aria-checked="${i.pressed}"`}>${i.icon || ''}<span>${escapeHtml(i.label)}</span></button>`
      )
      .join('') +
    `<button type="button" class="iv-menu-cancel" tabindex="-1">${escapeHtml(t('common.cancel', 'Cancel'))}</button>`
  );
}

/**
 * @param {HTMLElement} anchor the button that opened it
 * @param {MenuItem[]} items
 * @param {string} title
 */
export function openMenu(anchor, items, title) {
  closeMenu();
  const host = /** @type {HTMLElement} */ (anchor.closest('.quicklook-modal') || document.body);
  const shown = items.filter((i) => !i.hidden);
  const menu = document.createElement('div');
  menu.className = 'iv-menu';
  menu.setAttribute('role', 'menu');
  menu.setAttribute('aria-label', title);
  menu.innerHTML = menuHtml(shown, title);
  host.appendChild(menu);
  // on a phone it is a sheet at the foot of the viewer (image-viewer.css); elsewhere under its button
  const sheet =
    document.body.classList.contains('phone-shell') ||
    (typeof matchMedia === 'function' && matchMedia('(max-width: 600px)').matches);
  if (!sheet) {
    const r = anchor.getBoundingClientRect();
    const hr = host.getBoundingClientRect();
    menu.style.top = `${Math.round(r.bottom - hr.top + 6)}px`;
    menu.style.right = `${Math.max(8, Math.round(hr.right - r.right))}px`;
  }
  anchor.setAttribute('aria-expanded', 'true');

  const all = /** @type {HTMLElement[]} */ (Array.from(menu.querySelectorAll('button')));
  // Cancel shows only on a phone; arrow keys skip what isn't drawn
  const shownButtons = () => {
    const drawn = all.filter((b) => b.getClientRects().length > 0);
    return drawn.length ? drawn : all;
  };
  const focusAt = (/** @type {number} */ n) => {
    const list = shownButtons();
    list[(n + list.length) % list.length]?.focus();
  };
  const close = (refocus = true) => {
    menu.remove();
    anchor.setAttribute('aria-expanded', 'false');
    document.removeEventListener('pointerdown', outside, true);
    _close = null;
    if (refocus && anchor.isConnected) anchor.focus();
  };
  const outside = (/** @type {Event} */ e) => {
    if (!menu.contains(/** @type {Node} */ (e.target)) && e.target !== anchor) close(false);
  };
  menu.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement|null} */ (/** @type {HTMLElement} */ (e.target).closest('button'));
    if (!btn) return;
    e.stopPropagation();
    if (btn.classList.contains('iv-menu-cancel')) return close();
    const item = shown[Number(btn.dataset.n)];
    close();
    item?.onSelect();
  });
  menu.addEventListener('keydown', (e) => {
    const list = shownButtons();
    const i = list.indexOf(/** @type {HTMLElement} */ (document.activeElement));
    const moves = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: list.length - 1 };
    if (e.key in moves) {
      e.preventDefault();
      focusAt(moves[/** @type {keyof typeof moves} */ (e.key)]);
    } else if (e.key === 'Escape' || e.key === 'Tab') {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
    e.stopPropagation(); // the viewer's keys (F, 0-5, arrows) wait until the menu is closed
  });
  document.addEventListener('pointerdown', outside, true);
  _close = close;
  focusAt(0);
  return close;
}
