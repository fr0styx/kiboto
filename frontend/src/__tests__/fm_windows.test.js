// File Explorer phase 1: every window equal. Two windows open at once share no ids, keep their own
// folders, leave no listeners behind when closed, and all come back after a reload.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  initFileManager,
  openNewFileManagerWindow,
  openFileManager,
  getActiveFmInstance,
  closeAllFileManagerWindows,
  handleFmKeydown,
  searchFiles,
} from '../components/file-manager.js';
import { api } from '../api.js';
import { DockManager } from '../components/dock/dock-manager.js';
import { showDockItemContextMenu } from '../components/dock/apps.js';
import {
  saveOpenWindowsState,
  restoreOpenWindowsState,
  setWindowRestorationComplete,
  OPEN_WINDOWS_KEY,
} from '../components/dock/window-state.js';
import { KibotoEventBus } from '../event-bus.js';
import { RecentWindows, concerns, freeSlot, slotOf, isFmDockId } from '../components/fm-windows.js';
import { slotIds } from '../components/fm-window-template.js';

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

beforeEach(() => {
  document.body.innerHTML =
    '<div id="desktop"><div id="fm-desktop-icon"></div></div><div id="os-dock-container"><div id="os-dock"></div></div>';
  window.DockManager = DockManager;
  DockManager.windows = {};
  DockManager.activeId = null;
  localStorage.clear();
  sessionStorage.clear();
  setWindowRestorationComplete(true);
  window._fmInitialized = false;
  delete document._fmDocKbBound;
  initFileManager();
});

afterEach(() => {
  closeAllFileManagerWindows();
  document.body.innerHTML = '';
  delete window.DockManager;
});

describe('every File Explorer window is equal', () => {
  it('two windows share no id, and the first keeps the ids it always had', async () => {
    const one = openNewFileManagerWindow('/mnt/user/a');
    const two = openNewFileManagerWindow('/mnt/user/b');
    await flush();
    expect(one.id).toBe('file-manager-window');
    expect(two.id).toBe('file-manager-window-2');
    expect(document.getElementById('fm-viewport')).toBe(one.viewport);
    expect(document.getElementById('fm-2-viewport')).toBe(two.viewport);
    const ids = [...document.querySelectorAll('[id]')].map((el) => el.id);
    expect(ids.length).toBe(new Set(ids).size); // no id twice in the page
    // both are built from the same template: the same parts, the same classes
    const shape = (w) =>
      [...w.windowEl.querySelectorAll('[class]')].map((el) => el.getAttribute('class').split(' ')[0]);
    expect(shape(two)).toEqual(shape(one));
    expect(two.windowEl.querySelector('.fm-path-input').getAttribute('list')).toBe('fm-2-path-list');
  });

  it('each window keeps its own folder, history and selection', async () => {
    const one = openNewFileManagerWindow('/mnt/user/a');
    const two = openNewFileManagerWindow('/mnt/user/b');
    await flush();
    await one.loadPath('/mnt/user/a/sub');
    expect(one.currentPath).toBe('/mnt/user/a/sub');
    expect(two.currentPath).toBe('/mnt/user/b');
    expect(one.history).toEqual(['/mnt/user/a', '/mnt/user/a/sub']);
    expect(two.history).toEqual(['/mnt/user/b']);
    one.selectedPaths.add('/mnt/user/a/sub/a.txt');
    expect(two.selectedPaths.size).toBe(0);
    expect(one.pane).not.toBe(two.pane); // the pane is the state a tab or split view gets its own of
    await one.goBack();
    expect(one.currentPath).toBe('/mnt/user/a');
    await one.goForward();
    expect(one.currentPath).toBe('/mnt/user/a/sub');
    await one.goForward(); // at the end: nothing happens
    expect(one.historyIndex).toBe(1);
  });

  it('a closed window leaves no listeners behind: page, event bus and the shared menu', async () => {
    openFileManager('/mnt/user/a');
    const add = vi.spyOn(window, 'addEventListener');
    const two = openNewFileManagerWindow('/mnt/user/b');
    await flush();
    const resize = add.mock.calls.find((c) => c[0] === 'resize' && c[2]?.signal);
    expect(resize).toBeTruthy();
    const signal = resize[2].signal;
    const tree = two.sidebarTree;
    const render = vi.spyOn(tree, 'render');
    two.destroy();
    expect(signal.aborted).toBe(true); // the window's page listeners are gone with it
    KibotoEventBus.emit('fm:labels');
    KibotoEventBus.emit('fm:favorites');
    expect(render).not.toHaveBeenCalled(); // its sidebar no longer listens
    expect(document.getElementById('file-manager-window-2')).toBeNull();
    expect(DockManager.windows['fm-2']).toBeUndefined();
    add.mockRestore();
  });

  it('one context menu for every window, its keys handled once', async () => {
    const one = openNewFileManagerWindow('/mnt/user/a');
    const two = openNewFileManagerWindow('/mnt/user/b');
    await flush();
    const ev = () => new MouseEvent('contextmenu', { clientX: 5, clientY: 5 });
    two.contextMenu.show(ev(), null);
    one.contextMenu.show(ev(), null);
    expect(document.querySelectorAll('#fm-context-menu').length).toBe(1);
    const menu = document.getElementById('fm-context-menu');
    const items = [...menu.querySelectorAll('[role="menuitem"], [role="menuitemradio"]')];
    items[0].focus();
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }));
    expect(document.activeElement).toBe(items[1]); // one step, not one per window
  });

  it('closing the first window removes it like any other; the next launch builds it again', async () => {
    const one = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    one.destroy();
    expect(document.getElementById('file-manager-window')).toBeNull();
    openFileManager('/mnt/user/c');
    await flush();
    const again = getActiveFmInstance();
    expect(again.id).toBe('file-manager-window');
    expect(again.isOpen()).toBe(true);
    expect(again.currentPath).toBe('/mnt/user/c');
  });

  it('minimise, maximise and the close button', async () => {
    const one = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    one.windowEl.querySelector('.max-btn').click();
    expect(one.isMaximized).toBe(true);
    one.windowEl.querySelector('.max-btn').click();
    expect(one.isMaximized).toBe(false);
    one.windowEl.querySelector('.min-btn').click();
    expect(one.isOpen()).toBe(false);
    expect(DockManager.windows.fm.minimized).toBe(true);
    one.windowEl.querySelector('.close-btn').click();
    expect(one.isAlive()).toBe(false);
  });
});

