/**
 * Tabs and split view in one File Explorer window (FM phase 2). A window holds tabs; each tab holds
 * one pane, or two side by side (split view, F3). Every pane has its own folder, history, selection
 * and search (fm-pane.js). The window shows one tab at a time; the panes of the others keep their
 * state and read their folder again when their tab comes back. The tabs and the split of each
 * window are kept in this browser, per person, and come back with the window after a reload.
 * A phone has no split view, and its tabs are a small switcher instead of a strip.
 */
import { t } from '../i18n.js';
import { isCompact } from '../device.js';
import { showBottomSheet, showToast } from '../toast.js';
import { ExplorerPane } from './fm-pane.js';
import { shownFolderName } from './file-kind.js';
import { currentUser } from './fm-view-prefs.js';

const KEY = 'kiboto_fm_tabs';
const TAB_DRAG = 'application/x-kiboto-fm-tab';
export const MAX_TABS = 20;

/** @typedef {{ left: ExplorerPane, right: ExplorerPane | null, focus: number }} Tab */

/** The tabs of one window, in order, and which one is shown. */
export class TabSet {
  /** @param {ExplorerPane} first */
  constructor(first) {
    /** @type {Tab[]} */
    this.tabs = [{ left: first, right: null, focus: 0 }];
    this.active = 0;
  }

  /** @returns {Tab} */
  get current() {
    return this.tabs[this.active];
  }

  /** Puts a tab after `after` (the shown one by default); returns its place. */
  add(tab, after = this.active) {
    const at = Math.min(this.tabs.length, Math.max(0, after + 1));
    this.tabs.splice(at, 0, tab);
    if (at <= this.active) this.active++;
    return at;
  }

  /** Takes tab `i` away (never the last one); the one shown moves to its neighbour. */
  close(i) {
    if (this.tabs.length <= 1 || i < 0 || i >= this.tabs.length) return false;
    this.tabs.splice(i, 1);
    if (i < this.active || this.active >= this.tabs.length) this.active = Math.max(0, this.active - 1);
    return true;
  }

  /** Moves tab `from` to place `to`; the shown tab stays shown. */
  move(from, to) {
    const n = this.tabs.length;
    if (from === to || from < 0 || to < 0 || from >= n || to >= n) return false;
    const shown = this.tabs[this.active];
    const [tab] = this.tabs.splice(from, 1);
    this.tabs.splice(to, 0, tab);
    this.active = this.tabs.indexOf(shown);
    return true;
  }

  toJSON() {
    return {
      active: this.active,
      tabs: this.tabs.map((tab) => ({
        paths: tab.right ? [tab.left.currentPath, tab.right.currentPath] : [tab.left.currentPath],
        focus: tab.right ? tab.focus : 0,
      })),
    };
  }
}

/** The window's tabs; the first is made from the pane the window already has. */
export function tabsOf(win) {
  const host = win.host || win;
  if (!host.tabSet) host.tabSet = new TabSet(host.pane);
  return host.tabSet;
}

function folderName(path) {
  const name = String(path || '')
    .split('/')
    .filter(Boolean)
    .pop();
  return name ? shownFolderName(name) : '/';
}

/** What a tab says: its folder, or both folders in split view. */
export function tabTitle(tab) {
  const left = folderName(tab.left.currentPath);
  return tab.right ? `${left} | ${folderName(tab.right.currentPath)}` : left;
}

// ---- kept in this browser, per person ----

function userName() {
  const u = currentUser();
  return String(u?.username || u?.user?.username || '');
}

function readAll() {
  const blank = { user: userName(), windows: {} };
  try {
    const all = JSON.parse(localStorage.getItem(KEY) || 'null');
    return all && typeof all === 'object' && all.user === blank.user && all.windows ? all : blank;
  } catch {
    return blank;
  }
}

function writeAll(all) {
  try {
    if (Object.keys(all.windows).length) localStorage.setItem(KEY, JSON.stringify(all));
    else localStorage.removeItem(KEY);
  } catch {
    /* a private window: the tabs last until the page closes */
  }
}

/** Keeps a window's tabs now; a window with one plain tab keeps nothing. */
export function saveTabs(win) {
  const host = win.host || win;
  if (!host.dockId || !host.tabSet) return;
  const all = readAll();
  const set = host.tabSet;
  if (set.tabs.length === 1 && !set.current.right) delete all.windows[host.dockId];
  else all.windows[host.dockId] = set.toJSON();
  writeAll(all);
}

