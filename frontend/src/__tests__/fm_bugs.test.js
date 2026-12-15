// File Explorer phase 1: the thirteen bugs of the review, each with a test that failed before.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  FileManagerWindow,
  executeTransferWithConflictCheck,
  showCollisionModal,
  initFileManager,
  openNewFileManagerWindow,
  closeAllFileManagerWindows,
  announceChange,
} from '../components/file-manager.js';
import {
  zipUrl,
  readDropPayload,
  setLiveDrag,
  deletePaths,
  splitSameFolder,
  planTransfer,
  readDeleteResult,
} from '../components/fm-actions.js';
import { askConflicts, clashSide } from '../components/fm-conflict-dialog.js';
import { KibotoEventBus } from '../event-bus.js';
import { api } from '../api.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn().mockResolvedValue({}) },
  auth: { getToken: vi.fn().mockReturnValue('t') },
  ApiError: class ApiError extends Error {
    static fromBody(_status, body) {
      return new this(body?.detail || '');
    }
  },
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
const posts = (url) => api.post.mock.calls.filter((c) => c[0] === url);

function listing(path, names, extra = {}) {
  return {
    current: path,
    roots: ['/mnt/user'],
    dirs: names.map((n) => ({ name: n, path: `${path}/${n}`, is_dir: !n.includes('.'), size: 1, mtime: 1 })),
    ...extra,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
  api.post.mockResolvedValue({});
  api.get.mockImplementation((url) => {
    const path = decodeURIComponent(String(url).match(/path=([^&]*)/)?.[1] || '/mnt/user');
    return Promise.resolve(listing(path, ['a.txt', 'b.txt', 'sub']));
  });
});

afterEach(() => {
  closeAllFileManagerWindows();
  document.body.innerHTML = '';
  setLiveDrag(null);
});

describe('download of several items', () => {
  it('sends one paths parameter per item, so every item is in the zip and commas work', () => {
    const url = zipUrl(['/mnt/user/a,b.txt', '/mnt/user/c d.txt']);
    const params = new URL(url, 'http://x').searchParams.getAll('paths');
    expect(params).toEqual(['/mnt/user/a,b.txt', '/mnt/user/c d.txt']);
  });

  it('the selection bar downloads several items in one zip', async () => {
    window._fmInitialized = false;
    initFileManager();
    const fm = openNewFileManagerWindow('/mnt/user');
    await flush();
    const open = vi.spyOn(window, 'open').mockImplementation(() => null);
    fm.selectedPaths = new Set(['/mnt/user/a.txt', '/mnt/user/b.txt']);
    fm.bulkZipBtn.click();
    expect(open.mock.calls[0][0]).toBe(zipUrl(['/mnt/user/a.txt', '/mnt/user/b.txt']));
    open.mockRestore();
  });
});

describe('copy and paste in the same folder', () => {
  it('makes a second copy beside the first instead of a clash with itself', async () => {
    api.post.mockImplementation((url) =>
      Promise.resolve(url === '/api/fs/transfer/async' ? { task_id: 't1' } : { has_conflict: false })
    );
    const res = await executeTransferWithConflictCheck(['/mnt/user/a.txt', '/mnt/user/b.txt'], '/mnt/user', 'copy');
    expect(res.started).toBe(true);
    expect(posts('/api/fs/conflict-check')).toHaveLength(0); // nothing to clash with: itself
    expect(posts('/api/fs/transfer/async')[0][1]).toMatchObject({
      sources: ['/mnt/user/a.txt', '/mnt/user/b.txt'],
      destination_dir: '/mnt/user',
      action: 'copy',
      collision_policy: 'keep_both',
    });
    expect(splitSameFolder(['/a/x', '/b/y'], '/a/')).toEqual({ same: ['/a/x'], other: ['/b/y'] });
  });

  it('a move into the folder an item is in already does nothing', async () => {
    const res = await executeTransferWithConflictCheck(['/mnt/user/a.txt'], '/mnt/user', 'move');
    expect(res.started).toBe(false);
    expect(api.post).not.toHaveBeenCalled();
  });
});

