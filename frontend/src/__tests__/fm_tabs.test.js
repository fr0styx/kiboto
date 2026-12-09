// File Explorer phase 2: tabs and split view in one window. Each pane keeps its own folder,
// history and selection; tabs and the split come back after a reload; a phone has no split view
// and its tabs are a small switcher.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  initFileManager,
  openNewFileManagerWindow,
  closeAllFileManagerWindows,
  getActiveFmInstance,
  handleFmKeydown,
} from '../components/file-manager.js';
import { DockManager } from '../components/dock/dock-manager.js';
import { ExplorerPane } from '../components/fm-pane.js';
import {
  TabSet,
  MAX_TABS,
  tabTitle,
  isTabKey,
  saveTabs,
  loadTabs,
  forgetTabs,
  restoreTabs,
  tabsOf,
  newTab,
  closeTab,
  showTab,
  toggleSplit,
  dropOnTab,
  renderTabs,
  openTabSheet,
} from '../components/fm-tabs.js';
import { showBottomSheet, showToast } from '../toast.js';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn((url) => {
      const path = decodeURIComponent(String(url).match(/path=([^&]*)/)?.[1] || '/mnt/user');
      return Promise.resolve({
        current: path,
        dirs: [
          { name: 'a.txt', path: `${path}/a.txt`, is_dir: false, size: 1, mtime: 1 },
          { name: 'sub', path: `${path}/sub`, is_dir: true, size: null, mtime: 1 },
        ],
        roots: ['/mnt/user'],
      });
    }),
    post: vi.fn().mockResolvedValue({}),
    put: vi.fn().mockResolvedValue({}),
    delete: vi.fn().mockResolvedValue({}),
  },
  auth: { getToken: vi.fn().mockReturnValue('t') },
  ApiError: class ApiError extends Error {},
}));

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showBottomSheet: vi.fn(),
  showActionToast: vi.fn(),
}));

const flush = () => new Promise((r) => setTimeout(r, 0));
const key = (init) => new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init });

beforeEach(() => {
  vi.useRealTimers();
  document.body.className = '';
  document.body.innerHTML =
    '<div id="desktop"><div id="fm-desktop-icon"></div></div><div id="os-dock-container"><div id="os-dock"></div></div>';
  window.DockManager = DockManager;
  DockManager.windows = {};
  DockManager.activeId = null;
  localStorage.clear();
  /** @type {any} */ (globalThis).kibotoUser = { username: 'ann' };
  window._fmInitialized = false;
  delete document._fmDocKbBound;
  initFileManager();
});

afterEach(() => {
  closeAllFileManagerWindows();
  document.body.innerHTML = '';
  document.body.className = '';
  delete window.DockManager;
  delete (/** @type {any} */ (globalThis).kibotoUser);
  vi.clearAllMocks();
});

describe('TabSet', () => {
  const pane = (p) => new ExplorerPane(p);

  it('adds after the shown tab, closes to a neighbour, never the last one', () => {
    const set = new TabSet(pane('/a'));
    expect(set.add({ left: pane('/b'), right: null, focus: 0 })).toBe(1);
    set.active = 0;
    expect(set.add({ left: pane('/c'), right: null, focus: 0 })).toBe(1); // right after the shown one
    expect(set.tabs.map((t) => t.left.currentPath)).toEqual(['/a', '/c', '/b']);
    set.active = 2;
    expect(set.close(0)).toBe(true);
    expect(set.active).toBe(1);
    expect(set.current.left.currentPath).toBe('/b');
    set.close(1);
    expect(set.close(0)).toBe(false); // the last tab stays
    expect(set.close(5)).toBe(false);
  });

  it('a tab added before the shown one keeps the shown tab shown', () => {
    const set = new TabSet(pane('/a'));
    set.add({ left: pane('/b'), right: null, focus: 0 });
    set.active = 1;
    set.add({ left: pane('/z'), right: null, focus: 0 }, -1);
    expect(set.current.left.currentPath).toBe('/b');
  });

  it('moves tabs and keeps the shown one shown', () => {
    const set = new TabSet(pane('/a'));
    set.tabs.push({ left: pane('/b'), right: null, focus: 0 }, { left: pane('/c'), right: null, focus: 0 });
    expect(set.move(0, 2)).toBe(true);
    expect(set.tabs.map((t) => t.left.currentPath)).toEqual(['/b', '/c', '/a']);
    expect(set.active).toBe(2);
    expect(set.move(1, 1)).toBe(false);
    expect(set.move(0, 9)).toBe(false);
  });

  it('says its folders, and both in split view', () => {
    const set = new TabSet(pane('/mnt/user/Photos'));
    set.active = set.add({ left: pane('/mnt/user/a'), right: pane('/mnt/user/b'), focus: 1 });
    expect(set.toJSON()).toEqual({
      active: 1,
      tabs: [
        { paths: ['/mnt/user/Photos'], focus: 0 },
        { paths: ['/mnt/user/a', '/mnt/user/b'], focus: 1 },
      ],
    });
    expect(tabTitle(set.tabs[0])).toBe('Photos');
    expect(tabTitle(set.tabs[1])).toBe('a | b');
    expect(tabTitle({ left: pane('/'), right: null })).toBe('/');
  });
});

