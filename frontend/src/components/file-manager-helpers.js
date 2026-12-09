/**
 * Kiboto - SOTA File Explorer Auxiliary Engines
 * Handles 2D Canvas Marquee Selection, 3-Pane Sidebar Tree, Metadata Inspector,
 * Popover Context Menu with Viewport Boundary Clamping, and Transfer Queue Cockpit.
 */

import { t } from '../i18n.js';
import { escapeHtml } from '../utils.js';
import { KibotoEventBus } from '../event-bus.js';
import { formatBytes, executeTransferWithConflictCheck } from './file-manager.js';
import { hasVersions, readDropPayload, setLiveDrag } from './fm-actions.js';
import { openFilePreview as openFilePreviewModal } from '../file-preview-loader.js';
import { auth, api, pageHeaders } from '../api.js';
import { signedUrl, SHORT_URL_SECS } from '../signed-url.js';
import { thumbKind, previewUrl } from './viewer-kit.js';
import { canPlayHere, describeMedia, mediaInfoUrl } from './media-support.js';
import { showToast } from '../toast.js';
import { canMakeLinks, currentUser } from './fm-view-prefs.js';
import { canOpen } from '../route-access.js';

import { formatDateTime } from '../format.js';
import { isCompact } from '../device.js';
import { transferCenter } from './transfer-center.js';
import { imagePath, isImageName, isImagePath, openImageFile } from './fm-disc-image.js';
import { favorites, loadFavorites, removeFavorite, isFavorite, toggleFavorite } from './fm-favorites.js';
import { loadLabels, labelsInUse, labelName, openLabelPicker, openLabelList } from './fm-labels.js';
import { continueGroupHtml, loadContinue, openContinueItem } from './fm-continue.js';
import { offerTextIndex } from './fm-content-search.js';
import { cloudItemsHtml, isFilesAdmin, openCloudAccess, openCloudConnect, openCloudItem } from './fm-cloud.js';
import { FM_HOME, asleepMark, placeMeta, setPlaces } from './fm-places.js';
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
  const items = /** @type {HTMLElement[]} */ ([...menu.querySelectorAll('[role="menuitem"], [role="menuitemradio"]')]);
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

export function isGuardedSystemDir(path) {
  if (!path) return false;
  const normalized = String(path).replace(/\\/g, '/').toLowerCase();
  const guarded = [
    '/boot',
    '/etc',
    '/sys',
    '/proc',
    '/dev',
    '/usr',
    '/bin',
    '/sbin',
    '/var',
    '/appdata',
    '/mnt/user/appdata',
  ];
  return guarded.some((p) => normalized === p || normalized.startsWith(p + '/'));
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
    this.fm.updateSelectionToolbar();
    if (this.fm.inspector) this.fm.inspector.update();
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
    this.fm.updateSelectionToolbar();
    if (this.fm.inspector) this.fm.inspector.update();
  }
}

/**
 * 2. Left Tree Navigation Sidebar
 * Expandable storage places, NVMe pools, array shares, remotes, and favorites.
 */
