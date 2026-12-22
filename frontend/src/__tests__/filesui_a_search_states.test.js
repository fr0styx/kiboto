// Files redesign (filesui-a): one search, with its scope in sight ("In: This folder / Everywhere";
// Everywhere asks the index only), Person and Label chips, and "Inside files: off · Turn on" in
// place of the menu in the search box; a folder being read, and an empty folder with a way to fill it.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { initFileManager, openNewFileManagerWindow, closeAllFileManagerWindows } from '../components/file-manager.js';
import { DockManager } from '../components/dock/dock-manager.js';
import { keepFound, noFilters, filtersOn, renderFilterBar } from '../components/fm-search-panel.js';
import { loadingSoon, emptyFolderBox } from '../components/fm-states.js';
import { api } from '../api.js';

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

const until = async (fn, tries = 500) => {
  for (let i = 0; i < tries; i++) {
    if (fn()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`gave up waiting for: ${fn}`);
};
const searches = () =>
  vi
    .mocked(api.get)
    .mock.calls.map((c) => String(c[0]))
    .filter((u) => u.startsWith('/api/fs/search'));

/** @type {Record<string, any>} */
let folders = {};
let results = [];

beforeEach(() => {
  document.body.innerHTML =
    '<div id="desktop"><div id="fm-desktop-icon"></div></div><div id="os-dock-container"><div id="os-dock"></div></div>';
  window.DockManager = DockManager;
  DockManager.windows = {};
  DockManager.activeId = null;
  localStorage.clear();
  /** @type {any} */ (globalThis).kibotoUser = { username: 'jo', role_id: 'user', scopes: ['shares:read'] };
  folders = {};
  results = [];
  vi.mocked(api.get).mockImplementation(async (url) => {
    const u = String(url);
    if (u.startsWith('/api/fs/search')) return { results, total: results.length, more: false };
    if (u.startsWith('/api/browse')) {
      const path = decodeURIComponent(u.match(/path=([^&]*)/)?.[1] || '/mnt/user');
      const found = folders[path];
      if (found instanceof Promise) return found;
      return found || { current: path, dirs: [], roots: ['/mnt/user'], can_write: true };
    }
    return {};
  });
  vi.mocked(api.put).mockResolvedValue({});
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
  vi.useRealTimers();
  vi.clearAllMocks();
});

async function openAt(path) {
  const win = /** @type {any} */ (openNewFileManagerWindow(path));
  await win._opening;
  await until(() => win.currentPath === path);
  return win;
}

describe('one search', () => {
  it('says where it looks, and Everywhere says it asks the index only (filescv-a: one "In:" chip)', async () => {
    const win = await openAt('/mnt/user/a');
    const onChange = vi.fn();
    const bar = renderFilterBar(win, onChange);
    const scope = /** @type {HTMLSelectElement} */ (bar.querySelector('select[data-filter="scope"]'));
    expect([...scope.options].map((o) => o.textContent)).toEqual(['In: a', 'In: Everywhere']);
    expect(scope.value).toBe('here');
    expect(scope.closest('.fm-chip')?.getAttribute('title')).toBe(
      'Only indexed files are searched, so no drive wakes.'
    );
    scope.value = 'everywhere';
    scope.dispatchEvent(new Event('change'));
    expect(win.pane.filters.scope).toBe('everywhere');
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ scope: 'everywhere' }));
    expect(win.filterBar.querySelector('.fm-chip-scope-pick')?.classList.contains('is-on')).toBe(true);
  });

  it('Photos, Videos and Documents are chips of their own; a second press stops (filescv-a)', async () => {
    const win = await openAt('/mnt/user/a');
    const onChange = vi.fn();
    const bar = renderFilterBar(win, onChange);
    const kinds = [...bar.querySelectorAll('[data-kind]')];
    expect(kinds.map((k) => k.textContent)).toEqual(['Photos', 'Videos', 'Documents']);
    /** @type {HTMLElement} */ (kinds[1]).click();
    expect(win.pane.filters.type).toBe('video');
    expect(win.filterBar.querySelector('[data-kind="video"]')?.getAttribute('aria-pressed')).toBe('true');
    /** @type {HTMLElement} */ (win.filterBar.querySelector('[data-kind="video"]')).click();
    expect(win.pane.filters.type).toBe('');
    // the other kinds stay one choice away
    const more = [...win.filterBar.querySelectorAll('select[data-filter="type"] option')].map((o) => o.textContent);
    expect(more[0]).toBe('More kinds');
    expect(more).not.toContain('Videos');
  });

  it('on Home it looks everywhere: no folder to look in', async () => {
    const win = await openAt('/mnt/user/a');
    win.atHome = true;
    const bar = renderFilterBar(win, vi.fn());
    const scope = /** @type {HTMLSelectElement} */ (bar.querySelector('select[data-filter="scope"]'));
    expect([...scope.options].map((o) => o.textContent)).toEqual(['In: Everywhere']);
    win.atHome = false;
  });

  it('has Person and Label chips; Label only once a label is in use', async () => {
    const win = await openAt('/mnt/user/a');
    const bar = renderFilterBar(win, vi.fn());
    expect(bar.querySelector('select[data-filter="person"]')).not.toBeNull();
    expect([...bar.querySelectorAll('select[data-filter="person"] option')].map((o) => o.textContent)).toEqual([
      'Person',
      'Mine',
      'Others’',
    ]);
    expect(bar.querySelector('select[data-filter="label"]')).toBeNull(); // no label in use
    win.pane.filters = { ...noFilters(), label: 'red' };
    const again = renderFilterBar(win, vi.fn());
    expect(again.querySelector('select[data-filter="label"]')).not.toBeNull();
  });

  it('keeps mine or others’ by My files, and one label', () => {
    const items = [
      { path: '/mnt/user/homes/jo/a.txt' },
      { path: '/mnt/user/media/b.txt' },
      { path: '/mnt/user/homes/jo2/c.txt' },
    ];
    const know = { home: '/mnt/user/homes/jo', label: (p) => (p.endsWith('b.txt') ? 'red' : null) };
    expect(keepFound(items, { ...noFilters(), person: 'mine' }, know).map((i) => i.path)).toEqual([
      '/mnt/user/homes/jo/a.txt',
    ]);
    expect(keepFound(items, { ...noFilters(), person: 'others' }, know)).toHaveLength(2);
    expect(keepFound(items, { ...noFilters(), label: 'red' }, know).map((i) => i.path)).toEqual([
      '/mnt/user/media/b.txt',
    ]);
    expect(keepFound(items, noFilters(), know)).toHaveLength(3);
    expect(filtersOn({ ...noFilters(), person: 'mine' })).toBe(true);
  });

  it('has no menu in the search box: "Inside files: off · Turn on" turns text search on and searches again', async () => {
    const win = await openAt('/mnt/user/a');
    expect(win.windowEl.querySelector('.fm-search-wrap select')).toBeNull();
    const onChange = vi.fn();
    const bar = renderFilterBar(win, onChange);
    const row = /** @type {HTMLElement} */ (bar.querySelector('.fm-chip-inside'));
    expect(row.textContent).toBe('Inside files: off · Turn on');
    /** @type {HTMLElement} */ (row.querySelector('button')).click();
    expect(onChange).toHaveBeenCalled();
    expect(win.filterBar.querySelector('.fm-chip-inside')?.textContent).toBe('Inside files: on · Turn off');
    expect(localStorage.getItem('kiboto_fm_match')).toBe('content');
  });

  it('is names only for a guest, who sees no Inside files row', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'gus', role: 'guest', scopes: [] };
    const win = await openAt('/mnt/user/a');
    expect(renderFilterBar(win, vi.fn()).querySelector('.fm-chip-inside')).toBeNull();
  });

  it('applies the Person chip to what the server found, and Show more asks from what the server sent', async () => {
    const win = await openAt('/mnt/user/a');
    win.pane.filters = { ...noFilters(), person: 'others' };
    const { setPlaces } = await import('../components/fm-places.js');
    setPlaces({ home: { path: '/mnt/user/a' } });
    results = [
      { name: 'x.txt', path: '/mnt/user/a/x.txt', is_dir: false },
      { name: 'y.txt', path: '/mnt/user/b/y.txt', is_dir: false },
    ];
    await win.executeBackendSearch('txt');
    expect(win.fileList.map((f) => f.name)).toEqual(['y.txt']);
    win._serverSearch.more = true;
    await win.searchMore();
    expect(searches().pop()).toContain('offset=2');
    setPlaces(null);
  });
});