describe('cut and paste', () => {
  it('cancelling the question keeps what was cut, and a paste does not reload three times', async () => {
    window._fmInitialized = false;
    initFileManager();
    const fm = openNewFileManagerWindow('/mnt/user/dest');
    await flush();
    fm.fileList = [{ name: 'a.txt', path: '/mnt/user/src/a.txt', is_dir: false }];
    fm.selectedPaths = new Set(['/mnt/user/src/a.txt']);
    fm.handleClipboardAction('move');
    api.post.mockImplementation((url) =>
      Promise.resolve(
        url === '/api/fs/conflict-check' ? { has_conflict: true, conflicts: [{ name: 'a.txt', is_dir: false }] } : {}
      )
    );
    const refresh = vi.fn();
    KibotoEventBus.on('fm:refresh', refresh);
    const pasted = fm.handlePaste();
    await vi.waitFor(() => expect(document.querySelector('#modal-fm-collision [role="dialog"]')).not.toBeNull());
    document.getElementById('fm-collision-close').click(); // ✕: nothing is brought
    expect((await pasted).started).toBe(false);
    expect(refresh).not.toHaveBeenCalled(); // nothing changed, nothing reloads
    // still cut: a second paste asks again about the same item, and a move then empties the clipboard
    const again = fm.handlePaste();
    await vi.waitFor(() => expect(posts('/api/fs/conflict-check')).toHaveLength(2));
    expect(posts('/api/fs/conflict-check')[1][1].sources).toEqual(['/mnt/user/src/a.txt']);
    await vi.waitFor(() => expect(document.getElementById('fm-collision-overwrite')).not.toBeNull());
    document.getElementById('fm-collision-overwrite').click();
    expect((await again).started).toBe(true);
    expect((await fm.handlePaste()).started).toBe(false); // the clipboard is empty now
    KibotoEventBus.off('fm:refresh', refresh);
  });
});

