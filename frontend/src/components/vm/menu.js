/**
 * A menu button for the VM cards (Connect, More): real buttons in a role="menu" list, opened with a
 * click, Enter, Space or the down arrow; the arrows, Home and End move between the items; Escape
 * closes it and gives the focus back to its button. Colours come from the theme (VM rebuild: the
 * old Connect popover was divs on a hard-coded background and opened only for some machines).
 * An open list is lifted above everything (lift-menu.js), so the card it sits in no longer cuts it off.
 */
import { html } from '../../html.js';
import { dropMenu, liftMenu } from '../lift-menu.js';

/**
 * @typedef {{ cmd: string, label: string, hint?: string, danger?: boolean, disabled?: boolean }} MenuItem
 * A disabled item stays in the list with its hint saying why (a held Delete, VM redesign).
 */

/**
 * The markup of a menu button and its closed list.
 * `icon`: the label is an icon (raw markup) and the button is a round icon button without a caret.
 * @param {{ id: string, label: any, items: MenuItem[], primary?: boolean, aria?: string, icon?: boolean }} m
 */
export function menuHtml(m) {
  const cls = `btn-pill-toggle is-small vmx-menu-btn${m.primary ? ' is-primary' : ''}${m.icon ? ' is-icon' : ''}`;
  return html`<div class="vmx-menu-wrap">
    <button
      type="button"
      class="${cls}"
      aria-haspopup="menu"
      aria-expanded="false"
      aria-controls="${m.id}"
      ${m.aria ? html`aria-label="${m.aria}"` : ''}
    >
      <span>${m.label}</span>${m.icon ? '' : html`<span class="vmx-caret" aria-hidden="true"></span>`}
    </button>
    <div class="vmx-menu" id="${m.id}" role="menu" hidden>
      ${m.items.map(
        (it) =>
          html`<button
            type="button"
            role="menuitem"
            tabindex="-1"
            class="vmx-menu-item${it.danger ? ' is-danger' : ''}"
            data-cmd="${it.cmd}"
            ${it.disabled ? html`aria-disabled="true" title="${it.hint || ''}"` : ''}
          >
            <span class="vmx-menu-label">${it.label}</span>${
              it.hint ? html`<span class="vmx-menu-hint" translate="no">${it.hint}</span>` : ''
            }
          </button>`
      )}
    </div>
  </div>`;
}

const itemsOf = (menu) => /** @type {HTMLElement[]} */ (Array.from(menu.querySelectorAll('[role="menuitem"]')));

/** Closes one menu; `focusButton` gives the focus back to its button. */
export function closeMenu(wrap, focusButton = false) {
  const btn = /** @type {HTMLElement | null} */ (wrap?.querySelector('.vmx-menu-btn'));
  const menu = /** @type {HTMLElement | null} */ (wrap?.querySelector('.vmx-menu'));
  if (!btn || !menu) return;
  btn.setAttribute('aria-expanded', 'false');
  dropMenu(menu);
  menu.hidden = true;
  if (focusButton) btn.focus();
}

/** Closes every open VM menu except `keep`. */
export function closeAllMenus(keep = null) {
  document.querySelectorAll('.vmx-menu-wrap').forEach((w) => {
    if (w !== keep && w.querySelector('.vmx-menu-btn[aria-expanded="true"]')) closeMenu(w);
  });
}

function openMenu(wrap, focusLast = false) {
  closeAllMenus(wrap);
  const btn = wrap.querySelector('.vmx-menu-btn');
  const menu = /** @type {HTMLElement} */ (wrap.querySelector('.vmx-menu'));
  btn.setAttribute('aria-expanded', 'true');
  menu.hidden = false;
  const up = liftMenu(menu, btn, () => closeMenu(wrap));
  const items = itemsOf(menu);
  const to = focusLast ? items[items.length - 1] : items[0];
  to?.focus(up ? { preventScroll: true } : undefined);
}

function moveFocus(menu, delta, to = null) {
  const items = itemsOf(menu);
  if (!items.length) return;
  const at = items.indexOf(/** @type {HTMLElement} */ (document.activeElement));
  let next = to === 'first' ? 0 : to === 'last' ? items.length - 1 : at + delta;
  if (next < 0) next = items.length - 1;
  if (next >= items.length) next = 0;
  items[next].focus();
}

/**
 * Wires a menu: `onPick(cmd)` runs after the menu has closed.
 * @param {HTMLElement} wrap the .vmx-menu-wrap
 * @param {(cmd: string) => unknown} onPick
 */
export function bindMenu(wrap, onPick) {
  if (!wrap || wrap.dataset.bound === '1') return;
  wrap.dataset.bound = '1';
  const btn = /** @type {HTMLElement} */ (wrap.querySelector('.vmx-menu-btn'));
  const menu = /** @type {HTMLElement} */ (wrap.querySelector('.vmx-menu'));
  btn.addEventListener('click', (e) => {
    e.stopPropagation();
    if (btn.getAttribute('aria-expanded') === 'true') closeMenu(wrap);
    else openMenu(wrap);
  });
  btn.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      openMenu(wrap, e.key === 'ArrowUp');
    }
  });
  menu.addEventListener('keydown', (e) => {
    const keys = { ArrowDown: [1], ArrowUp: [-1], Home: [0, 'first'], End: [0, 'last'] };
    if (keys[e.key]) {
      e.preventDefault();
      moveFocus(menu, keys[e.key][0], keys[e.key][1] || null);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      closeMenu(wrap, true);
    } else if (e.key === 'Tab') {
      closeMenu(wrap);
    }
  });
  menu.addEventListener('click', (e) => {
    e.stopPropagation();
    const item = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[role="menuitem"]'));
    if (!item || item.getAttribute('aria-disabled') === 'true') return;
    closeMenu(wrap, true);
    onPick(item.dataset.cmd || '');
  });
  if (!document.body.dataset.vmxMenus) {
    document.body.dataset.vmxMenus = '1';
    document.addEventListener('click', () => closeAllMenus());
  }
}