/** Keeps a window's tabs a moment later, once for many changes. */
export function saveTabsSoon(win) {
  const host = win.host || win;
  clearTimeout(host._tabsSaveTimer);
  host._tabsSaveTimer = setTimeout(() => saveTabs(host), 200);
}

/** What was kept for a window, checked, or null. */
export function loadTabs(dockId) {
  const saved = readAll().windows[dockId];
  if (!saved || !Array.isArray(saved.tabs)) return null;
  const ok = (p) => typeof p === 'string' && p.startsWith('/');
  const tabs = saved.tabs
    .filter((s) => s && Array.isArray(s.paths) && ok(s.paths[0]))
    .slice(0, MAX_TABS)
    .map((s) => ({ paths: ok(s.paths[1]) ? [s.paths[0], s.paths[1]] : [s.paths[0]], focus: s.focus === 1 ? 1 : 0 }));
  if (!tabs.length) return null;
  const active = Number.isInteger(saved.active) && saved.active >= 0 && saved.active < tabs.length ? saved.active : 0;
  return { active, tabs };
}

/** A window closed for good: its tabs are not brought back. */
export function forgetTabs(dockId) {
  const all = readAll();
  if (!(dockId in all.windows)) return;
  delete all.windows[dockId];
  writeAll(all);
}

/**
 * Rebuilds a window's tabs from what was kept; returns the folder its shown tab opens, or null when
 * nothing was kept. The second pane of the shown tab opens after the window (afterOpen).
 */
export function restoreTabs(win) {
  const saved = loadTabs(win.dockId);
  if (!saved) return null;
  const set = new TabSet(new ExplorerPane(saved.tabs[0].paths[0]));
  set.tabs = saved.tabs.map((s) => ({
    left: new ExplorerPane(s.paths[0]),
    right: s.paths[1] ? new ExplorerPane(s.paths[1]) : null,
    focus: s.focus,
  }));
  set.active = saved.active;
  win.tabSet = set;
  win.pane = set.current.left;
  return win.pane.currentPath;
}

/** After a window opened: the shown tab's second pane, and the strip. */
export function afterOpen(win) {
  const tab = tabsOf(win).current;
  if (tab.right && !isCompact()) win.openSplit?.(tab.right);
  renderTabs(win);
}

// ---- what the person does ----

/** Remembers where the shown tab's lists were and stops what they were still reading. */
function leaveTab(win) {
  const tab = tabsOf(win).current;
  if (!tab) return;
  tab.left.scrollTop = win.viewport?.scrollTop || 0;
  if (tab.right && win.splitSide) tab.right.scrollTop = win.splitSide.viewport?.scrollTop || 0;
  for (const ctl of [win.abortController, win.searchAbortController]) {
    try {
      ctl?.abort();
    } catch (_) {}
  }
}

/** Shows tab `i`: its panes come on screen and read their folders again. */
export function showTab(win, i, force = false) {
  const host = win.host || win;
  const set = tabsOf(host);
  if (!set.tabs[i] || (i === set.active && !force)) return false;
  if (!force) leaveTab(host);
  set.active = i;
  const tab = set.current;
  host.pane = tab.left;
  host.showPane?.();
  if (tab.right && !isCompact()) host.openSplit?.(tab.right);
  else host.closeSplit?.();
  renderTabs(host);
  saveTabsSoon(host);
  return true;
}

/** A new tab after the shown one, at `path` (the folder in view by default), shown at once. */
export function newTab(win, path = null) {
  const host = win.host || win;
  const set = tabsOf(host);
  if (set.tabs.length >= MAX_TABS) {
    showToast(
      t('fmtab.too_many', '{n, plural, one {A window holds at most # tab.} other {A window holds at most # tabs.}}', {
        n: MAX_TABS,
      }),
      'info'
    );
    return null;
  }
  const at = set.add({ left: new ExplorerPane(path || win.currentPath || host.currentPath), right: null, focus: 0 });
  showTab(host, at);
  return set.tabs[at];
}

