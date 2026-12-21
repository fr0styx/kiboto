/**
 * Column view of the File Explorer (ADR 0022, part 2), on desktops only: the folders on the way to
 * the current one side by side, the current folder, and a preview column for one selected file.
 * Up and Down move in the current column, Right opens the selected folder, Left goes back a
 * column. A window narrower than 600 px shows the list instead and comes back when widened.
 *
 * The folders on the way are ordinary listings asked for without waking a disk: a folder on a
 * sleeping disk shows "Asleep" with "Show anyway", which asks before waking it as opening a folder
 * does. Listings are kept for a short while and at most three are asked for at once.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { isCompact } from '../device.js';
import { formatDateTime } from '../format.js';
import { fileKind, shownFolderName } from './file-kind.js';
import { formatBytes } from './fm-helpers.js';
import { emptyWords } from './fm-states.js';
import { crumbName, imageListing, imageParent, isImagePath } from './fm-disc-image.js';
import '../styles/fm-extras-lazy.css';

export const MIN_WIDTH = 600;
export const ROW_HEIGHT = 28;
const MAX_AHEAD = 8; // folders on the way shown at most
const IN_FLIGHT = 3;
const KEEP_MS = 30_000;
const LIMIT = 500;

/** @typedef {{ name: string, path: string, is_dir: boolean, size?: number, mtime?: number }} Entry */
/** @typedef {{ state: 'ok' | 'asleep' | 'failed', rows: Entry[], at: number }} Listing */

/** @type {Map<string, Listing>} */
const kept = new Map();
/** @type {Map<string, Promise<Listing>>} */
const asking = new Map();
/** @type {Array<() => void>} */
const queue = [];
let running = 0;

/** For tests and a refresh: forget the kept listings. */
export function forgetColumns() {
  kept.clear();
}

/** Whether the window has room for columns. @param {any} fm */
export function columnsFit(fm) {
  if (isCompact()) return false;
  const w = fm?.windowEl?.clientWidth || fm?.viewport?.clientWidth || 0;
  return w === 0 || w >= MIN_WIDTH; // 0: not laid out yet (a test page): the view stays as chosen
}

/** The folder above `path`, or null at the top. @param {string} path */
export function parentOf(path) {
  const inImage = imageParent(path);
  if (inImage) return inImage;
  const s = String(path || '').replace(/\/+$/, '');
  if (!s || s === '/') return null;
  return s.slice(0, s.lastIndexOf('/')) || '/';
}

/** @param {string} path @param {any[]} roots */
function insideRoots(path, roots) {
  if (!Array.isArray(roots) || !roots.length) return path !== '/';
  return roots.some((r) => {
    const root = String(typeof r === 'string' ? r : r?.path || '').replace(/\/+$/, '');
    return root && (path === root || path.startsWith(`${root}/`) || path.startsWith(`${root}::`));
  });
}

/**
 * The folders on the way to `path`, the outermost first, within the server's places (above them
 * nothing can be listed) and at most `max` of them.
 * @param {string} path
 * @param {any[]} [roots]
 */
export function waysTo(path, roots = /** @type {any} */ (globalThis).window?._fmRoots, max = MAX_AHEAD) {
  const out = [];
  let p = parentOf(path);
  while (p && out.length < max && insideRoots(p, roots)) {
    out.unshift(p);
    p = parentOf(p);
  }
  return out;
}

/** @param {() => Promise<any>} job */
function limited(job) {
  return new Promise((resolve, reject) => {
    const go = () => {
      running += 1;
      job()
        .then(resolve, reject)
        .finally(() => {
          running -= 1;
          queue.shift()?.();
        });
    };
    if (running < IN_FLIGHT) go();
    else queue.push(go);
  });
}

/** @param {Entry[]} rows */
function sorted(rows) {
  return rows
    .filter((r) => r && r.name !== '..')
    .sort(
      (a, b) =>
        Number(b.is_dir) - Number(a.is_dir) ||
        a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' })
    );
}

/**
 * One folder's listing. `wake` is the person's "Show anyway": it may ask to wake the disk.
 * @param {string} path
 * @param {{ wake?: boolean }} [opts]
 * @returns {Promise<Listing>}
 */
