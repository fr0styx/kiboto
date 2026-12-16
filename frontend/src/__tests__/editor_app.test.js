import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import axe from 'axe-core';

const { apiGet, apiPut, showToast } = vi.hoisted(() => ({
  apiGet: vi.fn(),
  apiPut: vi.fn(),
  showToast: vi.fn(),
}));

vi.mock('../api.js', () => {
  class ApiError extends Error {
    constructor(status, message, error = '') {
      super(message);
      this.status = status;
      this.error = error;
    }
  }
  return {
    ApiError,
    api: {
      get: apiGet,
      put: apiPut,
    },
  };
});

vi.mock('../toast.js', () => ({ showToast }));
vi.mock('../i18n.js', () => ({
  loadTexts: vi.fn(() => Promise.resolve()),
  t: (_key, fallback, params = {}) =>
    String(fallback || _key).replace(/\{(\w+)(?:,\s*plural,[^}]+)?\}/g, (_m, k) =>
      params[k] !== undefined ? String(params[k]) : ''
    ),
}));
vi.mock('../components/dock.js', () => ({
  makeDraggable: vi.fn(),
  bringToFront: vi.fn(),
  applyWindowSnap: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
vi.mock('../signed-url.js', () => ({
  SHORT_URL_SECS: 60,
  signedUrl: (u) => u,
}));

import {
  computeLineDiff,
  copyPathFor,
  findAllMatches,
  highlightCode,
  isEditableName,
  isMarkdownFile,
  languageLabel,
} from '../components/editor-app/editor-formats.js';
import { ApiError } from '../api.js';
import { WIN_ID, _resetEditorForTesting, closeEditorApp, openEditorApp } from '../components/editor-app/editor-app.js';

describe('editor-formats', () => {
  it('identifies editable text/config filenames and rejects binary extensions', () => {
    expect(isEditableName('README.md')).toBe(true);
    expect(isEditableName('docker-compose.yaml')).toBe(true);
    expect(isEditableName('.env.production')).toBe(true);
    expect(isEditableName('Dockerfile')).toBe(true);
    expect(isEditableName('photo.jpg')).toBe(false);
    expect(isEditableName('archive.tar.gz')).toBe(false);
    expect(isMarkdownFile('notes.md')).toBe(true);
    expect(isMarkdownFile('config.yaml')).toBe(false);
    expect(languageLabel('yaml')).toBe('YAML');
    expect(languageLabel('unknown')).toBe('Plain text');
  });

  it('tokenizes raw strings cleanly without corrupting single quotes, entities, or suffering ReDoS', () => {
    const htmlHl = highlightCode('<script>alert(1)</script>', 'html');
    expect(htmlHl).not.toContain('<script>');
    expect(htmlHl).toContain('&lt;script');

    // Single-quoted strings must NEVER split &#039; into comments or numbers
    const pyHl = highlightCode("x = 'hello' # comment", 'python');
    expect(pyHl).toContain('<span class="ed-tok-str">&#039;hello&#039;</span>');
    expect(pyHl).toContain('<span class="ed-tok-cmt"># comment</span>');

    const yamlHl = highlightCode("key: 'hello'", 'yaml');
    expect(yamlHl).toContain('<span class="ed-tok-key">key</span>: <span class="ed-tok-str">&#039;hello&#039;</span>');
    expect(yamlHl).not.toContain('ed-tok-num">039');

    const jsHl = highlightCode("const s = 'hello'", 'javascript');
    expect(jsHl).toContain('<span class="ed-tok-str">&#039;hello&#039;</span>');
    expect(jsHl).not.toContain('ed-tok-num">039');

    // Overlapping Markdown syntax must produce balanced non-nested spans
    const mdHl = highlightCode('`a**b` and `c**d`', 'markdown');
    expect(mdHl).toBe('<span class="ed-tok-str">`a**b`</span> and <span class="ed-tok-str">`c**d`</span>\n');

    // Pathological unclosed backslash string must stay linear-time (no ReDoS)
    const t0 = performance.now();
    highlightCode('"' + '\\a'.repeat(40), 'json');
    highlightCode('"' + '\\a'.repeat(40), 'javascript');
    expect(performance.now() - t0).toBeLessThan(50);

    const matches = findAllMatches('Alpha beta ALPHA', 'alpha', false);
    expect(matches).toEqual([
      { start: 0, end: 5 },
      { start: 11, end: 16 },
    ]);
    expect(findAllMatches('Alpha beta ALPHA', 'alpha', true)).toEqual([]);

    const diff = computeLineDiff('a\nb\nc', 'a\nb2\nc\nd');
    expect(diff.map((r) => r.kind)).toEqual(['eq', 'del', 'add', 'eq', 'add']);

    expect(copyPathFor('/shares/docs/notes.md')).toBe('/shares/docs/notes (copy).md');
    expect(copyPathFor('/shares/docs/notes.md', 2)).toBe('/shares/docs/notes (copy 2).md');
    expect(copyPathFor('/shares/docs/Dockerfile')).toBe('/shares/docs/Dockerfile (copy)');
  });
});

describe('editor-app UI', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
    apiPut.mockReset();
    showToast.mockReset();
    _resetEditorForTesting();
  });

  afterEach(() => {
    _resetEditorForTesting();
  });

  it('opens a file, edits, saves cleanly, toggles Markdown split preview, and passes axe-core', async () => {
    apiGet.mockResolvedValueOnce({
      path: '/shares/docs/readme.md',
      name: 'readme.md',
      content: '# Hello\nLine two',
      size: 16,
      mtime_ns: 100,
      etag: 'etag-1',
      eol: 'lf',
      writable: true,
      language: 'markdown',
    });
    apiPut.mockResolvedValueOnce({
      status: 'ok',
      path: '/shares/docs/readme.md',
      name: 'readme.md',
      size: 20,
      mtime_ns: 200,
      etag: 'etag-2',
      eol: 'lf',
      language: 'markdown',
    });

    await openEditorApp({ path: '/shares/docs/readme.md' });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    expect(win).toBeTruthy();

    // Verify axe-core reports zero nested-interactive or tablist accessibility violations
    const a11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11y.violations).toEqual([]);

    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    expect(ta.value).toBe('# Hello\nLine two');

    ta.value = '# Hello\nUpdated line';
    ta.dispatchEvent(new Event('input'));
    expect(win.querySelector('.ed-tab-dot')).toBeTruthy();

    win.querySelector('[data-ed-act="cycle-preview"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('#ed-preview-pane')?.textContent).toContain('Updated line');

    win.querySelector('[data-ed-act="save"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledTimes(1));
    expect(apiPut).toHaveBeenCalledWith('/api/fs/editor/save', {
      path: '/shares/docs/readme.md',
      content: '# Hello\nUpdated line',
      expected_etag: 'etag-1',
      force: false,
      create_only: false,
      eol: 'lf',
    });
    expect(showToast).toHaveBeenCalled();
  });

  it('surfaces 409 conflict banner, auto-increments Save as copy, and guards Save As overwrite', async () => {
    apiGet.mockResolvedValueOnce({
      path: '/shares/conf/app.yaml',
      name: 'app.yaml',
      content: 'port: 8080\n',
      size: 11,
      mtime_ns: 100,
      etag: 'etag-old',
      eol: 'lf',
      writable: true,
      language: 'yaml',
    });
    apiPut.mockRejectedValueOnce(new ApiError(409, 'File changed on disk', 'editor_conflict'));

    await openEditorApp({ path: '/shares/conf/app.yaml' });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    ta.value = 'port: 9090\n';
    ta.dispatchEvent(new Event('input'));

    win.querySelector('[data-ed-act="save"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-ed-act="save-copy"]')).toBeTruthy());

    // Save as copy retries (copy) -> (copy 2) when (copy) already exists
    apiPut.mockRejectedValueOnce(new ApiError(409, 'Destination already exists', 'name_taken'));
    apiPut.mockResolvedValueOnce({
      status: 'ok',
      path: '/shares/conf/app (copy 2).yaml',
      name: 'app (copy 2).yaml',
      size: 11,
      mtime_ns: 200,
      etag: 'etag-copy2',
      eol: 'lf',
      language: 'yaml',
    });
    win.querySelector('[data-ed-act="save-copy"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledTimes(3));
    expect(apiPut.mock.calls[1][1].path).toBe('/shares/conf/app (copy).yaml');
    expect(apiPut.mock.calls[2][1].path).toBe('/shares/conf/app (copy 2).yaml');

    // Save As to an existing path sends expected_etag: null + create_only: true and overwrites THAT destination, never original
    win.querySelector('[data-ed-act="save-as"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const pathIn = /** @type {HTMLInputElement} */ (win.querySelector('#ed-path-input'));
    pathIn.value = '/shares/conf/other.yaml';
    apiPut.mockRejectedValueOnce(new ApiError(409, 'Destination already exists', 'name_taken'));
    win.querySelector('#ed-path-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-ed-act="confirm-save-as-overwrite"]')).toBeTruthy());
    expect(apiPut.mock.calls[3][1].expected_etag).toBeNull();
    expect(apiPut.mock.calls[3][1].create_only).toBe(true);

    apiPut.mockResolvedValueOnce({
      status: 'ok',
      path: '/shares/conf/other.yaml',
      name: 'other.yaml',
      size: 11,
      mtime_ns: 300,
      etag: 'etag-other',
      eol: 'lf',
      language: 'yaml',
    });
    win
      .querySelector('[data-ed-act="confirm-save-as-overwrite"]')
      ?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledTimes(5));
    expect(apiPut.mock.calls[4][1].path).toBe('/shares/conf/other.yaml');
    expect(apiPut.mock.calls[4][1].force).toBe(true);
  });

  it('supports keyboard tab navigation, Find & Replace, and guards unsaved changes on close', async () => {
    await openEditorApp({ newFile: true });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    win.querySelector('[data-ed-act="new-tab"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const tabs = win.querySelectorAll('[data-ed-tab]');
    expect(tabs.length).toBe(2);

    // ArrowLeft cycles back to tab 1
    tabs[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    expect(win.querySelectorAll('[data-ed-tab]')[0].getAttribute('aria-current')).toBe('page');

    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    ta.value = 'foo bar foo';
    ta.dispatchEvent(new Event('input'));

    win.querySelector('[data-ed-act="toggle-find"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const findIn = /** @type {HTMLInputElement} */ (win.querySelector('#ed-find-input'));
    const replIn = /** @type {HTMLInputElement} */ (win.querySelector('#ed-replace-input'));
    findIn.value = 'foo';
    findIn.dispatchEvent(new Event('input', { bubbles: true }));
    replIn.value = 'baz';
    replIn.dispatchEvent(new Event('input', { bubbles: true }));

    win.querySelector('[data-ed-act="replace-all"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(/** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea')).value).toBe('baz bar baz');

    closeEditorApp();
    expect(document.getElementById(WIN_ID)).toBeTruthy();
    expect(win.querySelector('[data-ed-act="confirm-discard"]')).toBeTruthy();

    win.querySelector('[data-ed-act="confirm-discard"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(document.getElementById(WIN_ID)).toBeNull();
  });
});
