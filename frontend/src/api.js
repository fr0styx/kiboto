/**
 * Kiboto Centralized API Client
 * Handles session tokens, HTTP requests, 401 handling, and response parsing.
 */
import { KibotoEventBus } from './event-bus.js';
import { reportOffline, reportOnline } from './connection.js';
import { explainErrorSync } from './error-details.js';

let _errorTextMod = null;
function loadErrorExplainer() {
  _errorTextMod ||= import('./error-text.js').then(
    (m) => m.explain,
    () => {
      _errorTextMod = null;
      return explainErrorSync;
    }
  );
  return _errorTextMod;
}
import { noteServerDate } from './signed-url.js';
import { noteServerBuild } from './stale-build.js';

// Defaults (FE-16): reads give up after 15 s, writes after 5 minutes; uploads and streams
// have no limit. Pass { timeout: ms } (0 = none) to change it for one call.
export const READ_TIMEOUT_MS = 15000;
export const WRITE_TIMEOUT_MS = 300000; // image pulls and pool creation can take minutes
const REAUTH_WAIT_MS = 10 * 60 * 1000;
let _sessionUser = () => null;

/** Lets api.js know who is signed in, so a retried write never runs as someone else. */
export function setSessionUserProvider(fn) {
  _sessionUser = typeof fn === 'function' ? fn : () => null;
}

function waitForSignIn(ms) {
  return new Promise((resolve) => {
    let done = false;
    const off = KibotoEventBus.on ? KibotoEventBus.on('auth:login', () => finish(true)) : null;
    const timer = setTimeout(() => finish(false), ms);
    function finish(ok) {
      if (done) return;
      done = true;
      clearTimeout(timer);
      if (typeof off === 'function') off();
      else if (KibotoEventBus.off) KibotoEventBus.off('auth:login', finish);
      resolve(ok);
    }
  });
}

// The web UI's session lives only in the HttpOnly cookie the server sets at login, so
// page scripts (and any injected script) never see it (FE-05). localStorage keeps just a
// "signed in" hint for the first paint. Only the on-device LCD renderer holds a token,
// in memory, sent as a Bearer header.
const LEGACY_TOKEN_KEY = 'kiboto_token';
const SESSION_HINT_KEY = 'kiboto_signed_in';
// The page key (ADR 0025): the sign-in answer's second secret, sent with every call beside the
// cookie. Browsers send the cookie to every port of this address; this storage stays with this one.
const PAGE_KEY_KEY = 'kiboto_page_key'; // signed-url.js reads it there too
export const PAGE_KEY_HEADER = 'X-Kiboto-Page';
// a copy for the service worker (files shared from the phone's share sheet), which can't read localStorage
const PAGE_KEY_CACHE = 'kiboto-page-key';
const PAGE_KEY_URL = '/__kiboto_page_key';

export function keepPageKeyForWorker(key, store = typeof caches !== 'undefined' ? caches : null) {
  if (!key) {
    try {
      globalThis.navigator?.serviceWorker?.controller?.postMessage({ type: 'kiboto:forget-start' });
    } catch {
      /* ignore when service worker is unavailable */
    }
  }
  if (!store) return Promise.resolve(false);
  return store
    .open(PAGE_KEY_CACHE)
    .then(async (c) => {
      if (key) await c.put(PAGE_KEY_URL, new Response(key));
      else await Promise.all([c.delete(PAGE_KEY_URL), store.delete('kiboto-start-v1')]); // signed out: the kept start page goes too (sw.js)
    })
    .then(
      () => true,
      () => false
    );
}
let _memoryToken = null;
// Bumped at every sign-in: a 401 for a request sent before it is stale and must not sign the user out.
let _authEpoch = 0;
/** @type {Promise<void> | null} */
let _signInAgain = null; // see auth.whileSigningInAgain

// The GET + ETag caches. Declared before `auth`: setToken clears them, and the LCD token below is
// adopted while this module is still loading.
const _inflightGets = new Map();
const _getCache = new Map();
/** @type {Map<string, { etag: string, data: any }>} */
const _etagCache = new Map();
/** @type {Map<string, number>} */
const _domainEpoch = new Map();
const _MAX_GET_CACHE = 128;
const _MAX_ETAG_CACHE = 64;
let _cacheEpoch = 0;

// Synchronous SWR localStorage scrubber & mutation-epoch tracker (kept here so auth/mutation
// invalidation works even before lazy app-swr.js loads, without adding app-swr.js to boot-core).
const SWR_STORAGE_PREFIX = 'kiboto_swr_v1:'; // gitleaks:allow (a storage key name)
let _swrAuthEpoch = 0;
let _swrMutationEpoch = 0;
let _swrOwnerRevoked = false;
/** @type {Map<string, number>} */
const _swrPrefixEpoch = new Map();
/** @type {string | null} */
let _lastSwrOwner = null;

