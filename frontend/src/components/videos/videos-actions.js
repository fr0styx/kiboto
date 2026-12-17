/**
 * What a person can do with a video from its card's "More" menu, a long press, a right click or
 * its detail page: play, details, mark watched or not watched, take it off Continue watching, add
 * it to My list or a family list, show it in File Explorer. Marks and lists are kept by path on the
 * NAS (POST /api/videos/marks, /api/videos/lists/...), so nothing opens the file and a sleeping
 * drive stays asleep. On phones the menu is a sheet at the bottom of the window.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

export const LONG_PRESS_MS = 550;

export function mark(paths, action) {
  return api.post('/api/videos/marks', { paths, action });
}

export function changeList(id, paths, action) {
  return api.post(`/api/videos/lists/${encodeURIComponent(String(id))}/items`, { paths, action });
}

/** A list's name as people see it: "My list" for one's own. */
export function listName(list) {
  return list && list.family ? list.name : t('vlist.mine', 'My list');
}

/**
 * The menu's entries for one video.
 * ctx: {item, where ('continue' | 'list' | ''), listId, lists: [{id, name, family, can_edit}], inLists: [ids]}
 */
export function menuEntries(ctx) {
  const it = ctx.item || {};
  const p = it.progress || (it.position != null ? it : null);
  const done = Boolean(p && p.finished);
  const inLists = new Set((ctx.inLists || []).map(String));
  const out = [
    { act: 'play', label: t('vdet.play', 'Play') },
    { act: 'details', label: t('vmark.details', 'Details') },
  ];
  if (it.kind === 'episode' && it.show_key) out.push({ act: 'show', label: t('vhome.go_show', 'Go to show') });
  out.push(
    done
      ? { act: 'unwatched', label: t('vmark.unwatched', 'Mark as not watched') }
      : { act: 'watched', label: t('vmark.watched', 'Mark as watched') }
  );
  if (ctx.where === 'continue') out.push({ act: 'hide', label: t('vmark.hide', 'Remove from Up next') });
  for (const list of ctx.lists || []) {
    if (!list.can_edit) continue;
    const id = String(list.id);
    const name = listName(list);
    out.push(
      inLists.has(id) || (ctx.where === 'list' && String(ctx.listId) === id)
        ? { act: 'list-remove', arg: id, label: t('vlist.remove_from', 'Remove from {name}', { name }) }
        : { act: 'list-add', arg: id, label: t('vlist.add_to', 'Add to {name}', { name }) }
    );
  }
  out.push({ act: 'files', label: t('vapp.show_in_files', 'Show in Files') });
  return out;
}

/**
 * The menu's markup. An entry is {act, arg?, label}; {head} starts a group under a small heading;
 * an entry with `checked` is one choice of a group (a radio item with a tick when chosen).
 */
export function menuHtml(entries, title, lines = /** @type {string[]} */ ([])) {
  const items = entries.filter((e) => !e.head);
  return html`<div class="vapp-menu-sheet" role="${items.length ? 'menu' : 'dialog'}" aria-label="${title}" tabindex="-1">
    <div class="vapp-menu-title">${title}</div>
    ${lines.map((line) => html`<p class="vapp-menu-line">${line}</p>`)}
    ${entries.map((e) =>
      e.head
        ? html`<div class="vapp-menu-group" role="presentation">${e.head}</div>`
        : e.checked != null
          ? html`<button type="button" role="menuitemradio" aria-checked="${e.checked ? 'true' : 'false'}" class="vapp-menu-item" data-vmenu="${e.act}" data-vmenu-arg="${e.arg || ''}"><span class="vapp-menu-tick" aria-hidden="true">${e.checked ? html`<svg class="zi" focusable="false"><use href="/zi-sprite.svg#zi-check"/></svg>` : ''}</span>${e.label}</button>`
          : html`<button type="button" role="menuitem" class="vapp-menu-item" data-vmenu="${e.act}" data-vmenu-arg="${e.arg || ''}">${e.label}</button>`
    )}
  </div>`;
}