describe('launching and the dock', () => {
  it('opening File Explorer brings the window used last forward instead of the first one', async () => {
    const one = openNewFileManagerWindow('/mnt/user/a');
    const two = openNewFileManagerWindow('/mnt/user/b');
    await flush();
    two.windowEl.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    one.windowEl.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    two.windowEl.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })); // two was used last
    const load = vi.spyOn(two, 'loadPath');
    openFileManager('/mnt/user/x');
    expect(load).toHaveBeenCalledWith('/mnt/user/x');
    expect(document.querySelectorAll('.file-manager-window').length).toBe(2); // no third window
    expect(DockManager.lastUsedFmId()).toBe('fm-2');
  });

  it('a click on the dock icon brings the last-used window forward; a middle click opens another', async () => {
    const one = openNewFileManagerWindow('/mnt/user/a');
    const two = openNewFileManagerWindow('/mnt/user/b');
    await flush();
    one.markUsed();
    DockManager.minimize('fm');
    DockManager.render();
    const icon = () => document.querySelector('#os-dock [data-window-id="fm"]');
    icon().click();
    expect(DockManager.windows.fm.minimized).toBe(false);
    expect(two.isOpen()).toBe(true);
    DockManager.activeId = 'fm';
    DockManager.render();
    icon().click(); // the window used last is in front already: the list of windows opens
    expect(document.getElementById('dock-fm-switcher')).not.toBeNull();
    icon().dispatchEvent(new MouseEvent('auxclick', { button: 1, bubbles: true }));
    expect(document.querySelectorAll('.file-manager-window').length).toBe(3);
  });

  it('the dock closes one window, not all of them, also from its menu', async () => {
    openNewFileManagerWindow('/mnt/user/a');
    const two = openNewFileManagerWindow('/mnt/user/b');
    const three = openNewFileManagerWindow('/mnt/user/c');
    await flush();
    DockManager.closeWindow('fm-2');
    expect(two.isAlive()).toBe(false);
    expect(document.getElementById('file-manager-window')).not.toBeNull();
    const list = [
      { id: 'fm', ...DockManager.windows.fm },
      { id: 'fm-3', ...DockManager.windows['fm-3'] },
    ];
    showDockItemContextMenu(10, 10, 'fm', 'Files', true, true, list);
    const menu = document.getElementById('dock-item-ctx-menu');
    expect(menu.textContent).toContain('New window (Ctrl+Alt+N)');
    menu.querySelector('[data-close-win="fm-3"]').click();
    expect(three.isAlive()).toBe(false);
    DockManager.closeWindow('fm');
    expect(document.querySelectorAll('.file-manager-window').length).toBe(0);
  });

  it('Ctrl+Alt+N opens a new window, and the tooltip names that key, not Ctrl+N', async () => {
    const one = openNewFileManagerWindow('/mnt/user/a');
    await flush();
    one.windowEl.classList.add('active-window');
    const e = new KeyboardEvent('keydown', {
      key: 'n',
      code: 'KeyN',
      ctrlKey: true,
      altKey: true,
      bubbles: true,
      cancelable: true,
    });
    handleFmKeydown(e);
    expect(document.querySelectorAll('.file-manager-window').length).toBe(2);
    const title = one.windowEl.querySelector('.fm-new-win-btn').getAttribute('title');
    expect(title).toContain('Ctrl+Alt+N');
    expect(title).not.toMatch(/Ctrl\+N\b/);
    // plain Ctrl+N belongs to the browser: nothing happens here
    handleFmKeydown(new KeyboardEvent('keydown', { key: 'n', ctrlKey: true, bubbles: true, cancelable: true }));
    expect(document.querySelectorAll('.file-manager-window').length).toBe(2);
  });
});

