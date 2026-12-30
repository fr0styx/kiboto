/**
 * Built-in multi-tab Text & Config Editor app.
 * Loaded lazily on first open (0 B first-load budget).
 */
import { ApiError, api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatBytes, formatDateTime } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { addLateIcons } from '../../icons/late-icons.js';
import { currentUser } from '../../route-access.js';
import { watchSideScroll } from '../../side-scroll.js';
import { signedUrl, SHORT_URL_SECS } from '../../signed-url.js';
import { showToast } from '../../toast.js';
import { uiButton } from '../../ui/primitives.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import { setStateHooks, peekPendingAppState, applyPendingAppState } from '../dock/app-state-registry.js';
import { renderMarkdown } from '../viewer-kit.js';
import {
  CHECKABLE_LANGS,
  ENCODING_LABELS,
  FORMATTABLE_LANGS,
  LANG_LABELS,
  applyAutoPair,
  applyIndent,
  computeAutoIndent,
  deleteCurrentLine,
  isEditableName,
  moveLines,
  toggleLineComment,
  computeLineDiff,
  copyPathFor,
  diffStats,
  encodingLabel,
  expandReplacement,
  highlightCode,
  isMarkdownFile,
  languageLabel,
  lineColToOffset,
  parseLineColInput,
  searchMatches,
  validateJsonClient,
} from './editor-formats.js';
import '../../styles/editor-lazy.css';
import { attachMobileOverflowBar } from '../../ui/mobile-primitives.js';

await loadTexts('editor');
addLateIcons();

export const WIN_ID = 'editor-window';
export const DOCK_ID = 'editor';
export const ICON = '#i-editor';
const MAX_VERSION_DIFF_BYTES = 2 * 1024 * 1024;
const MAX_COPY_ATTEMPTS = 20;
const RECENT_STORAGE_PREFIX = 'kiboto_editor_recent_v1:';
const EDITOR_DRAFT_PREFIX = 'kiboto:editor:draft:';
const MAX_EDITOR_DRAFT_BYTES = 256 * 1024;
const MAX_RESTORED_TABS = 10;
const PREFS_STORAGE_PREFIX = 'kiboto_editor_prefs_v1:';
const MAX_RECENT_FILES = 6;
const VALIDATION_DEBOUNCE_MS = 450;
const EDITOR_DRAFT_DEBOUNCE_MS = 450;
const FIND_DEBOUNCE_MS = 100;
const HEAVY_DEBOUNCE_CHARS = 8 * 1024;
const LARGE_FILE_CHARS = 128 * 1024;
const LARGE_INPUT_DEBOUNCE_MS = 120;
const VERSION_SAVED = '__saved__';
const VERSION_DISK = '__disk__';

const IC_CHECK = '<svg class="ed-svg" viewBox="0 0 24 24" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>';
const IC_SHIELD =
  '<svg class="ed-svg" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><polyline points="9 12 11 14 15 10"/></svg>';
const IC_LOCK =
  '<svg class="ed-svg" viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>';
const IC_BACK = '<svg class="ed-svg" viewBox="0 0 24 24" aria-hidden="true"><polyline points="15 18 9 12 15 6"/></svg>';
const IC_FILE =
  '<svg class="ed-svg" viewBox="0 0 24 24" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>';
const IC_PLUS =
  '<svg class="ed-svg" viewBox="0 0 24 24" aria-hidden="true"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>';

/**
 * @typedef {{
 *   state: 'valid' | 'invalid' | 'checking',
 *   error: string,
 *   line: number | null,
 *   col: number | null,
 * }} EditorValidation
 */

/**
 * @typedef {{
 *   id: string,
 *   path: string,
 *   name: string,
 *   content: string,
 *   savedContent: string,
 *   size: number,
 *   mtimeMs: number | null,
 *   encoding: string,
 *   savedEncoding: string,
 *   reopenEncoding: string,
 *   etag: string | null,
 *   eol: 'lf' | 'crlf',
 *   savedEol: 'lf' | 'crlf',
 *   language: string,
 *   langOverride: boolean,
 *   writable: boolean,
 *   dirty: boolean,
 *   loading: boolean,
 *   saving: boolean,
 *   error: string,
 *   asleep: boolean,
 *   lazy: boolean,
 *   _pendingCursor?: number,
 *   _pendingScroll?: number,
 *   conflict: boolean,
 *   savedHere?: boolean,
 *   pendingSaveAs: string,
 *   pendingRevert: boolean,
 *   previewMode: 'edit' | 'split' | 'preview',
 *   diffMode: boolean,
 *   versions: Array<{ id: string, label?: string, created?: string, mtime?: number, size?: number }>,
 *   selectedVersion: string,
 *   diffOldText: string | null,
 *   validation: EditorValidation | null,
 *   validationSeq: number,
 * }} EditorTab
 */

/** @typedef {{ path: string, name: string, ts: number }} RecentEntry */
/** @typedef {{ wordWrap: boolean, indent: 'spaces-2' | 'spaces-4' | 'tabs', fontSize: 'sm' | 'md' | 'lg', together: boolean, sidebarOpen: boolean }} EditorPrefs */

/** @type {EditorPrefs} */
const DEFAULT_PREFS = { wordWrap: false, indent: 'spaces-2', fontSize: 'md', together: false, sidebarOpen: false };

const dm = () => /** @type {any} */ (window).DockManager;
const appTitle = () => t('ed.title', 'Editor');

function isInspectorOverlayMode(win = document.getElementById(WIN_ID)) {
  if (typeof window === 'undefined') return false;
  if (document.body?.classList?.contains('phone-shell') || document.body?.classList?.contains('mobile-mode')) {
    return true;
  }
  if (window.innerWidth <= 768) return true;
  if (win && win.clientWidth > 0 && win.clientWidth <= 820) return true;
  return false;
}

function defaultInspectorOpen(win = document.getElementById(WIN_ID)) {
  return !isInspectorOverlayMode(win);
}

function canOpenTerminal(user = currentUser?.()) {
  if (!user) return false;
  const role = String(user.role_id || user.role || '').toLowerCase();
  if (role === 'admin' || role === 'owner') return true;
  const scopes = Array.isArray(user.scopes) ? user.scopes : [];
  return scopes.includes('*') || scopes.includes('system:config');
}

function activeUsername(user = currentUser?.()) {
  const name = typeof user?.username === 'string' ? user.username.trim() : '';
  return name || '';
}

function activeUserKey(user = currentUser?.()) {
  if (user && user.id !== undefined && user.id !== null && String(user.id).trim() !== '') {
    return `id:${String(user.id).trim()}`;
  }
  const name = activeUsername(user);
  return name ? `name:${name}` : '';
}

function recentStorageKey(username = activeUsername()) {
  return username ? `${RECENT_STORAGE_PREFIX}${encodeURIComponent(username)}` : '';
}

function prefsStorageKey(username = activeUsername()) {
  return username ? `${PREFS_STORAGE_PREFIX}${encodeURIComponent(username)}` : '';
}

function normalizeEncoding(enc) {
  const key = String(enc || 'utf-8')
    .trim()
    .toLowerCase();
  return Object.prototype.hasOwnProperty.call(ENCODING_LABELS, key) ? key : 'utf-8';
}

/** @returns {EditorPrefs} */
function normalizePrefs(rawPrefs) {
  const p = rawPrefs && typeof rawPrefs === 'object' ? rawPrefs : {};
  const indent = p.indent === 'spaces-4' || p.indent === 'tabs' ? p.indent : 'spaces-2';
  const fontSize = p.fontSize === 'sm' || p.fontSize === 'lg' ? p.fontSize : 'md';
  return {
    wordWrap: Boolean(p.wordWrap),
    indent,
    fontSize,
    together: p.together === true,
    sidebarOpen: p.sidebarOpen === true,
  };
}

/** @returns {EditorPrefs} */
function loadPrefsFor(username) {
  const key = prefsStorageKey(username);
  if (!key) return { ...DEFAULT_PREFS };
  try {
    const rawVal = window.localStorage?.getItem(key);
    if (!rawVal) return { ...DEFAULT_PREFS };
    return normalizePrefs(JSON.parse(rawVal));
  } catch {
    return { ...DEFAULT_PREFS };
  }
}

function savePrefsFor(username, prefs) {
  const key = prefsStorageKey(username);
  if (!key) return;
  try {
    window.localStorage?.setItem(key, JSON.stringify(normalizePrefs(prefs)));
  } catch {
    // Ignore storage quota / private-mode restrictions.
  }
}

/** @returns {RecentEntry[]} */
function loadRecentFilesFor(username) {
  const key = recentStorageKey(username);
  if (!key) return [];
  try {
    const rawVal = window.localStorage?.getItem(key);
    if (!rawVal) return [];
    const parsed = JSON.parse(rawVal);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item) => item && typeof item.path === 'string' && item.path.trim())
      .slice(0, MAX_RECENT_FILES)
      .map((item) => ({
        path: String(item.path),
        name: String(item.name || item.path.split('/').pop() || item.path),
        ts: Number(item.ts) || 0,
      }));
  } catch {
    return [];
  }
}

function saveRecentFilesFor(username, entries) {
  const key = recentStorageKey(username);
  if (!key) return;
  try {
    window.localStorage?.setItem(key, JSON.stringify(entries));
  } catch {
    // Ignore storage quota / private-mode restrictions.
  }
}

function utf8Bytes(text) {
  const str = String(text ?? '');
  if (typeof TextEncoder !== 'undefined') return new TextEncoder().encode(str).length;
  return str.length;
}

/** @param {EditorTab} tab */
function isTabDirty(tab) {
  return tab.content !== tab.savedContent || tab.eol !== tab.savedEol || tab.encoding !== tab.savedEncoding;
}

/** @type {EditorTab[]} */
let _tabs = [];
let _activeId = '';
let _nextSeq = 1;
let _recentUser = activeUsername();
let _recentUserKey = activeUserKey();
/** @type {EditorPrefs} */
let _prefs = _recentUser ? loadPrefsFor(_recentUser) : { ...DEFAULT_PREFS };
let _wordWrap = _prefs.wordWrap;
let _findOpen = false;
let _findQuery = '';
let _replaceText = '';
let _findCase = false;
let _findWholeWord = false;
let _findRegex = false;
let _findIndex = 0;
let _inspectorOpen = defaultInspectorOpen();
/** @type {RecentEntry[]} */
let _recentFiles = _recentUser ? loadRecentFilesFor(_recentUser) : [];
let _sidebarOpen = false;
/** @type {'tree' | 'search'} */
let _sidebarMode = 'tree';
let _treeRoot = '';
/** @type {Map<string, Array<{ name: string, path: string, is_dir: boolean }>>} */
const _treeEntries = new Map();
/** @type {Set<string>} */
const _treeExpanded = new Set();
/** @type {Set<string>} */
const _treeLoading = new Set();
let _treeError = '';
let _treeSeq = 0;
let _folderSearchQuery = '';
let _folderSearchCase = false;
let _folderSearchLoading = false;
let _folderSearchError = '';
/** @type {Array<{ path: string, name: string, rel_path: string, line: number, col: number, text: string }>} */
let _folderSearchMatches = [];
let _folderSearchScanned = 0;
let _folderSearchTruncated = false;
let _folderSearchSeq = 0;

let _quickOpen = false;
let _quickOpenQuery = '';
let _quickOpenIdx = 0;
/** @type {Array<{ path: string, name: string, source: 'recent' | 'sibling' }>} */
let _quickOpenSiblings = [];
let _quickOpenDir = '';
let _quickOpenSeq = 0;
/** @type {null | { mode: 'save-as' | 'open' | 'goto', value: string, tabId: string }} */
let _pathPrompt = null;
/** @type {null | { kind: 'tab' | 'window', tabId?: string }} */
let _pendingClose = null;
/** @type {null | (() => void)} */
let _stopSideScroll = null;
/** @type {ReturnType<typeof attachMobileOverflowBar> | null} */
let _overflowBar = null;
/** @type {Map<string, ReturnType<typeof setTimeout>>} */
const _validationTimers = new Map();
/** @type {Map<string, ReturnType<typeof setTimeout>>} */
const _largeInputTimers = new Map();
/** @type {Map<string, { timer: ReturnType<typeof setTimeout>, tab: EditorTab }>} */
const _draftTimers = new Map();
/** @type {Map<string, ReturnType<typeof setTimeout>>} */
const _previewTimers = new Map();
/** @type {ReturnType<typeof setTimeout> | null} */
let _findTimer = null;
let _pagehideBound = false;
/** Editing together (editor-live.js): loaded only once the person turns it on. @type {null | typeof import('./editor-live.js')} */
let _live = null;
/** @type {null | Promise<typeof import('./editor-live.js')>} */
let _liveLoading = null;

function loadLive() {
  if (_live) return Promise.resolve(_live);
  _liveLoading ||= import('./editor-live.js').then((m) => {
    m.setHooks({
      activeTab,
      changed: liveChanged,
      header: (tab) => {
        renderTabs();
        if (activeTab()?.id === tab.id) renderHeaderActions(tab);
      },
      banners: (tab) => {
        if (activeTab()?.id === tab.id) renderBanners(tab);
      },
      saved: (tab) => {
        clearEditorDraft(tab.path);
        recordRecentFile(tab.path, tab.name);
        scheduleValidation(tab);
      },
      all: () => refreshChrome(activeTab()),
    });
    _live = m;
    return m;
  });
  return _liveLoading;
}

/** Joins the file's room when Edit together is on (the room decides who may change the file). */
function maybeJoin(tab) {
  if (!_prefs.together || !tab?.path || !tab.writable || tab.loading) return;
  void loadLive().then((m) => {
    if (!_prefs.together || !_tabs.includes(tab)) return;
    m.start(tab);
    if (activeTab()?.id === tab.id) renderInspector(tab);
  });
}

/** The text changed in the room (someone else typed, a save, a reload): this tab follows, keeping its cursor. */
function liveChanged(tab, sel) {
  tab.size = utf8Bytes(tab.content);
  tab.dirty = isTabDirty(tab);
  if (tab.dirty) writeEditorDraft(tab);
  else clearEditorDraft(tab.path);
  renderTabs();
  if (activeTab()?.id !== tab.id) return;
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
  if (ta && ta.value !== tab.content) {
    const { scrollTop, scrollLeft } = ta;
    const keep = sel || [ta.selectionStart, ta.selectionEnd, ta.selectionDirection];
    ta.value = tab.content;
    ta.setSelectionRange(keep[0], keep[1], /** @type {'forward' | 'backward' | 'none'} */ (keep[2] || 'none'));
    ta.scrollTop = scrollTop;
    ta.scrollLeft = scrollLeft;
  }
  renderHeaderActions(tab);
  updateCodeLayers(tab);
  updateInspectorMetrics(tab);
  scheduleValidation(tab);
  if (_findOpen) refreshFindCount(tab);
}

function refreshChrome(tab) {
  renderTabs();
  renderHeaderActions(tab);
  renderSidebar(tab);
  renderBanners(tab);
  renderInspector(tab);
  updateStatusbar(tab);
  syncPhoneHeader();
}

function toggleTogether(tab) {
  _prefs = { ..._prefs, together: !_prefs.together };
  persistPrefs();
  if (_prefs.together) for (const x of _tabs) maybeJoin(x);
  else _live?.stopAll();
  refreshChrome(tab);
}

function indentUnit() {
  if (_prefs.indent === 'tabs') return '\t';
  if (_prefs.indent === 'spaces-4') return '    ';
  return '  ';
}

function indentLabel(mode = _prefs.indent) {
  if (mode === 'tabs') return t('ed.indent_tabs', 'Tabs');
  if (mode === 'spaces-4') return t('ed.indent_four', 'Spaces: 4');
  return t('ed.indent_two', 'Spaces: 2');
}

function applyWorkspacePrefs(ws = document.getElementById('ed-workspace')) {
  if (!ws) return;
  ws.classList.toggle('ed-wrap', _wordWrap);
  ws.setAttribute('data-tab-size', _prefs.indent === 'spaces-2' ? '2' : '4');
  ws.setAttribute('data-ed-size', _prefs.fontSize);
}

function persistPrefs() {
  syncUserStorage();
  if (!_recentUser) return;
  savePrefsFor(_recentUser, _prefs);
}

function syncUserStorage(user = currentUser?.()) {
  const nextUser = activeUsername(user);
  const nextKey = activeUserKey(user);
  if (nextUser !== _recentUser || nextKey !== _recentUserKey) {
    _recentUser = nextUser;
    _recentUserKey = nextKey;
    _recentFiles = nextUser ? loadRecentFilesFor(nextUser) : [];
    _prefs = nextUser ? loadPrefsFor(nextUser) : { ...DEFAULT_PREFS };
    _wordWrap = _prefs.wordWrap;
    _sidebarOpen = Boolean(_prefs.sidebarOpen);
    return true;
  }
  return false;
}

function recordRecentFile(filePath, name) {
  syncUserStorage();
  if (!_recentUser) return;
  const cleaned = String(filePath || '').trim();
  if (!cleaned) return;
  const label = String(name || cleaned.split('/').pop() || cleaned);
  _recentFiles = [
    { path: cleaned, name: label, ts: Date.now() },
    ..._recentFiles.filter((item) => item.path !== cleaned),
  ].slice(0, MAX_RECENT_FILES);
  saveRecentFilesFor(_recentUser, _recentFiles);
}

function resetSidebarState() {
  _sidebarMode = 'tree';
  _treeRoot = '';
  _treeEntries.clear();
  _treeExpanded.clear();
  _treeLoading.clear();
  _treeError = '';
  _treeSeq += 1;
  _folderSearchQuery = '';
  _folderSearchLoading = false;
  _folderSearchError = '';
  _folderSearchMatches = [];
  _folderSearchScanned = 0;
  _folderSearchTruncated = false;
  _folderSearchSeq += 1;
}

function resetOpenSession() {
  clearAllValidationTimers();
  _live?.stopAll();
  _tabs = [];
  _activeId = '';
  _pendingClose = null;
  _pathPrompt = null;
  resetSidebarState();
}

KibotoEventBus.on?.('session:user', (user) => {
  const changed = syncUserStorage(user);
  if (!changed) return;
  resetOpenSession();
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  applyWorkspacePrefs();
  renderAll();
});

KibotoEventBus.on?.('auth:logout', () => {
  syncUserStorage(null);
  resetOpenSession();
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  applyWorkspacePrefs();
  renderAll();
});

function clearValidationTimer(tabId) {
  const timer = _validationTimers.get(tabId);
  if (timer !== undefined) {
    clearTimeout(timer);
    _validationTimers.delete(tabId);
  }
  const inputTimer = _largeInputTimers.get(tabId);
  if (inputTimer !== undefined) {
    clearTimeout(inputTimer);
    _largeInputTimers.delete(tabId);
  }
}

function clearAllValidationTimers() {
  for (const timer of _validationTimers.values()) clearTimeout(timer);
  _validationTimers.clear();
  for (const timer of _largeInputTimers.values()) clearTimeout(timer);
  _largeInputTimers.clear();
  for (const entry of _draftTimers.values()) clearTimeout(entry.timer);
  _draftTimers.clear();
  for (const timer of _previewTimers.values()) clearTimeout(timer);
  _previewTimers.clear();
  if (_findTimer !== null) {
    clearTimeout(_findTimer);
    _findTimer = null;
  }
}

function dismissInspectorIfOverlay(win = document.getElementById(WIN_ID)) {
  if (_inspectorOpen && isInspectorOverlayMode(win)) {
    _inspectorOpen = false;
    return true;
  }
  return false;
}

function isPhoneShell() {
  return Boolean(document.body?.classList?.contains('phone-shell'));
}

function clearPhoneHeader() {
  /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(WIN_ID);
}