/** @type {Record<string, string[]>} */
const _API_TO_SWR_PREFIXES = {
  '/api/auth/': ['activity:', 'security:'],
  '/api/videos': ['videos:'],
  '/api/photos': ['photos:'],
  '/api/media': ['videos:', 'photos:', 'kib:'],
  '/api/notes': ['notes:'],
  '/api/contacts': ['contacts:'],
  '/api/papers': ['papers:'],
  '/api/docs': ['docs:'],
  '/api/calendar': ['calendar:'],
  '/api/vms': ['vm:'],
  '/api/monitor': ['monitor:'],
  '/api/history': ['monitor:'],
  '/api/samba': ['monitor:'],
  '/api/security-hub': ['security:'],
  '/api/sync-hub': ['sync:'],
  '/api/desktop-sync': ['sync:'],
  '/api/terminal': ['terminal:'],
  '/api/cameras': ['cameras:'],
  '/api/apps': ['myapps:', 'containers:', 'apps:'],
  '/api/docker': ['myapps:', 'containers:', 'apps:'],
  '/api/catalog': ['containers:', 'apps:'],
  '/api/family-signin': ['containers:', 'myapps:', 'apps:'],
  '/api/activity': ['activity:'],
  '/api/jobs': ['jobs:'],
  '/api/drives': ['drives:', 'drive-health:'],
  '/api/drive-health': ['drives:', 'drive-health:'],
  '/api/disk': ['drives:', 'drive-health:'],
  '/api/storage': ['drives:', 'drive-health:', 'monitor:', 'fm:', 'sync:', 'security:'],
  '/api/pools': ['drives:', 'drive-health:', 'fm:'],
  '/api/shares': ['fm:', 'sync:', 'security:'],
  '/api/zfs': ['drives:', 'drive-health:', 'fm:'],
  '/api/remotes': ['fm:', 'sync:'],
  '/api/cloud': ['fm:', 'sync:'],
  '/api/ai': ['kib:'],
  '/api/kib': ['kib:'],
  '/api/screen': ['front:'],
  '/api/lcd': ['front:'],
  '/api/lcd/page': ['front:'],
  '/api/lcd_status': ['front:'],
  '/api/boxes': ['boxes:'],
  '/api/netboot': ['netboot:'],
  '/api/fs': ['fm:', 'docs:', 'videos:', 'photos:', 'jobs:', 'kib:'],
  '/api/browse': ['fm:'],
};

/** @param {string | string[]} apiPrefixes */
function _swrPrefixesForApi(apiPrefixes) {
  const list = Array.isArray(apiPrefixes) ? apiPrefixes : [apiPrefixes];
  /** @type {Set<string>} */
  const out = new Set();
  for (const raw of list) {
    if (!raw || typeof raw !== 'string') continue;
    const path = raw.split('?')[0];
    const norm = path.startsWith('/api/v1/') ? `/api/${path.slice(8)}` : path;
    const mapped = _API_TO_SWR_PREFIXES[norm] || _API_TO_SWR_PREFIXES[_apiDomainOf(norm)];
    if (mapped) {
      for (const p of mapped) out.add(p);
    } else if (norm.startsWith('/api/')) {
      const seg = norm.slice(5).split('/')[0];
      if (seg) out.add(`${seg}:`);
    }
  }
  return [...out];
}

export function getSwrSyncState() {
  return {
    authEpoch: _swrAuthEpoch,
    mutationEpoch: _swrMutationEpoch,
    ownerRevoked: _swrOwnerRevoked,
    prefixEpochs: Object.fromEntries(_swrPrefixEpoch),
  };
}

export function _resetSwrSyncForTesting() {
  _swrOwnerRevoked = false;
  _lastSwrOwner = null;
}

/**
 * Synchronously scrubs persisted SWR entries from localStorage and advances SWR epochs.
 * Pass `null` to wipe all `kiboto_swr_v1:*` keys (auth/system reset) or API prefix strings to
 * scrub only matching domains.
 * @param {string | string[] | null} [apiPrefixes]
 */
