/**
 * Activity: the one place for the activity timeline, an app of its own. It opens from Spotlight,
 * from links in Settings → Security, My account and History, and from a desktop shortcut or a dock
 * pin that a person adds themselves. Everyone gets My activity (/api/activity/mine); administrators
 * and Viewers (audit:read) also get the Household view (/api/activity), and Storage admins the
 * household's file changes in shared folders (activity:files). Its own Settings hold the person's
 * choices (For me) and the household's (what is recorded, keep times, alerts, the syslog copy).
 * The server checks every right itself: this window only decides what to draw. Loaded the first
 * time it opens, never with the page.
 */
import { loadTexts, t } from '../i18n.js';
import { setStateHooks, peekPendingAppState, applyPendingAppState } from './dock/app-state-registry.js';
import { html } from '../html.js';
import { setClockPrefs } from '../format.js';
import { wireTablist } from './tab-a11y.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from './dock.js';
import { maySeeActivity, renderActivityLog } from './activity-log.js';
import { myPrefs, renderMyActivity, roleName } from './my-activity.js';
import { svgIcon } from './activity-rows.js';
import { openMobileSheet } from '../mobile-sheet.js';
import { addLateIcons } from '../icons/late-icons.js';

addLateIcons();
import '../styles/activity-lazy.css';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('activity');

export const WIN_ID = 'activity-window';
export const DOCK_ID = 'activity';
export const ICON = '#i-activity';
export const VIEWS = /** @type {const} */ (['all', 'mine']);

const dm = () => /** @type {any} */ (window).DockManager;
const title = () => t('actapp.title', 'History');

/** The views this person may open: the household's only with audit:read or activity:files. */
export function viewsFor(user = /** @type {any} */ (globalThis).kibotoUser) {
  return maySeeActivity(user) ? ['mine', 'all'] : ['mine'];
}

/** The view to show: the one asked for when allowed, else the one the person opens on
 *  (Activity → Settings → For me), else My activity. */
export function pickView(asked, views, user = /** @type {any} */ (globalThis).kibotoUser) {
  if (views.includes(asked)) return asked;
  const usual = myPrefs(user).open === 'household' ? 'all' : 'mine';
  return views.includes(usual) ? usual : views[0];
}

function hide(win, how) {
  /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.(WIN_ID);
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const d = dm();
  if (!d) return;
  if (how === 'close') d.unregister?.(DOCK_ID);
  else d.minimize?.(DOCK_ID);
}

/** @type {{ destroy?: () => void } | null} */
let _logHandle = null;
let _viewSeq = 0;

