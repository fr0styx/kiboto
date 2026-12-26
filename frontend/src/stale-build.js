/**
 * After an update, a page that was open before it still runs the old code. Parts that load
 * on first use (the file viewer, the Apps and VM windows, editors) ask for files of the old
 * version, which the server no longer has, and the click did nothing. This notices those
 * failures and offers a reload instead.
 */
import { KibotoEventBus } from './event-bus.js';
import { t } from './i18n.js';

// Chrome, Safari and Firefox word a failed module download differently
const CHUNK_ERROR =
  /Failed to fetch dynamically imported module|Importing a module script failed|error loading dynamically imported module|Unable to preload CSS|Loading (CSS )?chunk [\w-]+ failed/i;
const QUIET_MS = 60000;
let _shownAt = 0;
let _loadedBuild = null;
let _offeredBuild = null;
let _pendingBuild = null;
let _deferredOffer = false;
let _unsubAuth = null;
export const BUILD_CHECK_MS = 5 * 60 * 1000;

function _resolveDoc(win, doc) {
  return doc || win?.document || (typeof document !== 'undefined' ? document : null);
}

function _isAuthOrLockScreen(win = window, doc = null) {
  const d = _resolveDoc(win, doc);
  const el = d?.documentElement;
  const body = d?.body;
  return Boolean(
    el?.classList?.contains('auth-required') ||
    el?.classList?.contains('is-desktop-locked') ||
    body?.classList?.contains('desktop-locked')
  );
}

export function isStaleBuildError(reason) {
  const msg = reason && (reason.message || String(reason));
  return Boolean(msg && CHUNK_ERROR.test(msg));
}

export function offerReload(win = window) {
  if (_isAuthOrLockScreen(win)) {
    _deferredOffer = true;
    return false;
  }
  const now = Date.now();
  if (now - _shownAt < QUIET_MS) return false; // one offer per minute, however many clicks fail
  _shownAt = now;
  _deferredOffer = false;
  // right after "Can't reach Kiboto" the "Reconnected" toast would sit on this offer's title, and the offer says more
  const back = t('net.reconnected', 'Reconnected to Kiboto.');
  for (const item of win.document?.querySelectorAll?.('.top-toast-item') || []) {
    if (item.textContent?.includes(back)) item.remove();
  }
  const title = t('update.reload_title', 'Kiboto was updated');
  const body = t(
    'update.reload_body',
    'This page is from the previous version, so some parts cannot open. Reload to use the new version.'
  );
  const okText = t('update.reload_now', 'Reload');
  const cancelText = t('update.reload_later', 'Later');
  import('./toast.js')
    .then((m) => m.showConfirmToast(title, body, () => win.location.reload(), null, { okText, cancelText }))
    .catch(() => {
      // Fallback when toast.js itself was invalidated by a server update
      const doc = win.document;
      if (!doc?.body || doc.getElementById('kb-stale-reload-dlg')) return;
      const dlg = doc.createElement('dialog');
      dlg.id = 'kb-stale-reload-dlg';
      dlg.className = 'smart-modal-window';
      const h = doc.createElement('h3');
      h.textContent = title;
      const pEl = doc.createElement('p');
      pEl.textContent = body;
      const row = doc.createElement('div');
      row.className = 'cfd-actions';
      const bCancel = doc.createElement('button');
      bCancel.type = 'button';
      bCancel.className = 'btn-pill-toggle is-small';
      bCancel.textContent = cancelText;
      bCancel.onclick = () => dlg.remove();
      const bOk = doc.createElement('button');
      bOk.type = 'button';
      bOk.className = 'btn-pill-toggle is-primary is-small';
      bOk.textContent = okText;
      bOk.onclick = () => win.location.reload();
      row.append(bCancel, bOk);
      dlg.addEventListener('close', () => dlg.remove());
      dlg.append(h, pEl, row);
      doc.body.appendChild(dlg);
      dlg.showModal?.();
    });
  return true;
}

export function installStaleBuildGuard(win = window) {
  // Vite reports a failed on-demand load here before the import rejects
  win.addEventListener('vite:preloadError', (e) => {
    e.preventDefault?.();
    offerReload(win);
  });
  win.addEventListener('unhandledrejection', (e) => {
    if (isStaleBuildError(e.reason)) {
      e.preventDefault?.();
      offerReload(win);
    }
  });
}

