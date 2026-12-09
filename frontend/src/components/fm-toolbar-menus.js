/**
 * Files 3 (owner's pick, 16 Nov 2026: design B): a calmer File Explorer toolbar. Back, Forward, Up,
 * the path, Refresh, Search, Upload and New folder stay as icons with names in their tooltips; the
 * view buttons and the rest move into two icon menus, "View" and "More". The original buttons stay
 * in the page, out of sight, and the menus press them, so every existing handler keeps working.
 */
import { t } from '../i18n.js';
import { escapeHtml } from '../utils.js';

/** View: sliders, so it does not look like Folders' three lines next to it on a phone */
const VIEW_SVG =
  '<svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round" aria-hidden="true"><line x1="4" y1="21" x2="4" y2="14"></line><line x1="4" y1="10" x2="4" y2="3"></line><line x1="12" y1="21" x2="12" y2="12"></line><line x1="12" y1="8" x2="12" y2="3"></line><line x1="20" y1="21" x2="20" y2="16"></line><line x1="20" y1="12" x2="20" y2="3"></line><line x1="1" y1="14" x2="7" y2="14"></line><line x1="9" y1="8" x2="15" y2="8"></line><line x1="17" y1="16" x2="23" y2="16"></line></svg>';
const NEW_SVG =
  '<svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path><line x1="12" y1="11" x2="12" y2="17"></line><line x1="9" y1="14" x2="15" y2="14"></line></svg>';
const MORE_SVG =
  '<svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><circle cx="5" cy="12" r="1"></circle><circle cx="12" cy="12" r="1"></circle><circle cx="19" cy="12" r="1"></circle></svg>';

/** The selectors a menu proxies, in menu order, with their names and how their state is read. */
export function menuItems(kind) {
  if (kind === 'new') {
    return [
      { sel: '.fm-new-folder-btn', role: 'menuitem', label: t('fm.new_folder', 'New folder') },
      { sel: '.fm-new-file-btn', role: 'menuitem', label: t('fmren.new_file', 'New text file') },
    ];
  }
  if (kind === 'view') {
    return [
      { sel: '.fm-btn-view-list', role: 'menuitemradio', label: t('fm.v_list', 'List') },
      { sel: '.fm-btn-view-compact', role: 'menuitemradio', label: t('fm.v_compact', 'Compact list') },
      { sel: '.fm-btn-view-icon', role: 'menuitemradio', label: t('fm.v_icons', 'Icons') },
      { sel: '.fm-btn-view-column', role: 'menuitemradio', label: t('fmcol.menu', 'Columns') }, // ADR 0022, desktop only
      { sel: '.fm-btn-hidden', role: 'menuitemcheckbox', label: t('fm.show_hidden', 'Show hidden items') },
      { sel: '.fm-btn-live', role: 'menuitemcheckbox', label: t('fmlive.menu', 'Live folders') }, // ADR 0019
      { sel: '.fm-split-btn', role: 'menuitemcheckbox', label: t('fmtab.split', 'Split view (F3)') },
      { sel: '.fm-details-btn', role: 'menuitemcheckbox', label: t('fmdet.panel', 'Details panel') },
    ];
  }
  return [
    // a phone has no room for these in its toolbar: More holds them while the toolbar hides them
    { sel: '.fm-fwd-btn', role: 'menuitem', label: t('fm.forward', 'Forward'), spare: true },
    { sel: '.fm-refresh-btn', role: 'menuitem', label: t('fm.refresh', 'Refresh'), spare: true },
    { sel: '.fm-settings-btn', role: 'menuitem', label: t('fmcfg.title', 'Files settings'), spare: true },
    { sel: '.fm-new-tab-btn', role: 'menuitem', label: t('fmtab.new_tab', 'New tab (Ctrl+Alt+T)') },
    { sel: '.fm-new-win-btn', role: 'menuitem', label: t('fm.m_new_window', 'New window') },
    { sel: '.fm-organize-btn', role: 'menuitem', label: t('fm.m_organize', 'Tidy films and series') },
    { sel: '.fm-ai-search-toggle', role: 'menuitemcheckbox', label: t('fm.m_ai', 'AI search') },
  ];
}

function shown(el) {
  return !!el && !el.hidden && el.style.display !== 'none' && !el.disabled;
}

/** A toolbar button the toolbar itself hides (a phone's narrow toolbar): More offers it instead. */
function sparedHere(el) {
  return typeof getComputedStyle === 'function' && getComputedStyle(el).display === 'none';
}

function isOn(el) {
  return el.classList.contains('active') || el.getAttribute('aria-pressed') === 'true';
}

