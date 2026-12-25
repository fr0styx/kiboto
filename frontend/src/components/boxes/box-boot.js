/**
 * The household's other boxes at start (ADR 0030, M4), loaded after the first paint and kept small:
 * - a pass another box of the household opened this page with (#kb-box-pass=...) leaves the address
 *   bar at once and is used by box-pass.js;
 * - a session opened from another box is asked this box's own password before a sensitive page
 *   (403 "box_session_confirm", api.js sends the request once more after it);
 * - the top bar's box switcher (box-switcher.js) loads once the person is known, for those who may
 *   see the Boxes window, and only while Manage several boxes is on.
 */
import { setPrivateFolderHandler } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';

const PASS = '#kb-box-pass=';
const PASS_RE = /^[\w-]{40,64}$/;

/** The pass in the address, taken out of it (and out of the history entry). '' when none. */
export function takePass(loc = window.location, hist = window.history) {
  const hash = String(loc.hash || '');
  if (!hash.startsWith(PASS)) return '';
  hist.replaceState(null, '', loc.pathname + loc.search);
  const value = hash.slice(PASS.length);
  return PASS_RE.test(value) ? value : '';
}

/** Whoever may see the Boxes window (the server's system:view), or a session opened from a box. */
export function mayWatch(user) {
  const scopes = Array.isArray(user?.scopes) ? user.scopes : [];
  return Boolean(user?.opened_from) || ['*', '*:read', 'system:*', 'system:view'].some((s) => scopes.includes(s));
}

/** Another person's private folder (FM-25a) or this box's password for a session opened elsewhere. */
export function askBeforeRetry(info) {
  if (info?.error === 'box_session_confirm')
    return import('./box-pass.js').then((m) => m.confirmHere(info)).catch(() => false);
  return import('../private-folder-pass.js').then((m) => m.askPrivateFolderPass(info)).catch(() => false);
}

let _started = false;

function startSwitcher(user) {
  if (_started || !mayWatch(user)) return;
  _started = true;
  import('./box-switcher.js')
    .then((m) => m.mountSwitcher(user))
    .catch(() => {
      _started = false;
    });
}

export function boxBoot() {
  const value = takePass();
  if (value) import('./box-pass.js').then((m) => m.useBoxPass(value)).catch(() => {});
  setPrivateFolderHandler(askBeforeRetry);
  const known = /** @type {any} */ (globalThis).kibotoUser;
  if (known) startSwitcher(known);
  const resetStarted = () => {
    _started = false;
  };
  KibotoEventBus.on('session:user', startSwitcher);
  KibotoEventBus.on('auth:logout', resetStarted);
  KibotoEventBus.on('auth:required', resetStarted);
}
