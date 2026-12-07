/**
 * Activity: the activity screen as an app of its own. It opens from Spotlight, from Settings →
 * Security, and from a desktop shortcut or a dock pin that a person adds themselves; it is on
 * nobody's desktop or dock by default. Everyone gets My activity (their own sign-ins and changes,
 * /api/activity/mine); administrators and Auditors (audit:read) also get the household's timeline
 * (/api/activity). The server checks both itself: this window only decides which tabs to show.
 * Loaded the first time it opens, never with the page.
 */
import { t } from '../i18n.js';
import { html } from '../html.js';
import { wireTablist } from './tab-a11y.js';
import { makeDraggable, bringToFront } from './dock.js';
import { maySeeActivity, renderActivityLog } from './activity-log.js';
import { renderMyActivity } from './my-activity.js';
import '../styles/activity-lazy.css';

export const WIN_ID = 'activity-window';
export const DOCK_ID = 'activity';
export const ICON = '#i-activity';
export const VIEWS = /** @type {const} */ (['all', 'mine']);

const dm = () => /** @type {any} */ (window).DockManager;
const title = () => t('actapp.title', 'Activity');

/** The views this person may open: the household's timeline only with audit:read. */
export function viewsFor(user = /** @type {any} */ (globalThis).kibotoUser) {
  return maySeeActivity(user) ? ['all', 'mine'] : ['mine'];
}

/** The view to show: the one asked for when allowed, else the first allowed. */
export function pickView(asked, views) {
  return views.includes(asked) ? asked : views[0];
}

function hide(win, how) {
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const d = dm();
  if (!d) return;
  if (how === 'close') d.unregister?.(DOCK_ID);
  else d.minimize?.(DOCK_ID);
}

function closeWindow() {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  hide(win, 'close');
  win.remove(); // the next open reads everything again, with the rights the person has then
}

/** Settings → My account, for "This wasn't me": its password fields and sign-out button live there. */
function openAccount() {
  return Promise.resolve(/** @type {any} */ (window).openManagementSection?.('mgmt-pane-account'));
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  const ctl = (act, cls, key, words) =>
    html`<button type="button" class="win-btn ${cls}" data-actw="${act}" title="${t(key, words)}" data-i18n-title="${key}" aria-label="${t(key, words)}" data-i18n-aria-label="${key}"></button>`;
  document.body.insertAdjacentHTML(
    'beforeend',
    html`<div id="${WIN_ID}" class="os-window activity-window" role="dialog" aria-labelledby="actapp-title">
      <div class="os-window-header">
        <div class="os-window-title"><svg class="ic actapp-ic" aria-hidden="true"><use href="${ICON}"/></svg><span id="actapp-title" data-i18n="actapp.title">${title()}</span></div>
        <div class="os-window-controls">${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}</div>
      </div>
      <nav class="actapp-tabs" role="tablist" aria-label="${t('actapp.views', 'Whose activity')}" data-i18n-aria-label="actapp.views" hidden>
        <button type="button" class="btn-pill-toggle history-chip" role="tab" data-actapp-view="all" data-tab-target="actapp-pane-all" aria-selected="false">${t('actapp.everyone', 'Everyone at home')}</button>
        <button type="button" class="btn-pill-toggle history-chip" role="tab" data-actapp-view="mine" data-tab-target="actapp-pane-mine" aria-selected="false">${t('account.my_activity', 'My activity')}</button>
      </nav>
      <div class="actapp-body">
        <section class="actapp-view" id="actapp-pane-all" data-actapp-pane="all" role="tabpanel" hidden>
          <p class="kb-sub">${t('actlog.intro', 'Everything Kiboto recorded: sign-ins, every change made through Kiboto, file activity and system events. Sign-ins and changes are kept for a year, files and events for 90 days.')}</p>
          <div class="actapp-mount" data-actapp-mount="all"></div>
        </section>
        <section class="actapp-view" id="actapp-pane-mine" data-actapp-pane="mine" role="tabpanel" hidden>
          <div class="actapp-mount" data-actapp-mount="mine"></div>
        </section>
      </div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  win.querySelector('[data-actw="min"]')?.addEventListener('click', () => hide(win, 'min'));
  win.querySelector('[data-actw="close"]')?.addEventListener('click', () => closeWindow());
  win.querySelector('.actapp-tabs')?.addEventListener('click', (ev) => {
    const tab = /** @type {HTMLElement | null} */ (
      /** @type {HTMLElement} */ (ev.target).closest('[data-actapp-view]')
    );
    if (tab) showView(win, tab.dataset.actappView || 'mine');
  });
  // arrow keys, Home and End between the views, each tab naming its panel (OS10-UI-17e)
  wireTablist(/** @type {HTMLElement | null} */ (win.querySelector('.actapp-tabs')));
  makeDraggable(win, win.querySelector('.os-window-header'));
  win.addEventListener('mousedown', () => bringToFront(win));
  return win;
}

/** Shows one view, drawing it the first time; returns the view shown. */
export function showView(win, asked) {
  const views = viewsFor();
  const view = pickView(asked, views);
  const tabs = /** @type {HTMLElement} */ (win.querySelector('.actapp-tabs'));
  tabs.hidden = views.length < 2; // someone who sees only their own needs no tabs
  win.querySelectorAll('[data-actapp-view]').forEach((b) => {
    const el = /** @type {HTMLElement} */ (b);
    const v = el.dataset.actappView || '';
    el.hidden = !views.includes(v);
    el.classList.toggle('active', v === view);
    el.setAttribute('aria-selected', v === view ? 'true' : 'false');
  });
  win.querySelectorAll('[data-actapp-pane]').forEach((p) => {
    /** @type {HTMLElement} */ (p).hidden = /** @type {HTMLElement} */ (p).dataset.actappPane !== view;
  });
  const mount = /** @type {HTMLElement} */ (win.querySelector(`[data-actapp-mount="${view}"]`));
  if (!mount.dataset.drawn) {
    mount.dataset.drawn = '1';
    if (view === 'all') renderActivityLog(mount, { compact: true });
    else renderMyActivity(mount, { before: openAccount });
  }
  return view;
}

/**
 * Opens Activity (or brings it forward).
 * @param {{ view?: string }} [opts] 'all' for the household's timeline (administrators and
 *   Auditors), 'mine' for the person's own; the default is the first this person may see.
 */
export function openActivityApp(opts = {}) {
  const win = ensureWindow();
  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]) d.register(DOCK_ID, win, ICON, title());
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = closeWindow; // the dock's own Close
    d.restore(DOCK_ID);
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  win.style.display = 'flex';
  bringToFront(win);
  showView(win, opts?.view || '');
  return win;
}
