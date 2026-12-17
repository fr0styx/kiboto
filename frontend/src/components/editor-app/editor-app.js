/**
 * Built-in multi-tab Text & Config Editor app.
 * Loaded lazily on first open (0 B first-load budget).
 */
import { ApiError, api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatBytes, formatDateTime } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { currentUser } from '../../route-access.js';
import { watchSideScroll } from '../../side-scroll.js';
import { signedUrl, SHORT_URL_SECS } from '../../signed-url.js';
import { showToast } from '../../toast.js';
import { uiButton } from '../../ui/primitives.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import { renderMarkdown } from '../viewer-kit.js';
import {
  computeLineDiff,
  copyPathFor,
  findAllMatches,
  highlightCode,
  isMarkdownFile,
  languageLabel,
} from './editor-formats.js';
import '../../styles/editor-lazy.css';

await loadTexts('editor');

export const WIN_ID = 'editor-window';
export const DOCK_ID = 'editor';
export const ICON = '#i-editor';
const MAX_VERSION_DIFF_BYTES = 2 * 1024 * 1024;
const MAX_COPY_ATTEMPTS = 20;
const RECENT_STORAGE_PREFIX = 'kiboto_editor_recent_v1:';
const MAX_RECENT_FILES = 6;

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
 *   id: string,
 *   path: string,
 *   name: string,
 *   content: string,
 *   savedContent: string,
 *   size: number,
 *   mtimeMs: number | null,
 *   encoding: string,
 *   etag: string | null,
 *   eol: 'lf' | 'crlf',
 *   savedEol: 'lf' | 'crlf',
 *   language: string,
 *   writable: boolean,
 *   dirty: boolean,
 *   loading: boolean,
 *   saving: boolean,
 *   error: string,
 *   conflict: boolean,
 *   pendingSaveAs: string,
 *   previewMode: 'edit' | 'split' | 'preview',
 *   diffMode: boolean,
 *   versions: Array<{ id: string, label?: string, created?: string, mtime?: number, size?: number }>,
 *   selectedVersion: string,
 *   diffOldText: string | null,
 * }} EditorTab
 */

/** @typedef {{ path: string, name: string, ts: number }} RecentEntry */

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

function activeUsername(user = currentUser?.()) {
  const name = typeof user?.username === 'string' ? user.username.trim() : '';
  return name || '';
}

function recentStorageKey(username = activeUsername()) {
  return username ? `${RECENT_STORAGE_PREFIX}${encodeURIComponent(username)}` : '';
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
  return tab.content !== tab.savedContent || tab.eol !== tab.savedEol;
}

/** @type {EditorTab[]} */
let _tabs = [];
let _activeId = '';
let _nextSeq = 1;
let _wordWrap = false;
let _findOpen = false;
let _findQuery = '';
let _replaceText = '';
let _findCase = false;
let _findIndex = 0;
let _inspectorOpen = defaultInspectorOpen();
let _recentUser = activeUsername();
/** @type {RecentEntry[]} */
let _recentFiles = _recentUser ? loadRecentFilesFor(_recentUser) : [];
/** @type {null | { mode: 'save-as' | 'open', value: string, tabId: string }} */
let _pathPrompt = null;
/** @type {null | { kind: 'tab' | 'window', tabId?: string }} */
let _pendingClose = null;
/** @type {null | (() => void)} */
let _stopSideScroll = null;

function syncRecentUser(user = currentUser?.()) {
  const nextUser = activeUsername(user);
  if (nextUser !== _recentUser) {
    _recentUser = nextUser;
    _recentFiles = nextUser ? loadRecentFilesFor(nextUser) : [];
    return true;
  }
  return false;
}

function recordRecentFile(filePath, name) {
  syncRecentUser();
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

KibotoEventBus.on?.('session:user', (user) => {
  const changed = syncRecentUser(user);
  if (!changed) return;
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  const tab = activeTab();
  if (tab) renderInspector(tab);
  else renderWorkspace(null);
});

function dismissInspectorIfOverlay(win = document.getElementById(WIN_ID)) {
  if (_inspectorOpen && isInspectorOverlayMode(win)) {
    _inspectorOpen = false;
    return true;
  }
  return false;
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
    encoding: 'UTF-8',
    etag: null,
    eol: /** @type {'lf' | 'crlf'} */ ('lf'),
    savedEol: /** @type {'lf' | 'crlf'} */ ('lf'),
    language: 'plaintext',
    writable: true,
    dirty: false,
    loading: false,
    saving: false,
    error: '',
    conflict: false,
    pendingSaveAs: '',
    previewMode: /** @type {'edit' | 'split' | 'preview'} */ ('edit'),
    diffMode: false,
    versions: [],
    selectedVersion: '',
    diffOldText: null,
  };
}

