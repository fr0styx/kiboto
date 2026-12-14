/**
 * The picture viewer's server calls. The photo endpoints (/api/fs/image, /api/fs/photo/*) come
 * with a newer backend; on a server without them every call here answers null and the viewer
 * leaves the matching button or panel out. A route the server doesn't know is remembered for the
 * session, so it is asked once.
 */
import { api } from '../../api.js';
import { signedUrl } from '../../signed-url.js';

const _missing = new Set();
/** @type {Map<string, string>} path -> version that replaces its mtime after a change (rotate, edit) */
const _bumped = new Map();

/** @param {any} err */
function routeMissing(err) {
  const status = err && err.status;
  if (status === 405) return true;
  if (status !== 404) return false;
  const detail = err.body && err.body.detail;
  return !detail || detail === 'Not Found';
}

/**
 * @template T
 * @param {string} name
 * @param {() => Promise<T>} fn
 * @returns {Promise<T | null>}
 */
async function optional(name, fn) {
  if (_missing.has(name)) return null;
  try {
    return await fn();
  } catch (err) {
    if (routeMissing(err)) {
      _missing.add(name);
      return null;
    }
    throw err;
  }
}

/** @param {string} name */
export const hasFeature = (name) => !_missing.has(name);
/** For tests: forget what was learnt about the server. */
export function resetPhotoApi() {
  _missing.clear();
  _bumped.clear();
}
/** @param {string} name */
export function markMissing(name) {
  _missing.add(name);
}

const enc = encodeURIComponent;

/** The version to put in a picture's address: a change made here wins over the listed mtime. */
export function versionOf(/** @type {{path: string, mtime?: number|string}} */ item) {
  return _bumped.get(item.path) || (item.mtime ? String(item.mtime) : '');
}
/** A file changed here (rotated, edited): new addresses, so no browser cache shows the old one. */
export function bumpVersion(/** @type {string} */ path) {
  _bumped.set(path, `k${Date.now().toString(36)}`);
}

// The addresses below are for the browser to load by itself: each is signed with the page key (ADR 0025).

/** A screen-sized copy (WebP from the server, kept by the browser when the version is known). */
export function screenUrl(
  /** @type {{path: string, mtime?: number|string}} */ item,
  /** @type {number} */ maxDim,
  hdr = false
) {
  const p = item.path;
  const v = versionOf(item);
  if (/\.(gif|svg|ico)$/i.test(p)) return signedUrl(`/api/fs/download?path=${enc(p)}${v ? `&v=${enc(v)}` : ''}`);
  const dim = Math.max(320, Math.min(4096, Math.round(maxDim)));
  // hdr (Photos on a screen that shows HDR): a photo with a gain map comes as an HDR picture
  return signedUrl(
    `/api/fs/preview/image?path=${enc(p)}&max_dim=${dim}${v ? `&v=${enc(v)}` : ''}${hdr ? '&hdr=1' : ''}`
  );
}

/** The thumbnail address File Explorer uses (same address, same browser cache). */
export function thumbAddress(/** @type {{path: string, mtime?: number|string}} */ item) {
  const p = item.path;
  if (/\.(gif|svg|ico)$/i.test(p)) return signedUrl(`/api/fs/download?path=${enc(p)}`);
  const v = versionOf(item);
  return signedUrl(`/api/fs/preview/image?path=${enc(p)}&thumb=1${v ? `&v=${enc(v)}` : ''}`);
}

/** @param {{path: string, mtime?: number|string}} item @param {string|number} size @param {boolean} edited */
function imageAddress(item, size, edited) {
  const v = versionOf(item);
  return `/api/fs/image?path=${enc(item.path)}&size=${enc(String(size))}${edited ? '&edited=1' : ''}${v ? `&v=${enc(v)}` : ''}`;
}