describe('after a reload', () => {
  it('every window comes back with its own folder and number', async () => {
    const one = openNewFileManagerWindow('/mnt/user/a');
    const two = openNewFileManagerWindow('/mnt/user/b');
    await flush();
    await two.loadPath('/mnt/user/b/sub');
    DockManager.minimize('fm');
    saveOpenWindowsState();
    const saved = JSON.parse(localStorage.getItem(OPEN_WINDOWS_KEY));
    expect(saved.windows.fm).toMatchObject({ activePath: '/mnt/user/a', minimized: true });
    expect(saved.windows['fm-2']).toMatchObject({ activePath: '/mnt/user/b/sub', minimized: false });

    // the reload: the page starts again with no windows
    const stored = localStorage.getItem(OPEN_WINDOWS_KEY);
    closeAllFileManagerWindows();
    expect(one.isAlive()).toBe(false);
    sessionStorage.clear();
    localStorage.setItem(OPEN_WINDOWS_KEY, stored);
    await restoreOpenWindowsState();
    await flush();
    const second = document.getElementById('file-manager-window-2');
    expect(second).not.toBeNull();
    expect(second.dataset.fmPath).toBe('/mnt/user/b/sub');
    expect(DockManager.windows['fm-2'].minimized).toBe(false);
    // Minimized window restores as a lazy stub until the user clicks to restore it
    expect(DockManager.windows.fm.minimized).toBe(true);
    expect(DockManager.windows.fm.lazyStub).toBe(true);
    expect(document.getElementById('file-manager-window')).toBeNull();

    await DockManager.restore('fm');
    await flush();
    const first = document.getElementById('file-manager-window');
    expect(first).not.toBeNull();
    expect(first.dataset.fmPath).toBe('/mnt/user/a');
  });

  it('each window keeps its own size and place, under its own dock id', async () => {
    localStorage.setItem(
      'kiboto_window_bounds_v2',
      JSON.stringify({ 'fm-2': { left: 300, top: 200, width: 640, height: 480 } })
    );
    openNewFileManagerWindow('/mnt/user/a');
    const two = openNewFileManagerWindow('/mnt/user/b');
    await flush();
    expect(two.windowEl.style.left).toBe('300px');
    expect(two.windowEl.style.width).toBe('640px'); // not the 720 x 500 every extra window got
  });
});