function hideWindow(win, how) {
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
    _pendingClose = { kind: 'window' };
    dismissInspectorIfOverlay(win);
    renderAll();
    return;
  }
  _pendingClose = null;
  _pathPrompt = null;
  _tabs = [];
  _activeId = '';
  _stopSideScroll?.();
  _stopSideScroll = null;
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
          <div class="ed-main" id="ed-main">
            <div id="ed-prompt-slot"></div>
            <div id="ed-banner-slot"></div>
            <div class="ed-surface" id="ed-surface">
              <div id="ed-find-slot"></div>
              <div class="ed-workspace" id="ed-workspace"></div>
            </div>
            <div class="ed-statusbar" id="ed-statusbar"></div>
          </div>
          <aside class="ed-inspector" id="ed-inspector" aria-label="${t('ed.file_details', 'File details')}"></aside>
        </div>
      </div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  _inspectorOpen = defaultInspectorOpen(win);
  const hdr = /** @type {HTMLElement | null} */ (win.querySelector('.os-window-header'));
  if (hdr) makeDraggable?.(win, hdr);
  const tabsEl = win.querySelector('#ed-tabs');
  _stopSideScroll?.();
  _stopSideScroll = tabsEl ? watchSideScroll(tabsEl) : null;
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
    if (!d.windows?.[DOCK_ID]) d.register?.(DOCK_ID, win, ICON, appTitle(), false);
    d.restore?.(DOCK_ID);
  }
  restoreWindowSnap?.(win, DOCK_ID);
  bringToFront?.(win);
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

function updateCodeLayers(tab) {
  const win = document.getElementById(WIN_ID);
  if (!win || !tab) return;
  const ta = /** @type {HTMLTextAreaElement | null} */ (win.querySelector('#ed-textarea'));
  const hl = win.querySelector('#ed-highlight');
  const gutter = win.querySelector('#ed-gutter');
  if (hl) hl.innerHTML = highlightCode(tab.content, tab.language);
  if (gutter) gutter.textContent = lineNumbersFor(tab.content);
  const preview = win.querySelector('#ed-preview-pane');
  if (preview && tab.previewMode !== 'edit') {
    preview.innerHTML = html`<article class="quicklook-markdown">${raw(renderMarkdown(tab.content || ''))}</article>`;
  }
  updateStatusbar(tab, ta);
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
}

