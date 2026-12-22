// filesui-b, part 1: click selects and one click opens (the person's choice), the selection bar in
// the toolbar's place, one list of actions for the menu, the selection bar's ⋯ and the phone's
// sheet, and the status bar under the list.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { initFileManager, openNewFileManagerWindow, closeAllFileManagerWindows } from '../components/file-manager.js';
import { DockManager } from '../components/dock/dock-manager.js';
import { actionList, flatList, menuHtml } from '../components/fm-menu-list.js';
import { countText, spaceText } from '../components/fm-statusbar.js';
import { setPlaces } from '../components/fm-places.js';
import { filesChoices, saveFilesView } from '../components/fm-view-prefs.js';
import { api } from '../api.js';
import { showBottomSheet } from '../toast.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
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

const acts = (entries) => entries.map((e) => e.act);
const FILE = { name: 'plan.txt', path: '/mnt/user/Family/plan.txt', is_dir: false, size: 9 };
const DIR = { name: 'trip', path: '/mnt/user/Family/trip', is_dir: true };

describe('one list of actions (fm-menu-list.js)', () => {
  it('one file: Open, Download, Share, Rename and Move to bin as icons; rare ones under More', () => {
    const list = actionList({ item: FILE, count: 1, mayWrite: true, links: true });
    expect(acts(list.icons)).toEqual(['preview', 'download', 'share', 'rename', 'trash']);
    expect(acts(list.main.flat())).toEqual(
      expect.arrayContaining(['info', 'cut', 'copy', 'paste', 'move-to', 'copy-to', 'label'])
    );
    expect(acts(list.more)).toEqual(['versions', 'checksum', 'ask-kib']);
    // nothing rare in the main part, nothing main in More
    expect(acts(list.main.flat())).not.toEqual(expect.arrayContaining(['checksum']));
  });

  it('where the person may only read: no Share, Rename, Move, Cut or delete; kids make no links', () => {
    const ro = actionList({ item: DIR, count: 1, mayWrite: false, links: true, canIndex: true });
    const all = acts(flatList(ro));
    for (const act of ['share', 'rename', 'trash', 'cut', 'paste', 'move-to', 'duplicate', 'ask-files'])
      expect(all).not.toContain(act);
    expect(all).toEqual(expect.arrayContaining(['open', 'download', 'copy-to', 'versions', 'text-index']));
    const kid = acts(flatList(actionList({ item: DIR, count: 1, mayWrite: true, links: false })));
    expect(kid).not.toContain('share');
    expect(kid).not.toContain('ask-files');
  });

  it('several items, empty space, the bin and a disc image each get their own short list', () => {
    const many = actionList({ item: FILE, count: 3, mayWrite: true, links: true, canMany: true });
    expect(acts(many.icons)).toEqual(['download', 'rename-many', 'trash']);
    expect(many.more).toEqual([]);
    const space = actionList({ item: null, count: 2, mayWrite: true, canTab: true, favorite: true });
    expect(acts(flatList(space))).toEqual([
      'new-window',
      'new-tab',
      'info-here',
      'paste',
      'fav-toggle-here',
      'upload-folder',
    ]);
    expect(space.main.flat().find((e) => e.act === 'fav-toggle-here').label).toBe('Unpin this folder');
    expect(acts(flatList(actionList({ item: FILE, count: 1, inBin: true })))).toEqual(['restore', 'trash', 'info']);
    expect(acts(flatList(actionList({ item: FILE, count: 1, inImage: true })))).toEqual([
      'preview',
      'image-download',
      'copy',
    ]);
  });

  it('the menu holds More’s rows from the start, out of sight', () => {
    const box = document.createElement('div');
    box.innerHTML = menuHtml(actionList({ item: FILE, count: 1, links: true }), '<div class="sort-rows"></div>');
    const icons = box.querySelectorAll('.fm-ctx-icons .fm-ctx-icon');
    expect([...icons].map((i) => i.getAttribute('aria-label'))).toEqual([
      'Open',
      'Download',
      'Share…',
      'Rename',
      'Move to Trash',
    ]);
    expect(box.querySelector('.sort-rows')).not.toBeNull();
    expect(box.querySelector('.fm-ctx-more').hidden).toBe(true);
    expect(box.querySelector('.fm-ctx-more [data-act="checksum"]')).not.toBeNull();
    expect(box.querySelector('[data-act="more-toggle"]').getAttribute('aria-expanded')).toBe('false');
  });
});

