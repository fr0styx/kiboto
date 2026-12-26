/**
 * One File Explorer window's markup. Every window is built from this one template: its ids carry
 * the window's own prefix ("fm-" for the first window, "fm-2-" for the second, and so on), so two
 * windows never share an id. There were two copies of the template, and only the first had ids.
 */
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { ICON_SIZE } from './fm-view-prefs.js';

const SVG = {
  folder:
    '<svg viewBox="0 0 24 24" width="14" height="14" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path></svg>',
  menu: '<svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><path d="M3 6h18M3 12h18M3 18h18"/></svg>',
  back: '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><polyline points="15 18 9 12 15 6"></polyline></svg>',
  fwd: '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><polyline points="9 18 15 12 9 6"></polyline></svg>',
  up: '<svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><line x1="12" y1="19" x2="12" y2="5"></line><polyline points="5 12 12 5 19 12"></polyline></svg>',
  refresh:
    '<svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><polyline points="23 4 23 10 17 10"></polyline><polyline points="1 20 1 14 7 14"></polyline><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"></path></svg>',
  search:
    '<svg class="fmx-muted" viewBox="0 0 24 24" width="12" height="12" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><circle cx="11" cy="11" r="8"></circle><line x1="21" y1="21" x2="16.65" y2="16.65"></line></svg>',
  upload:
    '<svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path><polyline points="17 8 12 3 7 8"></polyline><line x1="12" y1="3" x2="12" y2="15"></line></svg>',
  newFolder:
    '<svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path><line x1="12" y1="11" x2="12" y2="17"></line><line x1="9" y1="14" x2="15" y2="14"></line></svg>',
  newWindow:
    '<svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><rect x="3" y="3" width="14" height="14" rx="2" ry="2"></rect><line x1="21" y1="9" x2="21" y2="15"></line><line x1="18" y1="12" x2="24" y2="12"></line></svg>',
  organize:
    '<svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><polygon points="23 7 16 12 23 17 23 7"></polygon><rect x="1" y="5" width="15" height="14" rx="2" ry="2"></rect></svg>',
  list: '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><line x1="8" y1="6" x2="21" y2="6"></line><line x1="8" y1="12" x2="21" y2="12"></line><line x1="8" y1="18" x2="21" y2="18"></line><line x1="3" y1="6" x2="3.01" y2="6"></line><line x1="3" y1="12" x2="3.01" y2="12"></line><line x1="3" y1="18" x2="3.01" y2="18"></line></svg>',
  compact:
    '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><line x1="3" y1="6" x2="21" y2="6"></line><line x1="3" y1="12" x2="21" y2="12"></line><line x1="3" y1="18" x2="21" y2="18"></line></svg>',
  icons:
    '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><rect x="3" y="3" width="7" height="7"></rect><rect x="14" y="3" width="7" height="7"></rect><rect x="14" y="14" width="7" height="7"></rect><rect x="3" y="14" width="7" height="7"></rect></svg>',
  columns:
    '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"></rect><line x1="9" y1="4" x2="9" y2="20"></line><line x1="15" y1="4" x2="15" y2="20"></line></svg>',
  eye: '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"></path><circle cx="12" cy="12" r="3"></circle></svg>',
  gear: '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"></path></svg>',
  info: '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><circle cx="12" cy="12" r="10"></circle><line x1="12" y1="16" x2="12" y2="12"></line><line x1="12" y1="8" x2="12.01" y2="8"></line></svg>',
  clear:
    '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2.2" fill="none" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>',
  share:
    '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"></path><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"></path></svg>',
  download:
    '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path><polyline points="7 10 12 15 17 10"></polyline><line x1="12" y1="15" x2="12" y2="3"></line></svg>',
  restore:
    '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><polyline points="1 4 1 10 7 10"></polyline><path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10"></path></svg>',
  copy: '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2"></rect><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path></svg>',
  label:
    '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><path d="M20.6 13.4 13.4 20.6a2 2 0 0 1-2.8 0L2 12V2h10l8.6 8.6a2 2 0 0 1 0 2.8z"></path><circle cx="7" cy="7" r="1.5"></circle></svg>',
  dots: '<svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8"></circle><circle cx="12" cy="12" r="1.8"></circle><circle cx="19" cy="12" r="1.8"></circle></svg>',
  move: '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path><polyline points="12 11 15 14 12 17"></polyline><line x1="8" y1="14" x2="15" y2="14"></line></svg>',
  panel:
    '<svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"></rect><line x1="15" y1="4" x2="15" y2="20"></line></svg>',
  split:
    '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"></rect><line x1="12" y1="4" x2="12" y2="20"></line></svg>',
  plus: '<svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><line x1="12" y1="5" x2="12" y2="19"></line><line x1="5" y1="12" x2="19" y2="12"></line></svg>',
  trash:
    '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" aria-hidden="true"><polyline points="3 6 5 6 21 6"></polyline><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"></path><path d="M10 11v6"></path><path d="M14 11v6"></path><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"></path></svg>',
};

