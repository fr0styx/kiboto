// filesfix-a, part 1 (the Files trial): selecting moves no row (the selection bar lies over the
// toolbar), the status bar counts items without "..", the clash dialog draws the app's icons, and
// a sidebar view that holds no files takes no drop and shows no "Copy here".
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { initFileManager, openNewFileManagerWindow, closeAllFileManagerWindows } from '../components/file-manager.js';
import { takesDrop } from '../components/file-manager-helpers.js';
import { askConflicts } from '../components/fm-conflict-dialog.js';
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

const CSS = readFileSync(path.join(process.cwd(), 'frontend/src/styles/26-file-explorer-folder.css'), 'utf8');
const BOARD = readFileSync(path.join(process.cwd(), 'frontend/src/styles/27-file-explorer-board.css'), 'utf8');

const listing = (where) => ({
  current: where,
  dirs: [
    { name: '..', path: '/mnt/user', is_dir: true, size: 0, mtime: 1 },
    { name: 'a.txt', path: `${where}/a.txt`, is_dir: false, size: 1000, mtime: 1 },
    { name: 'b.jpg', path: `${where}/b.jpg`, is_dir: false, size: 2000, mtime: 2 },
    { name: 'sub', path: `${where}/sub`, is_dir: true, size: null, mtime: 1 },
  ],
  roots: ['/mnt/user'],
  can_write: true,
});

const until = async (fn, tries = 500) => {
  for (let i = 0; i < tries; i++) {
    if (fn()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`gave up waiting for: ${fn}`);
};

describe('a Files window while selecting (filesfix-a)', () => {
  beforeEach(() => {
    document.body.innerHTML =
      '<div id="desktop"><div id="fm-desktop-icon"></div></div><div id="os-dock-container"><div id="os-dock"></div></div>';
    window.DockManager = DockManager;
    DockManager.windows = {};
    localStorage.clear();
    vi.mocked(api.get).mockImplementation(async (url) => {
      const u = String(url);
      if (u.startsWith('/api/browse'))
        return listing(decodeURIComponent(u.match(/path=([^&]*)/)?.[1] || '/mnt/user').replace(/\/$/, ''));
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
    vi.clearAllMocks();
  });

  async function open(where = '/mnt/user/a') {
    const win = openNewFileManagerWindow(where);
    await until(() => win.fileList.length > 0 && win.list.querySelector('.fm-row[data-name="a.txt"]'));
    return win;
  }
  const row = (win, name) => /** @type {HTMLElement} */ (win.list.querySelector(`.fm-row[data-name="${name}"]`));
  const click = (el, opts = {}) => el.dispatchEvent(new MouseEvent('click', { bubbles: true, ...opts }));
  /** What stands above the rows in the list part, and whether each shows. */
  const aboveRows = (win) => {
    const pane = /** @type {HTMLElement} */ (win.viewport.parentElement);
    const out = [];
    for (const el of /** @type {HTMLElement[]} */ ([...pane.children])) {
      if (el === win.viewport) break;
      out.push(`${el.className}:${el.hidden ? 'hidden' : el.style.display || 'shown'}`);
    }
    return out;
  };

  it('a selection changes nothing above the rows: the bar takes the chips’ place in its own row (filescv-a)', async () => {
    const win = await open();
    const before = aboveRows(win);
    const row0 = /** @type {HTMLElement} */ (win.selectionBar.parentElement);
    const header = /** @type {HTMLElement} */ (win.windowEl.querySelector('.fm-toolbar'));
    click(row(win, 'a.txt'));
    expect(win.selectionBar.style.display).toBe('flex');
    expect(aboveRows(win)).toEqual(before); // the rows stay where the pointer is
    // the bar is in the row under the header, with the chips, not in the header: the header stays
    expect(row0.classList.contains('fm-subbar')).toBe(true);
    expect(row0.previousElementSibling).toBe(header);
    expect(row0.classList.contains('is-selecting')).toBe(true);
    expect(/** @type {HTMLElement} */ (row0.querySelector('.fm-find-row')).hidden).toBe(false); // it keeps its place
    expect(header.contains(win.selectionBar)).toBe(false);
    // the row keeps its height (one line of chips, two in a narrow window); the bar lies over the
    // chips, which only turn invisible, so nothing under it moves
    expect(BOARD).toMatch(/\.fm-subbar \{ position: relative; flex: 0 0 auto; min-height: 48px;/);
    expect(BOARD).toMatch(/\.fm-subbar > \.fm-selection-bar \{\s*position: absolute; inset: 0;/);
    expect(BOARD).toMatch(/\.fm-subbar\.is-selecting > \.fm-find-row \{ visibility: hidden; \}/);
    expect(BOARD).not.toMatch(/is-selecting[^{]*\{[^}]*display: none/);
    click(row(win, 'a.txt'), { ctrlKey: true });
    expect(row0.classList.contains('is-selecting')).toBe(false);
    // a phone keeps its bar at the bottom of the screen
    expect(CSS).toMatch(/body\.phone-shell \.fm-selection-bar \{\s*position: fixed; top: auto;/);
  });

  it('the status bar counts the items, not the ".." row the server lists first', async () => {
    const win = await open();
    expect(win.statusBar.querySelector('.fm-status-count').textContent).toBe('3 items');
  });

  it('a sidebar view (Home) takes no drop and shows no badge; a place does', async () => {
    const win = await open();
    const home = /** @type {HTMLElement} */ (win.windowEl.querySelector('.fm-tree-item[data-fm-home]'));
    expect(home).toBeTruthy();
    const ev = new Event('dragover', { bubbles: true, cancelable: true });
    Object.defineProperty(ev, 'dataTransfer', { value: { dropEffect: '', types: [] } });
    home.dispatchEvent(ev);
    expect(ev.defaultPrevented).toBe(false);
    expect(home.hasAttribute('data-drop')).toBe(false);
    const place = document.createElement('div');
    place.dataset.path = '/mnt/user';
    expect(takesDrop(place)).toBe(true);
    place.dataset.path = '/mnt/remotes'; // the list of cloud folders holds no files of its own
    expect(takesDrop(place)).toBe(false);
  });
});

describe('the clash dialog (filesfix-a)', () => {
  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('draws the app’s own folder and file icons, not emoji', () => {
    const shown = (conflict) => {
      void askConflicts({ conflicts: [conflict], action: 'copy', destDir: '/mnt/user/b' });
      const icon = /** @type {HTMLElement} */ (document.querySelector('.fm-clash-icon'));
      document.body.innerHTML = '';
      return icon;
    };
    const folder = shown({ name: 'trip', source_info: { is_dir: true }, dest_info: { is_dir: true } });
    expect(folder.textContent.trim()).toBe('');
    expect(folder.querySelector('svg.fm-ico-folder')).toBeTruthy();
    const file = shown({ name: 'plan.pdf', source_info: { is_dir: false }, dest_info: { is_dir: false } });
    expect(file.textContent.trim()).toBe('');
    expect(file.querySelector('svg.fm-ico-document')).toBeTruthy();
  });
});