function openEditorTabsSheet() {
  const cur = activeTab();
  /** @type {any[]} */
  const items = _tabs.map((tb) => ({
    id: `ed-tab-${tb.id}`,
    label: `${tb.dirty ? '● ' : ''}${tb.name}`,
    subtitle: tb.path || (tb.dirty ? t('ed.unsaved', 'Unsaved') : t('ed.saved', 'Saved')),
    iconHref: '#i-editor',
    onClick: () => {
      if (_activeId !== tb.id) {
        saveActiveTabViewport();
        _activeId = tb.id;
        renderAll();
        if (tb.lazy && tb.path) void fetchTabContent(tb);
      }
    },
  }));
  items.push({
    id: 'ed-new-tab',
    label: t('ed.new_file', 'New file'),
    iconHref: '#i-plus',
    onClick: () => {
      saveActiveTabViewport();
      const nt = makeUntitledTab();
      _tabs.push(nt);
      _activeId = nt.id;
      renderAll();
    },
  });
  if (cur) {
    items.push({
      id: 'ed-close-cur',
      label: t('common.close', 'Close'),
      subtitle: cur.name,
      iconHref: '#i-trash',
      destructive: Boolean(cur.dirty),
      onClick: () => {
        const win = document.getElementById(WIN_ID);
        /** @type {HTMLElement | null} */ (win?.querySelector(`[data-ed-close="${CSS.escape(cur.id)}"]`))?.click();
      },
    });
  }
  void import('../../mobile-sheet.js').then(({ openMobileSheet }) => {
    openMobileSheet({
      title: `${t('ed.open_files', 'Open files')} (${_tabs.length})`,
      items,
    });
  });
}

const MORE_ICON_HTML =
  '<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>';

function openEditorMoreSheet() {
  const tab = activeTab();
  const win = document.getElementById(WIN_ID);
  if (!tab || !win) return;
  const items = [];
  if (tab.writable && !tab.loading && !tab.saving) {
    items.push({
      id: 'ed-save',
      label: t('ed.save', 'Save'),
      iconHref: '#i-save',
      onClick: () => void saveTab(tab),
    });
    if (tab.validation?.state !== 'invalid') {
      items.push({
        id: 'ed-format',
        label: t('ed.format', 'Format'),
        iconHref: '#i-editor',
        onClick: () => void formatActiveTab(tab),
      });
    }
  }
  items.push(
    {
      id: 'ed-goto',
      label: t('ed.goto_line', 'Go to line…'),
      iconHref: '#i-search',
      onClick: () => openGotoPrompt(tab, win),
    },
    {
      id: 'ed-wrap',
      label: t('ed.wrap', 'Wrap'),
      subtitle: _prefs.wordWrap ? '✓' : '—',
      iconHref: '#i-sliders',
      onClick: () => {
        const wrapBtn = /** @type {HTMLElement | null} */ (win.querySelector('[data-ed-act="toggle-wrap"]'));
        if (wrapBtn) wrapBtn.click();
      },
    },
    {
      id: 'ed-inspector',
      label: t('ed.inspector', 'Inspector'),
      iconHref: '#i-sliders',
      onClick: () => {
        _inspectorOpen = !_inspectorOpen;
        renderAll();
      },
    }
  );
  if (tab.path) {
    items.push({
      id: 'ed-reveal',
      label: t('ed.open_in_files', 'Show in Files'),
      iconHref: '#i-storage',
      onClick: () => {
        const revBtn = /** @type {HTMLElement | null} */ (win.querySelector('[data-ed-act="reveal-path"]'));
        if (revBtn) revBtn.click();
      },
    });
  }
  if (tab.path && tab.dirty) {
    items.push({
      id: 'ed-revert',
      label: t('ed.revert', 'Revert'),
      iconHref: '#i-trash',
      destructive: true,
      onClick: () => {
        tab.pendingRevert = true;
        renderBanners(tab);
      },
    });
  }
  void import('../../mobile-sheet.js').then(({ openMobileSheet }) => {
    openMobileSheet({ title: tab.name || appTitle(), items });
  });
}

function syncPhoneHeader() {
  const ps = /** @type {any} */ (globalThis).kibotoPhoneShell;
  const win = document.getElementById(WIN_ID);
  if (!ps?.setHeader || !isPhoneShell() || !win || !win.classList.contains('open')) return;
  const tab = activeTab();
  const hasOverlay = Boolean(_pathPrompt || _findOpen || _inspectorOpen);
  const titleText = tab
    ? `${tab.dirty ? '● ' : ''}${tab.name}${_tabs.length > 1 ? ` · ${_tabs.length}` : ''}`
    : appTitle();
  ps.setHeader({
    pageId: WIN_ID,
    title: titleText,
    onTitleClick: () => openEditorTabsSheet(),
    titleAriaLabel: t('ed.open_files', 'Open files'),
    onBack: hasOverlay ? () => /** @type {any} */ (win).pageBack?.() : null,
    actions: [
      {
        id: 'ed-find',
        iconHref: '#i-search',
        ariaLabel: t('ed.find', 'Find'),
        onClick: () => {
          _findOpen = !_findOpen;
          renderFindbar(activeTab());
          syncPhoneHeader();
          if (_findOpen) document.getElementById('ed-find-input')?.focus();
        },
      },
      {
        id: 'ed-more',
        iconHtml: MORE_ICON_HTML,
        ariaLabel: t('ed.inspector', 'Inspector'),
        onClick: () => openEditorMoreSheet(),
      },
    ],
  });
}

function applyEditorKbdKey(key) {
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
  const tab = activeTab();
  if (!ta || !tab) return;
  ta.focus();
  const start = ta.selectionStart ?? ta.value.length;
  const end = ta.selectionEnd ?? start;
  if (key === 'left') {
    const next = Math.max(0, start - 1);
    ta.setSelectionRange(next, next);
    updateStatusbar(tab, ta);
    return;
  }
  if (key === 'right') {
    const next = Math.min(ta.value.length, end + 1);
    ta.setSelectionRange(next, next);
    updateStatusbar(tab, ta);
    return;
  }
  if (!tab.writable) return;
  if (key === 'undo') {
    try {
      document.execCommand?.('undo');
    } catch {
      /* ignore */
    }
    return;
  }
  let ins = key;
  let caretOffset = ins.length;
  if (key === 'tab') {
    ins = indentUnit();
    caretOffset = ins.length;
  } else if (key === '{}') {
    ins = '{}';
    caretOffset = 1;
  } else if (key === '[]') {
    ins = '[]';
    caretOffset = 1;
  }
  const nextVal = ta.value.slice(0, start) + ins + ta.value.slice(end);
  ta.value = nextVal;
  ta.setSelectionRange(start + caretOffset, start + caretOffset);
  ta.dispatchEvent(new Event('input', { bubbles: true }));
}

function activeTab() {
  return _tabs.find((x) => x.id === _activeId) || _tabs[0] || null;
}

/** @returns {EditorTab} */
function makeUntitledTab(name = '') {
  const n = _nextSeq++;
  const label = name || t('ed.untitled_n', 'Untitled-{n}.txt', { n });
  return {
    id: `ed-tab-${n}`,
    path: '',
    name: label,
    content: '',
    savedContent: '',
    size: 0,
    mtimeMs: null,
    encoding: 'utf-8',
    savedEncoding: 'utf-8',
    reopenEncoding: 'utf-8',
    etag: null,
    eol: /** @type {'lf' | 'crlf'} */ ('lf'),
    savedEol: /** @type {'lf' | 'crlf'} */ ('lf'),
    language: 'plaintext',
    langOverride: false,
    writable: true,
    dirty: false,
    loading: false,
    saving: false,
    error: '',
    asleep: false,
    lazy: false,
    conflict: false,
    pendingSaveAs: '',
    pendingRevert: false,
    previewMode: /** @type {'edit' | 'split' | 'preview'} */ ('edit'),
    diffMode: false,
    versions: [],
    selectedVersion: '',
    diffOldText: null,
    validation: null,
    validationSeq: 0,
  };
}

function hideWindow(win, how) {
  clearPhoneHeader();
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const d = dm();
  if (!d) return;
  if (how === 'close') d.unregister?.(DOCK_ID);
  else d.minimize?.(DOCK_ID);
}

