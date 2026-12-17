/**
 * Built-in native Docs hybrid office suite app (Wave 3).
 * Zero-RAM native Documents (.kdoc.md/.md/.txt), Formula Spreadsheets (.ksheet.json/.csv/.tsv),
 * and Markdown Slide Presentations (.kdeck.md), plus optional Collabora/OnlyOffice detection.
 * 100% lazy-loaded on first open (0 B first-load budget).
 */
import { ApiError, api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatBytes, formatDate, formatDateTime, formatNumber } from '../../format.js';
import { html, raw } from '../../html.js';
import { escapeHtml } from '../../utils.js';
import { loadTexts, t } from '../../i18n.js';
import { canOpen, currentUser } from '../../route-access.js';
import { SHORT_URL_SECS, signedUrl } from '../../signed-url.js';
import { showDangerConfirm, showToast } from '../../toast.js';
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

// Earlier versions drawer
let _versionsOpen = false;
let _versionsLoading = false;
/** @type {Array<{ id: string, label?: string, created?: number, mtime?: number, size?: number }>} */
let _versions = [];

/**
 * Checks if a filename is a supported native Docs file.
 * @param {string} name
 */
export function isSupportedDocName(name) {
  const low = String(name || '').toLowerCase();
  return SUPPORTED_EXTS.some((ext) => low.endsWith(ext));
}

