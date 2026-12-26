import '../error-text.js';
/**
 * File Explorer actions that talk to the server on their own: what a drop carries, a download of
 * several items, deletes in one request, and how a paste is split. Kept out of the window class so
 * each can be tested alone. Newer server routes are tried first; an older server's answer (422 for
 * a body it does not know) falls back to the way it worked before.
 */
import { ApiError, api } from '../api.js';

/** The drag that started in a File Explorer window and is still going (cleared when it ends). */
let _liveDrag = null;

export function setLiveDrag(payload) {
  _liveDrag = payload;
  // older code and the desktop read these two
  /** @type {any} */ (window)._activeDragPayload = payload;
  /** @type {any} */ (window).__kibotoActiveFmDrag = payload;
}

export function liveDrag() {
  return _liveDrag || /** @type {any} */ (window)._activeDragPayload || null;
}

/**
 * What a drop carries: the items of a drag started in a File Explorer window, or null for
 * anything else (files from the computer, text). A drag's payload is forgotten the moment it
 * ends, so files dropped right after a cancelled drag upload instead of moving the old selection,
 * and dropped text is never read as paths to move.
 * @param {DragEvent} e
 */
export function readDropPayload(e) {
  const dt = e && e.dataTransfer;
  const types = Array.from((dt && dt.types) || []);
  const live = liveDrag();
  if (live && Array.isArray(live.paths) && live.paths.length && !types.includes('Files')) return live;
  if (dt?.types && !types.includes('application/json')) return null;
  try {
    const p = JSON.parse(dt.getData('application/json') || 'null');
    return p && Array.isArray(p.paths) && p.paths.length ? p : null;
  } catch {
    return null;
  }
}

/** The address of a zip of several items: one `paths` parameter per item, so names with commas work. */
export function zipUrl(paths) {
  return `/api/fs/download-zip?${paths.map((p) => `paths=${encodeURIComponent(p)}`).join('&')}`;
}

function parentOf(p) {
  const s = String(p || '').replace(/\/+$/, '');
  return s.slice(0, s.lastIndexOf('/')) || '/';
}

/**
 * A paste split in two: the items whose own folder is the destination (a copy of those is a
 * second copy beside the first, "Keep both"), and the rest.
 */
export function splitSameFolder(sources, destinationDir) {
  const dest = String(destinationDir || '').replace(/\/+$/, '') || '/';
  const same = [];
  const other = [];
  for (const s of sources) (parentOf(s) === dest ? same : other).push(s);
  return { same, other };
}

const baseName = (p) => String(p).replace(/\/+$/, '').split('/').pop();

/**
 * The one transfer to start for a paste after the conflicts were answered: its items and, for those
 * answered on their own, their choice by name (the server takes a choice per item). An item that
 * clashes and is skipped is left out, so nothing starts when every item is skipped; when all the
 * items left share one choice, it is the transfer's own and no per-item choices are sent.
 * @param {string[]} sources
 * @param {{ policy: string, policies?: Record<string, string> }} answer
 * @param {(src: string) => boolean} clashing whether the server reported this item as a clash
 * @returns {{ sources: string[], policy: string, policies: Record<string, string> }}
 */
export function planTransfer(sources, answer, clashing) {
  const own = answer.policies || {};
  const keep = [];
  const chosen = new Map();
  for (const s of sources) {
    const policy = own[baseName(s)] || answer.policy;
    if (policy === 'skip' && clashing(s)) continue;
    keep.push(s);
    chosen.set(baseName(s), policy);
  }
  const kinds = new Set(chosen.values());
  if (kinds.size === 1) return { sources: keep, policy: [...kinds][0], policies: {} };
  /** @type {Record<string, string>} */
  const policies = {};
  for (const [name, policy] of chosen) if (policy !== answer.policy) policies[name] = policy;
  return { sources: keep, policy: answer.policy, policies };
}

/**
 * The items of a finished move that Ctrl+Z can move back whole: those that went under their own
 * name (not kept beside as a copy) and were not merged into a folder that was there already. A
 * merged folder holds the destination's own files too, so moving it back would take those away.
 * @param {string[]} sources
 * @param {string} policy
 * @param {Record<string, string>} [policies]
 * @param {(src: string) => boolean} [intoFolder] whether the item's name is a folder there already
 */
export function movedUnderOwnName(sources, policy, policies = {}, intoFolder = () => false) {
  return sources.filter((s) => {
    const chosen = policies[baseName(s)] || policy;
    return chosen !== 'keep_both' && !(chosen === 'merge' && intoFolder(s));
  });
}

/**
 * Whether the server's clash list says `src`'s name is a folder in the destination already
 * (`dest_info.is_dir` from a newer server, else the flat `is_dir`).
 * @param {any[]} conflicts
 * @param {string} src
 */
