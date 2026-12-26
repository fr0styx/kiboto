/**
 * Lazy-only Stale-While-Revalidate (SWR) store and read-only app warmer registry.
 *
 * IMPORTANT: Never statically import this module from boot-core modules (api.js, main.js,
 * lazy-windows.js, dock/apps.js). Boot/launcher callers load it via dynamic import() on hover,
 * focus, pointerdown, or idle warmup so the first-load bundle budget stays untouched.
 */
import * as apiMod from './api.js';
import * as eventBusMod from './event-bus.js';
import * as routeAccessMod from './route-access.js';

const DEFAULT_SYNC_STATE = { authEpoch: 0, mutationEpoch: 0, ownerRevoked: false, prefixEpochs: {} };
const safeExport = (/** @type {any} */ mod, /** @type {string} */ key) => {
  try {
    return mod?.[key];
  } catch {
    return undefined;
  }
};
const apiClient = () => safeExport(apiMod, 'api') || safeExport(apiMod, 'default');
const swrSyncState = () => safeExport(apiMod, 'getSwrSyncState')?.() ?? DEFAULT_SYNC_STATE;
const hasAuthToken = () => Boolean(safeExport(apiMod, 'auth')?.hasToken?.());
const activeUser = () => safeExport(routeAccessMod, 'currentUser')?.() ?? null;
const canOpenRoute = (route, user) => {
  const fn = safeExport(routeAccessMod, 'canOpen');
  return typeof fn === 'function' ? fn(route, user) : true;
};

export const SWR_STORAGE_PREFIX = 'kiboto_swr_v1:'; // gitleaks:allow (a storage key name)
export const DEFAULT_MAX_AGE_MS = 24 * 60 * 60 * 1000;
export const MAX_SWR_ENTRY_BYTES = 128 * 1024;
export const MAX_SWR_LS_ENTRIES = 32;
export const WARM_COOLDOWN_MS = 20_000;

const SENSITIVE_MEMORY_ONLY_PREFIXES = ['kib:conversations', 'notes:locked'];

/** Route names for permission gating without importing app-registry.js. */
const APP_ROUTES = {
  videos: 'videos',
  photos: 'photos',
  notes: 'notes',
  contacts: 'contacts',
  papers: 'papers',
  docs: 'docs',
  calendar: 'calendar',
  vm: 'vms',
  monitor: 'monitor',
  'security-hub': 'security-hub',
  sync: 'sync',
  terminal: 'terminal',
  cameras: 'cameras',
  myapps: 'myapps',
  activity: 'activity',
  jobs: 'jobs',
  'drive-health': 'drives',
  containers: 'apps',
  boxes: 'boxes',
  netboot: 'vms/netboot',
  console: 'console',
  netmap: 'apps/map',
  'drives/damaged': 'drives/damaged',
  fm: 'files',
};

/** SWR key prefixes owned by each built-in app warmer (for cooldown & in-flight cleanup). */
const APP_SWR_PREFIXES = {
  videos: ['videos:'],
  photos: ['photos:'],
  notes: ['notes:'],
  contacts: ['contacts:'],
  papers: ['papers:'],
  docs: ['docs:'],
  calendar: ['calendar:'],
  vm: ['vm:'],
  monitor: ['monitor:'],
  'security-hub': ['security:'],
  sync: ['sync:'],
  terminal: ['terminal:'],
  cameras: ['cameras:'],
  myapps: ['myapps:'],
  activity: ['activity:'],
  jobs: ['jobs:'],
  'drive-health': ['drives:', 'drive-health:'],
  containers: ['containers:'],
  boxes: ['boxes:'],
  netboot: ['netboot:'],
  console: ['front:'],
  netmap: ['apps:'],
  'drives/damaged': ['drives:'],
  fm: ['fm:'],
};

function appMatchesPrefix(appId, prefix) {
  const own = APP_SWR_PREFIXES[appId];
  if (own) return own.some((p) => p.startsWith(prefix) || prefix.startsWith(p));
  return prefix.startsWith(`${appId}:`) || appId.startsWith(prefix.replace(/:$/, ''));
}

