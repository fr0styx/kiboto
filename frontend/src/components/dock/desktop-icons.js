// Desktop icons: placement, dragging and arrangement.
// Part of dock.js, split out by ARC-5.

import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { openCommandPalette as openSpotlight, initCommandPalette as initSpotlight } from '../command-palette.js';
import {
  GONE_ICONS,
  SHORTCUTS_STORAGE_KEY,
  getCustomShortcuts,
  initDesktopShortcuts,
  removeDesktopShortcut,
  openAddDesktopShortcutModal,
} from '../desktop-shortcuts.js';
import { KibotoEventBus } from '../../event-bus.js';
import { animateWindowRectFLIP } from './window-motion.js';
import { KNOWN_APPS } from './apps.js';
import { DockManager } from './dock-manager.js';
import { initDesktopLasso } from './lasso-lazy.js';
import { restoreWindowsAfterWiden } from './window-state.js';
import { isCompact } from '../../device.js';
import { noteHidden, readHints } from '../../boot-hints.js';
import {
  ICON_W,
  ICON_H,
  PITCH_X,
  PITCH_Y,
  ORIGIN_X,
  ORIGIN_Y,
  colLeft,
  rowTop,
  snapToGrid,
  migrateSaved,
  stampGrid,
} from './icon-grid.js';