/**
 * Puts New before New folder (which it holds, with New text file) and View and More after it in
 * the window's toolbar; returns the three buttons.
 * `hiddenCount` tells how many hidden items the folder has: "Show hidden items" says so (the note
 * under the list that did is gone).
 */
export function installToolbarMenus(windowEl, hiddenCount = null) {
  const bar = windowEl?.querySelector(':scope > .fm-toolbar');
  const anchor = bar?.querySelector('.fm-new-folder-btn');
  if (!bar || !anchor || bar.querySelector('.fm-menu-btn')) return null;
  for (const it of [...menuItems('new'), ...menuItems('view'), ...menuItems('more')]) {
    if (!it.spare) bar.querySelector(it.sel)?.classList.add('fm-moved');
  }
  // a group whose buttons all moved would leave its empty frame behind
  for (const g of bar.querySelectorAll('.fm-view-mode-group, .fm-aux-tool-group')) {
    if ([...g.children].every((c) => c.classList.contains('fm-moved'))) g.classList.add('fm-moved');
  }
  const make = (kind, svg, name) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = `fm-tool-btn fm-menu-btn fm-menu-${kind}`;
    b.title = name;
    b.setAttribute('aria-label', name);
    b.setAttribute('aria-haspopup', 'menu');
    b.setAttribute('aria-expanded', 'false');
    b.innerHTML = svg;
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      openMenu(bar, b, kind, hiddenCount);
    });
    return b;
  };
  const added = make('new', NEW_SVG, t('fmtab.m_new', 'New'));
  const view = make('view', VIEW_SVG, t('fm.m_view', 'View'));
  const more = make('more', MORE_SVG, t('fm.m_more', 'More'));
  anchor.before(added);
  anchor.after(view, more);
  return { new: added, view, more };
}

function closeMenus(bar) {
  bar.querySelectorAll('.fm-menu').forEach((m) => m.remove());
  bar.querySelectorAll('.fm-menu-btn').forEach((b) => b.setAttribute('aria-expanded', 'false'));
}

/** Opens a menu under its button; each item presses the original button. */
export function openMenu(bar, btn, kind, hiddenCount = null) {
  const was = btn.getAttribute('aria-expanded') === 'true';
  closeMenus(bar);
  if (was) return null;
  const menu = document.createElement('div');
  menu.className = 'fm-menu';
  menu.setAttribute('role', 'menu');
  menu.setAttribute('aria-label', btn.getAttribute('aria-label') || '');
  for (const it of menuItems(kind)) {
    const orig = /** @type {HTMLElement | null} */ (bar.querySelector(it.sel));
    if (!shown(orig) || (it.spare && !sparedHere(orig))) continue;
    const item = document.createElement('button');
    item.type = 'button';
    item.className = 'fm-menu-item';
    item.setAttribute('role', it.role);
    let text = it.label;
    if (it.sel === '.fm-btn-hidden' && typeof hiddenCount === 'function' && !isOn(orig)) {
      const n = Number(hiddenCount()) || 0;
      if (n) text = t('fmw.show_hidden_n', 'Show hidden items ({n})', { n });
    }
    if (it.role !== 'menuitem') item.setAttribute('aria-checked', isOn(orig) ? 'true' : 'false');
    item.innerHTML = `<span class="fm-menu-check" aria-hidden="true">${it.role !== 'menuitem' && isOn(orig) ? '✓' : ''}</span><span>${escapeHtml(text)}</span>`;
    if (orig.dataset.note) {
      // a word about the entry (live folders on Unraid, a sleeping disk), read out with it
      const note = document.createElement('small');
      note.className = 'fm-menu-note';
      note.textContent = orig.dataset.note;
      item.lastElementChild?.append(note);
    }
    item.addEventListener('click', (e) => {
      e.stopPropagation();
      closeMenus(bar);
      orig.click();
      btn.focus();
    });
    menu.append(item);
  }
  menu.addEventListener('keydown', (e) => {
    const items = /** @type {HTMLElement[]} */ ([...menu.querySelectorAll('.fm-menu-item')]);
    const i = items.indexOf(/** @type {HTMLElement} */ (document.activeElement));
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      closeMenus(bar);
      btn.focus();
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      items[(i + 1) % items.length]?.focus();
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      items[(i - 1 + items.length) % items.length]?.focus();
    }
  });
  btn.after(menu);
  btn.setAttribute('aria-expanded', 'true');
  menu.style.left = `${Math.max(0, btn.offsetLeft + btn.offsetWidth - 220)}px`;
  /** @type {HTMLElement | null} */ (menu.querySelector('.fm-menu-item'))?.focus();
  const away = (e) => {
    if (!menu.contains(/** @type {Node} */ (e.target))) {
      closeMenus(bar);
      document.removeEventListener('click', away, true);
    }
  };
  document.addEventListener('click', away, true);
  return menu;
}
