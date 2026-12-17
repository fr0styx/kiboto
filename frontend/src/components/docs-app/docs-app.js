/**
 * Built-in native Docs hybrid office suite app (Canvas Revamp).
 * Zero-RAM native Documents (.kdoc.md/.md/.txt), Formula Spreadsheets (.ksheet.json/.csv/.tsv),
 * and Markdown Slide Presentations (.kdeck.md), plus optional Collabora/OnlyOffice detection.
 * 100% lazy-loaded on first open (0 B first-load budget).
 */
import { ApiError, api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatBytes, formatDate, formatDateTime, formatNumber } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { canOpen, currentUser } from '../../route-access.js';
import { watchSideScroll } from '../../side-scroll.js';
import { SHORT_URL_SECS, signedUrl } from '../../signed-url.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { escapeHtml } from '../../utils.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import { colIndexToLetter, evaluateSheet } from './sheet-formula.js';
import '../../styles/docs-lazy.css';

await loadTexts('docs');

export const WIN_ID = 'docs-window';
export const DOCK_ID = 'docs';
export const ICON = '#i-docs';

const SUPPORTED_EXTS = ['.kdoc.md', '.kdeck.md', '.ksheet.json', '.md', '.markdown', '.txt', '.csv', '.tsv'];

const dm = () => /** @type {any} */ (window).DockManager;
const appTitle = () => t('docapp.title', 'Docs');

/**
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
 *   sheet: { format: string, delimiter: string, rows: string[][] } | null,
 *   slides: string[] | null,
 * }} OpenDoc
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

/** @type {Array<{ path: string, name: string, kind: 'doc' | 'sheet' | 'deck', size?: number, updated_at?: number }>} */
let _recent = [];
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
/** @type {null | { kind: 'doc' | 'sheet' | 'deck', folder: string, name: string, formatHint: string, blank: boolean }} */
let _createForm = null;
let _pickerOpen = false;
/** @type {'open' | 'folder'} */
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

// Spreadsheet editor state
/** @type {string[][]} */
let _sheetRows = [];
let _selRow = 0;
let _selCol = 0;
let _editingCell = false;

// Presentation editor state
/** @type {string[]} */
let _slides = [''];
let _slideIdx = 0;
let _presenting = false;

// Earlier versions state
let _versionsOpen = false;
let _versionsLoading = false;
/** @type {Array<{ id: string, label?: string, created?: number, mtime?: number, size?: number }>} */
let _versions = [];

/** @type {Array<() => void>} */
let _sideScrollStops = [];

