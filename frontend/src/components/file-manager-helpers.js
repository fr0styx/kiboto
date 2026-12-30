/**
 * Kiboto - SOTA File Explorer Auxiliary Engines
 * Handles 2D Canvas Marquee Selection, 3-Pane Sidebar Tree,
 * Popover Context Menu with Viewport Boundary Clamping, and Transfer Queue Cockpit.
 */

import { t } from '../i18n.js';
import { escapeHtml } from '../utils.js';
import { KibotoEventBus } from '../event-bus.js';
import { showToast } from '../toast.js';
import { executeTransferWithConflictCheck } from './file-manager.js';
import { liveDrag, readDropPayload, setLiveDrag } from './fm-actions.js';
import { dropAction, markDrop, settleDrop } from './fm-drop.js';
import { openFilePreview as openFilePreviewModal } from '../file-preview-loader.js';
import { api } from '../api.js';
import { canMakeLinks, currentUser, filesChoices, saveFilesView, startingView } from './fm-view-prefs.js';
import { canOpen } from '../route-access.js';

import { isCompact } from '../device.js';
import { transferCenter } from './transfer-center.js';
import { imagePath, isImageName, isImagePath, openImageFile } from './fm-disc-image.js';
import { favorites, loadFavorites, removeFavorite, isFavorite, toggleFavorite } from './fm-favorites.js';
import { loadLabels, labelsInUse, labelName, openLabelPicker, openLabelList } from './fm-labels.js';
import { mayManageIndex, textIndexAction } from './fm-content-search.js';
import { actionList, menuHtml } from './fm-menu-list.js';
import { openFileInApp } from './fm-file-apps.js';
import { cloudItemHtml, isFilesAdmin, openCloudAccess, openCloudConnect, openCloudItem } from './fm-cloud.js';
import { FM_HOME, FM_SHARED, asleepMark, setPlaces } from './fm-places.js';
import { sideIcon } from './fm-icons.js';
import { html, raw } from '../html.js';
import {
  SECTIONS,
  driveInner,
  driveRows,
  foldedSet,
  freeOnRow,
  rememberOpen,
  sectionHtml,
  splitPlaces,
  systemInner,
  systemKind,
} from './fm-side-sections.js';
/** Where this server keeps its files: the main pool it reported (/api/fs/roots), else the first
 *  folder Files may show, else Unraid's /mnt/user. Files used /mnt/user everywhere, which does not
 *  exist on Kiboto's own OS images (Files finding 28). */
/** The path box's suggestions, from the places the server reported (/api/fs/roots): its main
 *  folder and that folder's Recycle Bin, the pools and the special folders; appdata, system and
 *  /boot only where they exist, on Unraid. They were Unraid's five paths on every system. */
export function pathSuggestions(places = {}) {
  const home = places.array?.path || fmHome();
  const paths = [home, `${home}/.RecycleBin`];
  for (const group of [places.pools, places.special]) {
    for (const p of Array.isArray(group) ? group : []) if (p && p.path) paths.push(p.path);
  }
  if (home === '/mnt/user') paths.push('/mnt/user/appdata', '/mnt/user/system', '/boot');
  return [...new Set(paths)];
}

/** Fills every Files window's path suggestions. */
export function fillPathLists(places = {}) {
  if (typeof document === 'undefined') return;
  const paths = pathSuggestions(places);
  for (const list of document.querySelectorAll('datalist.fm-path-list')) {
    list.replaceChildren(
      ...paths.map((p) => {
        const option = document.createElement('option');
        option.value = p;
        return option;
      })
    );
  }
}

export function fmHome() {
  const w = /** @type {any} */ (typeof window !== 'undefined' ? window : {});
  const first = Array.isArray(w._fmRoots) && w._fmRoots.length ? w._fmRoots[0] : '';
  return (
    String(w._fmHome || (typeof first === 'string' ? first : first?.path) || '/mnt/user').replace(/\/$/, '') ||
    '/mnt/user'
  );
}

/** The "Sort by" rows of the menu for empty space in a folder: each field, the current one
 * ticked, then ascending and descending. */
export function sortMenuHtml(sortBy, sortDir) {
  const fields = [
    ['name', t('fm.sort_name', 'Name')],
    ['size', t('fm.sort_size', 'Size')],
    ['type', t('fm.sort_type', 'Type')],
    ['mtime', t('fm.sort_mtime', 'Date modified')],
  ];
  const dirs = [
    ['asc', t('fm.sort_asc', 'Ascending')],
    ['desc', t('fm.sort_desc', 'Descending')],
  ];
  const row = (act, label, on) =>
    `<div class="fm-ctx-item${on ? ' is-current' : ''}" data-act="${act}" role="menuitemradio" tabindex="-1" aria-checked="${on}"><span class="fm-ctx-check">${on ? '✓' : ''}</span>${escapeHtml(label)}</div>`;
  return `<div class="fm-ctx-group" role="group" aria-label="${escapeHtml(t('fm.sort_by', 'Sort by'))}" data-i18n-aria-label="fm.sort_by"><div class="fm-ctx-heading">${escapeHtml(t('fm.sort_by', 'Sort by'))}</div>${fields
    .map(([k, label]) => row(`sort-${k}`, label, sortBy === k))
    .join(
      ''
    )}<div class="fm-ctx-divider"></div>${dirs.map(([k, label]) => row(`sort-${k}`, label, sortDir === k)).join('')}</div>`;
}

/** "Ctrl" on Windows and Linux (in the reader's language: Strg in German), "⌘" on a Mac or iPad (NUX-7). */
export function modKey(nav = typeof navigator !== 'undefined' ? navigator : null) {
  const p = nav ? `${nav.platform || ''} ${nav.userAgent || ''}` : '';
  return /Mac|iPhone|iPad/i.test(p) ? '⌘' : t('kbkeys.ctrl', 'Ctrl');
}

/** One row of the right-click menu: a menu item with its icon, label and key. */
export function ctxItem(act, icon, label, key = '', extraClass = '') {
  const k = key ? ` <span class="fm-ctx-key" aria-hidden="true">${escapeHtml(key)}</span>` : '';
  return `<div class="fm-ctx-item${extraClass ? ` ${extraClass}` : ''}" data-act="${act}" role="menuitem" tabindex="-1"><span aria-hidden="true">${icon}</span> ${escapeHtml(label)}${k}</div>`;
}

/** Arrow keys, Home, End, Enter and Space in a menu; Tab closes it (NUX-7). */
export function onMenuKeys(menu, e, hide) {
  const items = /** @type {HTMLElement[]} */ (
    [...menu.querySelectorAll('[role="menuitem"], [role="menuitemradio"]')].filter((el) => !el.closest('[hidden]'))
  );
  if (!items.length) return;
  const i = items.indexOf(/** @type {HTMLElement} */ (document.activeElement));
  let next;
  if (e.key === 'ArrowDown') next = (i + 1) % items.length;
  else if (e.key === 'ArrowUp') next = (i - 1 + items.length) % items.length;
  else if (e.key === 'Home') next = 0;
  else if (e.key === 'End') next = items.length - 1;
  else if ((e.key === 'Enter' || e.key === ' ') && i >= 0) {
    e.preventDefault();
    items[i].click();
    return;
  } else if (e.key === 'Tab') {
    hide();
    return;
  } else return;
  e.preventDefault();
  items[next].focus();
}