function updateStatusbar(tab, ta = null) {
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
  const statusIcon = !tab.writable ? IC_LOCK : IC_CHECK;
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
        ? t('ed.unsaved', 'Unsaved')
        : tab.path
          ? t('ed.loaded_disk', 'Loaded from disk')
          : t('ed.not_saved_yet', 'Not saved to a folder yet');
  const pathText = tab.path || t('ed.not_saved_yet', 'Not saved to a folder yet');
  bar.innerHTML = html`
    <span class="${statusClass}">${raw(statusIcon)}<span>${stateLabel}</span></span>
    <span class="ed-status-sep" aria-hidden="true">·</span>
    <span class="ed-status-meta">${tab.encoding || 'UTF-8'}</span>
    <span class="ed-status-sep" aria-hidden="true">·</span>
    <button type="button" class="ed-status-btn" data-ed-act="toggle-eol" title="${t('ed.line_endings', 'Line endings')}" ${tab.writable ? raw('') : raw('disabled')}>${tab.eol.toUpperCase()}</button>
    <span class="ed-status-sep" aria-hidden="true">·</span>
    <span class="ed-status-meta">${t('ed.ln_col', 'Ln {line}, Col {col}', { line, col })}</span>
    <span class="ed-status-sep" aria-hidden="true">·</span>
    <span class="ed-status-meta">${t('ed.lines_count', '{count, plural, one {# line} other {# lines}}', { count: lines })}</span>
    <span class="ed-status-sep" aria-hidden="true">·</span>
    <span class="ed-status-meta">${sizeText}</span>
    <span class="ed-status-sep" aria-hidden="true">·</span>
    <span class="ed-status-meta">${languageLabel(tab.language)}</span>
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
    ${renderStatePill(tab)}
    ${raw(uiButton({ label: t('ed.open', 'Open…'), extra: { 'data-ed-act': 'open-path', title: t('ed.open_file', 'Open file…') } }))}
    ${raw(uiButton({ label: t('ed.find', 'Find'), extra: { 'data-ed-act': 'toggle-find', 'aria-pressed': _findOpen ? 'true' : 'false' } }))}
    ${raw(uiButton({ label: t('ed.wrap', 'Wrap'), extra: { 'data-ed-act': 'toggle-wrap', 'aria-pressed': _wordWrap ? 'true' : 'false' } }))}
    ${
      md
        ? raw(
            uiButton({
              label: previewLabel,
              extra: {
                'data-ed-act': 'cycle-preview',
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
          'aria-pressed': _inspectorOpen ? 'true' : 'false',
          'aria-expanded': _inspectorOpen ? 'true' : 'false',
        },
      })
    )}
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
}

function renderPrompt() {
  const slot = document.getElementById('ed-prompt-slot');
  if (!slot) return;
  if (!_pathPrompt) {
    slot.innerHTML = '';
    return;
  }
  const isSave = _pathPrompt.mode === 'save-as';
  const label = isSave ? t('ed.save_as_path', 'Save file to path:') : t('ed.open_path_label', 'Open file path:');
  const btn = isSave ? t('ed.save', 'Save') : t('ed.open_btn', 'Open');
  slot.innerHTML = html`<form class="ed-save-dialog" id="ed-path-form">
    <div class="ed-save-row">
      <label class="ed-save-label" for="ed-path-input">${label}</label>
      <input id="ed-path-input" class="ed-save-input" type="text" value="${_pathPrompt.value}" placeholder="/path/to/file.md" data-sample required />
      ${raw(uiButton({ label: btn, variant: 'primary', type: 'submit' }))}
      ${raw(uiButton({ label: t('ed.cancel', 'Cancel'), extra: { 'data-ed-act': 'cancel-prompt' } }))}
    </div>
  </form>`;
  const input = /** @type {HTMLInputElement | null} */ (slot.querySelector('#ed-path-input'));
  if (input) {
    input.focus();
    input.select();
  }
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
        ${raw(uiButton({ label: t('ed.reload_disk', 'Reload from disk'), extra: { 'data-ed-act': 'reload' } }))}
        ${raw(uiButton({ label: t('ed.save_copy', 'Save as copy'), extra: { 'data-ed-act': 'save-copy' } }))}
        ${raw(uiButton({ label: t('ed.overwrite', 'Overwrite'), variant: 'danger', extra: { 'data-ed-act': 'force-save' } }))}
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
  slot.innerHTML = parts.join('');
}

function renderFindbar(tab) {
  const slot = document.getElementById('ed-find-slot');
  if (!slot) return;
  if (!_findOpen || !tab) {
    slot.innerHTML = '';
    return;
  }
  const matches = findAllMatches(tab.content, _findQuery, _findCase);
  const countText = _findQuery
    ? matches.length
      ? t('ed.find_of', '{cur} of {total}', { cur: Math.min(_findIndex + 1, matches.length), total: matches.length })
      : t('ed.find_none', 'No matches')
    : '';
  slot.innerHTML = html`<div class="ed-findbar" role="search">
    <input id="ed-find-input" class="ed-find-input" type="search" value="${_findQuery}" placeholder="${t('ed.find_ph', 'Find…')}" aria-label="${t('ed.find_ph', 'Find…')}" />
    <input id="ed-replace-input" class="ed-find-input" type="text" value="${_replaceText}" placeholder="${t('ed.replace_ph', 'Replace with…')}" aria-label="${t('ed.replace_ph', 'Replace with…')}" ${tab.writable ? raw('') : raw('disabled')} />
    ${raw(uiButton({ label: t('ed.case_btn', 'Aa'), small: true, extra: { 'data-ed-act': 'find-case', 'aria-pressed': _findCase ? 'true' : 'false', title: t('ed.match_case', 'Match case') } }))}
    <span class="ed-find-count" id="ed-find-count">${countText}</span>
    ${raw(uiButton({ label: t('ed.prev', 'Prev'), small: true, extra: { 'data-ed-act': 'find-prev' } }))}
    ${raw(uiButton({ label: t('ed.next', 'Next'), small: true, extra: { 'data-ed-act': 'find-next' } }))}
    ${raw(uiButton({ label: t('ed.replace', 'Replace'), small: true, extra: { 'data-ed-act': 'replace-one', title: tab.writable ? t('ed.replace', 'Replace') : t('ed.read_only', 'Read-only'), disabled: !tab.writable } }))}
    ${raw(uiButton({ label: t('ed.replace_all', 'Replace all'), small: true, extra: { 'data-ed-act': 'replace-all', title: tab.writable ? t('ed.replace_all', 'Replace all') : t('ed.read_only', 'Read-only'), disabled: !tab.writable } }))}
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
  aside.innerHTML = html`
    <div class="ed-sheet-head">
      <button type="button" class="ed-sheet-back" data-ed-act="close-inspector">${raw(IC_BACK)}<span>${t('ed.back_to_file', 'Back to file')}</span></button>
      <span class="ed-sheet-title">${t('ed.file_details', 'File details')}</span>
    </div>
    <section class="ed-card">
      <h2 class="ed-card-title">${t('ed.file_details', 'File details')}</h2>
      <div class="ed-crumb-wrap">
        <span class="ed-fact-label">${t('ed.path', 'Location')}</span>
        <button type="button" class="ed-crumb-btn" data-ed-act="reveal-path" title="${tab.path ? t('ed.open_in_files', 'Show in Files') : pathDisplay}" ${tab.path ? raw('') : raw('disabled')}>${pathDisplay}</button>
      </div>
      <dl class="ed-facts">
        <div class="ed-fact-row">
          <dt class="ed-fact-label">${t('ed.language', 'Format')}</dt>
          <dd class="ed-fact-val">${languageLabel(tab.language)}</dd>
        </div>
        <div class="ed-fact-row">
          <dt class="ed-fact-label">${t('ed.encoding', 'Encoding')}</dt>
          <dd class="ed-fact-val is-mono">${tab.encoding || 'UTF-8'}</dd>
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
  if (!tab.versions.length) {
    body = html`<div class="ed-empty"><p class="ed-empty-sub">${t('ed.no_versions', 'No earlier snapshots or versions found for this file.')}</p></div>`;
  } else if (tab.diffOldText === null) {
    body = html`<div class="ed-empty"><p class="ed-empty-sub">${t('ed.loading_version', 'Loading earlier version…')}</p></div>`;
  } else {
    const rows = computeLineDiff(tab.diffOldText, tab.content);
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
      ${raw(uiButton({ label: t('ed.back_to_editor', 'Back to editor'), small: true, extra: { 'data-ed-act': 'toggle-diff' } }))}
    </div>
    <div class="ed-diff-body">${raw(body)}</div>
  </div>`;
}

