// filesfix-a, part 2 (the Files trial): a folder that couldn't be opened keeps saying so (it showed
// "This folder is empty" with Upload), with its own crumbs and title; "Back to" says a place's name;
// the bin's From column and the homes folder use place names; a search of everywhere says plainly
// that only indexed files are searched; the column heads' box is never ticked on an empty result.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { initFileManager, openNewFileManagerWindow, closeAllFileManagerWindows } from '../components/file-manager.js';
import { DockManager } from '../components/dock/dock-manager.js';
import { crumbParts, folderLabel, wherePath } from '../components/fm-breadcrumbs.js';
import { FM_HOME, setPlaces } from '../components/fm-places.js';
import { noFilters } from '../components/fm-search-panel.js';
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

const ROOTS = { array: { path: '/mnt/user' }, home: { path: '/mnt/user/homes/sam' } };
const until = async (fn, tries = 500) => {
  for (let i = 0; i < tries; i++) {
    if (fn()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`gave up waiting for: ${fn}`);
};

/** @type {Record<string, any>} */
let folders = {};
let results = [];
const searches = () =>
  vi
    .mocked(api.get)
    .mock.calls.map((c) => String(c[0]))
    .filter((u) => u.startsWith('/api/fs/search'));

beforeEach(() => {
  document.body.innerHTML =
    '<div id="desktop"><div id="fm-desktop-icon"></div></div><div id="os-dock-container"><div id="os-dock"></div></div>';
  window.DockManager = DockManager;
  DockManager.windows = {};
  localStorage.clear();
  /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', role_id: 'admin', scopes: ['*'] };
  folders = {};
  results = [];
  vi.mocked(api.get).mockImplementation(async (url) => {
    const u = String(url);
    if (u.startsWith('/api/fs/roots')) return ROOTS;
    if (u.startsWith('/api/fs/search')) return { results, total: results.length, more: false };
    if (u.startsWith('/api/browse')) {
      const where = decodeURIComponent(u.match(/path=([^&]*)/)?.[1] || '/mnt/user');
      const found = folders[where];
      if (found instanceof Error) throw found;
      return found || { current: where, dirs: [], roots: ['/mnt/user'], can_write: true };
    }
    return {};
  });
  vi.mocked(api.post).mockResolvedValue({});
  vi.mocked(api.put).mockResolvedValue({});
  window._fmInitialized = false;
  delete document._fmDocKbBound;
  setPlaces(ROOTS);
  initFileManager();
});

afterEach(() => {
  closeAllFileManagerWindows();
  document.body.innerHTML = '';
  delete window.DockManager;
  delete (/** @type {any} */ (globalThis).kibotoUser);
  setPlaces(null);
  vi.clearAllMocks();
});

async function openAt(where) {
  const win = /** @type {any} */ (openNewFileManagerWindow(where));
  await win._opening;
  return win;
}
const refused = () => Object.assign(new Error('Forbidden'), { status: 403 });

describe('a folder that could not be opened (filesfix-a)', () => {
  it('keeps saying so after the list is drawn again, with its own crumbs and title', async () => {
    folders['/mnt/user/homes/alex'] = refused();
    const win = await openAt('/mnt/user/Documents');
    await win.loadPath('/mnt/user/homes/alex');
    const said = () => win.list.textContent;
    expect(said()).toContain("This folder couldn't be opened");
    win.renderViewport(); // a resize, the selection: the list is drawn again
    expect(said()).toContain("This folder couldn't be opened");
    expect(said()).not.toContain('This folder is empty');
    expect(win.list.querySelector('.fm-empty-upload, [data-empty="upload"]')).toBeNull();
    expect(win.breadcrumbs.textContent).toContain('alex');
    expect(win.titleFolderSpan.textContent).toBe('— alex');
    expect(said()).toContain('Back to Documents');
    // a folder that opens draws its rows again
    folders['/mnt/user/Documents'] = {
      current: '/mnt/user/Documents',
      dirs: [{ name: 'a.txt', path: '/mnt/user/Documents/a.txt', is_dir: false, size: 1, mtime: 1 }],
      can_write: true,
    };
    await win.loadPath('/mnt/user/Documents');
    await until(() => win.list.querySelector('.fm-row[data-name="a.txt"]'));
    expect(said()).not.toContain("couldn't be opened");
  });

  it('"Back to" names Home, never kiboto:home', async () => {
    folders['/mnt/user/gone'] = Object.assign(new Error('Not found'), { status: 404 });
    const win = await openAt(FM_HOME);
    await win.loadPath('/mnt/user/gone');
    expect(win.list.textContent).toContain('Back to Home');
    expect(win.list.textContent).not.toContain('kiboto:home');
  });
});

describe('place names (filesfix-a)', () => {
  it('calls the homes folder People’s folders, and names places in titles and paths', () => {
    expect(crumbParts('/mnt/user/homes').map((p) => p.name)).toEqual(['Shared folders', 'People’s folders']);
    expect(folderLabel('/mnt/user/homes/sam')).toBe('My files');
    expect(folderLabel(FM_HOME)).toBe('Home');
    expect(wherePath('/mnt/user/Documents/Tax')).toBe('Shared folders › Documents › Tax');
    expect(wherePath('/mnt/disk1/old')).toBe('/mnt/disk1/old'); // in no named place: its path
  });

  it('the Recycle Bin’s From column says where an item was in place names, the path on hover', async () => {
    folders['/mnt/user/.RecycleBin'] = {
      current: '/mnt/user/.RecycleBin',
      recycle_bin: true,
      dirs: [
        {
          name: 'tax.pdf',
          path: '/mnt/user/.RecycleBin/tax.pdf',
          is_dir: false,
          size: 5,
          mtime: 1,
          deleted_at: 1,
          original_path: '/mnt/user/Documents/tax.pdf',
        },
      ],
      can_write: true,
    };
    const win = await openAt('/mnt/user/.RecycleBin');
    await until(() => win.list.querySelector('.fm-row[data-name="tax.pdf"]'));
    const from = /** @type {HTMLElement} */ (win.list.querySelector('.fm-row[data-name="tax.pdf"] .fm-col-type'));
    expect(from.textContent.trim()).toBe('Shared folders › Documents');
    expect(from.getAttribute('title')).toBe('/mnt/user/Documents/tax.pdf');
  });
});

describe('a search of everywhere (filesfix-a)', () => {
  it('says only indexed files are searched, offers this folder and the index setting', async () => {
    const win = await openAt('/mnt/user/Documents');
    win.pane.filters = { ...noFilters(), scope: 'everywhere' };
    win.searchInput.value = 'zzz';
    await win.executeBackendSearch('zzz');
    const text = win.list.textContent;
    expect(text).toContain('No indexed file matches "zzz".');
    expect(text).toContain('Everywhere searches only the files in the index');
    expect(text).not.toContain('Nothing here matches');
    expect(win.list.querySelector('.fm-no-match-index')).toBeTruthy(); // an administrator
    /** @type {HTMLElement} */ (win.list.querySelector('.fm-no-match-here')).click();
    expect(win.pane.filters.scope).toBe('here');
    await until(() => searches().some((u) => !u.includes('scope=everywhere')));
  });

  it('shows no index setting to someone who may not change it', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'jo', role_id: 'user', scopes: ['shares:read'] };
    const win = await openAt('/mnt/user/Documents');
    win.pane.filters = { ...noFilters(), scope: 'everywhere' };
    await win.executeBackendSearch('zzz');
    expect(win.list.querySelector('.fm-no-match-here')).toBeTruthy();
    expect(win.list.querySelector('.fm-no-match-index')).toBeNull();
  });

  it('never leaves the heads’ box ticked on an empty result, nor items selected out of sight', async () => {
    folders['/mnt/user/Documents'] = {
      current: '/mnt/user/Documents',
      dirs: [
        { name: 'a.txt', path: '/mnt/user/Documents/a.txt', is_dir: false, size: 1, mtime: 1 },
        { name: 'b.txt', path: '/mnt/user/Documents/b.txt', is_dir: false, size: 1, mtime: 1 },
      ],
      can_write: true,
    };
    const win = await openAt('/mnt/user/Documents');
    await until(() => win.list.querySelector('.fm-row'));
    win.selectAll();
    expect(win.selectAllCheckbox.checked).toBe(true);
    await win.executeBackendSearch('zzz');
    expect(win.selectAllCheckbox.checked).toBe(false);
    expect(win.selectedPaths.size).toBe(0);
  });
});