export function initDraggableDesktopIcons() {
  const storageKey = 'kiboto_desktop_icon_positions_v3'; // gitleaks:allow (a storage key name)
  const readSaved = () => {
    try {
      const raw = localStorage.getItem(storageKey);
      const parsed = raw ? JSON.parse(raw) : null;
      const saved = parsed && typeof parsed === 'object' ? parsed : {};
      // spots saved on the older, narrower grid move onto this one once (the account keeps them so)
      const gone = GONE_ICONS.filter((id) => id in saved);
      gone.forEach((id) => delete saved[id]);
      if (migrateSaved(saved) || gone.length) localStorage.setItem(storageKey, JSON.stringify(saved));
      return saved;
    } catch (e) {
      return {};
    }
  };
  let savedPositions = readSaved();
  const persist = () => localStorage.setItem(storageKey, JSON.stringify(stampGrid(savedPositions)));

  // Initialize stored custom shortcuts into DOM
  initDesktopShortcuts();

  // Desktop icons on one grid (icon-grid.js): the same gap beside and below each icon
  const slot = (col, row) => ({ defaultLeft: colLeft(col), defaultTop: rowTop(row) });
  const defaultIconConfigs = [
    { id: 'management-desktop-icon', ...slot(0, 0) },
    { id: 'containers-desktop-icon', ...slot(0, 1) },
    { id: 'vm-desktop-icon', ...slot(0, 2) },
    { id: 'fm-desktop-icon', ...slot(0, 3) },
    { id: 'rb-desktop-icon', ...slot(0, 4) },
    { id: 'dh-desktop-icon', ...slot(0, 5) },
    // the apps' icons start a second column; a desktop already arranged gets them in a free spot
    // (refreshIconPositions: icons someone placed keep theirs), its other icons stay where they are
    { id: 'photos-desktop-icon', ...slot(1, 0) },
    { id: 'videos-desktop-icon', ...slot(1, 1) },
    { id: 'notes-desktop-icon', ...slot(1, 2) },
  ];

  // An icon the person can't open (their role) is hidden (hide-marks.js): it takes no
  // place, so the icons they can open close up instead of leaving gaps. includeHidden: every icon,
  // for what must also hold once a hidden one shows again (dragging).
  // Until the account is known, the icons its rights hid at the last visit stay out (boot-hints.js
  // hid them before the first paint), so the first layout is the one the person saw (instant refresh)
  const hiddenBefore = new Set(readHints().hide || []);
  const isShown = (el) =>
    el.style.display !== 'none' && !el.classList.contains('hidden') && !el.hidden && !hiddenBefore.has(el.id);
  const getAllIconElements = (includeHidden = false) => {
    const defaultIds = [
      'management-desktop-icon',
      'containers-desktop-icon',
      'vm-desktop-icon',
      'fm-desktop-icon',
      'rb-desktop-icon',
      'dh-desktop-icon',
      'photos-desktop-icon',
      'videos-desktop-icon',
      'notes-desktop-icon',
    ];
    const elements = [];
    const seen = new Set();
    defaultIds.forEach((id) => {
      const el = document.getElementById(id);
      if (el && (includeHidden || isShown(el))) {
        elements.push({ id, el });
        seen.add(id);
      }
    });
    document
      .querySelectorAll('#desktop-icons-container .chassis-hero-box, .chassis-workbench-stage .chassis-hero-box')
      .forEach((el) => {
        if (el.id && !seen.has(el.id) && (includeHidden || isShown(el))) {
          elements.push({ id: el.id, el });
          seen.add(el.id);
        }
      });
    return elements;
  };

  // Desktop Icon Context Menu
  let ctxMenu = document.getElementById('desktop-ctx-menu');
  if (!ctxMenu) {
    ctxMenu = document.createElement('div');
    ctxMenu.id = 'desktop-ctx-menu';
    ctxMenu.className = 'os-context-menu desktop-context-menu';
    ctxMenu.style.display = 'none';
    document.body.appendChild(ctxMenu);
  }

  const hideMenuOnKey = (ev) => {
    if (ev.key === 'Escape') hideMenu();
  };

  const hideMenu = (ev) => {
    if (ev && ev.target && ev.target.closest?.('#desktop-ctx-menu')) return;
    if (ctxMenu) ctxMenu.style.display = 'none';
    document.removeEventListener('pointerdown', hideMenu);
    document.removeEventListener('click', hideMenu);
    document.removeEventListener('keydown', hideMenuOnKey);
    window.removeEventListener('blur', hideMenu);
  };

  const wireHide = () => {
    setTimeout(() => {
      document.addEventListener('pointerdown', hideMenu);
      document.addEventListener('click', hideMenu);
      document.addEventListener('keydown', hideMenuOnKey);
      window.addEventListener('blur', hideMenu);
    }, 100);
  };

  // where an icon stands: its left/top as set (a hovered or dragged icon is scaled, which moves the
  // box the browser reports by a few pixels), else where the browser draws it
  const standsAt = (el) => {
    const left = parseFloat(el.style.left);
    const top = parseFloat(el.style.top);
    if (Number.isFinite(left) && Number.isFinite(top)) return { left, top };
    const rect = el.getBoundingClientRect();
    return { left: rect.left, top: rect.top };
  };

  const isPositionOccupied = (left, top, placedList, excludeId) => {
    return placedList.some((p) => {
      if (excludeId && p.id === excludeId) return false;
      return Math.abs(left - p.left) < 80 && Math.abs(top - p.top) < 70;
    });
  };

  const findNextFreeSlot = (startLeft, startTop, placedList, maxLeft, maxTop, excludeId) => {
    const [GRID_X, GRID_Y, OFFSET_X, OFFSET_Y] = [PITCH_X, PITCH_Y, ORIGIN_X, ORIGIN_Y];
    const startCol = Math.max(0, Math.round((startLeft - OFFSET_X) / GRID_X));
    const startRow = Math.max(0, Math.round((startTop - OFFSET_Y) / GRID_Y));
    const maxRows = Math.max(3, Math.floor((maxTop - OFFSET_Y) / GRID_Y) + 1);

    // 1. Try subsequent rows down the current column first
    for (let r = startRow + 1; r < maxRows; r++) {
      const testLeft = OFFSET_X + startCol * GRID_X;
      const testTop = OFFSET_Y + r * GRID_Y;
      if (testLeft <= maxLeft && testTop <= maxTop && !isPositionOccupied(testLeft, testTop, placedList, excludeId)) {
        return { left: testLeft, top: testTop };
      }
    }

    // 2. Try other columns (wrap to next columns first, then earlier columns if needed)
    for (let colOffset = 1; colOffset < 12; colOffset++) {
      const col = (startCol + colOffset) % 12;
      for (let r = 0; r < maxRows; r++) {
        const testLeft = OFFSET_X + col * GRID_X;
        const testTop = OFFSET_Y + r * GRID_Y;
        if (testLeft <= maxLeft && testTop <= maxTop && !isPositionOccupied(testLeft, testTop, placedList, excludeId)) {
          return { left: testLeft, top: testTop };
        }
      }
    }

    // 3. Fallback: nudge downwards
    let fallbackTop = startTop + GRID_Y;
    while (fallbackTop <= maxTop && isPositionOccupied(startLeft, fallbackTop, placedList, excludeId)) {
      fallbackTop += GRID_Y;
    }
    return { left: startLeft, top: Math.min(fallbackTop, maxTop) };
  };

  const bottomClearance = () => {
    const d = document.getElementById('os-dock-container');
    if (
      d &&
      (d.classList.contains('dock-pos-left') ||
        d.classList.contains('dock-pos-top') ||
        d.classList.contains('dock-autohide'))
    )
      return 24;
    const dockRect = document.getElementById('os-dock')?.getBoundingClientRect?.();
    const dh = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--dock-height'));
    const px = dockRect && dockRect.height > 0 ? dockRect.height + 16 : Number.isFinite(dh) && dh > 0 ? dh + 16 : NaN;
    return Number.isFinite(px) && px > 0 ? Math.max(76, Math.round(px) + 12) : 84;
  };

  const alignGrid = () => {
    if (isCompact()) return;
    const icons = getAllIconElements();
    const placedInGrid = [];
    const maxLeft = Math.max(ORIGIN_X, window.innerWidth - ICON_W - 10);
    const maxTop = Math.max(ORIGIN_Y, window.innerHeight - ICON_H - bottomClearance());

    icons.forEach(({ id, el }) => {
      const here = standsAt(el);
      const spot = snapToGrid(here.left, here.top, maxLeft, maxTop);
      let snapLeft = spot.left;
      let snapTop = spot.top;

      if (isPositionOccupied(snapLeft, snapTop, placedInGrid, id)) {
        const freeSlot = findNextFreeSlot(snapLeft, snapTop, placedInGrid, maxLeft, maxTop, id);
        snapLeft = freeSlot.left;
        snapTop = freeSlot.top;
      }

      placedInGrid.push({ id, left: snapLeft, top: snapTop });
      el.style.left = snapLeft + 'px';
      el.style.top = snapTop + 'px';
      savedPositions[id] = { left: snapLeft, top: snapTop };
    });
    persist();
    KibotoEventBus.emit('desktop-prefs:changed');
    hideMenu();
  };
  window.alignDesktopGrid = alignGrid;

  const sortByName = () => {
    if (isCompact()) return;
    const maxH = typeof window !== 'undefined' ? window.innerHeight - bottomClearance() : 700;
    import('./icon-key-move.js')
      .then((m) =>
        m.sortDesktopIconsByName({
          icons: getAllIconElements(),
          maxH,
          colLeft,
          rowTop,
          ICON_H,
          savedPositions,
          persist,
          onDone: () => {
            KibotoEventBus.emit('desktop-prefs:changed');
            hideMenu();
          },
        })
      )
      .catch(() => {});
  };
  window.sortDesktopIcons = sortByName;
  window.openAddDesktopShortcutModal = openAddDesktopShortcutModal;

  /** The icon's menu by keyboard: Shift+F10 or the Menu key focus its first item (a11y.js), the arrow keys move
   *  between items, Enter or Space picks one, Escape closes it and goes back to the icon (OS10-UI-16). */
  const menuKeys = (menu, iconEl) => {
    menu.setAttribute('role', 'menu');
    const items = /** @type {HTMLElement[]} */ ([...menu.querySelectorAll('.ctx-item')]);
    items.forEach((item) => {
      item.setAttribute('role', 'menuitem');
      item.tabIndex = -1;
    });
    menu.onkeydown = (e) => {
      const at = items.indexOf(/** @type {HTMLElement} */ (document.activeElement));
      let next = -1;
      if (e.key === 'ArrowDown') next = (at + 1) % items.length;
      else if (e.key === 'ArrowUp') next = (at - 1 + items.length) % items.length;
      else if (e.key === 'Home') next = 0;
      else if (e.key === 'End') next = items.length - 1;
      else if ((e.key === 'Enter' || e.key === ' ') && at >= 0) items[at].click();
      else if (e.key === 'Escape') {
        hideMenu();
        iconEl.focus();
      } else return;
      e.preventDefault();
      e.stopPropagation();
      if (next >= 0) items[next].focus();
    };
  };

  const wireGridAndSort = () => {
    document.getElementById('ctx-align-grid')?.addEventListener('click', alignGrid);
    document.getElementById('ctx-sort-name')?.addEventListener('click', sortByName);
  };

  document.body.addEventListener('contextmenu', (e) => {
    if (typeof (/** @type {HTMLElement} */ (e.target)?.closest) !== 'function') return;
    if (
      /** @type {HTMLElement} */ (e.target).closest(
        'input, textarea, select, [contenteditable="true"], .monaco-editor, #ci-logs-terminal, .terminal, .code-editor, a[href], ' +
          '.smart-modal-window, .smart-modal-backdrop, .os-window, .management-window, #management-window, ' +
          '#console-window, .notif-center-window, #notif-center-panel, .desktop-widget, #kb-start, ' +
          '.os-context-menu, #os-dock-container, .suite-navbar, .slide-drawer'
      )
    ) {
      return;
    }

    const iconEl = /** @type {HTMLElement} */ (e.target).closest('.chassis-hero-box');
    if (iconEl) {
      e.preventDefault();
      // Ensure the background desktop context menu is closed
      window.hideDesktopContextMenu?.();

      const iconAppId =
        {
          'management-desktop-icon': 'management',
          'containers-desktop-icon': 'containers',
          'vm-desktop-icon': 'vm',
          'fm-desktop-icon': 'fm',
          'rb-desktop-icon': 'fm',
          'dh-desktop-icon': 'drive-health',
        }[iconEl.id] ||
        iconEl.dataset.app ||
        null;

      const openLabel = t('dock.open_app', 'Open');
      const nameEl = iconEl.querySelector('.icon-text');
      const iconName = nameEl ? (nameEl.innerText || nameEl.textContent || '').trim() : '';
      const isCustom = iconEl.classList.contains('custom-desktop-shortcut') || !!iconEl.dataset.shortcutId;
      // the app the icon opens can sit in the dock too (the Recycle Bin opens File Explorer: no pin)
      const pinId =
        !isCustom && iconEl.id !== 'rb-desktop-icon' && iconAppId && KNOWN_APPS[iconAppId] ? iconAppId : null;
      const pinned = pinId ? DockManager.isPinned(pinId) : false;

      ctxMenu.innerHTML = `
        <div class="ctx-item" id="ctx-open-app">
          <span class="cxm-ico">▶</span>
          <span>${escapeHtml(openLabel)}${iconName ? ` ${escapeHtml(iconName)}` : ''}</span>
        </div>
        ${
          iconAppId === 'fm'
            ? `
          <div class="ctx-item" id="ctx-new-window">
            <span class="cxm-ico">🪟</span>
            <span>${escapeHtml(t('dock.new_fm_window', 'New Window'))}</span>
          </div>
        `
            : ''
        }
        ${
          pinId
            ? `
          <div class="ctx-item" id="ctx-pin-dock">
            <span class="cxm-ico">${pinned ? '📌' : '📍'}</span>
            <span>${escapeHtml(pinned ? t('dock.unpin', 'Unpin from Dock') : t('dock.pin', 'Pin to Dock'))}</span>
          </div>
        `
            : ''
        }
        ${
          isCompact()
            ? ''
            : `<div class="ctx-item" id="ctx-move-icon" data-i18n-title="desktop.move_icon_hint" title="${escapeHtml(t('desktop.move_icon_hint', 'Move it with the arrow keys, then press Enter. Escape puts it back.'))}">
          <span class="cxm-ico">➡</span>
          <span>${escapeHtml(t('desktop.move_icon', 'Move'))}</span>
        </div>`
        }
        <div class="cxm-sep"></div>
        <div class="ctx-item" id="ctx-align-grid">📐 ${t('desktop.align_grid', 'Align to grid')}</div>
        <div class="ctx-item" id="ctx-sort-name">🔤 ${t('desktop.sort_name', 'Sort by name')}</div>
        ${
          isCustom
            ? `
          <div class="cxm-sep"></div>
          <div class="ctx-item cxm-danger" id="ctx-remove-shortcut">
            <span class="cxm-ico">🗑️</span>
            <span>${escapeHtml(t('dock.remove_shortcut', 'Remove from the desktop'))}</span>
          </div>
        `
            : ''
        }
      `;

      document.getElementById('ctx-open-app')?.addEventListener('click', (ev) => {
        ev.stopPropagation();
        hideMenu();
        if (iconAppId && KNOWN_APPS[iconAppId]?.launch) {
          KNOWN_APPS[iconAppId].launch();
        } else {
          iconEl.click();
        }
      });

      document.getElementById('ctx-move-icon')?.addEventListener('click', (ev) => {
        ev.stopPropagation();
        hideMenu();
        if (iconEl.id) moveIconWithKeys(iconEl, iconEl.id);
      });

      document.getElementById('ctx-pin-dock')?.addEventListener('click', (ev) => {
        ev.stopPropagation();
        hideMenu();
        if (pinId) DockManager.togglePin(pinId);
      });

      document.getElementById('ctx-new-window')?.addEventListener('click', (ev) => {
        ev.stopPropagation();
        hideMenu();
        if (typeof window.openNewFileManagerWindow === 'function') {
          window.openNewFileManagerWindow();
        }
      });

      if (isCustom) {
        document.getElementById('ctx-remove-shortcut')?.addEventListener('click', (ev) => {
          ev.stopPropagation();
          hideMenu();
          removeDesktopShortcut(iconEl.id);
        });
      }

      wireGridAndSort();
      wireHide();
      menuKeys(ctxMenu, iconEl);

      ctxMenu.style.display = 'block';
      const menuW = 190;
      const menuH = ctxMenu.offsetHeight || 100;
      const left = Math.max(10, Math.min(window.innerWidth - menuW - 10, e.pageX));
      const top = Math.max(10, Math.min(window.innerHeight - menuH - 20, e.pageY));
      ctxMenu.style.left = `${left}px`;
      ctxMenu.style.top = `${top}px`;
      return;
    }

    // Right-clicked on empty desktop space:
    // If the unified desktop context menu (or its lazy slot) is present, let desktop-context-menu.js handle it!
    if (document.getElementById('desktop-context-menu') || document.getElementById('desktop-menus-slot')) {
      return;
    }

    // Fallback for tests/environments where #desktop-context-menu is not present:
    e.preventDefault();
    ctxMenu.innerHTML = `
      <div class="ctx-item" id="ctx-spotlight">
        <span class="cxm-ico">⚡</span>
        <span>${escapeHtml(t('dock.palette', 'Search (Cmd+K)'))}</span>
        <kbd class="cxm-kbd">⌘K</kbd>
      </div>
      <div class="ctx-item" id="ctx-open-mc">
        <span class="cxm-ico">🖥️</span>
        <span>${escapeHtml(t('dock.management', 'Settings'))}</span>
      </div>
      <div class="ctx-item" id="ctx-open-fm">
        <span class="cxm-ico">📁</span>
        <span>${escapeHtml(t('dock.files', 'Files'))}</span>
      </div>
      <div class="ctx-item" id="ctx-new-fm">
        <span class="cxm-ico">🪟</span>
        <span>${escapeHtml(t('dock.new_fm_window', 'New Window'))}</span>
      </div>
      <div class="ctx-item" id="ctx-add-widget">
        <span class="cxm-ico">🧩</span>
        <span>${escapeHtml(t('ctx.add_widget', 'Add widget…'))}</span>
      </div>
      <div class="cxm-sep"></div>
      <div class="ctx-item" id="ctx-align-grid">📐 ${t('desktop.align_grid', 'Align to grid')}</div>
      <div class="ctx-item" id="ctx-sort-name">🔤 ${t('desktop.sort_name', 'Sort by name')}</div>
      <div class="cxm-sep"></div>
      <div class="ctx-item" id="ctx-refresh-telemetry">
        <span class="cxm-ico">🔄</span>
        <span>${escapeHtml(t('dock.refresh', 'Refresh the desktop'))}</span>
      </div>
    `;

    document.getElementById('ctx-spotlight')?.addEventListener('click', (ev) => {
      ev.stopPropagation();
      hideMenu();
      if (typeof openSpotlight === 'function') openSpotlight();
    });
    document.getElementById('ctx-add-widget')?.addEventListener('click', (ev) => {
      ev.stopPropagation();
      hideMenu();
      if (typeof window.openWidgetSettings === 'function') {
        window.openWidgetSettings();
      }
    });
    document.getElementById('ctx-open-mc')?.addEventListener('click', (ev) => {
      ev.stopPropagation();
      hideMenu();
      document.getElementById('management-desktop-icon')?.click();
    });
    document.getElementById('ctx-open-fm')?.addEventListener('click', (ev) => {
      ev.stopPropagation();
      hideMenu();
      document.getElementById('fm-desktop-icon')?.click();
    });
    document.getElementById('ctx-new-fm')?.addEventListener('click', (ev) => {
      ev.stopPropagation();
      hideMenu();
      if (typeof window.openNewFileManagerWindow === 'function') {
        window.openNewFileManagerWindow();
      }
    });
    document.getElementById('ctx-refresh-telemetry')?.addEventListener('click', (ev) => {
      ev.stopPropagation();
      hideMenu();
      window.location.reload();
    });

    wireGridAndSort();
    wireHide();
    ctxMenu.style.display = 'block';
    ctxMenu.style.left = `${e.pageX}px`;
    ctxMenu.style.top = `${e.pageY}px`;
  });

  /** Each icon's default spot among the icons this person sees: in its default column, the icons
   *  shown take the rows in order, so an icon hidden above leaves no gap (one this page does not
   *  have at all keeps its row, as before). */
  const shownDefaultSpots = (shown) => {
    const ids = new Set(shown.map((item) => item.id));
    const rows = {};
    const spots = {};
    defaultIconConfigs.forEach((cfg) => {
      if (!ids.has(cfg.id) && document.getElementById(cfg.id)) return;
      const row = rows[cfg.defaultLeft] || 0;
      rows[cfg.defaultLeft] = row + 1;
      spots[cfg.id] = { shownLeft: cfg.defaultLeft, shownTop: rowTop(row) };
    });
    return spots;
  };

  const refreshIconPositions = () => {
    const isMobile = isCompact();
    const allIcons = getAllIconElements();
    if (isMobile) {
      allIcons.forEach(({ el }) => {
        el.style.removeProperty('position');
        el.style.removeProperty('left');
        el.style.removeProperty('top');
      });
      return;
    }

    // 1. Reset if saved top is above Mission Control (e.g. 54 or 77)
    ['vm-desktop-icon', 'containers-desktop-icon'].forEach((k) => {
      const s = savedPositions[k];
      if (s && (s.top < 100 || s.top === 77)) {
        delete savedPositions[k];
      }
    });

    // 2. Legacy stack migration: In v1.7 before Containers was added, VM was at 189.
    // If VM was saved at old default (left: 24, top: 189):
    if (
      savedPositions['vm-desktop-icon'] &&
      savedPositions['vm-desktop-icon'].left === 24 &&
      savedPositions['vm-desktop-icon'].top === 189
    ) {
      const cPos = savedPositions['containers-desktop-icon'];
      if (!cPos || (cPos.left === 24 && (cPos.top === 189 || cPos.top === 301))) {
        savedPositions['containers-desktop-icon'] = { left: 24, top: 189 };
        savedPositions['vm-desktop-icon'] = { left: 24, top: 301 };
      }
    }

    // 3. If Containers was saved at top: 301 (old collision where Containers overlapped File Explorer):
    if (
      savedPositions['containers-desktop-icon'] &&
      savedPositions['containers-desktop-icon'].left === 24 &&
      savedPositions['containers-desktop-icon'].top === 301
    ) {
      savedPositions['containers-desktop-icon'] = { left: 24, top: 189 };
      if (
        !savedPositions['vm-desktop-icon'] ||
        (savedPositions['vm-desktop-icon'].left === 24 &&
          (savedPositions['vm-desktop-icon'].top === 189 || savedPositions['vm-desktop-icon'].top === 301))
      ) {
        savedPositions['vm-desktop-icon'] = { left: 24, top: 301 };
      }
    }

    const placedIcons = [];
    let hasChanges = false;

    // Process all icons: default configs in order, then custom icons
    const processedIds = new Set();
    const iconsToProcess = [];
    const shownSpot = shownDefaultSpots(allIcons);

    defaultIconConfigs.forEach((cfg) => {
      const icon = allIcons.find((item) => item.id === cfg.id);
      if (icon) {
        iconsToProcess.push({
          ...icon,
          defaultLeft: cfg.defaultLeft,
          defaultTop: cfg.defaultTop,
          ...shownSpot[cfg.id],
        });
        processedIds.add(cfg.id);
      }
    });

    allIcons.forEach((icon) => {
      if (!processedIds.has(icon.id)) {
        iconsToProcess.push(icon);
      }
    });
    // a saved spot that is the icon's own default was never chosen (every icon's spot is kept
    // once it is drawn): such an icon closes up with the others the person sees
    const isChosen = ({ id, defaultLeft = ORIGIN_X, defaultTop = ORIGIN_Y }) => {
      const saved = savedPositions[id];
      return Boolean(
        saved &&
        typeof saved.left === 'number' &&
        typeof saved.top === 'number' &&
        !(saved.left === defaultLeft && saved.top === defaultTop)
      );
    };
    // Icons someone has placed are drawn first and keep their spot; every other icon (a new one
    // like Drive Health, or one that only has its default saved) goes round them, in the same order
    // at every layout, so its default slot never pushes a placed icon away on the next one
    const chosenIds = new Set(iconsToProcess.filter(isChosen).map((item) => item.id));
    iconsToProcess.sort((a, b) => (chosenIds.has(a.id) ? 0 : 1) - (chosenIds.has(b.id) ? 0 : 1));

    iconsToProcess.forEach(({ id, el, defaultLeft = ORIGIN_X, defaultTop = ORIGIN_Y, shownLeft, shownTop }) => {
      const saved = savedPositions[id];
      const chosen = chosenIds.has(id);
      const curLeft = chosen ? saved.left : (shownLeft ?? defaultLeft);
      const curTop = chosen ? saved.top : (shownTop ?? defaultTop);

      const maxLeft = Math.max(ORIGIN_X, window.innerWidth - (el.offsetWidth || ICON_W) - 10);
      const maxTop = Math.max(ORIGIN_Y, window.innerHeight - (el.offsetHeight || ICON_H) - bottomClearance());

      let clampedLeft = Math.max(ORIGIN_X, Math.min(maxLeft, curLeft));
      let clampedTop = Math.max(ORIGIN_Y, Math.min(maxTop, curTop));
      const squeezed = clampedLeft !== curLeft || clampedTop !== curTop; // this screen is too small for the spot

      // An icon pushed up from below the window lands off the grid, where the test for icons a
      // person placed (which allows them close together) let it sit a few pixels into the icon
      // above: Drive Health over the Recycle Bin on a 768 px high window.
      const tall = el.offsetHeight || 90;
      const intoAnother =
        clampedTop !== curTop &&
        placedIcons.some((p) => Math.abs(clampedLeft - p.left) < 80 && Math.abs(clampedTop - p.top) < tall + 8);

      // Automatic collision avoidance & resolution against already placed icons
      if (intoAnother || isPositionOccupied(clampedLeft, clampedTop, placedIcons, id)) {
        const freeSlot = findNextFreeSlot(clampedLeft, clampedTop, placedIcons, maxLeft, maxTop, id);
        clampedLeft = freeSlot.left;
        clampedTop = freeSlot.top;
      }

      placedIcons.push({ id, left: clampedLeft, top: clampedTop });
      el.style.position = 'fixed';
      el.style.left = `${clampedLeft}px`;
      el.style.top = `${clampedTop}px`;

      // a spot the person chose is kept as chosen: a smaller screen only draws the icon inside it
      // (the spots follow the account, so a small window must not move them on the big screen); two
      // icons saved on the same spot are parted for good. An icon nobody placed keeps its default as
      // its saved spot, wherever it is drawn (closed up, or in a free spot): it is placed again at
      // each layout among what the person sees, so the first layout, drawn before the account's
      // rights were known, does not hold it far from where it belongs.
      if (!chosen) {
        if (!saved) {
          savedPositions[id] = { left: defaultLeft, top: defaultTop };
          hasChanges = true;
        }
      } else if (!squeezed && (saved.left !== clampedLeft || saved.top !== clampedTop)) {
        savedPositions[id] = { left: clampedLeft, top: clampedTop };
        hasChanges = true;
      }
    });

    if (hasChanges) {
      try {
        persist();
        KibotoEventBus.emit('desktop-prefs:changed');
      } catch (err) {
        console.error('Failed to update desktop icon positions after collision resolution', err);
      }
    }
    const shown = new Set(placedIcons.map((p) => p.id));
    noteHidden(
      getAllIconElements(true)
        .map(({ id }) => id)
        .filter((id) => !shown.has(id))
    );
  };
  window.refreshDesktopIconPositions = refreshIconPositions;
  // the account is known: its rights hide what they hide now (route-access.js), the icons hidden
  // at the last visit (boot-hints.js) give way to the layout drawn from here on
  KibotoEventBus.on('session:user', () => {
    if (!hiddenBefore.size && !document.getElementById('kiboto-icons-early-style')) return;
    hiddenBefore.clear();
    document.getElementById('kiboto-icons-early-style')?.remove();
    refreshIconPositions();
  });

  // Apply initial positions
  refreshIconPositions();

  const maxSpot = (el) => ({
    left: Math.max(ORIGIN_X, window.innerWidth - (el.offsetWidth || ICON_W) - 10),
    top: Math.max(ORIGIN_Y, window.innerHeight - (el.offsetHeight || ICON_H) - bottomClearance()),
  });

  /** The boxes of panels drawn over the desktop icons (Getting started): an icon let go under one
   *  would be out of reach, as the panel takes the pointer. */
  const panelsOverIcons = () =>
    [...document.querySelectorAll('.getting-started-card')]
      .filter((p) => !(/** @type {HTMLElement} */ (p).hidden))
      .map((p) => p.getBoundingClientRect())
      .filter((r) => r.width > 0 && r.height > 0);
  const underPanel = (left, top, panels) =>
    panels.some((r) => left < r.right && left + ICON_W > r.left && top < r.bottom && top + ICON_H > r.top);
  /** The grid's slots under those panels, as taken spots, so a free slot is never one of them. */
  const slotsUnder = (panels, max) => {
    const taken = [];
    for (let left = ORIGIN_X; left <= max.left; left += PITCH_X)
      for (let top = ORIGIN_Y; top <= max.top; top += PITCH_Y)
        if (underPanel(left, top, panels)) taken.push({ id: '@panel', left, top });
    return taken;
  };

  /** An icon let go where it stands: kept inside the screen, moved to a free slot when it is on
   *  another or under a panel, saved. Uses FLIP when settling from an active drag (no post-write reflow). */
  const settleIcon = (el, id, droppedPos = null) => {
    const dropped = droppedPos || standsAt(el);
    const max = maxSpot(el);
    let finalLeft = Math.max(ORIGIN_X, Math.min(max.left, Math.round(dropped.left)));
    let finalTop = Math.max(ORIGIN_Y, Math.min(max.top, Math.round(dropped.top)));
    const panels = panelsOverIcons();
    const otherPositions = getAllIconElements()
      .filter((item) => item.id !== id)
      .map((item) => {
        const saved = savedPositions[item.id];
        const sL = parseFloat(item.el.style.left);
        const sT = parseFloat(item.el.style.top);
        if (Number.isFinite(sL) && Number.isFinite(sT)) {
          return { id: item.id, left: Math.round(sL), top: Math.round(sT) };
        }
        if (saved && Number.isFinite(saved.left) && Number.isFinite(saved.top)) {
          return { id: item.id, left: Math.round(saved.left), top: Math.round(saved.top) };
        }
        const r = item.el.getBoundingClientRect();
        return { id: item.id, left: Math.round(r.left), top: Math.round(r.top) };
      })
      .concat(slotsUnder(panels, max));
    if (underPanel(finalLeft, finalTop, panels) || isPositionOccupied(finalLeft, finalTop, otherPositions, id)) {
      ({ left: finalLeft, top: finalTop } = findNextFreeSlot(
        finalLeft,
        finalTop,
        otherPositions,
        max.left,
        max.top,
        id
      ));
    }
    const applyFinal = () => {
      el.classList.remove('dragging');
      el.style.removeProperty('transform');
      el.style.left = `${finalLeft}px`;
      el.style.top = `${finalTop}px`;
    };
    if (droppedPos) {
      animateWindowRectFLIP(el, applyFinal, { duration: 180 });
    } else {
      applyFinal();
    }
    savedPositions[id] = { left: finalLeft, top: finalTop };
    try {
      persist();
      KibotoEventBus.emit('desktop-prefs:changed');
    } catch (err) {
      console.error('Failed to save desktop icon position', err);
    }
  };

  /**
   * "Move" in the icon's menu (OS10-UI-16): the arrow keys move the icon one grid step, Enter puts it there,
   * Escape puts it back.
   */
  const moveIconWithKeys = (el, id) =>
    import('./icon-key-move.js')
      .then((m) => m.moveIconWithKeys(el, id, { standsAt, maxSpot, settleIcon, ORIGIN_X, ORIGIN_Y, PITCH_X, PITCH_Y }))
      .catch(() => {});

  const LONG_PRESS_MS = 450;

  // Pointer events: a mouse, a pen, and a finger (held a moment to pick the icon up, so a tap still opens it and a
  // swipe still scrolls); before, only a mouse could move an icon (OS10-UI-16)
  const makeIconDraggable = (el, id) => {
    if (!el || el._draggableBound) return;
    el._draggableBound = true;

    let startX = 0,
      startY = 0,
      initLeft = 0,
      initTop = 0;
    let didDrag = false;
    let dragThresholdPassed = false;
    let didDragResetTimer = 0;
    let cancelActiveDrag = null;
    const DESKTOP_DRAG_THRESHOLD_PX = 10;

    const pickUp = () => {
      dragThresholdPassed = true;
      didDrag = true;
      el.classList.add('dragging');
    };

    const onPointerDown = (e) => {
      const touch = e.pointerType === 'touch';
      if (!touch && e.button !== 0) return;
      if (isCompact()) return;

      cancelActiveDrag?.();
      clearTimeout(didDragResetTimer);
      didDragResetTimer = 0;

      startX = e.clientX;
      startY = e.clientY;
      ({ left: initLeft, top: initTop } = standsAt(el));
      const max = maxSpot(el);
      let curLeft = initLeft;
      let curTop = initTop;
      let dragRaf = 0;
      let ended = false;
      didDrag = false;
      dragThresholdPassed = false;
      // a finger picks the icon up only once held still for a moment
      let held = !touch;
      const timer = touch
        ? setTimeout(() => {
            held = true;
            pickUp();
          }, LONG_PRESS_MS)
        : 0;
      // Dynamically attach non-passive touchmove only while an active touch pointer is down
      // (W3C Pointer Events ignores touch-action: none added mid-gesture after the 450ms hold).
      const onTouchMove = (tEvt) => {
        if (dragThresholdPassed) tEvt.preventDefault();
      };
      if (touch) {
        el.addEventListener('touchmove', onTouchMove, { passive: false });
      }

      const applyDragTransform = () => {
        el.style.transform = `translate3d(${Math.round(curLeft - initLeft)}px, ${Math.round(curTop - initTop)}px, 0px) scale(1.05)`;
      };

      const flushDrag = () => {
        dragRaf = 0;
        applyDragTransform();
      };

      const onPointerMove = (mEvt) => {
        const dx = mEvt.clientX - startX;
        const dy = mEvt.clientY - startY;
        if (!held) {
          if (Math.hypot(dx, dy) > 10) end(false); // a swipe, not a hold
          return;
        }
        const justPickedUp = !dragThresholdPassed && Math.hypot(dx, dy) > DESKTOP_DRAG_THRESHOLD_PX;
        if (justPickedUp) pickUp();
        if (dragThresholdPassed) {
          mEvt.preventDefault();
          curLeft = Math.max(ORIGIN_X, Math.min(max.left, initLeft + dx));
          curTop = Math.max(ORIGIN_Y, Math.min(max.top, initTop + dy));
          if (justPickedUp) {
            applyDragTransform();
          } else if (!dragRaf) {
            dragRaf = requestAnimationFrame(flushDrag);
          }
        }
      };

      const end = (drop) => {
        if (ended) return;
        ended = true;
        cancelActiveDrag = null;
        clearTimeout(timer);
        if (dragRaf) {
          cancelAnimationFrame(dragRaf);
          dragRaf = 0;
        }
        if (touch) el.removeEventListener('touchmove', onTouchMove);
        document.removeEventListener('pointermove', onPointerMove);
        document.removeEventListener('pointerup', onPointerUp);
        document.removeEventListener('pointercancel', onPointerCancel);
        window.removeEventListener('blur', onPointerCancel);
        window.removeEventListener('contextmenu', onPointerCancel);
        if (!dragThresholdPassed) {
          didDrag = false;
          return;
        }
        if (drop) {
          applyDragTransform();
          settleIcon(el, id, { left: Math.round(curLeft), top: Math.round(curTop) });
        } else {
          el.classList.remove('dragging');
          el.style.removeProperty('transform');
          el.style.left = `${initLeft}px`;
          el.style.top = `${initTop}px`;
          didDrag = false;
          dragThresholdPassed = false;
          return;
        }
        didDragResetTimer = window.setTimeout(() => {
          didDrag = false;
          dragThresholdPassed = false;
          didDragResetTimer = 0;
        }, 60);
      };
      const onPointerUp = () => end(true);
      const onPointerCancel = () => end(false);
      cancelActiveDrag = () => end(false);

      document.addEventListener('pointermove', onPointerMove);
      document.addEventListener('pointerup', onPointerUp);
      document.addEventListener('pointercancel', onPointerCancel);
      window.addEventListener('blur', onPointerCancel);
      window.addEventListener('contextmenu', onPointerCancel);
    };

    el.addEventListener('pointerdown', onPointerDown);

    // Capture phase click interceptor to stop modal opening on drag drop
    el.addEventListener(
      'click',
      (e) => {
        if (didDrag || dragThresholdPassed) {
          e.stopImmediatePropagation();
          e.preventDefault();
          didDrag = false;
          dragThresholdPassed = false;
        }
      },
      true
    );
  };
  window.makeDesktopIconDraggable = makeIconDraggable;

  // Bind draggable to all existing desktop icons (a hidden one too: it may show later)
  getAllIconElements(true).forEach(({ el, id }) => makeIconDraggable(el, id));

  // an icon hidden or shown again (the account's rights arrive after the first layout):
  // the others close up or make room once, at the next frame
  let relayout = 0;
  const iconsBox = document.getElementById('desktop-icons-container');
  if (iconsBox && typeof MutationObserver === 'function') {
    new MutationObserver(() => {
      if (relayout) return;
      relayout = requestAnimationFrame(() => {
        relayout = 0;
        refreshIconPositions();
      });
    }).observe(iconsBox, { attributes: true, attributeFilter: ['hidden'], subtree: true });
  }

  window.addEventListener('resize', () => {
    refreshIconPositions();
    restoreWindowsAfterWiden();
  });

  // the person's icons and shortcuts from their account (another browser or address)
  KibotoEventBus.on('desktop-prefs:applied', (d) => {
    const keys = d?.keys || [];
    if (!keys.includes(storageKey) && !keys.includes(SHORTCUTS_STORAGE_KEY)) return;
    savedPositions = readSaved();
    const keep = new Set(getCustomShortcuts().map((sc) => sc.id));
    document.querySelectorAll('.custom-desktop-shortcut').forEach((el) => {
      if (!keep.has(el.id)) el.remove();
    });
    initDesktopShortcuts();
    getAllIconElements(true).forEach(({ el, id }) => makeIconDraggable(el, id));
    refreshIconPositions();
  });

  initDesktopLasso();
  initSpotlight();
}
