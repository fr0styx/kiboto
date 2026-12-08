import {
  fmHome,
  FmMarqueeController,
  FmSidebarTree,
  FmInspector,
  FmTransfersCockpit,
  FmContextMenu,
  extractDataTransferEntries,
  placePath,
} from './file-manager-helpers.js';
import { api } from '../api.js';
import { signedUrl, SHORT_URL_SECS } from '../signed-url.js';
import { escapeHtml, copyTextToClipboard } from '../utils.js';
import { html, raw } from '../html.js';
import { KibotoEventBus } from '../event-bus.js';
import { poolName } from './pool-names.js';
import { fileKind, kindWord, shownFolderName } from './file-kind.js';
import {
  showToast,
  showConfirmToast,
  showDangerConfirm,
  showPromptToast,
  showBottomSheet,
  showActionToast,
} from '../toast.js';
import { t } from '../i18n.js';
import { startingView, saveFilesView, visibleEntries, currentUser, canMakeLinks } from './fm-view-prefs.js';
import { setIconLabel } from '../ui/primitives.js';
import { binColumns, binBar, goesSoon, goesLabel } from './fm-bin-view.js';
import { partBar } from './fm-part-bar.js';
import { ownVersionsBar } from './fm-own-versions.js';
import { makeDraggable, bringToFront, loadSavedWindowBounds } from './dock.js';
import { openFilePreview as openFilePreviewModal } from '../file-preview-loader.js';
import { transferCenter, askLeavingEncryption } from './transfer-center.js';
import { uploadAll, planDrop, pickFolder } from './fm-upload.js';
import { favorites, isFavorite, toggleFavorite, closestPath } from './fm-favorites.js';
import { markLabel, labelsMayHaveMoved, labelsAfterListing, loadLabels } from './fm-labels.js';
import { thumbKind, thumbUrl } from './viewer-kit.js';
import { marksAfterListing, watchMark } from './fm-continue.js';
import { insertFmWindow, insertSplitSide, slotIds } from './fm-window-template.js';
import {
  afterOpen,
  bindTabButtons,
  forgetTabs,
  isTabKey,
  newTab,
  renderTabs,
  restoreTabs,
  saveTabsSoon,
  tabKey,
  tabsOf,
  toggleSplit,
} from './fm-tabs.js';
import { LIVE_MS, filtersOn, narrowing, noFilters, searchUrl, showFilterBar } from './fm-search-panel.js';
import { actionWord, loadRecent, placeNote } from './fm-recent.js';
import { PreviewPane, previewWanted } from './fm-preview-pane.js';
import { qrToggle, showLinkList } from './fm-share-sheet.js';
import { ExplorerPane, paneOf } from './fm-pane.js';
import { RecentWindows, concerns, freeSlot, parentsOf, slotOf } from './fm-windows.js';
import {
  deletePaths,
  planTransfer,
  movedUnderOwnName,
  clashesWithFolder,
  liveDrag,
  readDropPayload,
  setLiveDrag,
  splitSameFolder,
  zipUrl,
} from './fm-actions.js';
import { askConflicts } from './fm-conflict-dialog.js';
import { folderSize, forgetFolderSizes, wantFolderSizes } from './fm-folder-sizes.js';
import { cloudDeleteText } from './fm-cloud.js';
import { closeCrumbMenu, renderCrumbs } from './fm-breadcrumbs.js';
import { forgetUndo, lastUndo, rememberUndo, undoLast } from './fm-undo.js';

import { formatDateTime } from '../format.js';
import { isCompact } from '../device.js';
import { installToolbarMenus } from './fm-toolbar-menus.js';
import { columnKey, columnsFit, columnsSelectionChanged, renderColumns } from './fm-columns.js';
import {
  copyOutOfImage,
  imageBar,
  imageFailReason,
  imageListing,
  imageParent,
  isImagePath,
  openImageFile,
} from './fm-disc-image.js';
import { followFolder, installLiveToggle, trackWindow, untrackWindow } from './fm-live.js';
import { contentBar, installMatchControl, isGuest, matchParam, snippetCell } from './fm-content-search.js';
import {
  prefetchThumbs,
  formatBytes,
  fsUploadUrl,
  renameBody,
  shownName,
  allInBin,
  binConfirmText,
  gridMessage,
  organizeResultToasts,
  loadFailReason,
  firstOpenSize,
  placePopover,
  shareAnchorRect,
  openShareLinksSettings,
  showAwayButton,
} from './fm-helpers.js';

export {
  prefetchThumbs,
  formatBytes,
  fsUploadUrl,
  renameBody,
  shownName,
  allInBin,
  binConfirmText,
  organizeResultToasts,
  loadFailReason,
  firstOpenSize,
  placePopover,
  openShareLinksSettings,
  showAwayButton,
};
import '../styles/files-lazy.css'; // the explorer's own sheet loads with this code (PERF-9)
// Virtualized DOM constants
const ROW_HEIGHT = 42;
const COMPACT_ROW_HEIGHT = 28;
const CARD_ROW_HEIGHT = 64; // a row as a card on a phone
const BUFFER = 5;
const BOUNDS_KEY = 'kiboto_fm_bounds'; // the first window's place before every window kept its own
const PAGE = 1000;
const SEARCH_PAGE = 200;
const NAME_ORDER =
  typeof Intl !== 'undefined' ? new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' }) : null;

// Shared clipboard across all File Explorer instances
let _clipboard = { items: [], action: 'copy', sourceInstanceId: null };

// Map of all active File Explorer instances: instanceId -> FileManagerWindow
const _fmInstances = new Map();
let _activeFmInstance = null;
/** which window was used last: the dock and "open this folder" bring that one forward */
const _recent = new RecentWindows();
let _busBound = false;

export function getActiveFmInstance() {
  if (_activeFmInstance && _activeFmInstance.isOpen()) {
    return _activeFmInstance;
  }
  for (const inst of _fmInstances.values()) {
    if (inst.windowEl && inst.windowEl.classList.contains('active-window')) {
      return inst;
    }
  }
  if (window.DockManager && window.DockManager.activeId) {
    for (const inst of _fmInstances.values()) {
      if (inst.dockId === window.DockManager.activeId) return inst;
    }
  }
  return _fmInstances.get('file-manager-window') || _fmInstances.values().next().value || null;
}

/**
 * FileManagerWindow represents an independent, full-featured File Explorer instance.
 * Supports arbitrary folder paths, multi-selection, 2D virtualized rendering,
 * navigation history stacks, client/server search, and inter-window drag-and-drop.
 */

export class FileManagerWindow {
  /**
   * @param {string} id the window element's id
   * @param {string} dockId its dock id ("fm", "fm-2", …)
   * @param {string} [initialPath]
   * @param {boolean} [isPrimary] the first window; it behaves like every other one
   */
  constructor(id, dockId, initialPath, isPrimary = false) {
    this.id = id;
    this.dockId = dockId;
    this.isPrimary = isPrimary;
    const slot = slotOf(dockId);
    // ids inside the window carry its own prefix ("fm-", "fm-2-"): two windows never share one
    this.prefix = slot ? slotIds(slot).prefix : `${id}-`;
    this.pane = new ExplorerPane(initialPath || lastFolder());
    // view, sort and hidden files follow the person (SET-28 Files 4)
    const start = startingView();
    this.viewMode = start.view;
    this.showHidden = start.hidden;
    this.hiddenCount = 0;
    this._serverHidden = 0; // hidden items the server left out of the listing
    this.currentSortBy = start.sort;
    this.currentSortDir = start.sort_dir;
    if (start.seed && currentUser()) saveFilesView(start); // first sign-in: the browser's values, once
    this.isMaximized = false;
    this.preMaxBounds = null;

    // Search and lifecycle controllers
    this.abortController = null;
    this.searchAbortController = null;
    this.resizeObserver = null;
    /** @type {AbortController | null} ends every listener this window put on the page */
    this._life = null;
    this._renderQueued = false;
    /** @type {ResizeObserver | null} */
    this._crumbObserver = null;
    /** @type {(() => void) | null} fits the breadcrumbs to the bar's width again */
    this._fitBreadcrumbs = null;
    this._typed = '';
    this._typedAt = 0;

    // Scoped DOM references
    this.windowEl = null;
    this.viewport = null;
    this.spacer = null;
    this.list = null;
    this.pathInput = null;
    this.breadcrumbs = null;
    this.selectionBar = null;
    this.selectedCount = null;
    this.bulkDeleteBtn = null;
    this.bulkRestoreBtn = null;
    this.bulkMoveBtn = null;
    this.bulkZipBtn = null;
    this.clearSelBtn = null;
    this.selectAllCheckbox = null;
    this.titleFolderSpan = null;
    this.backBtn = null;
    this.fwdBtn = null;
    this.upBtn = null;
    this.refreshBtn = null;
    this.searchInput = null;
    /** @type {Promise<void> | null} the folder open() is listing */
    this._opening = null;
    this.newFolderBtn = null;
    this.uploadBtn = null;
    this.newWinBtn = null;
    this.organizeBtn = null;
    this.btnViewList = null;
    this.btnViewIcon = null;
    this.headerRow = null;
    this.colName = null;
    this.colSize = null;
    this.colType = null;
    this.colMtime = null;
    this.btnViewCompact = null;
    this.btnInspectorToggle = null;
    this.btnTransfersToggle = null;
    this.sidebarTree = null;
    this.inspector = null;
    this.marqueeController = null;
    this.contextMenu = null;
    this.transfersCockpit = null;
    this._springLoadTimer = null;
    this._springLoadTarget = null;

    // FM phase 2: tabs, split view, the search's filters and the preview pane
    /** @type {any} the window a second pane belongs to (null for a window) */
    this.host = null;
    /** @type {any} the second pane of split view, while it is open */
    this.splitSide = null;
    /** @type {any} */
    this.tabSet = null;
    /** @type {PreviewPane | null} */
    this.previewPane = null;
    /** @type {HTMLElement | null} */
    this.filterBar = null;
    /** @type {(() => void) | null} */
    this._onFilters = null;
    /** @type {ReturnType<typeof setTimeout> | undefined} */
    this._liveTimer = undefined;
  }

  // The pane's state, read and written through the window (fm-pane.js): tabs and split view give
  // each pane its own; code written against the window keeps working.
  /** @returns {string} */
  get currentPath() {
    return paneOf(this).currentPath;
  }

  /** @param {string} v */
  set currentPath(v) {
    paneOf(this).currentPath = v;
  }

  /** @returns {string[]} */
  get history() {
    return paneOf(this).history;
  }

  /** @param {string[]} v */
  set history(v) {
    paneOf(this).history = v;
  }

  /** @returns {number} */
  get historyIndex() {
    return paneOf(this).historyIndex;
  }

  /** @param {number} v */
  set historyIndex(v) {
    paneOf(this).historyIndex = v;
  }

  /** @returns {any[]} */
  get allEntries() {
    return paneOf(this).allEntries;
  }

  /** @param {any[]} v */
  set allEntries(v) {
    paneOf(this).allEntries = v;
  }

  /** @returns {any[]} */
  get fileList() {
    return paneOf(this).fileList;
  }

  /** @param {any[]} v */
  set fileList(v) {
    paneOf(this).fileList = v;
  }

  /** @returns {any[]} */
  get rawFileList() {
    return paneOf(this).rawFileList;
  }

  /** @param {any[]} v */
  set rawFileList(v) {
    paneOf(this).rawFileList = v;
  }

  /** @returns {Set<string>} */
  get selectedPaths() {
    return paneOf(this).selectedPaths;
  }

  /** @param {Set<string>} v */
  set selectedPaths(v) {
    paneOf(this).selectedPaths = v;
  }

  /** @returns {number} */
  get lastSelectedIndex() {
    return paneOf(this).lastSelectedIndex;
  }

  /** @param {number} v */
  set lastSelectedIndex(v) {
    paneOf(this).lastSelectedIndex = v;
  }

  /** @returns {number} */
  get selectionAnchorIndex() {
    return paneOf(this).selectionAnchorIndex;
  }

  /** @param {number} v */
  set selectionAnchorIndex(v) {
    paneOf(this).selectionAnchorIndex = v;
  }

  /** @returns {string} */
  get searchQuery() {
    return paneOf(this).searchQuery;
  }

  /** @param {string} v */
  set searchQuery(v) {
    paneOf(this).searchQuery = v;
  }

  /** @returns {boolean} */
  get isSearching() {
    return paneOf(this).isSearching;
  }

  /** @param {boolean} v */
  set isSearching(v) {
    paneOf(this).isSearching = v;
  }

  /** @returns {string} */
  get lastSearch() {
    return paneOf(this).lastSearch;
  }

  /** @param {string} v */
  set lastSearch(v) {
    paneOf(this).lastSearch = v;
  }

  /** @returns {boolean | null} */
  get canWrite() {
    return paneOf(this).canWrite;
  }

  /** @param {boolean | null} v */
  set canWrite(v) {
    paneOf(this).canWrite = v;
  }

  /** @returns {number} */
  get total() {
    return paneOf(this).total;
  }

  /** @param {number} v */
  set total(v) {
    paneOf(this).total = v;
  }

  /** @returns {any} */
  get _serverSearch() {
    return paneOf(this).serverSearch;
  }

  /** @param {any} v */
  set _serverSearch(v) {
    paneOf(this).serverSearch = v;
  }

  /** @returns {boolean} */
  get _inBin() {
    return paneOf(this).inBin;
  }

  /** @param {boolean} v */
  set _inBin(v) {
    paneOf(this).inBin = v;
  }

  /** The element that stands for the window: the window itself, or for a split side the window it is in. */
  /** The window element around this pane: its own, or for a second pane its window's. */
  frame() {
    return this.host ? this.host.windowEl : this.windowEl;
  }

  isOpen() {
    return Boolean(
      this.windowEl &&
      this.windowEl.isConnected &&
      this.windowEl.style.display !== 'none' &&
      !this.windowEl.classList.contains('window-minimized')
    );
  }

  /** Built and not closed: open or minimised. */
  isAlive() {
    return Boolean(this.windowEl && this.windowEl.isConnected);
  }

  getTitle() {
    const baseTitle = t('fm.title', 'File Explorer');
    const folderName = this.currentPath.split('/').filter(Boolean).pop();
    if (!folderName || this.currentPath === fmHome()) return baseTitle;
    return `${baseTitle} (${shownFolderName(folderName)})`;
  }

  init() {
    this.initDOM();
    this.bindElements();
    this.bindEvents();
    this.restoreSavedBounds();
  }

  /** Builds this window from the one template every window shares. */
  initDOM() {
    if (this.windowEl && this.windowEl.isConnected) return;
    this.windowEl = insertFmWindow({ id: this.id, prefix: this.prefix }, this.viewMode, this.showHidden);
    if (this.viewMode === 'icon') this.windowEl.classList.add('fm-mode-icon');
    if (this.viewMode === 'compact') this.windowEl.classList.add('fm-mode-compact');
    if (this.viewMode === 'column') this.windowEl.classList.add('fm-mode-column');
    const contentEl = /** @type {HTMLElement | null} */ (this.windowEl.querySelector('.fm-content'));
    if (contentEl) contentEl.style.position = 'relative';
  }

  bindElements() {
    if (!this.windowEl) return;
    const q = (sel) => /** @type {any} */ (this.windowEl.querySelector(sel));
    this.viewport = q('.fm-viewport');
    this.spacer = q('.fm-spacer');
    this.list = q('.fm-list');
    this.pathInput = q('.fm-path-input');
    this.breadcrumbs = q('.fm-path-breadcrumbs');
    this.selectionBar = q('.fm-selection-bar');
    this.selectedCount = q('.fm-selected-count');
    this.bulkDeleteBtn = q('.fm-bulk-delete-btn');
    this.bulkRestoreBtn = q('.fm-bulk-restore-btn');
    this.bulkMoveBtn = q('.fm-bulk-move-btn');
    this.bulkZipBtn = q('.fm-bulk-zip-btn');
    this.clearSelBtn = q('.fm-clear-sel-btn');
    this.bulkShareBtn = q('.fm-bulk-share-btn');
    this.selectAllCheckbox = q('.fm-select-all-checkbox');
    this.titleFolderSpan = q('.fm-title-folder');
    this.backBtn = q('.fm-back-btn');
    // a phone's or tablet's Back goes back a folder before it leaves Files (UX-37)
    this.windowEl.pageBack = () => {
      if (this.historyIndex > 0) {
        this.goBack();
        return true;
      }
      return false;
    };
    this.fwdBtn = q('.fm-fwd-btn');
    this.upBtn = q('.fm-up-btn');
    this.locationsBtn = q('.fm-locations-btn');
    this.refreshBtn = q('.fm-refresh-btn');
    this.searchInput = q('.fm-search-input');
    this.aiSearchToggle = q('.fm-ai-search-toggle');
    this.aiSearchMode = false;
    this.newFolderBtn = q('.fm-new-folder-btn');
    this.uploadBtn = q('.fm-upload-btn');
    this.newWinBtn = q('.fm-new-win-btn');
    this.organizeBtn = q('.fm-organize-btn');
    this.btnViewList = q('.fm-btn-view-list');
    this.btnViewIcon = q('.fm-btn-view-icon');
    this.btnHidden = q('.fm-btn-hidden');
    this.headerRow = q('.fm-header-row');
    this.colName = q('.fm-header-row .fm-col-name');
    this.colSize = q('.fm-header-row .fm-col-size');
    this.colType = q('.fm-header-row .fm-col-type');
    this.colMtime = q('.fm-header-row .fm-col-mtime');
    this.uploadInput = q('.fm-file-upload-input');
    this.mobileFab = q('.fm-mobile-fab');
    this.btnViewCompact = q('.fm-btn-view-compact');
    this.btnViewColumn = q('.fm-btn-view-column'); // column view: desktops only (ADR 0022)
    if (this.btnViewColumn && isCompact()) this.btnViewColumn.hidden = true;
    this.btnTransfersToggle = q('.fm-btn-transfers-toggle');
    this.btnInspectorToggle = q('.fm-btn-inspector-toggle');
    this.marqueeBox = q('.fm-marquee-box');
    this.filterBar = q('.fm-search-filters');
    this._onFilters = () => this.liveSearch(0);
    const previewEl = this.host ? null : q('.fm-3pane-layout > .fm-preview-pane');
    if (previewEl) {
      this.previewPane = new PreviewPane(this, previewEl); // FM phase 2: off until turned on in View
      if (previewWanted() && !isCompact()) this.previewPane.toggle(true);
    }
    installToolbarMenus(this.windowEl, () => this.hiddenCount); // Files 3, design B: View and More menus
    installLiveToggle(this); // ADR 0019: "Live folders" in the View menu
    trackWindow(this);
    installMatchControl(this, () => this.searchAgain()); // ADR 0020: "Names / Names and text inside"

    const treeContainer = q('.fm-sidebar-tree');
    if (treeContainer) {
      this.sidebarTree?.destroy();
      this.sidebarTree = new FmSidebarTree(this, treeContainer);
    }
    const inspectorContainer = q('.fm-inspector-pane');
    if (inspectorContainer) this.inspector = new FmInspector(this, inspectorContainer);
    if (this.viewport) this.marqueeController = new FmMarqueeController(this);
    if (!this.contextMenu) this.contextMenu = new FmContextMenu(this);
    if (this.transfersCockpit) this.transfersCockpit.createCockpitDOM();
    else this.transfersCockpit = new FmTransfersCockpit(this);
  }

  /** A window with no saved place opens centred below the top bar, not under it, and at a size
   *  that shows the toolbar and the columns (SET-28: the first open got the smallest size, 480 x 320). */
  placeIfUnplaced() {
    const el = this.windowEl;
    if (!el || el.style.top || isCompact()) return;
    if (!el.style.width) el.style.width = `${firstOpenSize(window.innerWidth, window.innerHeight).width}px`;
    if (!el.style.height) el.style.height = `${firstOpenSize(window.innerWidth, window.innerHeight).height}px`;
    const r = el.getBoundingClientRect();
    const w = r.width || 900;
    const h = r.height || 600;
    el.style.left = `${Math.max(24, Math.round((window.innerWidth - w) / 2))}px`;
    el.style.top = `${Math.max(56, Math.round((window.innerHeight - h) / 2) - 20)}px`;
  }

  /** Each window keeps its own size and place (saved by the window manager under its dock id). The
   *  first window's place from before that is read once, when the window manager has none. */
  restoreSavedBounds() {
    if (!this.windowEl || isCompact()) return;
    const own = savedBoundsFor(this.dockId);
    const saved = own || (this.dockId === 'fm' ? readJson(BOUNDS_KEY) : null);
    if (!saved || saved.left == null || saved.top == null || !(saved.width > 0)) return;
    const maxL = Math.max(24, window.innerWidth - (saved.width || 400) - 10);
    const maxT = Math.max(56, window.innerHeight - (saved.height || 300) - 70);
    this.windowEl.style.left = Math.max(24, Math.min(maxL, saved.left)) + 'px';
    this.windowEl.style.top = Math.max(56, Math.min(maxT, saved.top)) + 'px';
    if (saved.width) this.windowEl.style.width = Math.min(window.innerWidth - 30, Math.max(480, saved.width)) + 'px';
    if (saved.height)
      this.windowEl.style.height = Math.min(window.innerHeight - 100, Math.max(320, saved.height)) + 'px';
  }

  isTouchTap(e) {
    const type = (e && e.pointerType) || this._lastPointerType;
    return type === 'touch' && !e.shiftKey && !e.ctrlKey && !e.metaKey;
  }

  openListItem(file) {
    if (file.in_image && !file.is_dir) {
      openImageFile(file); // a file inside a disc image (ADR 0022)
    } else if (file._recent && !file._dirKnown) {
      this.showInFolder(file); // a moved item of Recent: a file or a folder, the server didn't say
    } else if (file.is_dir) {
      this.loadPath(file.path);
    } else {
      this.handleAction('preview', file.path, file.name);
    }
  }

  // A window opened while the screen was narrow has no position; give it its saved one back.
  restoreAfterWiden() {
    const narrow = isCompact();
    const widened = this._wasNarrow && !narrow;
    this._wasNarrow = narrow;
    if (widened && !this.isMaximized) this.restoreSavedBounds();
  }

  /** Marks this window as the one in use: the keyboard, the dock and "open this folder" follow it. */
  markUsed() {
    _activeFmInstance = this;
    _recent.touch(this.id);
    const dockWin = window.DockManager?.windows?.[this.dockId];
    if (dockWin) dockWin.lastUsed = Date.now();
    if (this.splitSide) this.markSide(0);
  }