/**
 * Safely sanitizes URLs for Markdown links (allows https:, http:, mailto:, #anchor, relative /).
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
  /** @type {'ul' | 'ol' | null} */
  let listType = null;
  /** @type {string[]} */
  let para = [];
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

    // Markdown table: header row + separator row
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
      i += 1; // skip separator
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
  const first = String(md || '')
    .split('\n')
    .map((l) => l.replace(/^#+\s*/, '').trim())
    .find(Boolean);
  return first || t('docapp.slide_n', 'Slide {n}', { n: formatNumber(idx + 1) });
}

function resetState() {
  _view = 'home';
  _doc = null;
  _dirty = false;
  _saving = false;
  _loading = false;
  _errorMsg = '';
  _conflict = false;
  _recent = [];
  _engine = null;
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
  win.innerHTML = html`
    <div class="os-window-header" data-phone-head="1">
      <div class="os-window-title">
        <svg class="ic docapp-ic" aria-hidden="true"><use href="${ICON}"></use></svg>
        <span id="docapp-win-title">${appTitle()}</span>
      </div>
      <div class="os-window-controls">
        <button
          type="button"
          class="os-win-btn os-win-min"
          data-docapp-win="min"
          aria-label="${t('window.minimize', 'Minimize')}"
          title="${t('window.minimize', 'Minimize')}"
        >
          <svg class="ic" aria-hidden="true"><use href="#i-min"></use></svg>
        </button>
        <button
          type="button"
          class="os-win-btn os-win-max"
          data-docapp-win="max"
          aria-label="${t('ui.maximize', 'Maximize')}"
          title="${t('ui.maximize', 'Maximize')}"
        >
          <svg class="ic" aria-hidden="true"><use href="#i-max"></use></svg>
        </button>
        <button
          type="button"
          class="os-win-btn os-win-close"
          data-docapp-win="close"
          aria-label="${t('diagnostics.close_btn', 'Close')}"
          title="${t('diagnostics.close_btn', 'Close')}"
        >
          <svg class="ic" aria-hidden="true"><use href="#i-x"></use></svg>
        </button>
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
  _pickerPath = path;
  _pickerLoading = true;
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

async function toggleVersionsDrawer() {
  if (!_doc || !_doc.path) return;
  _versionsOpen = !_versionsOpen;
  if (!_versionsOpen) {
    renderAll();
    return;
  }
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

function renderEnginePill() {
  const eng = _engine;
  let dotClass = '';
  let statusText = t('docapp.engine_none', 'Optional Collabora / OnlyOffice: Not installed');
  let btnLabel = t('docapp.engine_install', 'Install in App Center');
  if (eng?.installed) {
    const name = eng.label || eng.engine || 'Office';
    if (eng.running) {
      dotClass = 'is-on';
      statusText = t('docapp.engine_running', '{name}: Running', { name });
    } else {
      dotClass = 'is-warn';
      statusText = t('docapp.engine_stopped', '{name}: Stopped', { name });
    }
    btnLabel = t('docapp.engine_open', 'Open in App Center');
  }
  return html`
    <div class="docapp-engine-pill">
      <span class="docapp-engine-dot ${dotClass}" aria-hidden="true"></span>
      <span>${statusText}</span>
      <button type="button" class="docapp-btn docapp-btn-ghost" data-docapp-act="open-engine">${btnLabel}</button>
    </div>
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
        <h3 class="docapp-panel-title">${t('docapp.new_kind_heading', 'New {kind}', { kind: kindLabel(f.kind) })}</h3>
        <button type="button" class="docapp-btn docapp-btn-ghost" data-docapp-act="cancel-create">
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
          class="docapp-btn docapp-btn-primary"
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
        <h3 class="docapp-panel-title">
          ${
            _pickerPurpose === 'folder'
              ? t('docapp.pick_folder_title', 'Choose destination folder')
              : t('docapp.pick_file_title', 'Open from Files')
          }
        </h3>
        <button type="button" class="docapp-btn docapp-btn-ghost" data-docapp-act="close-picker">
          ${t('docapp.close', 'Close')}
        </button>
      </div>
      <div class="docapp-form-row">
        ${_pickerRoots.map(
          (r) => html`
            <button type="button" class="docapp-btn" data-docapp-browse="${r.path}">${r.name}</button>
          `
        )}
        ${
          parentPath && parentPath !== _pickerPath && !_pickerRoots.some((r) => r.path === _pickerPath)
            ? html`<button type="button" class="docapp-btn" data-docapp-browse="${parentPath}">
              ${t('docapp.up_folder', 'Up')}
            </button>`
            : raw('')
        }
        <span class="docapp-recent-path">${_pickerPath}</span>
        <span class="docapp-spacer"></span>
        ${
          _pickerPurpose === 'folder' && _pickerPath
            ? html`<button type="button" class="docapp-btn docapp-btn-primary" data-docapp-select-folder="${_pickerPath}">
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
                        <span class="docapp-recent-meta"></span>
                        <span class="docapp-recent-meta"></span>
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
                        <span class="docapp-recent-meta"></span>
                      </button>
                    `
                  )
        }
      </div>
    </section>
  `;
}

function renderHome() {
  return html`
    <div class="docapp-home">
      <div class="docapp-home-head">
        <div>
          <h2 class="docapp-home-title">${t('docapp.home_heading', 'Docs Office Suite')}</h2>
          <p class="docapp-home-sub">
            ${t(
              'docapp.home_sub',
              'Create and edit documents, spreadsheets, and slide presentations directly in your shares with zero idle RAM.'
            )}
          </p>
        </div>
        ${renderEnginePill()}
      </div>

      <div class="docapp-create-grid">
        <button type="button" class="docapp-card-btn" data-docapp-new="doc">
          <span class="docapp-card-kind">${['.kdoc.md', '.md', '.txt'].join(' · ')}</span>
          <span class="docapp-card-title">${t('docapp.new_doc', 'New Document')}</span>
          <span class="docapp-card-desc">
            ${t('docapp.new_doc_desc', 'Structured Markdown rich documents with tables, callouts, live preview, and HTML export.')}
          </span>
        </button>
        <button type="button" class="docapp-card-btn" data-docapp-new="sheet">
          <span class="docapp-card-kind">${['.ksheet.json', '.csv', '.tsv'].join(' · ')}</span>
          <span class="docapp-card-title">${t('docapp.new_sheet', 'New Spreadsheet')}</span>
          <span class="docapp-card-desc">
            ${t('docapp.new_sheet_desc', 'Formula grid with SUM, AVG, MIN, MAX, COUNT, IF, arithmetic, and CSV export.')}
          </span>
        </button>
        <button type="button" class="docapp-card-btn" data-docapp-new="deck">
          <span class="docapp-card-kind">.kdeck.md</span>
          <span class="docapp-card-title">${t('docapp.new_deck', 'New Presentation')}</span>
          <span class="docapp-card-desc">
            ${t('docapp.new_deck_desc', 'Markdown slide decks with thumbnail strip, 16:9 canvas preview, and Presenter View.')}
          </span>
        </button>
      </div>

      ${renderCreatePanel()}
      ${renderFilesPicker()}

      <section aria-label="${t('docapp.recent_heading', 'Recent files')}">
        <div class="docapp-section-head">
          <h3 class="docapp-section-title">${t('docapp.recent_heading', 'Recent files')}</h3>
          <button type="button" class="docapp-btn" data-docapp-act="open-picker">
            ${t('docapp.open_from_files', 'Open from Files')}
          </button>
        </div>
        <div class="docapp-list">
          ${
            _loading
              ? html`<div class="docapp-empty">${t('docapp.loading', 'Loading...')}</div>`
              : !_recent.length
                ? html`<div class="docapp-empty">
                  ${t('docapp.recent_empty', 'No recent documents yet. Create a new file above or open one from Files.')}
                </div>`
                : _recent.map(
                    (item) => html`
                    <button type="button" class="docapp-recent-row" data-docapp-open="${item.path}">
                      <span class="docapp-badge">${kindLabel(item.kind)}</span>
                      <span class="docapp-recent-main">
                        <span class="docapp-recent-name">${item.name}</span>
                        <span class="docapp-recent-path">${item.path}</span>
                      </span>
                      <span class="docapp-recent-meta">${formatBytes(item.size || 0)}</span>
                      <span class="docapp-recent-meta">
                        ${item.updated_at ? formatDate(item.updated_at * 1000) : ''}
                      </span>
                    </button>
                  `
                  )
          }
        </div>
      </section>
    </div>
  `;
}

function renderVersionsDrawer() {
  if (!_versionsOpen || !_doc) return raw('');
  return html`
    <div class="docapp-versions-drawer" role="region" aria-label="${t('docapp.versions_title', 'Earlier versions')}">
      <div class="docapp-panel-head">
        <strong>${t('docapp.versions_title', 'Earlier versions')}</strong>
        <button type="button" class="docapp-btn docapp-btn-ghost" data-docapp-act="toggle-versions">
          ${t('docapp.close', 'Close')}
        </button>
      </div>
      ${
        _versionsLoading
          ? html`<div class="docapp-empty">${t('docapp.loading', 'Loading...')}</div>`
          : !_versions.length
            ? html`<div class="docapp-empty">
              ${t('docapp.versions_empty', 'No earlier snapshot versions found for this document.')}
            </div>`
            : _versions.map((v) => {
                const label = v.label || formatDateTime((v.created || v.mtime || 0) * 1000);
                const dlUrl = signedUrl(
                  `/api/fs/versions/download?path=${encodeURIComponent(_doc.path)}&version=${encodeURIComponent(v.id)}`,
                  SHORT_URL_SECS
                );
                return html`
                <div class="docapp-version-row">
                  <span>${label} · ${formatBytes(v.size || 0)}</span>
                  <a class="docapp-btn" href="${dlUrl}" target="_blank" rel="noopener noreferrer">
                    ${t('docapp.download_version', 'Download copy')}
                  </a>
                </div>
              `;
              })
      }
    </div>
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
    <div class="docapp-toolbar" role="toolbar" aria-label="${t('docapp.doc_toolbar', 'Document formatting')}">
      ${fmtBtns.map(
        ([code, label]) => html`
          <button
            type="button"
            class="docapp-btn docapp-btn-ghost"
            data-docapp-fmt="${code}"
            title="${ro ? t('docapp.read_only', 'Read-only') : label}"
            ${ro ? raw('disabled') : raw('')}
          >
            ${label}
          </button>
        `
      )}
      <span class="docapp-sep" aria-hidden="true"></span>
      <button
        type="button"
        class="docapp-btn docapp-btn-ghost"
        data-docapp-docmode="edit"
        aria-pressed="${_docMode === 'edit' ? 'true' : 'false'}"
      >
        ${t('docapp.mode_edit', 'Edit')}
      </button>
      <button
        type="button"
        class="docapp-btn docapp-btn-ghost"
        data-docapp-docmode="split"
        aria-pressed="${_docMode === 'split' ? 'true' : 'false'}"
      >
        ${t('docapp.mode_split', 'Split')}
      </button>
      <button
        type="button"
        class="docapp-btn docapp-btn-ghost"
        data-docapp-docmode="preview"
        aria-pressed="${_docMode === 'preview' ? 'true' : 'false'}"
      >
        ${t('docapp.mode_preview', 'Preview')}
      </button>
      <span class="docapp-spacer"></span>
      <button type="button" class="docapp-btn" data-docapp-act="export-html">
        ${t('docapp.export_html', 'Export HTML')}
      </button>
    </div>
    <div class="docapp-doc-body ${_docMode === 'split' ? 'is-split' : ''}">
      ${
        _docMode !== 'preview'
          ? html`
            <div class="docapp-editor-pane">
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
            <div class="docapp-preview-pane docapp-prose" aria-label="${t('docapp.doc_preview_label', 'Document preview')}">
              ${raw(renderDocMarkdown(_doc.content))}
            </div>
          `
          : raw('')
      }
    </div>
    <div class="docapp-statusbar">
      <span id="docapp-doc-counts">${t('docapp.word_count', '{n, plural, one {# word} other {# words}}', { n: words })} · ${t('docapp.char_count', '{n, plural, one {# character} other {# characters}}', { n: chars })}</span>
      <span>${_doc.path}</span>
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
    <div class="docapp-toolbar" role="toolbar" aria-label="${t('docapp.sheet_toolbar', 'Spreadsheet tools')}">
      <button
        type="button"
        class="docapp-btn docapp-btn-ghost"
        data-docapp-sheet="add-row"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.add_row', 'Add row')}"
        ${ro ? raw('disabled') : raw('')}
      >
        ${t('docapp.add_row', '+ Row')}
      </button>
      <button
        type="button"
        class="docapp-btn docapp-btn-ghost"
        data-docapp-sheet="del-row"
        title="${ro || rows.length <= 1 ? t('docapp.cannot_remove_last', 'Cannot remove the last row') : t('docapp.del_row', 'Delete row')}"
        ${ro || rows.length <= 1 ? raw('disabled') : raw('')}
      >
        ${t('docapp.del_row', '- Row')}
      </button>
      <button
        type="button"
        class="docapp-btn docapp-btn-ghost"
        data-docapp-sheet="add-col"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.add_col', 'Add column')}"
        ${ro ? raw('disabled') : raw('')}
      >
        ${t('docapp.add_col', '+ Column')}
      </button>
      <button
        type="button"
        class="docapp-btn docapp-btn-ghost"
        data-docapp-sheet="del-col"
        title="${ro || colCount <= 1 ? t('docapp.cannot_remove_last_col', 'Cannot remove the last column') : t('docapp.del_col', 'Delete column')}"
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

    <div class="docapp-sheet-wrap" id="docapp-sheet-wrap">
      <table class="docapp-sheet-table" aria-label="${t('docapp.sheet_grid_label', 'Spreadsheet grid')}">
        <thead>
          <tr>
            <th scope="col" class="docapp-corner"><span class="docapp-sr-only">${t('docapp.row_header_col', 'Row')}</span></th>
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
                  const rawVal = row[c] ?? '';
                  if (isSel && _editingCell && !ro) {
                    return html`
                      <td>
                        <input
                          id="docapp-active-cell"
                          class="docapp-cell-input"
                          type="text"
                          value="${rawVal}"
                          aria-label="${t('docapp.cell_edit_label', 'Edit cell {cell}', { cell: `${colIndexToLetter(c)}${r + 1}` })}"
                          data-cell-r="${r}"
                          data-cell-c="${c}"
                        />
                      </td>
                    `;
                  }
                  const cls = [
                    'docapp-cell-btn',
                    isSel ? 'is-selected' : '',
                    ev.isFormula ? 'is-formula' : '',
                    ev.error ? 'is-err' : '',
                  ]
                    .filter(Boolean)
                    .join(' ');
                  return html`
                    <td>
                      <button
                        type="button"
                        class="${cls}"
                        data-docapp-cell="${r}:${c}"
                        aria-label="${`${colIndexToLetter(c)}${r + 1}: ${ev.display || t('docapp.empty_cell', 'empty')}`}"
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
    <div class="docapp-statusbar">
      <span>${t('docapp.sheet_dims', '{rows, plural, one {# row} other {# rows}} × {cols, plural, one {# column} other {# columns}}', { rows: rows.length, cols: colCount })}</span>
      <span>${_doc.path}</span>
    </div>
  `;
}

