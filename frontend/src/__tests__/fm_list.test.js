// File Explorer phase 1: the cleaner list, folder sizes, the keyboard and Ctrl+Z.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  FileManagerWindow,
  initFileManager,
  openNewFileManagerWindow,
  closeAllFileManagerWindows,
  handleFmKeydown,
} from '../components/file-manager.js';
import { kindWord } from '../components/file-kind.js';
import {
  folderSize,
  wantFolderSizes,
  resetFolderSizes,
  folderSizesSupported,
  forgetFolderSizes,
} from '../components/fm-folder-sizes.js';
import { lastUndo, rememberUndo, forgetUndo } from '../components/fm-undo.js';
import { taskDirs } from '../components/transfer-center.js';
import { api } from '../api.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn().mockResolvedValue({}) },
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
const ENTRIES = [
  { name: 'Photos', path: '/mnt/user/Photos', is_dir: true, size: null, mtime: 1 },
  { name: 'Music', path: '/mnt/user/Music', is_dir: true, size: null, mtime: 1 },
  { name: 'report.pdf', path: '/mnt/user/report.pdf', is_dir: false, size: 2048, mtime: 1 },
  { name: 'beach.jpg', path: '/mnt/user/beach.jpg', is_dir: false, size: 4096, mtime: 1 },
  { name: 'budget.xlsx', path: '/mnt/user/budget.xlsx', is_dir: false, size: 10, mtime: 1 },
  { name: '.secret', path: '/mnt/user/.secret', is_dir: false, size: 1, mtime: 1 },
];

let fm;
beforeEach(async () => {
  vi.clearAllMocks();
  resetFolderSizes();
  forgetUndo();
  document.body.innerHTML = '';
  localStorage.clear();
  api.get.mockResolvedValue({ current: '/mnt/user', roots: ['/mnt/user'], dirs: ENTRIES });
  api.post.mockResolvedValue({});
  window._fmInitialized = false;
  initFileManager();
  fm = openNewFileManagerWindow('/mnt/user');
  await flush();
  await fm.loadPath('/mnt/user');
});

afterEach(() => {
  closeAllFileManagerWindows();
  document.body.innerHTML = '';
});

const rowOf = (name) => [...fm.list.querySelectorAll('.fm-row')].find((r) => r.dataset.name === name);