describe('the status bar', () => {
  it('counts the items, what is selected and its size, and tells the place’s free space', () => {
    expect(countText({ total: 24, selected: 0, bytes: 0 })).toBe('24 items');
    expect(countText({ total: 1, selected: 0, bytes: 0 })).toBe('1 item');
    expect(countText({ total: 24, selected: 3, bytes: 2048 })).toBe('24 items · 3 selected · 2 KB');
    setPlaces({ home: { path: '/mnt/user/homes/sam', space: { free: 162 * 1024 ** 3 } } });
    expect(spaceText('/mnt/user/homes/sam/Holidays')).toBe('My files: 162 GB free');
    expect(spaceText('/mnt/elsewhere')).toBe('');
    setPlaces(null);
  });
});

describe('the person’s Files choices', () => {
  afterEach(() => {
    delete (/** @type {any} */ (globalThis).kibotoUser);
    vi.useRealTimers();
  });

  it('are off until chosen, and saving the view keeps them', () => {
    // filesui-c added the rest of Files' Settings › For me, each at the server's default
    const rest = { start: 'home', reopen_tabs: true, thumbs: 'awake', conflict: 'ask' };
    // filescv-c: the board's remaining For me choices, each as Files was before
    Object.assign(rest, {
      photo_grid: true,
      endings: true,
      dates: 'relative',
      thumb_max_mb: 0,
      folder_sizes: 'size',
      warn_ending: true,
      drag_other: 'copy',
      folder_tree: false, // ftree-1: the sidebar's folder tree, off until turned on
      side_folded: ['system'], // fmside-1: the sidebar's System section starts folded
      tree_open: [], // fmside-1: no folder of the tree opened by the person yet
    });
    expect(filesChoices(null)).toEqual({ one_click: false, ask_bin: false, ...rest });
    vi.useFakeTimers();
    const user = { preferences: { files: { view: 'list', one_click: true, icon_size: 150 } } };
    /** @type {any} */ (globalThis).kibotoUser = user;
    const saved = saveFilesView({ view: 'icon', sort: 'name', sort_dir: 'asc', hidden: false });
    expect(saved).toMatchObject({ view: 'icon', one_click: true, ask_bin: false, icon_size: 150 });
    expect(saveFilesView({ view: 'icon', sort: 'name', sort_dir: 'asc', hidden: false, icon_size: 999 })).toMatchObject(
      { icon_size: 110 }
    );
  });
});