/** The ids of window number `slot`: the first keeps the names it always had. */
export function slotIds(slot) {
  return slot === 1
    ? { id: 'file-manager-window', dockId: 'fm', prefix: 'fm-' }
    : { id: `file-manager-window-${slot}`, dockId: `fm-${slot}`, prefix: `fm-${slot}-` };
}

/** A toolbar button whose name is its tooltip and its label for screen readers. */
function toolBtn(cls, id, key, fallback, icon, extra = '') {
  const label = t(key, fallback);
  return html`<button type="button" id="${id}" class="fm-tool-btn ${cls}" title="${label}" data-i18n-title="${key}" aria-label="${label}" data-i18n-aria-label="${key}"${raw(extra)}>${raw(icon)}</button>`;
}

function selectionBar(p) {
  // `short`: the word under the icon in a phone's bottom bar (the board FilesPhone), where there is less room
  const btn = (name, cls, icon, key, fallback, hidden = false, short = null) => {
    const label = t(key, fallback);
    const word = short ? html`<span class="fm-sel-short" aria-hidden="true">${t(short[0], short[1])}</span>` : '';
    return html`<button type="button" id="${p}${name}" class="fm-sel-btn ${cls}" title="${label}" aria-label="${label}"${raw(hidden ? ' hidden' : '')}>${raw(icon)}<span class="fm-sel-label">${label}</span>${word}</button>`;
  };
  const clear = t('fm.clear_selection', 'Clear selection (Esc)');
  return html`<div id="${p}selection-bar" class="fm-selection-bar" role="toolbar" aria-label="${t('fm.selection_actions', 'Selection actions')}" data-i18n-aria-label="fm.selection_actions" data-start-hidden>
      <button type="button" id="${p}clear-sel-btn" class="fm-sel-btn fm-sel-clear fm-clear-sel-btn" title="${clear}" data-i18n-title="fm.clear_selection" aria-label="${clear}" data-i18n-aria-label="fm.clear_selection">${raw(SVG.clear)}</button>
      <span id="${p}selected-count" class="fm-selected-count" aria-live="polite"></span>
      <span class="fm-sel-divider" aria-hidden="true"></span>
      <div class="fm-sel-acts">
        ${btn('bulk-restore-btn', 'fm-bulk-restore-btn', SVG.restore, 'fm.restore', 'Restore', true)}
        ${btn('bulk-share-btn', 'fm-bulk-share-btn', SVG.share, 'fmmenu.share', 'Share…', false, ['fmsel.short_share', 'Share'])}
        ${btn('bulk-zip-btn', 'fm-bulk-zip-btn', SVG.download, 'fm.download', 'Download', false, ['fmsel.short_save', 'Save'])}
        ${btn('bulk-move-btn', 'fm-bulk-move-btn', SVG.move, 'fm.move_to', 'Move to…', false, ['fmsel.short_move', 'Move'])}
        ${btn('bulk-copy-btn', 'fm-bulk-copy-btn', SVG.copy, 'fmmenu.copy_to', 'Copy to…')}
        ${btn('bulk-label-btn', 'fm-bulk-label-btn', SVG.label, 'fmsel.label', 'Label')}
        ${btn('bulk-delete-btn', 'fm-sel-danger fm-bulk-delete-btn', SVG.trash, 'fmmenu.to_bin', 'Move to Trash', false, ['fmside.bin', 'Trash'])}
        ${btn('bulk-more-btn', 'fm-bulk-more-btn fm-sel-more', SVG.dots, 'fm.m_more', 'More', false, ['fm.m_more', 'More'])}
      </div>
      <button type="button" id="${p}sel-all-btn" class="fm-sel-btn fm-sel-all-btn"></button>
    </div>`;
}