export function scrubSwrStorage(apiPrefixes = null) {
  if (apiPrefixes === null || (Array.isArray(apiPrefixes) && !apiPrefixes.length)) {
    _swrAuthEpoch += 1;
    _swrMutationEpoch += 1;
    _swrPrefixEpoch.clear();
    _ls((ls) => {
      for (const k of Object.keys(ls)) {
        if (k.startsWith(SWR_STORAGE_PREFIX)) ls.removeItem(k);
      }
    });
    KibotoEventBus.emit?.('swr:invalidated', { all: true, prefixes: null });
    return;
  }
  const swrPrefixes = _swrPrefixesForApi(apiPrefixes);
  if (!swrPrefixes.length) return;
  for (const sp of swrPrefixes) {
    _swrPrefixEpoch.set(sp, (_swrPrefixEpoch.get(sp) || 0) + 1);
  }
  _ls((ls) => {
    for (const k of Object.keys(ls)) {
      if (!k.startsWith(SWR_STORAGE_PREFIX)) continue;
      const rest = k.slice(SWR_STORAGE_PREFIX.length);
      const sep = rest.indexOf(':');
      const cacheKey = sep >= 0 ? rest.slice(sep + 1) : '';
      if (swrPrefixes.some((sp) => cacheKey.startsWith(sp))) {
        ls.removeItem(k);
      }
    }
  });
  KibotoEventBus.emit?.('swr:invalidated', { all: false, prefixes: swrPrefixes });
}

for (const _swrAuthEv of ['auth:logout', 'auth:locked', 'auth:session-locked', 'auth:required']) {
  KibotoEventBus.on?.(_swrAuthEv, () => {
    _swrOwnerRevoked = true;
    scrubSwrStorage(null);
  });
}
KibotoEventBus.on?.('session:user', (/** @type {any} */ user) => {
  if (user?.id == null || String(user.id).trim() === '') return;
  const uid = encodeURIComponent(String(user.id).trim());
  _swrOwnerRevoked = false;
  if (_lastSwrOwner !== null && _lastSwrOwner !== uid) {
    scrubSwrStorage(null);
  } else {
    const keepPrefix = `${SWR_STORAGE_PREFIX}${uid}:`;
    _ls((ls) => {
      for (const k of Object.keys(ls)) {
        if (k.startsWith(SWR_STORAGE_PREFIX) && !k.startsWith(keepPrefix)) {
          ls.removeItem(k);
        }
      }
    });
  }
  _lastSwrOwner = uid;
});

/** Top-level API domain key for cache scoping (e.g. "/api/v1/auth/me" -> "/api/auth"). */
function _apiDomainOf(url) {
  const path = String(url || '').split('?')[0];
  const norm = path.startsWith('/api/v1/') ? `/api/${path.slice(8)}` : path;
  const m = norm.match(/^(\/api\/[^/]+)/);
  return m ? m[1] : norm;
}

/** Expand a prefix to cover both `/api/...` and `/api/v1/...` aliases. */
function _expandPrefixes(prefix) {
  const list = Array.isArray(prefix) ? prefix : [prefix];
  /** @type {string[]} */
  const out = [];
  for (const raw of list) {
    if (!raw || typeof raw !== 'string') continue;
    out.push(raw);
    if (raw.startsWith('/api/v1/')) out.push(`/api/${raw.slice(8)}`);
    else if (raw.startsWith('/api/')) out.push(`/api/v1/${raw.slice(5)}`);
  }
  return out;
}

/**
 * Determine which GET cache prefixes a mutation URL should invalidate.
 * Returns `null` for a full cache wipe, `[]` for watch/telemetry-only writes, or prefix strings.
 * @param {string} url
 * @returns {string[] | null}
 */