/**
 * Opens the menu in `host` (the window) near `anchor`; `run(act, arg)` does what was picked; `lines`
 * are words above the entries (the library line's details). Returns a function that closes it.
 * Escape, a click outside and picking an entry close it.
 */
export function openMenu(host, anchor, entries, title, run, lines = /** @type {string[]} */ ([])) {
  host.querySelector('.vapp-menu')?.remove();
  const box = document.createElement('div');
  box.className = 'vapp-menu';
  box.innerHTML = String(menuHtml(entries, title, lines));
  host.append(box);
  const hostRect = host.getBoundingClientRect();
  const at = anchor && anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : null;
  if (at && hostRect.width) {
    // inside the window, under the button (above it when there is no room below); on phones the
    // stylesheet makes it a sheet at the bottom instead
    const left = Math.max(8, Math.min(at.left - hostRect.left, hostRect.width - 248));
    const tall = box.offsetHeight || 0;
    const below = at.bottom - hostRect.top + 4;
    const top = below + tall > hostRect.height - 8 ? Math.max(8, at.top - hostRect.top - tall - 4) : below;
    box.style.setProperty('--vmenu-left', `${Math.round(left)}px`);
    box.style.setProperty('--vmenu-top', `${Math.round(top)}px`);
  }
  const close = () => {
    box.remove();
    document.removeEventListener('mousedown', outside, true);
    document.removeEventListener('touchstart', outside, true);
    anchor?.focus?.();
  };
  const outside = (e) => {
    if (!box.contains(/** @type {Node} */ (e.target))) close();
  };
  box.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement} */ (e.target).closest('[data-vmenu]');
    if (!btn) return;
    const d = /** @type {HTMLElement} */ (btn).dataset;
    close();
    run(d.vmenu || '', d.vmenuArg || '');
  });
  box.addEventListener('keydown', (e) => {
    const items = /** @type {HTMLElement[]} */ ([...box.querySelectorAll('.vapp-menu-item')]);
    const i = items.indexOf(/** @type {HTMLElement} */ (document.activeElement));
    if (e.key === 'Escape') {
      e.stopPropagation();
      close();
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const n = items.length;
      items[(i + (e.key === 'ArrowDown' ? 1 : n - 1)) % n]?.focus();
    }
  });
  document.addEventListener('mousedown', outside, true);
  document.addEventListener('touchstart', outside, { capture: true, passive: true });
  /** @type {HTMLElement | null} */ (
    box.querySelector('.vapp-menu-item') || box.querySelector('.vapp-menu-sheet')
  )?.focus();
  return close;
}

/**
 * A long press on a card opens its menu (phones have no right click). Returns the listeners'
 * remover. `onPress(card)` gets the card's element.
 */
export function bindLongPress(root, onPress, wait = LONG_PRESS_MS) {
  let timer = /** @type {any} */ (null);
  let fired = false;
  const start = (e) => {
    const card = /** @type {HTMLElement} */ (e.target).closest?.('[data-vapp-item]');
    if (!card) return;
    fired = false;
    clearTimeout(timer);
    timer = setTimeout(() => {
      fired = true;
      onPress(card);
    }, wait);
  };
  const stop = () => clearTimeout(timer);
  const swallow = (e) => {
    if (fired) {
      e.preventDefault();
      e.stopPropagation();
      fired = false;
    }
  };
  root.addEventListener('touchstart', start, { passive: true });
  root.addEventListener('touchend', stop);
  root.addEventListener('touchmove', stop, { passive: true });
  root.addEventListener('click', swallow, true);
  return () => {
    clearTimeout(timer);
    root.removeEventListener('touchstart', start);
    root.removeEventListener('touchend', stop);
    root.removeEventListener('touchmove', stop);
    root.removeEventListener('click', swallow, true);
  };
}