/** The bar under the list (filesui-b): how many items, what is selected and how big, the place's
 *  free space, and the transfers running now (fm-statusbar.js fills it). */
function statusBar(p) {
  return html`<div id="${p}statusbar" class="fm-statusbar">
      <span class="fm-status-count"></span>
      <span class="fm-status-space"></span>
      <span class="fm-status-tray"></span>
      <input type="range" class="fm-size-slider" min="${ICON_SIZE.min}" max="${ICON_SIZE.max}" step="2" value="${ICON_SIZE.start}" aria-label="${t('fmstat.icon_size', 'Icon size')}" data-i18n-aria-label="fmstat.icon_size" title="${t('fmstat.icon_size', 'Icon size')}" data-i18n-title="fmstat.icon_size" />
    </div>`;
}

/** The search's filter chips (fm-search-panel.js fills them). In the second pane they show while a
 *  search is on; in the window's own row under the header they are always there (filescv-a). */
function filterBar(p, always = false) {
  return html`<div id="${p}search-filters" class="fm-search-filters${always ? ' fm-find-row' : ''}" role="group" aria-label="${t('fmsrch.filters', 'Search filters')}" data-i18n-aria-label="fmsrch.filters"${raw(always ? ' data-always' : ' hidden')}></div>`;
}

/** The list part of a pane: the column heads and the rows (the second pane's filters too). */
function listPart(p, side = false) {
  return html`${side ? filterBar(p) : ''}
            ${headerRow(p)}
            <div id="${p}viewport" class="fm-viewport" data-scrollable="true" tabindex="0">
              <div id="${p}spacer" class="fm-spacer"></div>
              <div id="${p}list" class="fm-list"></div>
              <div class="fm-marquee-box" data-start-hidden></div>
            </div>`;
}

function headerRow(p) {
  const col = (cls, sort, key, fallback) =>
    html`<div class="fm-col ${cls}" data-sort="${sort}"><span class="fm-col-label" data-i18n="${key}">${t(key, fallback)}</span><span class="fm-sort-icon"></span></div>`;
  return html`<div class="fm-header-row">
      <div class="fm-col fm-col-check"><input type="checkbox" id="${p}select-all-checkbox" class="fm-checkbox fm-select-all-checkbox" title="${t('ui.select_all', 'Select all')}" data-i18n-title="ui.select_all" aria-label="${t('ui.select_all', 'Select all')}" data-i18n-aria-label="ui.select_all" /></div>
      ${col('fm-col-name', 'name', 'fm.col_name', 'Name')}
      ${col('fm-col-type', 'type', 'fm.col_type', 'Type')}
      <div class="fm-col fm-col-who"><span class="fm-col-label" data-i18n="fmw.col_who">${t('fmw.col_who', 'Who can open')}</span></div>
      ${col('fm-col-size', 'size', 'fm.col_size', 'Size')}
      ${col('fm-col-mtime', 'mtime', 'fm.col_mtime', 'Changed')}
      <div class="fm-col fm-col-more" aria-hidden="true"></div>
    </div>`;
}

/** A labelled button with words on it (New, Upload), not only an icon. */
function wordBtn(cls, id, key, fallback, icon, extra = '', shown = [key, fallback]) {
  const label = t(key, fallback);
  return html`<button type="button" id="${id}" class="fm-tool-btn fm-word-btn ${cls}" aria-label="${label}" data-i18n-aria-label="${key}"${raw(extra)}>${raw(icon)}<span class="fm-word" data-i18n="${shown[0]}">${t(shown[0], shown[1])}</span></button>`;
}