function _mutationInvalidationPrefixes(url) {
  const path = String(url || '').split('?')[0];
  const norm = path.startsWith('/api/v1/') ? `/api/${path.slice(8)}` : path;
  const isDom = (/** @type {string} */ base) => norm === base || norm.startsWith(`${base}/`);
  if (norm === '/api/fs/live/watch' || norm === '/api/fs/live/unwatch' || norm === '/api/csp-report') {
    return [];
  }
  if (
    norm === '/api/auth/login' ||
    norm === '/api/auth/logout' ||
    norm === '/api/auth/box-pass' ||
    isDom('/api/system') ||
    isDom('/api/settings') ||
    isDom('/api/users')
  ) {
    return null;
  }
  if (isDom('/api/auth')) {
    return ['/api/auth/'];
  }
  if (norm === '/api/media/progress' || norm === '/api/videos/progress') {
    return ['/api/media', '/api/videos'];
  }
  if (isDom('/api/media') || isDom('/api/videos') || isDom('/api/photos')) {
    return ['/api/media', '/api/videos', '/api/photos', '/api/jobs'];
  }
  if (isDom('/api/fs')) {
    return ['/api/fs', '/api/browse', '/api/media', '/api/photos', '/api/jobs'];
  }
  if (isDom('/api/docker') || isDom('/api/apps') || isDom('/api/catalog')) {
    return ['/api/docker', '/api/apps', '/api/catalog', '/api/jobs'];
  }
  if (isDom('/api/family-signin')) {
    return ['/api/family-signin', '/api/docker'];
  }
  if (
    isDom('/api/storage') ||
    isDom('/api/pools') ||
    isDom('/api/shares') ||
    isDom('/api/zfs') ||
    isDom('/api/remotes') ||
    isDom('/api/cloud')
  ) {
    return [
      '/api/browse',
      '/api/fs/roots',
      '/api/storage',
      '/api/pools',
      '/api/shares',
      '/api/zfs',
      '/api/remotes',
      '/api/cloud',
      '/api/jobs',
    ];
  }
  if (isDom('/api/sync-hub')) {
    return ['/api/sync-hub', '/api/jobs'];
  }
  if (isDom('/api/vms') || isDom('/api/backup') || isDom('/api/ai') || isDom('/api/kib')) {
    return [_apiDomainOf(norm), '/api/jobs'];
  }
  if (norm.startsWith('/api/')) {
    return [_apiDomainOf(norm)];
  }
  return null;
}

function _bumpCacheEpoch(clearInflight = false) {
  _cacheEpoch += 1;
  _getCache.clear();
  _etagCache.clear();
  _domainEpoch.clear();
  if (clearInflight) _inflightGets.clear();
}

function _etagPut(url, etag, data) {
  _etagCache.delete(url);
  if (_etagCache.size >= _MAX_ETAG_CACHE) {
    const oldest = _etagCache.keys().next().value;
    if (oldest !== undefined) _etagCache.delete(oldest);
  }
  _etagCache.set(url, { etag, data });
}

function _ls(fn) {
  try {
    return fn(window.localStorage);
  } catch (e) {
    return null;
  }
}

_ls((ls) => {
  if (ls.getItem(LEGACY_TOKEN_KEY)) {
    ls.removeItem(LEGACY_TOKEN_KEY);
    ls.setItem(SESSION_HINT_KEY, '1');
  }
});

// The widgets' last numbers, kept in this tab for a refresh (widgets.js): gone at every sign-in, sign-out
// and expired session, so no one sees another account's numbers, a child's included
const NUMBERS_PREFIX = 'kiboto_last_numbers:'; // gitleaks:allow (a storage key name)
export function forgetNumbers(store = globalThis.sessionStorage) {
  try {
    for (const k of Object.keys(store)) if (k.startsWith(NUMBERS_PREFIX)) store.removeItem(k);
  } catch {
    /* no session storage: nothing kept */
  }
}

export const auth = {
  /**
   * A password change signs this browser out, and the page signs in again at once. What the page asks
   * in between fails quietly, instead of putting the sign-in page over the work; a change is sent once
   * more afterwards. The work's own calls that change the session say `signsIn: true`.
   * @param {() => Promise<any>} work
   */
  whileSigningInAgain: async (work) => {
    /** @type {() => void} */
    let done = () => {};
    const mine = new Promise((resolve) => (done = () => resolve(undefined)));
    _signInAgain = mine;
    try {
      return await work();
    } finally {
      if (_signInAgain === mine) _signInAgain = null;
      done();
    }
  },
  getToken: () => _memoryToken,
  setToken: (token, { memory = false, pageKey = '' } = {}) => {
    _authEpoch += 1;
    if (_lastSwrOwner !== null) _swrOwnerRevoked = true;
    if (memory) _memoryToken = token;
    if (pageKey) {
      _ls((ls) => ls.setItem(PAGE_KEY_KEY, pageKey));
      keepPageKeyForWorker(pageKey);
    }
    _ls((ls) => ls.setItem(SESSION_HINT_KEY, '1'));
    _bumpCacheEpoch(true);
    forgetNumbers();
    scrubSwrStorage(null);
  },
  clearToken: () => {
    // Only the cache is dropped here, not the sign-in epoch or kiboto_tab_session_v3:
    // transient 401s must preserve open window state and unsaved drafts until explicit logout or user switch.
    _memoryToken = null;
    _swrOwnerRevoked = true;
    _bumpCacheEpoch(true);
    _ls((ls) => {
      ls.removeItem(SESSION_HINT_KEY);
      ls.removeItem(LEGACY_TOKEN_KEY);
      ls.removeItem(PAGE_KEY_KEY);
    });
    keepPageKeyForWorker('');
    forgetNumbers();
    scrubSwrStorage(null);
  },
  getPageKey: () => _ls((ls) => ls.getItem(PAGE_KEY_KEY)) || '',
  hasToken: () => !!_memoryToken || _ls((ls) => ls.getItem(SESSION_HINT_KEY) === '1') === true,
};