function renderWorkspace(tab) {
  const ws = document.getElementById('ed-workspace');
  const shell = document.getElementById('ed-shell');
  if (!ws) return;
  ws.classList.toggle('ed-wrap', _wordWrap);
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
      tab.content = ta.value;
      tab.size = utf8Bytes(tab.content);
      tab.dirty = isTabDirty(tab);
      renderTabs();
      renderHeaderActions(tab);
      updateCodeLayers(tab);
      updateInspectorMetrics(tab);
      if (_findOpen) refreshFindCount(tab);
    });
    ta.addEventListener('scroll', () => {
      if (hl) {
        hl.scrollTop = ta.scrollTop;
        hl.scrollLeft = ta.scrollLeft;
      }
      if (gutter) gutter.scrollTop = ta.scrollTop;
    });
    ta.addEventListener('keyup', () => updateStatusbar(tab, ta));
    ta.addEventListener('click', () => updateStatusbar(tab, ta));
    ta.addEventListener('keydown', (e) => {
      if (e.key === 'Tab' && tab.writable) {
        e.preventDefault();
        const start = ta.selectionStart;
        const end = ta.selectionEnd;
        const val = ta.value;
        if (e.shiftKey) {
          const lineStart = val.lastIndexOf('\n', start - 1) + 1;
          if (val.slice(lineStart, lineStart + 2) === '  ') {
            ta.value = val.slice(0, lineStart) + val.slice(lineStart + 2);
            ta.selectionStart = Math.max(lineStart, start - 2);
            ta.selectionEnd = Math.max(lineStart, end - 2);
            ta.dispatchEvent(new Event('input'));
          }
        } else {
          ta.value = `${val.slice(0, start)}  ${val.slice(end)}`;
          ta.selectionStart = ta.selectionEnd = start + 2;
          ta.dispatchEvent(new Event('input'));
        }
      }
    });
  }
}

