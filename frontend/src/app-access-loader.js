/**
 * Per-app access ("Who can reach this app") loads the first time an app's menu opens it, not with
 * the page. Until then window.openAppAccess is a stub that loads it; the module replaces the stub
 * with the real function when it loads. Nothing else is imported here, so the first load stays small.
 */
let _loading = null;

export function loadAppAccess() {
  if (!_loading) {
    _loading = import('./components/app-access.js');
    _loading.catch(() => {
      _loading = null; // allow a retry, e.g. after a network blip
    });
  }
  return _loading;
}

/** @param {string} appName */
export function openAppAccess(appName) {
  return loadAppAccess().then((m) => m.openAppAccess(appName));
}

if (typeof window !== 'undefined' && typeof (/** @type {any} */ (window).openAppAccess) !== 'function') {
  /** @type {any} */ (window).openAppAccess = openAppAccess;
}
