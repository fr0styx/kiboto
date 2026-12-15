// File Explorer phase 2 in a real window: results as you type with filter chips, the Recent place,
// New text file, Properties, Rename several, the preview pane, the menus and the share sheet.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  initFileManager,
  openNewFileManagerWindow,
  closeAllFileManagerWindows,
  openShareLinkModal,
  openFileManager,
} from '../components/file-manager.js';
import { DockManager } from '../components/dock/dock-manager.js';
import { FmContextMenu } from '../components/file-manager-helpers.js';
import { KibotoEventBus } from '../event-bus.js';
import { api } from '../api.js';
import { showPromptToast, showBottomSheet, showToast } from '../toast.js';

const listing = (path) => ({
  current: path,
  dirs: [
    { name: 'a.txt', path: `${path}/a.txt`, is_dir: false, size: 1, mtime: 1 },
    { name: 'b.jpg', path: `${path}/b.jpg`, is_dir: false, size: 2, mtime: 2 },
    { name: 'sub', path: `${path}/sub`, is_dir: true, size: null, mtime: 1 },
  ],
  roots: ['/mnt/user'],
  can_write: true,
});

vi.mock('../api.js', () => ({
  // put answers like the server: the view's debounced save calls .catch on it (fm-view-prefs.js)
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(async () => ({})), delete: vi.fn() },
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

vi.mock('../components/remote-access.js', () => ({
  qrSvg: vi.fn(async () => '<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>'),
}));

const flush = () => new Promise((r) => setTimeout(r, 0));
// waits up to 5 s (a busy test machine draws slowly) and fails with what it waited for, never silently
const until = async (fn, tries = 500) => {
  for (let i = 0; i < tries; i++) {
    if (fn()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`gave up waiting for: ${fn}`);
};
const searchCalls = () =>
  vi
    .mocked(api.get)
    .mock.calls.map((c) => String(c[0]))
    .filter((u) => u.startsWith('/api/fs/search'));

let recentItems = [];
let searchResults = [];

beforeEach(() => {
  document.body.className = '';
  document.body.innerHTML =
    '<div id="desktop"><div id="fm-desktop-icon"></div></div><div id="os-dock-container"><div id="os-dock"></div></div>';
  window.DockManager = DockManager;
  DockManager.windows = {};
  DockManager.activeId = null;
  localStorage.clear();
  recentItems = [];
  searchResults = [];
  vi.mocked(api.get).mockImplementation(async (url) => {
    const u = String(url);
    if (u.startsWith('/api/fs/recent')) return { items: recentItems };
    if (u.startsWith('/api/fs/search')) return { results: searchResults, total: searchResults.length, more: false };
    if (u.startsWith('/api/fs/share-links'))
      return [{ token: 'k', path: '/mnt/user/a/sub', kind: 'upload', url: '/s/k' }];
    if (u.startsWith('/api/browse')) return listing(decodeURIComponent(u.match(/path=([^&]*)/)?.[1] || '/mnt/user'));
    return {};
  });
  vi.mocked(api.post).mockResolvedValue({});
  window._fmInitialized = false;
  delete document._fmDocKbBound;
  initFileManager();
});

afterEach(() => {
  closeAllFileManagerWindows();
  document
    .querySelectorAll('#fm-details, #fm-perm-editor, #fm-batch-rename, #modal-fm-share-link')
    .forEach((el) => el.remove());
  document.body.innerHTML = '';
  delete window.DockManager;
  delete (/** @type {any} */ (globalThis).kibotoUser);
  vi.useRealTimers();
  vi.clearAllMocks();
});

async function open(path = '/mnt/user/a') {
  const win = openNewFileManagerWindow(path);
  await until(() => win.fileList.length > 0);
  return win;
}

describe('search as you type, with filters', () => {
  it('asks the server a moment after two letters; one letter only narrows this folder', async () => {
    const win = await open();
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    win.searchInput.value = 'b';
    win.searchInput.dispatchEvent(new Event('input'));
    await vi.advanceTimersByTimeAsync(400);
    expect(searchCalls()).toEqual([]);
    expect(win.fileList.map((f) => f.name)).toEqual(['sub', 'b.jpg']); // folders first
    searchResults = [{ name: 'b.jpg', path: '/mnt/user/a/deep/b.jpg', is_dir: false, size: 2, mtime: 2 }];
    win.searchInput.value = 'b.';
    win.searchInput.dispatchEvent(new Event('input'));
    win.searchInput.value = 'b.j';
    win.searchInput.dispatchEvent(new Event('input'));
    await vi.advanceTimersByTimeAsync(400);
    vi.useRealTimers();
    await until(() => win._serverSearch);
    expect(searchCalls()).toEqual(['/api/fs/search?path=%2Fmnt%2Fuser%2Fa&q=b.j&limit=200&offset=0']); // once
    expect(win.list.textContent).toContain('deep'); // where it lives
    // emptied: the folder again, and nothing more asked
    win.searchInput.value = '';
    win.searchInput.dispatchEvent(new Event('input'));
    expect(win._serverSearch).toBeNull();
    expect(win.fileList.length).toBe(3);
  });

  it('Kib’s search by meaning stays a choice: it waits for Enter', async () => {
    const win = await open();
    win.aiSearchToggle.click();
    expect(win.filterBar.classList.contains('is-active')).toBe(false); // the chips are for names, not meaning
    win.searchInput.value = 'red car';
    win.liveSearch(0);
    win.searchInput.value = '?red car';
    win.aiSearchMode = false;
    win.liveSearch(0);
    await flush();
    expect(searchCalls()).toEqual([]);
  });

  it('shows the chips while searching; a filter alone searches, and Clear takes it away', async () => {
    const win = await open();
    // the row of chips is always there on a computer (it holds the selection bar's place); it is
    // active while searching
    expect(win.filterBar.hidden).toBe(false);
    expect(win.filterBar.classList.contains('is-active')).toBe(false);
    win.searchInput.dispatchEvent(new Event('focus'));
    expect(win.filterBar.classList.contains('is-active')).toBe(true);
    win.filterBar.querySelector('[data-kind="photo"]').click();
    await until(() => searchCalls().length);
    expect(searchCalls()[0]).toContain('type=photo');
    await until(() => win.list.textContent.includes('Nothing matches these filters.'));
    win.searchInput.dispatchEvent(new Event('blur'));
    await flush();
    expect(win.filterBar.classList.contains('is-active')).toBe(true); // a filter is on
    win.list.querySelector('.fm-no-match button').click();
    expect(win.pane.filters.type).toBe('');
    expect(win.filterBar.classList.contains('is-active')).toBe(false);
    expect(win.fileList.length).toBe(3);
    // everywhere, with words
    win.filterBar.hidden = false;
    win.pane.filters = { ...win.pane.filters, scope: 'everywhere' };
    win.searchInput.value = 'x';
    win._onFilters();
    await until(() => searchCalls().length > 1);
    expect(searchCalls().at(-1)).toContain('scope=everywhere');
    expect(searchCalls().at(-1)).toContain('q=x');
  });

  it('a new folder starts without words or filters', async () => {
    const win = await open();
    win.pane.filters = { type: 'video', when: '', size: '', scope: 'here' };
    win.searchInput.value = 'zz';
    await win.loadPath('/mnt/user/a/sub');
    expect(win.searchInput.value).toBe('');
    expect(win.pane.filters.type).toBe('');
  });
});

describe('Recent', () => {
  it('is a place in the sidebar: the person’s files, what was done, and the way back', async () => {
    recentItems = [
      { path: '/mnt/user/x/opened.pdf', name: 'opened.pdf', action: 'opened', ts: 1700000000, is_dir: false },
      { path: '/mnt/user/x/moved', name: 'moved', action: 'moved', ts: 1600000000 },
    ];
    const win = await open();
    const item = win.windowEl.querySelector('.fm-tree-item[data-recent]');
    expect(item.textContent).toContain('Recent');
    item.click();
    await until(() => win._serverSearch?.recent);
    expect(win.fileList.map((f) => f.name)).toEqual(['opened.pdf', 'moved']);
    expect(item.classList.contains('active')).toBe(true);
    const row = win.list.querySelector('.fm-row');
    expect(row.textContent).toContain('Opened ·');
    expect(row.querySelector('.fm-col-size').textContent).toBe(''); // no size known
    expect(row.querySelector('.fm-col-type').textContent).toBe('/mnt/user/x'); // where it lives
    const note = win.windowEl.querySelector('.fm-place-note');
    expect(note).toBeTruthy();
    // a moved item may be a file or a folder: its folder opens with it selected
    win.openListItem(win.fileList[1]);
    await until(() => win.currentPath === '/mnt/user/x');
    expect(win._serverSearch).toBeNull();
    expect(win.windowEl.querySelector('.fm-place-note')).toBeNull();
    // back from Recent
    await win.showRecent();
    win.windowEl.querySelector('.fm-place-note button').click();
    expect(win._serverSearch).toBeNull();
    expect(win.fileList.length).toBe(3);
  });

  it('says so when nothing is recent, and a failure is said', async () => {
    const win = await open();
    await win.showRecent();
    expect(win.list.textContent).toContain('Nothing yet');
    win.list.querySelector('.fm-no-match button').click();
    expect(win.isSearching).toBe(false);
    vi.mocked(api.get).mockRejectedValueOnce(new Error('recent down'));
    await win.showRecent();
    expect(showToast).toHaveBeenLastCalledWith('recent down', 'error');
  });

  it('“Show in its folder” selects a search result in its own folder', async () => {
    const win = await open();
    await win.showInFolder({ path: '/mnt/user/b/b.jpg' });
    expect(win.currentPath).toBe('/mnt/user/b');
    expect([...win.selectedPaths]).toEqual(['/mnt/user/b/b.jpg']);
    await win.showInFolder({ path: '/mnt/user/b/missing' }); // gone since: its folder, nothing selected
    expect(win.selectedPaths.size).toBe(0);
  });
});

describe('New text file, Details, Rename several', () => {
  it('New holds New folder and New text file; the file is made where the person is', async () => {
    const win = await open();
    const newBtn = win.windowEl.querySelector('.fm-toolbar .fm-menu-new');
    expect(newBtn.getAttribute('aria-label')).toBe('New');
    newBtn.click();
    const items = [...win.windowEl.querySelectorAll('.fm-menu-item')].map((i) => i.textContent);
    expect(items).toEqual(['New folder', 'New text file', 'Bring photos home', 'New tab', 'New window']);
    vi.mocked(api.post).mockResolvedValueOnce({ path: '/mnt/user/a/n.txt', name: 'n.txt', dirs: ['/mnt/user/a'] });
    const heard = vi.fn();
    KibotoEventBus.on('fm:refresh', heard);
    win.windowEl.querySelectorAll('.fm-menu-item')[1].click();
    const [, , suggested, done] = vi.mocked(showPromptToast).mock.calls.at(-1);
    expect(suggested).toBe('New text file.txt');
    await done('n.txt');
    expect(api.post).toHaveBeenCalledWith('/api/fs/new-file', { dir: '/mnt/user/a', name: 'n.txt' });
    expect(heard.mock.calls[0][0]).toEqual({ dirs: ['/mnt/user/a'] });
    expect(showToast).toHaveBeenLastCalledWith('Made n.txt.', 'success');
    await done('   '); // nothing typed: nothing made
    vi.mocked(api.post).mockRejectedValueOnce(new Error('exists'));
    await done('n.txt');
    expect(showToast).toHaveBeenLastCalledWith('exists', 'error');
    KibotoEventBus.off('fm:refresh', heard);
    // the phone's + offers it too
    win.mobileFab.click();
    const sheet = vi.mocked(showBottomSheet).mock.calls.at(-1)[0];
    expect(sheet.items.map((i) => i.label)).toContain('New text file');
    // and Bring photos home (filescv-e), the guided dialog at its first step
    sheet.items.find((i) => i.label === 'Bring photos home').onClick();
    await until(() => document.querySelector('#modal-photo-import input[value="google"]'));
    document.getElementById('phi-close')?.click();
  });

  it('Alt+Enter opens the details of the selection, or of the folder', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'jo', scopes: [] };
    const win = await open();
    const panel = win.windowEl.querySelector('.fm-details-pane');
    expect(panel.hidden).toBe(true);
    win.viewport.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', altKey: true, bubbles: true }));
    expect(panel.hidden).toBe(false);
    expect(panel.querySelector('.fm-det-name').textContent).toBe('a');
    win.selectedPaths.add('/mnt/user/a/a.txt');
    win.viewport.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', altKey: true, bubbles: true }));
    expect(panel.querySelector('.fm-det-name').textContent).toBe('a.txt');
    expect(panel.querySelector('.fm-det-experts')).toBeNull(); // not an administrator
    // "Open the folder it is in" from a search result's details
    win.openDetails({ path: '/mnt/user/z/q.txt', name: 'q.txt', is_dir: false, size: 1 });
    expect(panel.querySelector('.fm-det-name').textContent).toBe('q.txt');
    [...panel.querySelectorAll('button')].find((b) => b.textContent === 'Open the folder it is in').click();
    await until(() => win.currentPath === '/mnt/user/z');
  });

  it('an administrator changes permissions under For experts; on a phone the details are a dialog', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', scopes: ['*'] };
    const win = await open();
    win.openDetails({ path: '/mnt/user/a/a.txt', name: 'a.txt' });
    expect([...win.selectedPaths]).toEqual(['/mnt/user/a/a.txt']);
    const experts = win.windowEl.querySelector('.fm-details-pane .fm-det-experts');
    [...experts.querySelectorAll('button')].find((b) => b.textContent === 'Change permissions').click();
    await until(() => document.getElementById('fm-perm-editor'));
    expect(document.querySelector('#fm-perm-editor h3').textContent).toBe('Permissions of a.txt');
    document.getElementById('fm-perm-editor').remove();
    document.body.classList.add('mobile-mode');
    try {
      win.openDetails(null);
      expect(document.querySelector('#fm-details h3').textContent).toBe('Details of a');
    } finally {
      document.body.classList.remove('mobile-mode');
      document.getElementById('fm-details')?.remove();
    }
  });

  it('F2 with several selected opens Rename several', async () => {
    const win = await open();
    win.selectedPaths.add('/mnt/user/a/a.txt');
    win.selectedPaths.add('/mnt/user/a/b.jpg');
    win.viewport.dispatchEvent(new KeyboardEvent('keydown', { key: 'F2', bubbles: true }));
    await until(() => document.getElementById('fm-batch-rename'));
    expect(document.querySelector('#fm-batch-rename h3').textContent).toBe('Rename 2 items');
    win.selectedPaths.delete('/mnt/user/a/b.jpg');
    expect(await win.renameMany()).toBeNull();
  });
});