/**
 * In-memory SWR cache keyed by `${userKey}\0${cacheKey}`.
 * @type {Map<string, { data: any, ts: number, authEpoch: number, mutationEpoch: number, prefixEpochs: Record<string, number> }>}
 */
const _mem = new Map();

/** @type {Map<string, (write?: (key: string, data: any, opts?: any) => boolean) => Promise<any>>} */
const _customWarmers = new Map();
/** @type {Map<string, number>} */
const _warmAt = new Map();
/** @type {Map<string, Promise<boolean>>} */
const _inflightWarms = new Map();
let _localGlobalEpoch = 0;
/** @type {Map<string, number>} */
const _localPrefixEpochs = new Map();

/** Canonical per-user SWR scope key (`user.id` or `kiboto_desktop_owner`). Empty string disables persistence. */
export function getSwrUserKey() {
  const u = activeUser();
  if (u?.id != null && String(u.id).trim() !== '') {
    return encodeURIComponent(String(u.id).trim());
  }
  if (swrSyncState().ownerRevoked) return '';
  try {
    const stored = globalThis.localStorage?.getItem('kiboto_desktop_owner');
    if (stored && stored.trim() !== '') return encodeURIComponent(stored.trim());
  } catch {
    /* storage unavailable */
  }
  return '';
}

function canUseSwr() {
  if (!hasAuthToken()) return false;
  if (
    typeof document !== 'undefined' &&
    (document.documentElement?.classList?.contains('auth-required') ||
      document.documentElement?.classList?.contains('is-desktop-locked') ||
      document.body?.classList?.contains('desktop-locked'))
  ) {
    return false;
  }
  if (swrSyncState().ownerRevoked && !activeUser()) return false;
  return true;
}

/** Captures the active user and invalidation epochs so async warmers cannot poison newer sessions/state. */
export function captureSwrGuard() {
  const sync = swrSyncState();
  return {
    userKey: getSwrUserKey(),
    authEpoch: sync.authEpoch,
    mutationEpoch: sync.mutationEpoch,
    prefixEpochs: { ...(sync.prefixEpochs || {}) },
    localGlobalEpoch: _localGlobalEpoch,
    localPrefixEpochs: Object.fromEntries(_localPrefixEpochs),
  };
}

function isWriteGuardValid(key, guard) {
  if (!guard || typeof guard !== 'object') return true;
  if (guard.userKey !== undefined && getSwrUserKey() !== guard.userKey) return false;
  const sync = swrSyncState();
  if (guard.authEpoch !== undefined && sync.authEpoch !== guard.authEpoch) return false;
  if (guard.mutationEpoch !== undefined && sync.mutationEpoch !== guard.mutationEpoch) return false;
  if (guard.localGlobalEpoch !== undefined && _localGlobalEpoch !== guard.localGlobalEpoch) return false;
  if (guard.prefixEpochs) {
    for (const [sp, ep] of Object.entries(sync.prefixEpochs || {})) {
      if (key.startsWith(sp) && (guard.prefixEpochs[sp] || 0) !== ep) return false;
    }
  }
  if (guard.localPrefixEpochs) {
    for (const [sp, ep] of _localPrefixEpochs.entries()) {
      if (key.startsWith(sp) && (guard.localPrefixEpochs[sp] || 0) !== ep) return false;
    }
  }
  return true;
}

function isMemoryOnlyKey(key, opts = {}) {
  if (opts?.memoryOnly || opts?.sessionOnly) return true;
  return SENSITIVE_MEMORY_ONLY_PREFIXES.some((p) => key.startsWith(p));
}

function canPersistSwr(userKey, key, opts = {}) {
  if (isMemoryOnlyKey(key, opts)) return false;
  if (!userKey || !canUseSwr()) return false;
  return true;
}

function memKey(userKey, key) {
  return `${userKey}\0${key}`;
}