describe('the question about names already there', () => {
  const clashes = [
    {
      name: 'photos',
      is_dir: true,
      source: { size: 0, mtime: 1, is_dir: true },
      dest: { size: 0, mtime: 2, is_dir: true },
    },
    { name: 'a.txt', is_dir: false, source_size: 10, dest_size: 20 },
  ];

  it('is a dialog: named, Esc cancels, the keys stay inside, the focus comes back', async () => {
    const opener = document.createElement('button');
    document.body.append(opener);
    opener.focus();
    const answer = askConflicts({ conflicts: clashes, action: 'copy' });
    const dlg = document.querySelector('#modal-fm-collision [role="dialog"]');
    expect(dlg.getAttribute('aria-modal')).toBe('true');
    expect(document.getElementById(dlg.getAttribute('aria-labelledby')).textContent).toBeTruthy();
    const buttons = [...dlg.querySelectorAll('button, input')];
    buttons.at(-1).focus();
    buttons.at(-1).dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }));
    expect(document.activeElement).toBe(buttons[0]); // wrapped round, not out of the dialog
    buttons[0].dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true })
    );
    expect(document.activeElement).toBe(buttons.at(-1));
    dlg.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    expect(await answer).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  it('offers Keep both for folders too, and every word is translated (no "Directory")', async () => {
    const answer = askConflicts({ conflicts: clashes, action: 'copy' });
    const dlg = document.getElementById('modal-fm-collision');
    expect(dlg.querySelector('#fm-collision-keep-both')).not.toBeNull();
    expect(dlg.querySelector('#fm-collision-merge')).not.toBeNull();
    expect(dlg.textContent).not.toContain('Directory');
    expect(dlg.textContent).toContain('Folder');
    expect(dlg.textContent).toContain('Do the same for the other one');
    /** @type {HTMLInputElement} */ (document.getElementById('fm-collision-same')).checked = true;
    document.getElementById('fm-collision-keep-both').click();
    expect(await answer).toEqual({ policy: 'keep_both', policies: { photos: 'keep_both' }, forRest: true });
    expect(clashSide(clashes[1], 'dest').size).toBe(20); // the older answer's fields still read
  });

  it('reads source_info / dest_info first, then source / dest, then the flat fields', () => {
    const c = {
      name: 'x',
      source: '/a/x',
      source_info: { size: 5, mtime: 9, is_dir: false },
      dest_info: { size: 7, mtime: 3, is_dir: true },
    };
    expect(clashSide(c, 'source')).toEqual({ size: 5, mtime: 9, isDir: false });
    expect(clashSide(c, 'dest')).toEqual({ size: 7, mtime: 3, isDir: true });
    expect(clashSide({ source: { size: 2, mtime: 1 } }, 'source').size).toBe(2);
    expect(clashSide({ dest_size: 4, is_dir: true }, 'dest')).toEqual({ size: 4, mtime: 0, isDir: true });
  });

  it('asks one clash at a time, each answered on its own unless "Do the same" is ticked', async () => {
    const answer = askConflicts({ conflicts: clashes, action: 'move' });
    expect(document.getElementById('modal-fm-collision').textContent).toContain('Item 1 of 2');
    document.getElementById('fm-collision-merge').click(); // photos: merge
    expect(document.getElementById('modal-fm-collision').textContent).toContain('File 2 of 2'); // a.txt is a file
    expect(document.getElementById('fm-collision-same')).toBeNull(); // the last one: nothing left to do the same for
    document.getElementById('fm-collision-skip').click(); // a.txt: skip
    expect(await answer).toEqual({ policy: 'skip', policies: { photos: 'merge', 'a.txt': 'skip' }, forRest: false });
    const clashing = (s) => ['/s/photos', '/s/a.txt'].includes(s);
    expect(planTransfer(['/s/photos', '/s/a.txt', '/s/new'], await answer, clashing)).toEqual({
      sources: ['/s/photos', '/s/new'], // a.txt is skipped, so it is not sent at all
      policy: 'skip',
      policies: { photos: 'merge' },
    });
    // one choice left for every item: it is the transfer's own, no per-item list
    expect(planTransfer(['/s/photos', '/s/a.txt'], await answer, clashing)).toEqual({
      sources: ['/s/photos'],
      policy: 'merge',
      policies: {},
    });
  });

  it('answers given one by one go in one transfer, each item with its own choice', async () => {
    api.post.mockImplementation((url) =>
      Promise.resolve(
        url === '/api/fs/conflict-check'
          ? {
              has_conflict: true,
              conflicts: [
                { name: 'photos', source: '/s/photos', source_info: { is_dir: true }, dest_info: { is_dir: true } },
                { name: 'a.txt', source: '/s/a.txt', source_info: { size: 1 }, dest_info: { size: 2 } },
              ],
            }
          : { status: 'ok', task_id: 't9' }
      )
    );
    const done = executeTransferWithConflictCheck(['/s/photos', '/s/a.txt', '/s/new'], '/d', 'copy');
    await vi.waitFor(() => expect(document.getElementById('fm-collision-merge')).not.toBeNull());
    document.getElementById('fm-collision-merge').click(); // photos: merge
    document.getElementById('fm-collision-overwrite').click(); // a.txt: replace
    expect((await done).started).toBe(true);
    const starts = posts('/api/fs/transfer/async');
    expect(starts).toHaveLength(1); // one transfer, not one per choice
    expect(starts[0][1]).toEqual({
      sources: ['/s/photos', '/s/a.txt', '/s/new'],
      destination_dir: '/d',
      action: 'copy',
      collision_policy: 'overwrite',
      policies: { photos: 'merge' },
    });
  });

  it('items skipped on their own are not sent; the rest go in one transfer', async () => {
    api.post.mockImplementation((url) =>
      Promise.resolve(
        url === '/api/fs/conflict-check'
          ? {
              has_conflict: true,
              conflicts: [
                { name: 'photos', is_dir: true },
                { name: 'a.txt', is_dir: false },
              ],
            }
          : { task_id: 't' }
      )
    );
    const run = executeTransferWithConflictCheck(['/s/photos', '/s/a.txt'], '/d', 'copy');
    await vi.waitFor(() => expect(document.getElementById('fm-collision-merge')).not.toBeNull());
    document.getElementById('fm-collision-merge').click();
    document.getElementById('fm-collision-skip').click();
    await run;
    const started = posts('/api/fs/transfer/async').map((c) => [c[1].sources, c[1].collision_policy]);
    expect(started).toEqual([[['/s/photos'], 'merge']]);
  });

  it('the dialog opened on its own starts the transfer it was asked for', async () => {
    api.post.mockResolvedValue({ task_id: 't' });
    const onResolved = vi.fn();
    const done = showCollisionModal({
      sources: ['/s/a.txt'],
      destinationDir: '/d',
      action: 'copy',
      conflicts: [{ name: 'a.txt', is_dir: false }],
      onResolved,
    });
    document.getElementById('fm-collision-overwrite').click();
    expect((await done).started).toBe(true);
    expect(posts('/api/fs/transfer/async')[0][1].collision_policy).toBe('overwrite');
    const cancelled = showCollisionModal({ sources: ['/s/a'], destinationDir: '/d', action: 'copy', conflicts: [] });
    document.getElementById('fm-collision-close').click();
    expect((await cancelled).started).toBe(false);
  });
});

