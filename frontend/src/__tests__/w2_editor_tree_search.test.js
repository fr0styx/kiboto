import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const apiGet = vi.fn();
const apiPut = vi.fn();
const apiPost = vi.fn();

vi.mock('../api.js', () => ({
  api: { get: apiGet, put: apiPut, post: apiPost },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../route-access.js', () => ({
  currentUser: () => ({ id: 'u1', username: 'alex', role_id: 'admin', scopes: ['*'] }),
}));

const editor = await import('../components/editor-app/editor-app.js');
const flush = () => new Promise((r) => setTimeout(r, 0));

describe('Wave 2 Editor folder tree & Find-in-Folder', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    window.localStorage?.clear?.();
    window.sessionStorage?.clear?.();
    apiGet.mockReset();
    apiPut.mockReset();
    apiPost.mockReset();
    apiGet.mockImplementation(async (url) => {
      if (url.startsWith('/api/fs/editor/read?path=%2Fmnt%2Fproj%2Fmain.py')) {
        return {
          path: '/mnt/proj/main.py',
          name: 'main.py',
          content: 'line1\nline2\nneedle = 1\n',
          size: 23,
          etag: 'e1',
          eol: 'lf',
          encoding: 'utf-8',
          writable: true,
          language: 'python',
        };
      }
      if (url.startsWith('/api/fs/editor/read?path=%2Fmnt%2Fproj%2Fsub%2Fhelper.py')) {
        return {
          path: '/mnt/proj/sub/helper.py',
          name: 'helper.py',
          content: 'a = 1\nb = 2\nmatch_here = True\n',
          size: 30,
          etag: 'e2',
          eol: 'lf',
          encoding: 'utf-8',
          writable: true,
          language: 'python',
        };
      }
      if (url.startsWith('/api/browse?path=%2Fmnt%2Fproj&')) {
        return {
          files: [
            { name: 'sub', path: '/mnt/proj/sub', is_dir: true },
            { name: 'main.py', path: '/mnt/proj/main.py', is_dir: false },
          ],
        };
      }
      if (url.startsWith('/api/browse?path=%2Fmnt%2Fproj%2Fsub&')) {
        return {
          files: [{ name: 'helper.py', path: '/mnt/proj/sub/helper.py', is_dir: false }],
        };
      }
      if (url.startsWith('/api/editor/search?')) {
        return {
          folder: '/mnt/proj',
          query: 'match_here',
          scanned_files: 2,
          truncated: false,
          matches: [
            {
              path: '/mnt/proj/sub/helper.py',
              name: 'helper.py',
              rel_path: 'sub/helper.py',
              line: 3,
              col: 1,
              text: 'match_here = True',
            },
          ],
        };
      }
      return {};
    });
  });

  afterEach(() => {
    editor.closeEditorApp(true);
  });

  it('keeps folder tree closed with zero /api/browse calls until toggled, then expands subfolders and opens sibling files', async () => {
    await editor.openEditorApp({ path: '/mnt/proj/main.py' });
    const win = /** @type {HTMLElement} */ (document.getElementById(editor.WIN_ID));
    await flush();
    const sidebar = win.querySelector('#ed-sidebar');
    expect(sidebar?.hasAttribute('hidden')).toBe(true);
    expect(apiGet.mock.calls.some(([u]) => String(u).startsWith('/api/browse'))).toBe(false);

    // Toggle sidebar open
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ed-act="toggle-sidebar"]')).click();
    await flush();
    await flush();
    expect(sidebar?.hasAttribute('hidden')).toBe(false);
    expect(win.querySelector('[data-ed-tree-file="/mnt/proj/main.py"]')?.classList.contains('is-active')).toBe(true);

    // Expand subfolder lazily and click nested file
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ed-tree-dir="/mnt/proj/sub"]')).click();
    await flush();
    await flush();
    const helperBtn = /** @type {HTMLButtonElement} */ (
      win.querySelector('[data-ed-tree-file="/mnt/proj/sub/helper.py"]')
    );
    expect(helperBtn).toBeTruthy();
    helperBtn.click();
    await flush();
    await flush();
    expect(/** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'))?.value).toContain('match_here');
  });

  it('opens Find-in-Folder with Cmd/Ctrl+Shift+F, queries /api/editor/search, and jumps to file:line on click', async () => {
    await editor.openEditorApp({ path: '/mnt/proj/main.py' });
    const win = /** @type {HTMLElement} */ (document.getElementById(editor.WIN_ID));
    await flush();

    // Ctrl+Shift+F opens sidebar in search mode
    win.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'F', ctrlKey: true, shiftKey: true, bubbles: true, cancelable: true })
    );
    await flush();
    const inp = /** @type {HTMLInputElement} */ (win.querySelector('#ed-folder-search-input'));
    expect(inp).toBeTruthy();
    inp.value = 'match_here';
    inp.dispatchEvent(new Event('input', { bubbles: true }));
    win.querySelector('#ed-fsearch-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await flush();
    await flush();

    expect(
      apiGet.mock.calls.some(([u]) => String(u).includes('/api/editor/search?') && String(u).includes('no_wake=true'))
    ).toBe(true);
    const matchBtn = /** @type {HTMLButtonElement} */ (
      win.querySelector('[data-ed-fsearch-path="/mnt/proj/sub/helper.py"]')
    );
    expect(matchBtn?.textContent).toContain('sub/helper.py:3');

    matchBtn.click();
    await flush();
    await flush();
    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    expect(ta.value).toContain('match_here = True');
    // Line 3 starts after "a = 1\nb = 2\n" (offset 12)
    expect(ta.selectionStart).toBe(12);
  });

  it('invalidates in-flight folder tree & search responses when Editor closes or logs out', async () => {
    /** @type {(v: any) => void} */
    let resolveSearch = () => {};
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/fs/editor/read?path=%2Fmnt%2Fproj%2Fmain.py')) {
        return Promise.resolve({
          path: '/mnt/proj/main.py',
          name: 'main.py',
          content: 'hello\n',
          size: 6,
          etag: 'e1',
          eol: 'lf',
          encoding: 'utf-8',
          writable: true,
          language: 'python',
        });
      }
      if (url.startsWith('/api/editor/search?')) {
        return new Promise((r) => {
          resolveSearch = r;
        });
      }
      return Promise.resolve({});
    });

    await editor.openEditorApp({ path: '/mnt/proj/main.py' });
    await flush();
    const win = /** @type {HTMLElement} */ (document.getElementById(editor.WIN_ID));
    win.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'F', ctrlKey: true, shiftKey: true, bubbles: true, cancelable: true })
    );
    const inp = /** @type {HTMLInputElement} */ (win.querySelector('#ed-folder-search-input'));
    inp.value = 'secret';
    inp.dispatchEvent(new Event('input', { bubbles: true }));
    win.querySelector('#ed-fsearch-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    // Close Editor while search is still in-flight, then resolve stale response
    editor.closeEditorApp(true);
    resolveSearch({
      folder: '/mnt/proj',
      query: 'secret',
      scanned_files: 1,
      truncated: false,
      matches: [{ path: '/mnt/proj/main.py', name: 'main.py', rel_path: 'main.py', line: 1, col: 1, text: 'secret' }],
    });
    await flush();

    // Reopen fresh: stale matches must NOT appear
    await editor.openEditorApp({ path: '/mnt/proj/main.py' });
    await flush();
    const reopened = /** @type {HTMLElement} */ (document.getElementById(editor.WIN_ID));
    expect(reopened.querySelector('[data-ed-fsearch-path]')).toBeNull();
  });
});