function renderAll() {
  const tab = activeTab();
  renderTabs();
  renderHeaderActions(tab);
  renderPrompt();
  renderBanners(tab);
  renderFindbar(tab);
  renderWorkspace(tab);
  renderInspector(tab);
  updateStatusbar(tab);
}

function refreshFindCount(tab) {
  const el = document.getElementById('ed-find-count');
  if (!el || !tab) return;
  const matches = findAllMatches(tab.content, _findQuery, _findCase);
  el.textContent = _findQuery
    ? matches.length
      ? t('ed.find_of', '{cur} of {total}', { cur: Math.min(_findIndex + 1, matches.length), total: matches.length })
      : t('ed.find_none', 'No matches')
    : '';
}

function jumpToMatch(tab, delta = 0) {
  if (!tab || !_findQuery) return;
  const matches = findAllMatches(tab.content, _findQuery, _findCase);
  if (!matches.length) {
    refreshFindCount(tab);
    return;
  }
  _findIndex = (_findIndex + delta + matches.length) % matches.length;
  const hit = matches[_findIndex];
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
  if (ta) {
    ta.focus();
    ta.setSelectionRange(hit.start, hit.end);
    updateStatusbar(tab, ta);
  }
  refreshFindCount(tab);
}

function applyInPlaceContentEdit(tab) {
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
  if (ta) {
    const scrollTop = ta.scrollTop;
    const scrollLeft = ta.scrollLeft;
    ta.value = tab.content;
    ta.scrollTop = scrollTop;
    ta.scrollLeft = scrollLeft;
  }
  renderTabs();
  renderHeaderActions(tab);
  updateCodeLayers(tab);
  updateInspectorMetrics(tab);
  refreshFindCount(tab);
}

function replaceCurrent(tab) {
  if (!tab || !tab.writable || !_findQuery) return;
  const matches = findAllMatches(tab.content, _findQuery, _findCase);
  if (!matches.length) return;
  const hit = matches[_findIndex % matches.length];
  tab.content = tab.content.slice(0, hit.start) + _replaceText + tab.content.slice(hit.end);
  tab.size = utf8Bytes(tab.content);
  tab.dirty = isTabDirty(tab);
  applyInPlaceContentEdit(tab);
  jumpToMatch(tab, 0);
}

function replaceAllMatches(tab) {
  if (!tab || !tab.writable || !_findQuery) return;
  const matches = findAllMatches(tab.content, _findQuery, _findCase);
  if (!matches.length) return;
  let out = '';
  let last = 0;
  for (const m of matches) {
    out += tab.content.slice(last, m.start) + _replaceText;
    last = m.end;
  }
  out += tab.content.slice(last);
  tab.content = out;
  tab.size = utf8Bytes(tab.content);
  tab.dirty = isTabDirty(tab);
  _findIndex = 0;
  applyInPlaceContentEdit(tab);
  showToast(
    t('ed.replaced_n', 'Replaced {count, plural, one {# match} other {# matches}}', { count: matches.length }),
    'success'
  );
}

