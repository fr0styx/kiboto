// Opt-in per-app state registry and logout-only draft scrubber (Desktop Refresh PR 5).
// Kept 100% lazy (imported by lazy app chunks and dynamically on logout) so first-load Brotli is 0 B.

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
const _hooks =
  /** @type {any} */ (globalThis).__kbStateHooks || (/** @type {any} */ (globalThis).__kbStateHooks = new Map());

/** @type {Map<string, { snap: any, ctx: { restoring: boolean } }>} */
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

/**
 * Registers opt-in serializeState/restoreState hooks for a window/app id.
 * If a restore snapshot was queued before this chunk loaded, applies it immediately.
 * @param {string} id
 * @param {{ serializeState?: () => any, restoreState?: (snap: any, ctx: { restoring: boolean }) => any }} hooks
 */
export function setStateHooks(id, hooks) {
  const key = String(id || '').trim();
  if (!key || !hooks || typeof hooks !== 'object') return;
  _hooks.set(key, {
    serializeState: typeof hooks.serializeState === 'function' ? hooks.serializeState : undefined,
    restoreState: typeof hooks.restoreState === 'function' ? hooks.restoreState : undefined,
  });
  const queued = _pending.get(key);
  if (queued && typeof hooks.restoreState === 'function') {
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
 * Applies a previously collected v:1 snapshot to an app, passing `{ restoring: true }`.
 * Queues the snapshot if the app chunk has not registered its hooks yet.
 * @param {string} id
 * @param {any} snap
 * @param {{ restoring?: boolean }} [ctx]
 * @returns {boolean}
 */
export function applyAppState(id, snap, ctx = { restoring: true }) {
  const key = String(id || '').trim();
  if (!key || !snap || typeof snap !== 'object' || Array.isArray(snap) || snap.v !== 1) return false;
  const context = { restoring: true, ...(ctx && typeof ctx === 'object' ? ctx : {}) };
  const hook = _hooks.get(key);
  if (!hook?.restoreState) {
    _pending.set(key, { snap, ctx: context });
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
export function clearUserDraftsAndRecents() {
  _pending.clear();
  let removed = 0;
  if (typeof window !== 'undefined') {
    removed += scrubStorage(window.sessionStorage);
    removed += scrubStorage(window.localStorage);
  }
  return removed;
}

/** Internal helper to attach registry onto DockManager and wire logout/user-switch listeners once. */
export function attachAppStateRegistry() {
  if (typeof window !== 'undefined' && window.DockManager) {
    window.DockManager.setStateHooks = setStateHooks;
    window.DockManager._appState = {
      setStateHooks,
      unregisterStateHooks,
      collectAppState,
      applyAppState,
      clearUserDraftsAndRecents,
    };
    const pending = window.DockManager._pending;
    if (pending && typeof pending === 'object') {
      delete window.DockManager._pending;
      for (const [id, snap] of Object.entries(pending)) {
        applyAppState(id, snap, { restoring: true });
      }
    }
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