/**
 * 1. 2D Marquee (Rubber-Band) Selection Controller
 * 60FPS AABB spatial collision math, Shift/Cmd modifier algebra, and edge auto-scrolling.
 */
export class FmMarqueeController {
  constructor(fmWindow) {
    this.fm = fmWindow;
    this.viewport = fmWindow.viewport;
    this.marqueeBox = fmWindow.marqueeBox;
    this.isSelecting = false;
    this.hasMoved = false;
    this.startX = 0;
    this.startY = 0;
    this.initialSelection = new Set();
    /** @type {DOMRect | null} */
    this._vpRect = null;
    /** @type {Array<{ path: string, left: number, top: number, right: number, bottom: number }> | null} */
    this._itemBounds = null;
    this._itemBoundsScrollTop = 0;
    this._itemBoundsScrollLeft = 0;
    this._moveRaf = 0;
    /** @type {{ clientX: number, clientY: number } | null} */
    this._pendingPos = null;
    this._activePointerId = /** @type {number | null} */ (null);
    this.boundOnPointerMove = this.onPointerMove.bind(this);
    this.boundOnPointerUp = this.onPointerUp.bind(this);
    this.init();
  }

  init() {
    if (!this.viewport) return;
    this.viewport.addEventListener('pointerdown', (e) => this.onPointerDown(e));
  }

  _cancelMoveRaf() {
    if (this._moveRaf && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this._moveRaf);
    }
    this._moveRaf = 0;
  }

  _snapshotItems(vpRect) {
    const items = this.viewport.querySelectorAll('.fm-row, .fm-grid-card');
    const scrollLeft = this.viewport.scrollLeft;
    const scrollTop = this.viewport.scrollTop;
    const bounds = [];
    items.forEach((item) => {
      const path = item.dataset.path;
      if (!path || item.dataset.name === '..') return;
      const r = item.getBoundingClientRect();
      const itemLeft = r.left - vpRect.left + scrollLeft;
      const itemTop = r.top - vpRect.top + scrollTop;
      bounds.push({
        path,
        left: itemLeft,
        top: itemTop,
        right: itemLeft + r.width,
        bottom: itemTop + r.height,
      });
    });
    this._itemBounds = bounds;
    this._itemBoundsScrollTop = scrollTop;
    this._itemBoundsScrollLeft = scrollLeft;
    return bounds;
  }

  /** Lets go of the page: a window closed in the middle of a rubber-band selection. */
  destroy() {
    this._cancelMoveRaf();
    window.removeEventListener('pointermove', this.boundOnPointerMove);
    window.removeEventListener('pointerup', this.boundOnPointerUp);
    window.removeEventListener('pointercancel', this.boundOnPointerUp);
    window.removeEventListener('blur', this.boundOnPointerUp);
    this.isSelecting = false;
    this._vpRect = null;
    this._itemBounds = null;
    this._pendingPos = null;
    this._activePointerId = null;
  }

  onPointerDown(e) {
    // Mouse only, left button only
    if (e.pointerType !== 'mouse' || e.button !== 0) return;
    // Don't initiate marquee if clicking an existing file item, button, input, or scrollbar
    if (e.target.closest('.fm-row, .fm-grid-card, .fm-file-item, button, input, .fm-header-row, a, .fm-act-btn')) {
      return;
    }

    this._cancelMoveRaf();
    this.isSelecting = true;
    this.hasMoved = false;
    this._activePointerId = e.pointerId !== undefined ? e.pointerId : null;
    const vpRect = this.viewport.getBoundingClientRect();
    this._vpRect = vpRect;
    this._snapshotItems(vpRect);
    this.startX = e.clientX - vpRect.left + this.viewport.scrollLeft;
    this.startY = e.clientY - vpRect.top + this.viewport.scrollTop;
    this.shiftKey = e.shiftKey;
    this.ctrlKey = e.ctrlKey || e.metaKey;
    this.initialSelection = new Set(this.fm.selectedPaths);
    this._pendingPos = null;

    if (this.marqueeBox) {
      this.marqueeBox.style.left = '0px';
      this.marqueeBox.style.top = '0px';
      this.marqueeBox.style.transform = `translate3d(${Math.round(this.startX)}px, ${Math.round(this.startY)}px, 0)`;
      this.marqueeBox.style.width = '0px';
      this.marqueeBox.style.height = '0px';
      this.marqueeBox.style.display = 'none';
    }

    window.addEventListener('pointermove', this.boundOnPointerMove);
    window.addEventListener('pointerup', this.boundOnPointerUp);
    window.addEventListener('pointercancel', this.boundOnPointerUp);
    window.addEventListener('blur', this.boundOnPointerUp);
    try {
      this.viewport.setPointerCapture(e.pointerId);
    } catch (_) {}
  }

  _applyMoveFrame() {
    this._moveRaf = 0;
    if (!this.isSelecting || !this._pendingPos) return;
    const { clientX, clientY } = this._pendingPos;
    this._pendingPos = null;
    const vpRect = this._vpRect || this.viewport.getBoundingClientRect();
    const curX = clientX - vpRect.left + this.viewport.scrollLeft;
    const curY = clientY - vpRect.top + this.viewport.scrollTop;

    const left = Math.min(this.startX, curX);
    const top = Math.min(this.startY, curY);
    const width = Math.abs(curX - this.startX);
    const height = Math.abs(curY - this.startY);

    // Only initiate selection box when dragged beyond threshold
    if (width > 4 || height > 4) {
      if (!this.hasMoved) {
        this.hasMoved = true;
        if (!this.shiftKey && !this.ctrlKey) {
          this.fm.clearSelection();
        }
      }

      if (this.marqueeBox) {
        this.marqueeBox.style.transform = `translate3d(${Math.round(left)}px, ${Math.round(top)}px, 0)`;
        this.marqueeBox.style.width = `${Math.round(width)}px`;
        this.marqueeBox.style.height = `${Math.round(height)}px`;
        this.marqueeBox.style.display = 'block';
      }

      this.calculateIntersections(left, top, width, height);
    }

    // Auto-scroll when near top or bottom edges
    const edgeMargin = 28;
    const prevScrollTop = this.viewport.scrollTop;
    if (clientY < vpRect.top + edgeMargin) {
      this.viewport.scrollTop -= 14;
    } else if (clientY > vpRect.bottom - edgeMargin) {
      this.viewport.scrollTop += 14;
    }
    if (this.viewport.scrollTop !== prevScrollTop) {
      // Virtualized viewport scrolled: refresh cached item bounds on next frame
      this._itemBounds = null;
    }
  }

  onPointerMove(e) {
    if (!this.isSelecting) return;
    this._pendingPos = { clientX: e.clientX, clientY: e.clientY };
    if (this._moveRaf) return;
    if (typeof requestAnimationFrame === 'function') {
      this._moveRaf = requestAnimationFrame(() => this._applyMoveFrame());
    } else {
      this._applyMoveFrame();
    }
  }

  calculateIntersections(mLeft, mTop, mWidth, mHeight) {
    const mRight = mLeft + mWidth;
    const mBottom = mTop + mHeight;

    const vpRect = this._vpRect || this.viewport.getBoundingClientRect();
    if (
      this._itemBounds &&
      (this.viewport.scrollTop !== this._itemBoundsScrollTop || this.viewport.scrollLeft !== this._itemBoundsScrollLeft)
    ) {
      this._itemBounds = null;
    }
    const bounds = this._itemBounds || this._snapshotItems(vpRect);
    const newSelected = new Set(this.shiftKey || this.ctrlKey ? this.initialSelection : []);

    for (let i = 0; i < bounds.length; i++) {
      const item = bounds[i];
      const intersects = !(item.right < mLeft || item.left > mRight || item.bottom < mTop || item.top > mBottom);
      if (intersects) {
        if (this.ctrlKey && this.initialSelection.has(item.path)) {
          newSelected.delete(item.path);
        } else {
          newSelected.add(item.path);
        }
      }
    }

    this.fm.selectedPaths = newSelected;
    this.fm.updateRowSelectionUI();
    this.fm.updateSelectionToolbar(); // the details panel follows from there
  }

  onPointerUp(e) {
    if (!this.isSelecting) return;
    this._cancelMoveRaf();
    if (this._pendingPos && (!e || (e.type !== 'pointercancel' && e.type !== 'blur'))) {
      this._applyMoveFrame();
    }
    this.isSelecting = false;
    this._pendingPos = null;
    this._vpRect = null;
    this._itemBounds = null;
    if (this.marqueeBox) {
      this.marqueeBox.style.display = 'none';
      this.marqueeBox.style.transform = '';
    }
    window.removeEventListener('pointermove', this.boundOnPointerMove);
    window.removeEventListener('pointerup', this.boundOnPointerUp);
    window.removeEventListener('pointercancel', this.boundOnPointerUp);
    window.removeEventListener('blur', this.boundOnPointerUp);
    const pid = e && e.pointerId !== undefined ? e.pointerId : this._activePointerId;
    this._activePointerId = null;
    try {
      if (pid !== null && pid !== undefined) this.viewport.releasePointerCapture(pid);
    } catch (_) {}

    // Suppress subsequent synthetic click on viewport if the pointer actually dragged
    if (this.hasMoved) {
      this.fm._suppressNextViewportClick = true;
      setTimeout(() => {
        this.fm._suppressNextViewportClick = false;
      }, 350);
    }

    this.fm.updateRowSelectionUI();
    this.fm.updateSelectionToolbar(); // the details panel follows from there
  }
}