export function listFolder(path, opts = {}) {
  const have = kept.get(path);
  if (have && have.state === 'ok' && Date.now() - have.at < KEEP_MS && !opts.wake) return Promise.resolve(have);
  const key = `${opts.wake ? 'w' : 'q'}:${path}`;
  const pending = asking.get(key);
  if (pending) return pending;
  const run = limited(async () => {
    try {
      const res = isImagePath(path)
        ? await imageListing(path, { background: !opts.wake })
        : await api.get(
            `/api/browse?path=${encodeURIComponent(path)}&dirs_only=0&limit=${LIMIT}&offset=0`,
            opts.wake ? {} : { _confirmRetry: true }
          );
      /** @type {Listing} */
      const done = { state: 'ok', rows: sorted(Array.isArray(res?.dirs) ? res.dirs : []), at: Date.now() };
      kept.set(path, done);
      return done;
    } catch (err) {
      const asleep = /** @type {any} */ (err)?.status === 428;
      return /** @type {Listing} */ ({ state: asleep ? 'asleep' : 'failed', rows: [], at: Date.now() });
    }
  }).finally(() => asking.delete(key));
  asking.set(key, run);
  return /** @type {Promise<Listing>} */ (run);
}

/** @param {string} path */
function nameOf(path) {
  const loc = String(path || '');
  if (loc === '/') return '/';
  return shownFolderName(crumbName(loc.replace(/\/+$/, '').split('/').pop() || loc));
}

/**
 * A column of rows drawn as they scroll into view, so a folder of thousands stays quick.
 * @param {HTMLElement} box
 * @param {Entry[]} rows
 * @param {(row: Entry, el: HTMLElement) => void} fill
 */
function virtualRows(box, rows, fill) {
  const inner = document.createElement('div');
  inner.className = 'fm-mcol-inner';
  inner.style.height = `${rows.length * ROW_HEIGHT}px`;
  box.replaceChildren(inner);
  const draw = () => {
    const h = box.clientHeight || 600;
    const first = Math.max(0, Math.floor(box.scrollTop / ROW_HEIGHT) - 10);
    const last = Math.min(rows.length, Math.ceil((box.scrollTop + h) / ROW_HEIGHT) + 10);
    const els = [];
    for (let i = first; i < last; i++) {
      const el = document.createElement('div');
      el.className = 'fm-mcol-row';
      el.style.top = `${i * ROW_HEIGHT}px`;
      el.setAttribute('role', 'option');
      el.setAttribute('aria-posinset', String(i + 1));
      el.setAttribute('aria-setsize', String(rows.length));
      el.dataset.path = rows[i].path;
      el.dataset.index = String(i);
      const icon = document.createElement('span');
      icon.className = 'fm-mcol-icon';
      icon.setAttribute('aria-hidden', 'true');
      icon.textContent = rows[i].is_dir ? '📁' : '📄';
      const name = document.createElement('span');
      name.className = 'fm-mcol-name';
      name.textContent = rows[i].name;
      el.append(icon, name);
      if (rows[i].is_dir) {
        const more = document.createElement('span');
        more.className = 'fm-mcol-more';
        more.setAttribute('aria-hidden', 'true');
        more.textContent = '›';
        el.append(more);
      }
      fill(rows[i], el);
      els.push(el);
    }
    inner.replaceChildren(...els);
  };
  /** @type {any} */ (box)._draw = draw;
  box.addEventListener('scroll', draw, { passive: true });
  draw();
}

/** Keeps row `i` of a column in view. @param {HTMLElement} box @param {number} i */
function keepInView(box, i) {
  if (i < 0) return;
  const top = i * ROW_HEIGHT;
  const h = box.clientHeight || 0;
  if (top < box.scrollTop) box.scrollTop = top;
  else if (h && top + ROW_HEIGHT > box.scrollTop + h) box.scrollTop = top + ROW_HEIGHT - h;
}

/** @param {string} label @param {number} level */
function columnBox(label, level) {
  const col = document.createElement('div');
  col.className = 'fm-mcol';
  col.setAttribute('role', 'listbox');
  col.setAttribute('aria-label', label);
  col.dataset.level = String(level); // listboxes take no aria-level: the label names the folder
  col.tabIndex = -1;
  return col;
}

/** @param {string} text @param {string} [cls] */
function note(text, cls = '') {
  const p = document.createElement('p');
  p.className = `fm-mcol-note ${cls}`.trim();
  p.textContent = text;
  return p;
}

/**
 * A column of a folder on the way: its rows, with the one leading on marked.
 * @param {any} fm
 * @param {string} path
 * @param {string} onPath the entry of this folder that leads to the current one
 * @param {number} level
 */