  bindEvents() {
    if (!this.windowEl) return;
    this._life?.abort();
    this._life = new AbortController();
    const life = { signal: this._life.signal };

    const host = this.host;
    if (!host) makeDraggable(this.windowEl, this.windowEl.querySelector('.os-window-header'), this.dockId);

    const activate = (e) => {
      // a press in the second pane of split view is that pane's (it marks itself)
      if (!host && e?.target && this.splitSide?.windowEl?.contains(e.target)) return;
      bringToFront(this.frame());
      this.markUsed();
      this.frame().classList.add('active-window');
      document.querySelectorAll('.chassis-hero-box').forEach((el) => {
        try {
          el.blur();
        } catch (_) {}
      });
      if (!e || !e.target || !e.target.closest('input:not([type="checkbox"]), textarea, select')) {
        this.ensureFocus();
      }
    };
    this.windowEl.addEventListener('mousedown', activate);
    this.windowEl.addEventListener('pointerdown', activate);

    this._wasNarrow = isCompact();
    placePath(this.windowEl, isCompact());
    this._onResize = () => {
      placePath(this.windowEl, isCompact()); // a phone turned on its side, a window made narrow
      this.renderViewport();
      this.restoreAfterWiden();
      if (!host) this.fitSplit();
    };
    window.addEventListener('resize', this._onResize, life);

    // the drawer of folders on a narrow window
    const toggle = this.windowEl.querySelector('.fm-sidebar-toggle');
    toggle?.addEventListener('click', (e) => {
      e.stopPropagation();
      const open = this.windowEl.classList.toggle('fm-sidebar-open');
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
    this.windowEl.querySelector('.fm-sidebar-tree')?.addEventListener('click', (e) => {
      if (/** @type {HTMLElement} */ (e.target).closest('.fm-tree-item, [data-path]')) {
        this.windowEl.classList.remove('fm-sidebar-open');
        toggle?.setAttribute('aria-expanded', 'false');
      }
    });

    // Controls
    const closeBtn = this.windowEl.querySelector('.close-btn');
    if (closeBtn) {
      const onClose = (e) => {
        if (e) {
          e.preventDefault();
          e.stopPropagation();
        }
        this.destroy();
      };
      closeBtn.addEventListener('click', onClose);
      closeBtn.addEventListener('touchend', onClose);
    }

    const minBtn = this.windowEl.querySelector('.min-btn');
    if (minBtn) {
      const onMin = (e) => {
        if (e) {
          e.preventDefault();
          e.stopPropagation();
        }
        this.minimize();
      };
      minBtn.addEventListener('click', onMin);
      minBtn.addEventListener('touchend', onMin);
    }

    const maxBtn = this.windowEl.querySelector('.max-btn');
    if (maxBtn) {
      let lastTouchTs = 0;
      const onMax = (e) => {
        if (e) {
          if (e.type === 'click' && Date.now() - lastTouchTs < 450) {
            e.preventDefault();
            e.stopPropagation();
            return;
          }
          if (e.type === 'touchend') lastTouchTs = Date.now();
          e.preventDefault();
          e.stopPropagation();
        }
        this.toggleMaximize();
      };
      maxBtn.addEventListener('click', onMax);
      maxBtn.addEventListener('touchend', onMax);
    }

    // Navigation buttons
    this.backBtn?.addEventListener('click', () => this.goBack());
    this.fwdBtn?.addEventListener('click', () => this.goForward());
    this.upBtn?.addEventListener('click', () => this.goUp());

    // Quick Locations: a dropdown under the button on desktop, a bottom sheet on phones
    this.locationsBtn?.addEventListener('click', (e) => {
      e.stopPropagation();
      // the server's own places; App data and the boot flash exist only on Unraid (Files finding 28)
      const home = fmHome();
      const onUnraid = home === '/mnt/user';
      const places = [
        { icon: '📁', name: t('fm.loc_user_shares', 'User shares'), path: home },
        ...(onUnraid
          ? [
              { icon: '⚙️', name: t('fm.loc_appdata', 'AppData'), path: '/mnt/user/appdata' },
              { icon: '💾', name: t('fm.loc_boot', 'Boot flash'), path: '/boot' },
            ]
          : []),
        { icon: '☁️', name: t('fm.loc_remotes', 'Cloud Remotes'), path: '/mnt/remotes' },
      ];
      (this.sidebarTree?.remotes || []).forEach((r) => {
        if (r.available !== false && r.is_mounted !== false) places.push({ icon: '☁️', name: r.name, path: r.path });
      });
      (this.sidebarTree?.pools || []).forEach((pool) => {
        if (pool.available !== false)
          places.push({ icon: pool.type === 'disk' ? '💽' : '⚡', name: poolName(pool.name), path: pool.path });
      });
      places.push({ icon: '🗑️', name: t('dock.recycle_bin', 'Recycle Bin'), path: `${home}/.RecycleBin` });
      favorites().forEach((f) => places.push({ icon: '⭐', name: f.name, path: f.path, favorite: true }));
      const here = this.currentPath;
      const starred = isFavorite(here);
      places.push({
        icon: starred ? '☆' : '⭐',
        name: starred
          ? t('fm.fav_remove_here', 'Remove this folder from Favorites')
          : t('fm.fav_add_here', 'Add this folder to Favorites'),
        path: here,
        action: () => toggleFavorite(here),
      });

      const isPhone = isCompact();
      if (isPhone) {
        showBottomSheet({
          title: t('fm.quick_locations', 'Quick locations'),
          subtitle: t('fm.sheet_in', 'In {path}', { path: this.currentPath }),
          items: places.map((pl) => ({
            icon: pl.icon,
            label: pl.action ? pl.name : `${pl.name} (${pl.path})`,
            onClick: () => (pl.action ? pl.action() : this.loadPath(pl.path)),
          })),
        });
        return;
      }
      this.showLocationsMenu(this.locationsBtn, places);
    });

    // the picker the phone's "+" opens
    this.uploadBtn?.addEventListener('click', () => /** @type {HTMLElement | null} */ (this.uploadInput)?.click());

    // Hidden file upload input
    if (this.uploadInput) {
      this.uploadInput.addEventListener('change', async (e) => {
        const files = /** @type {HTMLInputElement} */ (e.target).files;
        if (files && files.length > 0) {
          await this.uploadFiles(files);
          this.uploadInput.value = '';
        }
      });
    }

    // Mobile Floating Action Button (+)
    this.mobileFab?.addEventListener('click', (e) => {
      e.stopPropagation();
      const fabItems = [
        { icon: '📁', label: t('fm.new_folder', 'New folder'), onClick: () => this.newFolderBtn?.click() },
        { icon: '📝', label: t('fmren.new_file', 'New text file'), onClick: () => this.newTextFile() },
        { icon: '⬆️', label: t('fm.sheet_upload', 'Upload files'), onClick: () => this.uploadInput?.click() },
        // photos into the person's Phone uploads folder, picking up after the phone slept (ADR 0023)
        { icon: '🖼️', label: t('fmph.title', 'Add photos'), onClick: () => this.openPhoneUpload() },
      ];
      if (_clipboard && _clipboard.items && _clipboard.items.length > 0) {
        fabItems.push({
          icon: '📋',
          label: t('fm.sheet_paste', 'Paste here ({n, plural, one {# item} other {# items}})', {
            n: _clipboard.items.length,
          }),
          onClick: () => this.handlePaste(),
        });
      }
      fabItems.push(
        { icon: '🎬', label: t('fm.organize_media', 'Organize media'), onClick: () => this.organizeBtn?.click() },
        { icon: '🔄', label: t('fm.refresh', 'Refresh'), onClick: () => this.refresh() }
      );
      showBottomSheet({
        title: t('fm.sheet_folder', 'This folder'),
        subtitle: this.currentPath,
        items: fabItems,
      });
    });

    // Refresh button: the list reloads where it is, keeping the scroll, the selection and a search
    this.refreshBtn?.addEventListener('click', () => this.refresh());

    // Search input & Kib Semantic Toggle
    if (this.aiSearchToggle) {
      this.aiSearchToggle.addEventListener('click', () => {
        this.aiSearchMode = !this.aiSearchMode;
        this.aiSearchToggle.classList.toggle('active', this.aiSearchMode);
        this.aiSearchToggle.style.color = this.aiSearchMode ? '#3bf58b' : '';
        this.aiSearchToggle.style.borderColor = this.aiSearchMode ? 'rgba(59,245,139,0.4)' : '';
        if (this.searchInput) {
          this.searchInput.placeholder = this.aiSearchMode
            ? t('ai.fm_placeholder', 'Ask AI (recipe, red car…)')
            : t('fm.search_placeholder', 'Search…');
          if (this.searchInput.value.trim()) {
            this.executeBackendSearch(this.searchInput.value);
          }
        }
        showFilterBar(this); // the filters are for the search by name, not by meaning
      });
    }
    if (this.searchInput) {
      this.searchInput.addEventListener('input', (e) =>
        this.handleSearchInput(/** @type {HTMLInputElement} */ (e.target).value)
      );
      this.searchInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          this.executeBackendSearch(/** @type {HTMLInputElement} */ (e.target).value);
        } else if (e.key === 'Escape') {
          this.searchInput.value = '';
          this.handleSearchInput('');
          this.ensureFocus();
        }
      });
    }
    this.bindPhase2(life);

    // New Window button
    this.newWinBtn?.addEventListener('click', () => {
      openNewFileManagerWindow(this.currentPath);
    });

    // New folder button
    this.newFolderBtn?.addEventListener('click', () => {
      if (!this.mayWrite()) return;
      const promptMsg = t('fm.prompt_new_folder', 'Enter new folder name:');
      showPromptToast(t('fm.new_folder', 'New folder'), promptMsg, '', (name) => {
        if (name) {
          api
            .post('/api/mkdir', { path: this.currentPath + '/' + name })
            .then(() => announceChange([this.currentPath]))
            .catch((err) => showToast(err.message, 'error'));
        }
      });
    });

    // Organize media button
    this.organizeBtn?.addEventListener('click', () => {
      openMediaOrganizerModal(this.currentPath);
    });

    // View mode buttons
    this.btnViewList?.addEventListener('click', () => this.setViewMode('list'));
    this.btnViewCompact?.addEventListener('click', () => this.setViewMode('compact'));
    this.btnViewIcon?.addEventListener('click', () => this.setViewMode('icon'));
    this.btnViewColumn?.addEventListener('click', () => this.setViewMode('column'));
    this.btnHidden?.addEventListener('click', () => this.toggleHidden());

    // Auxiliary toolbar buttons
    this.btnTransfersToggle?.addEventListener('click', () => {
      if (this.transfersCockpit) {
        this.transfersCockpit.toggle();
        this.btnTransfersToggle.classList.toggle('active', this.transfersCockpit.isOpen);
      }
    });
    this.btnInspectorToggle?.addEventListener('click', () => {
      if (this.inspector) {
        this.inspector.toggle();
        this.btnInspectorToggle.classList.toggle('active', this.inspector.isVisible);
      }
    });

