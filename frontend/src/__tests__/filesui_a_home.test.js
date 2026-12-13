// Files redesign (filesui-a): a new window starts at Home (pinned folders, recent files, the folders
// shared with the person and the places with their free space), drawn without reading any folder;
// the sidebar is in named groups; the breadcrumbs say the place's name, never /mnt/user.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { initFileManager, openFileManager, closeAllFileManagerWindows } from '../components/file-manager.js';
import { DockManager } from '../components/dock/dock-manager.js';
import { crumbParts } from '../components/fm-breadcrumbs.js';
import { setPlaces } from '../components/fm-places.js';
import { DESKTOP_KEYS } from '../account-desktop-prefs.js';
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';

const signIn = (user) => KibotoEventBus.emit('session:user', user);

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

const TB = 1024 ** 4;
const ROOTS = {
  status: 'ok',
  roots: ['/mnt/user', '/mnt/cache'],
  array: {
    name: 'User Array',
    path: '/mnt/user',
    asleep: false,
    space: { free: 2 * TB, total: 8 * TB, asleep: false },
  },
  pools: [{ name: 'cache', path: '/mnt/cache', asleep: true, space: { free: TB / 2, total: TB, asleep: true } }],
  remotes: [],
  system: [],
  special: [],
  home: { name: 'sam', path: '/mnt/user/homes/sam', asleep: false, space: null },
  shared: [{ name: 'Holiday photos', path: '/mnt/user/photos', level: 'read' }],
};