describe('the menus', () => {
  it('right-click: Details, a new tab, Show in its folder, Rename several and Ask for files', async () => {
    const win = await open();
    const sub = win.fileList.find((f) => f.name === 'sub');
    win.selectedPaths.add(sub.path);
    const menu = win.contextMenu;
    const acts = () => [...document.querySelectorAll('#fm-context-menu [data-act]')].map((el) => el.dataset.act);
    menu.show(new MouseEvent('contextmenu', { clientX: 1, clientY: 1 }), sub);
    expect(document.querySelector('#fm-context-menu [data-act="info"]').textContent).toContain('Details');
    expect(acts()).toEqual(expect.arrayContaining(['new-tab', 'info', 'ask-files']));
    expect(acts()).not.toContain('show-in-folder');
    menu.handleAction('new-tab');
    expect(win.tabSet.tabs.length).toBe(2);
    expect(win.tabSet.current.left.currentPath).toBe(sub.path);
    menu.targetItem = sub;
    menu.handleAction('ask-files');
    expect(document.querySelector('#fm-share-title').textContent).toContain('Ask for files');
    expect(document.querySelector('#fm-share-kind').value).toBe('upload');
    menu.hide();
    await flush();
    // a search result: Show in its folder; several selected: Rename several
    win.showInFolder = vi.fn();
    const found = { name: 'q.txt', path: '/mnt/user/z/q.txt', is_dir: false, _found: true };
    win.selectedPaths.clear();
    win.selectedPaths.add('/mnt/user/a/a.txt');
    win.selectedPaths.add('/mnt/user/a/b.jpg');
    menu.show(new MouseEvent('contextmenu', { clientX: 1, clientY: 1 }), found);
    expect(acts()).toEqual(expect.arrayContaining(['show-in-folder', 'rename-many']));
    menu.handleAction('show-in-folder');
    expect(win.showInFolder).toHaveBeenCalledWith(found);
    win.renameMany = vi.fn();
    menu.handleAction('rename-many');
    expect(win.renameMany).toHaveBeenCalled();
    // empty space: Properties of this folder
    menu.show(new MouseEvent('contextmenu', { clientX: 1, clientY: 1 }), null);
    expect(acts()).toContain('info-here');
    win.openDetails = vi.fn();
    menu.handleAction('info-here');
    expect(win.openDetails).toHaveBeenCalledWith(null);
    menu.targetItem = sub;
    menu.handleAction('info');
    expect(win.openDetails).toHaveBeenCalledWith(sub);
    menu.handleAction('checksum');
    expect(win.openDetails).toHaveBeenCalledWith(sub, { checksum: true });
    menu.hide();
  });

  it('a phone’s ··· sheet offers Details, Ask for files and a new tab', async () => {
    const win = await open();
    win.handleAction('more-sheet', '/mnt/user/a/sub', 'sub');
    const sheet = vi.mocked(showBottomSheet).mock.calls.at(-1)[0];
    const labels = sheet.items.map((i) => i.label);
    expect(labels).toEqual(expect.arrayContaining(['Details', 'Ask for files…', 'Open in a new tab']));
    sheet.items.find((i) => i.label === 'Open in a new tab').onClick();
    expect(win.tabSet.tabs.length).toBe(2);
    win.openDetails = vi.fn();
    sheet.items.find((i) => i.label === 'Details').onClick();
    expect(win.openDetails).toHaveBeenCalledWith(expect.objectContaining({ path: '/mnt/user/a/sub' }));
  });

  it('kids and guests are offered no link for outsiders', async () => {
    const g = /** @type {any} */ (globalThis);
    const before = g.kibotoUser;
    g.kibotoUser = { username: 'lea', role_id: 'kid' };
    try {
      const win = await open();
      const sub = win.fileList.find((f) => f.name === 'sub');
      win.selectedPaths.add(sub.path);
      win.contextMenu.show(new MouseEvent('contextmenu', { clientX: 1, clientY: 1 }), sub);
      const acts = [...document.querySelectorAll('#fm-context-menu [data-act]')].map((el) => el.dataset.act);
      expect(acts).toContain('info');
      expect(acts).not.toContain('share');
      expect(acts).not.toContain('ask-files');
      win.contextMenu.hide();
      win.handleAction('more-sheet', '/mnt/user/a/sub', 'sub');
      const labels = vi
        .mocked(showBottomSheet)
        .mock.calls.at(-1)[0]
        .items.map((i) => i.label);
      expect(labels).toContain('Open in a new tab');
      expect(labels).not.toContain('Ask for files…');
      expect(labels).not.toContain('Share…');
    } finally {
      g.kibotoUser = before;
    }
  });

  it('a menu on a window without tabs offers no new tab', () => {
    const fm = {
      selectedPaths: new Set(['/x']),
      fileList: [],
      currentPath: '/',
      currentSortBy: 'name',
      currentSortDir: 'asc',
    };
    const menu = new FmContextMenu(fm);
    menu.show(new MouseEvent('contextmenu', { clientX: 1, clientY: 1 }), { name: 'x', path: '/x' });
    expect(document.querySelector('#fm-context-menu [data-act="info"]').textContent).toContain('Details');
    expect(document.querySelector('#fm-context-menu [data-act="new-tab"]')).toBeNull();
    menu.hide();
  });
});