// The on-device LCD renderer (headless Chromium) authenticates with an
// internal token passed as ?lcd_token=. Adopt it before any request is made
// and remove it from the visible URL.
(() => {
  try {
    const params = new URLSearchParams(window.location.search);
    const lcdToken = params.get('lcd_token');
    if (lcdToken) {
      auth.setToken(lcdToken, { memory: true });
      params.delete('lcd_token');
      const qs = params.toString();
      history.replaceState(null, '', window.location.pathname + (qs ? `?${qs}` : '') + window.location.hash);
    }
  } catch (e) {
    /* non-browser context */
  }
})();

/** The page key header for a call made without api.request (a raw fetch, an upload). */
export function pageHeaders() {
  const key = auth.getPageKey();
  return key ? { [PAGE_KEY_HEADER]: key } : {};
}

// After single sign-on the server sends the page key in the URL fragment, which never leaves the
// browser: keep it and take it out of the address bar.
export function adoptPageKeyFromUrl(win = typeof window !== 'undefined' ? window : null) {
  try {
    const m = /(?:^#|&)kiboto-page=([A-Za-z0-9]+)/.exec(win.location.hash || '');
    if (!m) return false;
    _ls((ls) => ls.setItem(PAGE_KEY_KEY, m[1]));
    keepPageKeyForWorker(m[1]);
    let rest = win.location.hash.replace(m[0], '').replace(/^&/, '');
    if (rest && !rest.startsWith('#')) rest = `#${rest}`;
    win.history.replaceState(null, '', win.location.pathname + win.location.search + rest);
    return true;
  } catch (e) {
    return false;
  }
}
adoptPageKeyFromUrl();

/**
 * Error thrown for non-2xx responses. The backend answers with
 * {error, detail, code}; `message` is the human-readable `detail`.
 */
export class ApiError extends Error {
  constructor(message, { status = 0, error = 'error', body = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.error = error;
    this.body = body;
  }

  static async from(res) {
    let body = null;
    try {
      body = await res.json();
    } catch (e) {
      /* non-JSON body */
    }
    await loadErrorExplainer();
    return ApiError.fromBody(res.status, body, res.statusText);
  }

  /** The same from an answer whose body was read already (sign-in, the people page: OS9-UI-6, -18). */
  static fromBody(status, body, statusText = '') {
    const detail =
      body && typeof body.detail === 'string' && body.detail.trim()
        ? body.detail.trim()
        : statusText
          ? `HTTP ${status}: ${statusText}`
          : `Request failed (HTTP ${status})`;
    const error = (body && body.error) || 'error';
    // UX-14: what happened (the server's words) and what to do next
    const withCode = body && typeof body === 'object' ? { code: status, ...body } : { code: status };
    return new ApiError(explainErrorSync(detail, error, withCode), { status, error, body });
  }
}

// Destructive-action standard: the server answers 428 "confirmation_required" until the
// request carries a single-use X-Confirm-Token. Callers that already asked the user pass
// { confirmed: true }; otherwise the registered handler (the app's confirm dialog) asks first.
let _confirmationHandler = null;

export function setConfirmationHandler(fn) {
  _confirmationHandler = typeof fn === 'function' ? fn : null;
}

// Another person's private folder (FM-25a): the server answers 403 "private_folder_password" until
// an administrator gives their own password (POST /api/auth/private-folder-pass); the registered
// handler asks for it and says whether the folder is open now, and the request is sent once more.
// A session opened from another box (ADR 0030) is answered 403 "box_session_confirm" the same way.
let _privateFolderHandler = null;

export function setPrivateFolderHandler(fn) {
  _privateFolderHandler = typeof fn === 'function' ? fn : null;
}

async function _privateFolderRetry(res, endpoint, options) {
  if (!_privateFolderHandler) return null;
  let info;
  try {
    info = await res.clone().json();
  } catch (e) {
    return null;
  }
  if (!/^(private_folder_password|box_session_confirm)$/.test(info?.error)) return null;
  if (!(await _privateFolderHandler(info))) return null;
  return request(endpoint, { ...options, _privateRetry: true });
}

async function _askToConfirm(info) {
  if (_confirmationHandler) return Boolean(await _confirmationHandler(info));
  if (typeof window !== 'undefined' && typeof window.confirm === 'function') {
    return window.confirm(`${info.summary || 'This action cannot be undone'}?`);
  }
  return false;
}

/** The server refused the cookie without this page's key: the page must sign in again. */
async function _pageKeyRefused(res) {
  try {
    const body = await res.clone().json();
    return Boolean(body && body.error === 'page_key_missing');
  } catch (e) {
    return false;
  }
}

/**
 * @param {string} endpoint
 * @param {{ method?: string, headers?: Record<string, string>, body?: any, signal?: AbortSignal, timeout?: number,
 *   confirmed?: boolean, onConfirmed?: () => void, _confirmRetry?: boolean, _reauthRetry?: boolean, _privateRetry?: boolean,
 *   [key: string]: any }} [options]
 */
async function request(endpoint, options = {}) {
  if (typeof endpoint !== 'string' || !endpoint.startsWith('/') || endpoint.startsWith('//')) {
    throw new ApiError('Invalid API endpoint.', { status: 0, error: 'invalid_endpoint' });
  }
  const url = endpoint;
  const config = { ...options };
  delete config.confirmed;
  delete config._confirmRetry;
  delete config._reauthRetry;
  delete config.signsIn;
  delete config.timeout;
  config.headers = { ...options.headers };
  const method = String(options.method || 'GET').toUpperCase();
  const userAtSend = _sessionUser();

  const sentInEpoch = _authEpoch;
  const signInAtSend = _signInAgain;
  const token = auth.getToken();
  if (token && !config.headers['Authorization']) {
    config.headers['Authorization'] = `Bearer ${token}`;
  }
  Object.assign(config.headers, pageHeaders());

  const isBinary =
    (typeof FormData !== 'undefined' && config.body instanceof FormData) ||
    (typeof Blob !== 'undefined' && config.body instanceof Blob);
  if (config.body && typeof config.body === 'object' && !isBinary) {
    if (!config.headers['Content-Type']) {
      config.headers['Content-Type'] = 'application/json';
    }
    config.body = JSON.stringify(config.body);
  }

  const isStream = String(config.headers.Accept || config.headers.accept || '').includes('text/event-stream');
  const timeoutMs =
    options.timeout !== undefined
      ? options.timeout
      : isBinary || isStream
        ? 0
        : method === 'GET'
          ? READ_TIMEOUT_MS
          : WRITE_TIMEOUT_MS;
  let timer = null;
  let timedOut = false;
  if (timeoutMs > 0 && typeof AbortController !== 'undefined') {
    const ctrl = new AbortController();
    const outer = config.signal;
    if (outer) {
      if (outer.aborted) ctrl.abort();
      else outer.addEventListener('abort', () => ctrl.abort(), { once: true });
    }
    timer = setTimeout(() => {
      timedOut = true;
      ctrl.abort();
    }, timeoutMs);
    config.signal = ctrl.signal;
  }

  const isMutation = method !== 'GET' && method !== 'HEAD';
  if (isMutation) _invalidateForMutation(url);

  let res;
  try {
    res = await window.fetch(url, config);
    if (isMutation) _invalidateForMutation(url);
  } catch (netErr) {
    if (timedOut) {
      const explain = await loadErrorExplainer();
      throw new ApiError(explain(`The server did not answer within ${Math.round(timeoutMs / 1000)} s.`, 'timeout'), {
        status: 0,
        error: 'timeout',
      });
    }
    if (netErr && netErr.name !== 'AbortError') reportOffline();
    throw netErr;
  } finally {
    if (timer) clearTimeout(timer);
  }
  reportOnline();
  noteServerDate(res.headers?.get?.('date'));
  noteServerBuild(res.headers?.get?.('x-kiboto-build'));

  if (res.status === 401) {
    const own = options.signsIn || url.includes('/auth/login'); // part of that sign-in: it can't wait for it
    const signIn = own ? null : _signInAgain || signInAtSend;
    if (signIn && isMutation && !options._reauthRetry) {
      await signIn; // the change goes again with the new session
      const who = _sessionUser();
      if (sentInEpoch !== _authEpoch && (!userAtSend || !who || who === userAtSend)) {
        return request(endpoint, { ...options, _reauthRetry: true });
      }
    }
    if ((_signInAgain && !own) || sentInEpoch !== _authEpoch) {
      // Sent before the latest sign-in: the new session is fine. Or that sign-in is under way.
      throw new ApiError('Unauthorized', { status: 401, error: 'unauthorized' });
    }
  }
  if (res.status === 401 || (res.status === 403 && (await _pageKeyRefused(res)))) {
    const isLcd =
      typeof window !== 'undefined' &&
      (window.location.search.includes('mode=lcd') ||
        (typeof document !== 'undefined' && document.body && document.body.classList.contains('lcd-direct')));
    if (!isLcd) {
      auth.clearToken();
      document.documentElement.classList.remove('has-auth-session');
      document.documentElement.classList.add('auth-required');
      KibotoEventBus.emit('auth:required', { url });
      const overlay = document.getElementById('login-overlay');
      if (overlay) {
        overlay.style.removeProperty('opacity');
        overlay.style.display = 'flex';
      }
      const dock = document.getElementById('os-dock-container');
      if (dock) dock.style.display = 'none';
      // A change the user made isn't lost: after they sign in again (as the same
      // person) it is sent once more. Reads just fail; the UI reloads them.
      if (method !== 'GET' && method !== 'HEAD' && !options._reauthRetry && (await waitForSignIn(REAUTH_WAIT_MS))) {
        const who = _sessionUser();
        if (!userAtSend || !who || who === userAtSend) {
          return request(endpoint, { ...options, _reauthRetry: true });
        }
      }
    }
    throw new ApiError('Unauthorized', { status: 401, error: 'unauthorized' });
  }

  if (res.status === 423 && res.headers?.get?.('X-Session-Locked') === '1') {
    // the desktop was locked on this session (in this tab or another): the lock screen shows here too
    KibotoEventBus.emit('auth:session-locked', { url });
  }

  if (res.status === 403) {
    if (!options._privateRetry) {
      const again = await _privateFolderRetry(res, endpoint, options);
      if (again) return again;
    }
    invalidateGetCache([_apiDomainOf(url)]);
    scrubSwrStorage([url]);
  }

  if (res.status === 428 && !options._confirmRetry) {
    let info;
    try {
      info = await res.clone().json();
    } catch (e) {
      info = null;
    }
    if (info && info.error === 'confirmation_required') {
      const ok = options.confirmed === true || (await _askToConfirm(info));
      if (!ok) throw new ApiError('Cancelled', { status: 428, error: 'cancelled' });
      options.onConfirmed?.();
      const tokenRes = await window.fetch('/api/confirmations', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...pageHeaders(),
        },
        body: JSON.stringify({ action: info.action, target: info.target || '' }),
      });
      if (!tokenRes.ok) throw await ApiError.from(tokenRes);
      const { token: confirmToken } = await tokenRes.json();
      return request(endpoint, {
        ...options,
        _confirmRetry: true,
        headers: { ...options.headers, 'X-Confirm-Token': confirmToken },
      });
    }
  }

  return res;
}

