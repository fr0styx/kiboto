// The Hardware panel behind the top-bar button (owner, 25 Nov): the Hardware page's own sections,
// moved into a panel that slides in, with a tab for each kind of hardware this machine has. They are
// the same elements as on the page (one set of controls, so the two can never disagree), and they go
// back to the page when the panel closes. On a phone the panel covers the screen.
import '../styles/hardware-drawer.css'; // loads with the panel, not on every page
import { t } from '../i18n.js';
import { ensureManagementDom, isManagementDomReady } from '../management-dom.js';
import { state } from '../state.js';

/** Each tab and the Hardware page sections it shows (management-window.html), in the Front panel
 *  app's order and words after Cooling (frontcv-c). The Front panel app moves the same sections in
 *  while it is open: one set of controls, wherever it shows. */
export const TABS = {
  cooling: { label: ['hwd.tab_cooling', 'Cooling and fans'], panes: ['mgmt-pane-unraid', 'mgmt-pane-hardware-fans'] },
  screen: { label: ['hwd.tab_screen', 'Front screen'], panes: ['mgmt-pane-hardware-lcd'], app: 'screen' },
  lights: { label: ['front.light', 'Front light'], panes: ['mgmt-pane-hardware-led'], app: 'light' },
  copies: { label: ['hwo.tab_copy', 'Copy button'], panes: ['mgmt-pane-hardware-copy', 'mgmt-pane-copy'], app: 'copy' },
};

let _open = null; // { tabs, active, moved: [{ pane, marker }], returnFocus, onKey }
let _openGen = 0;

export function isOpen() {
  return Boolean(_open);
}

function el(tag, props = {}, kids = []) {
  const n = document.createElement(tag);
  Object.assign(n, props);
  for (const k of kids) n.append(k);
  return n;
}

function shell() {
  let drawer = document.getElementById('hw-drawer');
  if (drawer) return drawer;
  const backdrop = el('div', { id: 'hw-drawer-backdrop', className: 'hwd-backdrop' });
  backdrop.addEventListener('click', () => closeHardwareDrawer());
  const sub = el('div', { className: 'drawer-sub hwd-sub' }, [
    el('span', { id: 'hwd-nas', textContent: nasName() }),
    ' • ',
    el('span', { textContent: t('hwd.title', 'Hardware') }),
  ]);
  const title = el('h2', { id: 'hwd-title', className: 'drawer-title', textContent: t('hwd.title', 'Hardware') });
  const desc = el('p', { id: 'hwd-desc', className: 'drawer-subdesc' });
  const close = el('button', { type: 'button', className: 'btn-icon hwd-close', textContent: '✕' });
  close.setAttribute('aria-label', t('hwd.close', 'Close'));
  close.addEventListener('click', () => closeHardwareDrawer());
  const tablist = el('div', { className: 'drawer-tabs-nav hwd-tabs' });
  tablist.setAttribute('role', 'tablist');
  tablist.setAttribute('aria-labelledby', 'hwd-title');
  tablist.addEventListener('keydown', onTabKeys);
  const body = el('div', { id: 'hwd-panel', className: 'hwd-body' });
  body.setAttribute('role', 'tabpanel');
  body.tabIndex = -1;
  drawer = el('aside', { id: 'hw-drawer', className: 'hwd' }, [
    el('div', { className: 'drawer-header hwd-head' }, [el('div', {}, [sub, title, desc]), close]),
    tablist,
    body,
  ]);
  drawer.setAttribute('role', 'dialog');
  drawer.setAttribute('aria-modal', 'true');
  drawer.setAttribute('aria-labelledby', 'hwd-title');
  drawer.hidden = true;
  backdrop.hidden = true;
  document.body.append(backdrop, drawer);
  return drawer;
}

/** The server's name, as the old drawer showed it; "NAS" until it is known. */
function nasName() {
  const known = document.getElementById('drawer-nas-name');
  return (known && known.textContent.trim()) || 'NAS';
}

function showTab(id) {
  if (!_open || !_open.tabs.includes(id)) return;
  _open.active = id;
  const drawer = document.getElementById('hw-drawer');
  // the header says what the tab is, in the words of its first section (whose own heading is hidden)
  const first = document.getElementById(TABS[id].panes[0]);
  document.getElementById('hwd-title').textContent = t(...TABS[id].label);
  const words = first && first.querySelector('.mgmt-card-intro-desc');
  document.getElementById('hwd-desc').textContent = words ? words.textContent.trim() : '';
  document.getElementById('hwd-nas').textContent = nasName();
  for (const btn of drawer.querySelectorAll('.hwd-tab')) {
    const on = btn.dataset.tab === id;
    btn.setAttribute('aria-selected', String(on));
    btn.tabIndex = on ? 0 : -1;
    if (on) document.getElementById('hwd-panel').setAttribute('aria-labelledby', btn.id);
  }
  for (const group of drawer.querySelectorAll('.hwd-group')) group.hidden = group.dataset.tab !== id;
}