function lsKey(userKey, key) {
  return `${SWR_STORAGE_PREFIX}${userKey}:${key}`;
}

function safeLs() {
  try {
    return globalThis.localStorage || null;
  } catch {
    return null;
  }
}

function utf8Bytes(str) {
  if (typeof TextEncoder !== 'undefined') return new TextEncoder().encode(str).length;
  return str.length;
}

function isMemEntryFresh(entry, cacheKey) {
  if (!entry) return false;
  const sync = swrSyncState();
  if (entry.authEpoch !== sync.authEpoch || entry.mutationEpoch !== sync.mutationEpoch) {
    return false;
  }
  for (const [sp, ep] of Object.entries(sync.prefixEpochs || {})) {
    if (cacheKey.startsWith(sp) && (entry.prefixEpochs?.[sp] || 0) !== ep) {
      return false;
    }
  }
  return true;
}

/** Strips locked-notebook notes before caching notes overview data. */
export function sanitizeNotesSwr(data) {
  if (!data || typeof data !== 'object') return data;
  const out = { ...data };
  if (Array.isArray(data.notes)) {
    out.notes = data.notes.filter((n) => !n?.locked);
  }
  if (Array.isArray(data.notebooks)) {
    out.notebooks = data.notebooks.map((nb) =>
      nb?.locked ? { id: nb.id, name: nb.name, locked: true, count: Number(nb.count) || 0 } : nb
    );
  }
  return out;
}

function sanitizeForWrite(key, data) {
  if (key === 'notes:overview' || key.startsWith('notes:overview?')) {
    return sanitizeNotesSwr(data);
  }
  return data;
}

function evictLsLru(ls, keepKey) {
  /** @type {Array<{ k: string, u: number }>} */
  const items = [];
  for (const k of Object.keys(ls)) {
    if (!k.startsWith(SWR_STORAGE_PREFIX)) continue;
    if (k === keepKey) return;
    try {
      const parsed = JSON.parse(ls.getItem(k) || 'null');
      const u = Number(parsed?.u || parsed?.ts) || 0;
      items.push({ k, u });
    } catch {
      try {
        ls.removeItem(k);
      } catch {
        /* ignore */
      }
    }
  }
  if (items.length < MAX_SWR_LS_ENTRIES) return;
  items.sort((a, b) => a.u - b.u);
  const toRemove = items.length - MAX_SWR_LS_ENTRIES + 1;
  for (let i = 0; i < toRemove; i++) {
    try {
      ls.removeItem(items[i].k);
    } catch {
      /* ignore */
    }
  }
}

function writeToLs(storageKey, payload) {
  const ls = safeLs();
  if (!ls) return false;
  let serialized;
  try {
    serialized = JSON.stringify(payload);
  } catch {
    return false;
  }
  if (utf8Bytes(serialized) > MAX_SWR_ENTRY_BYTES) {
    try {
      ls.removeItem(storageKey);
    } catch {
      /* ignore */
    }
    return false;
  }
  try {
    evictLsLru(ls, storageKey);
    ls.setItem(storageKey, serialized);
    return true;
  } catch {
    try {
      const keys = Object.keys(ls)
        .filter((k) => k.startsWith(SWR_STORAGE_PREFIX))
        .map((k) => {
          try {
            const p = JSON.parse(ls.getItem(k) || 'null');
            return { k, u: Number(p?.u || p?.ts) || 0 };
          } catch {
            return { k, u: 0 };
          }
        })
        .sort((a, b) => a.u - b.u);
      const drop = Math.max(1, Math.ceil(keys.length / 2));
      for (let i = 0; i < drop; i++) ls.removeItem(keys[i].k);
      ls.setItem(storageKey, serialized);
      return true;
    } catch {
      return false;
    }
  }
}