describe('in a window', () => {
  const listing = (path) => ({
    current: path,
    dirs: [
      { name: 'a.txt', path: `${path}/a.txt`, is_dir: false, size: 1000, mtime: 1 },
      { name: 'b.jpg', path: `${path}/b.jpg`, is_dir: false, size: 2000, mtime: 2 },
      { name: 'sub', path: `${path}/sub`, is_dir: true, size: null, mtime: 1 },
    ],
    roots: ['/mnt/user'],
    can_write: true,
  });
  let canWrite = true;
  const until = async (fn, tries = 500) => {
    for (let i = 0; i < tries; i++) {
      if (fn()) return;
      await new Promise((r) => setTimeout(r, 10));
    }
    throw new Error(`gave up waiting for: ${fn}`);
  };

  beforeEach(() => {
    canWrite = true;
    document.body.innerHTML =
      '<div id="desktop"><div id="fm-desktop-icon"></div></div><div id="os-dock-container"><div id="os-dock"></div></div>';
    window.DockManager = DockManager;
    DockManager.windows = {};
    localStorage.clear();
    vi.mocked(api.get).mockImplementation(async (url) => {
      const u = String(url);
      if (u.startsWith('/api/browse'))
        return { ...listing(decodeURIComponent(u.match(/path=([^&]*)/)?.[1] || '/mnt/user')), can_write: canWrite };
      return {};
    });
    vi.mocked(api.post).mockResolvedValue({});
    window._fmInitialized = false;
    delete document._fmDocKbBound;
    initFileManager();
  });

  afterEach(() => {
    closeAllFileManagerWindows();
    document.body.innerHTML = '';
    delete window.DockManager;
    delete (/** @type {any} */ (globalThis).kibotoUser);
    delete (/** @type {any} */ (window).openFolderBrowser);
    vi.clearAllMocks();
  });

  async function open(path = '/mnt/user/a') {
    const win = openNewFileManagerWindow(path);
    await until(() => win.fileList.length > 0 && win.list.querySelector('.fm-row'));
    return win;
  }
  const row = (win, name) => /** @type {HTMLElement} */ (win.list.querySelector(`.fm-row[data-name="${name}"]`));
  const click = (el, opts = {}) => el.dispatchEvent(new MouseEvent('click', { bubbles: true, ...opts }));

  it('a click selects and a double click opens; with "one click opens" a click opens', async () => {
    const win = await open();
    const loadPath = vi.spyOn(win, 'loadPath');
    click(row(win, 'sub'));
    expect([...win.selectedPaths]).toEqual(['/mnt/user/a/sub']);
    expect(loadPath).not.toHaveBeenCalled();
    row(win, 'sub').dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    expect(loadPath).toHaveBeenCalledWith('/mnt/user/a/sub');
    loadPath.mockClear();
    loadPath.mockImplementation(async () => {});
    /** @type {any} */ (globalThis).kibotoUser = { preferences: { files: { one_click: true } } };
    click(row(win, 'sub'));
    expect(loadPath).toHaveBeenCalledTimes(1);
    row(win, 'sub').dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    expect(loadPath).toHaveBeenCalledTimes(1); // the click opened it already
    click(row(win, 'a.txt'), { ctrlKey: true }); // Ctrl still selects
    expect(win.selectedPaths.has('/mnt/user/a/a.txt')).toBe(true);
  });

  it('selecting puts the selection bar in the toolbar’s place, with Select all and the status bar', async () => {
    const win = await open();
    const bar = win.statusBar;
    expect(bar.querySelector('.fm-status-count').textContent).toBe('3 items');
    click(row(win, 'a.txt'));
    expect(win.windowEl.classList.contains('fm-selecting')).toBe(true);
    expect(win.selectionBar.style.display).toBe('flex');
    expect(win.selectAllBtn.textContent).toBe('Select all 3');
    expect(win.bulkShareBtn.hidden).toBe(false);
    expect(win.bulkLabelBtn.hidden).toBe(false);
    expect(bar.querySelector('.fm-status-count').textContent).toBe('3 items · 1 selected · 1,000 B');
    win.selectAllBtn.click();
    expect(win.selectedPaths.size).toBe(3);
    expect(win.selectAllBtn.hidden).toBe(true);
    expect(win.bulkLabelBtn.hidden).toBe(false); // one label on each of several (filescv-a)
    win.clearSelBtn.click();
    expect(win.windowEl.classList.contains('fm-selecting')).toBe(false);
    expect(win.selectionBar.style.display).toBe('none');
  });

  it('where the person may only read, the bar has no Share, Move or Move to bin', async () => {
    canWrite = false;
    const win = await open('/mnt/user/ro');
    click(row(win, 'a.txt'));
    expect([win.bulkShareBtn.hidden, win.bulkMoveBtn.hidden, win.bulkDeleteBtn.hidden]).toEqual([true, true, true]);
    expect(win.bulkCopyBtn.hidden).toBe(false);
  });

  it('the bar’s ⋯ opens the same menu, and the phone’s sheet lists the same actions', async () => {
    const win = await open();
    click(row(win, 'sub'));
    win.bulkMoreBtn.click();
    const menu = /** @type {HTMLElement} */ (document.getElementById('fm-context-menu'));
    expect(menu.style.display).toBe('block');
    const inMenu = [...menu.querySelectorAll('[data-act]')]
      .map((e) => /** @type {HTMLElement} */ (e).dataset.act)
      .filter((a) => a !== 'more-toggle');
    win.contextMenu.hide();
    win.handleAction('more-sheet', '/mnt/user/a/sub', 'sub');
    const sheet = vi.mocked(showBottomSheet).mock.calls.at(-1)[0];
    const want = flatList(actionList(win.contextMenu.menuContext(win.fileList.find((f) => f.name === 'sub'))));
    expect(sheet.items.map((i) => i.label)).toEqual(want.map((e) => e.label));
    expect(want.map((e) => e.act)).toEqual(inMenu);
  });

  it('Download sends one file as it is and anything else as one zip; Copy to… picks a folder', async () => {
    const win = await open();
    const act = vi.spyOn(win, 'handleAction').mockImplementation(async () => {});
    const opened = vi.spyOn(window, 'open').mockImplementation(() => null);
    click(row(win, 'a.txt'));
    win.downloadSelected();
    expect(act).toHaveBeenCalledWith('download', '/mnt/user/a/a.txt', 'a.txt');
    click(row(win, 'sub'));
    win.downloadSelected();
    expect(opened).toHaveBeenCalledWith(expect.stringContaining('zip'), '_blank');
    const pick = vi.fn();
    /** @type {any} */ (window).openFolderBrowser = pick;
    win.bulkCopyBtn.click();
    expect(pick).toHaveBeenCalledWith('/mnt/user/a', expect.any(Function));
    opened.mockRestore();
  });
});