function renderDeckWorkspace() {
  if (!_doc) return raw('');
  const ro = !_doc.writable;
  const total = _slides.length;
  const curSlide = _slides[_slideIdx] ?? '';
  return html`
    <div class="docapp-toolbar" role="toolbar" aria-label="${t('docapp.deck_toolbar', 'Presentation controls')}">
      <button
        type="button"
        class="docapp-btn docapp-btn-ghost"
        data-docapp-deck="add"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.add_slide', 'Add slide')}"
        ${ro ? raw('disabled') : raw('')}
      >
        ${t('docapp.add_slide', '+ Slide')}
      </button>
      <button
        type="button"
        class="docapp-btn docapp-btn-ghost"
        data-docapp-deck="duplicate"
        title="${ro ? t('docapp.read_only', 'Read-only') : t('docapp.duplicate_slide', 'Duplicate slide')}"
        ${ro ? raw('disabled') : raw('')}
      >
        ${t('docapp.duplicate_slide', 'Duplicate')}
      </button>
      <button
        type="button"
        class="docapp-btn docapp-btn-ghost"
        data-docapp-deck="up"
        title="${ro || _slideIdx <= 0 ? t('docapp.already_first', 'Already first slide') : t('docapp.move_up', 'Move earlier')}"
        ${ro || _slideIdx <= 0 ? raw('disabled') : raw('')}
      >
        ${t('docapp.move_up', 'Move Up')}
      </button>
      <button
        type="button"
        class="docapp-btn docapp-btn-ghost"
        data-docapp-deck="down"
        title="${ro || _slideIdx >= total - 1 ? t('docapp.already_last', 'Already last slide') : t('docapp.move_down', 'Move later')}"
        ${ro || _slideIdx >= total - 1 ? raw('disabled') : raw('')}
      >
        ${t('docapp.move_down', 'Move Down')}
      </button>
      <button
        type="button"
        class="docapp-btn docapp-btn-ghost docapp-btn-danger"
        data-docapp-deck="delete"
        title="${ro || total <= 1 ? t('docapp.cannot_delete_last_slide', 'Cannot delete the only slide') : t('docapp.delete_slide', 'Delete slide')}"
        ${ro || total <= 1 ? raw('disabled') : raw('')}
      >
        ${t('docapp.delete_slide', 'Delete')}
      </button>
      <span class="docapp-spacer"></span>
      <button type="button" class="docapp-btn docapp-btn-primary" data-docapp-deck="present">
        ${t('docapp.present_btn', 'Present')}
      </button>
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
      <div class="docapp-editor-pane">
        <textarea
          id="docapp-slide-textarea"
          class="docapp-textarea"
          aria-label="${t('docapp.slide_editor_label', 'Slide Markdown editor')}"
          ${ro ? raw('readonly') : raw('')}
        >${curSlide}</textarea>
      </div>
      <div class="docapp-slide-stage-wrap">
        <div class="docapp-slide-canvas docapp-prose" aria-label="${t('docapp.slide_preview_label', 'Slide preview')}">
          ${raw(renderDocMarkdown(curSlide))}
        </div>
      </div>
    </div>

    <div class="docapp-statusbar">
      <span>${t('docapp.slide_counter', 'Slide {cur} of {total}', { cur: formatNumber(_slideIdx + 1), total: formatNumber(total) })}</span>
      <span>${_doc.path}</span>
    </div>
  `;
}

