/**
 * Built-in native Docs hybrid office suite app (Canvas Revamp + Power Suite).
 * Zero-RAM native Documents (.kdoc.md/.md/.txt), Multi-sheet Formula Spreadsheets
 * (.ksheet.json/.csv/.tsv), and Themed Markdown Slide Presentations (.kdeck.md),
 * plus starter templates, in-app file lifecycle, snapshot restore, undo/redo, and session drafts.
 * 100% lazy-loaded on first open (0 B first-load budget).
 */
import { ApiError, api } from '../../api.js';
import { readSwr, writeSwr, isSwrSame } from '../../app-swr.js';
import { KibotoEventBus } from '../../event-bus.js';
import { setStateHooks, peekPendingAppState, applyPendingAppState } from '../dock/app-state-registry.js';
import { formatBytes, formatDate, formatDateTime, formatNumber, formatTime, toDate } from '../../format.js';
import { html, raw } from '../../html.js';
import { getLanguage, loadTexts, t } from '../../i18n.js';
import { canOpen, currentUser } from '../../route-access.js';
import { watchSideScroll } from '../../side-scroll.js';
import { SHORT_URL_SECS, signedUrl } from '../../signed-url.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { escapeHtml } from '../../utils.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import {
  colIndexToLetter,
  evaluateSheet,
  isSummaryFormulaRow,
  matchFormulaCompletions,
  rewriteFormulaForColDelete,
  rewriteFormulaForRowDelete,
  rewriteFormulaForRowRemap,
  rewriteFormulaForSheetRename,
} from './sheet-formula.js';
import '../../styles/docs-lazy.css';
import { attachFilterChipBar, attachMobileOverflowBar, isPhoneLayout } from '../../ui/mobile-primitives.js';
import { pageBackByButton } from '../page-back.js';

await loadTexts('docs');

export const WIN_ID = 'docs-window';
export const DOCK_ID = 'docs';
export const ICON = '#i-docs';

const SUPPORTED_EXTS = ['.kdoc.md', '.kdeck.md', '.ksheet.json', '.md', '.markdown', '.txt', '.csv', '.tsv'];
const OFFICE_IMPORT_EXTS = ['.docx', '.xlsx', '.pptx', '.odt', '.ods', '.odp'];
const MAX_OFFICE_IMPORT_BYTES = 25 * 1024 * 1024;
/** @type {Record<string, { kind: 'doc' | 'sheet' | 'deck', targetExt: string, formatLabel: string }>} */
const OFFICE_IMPORT_META = {
  '.docx': { kind: 'doc', targetExt: '.kdoc.md', formatLabel: 'Word (.docx)' },
  '.odt': { kind: 'doc', targetExt: '.kdoc.md', formatLabel: 'OpenDocument (.odt)' },
  '.xlsx': { kind: 'sheet', targetExt: '.ksheet.json', formatLabel: 'Excel (.xlsx)' },
  '.ods': { kind: 'sheet', targetExt: '.ksheet.json', formatLabel: 'OpenDocument (.ods)' },
  '.pptx': { kind: 'deck', targetExt: '.kdeck.md', formatLabel: 'PowerPoint (.pptx)' },
  '.odp': { kind: 'deck', targetExt: '.kdeck.md', formatLabel: 'OpenDocument (.odp)' },
};
const MAX_HISTORY = 50;
const MAX_SHEETS = 20;
const MAX_DRAFT_BYTES = 256 * 1024;
const DRAFT_DEBOUNCE_MS = 1500;
const INPUT_DEBOUNCE_MS = 100;
const DECK_THEMES = /** @type {const} */ (['default', 'lagoon', 'midnight', 'paper', 'slate']);
const DECK_THEME_RE = /^\s*<!--\s*kdeck:theme=([a-z0-9_-]+)\s*-->\s*(?:\n|$)/i;

/** @type {Array<{ id: string, kind: 'doc' | 'sheet' | 'deck', title?: string, description?: string }>} */
const FALLBACK_TEMPLATES = [
  { id: 'blank', kind: 'doc' },
  { id: 'meeting_notes', kind: 'doc' },
  { id: 'project_brief', kind: 'doc' },
  { id: 'memo', kind: 'doc' },
  { id: 'blank', kind: 'sheet' },
  { id: 'household_budget', kind: 'sheet' },
  { id: 'expense_invoice', kind: 'sheet' },
  { id: 'blank', kind: 'deck' },
  { id: 'project_update', kind: 'deck' },
  { id: 'pitch_deck', kind: 'deck' },
];

const dm = () => /** @type {any} */ (window).DockManager;
const appTitle = () => t('docapp.title', 'Docs');

/**
 * @typedef {{ num?: 'auto' | 'currency' | 'percent' | 'fixed2', bold?: boolean, align?: 'left' | 'center' | 'right' }} CellFormat
 * @typedef {{ name: string, rows: string[][], freeze_header: boolean, formats: Record<string, CellFormat> }} SheetTab
 * @typedef {{
 *   path: string,
 *   name: string,
 *   kind: 'doc' | 'sheet' | 'deck',
 *   content: string,
 *   size: number,
 *   mtime_ns: number,
 *   etag: string,
 *   writable: boolean,
 *   versions_count: number,
 *   sheet: { format: string, delimiter: string, rows: string[][], sheets?: SheetTab[], active_sheet?: number } | null,
 *   slides: string[] | null,
 *   deck_theme?: 'default' | 'lagoon' | 'midnight' | 'paper' | 'slate' | null,
 * }} OpenDoc
 * @typedef {{
 *   kind: 'doc',
 *   content: string,
 * } | {
 *   kind: 'sheet',
 *   activeSheetIdx: number,
 *   sheets: SheetTab[],
 * } | {
 *   kind: 'deck',
 *   slideIdx: number,
 *   deckTheme: 'default' | 'lagoon' | 'midnight' | 'paper' | 'slate',
 *   slides: string[],
 * }} HistorySnapshot
 */

/** @type {'home' | 'editor'} */
let _view = 'home';
/** @type {OpenDoc | null} */
let _doc = null;
let _dirty = false;
let _saving = false;
let _loading = false;
let _errorMsg = '';
let _conflict = false;
let _asleepPath = '';
/** @type {any} */
let _asleepSnap = null;
/**
 * @type {null | {
 *   sourcePath: string,
 *   sourceName: string,
 *   ext: string,
 *   kind: 'doc' | 'sheet' | 'deck',
 *   formatLabel: string,
 *   targetFolder: string,
 *   targetName: string,
 *   busy: boolean,
 *   conflict: boolean,
 *   asleep: boolean,
 *   error: string,
 * }}
 */
let _officeImport = null;
/** @type {string[]} */
let _importWarnings = [];
let _officeUploading = false;
let _officeDropActive = false;

/** @type {Array<{ path: string, name: string, kind: 'doc' | 'sheet' | 'deck', size?: number, updated_at?: number }>} */
let _recent = [];
/** @type {Array<{ id: string, kind: 'doc' | 'sheet' | 'deck', title?: string, description?: string }>} */
let _templates = [];
let _templatesLoaded = false;
/** @type {{ installed: boolean, running: boolean, engine: string | null, label: string, container_name: string, app_center_id: string, supported_heavy_formats: string[] } | null} */
let _engine = null;

// Library navigation & layout state
/** @type {'all' | 'doc' | 'sheet' | 'deck'} */
let _navFilter = 'all';
let _searchQuery = '';
/** @type {'grid' | 'list'} */
let _layoutMode = 'grid';
let _newMenuOpen = false;
let _sidebarCollapsed = false;
let _drawerOpen = false;
let _inspectorOpen = false;

// Home panels
/** @type {null | { kind: 'doc' | 'sheet' | 'deck', folder: string, name: string, formatHint: string, blank: boolean, templateId: string }} */
let _createForm = null;
let _pickerOpen = false;
/** @type {'open' | 'folder' | 'saveas'} */
let _pickerPurpose = 'open';
let _pickerPath = '';
/** @type {Array<{ name: string, path: string }>} */
let _pickerRoots = [];
/** @type {Array<{ name: string, path: string, is_dir: boolean, size?: number }>} */
let _pickerEntries = [];
let _pickerLoading = false;

// Document editor state
/** @type {'edit' | 'split' | 'preview'} */
let _docMode = 'split';
/** @type {Array<() => void>} */
let _mobilePrimitiveStops = [];
let _findOpen = false;
let _findQuery = '';
let _replaceQuery = '';
let _findCaseSensitive = false;
let _findMatchIdx = 0;

// Spreadsheet editor state
/** @type {SheetTab[]} */
let _sheets = [];
let _activeSheetIdx = 0;
/** @type {string[][]} */
let _sheetRows = [];
let _selRow = 0;
let _selCol = 0;
let _editingCell = false;
let _preEditCellVal = '';
let _preEditDirty = false;
let _preEditUndoLen = 0;
let _moveCellCaretEnd = false;
let _editSeq = 0;
let _defaultFolder = '';
let _lastFolder = '';
let _beforeUnloadBound = false;
/** @type {number | null} */
let _sheetTabRenameIdx = null;
let _sheetTabRenameVal = '';

// Presentation editor state
/** @type {string[]} */
let _slides = [''];
let _slideIdx = 0;
/** @type {'default' | 'lagoon' | 'midnight' | 'paper' | 'slate'} */
let _deckTheme = 'default';
let _notesOpen = false;
let _presenting = false;
let _presElapsedSec = 0;
let _presTimerPaused = false;
/** @type {ReturnType<typeof setInterval> | null} */
let _presTimerId = null;

// Inspector file actions & earlier versions state
let _versionsOpen = false;
let _versionsLoading = false;
let _versionsCanCopy = false;
let _versionsCanReplace = false;
/** @type {Array<{ id: string, label?: string, created?: number, mtime?: number, size?: number }>} */
let _versions = [];
let _renameOpen = false;
let _renameValue = '';
let _saveAsOpen = false;
let _saveAsName = '';
let _saveAsFolder = '';

// Undo/Redo history & session draft recovery
/** @type {HistorySnapshot[]} */
let _undoStack = [];
/** @type {HistorySnapshot[]} */
let _redoStack = [];
let _lastTypingSnapAt = 0;
/** @type {ReturnType<typeof setTimeout> | null} */
let _draftTimerId = null;
/** @type {ReturnType<typeof setTimeout> | null} */
let _searchTimerId = null;
/** @type {ReturnType<typeof setTimeout> | null} */
let _findTimerId = null;
/** @type {ReturnType<typeof setTimeout> | null} */
let _previewTimerId = null;
/** @type {ReturnType<typeof setTimeout> | null} */
let _sheetEvalTimerId = null;
/** @type {{ prefix: string, replaceStart: number, replaceEnd: number, items: Array<{ name: string, signature: string, description: string }> } | null} */
let _fxAcState = null;
let _fxAcIdx = 0;
let _fxAcInputId = '';
/** @type {any} */
let _pendingDraft = null;
/** @type {(() => void) | null} */
let _printCleanup = null;

/** @type {Array<() => void>} */
let _sideScrollStops = [];

function clearMobilePrimitives() {
  for (const stop of _mobilePrimitiveStops) {
    try {
      stop();
    } catch {
      // ignore
    }
  }
  _mobilePrimitiveStops = [];
}

function clearSideScrollers() {
  for (const stop of _sideScrollStops) stop();
  _sideScrollStops = [];
}

function clearPresenterTimer() {
  if (_presTimerId !== null) {
    clearInterval(_presTimerId);
    _presTimerId = null;
  }
}

function clearDraftTimer() {
  if (_draftTimerId !== null) {
    clearTimeout(_draftTimerId);
    _draftTimerId = null;
  }
}

function clearInputTimers() {
  if (_searchTimerId !== null) {
    clearTimeout(_searchTimerId);
    _searchTimerId = null;
  }
  if (_findTimerId !== null) {
    clearTimeout(_findTimerId);
    _findTimerId = null;
  }
  if (_previewTimerId !== null) {
    clearTimeout(_previewTimerId);
    _previewTimerId = null;
  }
  if (_sheetEvalTimerId !== null) {
    clearTimeout(_sheetEvalTimerId);
    _sheetEvalTimerId = null;
  }
}

function cleanupPrintRoot() {
  if (_printCleanup) {
    const fn = _printCleanup;
    _printCleanup = null;
    fn();
  }
  document.body.classList.remove('docapp-printing');
  document.getElementById('docapp-print-root')?.remove();
}

/**
 * Checks if a filename is a supported native Docs file.
 * @param {string} name
 */
export function isSupportedDocName(name) {
  const low = String(name || '').toLowerCase();
  return SUPPORTED_EXTS.some((ext) => low.endsWith(ext));
}

/**
 * Checks if a filename or path has an Office extension supported by zero-RAM import.
 * @param {string} name
 */
export function isOfficeImportName(name) {
  const low = String(name || '')
    .trim()
    .toLowerCase();
  return OFFICE_IMPORT_EXTS.some((ext) => low.endsWith(ext));
}

/**
 * Computes metadata and default native target filename for an Office file path.
 * @param {string} path
 */
export function officeImportInfo(path) {
  const clean = String(path || '').trim();
  const norm = clean.replace(/\\/g, '/');
  const slashIdx = norm.lastIndexOf('/');
  const sourceName = slashIdx >= 0 ? norm.slice(slashIdx + 1) : norm;
  const targetFolder = slashIdx > 0 ? norm.slice(0, slashIdx) : '';
  const low = sourceName.toLowerCase();
  const ext = OFFICE_IMPORT_EXTS.find((e) => low.endsWith(e)) || '.docx';
  const meta = OFFICE_IMPORT_META[ext] || OFFICE_IMPORT_META['.docx'];
  const stem = sourceName.slice(0, Math.max(0, sourceName.length - ext.length)).trim() || 'Imported';
  return {
    sourcePath: clean,
    sourceName,
    ext,
    kind: meta.kind,
    formatLabel: meta.formatLabel,
    targetFolder,
    targetName: `${stem}${meta.targetExt}`,
  };
}

/**
 * Safely sanitizes URLs for Markdown links (allows https:, http:, mailto:, #anchor).
 * @param {string} url
 */