/**
 * Invalidate GET and ETag caches. With no prefix, clears everything and bumps the global epoch.
 * With a prefix (or array of prefixes), removes only matching entries and bumps only their domain
 * epoch so unrelated cached GETs remain warm.
 * @param {string | string[]} [prefix]
 */
function invalidateGetCache(prefix = '') {
  if (!prefix || (Array.isArray(prefix) && !prefix.length)) {
    _bumpCacheEpoch(false);
    return;
  }
  const prefixes = _expandPrefixes(prefix);
  if (!prefixes.length) return;
  for (const p of prefixes) {
    const dom = _apiDomainOf(p);
    _domainEpoch.set(dom, (_domainEpoch.get(dom) || 0) + 1);
  }
  const matches = (/** @type {string} */ k) => prefixes.some((p) => k.startsWith(p));
  for (const k of _getCache.keys()) {
    if (matches(k)) _getCache.delete(k);
  }
  for (const k of _etagCache.keys()) {
    if (matches(k)) _etagCache.delete(k);
  }
  for (const k of _inflightGets.keys()) {
    if (matches(k)) _inflightGets.delete(k);
  }
}

function _invalidateForMutation(url) {
  const prefixes = _mutationInvalidationPrefixes(url);
  if (prefixes === null) {
    _bumpCacheEpoch(false);
    scrubSwrStorage(null);
  } else if (prefixes.length) {
    invalidateGetCache(prefixes);
    scrubSwrStorage(prefixes);
  }
}

