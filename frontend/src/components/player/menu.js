/**
 * A small pop-up menu for the player (subtitles, sound, quality): role=menu with radio items, opened
 * from a button, driven by arrow keys, Home/End, Enter/Space and Escape (focus goes back to the button).
 * It sits inside the player, so it also works in full screen.
 */
import { html } from '../../html.js';

let _open = null;

export function closeMenu(focusButton = false) {
  if (!_open) return;
  const { el, button, onKey } = _open;
  _open = null;
  el.remove();
  document.removeEventListener('pointerdown', onKey.outside, true);
  button.setAttribute('aria-expanded', 'false');
  if (focusButton) button.focus();
}

export const menuOpen = () => Boolean(_open);

/**
 * sections: [{title?, items: [{label, checked?, radio?, hint?, onSelect, keepOpen?, key?}]}]
 * focusKey: the item (by key) to focus, e.g. after a setting changed and the menu was drawn again.
 */
export function openMenu(button, host, sections, label, focusKey = null) {
  if (_open && _open.button === button) {
    closeMenu(true);
    return null;
  }
  closeMenu();
  const el = document.createElement('div');
  el.className = 'kbp-menu';
  el.setAttribute('role', 'menu');
  el.setAttribute('aria-label', label);
  el.innerHTML = html`${sections.map(
    (s, si) => html`<div class="kbp-menu-section" role="group" aria-label="${s.title || label}">
      ${s.title ? html`<div class="kbp-menu-title" aria-hidden="true">${s.title}</div>` : ''}
      ${s.items.map((it, ii) => {
        const role = it.radio === false ? 'menuitem' : 'menuitemradio';
        return html`<button type="button" class="kbp-menu-item${it.checked ? ' is-checked' : ''}" role="${role}"
          ${role === 'menuitemradio' ? html`aria-checked="${it.checked ? 'true' : 'false'}"` : ''}${it.disabled ? html` disabled` : ''}${it.title ? html` title="${it.title}"` : ''} tabindex="-1"
          data-s="${si}" data-i="${ii}" data-key="${it.key || ''}"><span class="kbp-menu-check" aria-hidden="true"></span><span class="kbp-menu-label">${it.label}</span>${it.hint ? html`<span class="kbp-menu-hint">${it.hint}</span>` : ''}</button>`;
      })}
    </div>`
  )}`;
  host.appendChild(el);
  const buttons = Array.from(el.querySelectorAll('.kbp-menu-item'));
  const focusAt = (i) => buttons[(i + buttons.length) % buttons.length]?.focus();
  const choose = (btn) => {
    const it = sections[Number(btn.dataset.s)].items[Number(btn.dataset.i)];
    if (it.disabled || btn.disabled) return;
    if (!it.keepOpen) closeMenu(true);
    it.onSelect();
  };
  el.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement} */ (e.target).closest('.kbp-menu-item');
    e.stopPropagation();
    if (btn) choose(btn);
  });
  const onKey = (e) => {
    const i = buttons.indexOf(/** @type {any} */ (document.activeElement));
    const keys = {
      ArrowDown: () => focusAt(i + 1),
      ArrowUp: () => focusAt(i - 1),
      Home: () => focusAt(0),
      End: () => focusAt(buttons.length - 1),
      Escape: () => closeMenu(true),
      Tab: () => closeMenu(true),
      Enter: () => i >= 0 && choose(buttons[i]),
      ' ': () => i >= 0 && choose(buttons[i]),
    };
    const fn = keys[e.key];
    if (!fn) return;
    e.stopPropagation(); // the viewer's own keys (Space plays, Escape closes) wait
    if (e.key !== 'Tab') e.preventDefault();
    fn();
  };
  onKey.outside = (e) => {
    if (!el.contains(e.target) && !button.contains(e.target)) closeMenu();
  };
  el.addEventListener('keydown', onKey);
  document.addEventListener('pointerdown', onKey.outside, true);
  button.setAttribute('aria-expanded', 'true');
  _open = { el, button, onKey };
  const keyed = focusKey ? buttons.findIndex((b) => b.dataset.key === focusKey) : -1;
  const checked = buttons.findIndex((b) => b.classList.contains('is-checked'));
  focusAt(keyed >= 0 ? keyed : checked >= 0 ? checked : 0);
  return el;
}
