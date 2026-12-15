/**
 * The header's two menus (filescv-a, the boards FilesHome and FilesFolder): "New ▾" (a folder, a
 * text file) and the folder's own menu, the ▾ beside its name (Refresh, Go up, the views, hidden
 * items, live folders, split view, a new tab or window, tidying films, AI search). The original
 * buttons stay in the page, out of sight, and the menus press them, so every handler and key keeps
 * working. Before filescv-a these were the icon menus "View" and "More" (Files 3, design B).
 */
import { t } from '../i18n.js';
import { escapeHtml } from '../utils.js';

const CHEVRON =
  '<svg viewBox="0 0 24 24" width="12" height="12" stroke="currentColor" stroke-width="2.6" fill="none" stroke-linecap="round" aria-hidden="true"><path d="M6 9l6 6 6-6"></path></svg>';

/** The selectors a menu proxies, in menu order, with their names and how their state is read. */
export function menuItems(kind) {
  if (kind === 'new') {
    return [
      { sel: '.fm-new-folder-btn', role: 'menuitem', label: t('fm.new_folder', 'New folder') },
      { sel: '.fm-new-file-btn', role: 'menuitem', label: t('fmren.new_file', 'New text file') },
      { sel: '.fm-photo-import-btn', role: 'menuitem', label: t('phi.title', 'Bring photos home') },
      { sel: '.fm-new-tab-btn', role: 'menuitem', label: t('fmtab.new_tab_short', 'New tab') },
      { sel: '.fm-new-win-btn', role: 'menuitem', label: t('fm.m_new_window', 'New window') },
    ];
  }
  return [
    // a phone has no room for these in its header: the menu holds them while the header hides them
    { sel: '.fm-fwd-btn', role: 'menuitem', label: t('fm.forward', 'Forward'), spare: true },
    { sel: '.fm-settings-btn', role: 'menuitem', label: t('fmcfg.title', 'Files settings'), spare: true },
    { sel: '.fm-refresh-btn', role: 'menuitem', label: t('fm.refresh', 'Refresh') },
    { sel: '.fm-up-btn', role: 'menuitem', label: t('fm.go_up', 'Go up') },
    { sel: '.fm-btn-view-list', role: 'menuitemradio', label: t('fm.v_list', 'List') },
    { sel: '.fm-btn-view-compact', role: 'menuitemradio', label: t('fm.v_compact', 'Compact list') },
    { sel: '.fm-btn-view-icon', role: 'menuitemradio', label: t('fm.v_icons', 'Icons') },
    { sel: '.fm-btn-view-column', role: 'menuitemradio', label: t('fmcol.menu', 'Columns') }, // ADR 0022, desktop only
    { sel: '.fm-btn-hidden', role: 'menuitemcheckbox', label: t('fm.show_hidden', 'Show hidden items') },
    { sel: '.fm-btn-live', role: 'menuitemcheckbox', label: t('fmlive.menu', 'Live folders') }, // ADR 0019
    { sel: '.fm-split-btn', role: 'menuitemcheckbox', label: t('fmtab.split', 'Split view (F3)') },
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
 * Puts "New ▾" before Upload and the folder's menu (▾) after its path in the window's header;
 * returns the two buttons. `hiddenCount` tells how many hidden items the folder has: "Show hidden
 * items" says so.
 */
export function installToolbarMenus(windowEl, hiddenCount = null) {
  const bar = windowEl?.querySelector('.fm-toolbar');
  const anchor = bar?.querySelector('.fm-upload-btn');
  const path = bar?.querySelector('.fm-path-container');
  if (!bar || !anchor || !path || bar.querySelector('.fm-menu-btn')) return null;
  for (const it of [...menuItems('new'), ...menuItems('folder')]) {
    if (!it.spare) bar.querySelector(it.sel)?.classList.add('fm-moved');
  }
  const make = (kind, inner, name, cls) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = `fm-tool-btn fm-menu-btn fm-menu-${kind} ${cls}`;
    b.title = name;
    b.setAttribute('aria-label', name);
    b.setAttribute('aria-haspopup', 'menu');
    b.setAttribute('aria-expanded', 'false');
    b.innerHTML = inner;
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      openMenu(bar, b, kind, hiddenCount);
    });
    return b;
  };
  const newWord = t('fmtab.m_new', 'New');
  const added = make('new', `<span class="fm-word">${escapeHtml(newWord)}</span>${CHEVRON}`, newWord, 'fm-word-btn');
  const folder = make('folder', CHEVRON, t('fmw.folder_menu', 'This folder: view and more'), 'fm-folder-menu-btn');
  anchor.before(added);
  path.after(folder);
  return { new: added, folder };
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
    item.dataset.for = it.sel; // which button it presses (the journeys find it by this, in any language)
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
  // the folder's menu opens under its name; New under itself, its right edge at the button's
  const left = kind === 'folder' ? btn.offsetLeft - 8 : btn.offsetLeft + btn.offsetWidth - 220;
  menu.style.left = `${Math.max(0, left)}px`;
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