/** The new image endpoint: size 'screen', 'full' or a number of pixels; edited shows the saved edit. */
export function imageUrl(
  /** @type {{path: string, mtime?: number|string}} */ item,
  /** @type {string|number} */ size,
  edited = false
) {
  return signedUrl(imageAddress(item, size, edited));
}

export const originalUrl = (/** @type {string} */ path) => signedUrl(`/api/fs/download?path=${enc(path)}`);

/** The edited picture as a file to save, named by the server ("name (edited).jpg"). */
export const editedDownloadUrl = (/** @type {{path: string, mtime?: number|string}} */ item) =>
  signedUrl(`${imageAddress(item, 'full', true)}&download=1`);

/**
 * Read the tile description (Deep Zoom: XML, or the same fields as JSON). `url` is the preview
 * answer's tiles_url: the server offers tiles only for a picture large enough to need them.
 */
export function getTiles(/** @type {string} */ path, url = '') {
  return optional('tiles', async () => {
    const res = await api.request(url || `/api/fs/image/tiles?path=${enc(path)}`, { method: 'GET' });
    if (!res.ok) {
      /** @type {any} */
      const err = new Error(`HTTP ${res.status}`);
      err.status = res.status;
      try {
        err.body = await res.json();
      } catch (_) {
        err.body = null;
      }
      throw err;
    }
    return res.text();
  });
}

/**
 * @typedef {{favourite?: boolean, rating?: number, label?: string|null, tags?: string[], caption?: string,
 *   edited?: boolean, edit?: any}} PhotoMeta
 */

/** The /api/fs/preview answer again (asked once more when the first came while the drive slept). */
export function getPreview(/** @type {string} */ path) {
  return api.get(`/api/fs/preview?path=${enc(path)}`);
}

/** @returns {Promise<PhotoMeta|null>} */
export function getMeta(/** @type {string} */ path) {
  return optional('meta', () => api.get(`/api/fs/photo/meta?path=${enc(path)}`));
}
/** The path goes in the address, the changed fields in the body. @param {string} path @param {PhotoMeta} change @returns {Promise<PhotoMeta|null>} */
export function putMeta(path, change) {
  return optional('meta', () => api.put(`/api/fs/photo/meta?path=${enc(path)}`, change));
}

/**
 * @typedef {{caption?: string, tags?: string[], ocr_text?: string,
 *   place?: {name?: string, country?: string, lat?: number, lon?: number}|null, taken_at?: string,
 *   similar_count?: number, duplicate_of?: string|null, palette?: string[], hdr?: boolean}} Insights
 */
/** What Kib's index knows; null also when it hasn't seen the photo ({indexed: false}). @returns {Promise<Insights|null>} */
export async function getInsights(/** @type {string} */ path) {
  const res = await optional('insights', () => api.get(`/api/fs/photo/insights?path=${enc(path)}`));
  return res && typeof res === 'object' && res.indexed !== false ? res : null;
}

/**
 * @typedef {{primary: string, members: string[], kind: 'raw_jpeg'|'live'|'motion'|'burst',
 *   raw?: string[], video?: string}} Pair
 */
/**
 * The folder's photos that go together. The server answers {folder, asleep, groups: [...]}
 * (nothing while the folder's drive sleeps); a plain list or {pairs} is read too.
 * @returns {Promise<Pair[]|null>}
 */
export async function getPairs(/** @type {string} */ folder) {
  const res = await optional('pairs', () => api.get(`/api/fs/photo/pairs?folder=${enc(folder)}`));
  const list = Array.isArray(res)
    ? res
    : res && Array.isArray(res.groups)
      ? res.groups
      : res && Array.isArray(res.pairs)
        ? res.pairs
        : null;
  return list ? list.filter((p) => p && typeof p.primary === 'string' && Array.isArray(p.members)) : null;
}

export const motionUrl = (/** @type {string} */ path) => signedUrl(`/api/fs/photo/motion?path=${enc(path)}`);

export const TIMELINE_PAGE = 1000;
export const TIMELINE_MAX = 50000; // the server's own limit for one scan