export function closeEditorApp(force = false) {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  if (!force && _tabs.some((x) => x.dirty)) {
    flushEditorDrafts();
    _pendingClose = { kind: 'window' };
    dismissInspectorIfOverlay(win);
    renderAll();
    return;
  }
  for (const tb of _tabs) clearEditorDraft(tb.path);
  unbindPagehideFlush();
  clearAllValidationTimers();
  _live?.stopAll();
  _pendingClose = null;
  _pathPrompt = null;
  _quickOpen = false;
  _quickOpenQuery = '';
  _quickOpenIdx = 0;
  _quickOpenSiblings = [];
  _quickOpenDir = '';
  _quickOpenSeq += 1;
  resetSidebarState();
  _tabs = [];
  _activeId = '';
  _stopSideScroll?.();
  _stopSideScroll = null;
  _overflowBar?.destroy();
  _overflowBar = null;
  hideWindow(win, 'close');
  win.remove();
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  const ctl = (act, cls, key, words) =>
    html`<button type="button" class="win-btn ${cls}" data-edw="${act}" title="${t(key, words)}" data-i18n-title="${key}" aria-label="${t(key, words)}" data-i18n-aria-label="${key}"></button>`;
  document.body.insertAdjacentHTML(
    'beforeend',
    html`<div id="${WIN_ID}" class="os-window editor-window" role="dialog" aria-labelledby="ed-win-title" data-phone-head="1">
      <div class="os-window-header">
        <div class="os-window-title">
          <svg class="ic ed-ic" aria-hidden="true"><use href="${ICON}"/></svg>
          <span id="ed-win-title" data-i18n="ed.title">${appTitle()}</span>
        </div>
        <div class="os-window-controls">
          ${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}
          ${ctl('max', 'max-btn', 'ui.maximize', 'Maximize')}
          ${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}
        </div>
      </div>
      <div class="ed-shell" id="ed-shell">
        <div class="ed-header" id="ed-header">
          <div class="ed-tabstrip">
            <nav class="ed-tabs" id="ed-tabs" data-side-scroll aria-label="${t('ed.open_files', 'Open files')}"></nav>
            <button type="button" class="ed-tab-add" data-ed-act="new-tab" title="${t('ed.new_file', 'New file')}" aria-label="${t('ed.new_file', 'New file')}">${raw(IC_PLUS)}</button>
          </div>
          <div class="ed-header-actions" id="ed-header-actions"></div>
        </div>
        <div class="ed-canvas" id="ed-canvas">
          <aside class="ed-sidebar" id="ed-sidebar" aria-label="${t('ed.folder_sidebar', 'Folder explorer')}" hidden></aside>
          <div class="ed-main" id="ed-main">
            <div id="ed-quick-open-slot"></div>
            <div id="ed-prompt-slot"></div>
            <div id="ed-banner-slot"></div>
            <div class="ed-surface" id="ed-surface">
              <div id="ed-find-slot"></div>
              <div class="ed-workspace" id="ed-workspace"></div>
            </div>
            <div class="ed-statusbar" id="ed-statusbar"></div>
            <div class="ed-kbd-bar" id="ed-kbd-bar" role="toolbar" aria-label="${t('ed.title', 'Editor')}">
              <button type="button" class="ed-kbd-key" data-ed-kbd="left" aria-label="${t('ed.prev', 'Previous')}">←</button>
              <button type="button" class="ed-kbd-key" data-ed-kbd="right" aria-label="${t('ed.next', 'Next')}">→</button>
              <button type="button" class="ed-kbd-key" data-ed-kbd="tab" title="${t('ed.kbd_tab', 'Tab')}" aria-label="${t('ed.kbd_tab', 'Tab')}">${t('ed.kbd_tab', 'Tab')}</button>
              <button type="button" class="ed-kbd-key" data-ed-kbd=":">:</button>
              <button type="button" class="ed-kbd-key" data-ed-kbd='"'>&quot;</button>
              <button type="button" class="ed-kbd-key" data-ed-kbd="{}">{ }</button>
              <button type="button" class="ed-kbd-key" data-ed-kbd="[]">[ ]</button>
              <button type="button" class="ed-kbd-key" data-ed-kbd="/">/</button>
              <button type="button" class="ed-kbd-key" data-ed-kbd="-">-</button>
              <button type="button" class="ed-kbd-key" data-ed-kbd="=">=</button>
              <button type="button" class="ed-kbd-key" data-ed-kbd="undo" title="${t('ed.kbd_undo', 'Undo')}" aria-label="${t('ed.kbd_undo', 'Undo')}">${t('ed.kbd_undo', 'Undo')}</button>
            </div>
          </div>
          <aside class="ed-inspector" id="ed-inspector" aria-label="${t('ed.file_details', 'File details')}"></aside>
        </div>
      </div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  _inspectorOpen = defaultInspectorOpen(win);
  const hdr = /** @type {HTMLElement | null} */ (win.querySelector('.os-window-header'));
  if (hdr) makeDraggable?.(win, hdr, DOCK_ID);
  const tabsEl = win.querySelector('#ed-tabs');
  _stopSideScroll?.();
  _stopSideScroll = tabsEl ? watchSideScroll(tabsEl) : null;
  const actionsEl = /** @type {HTMLElement | null} */ (win.querySelector('#ed-header-actions'));
  _overflowBar = actionsEl ? attachMobileOverflowBar(actionsEl) : null;
  /** @type {any} */ (win).pageBack = () => {
    if (_pathPrompt) {
      _pathPrompt = null;
      renderPrompt();
      syncPhoneHeader();
      return true;
    }
    if (_findOpen) {
      _findOpen = false;
      renderFindbar(activeTab());
      syncPhoneHeader();
      return true;
    }
    if (_inspectorOpen) {
      _inspectorOpen = false;
      renderHeaderActions(activeTab());
      renderInspector(activeTab());
      syncPhoneHeader();
      return true;
    }
    return false;
  };
  win.addEventListener('mousedown', (ev) => {
    const tEl = ev.target instanceof Element ? ev.target : null;
    if (tEl?.closest('.ed-kbd-key')) ev.preventDefault();
  });
  win.addEventListener('click', (ev) => {
    const tEl = ev.target instanceof Element ? ev.target : null;
    const keyBtn = tEl?.closest('[data-ed-kbd]');
    if (!keyBtn) return;
    applyEditorKbdKey(keyBtn.getAttribute('data-ed-kbd') || '');
  });
  wireEvents(win);
  return win;
}

function showWindow() {
  const win = ensureWindow();
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]?.el) d.register?.(DOCK_ID, win, ICON, appTitle(), false);
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = () => closeEditorApp(true);
    d.restore?.(DOCK_ID);
  }
  bringToFront?.(win);
  syncPhoneHeader();
  return win;
}

function lineNumbersFor(text) {
  const count = String(text ?? '').split('\n').length;
  const arr = new Array(count);
  for (let i = 0; i < count; i += 1) arr[i] = String(i + 1);
  return arr.join('\n');
}

function cursorPosition(textarea) {
  if (!textarea) return { line: 1, col: 1 };
  const pos = textarea.selectionStart || 0;
  const before = textarea.value.slice(0, pos);
  const lines = before.split('\n');
  return { line: lines.length, col: lines[lines.length - 1].length + 1 };
}

function formatParentDir(filePath) {
  const idx = String(filePath || '').lastIndexOf('/');
  if (idx <= 0) return '/';
  return filePath.slice(0, idx);
}

function renderBreadcrumb(filePath) {
  const parts = String(filePath || '')
    .split('/')
    .filter(Boolean);
  if (!parts.length) return '';
  return parts.join(' › ');
}

function validationDetailText(v) {
  if (!v) return '';
  if (v.line != null) {
    return t('ed.syntax_err_detail', 'Ln {line}, Col {col}: {msg}', {
      line: v.line,
      col: v.col ?? 1,
      msg: v.error || t('ed.syntax_error', 'Syntax error'),
    });
  }
  return v.error || t('ed.syntax_error', 'Syntax error');
}

function renderValidationFactContent(tab) {
  const v = tab.validation;
  if (!v || v.state === 'checking') {
    return html`<dd class="ed-fact-val" id="ed-info-validation">${t('ed.syntax_checking', 'Checking…')}</dd>`;
  }
  if (v.state === 'valid') {
    return html`<dd class="ed-fact-val is-ok" id="ed-info-validation">${t('ed.syntax_valid', 'Valid')}</dd>`;
  }
  const detail = validationDetailText(v);
  return html`<dd class="ed-fact-val" id="ed-info-validation"><button type="button" class="ed-syntax-err-btn" data-ed-act="jump-validation-error" title="${detail}">${detail}</button></dd>`;
}

function updateValidationViews(tab) {
  if (!tab || activeTab()?.id !== tab.id) return;
  const valEl = document.getElementById('ed-info-validation');
  if (valEl) {
    const v = tab.validation;
    if (!v || v.state === 'checking') {
      valEl.className = 'ed-fact-val';
      valEl.textContent = t('ed.syntax_checking', 'Checking…');
    } else if (v.state === 'valid') {
      valEl.className = 'ed-fact-val is-ok';
      valEl.textContent = t('ed.syntax_valid', 'Valid');
    } else {
      const detail = validationDetailText(v);
      valEl.className = 'ed-fact-val';
      valEl.innerHTML = html`<button type="button" class="ed-syntax-err-btn" data-ed-act="jump-validation-error" title="${detail}">${detail}</button>`;
    }
  }
  renderBanners(tab);
  const fmtBtn = /** @type {HTMLButtonElement | null} */ (document.querySelector('[data-ed-act="format-doc"]'));
  if (fmtBtn) {
    const disabled = !tab.writable || tab.loading || tab.saving || tab.validation?.state === 'invalid';
    fmtBtn.disabled = disabled;
    fmtBtn.title = !tab.writable
      ? t('ed.read_only', 'Read-only')
      : tab.validation?.state === 'invalid'
        ? t('ed.format_invalid', 'Fix syntax errors before formatting')
        : t('ed.format', 'Format');
  }
  updateStatusbar(tab);
}

/** @param {EditorTab | null} tab */
function scheduleValidation(tab) {
  if (!tab) return;
  clearValidationTimer(tab.id);
  if (tab.loading || !CHECKABLE_LANGS.has(tab.language)) {
    tab.validationSeq += 1;
    tab.validation = null;
    updateValidationViews(tab);
    return;
  }
  if (tab.language === 'json' || tab.language === 'jsonc') {
    const runClient = () => {
      const res = validateJsonClient(tab.content, { comments: tab.language === 'jsonc' });
      tab.validation = res.valid
        ? { state: 'valid', error: '', line: null, col: null }
        : { state: 'invalid', error: res.error || '', line: res.line, col: res.col };
      updateValidationViews(tab);
    };
    if (tab.content.length <= LARGE_FILE_CHARS) {
      runClient();
      return;
    }
    const seq = ++tab.validationSeq;
    const snapshot = tab.content;
    const lang = tab.language;
    tab.validation = { state: 'checking', error: '', line: null, col: null };
    updateValidationViews(tab);
    const timer = setTimeout(() => {
      _validationTimers.delete(tab.id);
      if (!_tabs.includes(tab) || tab.validationSeq !== seq || tab.content !== snapshot || tab.language !== lang) {
        return;
      }
      runClient();
    }, VALIDATION_DEBOUNCE_MS);
    _validationTimers.set(tab.id, timer);
    return;
  }
  const seq = ++tab.validationSeq;
  const snapshot = tab.content;
  const lang = tab.language;
  tab.validation = { state: 'checking', error: '', line: null, col: null };
  updateValidationViews(tab);
  const timer = setTimeout(async () => {
    _validationTimers.delete(tab.id);
    if (!_tabs.includes(tab) || tab.validationSeq !== seq || tab.content !== snapshot || tab.language !== lang) {
      return;
    }
    if (typeof api.post !== 'function') {
      tab.validation = null;
      return;
    }
    try {
      const res = await api.post('/api/fs/editor/check', {
        content: snapshot,
        language: lang,
        format: false,
      });
      if (!_tabs.includes(tab) || tab.validationSeq !== seq || tab.content !== snapshot || tab.language !== lang) {
        return;
      }
      if (res && typeof res.valid === 'boolean') {
        tab.validation = res.valid
          ? { state: 'valid', error: '', line: null, col: null }
          : {
              state: 'invalid',
              error: String(res.error || ''),
              line: typeof res.line === 'number' ? res.line : null,
              col: typeof res.col === 'number' ? res.col : null,
            };
      } else {
        tab.validation = null;
      }
      updateValidationViews(tab);
    } catch {
      if (_tabs.includes(tab) && tab.validationSeq === seq) {
        tab.validation = null;
        updateValidationViews(tab);
      }
    }
  }, VALIDATION_DEBOUNCE_MS);
  _validationTimers.set(tab.id, timer);
}

async function formatActiveTab(tab) {
  if (!tab || !tab.writable || tab.loading || tab.saving || !FORMATTABLE_LANGS.has(tab.language)) return;
  if (tab.validation?.state === 'invalid') return;
  const snapshot = tab.content;
  const lang = tab.language;
  const indent = _prefs.indent === 'spaces-4' ? 4 : 2;
  try {
    const res = await api.post('/api/fs/editor/check', {
      content: snapshot,
      language: lang,
      format: true,
      indent,
    });
    if (!_tabs.includes(tab) || tab.content !== snapshot || tab.language !== lang) return;
    if (res?.valid && typeof res.formatted === 'string') {
      tab.content = res.formatted;
      tab.size = utf8Bytes(tab.content);
      tab.dirty = isTabDirty(tab);
      if (tab.dirty) writeEditorDraft(tab);
      else clearEditorDraft(tab.path);
      tab.validation = { state: 'valid', error: '', line: null, col: null };
      applyInPlaceContentEdit(tab);
      if (activeTab()?.id === tab.id) renderInspector(tab);
      showToast(t('ed.formatted_toast', 'Formatted {name}', { name: tab.name }), 'success');
    } else if (res && res.valid === false) {
      tab.validation = {
        state: 'invalid',
        error: String(res.error || ''),
        line: typeof res.line === 'number' ? res.line : null,
        col: typeof res.col === 'number' ? res.col : null,
      };
      updateValidationViews(tab);
    }
  } catch (err) {
    if (!_tabs.includes(tab) || tab.content !== snapshot || tab.language !== lang) return;
    tab.error = (err && err.message) || t('ed.syntax_error', 'Syntax error');
    if (activeTab()?.id === tab.id) renderBanners(tab);
  }
}

function updateMarkdownPreview(tab) {
  const win = document.getElementById(WIN_ID);
  if (!win || !tab || tab.previewMode === 'edit') return;
  const preview = win.querySelector('#ed-preview-pane');
  if (preview) {
    preview.innerHTML = html`<article class="quicklook-markdown">${raw(renderMarkdown(tab.content || ''))}</article>`;
  }
}

function updateCodeLayers(tab, { skipPreview = false } = {}) {
  const win = document.getElementById(WIN_ID);
  if (!win || !tab) return;
  const ta = /** @type {HTMLTextAreaElement | null} */ (win.querySelector('#ed-textarea'));
  const hl = win.querySelector('#ed-highlight');
  const gutter = win.querySelector('#ed-gutter');
  if (hl) hl.innerHTML = highlightCode(tab.content, tab.language);
  if (gutter) gutter.textContent = lineNumbersFor(tab.content);
  if (!skipPreview) updateMarkdownPreview(tab);
  updateStatusbar(tab, ta);
  _live?.paint(tab);
}

function updateInspectorMetrics(tab) {
  const sizeEl = document.getElementById('ed-info-size');
  const linesEl = document.getElementById('ed-info-lines');
  if (!tab) return;
  if (sizeEl) sizeEl.textContent = formatBytes(tab.size);
  if (linesEl) {
    const lines = tab.content.split('\n').length;
    linesEl.textContent = t('ed.lines_count', '{count, plural, one {# line} other {# lines}}', { count: lines });
  }
  const revertBtn = /** @type {HTMLButtonElement | null} */ (document.querySelector('[data-ed-act="request-revert"]'));
  if (revertBtn) {
    const disabled = !tab.path || !tab.dirty || tab.loading || tab.saving;
    revertBtn.disabled = disabled;
    revertBtn.title = !tab.path
      ? t('ed.revert_untitled', 'File has not been saved yet')
      : !tab.dirty
        ? t('ed.revert_clean', 'No unsaved changes to revert')
        : t('ed.revert', 'Revert');
  }
}

function updateStatusbar(tab, ta = null) {
  const kbdBar = document.getElementById('ed-kbd-bar');
  if (kbdBar) {
    const showKbd = Boolean(
      tab && tab.writable && !tab.loading && !tab.diffMode && tab.previewMode !== 'preview' && !tab.asleep && !tab.error
    );
    kbdBar.hidden = !showKbd;
  }
  const bar = document.getElementById('ed-statusbar');
  if (!bar) return;
  if (!tab) {
    bar.innerHTML = html`<span class="ed-status-ok">${raw(IC_CHECK)}<span>${t('ed.ready', 'Ready')}</span></span>`;
    return;
  }
  const textarea = ta || /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
  const { line, col } = cursorPosition(textarea);
  const lines = tab.content.split('\n').length;
  const sizeText = formatBytes(tab.size);
  const unsaved = !tab.loading && tab.writable && (tab.dirty || !tab.path);
  // the same state as the header's pill: a dot while there are changes not on disk, a tick once they are
  const statusIcon = unsaved
    ? '<span class="ed-state-dot" aria-hidden="true"></span>'
    : !tab.writable
      ? IC_LOCK
      : IC_CHECK;
  const statusClass = tab.loading
    ? 'ed-status-lead'
    : !tab.writable
      ? 'ed-status-lead is-ro'
      : tab.dirty || !tab.path
        ? 'ed-status-lead is-warn'
        : 'ed-status-lead is-ok';
  const stateLabel = tab.loading
    ? t('ed.loading', 'Loading…')
    : !tab.writable
      ? t('ed.read_only', 'Read-only')
      : tab.dirty
        ? t('ed.not_saved', 'Not saved')
        : !tab.path
          ? t('ed.not_saved_yet', 'Not saved to a folder yet')
          : tab.savedHere
            ? t('ed.saved', 'Saved')
            : t('ed.loaded_disk', 'Loaded from disk');
  const pathText = tab.path || t('ed.not_saved_yet', 'Not saved to a folder yet');
  const syntaxPill =
    tab.validation?.state === 'invalid'
      ? html`<span class="ed-status-sep" aria-hidden="true">·</span>
          <button type="button" class="ed-status-btn is-error" data-ed-act="jump-validation-error" title="${validationDetailText(tab.validation)}">${
            tab.validation.line != null
              ? t('ed.syntax_error_ln', 'Syntax error (Ln {line})', { line: tab.validation.line })
              : t('ed.syntax_error', 'Syntax error')
          }</button>`
      : raw('');
  bar.innerHTML = html`
    <span class="${statusClass}">${raw(statusIcon)}<span>${stateLabel}</span></span>
    ${syntaxPill}
    <span class="ed-status-part is-more"><span class="ed-status-sep" aria-hidden="true">·</span>
    <span class="ed-status-meta">${encodingLabel(tab.encoding)}</span></span>
    <span class="ed-status-part is-more"><span class="ed-status-sep" aria-hidden="true">·</span>
    <button type="button" class="ed-status-btn" data-ed-act="toggle-eol" title="${tab.writable ? t('ed.line_endings', 'Line endings') : t('ed.read_only', 'Read-only')}" ${tab.writable ? raw('') : raw('disabled')}>${tab.eol.toUpperCase()}</button></span>
    <span class="ed-status-part is-more"><span class="ed-status-sep" aria-hidden="true">·</span>
    <button type="button" class="ed-status-btn" data-ed-act="cycle-indent" title="${t('ed.indent_mode', 'Indentation')}">${indentLabel(_prefs.indent)}</button></span>
    <span class="ed-status-part is-pos"><span class="ed-status-sep" aria-hidden="true">·</span>
    <button type="button" class="ed-status-btn" data-ed-act="goto-line" title="${t('ed.goto_line', 'Go to line…')}">${t('ed.ln_col', 'Ln {line}, Col {col}', { line, col })}</button></span>
    <span class="ed-status-part is-more"><span class="ed-status-sep" aria-hidden="true">·</span>
    <span class="ed-status-meta">${t('ed.lines_count', '{count, plural, one {# line} other {# lines}}', { count: lines })}</span></span>
    <span class="ed-status-part is-size"><span class="ed-status-sep" aria-hidden="true">·</span>
    <span class="ed-status-meta">${sizeText}</span></span>
    <span class="ed-status-part is-lang"><span class="ed-status-sep" aria-hidden="true">·</span>
    <span class="ed-status-meta">${languageLabel(tab.language)}</span></span>
    <button type="button" class="ed-status-path" data-ed-act="reveal-path" title="${tab.path ? t('ed.open_in_files', 'Show in Files') : pathText}" ${tab.path ? raw('') : raw('disabled')}>${pathText}</button>
  `;
}

function renderTabs() {
  const el = document.getElementById('ed-tabs');
  if (!el) return;
  el.innerHTML = _tabs
    .map((tab) => {
      const selected = tab.id === _activeId;
      return html`<div class="ed-tab-wrap${selected ? ' is-active' : ''}" role="group">
        <button type="button" class="ed-tab" aria-current="${selected ? 'page' : 'false'}" data-ed-tab="${tab.id}" title="${tab.path || tab.name}">
          <span class="ed-tab-name">${tab.name}</span>
          ${tab.dirty ? raw('<span class="ed-tab-dot" aria-hidden="true"></span>') : raw('')}
          ${!tab.writable ? html`<span class="ed-tab-ro">${t('ed.ro_short', 'RO')}</span>` : raw('')}
        </button>
        <button type="button" class="ed-tab-close" data-ed-close="${tab.id}" aria-label="${t('ed.close_tab', 'Close {name}', { name: tab.name })}">×</button>
      </div>`;
    })
    .join('');
  showActiveTab(el);
}

/** The chosen file's tab is in view: on a phone the row scrolls and fewer tabs fit (EditorPhone board). */
function showActiveTab(row) {
  const active = row.querySelector('.ed-tab-wrap.is-active');
  if (!(active instanceof HTMLElement) || row.scrollWidth <= row.clientWidth) return;
  const box = row.getBoundingClientRect();
  const tab = active.getBoundingClientRect();
  if (tab.right > box.right) row.scrollLeft += tab.right - box.right;
  else if (tab.left < box.left) row.scrollLeft -= box.left - tab.left;
}

function renderStatePill(tab) {
  if (!tab) return '';
  if (tab.loading) {
    return html`<span class="ed-state-pill is-busy"><span>${t('ed.loading', 'Loading…')}</span></span>`;
  }
  if (!tab.writable) {
    return html`<span class="ed-state-pill is-ro">${raw(IC_LOCK)}<span>${t('ed.read_only', 'Read-only')}</span></span>`;
  }
  if (tab.dirty || !tab.path) {
    return html`<span class="ed-state-pill is-dirty"><span class="ed-state-dot" aria-hidden="true"></span><span>${t('ed.not_saved', 'Not saved')}</span></span>`;
  }
  return html`<span class="ed-state-pill is-saved"><span class="ed-state-dot" aria-hidden="true"></span><span>${t('ed.saved', 'Saved')}</span></span>`;
}

function renderHeaderActions(tab) {
  const el = document.getElementById('ed-header-actions');
  if (!el) return;
  if (!tab) {
    el.innerHTML = html`
      ${raw(uiButton({ label: t('ed.new', 'New'), extra: { 'data-ed-act': 'new-tab', title: t('ed.new_file', 'New file') } }))}
      ${raw(uiButton({ label: t('ed.open', 'Open…'), extra: { 'data-ed-act': 'open-path', title: t('ed.open_file', 'Open file…') } }))}
    `;
    return;
  }
  const canSave = Boolean(tab.writable && !tab.loading && !tab.saving && (tab.dirty || !tab.path));
  const md = isMarkdownFile(tab.name, tab.language);
  const nextPreview = tab.previewMode === 'edit' ? 'split' : tab.previewMode === 'split' ? 'preview' : 'edit';
  const previewLabel =
    tab.previewMode === 'edit'
      ? t('ed.preview_split', 'Split preview')
      : tab.previewMode === 'split'
        ? t('ed.preview_only', 'Preview only')
        : t('ed.preview_edit', 'Back to edit');
  el.innerHTML = html`
    ${_live ? _live.chipHtml(tab) : ''}
    ${renderStatePill(tab)}
    ${raw(
      uiButton({
        label: t('ed.files_tree', 'Files'),
        extra: {
          'data-ed-act': 'toggle-sidebar',
          'data-mobile-overflow': '1',
          'aria-pressed': _sidebarOpen ? 'true' : 'false',
          'aria-expanded': _sidebarOpen ? 'true' : 'false',
          title: t('ed.files_tree_tip', 'Toggle folder tree'),
        },
      })
    )}
    ${raw(uiButton({ label: t('ed.open', 'Open…'), extra: { 'data-ed-act': 'open-path', 'data-mobile-overflow': '1', title: t('ed.open_file', 'Open file…') } }))}
    ${raw(uiButton({ label: t('ed.find', 'Find'), extra: { 'data-ed-act': 'toggle-find', 'aria-pressed': _findOpen ? 'true' : 'false' } }))}
    ${raw(uiButton({ label: t('ed.wrap', 'Wrap'), extra: { 'data-ed-act': 'toggle-wrap', 'data-mobile-overflow': '1', 'aria-pressed': _wordWrap ? 'true' : 'false' } }))}
    ${
      md
        ? raw(
            uiButton({
              label: previewLabel,
              extra: {
                'data-ed-act': 'cycle-preview',
                'data-mobile-overflow': '1',
                'data-next-mode': nextPreview,
                'aria-pressed': tab.previewMode !== 'edit' ? 'true' : 'false',
              },
            })
          )
        : raw('')
    }
    ${raw(
      uiButton({
        label: t('ed.inspector', 'Inspector'),
        extra: {
          'data-ed-act': 'toggle-inspector',
          'data-mobile-overflow': '1',
          'aria-pressed': _inspectorOpen ? 'true' : 'false',
          'aria-expanded': _inspectorOpen ? 'true' : 'false',
        },
      })
    )}
    ${
      tab.dirty && !tab.loading
        ? raw(
            uiButton({
              label: t('ed.diff_btn', 'Diff'),
              extra: {
                'data-ed-act': 'toggle-diff',
                'aria-pressed': tab.diffMode ? 'true' : 'false',
                title: t('ed.diff_unsaved_tip', 'Review unsaved changes'),
              },
            })
          )
        : raw('')
    }
    ${raw(
      uiButton({
        label: t('ed.save', 'Save'),
        variant: 'primary',
        extra: {
          'data-ed-act': 'save',
          title: !tab.writable ? t('ed.read_only', 'Read-only') : t('ed.save', 'Save'),
          disabled: !canSave,
        },
      })
    )}
  `;
  hideOverflowOnPhone(el);
  _overflowBar?.sync();
}

/**
 * On a phone the actions under ··· (Open, Wrap, Inspector) leave the row, so Save stays on screen (EditorPhone
 * board). The phone style sheets force every pill button to show unless the button's own style hides it,
 * so each is hidden that way; the ··· sheet still lists and presses them.
 */
function hideOverflowOnPhone(el) {
  const phone = document.body.classList.contains('phone-shell') || document.body.classList.contains('mobile-mode');
  if (!phone) return;
  for (const btn of el.querySelectorAll('[data-mobile-overflow]')) {
    if (btn instanceof HTMLElement) btn.style.display = 'none';
  }
}

function renderPrompt() {
  const slot = document.getElementById('ed-prompt-slot');
  if (!slot) return;
  if (!_pathPrompt) {
    slot.innerHTML = '';
    syncPhoneHeader();
    return;
  }
  const isGoto = _pathPrompt.mode === 'goto';
  const isSave = _pathPrompt.mode === 'save-as';
  const label = isGoto
    ? t('ed.goto_line_label', 'Go to line (line or line:col):')
    : isSave
      ? t('ed.save_as_path', 'Save file to path:')
      : t('ed.open_path_label', 'Open file path:');
  const btn = isGoto ? t('ed.go', 'Go') : isSave ? t('ed.save', 'Save') : t('ed.open_btn', 'Open');
  const placeholder = isGoto ? '42:10' : '/path/to/file.md';
  slot.innerHTML = html`<form class="ed-save-dialog" id="ed-path-form">
    <div class="ed-save-row">
      <label class="ed-save-label" for="ed-path-input">${label}</label>
      <input id="ed-path-input" class="ed-save-input" type="text" value="${_pathPrompt.value}" placeholder="${placeholder}" data-sample required />
      ${raw(uiButton({ label: btn, variant: 'primary', type: 'submit' }))}
      ${raw(uiButton({ label: t('ed.cancel', 'Cancel'), extra: { 'data-ed-act': 'cancel-prompt' } }))}
    </div>
  </form>`;
  const input = /** @type {HTMLInputElement | null} */ (slot.querySelector('#ed-path-input'));
  if (input) {
    input.focus();
    input.select();
  }
  syncPhoneHeader();
}

function renderBanners(tab) {
  const slot = document.getElementById('ed-banner-slot');
  if (!slot) return;
  const parts = [];
  if (_pendingClose) {
    const msg =
      _pendingClose.kind === 'window'
        ? t('ed.unsaved_window', 'You have unsaved changes. Discard them and close Editor?')
        : t('ed.unsaved_tab', 'This file has unsaved changes. Discard them and close this tab?');
    parts.push(html`<div class="ed-banner is-warn" role="alert">
      <span class="ed-banner-msg">${msg}</span>
      <span class="ed-banner-actions">
        ${raw(uiButton({ label: t('ed.discard', 'Discard changes'), variant: 'danger', extra: { 'data-ed-act': 'confirm-discard' } }))}
        ${raw(uiButton({ label: t('ed.keep_editing', 'Keep editing'), extra: { 'data-ed-act': 'cancel-discard' } }))}
      </span>
    </div>`);
  }
  if (tab?.pendingRevert) {
    parts.push(html`<div class="ed-banner is-warn" role="alert">
      <span class="ed-banner-msg">${t('ed.revert_confirm_msg', 'Discard unsaved changes and restore the last saved version?')}</span>
      <span class="ed-banner-actions">
        ${raw(uiButton({ label: t('ed.revert_confirm', 'Revert changes'), variant: 'danger', extra: { 'data-ed-act': 'confirm-revert' } }))}
        ${raw(uiButton({ label: t('ed.keep_editing', 'Keep editing'), extra: { 'data-ed-act': 'cancel-revert' } }))}
      </span>
    </div>`);
  }
  if (tab?.pendingSaveAs) {
    const destName = tab.pendingSaveAs.split('/').pop() || tab.pendingSaveAs;
    parts.push(html`<div class="ed-banner is-warn" role="alert">
      <span class="ed-banner-msg">${t('ed.save_as_exists', '{name} already exists. Overwrite it?', { name: destName })}</span>
      <span class="ed-banner-actions">
        ${raw(uiButton({ label: t('ed.overwrite', 'Overwrite'), variant: 'danger', extra: { 'data-ed-act': 'confirm-save-as-overwrite' } }))}
        ${raw(uiButton({ label: t('ed.cancel', 'Cancel'), extra: { 'data-ed-act': 'cancel-save-as-overwrite' } }))}
      </span>
    </div>`);
  }
  if (tab?.conflict) {
    parts.push(html`<div class="ed-banner is-warn" role="alert">
      <span class="ed-banner-msg">${t('ed.conflict_msg', 'This file changed on disk since you opened it.')}</span>
      <span class="ed-banner-actions">
        ${raw(uiButton({ label: t('ed.compare_disk', 'Compare with disk'), extra: { 'data-ed-act': 'compare-disk' } }))}
        ${raw(uiButton({ label: t('ed.reload_disk', 'Reload from disk'), extra: { 'data-ed-act': 'reload' } }))}
        ${raw(uiButton({ label: t('ed.save_copy', 'Save as copy'), extra: { 'data-ed-act': 'save-copy' } }))}
        ${raw(uiButton({ label: t('ed.overwrite', 'Overwrite'), variant: 'danger', extra: { 'data-ed-act': 'force-save' } }))}
      </span>
    </div>`);
  }
  if (tab && _live) parts.push(String(_live.bannerHtml(tab)));
  if (tab?.asleep) {
    parts.push(html`<div class="ed-banner is-warn" role="alert" data-ed-asleep="${tab.path}">
      <span class="ed-banner-msg">${t('ed.drive_asleep', "This file's disk is asleep, so it wasn't opened automatically.")}</span>
      <span class="ed-banner-actions">
        ${raw(uiButton({ label: t('ed.wake_reopen', 'Wake & reopen'), variant: 'primary', extra: { 'data-ed-act': 'wake-reopen' } }))}
      </span>
    </div>`);
  }
  if (tab?.error) {
    parts.push(html`<div class="ed-banner is-danger" role="alert">
      <span class="ed-banner-msg">${tab.error}</span>
      <span class="ed-banner-actions">
        ${raw(uiButton({ label: t('ed.dismiss', 'Dismiss'), extra: { 'data-ed-act': 'dismiss-error' } }))}
      </span>
    </div>`);
  }
  if (tab?.validation?.state === 'invalid') {
    parts.push(html`<div class="ed-banner is-warn ed-diag-banner" role="status">
      <span class="ed-banner-msg">${validationDetailText(tab.validation)}</span>
      <span class="ed-banner-actions">
        <button type="button" class="ed-syntax-err-btn ed-diag-jump" data-ed-act="jump-validation-error">${t('ed.go', 'Go')} ›</button>
        <button type="button" class="ed-syntax-err-btn ed-diag-kib" data-ed-act="ask-kib-fix">✨ ${t('ed.ask_kib_fix', 'Ask Kib to fix')}</button>
      </span>
    </div>`);
  }
  slot.innerHTML = parts.join('');
}

function activeFindResult(tab) {
  return searchMatches(tab ? tab.content : '', _findQuery, {
    caseSensitive: _findCase,
    wholeWord: _findWholeWord,
    regex: _findRegex,
  });
}

function findCountLabel(res) {
  if (!_findQuery) return '';
  if (res.error) return t('ed.regex_invalid', 'Invalid regex');
  if (!res.matches.length) return t('ed.find_none', 'No matches');
  const norm = ((_findIndex % res.matches.length) + res.matches.length) % res.matches.length;
  const cur = norm + 1;
  if (res.capped) return t('ed.find_capped', '{cur} of {total}+', { cur, total: res.matches.length });
  return t('ed.find_of', '{cur} of {total}', { cur, total: res.matches.length });
}

function renderFindbar(tab) {
  const slot = document.getElementById('ed-find-slot');
  if (!slot) return;
  if (!_findOpen || !tab) {
    slot.innerHTML = '';
    return;
  }
  const res = activeFindResult(tab);
  const hasErr = Boolean(res.error);
  const countText = findCountLabel(res);
  const navDisabled = hasErr;
  const navTitle = hasErr ? String(res.error) : '';
  const replaceDisabled = !tab.writable || hasErr;
  const replaceOneTitle = !tab.writable
    ? t('ed.read_only', 'Read-only')
    : hasErr
      ? String(res.error)
      : t('ed.replace', 'Replace');
  const replaceAllTitle = !tab.writable
    ? t('ed.read_only', 'Read-only')
    : hasErr
      ? String(res.error)
      : t('ed.replace_all', 'Replace all');
  slot.innerHTML = html`<div class="ed-findbar" role="search">
    <input id="ed-find-input" class="ed-find-input${hasErr ? ' is-error' : ''}" type="search" value="${_findQuery}" placeholder="${t('ed.find_ph', 'Find…')}" aria-label="${t('ed.find_ph', 'Find…')}" ${hasErr ? raw('aria-invalid="true"') : raw('')} />
    <input id="ed-replace-input" class="ed-find-input" type="text" value="${_replaceText}" placeholder="${t('ed.replace_ph', 'Replace with…')}" aria-label="${t('ed.replace_ph', 'Replace with…')}" ${tab.writable ? raw('') : raw('disabled')} />
    ${raw(uiButton({ label: t('ed.case_btn', 'Aa'), small: true, extra: { 'data-ed-act': 'find-case', 'aria-pressed': _findCase ? 'true' : 'false', title: t('ed.match_case', 'Match case') } }))}
    ${raw(uiButton({ label: t('ed.word_btn', 'W'), small: true, extra: { 'data-ed-act': 'find-word', 'aria-pressed': _findWholeWord ? 'true' : 'false', title: t('ed.match_word', 'Whole word') } }))}
    ${raw(uiButton({ label: t('ed.regex_btn', '.*'), small: true, extra: { 'data-ed-act': 'find-regex', 'aria-pressed': _findRegex ? 'true' : 'false', title: t('ed.use_regex', 'Regular expression') } }))}
    <span class="ed-find-count${hasErr ? ' is-error' : ''}" id="ed-find-count" title="${navTitle}">${countText}</span>
    ${raw(uiButton({ label: t('ed.prev', 'Prev'), small: true, extra: { 'data-ed-act': 'find-prev', title: navTitle || t('ed.prev', 'Prev'), disabled: navDisabled } }))}
    ${raw(uiButton({ label: t('ed.next', 'Next'), small: true, extra: { 'data-ed-act': 'find-next', title: navTitle || t('ed.next', 'Next'), disabled: navDisabled } }))}
    ${raw(uiButton({ label: t('ed.replace', 'Replace'), small: true, extra: { 'data-ed-act': 'replace-one', title: replaceOneTitle, disabled: replaceDisabled } }))}
    ${raw(uiButton({ label: t('ed.replace_all', 'Replace all'), small: true, extra: { 'data-ed-act': 'replace-all', title: replaceAllTitle, disabled: replaceDisabled } }))}
    <button type="button" class="ed-find-close" data-ed-act="close-find" aria-label="${t('ed.close_find', 'Close find')}">×</button>
  </div>`;
}

function renderRecentList(activePath = '') {
  if (!_recentFiles.length) {
    return html`<p class="ed-card-note">${t('ed.recent_empty', 'Files you open or save appear here.')}</p>`;
  }
  return html`<ul class="ed-recent-list">
    ${raw(
      _recentFiles
        .map((item) => {
          const isCur = Boolean(activePath && item.path === activePath);
          return html`<li>
            <button type="button" class="ed-recent-item${isCur ? ' is-current' : ''}" data-ed-open-recent="${item.path}" title="${item.path}">
              <span class="ed-recent-ic">${raw(IC_FILE)}</span>
              <span class="ed-recent-text">
                <span class="ed-recent-name">${item.name}</span>
                <span class="ed-recent-dir">${formatParentDir(item.path)}</span>
              </span>
            </button>
          </li>`;
        })
        .join('')
    )}
  </ul>`;
}

function renderInspector(tab) {
  const aside = document.getElementById('ed-inspector');
  const shell = document.getElementById('ed-shell');
  if (!aside) return;
  const open = Boolean(tab && _inspectorOpen);
  aside.hidden = !open;
  shell?.classList.toggle('is-inspector-open', open);
  if (!tab) {
    aside.innerHTML = '';
    return;
  }
  const lines = tab.content.split('\n').length;
  const modText = tab.mtimeMs ? formatDateTime(tab.mtimeMs, undefined, '') : '';
  const safetyNote = tab.writable
    ? t('ed.save_safe_note', 'Saves safely without overwriting if another device changed this file.')
    : t('ed.ro_note', 'This file is read-only. Use Save as… to keep a copy elsewhere.');
  const pathDisplay = tab.path ? renderBreadcrumb(tab.path) : t('ed.not_saved_yet', 'Not saved to a folder yet');
  const langOptions = Object.entries(LANG_LABELS)
    .map(
      ([slug, label]) =>
        html`<option value="${slug}" ${tab.language === slug ? raw('selected') : raw('')}>${label}</option>`
    )
    .join('');
  const activeEnc = tab.writable ? tab.encoding : tab.reopenEncoding || tab.encoding;
  const encOptions = Object.entries(ENCODING_LABELS)
    .map(
      ([slug, label]) =>
        html`<option value="${slug}" ${activeEnc === slug ? raw('selected') : raw('')}>${label}</option>`
    )
    .join('');
  const encSelectDisabled = !tab.writable && !tab.path;
  const encSelectTitle = !tab.writable
    ? tab.path
      ? t('ed.encoding_ro_hint', 'Read-only: choose an encoding and click Reopen to view it differently')
      : t('ed.read_only', 'Read-only')
    : t('ed.encoding', 'Encoding');
  const canReopen = Boolean(tab.path && !tab.loading && !tab.saving);
  const canFormat = Boolean(tab.writable && !tab.loading && !tab.saving && tab.validation?.state !== 'invalid');
  const formatTitle = !tab.writable
    ? t('ed.read_only', 'Read-only')
    : tab.validation?.state === 'invalid'
      ? t('ed.format_invalid', 'Fix syntax errors before formatting')
      : t('ed.format', 'Format');
  const canRevert = Boolean(tab.path && tab.dirty && !tab.loading && !tab.saving);
  const revertTitle = !tab.path
    ? t('ed.revert_untitled', 'File has not been saved yet')
    : !tab.dirty
      ? t('ed.revert_clean', 'No unsaved changes to revert')
      : t('ed.revert', 'Revert');

  aside.innerHTML = html`
    <div class="ed-sheet-head">
      <button type="button" class="ed-sheet-back" data-ed-act="close-inspector">${raw(IC_BACK)}<span>${t('ed.back_to_file', 'Back to file')}</span></button>
      <span class="ed-sheet-title">${t('ed.file_details', 'File details')}</span>
    </div>
    ${_prefs.together && _live ? _live.cardHtml(tab) : ''}
    <section class="ed-card">
      <h2 class="ed-card-title">${t('ed.file_details', 'File details')}</h2>
      <div class="ed-crumb-wrap">
        <span class="ed-fact-label">${t('ed.path', 'Location')}</span>
        <button type="button" class="ed-crumb-btn" data-ed-act="reveal-path" title="${tab.path ? t('ed.open_in_files', 'Show in Files') : pathDisplay}" ${tab.path ? raw('') : raw('disabled')}>${pathDisplay}</button>
        ${
          tab.path && canOpenTerminal()
            ? html`<div class="ed-crumb-actions">${raw(
                uiButton({
                  label: t('ed.open_in_terminal', 'Open folder in Terminal'),
                  small: true,
                  extra: { 'data-ed-act': 'open-folder-terminal' },
                })
              )}</div>`
            : raw('')
        }
      </div>
      <dl class="ed-facts">
        <div class="ed-fact-row">
          <dt class="ed-fact-label"><label for="ed-lang-select">${t('ed.language', 'Format')}</label></dt>
          <dd class="ed-fact-val">
            <select id="ed-lang-select" class="ed-select">${raw(langOptions)}</select>
          </dd>
        </div>
        ${
          CHECKABLE_LANGS.has(tab.language)
            ? html`<div class="ed-fact-row">
                <dt class="ed-fact-label">${t('ed.validation', 'Syntax')}</dt>
                ${renderValidationFactContent(tab)}
              </div>`
            : raw('')
        }
        <div class="ed-fact-row">
          <dt class="ed-fact-label"><label for="ed-encoding-select">${t('ed.encoding', 'Encoding')}</label></dt>
          <dd class="ed-fact-val has-control">
            <span class="ed-fact-control">
              <select id="ed-encoding-select" class="ed-select" title="${encSelectTitle}" ${encSelectDisabled ? raw('disabled') : raw('')}>${raw(encOptions)}</select>
              ${
                tab.path
                  ? raw(
                      uiButton({
                        label: t('ed.reopen', 'Reopen'),
                        small: true,
                        extra: {
                          'data-ed-act': 'reopen-encoding',
                          title: t('ed.reopen_encoding_title', 'Reopen file from disk using this encoding'),
                          disabled: !canReopen,
                        },
                      })
                    )
                  : raw('')
              }
            </span>
          </dd>
        </div>
        <div class="ed-fact-row">
          <dt class="ed-fact-label"><label for="ed-eol-select">${t('ed.line_endings', 'Line endings')}</label></dt>
          <dd class="ed-fact-val">
            <select id="ed-eol-select" class="ed-select" ${tab.writable ? raw('') : raw('disabled')}>
              <option value="lf" ${tab.eol === 'lf' ? raw('selected') : raw('')}>${t('ed.eol_lf', 'LF (Unix / macOS)')}</option>
              <option value="crlf" ${tab.eol === 'crlf' ? raw('selected') : raw('')}>${t('ed.eol_crlf', 'CRLF (Windows)')}</option>
            </select>
          </dd>
        </div>
        <div class="ed-fact-row">
          <dt class="ed-fact-label"><label for="ed-indent-select">${t('ed.indent_mode', 'Indentation')}</label></dt>
          <dd class="ed-fact-val">
            <select id="ed-indent-select" class="ed-select">
              <option value="spaces-2" ${_prefs.indent === 'spaces-2' ? raw('selected') : raw('')}>${t('ed.indent_two', 'Spaces: 2')}</option>
              <option value="spaces-4" ${_prefs.indent === 'spaces-4' ? raw('selected') : raw('')}>${t('ed.indent_four', 'Spaces: 4')}</option>
              <option value="tabs" ${_prefs.indent === 'tabs' ? raw('selected') : raw('')}>${t('ed.indent_tabs', 'Tabs')}</option>
            </select>
          </dd>
        </div>
        <div class="ed-fact-row">
          <dt class="ed-fact-label"><label for="ed-size-select">${t('ed.text_size', 'Text size')}</label></dt>
          <dd class="ed-fact-val">
            <select id="ed-size-select" class="ed-select">
              <option value="sm" ${_prefs.fontSize === 'sm' ? raw('selected') : raw('')}>${t('ed.size_sm', 'Small')}</option>
              <option value="md" ${_prefs.fontSize === 'md' ? raw('selected') : raw('')}>${t('ed.size_md', 'Default')}</option>
              <option value="lg" ${_prefs.fontSize === 'lg' ? raw('selected') : raw('')}>${t('ed.size_lg', 'Large')}</option>
            </select>
          </dd>
        </div>
        <div class="ed-fact-row">
          <dt class="ed-fact-label" id="ed-together-label">${t('edtog.pref', 'Edit together')}</dt>
          <dd class="ed-fact-val">
            <button type="button" class="ed-switch" role="switch" aria-checked="${_prefs.together ? 'true' : 'false'}" aria-labelledby="ed-together-label" data-ed-act="toggle-together" title="${t('edtog.pref_hint', 'See the cursors and changes of others who open the same file, as they type')}"></button>
          </dd>
        </div>
        <div class="ed-fact-row">
          <dt class="ed-fact-label">${t('ed.size', 'Size')}</dt>
          <dd class="ed-fact-val is-mono" id="ed-info-size">${formatBytes(tab.size)}</dd>
        </div>
        <div class="ed-fact-row">
          <dt class="ed-fact-label">${t('ed.lines', 'Lines')}</dt>
          <dd class="ed-fact-val is-mono" id="ed-info-lines">${t('ed.lines_count', '{count, plural, one {# line} other {# lines}}', { count: lines })}</dd>
        </div>
        ${
          modText
            ? html`<div class="ed-fact-row">
                <dt class="ed-fact-label">${t('ed.modified', 'Modified')}</dt>
                <dd class="ed-fact-val">${modText}</dd>
              </div>`
            : raw('')
        }
        <div class="ed-fact-row">
          <dt class="ed-fact-label">${t('ed.access', 'Access')}</dt>
          <dd class="ed-fact-val${tab.writable ? '' : ' is-warn'}">${tab.writable ? t('ed.writable', 'Editable') : t('ed.read_only', 'Read-only')}</dd>
        </div>
      </dl>
      <div class="ed-card-actions">
        ${raw(
          uiButton({
            label: t('ed.save_as', 'Save as…'),
            extra: {
              'data-ed-act': 'save-as',
              title: tab.loading ? t('ed.loading', 'Loading…') : t('ed.save_as', 'Save as…'),
              disabled: tab.loading || tab.saving,
            },
          })
        )}
        ${
          FORMATTABLE_LANGS.has(tab.language)
            ? raw(
                uiButton({
                  label: t('ed.format', 'Format'),
                  extra: {
                    'data-ed-act': 'format-doc',
                    title: formatTitle,
                    disabled: !canFormat,
                  },
                })
              )
            : raw('')
        }
        ${raw(
          uiButton({
            label: t('ed.revert', 'Revert'),
            extra: {
              'data-ed-act': 'request-revert',
              title: revertTitle,
              disabled: !canRevert,
            },
          })
        )}
        ${
          tab.path
            ? html`${raw(
                uiButton({
                  label: t('ed.versions', 'Compare versions'),
                  extra: { 'data-ed-act': 'toggle-diff', 'aria-pressed': tab.diffMode ? 'true' : 'false' },
                })
              )}
              ${raw(uiButton({ label: t('ed.reload', 'Reload'), extra: { 'data-ed-act': 'reload' } }))}`
            : raw('')
        }
      </div>
      <div class="ed-safety-note${tab.writable ? '' : ' is-warn'}">
        <span class="ed-safety-ic">${raw(tab.writable ? IC_SHIELD : IC_LOCK)}</span>
        <p>${safetyNote}</p>
      </div>
    </section>
    <section class="ed-card">
      <h2 class="ed-card-title">${t('ed.recent_files', 'Recent files')}</h2>
      ${renderRecentList(tab.path)}
    </section>
    <section class="ed-card ed-shortcuts-card">
      <h2 class="ed-card-title">${t('ed.shortcuts', 'Shortcuts')}</h2>
      <ul class="ed-kbd-list">
        <li><span>${t('ed.save', 'Save')}</span><kbd class="ed-kbd" data-sample>Ctrl / ⌘ S</kbd></li>
        <li><span>${t('ed.find', 'Find')}</span><kbd class="ed-kbd" data-sample>Ctrl / ⌘ F</kbd></li>
        <li><span>${t('ed.replace', 'Replace')}</span><kbd class="ed-kbd" data-sample>Ctrl / ⌘ H</kbd></li>
        <li><span>${t('ed.sc_goto_line', 'Go to line')}</span><kbd class="ed-kbd" data-sample>Ctrl / ⌘ G</kbd></li>
        <li><span>${t('ed.sc_indent', 'Indent')}</span><kbd class="ed-kbd" data-sample>Tab</kbd></li>
      </ul>
    </section>
  `;
}

function versionDisplayLabel(v, index) {
  if (v.label) return v.label;
  const ts = v.created || (typeof v.mtime === 'number' ? v.mtime * 1000 : null);
  if (ts) {
    const formatted = formatDateTime(ts, undefined, '');
    if (formatted) return formatted;
  }
  return `#${index + 1}`;
}

function renderDiffView(tab) {
  const options = tab.versions
    .map(
      (v, idx) =>
        html`<option value="${v.id}" ${v.id === tab.selectedVersion ? raw('selected') : raw('')}>${versionDisplayLabel(v, idx)}</option>`
    )
    .join('');
  let body;
  let statsHtml = raw('');
  if (!tab.versions.length) {
    body = html`<div class="ed-empty"><p class="ed-empty-sub">${t('ed.no_versions', 'No earlier snapshots or versions found for this file.')}</p></div>`;
  } else if (tab.diffOldText === null) {
    body = html`<div class="ed-empty"><p class="ed-empty-sub">${t('ed.loading_version', 'Loading earlier version…')}</p></div>`;
  } else {
    const rows = computeLineDiff(tab.diffOldText, tab.content);
    const stats = diffStats(rows);
    statsHtml = html`<span class="ed-diff-stats"><span class="ed-diff-stat-add">+${stats.added}</span><span class="ed-diff-stat-sep" aria-hidden="true">/</span><span class="ed-diff-stat-del">−${stats.removed}</span></span>`;
    body = rows
      .map((r) => {
        const cls = r.kind === 'add' ? ' is-add' : r.kind === 'del' ? ' is-del' : '';
        const sign = r.kind === 'add' ? '+' : r.kind === 'del' ? '-' : ' ';
        return html`<div class="ed-diff-row${cls}"><span class="ed-diff-ln">${r.oldLine ?? ''}</span><span class="ed-diff-ln">${r.newLine ?? ''}</span><span class="ed-diff-sign">${sign}</span><span>${r.text}</span></div>`;
      })
      .join('');
  }
  return html`<div class="ed-diff-pane">
    <div class="ed-diff-bar">
      <label class="ed-diff-label" for="ed-version-select">${t('ed.compare_with', 'Compare current buffer against:')}</label>
      <select id="ed-version-select" class="ed-diff-select" ${tab.versions.length ? raw('') : raw('disabled')}>${raw(options)}</select>
      ${statsHtml}
      ${raw(uiButton({ label: t('ed.back_to_editor', 'Back to editor'), small: true, extra: { 'data-ed-act': 'toggle-diff' } }))}
    </div>
    <div class="ed-diff-body">${raw(body)}</div>
  </div>`;
}

function renderWorkspace(tab) {
  const ws = document.getElementById('ed-workspace');
  const shell = document.getElementById('ed-shell');
  if (!ws) return;
  applyWorkspacePrefs(ws);
  shell?.classList.toggle('is-empty', !tab);
  if (!tab) {
    const recentBlock = _recentFiles.length
      ? html`<div class="ed-empty-recent">
          <h3 class="ed-empty-recent-title">${t('ed.recent_files', 'Recent files')}</h3>
          ${renderRecentList()}
        </div>`
      : '';
    ws.innerHTML = html`<div class="ed-empty">
      <div class="ed-empty-card">
        <div class="ed-empty-badge" aria-hidden="true">
          <svg class="ic ed-empty-ic" aria-hidden="true"><use href="${ICON}"/></svg>
        </div>
        <h2 class="ed-empty-title">${t('ed.empty_title', 'No file open')}</h2>
        <p class="ed-empty-sub">${t('ed.empty_sub', 'Open any text or configuration file from Files, or start a new one here.')}</p>
        <div class="ed-empty-actions">
          ${raw(uiButton({ label: t('ed.open_file', 'Open file…'), variant: 'primary', extra: { 'data-ed-act': 'open-path' } }))}
          ${raw(uiButton({ label: t('ed.new_file', 'New file'), extra: { 'data-ed-act': 'new-tab' } }))}
        </div>
        ${recentBlock}
      </div>
    </div>`;
    return;
  }
  if (tab.loading) {
    ws.innerHTML = html`<div class="ed-empty"><p class="ed-empty-sub">${t('ed.loading', 'Loading…')}</p></div>`;
    return;
  }
  if (tab.diffMode) {
    ws.innerHTML = renderDiffView(tab);
    return;
  }
  const showCode = tab.previewMode !== 'preview';
  const showPreview = isMarkdownFile(tab.name, tab.language) && tab.previewMode !== 'edit';
  const codeHtml = showCode
    ? html`<div class="ed-pane">
        <div class="ed-gutter" id="ed-gutter" aria-hidden="true">${lineNumbersFor(tab.content)}</div>
        <div class="ed-code-stack">
          <pre class="ed-highlight" id="ed-highlight" aria-hidden="true">${raw(highlightCode(tab.content, tab.language))}</pre>
          <textarea
            id="ed-textarea"
            class="ed-textarea"
            spellcheck="false"
            autocomplete="off"
            autocorrect="off"
            autocapitalize="off"
            aria-label="${tab.name}"
            ${tab.writable ? raw('') : raw('readonly')}
          ></textarea>
        </div>
      </div>`
    : '';
  const previewHtml = showPreview
    ? html`<div class="ed-preview-pane" id="ed-preview-pane"><article class="quicklook-markdown">${raw(renderMarkdown(tab.content || ''))}</article></div>`
    : '';
  ws.innerHTML = html`${raw(codeHtml)}${raw(previewHtml)}`;
  const ta = /** @type {HTMLTextAreaElement | null} */ (ws.querySelector('#ed-textarea'));
  const hl = ws.querySelector('#ed-highlight');
  const gutter = ws.querySelector('#ed-gutter');
  if (ta) {
    ta.value = tab.content;
    ta.addEventListener('input', () => {
      const wasDirty = tab.dirty;
      tab.content = ta.value;
      tab.dirty = isTabDirty(tab);
      _live?.local(tab);
      if (tab.dirty !== wasDirty) {
        renderTabs();
        renderHeaderActions(tab);
      }
      if (tab.dirty) scheduleEditorDraft(tab);
      else clearEditorDraft(tab.path);

      const runNonVisual = () => {
        tab.size = utf8Bytes(tab.content);
        updateInspectorMetrics(tab);
        scheduleValidation(tab);
        if (_findOpen) refreshFindCount(tab);
      };

      const prevTimer = _largeInputTimers.get(tab.id);
      if (prevTimer !== undefined) {
        clearTimeout(prevTimer);
        _largeInputTimers.delete(tab.id);
      }
      const prevPreview = _previewTimers.get(tab.id);
      if (prevPreview !== undefined) {
        clearTimeout(prevPreview);
        _previewTimers.delete(tab.id);
      }

      if (tab.content.length > LARGE_FILE_CHARS) {
        const snap = tab.content;
        const timer = setTimeout(() => {
          _largeInputTimers.delete(tab.id);
          if (!_tabs.includes(tab) || tab.content !== snap) return;
          updateCodeLayers(tab);
          runNonVisual();
        }, LARGE_INPUT_DEBOUNCE_MS);
        _largeInputTimers.set(tab.id, timer);
      } else {
        // Keep #ed-highlight synchronous up to 128 KB so transparent-textarea typing is always visible immediately
        updateCodeLayers(tab, { skipPreview: true });
        if (tab.previewMode !== 'edit') {
          const snap = tab.content;
          const pTimer = setTimeout(() => {
            _previewTimers.delete(tab.id);
            if (!_tabs.includes(tab) || tab.content !== snap) return;
            updateMarkdownPreview(tab);
          }, LARGE_INPUT_DEBOUNCE_MS);
          _previewTimers.set(tab.id, pTimer);
        }
        if (tab.content.length > HEAVY_DEBOUNCE_CHARS) {
          const snap = tab.content;
          const timer = setTimeout(() => {
            _largeInputTimers.delete(tab.id);
            if (!_tabs.includes(tab) || tab.content !== snap) return;
            runNonVisual();
          }, LARGE_INPUT_DEBOUNCE_MS);
          _largeInputTimers.set(tab.id, timer);
        } else {
          runNonVisual();
        }
      }
    });
    ta.addEventListener(
      'scroll',
      () => {
        const st = ta.scrollTop;
        const sl = ta.scrollLeft;
        if (hl) {
          hl.scrollTop = st;
          hl.scrollLeft = sl;
        }
        if (gutter) gutter.scrollTop = st;
        const layer = document.getElementById('ed-live-layer');
        if (layer) {
          layer.scrollTop = st;
          layer.scrollLeft = sl;
        }
      },
      { passive: true }
    );
    const moved = () => {
      updateStatusbar(tab, ta);
      _live?.selected(tab);
    };
    ta.addEventListener('keyup', moved);
    ta.addEventListener('click', moved);
    ta.addEventListener('select', moved);
    ta.addEventListener('keydown', (e) => {
      const applyEdit = (res) => {
        if (!res) return;
        const oldVal = ta.value;
        const newVal = res.value;
        const changed = newVal !== oldVal;
        if (changed) {
          let diffStart = 0;
          const minLen = Math.min(oldVal.length, newVal.length);
          while (diffStart < minLen && oldVal[diffStart] === newVal[diffStart]) diffStart += 1;
          let oldEnd = oldVal.length;
          let newEnd = newVal.length;
          while (oldEnd > diffStart && newEnd > diffStart && oldVal[oldEnd - 1] === newVal[newEnd - 1]) {
            oldEnd -= 1;
            newEnd -= 1;
          }
          const inserted = newVal.slice(diffStart, newEnd);
          let usedExec = false;
          if (typeof document.execCommand === 'function') {
            try {
              ta.setSelectionRange(diffStart, oldEnd);
              usedExec = document.execCommand('insertText', false, inserted) && ta.value === newVal;
            } catch {
              usedExec = false;
            }
          }
          if (!usedExec) {
            ta.value = newVal;
            ta.selectionStart = res.start;
            ta.selectionEnd = res.end;
            ta.dispatchEvent(new Event('input'));
          } else {
            ta.selectionStart = res.start;
            ta.selectionEnd = res.end;
            moved();
          }
        } else {
          ta.selectionStart = res.start;
          ta.selectionEnd = res.end;
          moved();
        }
      };
      const mod = e.metaKey || e.ctrlKey;
      if (e.key === 'Tab' && tab.writable) {
        e.preventDefault();
        applyEdit(
          applyIndent(ta.value, ta.selectionStart, ta.selectionEnd, {
            outdent: e.shiftKey,
            unit: indentUnit(),
          })
        );
      } else if (mod && !e.altKey && (e.key === '/' || e.code === 'Slash') && tab.writable) {
        e.preventDefault();
        applyEdit(toggleLineComment(ta.value, ta.selectionStart, ta.selectionEnd, tab.language));
      } else if (e.altKey && !mod && (e.key === 'ArrowUp' || e.key === 'ArrowDown') && tab.writable) {
        e.preventDefault();
        applyEdit(moveLines(ta.value, ta.selectionStart, ta.selectionEnd, e.key === 'ArrowUp' ? -1 : 1));
      } else if (mod && e.shiftKey && !e.altKey && e.key.toLowerCase() === 'k' && tab.writable) {
        e.preventDefault();
        applyEdit(deleteCurrentLine(ta.value, ta.selectionStart, ta.selectionEnd));
      } else if (
        !e.isComposing &&
        tab.writable &&
        !mod &&
        !e.altKey &&
        e.key.length === 1 &&
        '([{"\'`)]}'.includes(e.key)
      ) {
        const pairRes = applyAutoPair(ta.value, ta.selectionStart, ta.selectionEnd, e.key);
        if (pairRes.handled) {
          e.preventDefault();
          applyEdit(pairRes);
        }
      } else if (
        e.key === 'Enter' &&
        !e.isComposing &&
        tab.writable &&
        !e.shiftKey &&
        !e.ctrlKey &&
        !e.metaKey &&
        !e.altKey
      ) {
        const start = ta.selectionStart;
        const end = ta.selectionEnd;
        const indent = computeAutoIndent(ta.value, start, tab.language, indentUnit());
        if (indent.length > 0) {
          e.preventDefault();
          const val = ta.value;
          ta.value = `${val.slice(0, start)}\n${indent}${val.slice(end)}`;
          ta.selectionStart = ta.selectionEnd = start + 1 + indent.length;
          ta.dispatchEvent(new Event('input'));
        }
      }
    });
  }
}

function quickOpenItems() {
  const q = _quickOpenQuery.trim().toLowerCase();
  /** @type {Array<{ path: string, name: string, source: 'recent' | 'sibling' }>} */
  const combined = [];
  const seen = new Set();
  for (const r of _recentFiles) {
    if (!r?.path || seen.has(r.path)) continue;
    seen.add(r.path);
    combined.push({ path: r.path, name: r.name || r.path.split('/').pop() || r.path, source: 'recent' });
  }
  for (const s of _quickOpenSiblings) {
    if (!s?.path || seen.has(s.path)) continue;
    seen.add(s.path);
    combined.push(s);
  }
  if (!q) return combined.slice(0, 20);
  return combined
    .filter((item) => item.name.toLowerCase().includes(q) || item.path.toLowerCase().includes(q))
    .slice(0, 20);
}

function renderQuickOpen() {
  const slot = document.getElementById('ed-quick-open-slot');
  if (!slot) return;
  if (!_quickOpen) {
    slot.innerHTML = '';
    return;
  }
  const items = quickOpenItems();
  if (_quickOpenIdx >= items.length) _quickOpenIdx = Math.max(0, items.length - 1);
  slot.innerHTML = html`<div class="ed-qo-backdrop" data-ed-act="close-quick-open">
    <div class="ed-qo-dialog" role="dialog" aria-label="${t('ed.quick_open_title', 'Quick Open')}">
      <input
        type="text"
        id="ed-qo-input"
        class="ed-qo-input"
        value="${_quickOpenQuery}"
        placeholder="${t('ed.quick_open_ph', 'Type a file name from recent or sibling files…')}"
        aria-label="${t('ed.quick_open_title', 'Quick Open')}"
        autocomplete="off"
      />
      <div class="ed-qo-list" role="listbox">
        ${
          items.length
            ? items.map(
                (item, idx) => html`<button
                  type="button"
                  role="option"
                  aria-selected="${idx === _quickOpenIdx ? 'true' : 'false'}"
                  class="ed-qo-item${idx === _quickOpenIdx ? ' is-active' : ''}"
                  data-ed-qo-path="${item.path}"
                >
                  <span class="ed-qo-name">${item.name}</span>
                  <span class="ed-qo-meta">${item.source === 'recent' ? t('ed.qo_recent', 'Recent') : t('ed.qo_sibling', 'Same folder')} · ${item.path}</span>
                </button>`
              )
            : html`<div class="ed-qo-empty">${t('ed.quick_open_empty', 'No matching recent or sibling files.')}</div>`
        }
      </div>
    </div>
  </div>`;
}

async function openQuickOpen(tab) {
  _quickOpen = true;
  _quickOpenQuery = '';
  _quickOpenIdx = 0;
  renderQuickOpen();
  const inp = /** @type {HTMLInputElement | null} */ (document.getElementById('ed-qo-input'));
  inp?.focus();
  const dir = tab?.path ? tab.path.slice(0, tab.path.lastIndexOf('/')) || '/' : '';
  if (dir && dir !== _quickOpenDir) {
    const seq = ++_quickOpenSeq;
    _quickOpenDir = dir;
    try {
      const res = await api.get(`/api/browse?path=${encodeURIComponent(dir)}`, { _confirmRetry: true });
      if (seq !== _quickOpenSeq || !_quickOpen) return;
      const files = Array.isArray(res?.files) ? res.files : [];
      _quickOpenSiblings = files
        .filter((f) => f && !f.is_dir && f.path && isEditableName(f.name || f.path))
        .map((f) => ({
          path: String(f.path),
          name: String(f.name || f.path.split('/').pop()),
          source: /** @type {'sibling'} */ ('sibling'),
        }));
      renderQuickOpen();
      const afterInp = /** @type {HTMLInputElement | null} */ (document.getElementById('ed-qo-input'));
      if (afterInp) {
        afterInp.focus();
        afterInp.setSelectionRange(afterInp.value.length, afterInp.value.length);
      }
    } catch {
      // sleeping drive or permission error: recent files still work without waking disks
    }
  }
}

function askKibToFixValidation(tab) {
  if (!tab || tab.validation?.state !== 'invalid') return;
  const lines = String(tab.content || '').split('\n');
  const errLine = Math.max(1, Number(tab.validation.line || 1));
  const startLine = Math.max(0, errLine - 8);
  const endLine = Math.min(lines.length, startLine + 24);
  const snippet = lines.slice(startLine, endLine).join('\n').slice(0, 1800);
  const detail = validationDetailText(tab.validation);
  const lang = tab.language || 'text';
  const prompt = t(
    'ed.ask_kib_fix_prompt',
    'Fix this {lang} validation error in {name}:\nError: {error}\n\n```{lang}\n{snippet}\n```',
    { lang, name: tab.name || 'file', error: detail, snippet }
  );
  if (typeof window.askKibAbout === 'function') {
    window.askKibAbout(tab.path || '', tab.name || '', prompt);
  } else {
    import('../management/ai.js').then((m) => m.askKibAbout?.(tab.path || '', tab.name || '', prompt)).catch(() => {});
  }
}

function parentFolderOf(filePath) {
  const s = String(filePath || '').replace(/\/+$/, '');
  const idx = s.lastIndexOf('/');
  return idx > 0 ? s.slice(0, idx) : idx === 0 ? '/' : '';
}

function activeFolderPath(tab = activeTab()) {
  if (tab?.path) return parentFolderOf(tab.path);
  return _treeRoot || '';
}

async function loadTreeDir(dirPath, { force = false } = {}) {
  if (!dirPath) return;
  if (!force && (_treeEntries.has(dirPath) || _treeLoading.has(dirPath))) return;
  const seq = ++_treeSeq;
  _treeLoading.add(dirPath);
  _treeError = '';
  renderSidebar(activeTab());
  try {
    const res = await api.get(`/api/browse?path=${encodeURIComponent(dirPath)}&dirs_only=0&limit=200&offset=0`, {
      _confirmRetry: true,
    });
    if (seq !== _treeSeq && !_treeLoading.has(dirPath)) return;
    const rawItems = Array.isArray(res?.files) ? res.files : Array.isArray(res?.items) ? res.items : [];
    const mapped = rawItems
      .filter((f) => f && f.path && f.name)
      .map((f) => ({
        name: String(f.name),
        path: String(f.path),
        is_dir: Boolean(f.is_dir),
      }))
      .sort((a, b) => (a.is_dir === b.is_dir ? a.name.localeCompare(b.name) : a.is_dir ? -1 : 1));
    _treeEntries.set(dirPath, mapped);
  } catch (err) {
    if (err?.status === 409 && (err?.error === 'drive_asleep' || err?.asleep)) {
      _treeError = t('ed.tree_asleep', 'Drive is asleep — folder tree skipped to avoid waking disks.');
    } else {
      _treeError = (err && err.message) || t('ed.tree_failed', 'Could not load folder contents.');
    }
  } finally {
    _treeLoading.delete(dirPath);
    renderSidebar(activeTab());
  }
}

function renderTreeNodes(dirPath, activePath, depth = 0) {
  const entries = _treeEntries.get(dirPath);
  if (!entries) {
    if (_treeLoading.has(dirPath)) {
      return html`<p class="ed-tree-note">${t('ed.loading', 'Loading…')}</p>`;
    }
    return html``;
  }
  if (!entries.length) {
    return depth === 0 ? html`<p class="ed-tree-note">${t('ed.tree_empty', 'Folder is empty.')}</p>` : html``;
  }
  const rows = entries.map((item) => {
    if (item.is_dir) {
      const expanded = _treeExpanded.has(item.path);
      const children = expanded && depth < 3 ? renderTreeNodes(item.path, activePath, depth + 1) : html``;
      return html`<li class="ed-tree-item">
        <button
          type="button"
          class="ed-tree-row ed-tree-dir${expanded ? ' is-open' : ''}"
          data-ed-tree-dir="${item.path}"
          aria-expanded="${expanded ? 'true' : 'false'}"
          title="${item.path}"
        >
          <span class="ed-tree-caret" aria-hidden="true">${expanded ? '▾' : '▸'}</span>
          <span class="ed-tree-label">${item.name}</span>
        </button>
        ${expanded ? html`<ul class="ed-tree-children" role="group">${children}</ul>` : html``}
      </li>`;
    }
    const isActive = Boolean(activePath && item.path === activePath);
    const editable = isEditableName(item.name);
    return html`<li class="ed-tree-item">
      <button
        type="button"
        class="ed-tree-row ed-tree-file${isActive ? ' is-active' : ''}${editable ? '' : ' is-dim'}"
        data-ed-tree-file="${item.path}"
        aria-current="${isActive ? 'page' : 'false'}"
        title="${item.path}"
      >
        <span class="ed-tree-dot" aria-hidden="true"></span>
        <span class="ed-tree-label">${item.name}</span>
      </button>
    </li>`;
  });
  return html`<ul class="ed-tree-list" role="tree">${rows}</ul>`;
}

function renderSidebar(tab) {
  const el = document.getElementById('ed-sidebar');
  if (!el) return;
  if (!_sidebarOpen) {
    el.hidden = true;
    el.innerHTML = '';
    return;
  }
  el.hidden = false;
  const folder = activeFolderPath(tab);
  if (folder && folder !== _treeRoot) {
    _treeRoot = folder;
    if (_sidebarMode === 'tree' && !_treeEntries.has(folder) && !_treeLoading.has(folder)) {
      void loadTreeDir(folder);
    }
  }
  const folderName = folder ? folder.split('/').filter(Boolean).pop() || '/' : t('ed.no_folder', 'No folder');
  const head = html`<div class="ed-sidebar-head">
    <div class="ed-sidebar-tabs" role="tablist" aria-label="${t('ed.folder_sidebar', 'Folder explorer')}">
      <button
        type="button"
        role="tab"
        class="ed-sb-tab${_sidebarMode === 'tree' ? ' is-active' : ''}"
        aria-selected="${_sidebarMode === 'tree' ? 'true' : 'false'}"
        data-ed-act="sidebar-tree"
      >${t('ed.files_tree', 'Files')}</button>
      <button
        type="button"
        role="tab"
        class="ed-sb-tab${_sidebarMode === 'search' ? ' is-active' : ''}"
        aria-selected="${_sidebarMode === 'search' ? 'true' : 'false'}"
        data-ed-act="sidebar-search"
        title="${t('ed.find_in_folder_tip', 'Find in folder (⌘⇧F)')}"
      >${t('ed.find_in_folder', 'Find in folder')}</button>
    </div>
    <button
      type="button"
      class="ed-sb-close"
      data-ed-act="toggle-sidebar"
      aria-label="${t('diagnostics.close_btn', 'Close')}"
      title="${t('diagnostics.close_btn', 'Close')}"
    >×</button>
  </div>`;

  if (_sidebarMode === 'search') {
    const summary = _folderSearchLoading
      ? t('ed.searching_folder', 'Searching…')
      : _folderSearchError
        ? _folderSearchError
        : _folderSearchQuery
          ? t(
              'ed.fsearch_summary',
              '{count, plural, one {# match} other {# matches}} ({files, plural, one {# file} other {# files}})',
              {
                count: _folderSearchMatches.length,
                files: _folderSearchScanned,
              }
            ) + (_folderSearchTruncated ? ` (${t('ed.fsearch_truncated', 'limit reached')})` : '')
          : t('ed.fsearch_hint', 'Search text files inside this folder.');
    const resultsHtml = _folderSearchMatches.length
      ? html`<ul class="ed-fsearch-list" role="list">
          ${_folderSearchMatches.map(
            (m) => html`<li>
              <button
                type="button"
                class="ed-fsearch-item"
                data-ed-fsearch-path="${m.path}"
                data-ed-fsearch-line="${m.line}"
                data-ed-fsearch-col="${m.col}"
                title="${m.rel_path}:${m.line}"
              >
                <span class="ed-fsearch-loc">${m.rel_path}:${m.line}</span>
                <span class="ed-fsearch-line">${m.text}</span>
              </button>
            </li>`
          )}
        </ul>`
      : html``;
    el.innerHTML = html`${head}
      <div class="ed-sb-body">
        <div class="ed-sb-folder" title="${folder}">${folderName}</div>
        <form class="ed-fsearch-form" id="ed-fsearch-form">
          <input
            type="text"
            id="ed-folder-search-input"
            class="ed-fsearch-input"
            value="${_folderSearchQuery}"
            placeholder="${t('ed.fsearch_ph', 'Search in folder…')}"
            aria-label="${t('ed.find_in_folder', 'Find in folder')}"
            autocomplete="off"
          />
          <div class="ed-fsearch-bar">
            <button
              type="button"
              class="btn-pill-toggle is-small"
              data-ed-act="fsearch-case"
              aria-pressed="${_folderSearchCase ? 'true' : 'false'}"
              title="${t('ed.match_case', 'Match case')}"
            >${t('ed.match_case_short', 'Aa')}</button>
            <button
              type="submit"
              class="btn-pill-toggle is-small is-primary"
              title="${!folder ? t('ed.no_folder', 'No folder') : t('ed.find_in_folder', 'Find in folder')}"
              ${!folder || _folderSearchLoading ? raw('disabled') : raw('')}
            >${t('ed.find', 'Find')}</button>
          </div>
        </form>
        <p class="ed-tree-note" role="status" aria-live="polite">${summary}</p>
        ${resultsHtml}
      </div>`;
    return;
  }

  const bodyContent = !folder
    ? html`<p class="ed-tree-note">${t('ed.tree_open_hint', 'Open a saved file to browse its sibling folder.')}</p>`
    : _treeError
      ? html`<p class="ed-tree-note" role="alert">${_treeError}</p>`
      : renderTreeNodes(folder, tab?.path || '', 0);
  el.innerHTML = html`${head}
    <div class="ed-sb-body">
      <div class="ed-sb-folder-row">
        <span class="ed-sb-folder" title="${folder}">${folderName}</span>
        ${folder ? html`<button type="button" class="ed-sb-refresh" data-ed-act="tree-refresh" aria-label="${t('ed.refresh', 'Refresh')}" title="${t('ed.refresh', 'Refresh')}">↻</button>` : html``}
      </div>
      ${bodyContent}
    </div>`;
}

async function runFolderSearch() {
  const folder = activeFolderPath(activeTab());
  const q = _folderSearchQuery.trim();
  if (!folder || !q) return;
  const seq = ++_folderSearchSeq;
  _folderSearchLoading = true;
  _folderSearchError = '';
  renderSidebar(activeTab());
  try {
    const qs = new URLSearchParams({
      path: folder,
      q,
      case_sensitive: _folderSearchCase ? 'true' : 'false',
      no_wake: 'true',
    });
    const res = await api.get(`/api/editor/search?${qs.toString()}`);
    if (seq !== _folderSearchSeq) return;
    _folderSearchMatches = Array.isArray(res?.matches) ? res.matches : [];
    _folderSearchScanned = Number(res?.scanned_files || 0);
    _folderSearchTruncated = Boolean(res?.truncated);
  } catch (err) {
    if (seq !== _folderSearchSeq) return;
    _folderSearchMatches = [];
    _folderSearchScanned = 0;
    _folderSearchTruncated = false;
    if (err?.status === 409 && (err?.error === 'drive_asleep' || err?.asleep)) {
      _folderSearchError = t('ed.fsearch_asleep', 'Drive is asleep — folder search skipped.');
    } else {
      _folderSearchError = (err && err.message) || t('ed.fsearch_failed', 'Could not search this folder.');
    }
  } finally {
    if (seq === _folderSearchSeq) {
      _folderSearchLoading = false;
      renderSidebar(activeTab());
    }
  }
}

function openFolderSearch(tab) {
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
  if (ta && ta.selectionStart !== ta.selectionEnd) {
    const sel = ta.value.slice(ta.selectionStart, ta.selectionEnd);
    if (sel && !sel.includes('\n') && sel.length <= 120) _folderSearchQuery = sel;
  }
  _sidebarOpen = true;
  _sidebarMode = 'search';
  _prefs = { ..._prefs, sidebarOpen: true };
  persistPrefs();
  renderHeaderActions(tab);
  renderSidebar(tab);
  const inp = /** @type {HTMLInputElement | null} */ (document.getElementById('ed-folder-search-input'));
  inp?.focus();
  inp?.select?.();
}

function renderAll() {
  const tab = activeTab();
  renderTabs();
  renderHeaderActions(tab);
  renderQuickOpen();
  renderPrompt();
  renderBanners(tab);
  renderFindbar(tab);
  renderWorkspace(tab);
  renderInspector(tab);
  updateStatusbar(tab);
  syncPhoneHeader();
}

function jumpToLineCol(tab, line, col = 1) {
  if (!tab || tab.loading) return;
  if (tab.diffMode || tab.previewMode === 'preview') {
    tab.diffMode = false;
    if (tab.previewMode === 'preview') tab.previewMode = 'edit';
    renderAll();
  }
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
  const hl = document.getElementById('ed-highlight');
  const gutter = document.getElementById('ed-gutter');
  if (!ta) return;
  const offset = lineColToOffset(tab.content, line, col);
  ta.focus();
  ta.setSelectionRange(offset, offset);
  const totalLines = tab.content.split('\n').length;
  const clampedLine = Math.max(1, Math.min(totalLines, Math.floor(Number(line) || 1)));
  const computedLh =
    typeof window.getComputedStyle === 'function' ? parseFloat(window.getComputedStyle(ta).lineHeight) : NaN;
  const lineHeight = Number.isFinite(computedLh) && computedLh > 0 ? computedLh : 20;
  const targetTop = Math.max(0, (clampedLine - 1) * lineHeight - Math.floor((ta.clientHeight || 0) / 3));
  ta.scrollTop = targetTop;
  if (hl) {
    hl.scrollTop = ta.scrollTop;
    hl.scrollLeft = ta.scrollLeft;
  }
  if (gutter) gutter.scrollTop = ta.scrollTop;
  updateStatusbar(tab, ta);
}

function refreshFindCount(tab) {
  const countEl = document.getElementById('ed-find-count');
  if (!countEl || !tab) return;
  const res = activeFindResult(tab);
  const hasErr = Boolean(res.error);
  countEl.textContent = findCountLabel(res);
  countEl.classList.toggle('is-error', hasErr);
  countEl.title = hasErr ? String(res.error) : '';

  const findInput = document.getElementById('ed-find-input');
  if (findInput) {
    findInput.classList.toggle('is-error', hasErr);
    if (hasErr) findInput.setAttribute('aria-invalid', 'true');
    else findInput.removeAttribute('aria-invalid');
  }
  const prevBtn = /** @type {HTMLButtonElement | null} */ (document.querySelector('[data-ed-act="find-prev"]'));
  if (prevBtn) {
    prevBtn.disabled = hasErr;
    prevBtn.title = hasErr ? String(res.error) : t('ed.prev', 'Prev');
  }
  const nextBtn = /** @type {HTMLButtonElement | null} */ (document.querySelector('[data-ed-act="find-next"]'));
  if (nextBtn) {
    nextBtn.disabled = hasErr;
    nextBtn.title = hasErr ? String(res.error) : t('ed.next', 'Next');
  }
  const replOne = /** @type {HTMLButtonElement | null} */ (document.querySelector('[data-ed-act="replace-one"]'));
  if (replOne) {
    replOne.disabled = !tab.writable || hasErr;
    replOne.title = !tab.writable
      ? t('ed.read_only', 'Read-only')
      : hasErr
        ? String(res.error)
        : t('ed.replace', 'Replace');
  }
  const replAll = /** @type {HTMLButtonElement | null} */ (document.querySelector('[data-ed-act="replace-all"]'));
  if (replAll) {
    replAll.disabled = !tab.writable || hasErr;
    replAll.title = !tab.writable
      ? t('ed.read_only', 'Read-only')
      : hasErr
        ? String(res.error)
        : t('ed.replace_all', 'Replace all');
  }
}

function jumpToMatch(tab, delta = 0, opts = { focusEditor: true }) {
  if (!tab || !_findQuery) return;
  const res = activeFindResult(tab);
  if (res.error || !res.matches.length) {
    refreshFindCount(tab);
    return;
  }
  _findIndex = (_findIndex + delta + res.matches.length) % res.matches.length;
  const hit = res.matches[_findIndex];
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
  if (ta) {
    if (opts.focusEditor !== false) ta.focus();
    ta.setSelectionRange(hit.start, hit.end);
    updateStatusbar(tab, ta);
  }
  refreshFindCount(tab);
}

function applyInPlaceContentEdit(tab) {
  _live?.local(tab);
  renderTabs();
  if (activeTab()?.id !== tab.id) return;
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
  if (ta) {
    const scrollTop = ta.scrollTop;
    const scrollLeft = ta.scrollLeft;
    ta.value = tab.content;
    ta.scrollTop = scrollTop;
    ta.scrollLeft = scrollLeft;
  }
  renderHeaderActions(tab);
  updateCodeLayers(tab);
  updateInspectorMetrics(tab);
  refreshFindCount(tab);
}

function replaceCurrent(tab, opts = { focusEditor: true }) {
  if (!tab || !tab.writable || !_findQuery) return;
  const res = activeFindResult(tab);
  if (res.error || !res.matches.length) return;
  const norm = ((_findIndex % res.matches.length) + res.matches.length) % res.matches.length;
  const hit = res.matches[norm];
  const replacement = expandReplacement(_replaceText, hit, _findRegex);
  const afterOffset = hit.start + replacement.length;
  tab.content = tab.content.slice(0, hit.start) + replacement + tab.content.slice(hit.end);
  tab.size = utf8Bytes(tab.content);
  tab.dirty = isTabDirty(tab);
  if (tab.dirty) writeEditorDraft(tab);
  else clearEditorDraft(tab.path);
  const nextRes = activeFindResult(tab);
  if (!nextRes.error && nextRes.matches.length) {
    const nextIdx = nextRes.matches.findIndex((m) => m.start >= afterOffset);
    _findIndex = nextIdx >= 0 ? nextIdx : 0;
  } else {
    _findIndex = 0;
  }
  applyInPlaceContentEdit(tab);
  scheduleValidation(tab);
  jumpToMatch(tab, 0, opts);
}

function replaceAllMatches(tab) {
  if (!tab || !tab.writable || !_findQuery) return;
  const res = activeFindResult(tab);
  if (res.error || !res.matches.length) return;
  let out = '';
  let last = 0;
  for (const m of res.matches) {
    out += tab.content.slice(last, m.start) + expandReplacement(_replaceText, m, _findRegex);
    last = m.end;
  }
  out += tab.content.slice(last);
  tab.content = out;
  tab.size = utf8Bytes(tab.content);
  tab.dirty = isTabDirty(tab);
  if (tab.dirty) writeEditorDraft(tab);
  else clearEditorDraft(tab.path);
  _findIndex = 0;
  applyInPlaceContentEdit(tab);
  scheduleValidation(tab);
  showToast(
    t('ed.replaced_n', 'Replaced {count, plural, one {# match} other {# matches}}', { count: res.matches.length }),
    'success'
  );
}

function editorDraftKey(filePath) {
  const user = currentUser();
  const who = String(user?.username || user?.user_id || 'user');
  return `${EDITOR_DRAFT_PREFIX}${who}:${filePath}`;
}

function writeEditorDraft(tab) {
  if (!tab?.path || !tab.dirty) return;
  try {
    const raw = JSON.stringify({ etag: tab.etag || null, content: tab.content, savedAt: Date.now() });
    if (utf8Bytes(raw) > MAX_EDITOR_DRAFT_BYTES) return;
    window.sessionStorage?.setItem(editorDraftKey(tab.path), raw);
  } catch {
    // sessionStorage unavailable
  }
}

function readEditorDraft(filePath, etag) {
  if (!filePath) return null;
  try {
    const raw = window.sessionStorage?.getItem(editorDraftKey(filePath));
    if (!raw || utf8Bytes(raw) > MAX_EDITOR_DRAFT_BYTES) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed.content !== 'string') return null;
    if (etag && parsed.etag && parsed.etag !== etag) return null;
    return parsed;
  } catch {
    return null;
  }
}