export async function loadFileIntoEditor(filePath) {
  const cleaned = String(filePath || '').trim();
  if (!cleaned) return null;
  const existing = _tabs.find((x) => x.path === cleaned);
  if (existing) {
    _activeId = existing.id;
    renderAll();
    return existing;
  }
  const tab = makeUntitledTab(cleaned.split('/').pop() || cleaned);
  tab.path = cleaned;
  tab.loading = true;
  _tabs.push(tab);
  _activeId = tab.id;
  renderAll();
  try {
    const res = await api.get(`/api/fs/editor/read?path=${encodeURIComponent(cleaned)}`);
    const canonPath = res.path || cleaned;
    const dup = _tabs.find((x) => x.id !== tab.id && x.path === canonPath);
    if (dup) {
      _tabs = _tabs.filter((x) => x.id !== tab.id);
      _activeId = dup.id;
      recordRecentFile(dup.path, dup.name);
      renderAll();
      return dup;
    }
    tab.path = canonPath;
    tab.name = res.name || canonPath.split('/').pop() || cleaned;
    tab.content = res.content ?? '';
    tab.savedContent = tab.content;
    tab.size = typeof res.size === 'number' ? res.size : utf8Bytes(tab.content);
    tab.mtimeMs = typeof res.mtime_ns === 'number' ? Math.floor(res.mtime_ns / 1e6) : null;
    tab.encoding = String(res.encoding || 'utf-8').toUpperCase();
    tab.etag = res.etag || null;
    tab.eol = res.eol === 'crlf' ? 'crlf' : 'lf';
    tab.savedEol = tab.eol;
    tab.language = res.language || 'plaintext';
    tab.writable = Boolean(res.writable);
    tab.dirty = false;
    tab.conflict = false;
    tab.pendingSaveAs = '';
    tab.error = '';
    recordRecentFile(tab.path, tab.name);
  } catch (err) {
    tab.error = (err && err.message) || t('ed.load_failed', 'Could not open this file.');
    tab.writable = false;
  } finally {
    tab.loading = false;
    renderAll();
  }
  return tab;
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
    });
    tab.path = res.path || targetPath;
    tab.name = res.name || targetPath.split('/').pop() || tab.name;
    tab.size = typeof res.size === 'number' ? res.size : utf8Bytes(tab.content);
    tab.mtimeMs = typeof res.mtime_ns === 'number' ? Math.floor(res.mtime_ns / 1e6) : tab.mtimeMs;
    tab.etag = res.etag || tab.etag;
    tab.eol = res.eol === 'crlf' ? 'crlf' : 'lf';
    tab.savedEol = tab.eol;
    tab.language = res.language || tab.language;
    tab.savedContent = tab.content;
    tab.dirty = false;
    tab.conflict = false;
    tab.pendingSaveAs = '';
    tab.error = '';
    tab.writable = true;
    recordRecentFile(tab.path, tab.name);
    showToast(t('ed.saved_toast', 'Saved {name}', { name: tab.name }), 'success');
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

async function reloadTab(tab) {
  if (!tab || !tab.path) return;
  tab.loading = true;
  tab.conflict = false;
  tab.pendingSaveAs = '';
  tab.error = '';
  renderAll();
  try {
    const res = await api.get(`/api/fs/editor/read?path=${encodeURIComponent(tab.path)}`);
    tab.content = res.content ?? '';
    tab.savedContent = tab.content;
    tab.size = typeof res.size === 'number' ? res.size : utf8Bytes(tab.content);
    tab.mtimeMs = typeof res.mtime_ns === 'number' ? Math.floor(res.mtime_ns / 1e6) : tab.mtimeMs;
    tab.encoding = String(res.encoding || 'utf-8').toUpperCase();
    tab.etag = res.etag || null;
    tab.eol = res.eol === 'crlf' ? 'crlf' : 'lf';
    tab.savedEol = tab.eol;
    tab.language = res.language || tab.language;
    tab.writable = Boolean(res.writable);
    tab.dirty = false;
  } catch (err) {
    tab.error = (err && err.message) || t('ed.load_failed', 'Could not open this file.');
  } finally {
    tab.loading = false;
    renderAll();
  }
}

async function openVersionsDiff(tab) {
  if (!tab || !tab.path) return;
  tab.diffMode = !tab.diffMode;
  if (!tab.diffMode) {
    renderAll();
    return;
  }
  tab.diffOldText = null;
  renderAll();
  try {
    const data = await api.get(`/api/fs/versions?path=${encodeURIComponent(tab.path)}`);
    tab.versions = Array.isArray(data?.versions) ? data.versions : [];
    if (tab.versions.length) {
      tab.selectedVersion = tab.versions[0].id;
      await loadVersionText(tab, tab.selectedVersion);
    } else {
      renderAll();
    }
  } catch (err) {
    tab.versions = [];
    tab.error = (err && err.message) || t('ed.versions_failed', 'Could not load earlier versions.');
    renderAll();
  }
}