function safeLinkUrl(url) {
  const trimmed = String(url || '').trim();
  if (/^(https?:|mailto:|#)/i.test(trimmed)) return trimmed;
  return '';
}

/**
 * Extracts deterministic heading outline entries from Markdown, ignoring fenced code blocks.
 * @param {string} markdown
 * @returns {Array<{ id: string, level: number, text: string, line: number }>}
 */
export function extractDocOutline(markdown) {
  const lines = String(markdown || '')
    .replace(/\r\n?/g, '\n')
    .split('\n');
  /** @type {Array<{ id: string, level: number, text: string, line: number }>} */
  const headings = [];
  let inFence = false;
  let fence = '';
  let idx = 0;
  for (let i = 0; i < lines.length; i += 1) {
    const trimmed = lines[i].trim();
    if (!inFence && (trimmed.startsWith('```') || trimmed.startsWith('~~~'))) {
      inFence = true;
      fence = trimmed.slice(0, 3);
      continue;
    }
    if (inFence) {
      if (trimmed.startsWith(fence)) {
        inFence = false;
        fence = '';
      }
      continue;
    }
    const h = /^(#{1,6})\s+(.*)$/.exec(lines[i]);
    if (h) {
      const plain = h[2]
        .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
        .replace(/[*_`~]/g, '')
        .trim();
      headings.push({
        id: `docapp-h-${idx}`,
        level: h[1].length,
        text: plain || h[2].trim(),
        line: i,
      });
      idx += 1;
    }
  }
  return headings;
}

/**
 * Formats inline Markdown safely (bold, italic, strikethrough, inline code, links).
 * Input is escaped before applying inline formatting tags.
 * @param {string} rawText
 * @returns {string}
 */
function renderInlineMd(rawText) {
  /** @type {string[]} */
  const slots = [];
  const stash = (markup) => {
    const idx = slots.push(markup) - 1;
    return `\u0000DOCMK${idx}\u0000`;
  };
  let out = escapeHtml(rawText);
  out = out.replace(/`([^`]+)`/g, (_m, code) => stash(`<code>${code}</code>`));
  out = out.replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (_m, alt, href) => {
    const safe = safeLinkUrl(href.replace(/&amp;/g, '&'));
    if (!safe) return alt;
    return stash(
      `<img class="docapp-md-img" src="${escapeHtml(safe)}" alt="${alt}" loading="lazy" decoding="async" referrerpolicy="no-referrer" />`
    );
  });
  out = out.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_m, label, href) => {
    const safe = safeLinkUrl(href.replace(/&amp;/g, '&'));
    if (!safe) return label;
    return stash(`<a href="${escapeHtml(safe)}" target="_blank" rel="noopener noreferrer">${label}</a>`);
  });
  out = out.replace(/~~([^~]+)~~/g, '<del>$1</del>');
  out = out.replace(/\*\*\*([^*]+)\*\*\*/g, '<strong><em>$1</em></strong>');
  out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  out = out.replace(/\*([^*]+)\*/g, '<em>$1</em>');
  for (let pass = 0; pass < 4 && /\u0000DOCMK\d+\u0000/.test(out); pass += 1) {
    out = out.replace(/\u0000DOCMK(\d+)\u0000/g, (_m, i) => slots[Number(i)] || '');
  }
  return out;
}

/**
 * Safe XSS-escaped Markdown renderer with headings, deterministic anchors, interactive checklists,
 * strikethrough, lists, blockquotes, callouts, tables, two-column `:::col` blocks, and fenced code.
 * @param {string} text
 * @param {{ readOnly?: boolean, headingCounter?: { idx: number }, lineOffset?: number }} [opts]
 * @returns {string}
 */
export function renderDocMarkdown(text, opts = {}) {
  const lines = String(text || '')
    .replace(/\r\n?/g, '\n')
    .split('\n');
  const readOnly = Boolean(opts?.readOnly);
  const headingCounter = opts?.headingCounter || { idx: 0 };
  const lineOffset = Number(opts?.lineOffset) || 0;
  /** @type {string[]} */
  const out = [];
  /** @type {string[]} */
  let para = [];
  /** @type {'ul' | 'ol' | null} */
  let listType = null;
  /** @type {string[] | null} */
  let codeLines = null;
  let codeFence = '';

  const flushPara = () => {
    if (para.length) {
      out.push(`<p>${renderInlineMd(para.join(' '))}</p>`);
      para = [];
    }
  };

  const flushList = () => {
    if (listType) {
      out.push(`</${listType}>`);
      listType = null;
    }
  };

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const trimmed = line.trim();
    if (codeLines !== null) {
      if (trimmed.startsWith(codeFence)) {
        out.push(`<pre><code>${escapeHtml(codeLines.join('\n'))}</code></pre>`);
        codeLines = null;
        codeFence = '';
      } else {
        codeLines.push(line);
      }
      continue;
    }
    if (trimmed.startsWith('```') || trimmed.startsWith('~~~')) {
      flushPara();
      flushList();
      codeLines = [];
      codeFence = trimmed.slice(0, 3);
      continue;
    }

    // Two-column container: :::col ... :::col ... :::
    if (trimmed === ':::col') {
      flushPara();
      flushList();
      /** @type {Array<{ startLine: number, lines: string[] }>} */
      const cols = [{ startLine: lineOffset + i + 1, lines: [] }];
      let j = i + 1;
      let innerFence = '';
      while (j < lines.length) {
        const lt = lines[j].trim();
        if (!innerFence && (lt.startsWith('```') || lt.startsWith('~~~'))) {
          innerFence = lt.slice(0, 3);
          cols[cols.length - 1].lines.push(lines[j]);
          j += 1;
          continue;
        }
        if (innerFence) {
          if (lt.startsWith(innerFence)) innerFence = '';
          cols[cols.length - 1].lines.push(lines[j]);
          j += 1;
          continue;
        }
        if (lt === ':::col') {
          cols.push({ startLine: lineOffset + j + 1, lines: [] });
          j += 1;
          continue;
        }
        if (lt === ':::') {
          break;
        }
        cols[cols.length - 1].lines.push(lines[j]);
        j += 1;
      }
      i = j;
      const colHtml = cols
        .map(
          (col) =>
            `<div class="docapp-col">${renderDocMarkdown(col.lines.join('\n'), { readOnly, headingCounter, lineOffset: col.startLine })}</div>`
        )
        .join('');
      out.push(`<div class="docapp-cols">${colHtml}</div>`);
      continue;
    }

    if (line.includes('|') && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) {
      flushPara();
      flushList();
      const splitRow = (r) =>
        r
          .trim()
          .replace(/^\|/, '')
          .replace(/\|$/, '')
          .split('|')
          .map((c) => c.trim());
      const headers = splitRow(line);
      i += 1;
      /** @type {string[][]} */
      const bodyRows = [];
      while (i + 1 < lines.length && lines[i + 1].includes('|') && lines[i + 1].trim() !== '') {
        i += 1;
        bodyRows.push(splitRow(lines[i]));
      }
      const thHtml = headers.map((h) => `<th scope="col">${renderInlineMd(h)}</th>`).join('');
      const trHtml = bodyRows
        .map((r) => `<tr>${headers.map((_, ci) => `<td>${renderInlineMd(r[ci] || '')}</td>`).join('')}</tr>`)
        .join('');
      out.push(`<table><thead><tr>${thHtml}</tr></thead><tbody>${trHtml}</tbody></table>`);
      continue;
    }

    const h = /^(#{1,6})\s+(.*)$/.exec(line);
    if (h) {
      flushPara();
      flushList();
      const lvl = h[1].length;
      const hIdx = headingCounter.idx;
      headingCounter.idx += 1;
      out.push(
        `<h${lvl} id="docapp-h-${hIdx}" data-docapp-heading-line="${lineOffset + i}">${renderInlineMd(h[2])}</h${lvl}>`
      );
      continue;
    }

    const callout = /^\s*>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*(.*)$/i.exec(line);
    if (callout) {
      flushPara();
      flushList();
      const label = callout[1].toUpperCase();
      /** @type {string[]} */
      const bodyLines = [];
      if (callout[2]) bodyLines.push(callout[2]);
      while (i + 1 < lines.length && /^\s*>\s?/.test(lines[i + 1])) {
        i += 1;
        bodyLines.push(lines[i].replace(/^\s*>\s?/, ''));
      }
      out.push(
        `<div class="docapp-callout"><div class="docapp-callout-title">${escapeHtml(label)}</div><p>${renderInlineMd(bodyLines.join(' '))}</p></div>`
      );
      continue;
    }

    if (/^\s*>\s?/.test(line)) {
      flushPara();
      flushList();
      out.push(`<blockquote>${renderInlineMd(line.replace(/^\s*>\s?/, ''))}</blockquote>`);
      continue;
    }

    const task = /^\s*[-*+]\s+\[([ xX])\]\s+(.*)$/.exec(line);
    if (task) {
      flushPara();
      if (listType !== 'ul') {
        flushList();
        out.push('<ul class="docapp-task-list">');
        listType = 'ul';
      }
      const checked = task[1].toLowerCase() === 'x';
      const itemText = task[2];
      const disAttr = readOnly ? ` disabled title="${escapeHtml(t('docapp.read_only', 'Read-only'))}"` : '';
      out.push(
        `<li class="docapp-task-item${checked ? ' is-checked' : ''}"><label class="docapp-task-label"><input type="checkbox" class="docapp-task-cb" data-docapp-task-line="${lineOffset + i}"${checked ? ' checked' : ''}${disAttr}><span>${renderInlineMd(itemText)}</span></label></li>`
      );
      continue;
    }

    const ul = /^\s*[-*+]\s+(.*)$/.exec(line);
    const ol = /^\s*\d+[.)]\s+(.*)$/.exec(line);
    if (ul || ol) {
      flushPara();
      const kind = ul ? 'ul' : 'ol';
      if (listType !== kind) {
        flushList();
        out.push(`<${kind}>`);
        listType = kind;
      }
      out.push(`<li>${renderInlineMd((ul || ol)[1])}</li>`);
      continue;
    }

    if (/^\s*(---|\*\*\*)\s*$/.test(line)) {
      flushPara();
      flushList();
      out.push('<hr>');
      continue;
    }

    if (!trimmed) {
      flushPara();
      flushList();
    } else {
      flushList();
      para.push(trimmed);
    }
  }
  if (codeLines !== null) {
    out.push(`<pre><code>${escapeHtml(codeLines.join('\n'))}</code></pre>`);
  }
  flushPara();
  flushList();
  return out.join('\n');
}

/**
 * Extracts an allowlisted deck theme from a leading `<!-- kdeck:theme=<id> -->` comment.
 * @param {string} md
 * @returns {'default' | 'lagoon' | 'midnight' | 'paper' | 'slate'}
 */
export function extractDeckTheme(md) {
  const norm = String(md || '').replace(/\r\n?/g, '\n');
  const m = DECK_THEME_RE.exec(norm);
  if (m) {
    const cand = m[1].toLowerCase();
    if (DECK_THEMES.includes(/** @type {any} */ (cand))) {
      return /** @type {'default' | 'lagoon' | 'midnight' | 'paper' | 'slate'} */ (cand);
    }
  }
  return 'default';
}

/**
 * Splits a Markdown presentation into slides on standalone `---` lines outside fenced code blocks.
 * Strips an optional leading `<!-- kdeck:theme=<id> -->` directive.
 * @param {string} md
 * @returns {string[]}
 */
export function splitDeckSlides(md) {
  let norm = String(md || '').replace(/\r\n?/g, '\n');
  const m = DECK_THEME_RE.exec(norm);
  if (m) norm = norm.slice(m[0].length).replace(/^\n+/, '');
  const lines = norm.split('\n');
  /** @type {string[]} */
  const slides = [];
  /** @type {string[]} */
  let cur = [];
  let inFence = false;
  let fence = '';
  for (const line of lines) {
    const s = line.trim();
    if (!inFence && (s.startsWith('```') || s.startsWith('~~~'))) {
      inFence = true;
      fence = s.slice(0, 3);
      cur.push(line);
      continue;
    }
    if (inFence) {
      if (s.startsWith(fence)) {
        inFence = false;
        fence = '';
      }
      cur.push(line);
      continue;
    }
    if (s === '---') {
      slides.push(cur.join('\n').replace(/^\n+|\n+$/g, ''));
      cur = [];
    } else {
      cur.push(line);
    }
  }
  slides.push(cur.join('\n').replace(/^\n+|\n+$/g, ''));
  return slides.length ? slides : [''];
}

/**
 * Splits optional speaker notes after a standalone `???` line on a slide.
 * @param {string} md
 * @returns {{ body: string, notes: string }}
 */
function splitSlideNotes(md) {
  const lines = String(md || '')
    .replace(/\r\n?/g, '\n')
    .split('\n');
  let inFence = false;
  let fence = '';
  for (let i = 0; i < lines.length; i += 1) {
    const s = lines[i].trim();
    if (!inFence && (s.startsWith('```') || s.startsWith('~~~'))) {
      inFence = true;
      fence = s.slice(0, 3);
      continue;
    }
    if (inFence) {
      if (s.startsWith(fence)) {
        inFence = false;
        fence = '';
      }
      continue;
    }
    if (s === '???') {
      return {
        body: lines.slice(0, i).join('\n'),
        notes: lines
          .slice(i + 1)
          .join('\n')
          .trim(),
      };
    }
  }
  return { body: String(md || ''), notes: '' };
}

/**
 * Joins slide body and speaker notes back into a single slide string.
 * @param {string} body
 * @param {string} notes
 */
function combineSlideNotes(body, notes) {
  const cleanBody = String(body || '').replace(/\n+$/, '');
  const cleanNotes = String(notes || '').trim();
  if (!cleanNotes) return cleanBody;
  return `${cleanBody}\n\n???\n${cleanNotes}`;
}

/**
 * Joins slides (and optional non-default deck theme header) into full deck Markdown.
 * @param {string[]} slides
 * @param {'default' | 'lagoon' | 'midnight' | 'paper' | 'slate'} [theme]
 */
function joinDeckSlides(slides, theme = 'default') {
  const body = (slides.length ? slides : ['']).join('\n\n---\n\n');
  if (theme && theme !== 'default' && DECK_THEMES.includes(theme)) {
    return `<!-- kdeck:theme=${theme} -->\n\n${body}`;
  }
  return body;
}

/**
 * Safe RFC 4180 CSV/TSV parser supporting quoted fields, escaped quotes, and embedded newlines.
 * @param {string} text
 * @param {string} [delimiter]
 * @returns {string[][]}
 */
/**
 * Auto-detects ',', ';', or '\t' outside quoted fields across the first 10 non-empty lines.
 * @param {string} src
 */
export function detectCsvDelimiter(src) {
  const counts = { ',': 0, ';': 0, '\t': 0 };
  const lines = String(src || '').split('\n');
  let checked = 0;
  for (const line of lines) {
    if (!line.trim()) continue;
    let inQuotes = false;
    for (let i = 0; i < line.length; i += 1) {
      const ch = line[i];
      if (ch === '"') inQuotes = !inQuotes;
      else if (!inQuotes && (ch === ',' || ch === ';' || ch === '\t')) counts[ch] += 1;
    }
    checked += 1;
    if (checked >= 10) break;
  }
  if (counts[';'] > counts[','] && counts[';'] >= counts['\t']) return ';';
  if (counts['\t'] > counts[','] && counts['\t'] > counts[';']) return '\t';
  return ',';
}

export function parseCsvText(text, delimiter = 'auto') {
  const MAX_ROWS = 5000;
  const MAX_COLS = 100;
  const src = String(text || '')
    .replace(/^\uFEFF/, '')
    .replace(/\r\n/g, '\n')
    .replace(/\r/g, '\n');
  const effDelim = !delimiter || delimiter === 'auto' ? detectCsvDelimiter(src) : delimiter;
  /** @type {string[][]} */
  const rows = [];
  /** @type {string[]} */
  let row = [];
  let field = '';
  let inQuotes = false;
  for (let i = 0; i < src.length && rows.length < MAX_ROWS; i += 1) {
    const ch = src[i];
    if (inQuotes) {
      if (ch === '"') {
        if (src[i + 1] === '"') {
          field += '"';
          i += 1;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
      continue;
    }
    if (ch === '"' && field === '') {
      inQuotes = true;
    } else if (ch === effDelim) {
      if (row.length < MAX_COLS) row.push(field);
      field = '';
    } else if (ch === '\n') {
      if (row.length < MAX_COLS) row.push(field);
      rows.push(row);
      row = [];
      field = '';
    } else {
      field += ch;
    }
  }
  if (rows.length < MAX_ROWS && (field !== '' || row.length > 0)) {
    if (row.length < MAX_COLS) row.push(field);
    rows.push(row);
  }
  // Drop trailing blank line produced by trailing newline
  if (rows.length > 1 && rows[rows.length - 1].length === 1 && rows[rows.length - 1][0] === '') {
    rows.pop();
  }
  let maxCols = 1;
  for (let r = 0; r < rows.length; r += 1) {
    if (rows[r].length > maxCols) maxCols = rows[r].length;
  }
  if (maxCols > MAX_COLS) maxCols = MAX_COLS;
  return rows.map((r) => {
    const out = r.slice(0, maxCols);
    while (out.length < maxCols) out.push('');
    return out;
  });
}

function countWords(text) {
  const cleaned = String(text || '').trim();
  if (!cleaned) return 0;
  return cleaned.split(/\s+/).filter(Boolean).length;
}

function readingTimeMinutes(words) {
  if (!words || words <= 0) return 0;
  return Math.max(1, Math.ceil(words / 200));
}

function formatTimerMMSS(totalSeconds) {
  const sec = Math.max(0, Math.floor(Number(totalSeconds) || 0));
  const m = String(Math.floor(sec / 60)).padStart(2, '0');
  const s = String(sec % 60).padStart(2, '0');
  return `${m}:${s}`;
}

function kindLabel(kind) {
  if (kind === 'sheet') return t('docapp.kind_sheet', 'Spreadsheet');
  if (kind === 'deck') return t('docapp.kind_deck', 'Presentation');
  return t('docapp.kind_doc', 'Document');
}

function slideTitleExcerpt(md, idx) {
  const { body } = splitSlideNotes(md);
  const first = String(body || '')
    .split('\n')
    .map((l) => l.replace(/^#+\s*/, '').trim())
    .find((l) => l && l !== ':::col' && l !== ':::');
  return first || t('docapp.slide_n', 'Slide {n}', { n: formatNumber(idx + 1) });
}

function parentFolderLabel(path) {
  const clean = String(path || '').replace(/\/+$/, '');
  const idx = clean.lastIndexOf('/');
  if (idx <= 0) return clean || '/';
  return clean.slice(0, idx);
}

/** A file's name without Kiboto's own file endings: "Garden project.kdoc.md" -> "Garden project". */
export function plainDocName(name) {
  const text = String(name || '');
  const own = text.replace(/\.(kdoc\.md|ksheet\.json|kdeck\.md)$/i, '');
  return own || text;
}

/**
 * The folder a file is in, in folder words: "/mnt/pool/homes/sam/Documents/x.kdoc.md" -> "Sam › Documents".
 * The full path stays in the element's title.
 */
export function docFolderWords(path) {
  const parts = String(path || '')
    .split('/')
    .filter(Boolean);
  parts.pop();
  if ((parts[0] === 'mnt' || parts[0] === 'tmp') && parts.length > 2) parts.splice(0, 2);
  if (parts[0] === 'homes' && parts.length > 1) {
    parts.shift();
    parts[0] = parts[0].charAt(0).toUpperCase() + parts[0].slice(1);
  }
  return parts.join(' › ') || '/';
}

/** When a file changed, short: "Today 23:16", "Yesterday", a weekday this week, else "12 Dec". */
export function docWhen(seconds) {
  const when = seconds ? toDate(Number(seconds) * 1000) : null;
  if (!when) return '';
  const now = new Date();
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const dayMs = 86400000;
  const at = when.getTime();
  if (at >= start) return t('docapp.today_at', 'Today {time}', { time: formatTime(when) });
  if (at >= start - dayMs) return t('docapp.yesterday', 'Yesterday');
  if (at >= start - 6 * dayMs) return formatDate(when, { weekday: 'short' }, '');
  return formatDate(
    when,
    when.getFullYear() === now.getFullYear()
      ? { day: 'numeric', month: 'short' }
      : { day: 'numeric', month: 'short', year: 'numeric' },
    ''
  );
}

function isNumericDisplay(val) {
  return /^-?\d+(?:[.,]\d+)?%?$/.test(String(val || '').trim());
}

/**
 * Deep-clones spreadsheet tabs for undo/redo snapshots and draft serialization.
 * @param {SheetTab[]} tabs
 * @returns {SheetTab[]}
 */
function cloneSheets(tabs) {
  return tabs.map((tab) => ({
    name: String(tab.name || 'Sheet 1'),
    rows: (Array.isArray(tab.rows) ? tab.rows : [['']]).map((r) =>
      Array.isArray(r) ? r.map((c) => String(c ?? '')) : ['']
    ),
    freeze_header: Boolean(tab.freeze_header),
    formats: Object.fromEntries(Object.entries(tab.formats || {}).map(([k, v]) => [k, { ...(v || {}) }])),
  }));
}

/** @returns {SheetTab} */
function activeSheet() {
  if (!_sheets.length) {
    _sheets = [
      {
        name: 'Sheet 1',
        rows: Array.from({ length: 10 }, () => Array.from({ length: 6 }, () => '')),
        freeze_header: false,
        formats: {},
      },
    ];
    _activeSheetIdx = 0;
  }
  _activeSheetIdx = Math.max(0, Math.min(_activeSheetIdx, _sheets.length - 1));
  _sheetRows = _sheets[_activeSheetIdx].rows;
  return _sheets[_activeSheetIdx];
}

function isMultiSheetBook() {
  if (!_doc || _doc.kind !== 'sheet') return false;
  return _doc.sheet?.format === 'ksheet' || _doc.name.toLowerCase().endsWith('.ksheet.json');
}

function evaluateActiveSheet() {
  const cur = activeSheet();
  const sheetLookup = (name) => {
    const low = String(name || '')
      .trim()
      .toLowerCase();
    const idx = _sheets.findIndex((s) => s.name.trim().toLowerCase() === low);
    if (idx < 0) return null;
    return { key: String(idx), rows: _sheets[idx].rows };
  };
  return evaluateSheet(cur.rows, { sheetKey: String(_activeSheetIdx), sheetLookup });
}

/**
 * Formats an evaluated cell value according to its allowlisted CellFormat.
 * @param {{ display: string, value: number | string, error?: string }} ev
 * @param {CellFormat | undefined} fmt
 */
function formatCellDisplay(ev, fmt) {
  if (!ev || ev.error || ev.display === '') return ev?.display || '';
  const numFmt = fmt?.num;
  if (!numFmt || numFmt === 'auto') return ev.display;
  const num = typeof ev.value === 'number' ? ev.value : Number(String(ev.display).trim());
  if (!Number.isFinite(num)) return ev.display;
  if (numFmt === 'currency') {
    const lang = String(
      (typeof getLanguage === 'function' ? getLanguage() : '') || document.documentElement.lang || 'en'
    )
      .slice(0, 2)
      .toLowerCase();
    const currency = lang === 'de' || lang === 'fr' ? 'EUR' : lang === 'zh' ? 'CNY' : 'USD';
    return formatNumber(num, {
      style: 'currency',
      currency,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  }
  if (numFmt === 'percent') {
    return formatNumber(num, { style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 });
  }
  if (numFmt === 'fixed2') {
    return formatNumber(num, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  return ev.display;
}

// ---- Undo / Redo & Session Draft Recovery ----

/** @returns {HistorySnapshot | null} */
function captureSnapshot() {
  if (!_doc) return null;
  if (_doc.kind === 'sheet') {
    return { kind: 'sheet', activeSheetIdx: _activeSheetIdx, sheets: cloneSheets(_sheets) };
  }
  if (_doc.kind === 'deck') {
    return { kind: 'deck', slideIdx: _slideIdx, deckTheme: _deckTheme, slides: _slides.slice() };
  }
  return { kind: 'doc', content: String(_doc.content || '') };
}

/** @param {HistorySnapshot} snap */
function applySnapshot(snap) {
  if (!_doc || !snap) return;
  if (snap.kind === 'doc' && _doc.kind === 'doc') {
    _doc.content = snap.content;
  } else if (snap.kind === 'sheet' && _doc.kind === 'sheet') {
    _sheets = cloneSheets(snap.sheets);
    _activeSheetIdx = Math.max(0, Math.min(snap.activeSheetIdx, _sheets.length - 1));
    _sheetRows = _sheets[_activeSheetIdx].rows;
    _selRow = Math.min(_selRow, Math.max(0, _sheetRows.length - 1));
    _selCol = Math.min(_selCol, Math.max(0, (_sheetRows[0]?.length || 1) - 1));
    _editingCell = false;
  } else if (snap.kind === 'deck' && _doc.kind === 'deck') {
    _slides = snap.slides.length ? snap.slides.slice() : [''];
    _slideIdx = Math.max(0, Math.min(snap.slideIdx, _slides.length - 1));
    _deckTheme = snap.deckTheme || 'default';
  }
}

/** @param {HistorySnapshot | null} [explicitSnap] */
function pushUndo(explicitSnap = null) {
  const snap = explicitSnap || captureSnapshot();
  if (!snap) return;
  _undoStack.push(snap);
  if (_undoStack.length > MAX_HISTORY) _undoStack.shift();
  _redoStack = [];
}

function maybePushTypingUndo() {
  const now = Date.now();
  if (now - _lastTypingSnapAt > 800 || !_undoStack.length) {
    pushUndo();
  }
  _lastTypingSnapAt = now;
}

function undoEdit() {
  if (!_doc || !_doc.writable || !_undoStack.length) return;
  const current = captureSnapshot();
  const prev = _undoStack.pop();
  if (!prev) return;
  if (current) {
    _redoStack.push(current);
    if (_redoStack.length > MAX_HISTORY) _redoStack.shift();
  }
  applySnapshot(prev);
  _dirty = true;
  scheduleDraftSave();
  renderAll();
}

function redoEdit() {
  if (!_doc || !_doc.writable || !_redoStack.length) return;
  const current = captureSnapshot();
  const next = _redoStack.pop();
  if (!next) return;
  if (current) {
    _undoStack.push(current);
    if (_undoStack.length > MAX_HISTORY) _undoStack.shift();
  }
  applySnapshot(next);
  _dirty = true;
  scheduleDraftSave();
  renderAll();
}

function draftStorageKey(path) {
  const user = currentUser();
  const who = String(user?.username || user?.user_id || 'user');
  return `kiboto:docs:draft:${who}:${path}`;
}

function clearStoredDraft(path) {
  clearDraftTimer();
  if (!path) return;
  try {
    window.sessionStorage?.removeItem(draftStorageKey(path));
  } catch {
    // sessionStorage unavailable
  }
}

function readStoredDraft(path) {
  if (!path) return null;
  try {
    const rawStr = window.sessionStorage?.getItem(draftStorageKey(path));
    if (!rawStr || rawStr.length > MAX_DRAFT_BYTES) return null;
    const parsed = JSON.parse(rawStr);
    if (!parsed || typeof parsed !== 'object') return null;
    return parsed;
  } catch {
    return null;
  }
}

function writeStoredDraftNow() {
  clearDraftTimer();
  if (!_doc || !_dirty || !_doc.writable) return;
  try {
    const payload =
      _doc.kind === 'sheet'
        ? {
            kind: 'sheet',
            etag: _doc.etag,
            savedAt: Date.now(),
            activeSheetIdx: _activeSheetIdx,
            sheets: _sheets,
          }
        : _doc.kind === 'deck'
          ? {
              kind: 'deck',
              etag: _doc.etag,
              savedAt: Date.now(),
              deckTheme: _deckTheme,
              slides: _slides,
            }
          : {
              kind: 'doc',
              etag: _doc.etag,
              savedAt: Date.now(),
              content: _doc.content,
            };
    const encoded = JSON.stringify(payload);
    if (encoded.length <= MAX_DRAFT_BYTES) {
      window.sessionStorage?.setItem(draftStorageKey(_doc.path), encoded);
    }
  } catch {
    // Ignore quota or private-mode errors
  }
}

function scheduleDraftSave() {
  if (!_doc || !_dirty || !_doc.writable) return;
  _editSeq += 1;
  clearDraftTimer();
  _draftTimerId = setTimeout(() => {
    writeStoredDraftNow();
  }, DRAFT_DEBOUNCE_MS);
}

function draftDiffersFromLoaded(draft) {
  if (!draft || !_doc || draft.kind !== _doc.kind) return false;
  if (_doc.kind === 'doc') {
    return typeof draft.content === 'string' && draft.content !== _doc.content;
  }
  if (_doc.kind === 'deck') {
    if (!Array.isArray(draft.slides)) return false;
    return joinDeckSlides(draft.slides, draft.deckTheme || 'default') !== joinDeckSlides(_slides, _deckTheme);
  }
  if (_doc.kind === 'sheet') {
    if (!Array.isArray(draft.sheets) || !draft.sheets.length) return false;
    return JSON.stringify(draft.sheets) !== JSON.stringify(_sheets);
  }
  return false;
}

// ---- Find & Replace Helpers ----

function activeFindText() {
  if (!_doc) return '';
  if (_doc.kind === 'doc') return String(_doc.content || '');
  if (_doc.kind === 'deck') return String(_slides[_slideIdx] || '');
  return '';
}

/** @returns {number[]} */
function computeFindMatches() {
  if (!_findQuery) return [];
  const hay = activeFindText();
  const needle = _findCaseSensitive ? _findQuery : _findQuery.toLowerCase();
  const src = _findCaseSensitive ? hay : hay.toLowerCase();
  /** @type {number[]} */
  const positions = [];
  let pos = 0;
  while (pos <= src.length - needle.length) {
    const idx = src.indexOf(needle, pos);
    if (idx < 0) break;
    positions.push(idx);
    pos = idx + Math.max(1, needle.length);
  }
  return positions;
}

function selectFindMatchInEditor(offset, len) {
  const taId = _doc?.kind === 'deck' ? 'docapp-slide-textarea' : 'docapp-doc-textarea';
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById(taId));
  if (!ta) return;
  ta.focus();
  ta.setSelectionRange(offset, offset + len);
}

function jumpFindMatch(delta, { focusEditor = true } = {}) {
  const matches = computeFindMatches();
  if (!matches.length) return;
  _findMatchIdx = (((_findMatchIdx + delta) % matches.length) + matches.length) % matches.length;
  updateFindCountDom();
  if (focusEditor) {
    selectFindMatchInEditor(matches[_findMatchIdx], _findQuery.length);
  }
}

function replaceCurrentMatch() {
  if (!_doc || !_doc.writable || !_findQuery) return;
  const matches = computeFindMatches();
  if (!matches.length) return;
  const idx = Math.max(0, Math.min(_findMatchIdx, matches.length - 1));
  const pos = matches[idx];
  const src = activeFindText();
  pushUndo();
  const next = src.slice(0, pos) + _replaceQuery + src.slice(pos + _findQuery.length);
  if (_doc.kind === 'doc') _doc.content = next;
  else if (_doc.kind === 'deck') _slides[_slideIdx] = next;
  _dirty = true;
  scheduleDraftSave();
  renderAll();
}

function replaceAllMatches() {
  if (!_doc || !_doc.writable || !_findQuery) return;
  const matches = computeFindMatches();
  if (!matches.length) return;
  const src = activeFindText();
  pushUndo();
  let out = '';
  let last = 0;
  for (const pos of matches) {
    out += src.slice(last, pos) + _replaceQuery;
    last = pos + _findQuery.length;
  }
  out += src.slice(last);
  if (_doc.kind === 'doc') _doc.content = out;
  else if (_doc.kind === 'deck') _slides[_slideIdx] = out;
  _findMatchIdx = 0;
  _dirty = true;
  scheduleDraftSave();
  renderAll();
}

/** @param {number[] | null} [precomputed] */
function updateFindCountDom(precomputed = null) {
  const countEl = document.getElementById('docapp-find-count');
  if (!countEl) return;
  const matches = precomputed ?? computeFindMatches();
  if (!_findQuery) {
    countEl.textContent = '';
    return;
  }
  if (!matches.length) {
    countEl.textContent = t('docapp.find_none', 'No matches');
    return;
  }
  const cur = Math.max(0, Math.min(_findMatchIdx, matches.length - 1)) + 1;
  countEl.textContent = t('docapp.find_count', '{cur} of {total}', {
    cur: formatNumber(cur),
    total: formatNumber(matches.length),
  });
}

function syncFindUi(win) {
  const matches = computeFindMatches();
  updateFindCountDom(matches);
  const ro = !_doc?.writable;
  const dis = ro || !matches.length;
  const repTitle = ro
    ? t('docapp.read_only', 'Read-only')
    : !matches.length
      ? t('docapp.find_no_matches', 'No matches to replace')
      : t('docapp.replace_one', 'Replace');
  const repAllTitle = ro
    ? t('docapp.read_only', 'Read-only')
    : !matches.length
      ? t('docapp.find_no_matches', 'No matches to replace')
      : t('docapp.replace_all', 'Replace all');
  const repBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-docapp-find="replace"]'));
  if (repBtn) {
    repBtn.disabled = dis;
    repBtn.title = repTitle;
  }
  const repAllBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-docapp-find="replace-all"]'));
  if (repAllBtn) {
    repAllBtn.disabled = dis;
    repAllBtn.title = repAllTitle;
  }
  const prevBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-docapp-find="prev"]'));
  if (prevBtn) {
    prevBtn.disabled = !matches.length;
    prevBtn.title = !matches.length ? t('docapp.find_none', 'No matches') : t('docapp.find_prev', 'Previous match');
  }
  const nextBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-docapp-find="next"]'));
  if (nextBtn) {
    nextBtn.disabled = !matches.length;
    nextBtn.title = !matches.length ? t('docapp.find_none', 'No matches') : t('docapp.find_next', 'Next match');
  }
}

// ---- Clean inline SVG icon helpers (zero emoji, zero external assets) ----

/**
 * @param {string} name
 * @param {string} [extraClass]
 */
function svgIcon(name, extraClass = '') {
  const cls = `docapp-svg${extraClass ? ` ${extraClass}` : ''}`;
  if (name === 'plus') {
    return raw(`<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>`);
  }
  if (name === 'upload') {
    return raw(
      `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 16V4M7 9l5-5 5 5M4 20h16"/></svg>`
    );
  }
  if (name === 'search') {
    return raw(
      `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.35-4.35"/></svg>`
    );
  }
  if (name === 'x') {
    return raw(`<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12"/></svg>`);
  }
  if (name === 'back') {
    return raw(`<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="M19 12H5M12 19l-7-7 7-7"/></svg>`);
  }
  if (name === 'sidebar') {
    return raw(
      `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/></svg>`
    );
  }
  if (name === 'inspector') {
    return raw(
      `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16"/></svg>`
    );
  }
  if (name === 'grid') {
    return raw(
      `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></svg>`
    );
  }
  if (name === 'list') {
    return raw(
      `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/></svg>`
    );
  }
  if (name === 'clock') {
    return raw(
      `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>`
    );
  }
  if (name === 'folder') {
    return raw(
      `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>`
    );
  }
  if (name === 'doc') {
    return raw(
      `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h4"/></svg>`
    );
  }
  if (name === 'sheet') {
    return raw(
      `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M3 15h18M9 4v16"/></svg>`
    );
  }
  if (name === 'deck') {
    return raw(
      `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="4" width="20" height="13" rx="2"/><path d="M8 21h8M12 17v4"/></svg>`
    );
  }
  if (name === 'play') {
    return raw(
      `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><polygon points="6 4 20 12 6 20 6 4"/></svg>`
    );
  }
  if (name === 'share') {
    return raw(
      `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="M8.59 13.51l6.83 3.98M15.41 6.51l-6.82 3.98"/></svg>`
    );
  }
  if (name === 'menu') {
    return raw(`<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M4 12h16M4 17h16"/></svg>`);
  }
  return raw(`<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/></svg>`);
}

/**
 * Stylized miniature wireframe preview inside Library Home tinted tiles.
 * @param {'doc' | 'sheet' | 'deck'} kind
 */
function tileWireframe(kind) {
  if (kind === 'sheet') {
    return raw(
      `<svg class="docapp-tile-wireframe" viewBox="0 0 56 44" aria-hidden="true"><rect x="4" y="4" width="48" height="36" rx="4"/><path d="M4 14h48M4 24h48M4 33h48M20 4v36M37 4v36"/></svg>`
    );
  }
  if (kind === 'deck') {
    return raw(
      `<svg class="docapp-tile-wireframe" viewBox="0 0 56 44" aria-hidden="true"><rect x="4" y="6" width="48" height="32" rx="4"/><path d="M12 16h20M12 23h30M12 29h16"/></svg>`
    );
  }
  return raw(
    `<svg class="docapp-tile-wireframe" viewBox="0 0 56 44" aria-hidden="true"><rect x="11" y="3" width="34" height="38" rx="4"/><path d="M18 12h14M18 19h20M18 25h20M18 31h12"/></svg>`
  );
}

function activeLangCode() {
  return (
    String((typeof getLanguage === 'function' ? getLanguage() : '') || document.documentElement.lang || 'en')
      .slice(0, 5)
      .trim() || 'en'
  );
}

function canCreateDocs(user = currentUser()) {
  if (!user) return false;
  const role = String(user.role_id || '').toLowerCase();
  if (role === 'guest' || role === 'auditor') return false;
  if (Array.isArray(user.scopes) && user.scopes.length) {
    const writeScopes = new Set([
      '*',
      'shares:*',
      'shares:user_write',
      'shares:write',
      'shares:admin',
      'storage:*',
      'storage:write',
      'storage:admin',
      'system:config',
    ]);
    return user.scopes.some((s) => writeScopes.has(s));
  }
  return true;
}

function userHomeDocuments() {
  const user = currentUser();
  const home = String(user?.home_directory || '').trim();
  if (!home) return '';
  return `${home.replace(/\/+$/, '')}/Documents`;
}

function resolveDefaultFolder() {
  return _lastFolder || _pickerPath || _defaultFolder || userHomeDocuments() || _pickerRoots[0]?.path || '';
}

/** @param {BeforeUnloadEvent} e */
function onDocsBeforeUnload(e) {
  if (_dirty && _doc && _doc.writable) {
    e.preventDefault();
    e.returnValue = '';
  }
}

function bindDocsBeforeUnload() {
  if (_beforeUnloadBound) return;
  window.addEventListener('beforeunload', onDocsBeforeUnload);
  _beforeUnloadBound = true;
}

function unbindDocsBeforeUnload() {
  if (!_beforeUnloadBound) return;
  window.removeEventListener('beforeunload', onDocsBeforeUnload);
  _beforeUnloadBound = false;
}

function resetState() {
  unbindDocsBeforeUnload();
  clearSideScrollers();
  clearPresenterTimer();
  clearDraftTimer();
  clearInputTimers();
  cleanupPrintRoot();
  _view = 'home';
  _doc = null;
  _dirty = false;
  _saving = false;
  _loading = false;
  _errorMsg = '';
  _conflict = false;
  _asleepPath = '';
  _asleepSnap = null;
  _officeImport = null;
  _importWarnings = [];
  _officeUploading = false;
  _officeDropActive = false;
  _recent = [];
  _templates = [];
  _templatesLoaded = false;
  _engine = null;
  _navFilter = 'all';
  _searchQuery = '';
  _layoutMode = 'grid';
  _newMenuOpen = false;
  _sidebarCollapsed = false;
  _drawerOpen = false;
  _inspectorOpen = false;
  _createForm = null;
  _pickerOpen = false;
  _pickerPurpose = 'open';
  _pickerPath = '';
  _pickerRoots = [];
  _fxAcState = null;
  _fxAcIdx = 0;
  _fxAcInputId = '';
  _pickerEntries = [];
  _pickerLoading = false;
  _docMode = isPhoneLayout() ? 'edit' : 'split';
  clearMobilePrimitives();
  _findOpen = false;
  _findQuery = '';
  _replaceQuery = '';
  _findCaseSensitive = false;
  _findMatchIdx = 0;
  _sheets = [];
  _activeSheetIdx = 0;
  _sheetRows = [];
  _selRow = 0;
  _selCol = 0;
  _editingCell = false;
  _preEditCellVal = '';
  _preEditDirty = false;
  _preEditUndoLen = 0;
  _moveCellCaretEnd = false;
  _editSeq = 0;
  _defaultFolder = '';
  _lastFolder = '';
  _sheetTabRenameIdx = null;
  _sheetTabRenameVal = '';
  _slides = [''];
  _slideIdx = 0;
  _deckTheme = 'default';
  _notesOpen = false;
  _presenting = false;
  _presElapsedSec = 0;
  _presTimerPaused = false;
  _versionsOpen = false;
  _versionsLoading = false;
  _versionsCanCopy = false;
  _versionsCanReplace = false;
  _versions = [];
  _renameOpen = false;
  _renameValue = '';
  _saveAsOpen = false;
  _saveAsName = '';
  _saveAsFolder = '';
  _undoStack = [];
  _redoStack = [];
  _lastTypingSnapAt = 0;
  _pendingDraft = null;
}

function isOpen() {
  const win = document.getElementById(WIN_ID);
  return Boolean(win && win.classList.contains('open'));
}

function isPhoneShell() {
  return Boolean(document.body?.classList?.contains('phone-shell'));
}

function clearPhoneHeader() {
  /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(WIN_ID);
}

function syncPresenterFullscreen() {
  const active = Boolean(_presenting && _doc && _doc.kind === 'deck' && isPhoneShell() && isOpen());
  const pres = document.getElementById('docapp-presenter');
  if (pres) pres.classList.toggle('kb-phone-fullscreen', active);
  if (active) {
    document.body.classList.add('kb-phone-fs-open');
  } else {
    if (!document.querySelector('.kb-phone-fullscreen')) {
      document.body.classList.remove('kb-phone-fs-open');
    }
  }
}

function exitPhonePresenter() {
  _presenting = false;
  clearPresenterTimer();
  exitPresenterFullscreen();
  const pres = document.getElementById('docapp-presenter');
  pres?.classList.remove('kb-phone-fullscreen');
  if (!document.querySelector('.kb-phone-fullscreen')) {
    document.body.classList.remove('kb-phone-fs-open');
  }
}

function openDocsNewSheet() {
  const items = [
    {
      id: 'doc-new-doc',
      label: t('docapp.new_doc', 'New Document'),
      subtitle: t('docapp.tpl_meeting_notes_title', 'Meeting Notes'),
      iconHref: '#i-docs',
      onClick: () => startCreate('doc'),
    },
    {
      id: 'doc-new-sheet',
      label: t('docapp.new_sheet', 'New Spreadsheet'),
      subtitle: t('docapp.tpl_household_budget_title', 'Household Budget'),
      iconHref: '#i-grid',
      onClick: () => startCreate('sheet'),
    },
    {
      id: 'doc-new-deck',
      label: t('docapp.new_deck', 'New Presentation'),
      subtitle: t('docapp.tpl_project_update_title', 'Project Update'),
      iconHref: '#i-screen',
      onClick: () => startCreate('deck'),
    },
  ];
  void import('../../mobile-sheet.js').then(({ openMobileSheet }) => {
    openMobileSheet({ title: t('docapp.new_btn', 'New'), items });
  });
}

function syncPhoneHeader() {
  const ps = /** @type {any} */ (globalThis).kibotoPhoneShell;
  const win = document.getElementById(WIN_ID);
  if (!ps?.setHeader || !isPhoneShell() || !win || !win.classList.contains('open')) return;
  if (_presenting) {
    clearPhoneHeader();
    return;
  }
  if (_view === 'editor' && _doc) {
    const isDeck = _doc.kind === 'deck';
    ps.setHeader({
      pageId: WIN_ID,
      title: plainDocName(_doc.name),
      onBack: () => /** @type {any} */ (win).pageBack?.(),
      primaryAction: isDeck
        ? {
            label: t('docapp.present_btn', 'Present'),
            onClick: () => {
              _presenting = true;
              startPresenterTimer();
              renderAll();
            },
          }
        : _doc.writable && _dirty
          ? { label: t('common.save', 'Save'), onClick: () => void saveActiveDoc(false) }
          : null,
      actions: [
        {
          id: 'doc-inspector',
          iconHref: '#i-sliders',
          ariaLabel: t('docapp.inspector_btn', 'Inspector'),
          onClick: () => {
            _inspectorOpen = !_inspectorOpen;
            renderAll();
          },
        },
      ],
    });
    return;
  }
  const hasOverlay = Boolean(_drawerOpen || _createForm || _pickerOpen);
  ps.setHeader({
    pageId: WIN_ID,
    title: appTitle(),
    onBack: hasOverlay ? () => /** @type {any} */ (win).pageBack?.() : null,
    primaryAction: {
      label: `+ ${t('docapp.new_btn', 'New')}`,
      onClick: () => openDocsNewSheet(),
    },
    actions: [],
  });
}

function hideWindow(win, how) {
  exitPhonePresenter();
  clearPhoneHeader();
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const d = dm();
  if (!d) return;
  if (how === 'close') d.unregister?.(DOCK_ID);
  else d.minimize?.(DOCK_ID);
}

/**
 * Closes the Docs window, prompting via showDangerConfirm if there are unsaved changes.
 * @param {boolean} [force]
 */
export function closeDocsApp(force = false) {
  const win = document.getElementById(WIN_ID);
  if (!win) {
    resetState();
    return;
  }
  if (!force && _dirty && _doc) {
    showDangerConfirm(
      t('docapp.unsaved_title', 'Discard unsaved changes?'),
      t('docapp.unsaved_msg', 'You have unsaved edits in "{name}". Continue without saving?', { name: _doc.name }),
      () => {
        if (_doc) clearStoredDraft(_doc.path);
        closeDocsApp(true);
      },
      () => {},
      { okText: t('docapp.discard_btn', 'Discard') }
    );
    return;
  }
  if (_doc && (!_dirty || force)) clearStoredDraft(_doc.path);
  resetState();
  hideWindow(win, 'close');
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;

  win = document.createElement('div');
  win.id = WIN_ID;
  win.className = 'os-window docs-window';
  win.setAttribute('role', 'dialog');
  win.setAttribute('aria-label', appTitle());
  win.setAttribute('data-phone-head', '1');
  win.innerHTML = html`
    <div class="os-window-header">
      <div class="os-window-title">
        <svg class="ic docapp-ic" aria-hidden="true"><use href="${ICON}"></use></svg>
        <span id="docapp-win-title">${appTitle()}</span>
      </div>
      <div class="os-window-controls">
        <button
          type="button"
          class="win-btn min-btn"
          data-docapp-win="min"
          aria-label="${t('window.minimize', 'Minimize')}"
          title="${t('window.minimize', 'Minimize')}"
        ></button>
        <button
          type="button"
          class="win-btn max-btn"
          data-docapp-win="max"
          aria-label="${t('ui.maximize', 'Maximize')}"
          title="${t('ui.maximize', 'Maximize')}"
        ></button>
        <button
          type="button"
          class="win-btn close-btn"
          data-docapp-win="close"
          aria-label="${t('diagnostics.close_btn', 'Close')}"
          title="${t('diagnostics.close_btn', 'Close')}"
        ></button>
      </div>
    </div>
    <div class="docapp-shell" id="docapp-shell"></div>
  `;
  document.body.appendChild(win);

  const header = win.querySelector('.os-window-header');
  if (header) makeDraggable(win, /** @type {HTMLElement} */ (header), DOCK_ID);
  pageBackByButton(win, '[data-docapp-act="home"]', () => {
    if (_presenting) {
      exitPhonePresenter();
      renderAll();
      return true;
    }
    if (_drawerOpen) {
      _drawerOpen = false;
      renderAll();
      return true;
    }
    if (_createForm) {
      _createForm = null;
      renderAll();
      return true;
    }
    if (_pickerOpen) {
      _pickerOpen = false;
      renderAll();
      return true;
    }
    if (_inspectorOpen) {
      _inspectorOpen = false;
      renderAll();
      return true;
    }
    if (_versionsOpen) {
      _versionsOpen = false;
      renderAll();
      return true;
    }
    if (_findOpen) {
      _findOpen = false;
      renderAll();
      return true;
    }
    if (_renameOpen) {
      _renameOpen = false;
      renderAll();
      return true;
    }
    if (_saveAsOpen) {
      _saveAsOpen = false;
      renderAll();
      return true;
    }
    if (_view === 'editor') {
      goHome();
      return true;
    }
    return false;
  });
  bindEvents(win);
  return win;
}

function showWindow() {
  const win = ensureWindow();
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  const d = dm();
  if (d) {
    d.register(DOCK_ID, win, ICON, appTitle(), false);
    if (d.windows?.[DOCK_ID]) {
      d.windows[DOCK_ID].onClose = () => closeDocsApp(true);
    }
    d.restore(DOCK_ID);
  }
  bindDocsBeforeUnload();
  bringToFront(win);
  syncPhoneHeader();
  return win;
}

function loadDocIntoState(payload) {
  clearPresenterTimer();
  clearDraftTimer();
  clearInputTimers();
  _doc = payload;
  _editSeq = 0;
  const loadedParent = parentFolderLabel(payload?.path || '');
  if (loadedParent) _lastFolder = loadedParent;
  _view = 'editor';
  _dirty = false;
  _conflict = false;
  _errorMsg = '';
  _asleepPath = '';
  _asleepSnap = null;
  _officeImport = null;
  _importWarnings = [];
  _versionsOpen = false;
  _versions = [];
  _versionsCanCopy = false;
  _versionsCanReplace = false;
  _presenting = false;
  _presElapsedSec = 0;
  _presTimerPaused = false;
  _newMenuOpen = false;
  _drawerOpen = false;
  _sidebarCollapsed = true;
  _inspectorOpen = false;
  _findOpen = false;
  _findQuery = '';
  _replaceQuery = '';
  _findMatchIdx = 0;
  _renameOpen = false;
  _renameValue = payload.name || '';
  _saveAsOpen = false;
  _saveAsName = payload.name || '';
  _saveAsFolder = parentFolderLabel(payload.path);
  _sheetTabRenameIdx = null;
  _sheetTabRenameVal = '';
  _undoStack = [];
  _redoStack = [];
  _lastTypingSnapAt = 0;
  _pendingDraft = null;

  if (payload.kind === 'sheet') {
    const rawSheets = payload.sheet?.sheets;
    if (Array.isArray(rawSheets) && rawSheets.length) {
      _sheets = cloneSheets(rawSheets);
      _activeSheetIdx = Math.max(0, Math.min(Number(payload.sheet?.active_sheet) || 0, _sheets.length - 1));
    } else {
      const rawRows = payload.sheet?.rows;
      const rows =
        Array.isArray(rawRows) && rawRows.length
          ? rawRows.map((r) => (Array.isArray(r) ? r.map((c) => String(c ?? '')) : ['']))
          : Array.from({ length: 10 }, () => Array.from({ length: 6 }, () => ''));
      _sheets = [{ name: 'Sheet 1', rows, freeze_header: false, formats: {} }];
      _activeSheetIdx = 0;
    }
    _sheetRows = _sheets[_activeSheetIdx].rows;
    _selRow = 0;
    _selCol = 0;
    _editingCell = false;
  } else if (payload.kind === 'deck') {
    const rawSlides = payload.slides;
    _slides = Array.isArray(rawSlides) && rawSlides.length ? rawSlides.slice() : splitDeckSlides(payload.content);
    _slideIdx = 0;
    _deckTheme =
      payload.deck_theme && DECK_THEMES.includes(payload.deck_theme)
        ? payload.deck_theme
        : extractDeckTheme(payload.content);
    _notesOpen = false;
  }

  // Check for recoverable session draft
  if (payload.writable) {
    const stored = readStoredDraft(payload.path);
    if (stored && draftDiffersFromLoaded(stored)) {
      _pendingDraft = stored;
    }
  }
}

async function ensureTemplatesLoaded() {
  if (_templatesLoaded) return;
  _templatesLoaded = true;
  try {
    const res = await api.get('/api/docs/templates');
    if (Array.isArray(res?.items) && res.items.length) {
      _templates = res.items;
      return;
    }
  } catch {
    // Fallback to static defaults when endpoint unavailable
  }
  _templates = FALLBACK_TEMPLATES.slice();
}

let _homeSeq = 0;

function applyHomeSnapshot(snap) {
  if (!snap || typeof snap !== 'object') return false;
  const rawItems = Array.isArray(snap.recent?.items)
    ? snap.recent.items
    : Array.isArray(snap.recent)
      ? snap.recent
      : null;
  if (rawItems) _recent = rawItems;
  const eng =
    snap.status?.engine && typeof snap.status.engine === 'object'
      ? snap.status.engine
      : snap.engine && typeof snap.engine === 'object'
        ? snap.engine
        : null;
  if (eng) _engine = eng;
  if (snap.status && typeof snap.status.default_folder === 'string' && snap.status.default_folder.trim()) {
    _defaultFolder = snap.status.default_folder.trim();
  }
  return Boolean(rawItems || eng);
}

async function fetchHomeData() {
  const seq = ++_homeSeq;
  const cached = readSwr('docs:home');
  const hadCached = Boolean(cached?.data && applyHomeSnapshot(cached.data));
  const prevSnap = hadCached
    ? structuredClone({ recent: _recent, engine: _engine, defaultFolder: _defaultFolder })
    : null;
  _loading = !hadCached;
  if (hadCached) _errorMsg = '';
  renderAll();
  let unchanged = false;
  try {
    /** @type {any} */
    let recentErr = null;
    /** @type {any} */
    let statusErr = null;
    const recentP = api.get('/api/docs/recent').then(
      (res) => ({ ok: true, res, err: null }),
      (err) => {
        recentErr = err;
        return { ok: false, res: null, err };
      }
    );
    const statusP = api.get('/api/docs/status').then(
      (res) => ({ ok: true, res, err: null }),
      (err) => {
        statusErr = err;
        return { ok: false, res: null, err };
      }
    );
    void recentP.then((out) => {
      if (!out.ok || seq !== _homeSeq || !isOpen() || _view !== 'home' || !_loading) return;
      _recent = Array.isArray(out.res?.items) ? out.res.items : [];
      _loading = false;
      renderAll();
    });
    const [recentOut, statusOut] = await Promise.all([recentP, statusP]);
    if (seq !== _homeSeq || !isOpen()) return;
    const authErr = [recentErr, statusErr].find((e) => e && (e.status === 401 || e.status === 403));
    if (authErr) {
      _recent = [];
      _engine = null;
      _errorMsg = (authErr && authErr.message) || t('docapp.load_failed', 'Could not load Docs home.');
      return;
    }
    if (!recentOut.ok) {
      if (!hadCached) _recent = [];
      _errorMsg = (recentErr && recentErr.message) || t('docapp.load_failed', 'Could not load Docs home.');
      return;
    }
    const recentRes = recentOut.res;
    const statusRes = statusOut.ok ? statusOut.res : null;
    const nextRecent = Array.isArray(recentRes?.items) ? recentRes.items : [];
    let engineRes = statusRes && statusRes.engine && typeof statusRes.engine === 'object' ? statusRes.engine : null;
    if (!engineRes && (statusOut.ok || !hadCached)) {
      engineRes = await api.get('/api/docs/engine').catch(() => null);
      if (seq !== _homeSeq || !isOpen()) return;
    }
    const nextEngine =
      engineRes && typeof engineRes === 'object' ? engineRes : !statusOut.ok && hadCached ? _engine : null;
    const nextFolder =
      statusRes && typeof statusRes.default_folder === 'string' && statusRes.default_folder.trim()
        ? statusRes.default_folder.trim()
        : _defaultFolder;
    if (statusOut.ok) {
      writeSwr('docs:home', { recent: recentRes, status: statusRes, engine: nextEngine });
    }
    unchanged = Boolean(
      prevSnap &&
      !_loading &&
      !_errorMsg &&
      isSwrSame(prevSnap, { recent: nextRecent, engine: nextEngine, defaultFolder: nextFolder })
    );
    _recent = nextRecent;
    _engine = nextEngine;
    _defaultFolder = nextFolder;
    if (!statusOut.ok && statusErr) {
      _errorMsg = (statusErr && statusErr.message) || t('docapp.load_failed', 'Could not load Docs home.');
    } else {
      _errorMsg = '';
    }
  } catch (err) {
    if (seq !== _homeSeq || !isOpen()) return;
    if (err?.status === 401 || err?.status === 403 || !hadCached) {
      _recent = [];
      if (err?.status === 401 || err?.status === 403) _engine = null;
    }
    _errorMsg = (err && err.message) || t('docapp.load_failed', 'Could not load Docs home.');
  } finally {
    const wasLoading = _loading;
    _loading = false;
    if (seq === _homeSeq && isOpen() && _view === 'home' && (wasLoading || !unchanged)) {
      renderAll();
    }
  }
}

async function openFilePath(path, opts = {}) {
  if (!path) return;
  if (isOfficeImportName(path)) {
    const info = officeImportInfo(path);
    _officeImport = {
      ...info,
      busy: false,
      conflict: false,
      asleep: false,
      error: '',
    };
    _doc = null;
    _view = 'home';
    _dirty = false;
    _conflict = false;
    _errorMsg = '';
    _asleepPath = '';
    _asleepSnap = null;
    _importWarnings = [];
    _createForm = null;
    _pickerOpen = false;
    _drawerOpen = false;
    renderAll();
    return;
  }
  const noWake = Boolean(opts?.noWake);
  const rv = opts?.restoreView && typeof opts.restoreView === 'object' ? opts.restoreView : null;
  _loading = true;
  _errorMsg = '';
  _asleepPath = '';
  _asleepSnap = null;
  renderAll();
  try {
    const res = await api.get(`/api/docs/open?path=${encodeURIComponent(path)}${noWake ? '&no_wake=1' : ''}`);
    if (!isOpen()) return;
    loadDocIntoState(res);
    if (rv) {
      if (rv.docMode === 'edit' || rv.docMode === 'split' || rv.docMode === 'preview') _docMode = rv.docMode;
      if (_doc?.kind === 'sheet' && _sheets.length) {
        if (Number.isInteger(rv.sheetIdx) && rv.sheetIdx >= 0 && rv.sheetIdx < _sheets.length) {
          _activeSheetIdx = rv.sheetIdx;
          _sheetRows = _sheets[_activeSheetIdx].rows;
        }
        if (rv.cell && typeof rv.cell === 'object') {
          if (Number.isInteger(rv.cell.r) && rv.cell.r >= 0) _selRow = rv.cell.r;
          if (Number.isInteger(rv.cell.c) && rv.cell.c >= 0) _selCol = rv.cell.c;
        }
      } else if (
        _doc?.kind === 'deck' &&
        Number.isInteger(rv.slideIdx) &&
        rv.slideIdx >= 0 &&
        rv.slideIdx < _slides.length
      ) {
        _slideIdx = rv.slideIdx;
      }
    }
  } catch (err) {
    if (!isOpen()) return;
    if (err?.status === 409 && (err?.error === 'drive_asleep' || err?.asleep)) {
      _asleepPath = path;
      _asleepSnap = rv;
      _errorMsg = '';
    } else {
      _errorMsg = (err && err.message) || t('docapp.open_failed', 'Could not open document.');
    }
  } finally {
    _loading = false;
    if (isOpen()) {
      renderAll();
      if (rv && Number.isFinite(rv.sc) && rv.sc > 0) {
        const mainEl = document.getElementById('docapp-main');
        if (mainEl) mainEl.scrollTop = rv.sc;
      }
    }
  }
}

/**
 * Imports an existing Office file from a share path via POST /api/docs/import-path.
 * @param {{ overwrite?: boolean, noWake?: boolean }} [opts]
 */
async function submitOfficeImportPath(opts = {}) {
  if (!_officeImport || _officeImport.busy || !canCreateDocs()) return;
  const overwrite = Boolean(opts.overwrite);
  const noWake = Boolean(opts.noWake);
  _officeImport.busy = true;
  _officeImport.error = '';
  _officeImport.conflict = false;
  _officeImport.asleep = false;
  renderAll();
  try {
    const body = {
      source_path: _officeImport.sourcePath,
      target_name: _officeImport.targetName.trim() || undefined,
      overwrite,
      no_wake: noWake,
    };
    const res = await api.post('/api/docs/import-path', body);
    if (!isOpen()) return;
    const warnings = Array.isArray(res?.warnings) ? res.warnings.filter(Boolean).map(String) : [];
    loadDocIntoState(res);
    _importWarnings = warnings;
    showToast(t('docapp.import_office_toast', 'Imported {name}', { name: res.name }), 'success');
  } catch (err) {
    if (!isOpen() || !_officeImport) return;
    const e = /** @type {any} */ (err);
    if (e?.status === 409 && (e?.error === 'drive_asleep' || e?.asleep)) {
      _officeImport.asleep = true;
    } else if (e?.status === 409 && !overwrite) {
      _officeImport.conflict = true;
    } else {
      _officeImport.error = (e && e.message) || t('docapp.import_office_failed', 'Could not import Office file.');
    }
  } finally {
    if (_officeImport) _officeImport.busy = false;
    if (isOpen()) renderAll();
  }
}

/**
 * Ensures a writable destination folder exists for drag-and-drop / file-picker Office uploads.
 * @returns {Promise<string>}
 */
async function resolveImportFolder() {
  const existing = resolveDefaultFolder();
  if (existing) return existing;
  try {
    const res = await api.get('/api/fs/roots');
    const first =
      res?.home?.path ||
      (Array.isArray(res?.household) && res.household[0]?.path) ||
      (Array.isArray(res?.shared) && res.shared[0]?.path) ||
      (Array.isArray(res?.pools) && res.pools[0]?.path) ||
      (Array.isArray(res?.roots) && res.roots[0]) ||
      '';
    if (first) {
      _lastFolder = String(first);
      return _lastFolder;
    }
  } catch {
    // Fall through to empty string
  }
  return '';
}

/**
 * Uploads an Office file via multipart POST /api/docs/import and opens the converted native file.
 * @param {File} file
 * @param {{ overwrite?: boolean }} [opts]
 */
async function uploadOfficeFile(file, opts = {}) {
  if (!file || _officeUploading || !canCreateDocs()) return;
  if (!isOfficeImportName(file.name)) {
    showToast(
      t('docapp.import_office_unsupported', 'Select a .docx, .xlsx, .pptx, .odt, .ods, or .odp file.'),
      'error'
    );
    return;
  }
  if (Number(file.size || 0) > MAX_OFFICE_IMPORT_BYTES) {
    _errorMsg = t('docapp.import_office_too_large', 'Office file exceeds the 25 MB limit.');
    renderAll();
    return;
  }
  const folder = await resolveImportFolder();
  if (!folder) {
    _errorMsg = t('docapp.import_office_no_folder', 'Choose a destination folder first.');
    renderAll();
    return;
  }
  const overwrite = Boolean(opts.overwrite);
  const fd = new FormData();
  fd.append('folder', folder);
  if (overwrite) fd.append('overwrite', '1');
  fd.append('file', file, file.name);
  _officeUploading = true;
  _errorMsg = '';
  renderAll();
  try {
    const res = await api.post('/api/docs/import', fd);
    if (!isOpen()) return;
    const warnings = Array.isArray(res?.warnings) ? res.warnings.filter(Boolean).map(String) : [];
    loadDocIntoState(res);
    _importWarnings = warnings;
    showToast(t('docapp.import_office_toast', 'Imported {name}', { name: res.name }), 'success');
  } catch (err) {
    if (!isOpen()) return;
    const e = /** @type {any} */ (err);
    if (e?.status === 409 && !overwrite) {
      _officeUploading = false;
      renderAll();
      showDangerConfirm(
        t('docapp.import_office_overwrite_title', 'Overwrite existing file?'),
        t(
          'docapp.import_office_overwrite_msg',
          'A native copy of "{name}" already exists in this folder. Replace it?',
          { name: file.name }
        ),
        () => void uploadOfficeFile(file, { overwrite: true }),
        () => {},
        { okText: t('docapp.overwrite', 'Overwrite') }
      );
      return;
    }
    _errorMsg = (e && e.message) || t('docapp.import_office_failed', 'Could not import Office file.');
  } finally {
    _officeUploading = false;
    if (isOpen()) renderAll();
  }
}

async function saveActiveDoc(force = false) {
  if (!_doc || _saving || !_doc.writable) return;
  const seqAtStart = _editSeq;
  const pathAtStart = _doc.path;
  _saving = true;
  _errorMsg = '';
  renderAll();
  let needsFollowUp = false;
  try {
    let body;
    if (_doc.kind === 'sheet') {
      const cur = activeSheet();
      body = isMultiSheetBook()
        ? {
            path: _doc.path,
            rows: cur.rows,
            sheets: _sheets,
            active_sheet: _activeSheetIdx,
            expected_etag: _doc.etag,
            force,
          }
        : {
            path: _doc.path,
            rows: cur.rows,
            expected_etag: _doc.etag,
            force,
          };
    } else {
      body = {
        path: _doc.path,
        content: _doc.kind === 'deck' ? joinDeckSlides(_slides, _deckTheme) : _doc.content,
        expected_etag: _doc.etag,
        force,
      };
    }
    const saved = await api.put('/api/docs/save', body);
    if (!isOpen() || !_doc || _doc.path !== pathAtStart) return;
    if (_editSeq === seqAtStart) {
      clearStoredDraft(_doc.path);
      _doc = saved;
      if (saved.kind === 'sheet' && saved.sheet) {
        if (Array.isArray(saved.sheet.sheets) && saved.sheet.sheets.length) {
          _sheets = cloneSheets(saved.sheet.sheets);
          _activeSheetIdx = Math.max(0, Math.min(Number(saved.sheet.active_sheet) || 0, _sheets.length - 1));
        } else if (Array.isArray(saved.sheet.rows)) {
          _sheets = [
            { name: 'Sheet 1', rows: saved.sheet.rows.map((r) => r.slice()), freeze_header: false, formats: {} },
          ];
          _activeSheetIdx = 0;
        }
        _sheetRows = _sheets[_activeSheetIdx].rows;
      } else if (saved.kind === 'deck' && Array.isArray(saved.slides)) {
        _slides = saved.slides.slice();
        _slideIdx = Math.min(_slideIdx, Math.max(0, _slides.length - 1));
        _deckTheme = saved.deck_theme || _deckTheme;
      }
      _dirty = false;
      _conflict = false;
      _pendingDraft = null;
      showToast(t('docapp.saved_toast', 'Saved {name}', { name: saved.name }), 'success');
    } else {
      // User typed while PUT was in flight: preserve live buffer, adopt fresh ETag, and re-queue save.
      _doc = {
        ..._doc,
        etag: saved.etag,
        mtime_ns: saved.mtime_ns,
        size: saved.size,
        versions_count: saved.versions_count,
      };
      _dirty = true;
      _conflict = false;
      needsFollowUp = true;
    }
  } catch (err) {
    if (!isOpen()) return;
    if (err instanceof ApiError && err.status === 409) {
      _conflict = true;
      _errorMsg = t('docapp.conflict_msg', 'This file changed on disk since you opened it.');
    } else {
      _errorMsg = (err && err.message) || t('docapp.save_failed', 'Could not save document.');
    }
  } finally {
    _saving = false;
    if (isOpen()) {
      if (needsFollowUp && _dirty && _doc?.writable) {
        void saveActiveDoc(false);
      } else {
        renderAll();
      }
    }
  }
}

/**
 * Creates a starter document from a template in 1 click inside the user's Documents / last-used folder.
 * Falls back to the Create form if no default folder is known yet.
 * @param {'doc' | 'sheet' | 'deck'} kind
 * @param {string} templateId
 * @param {string} defaultBaseName
 */
async function quickCreateFromTemplate(kind, templateId, defaultBaseName) {
  if (!canCreateDocs() || _saving) return;
  const folder = resolveDefaultFolder();
  if (!folder) {
    startCreate(kind);
    if (_createForm) {
      _createForm.templateId = templateId;
      _createForm.blank = templateId === 'blank';
      renderAll();
    }
    return;
  }
  const formatHint = kind === 'sheet' ? 'ksheet' : kind === 'deck' ? 'kdeck' : 'kdoc';
  const createNow = async () => {
    _saving = true;
    _errorMsg = '';
    renderAll();
    try {
      /** @type {Record<string, any>} */
      const reqBody = {
        folder,
        name: defaultBaseName,
        kind,
        format_hint: formatHint,
        blank: templateId === 'blank',
      };
      if (templateId) reqBody.template_id = templateId;
      let created;
      try {
        created = await api.post('/api/docs/create', reqBody);
      } catch (err) {
        if (err && err.status === 409) {
          const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14);
          created = await api.post('/api/docs/create', { ...reqBody, name: `${defaultBaseName}-${stamp}` });
        } else {
          throw err;
        }
      }
      if (!isOpen()) return;
      _createForm = null;
      _pickerOpen = false;
      _lastFolder = folder;
      loadDocIntoState(created);
      showToast(t('docapp.created_toast', 'Created {name}', { name: created.name }), 'success');
    } catch (err) {
      if (!isOpen()) return;
      _errorMsg = (err && err.message) || t('docapp.create_failed', 'Could not create document.');
    } finally {
      _saving = false;
      if (isOpen()) renderAll();
    }
  };
  if (_view !== 'home') confirmDiscardIfDirty(() => void createNow());
  else await createNow();
}

async function submitCreateForm() {
  if (!_createForm || _saving) return;
  const folder = _createForm.folder.trim();
  const name = _createForm.name.trim();
  if (!folder || !name) {
    _errorMsg = t('docapp.create_missing', 'Enter both a folder path and a document name.');
    renderAll();
    return;
  }
  _saving = true;
  _errorMsg = '';
  renderAll();
  try {
    /** @type {Record<string, any>} */
    const reqBody = {
      folder,
      name,
      kind: _createForm.kind,
      format_hint: _createForm.formatHint,
      blank: _createForm.templateId === 'blank' || _createForm.blank,
    };
    if (_createForm.templateId) {
      reqBody.template_id = _createForm.templateId;
    }
    const created = await api.post('/api/docs/create', reqBody);
    if (!isOpen()) return;
    _createForm = null;
    _pickerOpen = false;
    loadDocIntoState(created);
    showToast(t('docapp.created_toast', 'Created {name}', { name: created.name }), 'success');
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('docapp.create_failed', 'Could not create document.');
  } finally {
    _saving = false;
    if (isOpen()) renderAll();
  }
}

async function submitRename() {
  if (!_doc || !_doc.writable || _saving) return;
  const nextName = _renameValue.trim();
  if (!nextName) return;
  _saving = true;
  _errorMsg = '';
  renderAll();
  try {
    const oldPath = _doc.path;
    const renamed = await api.post('/api/docs/rename', {
      path: oldPath,
      new_name: nextName,
    });
    if (!isOpen()) return;
    clearStoredDraft(oldPath);
    const wasDirty = _dirty;
    _doc = {
      ...renamed,
      content: _doc.kind === 'doc' && wasDirty ? _doc.content : renamed.content,
    };
    _renameOpen = false;
    _renameValue = renamed.name;
    _saveAsName = renamed.name;
    _saveAsFolder = parentFolderLabel(renamed.path);
    if (wasDirty) scheduleDraftSave();
    showToast(t('docapp.renamed_toast', 'Renamed to {name}', { name: renamed.name }), 'success');
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('docapp.rename_failed', 'Could not rename document.');
  } finally {
    _saving = false;
    if (isOpen()) renderAll();
  }
}

async function submitSaveAs(overwrite = false) {
  if (!_doc || _saving) return;
  const folder = _saveAsFolder.trim();
  const name = _saveAsName.trim();
  if (!folder || !name) {
    _errorMsg = t('docapp.create_missing', 'Enter both a folder path and a document name.');
    renderAll();
    return;
  }
  _saving = true;
  _errorMsg = '';
  renderAll();
  try {
    /** @type {Record<string, any>} */
    const body = {
      folder,
      name,
      kind: _doc.kind,
      overwrite,
    };
    if (_doc.kind === 'sheet') {
      const cur = activeSheet();
      body.rows = cur.rows;
      if (name.toLowerCase().endsWith('.ksheet.json') || !/\.(csv|tsv)$/i.test(name)) {
        body.sheets = _sheets;
        body.active_sheet = _activeSheetIdx;
      }
    } else {
      body.content = _doc.kind === 'deck' ? joinDeckSlides(_slides, _deckTheme) : _doc.content;
    }
    const saved = await api.post('/api/docs/save-as', body);
    if (!isOpen()) return;
    clearStoredDraft(_doc.path);
    loadDocIntoState(saved);
    showToast(t('docapp.saved_as_toast', 'Saved copy as {name}', { name: saved.name }), 'success');
  } catch (err) {
    if (!isOpen()) return;
    if (err instanceof ApiError && err.status === 409 && !overwrite) {
      _saving = false;
      renderAll();
      showDangerConfirm(
        t('docapp.save_as_overwrite_title', 'Overwrite existing file?'),
        t(
          'docapp.save_as_overwrite_msg',
          '"{name}" already exists in this folder. Replace it with the current document?',
          { name }
        ),
        () => void submitSaveAs(true),
        () => {},
        { okText: t('docapp.overwrite', 'Overwrite') }
      );
      return;
    }
    _errorMsg = (err && err.message) || t('docapp.save_as_failed', 'Could not save a copy.');
  } finally {
    _saving = false;
    if (isOpen()) renderAll();
  }
}

async function removeRecentEntry(path) {
  if (!path) return;
  try {
    await api.delete(`/api/docs/recent?path=${encodeURIComponent(path)}`);
    if (!isOpen()) return;
    _recent = _recent.filter((item) => item.path !== path);
    renderAll();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('docapp.load_failed', 'Could not load Docs home.');
    renderAll();
  }
}

/** @param {'open' | 'folder' | 'saveas'} [purpose] */
async function openFilesPicker(purpose = 'open') {
  _pickerOpen = true;
  _pickerPurpose = purpose;
  _pickerLoading = true;
  _drawerOpen = false;
  _errorMsg = '';
  renderAll();
  try {
    if (!_pickerRoots.length) {
      const res = await api.get('/api/fs/roots');
      /** @type {Array<{ name: string, path: string }>} */
      const roots = [];
      const addRoot = (entry) => {
        if (!entry || !entry.path) return;
        const p = String(entry.path);
        if (entry.icon === 'trash' || p.includes('.RecycleBin')) return;
        if (!roots.some((x) => x.path === p)) {
          roots.push({ name: String(entry.name || p), path: p });
        }
      };
      addRoot(res?.home);
      for (const list of [res?.household, res?.shared, res?.pools, res?.remotes, res?.special]) {
        if (Array.isArray(list)) {
          for (const r of list) addRoot(r);
        }
      }
      addRoot(res?.array);
      if (!roots.length && Array.isArray(res?.roots)) {
        for (const p of res.roots) addRoot({ name: p, path: p });
      }
      _pickerRoots = roots;
    }
    if (_pickerPath) {
      await browsePickerPath(_pickerPath);
    } else {
      _pickerLoading = false;
      renderAll();
    }
  } catch (err) {
    _pickerLoading = false;
    _errorMsg = (err && err.message) || t('docapp.picker_failed', 'Could not list folders.');
    renderAll();
  }
}

async function browsePickerPath(path) {
  _pickerOpen = true;
  _pickerPath = path;
  _pickerLoading = true;
  _drawerOpen = false;
  renderAll();
  try {
    const res = await api.get(`/api/browse?path=${encodeURIComponent(path)}`);
    if (!isOpen()) return;
    const rawItems = Array.isArray(res?.dirs)
      ? res.dirs
      : Array.isArray(res?.items)
        ? res.items
        : Array.isArray(res?.entries)
          ? res.entries
          : [];
    _pickerEntries = rawItems
      .filter((it) => {
        const name = String(it?.name || '');
        const p = String(it?.path || '');
        return name && name !== '..' && name !== '.RecycleBin' && !p.includes('.RecycleBin');
      })
      .map((it) => ({
        name: String(it.name || ''),
        path: String(it.path || ''),
        is_dir: Boolean(it.is_dir || it.type === 'dir' || it.type === 'directory'),
        size: typeof it.size === 'number' ? it.size : 0,
      }));
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('docapp.picker_failed', 'Could not list folders.');
  } finally {
    _pickerLoading = false;
    if (isOpen()) renderAll();
  }
}

async function exportActiveSheetCsv() {
  if (!_doc || _doc.kind !== 'sheet') return;
  try {
    const cur = activeSheet();
    const evaluated = evaluateActiveSheet();
    const exportRows = evaluated.map((r) => r.map((c) => c.display));
    /** @type {Record<string, any>} */
    const body = {
      name: _doc.name,
      rows: exportRows,
      delimiter: ',',
    };
    if (isMultiSheetBook() && _sheets.length > 1) {
      body.sheet_name = cur.name;
    }
    const res = await api.post('/api/docs/export-csv', body);
    const blob = new Blob([res.csv || ''], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = res.filename || 'spreadsheet.csv';
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    showToast(t('docapp.exported_csv', 'Exported {name}', { name: res.filename || 'spreadsheet.csv' }), 'success');
  } catch (err) {
    _errorMsg = (err && err.message) || t('docapp.export_failed', 'Could not export CSV.');
    renderAll();
  }
}

function exportActiveDocHtml() {
  if (!_doc || _doc.kind !== 'doc') return;
  const bodyHtml = renderDocMarkdown(_doc.content, { readOnly: true });
  const title = escapeHtml(_doc.name);
  const lang = escapeHtml(activeLangCode());
  const docHtml = `${'<' + '!doctype html>'}
<html lang="${lang}">
<head><meta charset="utf-8"><title>${title}</title>
<style>:root{color-scheme:light dark;}body{font-family:system-ui,-apple-system,sans-serif;max-width:780px;margin:40px auto;padding:0 20px;line-height:1.65;}table{border-collapse:collapse;width:100%;}th,td{border:1px solid color-mix(in srgb,currentColor 20%,transparent);padding:6px 10px;text-align:left;}pre{background:color-mix(in srgb,currentColor 6%,transparent);padding:12px;overflow:auto;border-radius:6px;}code{background:color-mix(in srgb,currentColor 8%,transparent);padding:1px 4px;border-radius:4px;}blockquote{margin:16px 0;padding:8px 16px;border-left:3px solid color-mix(in srgb,currentColor 35%,transparent);opacity:0.9;}.docapp-callout{margin:16px 0;padding:12px 16px;border-left:4px solid currentColor;border-radius:6px;background:color-mix(in srgb,currentColor 6%,transparent);}.docapp-callout-title{font-weight:700;margin-bottom:4px;}.docapp-cols{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px;margin:16px 0;}.docapp-col{min-width:0;}.docapp-task-list{list-style:none;padding-left:0;}.docapp-task-item{display:flex;align-items:center;gap:8px;margin:4px 0;}.docapp-md-img{max-width:100%;height:auto;border-radius:6px;}@media(max-width:640px){.docapp-cols{grid-template-columns:1fr;}}</style>
</head>
<body>${bodyHtml}</body>
</html>`;
  const blob = new Blob([docHtml], { type: 'text/html;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${_doc.name.replace(/\.(kdoc\.md|md|markdown|txt)$/i, '')}.html`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  showToast(t('docapp.exported_html', 'Exported HTML document'), 'success');
}

function printActiveDoc() {
  if (!_doc || _doc.kind !== 'doc') return;
  cleanupPrintRoot();
  const root = document.createElement('div');
  root.id = 'docapp-print-root';
  root.className = 'docapp-print-root docapp-prose';
  root.innerHTML = renderDocMarkdown(_doc.content, { readOnly: true });
  document.body.appendChild(root);
  document.body.classList.add('docapp-printing');

  /** @type {ReturnType<typeof setTimeout> | null} */
  let fallbackTimer = null;
  const onAfterPrint = () => {
    if (fallbackTimer !== null) {
      clearTimeout(fallbackTimer);
      fallbackTimer = null;
    }
    window.removeEventListener('afterprint', onAfterPrint);
    _printCleanup = null;
    document.body.classList.remove('docapp-printing');
    root.remove();
  };
  fallbackTimer = setTimeout(onAfterPrint, 60000);
  _printCleanup = () => {
    if (fallbackTimer !== null) {
      clearTimeout(fallbackTimer);
      fallbackTimer = null;
    }
    window.removeEventListener('afterprint', onAfterPrint);
  };
  window.addEventListener('afterprint', onAfterPrint, { once: true });
  try {
    window.print?.();
  } catch {
    onAfterPrint();
  }
}

async function loadVersionsList() {
  if (!_doc) return;
  _versionsLoading = true;
  renderAll();
  try {
    const res = await api.get(`/api/fs/versions?path=${encodeURIComponent(_doc.path)}`);
    if (!isOpen()) return;
    _versions = Array.isArray(res?.versions) ? res.versions : [];
    _versionsCanCopy = res?.can_copy === true;
    _versionsCanReplace = res?.can_replace === true;
  } catch (err) {
    if (!isOpen()) return;
    _versions = [];
    _versionsCanCopy = false;
    _versionsCanReplace = false;
    _errorMsg = (err && err.message) || t('docapp.versions_failed', 'Could not load earlier versions.');
  } finally {
    _versionsLoading = false;
    if (isOpen()) renderAll();
  }
}

async function restoreSnapshotVersion(versionId, overwrite) {
  if (!_doc || !versionId) return;
  try {
    const res = await api.post('/api/fs/versions/restore', {
      path: _doc.path,
      version: versionId,
      overwrite,
    });
    if (!isOpen()) return;
    if (overwrite) {
      clearStoredDraft(_doc.path);
      const docName = _doc.name;
      await openFilePath(_doc.path);
      showToast(t('docapp.restore_replace_toast', 'Restored {name} to earlier version', { name: docName }), 'success');
    } else {
      const file = String(res?.path || '')
        .split('/')
        .pop();
      showToast(t('docapp.restore_copy_toast', 'Restored copy as {name}', { name: file || _doc.name }), 'success');
    }
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('docapp.restore_failed', 'Could not restore version.');
    renderAll();
  }
}

async function toggleVersionsDrawer() {
  if (!_doc) return;
  _versionsOpen = !_versionsOpen;
  if (_versionsOpen) {
    _inspectorOpen = true;
    await loadVersionsList();
  } else {
    renderAll();
  }
}

function openEngineInAppCenter() {
  const appId = _engine?.app_center_id || 'office-suite';
  const openMgr = /** @type {any} */ (window).openContainersManager;
  if (typeof openMgr === 'function') {
    openMgr({ view: 'app', id: appId });
  } else {
    KibotoEventBus.emit('app:open', { id: 'containers' });
  }
}

function applyDocFormat(fmt) {
  if (!_doc || _doc.kind !== 'doc' || !_doc.writable) return;
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('docapp-doc-textarea'));
  const text = _doc.content || '';
  const start = ta ? ta.selectionStart : text.length;
  const end = ta ? ta.selectionEnd : text.length;
  const sel = text.slice(start, end);
  let insert;
  if (fmt === 'h1') insert = `\n# ${sel || 'Heading 1'}\n`;
  else if (fmt === 'h2') insert = `\n## ${sel || 'Heading 2'}\n`;
  else if (fmt === 'h3') insert = `\n### ${sel || 'Heading 3'}\n`;
  else if (fmt === 'bold') insert = `**${sel || 'bold text'}**`;
  else if (fmt === 'italic') insert = `*${sel || 'italic text'}*`;
  else if (fmt === 'list') insert = `\n- ${sel || 'List item'}\n`;
  else if (fmt === 'checklist') insert = `\n- [ ] ${sel || 'Task item'}\n`;
  else if (fmt === 'code') insert = `\n\`\`\`\n${sel || 'code'}\n\`\`\`\n`;
  else if (fmt === 'quote') insert = `\n> ${sel || 'Quoted text'}\n`;
  else if (fmt === 'callout') insert = `\n> [!NOTE]\n> ${sel || 'Key detail here.'}\n`;
  else if (fmt === 'table') insert = `\n| Column 1 | Column 2 |\n| --- | --- |\n| Value 1 | Value 2 |\n`;
  else if (fmt === 'link') insert = `[${sel || 'Link text'}](https://example.com)`;
  else return;

  pushUndo();
  _doc.content = text.slice(0, start) + insert + text.slice(end);
  _dirty = true;
  scheduleDraftSave();
  renderAll();
  const nextTa = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('docapp-doc-textarea'));
  if (nextTa) {
    nextTa.focus();
    const pos = start + insert.length;
    nextTa.setSelectionRange(pos, pos);
  }
}

function toggleTaskLine(lineIdx) {
  if (!_doc || _doc.kind !== 'doc' || !_doc.writable) return;
  const lines = String(_doc.content || '')
    .replace(/\r\n?/g, '\n')
    .split('\n');
  if (lineIdx < 0 || lineIdx >= lines.length) return;
  const line = lines[lineIdx];
  const m = /^(\s*[-*+]\s+\[)([ xX])(\]\s+.*)$/.exec(line);
  if (!m) return;
  pushUndo();
  const nextState = m[2].toLowerCase() === 'x' ? ' ' : 'x';
  lines[lineIdx] = `${m[1]}${nextState}${m[3]}`;
  _doc.content = lines.join('\n');
  _dirty = true;
  scheduleDraftSave();
  renderAll();
}

function jumpToHeading(headingId, lineIdx) {
  const targetEl = document.getElementById(headingId);
  if (targetEl) {
    targetEl.scrollIntoView?.({ behavior: 'smooth', block: 'start' });
  }
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('docapp-doc-textarea'));
  if (ta && _doc?.kind === 'doc') {
    const lines = String(_doc.content || '')
      .replace(/\r\n?/g, '\n')
      .split('\n');
    let offset = 0;
    for (let i = 0; i < Math.min(lineIdx, lines.length); i += 1) {
      offset += lines[i].length + 1;
    }
    ta.focus();
    ta.setSelectionRange(offset, offset);
  }
}

// ---- Spreadsheet Power Actions ----

function toggleSelectedCellBold() {
  if (!_doc || _doc.kind !== 'sheet' || !_doc.writable) return;
  const cur = activeSheet();
  const key = `${_selRow}:${_selCol}`;
  pushUndo();
  const prev = cur.formats[key] || {};
  const next = { ...prev, bold: !prev.bold };
  if (!next.bold) delete next.bold;
  if (Object.keys(next).length) cur.formats[key] = next;
  else delete cur.formats[key];
  _dirty = true;
  scheduleDraftSave();
  renderAll();
}

function setSelectedCellNumFormat(fmtVal) {
  if (!_doc || _doc.kind !== 'sheet' || !_doc.writable) return;
  const cur = activeSheet();
  const key = `${_selRow}:${_selCol}`;
  pushUndo();
  const prev = cur.formats[key] || {};
  const next = { ...prev };
  if (fmtVal === 'currency' || fmtVal === 'percent' || fmtVal === 'fixed2') {
    next.num = fmtVal;
  } else {
    delete next.num;
  }
  if (Object.keys(next).length) cur.formats[key] = next;
  else delete cur.formats[key];
  _dirty = true;
  scheduleDraftSave();
  renderAll();
}

function cycleSelectedCellAlign() {
  if (!_doc || _doc.kind !== 'sheet' || !_doc.writable) return;
  const cur = activeSheet();
  const key = `${_selRow}:${_selCol}`;
  pushUndo();
  const prev = cur.formats[key] || {};
  /** @type {Array<'left' | 'center' | 'right' | undefined>} */
  const order = [undefined, 'left', 'center', 'right'];
  const nextAlign = order[(order.indexOf(prev.align) + 1) % order.length];
  const next = { ...prev };
  if (nextAlign) next.align = nextAlign;
  else delete next.align;
  if (Object.keys(next).length) cur.formats[key] = next;
  else delete cur.formats[key];
  _dirty = true;
  scheduleDraftSave();
  renderAll();
}

function toggleFreezeHeader() {
  if (!_doc || _doc.kind !== 'sheet' || !_doc.writable) return;
  const cur = activeSheet();
  pushUndo();
  cur.freeze_header = !cur.freeze_header;
  _dirty = true;
  scheduleDraftSave();
  renderAll();
}

function sortActiveSheetByCol(ascending) {
  if (!_doc || _doc.kind !== 'sheet' || !_doc.writable) return;
  const cur = activeSheet();
  const startRow = cur.freeze_header ? 1 : 0;
  // Pin trailing summary/aggregate formula rows (e.g. Total =SUM(B2:B6)) at the bottom during sort.
  let endRow = cur.rows.length;
  while (endRow > startRow && cur.rows[endRow - 1].every((cell) => String(cell ?? '').trim() === '')) {
    endRow -= 1;
  }
  let pinnedStart = endRow;
  while (pinnedStart > startRow && isSummaryFormulaRow(cur.rows[pinnedStart - 1], pinnedStart - 1, startRow)) {
    pinnedStart -= 1;
  }
  if (pinnedStart - startRow <= 1) return;
  pushUndo();
  const evaluated = evaluateActiveSheet();
  const indexed = cur.rows.slice(startRow, pinnedStart).map((row, offset) => {
    const origIdx = startRow + offset;
    const ev = evaluated[origIdx]?.[_selCol];
    return { origIdx, row, sortVal: ev ? ev.value : (row[_selCol] ?? '') };
  });
  indexed.sort((a, b) => {
    const aEmpty = String(a.sortVal ?? '').trim() === '';
    const bEmpty = String(b.sortVal ?? '').trim() === '';
    if (aEmpty && bEmpty) return 0;
    if (aEmpty) return 1;
    if (bEmpty) return -1;
    const aNum = typeof a.sortVal === 'number' ? a.sortVal : Number(String(a.sortVal).trim());
    const bNum = typeof b.sortVal === 'number' ? b.sortVal : Number(String(b.sortVal).trim());
    let cmp;
    if (Number.isFinite(aNum) && Number.isFinite(bNum)) {
      cmp = aNum - bNum;
    } else {
      cmp = String(a.sortVal).localeCompare(String(b.sortVal), undefined, { numeric: true, sensitivity: 'base' });
    }
    return ascending ? cmp : -cmp;
  });

  // Remap cell formats and formula references so moved rows keep formatting and valid formulas
  /** @type {Record<string, CellFormat>} */
  const remapped = {};
  const origToNew = new Map();
  indexed.forEach((entry, idx) => {
    origToNew.set(entry.origIdx, startRow + idx);
  });
  for (const [k, v] of Object.entries(cur.formats)) {
    const [rStr, cStr] = k.split(':');
    const r = parseInt(rStr, 10);
    if (r < startRow || r >= pinnedStart) {
      remapped[k] = v;
    } else if (origToNew.has(r)) {
      remapped[`${origToNew.get(r)}:${cStr}`] = v;
    }
  }

  const targetName = cur.name;
  const sortedRows = indexed.map((e) =>
    e.row.map((cell) =>
      String(cell ?? '').startsWith('=')
        ? rewriteFormulaForRowRemap(String(cell), origToNew, targetName, targetName)
        : cell
    )
  );
  cur.rows = [...cur.rows.slice(0, startRow), ...sortedRows, ...cur.rows.slice(pinnedStart)];
  for (const tab of _sheets) {
    for (let r = 0; r < tab.rows.length; r += 1) {
      if (tab === cur && r >= startRow && r < pinnedStart) continue;
      for (let c = 0; c < tab.rows[r].length; c += 1) {
        const val = String(tab.rows[r][c] ?? '');
        if (val.startsWith('=')) {
          tab.rows[r][c] = rewriteFormulaForRowRemap(val, origToNew, targetName, tab.name);
        }
      }
    }
  }
  cur.formats = remapped;
  _sheetRows = cur.rows;
  _dirty = true;
  scheduleDraftSave();
  renderAll();
}

function remapFormatsAfterRowDelete(formats, deletedRow) {
  /** @type {Record<string, CellFormat>} */
  const next = {};
  for (const [k, v] of Object.entries(formats || {})) {
    const [rStr, cStr] = k.split(':');
    const r = parseInt(rStr, 10);
    if (r === deletedRow) continue;
    next[`${r > deletedRow ? r - 1 : r}:${cStr}`] = v;
  }
  return next;
}

function remapFormatsAfterColDelete(formats, deletedCol) {
  /** @type {Record<string, CellFormat>} */
  const next = {};
  for (const [k, v] of Object.entries(formats || {})) {
    const [rStr, cStr] = k.split(':');
    const c = parseInt(cStr, 10);
    if (c === deletedCol) continue;
    next[`${rStr}:${c > deletedCol ? c - 1 : c}`] = v;
  }
  return next;
}

function importCsvIntoActiveSheet(text, fileName = '') {
  if (!_doc || _doc.kind !== 'sheet' || !_doc.writable) return;
  const delim = fileName.toLowerCase().endsWith('.tsv') ? '\t' : 'auto';
  const parsed = parseCsvText(text, delim);
  if (!parsed.length) {
    showToast(t('docapp.import_csv_empty', 'The selected CSV file is empty.'), 'error');
    return;
  }
  const applyImport = () => {
    pushUndo();
    const cur = activeSheet();
    cur.rows = parsed;
    cur.formats = {};
    _sheetRows = cur.rows;
    _selRow = 0;
    _selCol = 0;
    _editingCell = false;
    _dirty = true;
    scheduleDraftSave();
    renderAll();
    showToast(
      t('docapp.imported_csv', 'Imported {rows, plural, one {# row} other {# rows}} from CSV', { rows: parsed.length }),
      'success'
    );
  };
  const cur = activeSheet();
  const hasExistingData = cur.rows.some((row) => row.some((cell) => String(cell ?? '').trim() !== ''));
  if (hasExistingData) {
    showDangerConfirm(
      t('docapp.import_csv_confirm_title', 'Replace active sheet with CSV?'),
      t(
        'docapp.import_csv_confirm_msg',
        'Importing "{name}" will replace all cells in the current sheet. You can undo this change before saving.',
        { name: fileName || 'CSV' }
      ),
      applyImport,
      () => {},
      { okText: t('docapp.import_csv_replace', 'Replace sheet') }
    );
    return;
  }
  applyImport();
}

function addSheetTab() {
  if (!_doc || _doc.kind !== 'sheet' || !_doc.writable || !isMultiSheetBook() || _sheets.length >= MAX_SHEETS) return;
  pushUndo();
  let n = _sheets.length + 1;
  let candidate = t('docapp.sheet_default_name', 'Sheet {n}', { n: formatNumber(n) });
  while (_sheets.some((s) => s.name.toLowerCase() === candidate.toLowerCase())) {
    n += 1;
    candidate = t('docapp.sheet_default_name', 'Sheet {n}', { n: formatNumber(n) });
  }
  _sheets.push({
    name: candidate,
    rows: Array.from({ length: 12 }, () => Array.from({ length: 6 }, () => '')),
    freeze_header: false,
    formats: {},
  });
  _activeSheetIdx = _sheets.length - 1;
  _sheetRows = _sheets[_activeSheetIdx].rows;
  _selRow = 0;
  _selCol = 0;
  _editingCell = false;
  _dirty = true;
  scheduleDraftSave();
  renderAll();
}

function duplicateSheetTab() {
  if (!_doc || _doc.kind !== 'sheet' || !_doc.writable || !isMultiSheetBook() || _sheets.length >= MAX_SHEETS) return;
  const cur = activeSheet();
  pushUndo();
  let suffix = 2;
  let name = `${cur.name} (${suffix})`;
  while (_sheets.some((s) => s.name.toLowerCase() === name.toLowerCase())) {
    suffix += 1;
    name = `${cur.name} (${suffix})`;
  }
  const copy = cloneSheets([cur])[0];
  copy.name = name.slice(0, 64);
  _sheets.splice(_activeSheetIdx + 1, 0, copy);
  _activeSheetIdx += 1;
  _sheetRows = _sheets[_activeSheetIdx].rows;
  _selRow = 0;
  _selCol = 0;
  _editingCell = false;
  _dirty = true;
  scheduleDraftSave();
  renderAll();
}

function deleteActiveSheetTab() {
  if (!_doc || _doc.kind !== 'sheet' || !_doc.writable || !isMultiSheetBook() || _sheets.length <= 1) return;
  pushUndo();
  _sheets.splice(_activeSheetIdx, 1);
  _activeSheetIdx = Math.min(_activeSheetIdx, _sheets.length - 1);
  _sheetRows = _sheets[_activeSheetIdx].rows;
  _selRow = 0;
  _selCol = 0;
  _editingCell = false;
  _sheetTabRenameIdx = null;
  _dirty = true;
  scheduleDraftSave();
  renderAll();
}

function commitSheetTabRename() {
  if (_sheetTabRenameIdx === null) return;
  const idx = _sheetTabRenameIdx;
  const trimmed = _sheetTabRenameVal.trim().slice(0, 64);
  _sheetTabRenameIdx = null;
  if (!trimmed || !_sheets[idx] || _sheets[idx].name === trimmed) {
    renderAll();
    return;
  }
  if (_sheets.some((s, i) => i !== idx && s.name.toLowerCase() === trimmed.toLowerCase())) {
    renderAll();
    return;
  }
  const oldName = _sheets[idx].name;
  pushUndo();
  _sheets[idx].name = trimmed;
  for (const tab of _sheets) {
    for (let r = 0; r < tab.rows.length; r += 1) {
      for (let c = 0; c < tab.rows[r].length; c += 1) {
        const val = String(tab.rows[r][c] ?? '');
        if (val.startsWith('=')) {
          tab.rows[r][c] = rewriteFormulaForSheetRename(val, oldName, trimmed);
        }
      }
    }
  }
  _dirty = true;
  scheduleDraftSave();
  renderAll();
}

// ---- Presentation Studio Helpers ----

function insertSlideLayoutPreset(preset) {
  if (!_doc || _doc.kind !== 'deck' || !_doc.writable || !preset) return;
  let md;
  if (preset === 'title') {
    md = `# ${t('docapp.layout_title', 'Title Slide')}\n\nSubtitle or presenter name`;
  } else if (preset === 'bullets') {
    md = `## ${t('docapp.layout_bullets', 'Bullets')}\n\n- Key takeaway 1\n- Key takeaway 2\n- Key takeaway 3`;
  } else if (preset === 'two_col') {
    md = `## ${t('docapp.layout_two_col', 'Two Columns')}\n\n:::col\n### Left column\n- Point A\n- Point B\n:::col\n### Right column\n- Point C\n- Point D\n:::`;
  } else if (preset === 'quote') {
    md = `## ${t('docapp.layout_quote', 'Quote / Metric')}\n\n> "A concise highlight or standout metric belongs here."`;
  } else if (preset === 'table') {
    md = `## ${t('docapp.layout_table', 'Comparison Table')}\n\n| Option | Strength | Tradeoff |\n| --- | --- | --- |\n| Option A | Fast setup | Limited scope |\n| Option B | Full scale | Longer rollout |`;
  } else {
    return;
  }
  pushUndo();
  _slides.splice(_slideIdx + 1, 0, md);
  _slideIdx += 1;
  _dirty = true;
  scheduleDraftSave();
  renderAll();
}

function startPresenterTimer() {
  clearPresenterTimer();
  _presElapsedSec = 0;
  _presTimerPaused = false;
  _presTimerId = setInterval(() => {
    if (!_presenting) {
      clearPresenterTimer();
      return;
    }
    if (_presTimerPaused) return;
    _presElapsedSec += 1;
    const el = document.getElementById('docapp-pres-timer');
    if (el) el.textContent = formatTimerMMSS(_presElapsedSec);
  }, 1000);
}

function exitPresenterFullscreen() {
  try {
    if (document.fullscreenElement && typeof document.exitFullscreen === 'function') {
      Promise.resolve(document.exitFullscreen()).catch(() => {});
    }
  } catch {
    // Fullscreen API unsupported or blocked
  }
}

function togglePresenterFullscreen() {
  const pres = document.getElementById('docapp-presenter');
  if (!pres) return;
  try {
    if (document.fullscreenElement) {
      exitPresenterFullscreen();
    } else if (typeof pres.requestFullscreen === 'function') {
      Promise.resolve(pres.requestFullscreen()).catch(() => {});
    }
  } catch {
    // Fullscreen API unsupported or blocked
  }
}

// ---- Rendering ----

function filteredRecentItems() {
  const q = _searchQuery.trim().toLowerCase();
  return _recent.filter((item) => {
    if (_navFilter !== 'all' && item.kind !== _navFilter) return false;
    if (q) {
      const hay = `${item.name || ''} ${item.path || ''}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function renderEngineCard() {
  const eng = _engine;
  const name = eng?.label || eng?.engine || '';
  let dotClass = '';
  let statusLine = t('docapp.engine_none_plain', 'To edit Word, Excel and PowerPoint files, add an office app.');
  let detailLine = '';
  let actionLabel = `${t('docapp.engine_find_apps', 'Find one in Apps')} ›`;
  let actionTitle = t('docapp.engine_install', 'Install in App Center');

  if (eng?.installed) {
    if (eng.running) {
      dotClass = 'is-on';
      statusLine = t('docapp.engine_running', '{name}: Running', { name });
      detailLine = t('docapp.engine_heavy_ready', 'Installed · Open heavy .docx/.xlsx');
    } else {
      dotClass = 'is-warn';
      statusLine = t('docapp.engine_stopped', '{name}: Stopped', { name });
    }
    actionLabel = `${t('docapp.engine_open', 'Open in App Center')} ›`;
    actionTitle = t('docapp.engine_open', 'Open in App Center');
  }

  return html`
    <div class="docapp-engine-card">
      <div class="docapp-engine-row">
        <span class="docapp-engine-dot is-fast" aria-hidden="true"></span>
        <span>${t('docapp.builtin_ready', 'Kiboto’s own editor is ready. It uses no memory while closed.')}</span>
      </div>
      <div class="docapp-engine-sub">
        <div class="docapp-engine-badge">
          <span class="docapp-engine-dot ${dotClass}" aria-hidden="true"></span>
          <span>${statusLine}</span>
        </div>
        ${detailLine ? html`<span>${detailLine}</span>` : raw('')}
        ${
          canOpen('apps', currentUser())
            ? html`<button type="button" class="docapp-engine-link" data-docapp-act="open-engine" title="${actionTitle}">
                ${actionLabel}
              </button>`
            : raw('')
        }
      </div>
    </div>
  `;
}

function renderSidebar() {
  const counts = {
    all: _recent.length,
    doc: _recent.filter((i) => i.kind === 'doc').length,
    sheet: _recent.filter((i) => i.kind === 'sheet').length,
    deck: _recent.filter((i) => i.kind === 'deck').length,
  };
  const newBtnClass = _createForm ? 'docapp-new-btn is-secondary' : 'docapp-new-btn';

  const allowCreate = canCreateDocs();

  return html`
    <aside class="docapp-sidebar" aria-label="${t('docapp.sidebar_label', 'Docs navigation')}">
      ${
        allowCreate
          ? html`<div class="docapp-new-wrap">
        <button
          type="button"
          class="${newBtnClass}"
          data-docapp-act="toggle-new-menu"
          aria-expanded="${_newMenuOpen ? 'true' : 'false'}"
        >
          ${svgIcon('plus')}
          <span>${t('docapp.new_btn', 'New')}</span>
        </button>`
          : raw('<div class="docapp-new-wrap" hidden>')
      }
        ${
          _newMenuOpen
            ? html`
              <div class="docapp-new-menu" role="group" aria-label="${t('docapp.new_panel_title', 'Create new file')}">
                <button
                  type="button"
                  class="docapp-new-choice"
                  data-docapp-new="doc"
                  title="${t('docapp.new_doc_desc', 'Structured Markdown rich documents with tables, callouts, live preview, and HTML export.')}"
                >
                  <span class="docapp-kind-icon is-doc" aria-hidden="true">${svgIcon('doc', 'docapp-svg-sm')}</span>
                  <span class="docapp-new-choice-text">
                    <span class="docapp-new-choice-title">${t('docapp.new_doc', 'New Document')}</span>
                    <span class="docapp-new-choice-ext">${['.kdoc.md', '.md', '.txt'].join(' · ')}</span>
                  </span>
                </button>
                <button
                  type="button"
                  class="docapp-new-choice"
                  data-docapp-new="sheet"
                  title="${t('docapp.new_sheet_desc', 'Formula grid with SUM, AVG, MIN, MAX, COUNT, IF, arithmetic, and CSV export.')}"
                >
                  <span class="docapp-kind-icon is-sheet" aria-hidden="true">${svgIcon('sheet', 'docapp-svg-sm')}</span>
                  <span class="docapp-new-choice-text">
                    <span class="docapp-new-choice-title">${t('docapp.new_sheet', 'New Spreadsheet')}</span>
                    <span class="docapp-new-choice-ext">${['.ksheet.json', '.csv'].join(' · ')}</span>
                  </span>
                </button>
                <button
                  type="button"
                  class="docapp-new-choice"
                  data-docapp-new="deck"
                  title="${t('docapp.new_deck_desc', 'Markdown slide decks with thumbnail strip, 16:9 canvas preview, and Presenter View.')}"
                >
                  <span class="docapp-kind-icon is-deck" aria-hidden="true">${svgIcon('deck', 'docapp-svg-sm')}</span>
                  <span class="docapp-new-choice-text">
                    <span class="docapp-new-choice-title">${t('docapp.new_deck', 'New Presentation')}</span>
                    <span class="docapp-new-choice-ext">.kdeck.md</span>
                  </span>
                </button>
              </div>
            `
            : raw('')
        }
      </div>

      ${
        allowCreate
          ? html`<div class="docapp-import-wrap">
              <button
                type="button"
                class="docapp-btn docapp-import-btn"
                data-docapp-act="import-office"
                title="${
                  _officeUploading
                    ? t('docapp.import_office_importing', 'Importing...')
                    : t('docapp.import_office_btn', 'Import Office file')
                }"
                ${_officeUploading ? raw('disabled') : raw('')}
              >
                ${svgIcon('upload', 'docapp-svg-sm')}
                <span>${_officeUploading ? t('docapp.import_office_importing', 'Importing...') : t('docapp.import_office_btn', 'Import Office file')}</span>
              </button>
              <input
                id="docapp-office-file-input"
                type="file"
                accept=".docx,.xlsx,.pptx,.odt,.ods,.odp"
                hidden
              />
            </div>`
          : raw('')
      }

      <nav class="docapp-nav-group" aria-label="${t('docapp.nav_views', 'Views')}">
        <div class="docapp-nav-label">${t('docapp.nav_views', 'Views')}</div>
        <button
          type="button"
          class="docapp-nav-item ${_view === 'home' && !_pickerOpen && _navFilter === 'all' ? 'is-active' : ''}"
          data-docapp-filter="all"
        >
          ${svgIcon('clock')}
          <span class="docapp-nav-text">${t('docapp.nav_recent', 'Recent')}</span>
          ${counts.all ? html`<span class="docapp-nav-count">${formatNumber(counts.all)}</span>` : raw('')}
        </button>
        <button
          type="button"
          class="docapp-nav-item ${_view === 'home' && !_pickerOpen && _navFilter === 'doc' ? 'is-active' : ''}"
          data-docapp-filter="doc"
        >
          <span class="docapp-kind-dot is-doc" aria-hidden="true"></span>
          <span class="docapp-nav-text">${t('docapp.nav_all_docs', 'All documents')}</span>
          ${counts.doc ? html`<span class="docapp-nav-count">${formatNumber(counts.doc)}</span>` : raw('')}
        </button>
        <button
          type="button"
          class="docapp-nav-item ${_view === 'home' && !_pickerOpen && _navFilter === 'sheet' ? 'is-active' : ''}"
          data-docapp-filter="sheet"
        >
          <span class="docapp-kind-dot is-sheet" aria-hidden="true"></span>
          <span class="docapp-nav-text">${t('docapp.nav_sheets', 'Spreadsheets')}</span>
          ${counts.sheet ? html`<span class="docapp-nav-count">${formatNumber(counts.sheet)}</span>` : raw('')}
        </button>
        <button
          type="button"
          class="docapp-nav-item ${_view === 'home' && !_pickerOpen && _navFilter === 'deck' ? 'is-active' : ''}"
          data-docapp-filter="deck"
        >
          <span class="docapp-kind-dot is-deck" aria-hidden="true"></span>
          <span class="docapp-nav-text">${t('docapp.nav_decks', 'Presentations')}</span>
          ${counts.deck ? html`<span class="docapp-nav-count">${formatNumber(counts.deck)}</span>` : raw('')}
        </button>
      </nav>

      <nav class="docapp-nav-group" aria-label="${t('docapp.nav_folders', 'Folders')}">
        <div class="docapp-nav-label">${t('docapp.nav_folders', 'Folders')}</div>
        ${
          _pickerRoots.length
            ? _pickerRoots.map(
                (r) => html`
                  <button
                    type="button"
                    class="docapp-nav-item ${_pickerOpen && _pickerPath === r.path ? 'is-active' : ''}"
                    data-docapp-browse="${r.path}"
                  >
                    ${svgIcon('folder')}
                    <span class="docapp-nav-text">${r.name}</span>
                  </button>
                `
              )
            : html`
              <button
                type="button"
                class="docapp-nav-item ${_pickerOpen ? 'is-active' : ''}"
                data-docapp-act="open-picker"
              >
                ${svgIcon('folder')}
                <span class="docapp-nav-text">${t('docapp.browse_folders_short', 'Browse folders')}</span>
              </button>
            `
        }
      </nav>

      ${renderEngineCard()}
    </aside>
    <button
      type="button"
      class="docapp-sidebar-backdrop"
      data-docapp-act="close-drawer"
      aria-label="${t('docapp.close', 'Close')}"
    ></button>
  `;
}

function localizedTemplateTitle(tpl) {
  return t(`docapp.tpl_${tpl.id}_title`, tpl.title || tpl.id);
}

function localizedTemplateDesc(tpl) {
  return t(`docapp.tpl_${tpl.id}_desc`, tpl.description || '');
}

function renderOfficeImportCard() {
  if (!_officeImport) return raw('');
  const imp = _officeImport;
  const allowImport = canCreateDocs();
  const folderWords = docFolderWords(imp.sourcePath);
  return html`
    <section
      class="docapp-panel docapp-office-import-card"
      aria-label="${t('docapp.import_office_title', 'Import Office file')}"
      data-docapp-office-card="1"
    >
      <div class="docapp-panel-head">
        <div class="docapp-office-card-title-row">
          <span class="docapp-kind-icon is-${imp.kind}" aria-hidden="true">${svgIcon(imp.kind, 'docapp-svg-sm')}</span>
          <h2 class="docapp-panel-title">${t('docapp.import_office_title', 'Import Office file')}</h2>
          <span class="docapp-badge">${imp.formatLabel}</span>
        </div>
        <button type="button" class="docapp-btn is-ghost" data-docapp-act="office-import-cancel">
          ${t('docapp.cancel', 'Cancel')}
        </button>
      </div>
      <p class="docapp-office-card-sub">
        ${t(
          'docapp.import_office_sub',
          'Convert directly to a native Kiboto file with zero background RAM. Your original file stays untouched.'
        )}
      </p>
      <div class="docapp-office-meta-grid">
        <div class="docapp-office-meta-box">
          <span class="docapp-label">${t('docapp.import_office_source', 'Original file')}</span>
          <span class="docapp-office-source-name" title="${imp.sourcePath}">${imp.sourceName}</span>
          ${folderWords ? html`<span class="docapp-office-folder">${folderWords}</span>` : raw('')}
        </div>
        <div class="docapp-field docapp-office-target-field">
          <label class="docapp-label" for="docapp-office-target-name">
            ${t('docapp.import_office_target', 'Native file name')}
          </label>
          <input
            id="docapp-office-target-name"
            class="docapp-input"
            type="text"
            value="${imp.targetName}"
            ${imp.busy || !allowImport ? raw('disabled') : raw('')}
          />
          ${
            folderWords
              ? html`<span class="docapp-office-folder">
                  ${t('docapp.import_office_target_folder', 'Saved beside original in {folder}', { folder: folderWords })}
                </span>`
              : raw('')
          }
        </div>
      </div>
      ${
        !allowImport
          ? html`<div class="docapp-office-notice" role="status">
              ${t('docapp.import_office_readonly', 'You have read-only access and cannot import new files.')}
            </div>`
          : raw('')
      }
      ${
        imp.conflict
          ? html`<div class="docapp-office-notice is-warn" role="alert">
              <span>${t('docapp.import_office_conflict', '"{name}" already exists in this folder. Rename the target or overwrite it.', { name: imp.targetName })}</span>
              <button
                type="button"
                class="docapp-btn is-danger"
                data-docapp-act="office-import-overwrite"
                title="${
                  imp.busy
                    ? t('docapp.import_office_importing', 'Importing...')
                    : t('docapp.import_office_overwrite', 'Overwrite & Open')
                }"
                ${imp.busy ? raw('disabled') : raw('')}
              >
                ${t('docapp.import_office_overwrite', 'Overwrite & Open')}
              </button>
            </div>`
          : raw('')
      }
      ${
        imp.asleep
          ? html`<div class="docapp-office-notice is-warn" role="alert">
              <span>${t('docapp.import_office_asleep', "This file's disk is asleep. Wake it to import a native copy.")}</span>
              <button
                type="button"
                class="docapp-btn is-primary"
                data-docapp-act="office-import-wake"
                title="${
                  imp.busy
                    ? t('docapp.import_office_importing', 'Importing...')
                    : t('docapp.import_office_wake', 'Wake & Import')
                }"
                ${imp.busy ? raw('disabled') : raw('')}
              >
                ${t('docapp.import_office_wake', 'Wake & Import')}
              </button>
            </div>`
          : raw('')
      }
      ${imp.error ? html`<div class="docapp-office-notice is-err" role="alert">${imp.error}</div>` : raw('')}
      <div class="docapp-office-actions">
        <button
          type="button"
          class="docapp-btn is-primary"
          data-docapp-act="office-import-confirm"
          title="${
            !allowImport
              ? t('docapp.import_office_readonly', 'You have read-only access and cannot import new files.')
              : imp.busy
                ? t('docapp.import_office_importing', 'Importing...')
                : t('docapp.import_office_cta', 'Import & Open')
          }"
          ${imp.busy || !allowImport ? raw('disabled') : raw('')}
        >
          ${
            imp.busy
              ? t('docapp.import_office_importing', 'Importing...')
              : t('docapp.import_office_cta', 'Import & Open')
          }
        </button>
        <button type="button" class="docapp-btn" data-docapp-act="office-import-cancel">
          ${t('docapp.cancel', 'Cancel')}
        </button>
      </div>
    </section>
  `;
}

function renderCreatePanel() {
  if (!_createForm) return raw('');
  const f = _createForm;
  const tplPool = (_templates.length ? _templates : FALLBACK_TEMPLATES).filter((tpl) => tpl.kind === f.kind);
  const fmtOptions =
    f.kind === 'sheet'
      ? html`
          <option value="ksheet" ${f.formatHint === 'ksheet' || !f.formatHint ? raw('selected') : raw('')}>.ksheet.json</option>
          <option value="csv" ${f.formatHint === 'csv' ? raw('selected') : raw('')}>.csv</option>
          <option value="tsv" ${f.formatHint === 'tsv' ? raw('selected') : raw('')}>.tsv</option>
        `
      : f.kind === 'deck'
        ? html`<option value="kdeck" selected>.kdeck.md</option>`
        : html`
            <option value="kdoc" ${f.formatHint === 'kdoc' || !f.formatHint ? raw('selected') : raw('')}>.kdoc.md</option>
            <option value="md" ${f.formatHint === 'md' ? raw('selected') : raw('')}>.md</option>
            <option value="txt" ${f.formatHint === 'txt' ? raw('selected') : raw('')}>.txt</option>
          `;

  return html`
    <section class="docapp-panel" aria-label="${t('docapp.new_panel_title', 'Create new file')}">
      <div class="docapp-panel-head">
        <h2 class="docapp-panel-title">${t('docapp.new_kind_heading', 'New {kind}', { kind: kindLabel(f.kind) })}</h2>
        <button type="button" class="docapp-btn is-ghost" data-docapp-act="cancel-create">
          ${t('docapp.cancel', 'Cancel')}
        </button>
      </div>
      ${
        tplPool.length
          ? html`
            <div class="docapp-tpl-group">
              <div class="docapp-label">${t('docapp.templates_label', 'Starter template')}</div>
              <div class="docapp-template-strip" role="group" aria-label="${t('docapp.templates_label', 'Starter template')}">
                <button
                  type="button"
                  class="docapp-tpl-card ${!f.templateId ? 'is-selected' : ''}"
                  data-docapp-tpl=""
                  aria-pressed="${!f.templateId ? 'true' : 'false'}"
                >
                  <span class="docapp-tpl-title">${t('docapp.tpl_default_title', 'Standard')}</span>
                  <span class="docapp-tpl-desc">${t('docapp.tpl_default_desc', 'Ready-to-edit starter layout.')}</span>
                </button>
                ${tplPool.map(
                  (tpl) => html`
                    <button
                      type="button"
                      class="docapp-tpl-card ${f.templateId === tpl.id ? 'is-selected' : ''}"
                      data-docapp-tpl="${tpl.id}"
                      aria-pressed="${f.templateId === tpl.id ? 'true' : 'false'}"
                    >
                      <span class="docapp-tpl-title">${localizedTemplateTitle(tpl)}</span>
                      <span class="docapp-tpl-desc">${localizedTemplateDesc(tpl)}</span>
                    </button>
                  `
                )}
              </div>
            </div>
          `
          : raw('')
      }
      <form id="docapp-create-form" class="docapp-form-row">
        <div class="docapp-field">
          <label class="docapp-label" for="docapp-new-name">${t('docapp.file_name', 'File name')}</label>
          <input
            id="docapp-new-name"
            class="docapp-input"
            type="text"
            value="${f.name}"
            placeholder="${t('docapp.name_placeholder', 'Project Notes')}"
            required
          />
        </div>
        <div class="docapp-field">
          <label class="docapp-label" for="docapp-new-folder">${t('docapp.save_folder', 'Folder path')}</label>
          <input
            id="docapp-new-folder"
            class="docapp-input"
            type="text"
            value="${f.folder}"
            placeholder="${t('docapp.folder_placeholder', '/path/to/folder')}"
            required
          />
        </div>
        <div class="docapp-field">
          <label class="docapp-label" for="docapp-new-format">${t('docapp.format_label', 'Format')}</label>
          <select id="docapp-new-format" class="docapp-select">${fmtOptions}</select>
        </div>
        <button type="button" class="docapp-btn" data-docapp-act="pick-folder">
          ${t('docapp.browse_folder', 'Choose folder')}
        </button>
        <button
          type="submit"
          class="docapp-btn is-primary"
          title="${_saving ? t('docapp.creating', 'Creating...') : t('docapp.create_btn', 'Create')}"
          ${_saving ? raw('disabled') : raw('')}
        >
          ${t('docapp.create_btn', 'Create')}
        </button>
      </form>
    </section>
  `;
}

function renderFilesPicker() {
  if (!_pickerOpen) return raw('');
  const parentPath = _pickerPath.includes('/') ? _pickerPath.replace(/\/+$/, '').replace(/\/[^/]+$/, '') || '/' : '';
  const pickingFolder = _pickerPurpose === 'folder' || _pickerPurpose === 'saveas';
  const visibleEntries = _pickerEntries.filter((e) =>
    pickingFolder ? e.is_dir : e.is_dir || isSupportedDocName(e.name) || isOfficeImportName(e.name)
  );
  return html`
    <section class="docapp-panel" aria-label="${t('docapp.picker_title', 'Browse Files')}">
      <div class="docapp-panel-head">
        <h2 class="docapp-panel-title">
          ${
            pickingFolder
              ? t('docapp.pick_folder_title', 'Choose destination folder')
              : t('docapp.pick_file_title', 'Open from Files')
          }
        </h2>
        <button type="button" class="docapp-btn is-ghost" data-docapp-act="close-picker">
          ${t('docapp.close', 'Close')}
        </button>
      </div>
      <div class="docapp-form-row">
        ${_pickerRoots.map(
          (r) => html`
            <button
              type="button"
              class="docapp-btn ${_pickerPath === r.path ? 'is-active' : ''}"
              data-docapp-browse="${r.path}"
            >
              ${svgIcon('folder', 'docapp-svg-sm')}
              <span>${r.name}</span>
            </button>
          `
        )}
        ${
          parentPath && parentPath !== _pickerPath && !_pickerRoots.some((r) => r.path === _pickerPath)
            ? html`<button type="button" class="docapp-btn" data-docapp-browse="${parentPath}">
              ${t('docapp.up_folder', 'Up')}
            </button>`
            : raw('')
        }
        ${_pickerPath ? html`<span class="docapp-path-chip">${_pickerPath}</span>` : raw('')}
        <span class="docapp-spacer"></span>
        ${
          pickingFolder && _pickerPath
            ? html`<button type="button" class="docapp-btn is-primary" data-docapp-select-folder="${_pickerPath}">
              ${t('docapp.use_this_folder', 'Use this folder')}
            </button>`
            : raw('')
        }
      </div>
      <div class="docapp-list">
        ${
          _pickerLoading
            ? html`<div class="docapp-empty">${t('docapp.loading', 'Loading...')}</div>`
            : !_pickerPath
              ? html`<div class="docapp-empty">${t('docapp.picker_choose_root', 'Select a folder root above to browse.')}</div>`
              : !visibleEntries.length
                ? html`<div class="docapp-empty">${t('docapp.picker_empty', 'No matching folders or documents here.')}</div>`
                : visibleEntries.map((entry) =>
                    entry.is_dir
                      ? html`
                      <button type="button" class="docapp-recent-row" data-docapp-browse="${entry.path}">
                        <span class="docapp-badge">${t('docapp.folder_badge', 'Folder')}</span>
                        <span class="docapp-recent-main">
                          <span class="docapp-recent-name">${entry.name}</span>
                        </span>
                      </button>
                    `
                      : html`
                      <button type="button" class="docapp-recent-row" data-docapp-open="${entry.path}">
                        <span class="docapp-badge">${isOfficeImportName(entry.name) ? t('docapp.office_badge', 'Office') : t('docapp.file_badge', 'File')}</span>
                        <span class="docapp-recent-main">
                          <span class="docapp-recent-name">${entry.name}</span>
                          <span class="docapp-recent-path">${entry.path}</span>
                        </span>
                        <span class="docapp-recent-meta">${formatBytes(entry.size || 0)}</span>
                      </button>
                    `
                  )
        }
      </div>
    </section>
  `;
}

function renderLibraryItems() {
  if (_loading) {
    return html`<div class="docapp-empty">${t('docapp.loading', 'Loading...')}</div>`;
  }
  const items = filteredRecentItems();
  if (!_recent.length) {
    return html`
      <div class="docapp-empty-card">
        <h2 class="docapp-empty-title">${t('docapp.home_heading', 'Docs Office Suite')}</h2>
        <p class="docapp-empty-sub">
          ${t(
            'docapp.home_sub',
            'Create and edit documents, spreadsheets, and slide presentations directly in your shares with zero idle RAM.'
          )}
        </p>
        <p class="docapp-empty-sub">
          ${t('docapp.recent_empty', 'No recent documents yet. Create a new file above or open one from Files.')}
        </p>
        ${
          canCreateDocs()
            ? html`<div class="docapp-quick-grid">
          <button type="button" class="docapp-quick-card" data-docapp-new="doc">`
            : raw('<div class="docapp-quick-grid" hidden>')
        }
            <span class="docapp-quick-card-head">
              <span class="docapp-kind-icon is-doc" aria-hidden="true">${svgIcon('doc', 'docapp-svg-sm')}</span>
              <span class="docapp-quick-card-title">${t('docapp.new_doc', 'New Document')}</span>
            </span>
            <span class="docapp-quick-card-desc">
              ${t('docapp.new_doc_desc', 'Structured Markdown rich documents with tables, callouts, live preview, and HTML export.')}
            </span>
          </button>
          <button type="button" class="docapp-quick-card" data-docapp-new="sheet">
            <span class="docapp-quick-card-head">
              <span class="docapp-kind-icon is-sheet" aria-hidden="true">${svgIcon('sheet', 'docapp-svg-sm')}</span>
              <span class="docapp-quick-card-title">${t('docapp.new_sheet', 'New Spreadsheet')}</span>
            </span>
            <span class="docapp-quick-card-desc">
              ${t('docapp.new_sheet_desc', 'Formula grid with SUM, AVG, MIN, MAX, COUNT, IF, arithmetic, and CSV export.')}
            </span>
          </button>
          <button type="button" class="docapp-quick-card" data-docapp-new="deck">
            <span class="docapp-quick-card-head">
              <span class="docapp-kind-icon is-deck" aria-hidden="true">${svgIcon('deck', 'docapp-svg-sm')}</span>
              <span class="docapp-quick-card-title">${t('docapp.new_deck', 'New Presentation')}</span>
            </span>
            <span class="docapp-quick-card-desc">
              ${t('docapp.new_deck_desc', 'Markdown slide decks with thumbnail strip, 16:9 canvas preview, and Presenter View.')}
            </span>
          </button>
        </div>
      </div>
    `;
  }

  if (!items.length) {
    return html`<div class="docapp-empty">${t('docapp.no_matches', 'No documents match your filter.')}</div>`;
  }

  if (_layoutMode === 'list') {
    return html`
      <div class="docapp-list">
        ${items.map(
          (item) => html`
            <div class="docapp-recent-item">
              <button type="button" class="docapp-recent-row" data-docapp-open="${item.path}">
                <span class="docapp-kind-icon is-${item.kind}" aria-hidden="true">
                  ${svgIcon(item.kind, 'docapp-svg-sm')}
                </span>
                <span class="docapp-recent-main" title="${item.path}">
                  <span class="docapp-recent-name">${plainDocName(item.name)}</span>
                  <span class="docapp-recent-path">${docFolderWords(item.path)}</span>
                </span>
                <span class="docapp-badge">${kindLabel(item.kind)}</span>
                <span class="docapp-recent-meta">${formatBytes(item.size || 0)}</span>
                <span class="docapp-recent-meta">${docWhen(item.updated_at)}</span>
              </button>
              <button
                type="button"
                class="docapp-icon-btn docapp-recent-rm"
                data-docapp-remove-recent="${item.path}"
                aria-label="${t('docapp.remove_recent', 'Remove {name} from recent', { name: item.name })}"
                title="${t('docapp.remove_recent', 'Remove {name} from recent', { name: item.name })}"
              >
                ${svgIcon('x', 'docapp-svg-sm')}
              </button>
            </div>
          `
        )}
      </div>
    `;
  }

  return html`
    <div class="docapp-tile-grid">
      ${items.map((item) => {
        const folder = docFolderWords(item.path);
        const dateStr = item.updated_at ? docWhen(item.updated_at) : formatBytes(item.size || 0);
        const sub = [dateStr, folder].filter(Boolean).join(' · ');
        return html`
          <div class="docapp-tile-card">
            <button type="button" class="docapp-tile" data-docapp-open="${item.path}" title="${item.path}">
              <span class="docapp-tile-preview is-${item.kind}" aria-hidden="true">
                ${tileWireframe(item.kind)}
                <span class="docapp-tile-ext">${kindLabel(item.kind)}</span>
              </span>
              <span class="docapp-tile-meta">
                <span class="docapp-tile-name">${plainDocName(item.name)}</span>
                <span class="docapp-tile-sub">${sub}</span>
              </span>
            </button>
            <button
              type="button"
              class="docapp-tile-rm"
              data-docapp-remove-recent="${item.path}"
              aria-label="${t('docapp.remove_recent', 'Remove {name} from recent', { name: item.name })}"
              title="${t('docapp.remove_recent', 'Remove {name} from recent', { name: item.name })}"
            >
              ${svgIcon('x', 'docapp-svg-sm')}
            </button>
          </div>
        `;
      })}
    </div>
  `;
}

function renderHome() {
  const headingText =
    _navFilter === 'doc'
      ? t('docapp.nav_all_docs', 'All documents')
      : _navFilter === 'sheet'
        ? t('docapp.nav_sheets', 'Spreadsheets')
        : _navFilter === 'deck'
          ? t('docapp.nav_decks', 'Presentations')
          : appTitle();

  return html`
    <header class="docapp-lib-head">
      <button
        type="button"
        class="docapp-icon-btn docapp-mobile-nav-btn"
        data-docapp-act="toggle-drawer"
        aria-label="${t('docapp.toggle_sidebar', 'Toggle sidebar')}"
        aria-expanded="${_drawerOpen ? 'true' : 'false'}"
      >
        ${svgIcon('menu')}
      </button>
      <h1 class="docapp-h1">${headingText}</h1>
      <div class="docapp-search-wrap">
        ${svgIcon('search', 'docapp-svg-sm')}
        <input
          id="docapp-search-input"
          class="docapp-search-input"
          type="search"
          value="${_searchQuery}"
          placeholder="${t('docapp.search_placeholder', 'Search documents')}"
          aria-label="${t('docapp.search_placeholder', 'Search documents')}"
        />
        <button
          type="button"
          id="docapp-search-clear"
          class="docapp-search-clear"
          data-docapp-act="clear-search"
          aria-label="${t('docapp.clear_search', 'Clear search')}"
          ${_searchQuery ? raw('') : raw('hidden')}
        >
          ${svgIcon('x', 'docapp-svg-sm')}
        </button>
      </div>
      <div class="docapp-seg" role="group" aria-label="${t('docapp.view_mode_label', 'View layout')}">
        <button
          type="button"
          class="docapp-seg-btn"
          data-docapp-layout="grid"
          aria-pressed="${_layoutMode === 'grid' ? 'true' : 'false'}"
          aria-label="${t('docapp.view_grid', 'Grid view')}"
          title="${t('docapp.view_grid', 'Grid view')}"
        >
          ${svgIcon('grid', 'docapp-svg-sm')}
        </button>
        <button
          type="button"
          class="docapp-seg-btn"
          data-docapp-layout="list"
          aria-pressed="${_layoutMode === 'list' ? 'true' : 'false'}"
          aria-label="${t('docapp.view_list', 'List view')}"
          title="${t('docapp.view_list', 'List view')}"
        >
          ${svgIcon('list', 'docapp-svg-sm')}
        </button>
      </div>
      ${
        canCreateDocs()
          ? html`<button
              type="button"
              class="docapp-btn docapp-home-import-btn"
              data-docapp-act="import-office"
              aria-label="${t('docapp.import_office_btn', 'Import Office file')}"
              title="${
                _officeUploading
                  ? t('docapp.import_office_importing', 'Importing...')
                  : t('docapp.import_office_btn', 'Import Office file')
              }"
              ${_officeUploading ? raw('disabled') : raw('')}
            >
              ${svgIcon('upload', 'docapp-svg-sm')}
              <span>${t('docapp.import_office_btn', 'Import Office file')}</span>
            </button>`
          : raw('')
      }
      <button
        type="button"
        class="docapp-btn docapp-open-files-btn"
        data-docapp-act="open-picker"
        aria-label="${t('docapp.open_from_files', 'Open from Files')}"
      >
        ${svgIcon('folder', 'docapp-svg-sm')}
        <span>${t('docapp.open_from_files', 'Open from Files')}</span>
      </button>
      ${
        canCreateDocs()
          ? html`<button type="button" class="docapp-btn is-primary docapp-phone-new" data-docapp-act="phone-new">
              ${svgIcon('plus', 'docapp-svg-sm')}
              <span>${t('docapp.new_short', 'New')}</span>
            </button>`
          : raw('')
      }
    </header>
    ${
      canCreateDocs() && !_createForm && !_pickerOpen
        ? html`<div class="docapp-quick-tpl-bar" role="group" aria-label="${t('docapp.quick_start_label', 'Quick start')}">
            <span class="docapp-quick-tpl-label">${t('docapp.quick_start_label', 'Quick start')}</span>
            <button type="button" class="docapp-btn is-ghost" data-docapp-quick-tpl="doc:blank">
              ${svgIcon('doc', 'docapp-svg-sm')}
              <span>${t('docapp.tpl_blank_title', 'Blank Document')}</span>
            </button>
            <button type="button" class="docapp-btn is-ghost" data-docapp-quick-tpl="doc:meeting_notes">
              ${svgIcon('doc', 'docapp-svg-sm')}
              <span>${t('docapp.tpl_meeting_notes_title', 'Meeting Notes')}</span>
            </button>
            <button type="button" class="docapp-btn is-ghost" data-docapp-quick-tpl="sheet:household_budget">
              ${svgIcon('sheet', 'docapp-svg-sm')}
              <span>${t('docapp.tpl_household_budget_title', 'Household Budget')}</span>
            </button>
            <button type="button" class="docapp-btn is-ghost" data-docapp-quick-tpl="deck:project_update">
              ${svgIcon('deck', 'docapp-svg-sm')}
              <span>${t('docapp.tpl_project_update_title', 'Project Update')}</span>
            </button>
          </div>`
        : raw('')
    }

    <div class="docapp-chips-row" role="group" aria-label="${t('docapp.filter_label', 'Filter by type')}">
      <button
        type="button"
        class="docapp-chip"
        data-docapp-filter="all"
        aria-pressed="${_navFilter === 'all' ? 'true' : 'false'}"
      >
        <span>${t('docapp.filter_all', 'All')}</span>
      </button>
      <button
        type="button"
        class="docapp-chip"
        data-docapp-filter="doc"
        aria-pressed="${_navFilter === 'doc' ? 'true' : 'false'}"
      >
        <span class="docapp-kind-dot is-doc" aria-hidden="true"></span>
        <span>${t('docapp.filter_docs', 'Documents')}</span>
      </button>
      <button
        type="button"
        class="docapp-chip"
        data-docapp-filter="sheet"
        aria-pressed="${_navFilter === 'sheet' ? 'true' : 'false'}"
      >
        <span class="docapp-kind-dot is-sheet" aria-hidden="true"></span>
        <span>${t('docapp.nav_sheets', 'Spreadsheets')}</span>
      </button>
      <button
        type="button"
        class="docapp-chip"
        data-docapp-filter="deck"
        aria-pressed="${_navFilter === 'deck' ? 'true' : 'false'}"
      >
        <span class="docapp-kind-dot is-deck" aria-hidden="true"></span>
        <span>${t('docapp.nav_decks', 'Presentations')}</span>
      </button>
    </div>

    <div class="docapp-lib-scroll${_officeDropActive ? ' is-office-drop' : ''}">
      ${
        _officeDropActive
          ? html`<div class="docapp-office-drop-banner" role="status">
              ${svgIcon('upload', 'docapp-svg-sm')}
              <span>${t('docapp.import_drop_hint', 'Drop .docx, .xlsx, .pptx, .odt, .ods, or .odp to import')}</span>
            </div>`
          : raw('')
      }
      ${renderOfficeImportCard()}
      ${renderCreatePanel()}
      ${renderFilesPicker()}
      <section aria-label="${t('docapp.recent_heading', 'Recent files')}">
        <div class="docapp-section-head">
          <h2 class="docapp-section-title">${t('docapp.recent_heading', 'Recent files')}</h2>
        </div>
        <div id="docapp-lib-content">${renderLibraryItems()}</div>
      </section>
    </div>
  `;
}

function renderUndoRedoButtons(ro) {
  const undoDisabled = ro || !_undoStack.length;
  const redoDisabled = ro || !_redoStack.length;
  return html`
    <button
      type="button"
      class="docapp-btn is-ghost"
      data-docapp-act="undo"
      title="${ro ? t('docapp.read_only', 'Read-only') : !_undoStack.length ? t('docapp.undo_empty', 'Nothing to undo') : t('docapp.undo', 'Undo')}"
      ${undoDisabled ? raw('disabled') : raw('')}
    >
      ${t('docapp.undo', 'Undo')}
    </button>
    <button
      type="button"
      class="docapp-btn is-ghost"
      data-docapp-act="redo"
      title="${ro ? t('docapp.read_only', 'Read-only') : !_redoStack.length ? t('docapp.redo_empty', 'Nothing to redo') : t('docapp.redo', 'Redo')}"
      ${redoDisabled ? raw('disabled') : raw('')}
    >
      ${t('docapp.redo', 'Redo')}
    </button>
  `;
}

function renderFindBar() {
  if (!_findOpen || !_doc || (_doc.kind !== 'doc' && _doc.kind !== 'deck')) return raw('');
  const ro = !_doc.writable;
  const matches = computeFindMatches();
  const countText = !_findQuery
    ? ''
    : !matches.length
      ? t('docapp.find_none', 'No matches')
      : t('docapp.find_count', '{cur} of {total}', {
          cur: formatNumber(Math.max(0, Math.min(_findMatchIdx, matches.length - 1)) + 1),
          total: formatNumber(matches.length),
        });
  const replaceDisabled = ro || !matches.length;
  const replaceTitle = ro
    ? t('docapp.read_only', 'Read-only')
    : !matches.length
      ? t('docapp.find_no_matches', 'No matches to replace')
      : t('docapp.replace_one', 'Replace');

  return html`
    <div class="docapp-find-bar" role="region" aria-label="${t('docapp.find_bar_label', 'Find and replace')}">
      <input
        id="docapp-find-input"
        class="docapp-input docapp-find-input"
        type="text"
        value="${_findQuery}"
        placeholder="${t('docapp.find_placeholder', 'Find text...')}"
        aria-label="${t('docapp.find_placeholder', 'Find text...')}"
      />
      <button
        type="button"
        class="docapp-btn is-ghost ${_findCaseSensitive ? 'is-active' : ''}"
        data-docapp-find="case"
        aria-pressed="${_findCaseSensitive ? 'true' : 'false'}"
        title="${t('docapp.find_case', 'Match case')}"
      >
        ${t('docapp.find_case_short', 'Aa')}
      </button>
      <span class="docapp-find-count" id="docapp-find-count">${countText}</span>
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-find="prev"
        title="${!matches.length ? t('docapp.find_none', 'No matches') : t('docapp.find_prev', 'Previous match')}"
        ${!matches.length ? raw('disabled') : raw('')}
      >
        ←
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-find="next"
        title="${!matches.length ? t('docapp.find_none', 'No matches') : t('docapp.find_next', 'Next match')}"
        ${!matches.length ? raw('disabled') : raw('')}
      >
        →
      </button>
      <input
        id="docapp-replace-input"
        class="docapp-input docapp-find-input"
        type="text"
        value="${_replaceQuery}"
        placeholder="${t('docapp.replace_placeholder', 'Replace with...')}"
        aria-label="${t('docapp.replace_placeholder', 'Replace with...')}"
        ${ro ? raw('readonly') : raw('')}
      />
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-find="replace"
        title="${replaceTitle}"
        ${replaceDisabled ? raw('disabled') : raw('')}
      >
        ${t('docapp.replace_one', 'Replace')}
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-find="replace-all"
        title="${replaceTitle}"
        ${replaceDisabled ? raw('disabled') : raw('')}
      >
        ${t('docapp.replace_all', 'Replace all')}
      </button>
      <button
        type="button"
        class="docapp-icon-btn"
        data-docapp-find="close"
        aria-label="${t('docapp.close', 'Close')}"
        title="${t('docapp.close', 'Close')}"
      >
        ${svgIcon('x', 'docapp-svg-sm')}
      </button>
    </div>
  `;
}

function renderStudioBar() {
  if (!_doc) return raw('');
  const ro = !_doc.writable;
  const saveDisabled = _saving || ro || !_dirty;
  const isDeck = _doc.kind === 'deck';
  const saveBtnClass = isDeck ? 'docapp-btn' : 'docapp-btn is-primary';

  return html`
    <div class="docapp-studio-bar">
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-act="home"
        aria-label="${t('docapp.back_home', 'Home')}"
      >
        ${svgIcon('back', 'docapp-svg-sm')}
        <span>${t('docapp.back_home', 'Home')}</span>
      </button>
      <button
        type="button"
        class="docapp-icon-btn docapp-desktop-only"
        data-docapp-act="toggle-sidebar"
        aria-label="${t('docapp.toggle_sidebar', 'Toggle sidebar')}"
        aria-pressed="${!_sidebarCollapsed ? 'true' : 'false'}"
        title="${t('docapp.toggle_sidebar', 'Toggle sidebar')}"
      >
        ${svgIcon('sidebar', 'docapp-svg-sm')}
      </button>

      <div class="docapp-studio-title">
        <span class="docapp-kind-icon is-${_doc.kind}" aria-hidden="true">
          ${svgIcon(_doc.kind, 'docapp-svg-sm')}
        </span>
        <h1 class="docapp-filename" title="${_doc.path}">${plainDocName(_doc.name)}</h1>
        <span
          id="docapp-unsaved-badge"
          class="docapp-pill is-dirty"
          ${_dirty ? raw('') : raw('hidden')}
        >
          ${t('docapp.unsaved_badge', 'Not saved')}
        </span>
        <span
          id="docapp-saved-badge"
          class="docapp-pill is-saved"
          ${!_dirty && !ro ? raw('') : raw('hidden')}
        >
          ${t('docapp.saved_badge', 'Saved')}
        </span>
        ${ro ? html`<span class="docapp-pill is-ro">${t('docapp.read_only', 'Read-only')}</span>` : raw('')}
      </div>

      <span class="docapp-spacer"></span>

      ${
        _doc.kind === 'doc'
          ? html`
            <div class="docapp-seg" role="group" aria-label="${t('docapp.view_mode_label', 'View layout')}">
              <button
                type="button"
                class="docapp-seg-btn"
                data-docapp-docmode="edit"
                aria-pressed="${_docMode === 'edit' ? 'true' : 'false'}"
              >
                ${t('docapp.mode_edit', 'Write')}
              </button>
              <button
                type="button"
                class="docapp-seg-btn"
                data-docapp-docmode="preview"
                aria-pressed="${_docMode === 'preview' ? 'true' : 'false'}"
              >
                ${t('docapp.mode_preview', 'Preview')}
              </button>
              <button
                type="button"
                class="docapp-seg-btn"
                data-docapp-docmode="split"
                aria-pressed="${_docMode === 'split' ? 'true' : 'false'}"
              >
                ${t('docapp.mode_split', 'Split')}
              </button>
            </div>
          `
          : raw('')
      }

      <div class="docapp-studio-actions">
        ${
          canOpen('links', currentUser()) && _doc.path
            ? html`<button
                type="button"
                class="docapp-btn"
                data-docapp-act="share-doc"
                data-mobile-overflow="1"
                title="${t('docapp.share_btn', 'Share')}"
              >
                ${svgIcon('share', 'docapp-svg-sm')}
                <span>${t('docapp.share_btn', 'Share')}</span>
              </button>`
            : raw('')
        }
        <button
          type="button"
          class="docapp-btn"
          data-docapp-act="toggle-versions"
          data-mobile-overflow="1"
          aria-pressed="${_versionsOpen ? 'true' : 'false'}"
        >
          ${svgIcon('clock', 'docapp-svg-sm')}
          ${t('docapp.versions_btn', 'Earlier versions')}${_doc.versions_count ? ` (${formatNumber(_doc.versions_count)})` : ''}
        </button>

        <button
          type="button"
          class="${saveBtnClass}"
          data-docapp-act="save"
          title="${
            ro
              ? t('docapp.read_only', 'Read-only')
              : !_dirty
                ? t('docapp.no_changes', 'No unsaved changes')
                : t('docapp.save_shortcut', 'Save (Ctrl+S)')
          }"
          ${saveDisabled ? raw('disabled') : raw('')}
        >
          ${_saving ? t('docapp.saving', 'Saving...') : t('docapp.save', 'Save')}
        </button>

        ${
          isDeck
            ? html`
              <button type="button" class="docapp-btn is-primary" data-docapp-deck="present">
                ${svgIcon('play', 'docapp-svg-sm')}
                <span>${t('docapp.present_btn', 'Present')}</span>
              </button>
            `
            : raw('')
        }

        <button
          type="button"
          class="docapp-icon-btn"
          data-docapp-act="toggle-inspector"
          data-mobile-overflow="1"
          aria-label="${t('docapp.inspector_btn', 'Inspector')}"
          aria-pressed="${_inspectorOpen ? 'true' : 'false'}"
          title="${t('docapp.inspector_btn', 'Inspector')}"
        >
          ${svgIcon('inspector', 'docapp-svg-sm')}
        </button>
      </div>
    </div>
  `;
}

function renderInspector() {
  if (!_inspectorOpen || !_doc) return raw('');
  const ro = !_doc.writable;
  const eng = _engine;
  const engName = eng?.label || eng?.engine || 'Collabora';
  const outline = _doc.kind === 'doc' ? extractDocOutline(_doc.content) : [];

  return html`
    <aside class="docapp-inspector" aria-label="${t('docapp.inspector_title', 'Inspector')}">
      <div class="docapp-insp-head">
        <h2 class="docapp-insp-title">${t('docapp.inspector_title', 'Inspector')}</h2>
        <button
          type="button"
          class="docapp-icon-btn"
          data-docapp-act="toggle-inspector"
          aria-label="${t('docapp.close', 'Close')}"
        >
          ${svgIcon('x', 'docapp-svg-sm')}
        </button>
      </div>

      ${
        _doc.kind === 'doc'
          ? html`
            <div class="docapp-insp-sec" id="docapp-insp-outline" role="region" aria-label="${t('docapp.outline_title', 'Document outline')}">
              <h3 class="docapp-insp-sec-title">${t('docapp.outline_title', 'Document outline')}</h3>
              ${
                outline.length
                  ? html`
                    <nav class="docapp-outline-list" aria-label="${t('docapp.outline_title', 'Document outline')}">
                      ${outline.map(
                        (h) => html`
                          <button
                            type="button"
                            class="docapp-outline-item is-lvl-${h.level}"
                            data-docapp-jump-heading="${h.id}"
                            data-docapp-jump-line="${h.line}"
                          >
                            ${h.text}
                          </button>
                        `
                      )}
                    </nav>
                  `
                  : html`<p class="docapp-insp-note">${t('docapp.outline_empty', 'Add Markdown headings (#, ##, ###) to build an outline.')}</p>`
              }
            </div>
          `
          : raw('')
      }

      <div class="docapp-insp-sec">
        <div class="docapp-insp-kv">
          <span class="docapp-insp-k">${t('docapp.inspector_location', 'Location')}</span>
          <span class="docapp-insp-v is-mono">${_doc.path}</span>
        </div>
        <div class="docapp-insp-kv">
          <span class="docapp-insp-k">${t('docapp.inspector_format', 'Format')}</span>
          <span class="docapp-insp-v">${kindLabel(_doc.kind)}</span>
        </div>
        <div class="docapp-insp-kv">
          <span class="docapp-insp-k">${t('docapp.inspector_size', 'Size')}</span>
          <span class="docapp-insp-v">${formatBytes(_doc.size || 0)}</span>
        </div>
      </div>

      <div class="docapp-insp-sec">
        <h3 class="docapp-insp-sec-title">${t('docapp.inspector_file_actions', 'File actions')}</h3>
        <div class="docapp-insp-actions">
          <button
            type="button"
            class="docapp-btn"
            data-docapp-act="toggle-rename"
            title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.rename_btn', 'Rename')}"
            ${ro ? raw('disabled') : raw('')}
          >
            ${t('docapp.rename_btn', 'Rename')}
          </button>
          <button type="button" class="docapp-btn" data-docapp-act="toggle-saveas">
            ${t('docapp.save_as_btn', 'Save as')}
          </button>
        </div>
        ${
          _renameOpen && !ro
            ? html`
              <form id="docapp-rename-form" class="docapp-insp-form">
                <label class="docapp-label" for="docapp-rename-input">${t('docapp.rename_label', 'New file name')}</label>
                <input
                  id="docapp-rename-input"
                  class="docapp-input"
                  type="text"
                  value="${_renameValue}"
                  required
                />
                <div class="docapp-insp-form-row">
                  <button
                    type="submit"
                    class="docapp-btn is-primary"
                    title="${_saving ? t('docapp.saving', 'Saving...') : t('docapp.rename_apply', 'Apply rename')}"
                    ${_saving ? raw('disabled') : raw('')}
                  >
                    ${t('docapp.rename_apply', 'Apply rename')}
                  </button>
                  <button type="button" class="docapp-btn is-ghost" data-docapp-act="toggle-rename">
                    ${t('docapp.cancel', 'Cancel')}
                  </button>
                </div>
              </form>
            `
            : raw('')
        }
        ${
          _saveAsOpen
            ? html`
              <form id="docapp-saveas-form" class="docapp-insp-form">
                <label class="docapp-label" for="docapp-saveas-name">${t('docapp.file_name', 'File name')}</label>
                <input
                  id="docapp-saveas-name"
                  class="docapp-input"
                  type="text"
                  value="${_saveAsName}"
                  required
                />
                <label class="docapp-label" for="docapp-saveas-folder">${t('docapp.save_folder', 'Folder path')}</label>
                <div class="docapp-saveas-folder-row">
                  <input
                    id="docapp-saveas-folder"
                    class="docapp-input"
                    type="text"
                    value="${_saveAsFolder}"
                    required
                  />
                  <button
                    type="button"
                    class="docapp-btn"
                    data-docapp-act="pick-saveas-folder"
                    title="${t('docapp.browse_folder', 'Choose folder')}"
                  >
                    ${svgIcon('folder', 'docapp-svg-sm')}
                    <span>${t('docapp.browse_folder', 'Choose folder')}</span>
                  </button>
                </div>
                <div class="docapp-insp-form-row">
                  <button
                    type="submit"
                    class="docapp-btn is-primary"
                    title="${_saving ? t('docapp.saving', 'Saving...') : t('docapp.save_as_apply', 'Save copy')}"
                    ${_saving ? raw('disabled') : raw('')}
                  >
                    ${t('docapp.save_as_apply', 'Save copy')}
                  </button>
                  <button type="button" class="docapp-btn is-ghost" data-docapp-act="toggle-saveas">
                    ${t('docapp.cancel', 'Cancel')}
                  </button>
                </div>
              </form>
            `
            : raw('')
        }
      </div>

      <div class="docapp-insp-sec">
        <h3 class="docapp-insp-sec-title">${t('docapp.inspector_safety', 'Conflict safety')}</h3>
        <p class="docapp-insp-note">
          ${t('docapp.inspector_etag_note', 'ETag protection active. Changes on disk prompt before overwriting.')}
        </p>
      </div>

      <div class="docapp-insp-sec" role="region" aria-label="${t('docapp.versions_title', 'Earlier versions')}">
        <div class="docapp-insp-head">
          <h3 class="docapp-insp-sec-title">${t('docapp.versions_title', 'Earlier versions')}</h3>
          <button type="button" class="docapp-btn is-ghost" data-docapp-act="load-versions">
            ${t('docapp.reload', 'Reload')}
          </button>
        </div>
        ${
          _versionsLoading
            ? html`<div class="docapp-empty">${t('docapp.loading', 'Loading...')}</div>`
            : !_versions.length
              ? html`<p class="docapp-insp-note">
                ${t('docapp.versions_empty', 'No earlier snapshot versions found for this document.')}
              </p>`
              : html`
                <div class="docapp-version-list">
                  ${_versions.map((v) => {
                    const label = v.label || formatDateTime((v.created || v.mtime || 0) * 1000);
                    const dlUrl = signedUrl(
                      `/api/fs/versions/download?path=${encodeURIComponent(_doc.path)}&version=${encodeURIComponent(v.id)}`,
                      SHORT_URL_SECS
                    );
                    return html`
                      <div class="docapp-version-row">
                        <div class="docapp-version-meta">${label} · ${formatBytes(v.size || 0)}</div>
                        <div class="docapp-version-acts">
                          <a class="docapp-version-dl" href="${dlUrl}" target="_blank" rel="noopener noreferrer">
                            ${t('docapp.download_version', 'Download copy')}
                          </a>
                          ${
                            _versionsCanCopy
                              ? html`
                                <button type="button" class="docapp-btn is-ghost" data-docapp-ver-copy="${v.id}">
                                  ${t('docapp.restore_copy', 'Restore copy')}
                                </button>
                              `
                              : raw('')
                          }
                          ${
                            _versionsCanReplace
                              ? html`
                                <button type="button" class="docapp-btn is-ghost is-danger" data-docapp-ver-replace="${v.id}">
                                  ${t('docapp.restore_replace', 'Replace')}
                                </button>
                              `
                              : raw('')
                          }
                        </div>
                      </div>
                    `;
                  })}
                </div>
              `
        }
      </div>

      <div class="docapp-insp-sec">
        <h3 class="docapp-insp-sec-title">${t('docapp.inspector_export', 'Export and tools')}</h3>
        <div class="docapp-insp-actions">
          ${
            _doc.kind === 'doc'
              ? html`
                <button type="button" class="docapp-btn" data-docapp-act="export-html">
                  ${t('docapp.export_html', 'Export HTML')}
                </button>
                <button type="button" class="docapp-btn" data-docapp-act="print-doc">
                  ${t('docapp.print_pdf', 'Print / PDF')}
                </button>
              `
              : raw('')
          }
          ${
            _doc.kind === 'sheet'
              ? html`<button type="button" class="docapp-btn" data-docapp-act="export-csv">
                ${t('docapp.export_csv', 'Export CSV')}
              </button>`
              : raw('')
          }
          ${
            eng?.installed
              ? html`<button type="button" class="docapp-btn" data-docapp-act="open-engine">
                ${t('docapp.inspector_open_engine', 'Open in {name}', { name: engName })}
              </button>`
              : html`<button type="button" class="docapp-btn is-ghost" data-docapp-act="open-engine">
                ${t('docapp.engine_add_apps', 'Add Collabora in Apps')} ›
              </button>`
          }
        </div>
      </div>
    </aside>
  `;
}

function formatDocCountsText(content) {
  const words = countWords(content);
  const chars = (content || '').length;
  const mins = readingTimeMinutes(words);
  const base = `${t('docapp.word_count', '{n, plural, one {# word} other {# words}}', { n: words })} · ${t('docapp.char_count', '{n, plural, one {# character} other {# characters}}', { n: chars })}`;
  return mins > 0 ? `${base} · ${t('docapp.read_time', '~{n} min read', { n: formatNumber(mins) })}` : base;
}

function renderDocWorkspace() {
  if (!_doc) return raw('');
  const ro = !_doc.writable;
  const headings = [
    ['h1', t('docapp.fmt_heading_n', 'Heading {n}', { n: formatNumber(1) })],
    ['h2', t('docapp.fmt_heading_n', 'Heading {n}', { n: formatNumber(2) })],
    ['h3', t('docapp.fmt_heading_n', 'Heading {n}', { n: formatNumber(3) })],
  ];
  const fmtBtns = [
    ['bold', t('docapp.fmt_bold', 'Bold')],
    ['italic', t('docapp.fmt_italic', 'Italic')],
    ['list', t('docapp.fmt_list', 'List')],
    ['checklist', t('docapp.fmt_checklist', 'Checklist')],
    ['code', t('docapp.fmt_code', 'Code')],
    ['quote', t('docapp.fmt_quote', 'Quote')],
    ['callout', t('docapp.fmt_callout', 'Callout')],
    ['table', t('docapp.fmt_table', 'Table')],
    ['link', t('docapp.fmt_link', 'Link')],
  ];
  return html`
    <div class="docapp-subtoolbar" role="toolbar" aria-label="${t('docapp.doc_toolbar', 'Document formatting')}">
      ${renderUndoRedoButtons(ro)}
      <span class="docapp-tool-sep" aria-hidden="true"></span>
      <select
        id="docapp-heading-select"
        class="docapp-heading-select"
        aria-label="${t('docapp.fmt_heading', 'Heading')}"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.fmt_heading', 'Heading')}"
        ${ro ? raw('disabled') : raw('')}
      >
        <option value="" selected>${t('docapp.fmt_heading', 'Heading')}</option>
        ${headings.map(([code, label]) => html`<option value="${code}">${label}</option>`)}
      </select>
      ${fmtBtns.map(
        ([code, label]) => html`
          <button
            type="button"
            class="docapp-btn is-ghost"
            data-docapp-fmt="${code}"
            title="${ro ? t('docapp.read_only', 'Read-only') : label}"
            ${ro ? raw('disabled') : raw('')}
          >
            ${label}
          </button>
        `
      )}
      <span class="docapp-spacer"></span>
      <button
        type="button"
        class="docapp-btn is-ghost ${_findOpen ? 'is-active' : ''}"
        data-docapp-act="toggle-find"
        aria-pressed="${_findOpen ? 'true' : 'false'}"
      >
        ${t('docapp.find_btn', 'Find')}
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost ${_inspectorOpen ? 'is-active' : ''}"
        data-docapp-act="toggle-outline"
        aria-pressed="${_inspectorOpen ? 'true' : 'false'}"
      >
        ${t('docapp.outline_btn', 'Outline')}
      </button>
      <button type="button" class="docapp-btn is-ghost" data-docapp-act="print-doc">
        ${t('docapp.print_pdf', 'Print / PDF')}
      </button>
      <button type="button" class="docapp-btn" data-docapp-act="export-html">
        ${t('docapp.save_web_page', 'Save as web page')}
      </button>
    </div>

    ${renderFindBar()}

    <div class="docapp-doc-canvas">
      <div class="docapp-doc-body ${_docMode === 'split' ? 'is-split' : ''}">
        ${
          _docMode !== 'preview'
            ? html`
              <div class="docapp-doc-sheet">
                <textarea
                  id="docapp-doc-textarea"
                  class="docapp-textarea"
                  aria-label="${t('docapp.doc_editor_label', 'Document Markdown editor')}"
                  ${ro ? raw('readonly') : raw('')}
                >${_doc.content}</textarea>
              </div>
            `
            : raw('')
        }
        ${
          _docMode !== 'edit'
            ? html`
              <div class="docapp-doc-sheet">
                <div class="docapp-preview-pane docapp-prose" aria-label="${t('docapp.doc_preview_label', 'Document preview')}">
                  ${raw(renderDocMarkdown(_doc.content, { readOnly: ro }))}
                </div>
              </div>
            `
            : raw('')
        }
      </div>
    </div>

    <div class="docapp-statusbar">
      <span id="docapp-doc-counts">${formatDocCountsText(_doc.content)}</span>
      <span class="docapp-statusbar-path" title="${_doc.path}">${docFolderWords(_doc.path)}</span>
    </div>
  `;
}

function renderSheetWorkspace() {
  if (!_doc) return raw('');
  const ro = !_doc.writable;
  const cur = activeSheet();
  const rows = cur.rows.length ? cur.rows : [['']];
  const colCount = Math.max(1, ...rows.map((r) => r.length));
  const evaluated = evaluateActiveSheet();
  const selAddr = `${colIndexToLetter(_selCol)}${_selRow + 1}`;
  const selRaw = rows[_selRow]?.[_selCol] ?? '';
  const selEval = evaluated[_selRow]?.[_selCol];
  const selFmt = cur.formats[`${_selRow}:${_selCol}`] || {};
  const selNumFmt = selFmt.num || 'auto';
  const selAlignLabel =
    selFmt.align === 'left'
      ? t('docapp.align_left', 'Align left')
      : selFmt.align === 'center'
        ? t('docapp.align_center', 'Align center')
        : selFmt.align === 'right'
          ? t('docapp.align_right', 'Align right')
          : t('docapp.align_btn', 'Align');
  const multi = isMultiSheetBook();

  return html`
    <div class="docapp-subtoolbar" role="toolbar" aria-label="${t('docapp.sheet_toolbar', 'Spreadsheet tools')}">
      ${renderUndoRedoButtons(ro)}
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-sheet="add-row"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.add_row', '+ Row')}"
        ${ro ? raw('disabled') : raw('')}
      >
        ${t('docapp.add_row', '+ Row')}
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-sheet="del-row"
        data-mobile-overflow="1"
        title="${ro || rows.length <= 1 ? t('docapp.cannot_remove_last', 'Cannot remove the last row') : t('docapp.del_row', '- Row')}"
        ${ro || rows.length <= 1 ? raw('disabled') : raw('')}
      >
        ${t('docapp.del_row', '- Row')}
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-sheet="add-col"
        data-mobile-overflow="1"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.add_col', '+ Column')}"
        ${ro ? raw('disabled') : raw('')}
      >
        ${t('docapp.add_col', '+ Column')}
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-sheet="del-col"
        data-mobile-overflow="1"
        title="${ro || colCount <= 1 ? t('docapp.cannot_remove_last_col', 'Cannot remove the last column') : t('docapp.del_col', '- Column')}"
        ${ro || colCount <= 1 ? raw('disabled') : raw('')}
      >
        ${t('docapp.del_col', '- Column')}
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost ${selFmt.bold ? 'is-active' : ''}"
        data-docapp-sheet-fmt="bold"
        aria-pressed="${selFmt.bold ? 'true' : 'false'}"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.fmt_bold', 'Bold')}"
        ${ro ? raw('disabled') : raw('')}
      >
        <strong>${t('docapp.fmt_bold_short', 'B')}</strong>
      </button>
      <select
        id="docapp-cell-numfmt"
        data-mobile-overflow="1"
        class="docapp-select docapp-tool-select"
        aria-label="${t('docapp.numfmt_label', 'Number format')}"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.numfmt_label', 'Number format')}"
        ${ro ? raw('disabled') : raw('')}
      >
        <option value="auto" ${selNumFmt === 'auto' ? raw('selected') : raw('')}>${t('docapp.numfmt_auto', 'Auto')}</option>
        <option value="currency" ${selNumFmt === 'currency' ? raw('selected') : raw('')}>${t('docapp.numfmt_currency', 'Currency')}</option>
        <option value="percent" ${selNumFmt === 'percent' ? raw('selected') : raw('')}>${t('docapp.numfmt_percent', 'Percent')}</option>
        <option value="fixed2" ${selNumFmt === 'fixed2' ? raw('selected') : raw('')}>${t('docapp.numfmt_fixed2', '2 Decimals')}</option>
      </select>
      <button
        type="button"
        class="docapp-btn is-ghost ${selFmt.align ? 'is-active' : ''}"
        data-docapp-sheet-fmt="align"
        data-mobile-overflow="1"
        title="${ro ? t('docapp.read_only', 'Read-only') : selAlignLabel}"
        ${ro ? raw('disabled') : raw('')}
      >
        ${selAlignLabel}
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost ${cur.freeze_header ? 'is-active' : ''}"
        data-docapp-sheet="freeze"
        data-mobile-overflow="1"
        aria-pressed="${cur.freeze_header ? 'true' : 'false'}"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.freeze_row1', 'Freeze Row 1')}"
        ${ro ? raw('disabled') : raw('')}
      >
        ${t('docapp.freeze_row1', 'Freeze Row 1')}
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-sheet="sort-asc"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.sort_asc', 'Sort A→Z')}"
        ${ro ? raw('disabled') : raw('')}
      >
        ${t('docapp.sort_asc', 'Sort A→Z')}
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-sheet="sort-desc"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.sort_desc', 'Sort Z→A')}"
        ${ro ? raw('disabled') : raw('')}
      >
        ${t('docapp.sort_desc', 'Sort Z→A')}
      </button>
      <span class="docapp-spacer"></span>
      <input
        id="docapp-csv-file-input"
        type="file"
        accept=".csv,.tsv,text/csv,text/tab-separated-values"
        hidden
      />
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-sheet="import-csv"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.import_csv', 'Import CSV')}"
        ${ro ? raw('disabled') : raw('')}
      >
        ${t('docapp.import_csv', 'Import CSV')}
      </button>
      <button type="button" class="docapp-btn" data-docapp-act="export-csv">
        ${t('docapp.export_csv', 'Export CSV')}
      </button>
    </div>

    <div class="docapp-fx-bar">
      <span class="docapp-fx-addr" id="docapp-fx-addr">${selAddr}</span>
      <label class="docapp-fx-label" for="docapp-fx-input">fx</label>
      <input
        id="docapp-fx-input"
        class="docapp-input docapp-fx-input"
        type="text"
        value="${selRaw}"
        aria-label="${t('docapp.formula_bar_label', 'Formula bar for {cell}', { cell: selAddr })}"
        placeholder="${t('docapp.formula_placeholder', 'Value or formula (e.g. =SUM(A1:A5))')}"
        ${ro ? raw('readonly') : raw('')}
      />
      <span class="docapp-fx-val" id="docapp-fx-val">
        ${selEval && selEval.isFormula ? `= ${formatCellDisplay(selEval, selFmt)}` : ''}
      </span>
      <div
        id="docapp-fx-ac"
        class="docapp-fx-ac"
        role="listbox"
        aria-label="${t('docapp.formula_suggestions', 'Formula suggestions')}"
        hidden
      ></div>
    </div>

    <div class="docapp-sheet-stage">
      <div
        class="docapp-sheet-wrap"
        id="docapp-sheet-wrap"
        role="region"
        tabindex="0"
        aria-label="${t('docapp.sheet_grid_label', 'Spreadsheet grid')}"
      >
        <table class="docapp-sheet-table ${cur.freeze_header ? 'is-frozen-header' : ''}">
          <thead>
            <tr>
              <th scope="col" class="docapp-corner">
                <span class="docapp-sr-only">${t('docapp.row_header_col', 'Row')}</span>
              </th>
              ${Array.from({ length: colCount }, (_, c) => html`<th scope="col">${colIndexToLetter(c)}</th>`)}
            </tr>
          </thead>
          <tbody>
            ${rows.map(
              (row, r) => html`
                <tr class="${cur.freeze_header && r === 0 ? 'docapp-frozen-row' : ''}">
                  <th scope="row" class="docapp-row-head">${formatNumber(r + 1)}</th>
                  ${Array.from({ length: colCount }, (_, c) => {
                    const isSel = r === _selRow && c === _selCol;
                    const ev = evaluated[r]?.[c] || { display: '', value: '', isFormula: false, error: '' };
                    const cellFmt = cur.formats[`${r}:${c}`];
                    const shown = formatCellDisplay(ev, cellFmt);
                    const cellAddr = `${colIndexToLetter(c)}${r + 1}`;
                    if (isSel && _editingCell && !ro) {
                      return html`
                        <td>
                          <input
                            id="docapp-active-cell"
                            class="docapp-cell-input"
                            type="text"
                            data-cell-r="${r}"
                            data-cell-c="${c}"
                            value="${row[c] ?? ''}"
                            aria-label="${t('docapp.cell_edit_label', 'Edit cell {cell}', { cell: cellAddr })}"
                          />
                        </td>
                      `;
                    }
                    const btnCls = [
                      'docapp-cell-btn',
                      isSel ? 'is-selected' : '',
                      ev.isFormula ? 'is-formula' : '',
                      ev.error ? 'is-err' : '',
                      !cellFmt?.align && isNumericDisplay(ev.display) ? 'is-num' : '',
                      cellFmt?.bold ? 'is-bold' : '',
                      cellFmt?.align ? `is-align-${cellFmt.align}` : '',
                    ]
                      .filter(Boolean)
                      .join(' ');
                    return html`
                      <td>
                        <button
                          type="button"
                          class="${btnCls}"
                          data-docapp-cell="${r}:${c}"
                          aria-label="${cellAddr}: ${shown || t('docapp.empty_cell', 'empty')}"
                        >
                          ${shown}
                        </button>
                      </td>
                    `;
                  })}
                </tr>
              `
            )}
          </tbody>
        </table>
      </div>
    </div>

    ${
      multi
        ? html`
          <div class="docapp-sheet-tabbar" role="region" aria-label="${t('docapp.sheet_tabs_label', 'Sheets')}">
            <div class="docapp-sheet-tabs" role="tablist" aria-label="${t('docapp.sheet_tabs_label', 'Sheets')}">
              ${_sheets.map((tab, i) =>
                _sheetTabRenameIdx === i
                  ? html`
                    <input
                      id="docapp-sheet-tab-rename"
                      class="docapp-input docapp-tab-rename-input"
                      type="text"
                      value="${_sheetTabRenameVal}"
                      aria-label="${t('docapp.sheet_name_label', 'Sheet name')}"
                    />
                  `
                  : html`
                    <button
                      type="button"
                      role="tab"
                      class="docapp-sheet-tab ${i === _activeSheetIdx ? 'is-active' : ''}"
                      data-docapp-sheet-tab="${i}"
                      aria-selected="${i === _activeSheetIdx ? 'true' : 'false'}"
                    >
                      ${tab.name}
                    </button>
                  `
              )}
            </div>
            <div class="docapp-sheet-tab-acts">
              <button
                type="button"
                class="docapp-btn is-ghost"
                data-docapp-sheet="add-tab"
                title="${ro ? t('docapp.read_only', 'Read-only') : _sheets.length >= MAX_SHEETS ? t('docapp.sheet_limit_reached', 'Maximum of 20 sheets reached') : t('docapp.add_sheet', '+ Sheet')}"
                ${ro || _sheets.length >= MAX_SHEETS ? raw('disabled') : raw('')}
              >
                ${t('docapp.add_sheet', '+ Sheet')}
              </button>
              <button
                type="button"
                class="docapp-btn is-ghost"
                data-docapp-sheet="rename-tab"
                title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.rename_sheet', 'Rename')}"
                ${ro ? raw('disabled') : raw('')}
              >
                ${t('docapp.rename_sheet', 'Rename')}
              </button>
              <button
                type="button"
                class="docapp-btn is-ghost"
                data-docapp-sheet="dup-tab"
                title="${ro ? t('docapp.read_only', 'Read-only') : _sheets.length >= MAX_SHEETS ? t('docapp.sheet_limit_reached', 'Maximum of 20 sheets reached') : t('docapp.dup_sheet', 'Duplicate')}"
                ${ro || _sheets.length >= MAX_SHEETS ? raw('disabled') : raw('')}
              >
                ${t('docapp.dup_sheet', 'Duplicate')}
              </button>
              <button
                type="button"
                class="docapp-btn is-ghost is-danger"
                data-docapp-sheet="del-tab"
                title="${ro ? t('docapp.read_only', 'Read-only') : _sheets.length <= 1 ? t('docapp.cannot_del_last_sheet', 'Cannot delete the only sheet') : t('docapp.del_sheet', 'Delete')}"
                ${ro || _sheets.length <= 1 ? raw('disabled') : raw('')}
              >
                ${t('docapp.del_sheet', 'Delete')}
              </button>
            </div>
          </div>
        `
        : raw('')
    }

    <div class="docapp-statusbar">
      <span>${t('docapp.sheet_dims', '{rows, plural, one {# row} other {# rows}} × {cols, plural, one {# column} other {# columns}}', { rows: rows.length, cols: colCount })}</span>
      <span class="docapp-statusbar-path" title="${_doc.path}">${docFolderWords(_doc.path)}</span>
    </div>
  `;
}

function renderDeckWorkspace() {
  if (!_doc) return raw('');
  const ro = !_doc.writable;
  const total = _slides.length;
  const curSlide = _slides[_slideIdx] ?? '';
  const { body: slideBody, notes: slideNotes } = splitSlideNotes(curSlide);

  return html`
    <div class="docapp-subtoolbar" role="toolbar" aria-label="${t('docapp.deck_toolbar', 'Presentation controls')}">
      ${renderUndoRedoButtons(ro)}
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-deck="add"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.add_slide', '+ Slide')}"
        ${ro ? raw('disabled') : raw('')}
      >
        ${t('docapp.add_slide', '+ Slide')}
      </button>
      <select
        id="docapp-slide-layout"
        class="docapp-select docapp-tool-select"
        aria-label="${t('docapp.layout_label', 'Slide layout')}"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.layout_label', 'Slide layout')}"
        ${ro ? raw('disabled') : raw('')}
      >
        <option value="">${t('docapp.layout_insert', '+ Layout')}</option>
        <option value="title">${t('docapp.layout_title', 'Title Slide')}</option>
        <option value="bullets">${t('docapp.layout_bullets', 'Bullets')}</option>
        <option value="two_col">${t('docapp.layout_two_col', 'Two Columns')}</option>
        <option value="quote">${t('docapp.layout_quote', 'Quote / Metric')}</option>
        <option value="table">${t('docapp.layout_table', 'Comparison Table')}</option>
      </select>
      <select
        id="docapp-deck-theme"
        class="docapp-select docapp-tool-select"
        aria-label="${t('docapp.deck_theme_label', 'Deck theme')}"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.deck_theme_label', 'Deck theme')}"
        ${ro ? raw('disabled') : raw('')}
      >
        <option value="default" ${_deckTheme === 'default' ? raw('selected') : raw('')}>${t('docapp.theme_default', 'Default')}</option>
        <option value="lagoon" ${_deckTheme === 'lagoon' ? raw('selected') : raw('')}>${t('docapp.theme_lagoon', 'Lagoon')}</option>
        <option value="midnight" ${_deckTheme === 'midnight' ? raw('selected') : raw('')}>${t('docapp.theme_midnight', 'Midnight')}</option>
        <option value="paper" ${_deckTheme === 'paper' ? raw('selected') : raw('')}>${t('docapp.theme_paper', 'Paper')}</option>
        <option value="slate" ${_deckTheme === 'slate' ? raw('selected') : raw('')}>${t('docapp.theme_slate', 'Slate')}</option>
      </select>
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-deck="duplicate"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.duplicate_slide', 'Duplicate')}"
        ${ro ? raw('disabled') : raw('')}
      >
        ${t('docapp.duplicate_slide', 'Duplicate')}
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-deck="up"
        title="${ro || _slideIdx <= 0 ? t('docapp.already_first', 'Already first slide') : t('docapp.move_up', 'Move Up')}"
        ${ro || _slideIdx <= 0 ? raw('disabled') : raw('')}
      >
        ${t('docapp.move_up', 'Move Up')}
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-deck="down"
        title="${ro || _slideIdx >= total - 1 ? t('docapp.already_last', 'Already last slide') : t('docapp.move_down', 'Move Down')}"
        ${ro || _slideIdx >= total - 1 ? raw('disabled') : raw('')}
      >
        ${t('docapp.move_down', 'Move Down')}
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost is-danger"
        data-docapp-deck="delete"
        title="${ro || total <= 1 ? t('docapp.cannot_delete_last_slide', 'Cannot delete the only slide') : t('docapp.delete_slide', 'Delete')}"
        ${ro || total <= 1 ? raw('disabled') : raw('')}
      >
        ${t('docapp.delete_slide', 'Delete')}
      </button>
      <span class="docapp-spacer"></span>
      <button
        type="button"
        class="docapp-btn is-ghost ${_findOpen ? 'is-active' : ''}"
        data-docapp-act="toggle-find"
        aria-pressed="${_findOpen ? 'true' : 'false'}"
      >
        ${t('docapp.find_btn', 'Find')}
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost ${_notesOpen ? 'is-active' : ''}"
        data-docapp-deck="toggle-notes"
        aria-pressed="${_notesOpen ? 'true' : 'false'}"
      >
        ${t('docapp.notes_toggle', 'Notes')}
      </button>
      <span class="docapp-pill is-neutral">
        ${t('docapp.slide_counter', 'Slide {cur} of {total}', { cur: formatNumber(_slideIdx + 1), total: formatNumber(total) })}
      </span>
    </div>

    ${renderFindBar()}

    <div class="docapp-deck-body">
      <aside class="docapp-slide-strip" aria-label="${t('docapp.slides_list', 'Slides')}">
        ${_slides.map(
          (sl, i) => html`
            <button
              type="button"
              class="docapp-slide-thumb ${i === _slideIdx ? 'is-active' : ''}"
              data-docapp-slide="${i}"
              aria-current="${i === _slideIdx ? 'true' : 'false'}"
            >
              <span class="docapp-slide-num">${formatNumber(i + 1)}</span>
              <span class="docapp-slide-excerpt">${slideTitleExcerpt(sl, i)}</span>
            </button>
          `
        )}
      </aside>
      <div class="docapp-deck-editor">
        <textarea
          id="docapp-slide-textarea"
          class="docapp-textarea"
          aria-label="${t('docapp.slide_editor_label', 'Slide Markdown editor')}"
          ${ro ? raw('readonly') : raw('')}
        >${curSlide}</textarea>
        ${
          _notesOpen
            ? html`
              <div class="docapp-notes-drawer">
                <label class="docapp-label" for="docapp-slide-notes">${t('docapp.speaker_notes', 'Speaker notes')}</label>
                <textarea
                  id="docapp-slide-notes"
                  class="docapp-notes-textarea"
                  placeholder="${t('docapp.notes_placeholder', 'Write speaker notes for this slide...')}"
                  ${ro ? raw('readonly') : raw('')}
                >${slideNotes}</textarea>
              </div>
            `
            : html`
              <div class="docapp-deck-hint">
                ${t('docapp.speaker_notes_empty', 'Add speaker notes after a ??? line on any slide.')}
              </div>
            `
        }
      </div>
      <div class="docapp-slide-stage-wrap">
        <div
          class="docapp-slide-canvas docapp-prose is-theme-${_deckTheme}"
          aria-label="${t('docapp.slide_preview_label', 'Slide preview')}"
        >
          ${raw(renderDocMarkdown(slideBody, { readOnly: true }))}
        </div>
      </div>
    </div>

    <div class="docapp-statusbar">
      <span>${t('docapp.slide_counter', 'Slide {cur} of {total}', { cur: formatNumber(_slideIdx + 1), total: formatNumber(total) })}</span>
      <span class="docapp-statusbar-path" title="${_doc.path}">${docFolderWords(_doc.path)}</span>
    </div>
  `;
}

function renderPresenterOverlay() {
  if (!_presenting || !_doc || _doc.kind !== 'deck') return raw('');
  const total = _slides.length;
  const curSlide = _slides[_slideIdx] ?? '';
  const { body, notes } = splitSlideNotes(curSlide);
  const hasNext = _slideIdx < total - 1;
  const nextBody = hasNext ? splitSlideNotes(_slides[_slideIdx + 1] ?? '').body : '';

  return html`
    <div
      class="docapp-presenter${isPhoneShell() ? ' kb-phone-fullscreen' : ''}"
      id="docapp-presenter"
      tabindex="-1"
      role="dialog"
      aria-modal="true"
      aria-label="${t('docapp.presenter_title', 'Presenter view')}"
    >
      <progress
        class="docapp-pres-progress"
        value="${_slideIdx + 1}"
        max="${total}"
        aria-label="${t('docapp.pres_progress_label', 'Presentation progress')}"
      ></progress>
      <div class="docapp-presenter-stage">
        <div class="docapp-presenter-main-row">
          <div class="docapp-presenter-slide docapp-prose is-theme-${_deckTheme}">
            ${raw(renderDocMarkdown(body, { readOnly: true }))}
          </div>
          <div class="docapp-presenter-next" aria-label="${t('docapp.pres_next_preview', 'Next slide')}">
            <span class="docapp-presenter-notes-label">${t('docapp.pres_next_preview', 'Next slide')}</span>
            <div class="docapp-presenter-next-slide docapp-prose is-theme-${_deckTheme}">
              ${
                hasNext
                  ? raw(renderDocMarkdown(nextBody, { readOnly: true }))
                  : html`<p class="docapp-insp-note">${t('docapp.pres_end', 'End of presentation')}</p>`
              }
            </div>
          </div>
        </div>
        <div class="docapp-presenter-notes" aria-label="${t('docapp.speaker_notes', 'Speaker notes')}">
          <span class="docapp-presenter-notes-label">${t('docapp.speaker_notes', 'Speaker notes')}</span>
          <p class="docapp-presenter-notes-body">
            ${notes || t('docapp.speaker_notes_empty', 'Add speaker notes after a ??? line on any slide.')}
          </p>
        </div>
      </div>
      <div class="docapp-presenter-bar">
        <div class="docapp-studio-actions">
          <button
            type="button"
            class="docapp-btn"
            data-docapp-pres="prev"
            title="${_slideIdx <= 0 ? t('docapp.already_first', 'Already first slide') : t('docapp.prev_slide', 'Previous')}"
            ${_slideIdx <= 0 ? raw('disabled') : raw('')}
          >
            ${t('docapp.prev_slide', 'Previous')}
          </button>
          <span class="docapp-pres-counter" id="docapp-pres-counter">
            ${t('docapp.slide_counter', 'Slide {cur} of {total}', { cur: formatNumber(_slideIdx + 1), total: formatNumber(total) })}
          </span>
        </div>
        <div class="docapp-pres-timer-wrap">
          <span class="docapp-pres-timer" id="docapp-pres-timer">${formatTimerMMSS(_presElapsedSec)}</span>
          <button type="button" class="docapp-btn is-ghost" data-docapp-pres="toggle-timer">
            ${_presTimerPaused ? t('docapp.pres_timer_resume', 'Resume') : t('docapp.pres_timer_pause', 'Pause')}
          </button>
          <button type="button" class="docapp-btn is-ghost" data-docapp-pres="reset-timer">
            ${t('docapp.pres_timer_reset', 'Reset')}
          </button>
        </div>
        <div class="docapp-studio-actions">
          <button type="button" class="docapp-btn is-ghost" data-docapp-pres="fullscreen">
            ${t('docapp.pres_fullscreen', 'Fullscreen')}
          </button>
          <button
            type="button"
            class="docapp-btn"
            data-docapp-pres="next"
            title="${_slideIdx >= total - 1 ? t('docapp.already_last', 'Already last slide') : t('docapp.next_slide', 'Next')}"
            ${_slideIdx >= total - 1 ? raw('disabled') : raw('')}
          >
            ${t('docapp.next_slide', 'Next')}
          </button>
          <button type="button" class="docapp-btn is-primary" data-docapp-pres="exit">
            ${t('docapp.exit_present', 'Exit')}
          </button>
        </div>
      </div>
    </div>
  `;
}

function attachSideScrollers(shell) {
  clearSideScrollers();
  clearMobilePrimitives();
  const scrollers = shell.querySelectorAll('.docapp-template-strip, #docapp-sheet-wrap, .docapp-slide-strip');
  for (const el of scrollers) {
    _sideScrollStops.push(watchSideScroll(el));
  }
  for (const chipBar of shell.querySelectorAll('.docapp-chips-row, .docapp-seg, .docapp-sheet-tabs')) {
    const ctrl = attachFilterChipBar(/** @type {HTMLElement} */ (chipBar));
    _mobilePrimitiveStops.push(() => ctrl.destroy());
  }
  for (const bar of shell.querySelectorAll('.docapp-studio-actions, .docapp-subtoolbar')) {
    if (bar.querySelector('[data-mobile-overflow]')) {
      const ctrl = attachMobileOverflowBar(/** @type {HTMLElement} */ (bar));
      _mobilePrimitiveStops.push(() => ctrl.destroy());
    } else {
      _sideScrollStops.push(watchSideScroll(bar));
    }
  }
}

function renderAll() {
  clearInputTimers();
  const shell = document.getElementById('docapp-shell');
  if (!shell) return;

  const titleEl = document.getElementById('docapp-win-title');
  if (titleEl) {
    titleEl.textContent = _view === 'editor' && _doc ? `${plainDocName(_doc.name)} — ${appTitle()}` : appTitle();
  }

  const banners = html`
    ${
      _pendingDraft && _view === 'editor' && _doc
        ? html`
          <div class="docapp-banner docapp-banner-info" role="status">
            <span>${t('docapp.draft_found', 'An unsaved draft from this session was found for this document.')}</span>
            <span class="docapp-spacer"></span>
            <button type="button" class="docapp-btn is-primary" data-docapp-act="restore-draft">
              ${t('docapp.draft_restore', 'Restore draft')}
            </button>
            <button type="button" class="docapp-btn is-ghost" data-docapp-act="discard-draft">
              ${t('docapp.draft_discard', 'Discard draft')}
            </button>
          </div>
        `
        : raw('')
    }
    ${
      _conflict
        ? html`
          <div class="docapp-banner docapp-banner-warn" role="alert">
            <span>${_errorMsg}</span>
            <span class="docapp-spacer"></span>
            <button type="button" class="docapp-btn" data-docapp-act="reload">${t('docapp.reload', 'Reload')}</button>
            <button type="button" class="docapp-btn is-danger" data-docapp-act="force-save">
              ${t('docapp.overwrite', 'Overwrite')}
            </button>
          </div>
        `
        : raw('')
    }
    ${
      _asleepPath
        ? html`
          <div class="docapp-banner docapp-banner-warn" role="alert" data-docapp-asleep="${_asleepPath}">
            <span>${t('docapp.drive_asleep', "This file's disk is asleep, so it wasn't opened automatically.")}</span>
            <span class="docapp-spacer"></span>
            <button type="button" class="docapp-btn is-primary" data-docapp-act="wake-reopen">
              ${t('docapp.wake_reopen', 'Wake & reopen')}
            </button>
          </div>
        `
        : raw('')
    }
    ${
      _importWarnings.length
        ? html`
          <div class="docapp-banner docapp-banner-info" role="status" data-docapp-import-warnings="1">
            <span class="docapp-banner-notes">
              <strong>${t('docapp.import_warnings_title', 'Imported with notes:')}</strong>
              ${_importWarnings.join(' · ')}
            </span>
            <span class="docapp-spacer"></span>
            <button type="button" class="docapp-btn is-ghost" data-docapp-act="dismiss-import-warnings">
              ${t('docapp.dismiss', 'Dismiss')}
            </button>
          </div>
        `
        : raw('')
    }
    ${
      _errorMsg && !_conflict
        ? html`
          <div class="docapp-banner docapp-banner-err" role="alert">
            <span>${_errorMsg}</span>
            <span class="docapp-spacer"></span>
            <button type="button" class="docapp-btn is-ghost" data-docapp-act="dismiss-error">
              ${t('docapp.dismiss', 'Dismiss')}
            </button>
          </div>
        `
        : raw('')
    }
  `;

  const frameCls = [
    'docapp-frame',
    _sidebarCollapsed && _view === 'editor' ? 'is-sidebar-collapsed' : '',
    _drawerOpen ? 'is-drawer-open' : '',
  ]
    .filter(Boolean)
    .join(' ');

  if (_view === 'home' || !_doc) {
    const prevMainScroll = document.getElementById('docapp-main')?.scrollTop || 0;
    const prevSearchEl = /** @type {HTMLInputElement | null} */ (document.getElementById('docapp-search-input'));
    const searchFocused = Boolean(prevSearchEl && document.activeElement === prevSearchEl);
    const selStart = searchFocused ? prevSearchEl.selectionStart : null;
    const selEnd = searchFocused ? prevSearchEl.selectionEnd : null;
    shell.innerHTML = html`
      <div class="${frameCls}">
        ${renderSidebar()}
        <main id="docapp-main" class="docapp-main">
          ${banners}
          ${renderHome()}
        </main>
      </div>
    `;
    attachSideScrollers(shell);
    const nextMain = document.getElementById('docapp-main');
    if (nextMain && prevMainScroll > 0) nextMain.scrollTop = prevMainScroll;
    if (searchFocused) {
      const nextSearch = /** @type {HTMLInputElement | null} */ (document.getElementById('docapp-search-input'));
      if (nextSearch) {
        nextSearch.focus();
        if (selStart !== null && selEnd !== null) nextSearch.setSelectionRange(selStart, selEnd);
      }
    }
    syncPresenterFullscreen();
    syncPhoneHeader();
    return;
  }

  const workspace =
    _doc.kind === 'sheet'
      ? renderSheetWorkspace()
      : _doc.kind === 'deck'
        ? renderDeckWorkspace()
        : renderDocWorkspace();

  shell.innerHTML = html`
    <div class="${frameCls}">
      ${renderSidebar()}
      <main id="docapp-main" class="docapp-main">
        ${renderStudioBar()}
        ${banners}
        <div class="docapp-studio-body">
          <div class="docapp-studio-main">${workspace}</div>
          ${renderInspector()}
        </div>
      </main>
      ${renderPresenterOverlay()}
    </div>
  `;

  attachSideScrollers(shell);
  syncPresenterFullscreen();
  syncPhoneHeader();

  if (_presenting) {
    const pres = document.getElementById('docapp-presenter');
    if (pres && !pres.contains(document.activeElement)) {
      pres.focus();
    }
  } else if (_editingCell) {
    const cellInp = /** @type {HTMLInputElement | null} */ (document.getElementById('docapp-active-cell'));
    if (cellInp) {
      cellInp.focus();
      if (_moveCellCaretEnd) {
        _moveCellCaretEnd = false;
        const endPos = cellInp.value.length;
        cellInp.setSelectionRange(endPos, endPos);
      }
    }
  } else if (_sheetTabRenameIdx !== null) {
    const inp = /** @type {HTMLInputElement | null} */ (document.getElementById('docapp-sheet-tab-rename'));
    if (inp) {
      inp.focus();
      inp.select();
    }
  }
}

function syncDirtyUi(win, { deferHeavy = false } = {}) {
  const saveBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-docapp-act="save"]'));
  if (saveBtn && _doc) {
    const ro = !_doc.writable;
    saveBtn.disabled = _saving || ro || !_dirty;
    saveBtn.title = ro
      ? t('docapp.read_only', 'Read-only')
      : !_dirty
        ? t('docapp.no_changes', 'No unsaved changes')
        : t('docapp.save_shortcut', 'Save (Ctrl+S)');
  }
  const undoBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-docapp-act="undo"]'));
  if (undoBtn && _doc) {
    const ro = !_doc.writable;
    undoBtn.disabled = ro || !_undoStack.length;
    undoBtn.title = ro
      ? t('docapp.read_only', 'Read-only')
      : !_undoStack.length
        ? t('docapp.undo_empty', 'Nothing to undo')
        : t('docapp.undo', 'Undo');
  }
  const redoBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-docapp-act="redo"]'));
  if (redoBtn && _doc) {
    const ro = !_doc.writable;
    redoBtn.disabled = ro || !_redoStack.length;
    redoBtn.title = ro
      ? t('docapp.read_only', 'Read-only')
      : !_redoStack.length
        ? t('docapp.redo_empty', 'Nothing to redo')
        : t('docapp.redo', 'Redo');
  }

  const unsavedBadge = document.getElementById('docapp-unsaved-badge');
  if (unsavedBadge) unsavedBadge.hidden = !_dirty;

  const savedBadge = document.getElementById('docapp-saved-badge');
  if (savedBadge) savedBadge.hidden = _dirty || !_doc?.writable;

  if (!deferHeavy) {
    if (_doc?.kind === 'doc') {
      const countsEl = document.getElementById('docapp-doc-counts');
      if (countsEl) {
        countsEl.textContent = formatDocCountsText(_doc.content);
      }
    } else if (_doc?.kind === 'deck') {
      const activeExcerpt = win.querySelector('.docapp-slide-thumb.is-active .docapp-slide-excerpt');
      if (activeExcerpt) activeExcerpt.textContent = slideTitleExcerpt(_slides[_slideIdx] ?? '', _slideIdx);
    } else if (_doc?.kind === 'sheet') {
      const cur = activeSheet();
      const evaluated = evaluateActiveSheet();
      const ev = evaluated[_selRow]?.[_selCol];
      const fmt = cur.formats[`${_selRow}:${_selCol}`];
      const fxVal = document.getElementById('docapp-fx-val');
      if (fxVal) fxVal.textContent = ev && ev.isFormula ? `= ${formatCellDisplay(ev, fmt)}` : '';
    }

    if (_findOpen) updateFindCountDom();
  }
  if (_dirty) scheduleDraftSave();
  syncPhoneHeader();
}

function refreshSheetGridInPlace() {
  const wrap = document.getElementById('docapp-sheet-wrap');
  if (!wrap || !_doc || _doc.kind !== 'sheet') return;
  const cur = activeSheet();
  const rows = cur.rows.length ? cur.rows : [['']];
  const colCount = Math.max(1, ...rows.map((r) => r.length));
  const evaluated = evaluateActiveSheet();
  const buttons = wrap.querySelectorAll('[data-docapp-cell]');
  for (const btn of buttons) {
    const [rStr, cStr] = (btn.getAttribute('data-docapp-cell') || '0:0').split(':');
    const r = parseInt(rStr, 10) || 0;
    const c = parseInt(cStr, 10) || 0;
    if (r >= rows.length || c >= colCount) continue;
    const ev = evaluated[r]?.[c] || { display: '', value: '', isFormula: false, error: '' };
    const fmt = cur.formats[`${r}:${c}`];
    const shown = formatCellDisplay(ev, fmt);
    btn.textContent = shown;
    btn.classList.toggle('is-formula', Boolean(ev.isFormula));
    btn.classList.toggle('is-err', Boolean(ev.error));
    btn.classList.toggle('is-num', !fmt?.align && isNumericDisplay(ev.display));
    btn.setAttribute('aria-label', `${colIndexToLetter(c)}${r + 1}: ${shown || t('docapp.empty_cell', 'empty')}`);
  }
}

function goHome(force = false) {
  if (!force && _dirty && _doc) {
    showDangerConfirm(
      t('docapp.unsaved_title', 'Discard unsaved changes?'),
      t('docapp.unsaved_msg', 'You have unsaved edits in "{name}". Continue without saving?', { name: _doc.name }),
      () => {
        if (_doc) clearStoredDraft(_doc.path);
        goHome(true);
      },
      () => {},
      { okText: t('docapp.discard_btn', 'Discard') }
    );
    return;
  }
  if (_doc && !_dirty) clearStoredDraft(_doc.path);
  exitPhonePresenter();
  clearDraftTimer();
  clearInputTimers();
  cleanupPrintRoot();
  _doc = null;
  _dirty = false;
  _conflict = false;
  _errorMsg = '';
  _versionsOpen = false;
  _inspectorOpen = false;
  _findOpen = false;
  _pendingDraft = null;
  _officeImport = null;
  _importWarnings = [];
  _sidebarCollapsed = false;
  _drawerOpen = false;
  _view = 'home';
  fetchHomeData();
}

function updateSheetCell(r, c, value) {
  const cur = activeSheet();
  while (cur.rows.length <= r) cur.rows.push([]);
  const colCount = Math.max(c + 1, ...cur.rows.map((row) => row.length));
  for (const row of cur.rows) {
    while (row.length < colCount) row.push('');
  }
  cur.rows[r][c] = String(value ?? '');
  _sheetRows = cur.rows;
  _dirty = true;
}

function confirmDiscardIfDirty(onProceed) {
  if (_dirty && _doc) {
    showDangerConfirm(
      t('docapp.unsaved_title', 'Discard unsaved changes?'),
      t('docapp.unsaved_msg', 'You have unsaved edits in "{name}". Continue without saving?', { name: _doc.name }),
      () => {
        if (_doc) clearStoredDraft(_doc.path);
        _dirty = false;
        onProceed();
      },
      () => {},
      { okText: t('docapp.discard_btn', 'Discard') }
    );
    return;
  }
  onProceed();
}

function exitEditorToHomeState() {
  exitPhonePresenter();
  clearDraftTimer();
  clearInputTimers();
  cleanupPrintRoot();
  if (_doc && !_dirty) clearStoredDraft(_doc.path);
  _doc = null;
  _dirty = false;
  _conflict = false;
  _errorMsg = '';
  _presenting = false;
  _versionsOpen = false;
  _inspectorOpen = false;
  _findOpen = false;
  _pendingDraft = null;
  _officeImport = null;
  _importWarnings = [];
  _sidebarCollapsed = false;
  _drawerOpen = false;
  _view = 'home';
}

function startCreate(kind) {
  if (!canCreateDocs()) return;
  const applyCreate = async () => {
    const defaultFolder = resolveDefaultFolder();
    const defaultFmt = kind === 'sheet' ? 'ksheet' : kind === 'deck' ? 'kdeck' : 'kdoc';
    if (_view !== 'home') exitEditorToHomeState();
    _createForm = {
      kind,
      folder: defaultFolder,
      name: '',
      formatHint: defaultFmt,
      blank: false,
      templateId: '',
    };
    _newMenuOpen = false;
    _drawerOpen = false;
    renderAll();
    await ensureTemplatesLoaded();
    if (isOpen() && _createForm) renderAll();
    /** @type {HTMLInputElement | null} */ (document.getElementById('docapp-new-name'))?.focus();
  };
  if (_view !== 'home') confirmDiscardIfDirty(() => void applyCreate());
  else void applyCreate();
}

function focusSelectedSheetCell(win) {
  const btn = /** @type {HTMLElement | null} */ (win.querySelector(`[data-docapp-cell="${_selRow}:${_selCol}"]`));
  btn?.focus();
}

function bindEvents(win) {
  win.addEventListener('click', async (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (!target) return;

    const winBtn = target.closest('[data-docapp-win]');
    if (winBtn) {
      const action = winBtn.getAttribute('data-docapp-win');
      if (action === 'min') hideWindow(win, 'min');
      else if (action === 'close') closeDocsApp();
      else if (action === 'max') {
        if (win.dataset.snapped) restoreWindowSnap(win, DOCK_ID);
        else applyWindowSnap(win, 'maximize', DOCK_ID);
      }
      return;
    }

    const rmRecentEl = target.closest('[data-docapp-remove-recent]');
    if (rmRecentEl) {
      e.stopPropagation();
      const p = rmRecentEl.getAttribute('data-docapp-remove-recent') || '';
      if (p) await removeRecentEntry(p);
      return;
    }

    const quickTplEl = target.closest('[data-docapp-quick-tpl]');
    if (quickTplEl) {
      const spec = quickTplEl.getAttribute('data-docapp-quick-tpl') || '';
      const [qKind, qTpl] = spec.split(':');
      if (qKind === 'doc' || qKind === 'sheet' || qKind === 'deck') {
        const defaultName =
          qTpl === 'meeting_notes'
            ? t('docapp.tpl_meeting_notes_title', 'Meeting Notes')
            : qTpl === 'household_budget'
              ? t('docapp.tpl_household_budget_title', 'Household Budget')
              : qTpl === 'project_update'
                ? t('docapp.tpl_project_update_title', 'Project Update')
                : t('docapp.untitled_doc', 'Untitled Document');
        await quickCreateFromTemplate(qKind, qTpl || 'blank', defaultName);
      }
      return;
    }

    const tplEl = target.closest('[data-docapp-tpl]');
    if (tplEl && _createForm) {
      _createForm.templateId = tplEl.getAttribute('data-docapp-tpl') || '';
      _createForm.blank = _createForm.templateId === 'blank';
      renderAll();
      return;
    }

    const filterEl = target.closest('[data-docapp-filter]');
    if (filterEl) {
      const next = /** @type {'all' | 'doc' | 'sheet' | 'deck'} */ (
        filterEl.getAttribute('data-docapp-filter') || 'all'
      );
      _navFilter = next;
      _pickerOpen = false;
      _drawerOpen = false;
      if (_view !== 'home') {
        goHome();
        return;
      }
      renderAll();
      return;
    }

    const layoutEl = target.closest('[data-docapp-layout]');
    if (layoutEl) {
      _layoutMode = /** @type {'grid' | 'list'} */ (layoutEl.getAttribute('data-docapp-layout') || 'grid');
      renderAll();
      return;
    }

    const newEl = target.closest('[data-docapp-new]');
    if (newEl) {
      const k = /** @type {'doc' | 'sheet' | 'deck'} */ (newEl.getAttribute('data-docapp-new') || 'doc');
      startCreate(k);
      return;
    }

    const openEl = target.closest('[data-docapp-open]');
    if (openEl) {
      const p = openEl.getAttribute('data-docapp-open') || '';
      if (p) await openFilePath(p);
      return;
    }

    const browseEl = target.closest('[data-docapp-browse]');
    if (browseEl) {
      const p = browseEl.getAttribute('data-docapp-browse') || '';
      if (p) {
        const goBrowse = async () => {
          if (_view !== 'home') exitEditorToHomeState();
          await browsePickerPath(p);
        };
        if (_view !== 'home') confirmDiscardIfDirty(() => void goBrowse());
        else await goBrowse();
      }
      return;
    }

    const selFolderEl = target.closest('[data-docapp-select-folder]');
    if (selFolderEl) {
      const p = selFolderEl.getAttribute('data-docapp-select-folder') || '';
      if (p) {
        _lastFolder = p;
        if (_pickerPurpose === 'saveas') {
          _saveAsFolder = p;
        } else if (_createForm) {
          _createForm.folder = p;
        }
      }
      _pickerOpen = false;
      renderAll();
      return;
    }

    const fmtEl = target.closest('[data-docapp-fmt]');
    if (fmtEl) {
      applyDocFormat(fmtEl.getAttribute('data-docapp-fmt') || '');
      return;
    }

    const findEl = target.closest('[data-docapp-find]');
    if (findEl) {
      if (_findTimerId !== null) {
        clearTimeout(_findTimerId);
        _findTimerId = null;
        syncFindUi(win);
      }
      const fAct = findEl.getAttribute('data-docapp-find');
      if (fAct === 'case') {
        _findCaseSensitive = !_findCaseSensitive;
        _findMatchIdx = 0;
        renderAll();
      } else if (fAct === 'prev') {
        jumpFindMatch(-1);
      } else if (fAct === 'next') {
        jumpFindMatch(1);
      } else if (fAct === 'replace') {
        replaceCurrentMatch();
      } else if (fAct === 'replace-all') {
        replaceAllMatches();
      } else if (fAct === 'close') {
        _findOpen = false;
        renderAll();
      }
      return;
    }

    const jumpEl = target.closest('[data-docapp-jump-heading]');
    if (jumpEl) {
      const hId = jumpEl.getAttribute('data-docapp-jump-heading') || '';
      const lineIdx = parseInt(jumpEl.getAttribute('data-docapp-jump-line') || '0', 10) || 0;
      jumpToHeading(hId, lineIdx);
      return;
    }

    const docModeEl = target.closest('[data-docapp-docmode]');
    if (docModeEl) {
      _docMode = /** @type {'edit' | 'split' | 'preview'} */ (docModeEl.getAttribute('data-docapp-docmode') || 'split');
      renderAll();
      return;
    }

    const cellEl = target.closest('[data-docapp-cell]');
    if (cellEl) {
      const [rStr, cStr] = (cellEl.getAttribute('data-docapp-cell') || '0:0').split(':');
      const r = parseInt(rStr, 10) || 0;
      const c = parseInt(cStr, 10) || 0;
      if (_selRow === r && _selCol === c && _doc?.writable) {
        _preEditCellVal = activeSheet().rows[r]?.[c] ?? '';
        _preEditDirty = _dirty;
        _preEditUndoLen = _undoStack.length;
        _editingCell = true;
      } else {
        _selRow = r;
        _selCol = c;
        _editingCell = false;
      }
      renderAll();
      return;
    }

    const sheetTabEl = target.closest('[data-docapp-sheet-tab]');
    if (sheetTabEl) {
      const idx = parseInt(sheetTabEl.getAttribute('data-docapp-sheet-tab') || '0', 10);
      if (!Number.isNaN(idx) && idx >= 0 && idx < _sheets.length) {
        _activeSheetIdx = idx;
        _sheetRows = _sheets[_activeSheetIdx].rows;
        _selRow = 0;
        _selCol = 0;
        _editingCell = false;
        _sheetTabRenameIdx = null;
        renderAll();
      }
      return;
    }

    const sheetFmtEl = target.closest('[data-docapp-sheet-fmt]');
    if (sheetFmtEl && _doc?.writable) {
      const sf = sheetFmtEl.getAttribute('data-docapp-sheet-fmt');
      if (sf === 'bold') toggleSelectedCellBold();
      else if (sf === 'align') cycleSelectedCellAlign();
      return;
    }

    const sheetActEl = target.closest('[data-docapp-sheet]');
    if (sheetActEl && _doc?.writable) {
      const sAct = sheetActEl.getAttribute('data-docapp-sheet');
      const cur = activeSheet();
      const cols = Math.max(1, ...cur.rows.map((r) => r.length));
      if (sAct === 'add-row') {
        pushUndo();
        cur.rows.push(Array.from({ length: cols }, () => ''));
        _dirty = true;
        scheduleDraftSave();
      } else if (sAct === 'del-row' && cur.rows.length > 1) {
        const deletedRow = _selRow;
        const targetName = cur.name;
        pushUndo();
        cur.rows.splice(deletedRow, 1);
        for (const tab of _sheets) {
          for (let r = 0; r < tab.rows.length; r += 1) {
            for (let c = 0; c < tab.rows[r].length; c += 1) {
              const val = String(tab.rows[r][c] ?? '');
              if (val.startsWith('=')) {
                tab.rows[r][c] = rewriteFormulaForRowDelete(val, deletedRow, targetName, tab.name);
              }
            }
          }
        }
        cur.formats = remapFormatsAfterRowDelete(cur.formats, deletedRow);
        _selRow = Math.min(deletedRow, cur.rows.length - 1);
        _dirty = true;
        scheduleDraftSave();
      } else if (sAct === 'add-col') {
        pushUndo();
        for (const r of cur.rows) r.push('');
        _dirty = true;
        scheduleDraftSave();
      } else if (sAct === 'del-col' && cols > 1) {
        const deletedCol = _selCol;
        const targetName = cur.name;
        pushUndo();
        for (const r of cur.rows) r.splice(deletedCol, 1);
        for (const tab of _sheets) {
          for (let r = 0; r < tab.rows.length; r += 1) {
            for (let c = 0; c < tab.rows[r].length; c += 1) {
              const val = String(tab.rows[r][c] ?? '');
              if (val.startsWith('=')) {
                tab.rows[r][c] = rewriteFormulaForColDelete(val, deletedCol, targetName, tab.name);
              }
            }
          }
        }
        cur.formats = remapFormatsAfterColDelete(cur.formats, deletedCol);
        _selCol = Math.min(deletedCol, cols - 2);
        _dirty = true;
        scheduleDraftSave();
      } else if (sAct === 'freeze') {
        toggleFreezeHeader();
        return;
      } else if (sAct === 'sort-asc') {
        sortActiveSheetByCol(true);
        return;
      } else if (sAct === 'sort-desc') {
        sortActiveSheetByCol(false);
        return;
      } else if (sAct === 'import-csv') {
        /** @type {HTMLInputElement | null} */ (document.getElementById('docapp-csv-file-input'))?.click();
        return;
      } else if (sAct === 'add-tab') {
        addSheetTab();
        return;
      } else if (sAct === 'rename-tab') {
        _sheetTabRenameIdx = _activeSheetIdx;
        _sheetTabRenameVal = cur.name;
        renderAll();
        return;
      } else if (sAct === 'dup-tab') {
        duplicateSheetTab();
        return;
      } else if (sAct === 'del-tab') {
        deleteActiveSheetTab();
        return;
      }
      _sheetRows = cur.rows;
      _editingCell = false;
      renderAll();
      return;
    }

    const slideEl = target.closest('[data-docapp-slide]');
    if (slideEl) {
      const idx = parseInt(slideEl.getAttribute('data-docapp-slide') || '0', 10);
      if (!Number.isNaN(idx) && idx >= 0 && idx < _slides.length) {
        _slideIdx = idx;
        renderAll();
      }
      return;
    }

    const deckActEl = target.closest('[data-docapp-deck]');
    if (deckActEl) {
      const dAct = deckActEl.getAttribute('data-docapp-deck');
      if (dAct === 'present') {
        _presenting = true;
        startPresenterTimer();
        renderAll();
        return;
      }
      if (dAct === 'toggle-notes') {
        _notesOpen = !_notesOpen;
        renderAll();
        return;
      }
      if (!_doc?.writable) return;
      if (dAct === 'add') {
        pushUndo();
        _slides.splice(_slideIdx + 1, 0, `## ${t('docapp.new_slide_heading', 'New Slide')}\n\n- `);
        _slideIdx += 1;
        _dirty = true;
        scheduleDraftSave();
      } else if (dAct === 'duplicate') {
        pushUndo();
        _slides.splice(_slideIdx + 1, 0, _slides[_slideIdx] || '');
        _slideIdx += 1;
        _dirty = true;
        scheduleDraftSave();
      } else if (dAct === 'up' && _slideIdx > 0) {
        pushUndo();
        const tmp = _slides[_slideIdx - 1];
        _slides[_slideIdx - 1] = _slides[_slideIdx];
        _slides[_slideIdx] = tmp;
        _slideIdx -= 1;
        _dirty = true;
        scheduleDraftSave();
      } else if (dAct === 'down' && _slideIdx < _slides.length - 1) {
        pushUndo();
        const tmp = _slides[_slideIdx + 1];
        _slides[_slideIdx + 1] = _slides[_slideIdx];
        _slides[_slideIdx] = tmp;
        _slideIdx += 1;
        _dirty = true;
        scheduleDraftSave();
      } else if (dAct === 'delete' && _slides.length > 1) {
        pushUndo();
        _slides.splice(_slideIdx, 1);
        _slideIdx = Math.min(_slideIdx, _slides.length - 1);
        _dirty = true;
        scheduleDraftSave();
      }
      renderAll();
      return;
    }

    const presActEl = target.closest('[data-docapp-pres]');
    if (presActEl) {
      const pAct = presActEl.getAttribute('data-docapp-pres');
      const exiting = pAct === 'exit';
      if (pAct === 'prev' && _slideIdx > 0) _slideIdx -= 1;
      else if (pAct === 'next' && _slideIdx < _slides.length - 1) _slideIdx += 1;
      else if (pAct === 'toggle-timer') _presTimerPaused = !_presTimerPaused;
      else if (pAct === 'reset-timer') _presElapsedSec = 0;
      else if (pAct === 'fullscreen') {
        togglePresenterFullscreen();
        return;
      } else if (exiting) {
        exitPhonePresenter();
      }
      renderAll();
      if (exiting) /** @type {HTMLElement | null} */ (win.querySelector('[data-docapp-deck="present"]'))?.focus();
      return;
    }

    const verCopyEl = target.closest('[data-docapp-ver-copy]');
    if (verCopyEl) {
      const vid = verCopyEl.getAttribute('data-docapp-ver-copy') || '';
      await restoreSnapshotVersion(vid, false);
      return;
    }

    const verRepEl = target.closest('[data-docapp-ver-replace]');
    if (verRepEl && _doc) {
      const vid = verRepEl.getAttribute('data-docapp-ver-replace') || '';
      showDangerConfirm(
        t('docapp.restore_replace_title', 'Replace with earlier version?'),
        t(
          'docapp.restore_replace_msg',
          'Replace "{name}" with this earlier snapshot? Unsaved edits will be discarded.',
          { name: _doc.name }
        ),
        () => void restoreSnapshotVersion(vid, true),
        () => {},
        { okText: t('docapp.restore_replace', 'Replace') }
      );
      return;
    }

    const actEl = target.closest('[data-docapp-act]');
    if (!actEl) return;
    const act = actEl.getAttribute('data-docapp-act');
    if (act === 'toggle-new-menu' && isPhoneShell()) {
      openDocsNewSheet();
      return;
    }
    if (act === 'home') goHome();
    else if (act === 'save') await saveActiveDoc(false);
    else if (act === 'force-save') await saveActiveDoc(true);
    else if (act === 'reload' && _doc) await openFilePath(_doc.path);
    else if (act === 'undo') undoEdit();
    else if (act === 'redo') redoEdit();
    else if (act === 'toggle-find') {
      _findOpen = !_findOpen;
      renderAll();
      if (_findOpen) /** @type {HTMLInputElement | null} */ (document.getElementById('docapp-find-input'))?.focus();
    } else if (act === 'toggle-outline') {
      _inspectorOpen = !_inspectorOpen;
      renderAll();
    } else if (act === 'print-doc') {
      printActiveDoc();
    } else if (act === 'toggle-rename' && _doc?.writable) {
      _renameOpen = !_renameOpen;
      if (_renameOpen) {
        _renameValue = _doc.name;
        _saveAsOpen = false;
      }
      renderAll();
      if (_renameOpen) /** @type {HTMLInputElement | null} */ (document.getElementById('docapp-rename-input'))?.focus();
    } else if (act === 'toggle-saveas' && _doc) {
      _saveAsOpen = !_saveAsOpen;
      if (_saveAsOpen) {
        _saveAsName = _doc.name;
        _saveAsFolder = parentFolderLabel(_doc.path);
        _renameOpen = false;
      }
      renderAll();
      if (_saveAsOpen) /** @type {HTMLInputElement | null} */ (document.getElementById('docapp-saveas-name'))?.focus();
    } else if (act === 'restore-draft' && _pendingDraft && _doc) {
      pushUndo();
      if (_pendingDraft.kind === 'doc' && typeof _pendingDraft.content === 'string') {
        _doc.content = _pendingDraft.content;
      } else if (_pendingDraft.kind === 'sheet' && Array.isArray(_pendingDraft.sheets) && _pendingDraft.sheets.length) {
        _sheets = cloneSheets(_pendingDraft.sheets);
        _activeSheetIdx = Math.max(0, Math.min(Number(_pendingDraft.activeSheetIdx) || 0, _sheets.length - 1));
        _sheetRows = _sheets[_activeSheetIdx].rows;
      } else if (_pendingDraft.kind === 'deck' && Array.isArray(_pendingDraft.slides) && _pendingDraft.slides.length) {
        _slides = _pendingDraft.slides.slice();
        _slideIdx = Math.min(_slideIdx, _slides.length - 1);
        _deckTheme = _pendingDraft.deckTheme || _deckTheme;
      }
      _pendingDraft = null;
      _dirty = true;
      renderAll();
      showToast(t('docapp.draft_restored_toast', 'Restored session draft'), 'success');
    } else if (act === 'discard-draft' && _doc) {
      clearStoredDraft(_doc.path);
      _pendingDraft = null;
      renderAll();
    } else if (act === 'open-picker') {
      const goOpenPicker = async () => {
        if (_view !== 'home') exitEditorToHomeState();
        await openFilesPicker('open');
      };
      if (_view !== 'home') confirmDiscardIfDirty(() => void goOpenPicker());
      else await goOpenPicker();
    } else if (act === 'share-doc' && _doc?.path && canOpen('links', currentUser())) {
      const shareBtn = target.closest('[data-docapp-act="share-doc"]');
      const openShare = /** @type {any} */ (window).openShareLinkModal;
      if (typeof openShare === 'function') {
        openShare(_doc.path, _doc.name, shareBtn);
      } else {
        void import('../fm-share-dialog.js')
          .then((m) => m.openShareLinkModal?.(_doc?.path, _doc?.name, shareBtn))
          .catch(() => {});
      }
    } else if (act === 'pick-saveas-folder') {
      const start = _saveAsFolder || resolveDefaultFolder() || '/mnt/user/';
      const browse = /** @type {any} */ (window).openFolderBrowser;
      if (typeof browse === 'function') {
        browse(start, (/** @type {string} */ picked) => {
          if (!picked || !isOpen()) return;
          _saveAsFolder = picked;
          _lastFolder = picked;
          const inp = /** @type {HTMLInputElement | null} */ (document.getElementById('docapp-saveas-folder'));
          if (inp) inp.value = picked;
        });
      } else {
        await openFilesPicker('saveas');
      }
    } else if (act === 'pick-folder') await openFilesPicker('folder');
    else if (act === 'close-picker') {
      _pickerOpen = false;
      renderAll();
    } else if (act === 'cancel-create') {
      _createForm = null;
      renderAll();
    } else if (act === 'toggle-new-menu') {
      _newMenuOpen = !_newMenuOpen;
      renderAll();
    } else if (act === 'phone-new') {
      // a phone keeps the New menu in the drawer: open both
      _drawerOpen = true;
      _newMenuOpen = true;
      renderAll();
    } else if (act === 'toggle-sidebar') {
      _sidebarCollapsed = !_sidebarCollapsed;
      renderAll();
    } else if (act === 'toggle-drawer') {
      _drawerOpen = !_drawerOpen;
      renderAll();
    } else if (act === 'close-drawer') {
      _drawerOpen = false;
      renderAll();
    } else if (act === 'toggle-inspector') {
      _inspectorOpen = !_inspectorOpen;
      if (!_inspectorOpen) _versionsOpen = false;
      renderAll();
    } else if (act === 'toggle-versions') await toggleVersionsDrawer();
    else if (act === 'load-versions') await loadVersionsList();
    else if (act === 'clear-search') {
      _searchQuery = '';
      renderAll();
      /** @type {HTMLInputElement | null} */ (document.getElementById('docapp-search-input'))?.focus();
    } else if (act === 'export-csv') await exportActiveSheetCsv();
    else if (act === 'export-html') exportActiveDocHtml();
    else if (act === 'open-engine') openEngineInAppCenter();
    else if (act === 'wake-reopen' && _asleepPath) {
      const target = _asleepPath;
      const rv = _asleepSnap;
      _asleepPath = '';
      _asleepSnap = null;
      await openFilePath(target, { noWake: false, restoreView: rv });
    } else if (act === 'dismiss-error') {
      _errorMsg = '';
      renderAll();
    } else if (act === 'dismiss-import-warnings') {
      _importWarnings = [];
      renderAll();
    } else if (act === 'import-office') {
      if (!canCreateDocs() || _officeUploading) return;
      _drawerOpen = false;
      const inp = /** @type {HTMLInputElement | null} */ (document.getElementById('docapp-office-file-input'));
      if (inp) inp.click();
    } else if (act === 'office-import-confirm') {
      await submitOfficeImportPath({ overwrite: false, noWake: false });
    } else if (act === 'office-import-overwrite') {
      await submitOfficeImportPath({ overwrite: true, noWake: false });
    } else if (act === 'office-import-wake') {
      await submitOfficeImportPath({ overwrite: false, noWake: false });
    } else if (act === 'office-import-cancel') {
      _officeImport = null;
      renderAll();
    }
  });

  win.addEventListener('submit', async (e) => {
    const form = /** @type {HTMLFormElement | null} */ (e.target);
    if (form?.id === 'docapp-create-form') {
      e.preventDefault();
      await submitCreateForm();
    } else if (form?.id === 'docapp-rename-form') {
      e.preventDefault();
      await submitRename();
    } else if (form?.id === 'docapp-saveas-form') {
      e.preventDefault();
      await submitSaveAs(false);
    }
  });

  const refreshSheetFxVal = () => {
    if (!_doc || _doc.kind !== 'sheet') return;
    const cur = activeSheet();
    const evaluated = evaluateActiveSheet();
    const ev = evaluated[_selRow]?.[_selCol];
    const fmt = cur.formats[`${_selRow}:${_selCol}`];
    const fxVal = document.getElementById('docapp-fx-val');
    if (fxVal) fxVal.textContent = ev && ev.isFormula ? `= ${formatCellDisplay(ev, fmt)}` : '';
  };

  const closeFormulaAc = () => {
    _fxAcState = null;
    _fxAcIdx = 0;
    _fxAcInputId = '';
    const box = document.getElementById('docapp-fx-ac');
    if (box) {
      box.hidden = true;
      box.innerHTML = '';
    }
  };

  const renderFormulaAc = () => {
    const box = document.getElementById('docapp-fx-ac');
    if (!box) return;
    if (!_fxAcState || !_fxAcState.items.length) {
      box.hidden = true;
      box.innerHTML = '';
      return;
    }
    if (_fxAcIdx >= _fxAcState.items.length) _fxAcIdx = 0;
    box.innerHTML = _fxAcState.items
      .map(
        (fn, idx) => html`<button
          type="button"
          role="option"
          aria-selected="${idx === _fxAcIdx ? 'true' : 'false'}"
          class="docapp-fx-ac-item${idx === _fxAcIdx ? ' is-active' : ''}"
          data-docapp-fx-pick="${fn.name}"
        >
          <span class="docapp-fx-ac-sig">${fn.signature}</span>
          <span class="docapp-fx-ac-desc">${fn.description}</span>
        </button>`
      )
      .join('');
    box.hidden = false;
  };

  const updateFormulaAc = (inputEl) => {
    if (!inputEl || !_doc || _doc.kind !== 'sheet' || !_doc.writable) {
      closeFormulaAc();
      return;
    }
    const match = matchFormulaCompletions(inputEl.value, inputEl.selectionStart ?? inputEl.value.length);
    if (!match) {
      closeFormulaAc();
      return;
    }
    _fxAcState = match;
    _fxAcIdx = 0;
    _fxAcInputId = inputEl.id;
    renderFormulaAc();
  };

  const acceptFormulaAc = (fnName) => {
    if (!_fxAcState || !fnName) return false;
    const inputEl = /** @type {HTMLInputElement | null} */ (document.getElementById(_fxAcInputId || 'docapp-fx-input'));
    if (!inputEl) {
      closeFormulaAc();
      return false;
    }
    const before = inputEl.value.slice(0, _fxAcState.replaceStart);
    const after = inputEl.value.slice(_fxAcState.replaceEnd);
    const inserted = `${fnName}(`;
    const nextVal = `${before}${inserted}${after}`;
    const caret = before.length + inserted.length;
    inputEl.value = nextVal;
    inputEl.setSelectionRange?.(caret, caret);
    closeFormulaAc();
    inputEl.dispatchEvent(new Event('input', { bubbles: true }));
    inputEl.focus();
    return true;
  };

  const scheduleSheetEval = (refreshGrid) => {
    if (_sheetEvalTimerId !== null) clearTimeout(_sheetEvalTimerId);
    _sheetEvalTimerId = setTimeout(() => {
      _sheetEvalTimerId = null;
      refreshSheetFxVal();
      if (refreshGrid) refreshSheetGridInPlace();
    }, INPUT_DEBOUNCE_MS);
  };

  win.addEventListener('input', (e) => {
    const el = /** @type {HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement | null} */ (e.target);
    if (!el) return;
    if (el.id === 'docapp-search-input') {
      _searchQuery = el.value;
      const clr = document.getElementById('docapp-search-clear');
      if (clr) clr.hidden = !_searchQuery;
      if (_searchTimerId !== null) {
        clearTimeout(_searchTimerId);
        _searchTimerId = null;
      }
      const applySearch = () => {
        const content = document.getElementById('docapp-lib-content');
        if (content) content.innerHTML = renderLibraryItems();
      };
      if (!_searchQuery) applySearch();
      else {
        _searchTimerId = setTimeout(() => {
          _searchTimerId = null;
          applySearch();
        }, INPUT_DEBOUNCE_MS);
      }
    } else if (el.id === 'docapp-new-name' && _createForm) {
      _createForm.name = el.value;
    } else if (el.id === 'docapp-new-folder' && _createForm) {
      _createForm.folder = el.value;
    } else if (el.id === 'docapp-office-target-name' && _officeImport) {
      _officeImport.targetName = el.value;
      if (_officeImport.conflict) {
        _officeImport.conflict = false;
        renderAll();
      }
    } else if (el.id === 'docapp-rename-input') {
      _renameValue = el.value;
    } else if (el.id === 'docapp-saveas-name') {
      _saveAsName = el.value;
    } else if (el.id === 'docapp-saveas-folder') {
      _saveAsFolder = el.value;
    } else if (el.id === 'docapp-sheet-tab-rename') {
      _sheetTabRenameVal = el.value;
    } else if (el.id === 'docapp-find-input') {
      _findQuery = el.value;
      _findMatchIdx = 0;
      if (_findTimerId !== null) {
        clearTimeout(_findTimerId);
        _findTimerId = null;
      }
      if (!_findQuery) syncFindUi(win);
      else {
        _findTimerId = setTimeout(() => {
          _findTimerId = null;
          syncFindUi(win);
        }, INPUT_DEBOUNCE_MS);
      }
    } else if (el.id === 'docapp-replace-input') {
      _replaceQuery = el.value;
    } else if (el.id === 'docapp-doc-textarea' && _doc) {
      maybePushTypingUndo();
      _doc.content = el.value;
      _editSeq += 1;
      _dirty = true;
      syncDirtyUi(win, { deferHeavy: true });
      if (_previewTimerId !== null) clearTimeout(_previewTimerId);
      const seq = _editSeq;
      _previewTimerId = setTimeout(() => {
        _previewTimerId = null;
        if (!_doc || _doc.kind !== 'doc' || _editSeq !== seq) return;
        const preview = win.querySelector('.docapp-preview-pane');
        if (preview) preview.innerHTML = renderDocMarkdown(_doc.content, { readOnly: !_doc.writable });
        const countsEl = document.getElementById('docapp-doc-counts');
        if (countsEl) countsEl.textContent = formatDocCountsText(_doc.content);
        if (_findOpen) updateFindCountDom();
      }, INPUT_DEBOUNCE_MS);
    } else if (el.id === 'docapp-slide-textarea' && _doc) {
      maybePushTypingUndo();
      _slides[_slideIdx] = el.value;
      _editSeq += 1;
      _dirty = true;
      const { body, notes } = splitSlideNotes(el.value);
      const notesTa = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('docapp-slide-notes'));
      if (notesTa && notesTa.value !== notes) notesTa.value = notes;
      syncDirtyUi(win, { deferHeavy: true });
      if (_previewTimerId !== null) clearTimeout(_previewTimerId);
      const seq = _editSeq;
      const slideIdx = _slideIdx;
      _previewTimerId = setTimeout(() => {
        _previewTimerId = null;
        if (!_doc || _doc.kind !== 'deck' || _editSeq !== seq || _slideIdx !== slideIdx) return;
        const canvas = win.querySelector('.docapp-slide-canvas');
        if (canvas) canvas.innerHTML = renderDocMarkdown(body, { readOnly: true });
        const activeExcerpt = win.querySelector('.docapp-slide-thumb.is-active .docapp-slide-excerpt');
        if (activeExcerpt) activeExcerpt.textContent = slideTitleExcerpt(_slides[_slideIdx] ?? '', _slideIdx);
        if (_findOpen) updateFindCountDom();
      }, INPUT_DEBOUNCE_MS);
    } else if (el.id === 'docapp-slide-notes' && _doc?.writable) {
      maybePushTypingUndo();
      const { body } = splitSlideNotes(_slides[_slideIdx] ?? '');
      const combined = combineSlideNotes(body, el.value);
      _slides[_slideIdx] = combined;
      _editSeq += 1;
      _dirty = true;
      const slideTa = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('docapp-slide-textarea'));
      if (slideTa && slideTa.value !== combined) slideTa.value = combined;
      syncDirtyUi(win, { deferHeavy: true });
      if (_findOpen) {
        if (_findTimerId !== null) clearTimeout(_findTimerId);
        _findTimerId = setTimeout(() => {
          _findTimerId = null;
          if (_findOpen) updateFindCountDom();
        }, INPUT_DEBOUNCE_MS);
      }
    } else if (el.id === 'docapp-fx-input' && _doc?.writable) {
      maybePushTypingUndo();
      updateSheetCell(_selRow, _selCol, el.value);
      syncDirtyUi(win, { deferHeavy: true });
      scheduleSheetEval(true);
      updateFormulaAc(el);
    } else if (el.id === 'docapp-active-cell' && _doc?.writable) {
      maybePushTypingUndo();
      const r = parseInt(el.getAttribute('data-cell-r') || '0', 10) || 0;
      const c = parseInt(el.getAttribute('data-cell-c') || '0', 10) || 0;
      updateSheetCell(r, c, el.value);
      const fx = /** @type {HTMLInputElement | null} */ (document.getElementById('docapp-fx-input'));
      if (fx && fx.value !== el.value) fx.value = el.value;
      syncDirtyUi(win, { deferHeavy: true });
      scheduleSheetEval(false);
      updateFormulaAc(el);
    }
  });

  win.addEventListener('mousedown', (e) => {
    const pick = /** @type {HTMLElement | null} */ (e.target)?.closest?.('[data-docapp-fx-pick]');
    if (pick) {
      e.preventDefault();
      const fnName = pick.getAttribute('data-docapp-fx-pick') || '';
      acceptFormulaAc(fnName);
    }
  });

  win.addEventListener('focusout', (e) => {
    const tgt = /** @type {HTMLElement | null} */ (e.target);
    if (tgt?.id === 'docapp-fx-input' || tgt?.id === 'docapp-active-cell') {
      const next = /** @type {Node | null} */ (e.relatedTarget);
      const box = document.getElementById('docapp-fx-ac');
      if (!box || !next || !box.contains(next)) closeFormulaAc();
    }
  });

  win.addEventListener('change', (e) => {
    const el = /** @type {HTMLSelectElement | HTMLInputElement | null} */ (e.target);
    if (!el) return;
    if (el.hasAttribute('data-docapp-task-line')) {
      const lineIdx = parseInt(el.getAttribute('data-docapp-task-line') || '-1', 10);
      if (lineIdx >= 0) toggleTaskLine(lineIdx);
      return;
    }
    if (el.id === 'docapp-heading-select') {
      // the Heading list is a menu: apply the level, then show "Heading" again
      const level = el.value;
      el.value = '';
      if (level) applyDocFormat(level);
      return;
    }
    if (el.id === 'docapp-new-format' && _createForm) {
      _createForm.formatHint = el.value;
    } else if (el.id === 'docapp-cell-numfmt') {
      setSelectedCellNumFormat(el.value);
    } else if (el.id === 'docapp-slide-layout') {
      const val = el.value;
      el.value = '';
      if (val) insertSlideLayoutPreset(val);
    } else if (el.id === 'docapp-deck-theme' && _doc?.writable) {
      const next = el.value;
      if (DECK_THEMES.includes(/** @type {any} */ (next))) {
        pushUndo();
        _deckTheme = /** @type {'default' | 'lagoon' | 'midnight' | 'paper' | 'slate'} */ (next);
        _dirty = true;
        scheduleDraftSave();
        renderAll();
      }
    } else if (el.id === 'docapp-office-file-input') {
      const file = /** @type {HTMLInputElement} */ (el).files?.[0];
      el.value = '';
      if (file) void uploadOfficeFile(file);
    } else if (el.id === 'docapp-csv-file-input') {
      const file = /** @type {HTMLInputElement} */ (el).files?.[0];
      if (file) {
        const reader = new FileReader();
        reader.onload = () => {
          importCsvIntoActiveSheet(String(reader.result || ''), file.name);
        };
        reader.readAsText(file);
        el.value = '';
      }
    } else if (el.id === 'docapp-fx-input') {
      if (_sheetEvalTimerId !== null) {
        clearTimeout(_sheetEvalTimerId);
        _sheetEvalTimerId = null;
      }
      refreshSheetFxVal();
      refreshSheetGridInPlace();
    } else if (el.id === 'docapp-active-cell') {
      _editingCell = false;
      renderAll();
    } else if (el.id === 'docapp-sheet-tab-rename') {
      commitSheetTabRename();
    }
  });

  win.addEventListener('dragover', (e) => {
    if (_view !== 'home' || !canCreateDocs()) return;
    const types = e.dataTransfer?.types;
    if (types && Array.from(types).includes('Files')) {
      e.preventDefault();
      if (!_officeDropActive) {
        _officeDropActive = true;
        renderAll();
      }
    }
  });

  win.addEventListener('dragleave', (e) => {
    if (!_officeDropActive) return;
    const rel = /** @type {Node | null} */ (e.relatedTarget);
    if (!rel || !win.contains(rel)) {
      _officeDropActive = false;
      renderAll();
    }
  });

  win.addEventListener('drop', (e) => {
    const hadDrop = _officeDropActive;
    _officeDropActive = false;
    const file = e.dataTransfer?.files?.[0];
    if (_view === 'home' && canCreateDocs() && file) {
      e.preventDefault();
      void uploadOfficeFile(file);
      return;
    }
    if (hadDrop) renderAll();
  });

  win.addEventListener('keydown', (e) => {
    if (_presenting) {
      const tgt = /** @type {HTMLElement | null} */ (e.target);
      const onInteractive = Boolean(tgt && tgt.closest('button, a, input, select, textarea'));
      if (e.key === 'ArrowRight' || e.key === 'PageDown' || (e.key === ' ' && !onInteractive)) {
        e.preventDefault();
        if (_slideIdx < _slides.length - 1) {
          _slideIdx += 1;
          renderAll();
        }
      } else if (e.key === 'ArrowLeft' || e.key === 'PageUp') {
        e.preventDefault();
        if (_slideIdx > 0) {
          _slideIdx -= 1;
          renderAll();
        }
      } else if (e.key === 'Home') {
        e.preventDefault();
        _slideIdx = 0;
        renderAll();
      } else if (e.key === 'End') {
        e.preventDefault();
        _slideIdx = Math.max(0, _slides.length - 1);
        renderAll();
      } else if (e.key === 'Escape') {
        e.preventDefault();
        exitPhonePresenter();
        renderAll();
        /** @type {HTMLElement | null} */ (win.querySelector('[data-docapp-deck="present"]'))?.focus();
      }
      return;
    }

    const mod = e.metaKey || e.ctrlKey;
    const keyLow = e.key.toLowerCase();
    if (mod && keyLow === 's') {
      e.preventDefault();
      if (_view === 'editor' && _doc?.writable) saveActiveDoc(false);
      return;
    }
    if (
      mod &&
      (keyLow === 'f' || keyLow === 'h') &&
      _view === 'editor' &&
      (_doc?.kind === 'doc' || _doc?.kind === 'deck')
    ) {
      e.preventDefault();
      _findOpen = true;
      renderAll();
      const targetId = keyLow === 'h' ? 'docapp-replace-input' : 'docapp-find-input';
      /** @type {HTMLInputElement | null} */ (document.getElementById(targetId))?.focus();
      return;
    }
    const target = /** @type {HTMLElement | null} */ (e.target);
    const inNativeInput =
      target?.tagName === 'INPUT' || target?.tagName === 'TEXTAREA' || Boolean(target?.isContentEditable);
    if (!inNativeInput && mod && keyLow === 'z' && _view === 'editor' && _doc?.writable) {
      e.preventDefault();
      if (e.shiftKey) redoEdit();
      else undoEdit();
      return;
    }
    if (!inNativeInput && e.ctrlKey && !e.metaKey && keyLow === 'y' && _view === 'editor' && _doc?.writable) {
      e.preventDefault();
      redoEdit();
      return;
    }

    if (target?.id === 'docapp-find-input' || target?.id === 'docapp-replace-input') {
      if (e.key === 'Escape') {
        e.preventDefault();
        _findOpen = false;
        renderAll();
      } else if (e.key === 'Enter' && target.id === 'docapp-find-input') {
        e.preventDefault();
        if (_findTimerId !== null) {
          clearTimeout(_findTimerId);
          _findTimerId = null;
          syncFindUi(win);
        }
        jumpFindMatch(e.shiftKey ? -1 : 1, { focusEditor: false });
      }
      return;
    }

    if (target?.id === 'docapp-sheet-tab-rename') {
      if (e.key === 'Enter') {
        e.preventDefault();
        commitSheetTabRename();
      } else if (e.key === 'Escape') {
        e.preventDefault();
        _sheetTabRenameIdx = null;
        renderAll();
      }
      return;
    }

    if ((target?.id === 'docapp-fx-input' || target?.id === 'docapp-active-cell') && _fxAcState?.items?.length) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        _fxAcIdx = (_fxAcIdx + 1) % _fxAcState.items.length;
        renderFormulaAc();
        return;
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        _fxAcIdx = (_fxAcIdx - 1 + _fxAcState.items.length) % _fxAcState.items.length;
        renderFormulaAc();
        return;
      }
      if (e.key === 'Tab' || e.key === 'Enter') {
        const picked = _fxAcState.items[_fxAcIdx];
        if (picked) {
          e.preventDefault();
          acceptFormulaAc(picked.name);
          return;
        }
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        closeFormulaAc();
        return;
      }
    }

    if (target?.id === 'docapp-fx-input' && e.key === 'Enter') {
      e.preventDefault();
      closeFormulaAc();
      _editingCell = false;
      renderAll();
      return;
    }

    if (target?.id === 'docapp-active-cell') {
      const cur = activeSheet();
      const cols = Math.max(1, ...cur.rows.map((r) => r.length));
      if (e.key === 'Enter') {
        e.preventDefault();
        _editingCell = false;
        _selRow = Math.min(cur.rows.length - 1, _selRow + 1);
        renderAll();
        focusSelectedSheetCell(win);
      } else if (e.key === 'Tab') {
        e.preventDefault();
        _editingCell = false;
        if (e.shiftKey) {
          if (_selCol > 0) _selCol -= 1;
          else if (_selRow > 0) {
            _selRow -= 1;
            _selCol = cols - 1;
          }
        } else if (_selCol < cols - 1) {
          _selCol += 1;
        } else if (_selRow < cur.rows.length - 1) {
          _selRow += 1;
          _selCol = 0;
        }
        renderAll();
        focusSelectedSheetCell(win);
      } else if (e.key === 'Escape') {
        e.preventDefault();
        const curSheet = activeSheet();
        if (curSheet.rows[_selRow]) curSheet.rows[_selRow][_selCol] = _preEditCellVal;
        _dirty = _preEditDirty;
        if (_undoStack.length > _preEditUndoLen) _undoStack.length = _preEditUndoLen;
        _editingCell = false;
        renderAll();
        focusSelectedSheetCell(win);
      }
      return;
    }

    // Keyboard grid navigation inside spreadsheet wrap / cells
    if (_view === 'editor' && _doc?.kind === 'sheet' && !_editingCell && target?.closest('#docapp-sheet-wrap')) {
      const cur = activeSheet();
      const rowCount = cur.rows.length;
      const colCount = Math.max(1, ...cur.rows.map((r) => r.length));
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        _selRow = Math.min(rowCount - 1, _selRow + 1);
        renderAll();
        focusSelectedSheetCell(win);
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        _selRow = Math.max(0, _selRow - 1);
        renderAll();
        focusSelectedSheetCell(win);
      } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        _selCol = Math.min(colCount - 1, _selCol + 1);
        renderAll();
        focusSelectedSheetCell(win);
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault();
        _selCol = Math.max(0, _selCol - 1);
        renderAll();
        focusSelectedSheetCell(win);
      } else if (e.key === 'Tab') {
        e.preventDefault();
        if (e.shiftKey) {
          if (_selCol > 0) _selCol -= 1;
          else if (_selRow > 0) {
            _selRow -= 1;
            _selCol = colCount - 1;
          }
        } else if (_selCol < colCount - 1) {
          _selCol += 1;
        } else if (_selRow < rowCount - 1) {
          _selRow += 1;
          _selCol = 0;
        }
        renderAll();
        focusSelectedSheetCell(win);
      } else if ((e.key === 'Enter' || e.key === 'F2') && _doc.writable) {
        e.preventDefault();
        _preEditCellVal = cur.rows[_selRow]?.[_selCol] ?? '';
        _preEditDirty = _dirty;
        _preEditUndoLen = _undoStack.length;
        _editingCell = true;
        renderAll();
      } else if ((e.key === 'Delete' || e.key === 'Backspace') && _doc.writable) {
        e.preventDefault();
        pushUndo();
        updateSheetCell(_selRow, _selCol, '');
        scheduleDraftSave();
        renderAll();
        focusSelectedSheetCell(win);
      } else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey && _doc.writable) {
        e.preventDefault();
        _preEditCellVal = cur.rows[_selRow]?.[_selCol] ?? '';
        _preEditDirty = _dirty;
        _preEditUndoLen = _undoStack.length;
        pushUndo();
        updateSheetCell(_selRow, _selCol, e.key);
        _editingCell = true;
        _moveCellCaretEnd = true;
        scheduleDraftSave();
        renderAll();
      }
    }
  });
}