const until = async (fn, tries = 500) => {
  for (let i = 0; i < tries; i++) {
    if (fn()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`gave up waiting for: ${fn}`);
};
const calls = (prefix) =>
  vi
    .mocked(api.get)
    .mock.calls.map((c) => String(c[0]))
    .filter((u) => u.startsWith(prefix));

beforeEach(() => {
  document.body.innerHTML =
    '<div id="desktop"><div id="fm-desktop-icon"></div></div><div id="os-dock-container"><div id="os-dock"></div></div>';
  window.DockManager = DockManager;
  DockManager.windows = {};
  DockManager.activeId = null;
  localStorage.clear();
  signIn({ username: 'sam', role_id: 'user', scopes: ['shares:read'] });
  vi.mocked(api.get).mockImplementation(async (url) => {
    const u = String(url);
    if (u.startsWith('/api/fs/roots')) return ROOTS;
    if (u.startsWith('/api/fs/recent'))
      return { items: [{ name: 'notes.txt', path: '/mnt/user/homes/sam/notes.txt', is_dir: false, action: 'opened' }] };
    if (u.startsWith('/api/fs/favorites'))
      return { favorites: [{ name: 'Holidays', path: '/mnt/user/homes/sam/Holidays', asleep: true }] };
    if (u.startsWith('/api/browse')) {
      const path = decodeURIComponent(u.match(/path=([^&]*)/)?.[1] || '/mnt/user');
      return { current: path, dirs: [], roots: ['/mnt/user'], can_write: true };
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
  signIn(null);
  delete (/** @type {any} */ (globalThis).kibotoUser);
  setPlaces(null);
  vi.clearAllMocks();
});

async function openHome() {
  const win = /** @type {any} */ (openFileManager());
  await win._opening;
  await until(() => win.list?.closest('.fm-main-pane')?.querySelector('.fm-home-storage .fm-home-sub'));
  return win;
}

describe('Home', () => {
  it('is where a new window starts, and reads no folder to draw it', async () => {
    const win = await openHome();
    const home = /** @type {HTMLElement} */ (win.viewport.closest('.fm-main-pane').querySelector('.fm-home'));
    expect(win.atHome).toBe(true);
    expect(calls('/api/browse')).toEqual([]); // nothing on Home wakes a drive
    expect(home.textContent).toContain('Nothing on this page wakes a drive.');
    expect([...home.querySelectorAll('.fm-home-title')].map((h) => h.textContent)).toEqual([
      'Pinned',
      'Recent',
      'Shared with me',
      'Storage',
    ]);
    expect(home.querySelector('.fm-home-pinned')?.textContent).toContain('Asleep'); // marked before the click
    const storage = /** @type {HTMLElement} */ (home.querySelector('.fm-home-storage'));
    expect(storage.textContent).toContain('My files');
    expect(storage.textContent).toContain('2 TB free');
    const cache = [...storage.querySelectorAll('.fm-home-tile')].find((b) => b.textContent?.includes('cache'));
    expect(cache?.textContent).toContain('512 GB free of 1 TB · opens in a few seconds');
    expect(cache?.querySelector('.fm-store-state.is-asleep')?.textContent).toBe('Asleep'); // filescv-a: the card's state
    expect(home.querySelector('.fm-home-shared')?.textContent).toContain('Holiday photos');
    expect(win.breadcrumbs.textContent).toBe('Home');
    expect(win.getTitle()).toBe('Files');
  });

  it('offers no new folder (there is no folder to put it in); Upload puts files into My files (filescv-a)', async () => {
    const win = await openHome();
    expect(win.newFolderBtn.disabled).toBe(true);
    expect(win.newFolderBtn.title).toBe('Open a folder to add files there');
    await until(() => !win.uploadBtn.disabled);
    expect(win.uploadBtn.title).toBe('Upload into My files');
  });

  it('opens a place by its name, and Back returns to Home', async () => {
    const win = await openHome();
    const mine = [...win.viewport.closest('.fm-main-pane').querySelectorAll('.fm-store-card')].find((b) =>
      b.textContent.includes('My files')
    );
    mine.click();
    await until(() => win.currentPath === '/mnt/user/homes/sam');
    expect(win.atHome).toBe(false);
    expect(win.viewport.closest('.fm-main-pane').querySelector('.fm-home')).toBeNull();
    expect(win.breadcrumbs.textContent).toBe('My files');
    expect(win.breadcrumbs.textContent).not.toContain('mnt');
    win.backBtn.click();
    await until(() => win.atHome);
    expect(win.breadcrumbs.textContent).toBe('Home');
  });

  it('a refresh of the folder left behind does not pull the window off Home', async () => {
    const win = await openHome();
    const asked = calls('/api/browse').length;
    await win.loadPath('/mnt/user/homes/sam', true, false, { background: true });
    expect(win.atHome).toBe(true);
    expect(calls('/api/browse').length).toBe(asked);
  });
});

describe('the sidebar', () => {
  it('is in named groups, Home first and the Bin last; no place a role cannot open', async () => {
    const win = await openHome();
    const tree = /** @type {HTMLElement} */ (win.windowEl.querySelector('.fm-tree-scroll'));
    await until(() => tree.querySelector('.fm-tree-storage'));
    const titles = [...tree.querySelectorAll('.fm-tree-group-title')].map((h) => h.textContent);
    expect(titles).toEqual(expect.arrayContaining(['Pinned', 'Views', 'Storage']));
    expect(titles.indexOf('Pinned')).toBeLessThan(titles.indexOf('Views'));
    expect(tree.firstElementChild?.classList.contains('fm-tree-home')).toBe(true);
    expect(tree.querySelector('[data-fm-home]')?.classList.contains('active')).toBe(true);
    expect(tree.querySelector('.fm-tree-home')?.textContent).toContain('My files');
    const groups = tree.querySelectorAll('.fm-tree-group');
    expect(groups[groups.length - 1].textContent).toContain('Bin');
    expect(tree.querySelector('.fm-tree-views [data-photos-app]')).not.toBeNull();
    expect(tree.querySelector('[data-path="/mnt/user/appdata"]')).toBeNull(); // not a files administrator
    const cache = /** @type {HTMLElement} */ (tree.querySelector('[data-path="/mnt/cache"]'));
    expect(cache.querySelector('.fm-place-free')?.textContent).toBe('512 GB free');
    expect(cache.querySelector('.fm-place-asleep')).not.toBeNull();
    expect(tree.querySelector('[data-path="/mnt/user/photos"]')?.textContent).toContain('Holiday photos');
  });

  it('has no Continue watching group: that lives in Videos, and Files does not ask for it', async () => {
    const base = vi.mocked(api.get).getMockImplementation();
    vi.mocked(api.get).mockImplementation(async (url) =>
      String(url).startsWith('/api/media/continue')
        ? { items: [{ path: '/mnt/user/media/film.mkv', name: 'film.mkv', position: 600, duration: 3000 }] }
        : base?.(url)
    );
    const win = await openHome();
    const tree = /** @type {HTMLElement} */ (win.windowEl.querySelector('.fm-tree-scroll'));
    await until(() => tree.querySelector('.fm-tree-storage'));
    const titles = [...tree.querySelectorAll('.fm-tree-group-title')].map((h) => h.textContent);
    expect(titles).not.toContain('Continue watching');
    expect(tree.querySelector('.fm-tree-continue, .fm-cw-item')).toBeNull();
    expect(calls('/api/media/continue')).toEqual([]);
  });

  it('shows App data to a files administrator', async () => {
    signIn({ username: 'den', role_id: 'superadmin', scopes: ['shares:manage'] });
    const win = await openHome();
    const tree = /** @type {HTMLElement} */ (win.windowEl.querySelector('.fm-tree-scroll'));
    await until(() => tree.querySelector('[data-path="/mnt/user/appdata"]'));
  });
});

describe('breadcrumbs', () => {
  it('name the place and leave out the folders above it', () => {
    setPlaces(ROOTS);
    expect(crumbParts('/mnt/user/homes/sam/Holidays').map((p) => p.name)).toEqual(['My files', 'Holidays']);
    expect(crumbParts('/mnt/user/photos/2026').map((p) => p.name)).toEqual(['Holiday photos', '2026']);
    expect(crumbParts('/mnt/user/media').map((p) => p.name)).toEqual(['Shared folders', 'media']);
    expect(crumbParts('/mnt/cache/x').map((p) => p.name)).toEqual(['cache', 'x']);
    expect(crumbParts('/elsewhere/a').map((p) => p.name)).toEqual(['/', 'elsewhere', 'a']);
  });
});

describe('the last folder and the tabs', () => {
  it('follow the person to every browser, not one browser', () => {
    expect(DESKTOP_KEYS).toEqual(expect.arrayContaining(['kiboto_fm_last_path', 'kiboto_fm_tabs']));
  });
});