/**
 * The header (filescv-a, the boards FilesHome and FilesFolder): Back and Forward, the place's name
 * or its path with the folder's own menu (▾), who can open it, one wide search with its "/" key,
 * New ▾, Upload, the details panel and the gear. Go up, Refresh, the views, hidden files, split
 * view, a new tab or window and AI search are in the folder's menu (fm-toolbar-menus.js); their
 * buttons stay in the page, out of sight, for their handlers and keys.
 */
function toolbar(p, viewMode, showHidden, side = false) {
  const on = (yes) => (yes ? ' active' : '');
  const folders = t('fm.folders', 'Folders');
  // the second pane keeps the older compact look; the window's own header is styled as the board (27-…css)
  const x = (cls) => (side ? ` ${cls}` : '');
  return html`<div class="fm-toolbar fm-head">
      <div class="fm-nav-btn-group${x('fmx-row')}">
        <button type="button" class="fm-tool-btn fm-sidebar-toggle" title="${folders}" aria-label="${folders}" aria-expanded="false">${raw(SVG.menu)}</button>
        ${toolBtn('fm-back-btn', `${p}back-btn`, 'fm.back', 'Back', SVG.back, ' disabled')}
        ${toolBtn('fm-fwd-btn', `${p}fwd-btn`, 'fm.forward', 'Forward', SVG.fwd, ' disabled')}
        ${toolBtn('fm-up-btn fm-moved', `${p}up-btn`, 'fm.go_up', 'Go up', SVG.up)}
        ${toolBtn('fm-locations-btn', `${p}locations-btn`, 'fm.quick_locations', 'Quick locations', '<span aria-hidden="true">📍</span>', ' aria-haspopup="menu" aria-expanded="false"')}
      </div>
      <div class="fm-path-container${x('fmx-row-2')}">
        <input type="text" id="${p}path-input" class="fm-path-input${x('fmx-size')}" aria-label="${t('fm.path_input_label', 'Folder path')}" data-i18n-aria-label="fm.path_input_label" spellcheck="false" list="${p}path-list" />
        <nav id="${p}path-breadcrumbs" class="fm-path-breadcrumbs${x('fmx-row-6')}" aria-label="${t('fmw.crumbs_label', 'Where this folder is')}" data-i18n-aria-label="fmw.crumbs_label"></nav>
        <datalist id="${p}path-list" class="fm-path-list"></datalist>
      </div>
      <span class="fm-who-chip" hidden></span>
      ${toolBtn('fm-refresh-btn fm-moved', `${p}refresh-btn`, 'fm.refresh', 'Refresh', SVG.refresh)}
      <label class="fm-search-wrap${x('fmx-row-3')}">
        ${raw(side ? SVG.search : SVG.search.replace(' class="fmx-muted"', ''))}
        <input type="text" class="fm-search-input${x('fmx-xs-box')}" placeholder="${t('fm.search_placeholder', 'Search…')}" aria-label="${t('fmw.search_label', 'Search in this folder')}" data-i18n-aria-label="fmw.search_label" />
        <kbd class="fm-search-key" title="${t('fmw.search_key', 'Press / to search')}" data-i18n-title="fmw.search_key">/</kbd>
        <button type="button" class="fm-tool-btn fm-ai-search-toggle fm-moved fmx-xs-box-2" title="${t('ui.toggle_kib_semantic_visual_rag', 'Turn AI search on or off (it never wakes sleeping drives)')}" data-i18n-title="ui.toggle_kib_semantic_visual_rag" aria-label="${t('ui.ai_semantic_search', 'AI semantic search')}" data-i18n-aria-label="ui.ai_semantic_search">✨ AI</button>
      </label>
      <span class="fm-head-gap" aria-hidden="true"></span>
      ${toolBtn('fm-new-folder-btn fm-moved', `${p}new-folder-btn`, 'fm.new_folder', 'New folder', SVG.newFolder)}
      ${toolBtn('fm-new-file-btn fm-moved', `${p}new-file-btn`, 'fmren.new_file', 'New text file', SVG.plus)}
      ${toolBtn('fm-photo-import-btn fm-moved', `${p}photo-import-btn`, 'phi.title', 'Bring photos home', SVG.upload)}
      ${toolBtn('fm-new-tab-btn fm-moved', `${p}new-tab-btn`, 'fmtab.new_tab', 'New tab (Ctrl+Alt+T)', SVG.plus)}
      <button type="button" class="fm-tool-btn fm-tabs-phone" hidden></button>
      ${toolBtn('fm-new-win-btn fm-moved', `${p}new-window-btn`, 'fm.new_window', 'New window (Ctrl+Alt+N)', SVG.newWindow)}
      ${toolBtn('fm-organize-btn fm-moved', `${p}organize-btn`, 'fm.organize_media', 'Organize media', SVG.organize)}
      ${wordBtn('fm-upload-btn', `${p}upload-btn`, 'fm.sheet_upload', 'Upload files', SVG.upload, '', ['fmstate.upload', 'Upload'])}
      <div class="fm-view-mode-group fm-moved">
        ${toolBtn(`fm-btn-view-list${on(viewMode === 'list')}`, `${p}btn-view-list`, 'fm.view_list', 'List view', SVG.list)}
        ${toolBtn(`fm-btn-view-compact${on(viewMode === 'compact')}`, `${p}btn-view-compact`, 'fm.view_compact', 'Compact view', SVG.compact)}
        ${toolBtn(`fm-btn-view-icon${on(viewMode === 'icon')}`, `${p}btn-view-icon`, 'fm.view_icon', 'Icon view', SVG.icons)}
        ${toolBtn(`fm-btn-view-column${on(viewMode === 'column')}`, `${p}btn-view-column`, 'fmcol.view', 'Column view', SVG.columns)}
        ${toolBtn(`fm-btn-hidden${on(showHidden)}`, `${p}btn-hidden`, 'fm.show_hidden', 'Show hidden items', SVG.eye, ` aria-pressed="${showHidden ? 'true' : 'false'}"`)}
        ${toolBtn('fm-split-btn', `${p}split-btn`, 'fmtab.split', 'Split view (F3)', SVG.split, ' aria-pressed="false"')}
      </div>
      ${side ? '' : toolBtn('fm-details-btn', `${p}details-btn`, 'fmdet.panel', 'Details panel', SVG.panel, ' aria-pressed="false"')}
      ${side ? toolBtn('fm-close-side-btn', `${p}close-side-btn`, 'fmtab.close_side', 'Close this pane (F3)', SVG.clear) : toolBtn('fm-settings-btn', `${p}settings-btn`, 'fmcfg.title', 'Files settings', SVG.gear)}
      ${side ? selectionBar(p) : ''}
    </div>`;
}