KibotoEventBus.on('auth:logout', () => closeDocsApp(true));

/**
 * Opens the Docs Office Suite window. Refuses silently when the current role cannot open 'docs'.
 * @param {{ path?: string, create?: "doc" | "sheet" | "deck" } | string | null} [opts]
 */
export async function openDocsApp(opts = null) {
  const user = currentUser();
  if (!user || !canOpen('docs', user)) return;
  const alreadyOpen = isOpen();
  if (isPhoneLayout() && _docMode === 'split') _docMode = 'edit';
  showWindow();
  const path = typeof opts === 'string' ? opts : opts?.path || '';
  const createKind = opts && typeof opts === 'object' ? opts.create : '';
  const wantCreate = createKind === 'doc' || createKind === 'sheet' || createKind === 'deck';
  if (!path && !wantCreate && !alreadyOpen && peekPendingAppState(DOCK_ID)) {
    const pending = peekPendingAppState(DOCK_ID);
    if (pending?.snap?.view === 'editor' && pending?.snap?.path) {
      await applyPendingAppState(DOCK_ID);
      return;
    }
    _view = 'home';
    _sidebarCollapsed = false;
    await applyPendingAppState(DOCK_ID);
    await fetchHomeData();
    return;
  }
  if (path) {
    if (alreadyOpen && _doc && _doc.path === path && _view === 'editor') {
      return;
    }
    const doOpenPath = async () => {
      await openFilePath(path);
      if (isOpen() && _engine === null) {
        try {
          const engineRes = await api.get('/api/docs/engine');
          if (isOpen() && engineRes && typeof engineRes === 'object' && 'installed' in engineRes) {
            _engine = engineRes;
            renderAll();
          }
        } catch {
          // Optional engine detection failure stays quiet
        }
      }
    };
    if (alreadyOpen && _dirty && _doc && _doc.path !== path) {
      confirmDiscardIfDirty(() => void doOpenPath());
    } else {
      await doOpenPath();
    }
  } else {
    if (alreadyOpen && _view === 'editor' && _doc && !wantCreate) {
      return;
    }
    const doHomeOrCreate = async () => {
      _view = 'home';
      _sidebarCollapsed = false;
      await fetchHomeData();
      if (wantCreate && isOpen()) {
        startCreate(createKind);
      }
    };
    if (wantCreate && alreadyOpen && _dirty) {
      confirmDiscardIfDirty(() => void doHomeOrCreate());
    } else {
      await doHomeOrCreate();
    }
  }
}