describe('drag and drop', () => {
  it('a drag is forgotten when it ends: files dropped right after upload instead of moving the old selection', () => {
    setLiveDrag({ paths: ['/mnt/user/old.txt'], action: 'move' });
    setLiveDrag(null); // dragend
    const drop = { dataTransfer: { types: ['Files'], getData: () => '' } };
    expect(readDropPayload(drop)).toBeNull();
    expect(window._activeDragPayload).toBeNull();
    const json = {
      dataTransfer: { types: ['application/json'], getData: () => JSON.stringify({ paths: ['/x'], action: 'copy' }) },
    };
    expect(readDropPayload(json).paths).toEqual(['/x']);
    const broken = { dataTransfer: { types: ['application/json'], getData: () => '{' } };
    expect(readDropPayload(broken)).toBeNull();
  });

  it('a drag that ends clears it at once, not after 2.5 s', async () => {
    window._fmInitialized = false;
    initFileManager();
    const win = openNewFileManagerWindow('/mnt/user');
    await flush();
    const row = document.createElement('div');
    row.className = 'fm-row';
    row.dataset.path = '/mnt/user/a.txt';
    win.list.append(row);
    win.fileList = [{ name: 'a.txt', path: '/mnt/user/a.txt', is_dir: false }];
    const dt = { setData: vi.fn(), setDragImage: vi.fn() };
    const start = new Event('dragstart', { bubbles: true });
    start.dataTransfer = dt;
    row.dispatchEvent(start);
    expect(window._activeDragPayload.paths).toEqual(['/mnt/user/a.txt']);
    row.dispatchEvent(new Event('dragend', { bubbles: true }));
    expect(window._activeDragPayload).toBeNull();
    expect(window.__kibotoActiveFmDrag).toBeNull();
  });

  it('dropped text starting with "/" moves nothing; dropped files upload', async () => {
    const fm = Object.create(FileManagerWindow.prototype);
    Object.assign(fm, { currentPath: '/mnt/user', uploadFiles: vi.fn(), uploadExtractedEntries: vi.fn() });
    const e = {
      altKey: false,
      dataTransfer: {
        types: ['text/plain'],
        getData: (t) => (t === 'text/plain' ? '/mnt/user/secret' : ''),
        files: [],
      },
    };
    expect(readDropPayload(e)).toBeNull();
    await fm.dropOnto(e, '/mnt/user/dest');
    expect(api.post).not.toHaveBeenCalled();
    expect(fm.uploadFiles).not.toHaveBeenCalled();
    const files = [new File(['x'], 'x.txt')];
    await fm.dropOnto(
      { altKey: false, dataTransfer: { types: ['Files'], getData: () => '', files } },
      '/mnt/user/dest/'
    );
    expect(fm.uploadFiles).toHaveBeenCalledWith(files, '/mnt/user/dest');
  });

  it('a File Explorer drag dropped on a folder moves the items there (copy with Alt)', async () => {
    const fm = Object.create(FileManagerWindow.prototype);
    Object.assign(fm, { currentPath: '/mnt/user' });
    api.post.mockImplementation((url) =>
      Promise.resolve(url === '/api/fs/conflict-check' ? { has_conflict: false } : { task_id: 't' })
    );
    setLiveDrag({ paths: ['/mnt/user/a.txt'], action: 'move' });
    await fm.dropOnto({ altKey: true, dataTransfer: { types: [], getData: () => '' } }, '/mnt/user/sub');
    expect(posts('/api/fs/transfer/async')[0][1]).toMatchObject({ action: 'copy', destination_dir: '/mnt/user/sub' });
    expect(window._activeDragPayload).toBeNull();
  });
});

