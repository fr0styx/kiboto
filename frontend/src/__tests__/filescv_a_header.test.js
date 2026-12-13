// filescv-a, part 1 (the boards FilesHome and FilesFolder): the header (‹ ›, the folder's name with
// its menu, who can open it, one wide search with "/", New ▾, Upload, the details panel, the gear),
// the row under it that holds the chips or the selection bar, and the "Who can open" column.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { initFileManager, openNewFileManagerWindow, closeAllFileManagerWindows } from '../components/file-manager.js';
import { forgetWho, whoShort, loadWho } from '../components/fm-who.js';
import { whoRows } from '../components/fm-details.js';
import { setPlaces } from '../components/fm-places.js';
import { DockManager } from '../components/dock/dock-manager.js';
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

const BOARD = readFileSync(path.join(process.cwd(), 'frontend/src/styles/27-file-explorer-board.css'), 'utf8');
const LAZY = readFileSync(path.join(process.cwd(), 'frontend/src/styles/files-lazy.css'), 'utf8');

const listing = (where) => ({
  current: where,
  dirs: [
    { name: 'a.txt', path: `${where}/a.txt`, is_dir: false, size: 1000, mtime: 1 },
    { name: 'b.jpg', path: `${where}/b.jpg`, is_dir: false, size: 2000, mtime: 2 },
  ],
  roots: ['/mnt/user'],
  can_write: true,
});
const SHARES = {
  shares: [
    { name: 'family', path: '/mnt/user/family' },
    { name: 'media', path: '/mnt/user/media' },
  ],
};
const WHO = {
  shares: [
    {
      name: 'family',
      people: [
        { username: 'jo', name: 'Jo', admin: true, level: 'write' },
        { username: 'sam', name: 'Sam', admin: false, level: 'read' },
        { username: 'den', name: 'Den', admin: false, level: 'none' },
      ],
    },
    {
      name: 'media',
      people: [
        { username: 'jo', name: 'Jo', admin: true, level: 'write' },
        { username: 'sam', name: 'Sam', admin: false, level: 'write' },
        { username: 'den', name: 'Den', admin: false, level: 'read' },
      ],
    },
  ],
};

