/**
 * An installed app's own page in App Center (appcv-e; boards AppsInspector and AppsInspectorPhone):
 * back to Installed, its logo, name and state, Open, Restart and Stop, and five page tabs instead of
 * the floating "Container details" and "Stack inspector" windows:
 *
 * - Overview: the Installed side panel's own content (who can open it, its data, backups, Advanced).
 * - Logs: every part's log at once or one part's, a time range, live, find, copy and download.
 * - Terminal: the app's shell, with a part picker for an app of several parts.
 * - Compose: the Compose file, its .env and its parts, with what Apply will do.
 * - Ports and folders: ports, folders, environment, limits and the Edit form (the inspector's tabs).
 *
 * Who sees which tab is the owner's (14 Dec): Logs for everyone who may look after the app here;
 * Terminal and Compose for administrators and app managers only, and the server refuses everyone
 * else (backend/api/docker.py, backend/api/app_secrets.py). On a phone Compose is read-only.
 */
import '../styles/app-page-lazy.css';
import { html, raw } from '../html.js';
import { t } from '../i18n.js';
import { showConfirmToast } from '../toast.js';
import { scrollMotion } from '../utils.js';
import { iconSvg } from './apps-icons.js';
import { closeAppSettings } from './apps-app-settings.js';

export const PAGE_TABS = ['overview', 'logs', 'terminal', 'compose', 'ports'];
/** The tabs for administrators and app managers only (owner 14 Dec). */
export const MANAGER_TABS = ['terminal', 'compose'];
/** The inspector's tabs that "Ports and folders" holds; its "Overview" reads "Details" there. */
export const PORTS_TABS = ['overview', 'ports', 'mounts', 'env', 'edit'];

const TAB_ICONS = {
  overview: 'installed',
  logs: 'M4 6h16 M4 12h16 M4 18h11',
  terminal: 'M3 5h18v14H3z M7 10l3 2-3 2 M12 15h5',
  compose: 'M8 8l-4 4 4 4 M16 8l4 4-4 4',
  ports: 'folder',
};

/** The tabs this person sees. */
export function pageTabs(canManage) {
  return PAGE_TABS.filter((id) => canManage || !MANAGER_TABS.includes(id));
}

/** A tab's name. */
export function tabName(id) {
  if (id === 'logs') return t('acv.logs', 'Logs');
  if (id === 'terminal') return t('ci.tab_terminal', 'Terminal');
  if (id === 'compose') return t('apcv.tab_compose', 'Compose');
  if (id === 'ports') return t('apcv.tab_ports', 'Ports and folders');
  return t('ci.tab_overview', 'Overview');
}

/** A phone: the page stacks, its tabs scroll sideways and Compose is read-only. */
export function onPhone() {
  if (typeof window === 'undefined') return false;
  return (
    document.body.classList.contains('phone-shell') ||
    Boolean(window.matchMedia && window.matchMedia('(max-width: 768px)').matches)
  );
}

/** The line under the name: its state, how many parts run, and that this person looks after it. */
export function stateLine(row, view, canManage) {
  const parts = row.__app ? row.parts || [] : [];
  const bits = [view.word, view.why].filter(Boolean);
  if (parts.length > 1)
    bits.push(
      t('apcv.parts_running', 'Parts running: {running} of {total}', {
        running: parts.filter((p) => p.state === 'running').length,
        total: parts.length,
      })
    );
  if (canManage) bits.push(t('apcv.you_look_after', 'you look after it'));
  return bits.join(' · ');
}

/** Open, the row's main action and Stop: the same buttons the side panel shows (ctx.top). */
function headHtml(row, ctx) {
  return html`<header class="apg-head">
    <button type="button" class="aps-back apg-back" data-apg-back>${iconSvg('back', 'aps-back-ic')}${t('aps.tab_installed', 'Installed')}</button>
    <div class="apg-id">
      <span class="apg-logo">${raw(ctx.logo || '')}</span>
      <div class="apg-words">
        <h2 class="apg-name" id="apg-title" tabindex="-1">${row.name}</h2>
        <p class="apg-state" data-look="${ctx.look || ''}" id="apg-state"><span class="apg-dot" aria-hidden="true"></span>${stateLine(row, ctx, ctx.canManage)}</p>
      </div>
      <div class="apg-acts" id="apg-acts">${raw(ctx.top || '')}
        <button type="button" class="apg-more" data-apg-more aria-label="${t('apcv.more', 'More for {name}', { name: row.name })}">${iconSvg('more', 'aps-ic')}</button>
      </div>
    </div>
  </header>`;
}

