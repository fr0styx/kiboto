// filesfix-a, part 4 (the Files trial on a phone): View has its own icon (it shared Folders' three
// lines), a finger's row is 44 px high and so are its targets, the toolbar keeps one row (More
// offers the buttons it gives up), the + button goes while selecting, and a Files dialog sits
// between the top bar and the tabs.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { initFileManager, openNewFileManagerWindow, closeAllFileManagerWindows } from '../components/file-manager.js';
import { installToolbarMenus, openMenu } from '../components/fm-toolbar-menus.js';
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
const until = async (fn, tries = 500) => {
  for (let i = 0; i < tries; i++) {
    if (fn()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`gave up waiting for: ${fn}`);
};

describe('Files on a phone (filesfix-a)', () => {
  const realMatch = window.matchMedia;
  beforeEach(() => {
    document.body.innerHTML =
      '<div id="desktop"><div id="fm-desktop-icon"></div></div><div id="os-dock-container"><div id="os-dock"></div></div>';
    window.DockManager = DockManager;
    DockManager.windows = {};
    localStorage.clear();
    vi.mocked(api.get).mockImplementation(async (url) => {
      const u = String(url);
      if (u.startsWith('/api/browse'))
        return { current: '/mnt/user/a', dirs: [], roots: ['/mnt/user'], can_write: true };
      return {};
    });
    window._fmInitialized = false;
    delete document._fmDocKbBound;
    initFileManager();
  });

  afterEach(() => {
    closeAllFileManagerWindows();
    window.matchMedia = realMatch;
    document.body.innerHTML = '';
    delete window.DockManager;
    vi.clearAllMocks();
  });

  it('View has its own icon, not the three lines of Folders beside it', async () => {
    const win = /** @type {any} */ (openNewFileManagerWindow('/mnt/user/a'));
    await until(() => win.windowEl?.querySelector('.fm-view-menu-btn, [aria-label="View"]'));
    const view = /** @type {HTMLElement} */ (win.windowEl.querySelector('.fm-toolbar [aria-label="View"]'));
    /** the lines of an icon: "h" across, "v" up and down */
    const strokes = (el) =>
      [...el.querySelectorAll('svg line')].map((l) => (l.getAttribute('x1') === l.getAttribute('x2') ? 'v' : 'h'));
    expect(win.windowEl.querySelector('.fm-sidebar-toggle path')?.getAttribute('d')).toBe('M3 6h18M3 12h18M3 18h18');
    expect(strokes(view)).toContain('v'); // sliders, not a second set of three lines
  });

  it('a finger’s row is 44 px high, in the list and in its scrolling', async () => {
    const win = /** @type {any} */ (openNewFileManagerWindow('/mnt/user/a'));
    await win._opening;
    expect(win.rowPitch()).toBe(42);
    window.matchMedia = /** @type {any} */ (
      (q) => ({ matches: q === '(pointer: coarse)', addEventListener() {}, removeEventListener() {} })
    );
    expect(win.rowPitch()).toBe(44);
    expect(CSS).toMatch(
      /@media \(pointer: coarse\) \{\s*\.file-manager-window:not\(\.fm-cards\):not\(\.fm-mode-compact\) \.fm-list \.fm-row \{ height: 44px; \}/
    );
    // the crumbs' ›, the row's box and its ··· are 44 px for a finger
    expect(CSS).toMatch(/nav\.fm-path-breadcrumbs \.fm-crumb-sep \{ min-width: 44px;/);
    expect(CSS).toMatch(/\.fm-row \.fm-col-more button\.fm-act-btn \{ min-width: 44px; min-height: 44px; \}/);
    expect(CSS).toMatch(/\.fm-cards \.fm-row \.fm-col-check \{ width: 44px;/);
  });

  it('a narrow toolbar keeps one row; More offers Refresh and Files settings it gave up', () => {
    document.body.innerHTML = `<style>.fm-refresh-btn, .fm-settings-btn { display: none; }</style>
      <div id="w"><div class="fm-toolbar"><button class="fm-fwd-btn" disabled></button>
      <button class="fm-refresh-btn"></button><button class="fm-new-folder-btn"></button>
      <button class="fm-settings-btn"></button></div></div>`;
    const w = /** @type {HTMLElement} */ (document.getElementById('w'));
    const { more } = /** @type {any} */ (installToolbarMenus(w));
    const bar = /** @type {HTMLElement} */ (w.querySelector('.fm-toolbar'));
    const menu = /** @type {HTMLElement} */ (openMenu(bar, more, 'more'));
    const items = [...menu.querySelectorAll('.fm-menu-item')].map((i) => i.textContent?.trim());
    expect(items).toContain('Refresh');
    expect(items).toContain('Files settings');
    expect(items).not.toContain('Forward'); // nothing to go forward to
    expect(w.querySelector('.fm-refresh-btn')?.classList.contains('fm-moved')).toBe(false);
    // where the toolbar shows them, More does not repeat them
    document.querySelector('style')?.remove();
    expect(openMenu(bar, more, 'more')).toBeNull(); // the second press closes it
    const again = /** @type {HTMLElement} */ (openMenu(bar, more, 'more'));
    expect([...again.querySelectorAll('.fm-menu-item')].map((i) => i.textContent?.trim())).not.toContain('Refresh');
    expect(CSS).toMatch(
      /@container fmwin \(max-width: 760px\) \{[^}]*\{ min-width: 44px; \}\s*\.fm-toolbar \.fm-fwd-btn, \.fm-toolbar > \.fm-refresh-btn, \.fm-toolbar > \.fm-settings-btn \{ display: none; \}/
    );
  });

  it('the + button goes while selecting, and a Files dialog sits between the top bar and the tabs', () => {
    expect(CSS).toMatch(/body\.phone-shell \.fm-selecting \.fm-mobile-fab \{ visibility: hidden; \}/);
    expect(CSS).toMatch(
      /body\.phone-shell \.fm-collision-layer \{\s*top: var\(--phone-top-h[^;]*;\s*bottom: calc\(61px \+ env\(safe-area-inset-bottom, 0px\)\);/
    );
    expect(CSS).toMatch(/body\.phone-shell \.fm-det-picture iframe \{ height: 160px; \}/);
  });
});
