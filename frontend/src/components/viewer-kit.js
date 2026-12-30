/**
 * Helpers for the photo, video and document viewer (file-preview-modal.js).
 *
 * Icons are inline SVG, so they render the same everywhere (the old Unicode symbols
 * showed as empty boxes on systems without those glyphs).
 */

import { PHOTO_CONVERT, PHOTO_IMAGE, PHOTO_RAW } from '../photo-formats.generated.js';
import { signedUrl } from '../signed-url.js';

const svg = (body, size = 16) =>
  `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${body}</svg>`;

export const ICONS = {
  zoomOut: svg('<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3M8 11h6"/>'),
  zoomIn: svg('<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3M8 11h6M11 8v6"/>'),
  rotateLeft: svg('<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>'),
  rotateRight: svg('<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>'),
  flip: svg('<path d="M12 3v18"/><path d="M8 7L3 12l5 5V7zM16 7l5 5-5 5V7z"/>'),
  info: svg('<circle cx="12" cy="12" r="9"/><path d="M12 16v-4M12 8h.01"/>'),
  filmstrip: svg(
    '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 5v14M17 5v14M3 9h4M3 15h4M17 9h4M17 15h4"/>'
  ),
  copy: svg(
    '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"/>'
  ),
  download: svg('<path d="M12 3v12M7 10l5 5 5-5"/><path d="M4 21h16"/>'),
  maximize: svg(
    '<path d="M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M16 21h3a2 2 0 0 0 2-2v-3M3 16v3a2 2 0 0 0 2 2h3"/>'
  ),
  restore: svg(
    '<path d="M8 3v3a2 2 0 0 1-2 2H3M21 8h-3a2 2 0 0 1-2-2V3M3 16h3a2 2 0 0 1 2 2v3M16 21v-3a2 2 0 0 1 2-2h3"/>'
  ),
  close: svg('<path d="M18 6L6 18M6 6l12 12"/>', 18),
  prev: svg('<path d="M15 18l-6-6 6-6"/>', 28),
  next: svg('<path d="M9 18l6-6-6-6"/>', 28),
  eye: svg('<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>'),
  edit: svg('<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>'),
};

// the server's one list of picture formats (scripts/photo_formats.py), RAW files included, so
// next/previous and the explorer's thumbnails find every photo of a folder
const extsRe = (list) => new RegExp(`\\.(${list.join('|')})$`, 'i');
const IMAGE_RE = extsRe(PHOTO_IMAGE);
// files the server decodes for a thumbnail (GIF, SVG and ICO are shown as they are; JPEG XL where the
// server has libjxl, else its thumbnail is refused and the file keeps its icon)
const THUMB_IMAGE_RE = extsRe(PHOTO_IMAGE.filter((e) => !['gif', 'svg', 'ico'].includes(e)));
// files a browser can't show as they are: the server's picture of them instead
const COPY_RE = extsRe([...PHOTO_CONVERT, ...PHOTO_RAW]);
const MEDIA_RE = /\.(mp4|mkv|webm|mov|avi|m4v|m2ts|mts|wmv|mpe?g|3gp|ogv|mp3|wav|ogg|oga|flac|aac|m4a|opus)$/i;
const DOC_TEXT_RE =
  /\.(pdf|txt|md|markdown|json|csv|tsv|js|mjs|cjs|ts|tsx|jsx|html|htm|css|py|sh|yaml|yml|ini|cfg|conf|xml|log|toml|sql|c|h|cpp|hpp|rs|go|java|rb|php|dockerfile|zip|tar|tgz|tar\.gz)$/i;
const LISTABLE_ARCHIVE_RE = /\.(zip|tar|tgz|tar\.gz)$/i;

export const isImageName = (n) => IMAGE_RE.test(n || '');
export const isListableArchiveName = (n) => LISTABLE_ARCHIVE_RE.test(n || '');
export const isPreviewableName = (n) => IMAGE_RE.test(n || '') || MEDIA_RE.test(n || '') || DOC_TEXT_RE.test(n || '');

// Every address below is for the browser to load by itself, so each is signed with the page key (ADR 0025).

/** URL used to show an image: a screen-sized WebP, except formats that must stay as they are. */
export function displayImageUrl(path, maxDim) {
  const enc = encodeURIComponent(path);
  if (/\.(gif|svg|ico)$/i.test(path)) return signedUrl(`/api/fs/download?path=${enc}`);
  return signedUrl(`/api/fs/preview/image?path=${enc}&max_dim=${Math.max(320, Math.min(4096, Math.round(maxDim)))}`);
}