/** The row under the header (filescv-a): the filter chips, and in their place, at the same height,
 *  the selection bar while something is selected. The row is always there, so selecting moves no
 *  file in the list (owner, 9 Dec). */
function subBar(p) {
  return html`<div class="fm-subbar">${filterBar(p, true)}${selectionBar(p)}</div>`;
}

/**
 * The whole window. `viewMode` and `showHidden` only mark the starting buttons.
 * Elements marked data-start-hidden are hidden by the code that inserts it (no inline styles).
 */
export function fmWindowHtml({ id, prefix, viewMode = 'list', showHidden = false }) {
  const p = prefix;
  const ctl = (cls, name, key, fallback) => {
    const label = t(key, fallback);
    return html`<button type="button" class="win-btn ${cls}" id="${p}${name}" title="${label}" data-i18n-title="${key}" aria-label="${label}" data-i18n-aria-label="${key}"></button>`;
  };
  return html`<div id="${id}" class="os-window file-manager-window" tabindex="-1" data-phone-head="1" data-start-hidden>
      <div class="os-window-header">
        <div class="os-window-title">
          ${raw(SVG.folder)}
          <span class="fm-title-main" data-i18n="fm.title">${t('fm.title', 'Files')}</span>
          <span class="fm-title-folder fmx-xs"></span>
        </div>
        <div class="os-window-controls">
          ${ctl('min-btn', 'min', 'window.minimize', 'Minimize')}
          ${ctl('max-btn', 'max', 'ui.maximize', 'Maximize')}
          ${ctl('close-btn', 'close', 'diagnostics.close_btn', 'Close')}
        </div>
      </div>
      <div class="fm-tabs" role="toolbar" aria-label="${t('fmtab.tabs', 'Tabs')}" data-i18n-aria-label="fmtab.tabs" hidden></div>
      <div class="fm-content fmx-col">
        <div class="fm-body">
          <div class="fm-sidebar-tree"><div class="fm-tree-scroll"></div></div>
          <div class="fm-main-col">
            ${toolbar(p, viewMode, showHidden)}
            ${subBar(p)}
            <div class="fm-3pane-layout fmx-row-5">
              <div class="fm-main-pane fmx-col-2">
                ${listPart(p)}
              </div>
              <aside class="fm-details-pane" aria-label="${t('fmdet.panel', 'Details panel')}" data-i18n-aria-label="fmdet.panel" hidden></aside>
            </div>
            ${statusBar(p)}
          </div>
        </div>
        <input type="file" class="fm-file-upload-input" multiple hidden />
        <button type="button" class="fm-mobile-fab" title="${t('ui.quick_actions', 'Quick actions')}" data-i18n-title="ui.quick_actions" aria-label="${t('ui.quick_actions', 'Quick actions')}" data-i18n-aria-label="ui.quick_actions"><svg class="ic" aria-hidden="true"><use href="/zi-sprite.svg#zi-plus"/></svg></button>
      </div>
    </div>`;
}