/** Flushes any pending debounced draft writes to sessionStorage immediately (pagehide / tab switch / close). */
export function flushEditorDrafts() {
  for (const [path, entry] of _draftTimers.entries()) {
    clearTimeout(entry.timer);
    _draftTimers.delete(path);
    if (_tabs.includes(entry.tab) && entry.tab.dirty) writeEditorDraft(entry.tab);
  }
}

function bindPagehideFlush() {
  if (_pagehideBound || typeof window === 'undefined') return;
  _pagehideBound = true;
  window.addEventListener('pagehide', flushEditorDrafts);
}

function unbindPagehideFlush() {
  if (!_pagehideBound || typeof window === 'undefined') return;
  _pagehideBound = false;
  window.removeEventListener('pagehide', flushEditorDrafts);
}

function scheduleEditorDraft(tab) {
  if (!tab?.path) return;
  bindPagehideFlush();
  const prev = _draftTimers.get(tab.path);
  if (prev !== undefined) clearTimeout(prev.timer);
  const path = tab.path;
  const timer = setTimeout(() => {
    _draftTimers.delete(path);
    if (_tabs.includes(tab) && tab.dirty) writeEditorDraft(tab);
  }, EDITOR_DRAFT_DEBOUNCE_MS);
  _draftTimers.set(path, { timer, tab });
}

