// File Explorer fixes from the 4 Dec re-audit in a real window: late search, AI search and Recent answers
// (UI-3), Properties of this folder → Change permissions (UI-13), and Undo on an older delete toast (UI-24).
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { initFileManager, openNewFileManagerWindow, closeAllFileManagerWindows } from '../components/file-manager.js';
import { DockManager } from '../components/dock/dock-manager.js';
import { lastUndo, forgetUndo } from '../components/fm-undo.js';
import { api } from '../api.js';
import { showActionToast } from '../toast.js';

const listing = (path) => ({
  current: path,
  dirs: [
    { name: 'a.txt', path: `${path}/a.txt`, is_dir: false, size: 1, mtime: 1 },
    { name: 'b.jpg', path: `${path}/b.jpg`, is_dir: false, size: 2, mtime: 2 },
  ],
  roots: ['/mnt/user'],
  can_write: true,
});

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { getToken: vi.fn().mockReturnValue('t') },
  pageHeaders: () => ({ 'X-Kiboto-Page': 'pk' }),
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

/** A promise and the hands that settle it, for an answer that comes late. */
function late() {
  let resolve = (_v) => {};
  const promise = new Promise((r) => (resolve = r));
  return { promise, resolve };
}

/** @type {Map<string, ReturnType<typeof late>>} */
let gates;

beforeEach(() => {
  document.body.className = '';
  document.body.innerHTML =
    '<div id="desktop"><div id="fm-desktop-icon"></div></div><div id="os-dock-container"><div id="os-dock"></div></div>';
  window.DockManager = DockManager;
  DockManager.windows = {};
  DockManager.activeId = null;
  localStorage.clear();
  gates = new Map();
  vi.mocked(api.get).mockImplementation(async (url) => {
    const u = String(url);
    for (const [prefix, gate] of gates) if (u.startsWith(prefix)) return gate.promise;
    if (u.startsWith('/api/browse')) return listing(decodeURIComponent(u.match(/path=([^&]*)/)?.[1] || '/mnt/user'));
    return {};
  });
  vi.mocked(api.post).mockResolvedValue({});
  window._fmInitialized = false;
  delete document._fmDocKbBound;
  forgetUndo();
  initFileManager();
});

afterEach(() => {
  closeAllFileManagerWindows();
  document.body.innerHTML = '';
  delete window.DockManager;
  vi.clearAllMocks();
});

async function open(path = '/mnt/user/a') {
  const win = openNewFileManagerWindow(path);
  await vi.waitFor(() => expect(win.fileList.length).toBeGreaterThan(0));
  return win;
}

const found = [{ name: 'old.txt', path: '/mnt/user/a/deep/old.txt', is_dir: false, size: 3, mtime: 3 }];