/** The strip of page tabs and, beside it, who the advanced ones are for. */
function tabsHtml(tabs, current) {
  return html`<div class="apg-tabbar">
    <div class="apg-tabs" role="tablist" aria-labelledby="apg-title" id="apg-tabs">${tabs.map(
      (id) =>
        html`<button type="button" role="tab" class="apg-tab" id="apg-tab-${id}" data-apg-tab="${id}" aria-controls="apg-panel" aria-selected="${id === current ? 'true' : 'false'}" tabindex="${id === current ? '0' : '-1'}">${iconSvg(TAB_ICONS[id], 'apg-tab-ic')}<span>${tabName(id)}</span></button>`
    )}</div>
    <button type="button" class="apg-tabs-more" data-apg-scroll aria-label="${t('apcv.more_tabs', 'More tabs')}" data-i18n-aria-label="apcv.more_tabs" tabindex="-1">${iconSvg('chevron', 'aps-ic')}</button>
    <p class="apg-tabs-note">${t('apcv.tabs_note', 'Logs, Terminal and Compose: for people who look after it')}</p>
  </div>`;
}

/**
 * The page's markup.
 * @param {any} row an app row (with parts) or one container
 * @param {{ canManage: boolean, logo?: string, top?: string, look?: string, word?: string, why?: string }} ctx
 * @param {string} tab
 */
export function pageHtml(row, ctx, tab) {
  return html`<div class="apg-page" data-apg-app="${row.name}">
    ${headHtml(row, ctx)}
    ${tabsHtml(pageTabs(ctx.canManage), tab)}
    <section class="apg-panel" role="tabpanel" id="apg-panel" aria-labelledby="apg-tab-${tab}" data-apg-panel="${tab}" data-scrollable="true"></section>
  </div>`;
}

/** @type {null | { win: HTMLElement, box: HTMLElement, row: any, ctx: any, tab: string, part: string, sub: string, view: any }} */
let _page = null;

export const appPageOpen = () => Boolean(_page);
export const appPageRow = () => (_page ? _page.row : null);
export const appPageTab = () => (_page ? _page.tab : '');

/** The parts of the app: its containers (one for a single container). */
export const partsOf = (row) => (row && row.__app ? row.parts || [] : row ? [row] : []);

/** The part a tab shows: the one picked, else the first running one, else the first. */
export function partOf(row, wanted = '') {
  const parts = partsOf(row);
  return (
    parts.find((p) => p.id === wanted || p.name === wanted) || parts.find((p) => p.state === 'running') || parts[0]
  );
}

/** A part picker for the tabs that show one part (Terminal, Ports and folders). */
export function partPickerHtml(row, chosen) {
  const parts = partsOf(row);
  if (parts.length < 2) return '';
  return html`<label class="apg-pick"><span class="sr-only">${t('fmcfg.parts', 'Part')}</span>
    <select class="apg-select" data-apg-part>${parts.map(
      (p) => html`<option value="${p.id}" ${p.id === chosen ? 'selected' : ''}>${p.service || p.name}</option>`
    )}</select></label>`;
}

/** Leaves what the tab shows: its timers, its stream, the inspector put back. */
function leaveTab() {
  if (!_page) return;
  try {
    _page.view?.dispose?.();
  } catch (_) {}
  _page.view = null;
}

/** Whether a tab holds changes not saved yet (the Compose editor). */
const dirty = () => Boolean(_page?.view?.dirty?.());

/** Asks before leaving unsaved changes; runs `go` when nothing would be lost or the person agrees. */
function leaving(go) {
  if (!dirty()) return go();
  showConfirmToast(
    t('apv.stk_leave_title', 'Leave without saving?'),
    t(
      'apv.stk_leave_msg',
      'Your changes to the file are lost. Press Cancel to keep editing, then “Apply changes” or “Save the file only”.'
    ),
    () => go(),
    null,
    {
      okText: t('apv.stk_leave_ok', 'Leave without saving'),
      cancelText: t('common.cancel', 'Cancel'),
      destructive: true,
    }
  );
}