function clearEditorDraft(filePath) {
  if (!filePath) return;
  const prev = _draftTimers.get(filePath);
  if (prev !== undefined) {
    clearTimeout(prev.timer);
    _draftTimers.delete(filePath);
  }
  try {
    window.sessionStorage?.removeItem(editorDraftKey(filePath));
  } catch {
    // sessionStorage unavailable
  }
}

async function fetchTabContent(tab, { noWake = false, explicitEncoding = '', cursor = null, scrollTop = null } = {}) {
  if (!tab?.path) return tab;
  tab.loading = true;
  tab.lazy = false;
  tab.asleep = false;
  tab.error = '';
  renderAll();
  try {
    const encParam = explicitEncoding ? `&encoding=${encodeURIComponent(explicitEncoding)}` : '';
    const nwParam = noWake ? '&no_wake=1' : '';
    const res = await api.get(`/api/fs/editor/read?path=${encodeURIComponent(tab.path)}${encParam}${nwParam}`);
    const canonPath = res.path || tab.path;
    const dup = _tabs.find((x) => x.id !== tab.id && x.path === canonPath);
    if (dup) {
      _tabs = _tabs.filter((x) => x.id !== tab.id);
      _activeId = dup.id;
      recordRecentFile(dup.path, dup.name);
      renderAll();
      return dup;
    }
    tab.path = canonPath;
    tab.name = res.name || canonPath.split('/').pop() || tab.name;
    tab.content = res.content ?? '';
    tab.savedContent = tab.content;
    tab.size = typeof res.size === 'number' ? res.size : utf8Bytes(tab.content);
    tab.mtimeMs = typeof res.mtime_ns === 'number' ? Math.floor(res.mtime_ns / 1e6) : tab.mtimeMs;
    tab.encoding = normalizeEncoding(res.encoding || explicitEncoding || 'utf-8');
    tab.savedEncoding = tab.encoding;
    tab.reopenEncoding = tab.encoding;
    tab.etag = res.etag || null;
    tab.eol = res.eol === 'crlf' ? 'crlf' : 'lf';
    tab.savedEol = tab.eol;
    tab.language = res.language || 'plaintext';
    tab.langOverride = false;
    tab.writable = Boolean(res.writable);
    tab.conflict = false;
    tab.pendingSaveAs = '';
    tab.pendingRevert = false;
    tab.error = '';
    tab.asleep = false;
    const draft = readEditorDraft(tab.path, tab.etag);
    if (draft && draft.content !== tab.savedContent) {
      tab.content = draft.content;
      tab.size = utf8Bytes(tab.content);
      tab.dirty = true;
    } else {
      tab.dirty = false;
    }
    tab.savedHere = false;
    recordRecentFile(tab.path, tab.name);
  } catch (err) {
    if (err?.status === 409 && (err?.error === 'drive_asleep' || err?.asleep)) {
      tab.asleep = true;
      tab.error = '';
    } else {
      tab.error = (err && err.message) || t('ed.load_failed', 'Could not open this file.');
    }
    tab.writable = false;
  } finally {
    tab.loading = false;
    renderAll();
    if (!tab.error && !tab.asleep) {
      maybeJoin(tab);
      scheduleValidation(tab);
      const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
      if (ta) {
        if (Number.isInteger(cursor) && cursor >= 0 && cursor <= ta.value.length) {
          ta.selectionStart = cursor;
          ta.selectionEnd = cursor;
        }
        if (Number.isFinite(scrollTop) && scrollTop > 0) ta.scrollTop = scrollTop;
      }
    }
  }
  return tab;
}

