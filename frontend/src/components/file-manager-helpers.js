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
import { canMakeLinks, currentUser, filesChoices } from './fm-view-prefs.js';
import { canOpen } from '../route-access.js';

import { isCompact } from '../device.js';
import { transferCenter } from './transfer-center.js';
import { imagePath, isImageName, isImagePath, openImageFile } from './fm-disc-image.js';
import { favorites, loadFavorites, removeFavorite, isFavorite, toggleFavorite } from './fm-favorites.js';
import { loadLabels, labelsInUse, labelName, openLabelPicker, openLabelList } from './fm-labels.js';
import { mayManageIndex, textIndexAction } from './fm-content-search.js';
import { actionList, menuHtml } from './fm-menu-list.js';
import { cloudItemsHtml, isFilesAdmin, openCloudAccess, openCloudConnect, openCloudItem } from './fm-cloud.js';
import { FM_HOME, FM_SHARED, asleepMark, placeMeta, setPlaces } from './fm-places.js';
import { sideIcon } from './fm-icons.js';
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

/** "Ctrl" on Windows and Linux, "⌘" on a Mac or iPad (NUX-7). */
export function modKey(nav = typeof navigator !== 'undefined' ? navigator : null) {
  const p = nav ? `${nav.platform || ''} ${nav.userAgent || ''}` : '';
  return /Mac|iPhone|iPad/i.test(p) ? '⌘' : 'Ctrl';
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
    this.boundOnPointerMove = this.onPointerMove.bind(this);
    this.boundOnPointerUp = this.onPointerUp.bind(this);
    this.init();
  }

  init() {
    if (!this.viewport) return;
    this.viewport.addEventListener('pointerdown', (e) => this.onPointerDown(e));
  }

  /** Lets go of the page: a window closed in the middle of a rubber-band selection. */
  destroy() {
    window.removeEventListener('pointermove', this.boundOnPointerMove);
    window.removeEventListener('pointerup', this.boundOnPointerUp);
    this.isSelecting = false;
  }

  onPointerDown(e) {
    // Mouse only, left button only
    if (e.pointerType !== 'mouse' || e.button !== 0) return;
    // Don't initiate marquee if clicking an existing file item, button, input, or scrollbar
    if (e.target.closest('.fm-row, .fm-grid-card, .fm-file-item, button, input, .fm-header-row, a, .fm-act-btn')) {
      return;
    }

    this.isSelecting = true;
    this.hasMoved = false;
    const vpRect = this.viewport.getBoundingClientRect();
    this.startX = e.clientX - vpRect.left + this.viewport.scrollLeft;
    this.startY = e.clientY - vpRect.top + this.viewport.scrollTop;
    this.shiftKey = e.shiftKey;
    this.ctrlKey = e.ctrlKey || e.metaKey;
    this.initialSelection = new Set(this.fm.selectedPaths);

    if (this.marqueeBox) {
      this.marqueeBox.style.left = `${this.startX}px`;
      this.marqueeBox.style.top = `${this.startY}px`;
      this.marqueeBox.style.width = '0px';
      this.marqueeBox.style.height = '0px';
      this.marqueeBox.style.display = 'none';
    }

    window.addEventListener('pointermove', this.boundOnPointerMove);
    window.addEventListener('pointerup', this.boundOnPointerUp);
    try {
      this.viewport.setPointerCapture(e.pointerId);
    } catch (_) {}
  }

  onPointerMove(e) {
    if (!this.isSelecting) return;
    const vpRect = this.viewport.getBoundingClientRect();
    const curX = e.clientX - vpRect.left + this.viewport.scrollLeft;
    const curY = e.clientY - vpRect.top + this.viewport.scrollTop;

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
        this.marqueeBox.style.left = `${left}px`;
        this.marqueeBox.style.top = `${top}px`;
        this.marqueeBox.style.width = `${width}px`;
        this.marqueeBox.style.height = `${height}px`;
        this.marqueeBox.style.display = 'block';
      }

      this.calculateIntersections(left, top, width, height);
    }

    // Auto-scroll when near top or bottom edges
    const edgeMargin = 28;
    if (e.clientY < vpRect.top + edgeMargin) {
      this.viewport.scrollTop -= 14;
    } else if (e.clientY > vpRect.bottom - edgeMargin) {
      this.viewport.scrollTop += 14;
    }
  }

  calculateIntersections(mLeft, mTop, mWidth, mHeight) {
    const mRight = mLeft + mWidth;
    const mBottom = mTop + mHeight;

    const vpRect = this.viewport.getBoundingClientRect();
    const items = this.viewport.querySelectorAll('.fm-row, .fm-grid-card');
    const newSelected = new Set(this.shiftKey || this.ctrlKey ? this.initialSelection : []);

    items.forEach((item) => {
      const path = item.dataset.path;
      if (!path || item.dataset.name === '..') return;
      const r = item.getBoundingClientRect();
      const itemLeft = r.left - vpRect.left + this.viewport.scrollLeft;
      const itemTop = r.top - vpRect.top + this.viewport.scrollTop;
      const itemRight = itemLeft + r.width;
      const itemBottom = itemTop + r.height;

      const intersects = !(itemRight < mLeft || itemLeft > mRight || itemBottom < mTop || itemTop > mBottom);

      if (intersects) {
        if (this.ctrlKey && this.initialSelection.has(path)) {
          newSelected.delete(path);
        } else {
          newSelected.add(path);
        }
      }
    });

    this.fm.selectedPaths = newSelected;
    this.fm.updateRowSelectionUI();
    this.fm.updateSelectionToolbar(); // the details panel follows from there
  }

  onPointerUp(e) {
    if (!this.isSelecting) return;
    this.isSelecting = false;
    if (this.marqueeBox) {
      this.marqueeBox.style.display = 'none';
    }
    window.removeEventListener('pointermove', this.boundOnPointerMove);
    window.removeEventListener('pointerup', this.boundOnPointerUp);
    try {
      this.viewport.releasePointerCapture(e.pointerId);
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
    this._onFolders = (payload) => this.folderTree?.changed(payload?.dirs);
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
    KibotoEventBus.off('fm:refresh', this._onFolders);
    this.folderTree?.destroy();
    this.folderTree = null;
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

    // UX-29: places are buttons with names in the person's language, built from where this
    // server keeps its files (Unraid's /mnt/user, or /mnt/storage, or the first browse root).
    // filesui-a: named groups (Home, Pinned, Views, Storage) and the Recycle Bin at the bottom; each
    // local place says its free space and whether its drive sleeps (told without waking it)
    const base = (this.array && this.array.path) || fmHome();
    const onUnraid = base === '/mnt/user';
    const admin = isFilesAdmin(); // App data and System files are for the people who may open them
    const hasRoot = (p) => (this.roots || []).some((r) => (typeof r === 'string' ? r : r && r.path) === p);
    const atHome = Boolean(this.fm.atHome);
    const I = (name) => sideIcon(name);
    const place = (path, icon, label, active, meta = '') => `
        <div class="fm-tree-item ${active ? 'active' : ''}" data-path="${escapeHtml(path)}" role="button" tabindex="0"${active ? ' aria-current="true"' : ''} title="${escapeHtml(label)}">
          <span class="fm-tree-icon" aria-hidden="true">${icon}</span>
          <span class="fm-tree-label">${escapeHtml(label)}</span>${meta}
        </div>`;
    const at = (p) => !atHome && here === p;
    const inBin = here.includes('/.RecycleBin');
    const inside = (p) => !atHome && !inBin && (here === p || here.startsWith(`${p}/`)); // the bin is its own place
    const view = (attr, icon, label, active = false, hint = '', count = '') => `
        <div class="fm-tree-item${active ? ' active' : ''}" ${attr} role="button" tabindex="0"${hint}>
          <span class="fm-tree-icon" aria-hidden="true">${icon}</span>
          <span class="fm-tree-label">${escapeHtml(label)}</span>${count ? `<span class="fm-tree-count">${escapeHtml(count)}</span>` : ''}
        </div>`;
    const group = (cls, title, body) =>
      body.trim()
        ? `<div class="fm-tree-group ${cls}"><div class="fm-tree-group-title">${escapeHtml(title)}</div>${body}</div>`
        : '';
    const home = this.home;
    const shares = this.household;
    const labels = labelsInUse();
    let html = `
      <div class="fm-tree-group fm-tree-home">
        <div class="fm-tree-item${atHome ? ' active' : ''}" data-fm-home role="button" tabindex="0"${atHome ? ' aria-current="true"' : ''}>
          <span class="fm-tree-icon" aria-hidden="true">${I('home')}</span>
          <span class="fm-tree-label">${escapeHtml(t('fmhome.home', 'Home'))}</span>
        </div>
        ${home?.path ? place(home.path, I('person'), t('fmhome.my_files', 'My files'), inside(home.path), placeMeta(home)) : ''}
      </div>

      ${group(
        'fm-tree-favorites fmh-x',
        t('fmside.pinned', 'Pinned'),
        favorites()
          .map(
            (f) => `
          <div class="fm-tree-item fm-fav-item ${at(f.path) ? 'active' : ''}${f.available === false ? ' is-missing' : ''}" data-path="${escapeHtml(f.path)}" title="${escapeHtml(f.available === false ? t('fm.fav_missing', 'This folder is no longer available') : f.name)}">
            <span class="fm-tree-icon" aria-hidden="true">${I('star')}</span>
            <span class="fm-tree-label" role="button" tabindex="0"${at(f.path) ? ' aria-current="true"' : ''}>${escapeHtml(f.name)}</span>${asleepMark(f)}
            <button type="button" class="fm-fav-remove" data-fav-remove="${escapeHtml(f.path)}" title="${escapeHtml(t('fm.fav_remove', 'Remove from favorites'))}" data-i18n-title="fm.fav_remove" aria-label="${escapeHtml(t('fm.fav_remove', 'Remove from favorites'))}: ${escapeHtml(f.name)}">✕</button>
          </div>`
          )
          .join('')
      )}

      ${group(
        'fm-tree-views',
        t('fmside.views', 'Views'),
        [
          view(
            'data-recent',
            I('clock'),
            t('fmrec.recent', 'Recent'),
            Boolean(this.fm._serverSearch?.recent),
            ` data-i18n-title="fmrec.hint" title="${escapeHtml(t('fmrec.hint', 'Files you opened, uploaded or changed lately'))}"`
          ),
          // filescv-a: the folders opened to the person, on Home; "Shared by me" is the share sheet's All my links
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
          // kept by the owner's decisions: links live here (D4), Free up space is Files' (D3), Photos has an entry (P4)
          canOpen('links', currentUser())
            ? view('data-shared-links', I('link'), t('fm.shared_by_me', 'Shared by me'), Boolean(this.fm._atShared))
            : '',
          canOpen('duplicates', currentUser()) // its one action moves copies to the Bin: not for guests
            ? view(
                'data-free-space',
                I('sparkle'),
                t('fsp.title', 'Free up space'),
                false,
                ` data-i18n-title="fsp.hint" title="${escapeHtml(t('fsp.hint', 'Files kept more than once, of every kind'))}"`
              )
            : '',
          view('data-photos-app', I('photo'), t('photos.title', 'Photos')),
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
        ].join('')
      )}

      ${group(
        'fm-tree-storage fmh-x',
        t('fmside.storage', 'Storage'),
        [
          // each household folder by its name (filescv-a); an older server lists the main pool instead
          ...(shares && shares.length
            ? shares.map((sh) => place(sh.path, I('drive'), sh.name, inside(sh.path), placeMeta(sh)))
            : [place(base, I('drive'), t('fm.place_shares', 'Shared folders'), at(base), placeMeta(this.array))]),
          ...(shares ? [] : (this.shared || []).map((sh) => place(sh.path, I('people'), sh.name, inside(sh.path)))),
          onUnraid && admin
            ? place('/mnt/user/appdata', I('box'), t('fm.place_appdata', 'App data'), at('/mnt/user/appdata'))
            : '',
          onUnraid && admin
            ? place('/mnt/user/system', I('gear'), t('fm.place_system', 'System files'), at('/mnt/user/system'))
            : '',
          ...(this.pools || []).map((p) =>
            place(p.path, I(p.type === 'disk' ? 'usb' : 'drive'), p.name, inside(p.path), placeMeta(p))
          ),
          cloudItemsHtml(this.remotes, here, admin),
          hasRoot('/boot') ? place('/boot', I('chip'), t('fm.place_boot', 'Boot drive'), at('/boot')) : '',
        ].join('')
      )}

      ${this.wantsFolderTree() ? `<div class="fm-tree-group fm-tree-folders"><div class="fm-tree-group-title">${escapeHtml(t('fm.folders', 'Folders'))}</div><div class="fm-ftree-host"></div></div>` : ''}

      <div class="fm-tree-group fm-tree-bin">
        ${place(`${base}/.RecycleBin`, I('bin'), t('fmside.bin', 'Trash'), !atHome && here.includes('.RecycleBin'), this.binMeta?.() ? `<span class="fm-tree-count">${escapeHtml(this.binMeta())}</span>` : '')}
      </div>
    `;

    treeScroll.innerHTML = html;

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

  /** The places the folder tree starts from: My files, the shared folders and the other drives. */
  treePlaces() {
    const mine = this.home?.path ? [{ ...this.home, name: t('fmhome.my_files', 'My files') }] : [];
    const base = (this.array && this.array.path) || fmHome();
    const shares = this.household?.length
      ? this.household
      : [{ ...(this.array || {}), path: base, name: t('fm.place_shares', 'Shared folders') }];
    return [...mine, ...shares, ...(this.pools || [])];
  }

  /** Draws the folder tree in its place (its code loads the first time); takes it away when turned off. */
  mountFolderTree(treeScroll) {
    const host = treeScroll.querySelector('.fm-ftree-host');
    if (!host) {
      this.folderTree?.destroy();
      this.folderTree = null;
      return;
    }
    const show = (tree) => {
      if (!host.isConnected || this.folderTree !== tree) return;
      tree.setRoots(this.treePlaces());
      tree.attach(host);
      tree.reveal(this.treeHere());
    };
    if (this.folderTree) return show(this.folderTree);
    this._treeCode ||= import('./fm-folder-tree.js');
    this._treeCode.then(
      (m) => {
        if (!this.container || !this.wantsFolderTree()) return;
        this.folderTree ||= new m.FolderTree({
          open: (path) => this.fm.loadPath(path),
          wireDrop: (row) => this.wireDrop?.(row),
          icon: sideIcon('folder'),
        });
        show(this.folderTree);
      },
      () => {
        this._treeCode = null; // tried again the next time the sidebar is drawn
      }
    );
  }

  /** The folder the tree marks: none on Home, Shared by me or in the Bin. */
  treeHere() {
    const here = String(this.fm.currentPath || '');
    return this.fm.atHome || this.fm._atShared || here.includes('/.RecycleBin') ? '' : here;
  }

  updateActive(currentPath) {
    if (!this.container) return;
    this.folderTree?.reveal(this.treeHere());
    const atHome = Boolean(this.fm?.atHome);
    this.container.querySelectorAll('.fm-tree-item').forEach((item) => {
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
        if (p === currentPath) {
          item.classList.add('active');
        } else {
          item.classList.remove('active');
        }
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