safeExport(eventBusMod, 'KibotoEventBus')?.on?.('swr:invalidated', (/** @type {any} */ detail) => {
  if (!detail || detail.all) {
    _mem.clear();
    _warmAt.clear();
    _inflightWarms.clear();
    _localGlobalEpoch += 1;
    _localPrefixEpochs.clear();
    return;
  }
  const prefixes = Array.isArray(detail.prefixes) ? detail.prefixes : [];
  if (!prefixes.length) return;
  for (const p of prefixes) {
    _localPrefixEpochs.set(p, (_localPrefixEpochs.get(p) || 0) + 1);
  }
  _inflightWarms.clear();
  for (const mk of [..._mem.keys()]) {
    const sep = mk.indexOf('\0');
    const cacheKey = sep >= 0 ? mk.slice(sep + 1) : '';
    if (prefixes.some((p) => cacheKey.startsWith(p))) {
      _mem.delete(mk);
    }
  }
  for (const wk of [..._warmAt.keys()]) {
    const sep = wk.indexOf('\0');
    const appId = sep >= 0 ? wk.slice(sep + 1) : wk;
    if (prefixes.some((p) => appMatchesPrefix(appId, p))) {
      _warmAt.delete(wk);
    }
  }
});

/**
 * Synchronously reads a cached SWR snapshot if valid and within `maxAgeMs`.
 * Returns `{ data, ts, stale }` or `null`.
 * @param {string} key
 * @param {number} [maxAgeMs]
 * @param {{ memoryOnly?: boolean, sessionOnly?: boolean, freshMs?: number }} [opts]
 * @returns {{ data: any, ts: number, stale: boolean } | null}
 */
export function readSwr(key, maxAgeMs = DEFAULT_MAX_AGE_MS, opts = {}) {
  if (!key || !canUseSwr()) return null;
  const userKey = getSwrUserKey();
  const mk = memKey(userKey, key);
  const now = Date.now();
  const freshMs = Number(opts?.freshMs) > 0 ? Number(opts.freshMs) : 0;

  const memHit = _mem.get(mk);
  if (memHit) {
    if (!isMemEntryFresh(memHit, key)) {
      _mem.delete(mk);
    } else {
      const age = now - memHit.ts;
      if (maxAgeMs <= 0 || age > maxAgeMs) {
        _mem.delete(mk);
        if (canPersistSwr(userKey, key, opts)) {
          try {
            safeLs()?.removeItem(lsKey(userKey, key));
          } catch {
            /* ignore */
          }
        }
        return null;
      }
      return { data: memHit.data, ts: memHit.ts, stale: age >= freshMs };
    }
  }

  if (!canPersistSwr(userKey, key, opts)) return null;
  const ls = safeLs();
  if (!ls) return null;
  const sk = lsKey(userKey, key);
  let raw;
  try {
    raw = ls.getItem(sk);
  } catch {
    return null;
  }
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object' || typeof parsed.ts !== 'number') {
      ls.removeItem(sk);
      return null;
    }
    const age = now - parsed.ts;
    if (maxAgeMs <= 0 || age > maxAgeMs) {
      ls.removeItem(sk);
      return null;
    }
    const sync = swrSyncState();
    _mem.set(mk, {
      data: parsed.d,
      ts: parsed.ts,
      authEpoch: sync.authEpoch,
      mutationEpoch: sync.mutationEpoch,
      prefixEpochs: { ...(sync.prefixEpochs || {}) },
    });
    return { data: parsed.d, ts: parsed.ts, stale: age >= freshMs };
  } catch {
    try {
      ls.removeItem(sk);
    } catch {
      /* ignore */
    }
    return null;
  }
}

/**
 * Writes an SWR snapshot to memory and (unless `memoryOnly`/`sessionOnly` or no `userKey`) `localStorage`.
 * @param {string} key
 * @param {any} data
 * @param {{ memoryOnly?: boolean, sessionOnly?: boolean, guard?: any }} [opts]
 * @returns {boolean}
 */