describe('refresh', () => {
  it('keeps the scroll, the search and the selection, also beyond the first 200 items', async () => {
    window._fmInitialized = false;
    initFileManager();
    const fm = openNewFileManagerWindow('/mnt/user/big');
    await flush();
    const names = Array.from({ length: 300 }, (_, i) => `f${String(i).padStart(3, '0')}.txt`);
    api.get.mockImplementation((url) => {
      const u = String(url);
      const offset = Number(u.match(/offset=(\d+)/)?.[1] || 0);
      const limit = Number(u.match(/limit=(\d+)/)?.[1] || 200);
      const all = listing('/mnt/user/big', names).dirs;
      return Promise.resolve({
        current: '/mnt/user/big',
        roots: [],
        dirs: all.slice(offset, offset + limit),
        total: 300,
      });
    });
    await fm.loadPath('/mnt/user/big');
    await vi.waitFor(() => expect(fm.allEntries.length).toBe(300));
    fm.selectedPaths = new Set(['/mnt/user/big/f250.txt']);
    fm.searchInput.value = 'f2';
    fm.handleSearchInput('f2');
    Object.defineProperty(fm.viewport, 'scrollTop', { value: 420, writable: true, configurable: true });
    await fm.refresh();
    // the Refresh button reads the folder again
    expect(api.get.mock.calls.filter((c) => String(c[0]).includes('offset=0')).at(-1)[0]).toContain('&fresh=1');
    expect(fm.searchQuery).toBe('f2');
    expect(fm.searchInput.value).toBe('f2');
    expect(fm.viewport.scrollTop).toBe(420);
    expect(fm.selectedPaths.has('/mnt/user/big/f250.txt')).toBe(true); // kept until the whole folder is read
    await vi.waitFor(() => expect(fm.allEntries.length).toBe(300));
    expect(fm.selectedPaths.has('/mnt/user/big/f250.txt')).toBe(true);
    expect(fm.fileList.every((f) => f.name.startsWith('f2'))).toBe(true);
  });

  it("adds a big folder's pages to one list of its own, and waits while the tab is hidden (A11-PERF-19)", async () => {
    window._fmInitialized = false;
    initFileManager();
    const fm = openNewFileManagerWindow('/mnt/user/cam');
    await flush();
    const names = Array.from({ length: 2300 }, (_, i) => `IMG_${String(i).padStart(4, '0')}.jpg`);
    const all = listing('/mnt/user/cam', names).dirs;
    const first = { current: '/mnt/user/cam', roots: [], dirs: all.slice(0, 200), total: 2300 };
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    api.get.mockImplementation((url) => {
      const offset = Number(String(url).match(/offset=(\d+)/)?.[1] || 0);
      const limit = Number(String(url).match(/limit=(\d+)/)?.[1] || 200);
      if (!offset) return Promise.resolve(first); // one answer object, as merged requests share it
      return Promise.resolve({ ...first, dirs: all.slice(offset, offset + limit) });
    });
    try {
      await fm.loadPath('/mnt/user/cam');
      await flush();
      // the tab is hidden: only the first page so far
      expect(api.get.mock.calls.filter((c) => /offset=[1-9]/.test(String(c[0])))).toHaveLength(0);
      expect(fm.allEntries).toHaveLength(200);
      hidden.mockReturnValue(false);
      document.dispatchEvent(new Event('visibilitychange'));
      await vi.waitFor(() => expect(fm.allEntries).toHaveLength(2300));
      expect(fm.allEntries.map((f) => f.name)).toEqual(names);
      expect(first.dirs).toHaveLength(200); // the answer the first page came in is left as it was
      expect(api.get.mock.calls.filter((c) => /offset=[1-9]/.test(String(c[0])))).toHaveLength(3);
    } finally {
      hidden.mockRestore();
    }
  });

  it('stops waiting for a hidden tab when the folder is left', async () => {
    const { tabShown } = await import('../components/file-manager.js');
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    try {
      const ac = new AbortController();
      let done = false;
      tabShown(ac.signal).then(() => (done = true));
      document.dispatchEvent(new Event('visibilitychange')); // still hidden
      await flush();
      expect(done).toBe(false);
      ac.abort();
      await flush();
      expect(done).toBe(true);
      await tabShown(ac.signal); // already stopped: at once
    } finally {
      hidden.mockRestore();
    }
  });

  it('a change elsewhere reloads only the windows showing that folder, once, without asking to wake a disk', async () => {
    window._fmInitialized = false;
    initFileManager();
    openNewFileManagerWindow('/mnt/user/a');
    openNewFileManagerWindow('/mnt/user/b');
    await flush();
    api.get.mockClear();
    announceChange(['/mnt/user/b']);
    await flush();
    const urls = api.get.mock.calls.map((c) => decodeURIComponent(c[0]));
    expect(urls.filter((u) => u.includes('path=/mnt/user/b&'))).toHaveLength(1);
    expect(urls.some((u) => u.includes('path=/mnt/user/a&'))).toBe(false);
    const opts = api.get.mock.calls[0][1];
    expect(opts._confirmRetry).toBe(true); // a 428 is not turned into a "wake the disk?" question
    // the server's own word about the same change (fs_change) right after: no second reload
    KibotoEventBus.emit('fm:refresh', { dirs: ['/mnt/user/b'] });
    await flush();
    expect(api.get.mock.calls.filter((c) => decodeURIComponent(c[0]).includes('path=/mnt/user/b&'))).toHaveLength(1);
  });

  it('a background refresh of a sleeping disk says nothing and leaves the list', async () => {
    const fm = Object.create(FileManagerWindow.prototype);
    fm.list = document.createElement('div');
    fm.list.textContent = 'old list';
    fm.showAsleep = vi.fn();
    fm.showLoadFailed = vi.fn();
    api.get.mockRejectedValueOnce(Object.assign(new Error('confirm'), { status: 428, error: 'confirmation_required' }));
    await fm.loadPath('/mnt/disk1/x', true, true, { background: true, keepView: true });
    expect(fm.showAsleep).not.toHaveBeenCalled();
    expect(fm.showLoadFailed).not.toHaveBeenCalled();
    expect(fm.list.textContent).toBe('old list');
  });
});