function onTabKeys(e) {
  if (!_open || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
  const tabs = _open.tabs;
  const i = tabs.indexOf(_open.active);
  const next =
    e.key === 'Home'
      ? 0
      : e.key === 'End'
        ? tabs.length - 1
        : (i + (e.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
  e.preventDefault();
  showTab(tabs[next]);
  document.getElementById(`hwd-tab-${tabs[next]}`)?.focus();
}

function focusables(root) {
  return [...root.querySelectorAll('button, [href], input, select, textarea, [tabindex]')].filter(
    (n) => !n.disabled && n.tabIndex >= 0 && !n.closest('[hidden], [inert]') && n.getClientRects().length
  );
}

// Pop-ups the panel's own sections open (Save preset, a folder to copy to) and questions come in
// front of the panel; Settings, the page it may have been opened from, stays behind it
const POPUPS = '.smart-modal-backdrop:not(#management-modal-overlay), #confirm-toast-modal, .prompt-toast-modal';

function popupAbove(drawer) {
  return [...document.querySelectorAll(POPUPS)].some((n) => {
    if (drawer.contains(n)) return false;
    const st = getComputedStyle(n);
    return st.display !== 'none' && st.visibility !== 'hidden' && parseFloat(st.opacity) > 0.05;
  });
}

function onKey(e) {
  if (!_open) return;
  const drawer = document.getElementById('hw-drawer');
  // Escape (and the phone's Back, which sends it) is the pop-up's while one is open over the panel:
  // closing the panel under it left the pop-up alone on the page
  // Tab too: a pop-up over the panel keeps its own focus; pulling it back into the panel trapped it
  if ((e.key === 'Escape' || e.key === 'Tab') && popupAbove(drawer)) return;
  if (e.key === 'Escape') {
    // the panel is on top: Escape closes it and nothing behind it
    e.preventDefault();
    e.stopImmediatePropagation();
    closeHardwareDrawer();
  } else if (e.key === 'Tab') {
    const list = focusables(drawer);
    if (!list.length) return;
    const first = list[0];
    const last = list[list.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && (document.activeElement === last || !drawer.contains(document.activeElement))) {
      e.preventDefault();
      first.focus();
    }
  }
}

function pageNote() {
  const page = document.getElementById('mgmt-sec-hardware');
  if (!page || document.getElementById('hwd-page-note')) return;
  const show = el('button', {
    type: 'button',
    className: 'btn-pill-toggle is-small',
    textContent: t('hwd.show_here', 'Show them here'),
  });
  show.addEventListener('click', () => closeHardwareDrawer());
  const note = el('p', { id: 'hwd-page-note', className: 'hwd-page-note' }, [
    el('span', { textContent: t('hwd.page_note', 'These settings are open in the Hardware panel.') }),
    ' ',
    show,
  ]);
  page.prepend(note);
}

/** "Open Front panel" at the top of a section the app holds too: the panel closes (its sections go
 *  back) and the app opens on the same tab, with the pages and the live screen the panel has not. */
function appLink(tab) {
  const btn = el('button', { type: 'button', className: 'btn-pill-toggle hwd-app-link' });
  btn.textContent = t('hwd.open_app', 'Open Front Panel');
  btn.addEventListener('click', () => {
    closeHardwareDrawer();
    import('./front-screen-app.js').then((m) => m.openFrontScreenApp({ tab })).catch(() => {});
  });
  return btn;
}

/**
 * Opens the panel with a tab for each of `sections` (ids of TABS, in that order), on `tab` or the
 * first. Nothing opens when the list is empty. `hasApp`: the machine has the Front panel app (a front
 * screen Kiboto drives), so its sections carry a button to it.
 */
function showDrawerLoading(body) {
  const wrap = el('div', { className: 'kb-section-loading' });
  wrap.setAttribute('role', 'status');
  wrap.setAttribute('aria-busy', 'true');
  for (let i = 0; i < 3; i += 1) wrap.append(el('span', { className: 'kb-skeleton kb-skeleton-row' }));
  body.replaceChildren(wrap);
}

export async function openHardwareDrawer(sections, tab = null, hasApp = false) {
  const tabs = Object.keys(TABS).filter((id) => (sections || []).includes(id));
  if (!tabs.length) return false;
  if (_open) closeHardwareDrawer();
  const gen = ++_openGen;
  const returnFocus = document.activeElement;
  const targetTab = tabs.includes(tab) ? tab : tabs[0];
  const drawer = shell();
  const backdrop = document.getElementById('hw-drawer-backdrop');
  const tablist = drawer.querySelector('.hwd-tabs');
  const body = document.getElementById('hwd-panel');
  // Unhide immediately so cold taps feel instantaneous while chunks load in parallel
  const cold = !isManagementDomReady();
  _open = { tabs, active: targetTab, moved: [], returnFocus };
  document.getElementById('hwd-title').textContent = t(...TABS[targetTab].label);
  document.getElementById('hwd-nas').textContent = nasName();
  if (cold) showDrawerLoading(body);
  document.addEventListener('keydown', onKey, true);
  drawer.hidden = false;
  backdrop.hidden = false;
  document.body.classList.add('hwd-is-open');
  requestAnimationFrame(() => {
    if (gen !== _openGen) return;
    drawer.classList.add('open');
    backdrop.classList.add('open');
  });
  // Fetch shell DOM and all needed controllers in parallel instead of sequentially
  const needSettings = tabs.some((id) => id !== 'cooling');
  const needCopies = tabs.includes('copies');
  let domOk = true;
  const [, mgmt, settingsMod, dashMod] = await Promise.all([
    ensureManagementDom().catch(() => {
      domOk = false;
    }),
    import('./management.js').catch(() => null),
    needSettings ? import('./settings.js').catch(() => null) : Promise.resolve(null),
    needCopies ? import('./dashboard.js').catch(() => null) : Promise.resolve(null),
  ]);
  if (gen !== _openGen || !_open) return false;
  if (!domOk) {
    closeHardwareDrawer();
    return false;
  }
  await Promise.all([
    mgmt && typeof mgmt.prepareHardwarePage === 'function'
      ? Promise.resolve(mgmt.prepareHardwarePage()).catch(() => {})
      : Promise.resolve(),
    settingsMod && typeof settingsMod.initSettingsOnce === 'function'
      ? Promise.resolve(settingsMod.initSettingsOnce()).catch(() => false)
      : Promise.resolve(),
    dashMod && typeof dashMod.updateMediaSlots === 'function'
      ? Promise.resolve(dashMod.updateMediaSlots(state.latestStats?.media_slots)).catch(() => {})
      : Promise.resolve(),
  ]);
  if (gen !== _openGen || !_open) return false;
  tablist.replaceChildren();
  body.replaceChildren();
  const moved = [];
  for (const id of tabs) {
    const btn = el('button', { type: 'button', id: `hwd-tab-${id}`, className: 'hwd-tab' });
    btn.textContent = t(...TABS[id].label);
    btn.dataset.tab = id;
    btn.setAttribute('role', 'tab');
    btn.setAttribute('aria-controls', 'hwd-panel');
    btn.addEventListener('click', () => showTab(id));
    tablist.append(btn);
    const group = el('div', { className: 'hwd-group' });
    group.dataset.tab = id;
    if (TABS[id].app && hasApp) group.append(appLink(TABS[id].app));
    for (const paneId of TABS[id].panes) {
      const pane = document.getElementById(paneId);
      if (!pane) continue;
      const marker = document.createComment(`hw-drawer: ${paneId}`);
      pane.before(marker);
      // the header names the tab: its first section's own heading (some set display inline) rests
      const intro = paneId === TABS[id].panes[0] ? pane.querySelector(':scope > .mgmt-card-intro') : null;
      moved.push({ pane, marker, display: pane.style.display, intro, introDisplay: intro ? intro.style.display : '' });
      group.append(pane);
      pane.style.display = ''; // the page hides a section inline; in the panel its group decides
      if (intro) intro.style.display = 'none';
    }
    body.append(group);
  }
  _open = { tabs, active: tabs[0], moved, returnFocus };
  showTab(targetTab);
  pageNote();
  document.getElementById(`hwd-tab-${_open.active}`)?.focus();
  return true;
}

/** Closes the panel: every section goes back to its place on the Hardware page. */
export function closeHardwareDrawer() {
  _openGen += 1;
  if (!_open) return;
  const { moved, returnFocus } = _open;
  _open = null;
  document.removeEventListener('keydown', onKey, true);
  for (const { pane, marker, display, intro, introDisplay } of moved) {
    marker.replaceWith(pane);
    pane.style.display = display;
    if (intro) intro.style.display = introDisplay;
  }
  document.getElementById('hwd-page-note')?.remove();
  document.querySelector('#hw-drawer .hwd-tabs')?.replaceChildren();
  document.getElementById('hwd-panel')?.replaceChildren();
  const drawer = document.getElementById('hw-drawer');
  const backdrop = document.getElementById('hw-drawer-backdrop');
  drawer?.classList.remove('open');
  backdrop?.classList.remove('open');
  if (drawer) drawer.hidden = true;
  if (backdrop) backdrop.hidden = true;
  document.body.classList.remove('hwd-is-open');
  if (returnFocus && typeof returnFocus.focus === 'function' && document.contains(returnFocus)) returnFocus.focus();
}