describe('the keys', () => {
  it('knows Ctrl(+Alt)+T, Ctrl(+Alt)+W, Ctrl+Tab, Ctrl+Alt+PageDown/Up and F3, and nothing else', () => {
    expect(isTabKey(key({ key: 'F3' }))).toBe(true);
    expect(isTabKey(key({ key: 'F3', ctrlKey: true }))).toBe(false);
    expect(isTabKey(key({ key: 't', ctrlKey: true }))).toBe(true);
    expect(isTabKey(key({ key: '†', code: 'KeyT', metaKey: true, altKey: true }))).toBe(true); // a Mac's Option+T
    expect(isTabKey(key({ key: 'w', ctrlKey: true, altKey: true }))).toBe(true);
    expect(isTabKey(key({ key: 'T', ctrlKey: true, shiftKey: true }))).toBe(false); // reopens a browser tab
    expect(isTabKey(key({ key: 'Tab', ctrlKey: true }))).toBe(true);
    expect(isTabKey(key({ key: 'PageDown', ctrlKey: true, altKey: true }))).toBe(true);
    expect(isTabKey(key({ key: 'PageDown', ctrlKey: true }))).toBe(false);
    expect(isTabKey(key({ key: 't' }))).toBe(false);
    expect(isTabKey(null)).toBe(false);
  });
});

describe('kept in this browser, per person', () => {
  it('keeps a window with tabs, forgets one plain tab, and reads back only good paths', () => {
    const win = { dockId: 'fm', tabSet: new TabSet(new ExplorerPane('/mnt/user/a')) };
    saveTabs(win);
    expect(localStorage.getItem('kiboto_fm_tabs')).toBeNull(); // nothing worth keeping
    win.tabSet.active = win.tabSet.add({
      left: new ExplorerPane('/mnt/user/b'),
      right: new ExplorerPane('/mnt/user/c'),
      focus: 1,
    });
    saveTabs(win);
    expect(loadTabs('fm')).toEqual({
      active: 1,
      tabs: [
        { paths: ['/mnt/user/a'], focus: 0 },
        { paths: ['/mnt/user/b', '/mnt/user/c'], focus: 1 },
      ],
    });
    // someone else signed in: not theirs
    /** @type {any} */ (globalThis).kibotoUser = { username: 'bob' };
    expect(loadTabs('fm')).toBeNull();
    /** @type {any} */ (globalThis).kibotoUser = { username: 'ann' };
    forgetTabs('fm');
    expect(localStorage.getItem('kiboto_fm_tabs')).toBeNull();
    forgetTabs('fm'); // twice is fine
  });

  it('drops broken entries and a shown tab out of range', () => {
    localStorage.setItem(
      'kiboto_fm_tabs',
      JSON.stringify({
        user: 'ann',
        windows: {
          fm: { active: 7, tabs: [{ paths: ['relative'] }, { paths: ['/ok', 'bad'], focus: 3 }, null] },
          'fm-2': { tabs: [{ paths: [1] }] },
        },
      })
    );
    expect(loadTabs('fm')).toEqual({ active: 0, tabs: [{ paths: ['/ok'], focus: 0 }] });
    expect(loadTabs('fm-2')).toBeNull();
    expect(loadTabs('fm-9')).toBeNull();
    localStorage.setItem('kiboto_fm_tabs', '{not json');
    expect(loadTabs('fm')).toBeNull();
  });

  it('rebuilds a window from what was kept', () => {
    const tabs = new TabSet(new ExplorerPane('/x'));
    tabs.active = tabs.add({ left: new ExplorerPane('/y'), right: null, focus: 0 });
    saveTabs({ dockId: 'fm-3', tabSet: tabs });
    const win = { dockId: 'fm-3', pane: null, tabSet: null };
    expect(restoreTabs(win)).toBe('/y');
    expect(win.tabSet.tabs.length).toBe(2);
    expect(win.pane).toBe(win.tabSet.current.left);
    expect(restoreTabs({ dockId: 'fm-8' })).toBeNull();
  });
});