/**
 * One page of the timeline: {state: ready|scanning|asleep, source, total, next_offset, days: [{date, count, items}]}.
 * @returns {Promise<any>}
 */
export function getTimeline(/** @type {string} */ folder, offset = 0, limit = TIMELINE_PAGE) {
  return optional('timeline', () =>
    api.get(`/api/fs/photo/timeline?folder=${enc(folder)}&recursive=1&offset=${offset}&limit=${limit}`)
  );
}

/**
 * Every page of the timeline, the days of one page joined to the same day of the next.
 * @returns {Promise<any>} null on a server without the timeline
 */
export async function getWholeTimeline(/** @type {string} */ folder) {
  const first = await getTimeline(folder, 0);
  if (!first || typeof first !== 'object' || !Array.isArray(first.days)) return first;
  const days = first.days.map((/** @type {any} */ d) => ({ ...d, items: [...(d.items || [])] }));
  let next = first.next_offset;
  while (Number.isInteger(next) && next > 0 && next < TIMELINE_MAX) {
    const page = await getTimeline(folder, next);
    if (!page || !Array.isArray(page.days)) break;
    for (const d of page.days) {
      const last = days[days.length - 1];
      if (last && last.date === d.date) last.items.push(...(d.items || []));
      else days.push({ ...d, items: [...(d.items || [])] });
    }
    next = page.next_offset;
  }
  return { ...first, days, next_offset: null };
}

/** @returns {Promise<any>} */
export function getLookalikes(/** @type {string} */ folder) {
  return optional('lookalikes', () => api.get(`/api/fs/photo/lookalikes?folder=${enc(folder)}`));
}

/**
 * What the server is asked for a turn shown on screen. The screen mirrors first, then turns
 * clockwise `turns` times (CSS: rotate(...) scaleX(-1)); the server turns first, then mirrors.
 * A mirror followed by t turns right is the same picture as t turns left followed by the mirror.
 * @param {number} turns quarter turns clockwise, as shown @param {boolean} flip mirrored left to right, as shown
 * @returns {{turns: number, flip?: 'h'}}
 */
export function rotateRequest(turns, flip) {
  const t = ((turns % 4) + 4) % 4;
  return flip ? { turns: (4 - t) % 4, flip: 'h' } : { turns: t };
}

/**
 * Turns the file itself (lossless where the server can), as the screen showed it. Answers the
 * server's {method, width, height, version, undo: {token, expires} | null}.
 */
export function rotateFile(/** @type {string} */ path, /** @type {number} */ turns, flip = false) {
  return optional('rotate', () => api.post('/api/fs/image/rotate', { path, ...rotateRequest(turns, flip) }));
}
export function undoRotate(/** @type {string} */ path, /** @type {string} */ token) {
  return api.post('/api/fs/image/rotate/undo', { path, token });
}

/** @typedef {{crop?: {x: number, y: number, w: number, h: number}|null, straighten?: number, rotate?: number}} PhotoEdit */
/**
 * Saves the edit beside the photo; the original file is not changed. The server keeps the turn in
 * degrees (0, 90, 180, 270): `rotate` here is quarter turns clockwise.
 */
export function putEdit(/** @type {string} */ path, /** @type {PhotoEdit} */ edit) {
  const rotate = ((((Number(edit.rotate) || 0) % 4) + 4) % 4) * 90;
  return optional('edit', () => api.put(`/api/fs/photo/edit?path=${enc(path)}`, { ...edit, rotate }));
}

/** A saved edit's turn as quarter turns clockwise (the server keeps degrees). @param {any} edit */
export const editTurns = (edit) => Math.round(((((Number(edit && edit.rotate) || 0) % 360) + 360) % 360) / 90) % 4;

/** The shared format list, when the server has one. */
export function getFormats() {
  return optional('formats', () => api.get('/api/fs/formats', { ttlMs: 600000 }));
}