export const originalImageUrl = (path) =>
  signedUrl(
    COPY_RE.test(path)
      ? `/api/fs/preview/image?path=${encodeURIComponent(path)}`
      : `/api/fs/download?path=${encodeURIComponent(path)}`
  );

/** Which files get a server thumbnail: 'image' (photos, HEIC, DNG), 'video' (a frame), 'vector' (shown as is), or null. */
export function thumbKind(name) {
  if (THUMB_IMAGE_RE.test(name || '')) return 'image';
  if (/\.(mp4|m4v|mov|mkv|webm|avi|3gp|mts|m2ts|wmv|mpe?g)$/i.test(name || '')) return 'video';
  if (/\.(gif|svg|ico)$/i.test(name || '')) return 'vector';
  return null;
}

/** Screen-sized preview (photo or video frame) for panels larger than a thumbnail. */
export const previewUrl = (path, maxDim = 480) =>
  signedUrl(`/api/fs/preview/image?path=${encodeURIComponent(path)}&max_dim=${maxDim}`);

/**
 * A thumbnail's address; with the file's version (its modification time) the browser keeps it for a
 * year (NPERF-8). `wake`: the person chose pictures "Always", so a sleeping drive may be woken for it.
 */
export const thumbUrl = (path, version = null, wake = false) =>
  signedUrl(
    /\.(gif|svg|ico)$/i.test(path)
      ? `/api/fs/download?path=${encodeURIComponent(path)}`
      : `/api/fs/preview/image?path=${encodeURIComponent(path)}&thumb=1${version ? `&v=${encodeURIComponent(version)}` : ''}${wake ? '&wake=1' : ''}`
  );

/** Longest side to request for the current screen (device pixels, capped). */
export function screenMaxDim(win = window) {
  const dpr = Math.min(2, win.devicePixelRatio || 1);
  return Math.min(3072, Math.max(win.innerWidth || 1280, win.innerHeight || 800) * dpr);
}

/** Previewable siblings of a file, from the folder listing, in name order (for next/previous). */
export async function loadFolderGallery(path, apiGet, { imagesOnly = false } = {}) {
  const dir = path.slice(0, path.lastIndexOf('/')) || '/';
  const res = await apiGet(`/api/browse?path=${encodeURIComponent(dir)}&dirs_only=0`);
  const entries = (res && (res.dirs || res.items)) || [];
  return entries
    .filter((f) => f && !f.is_dir && (imagesOnly ? isImageName(f.name) : isPreviewableName(f.name)))
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' }))
    .map((f) => ({ path: f.path, name: f.name }));
}

const esc = (s) =>
  String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