describe('UI-3: a late answer never fills another folder’s list', () => {
  it('a search answer that arrives after another folder opened is dropped, and its request is stopped', async () => {
    const win = await open();
    const gate = late();
    gates.set('/api/fs/search', gate);
    const searching = win.executeBackendSearch('old');
    await vi.waitFor(() => expect(gates.size).toBe(1));
    const signal = vi.mocked(api.get).mock.calls.find((c) => String(c[0]).startsWith('/api/fs/search'))[1].signal;
    await win.loadPath('/mnt/user/b');
    expect(signal.aborted).toBe(true);
    gate.resolve({ results: found, total: 1, more: false });
    await searching;
    expect(win.currentPath).toBe('/mnt/user/b');
    expect(win.fileList.map((f) => f.path)).toEqual(['/mnt/user/b/a.txt', '/mnt/user/b/b.jpg']);
    expect(win.isSearching).toBe(false);
  });

  it('a search typed and waiting for its moment does not start after the folder changed', async () => {
    const win = await open();
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    try {
      win.searchInput.value = 'old';
      win.liveSearch(300);
      const browsing = win.loadPath('/mnt/user/b');
      await vi.advanceTimersByTimeAsync(400);
      await browsing;
    } finally {
      vi.useRealTimers();
    }
    expect(vi.mocked(api.get).mock.calls.some((c) => String(c[0]).startsWith('/api/fs/search'))).toBe(false);
  });

  it('the AI search is stopped and its late answer dropped', async () => {
    const win = await open();
    const gate = late();
    vi.mocked(api.post).mockImplementation(async (url) => (url === '/api/media/search' ? gate.promise : {}));
    win.aiSearchMode = true;
    const searching = win.executeBackendSearch('red car');
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/media/search', expect.anything(), expect.anything())
    );
    const opts = vi.mocked(api.post).mock.calls.find((c) => c[0] === '/api/media/search')[2];
    await win.loadPath('/mnt/user/b');
    expect(opts.signal.aborted).toBe(true);
    gate.resolve({ results: [{ file_path: '/mnt/user/a/car.jpg', file_name: 'car.jpg', score: 0.9 }] });
    await searching;
    expect(win.fileList.map((f) => f.name)).toEqual(['a.txt', 'b.jpg']);
  });

  it('Recent answering late does not replace the folder opened meanwhile', async () => {
    const win = await open();
    const gate = late();
    gates.set('/api/fs/recent', gate);
    const recent = win.showRecent();
    await vi.waitFor(() => expect(gates.size).toBe(1));
    await win.loadPath('/mnt/user/b');
    gate.resolve({ items: found });
    await recent;
    expect(win._serverSearch).toBeNull();
    expect(win.fileList.map((f) => f.path)).toEqual(['/mnt/user/b/a.txt', '/mnt/user/b/b.jpg']);
  });

  it('"Show more" answering after a new search started is dropped', async () => {
    const win = await open();
    win._serverSearch = { q: 'old', items: found.slice(), total: 5, more: true };
    const gate = late();
    gates.set('/api/fs/search', gate);
    const more = win.searchMore();
    await vi.waitFor(() => expect(gates.size).toBe(1));
    await win.loadPath('/mnt/user/b');
    gate.resolve({ results: found, total: 5, more: false });
    await more;
    expect(win.fileList.map((f) => f.name)).toEqual(['a.txt', 'b.jpg']);
  });

  it('a folder that cannot be opened leaves nothing selected out of sight', async () => {
    const win = await open();
    win.selectedPaths.add('/mnt/user/a/a.txt');
    vi.mocked(api.get).mockRejectedValueOnce(Object.assign(new Error('gone'), { status: 404 }));
    await win.loadPath('/mnt/user/gone');
    expect(win.list.textContent).toContain("couldn't be opened");
    expect(win.selectedPaths.size).toBe(0);
  });
});

describe('UI-13: the details of this folder → Change permissions edits that folder', () => {
  afterEach(() => {
    delete (/** @type {any} */ (globalThis).kibotoUser);
    document.getElementById('fm-perm-editor')?.remove();
  });

  it('the editor opens on the folder in view, not on the selected file', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', scopes: ['*'] };
    const win = await open();
    win.selectedPaths.add('/mnt/user/a/a.txt');
    win.openDetails(null);
    expect(win.selectedPaths.size).toBe(0); // nothing in it stays selected
    const panel = win.windowEl.querySelector('.fm-details-pane');
    expect(panel.querySelector('.fm-det-name').textContent).toBe('a');
    [...panel.querySelectorAll('.fm-det-experts button')].find((b) => b.textContent === 'Change permissions').click();
    await vi.waitFor(() =>
      expect(vi.mocked(api.get).mock.calls.map(([u]) => u)).toContain('/api/fs/permissions?path=%2Fmnt%2Fuser%2Fa')
    );
    await vi.waitFor(() => expect(document.querySelector('#fm-perm-editor h3')?.textContent).toBe('Permissions of a'));
  });

  it('the details follow the selection again once something is chosen', async () => {
    const win = await open();
    win.openDetails(null);
    const panel = win.windowEl.querySelector('.fm-details-pane');
    expect(panel.querySelector('.fm-det-name').textContent).toBe('a');
    win.selectedPaths.add('/mnt/user/a/a.txt');
    win.updateRowSelectionUI();
    await vi.waitFor(() => expect(panel.querySelector('.fm-det-name').textContent).toBe('a.txt'));
  });
});

describe('UI-24: Undo on an older delete toast keeps the newer delete’s Ctrl+Z', () => {
  it('only the delete that toast is for is forgotten', async () => {
    const win = await open();
    win.offerUndo(['t1']);
    const olderUndo = vi.mocked(showActionToast).mock.calls.at(-1)[2];
    const newer = { kind: 'delete', trashIds: ['t2'] };
    const { rememberUndo } = await import('../components/fm-undo.js');
    rememberUndo(newer);
    await olderUndo();
    expect(lastUndo()).toBe(newer);
    expect(api.post).toHaveBeenCalledWith('/api/fs/trash/restore', { item_id: 't1' });
    // its own toast's Undo does forget it
    win.offerUndo(newer.trashIds);
    await vi.mocked(showActionToast).mock.calls.at(-1)[2]();
    expect(lastUndo()).toBeNull();
  });
});