function saveActiveTabViewport() {
  const cur = activeTab();
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
  if (cur && ta) {
    cur._pendingCursor = ta.selectionStart || 0;
    cur._pendingScroll = Math.round(ta.scrollTop || 0);
  }
}

function restoreTabViewport(tab) {
  if (!tab) return;
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
  if (!ta) return;
  if (Number.isInteger(tab._pendingCursor) && tab._pendingCursor >= 0 && tab._pendingCursor <= ta.value.length) {
    ta.selectionStart = tab._pendingCursor;
    ta.selectionEnd = tab._pendingCursor;
  }
  if (Number.isFinite(tab._pendingScroll) && tab._pendingScroll > 0) {
    ta.scrollTop = tab._pendingScroll;
    const hl = document.getElementById('ed-highlight');
    const gutter = document.getElementById('ed-gutter');
    if (hl) hl.scrollTop = ta.scrollTop;
    if (gutter) gutter.scrollTop = ta.scrollTop;
  }
}

export async function loadFileIntoEditor(filePath, opts = {}) {
  const cleaned = String(filePath || '').trim();
  if (!cleaned) return null;
  saveActiveTabViewport();
  const existing = _tabs.find((x) => x.path === cleaned);
  if (existing) {
    _activeId = existing.id;
    if (existing.lazy) return fetchTabContent(existing, opts);
    renderAll();
    restoreTabViewport(existing);
    return existing;
  }
  const tab = makeUntitledTab(cleaned.split('/').pop() || cleaned);
  tab.path = cleaned;
  _tabs.push(tab);
  _activeId = tab.id;
  return fetchTabContent(tab, opts);
}