function closeWindow() {
  _viewSeq += 1;
  _logHandle?.destroy?.();
  _logHandle = null;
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
    html`<div id="${WIN_ID}" class="os-window activity-window" role="dialog" aria-labelledby="actapp-title" data-phone-head="1">
      <div class="os-window-header">
        <div class="os-window-title"><svg class="ic actapp-ic" aria-hidden="true"><use href="${ICON}"/></svg><span id="actapp-title" data-i18n="actapp.title">${title()}</span></div>
        <div class="os-window-controls">${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}${ctl('max', 'max-btn', 'ui.maximize', 'Maximize')}${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}</div>
      </div>
      <div class="actapp-bar">
        <button type="button" class="actapp-back" data-actw="back" hidden aria-label="${t('actv.back', 'Back')}" data-i18n-aria-label="actv.back">${svgIcon('back')}</button>
        <span class="actapp-ptitle" aria-hidden="true">${title()}</span>
        <span class="actapp-heading" data-actapp-heading hidden>${t('actv.settings', 'Settings')}</span>
        <nav class="actapp-tabs" role="tablist" aria-label="${t('actapp.views', 'Whose activity')}" data-i18n-aria-label="actapp.views">
          <button type="button" class="actapp-tab" role="tab" data-actapp-view="mine" data-tab-target="actapp-pane-mine" aria-selected="false"><span class="actapp-tab-long">${t('account.my_activity', 'My activity')}</span><span class="actapp-tab-short" aria-hidden="true">${t('actapp.mine', 'Mine')}</span></button>
          <button type="button" class="actapp-tab" role="tab" data-actapp-view="all" data-tab-target="actapp-pane-all" aria-selected="false">${t('actv.household', 'Household')}</button>
        </nav>
        <div class="actapp-tools" data-actapp-tools="mine" hidden></div>
        <div class="actapp-tools" data-actapp-tools="all" hidden></div>
        <div class="actapp-tools" data-actapp-tools="settings" hidden></div>
        <button type="button" class="actapp-gear" data-actw="settings" aria-pressed="false" aria-label="${t('actv.settings_of', 'History settings')}" data-i18n-aria-label="actv.settings_of" title="${t('actv.settings_of', 'History settings')}" data-i18n-title="actv.settings_of">${svgIcon('gear')}</button>
      </div>
      <div class="actapp-body">
        <section class="actapp-view" id="actapp-pane-mine" data-actapp-pane="mine" role="tabpanel" hidden>
          <div class="actapp-mount" data-actapp-mount="mine"></div>
        </section>
        <section class="actapp-view" id="actapp-pane-all" data-actapp-pane="all" role="tabpanel" hidden>
          <div class="actapp-mount" data-actapp-mount="all"></div>
        </section>
        <section class="actapp-view" id="actapp-pane-settings" data-actapp-pane="settings" aria-label="${t('actv.settings', 'Settings')}" data-i18n-aria-label="actv.settings" hidden>
          <div class="actapp-mount" data-actapp-mount="settings"></div>
        </section>
      </div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  win.querySelector('[data-actw="min"]')?.addEventListener('click', () => hide(win, 'min'));
  win.querySelector('[data-actw="close"]')?.addEventListener('click', () => closeWindow());
  win.querySelector('[data-actw="max"]')?.addEventListener('click', () => {
    if (win.dataset.snapped === 'maximize') restoreWindowSnap(win, DOCK_ID);
    else applyWindowSnap(win, 'maximize', DOCK_ID);
  });
  win
    .querySelector('[data-actw="settings"]')
    ?.addEventListener('click', () =>
      win.dataset.view === 'settings' ? showView(win, win.dataset.last || '') : showView(win, 'settings')
    );
  win.querySelector('[data-actw="back"]')?.addEventListener('click', () => showView(win, win.dataset.last || ''));
  // the phone's own Back: from Settings to the list first, then it closes the window
  /** @type {any} */ (win).pageBack = () => {
    if (win.dataset.view !== 'settings') return false;
    showView(win, win.dataset.last || '');
    return true;
  };
  win.querySelector('.actapp-tabs')?.addEventListener('click', (ev) => {
    const tab = /** @type {HTMLElement | null} */ (
      /** @type {HTMLElement} */ (ev.target).closest('[data-actapp-view]')
    );
    if (tab) showView(win, tab.dataset.actappView || 'mine');
  });
  // arrow keys, Home and End between the views, each tab naming its panel (OS10-UI-17e)
  wireTablist(/** @type {HTMLElement | null} */ (win.querySelector('.actapp-tabs')));
  makeDraggable(win, win.querySelector('.os-window-header'), DOCK_ID);
  win.addEventListener('mousedown', () => bringToFront(win));
  return win;
}

/** The person's clock (12 or 24 hours, their zone) from their account, before anything is drawn:
 *  the first times had come out in the browser's style and changed after a reload. */
export function settleClock(user = /** @type {any} */ (globalThis).kibotoUser) {
  const p = (user && (user.preferences || user.user?.preferences)) || null;
  if (!p) return false;
  const zone = !p.timezone || p.timezone === 'auto' ? '' : p.timezone;
  setClockPrefs(zone, p.clock_format || '');
  return true;
}

/** Whether the phone's own page bar is showing (it has its own ‹ Back). */
const onPhone = () => document.body.classList.contains('phone-shell');

/** Shows one view (or Settings), drawing it the first time; returns the view shown. */
export function showView(win, asked) {
  const seq = ++_viewSeq;
  const views = viewsFor();
  const view = asked === 'settings' ? 'settings' : pickView(asked, views);
  if (view !== 'all' && _logHandle) {
    _logHandle.destroy?.();
    _logHandle = null;
    const allMount = win.querySelector('[data-actapp-mount="all"]');
    if (allMount instanceof HTMLElement) delete allMount.dataset.drawn;
  }
  if (view !== 'settings') win.dataset.last = view;
  win.dataset.view = view;
  const tabs = /** @type {HTMLElement} */ (win.querySelector('.actapp-tabs'));
  tabs.hidden = view === 'settings';
  tabs.classList.toggle('is-single', views.length < 2); // someone who sees only their own: one heading
  // one Back on a phone: its page bar has one already (the sheet's rule lost to the button's own display)
  /** @type {HTMLElement} */ (win.querySelector('[data-actw="back"]')).hidden = view !== 'settings' || onPhone();
  /** @type {HTMLElement} */ (win.querySelector('[data-actapp-heading]')).hidden = view !== 'settings';
  win.querySelectorAll('[data-actapp-tools]').forEach((el) => {
    /** @type {HTMLElement} */ (el).hidden = /** @type {HTMLElement} */ (el).dataset.actappTools !== view;
  });
  const gear = /** @type {HTMLElement} */ (win.querySelector('[data-actw="settings"]'));
  gear.hidden = view === 'settings';
  gear.setAttribute('aria-pressed', view === 'settings' ? 'true' : 'false');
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
    settleClock();
    const friendly = myPrefs().times !== 'exact';
    const tools = /** @type {HTMLElement | null} */ (win.querySelector(`[data-actapp-tools="${view}"]`));
    const openSettings = () => showView(win, 'settings');
    if (view === 'all') {
      _logHandle?.destroy?.();
      _logHandle = null;
      renderActivityLog(mount, {
        friendly,
        roleName,
        tools,
        openSettings,
        ...(/** @type {any} */ (win)._actFilters || {}),
      }).then((h) => {
        if (_viewSeq === seq && document.getElementById(WIN_ID) === win && win.dataset.view === 'all') {
          _logHandle = h;
        } else {
          h?.destroy?.();
        }
      });
    } else if (view === 'settings')
      import('./activity-settings.js').then((m) => m.renderActivitySettingsPage(mount, { tools })).catch(() => {});
    else renderMyActivity(mount, { before: openAccount, tools, openSettings });
  }
  syncPhoneHeader(win);
  return view;
}

const MORE_ICON_HTML =
  '<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>';

function isWindowVisible(win) {
  return Boolean(
    win &&
    !win.hidden &&
    win.classList.contains('open') &&
    !win.classList.contains('window-minimized') &&
    win.style.display !== 'none'
  );
}

function openActivityMoreSheet(win) {
  const view = win.dataset.view || 'mine';
  const tools = win.querySelector(`[data-actapp-tools="${view}"]`);
  const items = [];
  if (view === 'all') {
    const csvBtn = /** @type {HTMLElement | null} */ (tools?.querySelector('[data-dl="csv"]'));
    const jsonBtn = /** @type {HTMLElement | null} */ (tools?.querySelector('[data-dl="json"]'));
    if (csvBtn)
      items.push({
        label: csvBtn.textContent?.trim() || 'CSV',
        iconHref: '/zi-sprite.svg#zi-download',
        onClick: () => csvBtn.click(),
      });
    if (jsonBtn)
      items.push({
        label: jsonBtn.textContent?.trim() || 'JSON',
        iconHref: '/zi-sprite.svg#zi-download',
        onClick: () => jsonBtn.click(),
      });
  } else {
    const dlMine = /** @type {HTMLElement | null} */ (tools?.querySelector('[data-download-mine]'));
    if (dlMine) {
      items.push({
        label: dlMine.textContent?.trim() || t('actv.download_mine', 'Download mine'),
        iconHref: '/zi-sprite.svg#zi-download',
        onClick: () => dlMine.click(),
      });
    }
  }
  items.push({
    label: t('actv.settings_of', 'History settings'),
    iconHref: '/zi-sprite.svg#zi-sliders-horizontal',
    onClick: () => showView(win, 'settings'),
  });
  openMobileSheet({ title: title(), items });
}

function syncPhoneHeader(win) {
  if (!onPhone() || !isWindowVisible(win)) return;
  const shell = /** @type {any} */ (window).kibotoPhoneShell;
  if (!shell?.setHeader) return;
  const view = win.dataset.view || 'mine';
  if (view === 'settings') {
    shell.setHeader({
      pageId: WIN_ID,
      title: t('actv.settings', 'Settings'),
      backLabel: title(),
      onBack: () => showView(win, win.dataset.last || ''),
      actions: [],
    });
    return;
  }
  shell.setHeader({
    pageId: WIN_ID,
    title: title(),
    actions: [
      {
        id: 'act-search',
        iconHref: '/zi-sprite.svg#zi-search',
        ariaLabel: t('actv.search', 'Search'),
        onClick: () => {
          const tools = win.querySelector(`[data-actapp-tools="${view}"]`);
          if (!tools) return;
          const open = tools.classList.toggle('is-searching');
          if (open) /** @type {HTMLElement | null} */ (tools.querySelector('.actlog-q'))?.focus();
        },
      },
      {
        id: 'act-more',
        iconHtml: MORE_ICON_HTML,
        ariaLabel: t('dhh.more', 'More'),
        onClick: () => openActivityMoreSheet(win),
      },
    ],
  });
}

/**
 * Opens Activity (or brings it forward).
 * @param {{ view?: string, category?: string, span?: string }} [opts] 'all' for the household's
 *   timeline, 'mine' for the person's own, 'settings' for its Settings; the default is the view
 *   the person opens on. `category` and `span` start the Household view filtered (History's links).
 */
export function openActivityApp(opts = {}) {
  const win = ensureWindow();
  if (opts?.category || opts?.span) {
    /** @type {any} */ (win)._actFilters = { category: opts.category || '', span: opts.span || 'week' };
    const all = /** @type {HTMLElement | null} */ (win.querySelector('[data-actapp-mount="all"]'));
    if (all) delete all.dataset.drawn; // drawn again with the filters asked for
  }
  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]?.el) d.register(DOCK_ID, win, ICON, title());
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = closeWindow; // the dock's own Close
    d.restore(DOCK_ID);
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  win.style.display = 'flex';
  bringToFront(win);
  if (!opts?.view && !opts?.category && !opts?.span && peekPendingAppState(DOCK_ID)) {
    applyPendingAppState(DOCK_ID);
  } else {
    showView(win, opts?.view || '');
  }
  return win;
}
setStateHooks(DOCK_ID, {
  serializeState: () => {
    const win = document.getElementById(WIN_ID);
    const activeTab = win?.querySelector?.('[data-actapp-tab][aria-selected="true"]');
    const view = activeTab?.getAttribute('data-actapp-tab') || '';
    const filters = /** @type {any} */ (win)?._actFilters || {};
    return {
      v: 1,
      view: String(view || ''),
      category: String(filters.category || ''),
      span: String(filters.span || 'week'),
    };
  },
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object') return;
    const win = document.getElementById(WIN_ID);
    if (!win) return;
    if (snap.category || snap.span) {
      /** @type {any} */ (win)._actFilters = {
        category: typeof snap.category === 'string' ? snap.category : '',
        span: typeof snap.span === 'string' && snap.span ? snap.span : 'week',
      };
    }
    showView(win, typeof snap.view === 'string' ? snap.view : '');
  },
});