export function writeSwr(key, data, opts = {}) {
  if (!key || data === undefined || !canUseSwr()) return false;
  if (opts?.guard && !isWriteGuardValid(key, opts.guard)) return false;
  const userKey = getSwrUserKey();
  const safeData = sanitizeForWrite(key, data);
  const now = Date.now();
  const sync = swrSyncState();
  _mem.set(memKey(userKey, key), {
    data: safeData,
    ts: now,
    authEpoch: sync.authEpoch,
    mutationEpoch: sync.mutationEpoch,
    prefixEpochs: { ...(sync.prefixEpochs || {}) },
  });
  if (!canPersistSwr(userKey, key, opts)) return true;
  return writeToLs(lsKey(userKey, key), { v: 1, ts: now, u: now, d: safeData });
}

/**
 * Removes a single SWR cache key from memory and `localStorage` for the active user.
 * @param {string} key
 */
export function deleteSwr(key) {
  if (!key) return;
  const userKey = getSwrUserKey();
  _mem.delete(memKey(userKey, key));
  if (!userKey) return;
  try {
    safeLs()?.removeItem(lsKey(userKey, key));
  } catch {
    /* ignore */
  }
}

/**
 * Invalidates all SWR keys starting with `prefix` in memory and `localStorage`.
 * @param {string} prefix
 */
export function invalidateSwrPrefix(prefix) {
  if (!prefix) return;
  _localPrefixEpochs.set(prefix, (_localPrefixEpochs.get(prefix) || 0) + 1);
  for (const mk of [..._mem.keys()]) {
    const sep = mk.indexOf('\0');
    const cacheKey = sep >= 0 ? mk.slice(sep + 1) : '';
    if (cacheKey.startsWith(prefix)) _mem.delete(mk);
  }
  for (const wk of [..._warmAt.keys()]) {
    const sep = wk.indexOf('\0');
    const appId = sep >= 0 ? wk.slice(sep + 1) : wk;
    if (appMatchesPrefix(appId, prefix)) _warmAt.delete(wk);
  }
  for (const wk of [..._inflightWarms.keys()]) {
    const sep = wk.indexOf('\0');
    const appId = sep >= 0 ? wk.slice(sep + 1) : wk;
    if (appMatchesPrefix(appId, prefix)) _inflightWarms.delete(wk);
  }
  const ls = safeLs();
  if (!ls) return;
  try {
    for (const k of Object.keys(ls)) {
      if (!k.startsWith(SWR_STORAGE_PREFIX)) continue;
      const rest = k.slice(SWR_STORAGE_PREFIX.length);
      const sep = rest.indexOf(':');
      const cacheKey = sep >= 0 ? rest.slice(sep + 1) : '';
      if (cacheKey.startsWith(prefix)) ls.removeItem(k);
    }
  } catch {
    /* ignore */
  }
}

/** Clears all SWR snapshots (memory + `localStorage`) and resets warmer cooldowns. */
export function clearAllSwr() {
  _mem.clear();
  _warmAt.clear();
  _inflightWarms.clear();
  _localGlobalEpoch += 1;
  _localPrefixEpochs.clear();
  const scrub = safeExport(apiMod, 'scrubSwrStorage');
  if (typeof scrub === 'function') {
    scrub(null);
    return;
  }
  const ls = safeLs();
  if (!ls) return;
  try {
    for (const k of Object.keys(ls)) {
      if (k.startsWith(SWR_STORAGE_PREFIX)) ls.removeItem(k);
    }
  } catch {
    /* ignore */
  }
}

/**
 * Fast structural equality check for JSON-like SWR snapshots so background revalidations can skip
 * redundant DOM rebuilds when data is unchanged.
 * @param {any} a
 * @param {any} b
 * @param {number} [depth]
 * @returns {boolean}
 */