describe('tabs in a window', () => {
  it('Ctrl+Alt+T opens a tab at the same folder; each tab keeps its own folder, history and selection', async () => {
    const win = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    win.selectedPaths.add('/mnt/user/a/a.txt');
    win.viewport.dispatchEvent(key({ key: 't', ctrlKey: true, altKey: true }));
    await flush();
    const set = tabsOf(win);
    expect(set.tabs.length).toBe(2);
    expect(set.active).toBe(1);
    expect(win.currentPath).toBe('/mnt/user/a');
    expect(win.selectedPaths.size).toBe(0); // its own selection
    await win.loadPath('/mnt/user/a/sub');
    expect(win.windowEl.querySelector('.fm-tabs').hidden).toBe(false);
    const btns = [...win.windowEl.querySelectorAll('.fm-tab-btn')];
    expect(btns.map((b) => b.textContent)).toEqual(['a', 'sub']);
    expect(btns[1].getAttribute('aria-current')).toBe('true');
    btns[0].click();
    await flush();
    expect(win.currentPath).toBe('/mnt/user/a');
    expect(win.selectedPaths.has('/mnt/user/a/a.txt')).toBe(true);
    expect(win.historyIndex).toBe(0);
    showTab(win, 1);
    await flush();
    expect(win.currentPath).toBe('/mnt/user/a/sub');
    expect(win.history).toEqual(['/mnt/user/a', '/mnt/user/a/sub']);
  });

  it('Ctrl+W closes the shown tab, a middle click or ✕ closes another; the last one stays', async () => {
    const win = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    newTab(win, '/mnt/user/b');
    newTab(win, '/mnt/user/c');
    await flush();
    win.viewport.dispatchEvent(key({ key: 'w', ctrlKey: true }));
    await flush();
    expect(tabsOf(win).tabs.map((t) => t.left.currentPath)).toEqual(['/mnt/user/a', '/mnt/user/b']);
    expect(win.currentPath).toBe('/mnt/user/b');
    const first = win.windowEl.querySelector('.fm-tab-btn');
    first.dispatchEvent(new MouseEvent('auxclick', { bubbles: true, button: 1 }));
    expect(tabsOf(win).tabs.length).toBe(1);
    expect(win.windowEl.querySelector('.fm-tabs').hidden).toBe(true); // one tab: no strip
    expect(closeTab(win)).toBe(false);
    newTab(win, '/mnt/user/d');
    await flush();
    win.windowEl.querySelectorAll('.fm-tab-close')[1].click();
    expect(tabsOf(win).tabs.length).toBe(1);
  });

  it('Ctrl+Tab and Ctrl+Alt+PageUp go round the tabs; the strip + adds one', async () => {
    const win = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    newTab(win, '/mnt/user/b');
    await flush();
    win.viewport.dispatchEvent(key({ key: 'Tab', ctrlKey: true }));
    expect(tabsOf(win).active).toBe(0);
    win.viewport.dispatchEvent(key({ key: 'PageUp', ctrlKey: true, altKey: true }));
    expect(tabsOf(win).active).toBe(1);
    win.windowEl.querySelector('.fm-tab-new').click();
    expect(tabsOf(win).tabs.length).toBe(3);
  });

  it('stops at the most tabs a window holds', async () => {
    const win = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    for (let i = 1; i < MAX_TABS; i++) tabsOf(win).add({ left: new ExplorerPane(`/t${i}`), right: null, focus: 0 });
    expect(newTab(win)).toBeNull();
    expect(showToast).toHaveBeenCalled();
  });

  it('a tab dragged onto another moves there; files dropped on a tab go to its folder', async () => {
    const win = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    newTab(win, '/mnt/user/b');
    await flush();
    const data = { 'application/x-kiboto-fm-tab': `${win.id}:1` };
    dropOnTab(win, 0, { dataTransfer: { getData: (k) => data[k] || '' } });
    expect(tabsOf(win).tabs.map((t) => t.left.currentPath)).toEqual(['/mnt/user/b', '/mnt/user/a']);
    dropOnTab(win, 0, { dataTransfer: { getData: () => 'other-window:1' } });
    win.dropOnto = vi.fn();
    const files = { dataTransfer: { getData: () => '' } };
    dropOnTab(win, 1, files);
    expect(win.dropOnto).toHaveBeenCalledWith(files, '/mnt/user/a');
    // the strip's own drag events
    const tab = win.windowEl.querySelector('.fm-tab');
    const dt = { setData: vi.fn(), getData: () => '', effectAllowed: '' };
    const ev = (type) => Object.assign(new Event(type, { bubbles: true, cancelable: true }), { dataTransfer: dt });
    tab.dispatchEvent(ev('dragstart'));
    expect(dt.setData).toHaveBeenCalledWith('application/x-kiboto-fm-tab', `${win.id}:0`);
    tab.dispatchEvent(ev('dragover'));
    expect(tab.classList.contains('fm-tab-drop')).toBe(true);
    tab.dispatchEvent(ev('dragleave'));
    tab.dispatchEvent(ev('drop'));
    tab.dispatchEvent(ev('dragend'));
    expect(tab.classList.contains('is-dragging')).toBe(false);
  });

  it('come back after a reload, with the split, and are forgotten when the window closes', async () => {
    const win = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    newTab(win, '/mnt/user/b');
    await flush();
    toggleSplit(win);
    await flush();
    saveTabs(win);
    const kept = loadTabs(win.dockId);
    expect(kept.tabs[1].paths).toEqual(['/mnt/user/b', '/mnt/user/b']);
    closeAllFileManagerWindows(); // the page closes: what was kept stays…
    localStorage.setItem('kiboto_fm_tabs', JSON.stringify({ user: 'ann', windows: { 'fm-2': kept } }));
    const back = openNewFileManagerWindow(null, { dockId: 'fm-2', restoring: true });
    await flush();
    expect(tabsOf(back).tabs.length).toBe(2);
    expect(back.currentPath).toBe('/mnt/user/b');
    expect(back.splitSide).toBeTruthy();
    back.destroy(); // …closed for good: it opens with one tab next time
    expect(loadTabs('fm-2')).toBeNull();
  });

  it("stay away after a reload for whoever turned Reopen my tabs off (Files' Settings)", async () => {
    globalThis.kibotoUser = { username: 'ann', role_id: 'adult', preferences: { files: { reopen_tabs: false } } };
    const kept = { active: 1, tabs: [{ paths: ['/mnt/user/a'] }, { paths: ['/mnt/user/b'] }] };
    localStorage.setItem('kiboto_fm_tabs', JSON.stringify({ user: 'ann', windows: { 'fm-2': kept } }));
    const back = openNewFileManagerWindow(null, { dockId: 'fm-2', restoring: true });
    await flush();
    expect(tabsOf(back).tabs.length).toBe(1);
    delete globalThis.kibotoUser;
  });
});