describe('the details panel', () => {
  it('is off by default, turns on with its header button, follows the selection, and is remembered', async () => {
    const win = await open();
    const pane = win.windowEl.querySelector('.fm-details-pane');
    expect(pane.hidden).toBe(true);
    expect(win.windowEl.querySelector('.fm-inspector-pane, .fm-preview-pane, .fm-btn-inspector-toggle')).toBeNull();
    win.windowEl.querySelector('.fm-toolbar .fm-details-btn').click();
    expect(pane.hidden).toBe(false);
    expect(localStorage.getItem('kiboto_fm_preview')).toBe('1');
    win.selectedPaths.add('/mnt/user/a/a.txt');
    win.updateRowSelectionUI();
    win.updateSelectionToolbar();
    await until(() => pane.querySelector('.fm-det-name')?.textContent === 'a.txt');
    closeAllFileManagerWindows();
    const again = await open('/mnt/user/b');
    expect(again.windowEl.querySelector('.fm-details-pane').hidden).toBe(false); // remembered
  });
});

describe('the share sheet', () => {
  it('shows the link already made as the sheet’s own, with its QR code (filescv-b)', async () => {
    openShareLinkModal('/mnt/user/a/sub', 'sub');
    await until(() => !document.querySelector('#fm-share-result-section').hidden);
    expect(document.querySelector('#fm-share-title').textContent).toContain('Share “sub”');
    expect(document.querySelector('#fm-share-link-state').textContent).toContain('0 files received');
    expect(document.querySelector('#fm-share-url-output').value).toMatch(/\/s\/k$/);
    expect(document.querySelector('#fm-share-links').textContent).toBe(''); // it is not listed twice
    expect(document.querySelector('#fm-share-kind').value).toBe('upload'); // its choices, as made
    const qr = document.querySelector('#fm-share-result-section .fm-share-qr-btn');
    expect(qr.getAttribute('aria-label')).toBe('Show the QR code');
    qr.click();
    await until(() => document.querySelector('#fm-share-qr svg'));
    expect(document.querySelector('#fm-share-qr').hidden).toBe(false);
  });
});