const until = async (fn, tries = 500) => {
  for (let i = 0; i < tries; i++) {
    if (fn()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`gave up waiting for: ${fn}`);
};

describe('the header and the row under it (filescv-a)', () => {
  beforeEach(() => {
    document.body.innerHTML =
      '<div id="desktop"><div id="fm-desktop-icon"></div></div><div id="os-dock-container"><div id="os-dock"></div></div>';
    window.DockManager = DockManager;
    DockManager.windows = {};
    localStorage.clear();
    forgetWho();
    /** @type {any} */ (globalThis).kibotoUser = { username: 'jo', role_id: 'admin', scopes: ['*'] };
    setPlaces({ home: { name: 'jo', path: '/mnt/user/homes/jo' } });
    vi.mocked(api.get).mockImplementation(async (url) => {
      const u = String(url);
      if (u.startsWith('/api/browse'))
        return listing(decodeURIComponent(u.match(/path=([^&]*)/)?.[1] || '/mnt/user').replace(/\/$/, ''));
      if (u.startsWith('/api/fs/roots')) return { home: { name: 'jo', path: '/mnt/user/homes/jo' } };
      if (u === '/api/storage/share-access') return SHARES;
      if (u === '/api/storage/share-access/who') return WHO;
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
    vi.clearAllMocks();
  });

  async function open(where = '/mnt/user/family/trip') {
    const win = /** @type {any} */ (openNewFileManagerWindow(where));
    await until(() => win.fileList.length > 0 && win.list.querySelector('.fm-row[data-name="a.txt"]'));
    return win;
  }

  it('lays the header out as the board: the folder, who can open it, one search, New, Upload, details, gear', async () => {
    const win = await open();
    const head = /** @type {HTMLElement} */ (win.windowEl.querySelector('.fm-main-col > .fm-toolbar.fm-head'));
    expect(head).toBeTruthy();
    const shown = [...head.children]
      .filter((el) => !el.classList.contains('fm-moved') && !(/** @type {HTMLElement} */ (el).hidden))
      .map((el) =>
        el.className.split(' ').find((c) => c.startsWith('fm-') && c !== 'fm-tool-btn' && c !== 'fm-word-btn')
      );
    expect(shown).toEqual([
      'fm-nav-btn-group',
      'fm-path-container',
      'fm-menu-btn',
      'fm-who-chip',
      'fm-search-wrap',
      'fm-head-gap',
      'fm-menu-btn',
      'fm-upload-btn',
      'fm-details-btn',
      'fm-settings-btn',
    ]);
    // the old address bar is gone from sight; typing a path is still one click on the folder's name away
    expect(BOARD).toMatch(
      /\.fm-head, \.fm-path-in-title \.os-window-title\) \.fm-path-input \{[^}]*opacity: 0; pointer-events: none;/
    );
    // Up, Refresh and the views stay in the page for their keys, and the folder menu presses them
    for (const sel of ['.fm-up-btn', '.fm-refresh-btn', '.fm-view-mode-group']) {
      expect(head.querySelector(sel)?.classList.contains('fm-moved')).toBe(true);
    }
    expect(LAZY).toContain("@import './27-file-explorer-board.css';");
    expect(head.querySelector('.fm-search-key')?.textContent).toBe('/');
    expect(win.searchInput.placeholder).toBe('Search in trip');
    expect(head.querySelector('.fm-upload-btn')?.textContent?.trim()).toBe('Upload'); // the board's word
    expect(head.querySelector('.fm-upload-btn')?.getAttribute('aria-label')).toBe('Upload files');
  });

  it('says who can open the folder: the chip and the column, from the household lists', async () => {
    const win = await open();
    await until(() => win.whoChip.textContent === 'You and Sam');
    expect(win.whoChip.hidden).toBe(false);
    expect(win.windowEl.classList.contains('fm-has-who')).toBe(true);
    await until(() => win.list.querySelector('.fm-row[data-name="a.txt"] .fm-col-who')?.textContent === 'You and Sam');
    expect(win.windowEl.querySelector('.fm-header-row .fm-col-who')?.textContent).toBe('Who can open');
    expect(whoShort('/mnt/user/media/x')).toBe('Everyone at home');
    expect(whoShort('/mnt/user/homes/jo/Holidays')).toBe('Only you');
    expect(whoShort('/mnt/user/elsewhere')).toBe('Administrators only');
    // someone who is not an administrator is told only about their own folder
    /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', role_id: 'share_user', scopes: ['files:read'] };
    expect(whoShort('/mnt/user/family')).toBe('');
    expect(whoShort('/mnt/user/homes/jo')).toBe('Only you');
    expect(await loadWho(true)).toBeNull();
  });

  it('"/" puts the cursor in the search box, as the box says', async () => {
    const win = await open();
    const ev = new KeyboardEvent('keydown', { key: '/', bubbles: true, cancelable: true });
    win.handleKeydown(ev);
    expect(document.activeElement).toBe(win.searchInput);
    expect(ev.defaultPrevented).toBe(true);
  });

  it('the chips row is always there on a computer, so the selection bar takes its place', async () => {
    const win = await open();
    const row = /** @type {HTMLElement} */ (win.windowEl.querySelector('.fm-subbar'));
    expect(row.querySelector('.fm-find-row')).toBe(win.filterBar);
    expect(win.filterBar.hidden).toBe(false);
    expect(win.filterBar.querySelectorAll('[data-kind]').length).toBe(3);
    expect(row.contains(win.selectionBar)).toBe(true);
    expect(BOARD).toMatch(/body\.phone-shell \.fm-find-row:not\(\.is-active\) \{ display: none; \}/);
  });

  it('a search from Home looks everywhere and shows what it found in Home’s place', async () => {
    const win = await open();
    await win.loadPath('kiboto:home');
    expect(win.atHome).toBe(true);
    expect(win.pane.filters.scope).toBe('everywhere');
    expect(win.searchInput.placeholder).toBe('Search your files and shared folders');
    vi.mocked(api.get).mockImplementation(async (url) => {
      const u = String(url);
      if (u.startsWith('/api/fs/search'))
        return { results: [{ name: 'found.txt', path: '/mnt/user/x/found.txt', is_dir: false }], total: 1 };
      return { dirs: [] };
    });
    await win.executeBackendSearch('fo');
    const calls = vi.mocked(api.get).mock.calls.map((c) => String(c[0]));
    expect(calls.find((u) => u.startsWith('/api/fs/search'))).toContain('scope=everywhere');
    expect(win.viewport.closest('.fm-main-pane').classList.contains('fm-home-found')).toBe(true);
    expect(BOARD).toContain('.fm-main-pane.fm-at-home.fm-home-found > .fm-home { display: none; }');
  });
});

// After the NAS screenshot pairs: in a shared folder the reader's own row says "You" and comes first (the
// board FilesFolder), the folder you are in keeps its name in the path while the folders above it shrink,
// and the list's column labels sit on one line at one size.
/** The declarations of the first rule whose selector is exactly `sel`. */
const rule = (css, sel) => {
  const at = css.indexOf(`${sel} {`);
  return at < 0 ? '' : css.slice(at, css.indexOf('}', at));
};

describe('who can open a shared folder', () => {
  const people = [
    { username: 'sam', name: 'Sam', level: 'write' },
    { username: 'den', name: 'Den', level: 'none' },
    { username: 'admin', name: 'Administrator', admin: true },
  ];

  it('names the reader "You", first, with their own initial on the face', () => {
    const rows = whoRows(people, {}, 'Admin');
    expect(rows.map((r) => `${r.name}: ${r.level}`)).toEqual(['You: write', 'Sam: write', 'Den: none']);
    expect(rows[0]).toMatchObject({ face: 'Administrator', me: true });
  });

  it('keeps every row as it was when the reader is not known', () => {
    expect(whoRows(people).map((r) => r.name)).toEqual(['Administrator (administrator)', 'Sam', 'Den']);
  });
});

describe('the path and the column labels', () => {
  it('lets the folders above shrink before the folder you are in', () => {
    expect(rule(LAZY, '.fm-path-breadcrumbs .fm-crumb')).toContain('flex-shrink: 1');
    expect(rule(LAZY, '.fm-path-breadcrumbs .fm-crumb-last')).toContain('flex-shrink: 0');
    expect(rule(LAZY, '.fm-path-breadcrumbs.is-squeezed .fm-crumb-last')).toContain('flex-shrink: 1');
  });

  it('keeps the path wide enough in a narrow window, and its "…", "›" and ▾ whole 24px targets', () => {
    expect(rule(BOARD, '.fm-head .fm-path-container')).toContain('min-width: min(200px, 26%)');
    expect(BOARD).toMatch(
      /\.fm-path-breadcrumbs \.fm-breadcrumb-ellipsis, \.fm-head \.fm-path-breadcrumbs \.fm-crumb-sep \{ flex-shrink: 0; min-width: 24px; min-height: 24px; \}/
    );
    expect(rule(BOARD, '.fm-head .fm-folder-menu-btn')).not.toContain('margin-left: -');
  });

  it('puts the column labels on one line at one size', () => {
    const head = rule(BOARD, '.fm-main-col .fm-header-row');
    expect(head).toContain('align-items: center');
    expect(head).toContain('font-size: var(--kb-fs-xs)');
    expect(rule(BOARD, '.fm-main-col .fm-header-row > .fm-col')).toContain('font-size: inherit');
  });
});