/**
 * 2. Left Tree Navigation Sidebar
 * Expandable storage places, NVMe pools, array shares, remotes, and favorites.
 */
/**
 * Whether a sidebar place takes a drop: a folder (a place, a pinned folder, a cloud folder, the
 * Recycle Bin), never a view (Recent, Photos), "Add a cloud account" or the list of cloud folders,
 * where the badge said "Copy here" and the drop did nothing.
 * @param {HTMLElement} item
 */
export function takesDrop(item) {
  const to = item?.dataset?.path || '';
  return Boolean(to) && to !== '/mnt/remotes' && !('cloudConnect' in item.dataset);
}

/** Numbers each window's sidebar, for the ids its section headings point to. */
let sidebarCount = 0;

export class FmSidebarTree {
  constructor(fmWindow, containerEl) {
    this.fm = fmWindow;
    this.container = containerEl;
    this.roots = [];
    this.remotes = [];
    this.expandedPaths = new Set([fmHome()]);
    /** @type {(() => string) | null} the Bin's count, set by the window (fm-bin-view.js) */
    this.binMeta = null;
    // A mount or folder that came or went (also seen by the stats feed): the 15 s cache of the
    // roots would show the sidebar as it was, so it is dropped first.
    this._onMountChanged = () => {
      api.invalidateCache?.('/api/fs/roots');
      return this.refresh();
    };
    this._onFavorites = () => this.render();
    KibotoEventBus.on('fm:favorites', this._onFavorites);
    // a label put on or taken off: the sidebar's colours and the rows on screen follow
    this._onLabels = () => {
      this.render();
      this.fm.renderViewport?.();
    };
    KibotoEventBus.on('fm:labels', this._onLabels);
    // Continue watching and the watched marks on video thumbnails follow the player
    // a video's watched mark changed: only the thumbnails show it (Continue watching lives in Videos)
    this._onMarks = () => this.fm.renderViewport?.();
    KibotoEventBus.on('media:continue', this._onMarks);
    // only a mount that came or went changes the places; a copy or a rename does not (every
    // window, open or closed, read the roots again after each one)
    KibotoEventBus.on('storage:mount_changed', this._onMountChanged);
    // ftree-1: the folder tree comes and goes with its setting; changed folders are read again
    this._onTreeChoice = () => {
      this.render();
      this.updateActive(this.fm.currentPath);
    };
    KibotoEventBus.on('fm:folder-tree', this._onTreeChoice);
    // fmside-1: a section folded in one window is folded in every window
    KibotoEventBus.on('fm:side', this._onTreeChoice);
    /** @type {Map<string, any>} the folder trees, one per section of places (fmside-1) */
    this.folderTrees = new Map();
    this._uid = String(++sidebarCount); // ids the section headings point at, one set per window
    this._onFolders = (payload) => this.folderTrees.forEach((tree) => tree.changed(payload?.dirs));
    KibotoEventBus.on('fm:refresh', this._onFolders);
    this.init();
  }

  /** Draws the tree only: the window is built at start-up, hidden, and asking for the roots and the
   *  favourites then could wake sleeping drives before anyone opened Files (SET-28, Files 5). */
  async init() {
    if (!this.container) return;
    this.render();
  }

  /** Reads the roots (and the favourites, once) and draws; open() calls this. */
  async refresh() {
    await Promise.all([this.loadRoots(), loadFavorites(), loadLabels()]);
    this.render();
    this.updateActive(this.fm.currentPath);
  }

  destroy() {
    if (this._onFavorites) {
      KibotoEventBus.off('fm:favorites', this._onFavorites);
      this._onFavorites = null;
    }
    if (this._onLabels) {
      KibotoEventBus.off('fm:labels', this._onLabels);
      this._onLabels = null;
    }
    if (this._onMarks) {
      KibotoEventBus.off('media:continue', this._onMarks);
      this._onMarks = null;
    }
    if (this._onMountChanged) {
      KibotoEventBus.off('storage:mount_changed', this._onMountChanged);
      this._onMountChanged = null;
    }
    KibotoEventBus.off('fm:folder-tree', this._onTreeChoice);
    KibotoEventBus.off('fm:side', this._onTreeChoice);
    KibotoEventBus.off('fm:refresh', this._onFolders);
    this.folderTrees.forEach((tree) => tree.destroy());
    this.folderTrees.clear();
    this.container = null;
  }