export function _resetDocsForTesting() {
  resetState();
  document.getElementById(WIN_ID)?.remove();
}

setStateHooks(DOCK_ID, {
  serializeState: () => ({
    v: 1,
    view: _view,
    path: _doc?.path || _asleepPath || '',
    docMode: _docMode,
    sheetIdx: _activeSheetIdx,
    cell: { r: _selRow, c: _selCol },
    slideIdx: _slideIdx,
    navFilter: _navFilter,
    layoutMode: _layoutMode,
    q: String(_searchQuery || '').slice(0, 120),
    sc: Math.round(document.getElementById('docapp-main')?.scrollTop || 0),
  }),
  restoreState: async (snap, ctx) => {
    if (!snap || typeof snap !== 'object') return;
    if (
      snap.navFilter === 'all' ||
      snap.navFilter === 'doc' ||
      snap.navFilter === 'sheet' ||
      snap.navFilter === 'deck'
    ) {
      _navFilter = snap.navFilter;
    }
    if (snap.layoutMode === 'grid' || snap.layoutMode === 'list') _layoutMode = snap.layoutMode;
    if (typeof snap.q === 'string') _searchQuery = snap.q.slice(0, 120);
    if (snap.docMode === 'edit' || snap.docMode === 'split' || snap.docMode === 'preview') _docMode = snap.docMode;
    if (snap.view === 'editor' && typeof snap.path === 'string' && snap.path) {
      if (!isOpen()) showWindow();
      await openFilePath(snap.path, { noWake: Boolean(ctx?.restoring), restoreView: snap });
    } else if (isOpen()) {
      renderAll();
    }
  },
});