/**
 * Notices an update before a click fails: the server reports the commit it runs
 * (/api/health "build"); when it differs from the one this page loaded with, a reload is
 * offered once for that version. Checked every few minutes, when the tab is shown again and
 * as soon as the server answers again after the connection banner.
 */
export const BUILD_FALLBACK_MS = 15 * 1000;

/**
 * Records the server build reported by an X-Kiboto-Build response header or /api/health.
 * Seeds _loadedBuild on first sight (eliminating a boot-time /api/health fetch) and offers
 * a reload once whenever the server switches to a newer build.
 */
export function noteServerBuild(build, win = window) {
  const next = String(build || '').trim();
  if (!next) return false;
  if (_loadedBuild === null) {
    _loadedBuild = next;
    return false;
  }
  if (next === _loadedBuild || next === _offeredBuild) return false;
  if (_isAuthOrLockScreen(win)) {
    _pendingBuild = next;
    return false;
  }
  _offeredBuild = next;
  _pendingBuild = null;
  _shownAt = 0; // a new version is always worth one offer
  return offerReload(win);
}

/**
 * Offers any reload that was suppressed while the sign-in or lock screen was visible,
 * once the user is back on the interactive desktop.
 */
export function flushDeferredReload(win = window, doc = null) {
  if (_isAuthOrLockScreen(win, doc)) return false;
  if (_pendingBuild && _pendingBuild !== _loadedBuild && _pendingBuild !== _offeredBuild) {
    const next = _pendingBuild;
    _pendingBuild = null;
    return noteServerBuild(next, win);
  }
  if (_deferredOffer) {
    _deferredOffer = false;
    _shownAt = 0;
    return offerReload(win);
  }
  return false;
}

export async function checkServerBuild(fetchFn = (input, init) => window.fetch(input, init), win = window) {
  let build;
  try {
    const res = await fetchFn('/api/health', { cache: 'no-store' });
    if (!res || !res.ok) return false;
    build = String((await res.json())?.build || '');
  } catch (e) {
    return false; // offline or restarting: the connection banner covers that
  }
  return noteServerBuild(build, win);
}

export function watchServerBuild(win = window, doc = document) {
  // Normal API responses carry X-Kiboto-Build and seed _loadedBuild via noteServerBuild();
  // only fall back to /api/health after a short delay if no build header arrived yet.
  if (_loadedBuild === null && typeof win.setTimeout === 'function') {
    win.setTimeout(() => {
      if (_loadedBuild === null && !doc.hidden && !_isAuthOrLockScreen(win, doc)) {
        checkServerBuild(undefined, win);
      }
    }, BUILD_FALLBACK_MS);
  }
  const timer = win.setInterval(() => {
    if (!doc.hidden && !_isAuthOrLockScreen(win, doc)) checkServerBuild(undefined, win);
  }, BUILD_CHECK_MS);
  doc.addEventListener('visibilitychange', () => {
    if (!doc.hidden && !_isAuthOrLockScreen(win, doc)) checkServerBuild(undefined, win);
  });
  // back after "Can't reach Kiboto": most often an update restarted it, so look at once rather
  // than up to 5 minutes later, while windows not opened yet already ask for files that are gone
  win.addEventListener('kiboto:online', () => {
    if (!_isAuthOrLockScreen(win, doc)) checkServerBuild(undefined, win);
  });
  // Flush any update notice that arrived while on the sign-in or lock screen once the desktop is back
  _unsubAuth?.();
  const onDesktopActive = () => {
    flushDeferredReload(win, doc);
  };
  const offLogin = KibotoEventBus.on('auth:login', onDesktopActive);
  const offUnlock = KibotoEventBus.on('auth:unlocked', onDesktopActive);
  _unsubAuth = () => {
    offLogin?.();
    offUnlock?.();
  };
  return timer;
}

export function _resetStaleBuildForTesting() {
  _shownAt = 0;
  _loadedBuild = null;
  _offeredBuild = null;
  _pendingBuild = null;
  _deferredOffer = false;
  _unsubAuth?.();
  _unsubAuth = null;
}