function inline(s) {
  let out = esc(s);
  out = out.replace(/`([^`]+)`/g, '<code>$1</code>');
  out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  out = out.replace(/(^|[^*])\*([^*\s][^*]*)\*/g, '$1<em>$2</em>');
  out = out.replace(
    /\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,
    '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>'
  );
  return out;
}

/** Small, safe Markdown renderer: everything is escaped first, only http(s) links. */
export function renderMarkdown(text) {
  const lines = String(text || '')
    .replace(/\r\n?/g, '\n')
    .split('\n');
  const html = [];
  let list = null;
  let para = [];
  let code = null;
  const flushPara = () => {
    if (para.length) html.push(`<p>${inline(para.join(' '))}</p>`);
    para = [];
  };
  const flushList = () => {
    if (list) html.push(`</${list}>`);
    list = null;
  };
  for (const line of lines) {
    if (code !== null) {
      if (/^```/.test(line)) {
        html.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`);
        code = null;
      } else code.push(line);
      continue;
    }
    if (/^```/.test(line)) {
      flushPara();
      flushList();
      code = [];
      continue;
    }
    const h = line.match(/^(#{1,6})\s+(.*)$/);
    const ul = line.match(/^\s*[-*+]\s+(.*)$/);
    const ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (h) {
      flushPara();
      flushList();
      html.push(`<h${h[1].length}>${inline(h[2])}</h${h[1].length}>`);
    } else if (ul || ol) {
      flushPara();
      const kind = ul ? 'ul' : 'ol';
      if (list !== kind) {
        flushList();
        html.push(`<${kind}>`);
        list = kind;
      }
      html.push(`<li>${inline((ul || ol)[1])}</li>`);
    } else if (/^\s*>\s?/.test(line)) {
      flushPara();
      flushList();
      html.push(`<blockquote>${inline(line.replace(/^\s*>\s?/, ''))}</blockquote>`);
    } else if (/^\s*(---|\*\*\*)\s*$/.test(line)) {
      flushPara();
      flushList();
      html.push('<hr>');
    } else if (!line.trim()) {
      flushPara();
      flushList();
    } else {
      flushList();
      para.push(line.trim());
    }
  }
  if (code !== null) html.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`);
  flushPara();
  flushList();
  return html.join('\n');
}

/** SubRip (.srt) to WebVTT, so the browser can show it as a subtitle track. */
export function srtToVtt(srt) {
  const body = String(srt || '')
    .replace(/\r\n?/g, '\n')
    .replace(/^\uFEFF/, '')
    .replace(/(\d{2}:\d{2}:\d{2}),(\d{3})/g, '$1.$2');
  return `WEBVTT\n\n${body.trim()}\n`;
}

const RESUME_KEY = 'kiboto_video_resume'; // gitleaks:allow (a storage key name)

/** Where to continue a video, or 0 (only between 15 s in and 15 s before the end). */
export function getResume(path, duration, storage = globalThis.localStorage) {
  try {
    const all = JSON.parse(storage.getItem(RESUME_KEY) || '{}');
    const at = Number(all[path] && all[path].t) || 0;
    return at > 15 && (!duration || at < duration - 15) ? at : 0;
  } catch (e) {
    return 0;
  }
}

export function setResume(path, t, duration, storage = globalThis.localStorage) {
  try {
    const all = JSON.parse(storage.getItem(RESUME_KEY) || '{}');
    if (!t || (duration && t > duration - 15)) delete all[path];
    else all[path] = { t: Math.round(t), at: Date.now() };
    const keys = Object.keys(all);
    if (keys.length > 200) {
      keys
        .sort((a, b) => all[a].at - all[b].at)
        .slice(0, keys.length - 200)
        .forEach((k) => delete all[k]);
    }
    storage.setItem(RESUME_KEY, JSON.stringify(all));
  } catch (e) {
    // private mode or storage full: resume is a convenience
  }
}

/**
 * Touch gestures on the image viewport: swipe left/right (when not zoomed), pinch to
 * zoom. Returns a cleanup function. `get()` gives {zoom}; `onPinch(scale, cx, cy)`,
 * `onSwipe(dir)`.
 */
export function attachGestures(el, { get, onSwipe, onPinch }) {
  const pts = new Map();
  let start = null;
  let pinchStart = null;
  let pinchRaf = 0;
  let pinchDirty = false;
  const cancelPinchRaf = () => {
    if (pinchRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(pinchRaf);
    pinchRaf = 0;
  };
  const applyPinch = () => {
    pinchRaf = 0;
    if (!pinchDirty || pts.size !== 2 || !pinchStart || pinchStart.d <= 0) {
      pinchDirty = false;
      return;
    }
    pinchDirty = false;
    const [a, b] = [...pts.values()];
    const d = Math.hypot(a.x - b.x, a.y - b.y);
    onPinch(Math.max(0.5, Math.min(10, (pinchStart.zoom * d) / pinchStart.d)), (a.x + b.x) / 2, (a.y + b.y) / 2);
  };
  const down = (e) => {
    if (e.pointerType === 'mouse') return;
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pts.size === 1) start = { x: e.clientX, y: e.clientY, t: Date.now() };
    if (pts.size === 2) {
      const [a, b] = [...pts.values()];
      pinchStart = { d: Math.hypot(a.x - b.x, a.y - b.y), zoom: get().zoom };
      start = null;
    }
  };
  const move = (e) => {
    if (!pts.has(e.pointerId)) return;
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pts.size === 2 && pinchStart && pinchStart.d > 0) {
      pinchDirty = true;
      if (pinchRaf) return;
      if (typeof requestAnimationFrame === 'function') pinchRaf = requestAnimationFrame(applyPinch);
      else applyPinch();
    }
  };
  const up = (e) => {
    if (!pts.has(e.pointerId)) return;
    if (pinchDirty) {
      cancelPinchRaf();
      if (e.type !== 'pointercancel') applyPinch();
      else pinchDirty = false;
    } else {
      cancelPinchRaf();
    }
    pts.delete(e.pointerId);
    if (pts.size < 2) pinchStart = null;
    if (start && pts.size === 0) {
      const dx = e.clientX - start.x;
      const dy = e.clientY - start.y;
      if (get().zoom <= 1.05 && Math.abs(dx) > 60 && Math.abs(dy) < 50 && Date.now() - start.t < 600) {
        onSwipe(dx < 0 ? 1 : -1);
      }
      start = null;
    }
  };
  el.addEventListener('pointerdown', down);
  el.addEventListener('pointermove', move);
  el.addEventListener('pointerup', up);
  el.addEventListener('pointercancel', up);
  return () => {
    cancelPinchRaf();
    pinchDirty = false;
    pts.clear();
    start = null;
    pinchStart = null;
    el.removeEventListener('pointerdown', down);
    el.removeEventListener('pointermove', move);
    el.removeEventListener('pointerup', up);
    el.removeEventListener('pointercancel', up);
  };
}

/** RFC-4180 CSV/TSV parser supporting quoted fields, escaped quotes, and multiline values. */
export function parseDelimitedRows(text, delimiter = ',', maxRows = 201) {
  const input = String(text || '').replace(/\r\n?/g, '\n');
  /** @type {string[][]} */
  const rows = [];
  let row = [];
  let cell = '';
  let inQuotes = false;
  let totalRows = 0;
  const pushRow = () => {
    if (row.length === 1 && row[0] === '' && !inQuotes) {
      row = [];
      return;
    }
    totalRows += 1;
    if (rows.length < maxRows) rows.push(row);
    row = [];
  };
  for (let i = 0; i < input.length; i += 1) {
    const ch = input[i];
    if (inQuotes) {
      if (ch === '"') {
        if (input[i + 1] === '"') {
          cell += '"';
          i += 1;
        } else {
          inQuotes = false;
        }
      } else {
        cell += ch;
      }
      continue;
    }
    if (ch === '"' && cell === '') {
      inQuotes = true;
    } else if (ch === delimiter) {
      row.push(cell);
      cell = '';
    } else if (ch === '\n') {
      row.push(cell);
      cell = '';
      pushRow();
    } else {
      cell += ch;
    }
  }
  if (cell.length > 0 || row.length > 0) {
    row.push(cell);
    pushRow();
  }
  return { rows, totalRows };
}

/** Renders a CSV/TSV string as an escaped HTML table capped at maxRows data rows (default 200). */
export function renderCsvTable(text, { delimiter = ',', maxRows = 200, truncatedText = '' } = {}) {
  const { rows, totalRows } = parseDelimitedRows(text, delimiter, maxRows + 1);
  if (!rows.length) return '<div class="qlv-col-muted"></div>';
  const header = rows[0];
  const body = rows.slice(1, maxRows + 1);
  const colCount = Math.max(header.length, ...body.map((r) => r.length), 1);
  const pad = (r) => {
    const out = r.slice();
    while (out.length < colCount) out.push('');
    return out;
  };
  const headHtml = `<tr>${pad(header)
    .map((c) => `<th>${esc(c)}</th>`)
    .join('')}</tr>`;
  const bodyHtml = body
    .map(
      (r) =>
        `<tr>${pad(r)
          .map((c) => `<td>${esc(c)}</td>`)
          .join('')}</tr>`
    )
    .join('');
  const note = totalRows - 1 > maxRows && truncatedText ? `<p class="ql-table-note">${esc(truncatedText)}</p>` : '';
  return `<div class="ql-table-wrap"><table class="ql-data-table"><thead>${headHtml}</thead><tbody>${bodyHtml}</tbody></table>${note}</div>`;
}

/** Renders valid JSON text as a collapsible HTML tree, or returns null when JSON cannot be parsed. */
export function renderJsonTree(text, { itemsLabel = (n) => `${n} items`, keysLabel = (n) => `${n} keys` } = {}) {
  let parsed;
  try {
    parsed = JSON.parse(String(text || ''));
  } catch {
    return null;
  }
  const MAX_DEPTH = 48;
  const renderVal = (val, key, depth) => {
    const keyHtml =
      key !== null ? `<span class="ql-json-key">"${esc(key)}"</span><span class="ql-json-punct">: </span>` : '';
    if (depth > MAX_DEPTH) return `<div class="ql-json-leaf">${keyHtml}<span class="ql-json-meta">…</span></div>`;
    if (val === null) return `<div class="ql-json-leaf">${keyHtml}<span class="ql-json-null">null</span></div>`;
    const kind = typeof val;
    if (kind === 'string')
      return `<div class="ql-json-leaf">${keyHtml}<span class="ql-json-str">"${esc(val)}"</span></div>`;
    if (kind === 'number')
      return `<div class="ql-json-leaf">${keyHtml}<span class="ql-json-num">${esc(String(val))}</span></div>`;
    if (kind === 'boolean')
      return `<div class="ql-json-leaf">${keyHtml}<span class="ql-json-bool">${val ? 'true' : 'false'}</span></div>`;
    if (Array.isArray(val)) {
      const openAttr = depth < 2 ? ' open' : '';
      const children = val.map((item, idx) => renderVal(item, String(idx), depth + 1)).join('');
      return `<details class="ql-json-node"${openAttr}><summary>${keyHtml}<span class="ql-json-meta">[${esc(itemsLabel(val.length))}]</span></summary><div class="ql-json-children">${children}</div></details>`;
    }
    const entries = Object.entries(val);
    const openAttr = depth < 2 ? ' open' : '';
    const children = entries.map(([k, v]) => renderVal(v, k, depth + 1)).join('');
    return `<details class="ql-json-node"${openAttr}><summary>${keyHtml}<span class="ql-json-meta">{${esc(keysLabel(entries.length))}}</span></summary><div class="ql-json-children">${children}</div></details>`;
  };
  return `<div class="ql-json-tree">${renderVal(parsed, null, 0)}</div>`;
}

/** Renders a zero-extract archive listing table (escaped) or an empty-archive notice. */
export function renderArchiveTable(
  entries,
  { emptyText = '', nameHeader = 'Name', sizeHeader = 'Size', truncatedText = '', formatSize = (n) => `${n} B` } = {}
) {
  if (!Array.isArray(entries) || !entries.length) {
    return `<div class="qlv-col-muted"><div class="qlv-fs36">🗜️</div><span>${esc(emptyText)}</span></div>`;
  }
  const rowsHtml = entries
    .map((en) => {
      const icon = en.is_dir ? '📁' : '📄';
      const sizeCell = en.is_dir ? '—' : formatSize(Number(en.size || 0));
      return `<tr><td class="ql-arch-name">${icon} ${esc(en.name || '')}</td><td class="ql-arch-size">${esc(sizeCell)}</td></tr>`;
    })
    .join('');
  const note = truncatedText ? `<p class="ql-table-note">${esc(truncatedText)}</p>` : '';
  return `<div class="ql-table-wrap"><table class="ql-data-table"><thead><tr><th>${esc(nameHeader)}</th><th class="ql-arch-size">${esc(sizeHeader)}</th></tr></thead><tbody>${rowsHtml}</tbody></table>${note}</div>`;
}

/** Filters Quick Look command-palette actions by case-insensitive substring on label/keywords. */
export function filterQuickActions(actions, query = '') {
  const list = Array.isArray(actions) ? actions : [];
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return list;
  return list.filter((a) => {
    const label = String(a?.label || '').toLowerCase();
    const hint = String(a?.hint || '').toLowerCase();
    const kw = String(a?.keywords || '').toLowerCase();
    return label.includes(q) || hint.includes(q) || kw.includes(q);
  });
}

/** Renders the Raycast-style Cmd+K Quick Action menu markup (fully escaped, zero inline styles). */
export function renderQuickActionsHtml(
  actions,
  activeIndex = 0,
  query = '',
  { title = 'Quick actions', placeholder = 'Type an action…', emptyText = 'No matching actions.' } = {}
) {
  const filtered = filterQuickActions(actions, query);
  const clamped = filtered.length ? Math.max(0, Math.min(activeIndex, filtered.length - 1)) : 0;
  const rows = filtered.length
    ? filtered
        .map((a, idx) => {
          const active = idx === clamped;
          const cls = `ql-cmd-item${active ? ' is-active' : ''}${a.danger ? ' is-danger' : ''}`;
          const hint = a.hint ? `<span class="ql-cmd-hint">${esc(a.hint)}</span>` : '';
          return `<button type="button" role="option" aria-selected="${active ? 'true' : 'false'}" class="${cls}" data-ql-cmd-id="${esc(a.id)}"><span class="ql-cmd-label">${esc(a.label)}</span>${hint}</button>`;
        })
        .join('')
    : `<div class="ql-cmd-empty">${esc(emptyText)}</div>`;
  return `<div class="ql-cmd-backdrop" id="ql-cmd-backdrop" data-ql-cmd-close>
    <div class="ql-cmd-dialog" role="dialog" aria-label="${esc(title)}">
      <div class="ql-cmd-head">
        <input type="text" id="ql-cmd-input" class="ql-cmd-input" value="${esc(query)}" placeholder="${esc(placeholder)}" aria-label="${esc(title)}" autocomplete="off" />
      </div>
      <div class="ql-cmd-list" id="ql-cmd-list" role="listbox">${rows}</div>
    </div>
  </div>`;
}
