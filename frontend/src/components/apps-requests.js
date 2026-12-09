/**
 * Ask to install, the side that answers (appui-b): the requests waiting for an answer, at the top of
 * Installed and on the app's page, each with Approve and Decline. Approving tells the person who
 * asked and opens the normal install of the app, run by whoever approved, with their rights;
 * declining tells the person who asked.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { formatDate } from '../format.js';

/** One request: who asked for what, when, and their note. */
export function askWords(r) {
  const when = r.at ? formatDate(r.at * 1000) : '';
  const base = t('aask.line', '{who} asks for {app} ({when})', { who: r.who, app: r.app_name, when });
  return r.note ? `${base}: “${r.note}”` : base;
}

/** The requests' rows with their buttons. */
export function asksHtml(list) {
  return list.map(
    (r) => html`<div class="aps-ask" data-ask="${r.id}">
      <span class="aps-ask-words">${askWords(r)}</span>
      <span class="aps-ask-acts">
        <button type="button" class="btn-pill-toggle is-primary is-small" data-ask-approve="${r.id}" data-ask-app="${r.app_id}">${t('aask.approve', 'Approve and install')}</button>
        <button type="button" class="btn-pill-toggle is-small" data-ask-decline="${r.id}">${t('aask.decline', 'Decline')}</button>
      </span>
    </div>`
  );
}

/** Draws the strip at the top of Installed (hidden while nothing waits). */
export function showAsks(box, list) {
  if (!box) return;
  box.hidden = !list.length;
  box.innerHTML = list.length
    ? String(html`<p class="aps-set-name">${t('aask.title', 'Requests for apps')}</p>${asksHtml(list)}`)
    : '';
}

/** The requests waiting for an answer; [] for someone who may not answer them or an older server. */
export async function readAsks() {
  const res = await api.get('/api/apps/requests').catch(() => null);
  return Array.isArray(res?.requests) ? res.requests : [];
}

/**
 * A click on Approve or Decline, wherever the request is shown. Returns true when it was one.
 * @param {Element} target
 * @param {{ install: (appId: string) => unknown, done: () => unknown }} hooks
 */
export function onAskClick(target, hooks) {
  const yes = /** @type {HTMLElement | null} */ (target.closest('[data-ask-approve]'));
  const no = /** @type {HTMLElement | null} */ (target.closest('[data-ask-decline]'));
  const btn = yes || no;
  if (!btn) return false;
  const id = yes ? yes.dataset.askApprove : no?.dataset.askDecline;
  const appId = yes?.dataset.askApp || '';
  /** @type {HTMLButtonElement} */ (btn).disabled = true;
  api
    .post(`/api/apps/requests/${encodeURIComponent(id || '')}/${yes ? 'approve' : 'decline'}`, {})
    .then(() => {
      showToast(
        yes
          ? t('aask.approved', 'Approved. Install it now; the person who asked is told.')
          : t('aask.declined', 'Declined. The person who asked is told.'),
        'success'
      );
      if (yes) hooks.install(appId);
      hooks.done();
    })
    .catch((err) => {
      /** @type {HTMLButtonElement} */ (btn).disabled = false;
      showToast(err instanceof Error ? err.message : String(err), 'error');
    });
  return true;
}
