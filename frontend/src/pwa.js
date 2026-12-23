/**
 * Installable app and phone share sheet (M1).
 *
 * Registers the service worker, and after files arrive from the share sheet
 * (the worker saves them to the person's Phone uploads and comes back to /?shared=N) says how many.
 */
import { t } from './i18n.js';
import { showToast } from './toast.js';
import { openRoute } from './router.js';

export function sharedResultMessage(params) {
  const shared = params.get('shared');
  if (shared === null) return null;
  if (shared === 'login') {
    return { text: t('pwa.share_login', 'Sign in, then share the files again.'), type: 'warn' };
  }
  if (shared === 'locked') {
    return { text: t('pwa.share_locked', 'Unlock Kiboto, then share the files again.'), type: 'warn' };
  }
  if (shared === 'error') {
    return { text: t('pwa.share_error', 'The shared files could not be read.'), type: 'error' };
  }
  const saved = parseInt(shared, 10) || 0;
  const failed = parseInt(params.get('failed') || '0', 10) || 0;
  if (failed) {
    return {
      text: t('pwa.share_partial', '{saved} saved to Phone uploads, {failed} failed.', { saved, failed }),
      type: 'warn',
    };
  }
  return { text: t('pwa.share_saved', '{saved} saved to your Phone uploads folder.', { saved }), type: 'success' };
}

/**
 * A shortcut or link opened while the installed app runs comes to this window (the manifest's
 * launch_handler, focus-existing) and opens its place. The first launch is the one that loaded
 * this page: the router opens its link already.
 */
export function watchLaunches(win = window, open = openRoute) {
  const queue = /** @type {any} */ (win).launchQueue;
  if (!queue || typeof queue.setConsumer !== 'function') return false;
  let first = true;
  queue.setConsumer((params) => {
    if (first) {
      first = false;
      return;
    }
    try {
      const url = new URL(params.targetURL);
      if (url.hash && open(url.hash)) win.history.replaceState(null, '', url.pathname + url.search + url.hash);
    } catch (e) {
      console.warn('[Kiboto] launch not opened:', e);
    }
  });
  return true;
}

export { setAppBadge } from './pwa-badge.js';

/** The worker's own caches, dropped by the ?nosw kill switch (the page key's copy stays with the session). */
export const WORKER_CACHES = ['kiboto-start-v1', 'kiboto-shell-v1'];

/** ?nosw: no service worker for this browser until a load without it, and nothing it kept (later-sw). */
export async function dropWorker(nav, store = globalThis.caches) {
  const regs = await nav.serviceWorker.getRegistrations().catch(() => []);
  await Promise.all(regs.map((r) => r.unregister().catch(() => false)));
  if (store) await Promise.all(WORKER_CACHES.map((name) => store.delete(name).catch(() => false)));
  return regs.length;
}

/**
 * How the start went when the worker answered from the kept start page (later-sw): Kiboto did not
 * answer behind it → the clear "can't be reached" page over the desktop; a newer page waits → Kiboto's
 * "was updated" offer. A kept start page also brings that page's words in now, so they are there offline.
 */
function fallbackUnreachable(win) {
  const doc = win?.document;
  if (!doc?.body || doc.getElementById('kb-unreachable')) return;
  const el = doc.createElement('main');
  el.id = 'kb-unreachable';
  el.setAttribute('role', 'alert');
  el.className = 'kb-offline-banner';
  const p = doc.createElement('p');
  p.textContent = t('net.offline_banner', "Can't reach Kiboto. Reconnecting…");
  const btn = doc.createElement('button');
  btn.type = 'button';
  btn.className = 'btn-pill-toggle is-primary';
  btn.textContent = t('net.reload_page', 'Reload page');
  btn.addEventListener('click', () => win.location.reload());
  el.append(p, btn);
  doc.body.appendChild(el);
}

export function onStartState(d, win = window, show = (m) => m.showUnreachable(win), offer = null) {
  if (!d || d.type !== 'kiboto:start') return false;
  if (!d.kept && !(d.reached && d.keep)) return false;
  const page = import('./start-offline.js');
  if (!d.reached && d.kept) {
    page.then(show).catch(() => fallbackUnreachable(win));
  } else {
    page.catch(() => {});
    if (d.kept && d.newer) {
      (offer ? Promise.resolve(offer()) : import('./stale-build.js').then((m) => m.offerReload(win))).catch(() => {});
    }
  }
  return true;
}

export function askStartState(nav, win = window) {
  const sw = nav.serviceWorker;
  if (!sw?.controller) return false;
  sw.addEventListener('message', (ev) => {
    if (ev.origin && ev.origin !== win.location.origin) return;
    onStartState(ev.data, win);
  });
  sw.controller.postMessage({ type: 'kiboto:start?' });
  return true;
}

export function initPwa(win = window) {
  watchLaunches(win);
  const nav = win.navigator;
  const off = new URLSearchParams(win.location.search).has('nosw');
  if (nav && 'serviceWorker' in nav && win.location.protocol !== 'file:') {
    if (off) dropWorker(nav).catch(() => 0);
    else {
      nav.serviceWorker.register('/sw.js').catch((e) => console.warn('Service worker not registered:', e));
      askStartState(nav, win);
    }
  }
  const params = new URLSearchParams(win.location.search);
  const msg = sharedResultMessage(params);
  if (msg) {
    showToast(msg.text, msg.type);
    params.delete('shared');
    params.delete('failed');
    const q = params.toString();
    win.history.replaceState(null, '', win.location.pathname + (q ? `?${q}` : '') + win.location.hash);
  }
}
