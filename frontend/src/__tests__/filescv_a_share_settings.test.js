// filescv-a, part 3 (the boards FilesShare and FilesSettings): the share sheet as a large dialog inside
// the window whose choices stay after the link is made, Share for several items, and Files' Settings
// as a page over the window with its own controls.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import path from 'node:path';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
vi.mock('../utils.js', async (orig) => ({ ...(await orig()), copyTextToClipboard: vi.fn() }));
const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { copyTextToClipboard } = await import('../utils.js');
const { openShareLinkModal } = await import('../components/fm-share-dialog.js');
const { openFilesSettings } = await import('../components/fm-settings.js');
const { setPlaces } = await import('../components/fm-places.js');

const BOARD = readFileSync(path.join(process.cwd(), 'frontend/src/styles/27-file-explorer-board.css'), 'utf8');
const q = (s) => /** @type {any} */ (document.querySelector(s));
const LINK_RULES = { default_days: 7, allow_no_end: true, always_password: false, upload_mb: 5120 };

function fakeWindow() {
  const windowEl = document.createElement('div');
  windowEl.innerHTML = '<div class="os-window-header"></div><div class="fm-content"></div>';
  document.body.append(windowEl);
  windowEl.getBoundingClientRect = () =>
    /** @type {any} */ ({ left: 100, top: 50, right: 1100, bottom: 750, width: 1000, height: 700 });
  return {
    windowEl,
    fileList: [
      { path: '/mnt/user/homes/sam/Holidays', name: 'Holidays', is_dir: true },
      { path: '/mnt/user/homes/sam/a.jpg', name: 'a.jpg', size: 2048 },
      { path: '/mnt/user/homes/sam/b.jpg', name: 'b.jpg', size: 2048 },
    ],
    filesView: () => ({ view: 'compact', hidden: false }),
    setViewMode: vi.fn(),
  };
}

function server() {
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === '/api/fs/settings')
      return {
        links: LINK_RULES,
        links_away: false,
        can_change: true,
        bin: { keep_days: 30, max_percent: 10 },
        choices: { keep_days: [7, 30], max_percent: [10, 20], link_days: [1, 7, 30], upload_mb: [1024, 5120] },
        uploads: { max_file_gb: 64, unfinished_days: 3 },
      };
    if (url === '/api/fs/share-links') return [];
    if (url === '/api/fs/content-index') return null;
    return {};
  });
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.mocked(showToast).mockClear();
  vi.mocked(copyTextToClipboard).mockClear();
  document.body.innerHTML = '';
  delete (/** @type {any} */ (window).getActiveFmInstance);
  delete (/** @type {any} */ (globalThis).kibotoUser);
  setPlaces(null);
});

describe('the share sheet (the board FilesShare)', () => {
  it('a large dialog inside the window with the item line; a person’s own folder stays theirs, calmly', async () => {
    const win = fakeWindow();
    /** @type {any} */ (window).getActiveFmInstance = () => win;
    setPlaces({ home: { name: 'sam', path: '/mnt/user/homes/sam' } });
    server();
    openShareLinkModal('/mnt/user/homes/sam/Holidays', 'Holidays');
    const pop = q('.fm-share-sheet');
    expect(pop.style.width).toBe('620px');
    expect(pop.style.left).toBe('464px'); // at the window's right, inside it
    expect(pop.style.top).toBe('102px'); // under the window's title bar, as the board
    expect(q('#fm-share-title').textContent).toBe('Share “Holidays”');
    expect(q('#fm-share-item-line').textContent).toBe('Folder in My files');
    await vi.waitFor(() => expect(q('#fm-share-people .fm-share-calm')).not.toBeNull());
    expect(q('#fm-share-people').textContent).toContain('Your own folder stays yours');
    expect(q('#fm-share-add-input')).toBeNull(); // nobody is added to a person's own folder
  });

  it('the choices stay in sight after the link is made; the link is copied only on Copy link, with no toast', async () => {
    server();
    vi.spyOn(api, 'post').mockResolvedValue({ token: 'tk', url: '/api/fs/shared/tk', expires_at: 1 });
    openShareLinkModal('/mnt/user/a.pdf', 'a.pdf', null, { isDir: false });
    expect(q('#fm-share-link-on').getAttribute('aria-checked')).toBe('false');
    q('#fm-share-link-on').click(); // the switch makes the link
    await vi.waitFor(() => expect(q('#fm-share-result-section').hidden).toBe(false));
    expect(q('#fm-share-link-on').getAttribute('aria-checked')).toBe('true');
    expect(q('#fm-share-link-state').textContent).toBe('On · made just now by you');
    expect(q('#fm-share-create-section').hidden).toBe(false);
    expect(q('#fm-share-create-section').disabled).toBe(true);
    expect(q('#fm-share-expires').closest('[hidden]')).toBeNull();
    expect(copyTextToClipboard).not.toHaveBeenCalled();
    expect(showToast).not.toHaveBeenCalled();
    q('#fm-share-copy-btn').click();
    expect(copyTextToClipboard).toHaveBeenCalledWith(`${window.location.origin}/api/fs/shared/tk`);
    expect(q('#fm-share-copy-btn').textContent).toBe('Copied');
    expect(showToast).not.toHaveBeenCalled();
  });

  it('several items get a link each, with the same choices, and a Copy link each', async () => {
    const win = fakeWindow();
    /** @type {any} */ (window).getActiveFmInstance = () => win;
    server();
    let n = 0;
    const post = vi.spyOn(api, 'post').mockImplementation(async () => {
      n += 1;
      return { token: `t${n}`, url: `/api/fs/shared/t${n}`, expires_at: 1 };
    });
    const del = vi.spyOn(api, 'delete').mockResolvedValue({});
    openShareLinkModal(['/mnt/user/homes/sam/a.jpg', '/mnt/user/homes/sam/b.jpg'], null);
    expect(q('#fm-share-title').textContent).toBe('Share 2 items');
    q('#fm-share-submit').click();
    await vi.waitFor(() => expect(q('#fm-share-made-list').hidden).toBe(false));
    expect(post.mock.calls.map((c) => c[1].path)).toEqual(['/mnt/user/homes/sam/a.jpg', '/mnt/user/homes/sam/b.jpg']);
    expect(post.mock.calls[0][1].expires_hours).toBe(post.mock.calls[1][1].expires_hours);
    expect([...document.querySelectorAll('.fm-share-made-name')].map((e) => e.textContent)).toEqual(['a.jpg', 'b.jpg']);
    expect(q('#fm-share-link-state').textContent).toBe('On · 2 links made just now by you');
    q('#fm-share-stop').click();
    await vi.waitFor(() => expect(del).toHaveBeenCalledTimes(2));
  });
});