export function clashesWithFolder(conflicts, src) {
  const name = baseName(src);
  const c = (conflicts || []).find((x) => x && (x.source === src || x.name === name));
  if (!c) return false;
  const info = c.dest_info && typeof c.dest_info === 'object' ? c.dest_info : null;
  return Boolean(info && 'is_dir' in info ? info.is_dir : c.is_dir);
}

/** @type {Map<string, Promise<boolean>>} file and change time -> whether it has earlier versions */
const _versions = new Map();

/**
 * Whether a file or folder has earlier versions, from GET /fs/versions/available (no disk is woken), kept per
 * item and change time: "Earlier versions" is offered only where there are some. One on a
 * sleeping disk, or a failed question, is asked again next time.
 * @param {string} path
 * @param {number} [mtime]
 * @returns {Promise<boolean>}
 */
export function hasVersions(path, mtime = 0) {
  const key = `${path}|${mtime || 0}`;
  let known = _versions.get(key);
  if (!known) {
    if (_versions.size >= 500) _versions.clear();
    known = api.get(`/api/fs/versions/available?path=${encodeURIComponent(path)}`).then(
      (r) => {
        if (r?.state === 'asleep') _versions.delete(key);
        return Boolean(r && r.available);
      },
      () => {
        _versions.delete(key);
        return false;
      }
    );
    _versions.set(key, known);
  }
  return known;
}

/**
 * One item's result from a delete answer: { ok, trashId, error, message }.
 * A newer server answers a list in one request ({ results: [...] }); an older one answers one item.
 */
export function readDeleteResult(r) {
  const ok = Boolean(r && (r.ok === true || r.status === 'ok' || r.trash_id) && !r.error);
  return {
    path: r?.path || '',
    ok,
    trashId: r?.trash_id || null,
    error: ok ? null : r?.error || 'error',
    // in the reader's language: the item's own sentence or what its error code means (OS9-UI-18)
    message: ok ? '' : r?.detail || r?.text ? ApiError.fromBody(r?.code || 0, r).message : r?.message || r?.error || '',
  };
}

async function deleteOneByOne(paths, largeOk, onEach) {
  const out = [];
  for (const path of paths) {
    try {
      const res = await api.post('/api/fs/delete', largeOk ? { path, large_ok: true } : { path });
      out.push({ path, ok: true, trashId: res?.trash_id || null, error: null, message: '' });
    } catch (err) {
      out.push({ path, ok: false, trashId: null, error: err?.error || 'error', message: err?.message || '' });
    }
    onEach?.(out.length);
  }
  return out;
}

/** The most items one delete request takes (the server's MAX_BATCH): more go in several requests. */
export const DELETE_BATCH = 1000;

/** One request for a list of paths; null when the server takes one path at a time. */
async function deleteBatch(paths, largeOk) {
  try {
    const res = await api.post('/api/fs/delete', largeOk ? { paths, large_ok: true } : { paths });
    if (!Array.isArray(res?.results)) return null;
    return res.results.map((r, i) => ({ ...readDeleteResult(r), path: r?.path || paths[i] }));
  } catch (err) {
    if (err?.status !== 422) throw err; // 422: a server that takes one path at a time
    return null;
  }
}

/**
 * Deletes `paths` in requests of up to DELETE_BATCH items where the server takes a list, else one
 * by one. A selection of more than a thousand was refused whole and then sent one item at a time.
 * A request that fails (a timeout on a slow pool, a server error) marks its items and the ones not
 * sent yet as failed and stops: what earlier requests did is kept, so their Undo is still offered.
 * @returns {Promise<Array<{path: string, ok: boolean, trashId: string | null, error: string | null, message: string}>>}
 */
export async function deletePaths(paths, { largeOk = false, onEach = null } = {}) {
  if (!paths.length) return [];
  if (paths.length === 1) return deleteOneByOne(paths, largeOk, onEach);
  const out = [];
  for (let i = 0; i < paths.length; i += DELETE_BATCH) {
    let got;
    try {
      got = await deleteBatch(paths.slice(i, i + DELETE_BATCH), largeOk);
    } catch (err) {
      const error = err?.error || 'error';
      const message = err?.message || '';
      for (const path of paths.slice(i)) out.push({ path, ok: false, trashId: null, error, message });
      onEach?.(out.length);
      return out;
    }
    if (!got) {
      const done = out.length;
      return out.concat(await deleteOneByOne(paths.slice(i), largeOk, onEach && ((n) => onEach(done + n))));
    }
    out.push(...got);
    onEach?.(out.length);
  }
  return out;
}