export async function saveTab(tab, opts = {}) {
  if (!tab || tab.loading || tab.saving) return false;
  const targetPath = opts.path || tab.path;
  if (!targetPath) {
    _pathPrompt = { mode: 'save-as', value: tab.name, tabId: tab.id };
    if (dismissInspectorIfOverlay()) {
      renderHeaderActions(tab);
      renderInspector(tab);
    }
    renderPrompt();
    return false;
  }
  const isSaveAs = Boolean(opts.path && opts.path !== tab.path);
  if (!isSaveAs && _live?.isLive(tab)) {
    const ok = await _live.save(tab, { force: Boolean(opts.force) });
    refreshChrome(tab);
    return ok;
  }
  const createOnly = Boolean(opts.createOnly || (isSaveAs && !opts.force));
  tab.saving = true;
  renderHeaderActions(tab);
  try {
    const res = await api.put('/api/fs/editor/save', {
      path: targetPath,
      content: tab.content,
      expected_etag: isSaveAs || opts.force || createOnly ? null : tab.etag,
      force: Boolean(opts.force),
      create_only: createOnly,
      eol: tab.eol,
      encoding: tab.encoding,
    });
    const prevPath = tab.path;
    tab.path = res.path || targetPath;
    tab.name = res.name || targetPath.split('/').pop() || tab.name;
    if (tab.path !== prevPath) {
      const dupIdx = _tabs.findIndex((x) => x.id !== tab.id && x.path === tab.path);
      if (dupIdx !== -1) {
        const dup = _tabs[dupIdx];
        clearValidationTimer(dup.id);
        clearEditorDraft(dup.path);
        _live?.stop(dup);
        _tabs.splice(dupIdx, 1);
      }
    }
    tab.size = typeof res.size === 'number' ? res.size : utf8Bytes(tab.content);
    tab.mtimeMs = typeof res.mtime_ns === 'number' ? Math.floor(res.mtime_ns / 1e6) : tab.mtimeMs;
    tab.etag = res.etag || tab.etag;
    tab.eol = res.eol === 'crlf' ? 'crlf' : 'lf';
    tab.savedEol = tab.eol;
    tab.encoding = normalizeEncoding(res.encoding || tab.encoding);
    tab.savedEncoding = tab.encoding;
    tab.reopenEncoding = tab.encoding;
    if (!tab.langOverride || tab.path !== prevPath) {
      tab.language = res.language || tab.language;
      tab.langOverride = false;
      if (tab.path !== prevPath) tab.langOverride = false;
    }
    tab.savedContent = tab.content;
    tab.dirty = false;
    tab.savedHere = true;
    clearEditorDraft(tab.path);
    tab.conflict = false;
    if (opts.force) tab.diffMode = false;
    tab.pendingSaveAs = '';
    tab.pendingRevert = false;
    tab.error = '';
    tab.writable = true;
    recordRecentFile(tab.path, tab.name);
    showToast(t('ed.saved_toast', 'Saved {name}', { name: tab.name }), 'success');
    if (tab.path !== prevPath) _live?.stop(tab);
    maybeJoin(tab);
    return true;
  } catch (err) {
    const status = err instanceof ApiError ? err.status : err?.status;
    const code = err instanceof ApiError ? err.error : err?.error;
    if (status === 409 && code === 'editor_conflict' && !isSaveAs) {
      tab.conflict = true;
      tab.error = '';
      dismissInspectorIfOverlay();
    } else if (status === 409 && code === 'name_taken' && isSaveAs && !opts.silentNameTaken) {
      tab.pendingSaveAs = targetPath;
      tab.error = '';
      dismissInspectorIfOverlay();
    } else if (!(opts.silentNameTaken && status === 409 && code === 'name_taken')) {
      tab.error = (err && err.message) || t('ed.save_failed', 'Could not save this file.');
      dismissInspectorIfOverlay();
    }
    return false;
  } finally {
    tab.saving = false;
    renderAll();
    if (!tab.error && !tab.conflict) scheduleValidation(tab);
  }
}

async function saveAsCopy(tab) {
  if (!tab || !tab.path || tab.saving) return false;
  for (let attempt = 1; attempt <= MAX_COPY_ATTEMPTS; attempt += 1) {
    const candidate = copyPathFor(tab.path, attempt);
    const ok = await saveTab(tab, {
      path: candidate,
      createOnly: true,
      silentNameTaken: attempt < MAX_COPY_ATTEMPTS,
    });
    if (ok) return true;
    if (tab.error) return false;
  }
  return false;
}

async function reloadTab(tab, explicitEncoding = '') {
  if (!tab || !tab.path) return;
  if (_live?.isLive(tab)) {
    if (!explicitEncoding && _live.reload(tab)) return;
    _live.stop(tab);
  }
  tab.loading = true;
  tab.conflict = false;
  tab.diffMode = false;
  tab.pendingSaveAs = '';
  tab.pendingRevert = false;
  tab.error = '';
  renderAll();
  try {
    const encParam = explicitEncoding ? `&encoding=${encodeURIComponent(explicitEncoding)}` : '';
    const res = await api.get(`/api/fs/editor/read?path=${encodeURIComponent(tab.path)}${encParam}`);
    tab.content = res.content ?? '';
    tab.savedContent = tab.content;
    tab.size = typeof res.size === 'number' ? res.size : utf8Bytes(tab.content);
    tab.mtimeMs = typeof res.mtime_ns === 'number' ? Math.floor(res.mtime_ns / 1e6) : tab.mtimeMs;
    tab.encoding = normalizeEncoding(res.encoding || explicitEncoding || 'utf-8');
    tab.savedEncoding = tab.encoding;
    tab.reopenEncoding = tab.encoding;
    tab.etag = res.etag || null;
    tab.eol = res.eol === 'crlf' ? 'crlf' : 'lf';
    tab.savedEol = tab.eol;
    tab.language = res.language || tab.language;
    tab.writable = Boolean(res.writable);
    tab.dirty = false;
    tab.savedHere = false;
    clearEditorDraft(tab.path);
  } catch (err) {
    tab.error = (err && err.message) || t('ed.load_failed', 'Could not open this file.');
  } finally {
    tab.loading = false;
    renderAll();
    if (!tab.error) {
      maybeJoin(tab);
      scheduleValidation(tab);
    }
  }
}

async function openVersionsDiff(tab) {
  if (!tab || (!tab.path && !tab.dirty)) return;
  tab.diffMode = !tab.diffMode;
  if (!tab.diffMode) {
    renderAll();
    return;
  }
  const synthetic = tab.dirty ? [{ id: VERSION_SAVED, label: t('ed.diff_saved', 'Last saved version') }] : [];
  tab.versions = [...synthetic];
  tab.selectedVersion = synthetic.length ? VERSION_SAVED : '';
  tab.diffOldText = synthetic.length ? tab.savedContent : null;
  renderAll();
  if (!tab.path) return;
  try {
    const data = await api.get(`/api/fs/versions?path=${encodeURIComponent(tab.path)}`);
    if (!tab.diffMode || !_tabs.includes(tab)) return;
    const snapshots = Array.isArray(data?.versions) ? data.versions : [];
    tab.versions = [...synthetic, ...snapshots];
    if (tab.versions.length) {
      if (!tab.selectedVersion) {
        tab.selectedVersion = tab.versions[0].id;
        await loadVersionText(tab, tab.selectedVersion);
      } else if (activeTab()?.id === tab.id) {
        renderAll();
      }
    } else if (activeTab()?.id === tab.id) {
      renderAll();
    }
  } catch (err) {
    if (!tab.diffMode || !_tabs.includes(tab)) return;
    tab.versions = [...synthetic];
    if (!synthetic.length) {
      tab.error = (err && err.message) || t('ed.versions_failed', 'Could not load earlier versions.');
    }
    if (activeTab()?.id === tab.id) renderAll();
  }
}

async function compareWithDisk(tab) {
  if (!tab || !tab.path) return;
  const synthetic = [{ id: VERSION_DISK, label: t('ed.diff_disk', 'Current file on disk') }];
  if (tab.dirty) {
    synthetic.push({ id: VERSION_SAVED, label: t('ed.diff_saved', 'Last saved version') });
  }
  tab.diffMode = true;
  tab.versions = synthetic;
  tab.selectedVersion = VERSION_DISK;
  tab.diffOldText = null;
  renderAll();
  await loadVersionText(tab, VERSION_DISK);
}

async function loadVersionText(tab, versionId) {
  if (!tab || !versionId) return;
  tab.selectedVersion = versionId;
  if (versionId === VERSION_SAVED) {
    tab.diffOldText = tab.savedContent;
    renderAll();
    return;
  }
  if (!tab.path) return;
  tab.diffOldText = null;
  renderAll();
  try {
    if (versionId === VERSION_DISK) {
      const res = await api.get(`/api/fs/editor/read?path=${encodeURIComponent(tab.path)}`);
      if (!tab.diffMode || !_tabs.includes(tab) || tab.selectedVersion !== versionId) return;
      tab.diffOldText = String(res?.content ?? '').replace(/\r\n/g, '\n');
      if (activeTab()?.id === tab.id) renderAll();
      return;
    }
    const url = signedUrl(
      `/api/fs/versions/download?path=${encodeURIComponent(tab.path)}&version=${encodeURIComponent(versionId)}`,
      SHORT_URL_SECS
    );
    const resp = await fetch(url, { credentials: 'same-origin' });
    if (!resp.ok) throw new Error(t('ed.versions_failed', 'Could not load earlier versions.'));
    const cl = Number(resp.headers?.get?.('content-length') || 0);
    if (cl > MAX_VERSION_DIFF_BYTES)
      throw new Error(t('ed.version_binary', 'This earlier version is too large or binary to compare as text.'));
    const txt = await resp.text();
    if (txt.length > MAX_VERSION_DIFF_BYTES || txt.includes('\x00')) {
      throw new Error(t('ed.version_binary', 'This earlier version is too large or binary to compare as text.'));
    }
    if (!tab.diffMode || !_tabs.includes(tab) || tab.selectedVersion !== versionId) return;
    tab.diffOldText = txt.replace(/\r\n/g, '\n');
  } catch (err) {
    if (!tab.diffMode || !_tabs.includes(tab) || tab.selectedVersion !== versionId) return;
    tab.diffOldText = '';
    tab.error = (err && err.message) || t('ed.versions_failed', 'Could not load earlier versions.');
  }
  if (activeTab()?.id === tab.id) renderAll();
}

function closeTab(tabId, force = false) {
  const idx = _tabs.findIndex((x) => x.id === tabId);
  if (idx === -1) return;
  const tab = _tabs[idx];
  dismissInspectorIfOverlay();
  if (!force && tab.dirty) {
    _activeId = tabId;
    _pendingClose = { kind: 'tab', tabId };
    renderAll();
    return;
  }
  clearEditorDraft(tab.path);
  clearValidationTimer(tabId);
  _live?.stop(tab);
  _tabs.splice(idx, 1);
  if (_activeId === tabId) {
    const next = _tabs[Math.min(idx, _tabs.length - 1)];
    _activeId = next ? next.id : '';
  }
  _pendingClose = null;
  renderAll();
}

function openGotoPrompt(tab, win = document.getElementById(WIN_ID)) {
  if (!tab || tab.loading) return;
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
  const { line, col } = cursorPosition(ta);
  _pathPrompt = { mode: 'goto', value: `${line}:${col}`, tabId: tab.id };
  if (dismissInspectorIfOverlay(win)) {
    renderHeaderActions(tab);
    renderInspector(tab);
  }
  renderPrompt();
}

async function activateEditorTab(tabId, win, { dismissOverlay = false, focusTab = false } = {}) {
  if (_activeId && _activeId !== tabId) {
    flushEditorDrafts();
    saveActiveTabViewport();
  }
  _activeId = tabId;
  _pendingClose = null;
  if (dismissOverlay) dismissInspectorIfOverlay(win);
  const next = activeTab();
  if (next?.lazy && next.path) {
    await fetchTabContent(next, {
      noWake: false,
      cursor: next._pendingCursor ?? null,
      scrollTop: next._pendingScroll ?? null,
    });
  } else {
    renderAll();
    restoreTabViewport(next);
  }
  if (focusTab) {
    /** @type {HTMLElement | null} */ (win?.querySelector?.(`[data-ed-tab="${_activeId}"]`))?.focus();
  }
}