  async loadRoots() {
    try {
      const data = await api.get('/api/fs/roots', { ttlMs: 15000 });
      if (data && typeof data === 'object') {
        this.roots = data.roots || [];
        this.array = data.array || null;
        if (this.array?.path) /** @type {any} */ (window)._fmHome = this.array.path;
        this.remotes = data.remotes || [];
        this.pools = data.pools || [];
        this.special = data.special || [];
        this.home = data.home || null;
        this.shared = data.shared || [];
        this.household = Array.isArray(data.household) ? data.household : null; // older servers: none
        setPlaces(data);
        fillPathLists(this);
      }
    } catch (_) {
      this.roots = [];
      this.remotes = [];
      this.pools = [];
      this.special = [];
    }

    if (!this.roots.length) {
      this.roots = [
        { name: t('fm.place_shares', 'Shared folders'), path: fmHome(), icon: '📁', is_dir: true },
        { name: t('dock.recycle_bin', 'Trash'), path: `${fmHome()}/.RecycleBin`, icon: '🗑️', is_dir: true },
        { name: t('fm.cloud_mounts', 'Cloud folders'), path: '/mnt/remotes', icon: '☁️', is_dir: true },
      ];
    }
  }

  render() {
    if (!this.container) return;
    const treeScroll = this.container.querySelector('.fm-tree-scroll');
    if (!treeScroll) return;
    const here = String(this.fm.currentPath || '');
    // a section heading pressed by keyboard keeps the focus when the sidebar is drawn again
    const had = /** @type {HTMLElement | null} */ (document.activeElement);
    const keepFocus = treeScroll.contains(had) ? had?.getAttribute('data-side-toggle') : null;

    // UX-29: places are buttons with names in the person's language, built from where this
    // server keeps its files (Unraid's /mnt/user, or /mnt/storage, or the first browse root).
    // fmside-1: at the top Home, My files, Recent and the shared pages; then sections the person can
    // fold (remembered with their account): Pinned, Shared folders, Views, Drives (each drive's free
    // space said once, with a bar), Cloud and, for administrators, System (folded at first); the
    // Recycle Bin at the bottom. Free space and sleep marks are told without waking a drive.
    const base = (this.array && this.array.path) || fmHome();
    const onUnraid = base === '/mnt/user';
    const admin = isFilesAdmin(); // App data and System files are for the people who may open them
    const hasRoot = (p) => (this.roots || []).some((r) => (typeof r === 'string' ? r : r && r.path) === p);
    const atHome = Boolean(this.fm.atHome);
    const I = (name) => sideIcon(name);
    const tree = this.wantsFolderTree();
    const folded = foldedSet(filesChoices().side_folded);
    const uid = this._uid;
    const at = (p) => !atHome && here === p;
    const inBin = here.includes('/.RecycleBin');
    const inside = (p) => !atHome && !inBin && (here === p || here.startsWith(`${p}/`)); // the bin is its own place
    /** A place's row as a button; `inner` is what follows its icon (its name, then its free space). */
    const row = (path, icon, inner, title, active, cls = '') =>
      html`<div class="fm-tree-item${cls}${active ? ' active' : ''}" data-path="${path}" role="button" tabindex="0"${raw(active ? ' aria-current="true"' : '')} title="${title}"><span class="fm-tree-icon" aria-hidden="true">${raw(icon)}</span>${raw(String(inner))}</div>`;
    const named = (label, meta = '') => html`<span class="fm-tree-label">${label}</span>${raw(meta)}`;
    const place = (path, icon, label, active, meta = '') => row(path, icon, named(label, meta), label, active);
    const view = (attr, icon, label, active = false, hint = '', count = '') => `
        <div class="fm-tree-item${active ? ' active' : ''}" ${attr} role="button" tabindex="0"${hint}>
          <span class="fm-tree-icon" aria-hidden="true">${icon}</span>
          <span class="fm-tree-label">${escapeHtml(label)}</span>${count ? `<span class="fm-tree-count">${escapeHtml(count)}</span>` : ''}
        </div>`;
    const home = this.home;
    const household = this.household;
    const labels = labelsInUse();
    const drives = driveRows({ pools: this.pools, array: this.array, household, onUnraid, boot: hasRoot('/boot') });
    // Unraid's App data and System files are the household's appdata and system: one row each, under System
    const extra = onUnraid && admin ? [{ path: '/mnt/user/appdata' }, { path: '/mnt/user/system' }] : [];
    const { shares, system } = splitPlaces(household || [], { admin, extra });
    /** A place's free space on its row (only when Drives does not say it already) and its sleep mark. */
    const metaOf = (p, sleepMark = true) => {
      const free = freeOnRow(p, drives);
      const mark = sleepMark ? asleepMark(p) : '';
      return free || mark
        ? `<span class="fm-place-meta">${free ? `<span class="fm-place-free">${escapeHtml(free)}</span>` : ''}${mark}</span>`
        : '';
    };
    const sysIcon = { appdata: 'box', system: 'gear', isos: 'disc', domains: 'screen' };
    // each place that holds folders: how its row is drawn, as a button or (the folder tree on) as a tree's place
    const mine = home?.path
      ? [{ ...home, name: t('fmhome.my_files', 'My files'), icon: I('person'), meta: (s) => metaOf(home, s) }]
      : [];
    // an older server names no household folders: the main pool, and the folders opened to the person
    const sharedPlaces = household
      ? shares.map((sh) => ({ ...sh, icon: I('folder'), meta: (s) => metaOf(sh, s) }))
      : [
          { ...(this.array || {}), path: base, name: t('fm.place_shares', 'Shared folders'), icon: I('drive') },
          ...(this.shared || []).map((sh) => ({ ...sh, icon: I('people'), plainRow: true })),
        ].map((p) => ({ ...p, meta: p.plainRow ? null : (s) => metaOf(p, s) }));
    const drivePlaces = drives.map((d) => {
      const { inner, title } = driveInner(d);
      // Unraid's array holds the shared folders only (each folder at its top is one), already a tree each above:
      // no level of its own. Elsewhere the main storage can hold folders no shared folder shows: it opens.
      return { ...d, icon: I(d.kind), inner, title, leaf: Boolean(d.main) && onUnraid };
    });
    const sysPlaces = system.map((p) => {
      const { inner, title } = systemInner(p);
      return { ...p, icon: I(sysIcon[systemKind(p)] || 'folder'), inner, title };
    });
    /** A place's markup after its icon, and its tooltip. */
    const innerOf = (p, sleepMark) =>
      p.inner
        ? raw(`${p.inner}${sleepMark ? asleepMark(p) : ''}`)
        : named(p.name, p.meta ? p.meta(sleepMark) : sleepMark ? asleepMark(p) : '');
    const plain = (list) => list.map((p) => row(p.path, p.icon, innerOf(p, true), p.title || p.name, inside(p.path)));
    // the folder tree on: the places go to a tree of their section (its code loads once); until it is
    // there, and with the tree off, they are buttons as before
    /** @type {Record<string, any[]>} */
    this._treePlaces = {};
    const places = (key, list) => {
      if (!tree || !list.length) return html`${plain(list)}`;
      this._treePlaces[key] = list.map((p) => ({
        path: p.path,
        name: p.name,
        asleep: p.asleep,
        inner: html`<span class="fm-tree-icon" aria-hidden="true">${raw(p.icon)}</span>${innerOf(p, false)}`,
        title: p.title || p.name,
        leaf: p.leaf,
      }));
      return html`<div class="fm-ftree-host" data-tree="${key}">${plain(list)}</div>`;
    };
    // a folded section says on its heading that the folder on screen is in it
    const section = (id, title, body, list = [], add = '', always = false) =>
      always || String(body).trim()
        ? sectionHtml({ id, uid, title, body, add, folded: folded.has(id), here: list.some((p) => inside(p.path)) })
        : '';

    const top = html`
      <div class="fm-tree-group fm-tree-home">
        <div class="fm-tree-item${atHome ? ' active' : ''}" data-fm-home role="button" tabindex="0"${raw(atHome ? ' aria-current="true"' : '')}>
          <span class="fm-tree-icon" aria-hidden="true">${raw(I('home'))}</span>
          <span class="fm-tree-label">${t('fmhome.home', 'Home')}</span>
        </div>
        ${places('mine', mine)}
        ${raw(
          [
            view(
              'data-recent',
              I('clock'),
              t('fmrec.recent', 'Recent'),
              Boolean(this.fm._serverSearch?.recent),
              ` data-i18n-title="fmrec.hint" title="${escapeHtml(t('fmrec.hint', 'Files you opened, uploaded or changed lately'))}"`
            ),
            // kept by the owner's decisions: links live here (D4)
            canOpen('links', currentUser())
              ? view('data-shared-links', I('link'), t('fm.shared_by_me', 'Shared by me'), Boolean(this.fm._atShared))
              : '',
            // filescv-a: the folders opened to the person, on Home
            (this.shared || []).length
              ? view(
                  'data-shared-home',
                  I('people'),
                  t('fmhome.shared_with_me', 'Shared with me'),
                  false,
                  '',
                  String(this.shared.length)
                )
              : '',
          ].join('')
        )}
      </div>`;

    const pinned = favorites()
      .map(
        (f) => `
          <div class="fm-tree-item fm-fav-item ${at(f.path) ? 'active' : ''}${f.available === false ? ' is-missing' : ''}" data-path="${escapeHtml(f.path)}" title="${escapeHtml(f.available === false ? t('fm.fav_missing', 'This folder is no longer available') : f.name)}">
            <span class="fm-tree-icon" aria-hidden="true">${I('star')}</span>
            <span class="fm-tree-label" role="button" tabindex="0"${at(f.path) ? ' aria-current="true"' : ''}>${escapeHtml(f.name)}</span>${asleepMark(f)}
            <button type="button" class="fm-fav-remove" data-fav-remove="${escapeHtml(f.path)}" title="${escapeHtml(t('fm.fav_remove', 'Remove from favorites'))}" data-i18n-title="fm.fav_remove" aria-label="${escapeHtml(t('fm.fav_remove', 'Remove from favorites'))}: ${escapeHtml(f.name)}">✕</button>
          </div>`
      )
      .join('');

    const views = [
      // Free up space is Files' (D3), Photos has an entry (P4): named for what they open, not like a folder
      canOpen('duplicates', currentUser()) // its one action moves copies to the Bin: not for guests
        ? view(
            'data-free-space',
            I('sparkle'),
            t('fsp.title', 'Free up space'),
            false,
            ` data-i18n-title="fsp.hint" title="${escapeHtml(t('fsp.hint', 'Files kept more than once, of every kind'))}"`
          )
        : '',
      view('data-photos-app', I('photo'), t('fmsec.photo_library', 'Photo library')),
      view('data-videos-app', I('film'), t('vapp.title', 'Cinema')),
      labels
        .map(
          (l) => `
          <div class="fm-tree-item fm-label-item" data-label-colour="${l.colour}">
            <span class="fm-tree-icon" aria-hidden="true"><span class="fm-label-dot" data-colour="${l.colour}"></span></span>
            <span class="fm-tree-label" role="button" tabindex="0">${escapeHtml(labelName(l.colour))}</span>
            <span class="fm-tree-count">${l.count}</span>
          </div>`
        )
        .join(''),
    ].join('');

    const addCloud = t('cloudf.connect', 'Add a cloud account or computer');
    const cloudAdd = html`<button type="button" class="fm-side-add" data-cloud-add title="${addCloud}" aria-label="${addCloud}">${raw(I('plus'))}</button>`;
    const clouds = (this.remotes || []).map((r) => cloudItemHtml(r, here, admin)).join('');

    treeScroll.innerHTML = html`${top}${raw(
      [
        section('pinned', t('fmside.pinned', 'Pinned'), pinned, favorites()),
        section('shared', t('fm.place_shares', 'Shared folders'), places('shared', sharedPlaces), sharedPlaces),
        section('views', t('fmside.views', 'Views'), views),
        section('drives', t('fmsec.drives', 'Drives'), places('drives', drivePlaces), drivePlaces),
        // Cloud is there even with no account yet: its "+" adds one
        section('cloud', t('fmsec.cloud', 'Cloud'), clouds, this.remotes || [], cloudAdd, true),
        admin ? section('system', t('fmsec.system', 'System'), places('system', sysPlaces), sysPlaces) : '',
      ].join('')
    )}
      <div class="fm-tree-group fm-tree-bin">
        ${place(`${base}/.RecycleBin`, I('bin'), t('fmside.bin', 'Trash'), !atHome && inBin, this.binMeta?.() ? `<span class="fm-tree-count">${escapeHtml(this.binMeta())}</span>` : '')}
      </div>`;

    if (keepFocus)
      /** @type {HTMLElement | null} */ (treeScroll.querySelector(`[data-side-toggle="${keepFocus}"]`))?.focus();

    // fmside-1: a section's heading folds it; Cloud's "+" adds an account
    treeScroll.querySelectorAll('[data-side-toggle]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        this.fold(btn.getAttribute('data-side-toggle') || '');
      });
    });
    treeScroll.querySelector('[data-cloud-add]')?.addEventListener('click', (e) => {
      e.stopPropagation();
      openCloudConnect();
    });

    // Click and Drag & Drop handlers for tree items
    treeScroll.querySelectorAll('[data-fav-remove]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        removeFavorite(btn.dataset.favRemove);
      });
    });

    treeScroll.querySelectorAll('[data-cloud-share]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        openCloudAccess(btn.getAttribute('data-cloud-share'));
      });
    });

    treeScroll.querySelectorAll('.fm-tree-item').forEach((item) => {
      item.addEventListener('click', (e) => {
        e.stopPropagation();
        const p = item.dataset.path;
        if (item.dataset.cloudName) openCloudItem(this.fm, item); // ADR 0021: connected first if needed
        else if ('cloudConnect' in item.dataset) openCloudConnect();
        else if (p) this.fm.loadPath(p);
        else if ('fmHome' in item.dataset) this.fm.loadPath(FM_HOME);
        else if ('recent' in item.dataset) this.fm.showRecent?.();
        else if ('sharedHome' in item.dataset) this.fm.showSharedWithMe?.();
        else if ('sharedLinks' in item.dataset) this.fm.loadPath(FM_SHARED); // its own page (filescv-d)
        else if ('freeSpace' in item.dataset) import('./fm-free-space.js').then((m) => m.openFreeSpace());
        else if ('photosApp' in item.dataset) import('./photos-app/photos-app.js').then((m) => m.openPhotos());
        else if ('videosApp' in item.dataset) import('./videos/videos-app.js').then((m) => m.openVideosApp());
        else if (item.dataset.labelColour) openLabelList(item.dataset.labelColour, this.fm);
      });
    });

    // a place, or a folder of the folder tree (ftree-1), takes a drag from File Explorer or the computer
    /** @param {HTMLElement} item */
    const wireDrop = (item) => {
      item.addEventListener('dragover', (e) => {
        // a view, a cloud account or "Add a cloud account" holds no files: no drop and no badge there
        if (!takesDrop(item)) return;
        e.preventDefault();
        e.stopPropagation();
        const to = item.dataset.path || '';
        e.dataTransfer.dropEffect = to.includes('.RecycleBin') ? 'move' : markDrop(item, liveDrag(), to, e);
        item.classList.add('fm-tree-drop-hover');
      });

      item.addEventListener('dragleave', (e) => {
        e.preventDefault();
        item.classList.remove('fm-tree-drop-hover');
        item.removeAttribute('data-drop');
      });

      item.addEventListener('drop', async (e) => {
        e.preventDefault();
        e.stopPropagation();
        item.classList.remove('fm-tree-drop-hover');
        item.removeAttribute('data-drop');
        const targetPath = item.dataset.path;
        if (!targetPath || !takesDrop(item)) return;

        const payload = readDropPayload(e); // a File Explorer drag; never text, never an ended drag
        if (payload) {
          setLiveDrag(null);
          const chosen = dropAction(payload.paths, targetPath, e, payload.action); // within one place it moves
          if (targetPath.includes('.RecycleBin')) {
            this.fm.askDelete?.(payload.paths); // one question and one request for them all
            return;
          }
          const action = chosen === 'ask' ? await settleDrop(chosen, payload.paths.length) : chosen; // asked, when chosen
          if (!action) return;
          const done = await executeTransferWithConflictCheck(payload.paths, targetPath, action);
          // a move onto the folder the items are in does nothing: say so rather than nothing at all
          if (!done?.started && done?.reason === 'already_there')
            showToast(t('fmdrop.already_there', 'They are already in that folder.'), 'info');
          return;
        }

        // External OS file drops on sidebar item
        if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
          if (typeof this.fm.uploadFiles === 'function') {
            await this.fm.uploadFiles(e.dataTransfer.files, targetPath);
          }
        }
      });
    };
    treeScroll.querySelectorAll('.fm-tree-item').forEach(wireDrop);
    this.wireDrop = wireDrop;
    this.mountFolderTree(treeScroll);
  }

  /** ftree-1: the folder tree, when the person turned it on (Files' Settings › Look); never on a phone. */
  wantsFolderTree() {
    return filesChoices().folder_tree && !isCompact();
  }

  /** The window's view with one choice changed, saved with the person's account (every window follows). */
  saveChoice(choice) {
    saveFilesView({ ...(this.fm.filesView ? this.fm.filesView() : startingView()), ...choice });
  }

  /** Folds or unfolds a section of the sidebar (fmside-1), in every window, kept with the person's account. */
  fold(id) {
    if (!SECTIONS.includes(id)) return;
    const now = foldedSet(filesChoices().side_folded);
    if (now.has(id)) now.delete(id);
    else now.add(id);
    const folded = SECTIONS.filter((s) => now.has(s));
    this.saveChoice({ side_folded: folded });
    KibotoEventBus.emit('fm:side', { side_folded: folded });
  }

  /**
   * The folder trees in their sections (their code loads the first time); taken away when turned off.
   * A tree new to the window opens again the folders the person had open.
   */
  mountFolderTree(treeScroll) {
    const hosts = /** @type {HTMLElement[]} */ ([...treeScroll.querySelectorAll('.fm-ftree-host[data-tree]')]);
    const keys = new Set(hosts.map((h) => h.getAttribute('data-tree') || ''));
    this.folderTrees.forEach((tree, key) => {
      if (keys.has(key)) return;
      tree.destroy();
      this.folderTrees.delete(key);
    });
    if (!hosts.length) return;
    const show = (m) => {
      if (!this.container || !this.wantsFolderTree()) return;
      const fresh = [];
      for (const host of hosts) {
        const key = host.getAttribute('data-tree') || '';
        if (!host.isConnected) continue;
        let tree = this.folderTrees.get(key);
        if (!tree) {
          tree = new m.FolderTree({
            open: (path) => this.fm.loadPath(path),
            wireDrop: (row) => this.wireDrop?.(row),
            icon: sideIcon('folder'),
            label: host.closest('.fm-side-sec')?.querySelector('.fm-tree-group-title')?.textContent || '',
            onToggle: (path, open) =>
              this.saveChoice({ tree_open: rememberOpen(filesChoices().tree_open, path, open) }),
          });
          this.folderTrees.set(key, tree);
          fresh.push(tree);
        }
        tree.setRoots(this._treePlaces?.[key] || []);
        tree.attach(host);
      }
      this.revealTrees();
      const kept = filesChoices().tree_open;
      for (const tree of fresh) tree.restore(kept.filter((p) => this.treeOf(p) === tree));
    };
    this._treeCode ||= import('./fm-folder-tree.js');
    this._treeCode.then(show, () => {
      this._treeCode = null; // tried again the next time the sidebar is drawn
    });
  }

  /** The tree whose place holds `path` most closely (My files inside the main pool is My files'). */
  treeOf(path) {
    let best = null;
    let len = -1;
    this.folderTrees.forEach((tree) => {
      const top = path ? tree.model.rootOf(path) : null;
      if (top && top.path.length > len) {
        len = top.path.length;
        best = tree;
      }
    });
    return best;
  }

  /** The folder on screen, marked and opened up to in the one tree it belongs to. */
  revealTrees() {
    const here = this.treeHere();
    const owner = this.treeOf(here);
    this.folderTrees.forEach((tree) => tree.reveal(tree === owner ? here : ''));
  }

  /** The folder the tree marks: none on Home, Shared by me or in the Bin. */
  treeHere() {
    const here = String(this.fm.currentPath || '');
    return this.fm.atHome || this.fm._atShared || here.includes('/.RecycleBin') ? '' : here;
  }

  updateActive(currentPath) {
    if (!this.container) return;
    this.revealTrees();
    const atHome = Boolean(this.fm?.atHome);
    const here = String(currentPath || '');
    // fmside-1: the place the folder on screen is in is marked (the closest one: a pinned folder inside a
    // shared folder), not only the place itself; the folder trees mark their own rows
    const holds = (p) => Boolean(p) && (here === p || here.startsWith(`${p}/`));
    let closest = '';
    this.container.querySelectorAll('.fm-tree-item[data-path]:not(.fm-ftree-row)').forEach((item) => {
      const p = item.dataset.path || '';
      if (holds(p) && p.length > closest.length) closest = p;
    });
    this.container.querySelectorAll('.fm-tree-item:not(.fm-ftree-row)').forEach((item) => {
      const p = item.dataset.path;
      if (atHome || this.fm?._atShared || 'fmHome' in item.dataset || 'sharedLinks' in item.dataset) {
        const on =
          (atHome && 'fmHome' in item.dataset) || (Boolean(this.fm?._atShared) && 'sharedLinks' in item.dataset);
        item.classList.toggle('active', on);
        if (on) item.setAttribute('aria-current', 'true');
        else item.removeAttribute('aria-current');
      } else if (item.classList.contains('fm-tree-sub-item')) {
        if (p && (currentPath === p || currentPath.startsWith(p + '/'))) {
          item.classList.add('active');
        } else {
          item.classList.remove('active');
        }
      } else {
        const on = Boolean(p) && p === closest;
        item.classList.toggle('active', on);
        if (on && item.getAttribute('role') === 'button') item.setAttribute('aria-current', 'true');
        else item.removeAttribute('aria-current');
      }
    });
  }
}

