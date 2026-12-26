/**
 * Loads a window's code the first time it is used, not with the page (FE-02).
 *
 * Until then its desktop icon and global open functions are small stubs. Hovering the
 * icon starts the download; the first click (or call) loads and initialises the module,
 * then forwards to the real function. A window that was open before a reload is
 * restored once its module has loaded.
 */
const _entries = {};
const _extraPrefetch = {};
const _PREFETCH_ALIASES = {
  fm: 'file-manager-window',
  files: 'file-manager-window',
  kib: 'kib-window',
  ask: 'kib-window',
  'management-window': 'management',
  'containers-manager-window': 'containers',
  apps: 'containers',
  'vm-manager-window': 'vm',
  vms: 'vm',
};
// A window builds its markup with t() once, when its module first loads. A window reopened after a
// reload (or preloaded by hovering its icon) could load before the language did, and stayed English
// (the window sweep of 18 Nov: the whole Apps window in Chinese). Its module now waits for the texts.
let _textsReady = Promise.resolve();

/** main.js hands over initI18n()'s promise; a failed language load still lets windows open. */
export function whenTextsReady(promise) {
  _textsReady = Promise.resolve(promise).catch(() => {});
}

/** @type {((id: string) => any) | null} */
let _fallbackPrefetch = null;
/** @type {((id: string, resolvedKey?: string) => any) | null} */
let _prefetchHooks = null;

export function setFallbackPrefetch(fn) {
  _fallbackPrefetch = typeof fn === 'function' ? fn : null;
}

export function setPrefetchHooks(fn) {
  _prefetchHooks = typeof fn === 'function' ? fn : null;
}

export function registerPrefetch(id, loader) {
  if (!id || typeof loader !== 'function') return;
  let chunkPromise = null;
  _extraPrefetch[id] = () => {
    if (!chunkPromise) {
      chunkPromise = Promise.resolve()
        .then(() => loader())
        .catch(() => {
          chunkPromise = null;
        });
    }
    return chunkPromise;
  };
}

/** Downloads a window's JS/CSS chunks on hover without running DOM/init work yet. */
export function prefetchWindow(id) {
  if (!id) return undefined;
  const key = _PREFETCH_ALIASES[id] || id;
  const entry = _entries[key] || _entries[id];
  if (entry && typeof entry.prefetch === 'function') {
    const p = entry.prefetch();
    if (_prefetchHooks) {
      try {
        _prefetchHooks(id, key);
      } catch {
        /* ignore prefetch hook error */
      }
    }
    return p;
  }
  const extra = _extraPrefetch[key] || _extraPrefetch[id];
  if (typeof extra === 'function') {
    const p = extra();
    if (_prefetchHooks) {
      try {
        _prefetchHooks(id, key);
      } catch {
        /* ignore prefetch hook error */
      }
    }
    return p;
  }
  if (_fallbackPrefetch) return _fallbackPrefetch(key) || (key !== id ? _fallbackPrefetch(id) : undefined);
  return undefined;
}

export function lazyWindow({
  id,
  iconId = '',
  load,
  prefetchLoad = null,
  init,
  globals = [],
  openGlobal,
  beforeEnsure = null,
}) {
  let chunkPromise = null;
  let warmPromise = null;
  let promise = null;
  const stubs = {};
  const loadChunk = () => {
    if (!chunkPromise) {
      chunkPromise = Promise.resolve()
        .then(() => load())
        .catch((err) => {
          chunkPromise = null; // allow a retry after a network blip
          throw err;
        });
    }
    return chunkPromise;
  };
  const prefetch = () => {
    if (typeof prefetchLoad !== 'function') return loadChunk();
    if (!warmPromise) {
      warmPromise = Promise.resolve()
        .then(() => prefetchLoad())
        .catch((err) => {
          warmPromise = null;
          throw err;
        });
    }
    return warmPromise;
  };
  const ensure = () => {
    if (!promise) {
      promise = Promise.all([loadChunk(), _textsReady]).then(([mod]) => {
        mod[init]();
        if (icon) EVENTS.forEach((ev) => icon.removeEventListener(ev, onIcon));
        return mod;
      });
      promise.catch(() => {
        promise = null; // allow a retry, e.g. after a network blip
      });
    }
    return promise;
  };
  globals.forEach((name) => {
    const stub = async (...args) => {
      const extra = typeof beforeEnsure === 'function' ? beforeEnsure(name, args) : null;
      await (extra ? Promise.all([ensure(), Promise.resolve(extra).catch(() => {})]) : ensure());
      const w = /** @type {any} */ (window);
      if (w[name] && w[name] !== stub) return w[name](...args);
      return undefined;
    };
    stubs[name] = stub;
    /** @type {any} */ (window)[name] = stub;
  });
  const EVENTS = ['click', 'dblclick', 'touchend', 'keydown'];
  const icon = iconId ? document.getElementById(iconId) : null;
  async function onIcon(e) {
    if (e.type === 'keydown' && e.key !== 'Enter' && e.key !== ' ') return;
    if (e.type === 'touchend' || e.type === 'keydown') e.preventDefault();
    await ensure();
    const w = /** @type {any} */ (window);
    if (openGlobal && typeof w[openGlobal] === 'function') w[openGlobal]();
  }
  if (icon) {
    EVENTS.forEach((ev) => icon.addEventListener(ev, onIcon));
    const onWarm = () => {
      Promise.resolve(prefetchWindow(id || iconId)).catch(() => {});
    };
    icon.addEventListener('pointerenter', onWarm);
    icon.addEventListener('pointerdown', onWarm);
    icon.addEventListener('focus', onWarm);
  }
  _entries[id || iconId] = { ensure, prefetch };
  return ensure;
}

export function _lazyEntriesForTesting() {
  return _entries;
}