/** Closes tab `i` (the shown one by default); the last tab stays. */
export function closeTab(win, i = null) {
  const host = win.host || win;
  const set = tabsOf(host);
  const which = i === null ? set.active : i;
  if (set.tabs.length <= 1 || !set.tabs[which]) return false;
  const wasShown = which === set.active;
  if (wasShown) leaveTab(host);
  set.close(which);
  if (wasShown) showTab(host, set.active, true);
  else {
    renderTabs(host);
    saveTabsSoon(host);
  }
  return true;
}

/** F3: a second pane beside the first, or back to one. Never on a phone. */
export function toggleSplit(win) {
  const host = win.host || win;
  if (isCompact()) {
    showToast(t('fmtab.no_split_phone', 'Split view needs a wider screen.'), 'info');
    return false;
  }
  const tab = tabsOf(host).current;
  if (host.splitSide) {
    tab.right = null;
    tab.focus = 0;
    host.closeSplit?.();
  } else {
    tab.right = new ExplorerPane(host.currentPath);
    host.openSplit?.(tab.right);
  }
  renderTabs(host);
  saveTabsSoon(host);
  return true;
}

/** The keys of tabs and split view: Ctrl+T / Ctrl+W where the browser lets them through, and
 *  Ctrl+Alt+T / Ctrl+Alt+W always (a browser keeps Ctrl+T and Ctrl+W for its own tabs); Ctrl+Tab
 *  or Ctrl+Alt+PageDown / PageUp to the next or previous tab; F3 for split view. */
export function isTabKey(e) {
  if (!e) return false;
  const mod = e.ctrlKey || e.metaKey;
  const code = String(e.code || '');
  const k = String(e.key || '').toLowerCase();
  if (e.key === 'F3') return !mod && !e.altKey;
  if (mod && !e.shiftKey && (k === 't' || k === 'w' || code === 'KeyT' || code === 'KeyW')) return true;
  if (mod && e.key === 'Tab') return true;
  return Boolean(mod && e.altKey && (e.key === 'PageDown' || e.key === 'PageUp'));
}

/** Handles a key of tabs and split view for the pane `win` (a window or its second pane). */
export function tabKey(win, e) {
  if (!isTabKey(e)) return false;
  const host = win.host || win;
  e.preventDefault();
  e.stopPropagation();
  const k = String(e.key || '').toLowerCase();
  const code = String(e.code || '');
  if (e.key === 'F3') toggleSplit(host);
  else if (k === 't' || code === 'KeyT') newTab(host, win.currentPath);
  else if (k === 'w' || code === 'KeyW') closeTab(host);
  else {
    const set = tabsOf(host);
    const step = e.key === 'Tab' ? (e.shiftKey ? -1 : 1) : e.key === 'PageDown' ? 1 : -1;
    const n = set.tabs.length;
    showTab(host, (set.active + step + n) % n);
  }
  return true;
}

// ---- the strip ----

/** Tab dragged onto tab `to`: moved there. Files dragged from a list onto a tab: moved or copied into its folder. */
export function dropOnTab(win, to, e) {
  const host = win.host || win;
  const set = tabsOf(host);
  const dt = e.dataTransfer;
  const moved = dt?.getData ? String(dt.getData(TAB_DRAG) || '') : '';
  if (moved) {
    const [id, from] = moved.split(':');
    if (id === host.id && set.move(Number(from), to)) {
      renderTabs(host);
      saveTabsSoon(host);
    }
    return;
  }
  const tab = set.tabs[to];
  if (tab) host.dropOnto?.(e, tab.left.currentPath);
}

function draggable(win, el, i) {
  el.draggable = true;
  el.addEventListener('dragstart', (e) => {
    e.dataTransfer?.setData(TAB_DRAG, `${(win.host || win).id}:${i}`);
    if (e.dataTransfer) e.dataTransfer.effectAllowed = 'copyMove';
    el.classList.add('is-dragging');
  });
  el.addEventListener('dragend', () => el.classList.remove('is-dragging'));
  el.addEventListener('dragover', (e) => {
    e.preventDefault();
    el.classList.add('fm-tab-drop');
  });
  el.addEventListener('dragleave', () => el.classList.remove('fm-tab-drop'));
  el.addEventListener('drop', (e) => {
    e.preventDefault();
    e.stopPropagation();
    el.classList.remove('fm-tab-drop');
    dropOnTab(win, i, e);
  });
}

