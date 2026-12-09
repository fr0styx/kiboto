/**
 * How far into a video the person got, on its thumbnail in Files: a thin bar part-way, a tick when
 * watched. Marks come from the folder's own progress list; the player tells this module about new
 * places as it saves. Continue watching itself lives in Videos, not in Files' sidebar.
 */
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { html } from '../html.js';
import { t } from '../i18n.js';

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
  KibotoEventBus.emit('media:continue', [entry]);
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
    if (found.length) KibotoEventBus.emit('media:continue', found);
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

export const _test = {
  reset() {
    _marks.clear();
    _folderRoute = true;
  },
};