function wayColumn(fm, path, onPath, level) {
  const col = columnBox(nameOf(path), level);
  col.dataset.path = path;
  col.append(note(t('fmcol.loading', 'Loading…')));
  const show = (/** @type {Listing} */ got) => {
    if (got.state === 'asleep') {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn-pill-toggle is-small fm-mcol-wake';
      btn.textContent = t('fmcol.show_anyway', 'Show anyway');
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        col.replaceChildren(note(t('fmcol.loading', 'Loading…')));
        listFolder(path, { wake: true }).then(show);
      });
      col.replaceChildren(note(t('fmcol.asleep', 'Asleep.'), 'is-asleep'), btn);
      return;
    }
    if (got.state === 'failed') {
      col.replaceChildren(note(t('fmw.crumb_failed', "Couldn't read this folder")));
      return;
    }
    const rows = got.rows.filter((r) => fm.showHidden || !String(r.name).startsWith('.'));
    virtualRows(col, rows, (row, el) => {
      const on = row.path === onPath;
      el.classList.toggle('is-on-path', on);
      el.setAttribute('aria-selected', on ? 'true' : 'false');
      el.tabIndex = -1;
      el.addEventListener('click', (e) => {
        e.stopPropagation();
        if (row.is_dir) fm.loadPath(row.path);
        else openAndSelect(fm, path, row.path);
      });
    });
    keepInView(
      col,
      rows.findIndex((r) => r.path === onPath)
    );
  };
  listFolder(path).then(show);
  return col;
}

/** Opens `folder` and selects `path` in it. @param {any} fm @param {string} folder @param {string} path */
export async function openAndSelect(fm, folder, path) {
  await fm.loadPath(folder);
  if (!fm.fileList?.some((/** @type {Entry} */ f) => f.path === path)) return;
  selectOnly(fm, path);
}

/** @param {any} fm @param {string} path */
function selectOnly(fm, path) {
  fm.pane?.resetSelection?.();
  fm.selectedPaths.clear();
  fm.selectedPaths.add(path);
  const i = fm.fileList.findIndex((/** @type {Entry} */ f) => f.path === path);
  fm.lastSelectedIndex = i;
  fm.selectionAnchorIndex = i;
  fm.updateRowSelectionUI();
  fm.updateSelectionToolbar?.();
}

/** The rows of the current column: the folder's own listing, without "..". @param {any} fm */
function currentRows(fm) {
  return (fm.fileList || []).filter((/** @type {Entry} */ f) => f && f.name !== '..');
}

/** @param {any} fm @param {Entry} row @param {MouseEvent} e */
function clickRow(fm, row, e) {
  e.stopPropagation();
  if (e.ctrlKey || e.metaKey) {
    if (fm.selectedPaths.has(row.path)) fm.selectedPaths.delete(row.path);
    else fm.selectedPaths.add(row.path);
    fm.lastSelectedIndex = fm.fileList.indexOf(row);
    fm.updateRowSelectionUI();
    fm.updateSelectionToolbar?.();
    return;
  }
  selectOnly(fm, row.path);
}

/** @param {any} fm */
function currentColumn(fm, level) {
  const col = columnBox(nameOf(fm.currentPath), level);
  col.classList.add('fm-mcol-current');
  col.dataset.path = fm.currentPath;
  col.setAttribute('aria-multiselectable', 'true');
  const rows = currentRows(fm);
  if (!rows.length) {
    col.append(note(emptyWords(fm)));
    return col;
  }
  virtualRows(col, rows, (row, el) => {
    const on = fm.selectedPaths.has(row.path);
    el.classList.toggle('selected', on);
    el.setAttribute('aria-selected', on ? 'true' : 'false');
    el.tabIndex = on ? 0 : -1;
    el.addEventListener('click', (e) => clickRow(fm, row, e));
    el.addEventListener('dblclick', (e) => {
      e.stopPropagation();
      fm.openListItem(row);
    });
    el.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (!fm.selectedPaths.has(row.path)) selectOnly(fm, row.path);
      fm.contextMenu?.show(e, row);
    });
  });
  return col;
}

/** The preview column for one selected file. @param {any} fm */
function previewColumn(fm) {
  const col = document.createElement('div');
  col.className = 'fm-mcol fm-mcol-preview';
  col.setAttribute('role', 'region');
  col.setAttribute('aria-label', t('fmcol.preview', 'Preview'));
  const paths = [...fm.selectedPaths];
  const file = paths.length === 1 ? fm.fileList.find((/** @type {Entry} */ f) => f.path === paths[0]) : null;
  if (!file || file.name === '..') {
    col.hidden = true;
    return col;
  }
  const icon = document.createElement('div');
  icon.className = 'fm-mcol-big';
  icon.setAttribute('aria-hidden', 'true');
  icon.textContent = file.is_dir ? '📁' : '📄';
  const name = document.createElement('p');
  name.className = 'fm-mcol-title';
  name.textContent = file.name;
  const facts = document.createElement('dl');
  facts.className = 'fm-mcol-facts';
  const fact = (/** @type {string} */ k, /** @type {string} */ v) => {
    if (!v) return;
    const dt = document.createElement('dt');
    dt.textContent = k;
    const dd = document.createElement('dd');
    dd.textContent = v;
    facts.append(dt, dd);
  };
  fact(t('fmcol.kind', 'Type'), fileKind(file));
  if (!file.is_dir) fact(t('fmcol.size', 'Size'), formatBytes(file.size || 0));
  if (file.mtime) fact(t('fmcol.modified', 'Modified'), formatDateTime(file.mtime));
  const open = document.createElement('button');
  open.type = 'button';
  open.className = 'btn-pill-toggle is-small fm-mcol-open';
  open.textContent = t('fm.ctx_open', 'Open');
  open.addEventListener('click', (e) => {
    e.stopPropagation();
    fm.openListItem(file);
  });
  col.append(icon, name, facts, open);
  return col;
}