describe('the cleaner list', () => {
  it('has no Actions column: one labelled "···" per row, the same menu as a right-click', () => {
    expect(fm.windowEl.querySelector('.fm-col-actions')).toBeNull();
    const row = rowOf('report.pdf');
    const buttons = [...row.querySelectorAll('button')];
    expect(buttons).toHaveLength(1);
    expect(buttons[0].getAttribute('aria-label')).toBe('More actions for report.pdf');
    expect(buttons[0].textContent.trim()).toBe('···');
    buttons[0].click();
    const acts = [...document.querySelectorAll('#fm-context-menu [data-act]')].map((r) => r.dataset.act);
    expect(acts).toContain('rename');
    expect(acts).toContain('trash');
    expect(row.querySelector('.fm-row-checkbox').getAttribute('aria-label')).toBe('Select report.pdf');
  });

  it('says what a file is in words, and nothing for a folder', () => {
    expect(rowOf('report.pdf').querySelector('.fm-col-type').textContent).toBe('PDF document');
    expect(rowOf('beach.jpg').querySelector('.fm-col-type').textContent).toBe('Picture');
    expect(rowOf('Photos').querySelector('.fm-col-type').textContent).toBe('');
    expect(kindWord({ name: 'notes.xyz' })).toBe('XYZ file');
    expect(kindWord({ name: 'README' })).toBe('File');
    expect(kindWord({ name: 'x', is_dir: true })).toBe('');
  });

  it('tells a screen reader how many rows there are and which one it is on', () => {
    expect(fm.list.getAttribute('role')).toBe('grid');
    expect(fm.list.getAttribute('aria-rowcount')).toBe(String(fm.fileList.length));
    const rows = [...fm.list.querySelectorAll('.fm-row')];
    expect(rows.map((r) => r.getAttribute('aria-rowindex'))).toEqual(rows.map((_, i) => String(i + 1)));
  });

  it('has no note under the list; "Show hidden items" in the folder menu says how many there are', () => {
    expect(fm.windowEl.querySelector('.fm-hidden-note')).toBeNull();
    expect(fm.hiddenCount).toBe(1);
    fm.windowEl.querySelector('.fm-menu-folder').click();
    const items = [...fm.windowEl.querySelectorAll('.fm-menu-item')].map((i) => i.textContent.replace('✓', ''));
    expect(items).toContain('Show hidden items (1)');
  });

  it('asks the server to leave hidden items out and uses its count; showing them reads the folder again', async () => {
    expect(api.get.mock.calls.at(-1)[0]).toContain('&hidden=0');
    const visible = ENTRIES.filter((e) => !e.name.startsWith('.'));
    api.get.mockResolvedValue({ current: '/mnt/user', roots: ['/mnt/user'], dirs: visible, hidden_count: 4 });
    await fm.loadPath('/mnt/user');
    expect(fm.hiddenCount).toBe(4); // the server's count, not what reached the page
    fm.windowEl.querySelector('.fm-menu-folder').click();
    const items = [...fm.windowEl.querySelectorAll('.fm-menu-item')].map((i) => i.textContent.replace('✓', ''));
    expect(items).toContain('Show hidden items (4)');
    api.get.mockClear();
    api.get.mockResolvedValue({ current: '/mnt/user', roots: ['/mnt/user'], dirs: ENTRIES });
    fm.toggleHidden();
    await vi.waitFor(() => expect(api.get.mock.calls.some((c) => String(c[0]).includes('&hidden=1'))).toBe(true));
    await flush();
    expect(fm.fileList.some((f) => f.name === '.secret')).toBe(true);
    expect(fm.hiddenCount).toBe(0);
    fm.toggleHidden(); // hiding again needs no request
    expect(fm.fileList.some((f) => f.name === '.secret')).toBe(false);
  });

  it('the Recycle Bin shows where each item was, in a wide From column sorted by it', async () => {
    api.get.mockResolvedValue({
      current: '/mnt/user/.RecycleBin',
      recycle_bin: true,
      roots: [],
      dirs: [
        {
          name: 'b.txt',
          path: '/bin/b',
          is_dir: false,
          size: 1,
          mtime: 2,
          original_path: '/mnt/user/Zed/b.txt',
          trash_id: 'b',
        },
        {
          name: 'a.txt',
          path: '/bin/a',
          is_dir: false,
          size: 1,
          mtime: 1,
          original_path: '/mnt/user/Alpha/a.txt',
          trash_id: 'a',
        },
      ],
    });
    await fm.loadPath('/mnt/user/.RecycleBin');
    expect(fm.windowEl.classList.contains('fm-in-bin')).toBe(true); // the column is wide here
    expect(fm.colType.textContent).toContain('From');
    fm.setSort('type', 'asc');
    expect(fm.fileList.map((f) => f.name)).toEqual(['a.txt', 'b.txt']); // by where they were
    expect(rowOf('a.txt').querySelector('.fm-col-type').textContent).toBe('/mnt/user/Alpha');
  });

  it('a narrow window (a phone) shows the rows as cards', () => {
    Object.defineProperty(fm.windowEl, 'clientWidth', { value: 390, configurable: true });
    fm.renderViewport();
    expect(fm.windowEl.classList.contains('fm-cards')).toBe(true);
    expect(fm.rowPitch()).toBe(64);
    Object.defineProperty(fm.windowEl, 'clientWidth', { value: 1100, configurable: true });
    fm.renderViewport();
    expect(fm.rowPitch()).toBe(42);
    fm.setViewMode('compact');
    expect(fm.rowPitch()).toBe(28);
    fm.setViewMode('list');
  });

  it('the "···" on a phone opens the sheet of actions', async () => {
    const { showBottomSheet } = await import('../toast.js');
    const narrow = window.innerWidth;
    Object.defineProperty(window, 'innerWidth', { value: 390, configurable: true });
    document.body.classList.add('mobile-mode');
    rowOf('report.pdf').querySelector('.fm-act-more').click();
    Object.defineProperty(window, 'innerWidth', { value: narrow, configurable: true });
    document.body.classList.remove('mobile-mode');
    expect(showBottomSheet).toHaveBeenCalled();
    expect(fm.selectedPaths.has('/mnt/user/report.pdf')).toBe(true);
  });
});