function renderPresenterOverlay() {
  if (!_presenting || !_doc || _doc.kind !== 'deck') return raw('');
  const total = _slides.length;
  const curSlide = _slides[_slideIdx] ?? '';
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
        <div class="docapp-presenter-slide docapp-prose">${raw(renderDocMarkdown(curSlide))}</div>
      </div>
      <div class="docapp-presenter-bar">
        <button
          type="button"
          class="docapp-btn"
          data-docapp-pres="prev"
          title="${_slideIdx <= 0 ? t('docapp.already_first', 'Already first slide') : t('docapp.prev_slide', 'Previous slide')}"
          ${_slideIdx <= 0 ? raw('disabled') : raw('')}
        >
          ${t('docapp.prev_slide', 'Previous')}
        </button>
        <span id="docapp-pres-counter">
          ${t('docapp.slide_counter', 'Slide {cur} of {total}', { cur: formatNumber(_slideIdx + 1), total: formatNumber(total) })}
        </span>
        <div>
          <button
            type="button"
            class="docapp-btn"
            data-docapp-pres="next"
            title="${_slideIdx >= total - 1 ? t('docapp.already_last', 'Already last slide') : t('docapp.next_slide', 'Next slide')}"
            ${_slideIdx >= total - 1 ? raw('disabled') : raw('')}
          >
            ${t('docapp.next_slide', 'Next')}
          </button>
          <button type="button" class="docapp-btn docapp-btn-primary" data-docapp-pres="exit">
            ${t('docapp.exit_present', 'Exit')}
          </button>
        </div>
      </div>
    </div>
  `;
}

function renderEditorTopbar() {
  if (!_doc) return raw('');
  const ro = !_doc.writable;
  const saveDisabled = _saving || ro || !_dirty;
  const saveTitle = ro
    ? t('docapp.read_only', 'Read-only')
    : !_dirty
      ? t('docapp.no_changes', 'No unsaved changes')
      : t('docapp.save_shortcut', 'Save (Ctrl+S)');
  return html`
    <div class="docapp-topbar">
      <button type="button" class="docapp-btn docapp-btn-ghost" data-docapp-act="home">
        ${t('docapp.back_home', 'Home')}
      </button>
      <div class="docapp-topbar-title">
        <span class="docapp-badge">${kindLabel(_doc.kind)}</span>
        <span class="docapp-filename" title="${_doc.path}">${_doc.name}</span>
        <span id="docapp-unsaved-badge" class="docapp-badge docapp-badge-dirty" ${_dirty ? raw('') : raw('hidden')}>${t('docapp.unsaved_badge', 'Unsaved')}</span>
        ${ro ? html`<span class="docapp-badge docapp-badge-ro">${t('docapp.read_only', 'Read-only')}</span>` : raw('')}
      </div>
      <span class="docapp-spacer"></span>
      <button
        type="button"
        class="docapp-btn"
        data-docapp-act="toggle-versions"
        aria-pressed="${_versionsOpen ? 'true' : 'false'}"
      >
        ${t('docapp.versions_btn', 'Earlier versions')}
      </button>
      <button
        type="button"
        class="docapp-btn docapp-btn-primary"
        data-docapp-act="save"
        title="${saveTitle}"
        ${saveDisabled ? raw('disabled') : raw('')}
      >
        ${_saving ? t('docapp.saving', 'Saving...') : t('docapp.save', 'Save')}
      </button>
    </div>
  `;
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
            <span>${t('docapp.conflict_msg', 'This file changed on disk since you opened it.')}</span>
            <button type="button" class="docapp-btn" data-docapp-act="reload">${t('docapp.reload', 'Reload')}</button>
            <button type="button" class="docapp-btn docapp-btn-danger" data-docapp-act="force-save">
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
            <button type="button" class="docapp-btn docapp-btn-ghost" data-docapp-act="dismiss-error">
              ${t('docapp.dismiss', 'Dismiss')}
            </button>
          </div>
        `
        : raw('')
    }
  `;

  if (_view === 'home' || !_doc) {
    shell.innerHTML = html`${banners}${renderHome()}`;
    return;
  }

  const workspace =
    _doc.kind === 'sheet'
      ? renderSheetWorkspace()
      : _doc.kind === 'deck'
        ? renderDeckWorkspace()
        : renderDocWorkspace();

  shell.innerHTML = html`
    ${renderEditorTopbar()}
    ${banners}
    ${renderVersionsDrawer()}
    ${workspace}
    ${renderPresenterOverlay()}
  `;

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
  const badge = document.getElementById('docapp-unsaved-badge');
  if (badge) badge.hidden = !_dirty;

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

function bindEvents(win) {
  win.addEventListener('click', async (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (!target) return;

    const winBtn = target.closest('[data-docapp-win]');
    if (winBtn) {
      const wAct = winBtn.getAttribute('data-docapp-win');
      if (wAct === 'min') hideWindow(win, 'min');
      else if (wAct === 'max') {
        if (win.dataset.snapped === 'maximize') restoreWindowSnap(win, DOCK_ID);
        else applyWindowSnap(win, 'maximize', DOCK_ID);
      } else if (wAct === 'close') closeDocsApp();
      return;
    }

    const newBtn = target.closest('[data-docapp-new]');
    if (newBtn) {
      const kind = /** @type {'doc' | 'sheet' | 'deck'} */ (newBtn.getAttribute('data-docapp-new') || 'doc');
      _createForm = {
        kind,
        folder: _pickerPath || _pickerRoots[0]?.path || '',
        name: '',
        formatHint: kind === 'sheet' ? 'ksheet' : kind === 'deck' ? 'kdeck' : 'kdoc',
        blank: false,
      };
      _errorMsg = '';
      renderAll();
      document.getElementById('docapp-new-name')?.focus();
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
      if (p) await browsePickerPath(p);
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
    else if (act === 'open-picker') await openFilesPicker('open');
    else if (act === 'pick-folder') await openFilesPicker('folder');
    else if (act === 'close-picker') {
      _pickerOpen = false;
      renderAll();
    } else if (act === 'cancel-create') {
      _createForm = null;
      renderAll();
    } else if (act === 'toggle-versions') await toggleVersionsDrawer();
    else if (act === 'export-csv') await exportActiveSheetCsv();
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
    if (el.id === 'docapp-new-name' && _createForm) {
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
      const canvas = win.querySelector('.docapp-slide-canvas');
      if (canvas) canvas.innerHTML = renderDocMarkdown(el.value);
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
      if (e.key === 'ArrowRight' || e.key === 'PageDown' || e.key === ' ') {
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
  } else {
    _view = 'home';
    await fetchHomeData();
  }
}

export function _resetDocsForTesting() {
  resetState();
  document.getElementById(WIN_ID)?.remove();
}

export default { openDocsApp, closeDocsApp };