describe('search', () => {
  it('server results come in pages with "Show more", and each says where it lives', async () => {
    window._fmInitialized = false;
    initFileManager();
    const fm = openNewFileManagerWindow('/mnt/user');
    await flush();
    api.get.mockImplementation((url) => {
      const u = decodeURIComponent(String(url));
      if (!u.startsWith('/api/fs/search')) return Promise.resolve(listing('/mnt/user', []));
      const offset = Number(u.match(/offset=(\d+)/)[1]);
      const results = [
        { name: `cat${offset}.jpg`, path: `/mnt/user/Photos/2024/cat${offset}.jpg`, is_dir: false, size: 1, mtime: 1 },
      ];
      return Promise.resolve({ results, total: 2, more: offset === 0 });
    });
    await fm.executeBackendSearch('cat');
    expect(api.get.mock.calls.at(-1)[0]).toContain('offset=0');
    expect(fm.list.querySelector('.fm-col-type').textContent).toBe('Photos/2024');
    const more = fm.list.querySelector('[data-act="show-more"]');
    expect(more.textContent).toContain('1 of 2');
    more.click();
    await vi.waitFor(() => expect(fm.fileList).toHaveLength(2));
    expect(api.get.mock.calls.at(-1)[0]).toContain('offset=1');
    expect(fm.list.querySelector('[data-act="show-more"]')).toBeNull();
    // typing narrows this folder again
    fm.handleSearchInput('zzz');
    expect(fm.list.textContent).toContain('Nothing here matches');
    fm.list.querySelector('button').click();
    expect(fm.isSearching).toBe(false);
  });

  it('a result in the folder searched says "This folder"', () => {
    const fm = Object.create(FileManagerWindow.prototype);
    fm.currentPath = '/mnt/user';
    expect(fm.foundIn({ path: '/mnt/user/a.txt' })).toBe('This folder');
    expect(fm.foundIn({ path: '/elsewhere/a.txt', dir: '/elsewhere' })).toBe('/elsewhere');
  });
});