/** Shows one tab: its own code fills the panel (the heavier tabs load when first opened). */
export async function showPageTab(tab, opts = {}) {
  if (!_page) return;
  const page = _page;
  const tabs = pageTabs(page.ctx.canManage);
  const id = tabs.includes(tab) ? tab : 'overview';
  leaveTab();
  page.tab = id;
  if (opts.part) page.part = opts.part;
  if (opts.sub) page.sub = opts.sub;
  for (const b of page.box.querySelectorAll('[data-apg-tab]')) {
    const on = /** @type {HTMLElement} */ (b).dataset.apgTab === id;
    b.setAttribute('aria-selected', on ? 'true' : 'false');
    b.setAttribute('tabindex', on ? '0' : '-1');
  }
  const panel = /** @type {HTMLElement} */ (page.box.querySelector('#apg-panel'));
  panel.setAttribute('aria-labelledby', `apg-tab-${id}`);
  panel.dataset.apgPanel = id;
  panel.textContent = '';
  page.view = await mountTab(id, panel, page);
}

/** Fills the panel of one tab; resolves the tab's view ({dispose, dirty}) or null. */
async function mountTab(id, panel, page) {
  const { row, ctx } = page;
  if (id === 'overview') {
    ctx.overview(panel);
    return { dispose: () => closeAppSettings() }; // the side panel's content: forgotten, not shown elsewhere
  }
  if (id === 'logs') {
    const m = await import('./app-page-logs.js');
    return m.mountLogs(panel, partsOf(row), { phone: onPhone() });
  }
  if (id === 'compose') {
    const m = await import('./app-page-compose.js');
    return m.mountCompose(panel, row, { ...ctx.compose, phone: onPhone(), part: partOf(row, page.part) });
  }
  return mountInspectorTab(id, panel, page);
}

/** Terminal and "Ports and folders": the inspector's own tabs, inside the page. */
async function mountInspectorTab(id, panel, page) {
  const part = partOf(page.row, page.part);
  if (!part) return null;
  const terminal = id === 'terminal';
  const note = page.ctx.needsPassword
    ? t('apcv.term_admin', 'Opening it asks an administrator’s password')
    : t('apcv.term_own_user', 'Runs as the app’s own user');
  panel.innerHTML = html`<div class="apg-tool">
      ${partPickerHtml(page.row, part.id)}
      ${terminal ? html`<p class="apg-tool-note">${note}</p><button type="button" class="aps-pill apg-clear" data-apg-clear>${t('ci.clear', 'Clear')}</button>` : ''}
    </div>
    <div class="apg-inspector${terminal ? ' is-terminal' : ''}" id="apg-inspector"></div>`;
  const m = await import('./container-modal.js');
  const host = /** @type {HTMLElement} */ (panel.querySelector('#apg-inspector'));
  const tabs = terminal ? ['terminal'] : PORTS_TABS;
  const sub = terminal ? 'terminal' : PORTS_TABS.includes(page.sub) ? page.sub : 'ports';
  await m.embedContainerInspector(host, part.id, part.name, sub, tabs);
  return { dispose: () => m.releaseContainerInspector(), clear: () => m.clearTerminal() };
}

/** Keys on the tab strip: arrows and Home/End move between tabs (WAI-ARIA tabs). */
function onTabKey(e) {
  const btn = e.target instanceof Element ? e.target.closest('[data-apg-tab]') : null;
  if (!btn || !_page) return;
  const all = /** @type {HTMLElement[]} */ ([..._page.box.querySelectorAll('[data-apg-tab]')]);
  const i = all.indexOf(/** @type {HTMLElement} */ (btn));
  const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: all.length - 1 }[e.key];
  if (to === undefined) return;
  e.preventDefault();
  const next = all[(to + all.length) % all.length];
  next.focus();
  leaving(() => showPageTab(next.dataset.apgTab || 'overview'));
}