/**
 * 4. Transfers for one explorer window: all windows share transfer-center.js, and its button opens
 * the top bar's ⇅ panel on them.
 */
export class FmTransfersCockpit {
  constructor(fmWindow) {
    this.fm = fmWindow;
    transferCenter.connect();
  }

  createCockpitDOM() {
    transferCenter.render(); // the button's count, on a window built again
  }

  get isOpen() {
    return transferCenter.isOpen;
  }

  toggle(show = null) {
    return transferCenter.toggle(show);
  }

  render() {
    transferCenter.render();
  }
}

/**
 * 5. Glassmorphic Context Menu with Viewport Boundary Clamping
 */
export class FmContextMenu {
  /** @type {FmContextMenu | null} the window's menu that is open now */
  static current = null;

  constructor(fmWindow) {
    this.fm = fmWindow;
    this.menuEl = null;
    this.targetItem = null;
    /** @type {HTMLElement | null} where focus goes back to when the menu closes */
    this._returnFocus = null;
    this.init();
  }

  /**
   * One menu element and one set of page listeners for every window: the window that opens the
   * menu owns it until it closes. Each window added its own listeners, so the keys moved two items
   * at a time with two windows open, and closed windows kept listening.
   */
  init() {
    let el = document.getElementById('fm-context-menu');
    if (!el) {
      el = document.createElement('div');
      el.id = 'fm-context-menu';
      el.className = 'fm-context-menu';
      el.setAttribute('role', 'menu');
      el.style.display = 'none';
      el.style.position = 'fixed';
      el.style.zIndex = '99999';
      document.body.appendChild(el);
    }
    this.menuEl = el;
    if (/** @type {any} */ (el)._fmBound) return;
    /** @type {any} */ (el)._fmBound = true;
    const hideOpen = () => FmContextMenu.current?.hide();
    document.addEventListener('click', hideOpen);
    // Any press outside the menu closes it: dragging a window never produces a click
    document.addEventListener(
      'pointerdown',
      (e) => {
        if (!el.contains(/** @type {Node} */ (e.target))) hideOpen();
      },
      true
    );
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') hideOpen();
    });
    el.addEventListener('keydown', (e) => onMenuKeys(el, e, hideOpen));
    window.addEventListener('blur', hideOpen);
    window.addEventListener('resize', hideOpen);
  }

  /** What the menu is opened on, for the one list of actions (fm-menu-list.js). */
  menuContext(fileItem) {
    const fm = this.fm;
    const one = fm.selectedPaths.size === 1 && Boolean(fileItem);
    return {
      item: fileItem,
      count: fileItem ? fm.selectedPaths.size : 0,
      mayWrite: fm.canWrite !== false, // where the person may only read: nothing that changes the folder
      links: canMakeLinks(), // kids and guests make no links for outsiders
      inBin: Boolean(fm._inBin),
      inImage: isImagePath(fm.currentPath),
      canTab: typeof fm.openInNewTab === 'function',
      canMany: typeof fm.renameMany === 'function',
      canIndex: mayManageIndex(currentUser()),
      canSync: canOpen('sync', currentUser()),
      canEdit: canOpen('editor', currentUser()),
      canTerminal: canOpen('terminal', currentUser()),
      canKib: true,
      user: currentUser(),
      favorite: fileItem ? Boolean(fileItem.is_dir && isFavorite(fileItem.path)) : isFavorite(fm.currentPath),
      compact: isCompact(),
      disc: one && !fileItem.is_dir && isImageName(fileItem.name),
      mod: modKey(),
    };
  }

  show(e, fileItem = null) {
    e.preventDefault();
    e.stopPropagation();
    if (FmContextMenu.current && FmContextMenu.current !== this) FmContextMenu.current.hide();
    FmContextMenu.current = this; // this window owns the one menu now
    if (!this.menuEl || !this.menuEl.isConnected) this.init();
    this.targetItem = fileItem;
    const ctx = this.menuContext(fileItem);
    // empty space in a folder also sorts it
    const sort = !fileItem && !ctx.inImage ? sortMenuHtml(this.fm.currentSortBy, this.fm.currentSortDir) : '';
    this._returnFocus = /** @type {HTMLElement | null} */ (document.activeElement);
    this.menuEl.innerHTML = menuHtml(actionList(ctx), sort);
    this.menuEl.style.display = 'block';

    // Viewport edge clamping
    const menuWidth = this.menuEl.offsetWidth || 220; // sized to its longest row
    const menuHeight = this.menuEl.offsetHeight || 300;
    let left = e.clientX;
    let top = e.clientY;

    if (left + menuWidth > window.innerWidth - 10) {
      left = Math.max(10, window.innerWidth - menuWidth - 10);
    }
    if (top + menuHeight > window.innerHeight - 10) {
      top = Math.max(10, window.innerHeight - menuHeight - 10);
    }

    this.menuEl.style.left = `${left}px`;
    this.menuEl.style.top = `${top}px`;
    const first = /** @type {HTMLElement | null} */ (
      this.menuEl.querySelector('[role="menuitem"], [role="menuitemradio"]')
    );
    if (first) first.focus(); // a menu opened with Shift+F10 or the menu key is used by keyboard

    // Click handler for menu actions
    this.menuEl.querySelectorAll('.fm-ctx-item').forEach((item) => {
      item.addEventListener('click', (ev) => {
        ev.stopPropagation();
        if (item.dataset.act === 'more-toggle') {
          this.toggleMore(item);
          return;
        }
        this.hide();
        this.handleAction(item.dataset.act);
      });
    });
  }

  /** Opens or folds "More": its entries were in the menu from the start, out of sight. */
  toggleMore(toggle) {
    const box = /** @type {HTMLElement | null} */ (toggle.nextElementSibling);
    if (!box) return;
    box.hidden = !box.hidden;
    toggle.setAttribute('aria-expanded', box.hidden ? 'false' : 'true');
    if (!box.hidden) /** @type {HTMLElement | null} */ (box.querySelector('[role="menuitem"]'))?.focus();
    // a menu near the bottom of the screen moves up to keep its new rows in sight
    const menu = this.menuEl;
    const r = menu?.getBoundingClientRect();
    if (menu && r && r.bottom > window.innerHeight - 10)
      menu.style.top = `${Math.max(10, window.innerHeight - r.height - 10)}px`;
  }

  hide() {
    if (FmContextMenu.current === this) FmContextMenu.current = null;
    if (!this.menuEl || this.menuEl.style.display === 'none') return;
    this.menuEl.style.display = 'none';
    const back = this._returnFocus;
    this._returnFocus = null;
    if (back && typeof back.focus === 'function' && document.contains(back)) back.focus();
  }

  handleAction(act) {
    if (!act) return;
    const item = this.targetItem;
    const paths = Array.from(this.fm.selectedPaths);

    switch (act) {
      case 'preview':
        if (item && isImagePath(item.path)) openImageFile(item);
        else if (item) openFilePreviewModal(item.path, item.name);
        break;
      case 'open-image': // a disc image opened as a read-only folder (ADR 0022)
        if (item) this.fm.loadPath(imagePath(item.path));
        break;
      case 'upload-folder': // ADR 0023
        this.fm.uploadFolder?.();
        break;
      case 'image-download':
        if (item) openImageFile(item, true);
        break;
      case 'open':
        if (item && item.is_dir) this.fm.loadPath(item.path);
        break;
      case 'restore':
        this.fm.restoreFromBin(paths.length ? paths : [item?.path].filter(Boolean));
        break;
      case 'sort-name':
      case 'sort-size':
      case 'sort-type':
      case 'sort-mtime':
        this.fm.setSort(act.slice(5), this.fm.currentSortDir);
        break;
      case 'sort-asc':
      case 'sort-desc':
        this.fm.setSort(this.fm.currentSortBy, act.slice(5));
        break;
      case 'new-window':
        window.openNewFileManagerWindow?.(item && item.is_dir ? item.path : this.fm.currentPath);
        break;
      case 'cut':
        this.fm.handleClipboardAction('move');
        break;
      case 'copy':
        this.fm.handleClipboardAction('copy');
        break;
      case 'paste':
        this.fm.handlePaste();
        break;
      case 'duplicate':
        this.fm.duplicateSelected();
        break;
      case 'rename':
        if (item) this.fm.triggerRename(item);
        break;
      case 'archive-create':
        this.fm.createArchive(paths);
        break;
      case 'archive-extract':
        if (item) this.fm.extractArchive(item.path);
        break;
      case 'photo-import': // a Google Takeout or iCloud export (NFEAT-3)
        if (item) import('./photo-import.js').then((m) => m.openPhotoImport(item.path));
        break;
      case 'icloud-photos': // with an Apple ID sign-in, into this folder (NFEAT-3, D14)
        if (item) import('./photo-import.js').then((m) => m.openICloudPhotos(item.path));
        break;
      case 'share':
        if (item) this.fm.handleAction('share', item.path, item.name);
        break;
      case 'new-tab':
        this.fm.openInNewTab?.(item && item.is_dir ? item.path : this.fm.currentPath);
        break;
      case 'show-in-folder':
        if (item) this.fm.showInFolder?.(item);
        break;
      case 'rename-many':
        this.fm.renameMany?.();
        break;
      case 'ask-files':
        if (item) this.fm.handleAction('ask-files', item.path, item.name);
        break;
      case 'info-here':
        this.fm.openDetails?.(null);
        break;
      case 'info':
        if (item) this.fm.openDetails?.(item);
        break;
      case 'checksum': // worked out in the details at once
        if (item) this.fm.openDetails?.(item, { checksum: true });
        break;
      case 'versions':
        if (item) {
          import('./file-versions.js').then((m) =>
            m.openPreviousVersions(item.path, item.name, () => this.fm.loadPath(this.fm.currentPath))
          );
        }
        break;
      case 'label':
        if (item) openLabelPicker(item);
        break;
      case 'ask-kib':
        if (item) window.askKibAbout?.(item.path, item.name);
        break;
      case 'ask-kib-here': {
        const dir = this.fm.currentPath || '/';
        window.askKibAbout?.(dir, dir.split('/').filter(Boolean).pop() || '/');
        break;
      }
      case 'open-terminal': {
        const dir = item && item.is_dir ? item.path : this.fm.currentPath;
        if (dir) KibotoEventBus.emit('app:open', { id: 'terminal', arg: { cwd: dir } });
        break;
      }
      case 'fav-toggle':
        if (item && item.is_dir) toggleFavorite(item.path, item.name);
        break;
      case 'fav-toggle-here':
        toggleFavorite(this.fm.currentPath);
        break;
      case 'trash':
        this.fm.bulkDelete();
        break;
      case 'download':
        this.fm.downloadSelected();
        break;
      case 'move-to':
      case 'copy-to':
        this.fm.sendSelectedTo(act === 'move-to' ? 'move' : 'copy');
        break;
      case 'open-editor':
        if (item) KibotoEventBus.emit('app:open', { id: 'editor', arg: { path: item.path } });
        break;
      case 'open-docs':
      case 'file-in-papers':
      case 'import-contacts':
      case 'import-calendar':
        if (item) openFileInApp(act, item.path);
        break;
      case 'sync-folder':
        openFileInApp('sync-folder', item && item.is_dir ? item.path : this.fm.currentPath);
        break;
      case 'text-index': // ADR 0020: asks the server about the folder, then does what fits
        textIndexAction(item && item.is_dir ? item.path : this.fm.currentPath);
        break;
    }
  }
}