/**
 * Builds a window into the page and returns its element, hidden until it is opened.
 * @param {{ id: string, prefix: string }} ids its element id and the prefix of the ids inside
 */
export function insertFmWindow({ id, prefix }, viewMode, showHidden) {
  document.getElementById(id)?.remove(); // a window left behind by a page that replaced the body
  document.body.insertAdjacentHTML('beforeend', String(fmWindowHtml({ id, prefix, viewMode, showHidden })));
  const el = /** @type {HTMLElement} */ (document.getElementById(id));
  el.querySelectorAll('[data-start-hidden]').forEach((n) => {
    /** @type {HTMLElement} */ (n).style.display = 'none';
    n.removeAttribute('data-start-hidden');
  });
  el.style.display = 'none';
  el.removeAttribute('data-start-hidden');
  return el;
}

/**
 * The second pane of split view: a toolbar of its own (Back, Forward, Up, the path, Refresh, Search,
 * Upload, New) and a list, inside the window beside the first pane. No title bar, no folder tree,
 * no inspector: those are the window's.
 */
export function fmSideHtml({ id, prefix, viewMode = 'list', showHidden = false }) {
  const p = prefix;
  return html`<section id="${id}" class="fm-split-side fmx-col-2" tabindex="-1" aria-label="${t('fmtab.second_pane', 'Second pane')}" data-i18n-aria-label="fmtab.second_pane">
      ${toolbar(p, viewMode, showHidden, true)}
      <div class="fm-content fmx-col">
        <div class="fm-3pane-layout fmx-row-5">
          <div class="fm-main-pane fmx-col-2">
            ${listPart(p, true)}
          </div>
        </div>
        <input type="file" class="fm-file-upload-input" multiple hidden />
      </div>
    </section>`;
}

/** Puts a window's second pane beside its first and returns its element. */
export function insertSplitSide(hostEl, { id, prefix }, viewMode, showHidden) {
  document.getElementById(id)?.remove();
  const main = hostEl.querySelector('.fm-3pane-layout > .fm-main-pane');
  if (!main) return null;
  main.insertAdjacentHTML('afterend', String(fmSideHtml({ id, prefix, viewMode, showHidden })));
  const el = /** @type {HTMLElement} */ (document.getElementById(id));
  el.querySelectorAll('[data-start-hidden]').forEach((n) => {
    /** @type {HTMLElement} */ (n).style.display = 'none';
    n.removeAttribute('data-start-hidden');
  });
  return el;
}