describe('delete', () => {
  it('several items go in one request, and every window hears once', async () => {
    api.post.mockResolvedValueOnce({
      results: [
        { path: '/mnt/user/a.txt', status: 'ok', trash_id: 'x1' },
        { path: '/mnt/user/b.txt', status: 'ok', trash_id: 'x2' },
      ],
    });
    const fm = Object.create(FileManagerWindow.prototype);
    Object.assign(fm, { currentPath: '/mnt/user', fileList: [], offerUndo: vi.fn(), askTooLarge: vi.fn() });
    const refresh = vi.fn();
    KibotoEventBus.on('fm:refresh', refresh);
    await fm.deleteWithProgress(['/mnt/user/a.txt', '/mnt/user/b.txt']);
    expect(posts('/api/fs/delete')).toEqual([['/api/fs/delete', { paths: ['/mnt/user/a.txt', '/mnt/user/b.txt'] }]]);
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(refresh.mock.calls[0][0]).toEqual({ dirs: ['/mnt/user'] });
    expect(fm.offerUndo).toHaveBeenCalledWith(['x1', 'x2']);
    KibotoEventBus.off('fm:refresh', refresh);
  });

  it('items larger than the bin keeps are asked about together, then sent again', async () => {
    api.post
      .mockResolvedValueOnce({
        results: [
          { path: '/a', ok: true, trash_id: 't1' },
          { path: '/big', ok: false, error: 'too_large_for_bin', detail: 'large' },
          { path: '/bad', ok: false, error: 'refused', detail: 'no' },
        ],
      })
      .mockResolvedValueOnce({ trash_id: 't2' });
    const fm = Object.create(FileManagerWindow.prototype);
    Object.assign(fm, {
      currentPath: '/',
      fileList: [],
      offerUndo: vi.fn(),
      askTooLarge: vi.fn().mockResolvedValue(true),
    });
    const res = await fm.deleteWithProgress(['/a', '/big', '/bad']);
    expect(fm.askTooLarge).toHaveBeenCalledWith('/big', 1);
    expect(posts('/api/fs/delete')[1][1]).toEqual({ path: '/big', large_ok: true });
    expect(res).toEqual({ success: 2, failed: 1 });
    expect(readDeleteResult({ status: 'ok' }).ok).toBe(true);
    expect(readDeleteResult(null).error).toBe('error');
  });

  it('a server that takes one item at a time gets them one by one (it answers 422 to a list)', async () => {
    api.post
      .mockRejectedValueOnce(Object.assign(new Error('bad'), { status: 422 }))
      .mockResolvedValueOnce({ trash_id: 'y1' })
      .mockRejectedValueOnce(Object.assign(new Error('nope'), { status: 403, error: 'refused' }));
    const res = await deletePaths(['/a', '/b']);
    expect(res.map((r) => [r.trashId, r.error])).toEqual([
      ['y1', null],
      [null, 'refused'],
    ]);
    expect(posts('/api/fs/delete').slice(1)).toEqual([
      ['/api/fs/delete', { path: '/a' }],
      ['/api/fs/delete', { path: '/b' }],
    ]);
    expect(await deletePaths([])).toEqual([]);
  });
});