/** Clicks on the page: back, a tab, a part, more, Clear, the tab strip's "more" cue. */
function onPageClick(e) {
  const el = e.target instanceof Element ? e.target : null;
  if (!el || !_page) return;
  const tab = /** @type {HTMLElement | null} */ (el.closest('[data-apg-tab]'));
  if (tab) return leaving(() => showPageTab(tab.dataset.apgTab || 'overview'));
  if (el.closest('[data-apg-back]')) return closeAppPage();
  const more = /** @type {HTMLElement | null} */ (el.closest('[data-apg-more]'));
  if (more) return _page.ctx.more?.(more);
  if (el.closest('[data-apg-clear]')) return _page.view?.clear?.();
  if (el.closest('[data-apg-scroll]')) {
    const strip = _page.box.querySelector('#apg-tabs');
    strip?.scrollBy?.({ left: 160, behavior: scrollMotion() });
  }
}

function onPageChange(e) {
  const sel = /** @type {HTMLSelectElement} */ (e.target);
  if (!_page || !sel?.matches?.('[data-apg-part]')) return;
  showPageTab(_page.tab, { part: sel.value });
}

/**
 * Opens an app's page in Installed, in the list's place.
 * @param {HTMLElement} win the App Center window
 * @param {any} row
 * @param {{ canManage: boolean, overview: (box: HTMLElement) => unknown, more?: (anchor: HTMLElement) => unknown, onClose?: () => unknown, logo?: string, top?: string, look?: string, word?: string, why?: string, needsPassword?: boolean, compose?: any }} ctx
 * @param {string} [tab]
 * @param {{ part?: string, sub?: string }} [opts]
 */
export async function openAppPage(win, row, ctx, tab = 'overview', opts = {}) {
  const box = /** @type {HTMLElement | null} */ (win.querySelector('#aps-inspect'));
  if (!box) return false;
  if (_page) leaveTab();
  _page = { win, box, row, ctx, tab, part: opts.part || '', sub: opts.sub || '', view: null };
  box.innerHTML = String(pageHtml(row, ctx, tab));
  box.hidden = false;
  win.querySelector('#aps-installed')?.classList.add('aps-inspect-on');
  if (document.body.classList.contains('phone-shell')) {
    /** @type {any} */ (globalThis).kibotoPhoneShell?.setHeader?.({
      pageId: win.id || 'containers-manager-window',
      title: row.name || '',
      onBack: () => closeAppPage(),
    });
  }
  if (!box.dataset.bound) {
    box.dataset.bound = '1';
    box.addEventListener('click', onPageClick);
    box.addEventListener('keydown', onTabKey);
    box.addEventListener('change', onPageChange);
  }
  /** @type {HTMLElement | null} */ (box.querySelector('#apg-title'))?.focus();
  await showPageTab(tab);
  return true;
}

/** The page's header again (its state, its buttons) after the list was read again. */
export function refreshAppPage(row, ctx) {
  if (!_page || !row || row.name !== _page.row.name) return;
  _page.row = row;
  _page.ctx = { ..._page.ctx, ...ctx };
  const state = _page.box.querySelector('#apg-state');
  if (state) {
    state.setAttribute('data-look', ctx.look || '');
    state.innerHTML = String(
      html`<span class="apg-dot" aria-hidden="true"></span>${stateLine(row, _page.ctx, _page.ctx.canManage)}`
    );
  }
  const acts = _page.box.querySelector('#apg-acts');
  const more = acts?.querySelector('[data-apg-more]');
  if (acts && more && ctx.top !== undefined && !acts.contains(document.activeElement)) {
    acts.innerHTML = String(ctx.top || '');
    acts.append(more);
  }
}

/** Back to Installed (asks first when the Compose editor holds changes); `force` asks nothing. */
export function closeAppPage(force = false) {
  if (!_page) return false;
  const done = () => {
    if (!_page) return;
    const { win, box, ctx } = _page;
    leaveTab();
    _page = null;
    box.hidden = true;
    box.textContent = '';
    win.querySelector('#aps-installed')?.classList.remove('aps-inspect-on');
    /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(win.id || 'containers-manager-window');
    ctx.onClose?.();
  };
  if (force) done();
  else leaving(done);
  return true;
}

/** Tests: no page. */
export function _resetAppPageForTesting() {
  _page = null;
}