describe('split view', () => {
  it('F3 opens a second pane with its own toolbar, folder, history and selection', async () => {
    const win = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    win.viewport.dispatchEvent(key({ key: 'F3' }));
    await flush();
    const side = win.splitSide;
    expect(side).toBeTruthy();
    expect(side.host).toBe(win);
    expect(side.windowEl.classList.contains('fm-split-side')).toBe(true);
    expect(side.windowEl.classList.contains('file-manager-window')).toBe(false);
    expect(win.windowEl.classList.contains('fm-split')).toBe(true);
    expect(side.windowEl.querySelector(':scope > .fm-toolbar .fm-close-side-btn')).toBeTruthy();
    expect(side.windowEl.querySelector('.fm-details-btn, .fm-details-pane, .fm-split-btn, .fm-new-win-btn')).toBeNull(); // the window's own
    expect(side.details).toBeNull();
    expect(win.windowEl.querySelector(':scope > .fm-toolbar .fm-split-btn').getAttribute('aria-pressed')).toBe('true');
    const ids = [...document.querySelectorAll('[id]')].map((el) => el.id);
    expect(ids.length).toBe(new Set(ids).size); // no id twice
    await side.loadPath('/mnt/user/a/sub');
    side.selectedPaths.add('/mnt/user/a/sub/a.txt');
    expect(win.currentPath).toBe('/mnt/user/a');
    expect(win.selectedPaths.size).toBe(0);
    expect(side.getTitle()).toBe(win.getTitle());
    // a press in the second pane makes it the one in use; the window stays in front
    side.viewport.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    expect(getActiveFmInstance()).toBe(side);
    expect(side.windowEl.classList.contains('fm-side-on')).toBe(true);
    expect(side.windowEl.classList.contains('active-window')).toBe(false);
    expect(win.windowEl.classList.contains('active-window')).toBe(true);
    expect(tabsOf(win).current.focus).toBe(1);
    // keys pressed in it are its own
    side.selectedPaths.clear();
    side.viewport.focus();
    handleFmKeydown(key({ key: 'a', ctrlKey: true, target: side.viewport }));
    win.viewport.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    expect(getActiveFmInstance()).toBe(win);
    expect(tabsOf(win).current.focus).toBe(0);
  });

  it('the second pane passes minimise and maximise to its window, and closes with ✕ or F3', async () => {
    const win = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    toggleSplit(win);
    await flush();
    const side = win.splitSide;
    win.toggleMaximize = vi.fn();
    win.minimize = vi.fn();
    side.toggleMaximize();
    side.minimize();
    expect(win.toggleMaximize).toHaveBeenCalled();
    expect(win.minimize).toHaveBeenCalled();
    side.restoreSavedBounds();
    side.placeIfUnplaced();
    side.windowEl.querySelector('.fm-close-side-btn').click();
    expect(win.splitSide).toBeNull();
    expect(document.getElementById(`${win.id}-side`)).toBeNull();
    expect(tabsOf(win).current.right).toBeNull();
    expect(win.windowEl.classList.contains('fm-split')).toBe(false);
  });

  it('follows its tab: another tab without a split closes it, coming back opens it again', async () => {
    const win = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    toggleSplit(win);
    await flush();
    const right = tabsOf(win).current.right;
    newTab(win, '/mnt/user/b');
    await flush();
    expect(win.splitSide).toBeNull();
    showTab(win, 0);
    await flush();
    expect(win.splitSide.pane).toBe(right);
    // a second tab with a split of its own: the second pane shows that tab's pane
    newTab(win, '/mnt/user/c');
    toggleSplit(win);
    await flush();
    const other = tabsOf(win).current.right;
    showTab(win, 0);
    await flush();
    expect(win.splitSide.pane).toBe(right);
    showTab(win, 1); // the new tab came right after the one shown
    await flush();
    expect(win.splitSide.pane).toBe(other);
  });

  it('closes when the window gets narrow and comes back when it is wide again', async () => {
    const win = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    toggleSplit(win);
    await flush();
    document.body.classList.add('mobile-mode');
    window.dispatchEvent(new Event('resize'));
    expect(win.splitSide).toBeNull();
    expect(tabsOf(win).current.right).toBeTruthy(); // the tab still has it
    document.body.classList.remove('mobile-mode');
    window.dispatchEvent(new Event('resize'));
    await flush();
    expect(win.splitSide).toBeTruthy();
  });

  it('is not offered on a phone', async () => {
    document.body.classList.add('mobile-mode');
    const win = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    expect(toggleSplit(win)).toBe(false);
    expect(win.splitSide).toBeNull();
    expect(win.openSplit(new ExplorerPane('/x'))).toBeNull();
    expect(showToast).toHaveBeenCalled();
  });

  it('closing the window closes its second pane too', async () => {
    const win = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    toggleSplit(win);
    await flush();
    const sideId = win.splitSide.id;
    win.destroy();
    expect(document.getElementById(sideId)).toBeNull();
  });
});

describe('a phone', () => {
  it('shows the tabs as a small switcher with a sheet', async () => {
    document.body.classList.add('mobile-mode');
    const win = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    newTab(win, '/mnt/user/b');
    await flush();
    renderTabs(win);
    const phoneBtn = win.windowEl.querySelector('.fm-tabs-phone');
    expect(win.windowEl.querySelector('.fm-tabs').hidden).toBe(true);
    expect(phoneBtn.hidden).toBe(false);
    expect(phoneBtn.textContent).toBe('2');
    phoneBtn.click();
    const sheet = vi.mocked(showBottomSheet).mock.calls.at(-1)[0];
    expect(sheet.items.map((i) => i.label)).toEqual(['a', 'b', 'New tab', 'Close this tab']);
    sheet.items[0].onClick();
    expect(tabsOf(win).active).toBe(0);
    sheet.items[3].onClick();
    expect(tabsOf(win).tabs.length).toBe(1);
    openTabSheet(win);
    const one = vi.mocked(showBottomSheet).mock.calls.at(-1)[0];
    expect(one.items.map((i) => i.label)).toEqual(['b', 'New tab']);
    one.items[1].onClick();
    expect(tabsOf(win).tabs.length).toBe(2);
  });
});