describe('a share the person may only read', () => {
  it('offers no Upload, New folder, Rename, Move or Delete', async () => {
    window._fmInitialized = false;
    initFileManager();
    const fm = openNewFileManagerWindow('/mnt/user/ro');
    api.get.mockResolvedValue({ ...listing('/mnt/user/ro', ['a.txt']), can_write: false });
    await fm.loadPath('/mnt/user/ro');
    expect(fm.uploadBtn.disabled).toBe(true);
    expect(fm.newFolderBtn.disabled).toBe(true);
    expect(fm.uploadBtn.title).toBe('You can only read this folder');
    fm.selectedPaths = new Set(['/mnt/user/ro/a.txt']);
    fm.updateSelectionToolbar();
    expect(fm.bulkDeleteBtn.hidden).toBe(true);
    expect(fm.bulkMoveBtn.hidden).toBe(true);
    fm.contextMenu.show(new MouseEvent('contextmenu'), fm.fileList[0]);
    const acts = [...document.querySelectorAll('#fm-context-menu [data-act]')].map((r) => r.dataset.act);
    for (const act of ['cut', 'paste', 'rename', 'duplicate', 'trash', 'archive-create'])
      expect(acts).not.toContain(act);
    expect(acts).toContain('copy');
    fm.bulkDelete();
    fm.handleAction('rename', '/mnt/user/ro/a.txt', 'a.txt');
    expect((await fm.handlePaste()).started).toBe(false);
    const { showConfirmToast, showPromptToast, showBottomSheet } = await import('../toast.js');
    expect(showConfirmToast).not.toHaveBeenCalled();
    expect(showPromptToast).not.toHaveBeenCalled();
    await fm.handleAction('more-sheet', '/mnt/user/ro/a.txt', 'a.txt');
    const labels = showBottomSheet.mock.calls.at(-1)[0].items.map((i) => i.label);
    expect(labels).not.toContain('Rename item');
    expect(labels).toContain('Download');
  });

  it('an older server that says nothing leaves everything as it was', async () => {
    window._fmInitialized = false;
    initFileManager();
    const fm = openNewFileManagerWindow('/mnt/user');
    await fm.loadPath('/mnt/user');
    expect(fm.canWrite).toBeNull();
    expect(fm.uploadBtn.disabled).toBe(false);
  });
});

describe('large folders', () => {
  it('asks the server for sorted pages and reuses the row elements as the list scrolls', async () => {
    window._fmInitialized = false;
    initFileManager();
    const fm = openNewFileManagerWindow('/mnt/user');
    await flush();
    await fm.loadPath('/mnt/user');
    expect(api.get.mock.calls.at(-1)[0]).toContain('&sort=name&order=asc');
    const before = [...fm.list.children];
    const keys = before.map((r) => r.dataset.key);
    fm.selectedPaths = new Set([fm.fileList[0].path]);
    fm.renderViewport();
    const after = [...fm.list.children];
    expect(after).toEqual(before); // the same elements
    expect(after.map((r) => r.dataset.key)).toEqual(keys); // not rebuilt for a selection
    expect(after[0].classList.contains('selected')).toBe(true);
  });

  it('a burst of scroll events draws the list once per frame', async () => {
    const fm = Object.create(FileManagerWindow.prototype);
    fm.renderViewport = vi.fn();
    const raf = vi.spyOn(globalThis, 'requestAnimationFrame').mockImplementation((cb) => setTimeout(cb, 0));
    fm.scheduleRender();
    fm.scheduleRender();
    fm.scheduleRender();
    await flush();
    expect(fm.renderViewport).toHaveBeenCalledTimes(1);
    raf.mockRestore();
  });

  it('the icon view draws cards with the same labelled "···"', async () => {
    window._fmInitialized = false;
    initFileManager();
    const fm = openNewFileManagerWindow('/mnt/user');
    await fm.loadPath('/mnt/user');
    fm.setViewMode('icon');
    const card = fm.list.querySelector('.fm-grid-card[data-name="a.txt"]');
    expect(card.getAttribute('aria-rowindex')).toBeTruthy();
    expect(card.querySelector('.fm-act-more').getAttribute('aria-label')).toBe('More actions for a.txt');
    expect(fm.list.querySelector('.fm-grid-card[data-name="sub"] .fm-card-meta').textContent).toBe('Folder');
    fm.setViewMode('list');
  });
});