describe('states', () => {
  it('says the folder is being read when it is slow, and never for a quick one', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const fm = { list: document.createElement('div'), spacer: document.createElement('div') };
    const quick = loadingSoon(fm);
    quick();
    vi.advanceTimersByTime(1000);
    expect(fm.list.textContent).toBe('');
    loadingSoon(fm);
    vi.advanceTimersByTime(300);
    expect(fm.list.querySelector('[role="status"]')?.textContent).toBe('Opening the folder…');
    vi.useRealTimers();
  });

  it('shows the note in a real window while a folder is read', async () => {
    let release = (_v) => {};
    folders['/mnt/user/slow'] = new Promise((r) => (release = r));
    const win = /** @type {any} */ (openNewFileManagerWindow('/mnt/user/slow'));
    await until(() => win.list?.textContent.includes('Opening the folder…'));
    release({ current: '/mnt/user/slow', dirs: [], roots: ['/mnt/user'], can_write: true });
    await until(() => !win.list.textContent.includes('Opening the folder…'));
  });

  it('an empty folder offers Upload and New folder and a drop hint where files may be added', async () => {
    const win = await openAt('/mnt/user/empty');
    await until(() => win.list.textContent.includes('This folder is empty.'));
    const buttons = [...win.list.querySelectorAll('.fm-state-actions button')].map((b) => b.textContent);
    expect(buttons).toEqual(['Upload', 'New folder']);
    expect(win.list.textContent).toContain('Or drop files here from your computer.');
    const clicked = vi.fn();
    win.newFolderBtn.addEventListener('click', clicked);
    /** @type {HTMLElement} */ (win.list.querySelectorAll('.fm-state-actions button')[1]).click();
    expect(clicked).toHaveBeenCalled();
  });

  it('a folder the person may only read says it is empty, with no button the server would refuse', async () => {
    folders['/mnt/user/ro'] = { current: '/mnt/user/ro', dirs: [], roots: ['/mnt/user'], can_write: false };
    const win = await openAt('/mnt/user/ro');
    await until(() => win.list.textContent.includes('This folder is empty.'));
    expect(win.list.querySelector('.fm-state-actions')).toBeNull();
    expect(win.list.textContent).not.toContain('drop files');
    expect(emptyFolderBox({ canWrite: true, _inBin: true }).querySelector('.fm-state-actions')).toBeNull();
  });

  it('a locked encrypted folder says it is locked, not empty, and offers nothing to add (t3fix-1)', async () => {
    folders['/mnt/user/vault'] = {
      current: '/mnt/user/vault',
      dirs: [],
      roots: ['/mnt/user'],
      can_write: false,
      locked: true,
    };
    const win = await openAt('/mnt/user/vault');
    // the board FilesEncryptedLocked: a lock, the folder's name and why nothing shows
    await until(() => win.list.textContent.includes('vault is locked'));
    expect(win.list.querySelector('.fm-state-locked .fm-state-text').textContent).toBe(
      'Its files are kept encrypted until it is unlocked.'
    );
    expect(win.statusBar.querySelector('.fm-status-count').textContent).toBe('Nothing to show while it is locked');
    expect(win.locked).toBe(true);
    expect(win.list.textContent).not.toContain('This folder is empty.');
    expect(win.list.querySelector('.fm-state-actions')).toBeNull();
    // even where an older answer said it may be written
    expect(emptyFolderBox({ canWrite: true, locked: true }).querySelector('.fm-state-actions')).toBeNull();
    const { emptyWords } = await import('../components/fm-states.js');
    expect(emptyWords({ locked: false })).toBe('This folder is empty.');
  });
});