function wireEvents(win) {
  win.addEventListener('click', async (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (!target) return;
    const winBtn = target.closest('[data-edw]');
    if (winBtn) {
      const act = winBtn.getAttribute('data-edw');
      if (act === 'min') hideWindow(win, 'min');
      else if (act === 'max') {
        if (win.dataset.snapped === 'maximize') restoreWindowSnap?.(win, DOCK_ID);
        else applyWindowSnap?.(win, 'maximize', DOCK_ID);
      } else if (act === 'close') closeEditorApp();
      return;
    }
    const recentBtn = target.closest('[data-ed-open-recent]');
    if (recentBtn) {
      const p = recentBtn.getAttribute('data-ed-open-recent') || '';
      if (p) {
        dismissInspectorIfOverlay(win);
        await loadFileIntoEditor(p);
      }
      return;
    }
    const closeBtn = target.closest('[data-ed-close]');
    if (closeBtn) {
      e.stopPropagation();
      closeTab(closeBtn.getAttribute('data-ed-close') || '');
      return;
    }
    const tabEl = target.closest('[data-ed-tab]');
    if (tabEl) {
      await activateEditorTab(tabEl.getAttribute('data-ed-tab') || '', win, { dismissOverlay: true });
      return;
    }
    const qoPick = target.closest('[data-ed-qo-path]');
    if (qoPick) {
      const p = qoPick.getAttribute('data-ed-qo-path') || '';
      _quickOpen = false;
      renderQuickOpen();
      if (p) await loadFileIntoEditor(p);
      return;
    }
    const treeDir = target.closest('[data-ed-tree-dir]');
    if (treeDir) {
      const dir = treeDir.getAttribute('data-ed-tree-dir') || '';
      if (dir) {
        if (_treeExpanded.has(dir)) {
          _treeExpanded.delete(dir);
          renderSidebar(activeTab());
        } else {
          _treeExpanded.add(dir);
          renderSidebar(activeTab());
          if (!_treeEntries.has(dir)) void loadTreeDir(dir);
        }
      }
      return;
    }
    const treeFile = target.closest('[data-ed-tree-file]');
    if (treeFile) {
      const fpath = treeFile.getAttribute('data-ed-tree-file') || '';
      if (fpath) await loadFileIntoEditor(fpath);
      return;
    }
    const fsMatch = target.closest('[data-ed-fsearch-path]');
    if (fsMatch) {
      const fpath = fsMatch.getAttribute('data-ed-fsearch-path') || '';
      const line = Number(fsMatch.getAttribute('data-ed-fsearch-line') || 1);
      const col = Number(fsMatch.getAttribute('data-ed-fsearch-col') || 1);
      if (fpath) {
        await loadFileIntoEditor(fpath);
        const cur = activeTab();
        if (cur && cur.path === fpath) jumpToLineCol(cur, line, col);
      }
      return;
    }
    const actEl = target.closest('[data-ed-act]');
    if (!actEl) return;
    const act = actEl.getAttribute('data-ed-act');
    const tab = activeTab();
    if (act === 'new-tab') {
      saveActiveTabViewport();
      const nt = makeUntitledTab();
      _tabs.push(nt);
      _activeId = nt.id;
      dismissInspectorIfOverlay(win);
      renderAll();
    } else if (act === 'open-path') {
      const folder = tab?.path ? tab.path.slice(0, tab.path.lastIndexOf('/') + 1) : '/';
      _pathPrompt = { mode: 'open', value: folder, tabId: tab?.id || '' };
      if (dismissInspectorIfOverlay(win)) {
        renderHeaderActions(tab);
        renderInspector(tab);
      }
      renderPrompt();
    } else if (act === 'goto-line' && tab) {
      openGotoPrompt(tab, win);
    } else if (act === 'jump-validation-error' && tab?.validation?.state === 'invalid') {
      if (dismissInspectorIfOverlay(win)) {
        renderHeaderActions(tab);
        renderInspector(tab);
      }
      jumpToLineCol(tab, tab.validation.line ?? 1, tab.validation.col ?? 1);
    } else if (act === 'ask-kib-fix' && tab?.validation?.state === 'invalid') {
      askKibToFixValidation(tab);
    } else if (act === 'toggle-sidebar') {
      _sidebarOpen = !_sidebarOpen;
      _prefs = { ..._prefs, sidebarOpen: _sidebarOpen };
      persistPrefs();
      renderHeaderActions(tab);
      renderSidebar(tab);
      if (_sidebarOpen && _sidebarMode === 'tree') {
        const dir = activeFolderPath(tab);
        if (dir && !_treeEntries.has(dir)) void loadTreeDir(dir);
      }
    } else if (act === 'sidebar-tree') {
      _sidebarMode = 'tree';
      renderSidebar(tab);
      const dir = activeFolderPath(tab);
      if (dir && !_treeEntries.has(dir)) void loadTreeDir(dir);
    } else if (act === 'sidebar-search') {
      openFolderSearch(tab);
    } else if (act === 'tree-refresh') {
      const dir = activeFolderPath(tab);
      if (dir) {
        _treeEntries.delete(dir);
        void loadTreeDir(dir, { force: true });
      }
    } else if (act === 'fsearch-case') {
      _folderSearchCase = !_folderSearchCase;
      renderSidebar(tab);
      if (_folderSearchQuery.trim()) void runFolderSearch();
    } else if (act === 'close-quick-open' && target === actEl) {
      _quickOpen = false;
      renderQuickOpen();
      document.getElementById('ed-textarea')?.focus();
    } else if (act === 'format-doc' && tab) {
      await formatActiveTab(tab);
    } else if (act === 'save' && tab) {
      if (dismissInspectorIfOverlay(win)) renderInspector(tab);
      await saveTab(tab);
    } else if (act === 'save-as' && tab) {
      _pathPrompt = { mode: 'save-as', value: tab.path || tab.name, tabId: tab.id };
      if (dismissInspectorIfOverlay(win)) {
        renderHeaderActions(tab);
        renderInspector(tab);
      }
      renderPrompt();
    } else if (act === 'cancel-prompt') {
      _pathPrompt = null;
      renderPrompt();
      document.getElementById('ed-textarea')?.focus();
    } else if (act === 'confirm-save-as-overwrite' && tab?.pendingSaveAs) {
      const dest = tab.pendingSaveAs;
      tab.pendingSaveAs = '';
      await saveTab(tab, { path: dest, force: true });
    } else if (act === 'cancel-save-as-overwrite' && tab) {
      tab.pendingSaveAs = '';
      renderBanners(tab);
    } else if (act === 'request-revert' && tab && tab.path && tab.dirty) {
      tab.pendingRevert = true;
      if (dismissInspectorIfOverlay(win)) {
        renderHeaderActions(tab);
        renderInspector(tab);
      }
      renderBanners(tab);
    } else if (act === 'confirm-revert' && tab && tab.path) {
      const wasDiff = tab.diffMode;
      tab.content = tab.savedContent;
      tab.eol = tab.savedEol;
      tab.encoding = tab.savedEncoding;
      tab.reopenEncoding = tab.savedEncoding;
      tab.size = utf8Bytes(tab.content);
      tab.dirty = false;
      clearEditorDraft(tab.path);
      tab.diffMode = false;
      tab.pendingRevert = false;
      if (_live?.statusOf?.(tab) === 'held') {
        maybeJoin(tab);
      }
      if (wasDiff) {
        _live?.local(tab);
        renderAll();
      } else {
        applyInPlaceContentEdit(tab);
        renderBanners(tab);
        renderInspector(tab);
      }
      scheduleValidation(tab);
      showToast(t('ed.reverted_toast', 'Reverted to saved version'), 'success');
    } else if (act === 'cancel-revert' && tab) {
      tab.pendingRevert = false;
      renderBanners(tab);
    } else if (act === 'compare-disk' && tab) {
      dismissInspectorIfOverlay(win);
      await compareWithDisk(tab);
    } else if (act === 'wake-reopen' && tab && tab.path) {
      tab.asleep = false;
      await fetchTabContent(tab, {
        noWake: false,
        cursor: tab._pendingCursor ?? null,
        scrollTop: tab._pendingScroll ?? null,
      });
    } else if (act === 'reopen-encoding' && tab && tab.path) {
      dismissInspectorIfOverlay(win);
      await reloadTab(tab, tab.reopenEncoding || tab.encoding);
    } else if (act === 'toggle-find') {
      _findOpen = !_findOpen;
      if (_findOpen && dismissInspectorIfOverlay(win)) renderInspector(tab);
      renderFindbar(tab);
      renderHeaderActions(tab);
      if (_findOpen) document.getElementById('ed-find-input')?.focus();
      else document.getElementById('ed-textarea')?.focus();
    } else if (act === 'close-find') {
      _findOpen = false;
      renderFindbar(tab);
      renderHeaderActions(tab);
      document.getElementById('ed-textarea')?.focus();
    } else if (act === 'find-case') {
      _findCase = !_findCase;
      _findIndex = 0;
      renderFindbar(tab);
    } else if (act === 'find-word') {
      _findWholeWord = !_findWholeWord;
      _findIndex = 0;
      renderFindbar(tab);
    } else if (act === 'find-regex') {
      _findRegex = !_findRegex;
      _findIndex = 0;
      renderFindbar(tab);
    } else if (act === 'find-prev') {
      jumpToMatch(tab, -1);
    } else if (act === 'find-next') {
      jumpToMatch(tab, 1);
    } else if (act === 'replace-one') {
      replaceCurrent(tab);
    } else if (act === 'replace-all') {
      replaceAllMatches(tab);
    } else if (act === 'toggle-wrap') {
      _wordWrap = !_wordWrap;
      _prefs = { ..._prefs, wordWrap: _wordWrap };
      persistPrefs();
      applyWorkspacePrefs();
      renderHeaderActions(tab);
    } else if (act === 'cycle-indent') {
      const next = _prefs.indent === 'spaces-2' ? 'spaces-4' : _prefs.indent === 'spaces-4' ? 'tabs' : 'spaces-2';
      _prefs = { ..._prefs, indent: next };
      persistPrefs();
      applyWorkspacePrefs();
      updateStatusbar(tab);
      renderInspector(tab);
    } else if (act === 'toggle-inspector') {
      _inspectorOpen = !_inspectorOpen;
      renderHeaderActions(tab);
      renderInspector(tab);
    } else if (act === 'close-inspector') {
      _inspectorOpen = false;
      renderHeaderActions(tab);
      renderInspector(tab);
    } else if (act === 'cycle-preview' && tab) {
      const next = /** @type {'edit'|'split'|'preview'} */ (actEl.getAttribute('data-next-mode') || 'split');
      tab.previewMode = next;
      dismissInspectorIfOverlay(win);
      renderAll();
    } else if (act === 'toggle-diff' && tab) {
      dismissInspectorIfOverlay(win);
      await openVersionsDiff(tab);
    } else if (act === 'reload' && tab) {
      dismissInspectorIfOverlay(win);
      await reloadTab(tab);
    } else if (act === 'force-save' && tab) {
      await saveTab(tab, { force: true });
    } else if (act === 'save-copy' && tab) {
      await saveAsCopy(tab);
    } else if (act === 'dismiss-error' && tab) {
      tab.error = '';
      renderBanners(tab);
    } else if (act === 'confirm-discard' && _pendingClose) {
      if (_pendingClose.kind === 'window') closeEditorApp(true);
      else if (_pendingClose.tabId) closeTab(_pendingClose.tabId, true);
    } else if (act === 'cancel-discard') {
      _pendingClose = null;
      renderBanners(tab);
    } else if (act === 'toggle-eol' && tab && tab.writable) {
      tab.eol = tab.eol === 'lf' ? 'crlf' : 'lf';
      tab.dirty = isTabDirty(tab);
      renderTabs();
      renderHeaderActions(tab);
      updateStatusbar(tab);
      renderInspector(tab);
    } else if (act === 'toggle-together') {
      toggleTogether(tab);
    } else if (act === 'show-people' && tab) {
      _inspectorOpen = true;
      renderHeaderActions(tab);
      renderInspector(tab);
      document.getElementById('ed-live-card')?.scrollIntoView?.({ block: 'nearest' });
    } else if (act === 'reveal-path' && tab?.path) {
      const dir = tab.path.slice(0, tab.path.lastIndexOf('/')) || '/';
      KibotoEventBus.emit('app:open', { id: 'fm', arg: dir });
    } else if (act === 'open-folder-terminal' && tab?.path && canOpenTerminal()) {
      const dir = tab.path.slice(0, tab.path.lastIndexOf('/')) || '/';
      KibotoEventBus.emit('app:open', { id: 'terminal', arg: { host: true, cwd: dir } });
    }
  });

  win.addEventListener('submit', async (e) => {
    const fsForm = /** @type {HTMLFormElement | null} */ (
      /** @type {HTMLElement} */ (e.target)?.closest?.('#ed-fsearch-form')
    );
    if (fsForm) {
      e.preventDefault();
      const inp = /** @type {HTMLInputElement | null} */ (fsForm.querySelector('#ed-folder-search-input'));
      if (inp) _folderSearchQuery = inp.value;
      await runFolderSearch();
      return;
    }
    const form = /** @type {HTMLFormElement | null} */ (
      /** @type {HTMLElement} */ (e.target)?.closest?.('#ed-path-form')
    );
    if (!form || !_pathPrompt) return;
    e.preventDefault();
    const input = /** @type {HTMLInputElement | null} */ (form.querySelector('#ed-path-input'));
    const val = (input?.value || '').trim();
    const prompt = _pathPrompt;
    _pathPrompt = null;
    renderPrompt();
    if (!val) return;
    if (prompt.mode === 'goto') {
      const parsed = parseLineColInput(val);
      const tab = _tabs.find((x) => x.id === prompt.tabId) || activeTab();
      if (parsed && tab) jumpToLineCol(tab, parsed.line, parsed.col);
    } else if (prompt.mode === 'open') {
      await loadFileIntoEditor(val);
    } else {
      const tab = _tabs.find((x) => x.id === prompt.tabId) || activeTab();
      if (tab) await saveTab(tab, { path: val, force: false });
    }
  });

  win.addEventListener('input', (e) => {
    const el = /** @type {HTMLInputElement | null} */ (e.target);
    if (!el) return;
    if (el.id === 'ed-find-input') {
      _findQuery = el.value;
      _findIndex = 0;
      if (_findTimer !== null) {
        clearTimeout(_findTimer);
        _findTimer = null;
      }
      if (!_findQuery) {
        refreshFindCount(activeTab());
      } else {
        _findTimer = setTimeout(() => {
          _findTimer = null;
          refreshFindCount(activeTab());
        }, FIND_DEBOUNCE_MS);
      }
    } else if (el.id === 'ed-replace-input') {
      _replaceText = el.value;
    } else if (el.id === 'ed-folder-search-input') {
      _folderSearchQuery = el.value;
    }
  });

  win.addEventListener('change', (e) => {
    const el = /** @type {HTMLSelectElement | null} */ (e.target);
    if (!el) return;
    const tab = activeTab();
    if (el.id === 'ed-version-select' && tab) {
      loadVersionText(tab, el.value);
    } else if (el.id === 'ed-eol-select' && tab && tab.writable) {
      const nextEol = el.value === 'crlf' ? 'crlf' : 'lf';
      if (tab.eol !== nextEol) {
        tab.eol = nextEol;
        tab.dirty = isTabDirty(tab);
        renderTabs();
        renderHeaderActions(tab);
        updateStatusbar(tab);
        renderInspector(tab);
      }
    } else if (el.id === 'ed-encoding-select' && tab) {
      const nextEnc = normalizeEncoding(el.value);
      tab.reopenEncoding = nextEnc;
      if (tab.writable && tab.encoding !== nextEnc) {
        tab.encoding = nextEnc;
        tab.dirty = isTabDirty(tab);
        renderTabs();
        renderHeaderActions(tab);
        updateStatusbar(tab);
        renderInspector(tab);
      }
    } else if (el.id === 'ed-lang-select' && tab) {
      const nextLang = Object.prototype.hasOwnProperty.call(LANG_LABELS, el.value) ? el.value : 'plaintext';
      if (tab.language !== nextLang) {
        const wasPreview = tab.previewMode !== 'edit';
        tab.language = nextLang;
        tab.langOverride = true;
        if (wasPreview && !isMarkdownFile(tab.name, tab.language)) {
          tab.previewMode = 'edit';
          renderWorkspace(tab);
        } else {
          updateCodeLayers(tab);
        }
        renderHeaderActions(tab);
        renderInspector(tab);
        scheduleValidation(tab);
      }
    } else if (el.id === 'ed-indent-select') {
      const next = el.value === 'spaces-4' || el.value === 'tabs' ? el.value : 'spaces-2';
      _prefs = { ..._prefs, indent: next };
      persistPrefs();
      applyWorkspacePrefs();
      updateStatusbar(tab);
    } else if (el.id === 'ed-size-select') {
      const next = el.value === 'sm' || el.value === 'lg' ? el.value : 'md';
      _prefs = { ..._prefs, fontSize: next };
      persistPrefs();
      applyWorkspacePrefs();
    }
  });

  win.addEventListener('input', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (target?.id === 'ed-qo-input') {
      _quickOpenQuery = /** @type {HTMLInputElement} */ (target).value;
      _quickOpenIdx = 0;
      const listEl = win.querySelector('.ed-qo-list');
      if (listEl) {
        const items = quickOpenItems();
        listEl.innerHTML = items.length
          ? items
              .map(
                (item, idx) => html`<button
                  type="button"
                  role="option"
                  aria-selected="${idx === _quickOpenIdx ? 'true' : 'false'}"
                  class="ed-qo-item${idx === _quickOpenIdx ? ' is-active' : ''}"
                  data-ed-qo-path="${item.path}"
                >
                  <span class="ed-qo-name">${item.name}</span>
                  <span class="ed-qo-meta">${item.source === 'recent' ? t('ed.qo_recent', 'Recent') : t('ed.qo_sibling', 'Same folder')} · ${item.path}</span>
                </button>`
              )
              .join('')
          : html`<div class="ed-qo-empty">${t('ed.quick_open_empty', 'No matching recent or sibling files.')}</div>`;
      }
    }
  });

  win.addEventListener('keydown', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (_quickOpen) {
      const items = quickOpenItems();
      if (e.key === 'Escape') {
        e.preventDefault();
        _quickOpen = false;
        renderQuickOpen();
        document.getElementById('ed-textarea')?.focus();
        return;
      }
      if (e.key === 'ArrowDown' && items.length) {
        e.preventDefault();
        _quickOpenIdx = (_quickOpenIdx + 1) % items.length;
        renderQuickOpen();
        const inp = /** @type {HTMLInputElement | null} */ (document.getElementById('ed-qo-input'));
        inp?.focus();
        inp?.setSelectionRange(inp.value.length, inp.value.length);
        return;
      }
      if (e.key === 'ArrowUp' && items.length) {
        e.preventDefault();
        _quickOpenIdx = (_quickOpenIdx - 1 + items.length) % items.length;
        renderQuickOpen();
        const inp = /** @type {HTMLInputElement | null} */ (document.getElementById('ed-qo-input'));
        inp?.focus();
        inp?.setSelectionRange(inp.value.length, inp.value.length);
        return;
      }
      if (e.key === 'Enter' && items.length) {
        e.preventDefault();
        const chosen = items[_quickOpenIdx] || items[0];
        _quickOpen = false;
        renderQuickOpen();
        if (chosen?.path) void loadFileIntoEditor(chosen.path);
        return;
      }
    }
    if (target?.id === 'ed-find-input' && e.key === 'Enter' && !e.isComposing) {
      e.preventDefault();
      if (_findTimer !== null) {
        clearTimeout(_findTimer);
        _findTimer = null;
        refreshFindCount(activeTab());
      }
      jumpToMatch(activeTab(), e.shiftKey ? -1 : 1, { focusEditor: false });
      return;
    }
    if (target?.id === 'ed-replace-input' && e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      replaceCurrent(activeTab(), { focusEditor: false });
      return;
    }
    if (target?.closest?.('#ed-tabs') && target.matches?.('[data-ed-tab]')) {
      const idx = _tabs.findIndex((x) => x.id === target.getAttribute('data-ed-tab'));
      if (idx !== -1 && _tabs.length > 1) {
        let nextIdx = -1;
        if (e.key === 'ArrowRight') nextIdx = (idx + 1) % _tabs.length;
        else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + _tabs.length) % _tabs.length;
        else if (e.key === 'Home') nextIdx = 0;
        else if (e.key === 'End') nextIdx = _tabs.length - 1;
        if (nextIdx !== -1) {
          e.preventDefault();
          void activateEditorTab(_tabs[nextIdx].id, win, { focusTab: true });
          return;
        }
      }
    }
    const mod = e.metaKey || e.ctrlKey;
    const tab = activeTab();
    if (mod && e.key.toLowerCase() === 's') {
      e.preventDefault();
      if (tab && tab.writable) {
        if (dismissInspectorIfOverlay(win)) renderInspector(tab);
        saveTab(tab);
      }
    } else if (mod && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'p') {
      e.preventDefault();
      void openQuickOpen(tab);
    } else if (mod && e.key.toLowerCase() === 'g') {
      e.preventDefault();
      if (tab) openGotoPrompt(tab, win);
    } else if (mod && e.shiftKey && e.key.toLowerCase() === 'f') {
      e.preventDefault();
      openFolderSearch(tab);
    } else if (mod && !e.shiftKey && (e.key.toLowerCase() === 'f' || e.key.toLowerCase() === 'h')) {
      if (!tab) return;
      e.preventDefault();
      const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
      if (ta && ta.selectionStart !== ta.selectionEnd) {
        const sel = ta.value.slice(ta.selectionStart, ta.selectionEnd);
        if (sel && !sel.includes('\n') && sel.length <= 200) {
          _findQuery = sel;
          _findIndex = 0;
        }
      }
      _findOpen = true;
      if (dismissInspectorIfOverlay(win)) renderInspector(tab);
      renderFindbar(tab);
      renderHeaderActions(tab);
      const wantReplace = e.key.toLowerCase() === 'h' && tab.writable;
      const targetId = wantReplace ? 'ed-replace-input' : 'ed-find-input';
      const focusEl = /** @type {HTMLInputElement | null} */ (document.getElementById(targetId));
      focusEl?.focus();
      focusEl?.select?.();
    } else if (e.key === 'Escape' && _pathPrompt) {
      e.preventDefault();
      _pathPrompt = null;
      renderPrompt();
      document.getElementById('ed-textarea')?.focus();
    } else if (e.key === 'Escape' && _inspectorOpen && isInspectorOverlayMode(win)) {
      e.preventDefault();
      _inspectorOpen = false;
      renderHeaderActions(tab);
      renderInspector(tab);
      /** @type {HTMLElement | null} */ (win.querySelector('[data-ed-act="toggle-inspector"]'))?.focus();
    } else if (e.key === 'Escape' && _findOpen) {
      e.preventDefault();
      _findOpen = false;
      renderFindbar(tab);
      renderHeaderActions(tab);
      document.getElementById('ed-textarea')?.focus();
    }
  });
}

/**
 * Opens the Editor window, optionally loading a file path or starting a blank untitled tab.
 * @param {{ path?: string, newFile?: boolean } | string | null} [opts]
 */
export async function openEditorApp(opts = null) {
  syncUserStorage();
  showWindow();
  const path = typeof opts === 'string' ? opts : opts?.path || '';
  if (path) {
    await loadFileIntoEditor(path);
  } else if (opts && typeof opts === 'object' && opts.newFile) {
    const nt = makeUntitledTab();
    _tabs.push(nt);
    _activeId = nt.id;
    renderAll();
  } else if (peekPendingAppState(DOCK_ID)) {
    renderAll();
    await applyPendingAppState(DOCK_ID);
  } else {
    renderAll();
  }
}

export function _resetEditorForTesting() {
  clearPhoneHeader();
  unbindPagehideFlush();
  clearAllValidationTimers();
  _live?.stopAll();
  _live = null;
  _liveLoading = null;
  _tabs = [];
  _activeId = '';
  _nextSeq = 1;
  _recentUser = activeUsername();
  _recentUserKey = activeUserKey();
  _prefs = { ...DEFAULT_PREFS };
  _wordWrap = false;
  _findOpen = false;
  _findQuery = '';
  _replaceText = '';
  _findCase = false;
  _findWholeWord = false;
  _findRegex = false;
  _findIndex = 0;
  _inspectorOpen = defaultInspectorOpen();
  _recentFiles = [];
  try {
    const ls = window.localStorage;
    if (ls) {
      const toRemove = [];
      for (let i = 0; i < ls.length; i += 1) {
        const k = ls.key(i);
        if (k && (k.startsWith(RECENT_STORAGE_PREFIX) || k.startsWith(PREFS_STORAGE_PREFIX))) toRemove.push(k);
      }
      for (const k of toRemove) ls.removeItem(k);
    }
  } catch {
    // Ignore storage errors in tests.
  }
  _pathPrompt = null;
  _pendingClose = null;
  _stopSideScroll?.();
  _stopSideScroll = null;
  document.getElementById(WIN_ID)?.remove();
}

setStateHooks(DOCK_ID, {
  serializeState: () => {
    const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
    const active = activeTab();
    const tabs = _tabs
      .filter((tb) => Boolean(tb.path))
      .slice(0, MAX_RESTORED_TABS)
      .map((tb) => {
        const isAct = active && tb.id === active.id;
        return {
          path: tb.path,
          name: tb.name,
          previewMode: tb.previewMode || 'edit',
          cursor: isAct && ta ? ta.selectionStart || 0 : tb._pendingCursor || 0,
          sc: isAct && ta ? Math.round(ta.scrollTop || 0) : tb._pendingScroll || 0,
        };
      });
    return {
      v: 1,
      tabs,
      activePath: active?.path || tabs[0]?.path || '',
      inspectorOpen: Boolean(_inspectorOpen),
    };
  },
  restoreState: async (snap, ctx) => {
    if (!snap || typeof snap !== 'object') return;
    _inspectorOpen = Boolean(snap.inspectorOpen);
    const list = Array.isArray(snap.tabs)
      ? snap.tabs.filter((x) => x && typeof x.path === 'string' && x.path.trim()).slice(0, MAX_RESTORED_TABS)
      : [];
    if (!list.length) return;
    showWindow();
    _tabs = [];
    let activeMeta = null;
    for (const meta of list) {
      const cleaned = meta.path.trim();
      const tb = makeUntitledTab(meta.name || cleaned.split('/').pop() || cleaned);
      tb.path = cleaned;
      if (meta.previewMode === 'edit' || meta.previewMode === 'split' || meta.previewMode === 'preview') {
        tb.previewMode = meta.previewMode;
      }
      tb._pendingCursor = Number.isInteger(meta.cursor) ? meta.cursor : 0;
      tb._pendingScroll = Number.isFinite(meta.sc) ? meta.sc : 0;
      tb.lazy = true;
      _tabs.push(tb);
      if (snap.activePath && cleaned === snap.activePath) activeMeta = tb;
    }
    const target = activeMeta || _tabs[0];
    _activeId = target.id;
    renderAll();
    // Load ONLY the active tab (with no_wake=1 when restoring); inactive tabs stay lazy until clicked
    await fetchTabContent(target, {
      noWake: Boolean(ctx?.restoring),
      cursor: target._pendingCursor,
      scrollTop: target._pendingScroll,
    });
  },
});