    // Path input and breadcrumbs
    if (this.pathInput) {
      const handlePathSubmit = () => {
        const val = this.pathInput.value.trim();
        if (val && val !== this.currentPath) {
          this.loadPath(val);
        }
      };

      this.pathInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          this.pathInput.blur();
          handlePathSubmit();
        }
      });

      this.pathInput.addEventListener('change', handlePathSubmit);

      if (this.breadcrumbs) {
        // a click on the empty part of the path, not on a folder, is for typing a path
        this.breadcrumbs.addEventListener('click', (e) => {
          if (e.target === this.breadcrumbs) this.pathInput.focus();
        });
      }
      this.pathInput.addEventListener('focus', () => {
        this.pathInput.style.color = 'var(--fg)';
        if (this.breadcrumbs) this.breadcrumbs.style.display = 'none';
      });
      this.pathInput.addEventListener('blur', () => {
        this.pathInput.style.color = 'transparent';
        if (this.breadcrumbs) this.breadcrumbs.style.display = 'flex';
        if (this.pathInput.value.trim() !== this.currentPath) {
          this.pathInput.value = this.currentPath;
        }
      });
    }

    // ResizeObserver on viewport for dynamic virtual scroll recalculation
    if (this.viewport && typeof ResizeObserver !== 'undefined') {
      this.resizeObserver = new ResizeObserver(() => {
        if (this.isOpen()) this.renderViewport();
      });
      this.resizeObserver.observe(this.viewport);
    }

    // Viewport scrolling
    if (this.viewport) {
      // drawn once per frame however many scroll events arrive
      this.viewport.addEventListener('scroll', () => this.scheduleRender(), { passive: true });

      this.viewport.addEventListener('click', (e) => {
        if (this._suppressNextViewportClick) {
          this._suppressNextViewportClick = false;
          return;
        }
        if (e.shiftKey || e.ctrlKey || e.metaKey) return;
        if (e.target === this.viewport || e.target === this.spacer || e.target === this.list) {
          this.clearSelection();
          this.ensureFocus();
        }
      });

      this.viewport.addEventListener('contextmenu', (e) => {
        e.preventDefault();
        const itemEl = /** @type {HTMLElement} */ (e.target).closest('.fm-row, .fm-grid-card');
        let itemFile = null;
        if (itemEl && itemEl.dataset.path) {
          const p = itemEl.dataset.path;
          itemFile = this.fileList.find((f) => f.path === p);
          if (itemFile && !this.selectedPaths.has(p)) {
            if (!e.ctrlKey && !e.metaKey && !e.shiftKey) {
              this.selectedPaths.clear();
            }
            this.selectedPaths.add(p);
            this.updateRowSelectionUI();
            this.updateSelectionToolbar();
          }
        }
        if (this.contextMenu) {
          this.contextMenu.show(e, itemFile);
        }
      });

      // Viewport & Subfolder Unified Drag & Drop Engine
      this.viewport.addEventListener('dragover', (e) => {
        e.preventDefault();
        e.dataTransfer.dropEffect =
          this.canWrite === false ? 'none' : e.altKey || liveDrag()?.action === 'copy' ? 'copy' : 'move';

        // Detect if hovering over a specific subfolder row or card
        const folderItem = /** @type {HTMLElement} */ (e.target).closest('.fm-row, .fm-grid-card');
        const p = folderItem?.dataset?.path;
        const file = p ? this.fileList.find((f) => f.path === p) : null;
        const isDir = Boolean(file && file.is_dir && file.name !== '..');

        if (isDir && folderItem) {
          if (this._currentHoveredFolder !== folderItem) {
            if (this._currentHoveredFolder) {
              this._currentHoveredFolder.classList.remove('fm-drop-hover');
            }
            this._currentHoveredFolder = folderItem;
            folderItem.classList.add('fm-drop-hover');
          }
          this.viewport.classList.remove('fm-drop-hover');
        } else {
          if (this._currentHoveredFolder) {
            this._currentHoveredFolder.classList.remove('fm-drop-hover');
            this._currentHoveredFolder = null;
          }
          this.viewport.classList.add('fm-drop-hover');
        }
      });

      this.viewport.addEventListener('dragleave', (e) => {
        if (!this.viewport.contains(/** @type {Node} */ (e.relatedTarget))) {
          this.viewport.classList.remove('fm-drop-hover');
          if (this._currentHoveredFolder) {
            this._currentHoveredFolder.classList.remove('fm-drop-hover');
            this._currentHoveredFolder = null;
          }
        }
      });

      this.viewport.addEventListener('drop', async (e) => {
        e.preventDefault();
        e.stopPropagation();
        this.viewport.classList.remove('fm-drop-hover');
        const hoveredFolder = this._currentHoveredFolder;
        if (this._currentHoveredFolder) {
          this._currentHoveredFolder.classList.remove('fm-drop-hover');
          this._currentHoveredFolder = null;
        }

        // Determine target destination path: subfolder if dropped on one, otherwise currentPath
        const folderItem = hoveredFolder || /** @type {HTMLElement} */ (e.target).closest('.fm-row, .fm-grid-card');
        const p = folderItem?.dataset?.path;
        const file = p ? this.fileList.find((f) => f.path === p) : null;
        const destPath = file && file.is_dir && file.name !== '..' ? file.path : this.currentPath;

        await this.dropOnto(e, destPath);
      });
    }

    // Single-Root Event Delegation on this.list
    if (this.list) {
      // Touch screens: a tap opens (like a phone's Files app); the mouse keeps
      // click-to-select and double-click-to-open.
      this.list.addEventListener(
        'pointerdown',
        (e) => {
          this._lastPointerType = e.pointerType;
        },
        { passive: true }
      );
      this.list.addEventListener('click', (e) => {
        const actBtn = /** @type {HTMLElement} */ (e.target).closest('.fm-act-btn');
        if (actBtn) {
          e.stopPropagation();
          const p = actBtn.dataset.path;
          const file = this.fileList.find((f) => f.path === p);
          if (actBtn.dataset.act === 'more') this.openRowMenu(actBtn, file);
          else if (actBtn.dataset.act === 'show-more') this.searchMore();
          else this.handleAction(actBtn.dataset.act, p, file?.name || '');
          return;
        }

        const item = /** @type {HTMLElement} */ (e.target).closest('.fm-row, .fm-grid-card');
        if (!item) return;
        const p = item.dataset.path;
        const file = this.fileList.find((f) => f.path === p);
        const touchTap = this.isTouchTap(e);
        if (!file || (file.name === '..' && !touchTap)) return;

        bringToFront(this.frame());
        this.markUsed();
        this.frame().classList.add('active-window');
        document.querySelectorAll('.chassis-hero-box').forEach((el) => {
          try {
            el.blur();
          } catch (_) {}
        });

        const chk = /** @type {HTMLElement} */ (e.target).closest('.fm-checkbox');
        const chkCell = /** @type {HTMLElement} */ (e.target).closest('.fm-col-check');
        if (touchTap && !chk && !chkCell) {
          if (Date.now() - (this._touchOpenAt || 0) < 450) return; // second tap of a double-tap
          if (this.selectedPaths.size === 0 || file.name === '..') {
            this._touchOpenAt = Date.now();
            this.openListItem(file);
            return;
          }
          // While items are selected, a tap adds or removes one, like the checkbox.
          if (this.selectedPaths.has(file.path)) this.selectedPaths.delete(file.path);
          else this.selectedPaths.add(file.path);
          this.lastSelectedIndex = this.fileList.findIndex((f) => f.path === p);
          this.updateRowSelectionUI();
          this.updateSelectionToolbar();
          return;
        }
        if (chk || chkCell) {
          e.stopPropagation();
          const isSelected = this.selectedPaths.has(file.path);
          const shouldSelect = chk ? chk.checked : !isSelected;
          if (shouldSelect) {
            this.selectedPaths.add(file.path);
          } else {
            this.selectedPaths.delete(file.path);
          }
          const idx = this.fileList.findIndex((f) => f.path === p);
          this.lastSelectedIndex = idx;
          if (this.selectionAnchorIndex === -1) this.selectionAnchorIndex = idx;
          if (chk) {
            try {
              chk.blur();
            } catch (_) {}
          }
          this.ensureFocus();
          this.updateRowSelectionUI();
          this.updateSelectionToolbar();
          return;
        }

        const idx = this.fileList.findIndex((f) => f.path === p);
        if (e.shiftKey) {
          if (this.selectionAnchorIndex === -1) {
            this.selectionAnchorIndex = this.lastSelectedIndex !== -1 ? this.lastSelectedIndex : idx;
          }
          const start = Math.min(this.selectionAnchorIndex, idx);
          const end = Math.max(this.selectionAnchorIndex, idx);
          if (!e.ctrlKey && !e.metaKey) {
            this.selectedPaths.clear();
          }
          for (let j = start; j <= end; j++) {
            if (this.fileList[j] && this.fileList[j].name !== '..') {
              this.selectedPaths.add(this.fileList[j].path);
            }
          }
          this.lastSelectedIndex = idx;
        } else if (e.ctrlKey || e.metaKey) {
          if (this.selectedPaths.has(file.path)) {
            this.selectedPaths.delete(file.path);
          } else {
            this.selectedPaths.add(file.path);
          }
          this.lastSelectedIndex = idx;
          this.selectionAnchorIndex = idx;
        } else {
          this.selectedPaths.clear();
          this.selectedPaths.add(file.path);
          this.lastSelectedIndex = idx;
          this.selectionAnchorIndex = idx;
        }
        this.ensureFocus();
        this.updateRowSelectionUI();
        this.updateSelectionToolbar();
      });

      this.list.addEventListener('dblclick', (e) => {
        if (this._lastPointerType === 'touch') return; // the tap already opened it
        const item = /** @type {HTMLElement} */ (e.target).closest('.fm-row, .fm-grid-card');
        if (!item) return;
        const p = item.dataset.path;
        const file = this.fileList.find((f) => f.path === p);
        if (!file) return;
        this.openListItem(file);
      });

      // Drag start & end from this window
      this.list.addEventListener('dragstart', (e) => {
        const item = /** @type {HTMLElement} */ (e.target).closest('.fm-row, .fm-grid-card');
        if (!item) return;
        const p = item.dataset.path;
        const file = this.fileList.find((f) => f.path === p);
        if (!file || file.name === '..') {
          e.preventDefault();
          return;
        }

        // If dragging an unselected item, select it exclusively
        if (!this.selectedPaths.has(file.path)) {
          this.selectedPaths.clear();
          this.selectedPaths.add(file.path);
          const idx = this.fileList.findIndex((f) => f.path === p);
          this.lastSelectedIndex = idx;
          this.selectionAnchorIndex = idx;
          this.updateRowSelectionUI();
          this.updateSelectionToolbar();
        }

        const paths = Array.from(this.selectedPaths);
        const payload = {
          paths,
          action: e.altKey ? 'copy' : 'move',
          sourcePath: this.currentPath,
          sourceInstanceId: this.id,
          timestamp: Date.now(),
        };
        setLiveDrag(payload);

        try {
          e.dataTransfer.setData('application/json', JSON.stringify(payload));
          e.dataTransfer.setData('text/plain', paths.join('\n'));
          e.dataTransfer.effectAllowed = 'copyMove';
        } catch (_) {}

        try {
          const ghost = document.createElement('div');
          ghost.className = 'fm-drag-ghost';
          ghost.innerHTML = `<span aria-hidden="true">📁</span> <span class="fm-drag-ghost-count">${paths.length}</span>`;
          document.body.appendChild(ghost);
          if (e.dataTransfer.setDragImage) {
            e.dataTransfer.setDragImage(ghost, 15, 15);
          }
          setTimeout(() => ghost.remove(), 0);
        } catch (_) {}
      });

      // the drag is forgotten the moment it ends: files dropped right after a cancelled drag
      // upload, instead of moving the old selection (it was kept for 2.5 s)
      this.list.addEventListener('dragend', () => {
        setLiveDrag(null);
        document.querySelectorAll('.fm-drop-hover, .fm-tree-drop-hover').forEach((el) => {
          el.classList.remove('fm-drop-hover', 'fm-tree-drop-hover');
        });
      });
    }

    // Column Header Sorting
    this.colName?.addEventListener('click', () => this.sortBy('name'));
    this.colSize?.addEventListener('click', () => this.sortBy('size'));
    this.colType?.addEventListener('click', () => this.sortBy('type'));
    this.colMtime?.addEventListener('click', () => this.sortBy('mtime'));
    for (const col of [this.colName, this.colSize, this.colType, this.colMtime]) {
      col?.addEventListener('keydown', (ev) => {
        const e = /** @type {KeyboardEvent} */ (ev);
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          /** @type {HTMLElement} */ (col).click(); // headers sort by keyboard too (NUX-7)
        }
      });
    }
    this.updateSortHeaderUI();

    // Bulk Delete
    this.bulkDeleteBtn?.addEventListener('click', () => this.bulkDelete());
    this.bulkRestoreBtn?.addEventListener('click', () => this.restoreFromBin(Array.from(this.selectedPaths)));

    // Move to…: pick a folder, then move in the background with progress
    this.bulkMoveBtn?.addEventListener('click', () => {
      const paths = Array.from(this.selectedPaths);
      if (paths.length === 0 || !this.mayWrite()) return;
      if (typeof window.openFolderBrowser !== 'function') {
        _clipboard = { items: paths, action: 'move', sourceInstanceId: this.id };
        showToast(
          t(
            'fm.cut_items_toast',
            `Selected ${paths.length} item(s) to move. Navigate to destination folder and click Paste.`
          ),
          'info'
        );
        return;
      }
      window.openFolderBrowser(this.currentPath, (dest) => {
        const target = String(dest || '').replace(/\/+$/, '') || '/';
        executeTransferWithConflictCheck(paths, target, 'move');
      });
    });

    // Share link (one item)
    this.bulkShareBtn?.addEventListener('click', () => {
      const [p] = Array.from(this.selectedPaths);
      if (p) openShareLinkModal(p, p.split('/').pop(), this.bulkShareBtn);
    });

    // Bulk Zip / Download
    this.bulkZipBtn?.addEventListener('click', () => {
      const paths = Array.from(this.selectedPaths);
      if (paths.length === 0) return;
      if (paths.length === 1) {
        this.handleAction('download', paths[0], paths[0].split('/').pop());
        return;
      }
      showToast(
        t('fm.downloading_items', 'Downloading {count, plural, one {# item} other {# items}}…', {
          count: paths.length,
        }),
        'info'
      );
      window.open(signedUrl(zipUrl(paths), SHORT_URL_SECS), '_blank'); // every item in one zip, not only the last one
    });

    // Clear Selection
    this.clearSelBtn?.addEventListener('click', () => {
      this.selectedPaths.clear();
      this.lastSelectedIndex = -1;
      this.selectionAnchorIndex = -1;
      this.updateRowSelectionUI();
      this.updateSelectionToolbar();
      this.ensureFocus();
    });

    // Select All Checkbox
    this.selectAllCheckbox?.addEventListener('click', (e) => {
      e.stopPropagation();
      if (this.selectAllCheckbox.checked) {
        this.fileList.forEach((f) => {
          if (f.name !== '..') this.selectedPaths.add(f.path);
        });
        this.lastSelectedIndex = this.fileList.length - 1;
        this.selectionAnchorIndex = this.fileList[0]?.name === '..' ? 1 : 0;
      } else {
        this.selectedPaths.clear();
        this.lastSelectedIndex = -1;
        this.selectionAnchorIndex = -1;
      }
      this.updateRowSelectionUI();
      this.updateSelectionToolbar();
      this.ensureFocus();
    });

    const headerCheckCol = this.windowEl.querySelector('.fm-header-row .fm-col-check');
    if (headerCheckCol) {
      headerCheckCol.addEventListener('click', (e) => {
        if (e.target !== this.selectAllCheckbox && this.selectAllCheckbox) {
          e.stopPropagation();
          this.selectAllCheckbox.checked = !this.selectAllCheckbox.checked;
          this.selectAllCheckbox.dispatchEvent(new Event('click'));
        }
      });
    }
  }

  /** FM phase 2's controls: the filter chips, New text file, the preview pane, tabs and split view. */
  bindPhase2(life) {
    const host = this.host;
    // the filter chips show while the search is in use
    this.searchInput?.addEventListener('focus', () => showFilterBar(this, true), life);
    this.searchInput?.addEventListener('blur', () => setTimeout(() => showFilterBar(this), 0), life);
    this.filterBar?.addEventListener('focusout', () => setTimeout(() => showFilterBar(this), 0), life);
    const tool = (sel) => this.windowEl.querySelector(`:scope > .fm-toolbar ${sel}`);
    tool('.fm-new-file-btn')?.addEventListener('click', () => this.newTextFile(), life);
    tool('.fm-preview-btn')?.addEventListener('click', () => (host || this).previewPane?.toggle(), life);
    tool('.fm-close-side-btn')?.addEventListener('click', () => toggleSplit(host || this), life);
    if (host) {
      tool('.fm-split-btn')?.addEventListener('click', () => toggleSplit(host), life);
      tool('.fm-new-tab-btn')?.addEventListener('click', () => newTab(host, this.currentPath), life);
    } else {
      bindTabButtons(this, life.signal);
    }
  }

  ensureFocus() {
    if (
      document.activeElement &&
      document.activeElement !== document.body &&
      document.activeElement !== this.windowEl &&
      this.windowEl &&
      this.windowEl.contains(document.activeElement) &&
      (document.activeElement.tagName === 'INPUT' ||
        document.activeElement.tagName === 'TEXTAREA' ||
        document.activeElement.tagName === 'SELECT' ||
        /** @type {HTMLElement} */ (document.activeElement).isContentEditable) &&
      /** @type {HTMLInputElement} */ (document.activeElement).type !== 'checkbox' &&
      /** @type {HTMLInputElement} */ (document.activeElement).type !== 'radio'
    ) {
      return;
    }
    document.querySelectorAll('.chassis-hero-box').forEach((el) => {
      try {
        el.blur();
      } catch (_) {}
    });
    if (this.viewport && typeof this.viewport.focus === 'function') {
      try {
        this.viewport.focus({ preventScroll: true });
      } catch (_) {}
    }
  }

  /**
   * Shows the window (registering it in the dock) and lists `targetPath`.
   * @param {string} [targetPath]
   * @param {{ minimized?: boolean }} [opts] a window brought back minimised after a reload
   */
  open(targetPath, opts = {}) {
    if (!this.windowEl || !this.windowEl.isConnected) {
      this.init(); // a closed window opened again is built again
      _fmInstances.set(this.id, this);
    }
    if (!this.viewport || !this.list || !this.spacer) {
      this.bindElements();
    }
    if (!this.resizeObserver && this.viewport && typeof ResizeObserver !== 'undefined') {
      this.resizeObserver = new ResizeObserver(() => {
        if (this.isOpen()) this.renderViewport();
      });
      this.resizeObserver.observe(this.viewport);
    }
    if (window.DockManager) {
      if (!window.DockManager.windows[this.dockId]) {
        window.DockManager.register(this.dockId, this.windowEl, '#i-storage', this.getTitle());
      }
      window.DockManager.restore(this.dockId);
    }
    bringToFront(this.windowEl);
    this.markUsed();
    this.windowEl.classList.remove('window-minimized');
    this.windowEl.classList.add('active-window');
    this.windowEl.style.removeProperty('display');
    this.windowEl.style.setProperty('display', 'flex', 'important');
    this.placeIfUnplaced();
    this._opening = this.loadPath(targetPath || this.currentPath); // searchFiles waits for the folder
    if (this.sidebarTree) {
      this.sidebarTree.refresh();
    }
    if (opts.minimized) {
      this.minimize();
      return;
    }

    // Unfocus any desktop icon that was clicked
    document.querySelectorAll('.chassis-hero-box').forEach((el) => {
      try {
        el.blur();
      } catch (_) {}
    });
    this.ensureFocus();
    setTimeout(() => this.ensureFocus(), 40);
  }

  minimize() {
    if (window.DockManager) {
      if (!window.DockManager.windows[this.dockId]) {
        window.DockManager.register(this.dockId, this.windowEl, '#i-storage', this.getTitle());
      }
      window.DockManager.minimize(this.dockId);
    }
    this.windowEl.classList.add('window-minimized');
    this.windowEl.style.setProperty('display', 'none', 'important');
  }

  toggleMaximize() {
    if (!this.isMaximized) {
      this.preMaxBounds = {
        left: this.windowEl.style.left,
        top: this.windowEl.style.top,
        width: this.windowEl.style.width,
        height: this.windowEl.style.height,
      };
      this.windowEl.style.left = '16px';
      this.windowEl.style.top = '56px';
      this.windowEl.style.width = 'calc(100vw - 32px)';
      this.windowEl.style.height = 'calc(100vh - 128px)';
      this.isMaximized = true;
    } else {
      if (this.preMaxBounds) {
        this.windowEl.style.left = this.preMaxBounds.left;
        this.windowEl.style.top = this.preMaxBounds.top;
        this.windowEl.style.width = this.preMaxBounds.width;
        this.windowEl.style.height = this.preMaxBounds.height;
      }
      this.isMaximized = false;
    }
  }

  /**
   * Closes the window for good: its element goes, and so does everything it listened to (page
   * events, the event bus, observers, open requests). Every window closes the same way; the first
   * one was only hidden, and its listeners were removed and never added again.
   */
  destroy() {
    if (this.splitSide) {
      const side = this.splitSide;
      this.splitSide = null;
      side.destroy();
    }
    if (!this.host && this.tabSet) {
      forgetTabs(this.dockId); // closed: it comes back with one tab
      this.tabSet = null;
    }
    clearTimeout(this._liveTimer);
    for (const obs of [this._crumbObserver, this.resizeObserver]) {
      try {
        obs?.disconnect();
      } catch (_) {}
    }
    this._crumbObserver = null;
    this.resizeObserver = null;
    for (const ctl of [this.abortController, this.searchAbortController, this._life]) {
      try {
        ctl?.abort();
      } catch (_) {}
    }
    this.abortController = null;
    this.searchAbortController = null;
    this._life = null;
    this._onResize = null;
    this.sidebarTree?.destroy();
    untrackWindow(this); // the server gives this window's watch back
    this.marqueeController?.destroy?.();
    if (this.contextMenu?.fm === this) this.contextMenu.hide();
    closeCrumbMenu();
    if (this._activeDropdownMenu) {
      this._activeDropdownMenu.remove();
      this._activeDropdownMenu = null;
    }
    const el = /** @type {any} */ (this.windowEl);
    if (el?._resizeObserver) {
      try {
        el._resizeObserver.disconnect();
      } catch (_) {}
    }
    el?.remove();
    this.windowEl = null;
    this.viewport = null;
    this.list = null;
    this.spacer = null;
    if (_fmInstances.get(this.id) === this) _fmInstances.delete(this.id);
    _recent.drop(this.id);
    if (window.DockManager) window.DockManager.unregister(this.dockId);
    if (_activeFmInstance === this) {
      const next = _recent.pick([..._fmInstances.keys()]);
      _activeFmInstance = (next && _fmInstances.get(next)) || null;
    }
  }

  // ---- FM phase 2: tabs and split view ----

  /** The pane in `this.pane` comes on screen (another tab): its search, its list, then its folder read again. */
  showPane() {
    const pane = this.pane;
    clearTimeout(this._liveTimer); // a search typed in the other tab stays there
    if (this.searchInput) {
      this.searchInput.value = pane.serverSearch?.recent
        ? ''
        : pane.isSearching
          ? pane.lastSearch || pane.searchQuery
          : '';
    }
    this.filterBar?.replaceChildren();
    showFilterBar(this);
    placeNote(this, pane.serverSearch?.recent ? () => this.endRecent() : null);
    if (this.pathInput) this.pathInput.value = pane.currentPath;
    this.updateNavButtons();
    this.renderBreadcrumbs();
    this.updateSelectionToolbar();
    this.renderViewport();
    return this.loadPath(pane.currentPath, pane.historyIndex >= 0, true, {
      keepView: true,
      scrollTo: pane.scrollTop || 0,
    });
  }

  /** Split view on: `pane` beside this window's own (never on a phone). */
  openSplit(pane) {
    if (this.host || isCompact() || !this.windowEl) return null;
    const side = this.splitSide;
    if (side && side.isAlive()) {
      if (side.pane !== pane) {
        for (const ctl of [side.abortController, side.searchAbortController]) ctl?.abort();
        side.pane = pane;
        side.showPane();
      }
    } else {
      this.splitSide = new SplitSide(this, pane);
      _fmInstances.set(this.splitSide.id, this.splitSide);
      this.splitSide.open();
    }
    this.markSide(tabsOf(this).current.focus);
    renderTabs(this);
    return this.splitSide;
  }

  /** Split view off; the pane's state stays with its tab. */
  closeSplit() {
    const side = this.splitSide;
    if (!side) return;
    this.splitSide = null;
    if (_activeFmInstance === side) _activeFmInstance = this;
    side.destroy();
    this.markSide(0);
    renderTabs(this);
  }

  /** Which of the two panes is in use: it gets the mark, and the tab remembers it. */
  markSide(which) {
    const two = Boolean(this.splitSide);
    this.viewport?.closest('.fm-main-pane')?.classList.toggle('fm-side-on', two && which === 0);
    this.splitSide?.windowEl?.classList.toggle('fm-side-on', two && which === 1);
    const tab = this.tabSet?.current;
    if (two && tab && tab.focus !== which) {
      tab.focus = which;
      saveTabsSoon(this);
    }
  }

  /** A window made narrow loses its second pane until it is wide again. */
  fitSplit() {
    renderTabs(this);
    const right = this.tabSet?.current?.right;
    if (isCompact() && this.splitSide) this.closeSplit();
    else if (!isCompact() && right && !this.splitSide) this.openSplit(right);
  }

  /** "Open in a new tab" on a folder. */
  openInNewTab(path) {
    return newTab(this.host || this, path || this.currentPath);
  }

  // ---- FM phase 2: Recent, Properties, New text file, Rename several ----

  /** The Recent place: the person's own recent files in this pane, until another folder opens. */
  async showRecent() {
    for (const ctl of [this.searchAbortController]) ctl?.abort();
    this.searchAbortController = new AbortController();
    const still = this.searchTicket();
    try {
      const items = await loadRecent((url, o) => api.get(url, o), { signal: this.searchAbortController.signal });
      if (!still()) return; // another folder or tab came first: the list is its own now
      if (this.searchInput) this.searchInput.value = '';
      this.searchQuery = '';
      this.lastSearch = '';
      this._serverSearch = { q: '', items, total: items.length, recent: true };
      this.fileList = items;
      this.isSearching = true;
      this.pane.resetSelection();
      placeNote(this, () => this.endRecent());
      this.sidebarTree?.container?.querySelectorAll('.fm-tree-item').forEach((el) => {
        el.classList.toggle('active', 'recent' in /** @type {HTMLElement} */ (el).dataset);
      });
      this.updateSelectionToolbar();
      if (this.viewport) this.viewport.scrollTop = 0;
      this.renderViewport();
    } catch (err) {
      if (err?.name !== 'AbortError') showToast(err?.message || String(err), 'error');
    }
  }

  /** Back from Recent to the folder. */
  endRecent() {
    this._serverSearch = null;
    this.isSearching = false;
    placeNote(this, null);
    this.applyHidden();
    this.sidebarTree?.updateActive(this.currentPath);
    this.renderViewport();
  }

  /** A search result or a Recent item: its folder opens with it selected. */
  async showInFolder(item) {
    const path = String(item?.path || '');
    const dir = path.slice(0, path.lastIndexOf('/')) || '/';
    await this.loadPath(dir);
    if (this.currentPath !== dir) return;
    const idx = this.fileList.findIndex((f) => f.path === path);
    if (idx < 0) return;
    this.pane.resetSelection();
    this.selectedPaths.add(path);
    this.lastSelectedIndex = idx;
    this.scrollIndexIntoView(idx);
    this.updateRowSelectionUI();
    this.updateSelectionToolbar();
  }

  /** Properties of `item`, or of the folder in view when it is left out. */
  async openProperties(item = null) {
    const here = {
      path: this.currentPath,
      name: this.currentPath.split('/').filter(Boolean).pop() || '/',
      is_dir: true,
    };
    const it = item && item.name !== '..' ? item : here;
    const { openProperties } = await import('./fm-properties.js');
    return openProperties(it, {
      canWrite: this.canWrite,
      onShowFolder: (dir, path) => this.showInFolder({ path }),
      onEditPermissions: this.inspector ? () => this.editPermissions(it) : undefined,
    });
  }

  /** The permissions editor of the details panel, on `item`. */
  editPermissions(item) {
    if (!this.inspector) return;
    if (item.path === this.currentPath) {
      // the folder in view: nothing in it stays selected, or the editor opened on that item
      this.pane.resetSelection();
      this.updateRowSelectionUI();
      this.updateSelectionToolbar();
      this.inspector.showFolder(item);
    } else if (!this.selectedPaths.has(item.path)) {
      this.pane.resetSelection();
      this.selectedPaths.add(item.path);
      this.updateRowSelectionUI();
    }
    this.inspector.activeTab = 'permissions';
    this.btnInspectorToggle?.classList.add('active');
    this.inspector.toggle(true);
  }

  /** "New text file" in the New menu: an empty file, named by the person, made here. */
  newTextFile() {
    if (!this.mayWrite()) return;
    const dir = this.currentPath;
    showPromptToast(
      t('fmren.new_file', 'New text file'),
      t('fmren.new_file_ask', 'Name of the new file:'),
      t('fmren.new_file_name', 'New text file.txt'),
      async (name) => {
        const clean = String(name || '').trim();
        if (!clean) return;
        try {
          const res = await api.post('/api/fs/new-file', { dir, name: clean });
          announceChange(res?.dirs || [dir]);
          showToast(t('fmren.new_file_made', 'Made {name}.', { name: res?.name || clean }), 'success');
        } catch (err) {
          showToast(err?.message || String(err), 'error');
        }
      }
    );
  }

  /** Rename several: the selected items, with a preview the server checks first, and Undo. */
  async renameMany() {
    const items = this.fileList.filter((f) => this.selectedPaths.has(f.path) && f.name !== '..');
    if (items.length < 2 || !this.mayWrite()) return null;
    const { openBatchRename } = await import('./fm-batch-rename.js');
    return openBatchRename(items, (dirs) => announceChange(dirs));
  }

  goBack() {
    const prevPath = this.pane.stepBack();
    return prevPath ? this.loadPath(prevPath, true) : Promise.resolve();
  }

  goForward() {
    const nextPath = this.pane.stepForward();
    return nextPath ? this.loadPath(nextPath, true) : Promise.resolve();
  }

  goUp() {
    const outOfImage = imageParent(this.currentPath);
    if (outOfImage) return this.loadPath(outOfImage);
    let parent = this.currentPath.substring(0, this.currentPath.lastIndexOf('/'));
    if (!parent) {
      if (this.currentPath !== '/mnt' && this.currentPath !== '/') parent = '/mnt';
      else parent = this.currentPath;
    }
    return this.loadPath(parent);
  }

  updateNavButtons() {
    if (this.backBtn) this.backBtn.disabled = this.historyIndex <= 0;
    if (this.fwdBtn) this.fwdBtn.disabled = this.historyIndex >= this.history.length - 1;
    if (this.upBtn) this.upBtn.disabled = this.currentPath === '/' || this.currentPath === '';
  }

  handleSearchInput(val) {
    this.searchQuery = (val || '').trim();
    this.lastSearch = this.searchQuery;
    this._serverSearch = null; // typing narrows this folder's list again
    contentBar(this, null);
    narrowBySearch(this);
    this.renderViewport();
    this.liveSearch(); // and the server's results follow a moment later (FM phase 2)
  }

  /** Narrows the shown list to the typed words; items that arrive later join it (applyHidden). */
  applySearchFilter() {
    narrowBySearch(this);
  }

  /**
   * A check for a search answer that arrives later: true while the same tab shows the same folder
   * and no newer search started. A late answer must never fill another folder's list, where
   * Ctrl+A and Delete would act on it.
   * @returns {() => boolean}
   */
  searchTicket() {
    const pane = this.pane;
    const path = this.currentPath;
    const ctl = this.searchAbortController;
    return () =>
      this.pane === pane && this.currentPath === path && this.searchAbortController === ctl && !ctl?.signal?.aborted;
  }

  async executeBackendSearch(query) {
    const q = (query || '').trim();
    clearTimeout(this._liveTimer);
    if (!q && !narrowing(this.pane.filters)) return; // a filter searches without words
    if (this.searchAbortController) {
      this.searchAbortController.abort();
    }
    this.searchAbortController = new AbortController();
    const still = this.searchTicket();
    const useAi = Boolean(this.aiSearchMode || q.startsWith('?') || /^ai:/i.test(q));
    const cleanQ = q.replace(/^(\?|ai:\s*)/i, '').trim() || q;
    this.lastSearch = cleanQ;
    try {
      if (useAi && cleanQ) {
        const aiRes = await api.post(
          '/api/media/search',
          {
            query: cleanQ,
            path_prefix: this.currentPath && this.currentPath !== '/' ? this.currentPath : null,
            limit: 50,
          },
          { signal: this.searchAbortController.signal }
        );
        if (!still()) return; // a late answer for a folder no longer shown
        const items = (aiRes?.results || []).map((r) => ({
          name: r.file_name || (r.file_path ? r.file_path.split('/').pop() : 'file'),
          path: r.file_path,
          is_dir: false,
          size: r.file_size || 0,
          ext: r.ext || '',
          ai_score: r.score,
          ai_excerpt: r.excerpt,
          ai_file_id: r.file_id,
        }));
        this._serverSearch = { q: cleanQ, items, total: items.length };
        contentBar(this, null);
        this.fileList = items;
        this.isSearching = true;
        this.renderViewport(); // the list itself shows the results, or that nothing matched
        if (aiRes?.degraded) {
          showToast(
            t(
              'ai.search_degraded',
              "The AI search model didn't answer, so these results match words only. Try again in a moment."
            ),
            'warning'
          );
        }
        return;
      }
      const res = await this.fetchSearch(q, 0);
      if (!still()) return;
      const items = searchItems(res);
      if (res && items) {
        this._serverSearch = { q, items, total: Number(res.total) || items.length, more: res.more };
        this.fileList = items;
        this.isSearching = true;
        this.renderViewport(); // the list itself shows the results, or that nothing matched
        contentBar(this, res); // ADR 0020: what text search covered
        // PERF-25: a sleeping disk is searched through the AI index only, and a huge walk stops early
        if (res.partial === 'asleep') {
          showToast(
            t('fm.search_partial_asleep', 'A disk here is asleep, so only files the AI index knows about are shown.'),
            'info'
          );
        } else if (res.partial === 'capped') {
          showToast(
            t(
              'fm.search_partial_capped',
              'This folder is very large, so the search stopped early. Search a smaller folder to see everything.'
            ),
            'info'
          );
        }
        if (res.cloud_skipped) {
          showToast(t('cloudf.search_skipped', 'Cloud folders are not searched. Open one and search there.'), 'info');
        }
      }
    } catch (err) {
      if (err.name !== 'AbortError') {
        showToast(t('toast.search_error', 'Search error: {error}', { error: err.message }), 'error');
      }
    }
  }

  /** The search in the box again, after its "Names / Names and text inside" choice changed. */
  searchAgain() {
    const q = /** @type {HTMLInputElement | null} */ (this.searchInput)?.value?.trim();
    if (q) this.executeBackendSearch(q);
  }

  /** One page of a search of this folder and the folders inside it. */
  fetchSearch(q, offset) {
    const url =
      searchUrl({ path: this.currentPath, q, filters: this.pane.filters, offset, limit: SEARCH_PAGE }) +
      matchParam(this);
    return api.get(url, { signal: this.searchAbortController?.signal });
  }

  /**
   * Results as you type: the server is asked a moment after the last letter (two letters at least,
   * or a filter set); one letter only narrows this folder. Kib's search by meaning waits for Enter.
   */
  liveSearch(delay = LIVE_MS) {
    clearTimeout(this._liveTimer);
    this.searchAbortController?.abort(); // an answer to fewer letters is not wanted any more
    const q = String(this.searchInput?.value || '').trim();
    const f = this.pane.filters;
    if (this.aiSearchMode || /^(\?|ai:)/i.test(q)) return;
    if (!q && !narrowing(f)) {
      this.searchAbortController?.abort();
      if (this._serverSearch && !this._serverSearch.recent) {
        this._serverSearch = null;
        this.lastSearch = '';
        narrowBySearch(this);
        this.renderViewport();
      }
      return;
    }
    if (q.length < 2 && !filtersOn(f)) return;
    this._liveTimer = setTimeout(() => this.executeBackendSearch(q), delay);
  }

  /** "Show more" under the search results: the next page joins the list. */
  async searchMore() {
    const found = this._serverSearch;
    if (!found) return;
    const still = this.searchTicket();
    try {
      const res = await this.fetchSearch(found.q, found.items.length);
      if (!still() || this._serverSearch !== found) return;
      const more = searchItems(res) || [];
      found.items = found.items.concat(more);
      found.total = Number(res?.total) || found.total;
      found.more = res?.more;
      if (!more.length) found.total = found.items.length;
      this.fileList = found.items;
      this.renderViewport();
    } catch (err) {
      if (err.name !== 'AbortError')
        showToast(t('toast.search_error', 'Search error: {error}', { error: err.message }), 'error');
    }
  }

  /** The row height of the list as it is drawn now. */
  rowPitch() {
    if (this.viewMode === 'compact') return COMPACT_ROW_HEIGHT;
    return this.windowEl?.classList.contains('fm-cards') ? CARD_ROW_HEIGHT : ROW_HEIGHT;
  }

  scrollIndexIntoView(idx) {
    if (!this.viewport || idx < 0) return;
    if (this.viewMode === 'icon') {
      const targetItem = this.fileList[idx];
      if (targetItem) {
        const card = this.viewport.querySelector(`.fm-grid-card[data-path="${CSS.escape(targetItem.path)}"]`);
        if (card && typeof card.scrollIntoView === 'function') {
          card.scrollIntoView({ block: 'nearest' });
          return;
        }
      }
    }
    const pitch = this.rowPitch();
    const targetScroll = idx * pitch;
    const currentScroll = this.viewport.scrollTop;
    const viewportHeight = this.viewport.clientHeight || 400;

    if (targetScroll < currentScroll) {
      this.viewport.scrollTop = targetScroll;
    } else if (targetScroll + pitch > currentScroll + viewportHeight) {
      this.viewport.scrollTop = targetScroll + pitch - viewportHeight;
    }
  }

  /** The view, sort and hidden-files switch as the person's preference (SET-28 Files 4). */
  filesView() {
    return { view: this.viewMode, sort: this.currentSortBy, sort_dir: this.currentSortDir, hidden: this.showHidden };
  }

  /** Lists the folder's entries again, with or without the hidden files. */
  applyHidden() {
    const shown = visibleEntries(this.allEntries, this.showHidden);
    this.hiddenCount = (this.showHidden ? 0 : this._serverHidden || 0) + shown.hidden;
    this.fileList = [...shown.list];
    this.applySorting();
    this.rawFileList = [...this.fileList];
    if (this._serverSearch) this.fileList = this._serverSearch.items; // server results stay on screen
    else this.applySearchFilter(); // a search running here also finds items that arrive later
  }

  toggleHidden() {
    this.showHidden = !this.showHidden;
    saveFilesView(this.filesView());
    if (this.btnHidden) {
      this.btnHidden.classList.toggle('active', this.showHidden);
      this.btnHidden.setAttribute('aria-pressed', this.showHidden ? 'true' : 'false');
    }
    this.followHidden();
    // every open window follows: it is the person's setting, kept with their account
    for (const inst of _fmInstances.values()) {
      if (inst === this || inst.showHidden === this.showHidden || !inst.isAlive()) continue;
      inst.showHidden = this.showHidden;
      inst.btnHidden?.classList.toggle('active', inst.showHidden);
      inst.btnHidden?.setAttribute('aria-pressed', inst.showHidden ? 'true' : 'false');
      inst.followHidden();
    }
  }

  /** After the switch: hiding is done here at once; showing reads the folder again, since the
   * server left the hidden items out of the listing. */
  followHidden() {
    this.applyHidden();
    this.renderViewport();
    if (this.showHidden && this._serverHidden && this.currentPath) this.refresh({ background: true });
  }

  setViewMode(mode) {
    if (this.viewMode === mode) return;
    this.viewMode = mode;
    saveFilesView(this.filesView());

    if (this.windowEl) {
      this.windowEl.classList.toggle('fm-mode-icon', mode === 'icon');
      this.windowEl.classList.toggle('fm-mode-compact', mode === 'compact');
    }
    if (this.btnViewList) {
      this.btnViewList.classList.toggle('active', mode === 'list');
    }
    if (this.btnViewCompact) {
      this.btnViewCompact.classList.toggle('active', mode === 'compact');
    }
    if (this.btnViewIcon) {
      this.btnViewIcon.classList.toggle('active', mode === 'icon');
    }
    this.windowEl?.classList.toggle('fm-mode-column', mode === 'column');
    this.btnViewColumn?.classList.toggle('active', mode === 'column');

    // Synchronize view mode across all open FM instances
    for (const inst of _fmInstances.values()) {
      if (inst !== this && inst.viewMode !== mode) {
        inst.viewMode = mode;
        if (inst.windowEl) {
          inst.windowEl.classList.toggle('fm-mode-icon', mode === 'icon');
          inst.windowEl.classList.toggle('fm-mode-compact', mode === 'compact');
        }
        if (inst.btnViewList) inst.btnViewList.classList.toggle('active', mode === 'list');
        if (inst.btnViewCompact) inst.btnViewCompact.classList.toggle('active', mode === 'compact');
        if (inst.btnViewIcon) inst.btnViewIcon.classList.toggle('active', mode === 'icon');
        inst.windowEl?.classList.toggle('fm-mode-column', mode === 'column');
        inst.btnViewColumn?.classList.toggle('active', mode === 'column');
        inst.renderViewport();
      }
    }

    this.renderViewport();
    this.ensureFocus();
  }

  getGridColumnCount() {
    if (this.viewMode !== 'icon' || !this.viewport) return 1;
    const cards = this.viewport.querySelectorAll('.fm-grid-card');
    if (cards.length >= 2) {
      const firstTop = cards[0].offsetTop;
      for (let i = 1; i < cards.length; i++) {
        if (cards[i].offsetTop > firstTop) {
          return i;
        }
      }
      return cards.length;
    }
    return 1;
  }

  updateSelectionToolbar() {
    if (!this.selectionBar || !this.selectedCount) return;
    const count = this.selectedPaths.size;
    if (count > 0) {
      this.selectionBar.style.display = 'flex';
      let totalBytes = 0;
      this.fileList.forEach((f) => {
        if (this.selectedPaths.has(f.path) && !f.is_dir && typeof f.size === 'number') {
          totalBytes += f.size;
        }
      });
      const label = t('fm.selected_count', '{count} selected', { count: count });
      this.selectedCount.innerHTML =
        escapeHtml(label) +
        (totalBytes > 0 ? `<span class="fm-sel-size"> · ${escapeHtml(formatBytes(totalBytes))}</span>` : '');
      // in the Recycle Bin the bar offers Restore and "Delete for good", and nothing a deleted item can't do
      const inBin = Boolean(this._inBin);
      const readOnly = this.canWrite === false; // a share the person may only read: no Move or Delete
      this.bulkRestoreBtn?.toggleAttribute('hidden', !inBin);
      this.bulkZipBtn?.toggleAttribute('hidden', inBin);
      this.bulkMoveBtn?.toggleAttribute('hidden', inBin || readOnly);
      this.bulkDeleteBtn?.toggleAttribute('hidden', readOnly);
      // a share link is for one item; kids and guests make none
      if (this.bulkShareBtn) this.bulkShareBtn.hidden = inBin || count !== 1 || !canMakeLinks();
      if (this.bulkDeleteBtn) {
        const del = inBin
          ? t('fm.delete_for_good', 'Delete for good')
          : count > 1
            ? t('fm.bulk_delete', 'Delete ({count})', { count: count })
            : t('fm.delete', 'Delete');
        const label = this.bulkDeleteBtn.querySelector('.fm-sel-label');
        if (label) label.textContent = inBin ? del : t('fm.delete', 'Delete');
        this.bulkDeleteBtn.title = del;
        this.bulkDeleteBtn.setAttribute('aria-label', del);
      }
    } else {
      this.selectionBar.style.display = 'none';
    }
  }

  updateRowSelectionUI() {
    if (!this.viewport) return;
    const items = this.viewport.querySelectorAll('.fm-row, .fm-grid-card');
    items.forEach((r) => {
      const p = r.dataset.path;
      const isSel = Boolean(p && this.selectedPaths.has(p));
      if (isSel) {
        r.classList.add('selected');
        r.setAttribute('tabindex', '0');
        r.setAttribute('aria-selected', 'true');
      } else {
        r.classList.remove('selected');
        r.setAttribute('tabindex', '-1');
        r.setAttribute('aria-selected', 'false');
      }
      const chk = r.querySelector('.fm-row-checkbox, .fm-card-checkbox');
      if (chk) chk.checked = isSel;

      if (_clipboard && _clipboard.action === 'move' && _clipboard.items && _clipboard.items.includes(p)) {
        r.classList.add('fm-cut-pending');
      } else {
        r.classList.remove('fm-cut-pending');
      }
    });

    if (this.selectAllCheckbox) {
      const selectableFiles = this.fileList.filter((f) => f.name !== '..');
      const totalSelectable = selectableFiles.length;
      const count = this.selectedPaths.size;
      if (totalSelectable > 0 && count === totalSelectable) {
        this.selectAllCheckbox.checked = true;
        this.selectAllCheckbox.indeterminate = false;
      } else if (count > 0) {
        this.selectAllCheckbox.checked = false;
        this.selectAllCheckbox.indeterminate = true;
      } else {
        this.selectAllCheckbox.checked = false;
        this.selectAllCheckbox.indeterminate = false;
      }
    }
    if (this.inspector && this.inspector.isVisible) {
      this.inspector.update();
    }
    if (this.viewMode === 'column') columnsSelectionChanged(this);
    (this.host || this).previewPane?.show(this);
  }

  renderBreadcrumbs() {
    renderCrumbs(this); // buttons with a › between them; each › opens the folders inside (fm-breadcrumbs.js)
    if (!this._crumbObserver && this.breadcrumbs && typeof ResizeObserver !== 'undefined') {
      let lastWidth = 0;
      this._crumbObserver = new ResizeObserver(() => {
        const w = this.breadcrumbs?.clientWidth || 0;
        if (w !== lastWidth) {
          lastWidth = w;
          this._fitBreadcrumbs?.();
        }
      });
      this._crumbObserver.observe(this.breadcrumbs);
    }
  }

  /**
   * A drop onto a folder (the list, a folder row, a crumb of the path): items dragged from a File
   * Explorer window move or copy there; files and folders from the computer upload. Dropped text is
   * never read as paths to move, and a drag that ended is never replayed.
   * @param {DragEvent} e
   * @param {string} destPath
   */
  async dropOnto(e, destPath) {
    const target = String(destPath || '').replace(/\/+$/, '') || '/';
    const payload = readDropPayload(e);
    if (payload) {
      setLiveDrag(null);
      if (target === this.currentPath && !this.mayWrite()) return;
      const action = e.altKey ? 'copy' : payload.action || 'move';
      await executeTransferWithConflictCheck(payload.paths, target, action);
      return;
    }
    const dt = e.dataTransfer;
    if (!dt || !Array.from(dt.types || ['Files']).includes('Files')) return; // text and the like: nothing to do
    if (target === this.currentPath && !this.mayWrite()) return;
    if (dt.items && dt.items.length > 0) {
      const entries = await extractDataTransferEntries(dt);
      if (entries && entries.length > 0) {
        await this.uploadExtractedEntries(entries, target);
        return;
      }
    }
    if (dt.files && dt.files.length > 0) await this.uploadFiles(dt.files, target);
  }

  /** Desktop Quick Locations: a keyboard-friendly menu anchored under the button. */
  showLocationsMenu(anchorEl, places) {
    const old = document.getElementById('fm-locations-menu');
    if (old) {
      old._close?.();
      if (old._anchor === anchorEl) return; // a second click closes it
    }
    const menu = document.createElement('div');
    menu.id = 'fm-locations-menu';
    menu.className = 'fm-loc-menu';
    menu.setAttribute('role', 'menu');
    menu.setAttribute('aria-label', t('fm.quick_locations', 'Quick locations'));
    menu.setAttribute('data-i18n-aria-label', 'fm.quick_locations');
    // Only the closest place is the current one (/mnt/user/appdata, not also /mnt/user)
    const currentPath = closestPath(
      places.filter((pl) => !pl.action).map((pl) => pl.path),
      this.currentPath
    );
    menu.innerHTML = places
      .map((pl, i) => {
        const current = !pl.action && pl.path === currentPath;
        const sep =
          (pl.favorite && !places[i - 1]?.favorite) || (pl.action && i > 0)
            ? '<div class="fm-loc-sep" role="separator"></div>'
            : '';
        return `${sep}<button type="button" class="fm-loc-item${current ? ' is-current' : ''}${pl.action ? ' is-action' : ''}" role="menuitem" data-idx="${i}" title="${escapeHtml(pl.path)}">
        <span class="fm-loc-icon" aria-hidden="true">${pl.icon}</span>
        <span class="fm-loc-text"><span class="fm-loc-name">${escapeHtml(pl.name)}</span>${pl.action ? '' : `<span class="fm-loc-path">${escapeHtml(pl.path)}</span>`}</span>
        ${current ? '<span class="fm-loc-check" aria-hidden="true">✓</span>' : ''}
      </button>`;
      })
      .join('');
    document.body.appendChild(menu);
    menu._anchor = anchorEl;
    anchorEl.setAttribute('aria-expanded', 'true');

    const r = anchorEl.getBoundingClientRect();
    const w = menu.offsetWidth;
    const h = menu.offsetHeight;
    menu.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - w - 8))}px`;
    menu.style.top = `${r.bottom + 6 + h > window.innerHeight - 8 ? Math.max(8, r.top - h - 6) : r.bottom + 6}px`;

    const items = Array.from(menu.querySelectorAll('.fm-loc-item'));
    const close = (refocus = false) => {
      document.removeEventListener('pointerdown', onOutside, true);
      document.removeEventListener('keydown', onKey, true);
      window.removeEventListener('resize', onResize);
      window.removeEventListener('blur', onResize);
      anchorEl.setAttribute('aria-expanded', 'false');
      menu.remove();
      if (refocus) anchorEl.focus();
    };
    const onOutside = (ev) => {
      if (!menu.contains(ev.target) && ev.target !== anchorEl) close();
    };
    const onResize = () => close();
    const onKey = (ev) => {
      const i = items.indexOf(/** @type {HTMLElement} */ (document.activeElement));
      if (ev.key === 'Escape') {
        ev.preventDefault();
        ev.stopPropagation();
        close(true);
      } else if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
        ev.preventDefault();
        const step = ev.key === 'ArrowDown' ? 1 : -1;
        items[(i + step + items.length) % items.length]?.focus();
      } else if (ev.key === 'Home' || ev.key === 'End') {
        ev.preventDefault();
        (ev.key === 'Home' ? items[0] : items[items.length - 1])?.focus();
      } else if ((ev.key === 'Enter' || ev.key === ' ') && i >= 0) {
        // The explorer has its own Enter shortcut; the menu takes the key first
        ev.preventDefault();
        ev.stopPropagation();
        items[i].click();
      } else if (ev.key === 'Tab') {
        close();
      }
    };
    menu._close = () => close();
    menu.addEventListener('click', (ev) => {
      const item = ev.target instanceof Element ? ev.target.closest('.fm-loc-item') : null;
      if (!item) return;
      const pl = places[Number(item.dataset.idx)];
      close();
      if (pl?.action) pl.action();
      else if (pl) this.loadPath(pl.path);
    });
    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onKey, true);
    window.addEventListener('resize', onResize);
    window.addEventListener('blur', onResize);
    (menu.querySelector('.is-current') || items[0])?.focus({ preventScroll: true });
  }

  /**
   * Lists a folder.
   * @param {string} path
   * @param {boolean} [isNavigatingHistory] Back or Forward: the history is not extended
   * @param {boolean} [keepSelection] keep what is selected when it is still there
   * @param {{ background?: boolean, keepView?: boolean, fresh?: boolean, scrollTo?: number }} [opts] `keepView` keeps the
   *   scroll and a search (a refresh); `background` is a refresh nobody asked for: it never asks to
   *   wake a disk and never shows an error, it leaves the list as it was; `fresh` reads the folder
   *   again rather than the server's copy of it (the Refresh button: a change made over the network);
   *   `scrollTo` puts the list back at a saved scroll position (a tab coming back)
   */
  async loadPath(path, isNavigatingHistory = false, keepSelection = false, opts = {}) {
    const background = Boolean(opts.background);
    const keepView = Boolean(opts.keepView);
    if (this.abortController) {
      try {
        this.abortController.abort();
      } catch (_) {}
    }
    this.abortController = new AbortController();
    if (!keepView) {
      // another folder: a search or Recent still on its way belongs to the one being left
      clearTimeout(this._liveTimer);
      this.searchAbortController?.abort();
    }
    const sig = this.abortController.signal;
    const scrollBefore = keepView && this.viewport ? (opts.scrollTo ?? this.viewport.scrollTop) : 0;
    const order = `${listingQuery(this)}${opts.fresh ? '&fresh=1' : ''}`;

    try {
      this._lastLoadTs = Date.now();
      const res = isImagePath(path)
        ? await imageListing(path, { signal: sig, background }) // inside a disc image (ADR 0022)
        : await api.get(
            `/api/browse?path=${encodeURIComponent(path)}&dirs_only=0&limit=200&offset=0${order}`,
            background ? { signal: sig, _confirmRetry: true } : { signal: sig }
          );
      const samePlace = res.current === this.currentPath;
      this.currentPath = res.current;
      labelsAfterListing(res);
      if (!res.disc_image) marksAfterListing(res); // how far the person got in this folder's videos
      if (!res.disc_image) prefetchThumbs(res);
      rememberFolder(this.currentPath);
      if (this.windowEl) this.windowEl.dataset.fmPath = this.currentPath;
      if (!isNavigatingHistory) this.pane.visit(this.currentPath);
      this.updateNavButtons();
      this.fillRoots(res);

      const retain = Boolean((this._retainingRefresh || keepSelection) && samePlace && this.selectedPaths.size > 0);
      this._retainingRefresh = false;
      this.allEntries = res.dirs || [];
      this.total = typeof res.total === 'number' ? res.total : this.allEntries.length;
      // hidden items the server left out (hidden=0) and counted, for "Show hidden items (N)"
      this._serverHidden = typeof res.hidden_count === 'number' ? res.hidden_count : 0;
      // what is selected stays until the whole folder is read (it was kept only within the first 200)
      if (retain && this.total <= this.allEntries.length) this.pane.keepListedSelection();
      else if (!retain) this.pane.resetSelection();
      // the server says whether this person may change things here; an older server says nothing
      this.canWrite = typeof res.can_write === 'boolean' ? res.can_write : null;
      this.remote = res.remote || null; // a cloud folder or server: where deletes go (ADR 0021)

      if (this.pathInput) this.pathInput.value = this.currentPath;
      this._inBin = Boolean(res.recycle_bin);
      this.windowEl?.classList.toggle('fm-in-bin', this._inBin);
      binColumns(this, this._inBin); // "From" and "Deleted" in the Recycle Bin (NUX-17)
      binBar(this, this._inBin, () => this.loadPath(this.currentPath, true), {
        rules: res.bin_rules,
        soon: res.leaving_soon,
      });
      partBar(this, res, (whole) => this.loadPath(whole)); // a pool's part of a shared folder (Unraid)
      ownVersionsBar(this, res, () => import('./snapshot-browser.js').then((m) => m.openOwnVersions())); // E3
      imageBar(this, res); // inside a disc image: read-only (ADR 0022)
      if (res.recycle_bin && res.bins_asleep > 0 && this._binsAsleepShown !== res.bins_asleep && !background) {
        this._binsAsleepShown = res.bins_asleep;
        showToast(
          t(
            'fm.bins_asleep',
            '{count, plural, one {# Recycle Bin is} other {# Recycle Bins are}} on a sleeping disk and not shown, so the disk stays asleep. They appear once it wakes.',
            { count: res.bins_asleep }
          ),
          'info'
        );
      }

      // Update folder title in header
      if (this.titleFolderSpan) {
        const folderName = this.currentPath.split('/').filter(Boolean).pop();
        this.titleFolderSpan.textContent = folderName ? `— ${shownFolderName(folderName)}` : '';
      }

      // Update DockManager title
      if (window.DockManager && window.DockManager.windows[this.dockId]) {
        window.DockManager.windows[this.dockId].title = this.getTitle();
        window.DockManager.render();
      }

      this.renderBreadcrumbs();

      // a refresh keeps a search; a new folder starts without one
      if (!(keepView && samePlace)) {
        clearTimeout(this._liveTimer);
        this.searchAbortController?.abort();
        if (this.searchInput) this.searchInput.value = '';
        this.searchQuery = '';
        this.isSearching = false;
        this._serverSearch = null;
        contentBar(this, null);
        this.pane.filters = noFilters();
        this.filterBar?.replaceChildren();
        showFilterBar(this);
        placeNote(this, null);
      }
      // One sort for a click on a header and for every refresh (SET-05)
      this.applyHidden(); // hidden files only when the person asked for them (Files decision 8)
      this.updateSortHeaderUI();
      this.applyWriteAccess();
      this.updateSelectionToolbar();

      if (this.spacer) this.spacer.style.height = this.fileList.length * this.rowPitch() + 'px';
      this.streamRest(res, sig, retain);
      if (this.viewport) this.viewport.scrollTop = keepView && samePlace ? scrollBefore : 0;
      if (this.sidebarTree) {
        this.sidebarTree.updateActive(this.currentPath);
      }
      if (this.inspector && this.inspector.isVisible) {
        this.inspector.update();
      }
      this.renderViewport();
      followFolder(this); // ADR 0019: the window hears when this folder changes
      renderTabs(this); // the tab says the folder; kept for after a reload
      saveTabsSoon(this);
    } catch (err) {
      if (err?.name === 'AbortError' || background) return; // a refresh in the background stays quiet
      if (err?.error === 'cancelled' && err?.status === 428) {
        this.showAsleep(path, isNavigatingHistory, keepSelection); // not woken: say so, offer to (folder.wake)
        return;
      }
      this.showLoadFailed(path, (isImagePath(path) && imageFailReason(err)) || loadFailReason(err));
    }
  }

  /** The folder suggestions of the path box, from the places the server lists. */
  fillRoots(res) {
    if (!res.roots || !Array.isArray(res.roots)) return;
    window._fmRoots = res.roots;
    const datalist = this.windowEl?.querySelector('datalist');
    if (datalist && datalist.dataset.populated !== res.roots.join(',')) {
      datalist.dataset.populated = res.roots.join(',');
      datalist.replaceChildren(
        ...[...res.roots, `${res.current}/.RecycleBin`].map((v) => {
          const opt = document.createElement('option');
          opt.value = v;
          return opt;
        })
      );
    }
  }

  /**
   * Reads the rest of a large folder page by page after the first one is on screen. The list is
   * sorted and drawn again at most every half second, not after every page; a search running here
   * finds the new items too.
   */
  streamRest(res, sig, retain) {
    if (!(typeof res.total === 'number' && res.total > this.allEntries.length)) return;
    const expectedPath = this.currentPath;
    const order = listingQuery(this); // the same view as the first page, or the offsets don't match
    (async () => {
      let nextOffset = this.allEntries.length;
      let shownAt = Date.now();
      while (nextOffset < res.total && !sig.aborted && this.currentPath === expectedPath) {
        let page;
        try {
          page = await api.get(
            `/api/browse?path=${encodeURIComponent(expectedPath)}&dirs_only=0&limit=${PAGE}&offset=${nextOffset}${order}`,
            { signal: sig, _confirmRetry: true }
          );
        } catch {
          break;
        }
        const more = Array.isArray(page?.dirs) ? page.dirs : [];
        if (!more.length || sig.aborted || this.currentPath !== expectedPath) break;
        this.allEntries = this.allEntries.concat(more);
        nextOffset += more.length;
        const last = nextOffset >= res.total;
        if (last || Date.now() - shownAt > 500) {
          shownAt = Date.now();
          if (last && retain) this.pane.keepListedSelection();
          this.applyHidden();
          this.scheduleRender();
          if (last) this.updateSelectionToolbar();
        }
      }
    })();
  }

  /**
   * Reloads the folder where the list is: the scroll, the selection and a search stay. A
   * `background` refresh (a change made elsewhere) never asks to wake a disk.
   */
  refresh({ background = false } = {}) {
    if (!this.isAlive()) return Promise.resolve();
    this._retainingRefresh = true;
    return this.loadPath(this.currentPath, true, true, { background, keepView: true, fresh: !background });
  }

  /** False, with a word to the person, where they may only read; true otherwise (or not known). */
  mayWrite() {
    if (this.canWrite !== false) return true;
    showToast(t('fmw.read_only', 'You can open and download here, but not change anything.'), 'info');
    return false;
  }

  /** Greys out what changes the folder where the person may only read, with the reason on hover. */
  applyWriteAccess() {
    const ro = this.canWrite === false;
    this.windowEl?.classList.toggle('fm-read-only', ro);
    const why = t('fmw.read_only_short', 'You can only read this folder');
    for (const btn of [this.uploadBtn, this.newFolderBtn, this.mobileFab]) {
      if (!btn) continue;
      btn.disabled = ro;
      btn.setAttribute('aria-disabled', ro ? 'true' : 'false');
      if (ro) btn.title = why;
      else if (btn.getAttribute('aria-label')) btn.title = btn.getAttribute('aria-label');
    }
  }

  /** Draws the list at the next frame, once however often it is asked. */
  scheduleRender() {
    if (this._renderQueued) return;
    this._renderQueued = true;
    const run = () => {
      this._renderQueued = false;
      this.renderViewport();
    };
    if (typeof requestAnimationFrame === 'function') requestAnimationFrame(run);
    else setTimeout(run, 16);
  }

  /** The folder couldn't be opened: say why in the list, with Try again and Back (SET-28). The
   *  old folder stayed on screen under a pop-up, as if nothing had happened. */
  showLoadFailed(path, reason) {
    const list = /** @type {HTMLElement | null} */ (this.list);
    if (!list) return;
    const input = /** @type {HTMLInputElement | null} */ (this.pathInput);
    if (input) input.value = path;
    this.fileList = [];
    this.pane.resetSelection(); // nothing of the folder before stays selected, out of sight
    this.updateSelectionToolbar();
    const spacer = /** @type {HTMLElement | null} */ (this.spacer);
    if (spacer) spacer.style.height = '0px';
    list.style.transform = 'none';
    const box = document.createElement('div');
    box.className = 'fm-asleep fm-load-failed';
    box.setAttribute('role', 'alert');
    const text = document.createElement('p');
    text.textContent = t('fm.cant_open', "This folder couldn't be opened: {reason}", { reason });
    const again = document.createElement('button');
    again.type = 'button';
    again.className = 'btn-pill-toggle';
    again.textContent = t('fm.try_again', 'Try again');
    again.addEventListener('click', () => this.loadPath(path));
    box.append(text, again);
    if (this.currentPath && this.currentPath !== path) {
      const back = document.createElement('button');
      back.type = 'button';
      back.className = 'btn-pill-toggle';
      back.textContent = t('fm.back_to', 'Back to {name}', {
        name: this.currentPath.split('/').filter(Boolean).pop() || '/',
      });
      back.addEventListener('click', () => this.loadPath(this.currentPath));
      box.append(back);
    }
    list.setAttribute('role', 'grid');
    list.replaceChildren(gridMessage(box)); // a grid holds rows, also for its alert (axe, CI 18 Nov)
  }

  /** The folder wasn't opened because its disk is asleep and the person said no to waking it. */
  showAsleep(path, isNavigatingHistory = false, keepSelection = false) {
    const input = /** @type {HTMLInputElement | null} */ (this.pathInput);
    if (input) input.value = path;
    const list = /** @type {HTMLElement | null} */ (this.list);
    if (!list) return;
    this.fileList = [];
    const spacer = /** @type {HTMLElement | null} */ (this.spacer);
    if (spacer) spacer.style.height = '0px';
    list.style.transform = 'none';
    const box = document.createElement('div');
    box.className = 'fm-asleep';
    box.setAttribute('role', 'status');
    const text = document.createElement('p');
    text.textContent = t('fm.asleep', "This folder's disk is asleep, so it wasn't opened.");
    const wake = document.createElement('button');
    wake.type = 'button';
    wake.className = 'btn-pill-toggle';
    wake.textContent = t('fm.wake_open', 'Wake it and open');
    wake.addEventListener('click', () => this.loadPath(path, isNavigatingHistory, keepSelection));
    box.append(text, wake);
    list.setAttribute('role', 'grid');
    list.replaceChildren(gridMessage(box));
  }

  renderViewport() {
    if (!this.viewport || !this.list) return;
    this.windowEl?.classList.toggle('fm-cards', isPhoneCards(this.windowEl));
    // column view on a wide enough desktop window; a search shows its hits as a list (ADR 0022)
    const columns = this.viewMode === 'column' && !this.isSearching && columnsFit(this);
    this.windowEl?.classList.toggle('fm-mcols-on', columns);
    if (columns) {
      renderColumns(this);
      return;
    }
    if (this.list.dataset.mode === 'columns') this.list.replaceChildren();

    // a search with no hit says so, with a way out; only the parent row left is no hit either (SET-28)
    if (this.isSearching && !this.fileList.some((f) => f.name !== '..')) {
      const spacer = /** @type {HTMLElement | null} */ (this.spacer);
      const list = /** @type {HTMLElement} */ (this.list);
      if (spacer) spacer.style.height = '0px';
      list.style.transform = 'none';
      const box = document.createElement('div');
      box.className = 'fmx-fs13-muted-center fm-no-match';
      box.setAttribute('role', 'status');
      const p = document.createElement('p');
      const words = this.lastSearch || this.searchQuery || '';
      const recent = Boolean(this._serverSearch?.recent);
      if (recent) p.textContent = t('fmrec.empty', 'Nothing yet: files you open, upload or change show up here.');
      else if (words) p.textContent = t('fm.no_match', 'Nothing here matches "{q}".', { q: words });
      else p.textContent = t('fmsrch.no_match', 'Nothing matches these filters.');
      const clear = document.createElement('button');
      clear.type = 'button';
      clear.className = 'btn-pill-toggle';
      clear.textContent = recent
        ? t('fm.back_to', 'Back to {name}', { name: this.currentPath.split('/').filter(Boolean).pop() || '/' })
        : t('fm.clear_search', 'Clear the search');
      clear.addEventListener('click', () => {
        if (recent) {
          this.endRecent();
          return;
        }
        const input = /** @type {HTMLInputElement | null} */ (this.searchInput);
        if (input) input.value = '';
        if (this.pane && filtersOn(this.pane.filters)) {
          this.pane.filters = noFilters(); // the filters go with the words
          this.filterBar?.replaceChildren();
        }
        this.handleSearchInput('');
        if (this.pane) showFilterBar(this);
      });
      box.append(p, clear);
      gridRole(list, 0);
      list.dataset.mode = 'message';
      list.replaceChildren(gridMessage(box));
      return;
    }
    if (this.fileList.length === 0) {
      if (this.spacer) this.spacer.style.height = '0px';
      this.list.style.transform = 'none';
      // a grid also when it holds one sentence: the row needs its grid (axe, 18 Nov)
      gridRole(this.list, 0);
      this.list.dataset.mode = 'message';
      const note = document.createElement('div');
      note.className = 'fmx-fs13-muted-center';
      note.textContent = t('fm.empty_folder', 'This folder is empty.');
      this.list.replaceChildren(gridMessage(note));
      return;
    }

    if (this.viewMode === 'icon') {
      this.renderCards();
      return;
    }
    this.renderRows();
  }

  /** Icon view: the cards in view, built again on each draw (their number is small). */
  renderCards() {
    const count = this.fileList.length;
    const cellWidth = 110;
    const cellHeight = 120;
    const gap = 12;
    const viewportWidth = this.viewport.clientWidth || 800;
    const clientHeight = this.viewport.clientHeight || 600;
    const columns = Math.max(1, Math.floor((viewportWidth + gap) / (cellWidth + gap)));
    const totalRows = Math.ceil(count / columns);
    const rowPitch = cellHeight + gap;
    if (this.spacer) {
      this.spacer.style.height = `${totalRows * rowPitch}px`;
      this.spacer.style.display = 'block';
    }
    const scrollTop = this.viewport.scrollTop || 0;
    const startRow = Math.max(0, Math.floor(scrollTop / rowPitch) - BUFFER);
    const endRow = Math.min(totalRows, Math.ceil((scrollTop + clientHeight) / rowPitch) + BUFFER);
    const startIndex = startRow * columns;
    const endIndex = Math.min(count, endRow * columns);

    this.list.style.transform = `translateY(${startRow * rowPitch}px)`;
    gridRole(this.list, count);
    this.list.setAttribute('aria-label', t('fm.grid_label', 'Files in this folder'));
    this.list.setAttribute('data-i18n-aria-label', 'fm.grid_label');
    this.list.dataset.mode = 'cards';
    const cards = [];
    for (let i = startIndex; i < endIndex; i++) cards.push(this.cardFor(this.fileList[i], i));
    this.list.replaceChildren(...cards);
    this.askFolderSizes(startIndex, endIndex);
  }

  /** One card of the icon view. */
  cardFor(file, i) {
    const card = document.createElement('div');
    card.className = 'fm-grid-card';
    card.dataset.path = file.path;
    markLabel(card, file.path);
    card.dataset.name = file.name;
    card.dataset.index = String(i);
    card.setAttribute('role', 'row');
    card.setAttribute('aria-rowindex', String(i + 1));
    const isCardSelected = this.selectedPaths.has(file.path);
    card.setAttribute('tabindex', isCardSelected ? '0' : '-1');
    card.setAttribute('aria-selected', isCardSelected ? 'true' : 'false');
    if (isCardSelected) card.classList.add('selected');
    if (isCut(file.path)) card.classList.add('fm-cut-pending');
    const up = file.name === '..';
    let preview;
    if (up) preview = raw(ICONS.upBig);
    else if (file.is_dir) preview = raw(ICONS.folderBig);
    else if (thumbKind(file.name) && !file.in_image) {
      const isVideo = thumbKind(file.name) === 'video';
      preview = html`<img src="${thumbUrl(file.path, file.mtime)}" class="fm-thumb-img" loading="lazy" decoding="async" alt="${file.name}" data-img-fallback="hide-show-next:flex" /><div class="fm-fallback-img-icon fm-start-hidden">${raw(ICONS.fileBig)}</div>${isVideo ? raw('<span class="fm-thumb-play" aria-hidden="true"><svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor"><path d="M8 5v14l11-7z"/></svg></span>') : ''}${isVideo ? raw(watchMark(file.path)) : ''}`;
    } else preview = raw(ICONS.fileBig);
    const meta = up
      ? ''
      : file.is_dir
        ? this.folderSizeText(file).text || t('fm.kind_folder', 'Folder')
        : formatBytes(file.size);
    // One grid cell per card (a row of the grid); display: contents keeps the card's layout
    card.innerHTML = html`<div class="fm-card-cell" role="gridcell">
        ${up ? '' : html`<input type="checkbox" class="fm-checkbox fm-card-checkbox" ${raw(isCardSelected ? 'checked' : '')} data-path="${file.path}" aria-label="${t('fmw.select_named', 'Select {name}', { name: file.name })}" title="${t('ui.select_item', 'Select item')}" data-i18n-title="ui.select_item" />`}
        <div class="fm-card-preview">${preview}</div>
        <div class="fm-card-info">
          <div class="fm-card-name" title="${file.name}">${file.name}</div>
          <div class="fm-card-meta">${meta}</div>
        </div>
        <div class="fm-card-actions">${up ? '' : this.moreButton(file)}</div>
      </div>`;
    if (!up) card.setAttribute('draggable', 'true');
    return card;
  }

  /** The one "···" button of a row or card: the same menu as a right-click, with a name a screen reader says. */
  moreButton(file) {
    return html`<button type="button" class="fm-act-btn fm-act-more" data-act="more" data-path="${file.path}" title="${t('ui.more_actions', 'More actions')}" data-i18n-title="ui.more_actions" aria-label="${t('fmw.more_for', 'More actions for {name}', { name: file.name })}"><span aria-hidden="true">···</span></button>`;
  }

  /** A folder's size as the list shows it: a size, "Asleep", or nothing yet. */
  folderSizeText(file) {
    const known = folderSize(file.path);
    if (!known) return { text: '', title: '', key: '' };
    if (known.state === 'ok') return { text: formatBytes(known.bytes || 0), title: '', key: `ok${known.bytes}` };
    if (known.state === 'asleep')
      return {
        text: t('fmw.size_asleep', 'Asleep'),
        title: t('fmw.size_asleep_hint', "Its disk is asleep, so it wasn't counted"),
        key: 'asleep',
      };
    if (known.state === 'pending') return { text: '…', title: t('fm.counting', 'Counting…'), key: 'pending' };
    if (known.state === 'too_big')
      return {
        text: t('fmw.size_big', 'Very large'),
        title: t('fmw.size_big_hint', 'Too many items to count'),
        key: 'big',
      };
    return { text: '', title: '', key: known.state };
  }

  /** Asks for the sizes of the folders in rows `from`..`to` (those in view), on awake disks only. */
  askFolderSizes(from, to) {
    if (this._inBin || isImagePath(this.currentPath)) return;
    const want = [];
    for (let i = from; i < to; i++) {
      const f = this.fileList[i];
      if (f && f.is_dir && f.name !== '..' && !f._found) want.push(f.path);
    }
    if (want.length) wantFolderSizes(want, () => this.scheduleRender());
  }

  /** Where a search result lives, from the folder searched ("Photos/2024"). */
  foundIn(file) {
    const dir = String(file.dir || file.path.slice(0, file.path.lastIndexOf('/')) || '/');
    const here = this.currentPath.replace(/\/+$/, '');
    if (dir === here) return t('fmw.found_here', 'This folder');
    return dir.startsWith(`${here}/`) ? dir.slice(here.length + 1) : dir;
  }

  /**
   * List and compact view: only the rows in view exist, and they are reused from one draw to the
   * next. A row is rebuilt only when what it shows changed; selecting changes its classes only.
   */
  renderRows() {
    const pitch = this.rowPitch();
    const count = this.fileList.length;
    if (this.spacer) this.spacer.style.height = `${count * pitch}px`;
    const scrollTop = this.viewport.scrollTop || 0;
    const viewportHeight = this.viewport.clientHeight || 400;
    const startIndex = Math.max(0, Math.floor(scrollTop / pitch) - BUFFER);
    const endIndex = Math.min(count, Math.ceil((scrollTop + viewportHeight) / pitch) + BUFFER);
    const showMore = this.showMoreRow();
    this.list.style.transform = `translateY(${startIndex * pitch}px)`;
    gridRole(this.list, count + (showMore ? 1 : 0));
    if (this.list.dataset.mode !== 'rows') {
      this.list.replaceChildren();
      this.list.dataset.mode = 'rows';
    }
    const want = endIndex - startIndex;
    const rows = /** @type {HTMLElement[]} */ (
      [...this.list.children].filter((r) => !r.classList.contains('fm-more-row'))
    );
    this.list.querySelector('.fm-more-row')?.remove();
    while (rows.length > want) rows.pop()?.remove();
    while (rows.length < want) {
      const row = document.createElement('div');
      row.setAttribute('role', 'row');
      this.list.appendChild(row);
      rows.push(row);
    }
    const compact = this.viewMode === 'compact';
    for (let k = 0; k < want; k++) this.fillRow(rows[k], this.fileList[startIndex + k], startIndex + k, compact);
    if (showMore && endIndex >= count) this.list.appendChild(showMore);
    this.askFolderSizes(startIndex, endIndex);
  }

  /** "Show more" under server search results while the server has more. */
  showMoreRow() {
    const found = this._serverSearch;
    if (!found || found.items.length >= found.total || !this.isSearching) return null;
    const row = document.createElement('div');
    row.className = 'fm-more-row';
    row.setAttribute('role', 'row');
    row.setAttribute('aria-rowindex', String(this.fileList.length + 1));
    row.innerHTML = html`<div role="gridcell" class="fm-more-cell"><button type="button" class="btn-pill-toggle fm-act-btn" data-act="show-more">${t('fmw.show_more', 'Show more ({shown} of {total})', { shown: found.items.length, total: found.total })}</button></div>`;
    return row;
  }

  /** Puts `file` into a reused row element; rebuilds its cells only when what they show changed. */
  fillRow(row, file, i, compact) {
    const size = file.is_dir ? this.folderSizeText(file) : null;
    const key = [
      file.path,
      file.size,
      file.mtime,
      size?.key,
      this._inBin ? 1 : 0,
      compact ? 1 : 0,
      file._found ? 1 : 0,
      file.found_by || '',
    ].join('|');
    if (row.dataset.key !== key) {
      row.dataset.key = key;
      row.innerHTML = this.rowCells(file, size);
      row.querySelectorAll(':scope > .fm-col').forEach((cell) => cell.setAttribute('role', 'gridcell'));
    }
    row.classList.add('fm-row');
    row.classList.toggle('fm-row-compact', compact); // other classes (a drop target's highlight) stay
    row.dataset.path = file.path;
    row.dataset.name = file.name;
    row.dataset.index = String(i);
    row.setAttribute('aria-rowindex', String(i + 1));
    markLabel(row, file.path);
    const selected = this.selectedPaths.has(file.path);
    row.classList.toggle('selected', selected);
    row.classList.toggle('fm-cut-pending', isCut(file.path));
    row.setAttribute('tabindex', selected ? '0' : '-1');
    row.setAttribute('aria-selected', selected ? 'true' : 'false');
    const chk = /** @type {HTMLInputElement | null} */ (row.querySelector('.fm-row-checkbox'));
    if (chk) chk.checked = selected;
    if (file.name !== '..') row.setAttribute('draggable', 'true');
    else row.removeAttribute('draggable');
  }

  /** The cells of one row: no Actions column (one "···" on hover), no "Folder" in the Type column. */
  rowCells(file, size) {
    const up = file.name === '..';
    const isRemoteDir = this.currentPath === '/mnt/remotes';
    const isDiskDir = this.currentPath === '/mnt/disks';
    let icon = ICONS.file;
    if (file.is_dir) icon = isRemoteDir ? ICONS.cloud : isDiskDir ? ICONS.disk : ICONS.folder;
    let mtimeStr = up
      ? ''
      : formatDateTime(file.mtime, {
          year: 'numeric',
          month: 'short',
          day: 'numeric',
          hour: '2-digit',
          minute: '2-digit',
        });
    if (file._recent && actionWord(file._recent)) mtimeStr = `${actionWord(file._recent)} · ${mtimeStr}`;
    let kind = up
      ? ''
      : file.is_dir
        ? isRemoteDir || isDiskDir
          ? fileKind(file, isRemoteDir, isDiskDir)
          : ''
        : kindWord(file);
    let kindTitle = '';
    if (this._inBin) {
      kind = file.original_path ? file.original_path.replace(/\/[^/]*$/, '') || '/' : '–'; // where it was
      kindTitle = file.original_path || '';
    } else if (file._found) {
      kind = this.foundIn(file); // a search result says where it is
      kindTitle = file.path;
    }
    const sized = file.size !== null && file.size !== undefined; // Recent says no size
    const sizeText = up ? '' : file.is_dir ? size?.text || '' : sized ? formatBytes(file.size) : '';
    const sub = up ? '' : [file._found ? kind : '', sizeText, mtimeStr].filter(Boolean).join(' · ');
    const thumb = !file.is_dir && !file.in_image && ['image', 'video'].includes(thumbKind(file.name));
    const leading = thumb
      ? html`<img class="fm-row-thumb" src="${thumbUrl(file.path, file.mtime)}" alt="" loading="lazy" decoding="async" data-img-fallback="hide-show-next:inline-flex" /><span class="fm-row-thumb-fallback fm-start-hidden">${raw(icon)}</span>`
      : raw(icon);
    const goes =
      this._inBin && goesSoon(file)
        ? html`<span class="kb-tag kb-tag--warn fm-bin-goes">${goesLabel(file)}</span>`
        : '';
    return html`
      <div class="fm-col fm-col-check">${up ? '' : html`<input type="checkbox" class="fm-checkbox fm-row-checkbox" data-path="${file.path}" aria-label="${t('fmw.select_named', 'Select {name}', { name: file.name })}" title="${t('ui.select_item', 'Select item')}" data-i18n-title="ui.select_item" />`}</div>
      <div class="fm-col fm-col-name">${leading} <span class="fm-name-stack"><span class="fm-name-text">${file.name}</span>${goes}${raw(snippetCell(file))}<span class="fm-row-sub">${sub}</span></span></div>
      <div class="fm-col fm-col-type" title="${kindTitle}">${kind}</div>
      <div class="fm-col fm-col-size"${raw(size?.title ? ` title="${escapeHtml(size.title)}"` : '')}>${sizeText}</div>
      <div class="fm-col fm-col-mtime">${mtimeStr}</div>
      <div class="fm-col fm-col-more">${up ? '' : this.moreButton(file)}</div>`;
  }

  /** The "···" of a row: the right-click menu at the button on a computer, the sheet of actions on a phone. */
  openRowMenu(btn, file) {
    if (!file) return;
    if (!this.selectedPaths.has(file.path)) {
      this.pane.resetSelection();
      this.selectedPaths.add(file.path);
      this.lastSelectedIndex = this.fileList.indexOf(file);
      this.updateRowSelectionUI();
      this.updateSelectionToolbar();
    }
    if (isCompact()) {
      this.handleAction('more-sheet', file.path, file.name);
      return;
    }
    const r = btn.getBoundingClientRect();
    this.contextMenu?.show({ clientX: r.left, clientY: r.bottom, preventDefault() {}, stopPropagation() {} }, file);
  }

  /** Files from the Upload button, the phone's "+" or a drop: one path for all (fm-upload.js). */
  async uploadFiles(files, targetPath = null, opts = {}) {
    if (!files || files.length === 0) return;
    const dir = targetPath || this.currentPath;
    const res = await uploadAll(
      Array.from(files).map((file) => ({ file, dir })),
      { sortByDate: Boolean(opts.sortByDate) }
    );
    if (res.uploaded > 0) announceChange([dir]); // windows showing that folder reload, the others stay
    return res;
  }

  async handleAction(act, path, oldName) {
    if (['rename', 'delete'].includes(act) && !this.mayWrite()) return;
    if (act === 'restore') {
      await this.restoreFromBin([path]);
      return;
    }
    if (act === 'more-sheet' && this._inBin) {
      // the phone's "···" in the bin: the two things a deleted item can do
      showBottomSheet({
        title: oldName || path.split('/').pop(),
        subtitle: t('fm.bin_sheet_sub', 'In the Recycle Bin'),
        items: [
          { icon: '↩️', label: t('fm.restore', 'Restore'), onClick: () => this.restoreFromBin([path]) },
          {
            icon: '🗑️',
            label: t('fm.delete_for_good', 'Delete for good'),
            destructive: true,
            onClick: () => this.askDelete([path]),
          },
        ],
      });
      return;
    }
    if (act === 'more-sheet') {
      const file = this.fileList.find((f) => f.path === path);
      const isDir = Boolean(file?.is_dir);
      const isImage = Boolean(oldName && oldName.match(/\.(jpeg|jpg|png|gif|webp|svg)$/i));
      const sheetItems = [];
      if (isDir) {
        sheetItems.push({
          icon: '📂',
          label: t('fm.sheet_open', 'Open folder'),
          onClick: () => this.loadPath(path),
        });
      } else {
        if (isImage) {
          sheetItems.push({
            icon: '👁️',
            label: t('fm.sheet_preview_image', 'Preview image'),
            onClick: () => this.handleAction('preview', path, oldName),
          });
        } else {
          sheetItems.push({
            icon: '👁️',
            label: t('fm.sheet_preview', 'Quick look'),
            onClick: () => this.handleAction('preview', path, oldName),
          });
        }
        sheetItems.push({
          icon: '⬇️',
          label: t('preview.download', 'Download'),
          onClick: () => this.handleAction('download', path, oldName),
        });
      }
      const links = canMakeLinks(); // kids and guests make no links for outsiders
      sheetItems.push(
        ...(links
          ? [
              {
                icon: '🔗',
                label: t('fm.sheet_share', 'Make a share link'),
                onClick: () => this.handleAction('share', path, oldName),
              },
            ]
          : []),
        ...(isDir
          ? [
              ...(links
                ? [
                    {
                      icon: '📥',
                      label: t('fmshr.ask_ctx', 'Ask for files…'),
                      writes: true,
                      onClick: () => this.handleAction('ask-files', path, oldName),
                    },
                  ]
                : []),
              { icon: '🗂', label: t('fmtab.ctx_new_tab', 'Open in a new tab'), onClick: () => this.openInNewTab(path) },
            ]
          : []),
        {
          icon: 'ℹ️',
          label: t('fmprop.open', 'Properties'),
          onClick: () => this.openProperties(file || { path, name: oldName, is_dir: isDir }),
        },
        {
          // a file's or folder's earlier versions (D6): the panel shows only what this person may do
          icon: '🕘',
          label: t('fm.versions_menu', 'Earlier versions…'),
          onClick: () =>
            import('./file-versions.js')
              .then((m) =>
                m.openPreviousVersions(path, oldName || path.split('/').pop(), () => this.loadPath(this.currentPath))
              )
              .catch((err) => console.error('Could not open the earlier versions:', err)),
        },
        {
          icon: '✏️',
          label: t('fm.rename_title', 'Rename item'),
          writes: true,
          onClick: () => this.handleAction('rename', path, oldName),
        },
        {
          icon: '📋',
          label: t('fm.ctx_copy', 'Copy'),
          onClick: () => {
            _clipboard = { items: [path], action: 'copy', sourceInstanceId: this.id };
            showToast(
              t('toast.copied_to_clipboard_2', "Copied '{oldName}' to clipboard", { oldName: oldName }),
              'info'
            );
          },
        },
        {
          icon: '✂️',
          label: t('fm.sheet_move', 'Move'),
          writes: true,
          onClick: () => {
            _clipboard = { items: [path], action: 'move', sourceInstanceId: this.id };
            this.renderViewport();
            showToast(
              t('toast.cut_open_destination_and_tap_to', "Cut '{oldName}' — open destination and tap + to Paste", {
                oldName: oldName,
              }),
              'info'
            );
          },
        },
        {
          icon: '🗑️',
          label: t('fm.kbd_delete', 'Delete'),
          destructive: true,
          writes: true,
          onClick: () => this.handleAction('delete', path, oldName),
        }
      );
      showBottomSheet({
        title: oldName || path.split('/').pop(),
        subtitle: isDir ? fileKind({ name: '', is_dir: true }) : file ? formatBytes(file.size) : path,
        // where the person may only read, the sheet offers nothing that would fail
        items: this.canWrite === false ? sheetItems.filter((it) => !it.writes) : sheetItems,
      });
      return;
    } else if (act === 'preview' && isImagePath(path)) {
      openImageFile(this.fileList.find((f) => f.path === path) || { path });
    } else if (act === 'download' && isImagePath(path)) {
      openImageFile(this.fileList.find((f) => f.path === path) || { path }, true);
    } else if (act === 'preview') {
      openFilePreviewModal(path, oldName);
    } else if (act === 'share') {
      openShareLinkModal(path, oldName);
    } else if (act === 'ask-files') {
      openShareLinkModal(path, oldName, null, { mode: 'upload', isDir: true }); // a folder asks for files
    } else if (act === 'download') {
      window.open(signedUrl(`/api/fs/download?path=${encodeURIComponent(path)}`, SHORT_URL_SECS), '_blank');
    } else if (act === 'delete') {
      this.askDelete([path]);
    } else if (act === 'rename') {
      showPromptToast(
        t('fm.rename_title', 'Rename item'),
        t('fm.prompt_rename', 'Enter new name:'),
        oldName,
        async (newName) => {
          if (newName && newName !== oldName) await this.renameItem(path, newName);
        }
      );
    }
  }

  handleKeydown(e) {
    if (!e || e.defaultPrevented) return;
    if (!isFmActive(this.frame())) return;

    const target = e.target;
    const isTextInput =
      target &&
      (target.tagName === 'TEXTAREA' ||
        target.tagName === 'SELECT' ||
        target.isContentEditable ||
        (target.tagName === 'INPUT' && target.type !== 'checkbox' && target.type !== 'radio'));
    if (isTextInput) return;

    if (isFmModalBlocking()) {
      return;
    }

    const minSelectableIndex = this.fileList[0]?.name === '..' ? 1 : 0;
    const hasSelectableFiles = this.fileList.length > minSelectableIndex;

    if (this.phase2Key(e)) return; // tabs, split view, Properties, Rename several

    // F2 -> Inline rename selected item (if exactly 1 item selected)
    if (e.key === 'F2') {
      if (this.selectedPaths.size === 1 && this.mayWrite()) {
        e.preventDefault();
        e.stopPropagation();
        const selectedPath = Array.from(this.selectedPaths)[0];
        const selectedFile = this.fileList.find((f) => f.path === selectedPath);
        if (selectedFile && selectedFile.name !== '..') {
          this.triggerInlineRename(selectedFile);
        }
      }
      return;
    }

    // Ctrl+D / Cmd+D -> Duplicate selected item(s)
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'd' && !e.shiftKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      if (this.mayWrite()) this.duplicateSelected();
      return;
    }

    // Ctrl+Z / Cmd+Z -> undo the last move, rename or delete
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !e.shiftKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      this.undo();
      return;
    }

    // Ctrl+F / Cmd+F -> Focus in-window search input
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f' && !e.shiftKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      if (this.searchInput) {
        this.searchInput.focus();
        this.searchInput.select?.();
      }
      return;
    }

    // Ctrl+Alt+N -> a new File Explorer window (Chrome keeps Ctrl+N for itself on Windows and Linux)
    if (isNewWindowKey(e)) {
      e.preventDefault();
      e.stopPropagation();
      openNewFileManagerWindow(this.currentPath);
      return;
    }

    if (e.key === 'PageDown' || e.key === 'PageUp') {
      e.preventDefault();
      e.stopPropagation();
      this.movePage(e.key === 'PageDown' ? 1 : -1, e.shiftKey);
      return;
    }

    // letters jump to the first name that starts with what was typed
    if (this.typeToJump(e)) return;
    if (this.viewMode === 'column' && columnKey(this, e)) return; // Left and Right between columns

    // Alt+Left / Backspace -> Back
    if ((e.altKey || e.metaKey) && e.key === 'ArrowLeft') {
      e.preventDefault();
      e.stopPropagation();
      this.goBack();
      return;
    }

    // Alt+Right -> Forward
    if ((e.altKey || e.metaKey) && e.key === 'ArrowRight') {
      e.preventDefault();
      e.stopPropagation();
      this.goForward();
      return;
    }

    if (e.key === 'Escape') {
      if (this.selectedPaths.size > 0) {
        e.preventDefault();
        e.stopPropagation();
        this.selectedPaths.clear();
        this.lastSelectedIndex = -1;
        this.selectionAnchorIndex = -1;
        this.updateRowSelectionUI();
        this.updateSelectionToolbar();
      }
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') {
      e.preventDefault();
      e.stopPropagation();
      this.selectedPaths.clear();
      this.fileList.forEach((f) => {
        if (f.name !== '..') {
          this.selectedPaths.add(f.path);
        }
      });
      this.lastSelectedIndex = this.fileList.length - 1;
      this.selectionAnchorIndex = minSelectableIndex;
      this.updateRowSelectionUI();
      this.updateSelectionToolbar();
    } else if (e.key === 'Delete' || (e.metaKey && e.key === 'Backspace')) {
      if (this.selectedPaths.size > 0 && this.mayWrite()) {
        e.preventDefault();
        e.stopPropagation();
        this.bulkDeleteBtn?.click();
      }
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'c') {
      if (this.selectedPaths.size > 0) {
        e.preventDefault();
        e.stopPropagation();
        _clipboard = { items: Array.from(this.selectedPaths), action: 'copy', sourceInstanceId: this.id };
        const msg = t('fm.copied_clipboard', 'Copied {count, plural, one {# item} other {# items}}', {
          count: this.selectedPaths.size,
        });
        showToast(msg, 'info');
      }
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'x') {
      if (this.selectedPaths.size > 0) {
        e.preventDefault();
        e.stopPropagation();
        if (this.mayWrite()) this.handleClipboardAction('move');
      }
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'v') {
      if (_clipboard && _clipboard.items && _clipboard.items.length > 0) {
        e.preventDefault();
        e.stopPropagation();
        this.handlePaste();
      }
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      e.stopPropagation();
      this.ensureFocus();
      if (!hasSelectableFiles) return;
      const step = this.viewMode === 'icon' ? this.getGridColumnCount() : 1;

      if (this.lastSelectedIndex === -1) {
        const targetIdx = minSelectableIndex;
        this.selectionAnchorIndex = targetIdx;
        if (e.shiftKey) {
          const nextIdx = Math.min(this.fileList.length - 1, targetIdx + step);
          this.lastSelectedIndex = nextIdx;
          this.selectedPaths.clear();
          for (let j = targetIdx; j <= nextIdx; j++) {
            if (this.fileList[j] && this.fileList[j].name !== '..') {
              this.selectedPaths.add(this.fileList[j].path);
            }
          }
        } else {
          this.lastSelectedIndex = targetIdx;
          this.selectedPaths.clear();
          if (this.fileList[targetIdx] && this.fileList[targetIdx].name !== '..') {
            this.selectedPaths.add(this.fileList[targetIdx].path);
          }
        }
        this.scrollIndexIntoView(this.lastSelectedIndex);
        this.updateRowSelectionUI();
        this.updateSelectionToolbar();
        return;
      }

      if (e.shiftKey) {
        if (this.selectionAnchorIndex === -1) this.selectionAnchorIndex = this.lastSelectedIndex;
        const nextIdx = Math.min(this.fileList.length - 1, this.lastSelectedIndex + step);
        this.lastSelectedIndex = nextIdx;
        this.selectedPaths.clear();
        const start = Math.min(this.selectionAnchorIndex, this.lastSelectedIndex);
        const end = Math.max(this.selectionAnchorIndex, this.lastSelectedIndex);
        for (let j = start; j <= end; j++) {
          if (this.fileList[j] && this.fileList[j].name !== '..') {
            this.selectedPaths.add(this.fileList[j].path);
          }
        }
        this.scrollIndexIntoView(this.lastSelectedIndex);
        this.updateRowSelectionUI();
        this.updateSelectionToolbar();
      } else if (!e.ctrlKey && !e.metaKey) {
        const targetIdx = Math.min(this.fileList.length - 1, this.lastSelectedIndex + step);
        this.lastSelectedIndex = targetIdx;
        this.selectionAnchorIndex = targetIdx;
        this.selectedPaths.clear();
        if (this.fileList[targetIdx] && this.fileList[targetIdx].name !== '..') {
          this.selectedPaths.add(this.fileList[targetIdx].path);
        }
        this.scrollIndexIntoView(targetIdx);
        this.updateRowSelectionUI();
        this.updateSelectionToolbar();
      }
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      e.stopPropagation();
      this.ensureFocus();
      if (!hasSelectableFiles) return;
      const step = this.viewMode === 'icon' ? this.getGridColumnCount() : 1;

      if (this.lastSelectedIndex === -1) {
        const targetIdx = this.fileList.length - 1;
        this.selectionAnchorIndex = targetIdx;
        if (e.shiftKey) {
          const nextIdx = Math.max(minSelectableIndex, targetIdx - step);
          this.lastSelectedIndex = nextIdx;
          this.selectedPaths.clear();
          const start = Math.min(targetIdx, nextIdx);
          const end = Math.max(targetIdx, nextIdx);
          for (let j = start; j <= end; j++) {
            if (this.fileList[j] && this.fileList[j].name !== '..') {
              this.selectedPaths.add(this.fileList[j].path);
            }
          }
        } else {
          this.lastSelectedIndex = targetIdx;
          this.selectedPaths.clear();
          if (this.fileList[targetIdx] && this.fileList[targetIdx].name !== '..') {
            this.selectedPaths.add(this.fileList[targetIdx].path);
          }
        }
        this.scrollIndexIntoView(this.lastSelectedIndex);
        this.updateRowSelectionUI();
        this.updateSelectionToolbar();
        return;
      }

      if (e.shiftKey) {
        if (this.selectionAnchorIndex === -1) this.selectionAnchorIndex = this.lastSelectedIndex;
        const prevIdx = Math.max(minSelectableIndex, this.lastSelectedIndex - step);
        this.lastSelectedIndex = prevIdx;
        this.selectedPaths.clear();
        const start = Math.min(this.selectionAnchorIndex, this.lastSelectedIndex);
        const end = Math.max(this.selectionAnchorIndex, this.lastSelectedIndex);
        for (let j = start; j <= end; j++) {
          if (this.fileList[j] && this.fileList[j].name !== '..') {
            this.selectedPaths.add(this.fileList[j].path);
          }
        }
        this.scrollIndexIntoView(this.lastSelectedIndex);
        this.updateRowSelectionUI();
        this.updateSelectionToolbar();
      } else if (!e.ctrlKey && !e.metaKey) {
        const targetIdx = Math.max(minSelectableIndex, this.lastSelectedIndex - step);
        this.lastSelectedIndex = targetIdx;
        this.selectionAnchorIndex = targetIdx;
        this.selectedPaths.clear();
        if (this.fileList[targetIdx] && this.fileList[targetIdx].name !== '..') {
          this.selectedPaths.add(this.fileList[targetIdx].path);
        }
        this.scrollIndexIntoView(targetIdx);
        this.updateRowSelectionUI();
        this.updateSelectionToolbar();
      }
    } else if (e.key === 'ArrowRight') {
      e.preventDefault();
      e.stopPropagation();
      this.ensureFocus();
      if (!hasSelectableFiles) return;

      if (this.lastSelectedIndex === -1) {
        const targetIdx = minSelectableIndex;
        this.lastSelectedIndex = targetIdx;
        this.selectionAnchorIndex = targetIdx;
        this.selectedPaths.clear();
        if (this.fileList[targetIdx] && this.fileList[targetIdx].name !== '..') {
          this.selectedPaths.add(this.fileList[targetIdx].path);
        }
        this.scrollIndexIntoView(targetIdx);
        this.updateRowSelectionUI();
        this.updateSelectionToolbar();
        return;
      }

      if (e.shiftKey) {
        if (this.selectionAnchorIndex === -1) this.selectionAnchorIndex = this.lastSelectedIndex;
        const nextIdx = Math.min(this.fileList.length - 1, this.lastSelectedIndex + 1);
        this.lastSelectedIndex = nextIdx;
        this.selectedPaths.clear();
        const start = Math.min(this.selectionAnchorIndex, this.lastSelectedIndex);
        const end = Math.max(this.selectionAnchorIndex, this.lastSelectedIndex);
        for (let j = start; j <= end; j++) {
          if (this.fileList[j] && this.fileList[j].name !== '..') {
            this.selectedPaths.add(this.fileList[j].path);
          }
        }
        this.scrollIndexIntoView(this.lastSelectedIndex);
        this.updateRowSelectionUI();
        this.updateSelectionToolbar();
      } else if (!e.ctrlKey && !e.metaKey) {
        const targetIdx = Math.min(this.fileList.length - 1, this.lastSelectedIndex + 1);
        this.lastSelectedIndex = targetIdx;
        this.selectionAnchorIndex = targetIdx;
        this.selectedPaths.clear();
        if (this.fileList[targetIdx] && this.fileList[targetIdx].name !== '..') {
          this.selectedPaths.add(this.fileList[targetIdx].path);
        }
        this.scrollIndexIntoView(targetIdx);
        this.updateRowSelectionUI();
        this.updateSelectionToolbar();
      }
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      e.stopPropagation();
      this.ensureFocus();
      if (!hasSelectableFiles) return;

      if (this.lastSelectedIndex === -1) {
        const targetIdx = this.fileList.length - 1;
        this.lastSelectedIndex = targetIdx;
        this.selectionAnchorIndex = targetIdx;
        this.selectedPaths.clear();
        if (this.fileList[targetIdx] && this.fileList[targetIdx].name !== '..') {
          this.selectedPaths.add(this.fileList[targetIdx].path);
        }
        this.scrollIndexIntoView(targetIdx);
        this.updateRowSelectionUI();
        this.updateSelectionToolbar();
        return;
      }

      if (e.shiftKey) {
        if (this.selectionAnchorIndex === -1) this.selectionAnchorIndex = this.lastSelectedIndex;
        const prevIdx = Math.max(minSelectableIndex, this.lastSelectedIndex - 1);
        this.lastSelectedIndex = prevIdx;
        this.selectedPaths.clear();
        const start = Math.min(this.selectionAnchorIndex, this.lastSelectedIndex);
        const end = Math.max(this.selectionAnchorIndex, this.lastSelectedIndex);
        for (let j = start; j <= end; j++) {
          if (this.fileList[j] && this.fileList[j].name !== '..') {
            this.selectedPaths.add(this.fileList[j].path);
          }
        }
        this.scrollIndexIntoView(this.lastSelectedIndex);
        this.updateRowSelectionUI();
        this.updateSelectionToolbar();
      } else if (!e.ctrlKey && !e.metaKey) {
        const targetIdx = Math.max(minSelectableIndex, this.lastSelectedIndex - 1);
        this.lastSelectedIndex = targetIdx;
        this.selectionAnchorIndex = targetIdx;
        this.selectedPaths.clear();
        if (this.fileList[targetIdx] && this.fileList[targetIdx].name !== '..') {
          this.selectedPaths.add(this.fileList[targetIdx].path);
        }
        this.scrollIndexIntoView(targetIdx);
        this.updateRowSelectionUI();
        this.updateSelectionToolbar();
      }
    } else if (e.key === 'Home') {
      e.preventDefault();
      e.stopPropagation();
      this.ensureFocus();
      if (!hasSelectableFiles) return;
      const targetIdx = minSelectableIndex;
      if (e.shiftKey) {
        if (this.selectionAnchorIndex === -1)
          this.selectionAnchorIndex = this.lastSelectedIndex >= 0 ? this.lastSelectedIndex : targetIdx;
        this.lastSelectedIndex = targetIdx;
        this.selectedPaths.clear();
        const start = Math.min(this.selectionAnchorIndex, this.lastSelectedIndex);
        const end = Math.max(this.selectionAnchorIndex, this.lastSelectedIndex);
        for (let j = start; j <= end; j++) {
          if (this.fileList[j] && this.fileList[j].name !== '..') {
            this.selectedPaths.add(this.fileList[j].path);
          }
        }
      } else if (!e.ctrlKey && !e.metaKey) {
        this.lastSelectedIndex = targetIdx;
        this.selectionAnchorIndex = targetIdx;
        this.selectedPaths.clear();
        if (this.fileList[targetIdx] && this.fileList[targetIdx].name !== '..') {
          this.selectedPaths.add(this.fileList[targetIdx].path);
        }
      }
      this.scrollIndexIntoView(this.lastSelectedIndex);
      this.updateRowSelectionUI();
      this.updateSelectionToolbar();
    } else if (e.key === 'End') {
      e.preventDefault();
      e.stopPropagation();
      this.ensureFocus();
      if (!hasSelectableFiles) return;
      const targetIdx = this.fileList.length - 1;
      if (e.shiftKey) {
        if (this.selectionAnchorIndex === -1)
          this.selectionAnchorIndex = this.lastSelectedIndex >= 0 ? this.lastSelectedIndex : minSelectableIndex;
        this.lastSelectedIndex = targetIdx;
        this.selectedPaths.clear();
        const start = Math.min(this.selectionAnchorIndex, this.lastSelectedIndex);
        const end = Math.max(this.selectionAnchorIndex, this.lastSelectedIndex);
        for (let j = start; j <= end; j++) {
          if (this.fileList[j] && this.fileList[j].name !== '..') {
            this.selectedPaths.add(this.fileList[j].path);
          }
        }
      } else if (!e.ctrlKey && !e.metaKey) {
        this.lastSelectedIndex = targetIdx;
        this.selectionAnchorIndex = targetIdx;
        this.selectedPaths.clear();
        if (this.fileList[targetIdx] && this.fileList[targetIdx].name !== '..') {
          this.selectedPaths.add(this.fileList[targetIdx].path);
        }
      }
      this.scrollIndexIntoView(this.lastSelectedIndex);
      this.updateRowSelectionUI();
      this.updateSelectionToolbar();
    } else if (e.key === 'Enter') {
      e.preventDefault();
      e.stopPropagation();
      let targetItem = null;
      if (this.selectedPaths.size === 1) {
        const selPath = Array.from(this.selectedPaths)[0];
        targetItem = this.fileList.find((f) => f.path === selPath);
      } else if (this.lastSelectedIndex >= 0 && this.fileList[this.lastSelectedIndex]) {
        targetItem = this.fileList[this.lastSelectedIndex];
      }
      if (targetItem && targetItem.name !== '..') {
        if (targetItem.is_dir) {
          this.loadPath(targetItem.path);
        } else {
          this.handleAction('preview', targetItem.path, targetItem.name);
        }
      }
    } else if (
      (e.key === 'Backspace' && !e.metaKey && !e.ctrlKey && !e.altKey && !e.shiftKey) ||
      ((e.altKey || e.metaKey) && e.key === 'ArrowUp')
    ) {
      e.preventDefault();
      e.stopPropagation();
      this.upBtn?.click();
    } else if ((e.key === ' ' || e.code === 'Space') && !e.shiftKey && !e.ctrlKey && !e.metaKey) {
      let targetItem = null;
      if (this.selectedPaths.size === 1) {
        const selPath = Array.from(this.selectedPaths)[0];
        targetItem = this.fileList.find((f) => f.path === selPath);
      } else if (this.lastSelectedIndex >= 0 && this.fileList[this.lastSelectedIndex]) {
        targetItem = this.fileList[this.lastSelectedIndex];
      }
      if (targetItem && !targetItem.is_dir && targetItem.name !== '..') {
        e.preventDefault();
        e.stopPropagation();
        this.handleAction('preview', targetItem.path, targetItem.name);
      }
    }
  }

  /**
   * FM phase 2's keys: tabs and split view (Ctrl(+Alt)+T, Ctrl(+Alt)+W, Ctrl+Tab,
   * Ctrl+Alt+PageDown/PageUp, F3), Alt+Enter for Properties, F2 with several selected for Rename
   * several. True when the key was one of them.
   */
  phase2Key(e) {
    if (tabKey(this, e)) return true;
    const props = e.key === 'Enter' && e.altKey && !e.ctrlKey && !e.metaKey;
    const many = e.key === 'F2' && this.selectedPaths.size > 1;
    if (!props && !many) return false;
    e.preventDefault();
    e.stopPropagation();
    if (many) {
      if (this.mayWrite()) this.renameMany();
      return true;
    }
    const [one] = this.selectedPaths.size === 1 ? [...this.selectedPaths] : [];
    this.openProperties(one ? this.fileList.find((f) => f.path === one) || null : null);
    return true;
  }

  clearSelection() {
    this.selectedPaths.clear();
    this.lastSelectedIndex = -1;
    this.selectionAnchorIndex = -1;
    this.updateRowSelectionUI();
    this.updateSelectionToolbar();
  }

  handleClipboardAction(action) {
    if (this.selectedPaths.size === 0) return;
    _clipboard = { items: Array.from(this.selectedPaths), action, sourceInstanceId: this.id };
    const count = this.selectedPaths.size;
    const msg =
      action === 'move'
        ? t('fm.cut_clipboard', 'Cut {count, plural, one {# item} other {# items}}', { count })
        : t('fm.copied_clipboard', 'Copied {count, plural, one {# item} other {# items}}', { count });
    showToast(msg, 'info');
    for (const inst of _fmInstances.values()) inst.updateRowSelectionUI(); // cut items fade in every window
  }

  /**
   * Pastes what was copied or cut. What was cut stays on the clipboard until its move has started:
   * cancelling the question about clashing names keeps it (it was lost). The folders reload once,
   * when the transfer ends (they reloaded three times).
   */
  async handlePaste() {
    if (!_clipboard || !_clipboard.items || _clipboard.items.length === 0) return { started: false };
    if (!this.mayWrite()) return { started: false };
    const clip = _clipboard;
    const res = await executeTransferWithConflictCheck(clip.items, this.currentPath, clip.action || 'copy');
    if (res?.started && clip.action === 'move' && _clipboard === clip) {
      _clipboard = { items: [], action: 'copy', sourceInstanceId: null };
      for (const inst of _fmInstances.values()) inst.updateRowSelectionUI();
    }
    return res;
  }

  /** Ctrl+Z: undoes the last move, rename or delete made in any File Explorer window. */
  async undo() {
    if (!lastUndo()) {
      showToast(t('fmw.undo_nothing', 'Nothing to undo'), 'info');
      return;
    }
    try {
      const res = await undoLast();
      if (!res) return;
      showToast(res.text, res.ok ? 'success' : 'warning');
      announceChange(res.dirs);
      loadLabels(true);
    } catch (err) {
      showToast(t('fmw.undo_failed', "Couldn't undo: {error}", { error: err.message }), 'error');
    }
  }

  /** PageUp and PageDown: the selection moves by a screenful of rows. */
  movePage(dir, extend) {
    const min = this.fileList[0]?.name === '..' ? 1 : 0;
    if (this.fileList.length <= min) return;
    const step = Math.max(1, Math.floor((this.viewport?.clientHeight || 400) / this.rowPitch()) - 1);
    const from = this.lastSelectedIndex < 0 ? min : this.lastSelectedIndex;
    const to = Math.max(min, Math.min(this.fileList.length - 1, from + dir * step));
    if (extend) {
      if (this.selectionAnchorIndex === -1) this.selectionAnchorIndex = from;
      this.selectedPaths.clear();
      const [a, b] = [Math.min(this.selectionAnchorIndex, to), Math.max(this.selectionAnchorIndex, to)];
      for (let j = Math.max(a, min); j <= b; j++) this.selectedPaths.add(this.fileList[j].path);
    } else {
      this.pane.resetSelection();
      this.selectedPaths.add(this.fileList[to].path);
      this.selectionAnchorIndex = to;
    }
    this.lastSelectedIndex = to;
    this.scrollIndexIntoView(to);
    this.renderViewport();
    this.updateRowSelectionUI();
    this.updateSelectionToolbar();
  }

  /**
   * Type-to-jump: letters typed within a moment of each other select the first item whose name
   * starts with them (after the selected one when one letter is typed again). Returns true when
   * the key was used.
   */
  typeToJump(e) {
    if (e.ctrlKey || e.metaKey || e.altKey || !e.key || e.key.length !== 1) return false;
    const now = Date.now();
    if (e.key === ' ' && (!this._typed || now - this._typedAt > 900)) return false; // Space is Quick look
    this._typed = now - this._typedAt > 900 ? e.key : this._typed + e.key;
    this._typedAt = now;
    const typed = this._typed.toLowerCase();
    const repeat = typed.length > 1 && [...typed].every((c) => c === typed[0]);
    const want = repeat ? typed[0] : typed;
    const n = this.fileList.length;
    const start = repeat || want.length === 1 ? this.lastSelectedIndex + 1 : Math.max(0, this.lastSelectedIndex);
    for (let k = 0; k < n; k++) {
      const i = (start + k) % n;
      const f = this.fileList[i];
      if (f && f.name !== '..' && f.name.toLowerCase().startsWith(want)) {
        e.preventDefault();
        e.stopPropagation();
        this.pane.resetSelection();
        this.selectedPaths.add(f.path);
        this.lastSelectedIndex = i;
        this.selectionAnchorIndex = i;
        this.scrollIndexIntoView(i);
        this.renderViewport();
        this.updateRowSelectionUI();
        this.updateSelectionToolbar();
        return true;
      }
    }
    return e.key !== ' ';
  }

  async duplicateSelected() {
    const paths = Array.from(this.selectedPaths);
    // One background copy per folder, each item renamed "name copy.ext" next to the original
    const byParent = new Map();
    for (const p of paths) {
      const file = this.fileList.find((f) => f.path === p);
      if (!file || file.name === '..') continue;
      const oldName = file.name;
      const lastDot = oldName.lastIndexOf('.');
      const stem = file.is_dir || lastDot <= 0 ? oldName : oldName.substring(0, lastDot);
      const ext = file.is_dir || lastDot <= 0 ? '' : oldName.substring(lastDot);
      const parent = p.substring(0, p.lastIndexOf('/')) || '/';
      if (!byParent.has(parent)) byParent.set(parent, { sources: [], names: [] });
      byParent.get(parent).sources.push(p);
      byParent.get(parent).names.push(`${stem} copy${ext}`);
    }
    for (const [parent, { sources, names }] of byParent) {
      await transferCenter.startTransfer({
        sources,
        destinationDir: parent,
        action: 'copy',
        policy: 'keep_both',
        targetNames: names,
        kind: 'duplicate',
      });
    }
  }

  triggerRename(file) {
    this.triggerInlineRename(file);
  }

  /** Renames one item; Ctrl+Z renames it back. */
  async renameItem(path, newName) {
    try {
      await api.post('/api/fs/rename', renameBody(path, newName));
      const dir = path.slice(0, path.lastIndexOf('/')) || '/';
      rememberUndo({ kind: 'rename', from: path, to: `${dir === '/' ? '' : dir}/${newName}` });
      announceChange([dir]);
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  triggerInlineRename(file) {
    if (!file || file.name === '..') return;
    const itemEl = this.viewport?.querySelector(`[data-path="${CSS.escape(file.path)}"]`);
    if (!itemEl) {
      this.handleAction('rename', file.path, file.name);
      return;
    }

    const nameEl = itemEl.querySelector('.fm-name-text, .fm-card-name');
    if (!nameEl) {
      this.handleAction('rename', file.path, file.name);
      return;
    }

    const oldName = file.name;
    const lastDot = oldName.lastIndexOf('.');
    const stem = file.is_dir || lastDot <= 0 ? oldName : oldName.substring(0, lastDot);

    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'fm-inline-rename-input';
    input.value = oldName;
    input.style.cssText =
      'width: 100%; padding: 2px 4px; font-size: inherit; background: rgba(0,0,0,0.6); border: 1px solid var(--accent, #33cdb8); border-radius: 4px; color: #fff; outline: none; z-index: 10;';

    nameEl.style.display = 'none';
    nameEl.parentNode.insertBefore(input, nameEl);
    input.focus();

    try {
      input.setSelectionRange(0, stem.length);
    } catch (_) {
      input.select();
    }

    let committed = false;
    const commit = async () => {
      if (committed) return;
      committed = true;
      const newName = input.value.trim();
      input.remove();
      nameEl.style.display = '';
      if (newName && newName !== oldName) await this.renameItem(file.path, newName);
      this.ensureFocus();
    };

    const cancel = () => {
      if (committed) return;
      committed = true;
      input.remove();
      nameEl.style.display = '';
      this.ensureFocus();
    };

    input.addEventListener('keydown', (ev) => {
      ev.stopPropagation();
      if (ev.key === 'Enter') {
        ev.preventDefault();
        commit();
      } else if (ev.key === 'Escape') {
        ev.preventDefault();
        cancel();
      }
    });

    input.addEventListener('blur', () => {
      commit();
    });
  }

  async createArchive(paths, type = 'zip', leaveEncryptionOk = false) {
    if (!paths || paths.length === 0) return;
    const fmt = type === 'tar.gz' || type === 'tar' ? type : 'zip';
    const first = paths[0].replace(/\/+$/, '').split('/').pop();
    const stem = paths.length === 1 ? first.replace(/\.[^.]+$/, '') || first : t('fm.archive_default_name', 'Archive');
    const archiveName = `${stem}.${fmt}`;
    try {
      const res = await api.post('/api/fs/archive/create', {
        sources: paths,
        destination_dir: this.currentPath,
        archive_name: archiveName,
        format: fmt,
        ...(leaveEncryptionOk ? { leave_encryption_ok: true } : {}),
      });
      transferCenter.followServerTask(
        res,
        {
          action: 'archive_create',
          kind: 'archive_create',
          sources: paths,
          destination: `${this.currentPath}/${archiveName}`,
        },
        { label: t('transfers.zipping', 'Creating {name}', { name: archiveName }) }
      );
    } catch (err) {
      if (askLeavingEncryption(err, () => this.createArchive(paths, type, true))) return;
      showToast(
        t('toast.archive_creation_failed', 'Archive creation failed: {error}', { error: err.message }),
        'error'
      );
    }
  }

  async extractArchive(archivePath, destDir = null, leaveEncryptionOk = false) {
    const targetDir = destDir || this.currentPath;
    const name = archivePath.split('/').pop();
    try {
      const res = await api.post('/api/fs/archive/extract', {
        archive_path: archivePath,
        destination_dir: targetDir,
        ...(leaveEncryptionOk ? { leave_encryption_ok: true } : {}),
      });
      transferCenter.followServerTask(
        res,
        { action: 'archive_extract', kind: 'archive_extract', sources: [archivePath], destination: targetDir },
        { label: t('transfers.extracting', 'Extracting {name}', { name }) }
      );
    } catch (err) {
      if (askLeavingEncryption(err, () => this.extractArchive(archivePath, targetDir, true))) return;
      showToast(t('toast.extraction_failed', 'Extraction failed: {error}', { error: err.message }), 'error');
    }
  }

  /**
   * Deletes items in one request (a server that takes one item at a time gets them one by one),
   * then every window showing their folders reloads once. Items larger than the Recycle Bin keeps
   * are asked about together.
   */
  async deleteWithProgress(targets, { permanent = false } = {}) {
    const job = transferCenter.startLocal({
      kind: permanent ? 'delete' : 'trash',
      label: permanent
        ? t('transfers.deleting', 'Deleting {count} item(s)', { count: targets.length })
        : t('transfers.trashing', 'Moving {count} item(s) to the Recycle Bin', { count: targets.length }),
      totalFiles: targets.length,
    });
    let results;
    try {
      results = await deletePaths(targets, { onEach: (n) => job.progress({ files: n }) });
      const tooLarge = results.filter((r) => r.error === 'too_large_for_bin').map((r) => r.path);
      if (tooLarge.length && (await this.askTooLarge(tooLarge[0], tooLarge.length))) {
        const again = await deletePaths(tooLarge, { largeOk: true });
        const byPath = new Map(again.map((r) => [r.path, r]));
        results = results.map((r) => byPath.get(r.path) || r);
      }
    } catch (err) {
      results = targets.map((path) => ({ path, ok: false, trashId: null, error: 'error', message: err.message }));
    }
    const success = results.filter((r) => r.ok).length;
    const skipped = results.filter((r) => r.error === 'too_large_for_bin').length; // the person said no
    const errors = results
      .filter((r) => !r.ok && r.error !== 'too_large_for_bin')
      .map((r) => `${r.path.split('/').pop()}: ${r.message}`);
    if (skipped && !success && !errors.length) job.finish('cancelled');
    else if (errors.length && !success) job.finish('failed', errors[0]);
    else
      job.finish(
        'completed',
        errors.length
          ? t('fm.delete_some_failed', '{count, plural, one {# item} other {# items}} could not be deleted: {first}', {
              count: errors.length,
              first: errors[0],
            })
          : null
      );
    announceChange(parentsOf(targets)); // one reload, in every window showing these folders
    labelsMayHaveMoved(); // a deleted file's label leaves the sidebar with it
    const trashIds = results.map((r) => r.trashId).filter(Boolean);
    if (trashIds.length) {
      rememberUndo({ kind: 'delete', trashIds });
      this.offerUndo(trashIds);
    }
    return { success, failed: errors.length };
  }

  /**
   * Asks before a delete that is larger than the Recycle Bin keeps (SET-05).
   * @param {string} path
   * @param {number} [count] how many items are that large
   * @returns {Promise<boolean>} true when the person wants it moved to the bin anyway
   */
  askTooLarge(path, count = 1) {
    return new Promise((resolve) => {
      showDangerConfirm(
        t('fm.too_large_title', 'Larger than the Recycle Bin keeps'),
        count > 1
          ? t(
              'fmw.too_large_many',
              '{count, plural, one {# item is larger than a Recycle Bin keeps, which is a tenth of its drive. In the bin it stays for one day, then it goes for good. Move it there anyway?} other {# items are larger than a Recycle Bin keeps, which is a tenth of its drive. In the bin they stay for one day, then they go for good. Move them there anyway?}}',
              { count }
            )
          : t(
              'fm.too_large_msg',
              '“{name}” is larger than a Recycle Bin keeps, which is a tenth of its drive. In the bin it stays for one day, then it goes for good. Move it there anyway?',
              { name: shownName(path) }
            ),
        () => resolve(true),
        () => resolve(false),
        { okText: t('fm.move_to_bin', 'Move to Recycle Bin') }
      );
    });
  }

  /** Puts items from the Recycle Bin view back where they were deleted from. */
  async restoreFromBin(paths) {
    const ids = paths
      .map((p) => (this.fileList || []).find((f) => f.path === p))
      .filter((f) => f && f.trash_id)
      .map((f) => f.trash_id);
    let restored = 0;
    for (const id of ids) {
      try {
        await api.post('/api/fs/trash/restore', { item_id: id });
        restored++;
      } catch (err) {
        showToast(t('toast.restore_failed', 'Restore failed: {error}', { error: err.message }), 'error');
      }
    }
    if (restored)
      showToast(
        t('fm.restored_count', '{count, plural, one {Restored # item} other {Restored # items}}', { count: restored }),
        'success'
      );
    this.loadPath(this.currentPath);
    // the folders the items went back to reload in the windows showing them
    const back = (this.fileList || []).filter((f) => paths.includes(f.path) && f.original_path);
    if (restored && back.length) announceChange(parentsOf(back.map((f) => f.original_path)));
    if (restored) loadLabels(true); // its label comes back with it, even when no label was left
    return restored;
  }

  /** UX-6: a toast with Undo that brings the items back from the Recycle Bin. */
  offerUndo(trashIds) {
    showActionToast(
      t(
        'fm.moved_to_bin',
        '{count, plural, one {Moved # item to the Recycle Bin} other {Moved # items to the Recycle Bin}}',
        { count: trashIds.length }
      ),
      t('fm.undo', 'Undo'),
      async () => {
        let restored = 0;
        for (const id of trashIds) {
          try {
            await api.post('/api/fs/trash/restore', { item_id: id });
            restored++;
          } catch (err) {
            showToast(t('toast.restore_failed', 'Restore failed: {error}', { error: err.message }), 'error');
          }
        }
        if (restored)
          showToast(
            t('fm.restored_count', '{count, plural, one {Restored # item} other {Restored # items}}', {
              count: restored,
            }),
            'success'
          );
        // undone already: Ctrl+Z has nothing left of it, unless a newer delete is the one it undoes now
        const last = lastUndo();
        if (last?.kind === 'delete' && last.trashIds === trashIds) forgetUndo();
        announceChange([]);
        if (restored) loadLabels(true);
      }
    );
  }

  /** Deletes what is selected: the row button, the bar, the Delete key and the menu all end here. */
  bulkDelete() {
    if (!this.mayWrite()) return;
    this.askDelete(Array.from(this.selectedPaths));
  }

  /**
   * The one question before a delete (SET-05). Outside the Recycle Bin a delete always goes to
   * the bin, and the question says so. In the bin it is for good: red, with the item's real name.
   * There were two questions for the same delete, and a "Delete permanently" that went to the bin.
   * @param {string[]} targets
   */
  askDelete(targets) {
    const count = targets.length;
    if (count === 0) return;
    const forGood = allInBin(targets);
    const files = targets.map((p) => (this.fileList || []).find((f) => f.path === p) || null);
    const run = async () => {
      this.clearSelection();
      await this.deleteWithProgress(targets, { permanent: forGood });
    };
    if (this.remote && !forGood) {
      const ask = this.remote.bin === 'provider' ? showConfirmToast : showDangerConfirm;
      ask(
        t('fm.delete_title', '{count, plural, one {Delete # item?} other {Delete # items?}}', { count }),
        cloudDeleteText(this.remote, count),
        run,
        null,
        {
          okText: t('cloudf.delete_btn', 'Delete'),
        }
      );
    } else if (forGood) {
      showDangerConfirm(
        t(
          'fm.delete_for_good_title',
          '{count, plural, one {Delete # item for good?} other {Delete # items for good?}}',
          { count }
        ),
        binConfirmText(targets, files),
        run,
        null,
        { okText: t('fm.delete_for_good', 'Delete for good') }
      );
    } else {
      showConfirmToast(
        t('fm.delete_title', '{count, plural, one {Delete # item?} other {Delete # items?}}', { count }),
        // it can be undone, so it is not marked dangerous and Enter confirms it, as the key always did
        binConfirmText(targets, files),
        run,
        null,
        { okText: t('fm.move_to_bin', 'Move to Recycle Bin'), destructive: false }
      );
    }
  }

  /** Sorts by a field in a direction, as chosen from the folder's right-click menu. */
  setSort(col, dir) {
    this.currentSortBy = ['name', 'size', 'type', 'mtime'].includes(col) ? col : 'name';
    this.currentSortDir = dir === 'desc' ? 'desc' : 'asc';
    saveFilesView(this.filesView());
    this.applySorting();
    this.updateSortHeaderUI();
    this.renderViewport();
  }

  sortBy(col) {
    if (this.currentSortBy === col) {
      this.currentSortDir = this.currentSortDir === 'asc' ? 'desc' : 'asc';
    } else {
      this.currentSortBy = col;
      this.currentSortDir = 'asc';
    }
    saveFilesView(this.filesView());
    this.applySorting();
    this.updateSortHeaderUI();
    this.renderViewport();
  }

  applySorting() {
    const dir = this.currentSortDir === 'asc' ? 1 : -1;
    const col = this.currentSortBy;
    const upItem = this.fileList.find((f) => f.name === '..');
    const rest = this.fileList.filter((f) => f.name !== '..');

    rest.sort((a, b) => {
      if (a.is_dir && !b.is_dir) return -1;
      if (!a.is_dir && b.is_dir) return 1;

      let res;
      if (col === 'size') {
        res = (a.size || 0) - (b.size || 0);
      } else if (col === 'type' && this._inBin) {
        // in the Recycle Bin this column is "From": sorted by where the items were
        res = String(a.original_path || '').localeCompare(String(b.original_path || ''));
      } else if (col === 'type') {
        const extA = (a.name.split('.').pop() || '').toLowerCase();
        const extB = (b.name.split('.').pop() || '').toLowerCase();
        res = extA.localeCompare(extB);
      } else if (col === 'mtime') {
        res = (a.mtime || 0) - (b.mtime || 0);
      } else {
        res = NAME_ORDER
          ? NAME_ORDER.compare(a.name || '', b.name || '') // a collator: much faster than localeCompare on big folders
          : (a.name || '').localeCompare(b.name || '', undefined, { numeric: true, sensitivity: 'base' });
      }
      return res * dir;
    });

    this.fileList = upItem ? [upItem, ...rest] : rest;
  }

  updateSortHeaderUI() {
    const cols = [
      { el: this.colName, key: 'name' },
      { el: this.colType, key: 'type' },
      { el: this.colSize, key: 'size' },
      { el: this.colMtime, key: 'mtime' },
    ];
    cols.forEach(({ el, key }) => {
      if (!el) return;
      const isCurrent = this.currentSortBy === key;
      el.classList.toggle('sorted', isCurrent);
      let icon = el.querySelector('.fm-sort-icon');
      if (!icon) {
        // a language pass rewrites the header's words and takes the arrow's place with them
        icon = document.createElement('span');
        icon.className = 'fm-sort-icon';
        el.appendChild(icon);
      }
      icon.textContent = isCurrent ? (this.currentSortDir === 'asc' ? ' ▲' : ' ▼') : '';
      icon.setAttribute('aria-hidden', 'true'); // the label says it (NUX-7)
      // a button that sorts, whose name says how: the header row isn't part of a grid, so no
      // columnheader role (axe: aria-required-parent)
      el.setAttribute('role', 'button');
      el.setAttribute('tabindex', '0');
      // the words sit in their own element, so a language pass changes them and leaves the arrow
      const name = (
        el.querySelector('.fm-col-label')?.textContent ??
        [...el.childNodes]
          .filter((n) => n.nodeType === 3)
          .map((n) => n.nodeValue)
          .join('')
      ).trim();
      const dir = this.currentSortDir === 'asc' ? t('fm.sort_asc', 'Ascending') : t('fm.sort_desc', 'Descending');
      el.setAttribute('aria-label', isCurrent ? `${name} (${dir})` : name);
      el.setAttribute('aria-pressed', isCurrent ? 'true' : 'false');
    });
  }

  /** "Add photos" on a phone (ADR 0023), loaded when asked for. */
  openPhoneUpload() {
    return import('./fm-phone-upload.js').then((m) => m.openPhoneUpload(this));
  }

  /** "Upload a folder…" on a desktop: the browser's folder picker, then as a drop of that folder. */
  uploadFolder() {
    return pickFolder((entries) => this.uploadExtractedEntries(entries));
  }

  /** A drop of folders: their folders are made first, then the files go the same way as any upload. */
  async uploadExtractedEntries(entries, targetPath = null) {
    if (!entries || entries.length === 0) return;
    const { dirs, items } = planDrop(entries, targetPath || this.currentPath);
    for (const dir of dirs) {
      try {
        await api.post('/api/mkdir', { path: dir });
      } catch (_) {
        /* it is there already, or the file's own upload says what is wrong */
      }
    }
    const res = await uploadAll(items);
    if (res.uploaded > 0 || dirs.length) announceChange([targetPath || this.currentPath]);
    return res;
  }
}

/** The window class under the name the next phase builds on (tabs and split view put panes in it). */
export const ExplorerWindow = FileManagerWindow;

const ICONS = {
  folder:
    '<svg viewBox="0 0 24 24" width="18" stroke="currentColor" fill="#eab308" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path></svg>',
  file: '<svg viewBox="0 0 24 24" width="18" stroke="currentColor" fill="none" aria-hidden="true"><path d="M13 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"></path><polyline points="13 2 13 9 20 9"></polyline></svg>',
  cloud:
    '<svg viewBox="0 0 24 24" width="18" height="18" stroke="#4fd8c4" fill="rgba(79,216,196,0.2)" stroke-width="2" aria-hidden="true"><path d="M18 10h-1.26A8 8 0 1 0 9 20h9a5 5 0 0 0 0-10z"></path></svg>',
  disk: '<svg viewBox="0 0 24 24" width="18" height="18" stroke="#a855f7" fill="rgba(168,85,247,0.2)" stroke-width="2" aria-hidden="true"><rect x="2" y="4" width="20" height="16" rx="2"></rect><circle cx="12" cy="12" r="4"></circle><circle cx="12" cy="12" r="1"></circle></svg>',
  folderBig:
    '<svg viewBox="0 0 24 24" width="44" height="44" stroke="currentColor" stroke-width="1.5" fill="#eab308" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path></svg>',
  fileBig:
    '<svg viewBox="0 0 24 24" width="40" height="40" stroke="currentColor" stroke-width="1.5" fill="none" aria-hidden="true"><path d="M13 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"></path><polyline points="13 2 13 9 20 9"></polyline></svg>',
  upBig:
    '<svg viewBox="0 0 24 24" width="40" height="40" stroke="currentColor" stroke-width="1.5" fill="none" aria-hidden="true"><line x1="12" y1="19" x2="12" y2="5"></line><polyline points="5 12 12 5 19 12"></polyline></svg>',
};

/** The list's grid role, its name, and how many rows it has in all (a screen reader hears "row 5 of 900"). */
/**
 * The second pane of split view (FM phase 2): a File Explorer pane of its own (folder, history,
 * selection, search, toolbar and list) inside its window, beside the first pane. It has no title
 * bar, no dock entry, no folder tree and no details panel: those are the window's. Files dragged
 * between the two panes move or copy as between two windows.
 */
class SplitSide extends FileManagerWindow {
  /** @param {FileManagerWindow} host @param {ExplorerPane} pane */
  constructor(host, pane) {
    super(`${host.id}-side`, `${host.dockId}-side`, pane.currentPath);
    this.host = host;
    this.prefix = `${host.prefix}side-`;
    this.pane = pane;
    this.viewMode = host.viewMode;
    this.showHidden = host.showHidden;
    this.currentSortBy = host.currentSortBy;
    this.currentSortDir = host.currentSortDir;
  }

  initDOM() {
    if (this.windowEl && this.windowEl.isConnected) return;
    this.windowEl = insertSplitSide(
      this.host.windowEl,
      { id: this.id, prefix: this.prefix },
      this.viewMode,
      this.showHidden
    );
    const contentEl = /** @type {HTMLElement | null} */ (this.windowEl?.querySelector('.fm-content'));
    if (contentEl) contentEl.style.position = 'relative';
    // the window's own: its details panel, transfers, other windows, split view and the preview pane
    this.windowEl
      ?.querySelectorAll(
        ':scope > .fm-toolbar :is(.fm-btn-inspector-toggle, .fm-btn-transfers-toggle, .fm-new-win-btn, .fm-organize-btn, .fm-split-btn, .fm-preview-btn)'
      )
      .forEach((el) => el.remove());
  }

  restoreSavedBounds() {}

  placeIfUnplaced() {}

  getTitle() {
    return this.host.getTitle();
  }

  isOpen() {
    return super.isOpen() && this.host.isOpen();
  }

  markUsed() {
    _activeFmInstance = this;
    _recent.touch(this.host.id);
    const dockWin = window.DockManager?.windows?.[this.host.dockId];
    if (dockWin) dockWin.lastUsed = Date.now();
    this.host.markSide(1);
  }

  open() {
    if (!this.windowEl || !this.windowEl.isConnected) {
      this.init();
      _fmInstances.set(this.id, this);
    }
    return this.showPane();
  }

  minimize() {
    this.host.minimize();
  }

  toggleMaximize() {
    this.host.toggleMaximize();
  }
}

function gridRole(list, count) {
  list.setAttribute('role', 'grid');
  list.setAttribute('aria-label', t('fmx.files', 'Files'));
  list.setAttribute('data-i18n-aria-label', 'fmx.files');
  list.setAttribute('aria-multiselectable', 'true');
  if (count) list.setAttribute('aria-rowcount', String(count));
  else list.removeAttribute('aria-rowcount');
}

/** Narrows a window's shown list to its typed search; with no search, everything shows. */
function narrowBySearch(win) {
  if (!win.searchQuery) {
    win.isSearching = false;
    win.fileList = [...(win.rawFileList || [])];
    return;
  }
  win.isSearching = true;
  const q = win.searchQuery.toLowerCase();
  win.fileList = (win.rawFileList || []).filter((f) => f.name === '..' || f.name.toLowerCase().includes(q));
}

/** True for an item that was cut and waits to be pasted. */
function isCut(path) {
  return Boolean(_clipboard && _clipboard.action === 'move' && _clipboard.items && _clipboard.items.includes(path));
}

/** A narrow window (a phone) shows its rows as cards, like the Apps window on a phone. */
function isPhoneCards(windowEl) {
  if (!windowEl) return false;
  const w = windowEl.clientWidth || 0;
  return (w > 0 && w <= 520) || (w === 0 && isCompact());
}

/** The sort and the hidden-items switch for /api/browse: the server sorts and leaves dot items out. */
function listingQuery(fm) {
  const hidden = fm.showHidden ? 1 : 0;
  return `&sort=${fm.currentSortBy || 'name'}&order=${fm.currentSortDir || 'asc'}&hidden=${hidden}`;
}

/** The items of a search answer: `results` from a newer server, `items` from an older one; each
 *  marked as a search result so the list says where it lives. */
function searchItems(res) {
  const list = Array.isArray(res?.results) ? res.results : Array.isArray(res?.items) ? res.items : null;
  return list ? list.map((it) => ({ ...it, _found: true })) : null;
}

/** The folder File Explorer last showed in this browser: a new window starts there. */
function lastFolder() {
  try {
    return localStorage.getItem('kiboto_fm_last_path') || fmHome();
  } catch {
    return fmHome();
  }
}

function rememberFolder(path) {
  try {
    localStorage.setItem('kiboto_fm_last_path', path);
  } catch (_) {
    /* a private window: the window keeps its folder anyway */
  }
}

function readJson(key) {
  try {
    return JSON.parse(localStorage.getItem(key) || 'null');
  } catch {
    return null;
  }
}

/** A window's own saved size and place (the window manager keeps them by dock id), or null. */
function savedBoundsFor(dockId) {
  const all = loadSavedWindowBounds();
  const b = all && all[dockId];
  return b && b.left != null && b.top != null && b.width > 50 ? b : null;
}

export function isFmModalBlocking() {
  const modals = document.querySelectorAll(
    '.smart-modal-backdrop.open:not(.window-minimized):not(#management-modal-overlay):not(#console-modal-overlay):not(#container-inspector-overlay):not(#stack-inspector-overlay), ' +
      '#modal-fm-collision.open, ' +
      '#confirm-toast-backdrop.open, ' +
      '#confirm-toast-modal.open, ' +
      '#mobile-sheet-backdrop.open, ' +
      '.quicklook-modal-overlay, ' +
      // a native dialog ("Add photos" on a phone): Delete there opened a delete prompt behind it
      'dialog[open]'
  );
  // any one shown blocks: a hidden one found first no longer hides a dialog that is open
  return [...modals].some(
    (modal) =>
      /** @type {HTMLElement} */ (modal).style.display !== 'none' &&
      !modal.classList.contains('hidden') &&
      !modal.classList.contains('window-minimized')
  );
}

export function scrollIndexIntoView(idx) {
  const inst = getActiveFmInstance();
  if (inst) inst.scrollIndexIntoView(idx);
}

export function isFmActive(win) {
  if (win) {
    if (win.style.display === 'none' || win.classList.contains('window-minimized')) return false;
    if (document.activeElement && win.contains(document.activeElement)) return true;
    if (win.classList.contains('active-window')) return true;
    const inst = _fmInstances.get(win.id);
    if (inst && window.DockManager && window.DockManager.activeId === inst.dockId) return true;
    if (_activeFmInstance && _activeFmInstance.windowEl === win && _activeFmInstance.isOpen()) {
      if (!isFmModalBlocking()) {
        const otherActiveWin = document.querySelector(
          '.os-window.active-window:not(.file-manager-window), .management-window.active-window, .container-inspector-window.active-window'
        );
        if (!otherActiveWin) return true;
      }
    }
    if (!window.DockManager && win.style.display !== 'none') return true;
    return false;
  }
  const activeInst = getActiveFmInstance();
  if (activeInst && activeInst.windowEl) {
    return isFmActive(activeInst.windowEl);
  }
  const defaultWin = document.getElementById('file-manager-window');
  if (!defaultWin) return false;
  return isFmActive(defaultWin);
}

export function getFmSelectedPaths() {
  const inst = getActiveFmInstance();
  return inst ? Array.from(inst.selectedPaths) : [];
}

export function getFmSelectionState() {
  const inst = getActiveFmInstance();
  if (!inst) {
    return { selectedPaths: [], lastSelectedIndex: -1, selectionAnchorIndex: -1 };
  }
  return {
    selectedPaths: Array.from(inst.selectedPaths),
    lastSelectedIndex: inst.lastSelectedIndex,
    selectionAnchorIndex: inst.selectionAnchorIndex,
  };
}

export function getFmViewMode() {
  const inst = getActiveFmInstance();
  return inst ? inst.viewMode : 'list';
}

export function setFmStateForTesting(opts = {}) {
  const inst = getActiveFmInstance() || _fmInstances.get('file-manager-window');
  if (inst) {
    if (opts.fileList) {
      inst.fileList = opts.fileList;
      inst.rawFileList = [...opts.fileList];
    }
    if (opts.selectedPaths) inst.selectedPaths = new Set(opts.selectedPaths);
    if (opts.lastSelectedIndex !== undefined) inst.lastSelectedIndex = opts.lastSelectedIndex;
    if (opts.selectionAnchorIndex !== undefined) inst.selectionAnchorIndex = opts.selectionAnchorIndex;
    if (opts.currentPath !== undefined) inst.currentPath = opts.currentPath;
    if (opts.viewMode !== undefined) inst.viewMode = opts.viewMode;
  }
}

export function handleFmKeydown(e) {
  if (!e || e.defaultPrevented) return;

  const target = e.target;
  const isTextInput =
    target &&
    (target.tagName === 'TEXTAREA' ||
      target.tagName === 'SELECT' ||
      target.isContentEditable ||
      (target.tagName === 'INPUT' && target.type !== 'checkbox' && target.type !== 'radio'));
  if (isTextInput) return;

  if (isFmModalBlocking()) {
    return;
  }

  let inst = null;
  if (target && typeof target.closest === 'function') {
    const winEl = target.closest('.fm-split-side, .file-manager-window');
    if (winEl && winEl.id && _fmInstances.has(winEl.id)) {
      inst = _fmInstances.get(winEl.id);
    }
  }
  if (!inst) {
    inst = getActiveFmInstance();
  }
  if (!inst || !isFmActive(inst.frame())) return;

  // Intercept File Explorer keyboard actions to prevent focus leakage to desktop icons
  const fmNavKeys = ['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight', 'Home', 'End', 'PageDown', 'PageUp'];
  const fmActKeys = ['Enter', 'Escape', 'F2', 'Delete', 'Backspace', ' '];
  const isLetterShortcut =
    (e.ctrlKey || e.metaKey) && ['a', 'c', 'x', 'v', 'd', 'f', 'n', 'z'].includes(e.key?.toLowerCase());
  const isTyping = !e.ctrlKey && !e.metaKey && !e.altKey && typeof e.key === 'string' && e.key.length === 1;

  if (
    fmNavKeys.includes(e.key) ||
    fmActKeys.includes(e.key) ||
    isLetterShortcut ||
    isNewWindowKey(e) ||
    isTabKey(e) ||
    isTyping
  ) {
    if (target && !inst.windowEl.contains(target)) {
      document.querySelectorAll('.chassis-hero-box').forEach((el) => {
        try {
          el.blur();
        } catch (_) {}
      });
      inst.ensureFocus();
    }
    inst.handleKeydown(e);
  }
}

/** Ctrl+Alt+N (⌘+⌥+N on a Mac): a new File Explorer window. The key's code, not its letter: on a
 *  Mac, Option+N types a different character. */
function isNewWindowKey(e) {
  return Boolean(
    e && (e.ctrlKey || e.metaKey) && e.altKey && !e.shiftKey && (e.code === 'KeyN' || e.key?.toLowerCase() === 'n')
  );
}

/** Windows whose element a page change removed are forgotten, with their listeners. */
function dropDetached() {
  for (const [id, inst] of _fmInstances) {
    if (!inst.windowEl || !inst.windowEl.isConnected) {
      inst.destroy(); // its listeners go too, not only its element
      _fmInstances.delete(id);
      _recent.drop(id);
      if (_activeFmInstance === inst) _activeFmInstance = null;
    }
  }
}

/** Built at start-up and never used yet: the first window waits like this until File Explorer opens. */
function isIdle(inst) {
  const dockWin = window.DockManager?.windows?.[inst.dockId];
  if (inst.host) return false; // the second pane of split view belongs to its window
  return inst.isAlive() && !inst.isOpen() && inst.historyIndex === -1 && (!dockWin || dockWin.closed);
}

/** The window with this dock id, or one waiting unopened, or a new one (built, not opened yet). */
function windowFor(dockId = null) {
  dropDetached();
  if (!dockId) {
    const idle = [..._fmInstances.values()].find(isIdle);
    if (idle) return { inst: idle, fresh: true };
  }
  const taken = new Set([..._fmInstances.values()].map((w) => slotOf(w.dockId)).filter(Boolean));
  const slot = dockId && slotOf(dockId) ? slotOf(dockId) : freeSlot(taken);
  const ids = slotIds(slot);
  const existing = _fmInstances.get(ids.id);
  if (existing) return { inst: existing, fresh: false };
  const inst = new FileManagerWindow(ids.id, ids.dockId, undefined, slot === 1);
  _fmInstances.set(ids.id, inst);
  inst.init();
  return { inst, fresh: true };
}

/**
 * Opens another File Explorer window: from "New window" in More, the dock's menu, a middle click on
 * the dock icon, Ctrl+Alt+N, "Open in a new window" on a folder, and the windows that were open
 * before a reload (`dockId` brings each back under its own number, with its own size and place).
 * @param {string | null} [path]
 * @param {{ dockId?: string, minimized?: boolean, restoring?: boolean }} [opts]
 */
export function openNewFileManagerWindow(path = null, opts = {}) {
  const from = getActiveFmInstance();
  const { inst, fresh } = windowFor(opts.dockId || null);
  if (!fresh && inst.isAlive() && opts.restoring) return inst; // already back
  let targetPath = path || (opts.restoring ? lastFolder() : from?.currentPath) || lastFolder();
  if (opts.restoring) targetPath = restoreTabs(inst) || targetPath; // its tabs and split, as they were
  inst.currentPath = targetPath;
  if (fresh && !inst.windowEl.style.left && !isCompact()) {
    // no place of its own yet: a little below and right of the others
    const count = Math.max(0, _fmInstances.size - 1);
    const maxLeft = Math.max(24, window.innerWidth - 680);
    const maxTop = Math.max(56, window.innerHeight - 480);
    inst.windowEl.style.left = `${24 + ((count * 32) % (maxLeft || 1))}px`;
    inst.windowEl.style.top = `${56 + ((count * 32) % (maxTop || 1))}px`;
    inst.windowEl.style.width = '720px';
    inst.windowEl.style.height = '500px';
  }
  inst.open(targetPath, { minimized: Boolean(opts.minimized) });
  afterOpen(inst);
  return inst;
}
window.openNewFileManagerWindow = openNewFileManagerWindow;

export function closeAllFileManagerWindows() {
  const instances = Array.from(_fmInstances.values());
  instances.forEach((inst) => {
    inst.destroy();
  });
  _activeFmInstance = null;
}
window.closeAllFileManagerWindows = closeAllFileManagerWindows;
window.getActiveFmInstance = getActiveFmInstance;

/**
 * Opens File Explorer: the dock icon, the desktop icon and "open this folder" from other apps.
 * The window used last comes forward (owner's decision 1), showing `path` when one is given; a
 * window is opened only when none is.
 */
export function openFileManager(path = null) {
  if (!window._fmInitialized) initFileManager();
  dropDetached();
  const open = [..._fmInstances.values()].filter((w) => w.isAlive() && window.DockManager?.windows?.[w.dockId]);
  const lastId = _recent.pick(open.map((w) => w.id));
  const target = (lastId && _fmInstances.get(lastId)) || windowFor(open.length ? null : 'fm').inst;
  target.open(path || (target.isAlive() && open.includes(target) ? target.currentPath : lastFolder()));
  // others hear that it opened; it is not opened a second time (that read the folder and the roots twice: Files 5)
  KibotoEventBus.emit('window:open', { id: 'file-manager-window', path: path || undefined, opened: true });
  return target;
}
window.openFileManager = openFileManager;

/**
 * "Search files for …" in Start's search: File Explorer from the home folder, searching the names
 * and the text inside files (names only for guests, who have no text search).
 * @param {string} words
 */
export async function searchFiles(words) {
  const q = String(words || '').trim();
  const fm = openFileManager(fmHome());
  if (!q || !fm) return;
  await fm._opening;
  if (!isGuest()) {
    fm._match = 'content';
    if (fm.matchSelect) fm.matchSelect.value = 'content';
  }
  if (fm.searchInput) fm.searchInput.value = q;
  await fm.executeBackendSearch(q);
}

window.navigateToPath = (path = null) => {
  if (typeof window.openFileManager === 'function') {
    window.openFileManager(path);
  } else {
    KibotoEventBus.emit('window:open', { id: 'file-manager-window', path: path || undefined });
  }
};

window.openRecycleBin = () => {
  const target = `${fmHome()}/.RecycleBin`; // the bin of the server's main pool (Files finding 28)
  KibotoEventBus.emit('window:open', { id: 'file-manager-window', path: target });
};

/**
 * A change to folders, made in this browser (a rename, a new folder, an upload, a delete): the
 * windows showing those folders reload where they are; the others stay as they were.
 * @param {string[]} dirs no folders: every window reloads
 */
export function announceChange(dirs) {
  forgetFolderSizes(dirs);
  KibotoEventBus.emit('fm:refresh', { dirs });
}

const ECHO_MS = 1500;

function trimDir(d) {
  return String(d || '').replace(/\/+$/, '') || '/';
}

/**
 * The reload after a change: only the windows showing a changed folder, once, keeping their
 * scroll, selection and search, and never asking to wake a disk (every window reloaded twice,
 * jumped to the top and asked to wake a sleeping disk after any copy anywhere).
 */
function onFolderChange(payload) {
  const dirs = payload && Array.isArray(payload.dirs) ? payload.dirs : null;
  if (dirs) forgetFolderSizes(dirs);
  const now = Date.now();
  for (const inst of _fmInstances.values()) {
    if (!inst.isOpen() || !concerns(inst.currentPath, dirs)) continue;
    // the server's word about a change this window announced itself arrives a moment later: once is enough
    const last = inst._lastChange;
    const echo =
      last && now - last.at < ECHO_MS && (!last.dirs || (dirs && dirs.every((d) => last.dirs.has(trimDir(d)))));
    if (echo) continue;
    inst._lastChange = { at: now, dirs: dirs ? new Set(dirs.map(trimDir)) : null };
    inst.refresh({ background: true });
  }
}

export function initFileManager() {
  if (window._fmInitialized) return;
  window._fmInitialized = true;
  dropDetached();

  // the first window is built (hidden) so the desktop's first click opens it at once
  const { inst: first } = windowFor('fm');
  if (!_activeFmInstance) _activeFmInstance = first;

  const fmIcon = document.getElementById('fm-desktop-icon');
  const openFm = (e) => {
    if (e && e.type === 'touchend') e.preventDefault();
    document.querySelectorAll('.chassis-hero-box').forEach((el) => {
      try {
        el.blur();
      } catch (_) {}
    });
    openFileManager();
  };

  if (fmIcon) {
    const blurDesktopIcons = () => {
      document.querySelectorAll('.chassis-hero-box').forEach((el) => {
        try {
          el.blur();
        } catch (_) {}
      });
    };
    fmIcon.addEventListener('mousedown', blurDesktopIcons);
    fmIcon.addEventListener('pointerdown', blurDesktopIcons);
    fmIcon.addEventListener('click', openFm);
    fmIcon.addEventListener('touchend', openFm);
    fmIcon.addEventListener('dblclick', openFm);
    fmIcon.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        openFm();
      }
    });
  }

  // listened to once for the page, however often the explorer is set up again
  if (!_busBound) {
    _busBound = true;
    KibotoEventBus.on('window:open', (payload) => {
      if (payload.id === 'file-manager-window' && !payload.opened) openFileManager(payload.path || null);
    });
    KibotoEventBus.on('fm:refresh', onFolderChange);
  }

  if (typeof document !== 'undefined' && !document._fmDocKbBound) {
    document._fmDocKbBound = true;
    document.addEventListener('keydown', handleFmKeydown);
  }
}

/**
 * Copies or moves items into a folder, asking first about names already used there.
 * - Items moved into the folder they are in are left alone.
 * - A copy into the same folder makes a second copy beside the first ("Keep both"): each item
 *   clashed with itself and the paste failed.
 * - Per-item answers go in one transfer: the server takes a choice per item.
 * @returns {Promise<{ started: boolean }>} `started` is false when nothing was started (cancelled)
 */
export async function executeTransferWithConflictCheck(sources, destinationDir, action = 'copy') {
  if (!sources || sources.length === 0) return { started: false };
  // out of a disc image only copies, and into one nothing goes (ADR 0022)
  if (sources.some(isImagePath) || isImagePath(destinationDir)) return copyOutOfImage(sources, destinationDir);
  const normDst = (destinationDir || '').replace(/\/+$/, '') || '/';
  const validSources = sources.filter((s) => {
    const normSrc = (s || '').replace(/\/+$/, '');
    return normSrc !== normDst && !normDst.startsWith(normSrc + '/');
  });

  if (validSources.length === 0) {
    showToast(t('fm.err_drop_into_self', 'Cannot move an item into itself or its own subfolder.'), 'warning');
    return { started: false };
  }

  const { same, other } = splitSameFolder(validSources, normDst);
  if (action === 'move' && !other.length) return { started: false }; // already there
  let started = false;
  try {
    if (action === 'copy' && same.length) {
      await transferCenter.startTransfer({ sources: same, destinationDir: normDst, action, policy: 'keep_both' });
      started = true;
    }
    if (!other.length) return { started };
    const checkRes = await api.post('/api/fs/conflict-check', { sources: other, destination_dir: destinationDir });
    let plan = { sources: other, policy: 'merge', policies: {} };
    if (checkRes && checkRes.has_conflict) {
      const answer = await askConflicts({ conflicts: checkRes.conflicts, action });
      if (!answer) return { started }; // cancelled: nothing moves, and what was cut stays cut
      plan = planTransfer(other, answer, (s) => clashes(checkRes.conflicts, s));
    }
    if (!plan.sources.length) return { started }; // every clash skipped
    const intoFolder = (s) => clashesWithFolder(checkRes?.conflicts, s);
    await startTracked(plan.sources, destinationDir, action, plan.policy, plan.policies, intoFolder);
    started = true;
  } catch (err) {
    showToast(t('toast.transfer_failed', 'Transfer failed: {error}', { error: err.message }), 'error');
  }
  return { started };
}

/** True when `src` is one of the clashes the server reported. */
function clashes(conflicts, src) {
  const name = String(src).replace(/\/+$/, '').split('/').pop();
  return (conflicts || []).some((c) => c.name === name || c.source === src);
}

/**
 * Starts a transfer; a finished move is remembered so Ctrl+Z can move the items back. Items
 * merged into a folder that was there are left out (`intoFolder`), and when nothing can be
 * moved back, Ctrl+Z forgets the older action rather than undo that instead.
 */
function startTracked(sources, destinationDir, action, policy, policies = {}, intoFolder = () => false) {
  const dest = String(destinationDir).replace(/\/+$/, '');
  return transferCenter.startTransfer({
    sources,
    destinationDir,
    action,
    policy,
    policies,
    onDone: (task) => {
      if (action !== 'move' || task?.status !== 'completed') return;
      const moved = movedUnderOwnName(sources, policy, policies, intoFolder);
      if (!moved.length) {
        forgetUndo();
        return;
      }
      rememberUndo({
        kind: 'move',
        items: moved.map((from) => ({ from, to: `${dest}/${String(from).replace(/\/+$/, '').split('/').pop()}` })),
      });
    },
  });
}

/**
 * The question about clashing names, then the transfer (kept for callers and tests that open it
 * directly). Resolves { started }.
 */
export async function showCollisionModal({ sources, destinationDir, action, conflicts, onResolved }) {
  const answer = await askConflicts({ conflicts, action });
  if (!answer) return { started: false };
  const plan = planTransfer(sources, answer, (s) => clashes(conflicts, s));
  if (!plan.sources.length) return { started: false };
  await transferCenter.startTransfer({
    sources: plan.sources,
    destinationDir,
    action,
    policy: plan.policy,
    policies: plan.policies,
    onDone: () => {
      if (typeof onResolved === 'function')
        onResolved({ destinationDir, sources: plan.sources, action, policy: plan.policy, policies: plan.policies });
    },
  });
  return { started: true };
}

export function openMediaOrganizerModal(initialPath = '') {
  const modal = document.getElementById('modal-media-organizer');
  if (!modal) return;

  const closeBtn = document.getElementById('modal-media-org-close-btn');
  const cancelBtn = document.getElementById('modal-media-org-cancel-btn');
  const srcInput = /** @type {HTMLInputElement} */ (document.getElementById('media-org-source-input'));
  const dstInput = /** @type {HTMLInputElement} */ (document.getElementById('media-org-dest-input'));
  const modeSelect = document.getElementById('media-org-mode-select');
  const btnPreview = /** @type {HTMLButtonElement} */ (document.getElementById('btn-media-org-preview'));
  const btnApply = /** @type {HTMLButtonElement} */ (document.getElementById('btn-media-org-apply'));
  const previewWrap = document.getElementById('media-org-preview-wrap');

  let previewItems = [];

  function closeModal() {
    modal.style.display = 'none';
    modal.classList.remove('open');
    if (btnApply) {
      btnApply.disabled = true;
      btnApply.style.opacity = '0.5';
      btnApply.style.cursor = 'not-allowed';
    }
  }

  if (closeBtn) closeBtn.onclick = closeModal;
  if (cancelBtn) cancelBtn.onclick = closeModal;
  modal.onclick = (e) => {
    if (e.target === modal) closeModal();
  };
  modal.onkeydown = (e) => {
    // Escape closes it, like every other dialog (SET-05)
    if (e.key === 'Escape') {
      e.stopPropagation();
      closeModal();
    }
  };
  if (!modal.hasAttribute('tabindex')) modal.setAttribute('tabindex', '-1');

  if (srcInput && (!srcInput.value || initialPath)) {
    srcInput.value = initialPath || `${fmHome()}/downloads`;
  }
  if (dstInput && !dstInput.value) {
    dstInput.value = `${fmHome()}/media`;
  }

  if (btnPreview) {
    btnPreview.onclick = async () => {
      const source_dir = (srcInput?.value || '').trim();
      const target_dir = (dstInput?.value || '').trim();
      if (!source_dir || !target_dir) {
        showToast(
          t('toast.please_specify_both_source_and_destination', 'Please specify both source and destination folders.'),
          'warning'
        );
        return;
      }

      btnPreview.disabled = true;
      setIconLabel(btnPreview, '⏳', t('media.org_analyzing', 'Analyzing…'));
      if (previewWrap) {
        previewWrap.innerHTML =
          '<div class="fmx-xs-muted-center"><div class="loader-spinner fmx-x-5"></div>' +
          escapeHtml(t('media.org_reading', 'Reading the file names…')) +
          '</div>';
      }

      try {
        const res = await api.post('/api/media/organize/preview', { source_dir, target_dir });
        const items = res.items || [];
        previewItems = items;

        if (items.length === 0) {
          if (previewWrap) {
            previewWrap.innerHTML =
              '<div class="fmx-xs-muted-center">' +
              escapeHtml(t('media.org_none', 'No video files found in the source folder.')) +
              '</div>';
          }
          if (btnApply) {
            btnApply.disabled = true;
            btnApply.style.opacity = '0.5';
            btnApply.style.cursor = 'not-allowed';
          }
          return;
        }

        if (previewWrap) {
          previewWrap.innerHTML = `
            <div class="fmx-row-xs-bold-muted-box">
              <span>${escapeHtml(t('media.org_found', '{count, plural, one {# file to sort:} other {# files to sort:}}', { count: items.length }))}</span>
              <span>${escapeHtml(t('media.org_schema', 'Plex / Jellyfin layout'))}</span>
            </div>
            <div class="fmx-col-3">
              ${items
                .map((it) => {
                  const isTv = it.media_type === 'tv';
                  const typeBadge = isTv
                    ? `<span class="ci-badge" style="font-size:var(--kb-fs-xs); background:rgba(168,85,247,0.15); color:var(--kb-text-ai); border:1px solid rgba(168,85,247,0.3); padding:1px 5px; border-radius:3px;">${escapeHtml(t('media.org_tv', 'TV show · S{season}E{episode}', { season: String(it.season || 1).padStart(2, '0'), episode: String(it.episode || 1).padStart(2, '0') }))}</span>`
                    : `<span class="ci-badge" style="font-size:var(--kb-fs-xs); background:rgba(51,205,184,0.15); color:var(--kb-text-accent); border:1px solid rgba(51,205,184,0.3); padding:1px 5px; border-radius:3px;">${escapeHtml(t('media.org_movie', 'Movie'))} ${it.year ? `(${it.year})` : ''}</span>`;
                  const qualBadge = `<span class="ci-badge fmx-xs-soft-box">${escapeHtml(it.resolution || '1080p')} · ${escapeHtml(it.codec || 'x264')}</span>`;

                  return `
                  <div style="padding:8px 12px; border-bottom:1px solid var(--lt-r-ffffff0a, rgba(255,255,255,0.04)); display:flex; flex-direction:column; gap:4px; font-size:var(--kb-fs-xs);">
                    <div class="fmx-row-10">
                      <div class="fmx-bold-strong">${escapeHtml(it.title || it.original_filename)}</div>
                      <div class="fmx-row-11">${typeBadge}${qualBadge}</div>
                    </div>
                    <div class="fmx-row-xs-muted-mono">
                      <span class="fmx-crit">${escapeHtml(it.original_filename)}</span>
                      <span aria-hidden="true">➔</span>
                      <span style="color:var(--lt-t-4ade80ff, #4ade80);">${escapeHtml(it.proposed_relative_path)}</span>
                    </div>
                  </div>
                `;
                })
                .join('')}
            </div>
          `;
        }

        if (btnApply) {
          btnApply.disabled = false;
          btnApply.style.opacity = '1';
          btnApply.style.cursor = 'pointer';
        }
      } catch (err) {
        showToast(t('toast.preview_failed', 'Preview failed: {error}', { error: err.message }), 'error');
        if (previewWrap) {
          previewWrap.innerHTML = `<div style="text-align:center; padding:25px; color:var(--alert, var(--lt-t-ef4444ff, #ef4444)); font-size:var(--kb-fs-xs);">${escapeHtml(t('media.org_failed', 'Failed: {error}', { error: err.message }))}</div>`;
        }
      } finally {
        btnPreview.disabled = false;
        setIconLabel(btnPreview, '🔍', t('media.preview_btn', 'Scan & preview diff'));
      }
    };
  }

  if (btnApply) {
    btnApply.onclick = async () => {
      if (!previewItems || previewItems.length === 0) return;
      const mode = modeSelect?.value || 'hardlink';
      const action = mode === 'move' ? 'move' : 'copy';
      const hardlink = mode === 'hardlink';

      btnApply.disabled = true;
      setIconLabel(btnApply, '⏳', t('media.org_running', 'Organizing…'));

      try {
        const res = await api.post('/api/media/organize/apply', {
          items: previewItems,
          action,
          hardlink,
        });

        organizeResultToasts(res, previewItems.length);
        closeModal();
        if (typeof openFileManager === 'function') {
          openFileManager(srcInput?.value || initialPath);
        }
      } catch (err) {
        showToast(
          t('toast.failed_to_execute_reorganization', 'Failed to execute reorganization: {error}', {
            error: err.message,
          }),
          'error'
        );
      } finally {
        btnApply.disabled = false;
        btnApply.textContent = t('media.apply_btn', 'Execute reorganization');
      }
    };
  }

  modal.style.display = 'flex';
  modal.classList.add('open');
}

/**
 * The share sheet of an item: a new link (to download it, or for a folder to ask for files), the
 * links already made for it, and a QR code of the new link.
 * @param {string} path
 * @param {string} fileName
 * @param {HTMLElement | null} [anchorEl]
 * @param {{ mode?: 'upload', isDir?: boolean }} [opts] `mode: 'upload'`: "Ask for files" chosen already
 */
export function openShareLinkModal(path, fileName, anchorEl = null, opts = {}) {
  const anchorRect = shareAnchorRect(anchorEl);
  const asking = opts.mode === 'upload';
  let modal = document.getElementById('modal-fm-share-link');
  if (!modal) {
    modal = document.createElement('div');
    modal.id = 'modal-fm-share-link';
    document.body.appendChild(modal);
  }
  // A pop-up window that does not block the rest: it stays open until closed, like other windows
  modal.className = 'dlg-modeless fm-share-layer';

  const safeName = escapeHtml(fileName || path.split('/').pop());

  modal.innerHTML = `
    <div class="smart-modal-window fm-share-popover" role="dialog" aria-labelledby="fm-share-title" data-dock-icon="#i-globe">
      <div class="smart-modal-header">
        <span class="smart-modal-title" id="fm-share-title"><span aria-hidden="true">${asking ? '📥' : '🔗'}</span> ${asking ? escapeHtml(t('fmshr.ask_title', 'Ask for files')) : t('fm.share_title', 'Share link')}</span>
        <div class="os-window-controls">
          <button type="button" id="fm-share-close" class="win-btn close-btn" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"></button>
        </div>
      </div>
      <div class="smart-modal-body fm-share-body">
      <div class="fmx-xs-muted-3">
        ${
          asking
            ? t('fmshr.ask_intro', "A link people use to send files into {name}. They don't see what is in it.", {
                name: `<strong class="fmx-strong">${safeName}</strong>`,
              })
            : t('fm.share_intro', 'A download link for {name} that anyone who has it can use.', {
                name: `<strong class="fmx-strong">${safeName}</strong>`,
              })
        }
      </div>

      <div id="fm-share-create-section">
        <div class="form-group fmx-x-6">
          <label class="fmx-xs-semi-muted" for="fm-share-expires">${t('fm.share_expires', 'The link works for')}</label>
          <select class="fmx-xs-strong-box" id="fm-share-expires">
            <option value="1">${t('fm.share_1h', '1 hour')}</option>
            <option value="24" selected>${t('fm.share_1d', '1 day')}</option>
            <option value="168">${t('fm.share_7d', '7 days')}</option>
            <option value="720">${t('fm.share_30d', '30 days')}</option>
            <option value="0">${t('fm.share_never', 'Always')}</option>
          </select>
        </div>

        <div class="form-group fmx-x-6">
          <label class="fmx-xs-semi-muted" for="fm-share-password">${t('fm.share_password', 'Password (optional)')}</label>
          <input class="fmx-xs-strong-box" type="password" id="fm-share-password" placeholder="${t('ui.leave_empty_for_public_access', 'Leave empty for public access')}" />
        </div>

        <div class="form-group fmx-x-4" id="fm-share-upload-row" hidden>
          <label class="fmx-xs-semi-muted"><input type="checkbox" id="fm-share-upload"${asking ? ' checked' : ''} /> ${escapeHtml(t('fm.share_upload', "Let people send files into this folder instead (they can't see what is in it)"))}</label>
        </div>

        <div class="form-group fmx-x-4">
          <label class="fmx-xs-semi-muted" for="fm-share-max-dl">${t('fm.share_max', 'Most downloads (optional)')}</label>
          <input class="fmx-xs-strong-box" type="number" id="fm-share-max-dl" min="1" placeholder="${t('ui.unlimited', 'Unlimited')}" />
        </div>

        <div id="fm-share-links" class="fm-share-links-box"></div>

        <div class="fmx-row-12">
          <button id="fm-share-mine" class="btn-pill-toggle is-ghost">${t('links.see_mine', 'See my links')}</button>
          <button id="fm-share-cancel" class="btn-pill-toggle">${t('common.cancel', 'Cancel')}</button>
          <button id="fm-share-submit" class="btn-pill-toggle active is-primary"><span aria-hidden="true">✨</span> ${escapeHtml(t('ui.generate_share_link', 'Generate share link'))}</button>
        </div>
      </div>

      <div id="fm-share-result-section" style="display: none;">
        <div style="padding: 12px; border-radius: 8px; background: rgba(51, 205, 184, 0.08); border: 1px solid rgba(51, 205, 184, 0.25); margin-bottom: 16px;">
          <div class="fmx-xs-semi-accent">${t('fm.share_made', 'Here is the link:')}</div>
          <div class="fmx-row-13">
            <input class="fmx-xs-strong-mono-box-grow" type="text" id="fm-share-url-output" readonly />
            <button id="fm-share-copy-btn" class="btn-pill-toggle active is-primary">📋 ${t('fm.ctx_copy', 'Copy')}</button>
          </div>
          <div id="fm-share-qr" class="fm-share-qr" hidden></div>
        </div>
        <div class="fmx-xs-muted-3" id="fm-share-meta-info"></div>
        <div class="fmx-row-14">
          <button id="fm-share-away" class="btn-pill-toggle" hidden>${t('fm.share_make_away', 'Make links work away from home')}</button>
          <button id="fm-share-done" class="btn-pill-toggle">${t('btn.done', 'Done')}</button>
        </div>
      </div>
      </div>
    </div>
  `;

  const closeModal = () => {
    modal.style.display = 'none';
    modal.classList.remove('open');
  };
  // Esc closes it while it has focus
  modal.querySelector('.fm-share-popover')?.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      closeModal();
    }
  });

  const closeBtn = modal.querySelector('#fm-share-close');
  if (closeBtn) closeBtn.onclick = closeModal;
  const cancelBtn = modal.querySelector('#fm-share-cancel');
  if (cancelBtn) cancelBtn.onclick = closeModal;

  const mineBtn = /** @type {HTMLButtonElement | null} */ (modal.querySelector('#fm-share-mine'));
  if (mineBtn) mineBtn.onclick = () => import('./shared-links.js').then((m) => m.openSharedLinks());

  const submitBtn = /** @type {HTMLButtonElement} */ (modal.querySelector('#fm-share-submit'));
  if (submitBtn) {
    submitBtn.onclick = async () => {
      const expSelect = /** @type {HTMLSelectElement} */ (modal.querySelector('#fm-share-expires'));
      const expHours = expSelect ? parseInt(expSelect.value, 10) : 24;
      const pwdInput = /** @type {HTMLInputElement} */ (modal.querySelector('#fm-share-password'));
      const pwd = pwdInput ? pwdInput.value.trim() : '';
      if (!(expHours > 0) && !pwd) {
        // the server refuses it too (SET-01): say so here, where the password can be typed
        showToast(t('links.always_needs_password', 'A link that never ends needs a password.'), 'error');
        /** @type {HTMLElement | null} */ (pwdInput)?.focus();
        return;
      }
      submitBtn.disabled = true;
      submitBtn.textContent = t('ui.generating', 'Generating…');
      const maxDlInput = /** @type {HTMLInputElement} */ (modal.querySelector('#fm-share-max-dl'));
      const maxDl = maxDlInput ? parseInt(maxDlInput.value, 10) : 0;
      const upload = Boolean(/** @type {HTMLInputElement | null} */ (modal.querySelector('#fm-share-upload'))?.checked);

      try {
        const res = await api.post('/api/fs/share-links', {
          path,
          expires_hours: expHours > 0 ? expHours : null,
          password: pwd || null,
          max_downloads: maxDl > 0 && !upload ? maxDl : null,
          kind: upload ? 'upload' : 'download', // a send-me-files link (NFEAT-2)
        });

        // from anywhere when public links are on (NFEAT-2), else this NAS's own address
        const fullUrl = res.public_url || `${window.location.origin}${res.url}`;
        const createSec = modal.querySelector('#fm-share-create-section');
        const resSec = modal.querySelector('#fm-share-result-section');
        if (createSec) createSec.style.display = 'none';
        if (resSec) resSec.style.display = 'block';
        const popEl = modal.querySelector('.fm-share-popover');
        if (popEl) placePopover(popEl, anchorRect); // taller now: keep it on screen

        const urlInput = /** @type {HTMLInputElement} */ (modal.querySelector('#fm-share-url-output'));
        if (urlInput) urlInput.value = fullUrl;

        // Auto-copy
        copyTextToClipboard(fullUrl);
        showToast(
          t('toast.share_link_generated_and_copied_to', 'Share link generated and copied to clipboard!'),
          'success'
        );

        const copyBtn = modal.querySelector('#fm-share-copy-btn');
        const qrBox = /** @type {HTMLElement | null} */ (modal.querySelector('#fm-share-qr'));
        if (copyBtn && qrBox) {
          qrBox.hidden = true;
          qrBox.replaceChildren();
          copyBtn.after(qrToggle(qrBox, fullUrl)); // a phone's camera reads the link (FM phase 2)
        }
        if (copyBtn) {
          copyBtn.onclick = () => {
            copyTextToClipboard(fullUrl);
            showToast(t('toast.link_copied_to_clipboard', 'Link copied to clipboard!'), 'success');
          };
        }

        const metaEl = modal.querySelector('#fm-share-meta-info');
        if (metaEl) {
          const parts = [
            res.expires_at
              ? t('fm.share_expires_in', 'Expires in {n, plural, one {# hour} other {# hours}}', { n: expHours })
              : t('fm.share_never_expires', 'Never expires'),
          ];
          if (res.has_password) parts.push(t('fm.share_pw_protected', 'Password protected'));
          if (res.max_downloads)
            parts.push(
              t('fm.share_max_dl', 'At most {n, plural, one {# download} other {# downloads}}', {
                n: res.max_downloads,
              })
            );
          if (res.kind === 'upload')
            parts.push(t('fm.share_upload_meta', 'People can send files here but not see what is in the folder'));
          parts.push(
            res.public_url
              ? t('fm.share_anywhere', 'Works from anywhere')
              : t('fm.share_home_only', 'Works at home and on your tailnet')
          );
          metaEl.textContent = parts.join(' • ');
        }

        const doneBtn = modal.querySelector('#fm-share-done');
        if (doneBtn) doneBtn.onclick = closeModal;
        showAwayButton(modal, res, closeModal);
      } catch (err) {
        showToast(
          t('toast.failed_to_create_share_link', 'Failed to create share link: {error}', { error: err.message }),
          'error'
        );
        submitBtn.disabled = false;
        setIconLabel(submitBtn, '✨', t('ui.generate_share_link', 'Generate share link'));
      }
    };
  }

  // a folder can also receive files (NFEAT-2)
  const fmInst = /** @type {any} */ (window).getActiveFmInstance?.();
  const isDir = opts.isDir ?? (asking || Boolean(fmInst?.fileList?.find((f) => f.path === path)?.is_dir));
  const uploadRow = /** @type {HTMLElement | null} */ (modal.querySelector('#fm-share-upload-row'));
  if (uploadRow) uploadRow.hidden = !isDir;
  showLinkList(/** @type {HTMLElement | null} */ (modal.querySelector('#fm-share-links')), path).catch((err) =>
    console.warn('Share links unavailable:', err)
  );
  modal.style.display = 'flex';
  modal.classList.add('open');
  const pop = modal.querySelector('.fm-share-popover');
  if (pop) placePopover(pop, anchorRect);
  modal.querySelector('#fm-share-expires')?.focus();
}

if (typeof window !== 'undefined') {
  window.openShareLinkModal = openShareLinkModal;
}