function clearSideScrollers() {
  for (const stop of _sideScrollStops) stop();
  _sideScrollStops = [];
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
 * Safely sanitizes URLs for Markdown links (allows https:, http:, mailto:, #anchor).
 * @param {string} url
 */
function safeLinkUrl(url) {
  const trimmed = String(url || '').trim();
  if (/^(https?:|mailto:|#)/i.test(trimmed)) return trimmed;
  return '';
}

/**
 * Formats inline Markdown safely (bold, italic, inline code, links).
 * Input is escaped before applying inline formatting tags.
 * @param {string} rawText
 * @returns {string}
 */
function renderInlineMd(rawText) {
  let out = escapeHtml(rawText);
  out = out.replace(/`([^`]+)`/g, '<code>$1</code>');
  out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  out = out.replace(/\*([^*]+)\*/g, '<em>$1</em>');
  out = out.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_m, label, href) => {
    const safe = safeLinkUrl(href.replace(/&amp;/g, '&'));
    if (!safe) return label;
    return `<a href="${escapeHtml(safe)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
  });
  return out;
}

/**
 * Safe XSS-escaped Markdown renderer with headings, lists, blockquotes, callouts, tables, and fenced code.
 * @param {string} text
 * @returns {string}
 */
export function renderDocMarkdown(text) {
  const lines = String(text || '')
    .replace(/\r\n?/g, '\n')
    .split('\n');
  /** @type {string[]} */
  const out = [];
  /** @type {string[]} */
  let para = [];
  /** @type {'ul' | 'ol' | null} */
  let listType = null;
  /** @type {string[] | null} */
  let codeLines = null;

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
    if (codeLines !== null) {
      if (/^```/.test(line.trim())) {
        out.push(`<pre><code>${escapeHtml(codeLines.join('\n'))}</code></pre>`);
        codeLines = null;
      } else {
        codeLines.push(line);
      }
      continue;
    }
    if (/^```/.test(line.trim())) {
      flushPara();
      flushList();
      codeLines = [];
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
      out.push(`<h${lvl}>${renderInlineMd(h[2])}</h${lvl}>`);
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

    if (!line.trim()) {
      flushPara();
      flushList();
    } else {
      flushList();
      para.push(line.trim());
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
 * Splits a Markdown presentation into slides on standalone `---` lines outside fenced code blocks.
 * @param {string} md
 * @returns {string[]}
 */
export function splitDeckSlides(md) {
  const lines = String(md || '')
    .replace(/\r\n?/g, '\n')
    .split('\n');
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

function joinDeckSlides(slides) {
  return (slides.length ? slides : ['']).join('\n\n---\n\n');
}

function countWords(text) {
  const cleaned = String(text || '').trim();
  if (!cleaned) return 0;
  return cleaned.split(/\s+/).filter(Boolean).length;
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
    .find(Boolean);
  return first || t('docapp.slide_n', 'Slide {n}', { n: formatNumber(idx + 1) });
}

function parentFolderLabel(path) {
  const clean = String(path || '').replace(/\/+$/, '');
  const idx = clean.lastIndexOf('/');
  if (idx <= 0) return clean || '/';
  return clean.slice(0, idx);
}

function extBadge(name) {
  const low = String(name || '').toLowerCase();
  if (low.endsWith('.kdoc.md')) return '.kdoc';
  if (low.endsWith('.ksheet.json')) return '.ksheet';
  if (low.endsWith('.kdeck.md')) return '.kdeck';
  const dot = low.lastIndexOf('.');
  return dot > 0 ? low.slice(dot) : '';
}

function isNumericDisplay(val) {
  return /^-?\d+(?:[.,]\d+)?%?$/.test(String(val || '').trim());
}

/**
 * Clean inline SVG icon helpers (zero emoji, zero external assets).
 * @param {string} name
 * @param {string} [extraClass]
 */
function svgIcon(name, extraClass = '') {
  const cls = `docapp-svg${extraClass ? ` ${extraClass}` : ''}`;
  if (name === 'plus') {
    return raw(`<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>`);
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

function resetState() {
  clearSideScrollers();
  _view = 'home';
  _doc = null;
  _dirty = false;
  _saving = false;
  _loading = false;
  _errorMsg = '';
  _conflict = false;
  _recent = [];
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
  _pickerEntries = [];
  _pickerLoading = false;
  _docMode = 'split';
  _sheetRows = [];
  _selRow = 0;
  _selCol = 0;
  _editingCell = false;
  _slides = [''];
  _slideIdx = 0;
  _presenting = false;
  _versionsOpen = false;
  _versionsLoading = false;
  _versions = [];
}

function isOpen() {
  const win = document.getElementById(WIN_ID);
  return Boolean(win && win.classList.contains('open'));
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
      () => closeDocsApp(true),
      () => {},
      { confirmText: t('docapp.discard_btn', 'Discard') }
    );
    return;
  }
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
  if (header) makeDraggable(win, /** @type {HTMLElement} */ (header));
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
      d.windows[DOCK_ID].onClose = () => closeDocsApp();
    }
    d.restore(DOCK_ID);
  }
  bringToFront(win);
  return win;
}

function loadDocIntoState(payload) {
  _doc = payload;
  _view = 'editor';
  _dirty = false;
  _conflict = false;
  _errorMsg = '';
  _versionsOpen = false;
  _versions = [];
  _presenting = false;
  _newMenuOpen = false;
  _drawerOpen = false;
  _sidebarCollapsed = true;
  _inspectorOpen = false;

  if (payload.kind === 'sheet') {
    const rawRows = payload.sheet?.rows;
    _sheetRows =
      Array.isArray(rawRows) && rawRows.length
        ? rawRows.map((r) => (Array.isArray(r) ? r.map((c) => String(c ?? '')) : ['']))
        : Array.from({ length: 10 }, () => Array.from({ length: 6 }, () => ''));
    _selRow = 0;
    _selCol = 0;
    _editingCell = false;
  } else if (payload.kind === 'deck') {
    const rawSlides = payload.slides;
    _slides = Array.isArray(rawSlides) && rawSlides.length ? rawSlides.slice() : splitDeckSlides(payload.content);
    _slideIdx = 0;
  }
}

async function fetchHomeData() {
  _loading = true;
  renderAll();
  try {
    const [recentRes, engineRes] = await Promise.all([
      api.get('/api/docs/recent').catch(() => ({ items: [] })),
      api.get('/api/docs/engine').catch(() => null),
    ]);
    if (!isOpen()) return;
    _recent = Array.isArray(recentRes?.items) ? recentRes.items : [];
    _engine = engineRes && typeof engineRes === 'object' ? engineRes : null;
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('docapp.load_failed', 'Could not load Docs home.');
  } finally {
    _loading = false;
    if (isOpen()) renderAll();
  }
}

async function openFilePath(path) {
  if (!path) return;
  _loading = true;
  _errorMsg = '';
  renderAll();
  try {
    const res = await api.get(`/api/docs/open?path=${encodeURIComponent(path)}`);
    if (!isOpen()) return;
    loadDocIntoState(res);
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('docapp.open_failed', 'Could not open document.');
  } finally {
    _loading = false;
    if (isOpen()) renderAll();
  }
}

async function saveActiveDoc(force = false) {
  if (!_doc || _saving || !_doc.writable) return;
  _saving = true;
  _errorMsg = '';
  renderAll();
  try {
    const body =
      _doc.kind === 'sheet'
        ? { path: _doc.path, rows: _sheetRows, expected_etag: _doc.etag, force }
        : {
            path: _doc.path,
            content: _doc.kind === 'deck' ? joinDeckSlides(_slides) : _doc.content,
            expected_etag: _doc.etag,
            force,
          };
    const saved = await api.put('/api/docs/save', body);
    if (!isOpen()) return;
    _doc = saved;
    if (saved.kind === 'sheet' && saved.sheet?.rows) {
      _sheetRows = saved.sheet.rows.map((r) => r.slice());
    } else if (saved.kind === 'deck' && Array.isArray(saved.slides)) {
      _slides = saved.slides.slice();
      _slideIdx = Math.min(_slideIdx, Math.max(0, _slides.length - 1));
    }
    _dirty = false;
    _conflict = false;
    showToast(t('docapp.saved_toast', 'Saved {name}', { name: saved.name }), 'success');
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
    if (isOpen()) renderAll();
  }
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
    const created = await api.post('/api/docs/create', {
      folder,
      name,
      kind: _createForm.kind,
      format_hint: _createForm.formatHint,
      blank: _createForm.blank,
    });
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

/** @param {'open' | 'folder'} [purpose] */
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
    const evaluated = evaluateSheet(_sheetRows);
    const exportRows = evaluated.map((r) => r.map((c) => c.display));
    const res = await api.post('/api/docs/export-csv', {
      name: _doc.name,
      rows: exportRows,
      delimiter: ',',
    });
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
  const bodyHtml = renderDocMarkdown(_doc.content);
  const title = escapeHtml(_doc.name);
  const docHtml = `${'<' + '!doctype html>'}
<html lang="en">
<head><meta charset="utf-8"><title>${title}</title>
<style>:root{color-scheme:light dark;}body{font-family:system-ui,-apple-system,sans-serif;max-width:780px;margin:40px auto;padding:0 20px;line-height:1.65;}table{border-collapse:collapse;width:100%;}th,td{border:1px solid color-mix(in srgb,currentColor 20%,transparent);padding:6px 10px;text-align:left;}pre{background:color-mix(in srgb,currentColor 6%,transparent);padding:12px;overflow:auto;}</style>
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

async function loadVersionsList() {
  if (!_doc) return;
  _versionsLoading = true;
  renderAll();
  try {
    const res = await api.get(`/api/fs/versions?path=${encodeURIComponent(_doc.path)}`);
    if (!isOpen()) return;
    _versions = Array.isArray(res?.versions) ? res.versions : [];
  } catch (err) {
    if (!isOpen()) return;
    _versions = [];
    _errorMsg = (err && err.message) || t('docapp.versions_failed', 'Could not load earlier versions.');
  } finally {
    _versionsLoading = false;
    if (isOpen()) renderAll();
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
  else if (fmt === 'bold') insert = `**${sel || 'bold text'}**`;
  else if (fmt === 'italic') insert = `*${sel || 'italic text'}*`;
  else if (fmt === 'list') insert = `\n- ${sel || 'List item'}\n`;
  else if (fmt === 'quote') insert = `\n> ${sel || 'Quoted text'}\n`;
  else if (fmt === 'callout') insert = `\n> [!NOTE]\n> ${sel || 'Key detail here.'}\n`;
  else if (fmt === 'table') insert = `\n| Column 1 | Column 2 |\n| --- | --- |\n| Value 1 | Value 2 |\n`;
  else if (fmt === 'link') insert = `[${sel || 'Link text'}](https://example.com)`;
  else return;

  _doc.content = text.slice(0, start) + insert + text.slice(end);
  _dirty = true;
  renderAll();
  const nextTa = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('docapp-doc-textarea'));
  if (nextTa) {
    nextTa.focus();
    const pos = start + insert.length;
    nextTa.setSelectionRange(pos, pos);
  }
}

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
  let statusLine = t('docapp.engine_none', 'Optional Collabora / OnlyOffice: Not installed');
  let detailLine = '';
  let actionLabel = `${t('docapp.engine_add_apps', 'Add Collabora in Apps')} ›`;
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
        <span>${t('docapp.builtin_engine', 'Built-in fast editor · 0 MB RAM')}</span>
      </div>
      <div class="docapp-engine-sub">
        <div class="docapp-engine-badge">
          <span class="docapp-engine-dot ${dotClass}" aria-hidden="true"></span>
          <span>${statusLine}</span>
        </div>
        ${detailLine ? html`<span>${detailLine}</span>` : raw('')}
        <button type="button" class="docapp-engine-link" data-docapp-act="open-engine" title="${actionTitle}">
          ${actionLabel}
        </button>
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

  return html`
    <aside class="docapp-sidebar" aria-label="${t('docapp.sidebar_label', 'Docs navigation')}">
      <div class="docapp-new-wrap">
        <button
          type="button"
          class="${newBtnClass}"
          data-docapp-act="toggle-new-menu"
          aria-expanded="${_newMenuOpen ? 'true' : 'false'}"
        >
          ${svgIcon('plus')}
          <span>${t('docapp.new_btn', 'New')}</span>
        </button>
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
                <span class="docapp-nav-text">${t('docapp.browse_folders_hint', 'Browse shares and folders')}</span>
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

function renderCreatePanel() {
  if (!_createForm) return raw('');
  const f = _createForm;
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
  const visibleEntries = _pickerEntries.filter((e) =>
    _pickerPurpose === 'folder' ? e.is_dir : e.is_dir || isSupportedDocName(e.name)
  );
  return html`
    <section class="docapp-panel" aria-label="${t('docapp.picker_title', 'Browse Files')}">
      <div class="docapp-panel-head">
        <h2 class="docapp-panel-title">
          ${
            _pickerPurpose === 'folder'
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
          _pickerPurpose === 'folder' && _pickerPath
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
                        <span class="docapp-badge">${t('docapp.file_badge', 'File')}</span>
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
        <div class="docapp-quick-grid">
          <button type="button" class="docapp-quick-card" data-docapp-new="doc">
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
            <button type="button" class="docapp-recent-row" data-docapp-open="${item.path}">
              <span class="docapp-kind-icon is-${item.kind}" aria-hidden="true">
                ${svgIcon(item.kind, 'docapp-svg-sm')}
              </span>
              <span class="docapp-recent-main">
                <span class="docapp-recent-name">${item.name}</span>
                <span class="docapp-recent-path">${item.path}</span>
              </span>
              <span class="docapp-badge">${kindLabel(item.kind)}</span>
              <span class="docapp-recent-meta">${formatBytes(item.size || 0)}</span>
              <span class="docapp-recent-meta">
                ${item.updated_at ? formatDate(item.updated_at * 1000) : ''}
              </span>
            </button>
          `
        )}
      </div>
    `;
  }

  return html`
    <div class="docapp-tile-grid">
      ${items.map((item) => {
        const ext = extBadge(item.name);
        const folder = parentFolderLabel(item.path);
        const dateStr = item.updated_at ? formatDate(item.updated_at * 1000) : formatBytes(item.size || 0);
        const sub = [dateStr, folder].filter(Boolean).join(' · ');
        return html`
          <button type="button" class="docapp-tile" data-docapp-open="${item.path}">
            <span class="docapp-tile-preview is-${item.kind}" aria-hidden="true">
              ${tileWireframe(item.kind)}
              ${ext ? html`<span class="docapp-tile-ext">${ext}</span>` : raw('')}
            </span>
            <span class="docapp-tile-meta">
              <span class="docapp-tile-name">${item.name}</span>
              <span class="docapp-tile-sub">${sub}</span>
            </span>
          </button>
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
      <button type="button" class="docapp-btn" data-docapp-act="open-picker">
        ${svgIcon('folder', 'docapp-svg-sm')}
        <span>${t('docapp.open_from_files', 'Open from Files')}</span>
      </button>
    </header>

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

    <div class="docapp-lib-scroll">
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
        <h1 class="docapp-filename" title="${_doc.path}">${_doc.name}</h1>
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
        <button
          type="button"
          class="docapp-btn is-ghost"
          data-docapp-act="toggle-versions"
          aria-pressed="${_versionsOpen ? 'true' : 'false'}"
        >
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
  const eng = _engine;
  const engName = eng?.label || eng?.engine || 'Collabora';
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
                        <span>${label} · ${formatBytes(v.size || 0)}</span>
                        <a class="docapp-version-dl" href="${dlUrl}" target="_blank" rel="noopener noreferrer">
                          ${t('docapp.download_version', 'Download copy')}
                        </a>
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
              ? html`<button type="button" class="docapp-btn" data-docapp-act="export-html">
                ${t('docapp.export_html', 'Export HTML')}
              </button>`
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

function renderDocWorkspace() {
  if (!_doc) return raw('');
  const ro = !_doc.writable;
  const words = countWords(_doc.content);
  const chars = (_doc.content || '').length;
  const fmtBtns = [
    ['h1', t('docapp.fmt_h1', 'H1')],
    ['h2', t('docapp.fmt_h2', 'H2')],
    ['bold', t('docapp.fmt_bold', 'Bold')],
    ['italic', t('docapp.fmt_italic', 'Italic')],
    ['list', t('docapp.fmt_list', 'List')],
    ['quote', t('docapp.fmt_quote', 'Quote')],
    ['callout', t('docapp.fmt_callout', 'Callout')],
    ['table', t('docapp.fmt_table', 'Table')],
    ['link', t('docapp.fmt_link', 'Link')],
  ];
  return html`
    <div class="docapp-subtoolbar" role="toolbar" aria-label="${t('docapp.doc_toolbar', 'Document formatting')}">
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
      <button type="button" class="docapp-btn" data-docapp-act="export-html">
        ${t('docapp.export_html', 'Export HTML')}
      </button>
    </div>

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
                  ${raw(renderDocMarkdown(_doc.content))}
                </div>
              </div>
            `
            : raw('')
        }
      </div>
    </div>

    <div class="docapp-statusbar">
      <span id="docapp-doc-counts">${t('docapp.word_count', '{n, plural, one {# word} other {# words}}', { n: words })} · ${t('docapp.char_count', '{n, plural, one {# character} other {# characters}}', { n: chars })}</span>
      <span class="docapp-statusbar-path">${_doc.path}</span>
    </div>
  `;
}

function renderSheetWorkspace() {
  if (!_doc) return raw('');
  const ro = !_doc.writable;
  const rows = _sheetRows.length ? _sheetRows : [['']];
  const colCount = Math.max(1, ...rows.map((r) => r.length));
  const evaluated = evaluateSheet(rows);
  const selAddr = `${colIndexToLetter(_selCol)}${_selRow + 1}`;
  const selRaw = rows[_selRow]?.[_selCol] ?? '';
  const selEval = evaluated[_selRow]?.[_selCol];

  return html`
    <div class="docapp-subtoolbar" role="toolbar" aria-label="${t('docapp.sheet_toolbar', 'Spreadsheet tools')}">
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
        title="${ro || rows.length <= 1 ? t('docapp.cannot_remove_last', 'Cannot remove the last row') : t('docapp.del_row', '- Row')}"
        ${ro || rows.length <= 1 ? raw('disabled') : raw('')}
      >
        ${t('docapp.del_row', '- Row')}
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-sheet="add-col"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.add_col', '+ Column')}"
        ${ro ? raw('disabled') : raw('')}
      >
        ${t('docapp.add_col', '+ Column')}
      </button>
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-sheet="del-col"
        title="${ro || colCount <= 1 ? t('docapp.cannot_remove_last_col', 'Cannot remove the last column') : t('docapp.del_col', '- Column')}"
        ${ro || colCount <= 1 ? raw('disabled') : raw('')}
      >
        ${t('docapp.del_col', '- Column')}
      </button>
      <span class="docapp-spacer"></span>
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
        ${selEval && selEval.isFormula ? `= ${selEval.display}` : ''}
      </span>
    </div>

    <div class="docapp-sheet-stage">
      <div
        class="docapp-sheet-wrap"
        id="docapp-sheet-wrap"
        role="region"
        tabindex="0"
        aria-label="${t('docapp.sheet_grid_label', 'Spreadsheet grid')}"
      >
        <table class="docapp-sheet-table">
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
                <tr>
                  <th scope="row" class="docapp-row-head">${formatNumber(r + 1)}</th>
                  ${Array.from({ length: colCount }, (_, c) => {
                    const isSel = r === _selRow && c === _selCol;
                    const ev = evaluated[r]?.[c] || { display: '', isFormula: false, error: '' };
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
                      isNumericDisplay(ev.display) ? 'is-num' : '',
                    ]
                      .filter(Boolean)
                      .join(' ');
                    return html`
                      <td>
                        <button
                          type="button"
                          class="${btnCls}"
                          data-docapp-cell="${r}:${c}"
                          aria-label="${cellAddr}: ${ev.display || t('docapp.empty_cell', 'empty')}"
                        >
                          ${ev.display}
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

    <div class="docapp-statusbar">
      <span>${t('docapp.sheet_dims', '{rows, plural, one {# row} other {# rows}} × {cols, plural, one {# column} other {# columns}}', { rows: rows.length, cols: colCount })}</span>
      <span class="docapp-statusbar-path">${_doc.path}</span>
    </div>
  `;
}

function renderDeckWorkspace() {
  if (!_doc) return raw('');
  const ro = !_doc.writable;
  const total = _slides.length;
  const curSlide = _slides[_slideIdx] ?? '';
  const { body: slideBody } = splitSlideNotes(curSlide);

  return html`
    <div class="docapp-subtoolbar" role="toolbar" aria-label="${t('docapp.deck_toolbar', 'Presentation controls')}">
      <button
        type="button"
        class="docapp-btn is-ghost"
        data-docapp-deck="add"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.add_slide', '+ Slide')}"
        ${ro ? raw('disabled') : raw('')}
      >
        ${t('docapp.add_slide', '+ Slide')}
      </button>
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
      <span class="docapp-pill is-neutral">
        ${t('docapp.slide_counter', 'Slide {cur} of {total}', { cur: formatNumber(_slideIdx + 1), total: formatNumber(total) })}
      </span>
    </div>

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
        <div class="docapp-deck-hint">
          ${t('docapp.speaker_notes_empty', 'Add speaker notes after a ??? line on any slide.')}
        </div>
      </div>
      <div class="docapp-slide-stage-wrap">
        <div class="docapp-slide-canvas docapp-prose" aria-label="${t('docapp.slide_preview_label', 'Slide preview')}">
          ${raw(renderDocMarkdown(slideBody))}
        </div>
      </div>
    </div>

    <div class="docapp-statusbar">
      <span>${t('docapp.slide_counter', 'Slide {cur} of {total}', { cur: formatNumber(_slideIdx + 1), total: formatNumber(total) })}</span>
      <span class="docapp-statusbar-path">${_doc.path}</span>
    </div>
  `;
}

function renderPresenterOverlay() {
  if (!_presenting || !_doc || _doc.kind !== 'deck') return raw('');
  const total = _slides.length;
  const curSlide = _slides[_slideIdx] ?? '';
  const { body, notes } = splitSlideNotes(curSlide);

  return html`
    <div
      class="docapp-presenter"
      id="docapp-presenter"
      tabindex="-1"
      role="dialog"
      aria-modal="true"
      aria-label="${t('docapp.presenter_title', 'Presenter view')}"
    >
      <div class="docapp-presenter-stage">
        <div class="docapp-presenter-slide docapp-prose">${raw(renderDocMarkdown(body))}</div>
        <div class="docapp-presenter-notes" aria-label="${t('docapp.speaker_notes', 'Speaker notes')}">
          <span class="docapp-presenter-notes-label">${t('docapp.speaker_notes', 'Speaker notes')}</span>
          <p class="docapp-presenter-notes-body">
            ${notes || t('docapp.speaker_notes_empty', 'Add speaker notes after a ??? line on any slide.')}
          </p>
        </div>
      </div>
      <div class="docapp-presenter-bar">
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
        <div class="docapp-studio-actions">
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
  const scrollers = shell.querySelectorAll(
    '.docapp-chips-row, .docapp-subtoolbar, #docapp-sheet-wrap, .docapp-slide-strip'
  );
  for (const el of scrollers) {
    _sideScrollStops.push(watchSideScroll(el));
  }
}

function renderAll() {
  const shell = document.getElementById('docapp-shell');
  if (!shell) return;

  const titleEl = document.getElementById('docapp-win-title');
  if (titleEl) {
    titleEl.textContent = _view === 'editor' && _doc ? `${_doc.name} — ${appTitle()}` : appTitle();
  }

  const banners = html`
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
    shell.innerHTML = html`
      <div class="${frameCls}">
        ${renderSidebar()}
        <main class="docapp-main">
          ${banners}
          ${renderHome()}
        </main>
      </div>
    `;
    attachSideScrollers(shell);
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
      <main class="docapp-main">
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

  if (_presenting) {
    const pres = document.getElementById('docapp-presenter');
    if (pres && !pres.contains(document.activeElement)) {
      pres.focus();
    }
  } else if (_editingCell) {
    /** @type {HTMLInputElement | null} */ (document.getElementById('docapp-active-cell'))?.focus();
  }
}

function syncDirtyUi(win) {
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
  const unsavedBadge = document.getElementById('docapp-unsaved-badge');
  if (unsavedBadge) unsavedBadge.hidden = !_dirty;

  const savedBadge = document.getElementById('docapp-saved-badge');
  if (savedBadge) savedBadge.hidden = _dirty || !_doc?.writable;

  if (_doc?.kind === 'doc') {
    const countsEl = document.getElementById('docapp-doc-counts');
    if (countsEl) {
      const words = countWords(_doc.content);
      const chars = (_doc.content || '').length;
      countsEl.textContent = `${t('docapp.word_count', '{n, plural, one {# word} other {# words}}', { n: words })} · ${t('docapp.char_count', '{n, plural, one {# character} other {# characters}}', { n: chars })}`;
    }
  } else if (_doc?.kind === 'deck') {
    const activeExcerpt = win.querySelector('.docapp-slide-thumb.is-active .docapp-slide-excerpt');
    if (activeExcerpt) activeExcerpt.textContent = slideTitleExcerpt(_slides[_slideIdx] ?? '', _slideIdx);
  } else if (_doc?.kind === 'sheet') {
    const evaluated = evaluateSheet(_sheetRows);
    const ev = evaluated[_selRow]?.[_selCol];
    const fxVal = document.getElementById('docapp-fx-val');
    if (fxVal) fxVal.textContent = ev && ev.isFormula ? `= ${ev.display}` : '';
  }
}

function refreshSheetGridInPlace() {
  const wrap = document.getElementById('docapp-sheet-wrap');
  if (!wrap || !_doc || _doc.kind !== 'sheet') return;
  const rows = _sheetRows.length ? _sheetRows : [['']];
  const colCount = Math.max(1, ...rows.map((r) => r.length));
  const evaluated = evaluateSheet(rows);
  const buttons = wrap.querySelectorAll('[data-docapp-cell]');
  for (const btn of buttons) {
    const [rStr, cStr] = (btn.getAttribute('data-docapp-cell') || '0:0').split(':');
    const r = parseInt(rStr, 10) || 0;
    const c = parseInt(cStr, 10) || 0;
    if (r >= rows.length || c >= colCount) continue;
    const ev = evaluated[r]?.[c] || { display: '', isFormula: false, error: '' };
    btn.textContent = ev.display;
    btn.classList.toggle('is-formula', Boolean(ev.isFormula));
    btn.classList.toggle('is-err', Boolean(ev.error));
    btn.classList.toggle('is-num', isNumericDisplay(ev.display));
    btn.setAttribute('aria-label', `${colIndexToLetter(c)}${r + 1}: ${ev.display || t('docapp.empty_cell', 'empty')}`);
  }
}

function goHome(force = false) {
  if (!force && _dirty && _doc) {
    showDangerConfirm(
      t('docapp.unsaved_title', 'Discard unsaved changes?'),
      t('docapp.unsaved_msg', 'You have unsaved edits in "{name}". Continue without saving?', { name: _doc.name }),
      () => goHome(true),
      () => {},
      { confirmText: t('docapp.discard_btn', 'Discard') }
    );
    return;
  }
  _doc = null;
  _dirty = false;
  _conflict = false;
  _errorMsg = '';
  _presenting = false;
  _versionsOpen = false;
  _inspectorOpen = false;
  _sidebarCollapsed = false;
  _drawerOpen = false;
  _view = 'home';
  fetchHomeData();
}

function updateSheetCell(r, c, value) {
  while (_sheetRows.length <= r) _sheetRows.push([]);
  const colCount = Math.max(c + 1, ..._sheetRows.map((row) => row.length));
  for (const row of _sheetRows) {
    while (row.length < colCount) row.push('');
  }
  _sheetRows[r][c] = String(value ?? '');
  _dirty = true;
}

function confirmDiscardIfDirty(onProceed) {
  if (_dirty && _doc) {
    showDangerConfirm(
      t('docapp.unsaved_title', 'Discard unsaved changes?'),
      t('docapp.unsaved_msg', 'You have unsaved edits in "{name}". Continue without saving?', { name: _doc.name }),
      () => {
        _dirty = false;
        onProceed();
      },
      () => {},
      { confirmText: t('docapp.discard_btn', 'Discard') }
    );
    return;
  }
  onProceed();
}

function exitEditorToHomeState() {
  _doc = null;
  _dirty = false;
  _conflict = false;
  _errorMsg = '';
  _presenting = false;
  _versionsOpen = false;
  _inspectorOpen = false;
  _sidebarCollapsed = false;
  _drawerOpen = false;
  _view = 'home';
}

function startCreate(kind) {
  const applyCreate = () => {
    const defaultFolder = _pickerPath || _pickerRoots[0]?.path || '';
    const defaultFmt = kind === 'sheet' ? 'ksheet' : kind === 'deck' ? 'kdeck' : 'kdoc';
    if (_view !== 'home') exitEditorToHomeState();
    _createForm = {
      kind,
      folder: defaultFolder,
      name: '',
      formatHint: defaultFmt,
      blank: false,
    };
    _newMenuOpen = false;
    _drawerOpen = false;
    renderAll();
    /** @type {HTMLInputElement | null} */ (document.getElementById('docapp-new-name'))?.focus();
  };
  if (_view !== 'home') confirmDiscardIfDirty(applyCreate);
  else applyCreate();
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
      if (_createForm && p) _createForm.folder = p;
      _pickerOpen = false;
      renderAll();
      return;
    }

    const fmtEl = target.closest('[data-docapp-fmt]');
    if (fmtEl) {
      applyDocFormat(fmtEl.getAttribute('data-docapp-fmt') || '');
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
        _editingCell = true;
      } else {
        _selRow = r;
        _selCol = c;
        _editingCell = false;
      }
      renderAll();
      return;
    }

    const sheetActEl = target.closest('[data-docapp-sheet]');
    if (sheetActEl && _doc?.writable) {
      const sAct = sheetActEl.getAttribute('data-docapp-sheet');
      const cols = Math.max(1, ..._sheetRows.map((r) => r.length));
      if (sAct === 'add-row') {
        _sheetRows.push(Array.from({ length: cols }, () => ''));
        _dirty = true;
      } else if (sAct === 'del-row' && _sheetRows.length > 1) {
        _sheetRows.splice(_selRow, 1);
        _selRow = Math.min(_selRow, _sheetRows.length - 1);
        _dirty = true;
      } else if (sAct === 'add-col') {
        for (const r of _sheetRows) r.push('');
        _dirty = true;
      } else if (sAct === 'del-col' && cols > 1) {
        for (const r of _sheetRows) r.splice(_selCol, 1);
        _selCol = Math.min(_selCol, cols - 2);
        _dirty = true;
      }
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
        renderAll();
        return;
      }
      if (!_doc?.writable) return;
      if (dAct === 'add') {
        _slides.splice(_slideIdx + 1, 0, `## ${t('docapp.new_slide_heading', 'New Slide')}\n\n- `);
        _slideIdx += 1;
        _dirty = true;
      } else if (dAct === 'duplicate') {
        _slides.splice(_slideIdx + 1, 0, _slides[_slideIdx] || '');
        _slideIdx += 1;
        _dirty = true;
      } else if (dAct === 'up' && _slideIdx > 0) {
        const tmp = _slides[_slideIdx - 1];
        _slides[_slideIdx - 1] = _slides[_slideIdx];
        _slides[_slideIdx] = tmp;
        _slideIdx -= 1;
        _dirty = true;
      } else if (dAct === 'down' && _slideIdx < _slides.length - 1) {
        const tmp = _slides[_slideIdx + 1];
        _slides[_slideIdx + 1] = _slides[_slideIdx];
        _slides[_slideIdx] = tmp;
        _slideIdx += 1;
        _dirty = true;
      } else if (dAct === 'delete' && _slides.length > 1) {
        _slides.splice(_slideIdx, 1);
        _slideIdx = Math.min(_slideIdx, _slides.length - 1);
        _dirty = true;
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
      else if (exiting) _presenting = false;
      renderAll();
      if (exiting) /** @type {HTMLElement | null} */ (win.querySelector('[data-docapp-deck="present"]'))?.focus();
      return;
    }

    const actEl = target.closest('[data-docapp-act]');
    if (!actEl) return;
    const act = actEl.getAttribute('data-docapp-act');
    if (act === 'home') goHome();
    else if (act === 'save') await saveActiveDoc(false);
    else if (act === 'force-save') await saveActiveDoc(true);
    else if (act === 'reload' && _doc) await openFilePath(_doc.path);
    else if (act === 'open-picker') {
      const goOpenPicker = async () => {
        if (_view !== 'home') exitEditorToHomeState();
        await openFilesPicker('open');
      };
      if (_view !== 'home') confirmDiscardIfDirty(() => void goOpenPicker());
      else await goOpenPicker();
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
    else if (act === 'dismiss-error') {
      _errorMsg = '';
      renderAll();
    }
  });

  win.addEventListener('submit', async (e) => {
    const form = /** @type {HTMLFormElement | null} */ (e.target);
    if (form?.id === 'docapp-create-form') {
      e.preventDefault();
      await submitCreateForm();
    }
  });

  win.addEventListener('input', (e) => {
    const el = /** @type {HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement | null} */ (e.target);
    if (!el) return;
    if (el.id === 'docapp-search-input') {
      _searchQuery = el.value;
      const content = document.getElementById('docapp-lib-content');
      if (content) content.innerHTML = renderLibraryItems();
      const clr = document.getElementById('docapp-search-clear');
      if (clr) clr.hidden = !_searchQuery;
    } else if (el.id === 'docapp-new-name' && _createForm) {
      _createForm.name = el.value;
    } else if (el.id === 'docapp-new-folder' && _createForm) {
      _createForm.folder = el.value;
    } else if (el.id === 'docapp-doc-textarea' && _doc) {
      _doc.content = el.value;
      _dirty = true;
      const preview = win.querySelector('.docapp-preview-pane');
      if (preview) preview.innerHTML = renderDocMarkdown(_doc.content);
      syncDirtyUi(win);
    } else if (el.id === 'docapp-slide-textarea' && _doc) {
      _slides[_slideIdx] = el.value;
      _dirty = true;
      const { body } = splitSlideNotes(el.value);
      const canvas = win.querySelector('.docapp-slide-canvas');
      if (canvas) canvas.innerHTML = renderDocMarkdown(body);
      syncDirtyUi(win);
    } else if (el.id === 'docapp-fx-input' && _doc?.writable) {
      updateSheetCell(_selRow, _selCol, el.value);
      syncDirtyUi(win);
      refreshSheetGridInPlace();
    } else if (el.id === 'docapp-active-cell' && _doc?.writable) {
      const r = parseInt(el.getAttribute('data-cell-r') || '0', 10) || 0;
      const c = parseInt(el.getAttribute('data-cell-c') || '0', 10) || 0;
      updateSheetCell(r, c, el.value);
      syncDirtyUi(win);
    }
  });

  win.addEventListener('change', (e) => {
    const el = /** @type {HTMLSelectElement | HTMLInputElement | null} */ (e.target);
    if (!el) return;
    if (el.id === 'docapp-new-format' && _createForm) {
      _createForm.formatHint = el.value;
    } else if (el.id === 'docapp-fx-input') {
      refreshSheetGridInPlace();
    } else if (el.id === 'docapp-active-cell') {
      _editingCell = false;
      renderAll();
    }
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
        _presenting = false;
        renderAll();
        /** @type {HTMLElement | null} */ (win.querySelector('[data-docapp-deck="present"]'))?.focus();
      }
      return;
    }

    const mod = e.metaKey || e.ctrlKey;
    if (mod && e.key.toLowerCase() === 's') {
      e.preventDefault();
      if (_view === 'editor' && _doc?.writable) saveActiveDoc(false);
      return;
    }

    const target = /** @type {HTMLElement | null} */ (e.target);
    if (target?.id === 'docapp-fx-input' && e.key === 'Enter') {
      e.preventDefault();
      _editingCell = false;
      renderAll();
    } else if (target?.id === 'docapp-active-cell') {
      if (e.key === 'Enter') {
        e.preventDefault();
        _editingCell = false;
        _selRow = Math.min(_sheetRows.length - 1, _selRow + 1);
        renderAll();
      } else if (e.key === 'Escape') {
        e.preventDefault();
        _editingCell = false;
        renderAll();
      }
    }
  });
}

/**
 * Opens the Docs Office Suite window. Refuses silently when the current role cannot open 'docs'.
 * @param {{ path?: string } | string | null} [opts]
 */
export async function openDocsApp(opts = null) {
  const user = currentUser();
  if (!user || !canOpen('docs', user)) return;
  showWindow();
  const path = typeof opts === 'string' ? opts : opts?.path || '';
  if (path) {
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
  } else {
    _view = 'home';
    _sidebarCollapsed = false;
    await fetchHomeData();
  }
}

export function _resetDocsForTesting() {
  resetState();
  document.getElementById(WIN_ID)?.remove();
}