export class FmSidebarTree {
  constructor(fmWindow, containerEl) {
    this.fm = fmWindow;
    this.container = containerEl;
    this.roots = [];
    this.remotes = [];
    this.expandedPaths = new Set([fmHome()]);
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
    this._onContinue = () => {
      this.render();
      this.fm.renderViewport?.();
    };
    KibotoEventBus.on('media:continue', this._onContinue);
    // only a mount that came or went changes the places; a copy or a rename does not (every
    // window, open or closed, read the roots again after each one)
    KibotoEventBus.on('storage:mount_changed', this._onMountChanged);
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
    await Promise.all([this.loadRoots(), loadFavorites(), loadLabels(), loadContinue(true)]);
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
    if (this._onContinue) {
      KibotoEventBus.off('media:continue', this._onContinue);
      this._onContinue = null;
    }
    if (this._onMountChanged) {
      KibotoEventBus.off('storage:mount_changed', this._onMountChanged);
      this._onMountChanged = null;
    }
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
        { name: t('dock.recycle_bin', 'Recycle Bin'), path: `${fmHome()}/.RecycleBin`, icon: '🗑️', is_dir: true },
        { name: t('fm.cloud_mounts', 'Cloud folders'), path: '/mnt/remotes', icon: '☁️', is_dir: true },
      ];
    }
  }

  render() {
    if (!this.container) return;
    const treeScroll = this.container.querySelector('.fm-tree-scroll');
    if (!treeScroll) return;
    const here = String(this.fm.currentPath || '');

    const isCloudActive = here === '/mnt/remotes';

    // UX-29: places are buttons with names in the person's language, built from where this
    // server keeps its files (Unraid's /mnt/user, or /mnt/storage, or the first browse root).
    // filesui-a: named groups (Home, Pinned, Views, Storage) and the Recycle Bin at the bottom; each
    // local place says its free space and whether its drive sleeps (told without waking it)
    const base = (this.array && this.array.path) || fmHome();
    const onUnraid = base === '/mnt/user';
    const admin = isFilesAdmin(); // App data and System files are for the people who may open them
    const hasRoot = (p) => (this.roots || []).some((r) => (typeof r === 'string' ? r : r && r.path) === p);
    const atHome = Boolean(this.fm.atHome);
    const place = (path, icon, label, active, meta = '') => `
        <div class="fm-tree-item ${active ? 'active' : ''}" data-path="${escapeHtml(path)}" role="button" tabindex="0"${active ? ' aria-current="true"' : ''} title="${escapeHtml(label)}">
          <span class="fm-tree-icon" aria-hidden="true">${icon}</span>
          <span class="fm-tree-label">${escapeHtml(label)}</span>${meta}
        </div>`;
    const at = (p) => !atHome && here === p;
    const inside = (p) => !atHome && (here === p || here.startsWith(`${p}/`));
    const view = (attr, icon, label, active = false, hint = '') => `
        <div class="fm-tree-item${active ? ' active' : ''}" ${attr} role="button" tabindex="0"${hint}>
          <span class="fm-tree-icon" aria-hidden="true">${icon}</span>
          <span class="fm-tree-label">${escapeHtml(label)}</span>
        </div>`;
    const group = (cls, title, body) =>
      body.trim()
        ? `<div class="fm-tree-group ${cls}"><div class="fm-tree-group-title">${escapeHtml(title)}</div>${body}</div>`
        : '';
    const home = this.home;
    let html = `
      <div class="fm-tree-group fm-tree-home">
        <div class="fm-tree-item${atHome ? ' active' : ''}" data-fm-home role="button" tabindex="0"${atHome ? ' aria-current="true"' : ''}>
          <span class="fm-tree-icon" aria-hidden="true">🏠</span>
          <span class="fm-tree-label">${escapeHtml(t('fmhome.home', 'Home'))}</span>
        </div>
        ${home?.path ? place(home.path, '👤', t('fmhome.my_files', 'My files'), inside(home.path), placeMeta(home)) : ''}
      </div>

      ${group(
        'fm-tree-favorites fmh-x',
        t('fmside.pinned', 'Pinned'),
        favorites()
          .map(
            (f) => `
          <div class="fm-tree-item fm-fav-item ${at(f.path) ? 'active' : ''}${f.available === false ? ' is-missing' : ''}" data-path="${escapeHtml(f.path)}" title="${escapeHtml(f.available === false ? t('fm.fav_missing', 'This folder is no longer available') : f.name)}">
            <span class="fm-tree-icon" aria-hidden="true">📌</span>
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
            '🕘',
            t('fmrec.recent', 'Recent'),
            Boolean(this.fm._serverSearch?.recent),
            ` data-i18n-title="fmrec.hint" title="${escapeHtml(t('fmrec.hint', 'Files you opened, uploaded or changed lately'))}"`
          ),
          canOpen('links', currentUser()) ? view('data-shared-links', '🔗', t('fm.shared_by_me', 'Shared by me')) : '', // Start's rule: only for people who can make and list links
          // its one action moves copies to the Recycle Bin: not for guests
          canOpen('duplicates', currentUser())
            ? view(
                'data-free-space',
                '🧹',
                t('fsp.title', 'Free up space'),
                false,
                ` data-i18n-title="fsp.hint" title="${escapeHtml(t('fsp.hint', 'Files kept more than once, of every kind'))}"`
              )
            : '',
          view('data-photos-app', '📷', t('photos.title', 'Photos')),
          view('data-videos-app', '🎬', t('vapp.title', 'Videos')),
        ].join('')
      )}

      ${continueGroupHtml()}

      ${
        labelsInUse().length
          ? `
      <div class="fm-tree-group fm-tree-labels fmh-x">
        <div class="fm-tree-group-title">${t('fm.labels', 'Labels')}</div>
        ${labelsInUse()
          .map(
            (l) => `
          <div class="fm-tree-item fm-label-item" data-label-colour="${l.colour}">
            <span class="fm-label-dot" data-colour="${l.colour}" aria-hidden="true"></span>
            <span class="fm-tree-label" role="button" tabindex="0">${escapeHtml(labelName(l.colour))}</span>
            <span class="fm-tree-count">${l.count}</span>
          </div>`
          )
          .join('')}
      </div>`
          : ''
      }

      ${group(
        'fm-tree-storage fmh-x',
        t('fmside.storage', 'Storage'),
        [
          place(base, '📁', t('fm.place_shares', 'Shared folders'), at(base), placeMeta(this.array)),
          ...(this.shared || []).map((s) => place(s.path, '👥', s.name, inside(s.path))),
          onUnraid && admin
            ? place('/mnt/user/appdata', '⚡', t('fm.place_appdata', 'App data'), at('/mnt/user/appdata'))
            : '',
          onUnraid && admin
            ? place('/mnt/user/system', '⚙️', t('fm.place_system', 'System files'), at('/mnt/user/system'))
            : '',
          ...(this.pools || []).map((p) =>
            place(p.path, p.type === 'disk' ? '💽' : '⚡', p.name, inside(p.path), placeMeta(p))
          ),
          place('/mnt/remotes', '☁️', t('fm.cloud_mounts', 'Cloud folders'), !atHome && isCloudActive),
          cloudItemsHtml(this.remotes, here, admin),
          hasRoot('/boot') ? place('/boot', '💾', t('fm.place_boot', 'Boot drive'), at('/boot')) : '',
        ].join('')
      )}

      <div class="fm-tree-group fm-tree-bin">
        ${place(`${base}/.RecycleBin`, '🗑️', t('dock.recycle_bin', 'Recycle Bin'), !atHome && here.includes('.RecycleBin'))}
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
        else if ('sharedLinks' in item.dataset) import('./shared-links.js').then((m) => m.openSharedLinks());
        else if ('freeSpace' in item.dataset) import('./fm-free-space.js').then((m) => m.openFreeSpace());
        else if ('photosApp' in item.dataset) import('./photos-app/photos-app.js').then((m) => m.openPhotos());
        else if ('videosApp' in item.dataset) import('./videos/videos-app.js').then((m) => m.openVideosApp());
        else if (item.dataset.mediaPath) openContinueItem(item, openFilePreviewModal);
        else if (item.dataset.labelColour) openLabelList(item.dataset.labelColour, this.fm);
      });

      item.addEventListener('dragover', (e) => {
        e.preventDefault();
        e.stopPropagation();
        e.dataTransfer.dropEffect = e.altKey ? 'copy' : 'move';
        item.classList.add('fm-tree-drop-hover');
      });

      item.addEventListener('dragleave', (e) => {
        e.preventDefault();
        item.classList.remove('fm-tree-drop-hover');
      });

      item.addEventListener('drop', async (e) => {
        e.preventDefault();
        e.stopPropagation();
        item.classList.remove('fm-tree-drop-hover');
        const targetPath = item.dataset.path;
        if (!targetPath) return;

        const payload = readDropPayload(e); // a File Explorer drag; never text, never an ended drag
        if (payload) {
          setLiveDrag(null);
          const action = e.altKey ? 'copy' : payload.action || 'move';
          if (targetPath.includes('.RecycleBin')) {
            this.fm.askDelete?.(payload.paths); // one question and one request for them all
          } else {
            await executeTransferWithConflictCheck(payload.paths, targetPath, action);
          }
          return;
        }

        // External OS file drops on sidebar item
        if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
          if (typeof this.fm.uploadFiles === 'function') {
            await this.fm.uploadFiles(e.dataTransfer.files, targetPath);
          }
        }
      });
    });
  }

  updateActive(currentPath) {
    if (!this.container) return;
    const atHome = Boolean(this.fm?.atHome);
    this.container.querySelectorAll('.fm-tree-item').forEach((item) => {
      const p = item.dataset.path;
      if (atHome || 'fmHome' in item.dataset) {
        const on = atHome && 'fmHome' in item.dataset;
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
 * 3. Right-Hand Metadata & Inspector Pane
 * Live previews, POSIX permissions, SHA-256 calculator, and spindown-safe folder size.
 */
export class FmInspector {
  constructor(fmWindow, containerEl) {
    this.fm = fmWindow;
    this.container = containerEl;
    this.isVisible = false;
    /** @type {{ path: string, name: string, is_dir: boolean, mode?: string } | null} */
    this.target = null;
    this.init();
  }

  init() {
    if (!this.container) return;
    const closeBtn = this.container.querySelector('.fm-inspector-close-btn');
    if (closeBtn) {
      closeBtn.addEventListener('click', () => this.toggle(false));
    }
  }

  /**
   * Gives the ids in the panel this window's own prefix ("fm-2-insp-mode"), so two panels never
   * share an id: with two open, "Work it out" clicked the other window's checksum button. The
   * panel finds its parts by data-sid, the id they had.
   */
  scopeIds(content) {
    const prefix = this.fm.prefix || 'fm-';
    const map = new Map();
    content.querySelectorAll('[id]').forEach((el) => {
      const sid = el.getAttribute('id');
      const id = `${prefix}${sid.replace(/^fm-/, '')}`;
      el.setAttribute('data-sid', sid);
      el.setAttribute('id', id);
      map.set(sid, id);
    });
    content.querySelectorAll('label[for]').forEach((l) => {
      const to = map.get(l.getAttribute('for'));
      if (to) l.setAttribute('for', to);
    });
  }

  /**
   * Shows the folder in view itself (not an item in it): its details and permissions.
   * @param {{ path: string, name: string, is_dir: boolean, mode?: string }} item
   */
  showFolder(item) {
    this.target = item;
  }

  /** The folder set by showFolder while nothing is selected and it is still in view, else null. */
  folderTarget(count) {
    const it = this.target;
    if (!it || count > 0 || it.path !== this.fm.currentPath) {
      this.target = null;
      return null;
    }
    return it;
  }

  toggle(show = null) {
    this.isVisible = show !== null ? show : !this.isVisible;
    if (this.container) {
      this.container.style.display = this.isVisible ? 'flex' : 'none';
    }
    return this.isVisible ? this.update() : Promise.resolve();
  }

  /** A folder's size and how many files and folders it holds, into the panel. */
  async countFolder(content, path, wake = false) {
    const part = (sid) => content.querySelector(`[data-sid="${sid}"]`) || content.querySelector(`#${sid}`);
    const btn = /** @type {HTMLButtonElement | null} */ (part('fm-btn-calc-folder-sz'));
    const out = /** @type {HTMLElement | null} */ (part('fm-insp-folder-sz-res'));
    if (!out) return null;
    if (btn) {
      btn.disabled = true;
      btn.textContent = t('fm.counting', 'Counting…');
    }
    let res = null;
    try {
      res = await api.post('/api/fs/folder-size', { path, force_wake: wake });
    } catch (err) {
      out.textContent = err.message || String(err);
    }
    if (res && res.is_standby) {
      const again = document.createElement('button');
      again.type = 'button';
      again.className = 'btn-pill-toggle is-small';
      again.textContent = t('fm.count_anyway', 'Count anyway (wakes the disk)');
      again.addEventListener('click', () => this.countFolder(content, path, true));
      out.replaceChildren(
        document.createTextNode(t('fm.size_asleep', "Its disk is asleep, so it wasn't counted.")),
        ' ',
        again
      );
    } else if (res) {
      const text = t(
        'fm.folder_counts',
        '{size} · {files, plural, one {# file} other {# files}} · {dirs, plural, one {# folder} other {# folders}}',
        {
          size: formatBytes(res.size),
          files: res.files_count,
          dirs: res.dirs_count,
        }
      );
      out.textContent = res.at_least ? t('fm.at_least', 'At least {what}', { what: text }) : text;
    }
    out.style.display = 'block';
    if (btn) {
      btn.disabled = false;
      btn.textContent = t('fm.count_again', 'Count again');
    }
    return res;
  }

  async update() {
    if (!this.container || !this.isVisible) return;
    const content = this.container.querySelector('.fm-inspector-content');
    if (!content) return;

    const count = this.fm.selectedPaths.size;
    const token = (auth && typeof auth.getToken === 'function' ? auth.getToken() : null) || '';
    // the folder in view itself, from "Properties of this folder" → "Change permissions": shown
    // while nothing is selected and the folder stays the same
    const folder = this.folderTarget(count);

    if (count === 0 && !folder) {
      // Current folder info
      const folderName = this.fm.currentPath.split('/').filter(Boolean).pop() || 'Root';
      content.innerHTML = `
        <div class="fmh-center">
          <div class="fmh-fs40">📁</div>
          <div class="fmh-fs13-bold">${escapeHtml(folderName)}</div>
          <div class="fmh-xs-muted">${escapeHtml(this.fm.currentPath)}</div>
        </div>
        <div class="fm-inspector-section">
          <div class="fm-inspector-row"><span>${escapeHtml(t('fm.i_items', 'Items:'))}</span> <strong>${this.fm.fileList.length}</strong></div>
          <div class="fm-inspector-row"><span>${escapeHtml(t('fm.i_type', 'Type:'))}</span> <strong>${escapeHtml(t('fm.i_folder', 'Folder'))}</strong></div>
        </div>
      `;
      return;
    }

    if (count > 1) {
      // Multi-selection summary
      let totalBytes = 0;
      let fileCount = 0;
      let dirCount = 0;
      this.fm.fileList.forEach((f) => {
        if (this.fm.selectedPaths.has(f.path)) {
          if (f.is_dir) dirCount++;
          else {
            fileCount++;
            totalBytes += f.size || 0;
          }
        }
      });

      content.innerHTML = `
        <div class="fmh-center">
          <div class="fmh-fs40">📦</div>
          <div style="font-weight: 700; font-size: 14px; color: var(--accent, var(--lt-t-33cdb8ff, #33cdb8));">${escapeHtml(t('fm.i_selected', '{n, plural, one {# item selected} other {# items selected}}', { n: count }))}</div>
          <div class="fmh-xs-muted">${formatBytes(totalBytes)} total</div>
        </div>
        <div class="fm-inspector-section">
          <div class="fm-inspector-row"><span>${escapeHtml(t('fm.i_files', 'Files:'))}</span> <strong>${fileCount}</strong></div>
          <div class="fm-inspector-row"><span>${escapeHtml(t('fm.i_folders', 'Folders:'))}</span> <strong>${dirCount}</strong></div>
        </div>
      `;
      return;
    }

    // Exactly 1 item selected
    const selPath = Array.from(this.fm.selectedPaths)[0];
    const item = folder || this.fm.fileList.find((f) => f.path === selPath);
    if (!item) return;

    const kind = thumbKind(item.name);
    const isImage = kind === 'image' || kind === 'vector' || kind === 'video';
    const isVideo = kind === 'video';
    const thumbUrl =
      kind === 'vector'
        ? signedUrl(`/api/fs/download?path=${encodeURIComponent(item.path)}`)
        : previewUrl(item.path, 480);
    const isGuarded = isGuardedSystemDir(item.path);

    let previewHtml;
    if (item.is_dir) {
      previewHtml = '<div class="fmh-fs48">📁</div>';
    } else if (isImage) {
      const fallback = isVideo ? '🎬' : '🖼️';
      previewHtml = `<img src="${thumbUrl}" style="max-width: 100%; max-height: 140px; border-radius: 6px; object-fit: contain; box-shadow: 0 4px 12px rgba(0,0,0,0.5); margin-bottom: 8px;" alt="${escapeHtml(item.name)}" data-img-fallback="hide-show-next:block" /><div class="fmh-fs48" style="display: none;">${fallback}</div>`;
    } else {
      previewHtml = '<div class="fmh-fs48">📄</div>';
    }

    const dateModified = formatDateTime(item.mtime);

    const tabsHeaderHtml = `
      <div class="fm-inspector-tabs fmh-row-box">
        <button type="button" class="btn-pill-toggle ${this.activeTab === 'details' ? 'active' : ''} fmh-grow" id="fm-insp-tab-details">ℹ️ ${escapeHtml(t('fm.i_info', 'Info'))}</button>
        <button type="button" class="btn-pill-toggle ${this.activeTab === 'permissions' ? 'active' : ''} fmh-grow" id="fm-insp-tab-perms">🔒 ${escapeHtml(t('fm.i_perms', 'Permissions'))}</button>
      </div>
    `;

    if (this.activeTab === 'permissions') {
      // the names of the nine tick boxes: who, and what they may do (a screen reader had only "R W X")
      const who = {
        owner: t('fm.i_owner', 'Owner'),
        group: t('fm.i_group', 'Group'),
        others: t('fm.i_others', 'Everyone else'),
      };
      const mayRead = t('fm.i_may_read', 'may read');
      const mayWrite = t('fm.i_may_write', 'may change');
      const mayRun = t('fm.i_may_run', 'may run it, or open the folder');
      content.innerHTML = `
        ${tabsHeaderHtml}
        <div class="fm-inspector-perms-pane fmh-xs">
          <div class="fmh-row-bold-strong">
            <span>${escapeHtml(t('fm.i_posix', 'Who may read and change it'))}</span>
            <span id="fm-insp-perm-badge" style="font-family: monospace; font-size: var(--kb-fs-xs); padding: 2px 6px; border-radius: 4px; background: rgba(79,216,196,0.15); color: var(--kb-text-accent);">--</span>
          </div>

          ${
            isGuarded
              ? `
            <div class="fm-perm-guarded-banner" style="padding: 8px 10px; border-radius: 6px; background: rgba(239, 68, 68, 0.12); border: 1px solid rgba(239, 68, 68, 0.3); color: var(--lt-t-fca5a5ff, #fca5a5); font-size: var(--kb-fs-xs); margin-bottom: 10px;">
              ⚠️ ${escapeHtml(t('fm.i_protected', 'A system folder: its permissions can’t be changed here.'))}
            </div>
          `
              : ''
          }

          <div class="fmh-x-3">
            <label class="fmh-xs-muted-2" for="fm-insp-octal-input">${escapeHtml(t('fm.i_octal', 'Mode as a number (e.g. 0755, 0644)'))}</label>
            <div class="fmh-row">
              <input class="fmh-xs-strong-mono-box-grow" type="text" id="fm-insp-octal-input" maxlength="4" placeholder="0755" value="${escapeHtml(item.mode || '0755')}" ${isGuarded ? 'disabled' : ''} />
              <span class="fmh-xs-muted-mono-box" id="fm-insp-human-mode">-rwxr-xr-x</span>
            </div>
          </div>

          <div class="fm-perms-grid fmh-grid-xs-center">
            <div></div>
            <div class="fmh-bold-muted" title="${escapeHtml(mayRead)}">R</div>
            <div class="fmh-bold-muted" title="${escapeHtml(mayWrite)}">W</div>
            <div class="fmh-bold-muted" title="${escapeHtml(mayRun)}">X</div>

            <div class="fmh-semi-soft">${escapeHtml(t('fm.i_owner', 'Owner'))}</div>
            <input type="checkbox" id="fm-perm-ur" data-perm="256" aria-label="${escapeHtml(`${who.owner}: ${mayRead}`)}" ${isGuarded ? 'disabled' : ''} />
            <input type="checkbox" id="fm-perm-uw" data-perm="128" aria-label="${escapeHtml(`${who.owner}: ${mayWrite}`)}" ${isGuarded ? 'disabled' : ''} />
            <input type="checkbox" id="fm-perm-ux" data-perm="64" aria-label="${escapeHtml(`${who.owner}: ${mayRun}`)}" ${isGuarded ? 'disabled' : ''} />

            <div class="fmh-semi-soft">${escapeHtml(t('fm.i_group', 'Group'))}</div>
            <input type="checkbox" id="fm-perm-gr" data-perm="32" aria-label="${escapeHtml(`${who.group}: ${mayRead}`)}" ${isGuarded ? 'disabled' : ''} />
            <input type="checkbox" id="fm-perm-gw" data-perm="16" aria-label="${escapeHtml(`${who.group}: ${mayWrite}`)}" ${isGuarded ? 'disabled' : ''} />
            <input type="checkbox" id="fm-perm-gx" data-perm="8" aria-label="${escapeHtml(`${who.group}: ${mayRun}`)}" ${isGuarded ? 'disabled' : ''} />

            <div class="fmh-semi-soft">${escapeHtml(t('fm.i_others', 'Everyone else'))}</div>
            <input type="checkbox" id="fm-perm-or" data-perm="4" aria-label="${escapeHtml(`${who.others}: ${mayRead}`)}" ${isGuarded ? 'disabled' : ''} />
            <input type="checkbox" id="fm-perm-ow" data-perm="2" aria-label="${escapeHtml(`${who.others}: ${mayWrite}`)}" ${isGuarded ? 'disabled' : ''} />
            <input type="checkbox" id="fm-perm-ox" data-perm="1" aria-label="${escapeHtml(`${who.others}: ${mayRun}`)}" ${isGuarded ? 'disabled' : ''} />
          </div>

          <div class="fmh-grid">
            <div>
              <label class="fmh-xs-muted-2" for="fm-insp-owner-input">${escapeHtml(t('fm.i_owner_user', 'Owner (a person)'))}</label>
              <input class="fmh-xs-strong-box" type="text" id="fm-insp-owner-input" placeholder="e.g. root" value="root" ${isGuarded ? 'disabled' : ''} />
            </div>
            <div>
              <label class="fmh-xs-muted-2" for="fm-insp-group-input">${escapeHtml(t('fm.i_group', 'Group'))}</label>
              <input class="fmh-xs-strong-box" type="text" id="fm-insp-group-input" placeholder="e.g. users" value="users" ${isGuarded ? 'disabled' : ''} />
            </div>
          </div>

          ${
            item.is_dir
              ? `
            <div class="fmh-x-4">
              <label class="fmh-row-xs-soft">
                <input type="checkbox" id="fm-insp-recursive-chk" ${isGuarded ? 'disabled' : ''} />
                <span>${escapeHtml(t('fm.i_recursive', 'Also to everything inside it'))}</span>
              </label>
            </div>
          `
              : ''
          }

          <button type="button" id="fm-insp-apply-perms-btn" class="btn-pill-toggle active" ${isGuarded ? `disabled title="${escapeHtml(t('fm.why_guarded', 'System folder: its permissions are protected'))}" data-i18n-title="fm.why_guarded"` : ''} style="width: 100%; font-size: var(--kb-fs-xs); font-weight: 700; padding: 6px 12px; background: #0a7a70; color: #fff;">
            ${escapeHtml(t('ui.apply_permissions', 'Apply permissions'))}
          </button>

          ${
            item.is_dir && !isGuarded
              ? `
            <div class="fmh-x-4" id="fm-insp-give-box">
              <span class="fmh-xs-muted-2">${escapeHtml(
                t(
                  'fm.i_give_hint',
                  "Files and folders in here that still belong to the system get this folder's owner, so its people can change them over the network share too. Nothing that belongs to someone else is changed."
                )
              )}</span>
              <button type="button" id="fm-insp-give-btn" class="btn-pill-toggle">${escapeHtml(t('fm.i_give', "Give to this folder's people"))}</button>
            </div>
          `
              : ''
          }
        </div>
      `;
      this.scopeIds(content);

      // Tab switcher
      const tabDetails = content.querySelector('[data-sid="fm-insp-tab-details"]');
      if (tabDetails) {
        tabDetails.addEventListener('click', () => {
          this.activeTab = 'details';
          this.update();
        });
      }

      // Checkbox <-> Octal synchronization helper
      const octInput = content.querySelector('[data-sid="fm-insp-octal-input"]');
      const humanLabel = content.querySelector('[data-sid="fm-insp-human-mode"]');
      const badgeLabel = content.querySelector('[data-sid="fm-insp-perm-badge"]');
      const chkUR = content.querySelector('[data-sid="fm-perm-ur"]');
      const chkUW = content.querySelector('[data-sid="fm-perm-uw"]');
      const chkUX = content.querySelector('[data-sid="fm-perm-ux"]');
      const chkGR = content.querySelector('[data-sid="fm-perm-gr"]');
      const chkGW = content.querySelector('[data-sid="fm-perm-gw"]');
      const chkGX = content.querySelector('[data-sid="fm-perm-gx"]');
      const chkOR = content.querySelector('[data-sid="fm-perm-or"]');
      const chkOW = content.querySelector('[data-sid="fm-perm-ow"]');
      const chkOX = content.querySelector('[data-sid="fm-perm-ox"]');

      const syncChecksFromOctal = (octalStr) => {
        const val = parseInt(octalStr || '0755', 8) || 0;
        if (chkUR) chkUR.checked = Boolean(val & 0o400);
        if (chkUW) chkUW.checked = Boolean(val & 0o200);
        if (chkUX) chkUX.checked = Boolean(val & 0o100);
        if (chkGR) chkGR.checked = Boolean(val & 0o040);
        if (chkGW) chkGW.checked = Boolean(val & 0o020);
        if (chkGX) chkGX.checked = Boolean(val & 0o010);
        if (chkOR) chkOR.checked = Boolean(val & 0o004);
        if (chkOW) chkOW.checked = Boolean(val & 0o002);
        if (chkOX) chkOX.checked = Boolean(val & 0o001);

        const rwx = (d) => (d & 4 ? 'r' : '-') + (d & 2 ? 'w' : '-') + (d & 1 ? 'x' : '-');
        const u = (chkUR?.checked ? 4 : 0) + (chkUW?.checked ? 2 : 0) + (chkUX?.checked ? 1 : 0);
        const g = (chkGR?.checked ? 4 : 0) + (chkGW?.checked ? 2 : 0) + (chkGX?.checked ? 1 : 0);
        const o = (chkOR?.checked ? 4 : 0) + (chkOW?.checked ? 2 : 0) + (chkOX?.checked ? 1 : 0);
        const human = (item.is_dir ? 'd' : '-') + rwx(u) + rwx(g) + rwx(o);
        if (humanLabel) humanLabel.textContent = human;
        if (badgeLabel) badgeLabel.textContent = `0${u}${g}${o}`;
      };

      const syncOctalFromChecks = () => {
        const u = (chkUR?.checked ? 4 : 0) + (chkUW?.checked ? 2 : 0) + (chkUX?.checked ? 1 : 0);
        const g = (chkGR?.checked ? 4 : 0) + (chkGW?.checked ? 2 : 0) + (chkGX?.checked ? 1 : 0);
        const o = (chkOR?.checked ? 4 : 0) + (chkOW?.checked ? 2 : 0) + (chkOX?.checked ? 1 : 0);
        const octStr = `0${u}${g}${o}`;
        if (octInput) octInput.value = octStr;
        if (badgeLabel) badgeLabel.textContent = octStr;
        const rwx = (d) => (d & 4 ? 'r' : '-') + (d & 2 ? 'w' : '-') + (d & 1 ? 'x' : '-');
        if (humanLabel) humanLabel.textContent = (item.is_dir ? 'd' : '-') + rwx(u) + rwx(g) + rwx(o);
      };

      [chkUR, chkUW, chkUX, chkGR, chkGW, chkGX, chkOR, chkOW, chkOX].forEach((chk) => {
        if (chk) chk.addEventListener('change', syncOctalFromChecks);
      });

      if (octInput) {
        octInput.addEventListener('input', () => syncChecksFromOctal(octInput.value));
      }

      // Load initial permissions from backend
      try {
        const pRes = await fetch(`/api/fs/permissions?path=${encodeURIComponent(item.path)}`, {
          headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...pageHeaders() },
        });
        if (pRes.ok) {
          const pData = await pRes.json();
          if (octInput) octInput.value = pData.mode_octal || '0755';
          const ownerIn = content.querySelector('[data-sid="fm-insp-owner-input"]');
          const groupIn = content.querySelector('[data-sid="fm-insp-group-input"]');
          if (ownerIn) ownerIn.value = pData.owner || 'root';
          if (groupIn) groupIn.value = pData.group || 'users';
          syncChecksFromOctal(pData.mode_octal || '0755');
        } else {
          syncChecksFromOctal(item.mode || '0755');
        }
      } catch (_) {
        syncChecksFromOctal(item.mode || '0755');
      }

      // Apply changes handler
      const applyBtn = content.querySelector('[data-sid="fm-insp-apply-perms-btn"]');
      if (applyBtn) {
        applyBtn.addEventListener('click', async () => {
          if (isGuarded) {
            showToast(
              t('toast.modifying_permissions_on_system_roots_is', 'Modifying permissions on system roots is forbidden'),
              'error'
            );
            return;
          }
          applyBtn.disabled = true;
          applyBtn.textContent = t('ui.applying', 'Applying…');
          const modeVal = octInput ? octInput.value.trim() : '0755';
          const ownerVal = content.querySelector('[data-sid="fm-insp-owner-input"]')?.value.trim() || null;
          const groupVal = content.querySelector('[data-sid="fm-insp-group-input"]')?.value.trim() || null;
          const isRecursive = Boolean(content.querySelector('[data-sid="fm-insp-recursive-chk"]')?.checked);

          try {
            await api.put('/api/fs/permissions', {
              path: item.path,
              mode_octal: modeVal,
              owner: ownerVal,
              group: groupVal,
              recursive: isRecursive,
            });
            item.mode = modeVal;
            showToast(t('toast.permissions_updated_successfully', 'Permissions updated successfully!'), 'success');
            applyBtn.textContent = t('ui.applied', 'Applied ✓');
            setTimeout(() => {
              applyBtn.disabled = false;
              applyBtn.textContent = t('ui.apply_permissions', 'Apply permissions');
            }, 1400);
          } catch (err) {
            showToast(
              t('toast.failed_updating_permissions', 'Failed updating permissions: {error}', { error: err.message }),
              'error'
            );
            applyBtn.disabled = false;
            applyBtn.textContent = t('ui.apply_permissions', 'Apply permissions');
          }
        });
      }

      // What is still the system's in this folder goes to the folder's people (files an earlier
      // version made here, or a tool running as root). The server leaves everyone else's alone.
      const giveBtn = /** @type {HTMLButtonElement | null} */ (content.querySelector('[data-sid="fm-insp-give-btn"]'));
      if (giveBtn) {
        giveBtn.addEventListener('click', async () => {
          giveBtn.disabled = true;
          try {
            const said = await api.post('/api/fs/permissions/like-folder', { path: item.path });
            showToast(
              t(
                'toast.given_back',
                "{count, plural, =0 {Nothing in here still belonged to the system.} one {# item now belongs to this folder's people.} other {# items now belong to this folder's people.}}",
                { count: Number(said?.given) || 0 }
              ),
              'success'
            );
          } catch (err) {
            showToast(
              t('toast.failed_updating_permissions', 'Failed updating permissions: {error}', { error: err.message }),
              'error'
            );
          }
          giveBtn.disabled = false;
        });
      }
      return;
    }

    // Default Details / Info tab
    content.innerHTML = `
      ${tabsHeaderHtml}
      <div class="fmh-center-2">
        ${previewHtml}
        <div class="fmh-fs13-bold">${escapeHtml(item.name)}</div>
        <div class="fmh-xs-muted">${item.is_dir ? escapeHtml(t('fm.i_folder', 'Folder')) : formatBytes(item.size)}</div>
      </div>

      <div class="fm-inspector-section">
        <div class="fm-inspector-row"><span>${escapeHtml(t('fm.i_modified', 'Changed:'))}</span> <span>${dateModified}</span></div>
        ${isVideo ? '<div id="fm-insp-media" class="fm-inspector-media" aria-live="polite"></div>' : ''}
        ${typeof this.fm.openProperties === 'function' ? `<button type="button" id="fm-insp-props-btn" class="btn-pill-toggle is-block is-small fmh-x-5">${escapeHtml(t('fmprop.open', 'Properties'))}</button>` : ''}
        <button type="button" id="fm-insp-go-perms-btn" class="btn-pill-toggle is-block is-small fmh-x-5">🔒 ${escapeHtml(t('fm.i_edit_perms', 'Change permissions'))}</button>
      </div>

      ${
        !item.is_dir
          ? `
        <div class="fm-inspector-section fmh-x-6">
          <div class="fmh-xs-semi-muted">${escapeHtml(t('fm.i_checksum', 'Checksum (SHA-256)'))}</div>
          <button type="button" id="fm-btn-calc-sha" class="btn-pill-toggle is-block">${escapeHtml(t('fm.i_compute', 'Work it out'))}</button>
          <div class="fmh-xs-mono" id="fm-insp-sha-result" style="display: none;"></div>
        </div>
      `
          : `
        <div class="fm-inspector-section fmh-x-6">
          <div class="fmh-xs-semi-muted">${escapeHtml(t('fm.folder_size', 'Folder size'))}</div>
          <button type="button" id="fm-btn-calc-folder-sz" class="btn-pill-toggle is-block">${escapeHtml(t('fm.count', 'Count'))}</button>
          <div class="fmh-xs-2" id="fm-insp-folder-sz-res" style="display: none;"></div>
        </div>
      `
      }

      <div class="fm-inspector-actions fmh-col">
        ${!item.is_dir ? `<button type="button" id="fm-insp-preview-btn" class="btn-pill-toggle is-block">${escapeHtml(t('fm.i_preview', 'Quick look (Space)'))}</button>` : ''}
        ${!item.is_dir ? `<button type="button" id="fm-insp-download-btn" class="btn-pill-toggle is-block">${escapeHtml(t('preview.download', 'Download'))}</button>` : ''}
      </div>
    `;
    this.scopeIds(content);

    // Tab switcher listeners
    const tabPerms = content.querySelector('[data-sid="fm-insp-tab-perms"]');
    if (tabPerms) {
      tabPerms.addEventListener('click', () => {
        this.activeTab = 'permissions';
        this.update();
      });
    }
    const goPermsBtn = content.querySelector('[data-sid="fm-insp-go-perms-btn"]');
    if (goPermsBtn) {
      goPermsBtn.addEventListener('click', () => {
        this.activeTab = 'permissions';
        this.update();
      });
    }

    // Video details: duration, resolution, codecs, and whether this browser plays it as is
    const mediaEl = content.querySelector('[data-sid="fm-insp-media"]');
    if (mediaEl) {
      api
        .get(mediaInfoUrl(item.path))
        .then((info) => {
          if (!mediaEl.isConnected) return;
          mediaEl.replaceChildren(
            ...describeMedia(info, canPlayHere(info, item.name)).map(([label, value]) => {
              const row = document.createElement('div');
              row.className = 'fm-inspector-row';
              row.append(
                Object.assign(document.createElement('span'), { textContent: `${label}:` }),
                ' ',
                Object.assign(document.createElement('span'), { textContent: value })
              );
              return row;
            })
          );
        })
        .catch((err) => console.warn('Video details unavailable:', err));
    }

    // size, who can open it and the Linux permissions in words: the Properties dialog (FM phase 2)
    content
      .querySelector('[data-sid="fm-insp-props-btn"]')
      ?.addEventListener('click', () => this.fm.openProperties?.(item));

    // Checksum calculator button
    const shaBtn = content.querySelector('[data-sid="fm-btn-calc-sha"]');
    if (shaBtn) {
      shaBtn.addEventListener('click', async () => {
        shaBtn.textContent = t('ui.calculating', 'Calculating…');
        shaBtn.disabled = true;
        try {
          const cRes = await fetch('/api/fs/checksum', {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              ...(token ? { Authorization: `Bearer ${token}` } : {}),
              ...pageHeaders(),
            },
            body: JSON.stringify({ path: item.path, algorithm: 'sha256' }),
          });
          if (cRes.ok) {
            const cData = await cRes.json();
            const resEl = content.querySelector('[data-sid="fm-insp-sha-result"]');
            if (resEl) {
              resEl.textContent = cData.checksum;
              resEl.style.display = 'block';
            }
            shaBtn.textContent = t('ui.computed', 'Computed ✓');
          } else {
            shaBtn.textContent = t('ui.error', 'Error');
          }
        } catch (_) {
          shaBtn.textContent = t('jobs.status_error', 'Failed');
        }
      });
    }

    // Folder size: counted by Get info at once, or by this button; a sleeping disk is only
    // woken when the person says so (the server asks to confirm)
    const fldrSzBtn = content.querySelector('[data-sid="fm-btn-calc-folder-sz"]');
    if (fldrSzBtn) fldrSzBtn.addEventListener('click', () => this.countFolder(content, item.path));

    // QuickLook & download
    const prevBtn = content.querySelector('[data-sid="fm-insp-preview-btn"]');
    if (prevBtn) {
      prevBtn.addEventListener('click', () => openFilePreviewModal(item.path, item.name));
    }
    const dlBtn = content.querySelector('[data-sid="fm-insp-download-btn"]');
    if (dlBtn) {
      dlBtn.addEventListener('click', () => {
        const url = signedUrl(`/api/fs/download?path=${encodeURIComponent(item.path)}`, SHORT_URL_SECS);
        window.open(url, '_blank');
      });
    }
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
/**
 * The menu inside a disc image: open, download and copy out; nothing that changes it (ADR 0022).
 */
function imageMenu(it, group, line, fileItem, hasSelection, mod) {
  const isDir = Boolean(fileItem && fileItem.is_dir);
  const real = fileItem && fileItem.name !== '..';
  return [
    group([
      real && !isDir && it('preview', '👁️', t('fmiso.open_file', 'Open in a new tab'), t('fm.kbd_space', 'Space')),
      fileItem && isDir && it('open', '📂', t('fm.ctx_open', 'Open'), t('fm.kbd_enter', 'Enter')),
      real && !isDir && it('image-download', '⬇️', t('fmiso.download', 'Download')),
    ]),
    line,
    group([hasSelection && it('copy', '📋', t('fmiso.copy', 'Copy (paste in a folder to copy out)'), `${mod}+C`)]),
  ].join('');
}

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

  show(e, fileItem = null) {
    e.preventDefault();
    e.stopPropagation();
    if (FmContextMenu.current && FmContextMenu.current !== this) FmContextMenu.current.hide();
    FmContextMenu.current = this; // this window owns the one menu now
    if (!this.menuEl || !this.menuEl.isConnected) this.init();
    this.targetItem = fileItem;
    // where the person may only read, the menu offers nothing that changes the folder
    const mayWrite = this.fm.canWrite !== false;
    const links = canMakeLinks(); // kids and guests make no links for outsiders

    const hasSelection = this.fm.selectedPaths.size > 0;
    const isSingle = this.fm.selectedPaths.size === 1;
    const isDir = fileItem && fileItem.is_dir;
    const isZip = fileItem && fileItem.name && fileItem.name.match(/\.(zip|tar|tar\.gz|tgz)$/i);
    // the rows about one item need the item that was clicked: a right-click on empty space with
    // one item selected read its name from nothing, threw, and no menu opened
    const one = isSingle && Boolean(fileItem);
    const inBin = Boolean(this.fm._inBin);
    // FM phase 2: Properties in place of "Get info", tabs, and renaming several at once
    const canProps = typeof this.fm.openProperties === 'function';
    const props = canProps ? t('fmprop.open', 'Properties') : t('fm.ctx_info', 'Get info');
    const canTab = typeof this.fm.openInNewTab === 'function';
    const canMany = typeof this.fm.renameMany === 'function';
    const many = this.fm.selectedPaths.size > 1 && !inBin;

    const mod = modKey();
    const it = ctxItem;
    const group = (rows) => `<div class="fm-ctx-group" role="group">${rows.filter(Boolean).join('')}</div>`;
    const line = '<div class="fm-ctx-divider" role="separator"></div>';
    const fav = (here) => {
      const on = isFavorite(here ? this.fm.currentPath : fileItem.path);
      const label = here
        ? on
          ? t('fm.fav_remove_here', 'Remove this folder from Favorites')
          : t('fm.fav_add_here', 'Add this folder to Favorites')
        : on
          ? t('fm.fav_remove', 'Remove from favorites')
          : t('fm.fav_add', 'Add to favorites');
      return it(here ? 'fav-toggle-here' : 'fav-toggle', on ? '☆' : '⭐', label);
    };
    // every label in the person's language, keys as their keyboard has them (NUX-7)
    let itemsHtml = [
      group([
        fileItem && !isDir && it('preview', '👁️', t('fm.ctx_preview', 'Quick look'), t('fm.kbd_space', 'Space')),
        fileItem && isDir && it('open', '📂', t('fm.ctx_open', 'Open'), t('fm.kbd_enter', 'Enter')),
        one &&
          !isDir &&
          !inBin &&
          isImageName(fileItem.name) &&
          it('open-image', '💿', t('fmiso.open_folder', 'Open as folder')),
        fileItem && fileItem.trash_id && it('restore', '↩️', t('fm.restore', 'Restore')),
        it('new-window', '🪟', t('fm.ctx_new_window', 'Open in a new window')),
        canTab && (!fileItem || isDir) && it('new-tab', '🗂', t('fmtab.ctx_new_tab', 'Open in a new tab')),
        fileItem?._found && it('show-in-folder', '📂', t('fmsrch.show_in_folder', 'Show in its folder')),
        one && it('info', 'ℹ️', props, t('fmprop.kbd', 'Alt+Enter')),
        !fileItem && canProps && it('info-here', 'ℹ️', t('fmprop.ctx_here', 'Properties of this folder')),
      ]),
      line,
      group([
        hasSelection && mayWrite && it('cut', '✂️', t('fm.ctx_cut', 'Cut'), `${mod}+X`),
        hasSelection && it('copy', '📋', t('fm.ctx_copy', 'Copy'), `${mod}+C`),
        mayWrite && it('paste', '📥', t('fm.ctx_paste', 'Paste'), `${mod}+V`),
        hasSelection && mayWrite && it('duplicate', '📄', t('fm.ctx_duplicate', 'Duplicate'), `${mod}+D`),
        one && mayWrite && it('rename', '✏️', t('fm.ctx_rename', 'Rename'), 'F2'),
        many && mayWrite && canMany && it('rename-many', '✏️', t('fmren.ctx', 'Rename several…'), 'F2'),
      ]),
      line,
      group([
        hasSelection && mayWrite && it('archive-create', '🗜️', t('fm.ctx_zip', 'Compress to a .zip file')),
        isZip && mayWrite && it('archive-extract', '📦', t('fm.ctx_unzip', 'Extract here')),
        one &&
          (isDir || /\.zip$/i.test(fileItem.name)) &&
          it('photo-import', '🏠', t('fm.ctx_photo_import', 'Bring photos home…')),
        one && isDir && it('icloud-photos', '☁️', t('fm.ctx_icloud_photos', 'Download from iCloud photos…')),
        one && links && it('share', '🔗', t('fm.ctx_share', 'Share a link…')),
        one && links && isDir && !inBin && mayWrite && it('ask-files', '📥', t('fmshr.ask_ctx', 'Ask for files…')),
        one && !inBin && fileItem.name !== '..' && it('label', '🏷️', t('fm.ctx_label', 'Label…')),
        one && !isDir && this.fm.inspector && it('checksum', '🛡️', t('fm.ctx_checksum', 'Show its SHA-256 checksum')),
        one && it('ask-kib', '✨', t('fm.ask_kib', 'Ask Kib about this')),
        one && isDir && fav(false),
        !fileItem && fav(true),
        !fileItem && mayWrite && !isCompact() && it('upload-folder', '📂', t('fmup.upload_folder', 'Upload a folder…')),
      ]),
      !fileItem ? `${line}${sortMenuHtml(this.fm.currentSortBy, this.fm.currentSortDir)}` : '',
      line,
      group([
        // one delete: to the Recycle Bin, or, for what is already in it, for good (SET-05)
        hasSelection &&
          mayWrite &&
          it(
            'trash',
            '🗑️',
            inBin ? t('fm.delete_for_good', 'Delete for good') : t('fm.ctx_to_bin', 'Move to the Recycle Bin'),
            t('fm.kbd_delete', 'Delete'),
            'text-danger'
          ),
      ]),
    ].join('');
    if (isImagePath(this.fm.currentPath)) itemsHtml = imageMenu(it, group, line, fileItem, hasSelection, mod);
    if (inBin && fileItem) {
      // a deleted item: put it back, look at it, or delete it for good. The menu had 16 entries
      // here, most of which do not apply to it, and its delete said "Move to the Recycle Bin".
      itemsHtml = [
        group([it('restore', '↩️', t('fm.restore', 'Restore')), one && it('info', 'ℹ️', props)]),
        line,
        group([
          it('trash', '🗑️', t('fm.delete_for_good', 'Delete for good'), t('fm.kbd_delete', 'Delete'), 'text-danger'),
        ]),
      ].join('');
    }
    this._returnFocus = /** @type {HTMLElement | null} */ (document.activeElement);

    this.menuEl.innerHTML = itemsHtml;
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
        this.hide();
        this.handleAction(item.dataset.act);
      });
    });
    if (one && !inBin) this.offerVersions(fileItem); // a file's or a folder's (D6)
    if (!inBin && (one ? isDir : !fileItem)) offerTextIndex(this, one ? fileItem.path : this.fm.currentPath); // ADR 0020
  }

  /** "Earlier versions…" joins the open menu once the server says the file or folder has some
   *  that this person may use (a folder's only where they may restore it). */
  async offerVersions(item) {
    if (!(await hasVersions(item.path, item.mtime))) return;
    const menu = this.menuEl;
    if (FmContextMenu.current !== this || this.targetItem !== item || !menu || menu.style.display === 'none') return;
    if (menu.querySelector('[data-act="versions"]')) return;
    const box = document.createElement('div');
    box.innerHTML = ctxItem('versions', '🕘', t('fm.versions_menu', 'Earlier versions…'));
    const row = /** @type {HTMLElement} */ (box.firstElementChild);
    const before = menu.querySelector('[data-act="ask-kib"]');
    if (before) before.before(row);
    else menu.append(row);
    row.addEventListener('click', (ev) => {
      ev.stopPropagation();
      this.hide();
      this.handleAction('versions');
    });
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
        if (item) import('./icloud-photos.js').then((m) => m.openICloudPhotos(item.path));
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
        this.fm.openProperties?.(null);
        break;
      case 'info':
        // the Properties dialog (FM phase 2); without it, the info panel on this item
        if (item && typeof this.fm.openProperties === 'function') this.fm.openProperties(item);
        else if (item && this.fm.inspector) {
          const insp = this.fm.inspector;
          this.fm.btnInspectorToggle?.classList.add('active');
          Promise.resolve(insp.toggle(true)).then(() => {
            const content = insp.container?.querySelector('.fm-inspector-content');
            if (item.is_dir && content) insp.countFolder(content, item.path);
          });
        }
        break;
      case 'checksum':
        if (item) {
          if (this.fm.inspector) {
            this.fm.inspector.toggle(true);
            setTimeout(() => {
              const btn = /** @type {HTMLElement | null} */ (
                this.fm.inspector?.container?.querySelector('[data-sid="fm-btn-calc-sha"]')
              );
              if (btn) btn.click();
            }, 100);
          }
        }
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