describe("Files' Settings (the board FilesSettings)", () => {
  it('a page over the window with Back, the For me / Household switch, Keyboard shortcuts and Find', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { role_id: 'admin', scopes: ['*'], preferences: {} };
    const win = fakeWindow();
    server();
    await openFilesSettings(win);
    const page = q('#fm-settings-modal');
    expect(page.parentElement).toBe(win.windowEl.querySelector('.fm-content'));
    expect(page.classList.contains('fm-cfg-page')).toBe(true);
    expect(q('#fm-cfg-title').textContent).toBe('Settings');
    expect(q('[data-cfg-tab="household"]').hidden).toBe(false);
    expect(page.textContent).toContain('Changes save at once');
    // none of the browser's own controls: segmented, radio cards, pickers and switches
    expect(page.querySelectorAll('select').length).toBe(0);
    expect(page.querySelectorAll('input[type="checkbox"]:not(.fm-switch-input)').length).toBe(0);
    expect(page.querySelectorAll('.fm-cfg-grid').length).toBe(2);
    expect(BOARD).toContain('grid-template-columns: repeat(4, minmax(0, 1fr))');
    q('#fm-cfg-keys-btn').click();
    expect(q('#fm-cfg-keys').hidden).toBe(false);
    expect(q('#fm-cfg-keys').textContent).toContain('Rename');
    const find = q('#fm-cfg-find');
    find.value = 'password';
    find.dispatchEvent(new Event('input'));
    const shown = [...page.querySelectorAll('.fm-cfg-card')].filter((c) => !c.hidden);
    expect(shown.map((c) => c.querySelector('.fm-cfg-title').textContent)).toEqual(['Links']);
    q('#fm-cfg-close').click();
    expect(q('#fm-settings-modal')).toBeNull();
  });

  it('a segmented control, a picker and radio cards each save their choice', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { role_id: 'adult', preferences: {} };
    const win = fakeWindow();
    server();
    vi.spyOn(api, 'put').mockResolvedValue({});
    await openFilesSettings(win);
    expect(q('[data-cfg="view"]').value).toBe('list'); // the compact list is List with Compact spacing
    expect(q('[data-cfg="spacing"]').value).toBe('compact');
    q('.fm-seg[data-ctl="spacing"] [data-v="roomy"]').click();
    expect(win.setViewMode).toHaveBeenCalledWith('list');
    q('.fm-seg[data-ctl="view"] [data-v="icon"]').click();
    expect(win.setViewMode).toHaveBeenLastCalledWith('icon');
    q('.fm-pick[data-ctl="start"] .fm-pick-btn').click();
    expect(q('.fm-pick[data-ctl="start"] .fm-pick-menu').hidden).toBe(false);
    q('.fm-pick[data-ctl="start"] [data-v="last"]').click();
    expect(q('[data-cfg="start"]').value).toBe('last');
    expect(q('.fm-pick[data-ctl="start"] .fm-pick-val').textContent).toBe('Where I left off');
    q('.fm-rcards[data-ctl="one_click"] [data-v="one"]').click();
    expect(q('.fm-rcards[data-ctl="one_click"] [data-v="one"]').getAttribute('aria-checked')).toBe('true');
    expect(q('[data-cfg="one_click"]').value).toBe('one');
  });
});