export const api = {
  request,
  invalidateCache: invalidateGetCache,
  async get(url, options = {}) {
    const { ttlMs = 0, dedupe = true, ...fetchOpts } = /** @type {any} */ (options || {});
    const canDedupe = dedupe && !fetchOpts.signal && !fetchOpts.headers && !fetchOpts._confirmRetry;
    const canEtag =
      !fetchOpts.headers && !fetchOpts._confirmRetry && fetchOpts.cache !== false && fetchOpts.cache !== 'no-store';
    const domain = _apiDomainOf(url);
    const startEpoch = _cacheEpoch;
    const startDomEpoch = _domainEpoch.get(domain) || 0;
    const isFresh = () => _cacheEpoch === startEpoch && (_domainEpoch.get(domain) || 0) === startDomEpoch;
    if (ttlMs > 0 && canDedupe) {
      const hit = _getCache.get(url);
      if (hit && hit.epoch === startEpoch && hit.domEpoch === startDomEpoch && Date.now() - hit.ts < ttlMs) {
        return hit.data;
      }
    }
    if (canDedupe && _inflightGets.has(url)) {
      const inflight = _inflightGets.get(url);
      if (inflight && inflight.epoch === startEpoch && inflight.domEpoch === startDomEpoch) return inflight.promise;
    }
    const run = (async () => {
      const cachedEtag = canEtag ? _etagCache.get(url) : null;
      const reqOpts = cachedEtag
        ? { method: 'GET', ...fetchOpts, headers: { 'If-None-Match': cachedEtag.etag } }
        : { method: 'GET', ...fetchOpts };
      const res = await request(url, reqOpts);
      let data;
      if (res.status === 304 && cachedEtag) {
        // Touch LRU entry on 304 hit only if no invalidation/logout occurred while in flight
        if (isFresh()) {
          _etagPut(url, res.headers?.get?.('etag') || cachedEtag.etag, cachedEtag.data);
        }
        data = cachedEtag.data;
      } else {
        if (!res.ok) throw await ApiError.from(res);
        data = await res.json();
        const etag = res.headers?.get?.('etag');
        const cc = String(res.headers?.get?.('cache-control') || '').toLowerCase();
        if (canEtag && etag && !cc.includes('no-store') && isFresh()) {
          _etagPut(url, etag, data);
        }
      }
      if (ttlMs > 0 && canDedupe && isFresh()) {
        if (_getCache.size >= _MAX_GET_CACHE) {
          const oldest = _getCache.keys().next().value;
          if (oldest !== undefined) _getCache.delete(oldest);
        }
        _getCache.set(url, { ts: Date.now(), epoch: startEpoch, domEpoch: startDomEpoch, data });
      }
      return data;
    })();
    if (canDedupe) {
      const entry = { epoch: startEpoch, domEpoch: startDomEpoch, promise: run };
      _inflightGets.set(url, entry);
      const clear = () => {
        if (_inflightGets.get(url) === entry) _inflightGets.delete(url);
      };
      run.then(clear, clear);
    }
    return run;
  },
  async post(url, body = {}, options = {}) {
    const res = await request(url, { method: 'POST', body, ...options });
    if (!res.ok) throw await ApiError.from(res);
    return res.json();
  },
  async put(url, body = {}, options = {}) {
    const res = await request(url, { method: 'PUT', body, ...options });
    if (!res.ok) throw await ApiError.from(res);
    return res.json();
  },
  /** POST a FormData or Blob body and return the Response as is (uploads). */
  async postRaw(url, body, options = {}) {
    return request(url, { method: 'POST', body, ...options });
  },
  async patch(url, body = {}, options = {}) {
    const res = await request(url, { method: 'PATCH', body, ...options });
    if (!res.ok) throw await ApiError.from(res);
    return res.json();
  },
  async delete(url, options = {}) {
    const res = await request(url, { method: 'DELETE', ...options });
    if (!res.ok) throw await ApiError.from(res);
    return res.json();
  },
  /**
   * @param {string} url
   * @param {string} [defaultFilename]
   * @param {{ method?: string, onHeaders?: (headers: Headers) => void, [k: string]: any }} [options]
   *   onHeaders gets the response's headers before the file is saved
   */
  async downloadBlob(url, defaultFilename = 'download.zip', options = {}) {
    const { onHeaders, ...rest } = options;
    const fetchOptions = { method: rest.method || 'GET', ...rest };
    const res = await request(url, fetchOptions);
    if (!res.ok) throw await ApiError.from(res);
    onHeaders?.(res.headers);
    const blob = await res.blob();
    const disposition = res.headers.get('content-disposition') || '';
    let filename = defaultFilename;
    const match = disposition.match(/filename="?([^";]+)"?/);
    if (match && match[1]) {
      filename = match[1];
    }
    const blobUrl = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = blobUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    window.URL.revokeObjectURL(blobUrl);
    return filename;
  },
};

export { request, request as apiFetch };
export { signedUrl, noteServerDate, SHORT_URL_SECS, URL_SIGN_PARAM } from './signed-url.js';
export default api;