describe('the bookkeeping', () => {
  it('numbers, dock ids and the window used last', () => {
    expect(slotIds(1)).toEqual({ id: 'file-manager-window', dockId: 'fm', prefix: 'fm-' });
    expect(slotIds(3).prefix).toBe('fm-3-');
    expect(slotOf('fm')).toBe(1);
    expect(slotOf('fm-4')).toBe(4);
    expect(slotOf('vm')).toBe(0);
    expect(isFmDockId('fm-2')).toBe(true);
    expect(isFmDockId('fmx')).toBe(false);
    expect(freeSlot(new Set([1, 2, 4]))).toBe(3);
    const r = new RecentWindows();
    r.touch('a');
    r.touch('b');
    r.touch('a');
    expect(r.pick(['b', 'a'])).toBe('a');
    r.drop('a');
    expect(r.pick(['b', 'c'])).toBe('b');
    expect(r.pick(['c'])).toBe('c');
  });

  it('a change concerns the windows showing that folder or its parent', () => {
    expect(concerns('/mnt/user/a', ['/mnt/user/a'])).toBe(true);
    expect(concerns('/mnt/user', ['/mnt/user/a'])).toBe(true); // its size and date show in the parent
    expect(concerns('/mnt/user/b', ['/mnt/user/a'])).toBe(false);
    expect(concerns('/mnt/user/b', [])).toBe(true); // nobody said which: everyone reloads
    expect(concerns('/mnt/user/b', null)).toBe(true);
  });

  it('two details panels never share an id, and each works out its own checksum', async () => {
    vi.mocked(api.post).mockResolvedValue({ checksum: 'abc' });
    const one = openNewFileManagerWindow('/mnt/user/a');
    const two = openNewFileManagerWindow('/mnt/user/b');
    await flush();
    for (const w of [one, two]) {
      w.fileList = [{ name: 'a.txt', path: `${w.currentPath}/a.txt`, is_dir: false, size: 1, mtime: 1 }];
      w.selectedPaths = new Set([`${w.currentPath}/a.txt`]);
    }
    one.openDetails(one.fileList[0], { checksum: true });
    expect(api.post).toHaveBeenCalledWith('/api/fs/checksum', { path: '/mnt/user/a/a.txt', algorithm: 'sha256' });
    expect(api.post).not.toHaveBeenCalledWith('/api/fs/checksum', { path: '/mnt/user/b/a.txt', algorithm: 'sha256' });
    two.openDetails(two.fileList[0]);
    expect(two.windowEl.querySelector('.fm-det-sha-btn')).not.toBeNull(); // waits until asked
    const ids = [...document.querySelectorAll('[id]')].map((el) => el.id);
    expect(ids.length).toBe(new Set(ids).size);
  });
});

describe('Start\'s "Search files for …"', () => {
  it('opens File Explorer at the home folder and searches names and the text inside files', async () => {
    await searchFiles('  tax letter ');
    const fm = getActiveFmInstance();
    expect(fm.currentPath).toBe('/mnt/user');
    expect(fm.searchInput.value).toBe('tax letter');
    expect(fm._match).toBe('content');
    const urls = vi.mocked(api.get).mock.calls.map(([u]) => String(u));
    expect(urls.some((u) => u.includes('tax') && u.includes('match=content'))).toBe(true);
  });

  it('with no words it only opens File Explorer', async () => {
    vi.mocked(api.get).mockClear();
    await searchFiles('');
    expect(getActiveFmInstance()).toBeTruthy();
    expect(vi.mocked(api.get).mock.calls.some(([u]) => String(u).includes('match=content'))).toBe(false);
  });
});

describe('lazy minimized fm stub hydration', () => {
  it('hydrating a minimized fm stub over an idle pre-built window opens it and upgrades DockManager.windows.fm.el', async () => {
    initFileManager();
    DockManager.registerStub('fm', {
      title: 'Documents',
      customTitle: true,
      icon: '#i-storage',
      state: { path: '/mnt/user/docs' },
    });
    expect(DockManager.windows['fm'].lazyStub).toBe(true);
    expect(DockManager.windows['fm'].el).toBeNull();

    // Hydrating the stub calls openNewFileManagerWindow('/mnt/user/docs', { dockId: 'fm', restoring: true })
    await DockManager.hydrateStub('fm');
    await flush();

    expect(DockManager.windows['fm'].lazyStub).toBe(false);
    expect(DockManager.windows['fm'].el).toBe(document.getElementById('file-manager-window'));
    expect(getActiveFmInstance().isOpen()).toBe(true);
    expect(getActiveFmInstance().currentPath).toBe('/mnt/user/docs');
  });

  it('openFileManager ignores an unhydrated fm stub (el: null) and opens the primary window cleanly', async () => {
    initFileManager();
    DockManager.registerStub('fm', { title: 'Files', icon: '#i-storage' });
    const inst = openFileManager('/mnt/user/media');
    await flush();

    expect(inst.isOpen()).toBe(true);
    expect(DockManager.windows['fm'].el).toBe(inst.windowEl);
    expect(DockManager.windows['fm'].lazyStub).toBe(false);
  });
});
