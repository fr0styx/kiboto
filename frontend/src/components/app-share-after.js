/**
 * "Share with people or groups" after an app is installed (A8, ADR 0010). A new app is for
 * administrators only until it is shared. When an install has finished, the administrator who
 * installed it is offered the app's own "Who can reach it" dialog (app-access.js, the same API);
 * "Not now" leaves it as it is. Nothing is shared by itself: the step only opens the dialog.
 * Not offered to someone who may not change who reaches an app (system:config), by a server
 * without per-person apps, or for an app that is shared already. Loaded when an install finished.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';

/** Whether the signed-in account may change who reaches an app (unknown counts as yes: the server decides). */
export function maySetWho(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = user && (user.scopes || user.user?.scopes);
  if (!Array.isArray(scopes)) return true;
  return scopes.includes('*') || scopes.includes('system:config') || scopes.includes('system:*');
}

/** The app's "Who can reach it" dialog: the page's global when it is there, else loaded now. */
function openWho(name) {
  const fn = /** @type {any} */ (globalThis).openAppAccess;
  return typeof fn === 'function' ? fn(name) : import('./app-access.js').then((m) => m.openAppAccess(name));
}

/** Who may open the app now, as one word ("admins", "everyone", "some"). */
export function whoMode(view) {
  const w = view?.who;
  return (typeof w === 'string' ? w : w?.mode) || 'admins';
}

/**
 * Fills `box` with the offer for app `name` (its container or stack name) and shows it. Resolves
 * true when it is offered. deps lets tests replace the request, the dialog and the account.
 * @param {HTMLElement | null} box
 * @param {string} name
 * @param {{ get?: (url: string) => Promise<any>, open?: (name: string) => any, user?: any }} [deps]
 */
export async function offerSharing(box, name, deps = {}) {
  if (!box || !name) return false;
  box.hidden = true;
  if (!maySetWho('user' in deps ? deps.user : undefined)) return false;
  const get = deps.get || ((u) => api.get(u));
  const open = deps.open || openWho;
  let view;
  try {
    view = await get(`/api/docker/apps/${encodeURIComponent(name)}/access`);
  } catch {
    return false; // an app Kiboto can't find (yet), or an older server: nothing to offer
  }
  if (!view || !('look_after' in view) || whoMode(view) !== 'admins') return false;
  box.innerHTML = html`<div class="adm-trust-head">${t('appshare.title', 'Share it with people or groups?')}</div>
    <p class="adm-use-note">${t('appshare.note', 'Only administrators can open {app} for now. Share it so others see it in their own Apps.', { app: view.name || name })}</p>
    <div class="adm-wire-row">
      <button type="button" class="btn-pill-toggle is-small is-primary" data-share-open>${t('appshare.open', 'Share with people or groups…')}</button>
      <button type="button" class="btn-pill-toggle is-small" data-share-skip>${t('appshare.skip', 'Not now')}</button>
    </div>`;
  box.hidden = false;
  box.onclick = (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    if (el.closest('[data-share-skip]')) {
      box.hidden = true;
      return;
    }
    if (el.closest('[data-share-open]')) Promise.resolve(open(view.name || name)).catch(() => {});
  };
  return true;
}