async function loadVersionText(tab, versionId) {
  if (!tab || !tab.path || !versionId) return;
  tab.selectedVersion = versionId;
  tab.diffOldText = null;
  renderAll();
  try {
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
    tab.diffOldText = txt.replace(/\r\n/g, '\n');
  } catch (err) {
    tab.diffOldText = '';
    tab.error = (err && err.message) || t('ed.versions_failed', 'Could not load earlier versions.');
  }
  renderAll();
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
  _tabs.splice(idx, 1);
  if (_activeId === tabId) {
    const next = _tabs[Math.min(idx, _tabs.length - 1)];
    _activeId = next ? next.id : '';
  }
  _pendingClose = null;
  renderAll();
}

function wireEvents(win) {
  win.addEventListener('click', async (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (!target) return;
    const winBtn = target.closest('[data-edw]');
    if (winBtn) {
      const act = winBtn.getAttribute('data-edw');
      if (act === 'min') hideWindow(win, 'min');
      else if (act === 'max') applyWindowSnap?.(win, DOCK_ID, win.classList.contains('maximized') ? 'restore' : 'max');
      else if (act === 'close') closeEditorApp();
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
      _activeId = tabEl.getAttribute('data-ed-tab') || '';
      _pendingClose = null;
      dismissInspectorIfOverlay(win);
      renderAll();
      return;
    }
    const actEl = target.closest('[data-ed-act]');
    if (!actEl) return;
    const act = actEl.getAttribute('data-ed-act');
    const tab = activeTab();
    if (act === 'new-tab') {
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
    } else if (act === 'confirm-save-as-overwrite' && tab?.pendingSaveAs) {
      const dest = tab.pendingSaveAs;
      tab.pendingSaveAs = '';
      await saveTab(tab, { path: dest, force: true });
    } else if (act === 'cancel-save-as-overwrite' && tab) {
      tab.pendingSaveAs = '';
      renderBanners(tab);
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
      document.getElementById('ed-workspace')?.classList.toggle('ed-wrap', _wordWrap);
      renderHeaderActions(tab);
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
    } else if (act === 'reveal-path' && tab?.path) {
      const dir = tab.path.slice(0, tab.path.lastIndexOf('/')) || '/';
      KibotoEventBus.emit('app:open', { id: 'fm', arg: dir });
    }
  });

  win.addEventListener('submit', async (e) => {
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
    if (prompt.mode === 'open') {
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
      refreshFindCount(activeTab());
    } else if (el.id === 'ed-replace-input') {
      _replaceText = el.value;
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
    }
  });

  win.addEventListener('keydown', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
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
          _activeId = _tabs[nextIdx].id;
          _pendingClose = null;
          renderAll();
          /** @type {HTMLElement | null} */ (win.querySelector(`[data-ed-tab="${_activeId}"]`))?.focus();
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
    } else if (mod && (e.key.toLowerCase() === 'f' || e.key.toLowerCase() === 'h')) {
      e.preventDefault();
      _findOpen = true;
      if (dismissInspectorIfOverlay(win)) renderInspector(tab);
      renderFindbar(tab);
      renderHeaderActions(tab);
      const targetId = e.key.toLowerCase() === 'h' ? 'ed-replace-input' : 'ed-find-input';
      document.getElementById(targetId)?.focus();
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
  syncRecentUser();
  showWindow();
  const path = typeof opts === 'string' ? opts : opts?.path || '';
  if (path) {
    await loadFileIntoEditor(path);
  } else if (opts && typeof opts === 'object' && opts.newFile) {
    const nt = makeUntitledTab();
    _tabs.push(nt);
    _activeId = nt.id;
    renderAll();
  } else {
    renderAll();
  }
}

export function _resetEditorForTesting() {
  _tabs = [];
  _activeId = '';
  _nextSeq = 1;
  _wordWrap = false;
  _findOpen = false;
  _findQuery = '';
  _replaceText = '';
  _findCase = false;
  _findIndex = 0;
  _inspectorOpen = defaultInspectorOpen();
  _recentUser = activeUsername();
  _recentFiles = [];
  try {
    const ls = window.localStorage;
    if (ls) {
      const toRemove = [];
      for (let i = 0; i < ls.length; i += 1) {
        const k = ls.key(i);
        if (k && k.startsWith(RECENT_STORAGE_PREFIX)) toRemove.push(k);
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