function tabEl(win, tab, i, shown) {
  const name = tabTitle(tab);
  const wrap = document.createElement('div');
  wrap.className = `fm-tab${shown ? ' is-active' : ''}`;
  wrap.dataset.tab = String(i);
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'fm-tab-btn';
  btn.textContent = name;
  btn.title = tab.right ? `${tab.left.currentPath}\n${tab.right.currentPath}` : tab.left.currentPath;
  if (shown) btn.setAttribute('aria-current', 'true');
  btn.addEventListener('click', () => showTab(win, i));
  btn.addEventListener('auxclick', (e) => {
    if (e.button !== 1) return;
    e.preventDefault();
    closeTab(win, i); // a middle click closes it, as in a browser
  });
  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'fm-tab-close';
  close.textContent = '✕';
  const label = t('fmtab.close_named', 'Close the tab {name}', { name });
  close.title = label;
  close.setAttribute('aria-label', label);
  close.addEventListener('click', (e) => {
    e.stopPropagation();
    closeTab(win, i);
  });
  wrap.append(btn, close);
  draggable(win, wrap, i);
  return wrap;
}

/** Draws the strip (two tabs or more), or on a phone the switcher's count. */
export function renderTabs(win) {
  const host = win.host || win;
  const el = host.windowEl;
  if (!el) return;
  const set = tabsOf(host);
  const many = set.tabs.length > 1;
  const phone = isCompact();
  const strip = /** @type {HTMLElement | null} */ (el.querySelector(':scope > .fm-tabs'));
  if (strip) {
    strip.hidden = !many || phone;
    if (!strip.hidden) {
      const add = document.createElement('button');
      add.type = 'button';
      add.className = 'fm-tab-new';
      add.textContent = '+';
      const label = t('fmtab.new_tab', 'New tab (Ctrl+Alt+T)');
      add.title = label;
      add.setAttribute('aria-label', label);
      add.addEventListener('click', () => newTab(host));
      strip.replaceChildren(...set.tabs.map((tab, i) => tabEl(host, tab, i, i === set.active)), add);
    }
  }
  const phoneBtn = /** @type {HTMLElement | null} */ (el.querySelector('.fm-tabs-phone'));
  if (phoneBtn) {
    phoneBtn.hidden = !(many && phone);
    phoneBtn.textContent = String(set.tabs.length);
    const label = t('fmtab.tabs_n', '{n, plural, one {# tab} other {# tabs}}', { n: set.tabs.length });
    phoneBtn.title = label;
    phoneBtn.setAttribute('aria-label', label);
  }
  el.classList.toggle('fm-has-tabs', many && !phone);
  el.classList.toggle('fm-split', Boolean(host.splitSide));
  const splitBtn = el.querySelector(':scope > .fm-toolbar .fm-split-btn');
  splitBtn?.classList.toggle('active', Boolean(host.splitSide));
  splitBtn?.setAttribute('aria-pressed', host.splitSide ? 'true' : 'false');
}

/** The phone's switcher: the tabs in a sheet, with a new tab and closing this one. */
export function openTabSheet(win) {
  const host = win.host || win;
  const set = tabsOf(host);
  const items = set.tabs.map((tab, i) => ({
    icon: i === set.active ? '📂' : '📁',
    label: tabTitle(tab),
    onClick: () => showTab(host, i),
  }));
  items.push({ icon: '➕', label: t('fmtab.new_tab_short', 'New tab'), onClick: () => newTab(host) });
  if (set.tabs.length > 1) {
    items.push({ icon: '✕', label: t('fmtab.close_this', 'Close this tab'), onClick: () => closeTab(host) });
  }
  showBottomSheet({ title: t('fmtab.tabs', 'Tabs'), subtitle: tabTitle(set.current), items });
}

/** The window's own buttons for tabs: New tab and Split view (pressed from the More and View
 *  menus) and the phone's switcher. */
export function bindTabButtons(win, signal = undefined) {
  const el = win.windowEl;
  if (!el || win.host) return;
  const on = (sel, fn) => el.querySelector(`:scope > .fm-toolbar ${sel}`)?.addEventListener('click', fn, { signal });
  on('.fm-new-tab-btn', () => newTab(win));
  on('.fm-split-btn', () => toggleSplit(win));
  on('.fm-tabs-phone', () => openTabSheet(win));
}