/**
 * A short signature of the listed items (path, size and change time), so a refresh that keeps the
 * count but renames or changes an item draws the column again: it kept the old rows, and a click
 * acted on a path that was gone.
 * @param {any[] | undefined} list
 */
export function listSignature(list) {
  let h = 0;
  for (const f of list || []) {
    const s = `${f?.path || ''}\u0000${f?.size ?? ''}\u0000${f?.mtime ?? ''}\u0001`;
    for (let i = 0; i < s.length; i++) h = (Math.imul(h, 31) + s.charCodeAt(i)) | 0;
  }
  return (h >>> 0).toString(36);
}

/**
 * Draws the columns into the window's list. The columns of the folders on the way are kept while
 * the folder stays the same; a change of selection only redraws the current column's rows and
 * the preview.
 * @param {any} fm
 */
export function renderColumns(fm) {
  const list = /** @type {HTMLElement} */ (fm.list);
  if (fm.spacer) fm.spacer.style.height = '0px';
  list.style.transform = 'none';
  for (const a of ['role', 'aria-multiselectable', 'aria-rowcount']) list.removeAttribute(a); // the grid's, until rows return
  list.dataset.mode = 'columns';
  const key = `${fm.currentPath}|${fm.fileList?.length || 0}|${listSignature(fm.fileList)}|${fm.showHidden ? 1 : 0}|${fm.currentSortBy}|${fm.currentSortDir}`;
  const box = /** @type {any} */ (list.querySelector(':scope > .fm-mcols'));
  if (box && box.dataset.key === key) {
    columnsSelectionChanged(fm);
    return box;
  }
  const wrap = document.createElement('div');
  wrap.className = 'fm-mcols';
  wrap.setAttribute('role', 'group');
  wrap.setAttribute('aria-label', t('fmcol.label', 'Columns'));
  wrap.dataset.key = key;
  const ways = waysTo(fm.currentPath);
  ways.forEach((p, i) => wrap.append(wayColumn(fm, p, ways[i + 1] || fm.currentPath, i + 1)));
  wrap.append(currentColumn(fm, ways.length + 1), previewColumn(fm));
  wrap.addEventListener('click', (e) => e.stopPropagation());
  list.replaceChildren(wrap);
  wrap.scrollLeft = wrap.scrollWidth; // the current folder in view
  return wrap;
}

/** After the selection changed: the current column's rows and the preview follow. @param {any} fm */
export function columnsSelectionChanged(fm) {
  const wrap = fm.list?.querySelector(':scope > .fm-mcols');
  if (!wrap) return;
  const col = /** @type {any} */ (wrap.querySelector('.fm-mcol-current'));
  if (col) {
    const at = currentRows(fm).findIndex((f) => f.path === fm.fileList[fm.lastSelectedIndex]?.path);
    keepInView(col, at);
    col._draw?.();
    const sel = /** @type {HTMLElement | null} */ (col.querySelector('.fm-mcol-row.selected'));
    if (sel && wrap.contains(document.activeElement)) sel.focus({ preventScroll: true });
  }
  wrap.querySelector('.fm-mcol-preview')?.replaceWith(previewColumn(fm));
}

/**
 * Left and Right in column view: back a column (the folder left stays selected), into the
 * selected folder. Returns true when the key was used.
 * @param {any} fm
 * @param {KeyboardEvent} e
 */
export function columnKey(fm, e) {
  if (e.altKey || e.metaKey || e.ctrlKey || e.shiftKey) return false;
  if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return false;
  if (!fm.list?.querySelector(':scope > .fm-mcols')) return false;
  e.preventDefault();
  e.stopPropagation();
  if (e.key === 'ArrowLeft') {
    const up = parentOf(fm.currentPath);
    if (up && waysTo(fm.currentPath).includes(up)) openAndSelect(fm, up, fm.currentPath);
    return true;
  }
  const paths = [...fm.selectedPaths];
  const file = paths.length === 1 ? fm.fileList.find((/** @type {Entry} */ f) => f.path === paths[0]) : null;
  if (file && file.is_dir && file.name !== '..') fm.loadPath(file.path);
  return true;
}
