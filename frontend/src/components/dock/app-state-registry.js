// Opt-in per-app state registry and logout-only draft scrubber (Desktop Refresh PR 5).
// Imported by lazy app chunks so DockManager._appState attaches on first app load with 0 B first-load cost.

import { KibotoEventBus } from '../../event-bus.js';

export const MAX_APP_STATE_BYTES = 2048;

const FORBIDDEN_KEYS = new Set([
  'password',
  'passphrase',
  'token',
  'secret',
  'privateKey',
  'private_key',
  'scrollback',
  'content',
]);

const SCRUB_PREFIXES = ['kiboto:docs:draft:', 'kiboto:editor:draft:', 'kiboto_editor_recent_v1:'];

/** @type {Map<string, { serializeState?: () => any, restoreState?: (snap: any, ctx: { restoring: boolean }) => any }>} */
const _hooks = new Map();

/** @type {Map<string, { snap: any, ctx: { restoring: boolean }, deferred: boolean }>} */
const _pending = new Map();

/** @type {string} */
let _lastUserId = '';
let _wired = false;

function utf8ByteLength(str) {
  if (typeof TextEncoder !== 'undefined') return new TextEncoder().encode(str).length;
  return unescape(encodeURIComponent(str)).length;
}

function sanitizeValue(val, depth = 0) {
  if (depth > 8 || val === null || val === undefined) return val === null ? null : undefined;
  const t = typeof val;
  if (t === 'string' || t === 'boolean') return val;
  if (t === 'number') return Number.isFinite(val) ? val : undefined;
  if (t !== 'object') return undefined;
  if (Array.isArray(val)) {
    const out = [];
    for (let i = 0; i < val.length; i++) {
      const item = sanitizeValue(val[i], depth + 1);
      if (item !== undefined) out.push(item);
    }
    return out;
  }
  const out = {};
  for (const [k, v] of Object.entries(val)) {
    if (FORBIDDEN_KEYS.has(k)) continue;
    const clean = sanitizeValue(v, depth + 1);
    if (clean !== undefined) out[k] = clean;
  }
  return out;
}

function scrubStorage(store) {
  if (!store) return 0;
  let removed = 0;
  try {
    const keys = [];
    for (let i = 0; i < store.length; i++) {
      const k = store.key(i);
      if (k && SCRUB_PREFIXES.some((p) => k.startsWith(p))) keys.push(k);
    }
    for (const k of keys) {
      store.removeItem(k);
      removed += 1;
    }
  } catch {
    // storage unavailable
  }
  return removed;
}

function isValidSnap(snap) {
  return Boolean(snap && typeof snap === 'object' && !Array.isArray(snap) && snap.v === 1);
}

/** Pulls any snapshots stashed by window-state.js on DockManager._pending before this module loaded. */
function drainDockPending(onlyId = '') {
  const dm = typeof window !== 'undefined' ? /** @type {any} */ (window).DockManager : null;
  const bag = dm?._pending;
  if (!bag || typeof bag !== 'object') return;
  if (onlyId) {
    if (Object.prototype.hasOwnProperty.call(bag, onlyId)) {
      const snap = bag[onlyId];
      delete bag[onlyId];
      if (isValidSnap(snap)) _pending.set(onlyId, { snap, ctx: { restoring: true }, deferred: true });
    }
    return;
  }
  delete dm._pending;
  for (const [id, snap] of Object.entries(bag)) {
    const key = String(id || '').trim();
    if (key && isValidSnap(snap)) _pending.set(key, { snap, ctx: { restoring: true }, deferred: true });
  }
}

/**
 * Registers opt-in serializeState/restoreState hooks for a window/app id.
 * Deferred reload snapshots wait until the app's open*() calls applyPendingAppState(id).
 * @param {string} id
 * @param {{ serializeState?: () => any, restoreState?: (snap: any, ctx: { restoring: boolean }) => any }} hooks
 */
export function setStateHooks(id, hooks) {
  attachAppStateRegistry();
  const key = String(id || '').trim();
  if (!key || !hooks || typeof hooks !== 'object') return;
  _hooks.set(key, {
    serializeState: typeof hooks.serializeState === 'function' ? hooks.serializeState : undefined,
    restoreState: typeof hooks.restoreState === 'function' ? hooks.restoreState : undefined,
  });
  const queued = _pending.get(key);
  if (queued && !queued.deferred && typeof hooks.restoreState === 'function') {
    _pending.delete(key);
    try {
      hooks.restoreState(queued.snap, queued.ctx);
    } catch (err) {
      console.warn(`Failed to apply queued app state for ${key}:`, err);
    }
  }
}

/**
 * Removes registered hooks for a dynamic window id (e.g. closed secondary Files window).
 * @param {string} id
 */
export function unregisterStateHooks(id) {
  const key = String(id || '').trim();
  if (!key) return;
  _hooks.delete(key);
  _pending.delete(key);
}

/**
 * Queues a reload snapshot to be consumed once the app's open*() creates and initializes its window.
 * @param {string} id
 * @param {any} snap
 * @param {{ restoring?: boolean }} [ctx]
 * @returns {boolean}
 */
export function queuePendingAppState(id, snap, ctx = { restoring: true }) {
  const key = String(id || '').trim();
  if (!key || !isValidSnap(snap)) return false;
  const context = { restoring: true, ...(ctx && typeof ctx === 'object' ? ctx : {}) };
  _pending.set(key, { snap, ctx: context, deferred: true });
  return true;
}

