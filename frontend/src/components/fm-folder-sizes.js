/**
 * Folder sizes for the rows in view (owner's decision 2): asked of the server in one request for
 * the folders on screen, kept for a few minutes, and never at the cost of a disk: the server
 * answers "asleep" for a folder on a sleeping disk and "pending" while it is still counting, and
 * the list asks again for those a few seconds later. An older server without the route leaves
 * folder sizes blank, as before.
 */
import { api } from '../api.js';

const KEEP_MS = 5 * 60 * 1000;
const AGAIN_MS = 3000;
const MAX_TRIES = 6;
const MAX_PATHS = 200;

/** @type {Map<string, {state: string, bytes: number | null, items: number | null, at: number}>} */
const _known = new Map();
/** @type {Map<string, number>} how often a pending folder was asked for */
const _tries = new Map();
/** @type {Set<string>} folders asked for and not answered yet */
const _asking = new Set();
let _unsupported = false;

/** What is known of a folder's size: {state, bytes, items}, or null when not asked yet. */
export function folderSize(path) {
  const hit = _known.get(path);
  if (!hit) return null;
  if (Date.now() - hit.at > KEEP_MS) {
    _known.delete(path);
    return null;
  }
  return hit;
}

/** Forgets the sizes of these folders and of every folder above them (a change inside counts up). */
export function forgetFolderSizes(dirs) {
  for (const d of dirs || []) {
    const dir = String(d || '').replace(/\/+$/, '');
    for (const key of [..._known.keys()]) {
      if (key === dir || dir.startsWith(`${key}/`) || key.startsWith(`${dir}/`)) _known.delete(key);
    }
  }
}

export function folderSizesSupported() {
  return !_unsupported;
}

/** For tests: start again as if nothing were known. */
export function resetFolderSizes() {
  _known.clear();
  _tries.clear();
  _asking.clear();
  _unsupported = false;
}

/**
 * Asks for the folders in `paths` not known yet (and those still pending), then calls `onChange`
 * once with the answer. Pending folders are asked again after a few seconds, a few times at most.
 * Returns the request's promise, or null when there was nothing to ask.
 */
export function wantFolderSizes(paths, onChange) {
  if (_unsupported) return null;
  const ask = [...new Set(paths)]
    .filter((p) => {
      if (_asking.has(p)) return false;
      const known = folderSize(p);
      return !known || (known.state === 'pending' && (_tries.get(p) || 0) < MAX_TRIES);
    })
    .slice(0, MAX_PATHS);
  if (!ask.length) return null;
  for (const p of ask) {
    _tries.set(p, (_tries.get(p) || 0) + 1);
    _asking.add(p);
  }
  const done = () => ask.forEach((p) => _asking.delete(p));
  return api
    .post('/api/fs/folder-sizes', { paths: ask })
    .then((res) => {
      done();
      const sizes = (res && res.sizes) || {};
      let pending = false;
      for (const p of ask) {
        const s = sizes[p];
        if (!s) {
          _known.set(p, { state: 'unknown', bytes: null, items: null, at: Date.now() });
          continue;
        }
        const state = String(s.state || 'ok');
        _known.set(p, { state, bytes: s.bytes ?? null, items: s.items ?? null, at: Date.now() });
        if (state === 'pending') pending = true;
        else _tries.delete(p);
      }
      onChange?.();
      if (pending) setTimeout(() => wantFolderSizes(ask, onChange), AGAIN_MS);
    })
    .catch((err) => {
      done();
      if (err?.status === 404 || err?.status === 405) {
        _unsupported = true; // a server without the route: sizes stay blank, as before
        return;
      }
      // any other failure: not asked again for half a minute (a scroll must not repeat it)
      const at = Date.now() - KEEP_MS + 30000;
      for (const p of ask) _known.set(p, { state: 'unknown', bytes: null, items: null, at });
    });
}