describe('folder sizes for the rows in view', () => {
  it('asks once for the folders on screen, shows the size, "Asleep", and asks again for pending ones', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout'] });
    try {
      const calls = [];
      // the second answer waits until the test lets it go: a draw the page schedules by itself
      // (requestAnimationFrame) asks again for pending folders, and on a busy machine it could land
      // before the "…" is read
      let release = () => {};
      const held = new Promise((r) => (release = r));
      api.post.mockImplementation((url, body) => {
        if (url !== '/api/fs/folder-sizes') return Promise.resolve({});
        calls.push(body.paths);
        const second = calls.length > 1;
        const answer = {
          sizes: {
            '/mnt/user/Photos': { bytes: 5 * 1024 * 1024, items: 3, state: 'ok' },
            '/mnt/user/Music': second
              ? { bytes: 2048, items: 1, state: 'ok' }
              : { bytes: null, items: null, state: 'pending' },
          },
        };
        return second ? held.then(() => answer) : Promise.resolve(answer);
      });
      resetFolderSizes();
      fm.renderViewport();
      expect(calls[0].sort()).toEqual(['/mnt/user/Music', '/mnt/user/Photos']);
      await vi.waitFor(() => expect(folderSize('/mnt/user/Music')?.state).toBe('pending'));
      fm.renderViewport();
      expect(rowOf('Photos').querySelector('.fm-col-size').textContent).toBe('5 MB');
      expect(rowOf('Music').querySelector('.fm-col-size').textContent).toBe('…');
      // pending: asked again, on the next draw or a few seconds later, for the pending one only
      await vi.advanceTimersByTimeAsync(3100);
      expect(calls[1]).toEqual(['/mnt/user/Music']);
      release();
      await vi.waitFor(() => expect(folderSize('/mnt/user/Music')?.state).toBe('ok'));
      fm.renderViewport();
      expect(rowOf('Music').querySelector('.fm-col-size').textContent).toBe('2 KB');
      fm.renderViewport();
      expect(calls).toHaveLength(2); // known now: not asked again on every draw
    } finally {
      vi.useRealTimers();
    }
  });

  it('a folder on a sleeping disk says "Asleep", never a number; a very large one says so', async () => {
    api.post.mockResolvedValue({
      sizes: {
        '/mnt/disk1/x': { bytes: null, items: null, state: 'asleep' },
        '/mnt/disk2/y': { bytes: 9, items: 9, state: 'too_big' },
      },
    });
    await wantFolderSizes(['/mnt/disk1/x', '/mnt/disk2/y', '/mnt/disk3/z'], () => {});
    const fake = Object.create(FileManagerWindow.prototype);
    const shown = fake.folderSizeText({ path: '/mnt/disk1/x', is_dir: true });
    expect(shown.text).toBe('Asleep');
    expect(shown.title).toContain('asleep');
    expect(fake.folderSizeText({ path: '/mnt/disk2/y' }).text).toBe('Very large');
    expect(fake.folderSizeText({ path: '/mnt/disk3/z' }).text).toBe(''); // not answered: blank
    forgetFolderSizes(['/mnt/disk1/x/inside']);
    expect(folderSize('/mnt/disk1/x')).toBeNull(); // a change inside counts up
  });

  it('a failed request is not repeated at once', async () => {
    api.post.mockRejectedValueOnce(Object.assign(new Error('boom'), { status: 500 }));
    await wantFolderSizes(['/mnt/user/q'], () => {});
    expect(folderSize('/mnt/user/q').state).toBe('unknown');
    expect(wantFolderSizes(['/mnt/user/q'], () => {})).toBeNull();
  });

  it('an older server without the route leaves folder sizes blank and is not asked again', async () => {
    api.post.mockRejectedValue(Object.assign(new Error('nf'), { status: 404 }));
    await wantFolderSizes(['/mnt/user/a'], () => {});
    expect(folderSizesSupported()).toBe(false);
    expect(wantFolderSizes(['/mnt/user/b'], () => {})).toBeNull();
    expect(folderSize('/mnt/user/a')).toBeNull();
  });
});