/**
 * Peeks at a queued reload snapshot without consuming it.
 * @param {string} id
 * @returns {{ snap: any, ctx: { restoring: boolean } } | null}
 */
export function peekPendingAppState(id) {
  const key = String(id || '').trim();
  if (!key) return null;
  drainDockPending(key);
  const entry = _pending.get(key);
  return entry ? { snap: entry.snap, ctx: entry.ctx } : null;
}

/**
 * Consumes and returns a queued reload snapshot without invoking restoreState().
 * @param {string} id
 * @returns {{ snap: any, ctx: { restoring: boolean } } | null}
 */
export function takePendingAppState(id) {
  const key = String(id || '').trim();
  if (!key) return null;
  drainDockPending(key);
  const entry = _pending.get(key);
  if (!entry) return null;
  _pending.delete(key);
  return { snap: entry.snap, ctx: entry.ctx };
}

/**
 * Consumes a queued reload snapshot for `id` and invokes its registered restoreState(snap, ctx).
 * Safe to call inside open*() after the window DOM and base state are initialized.
 * @param {string} id
 * @returns {any}
 */
export function applyPendingAppState(id) {
  const key = String(id || '').trim();
  if (!key) return false;
  const pending = takePendingAppState(key);
  if (!pending) return false;
  const hook = _hooks.get(key);
  if (!hook?.restoreState) return false;
  try {
    return hook.restoreState(pending.snap, pending.ctx) ?? true;
  } catch (err) {
    console.warn(`Failed to restore pending app state for ${key}:`, err);
    return false;
  }
}

/**
 * Collects a bounded (<= 2048 B), sanitized v:1 plain-JSON snapshot for an app.
 * Returns null if no hook is registered, result is invalid, or payload exceeds budget.
 * @param {string} id
 * @returns {Record<string, any> | null}
 */
export function collectAppState(id) {
  const key = String(id || '').trim();
  const hook = _hooks.get(key);
  if (!hook?.serializeState) return null;
  try {
    const raw = hook.serializeState();
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
    const clean = sanitizeValue(raw);
    if (!clean || typeof clean !== 'object' || Array.isArray(clean)) return null;
    clean.v = 1;
    const encoded = JSON.stringify(clean);
    if (!encoded || utf8ByteLength(encoded) > MAX_APP_STATE_BYTES) return null;
    return JSON.parse(encoded);
  } catch (err) {
    console.warn(`Failed to serialize app state for ${key}:`, err);
    return null;
  }
}

/**
 * Applies a previously collected v:1 snapshot immediately if hooks are registered,
 * or queues it until the app registers its hooks.
 * @param {string} id
 * @param {any} snap
 * @param {{ restoring?: boolean }} [ctx]
 * @returns {boolean}
 */
export function applyAppState(id, snap, ctx = { restoring: true }) {
  const key = String(id || '').trim();
  if (!key || !isValidSnap(snap)) return false;
  const context = { restoring: true, ...(ctx && typeof ctx === 'object' ? ctx : {}) };
  const hook = _hooks.get(key);
  if (!hook?.restoreState) {
    _pending.set(key, { snap, ctx: context, deferred: false });
    return false;
  }
  try {
    hook.restoreState(snap, context);
    return true;
  } catch (err) {
    console.warn(`Failed to restore app state for ${key}:`, err);
    return false;
  }
}

/**
 * Scrubs all user-scoped drafts and recents from sessionStorage and localStorage.
 * Must ONLY be called on explicit `auth:logout` or confirmed `user.id` change — NEVER on 401!
 * @returns {number} total removed keys
 */
export function clearUserDraftsAndRecents({ ss = null, ls = null } = {}) {
  _pending.clear();
  const dm = typeof window !== 'undefined' ? /** @type {any} */ (window).DockManager : null;
  if (dm && dm._pending) dm._pending = null;
  let removed = 0;
  const s1 = ss || (typeof window !== 'undefined' ? window.sessionStorage : null);
  const s0 = ls || (typeof window !== 'undefined' ? window.localStorage : null);
  removed += scrubStorage(s1);
  removed += scrubStorage(s0);
  return removed;
}

/** Attaches registry onto DockManager and wires logout/user-switch listeners once. */
export function attachAppStateRegistry() {
  if (typeof window !== 'undefined' && window.DockManager) {
    const dm = /** @type {any} */ (window.DockManager);
    dm.setStateHooks = setStateHooks;
    dm._appState = {
      setStateHooks,
      unregisterStateHooks,
      queuePendingAppState,
      peekPendingAppState,
      takePendingAppState,
      applyPendingAppState,
      collectAppState,
      applyAppState,
      clearUserDraftsAndRecents,
    };
    drainDockPending();
  }
  if (_wired) return;
  _wired = true;
  KibotoEventBus.on?.('auth:logout', () => {
    _lastUserId = '';
    clearUserDraftsAndRecents();
  });
  KibotoEventBus.on?.('session:user', (user) => {
    const uid = String(user?.user_id || user?.id || user?.username || '').trim();
    if (!uid) return;
    if (_lastUserId && _lastUserId !== uid) {
      clearUserDraftsAndRecents();
    }
    _lastUserId = uid;
  });
}

export function _resetAppStateRegistryForTesting() {
  _hooks.clear();
  _pending.clear();
  _lastUserId = '';
}

attachAppStateRegistry();