describe("Files' Settings in the window (filesui-c)", () => {
  it('the gear opens them, and pictures of files can be turned off', async () => {
    globalThis.kibotoUser = { role_id: 'adult', preferences: {} };
    const win = await open();
    win.setViewMode('icon');
    await until(() => win.list.querySelector('.fm-thumb-img'));
    win.windowEl.querySelector('.fm-toolbar .fm-settings-btn').click();
    await until(() => document.querySelector('#fm-settings-modal [data-cfg="thumbs"]'));
    const thumbs = document.querySelector('#fm-settings-modal [data-cfg="thumbs"]');
    thumbs.value = 'never';
    thumbs.dispatchEvent(new Event('change', { bubbles: true }));
    await until(() => win.fileList.length && !win.list.querySelector('.fm-thumb-img'));
    expect(globalThis.kibotoUser.preferences.files.thumbs).toBe('never');
    expect(vi.mocked(api.post).mock.calls.filter((c) => c[0] === '/api/fs/thumbs/prefetch')).toHaveLength(1); // not again
    document.querySelector('#fm-cfg-close').click();
    expect(document.querySelector('#fm-settings-modal')).toBeNull();
  });

  it('a new window starts where the person left off, when they chose that', async () => {
    globalThis.kibotoUser = { role_id: 'adult', preferences: { files: { start: 'last' } } };
    localStorage.setItem('kiboto_fm_last_path', '/mnt/user/b');
    const win = openFileManager();
    await until(() => win.fileList.length > 0);
    expect(win.currentPath).toBe('/mnt/user/b');
  });
});