describe('the keyboard', () => {
  const key = (k, extra = {}) => {
    const e = new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...extra });
    fm.windowEl.classList.add('active-window');
    handleFmKeydown(e);
    return e;
  };

  it('letters jump to the first name that starts with them', () => {
    key('b');
    expect([...fm.selectedPaths]).toEqual(['/mnt/user/beach.jpg']);
    key('u'); // "bu"
    expect([...fm.selectedPaths]).toEqual(['/mnt/user/budget.xlsx']);
  });

  it('PageDown and PageUp move a screenful, Shift extends the selection', () => {
    Object.defineProperty(fm.viewport, 'clientHeight', { value: 42 * 3, configurable: true });
    key('PageDown');
    expect(fm.lastSelectedIndex).toBe(2);
    key('PageDown');
    expect(fm.lastSelectedIndex).toBe(4);
    key('PageUp');
    expect(fm.lastSelectedIndex).toBe(2);
    key('PageDown', { shiftKey: true });
    expect(fm.selectedPaths.size).toBe(3);
  });

  it('Ctrl+Z renames back after a rename', async () => {
    await fm.renameItem('/mnt/user/report.pdf', 'final.pdf');
    expect(lastUndo()).toEqual({ kind: 'rename', from: '/mnt/user/report.pdf', to: '/mnt/user/final.pdf' });
    api.post.mockClear();
    key('z', { ctrlKey: true });
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/fs/rename', { path: '/mnt/user/final.pdf', new_name: 'report.pdf' })
    );
    expect(lastUndo()).toBeNull();
  });

  it('Ctrl+Z with nothing to undo says so; a failed undo says why', async () => {
    const { showToast } = await import('../toast.js');
    key('z', { ctrlKey: true });
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Nothing to undo', 'info'));
    rememberUndo({ kind: 'rename', from: '/a/x', to: '/a/y' });
    api.post.mockRejectedValueOnce(new Error('taken'));
    key('z', { ctrlKey: true });
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith("Couldn't undo: taken", 'error'));
  });

  it('Ctrl+Z brings deleted items back from the Recycle Bin', async () => {
    api.post.mockResolvedValueOnce({ status: 'ok', trash_id: 'bin::1' }); // one item: the one-item request
    await fm.deleteWithProgress(['/mnt/user/beach.jpg']);
    expect(lastUndo()).toEqual({ kind: 'delete', trashIds: ['bin::1'] });
    key('z', { ctrlKey: true });
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/fs/trash/restore', { item_id: 'bin::1' }));
  });

  it('Ctrl+Z moves moved items back to where they were', async () => {
    rememberUndo({ kind: 'move', items: [{ from: '/mnt/user/a/x.txt', to: '/mnt/user/b/x.txt' }] });
    api.post.mockResolvedValue({ task_id: 't' });
    key('z', { ctrlKey: true });
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/fs/transfer/async', {
        sources: ['/mnt/user/b/x.txt'],
        destination_dir: '/mnt/user/a',
        action: 'move',
        collision_policy: 'skip',
      })
    );
  });

  it('a finished move is remembered for Ctrl+Z', async () => {
    const { transferCenter } = await import('../components/transfer-center.js');
    const start = vi.spyOn(transferCenter, 'startTransfer').mockImplementation(async ({ onDone }) => {
      onDone?.({ status: 'completed' });
      return 't';
    });
    api.post.mockResolvedValue({ has_conflict: false });
    const { executeTransferWithConflictCheck } = await import('../components/file-manager.js');
    await executeTransferWithConflictCheck(['/mnt/user/a/x.txt'], '/mnt/user/b', 'move');
    expect(lastUndo()).toEqual({ kind: 'move', items: [{ from: '/mnt/user/a/x.txt', to: '/mnt/user/b/x.txt' }] });
    start.mockRestore();
  });
});

describe('what a finished transfer reloads', () => {
  it('the folders it touched, or those the server names', () => {
    expect(taskDirs({ destination: '/mnt/user/b/', sources: ['/mnt/user/a/x', '/mnt/user/a/y'] }).sort()).toEqual([
      '/mnt/user/a',
      '/mnt/user/b',
    ]);
    expect(taskDirs({ dirs: ['/x'], destination: '/y' })).toEqual(['/x']);
    expect(taskDirs({ kind: 'archive_create', destination: '/mnt/user/a/z.zip', sources: [] })).toEqual([
      '/mnt/user/a',
    ]);
  });
});