export function isSwrSame(a, b, depth = 0) {
  if (Object.is(a, b)) return true;
  if (a == null || b == null || typeof a !== typeof b) return false;
  if (typeof a !== 'object') return false;
  if (depth > 24) {
    try {
      return JSON.stringify(a) === JSON.stringify(b);
    } catch {
      return false;
    }
  }
  const aArr = Array.isArray(a);
  if (aArr !== Array.isArray(b)) return false;
  if (aArr) {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) {
      if (!isSwrSame(a[i], b[i], depth + 1)) return false;
    }
    return true;
  }
  const keysA = Object.keys(a);
  const keysB = Object.keys(b);
  if (keysA.length !== keysB.length) return false;
  for (let i = 0; i < keysA.length; i++) {
    const k = keysA[i];
    if (!Object.prototype.hasOwnProperty.call(b, k)) return false;
    if (!isSwrSame(a[k], b[k], depth + 1)) return false;
  }
  return true;
}

/** Outer month + boundary-week envelope (-7d before month start, +14d after month end) for 42-day grids. */
export function calendarMonthRange(refDate = new Date()) {
  const y = refDate.getFullYear();
  const m = refDate.getMonth();
  const startDt = new Date(y, m, 1 - 7);
  const endDt = new Date(y, m + 1, 14);
  const fmt = (/** @type {Date} */ d) => {
    const pad = (/** @type {number} */ n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  };
  return [fmt(startDt), fmt(endDt)];
}

function userMaySeeAllActivity() {
  const u = activeUser();
  const scopes = u?.scopes;
  if (!Array.isArray(scopes)) return false;
  return scopes.includes('*') || scopes.includes('audit:read') || scopes.includes('activity:files');
}

/**
 * Built-in read-only, zero-disk-wake warmers for Kiboto apps.
 * Every endpoint called here reads DB/index/cached metadata only.
 * @type {Record<string, (write: (key: string, data: any, opts?: any) => boolean) => Promise<any>>}
 */
const BUILTIN_WARMERS = {
  videos: async (write) => {
    const data = await apiClient()?.get('/api/videos/home', { ttlMs: 15_000 });
    write('videos:home', data);
    return data;
  },
  photos: async (write) => {
    const [overview, months] = await Promise.all([
      apiClient()?.get('/api/photos/overview', { ttlMs: 15_000 }),
      apiClient()?.get('/api/photos/timeline/months', { ttlMs: 15_000 }),
    ]);
    write('photos:overview', overview);
    write('photos:months', months);
    const firstCount = Number(months?.months?.[0]?.count) || 0;
    if (firstCount > 0) {
      const limit = Math.min(300, firstCount);
      const tl = await apiClient()?.get(`/api/photos/timeline?offset=0&limit=${limit}&group=day`, { ttlMs: 15_000 });
      write('photos:timeline:0', tl);
    }
    return { overview, months };
  },
  notes: async (write) => {
    const data = await apiClient()?.get('/api/notes/overview', { ttlMs: 15_000 });
    write('notes:overview', sanitizeNotesSwr(data));
    return data;
  },
  contacts: async (write) => {
    const data = await apiClient()?.get('/api/contacts/overview', { ttlMs: 15_000 });
    write('contacts:overview', data);
    return data;
  },
  papers: async (write) => {
    const data = await apiClient()?.get('/api/papers?view=inbox&scope=all&expiring_days=90', { ttlMs: 15_000 });
    write('papers:list', data);
    return data;
  },
  docs: async (write) => {
    const [recent, status, engine] = await Promise.all([
      apiClient()?.get('/api/docs/recent', { ttlMs: 15_000 }),
      apiClient()
        ?.get('/api/docs/status', { ttlMs: 15_000 })
        .catch(() => null),
      apiClient()
        ?.get('/api/docs/engine', { ttlMs: 15_000 })
        .catch(() => null),
    ]);
    const data = { recent, status, engine };
    write('docs:home', data);
    return data;
  },
  calendar: async (write) => {
    const [start, end] = calendarMonthRange();
    const [overview, events, feeds] = await Promise.all([
      apiClient()?.get(`/api/calendar/overview?start=${start}&end=${end}`, { ttlMs: 15_000 }),
      apiClient()
        ?.get(`/api/calendar/events?start_date=${start}&end_date=${end}`, { ttlMs: 15_000 })
        .catch(() => null),
      apiClient()
        ?.get('/api/calendar/feeds', { ttlMs: 15_000 })
        .catch(() => null),
    ]);
    const bundle = { overview, events, feeds, start, end };
    write(`calendar:overview:${start}:${end}`, bundle);
    write('calendar:overview:default', bundle);
    return bundle;
  },
  vm: async (write) => {
    const [telemetry, vms] = await Promise.all([
      apiClient()
        ?.get('/api/vms/telemetry', { ttlMs: 10_000 })
        .catch(() => null),
      apiClient()?.get('/api/vms', { ttlMs: 10_000 }),
    ]);
    const data = { telemetry, vms };
    write('vm:dashboard', data);
    return data;
  },
  monitor: async (write) => {
    const data = await apiClient()?.get('/api/monitor/summary?sample_io=false', { ttlMs: 10_000 });
    write('monitor:summary', data);
    return data;
  },
  'security-hub': async (write) => {
    const data = await apiClient()?.get('/api/security-hub/summary', { ttlMs: 15_000 });
    write('security:summary', data);
    return data;
  },
  sync: async (write) => {
    const data = await apiClient()?.get('/api/sync-hub/overview', { ttlMs: 15_000 });
    write('sync:overview', data);
    return data;
  },
  terminal: async (write) => {
    const data = await apiClient()?.get('/api/terminal/targets', { ttlMs: 15_000 });
    write('terminal:targets', data);
    return data;
  },
  cameras: async (write) => {
    const data = await apiClient()?.get('/api/cameras', { ttlMs: 15_000 });
    write('cameras:state', data);
    return data;
  },
  myapps: async (write) => {
    const data = await apiClient()?.get('/api/apps/mine', { ttlMs: 15_000 });
    write('myapps:mine', data);
    return data;
  },
  activity: async (write) => {
    const since = Math.floor(Date.now() / 1000 - 7 * 86400);
    const mine = await apiClient()?.get(`/api/activity/mine?since=${since}&limit=50`, { ttlMs: 15_000 });
    write('activity:mine', mine);
    if (userMaySeeAllActivity()) {
      const all = await apiClient()
        ?.get(`/api/activity?since=${since}&limit=100`, { ttlMs: 15_000 })
        .catch(() => null);
      if (all) write('activity:all', all);
    }
    return mine;
  },
  jobs: async (write) => {
    const data = await apiClient()?.get('/api/jobs', { ttlMs: 10_000 });
    write('jobs:list', data);
    return data;
  },
  'drive-health': async (write) => {
    // Strictly omit ?refresh=1 so sleeping drives stay asleep.
    const [health, notes, retired] = await Promise.all([
      apiClient()?.get('/api/drives/health', { ttlMs: 15_000 }),
      apiClient()
        ?.get('/api/drives/notes', { ttlMs: 15_000 })
        .catch(() => null),
      apiClient()
        ?.get('/api/drives/retired', { ttlMs: 15_000 })
        .catch(() => null),
    ]);
    const data = { health, notes, retired };
    write('drives:health', data);
    return data;
  },
  containers: async (write) => {
    const [containers, status] = await Promise.all([
      apiClient()?.get('/api/docker/containers', { ttlMs: 10_000 }),
      apiClient()
        ?.get('/api/docker/status', { ttlMs: 5000 })
        .catch(() => null),
    ]);
    const data = { containers, status };
    write('containers:list', data);
    return data;
  },
  boxes: async (write) => {
    const data = await apiClient()?.get('/api/boxes', { ttlMs: 15_000 });
    write('boxes:list', data);
    return data;
  },
  netboot: async (write) => {
    const data = await apiClient()?.get('/api/netboot?service=0', { ttlMs: 15_000 });
    write('netboot:status', data);
    return data;
  },
  console: async (write) => {
    const data = await apiClient()?.get('/api/screen', { ttlMs: 15_000 });
    write('front:screen', data);
    return data;
  },
  netmap: async (write) => {
    const data = await apiClient()?.get('/api/docker/networks/topology', { ttlMs: 15_000 });
    write('apps:netmap', data);
    return data;
  },
  'drives/damaged': async (write) => {
    const data = await apiClient()?.get('/api/storage/damaged-files/list', { ttlMs: 15_000 });
    write('drives:damaged', data);
    return data;
  },
  fm: async (write) => {
    // Strictly index/memory-backed endpoints only (never /api/browse which can touch pool paths).
    const [roots, recent] = await Promise.all([
      apiClient()
        ?.get('/api/fs/roots', { ttlMs: 15_000 })
        .catch(() => null),
      apiClient()
        ?.get('/api/fs/recent?limit=8', { ttlMs: 15_000 })
        .catch(() => null),
    ]);
    if (recent) write('fm:recent', recent.items || []);
    return { roots, recent };
  },
};

/**
 * Registers a custom read-only warmer callback for an app ID.
 * @param {string} appId
 * @param {() => Promise<any>} fn
 */
export function registerAppWarm(appId, fn) {
  if (!appId || typeof fn !== 'function') return;
  _customWarmers.set(appId, fn);
}

/**
 * Runs (and optionally registers) an app's read-only data warmer, throttled per-app by
 * `WARM_COOLDOWN_MS` and gated on active auth + route permissions.
 * @param {string} appId
 * @param {(() => Promise<any>) | { force?: boolean } | null} [warmFnOrOpts]
 * @param {{ force?: boolean }} [maybeOpts]
 * @returns {Promise<boolean>}
 */
export function warmAppData(appId, warmFnOrOpts = null, maybeOpts = {}) {
  if (!appId) return Promise.resolve(false);
  let opts = maybeOpts || {};
  if (typeof warmFnOrOpts === 'function') {
    registerAppWarm(appId, warmFnOrOpts);
  } else if (warmFnOrOpts && typeof warmFnOrOpts === 'object') {
    opts = warmFnOrOpts;
  }

  if (!canUseSwr()) return Promise.resolve(false);
  const user = activeUser();
  if (!user) return Promise.resolve(false);
  const route = APP_ROUTES[appId];
  if (route && !canOpenRoute(route, user)) return Promise.resolve(false);

  const fn = _customWarmers.get(appId) || BUILTIN_WARMERS[appId];
  if (typeof fn !== 'function') return Promise.resolve(false);

  const guard = captureSwrGuard();
  const wk = `${guard.userKey}\0${appId}`;
  const now = Date.now();
  const prev = _warmAt.get(wk) || 0;
  if (!opts.force && prev > 0 && now - prev < WARM_COOLDOWN_MS) {
    return Promise.resolve(false);
  }
  const existing = _inflightWarms.get(wk);
  if (existing) return existing;

  const writeSafe = (/** @type {string} */ key, /** @type {any} */ data, /** @type {any} */ writeOpts = {}) =>
    writeSwr(key, data, { ...writeOpts, guard });

  _warmAt.set(wk, now);
  const p = Promise.resolve()
    .then(() => fn(writeSafe))
    .then(() => {
      if (!isWriteGuardValid('', guard)) {
        if (_warmAt.get(wk) === now) _warmAt.delete(wk);
        return false;
      }
      return true;
    })
    .catch(() => {
      if (_warmAt.get(wk) === now) _warmAt.delete(wk);
      return false;
    })
    .finally(() => {
      if (_inflightWarms.get(wk) === p) _inflightWarms.delete(wk);
    });
  _inflightWarms.set(wk, p);
  return p;
}

export const warmApp = warmAppData;

export function _resetSwrForTesting() {
  _mem.clear();
  _warmAt.clear();
  _inflightWarms.clear();
  _customWarmers.clear();
  _localGlobalEpoch = 0;
  _localPrefixEpochs.clear();
  safeExport(apiMod, '_resetSwrSyncForTesting')?.();
}
