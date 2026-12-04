/**
 * "Continue watching" in the File Explorer's sidebar, and how far into a video the person got (a
 * thin bar on its thumbnail, a tick when watched). The list comes from /api/media/continue (the
 * person's own places, kept on the NAS); the player tells this module about new places as it saves.
 * A server without that route shows no group.
 */
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { html } from '../html.js';
import { t } from '../i18n.js';

const MAX = 5;
let _items = null;
let _loading = null;
const _marks = new Map(); // path -> {position, duration, finished}

function normalise(r) {
  const list = Array.isArray(r) ? r : (r && (r.items || r.continue)) || [];
  return list
    .filter((i) => i && typeof i.path === 'string' && i.path)
    .map((i) => ({
      path: i.path,
      name: i.name || i.title || i.path.split('/').pop(),
      position: Number(i.position) || 0,
      duration: Number(i.duration) || 0,
      finished: Boolean(i.finished),
    }));
}

export function continueItems() {
  return (_items || []).filter((i) => !i.finished).slice(0, MAX);
}

export function loadContinue(force = false) {
  if (_items && !force) return Promise.resolve(_items);
  if (!_loading) {
    _loading = api
      .get('/api/media/continue')
      .then((r) => {
        _items = normalise(r);
        _items.forEach((i) => _marks.set(i.path, i));
      })
      .catch(() => {
        _items = _items || [];
      })
      .finally(() => {
        _loading = null;
        KibotoEventBus.emit('media:continue', _items);
      });
  }
  return _loading;
}

/** The player saved a place: keep the list and the marks current without asking the NAS again. */
export function noteProgress(p) {
  if (!p || !p.path) return;
  const entry = {
    path: p.path,
    name: p.name || p.path.split('/').pop(),
    position: Number(p.position) || 0,
    duration: Number(p.duration) || 0,
    finished: Boolean(p.finished),
  };
  _marks.set(entry.path, entry);
  if (_items) {
    _items = [entry, ...(_items || []).filter((i) => i.path !== entry.path)];
    KibotoEventBus.emit('media:continue', _items);
  }
}
KibotoEventBus.on('media:progress', noteProgress);

const VIDEO = /\.(mp4|m4v|mkv|webm|mov|avi|ts|m2ts|mts|wmv|mpe?g|3gp|ogv)$/i;
let _folderRoute = true; // false once the NAS says it has no /api/media/progress/folder

/** The person's places in one folder's videos (watched ticks too), from the NAS's progress list:
 *  it reads only its own database, so no disk wakes. Asked only when the folder shows a video. */
export async function loadFolderMarks(folder, names = null) {
  if (!_folderRoute || !folder) return false;
  if (Array.isArray(names) && !names.some((n) => VIDEO.test(n || ''))) return false;
  try {
    const r = await api.get(`/api/media/progress/folder?path=${encodeURIComponent(folder)}`, { ttlMs: 30000 });
    const found = normalise(r);
    found.forEach((i) => _marks.set(i.path, i));
    if (found.length) KibotoEventBus.emit('media:continue', _items || []);
    return found.length > 0;
  } catch (e) {
    if (e && (e.status === 404 || e.status === 405)) _folderRoute = false;
    return false;
  }
}

/** A folder listing arrived (Files): fetch its marks when it holds videos. */
export function marksAfterListing(listing) {
  if (!listing || !listing.current) return Promise.resolve(false);
  const names = (listing.dirs || []).filter((f) => f && !f.is_dir).map((f) => f.name);
  return loadFolderMarks(listing.current, names);
}

/** 0–100 in steps of 10, for the bar's width class. */
export function percentStep(position, duration) {
  if (!duration) return 0;
  return Math.max(10, Math.min(100, Math.round((position / duration) * 10) * 10));
}

/** A thumbnail's mark: a tick when watched, a bar while part-way, nothing otherwise. */
export function watchMark(path) {
  const m = _marks.get(path);
  if (!m) return '';
  if (m.finished) {
    return html`<span class="fm-watch-done" title="${t('fm.watched', 'Watched')}" data-i18n-title="fm.watched"><span class="sr-only">${t('fm.watched', 'Watched')}</span></span>`;
  }
  if (!m.duration || m.position < 15) return '';
  return html`<span class="fm-watch-bar" aria-hidden="true"><span class="fm-watch-fill" data-pct="${percentStep(m.position, m.duration)}"></span></span>`;
}

function remaining(i) {
  const left = Math.max(1, Math.ceil(((i.duration || 0) - (i.position || 0)) / 60));
  return i.duration ? t('fm.cw_left', '{n} min left', { n: left }) : '';
}

/** The sidebar group (empty when nothing is part-way). */
export function continueGroupHtml() {
  const items = continueItems();
  if (!items.length) return '';
  return html`<div class="fm-tree-group fm-tree-continue fmh-x">
      <div class="fm-tree-group-title">${t('fm.continue', 'Continue watching')}</div>
      ${items.map(
        (
          i
        ) => html`<div class="fm-tree-item fm-cw-item" data-media-path="${i.path}" data-media-name="${i.name}" role="button" tabindex="0" title="${i.path}">
          <span class="fm-tree-icon" aria-hidden="true">▶</span>
          <span class="fm-tree-label">${i.name}</span>
          <span class="fm-tree-count">${remaining(i)}</span>
        </div>`
      )}
    </div>`;
}

/** Opens a Continue watching entry in the viewer (it asks "Resume from …"). */
export function openContinueItem(el, open) {
  const path = el.dataset.mediaPath;
  if (!path || typeof open !== 'function') return false;
  open(path, el.dataset.mediaName || path.split('/').pop());
  return true;
}

export const _test = {
  reset() {
    _items = null;
    _marks.clear();
    _folderRoute = true;
  },
};