/**
 * 6. Batch Draining OS Recursive Directory Extractor
 * Prevents Chromium's 100-item cutoff using while(true) loop on readEntries().
 */
export async function extractDataTransferEntries(dataTransfer) {
  const filesToUpload = []; // { file, relPath }
  const items = dataTransfer.items;
  if (!items) return filesToUpload;

  async function scanEntry(entry, path = '') {
    if (entry.isFile) {
      const file = await new Promise((res, rej) => entry.file(res, rej));
      filesToUpload.push({ file, relPath: path ? `${path}/${file.name}` : file.name });
    } else if (entry.isDirectory) {
      const dirReader = entry.createReader();
      const currentPath = path ? `${path}/${entry.name}` : entry.name;
      while (true) {
        const batch = await new Promise((res, rej) => dirReader.readEntries(res, rej));
        if (!batch || batch.length === 0) break;
        for (const child of batch) {
          await scanEntry(child, currentPath);
        }
      }
    }
  }

  const promises = [];
  for (let i = 0; i < items.length; i++) {
    const item = items[i];
    if (item.webkitGetAsEntry) {
      const entry = item.webkitGetAsEntry();
      if (entry) promises.push(scanEntry(entry));
    } else if (item.kind === 'file') {
      const f = item.getAsFile();
      if (f) filesToUpload.push({ file: f, relPath: f.name });
    }
  }
  await Promise.all(promises);
  return filesToUpload;
}

/**
 * On a phone the path sits in the title row, next to the window's name: one row less (the owner,
 * 19 Nov 2026). On a wider screen it is back in the toolbar, before the Refresh button. Returns
 * whether it is in the title now.
 */
export function placePath(windowEl, inTitle) {
  const path = windowEl?.querySelector('.fm-path-container');
  const title = windowEl?.querySelector('.os-window-title');
  const toolbar = windowEl?.querySelector('.fm-toolbar');
  if (!path || !title || !toolbar) return false;
  path.dataset.noDrag = ''; // in the title row a tap on it is a tap, not the start of dragging the window
  if (inTitle && path.parentElement !== title) title.appendChild(path);
  else if (!inTitle && path.parentElement === title) {
    const refresh = toolbar.querySelector(':scope > .fm-refresh-btn');
    toolbar.insertBefore(path, refresh);
  }
  windowEl.classList.toggle('fm-path-in-title', Boolean(inTitle));
  return Boolean(inTitle);
}
