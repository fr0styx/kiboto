import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import axe from 'axe-core';

const { apiGet, apiPut, showToast, currentUserMock } = vi.hoisted(() => ({
  apiGet: vi.fn(),
  apiPut: vi.fn(),
  showToast: vi.fn(),
  currentUserMock: vi.fn(() => /** @type {any} */ ({ username: 'sam' })),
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
vi.mock('../route-access.js', () => ({
  currentUser: currentUserMock,
}));
vi.mock('../i18n.js', () => ({
  getLanguage: () => 'en',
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
import { KibotoEventBus } from '../event-bus.js';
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
    document.body.classList.remove('phone-shell', 'mobile-mode');
    apiGet.mockReset();
    apiPut.mockReset();
    showToast.mockReset();
    currentUserMock.mockReset();
    currentUserMock.mockReturnValue({ username: 'sam' });
    _resetEditorForTesting();
  });

  afterEach(() => {
    document.body.classList.remove('phone-shell', 'mobile-mode');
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

    // Verify single filled primary button in header actions and Saved pill
    expect(win.querySelectorAll('#ed-header-actions .is-primary').length).toBe(1);
    expect(win.querySelector('.ed-state-pill.is-saved')).toBeTruthy();

    // Verify axe-core reports zero accessibility violations
    const a11y = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11y.violations).toEqual([]);

    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    expect(ta.value).toBe('# Hello\nLine two');

    ta.value = '# Hello\nUpdated line';
    ta.dispatchEvent(new Event('input'));
    expect(win.querySelector('.ed-tab-dot')).toBeTruthy();
    expect(win.querySelector('.ed-state-pill.is-dirty')).toBeTruthy();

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

  it('supports keyboard tab navigation, preserves textarea across Find/Replace/Wrap/EOL, and guards close', async () => {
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

    // Toggle Find, Replace all, Escape back to textarea, toggle Wrap: must NEVER recreate #ed-textarea
    win.querySelector('[data-ed-act="toggle-find"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('#ed-textarea')).toBe(ta);

    const findIn = /** @type {HTMLInputElement} */ (win.querySelector('#ed-find-input'));
    const replIn = /** @type {HTMLInputElement} */ (win.querySelector('#ed-replace-input'));
    findIn.value = 'foo';
    findIn.dispatchEvent(new Event('input', { bubbles: true }));
    replIn.value = 'baz';
    replIn.dispatchEvent(new Event('input', { bubbles: true }));

    win.querySelector('[data-ed-act="replace-all"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('#ed-textarea')).toBe(ta);
    expect(ta.value).toBe('baz bar baz');

    // Escape closes Find and restores focus to #ed-textarea without recreating it
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(win.querySelector('#ed-find-input')).toBeNull();
    expect(win.querySelector('#ed-textarea')).toBe(ta);
    expect(document.activeElement).toBe(ta);

    // Toggle Wrap updates class in-place without recreating #ed-textarea
    win.querySelector('[data-ed-act="toggle-wrap"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('#ed-workspace')?.classList.contains('ed-wrap')).toBe(true);
    expect(win.querySelector('#ed-textarea')).toBe(ta);

    // Toggle EOL preserves #ed-textarea
    win.querySelector('[data-ed-act="toggle-eol"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('#ed-textarea')).toBe(ta);

    closeEditorApp();
    expect(document.getElementById(WIN_ID)).toBeTruthy();
    expect(win.querySelector('[data-ed-act="confirm-discard"]')).toBeTruthy();

    win.querySelector('[data-ed-act="confirm-discard"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(document.getElementById(WIN_ID)).toBeNull();
  });

  it('tracks savedEol accurately alongside savedContent without recreating textarea', async () => {
    apiGet.mockResolvedValueOnce({
      path: '/shares/conf/env.ini',
      name: 'env.ini',
      content: 'A=1\n',
      size: 4,
      mtime_ns: 1700000000000000000,
      etag: 'etag-e1',
      eol: 'lf',
      writable: true,
      language: 'ini',
    });
    await openEditorApp({ path: '/shares/conf/env.ini' });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    expect(win.querySelector('.ed-state-pill.is-saved')).toBeTruthy();

    // Switch EOL to CRLF -> dirty, same textarea
    const eolSel = /** @type {HTMLSelectElement} */ (win.querySelector('#ed-eol-select'));
    eolSel.value = 'crlf';
    eolSel.dispatchEvent(new Event('change', { bubbles: true }));
    expect(win.querySelector('#ed-textarea')).toBe(ta);
    expect(win.querySelector('.ed-state-pill.is-dirty')).toBeTruthy();

    // Edit content then revert content -> STILL dirty because EOL differs from savedEol
    ta.value = 'A=2\n';
    ta.dispatchEvent(new Event('input'));
    ta.value = 'A=1\n';
    ta.dispatchEvent(new Event('input'));
    expect(win.querySelector('.ed-state-pill.is-dirty')).toBeTruthy();

    // Switch EOL back to LF -> clean again
    const eolSel2 = /** @type {HTMLSelectElement} */ (win.querySelector('#ed-eol-select'));
    eolSel2.value = 'lf';
    eolSel2.dispatchEvent(new Event('change', { bubbles: true }));
    expect(win.querySelector('.ed-state-pill.is-saved')).toBeTruthy();
  });

  it('scopes recent files per active user and never leaks across users or signed-out state', async () => {
    // Signed-out state: never reads or persists recents
    currentUserMock.mockReturnValue(null);
    apiGet.mockResolvedValueOnce({
      path: '/shares/docs/anon.txt',
      name: 'anon.txt',
      content: 'hi',
      size: 2,
      mtime_ns: 100,
      etag: 'e-anon',
      eol: 'lf',
      writable: true,
      language: 'plaintext',
    });
    await openEditorApp({ path: '/shares/docs/anon.txt' });
    expect(window.localStorage.length).toBe(0);
    closeEditorApp(true);

    // User "sam" opens a file -> stored only under sam's key
    currentUserMock.mockReturnValue({ username: 'sam' });
    apiGet.mockResolvedValueOnce({
      path: '/shares/docs/sam-notes.md',
      name: 'sam-notes.md',
      content: '# Sam',
      size: 5,
      mtime_ns: 200,
      etag: 'e-sam',
      eol: 'lf',
      writable: true,
      language: 'markdown',
    });
    await openEditorApp({ path: '/shares/docs/sam-notes.md' });
    expect(window.localStorage.getItem('kiboto_editor_recent_v1:sam')).toContain('sam-notes.md');
    expect(window.localStorage.getItem('kiboto_editor_recent_v1:alex')).toBeNull();
    closeEditorApp(true);

    // Switching to user "alex" reloads recents for alex (empty, no sam leakage)
    currentUserMock.mockReturnValue({ username: 'alex' });
    await openEditorApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    expect(win.querySelector('[data-ed-open-recent="/shares/docs/sam-notes.md"]')).toBeNull();

    // session:user event to sam shows sam's recent file; logout (null) clears it
    currentUserMock.mockReturnValue({ username: 'sam' });
    KibotoEventBus.emit('session:user', { username: 'sam' });
    expect(win.querySelector('[data-ed-open-recent="/shares/docs/sam-notes.md"]')).toBeTruthy();

    currentUserMock.mockReturnValue(null);
    KibotoEventBus.emit('session:user', null);
    expect(win.querySelector('[data-ed-open-recent="/shares/docs/sam-notes.md"]')).toBeNull();
  });

  it('renders calm welcome empty state with recent files and passes axe-core', async () => {
    await openEditorApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    expect(win.querySelector('.ed-empty-card')).toBeTruthy();
    expect(win.querySelectorAll('.ed-empty-actions .is-primary').length).toBe(1);
    expect(win.querySelector('.ed-empty-actions [data-ed-act="open-path"]')?.classList.contains('is-primary')).toBe(
      true
    );
    expect(/** @type {HTMLElement} */ (win.querySelector('#ed-inspector')).hidden).toBe(true);

    const a11yEmpty = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11yEmpty.violations).toEqual([]);

    // Opening a file populates recent files; closing it shows clickable recent file in welcome state
    apiGet.mockResolvedValueOnce({
      path: '/shares/conf/caddy.conf',
      name: 'caddy.conf',
      content: ':80 {\n}\n',
      size: 8,
      mtime_ns: 1700000000000000000,
      etag: 'etag-c1',
      eol: 'lf',
      writable: true,
      language: 'ini',
    });
    await openEditorApp({ path: '/shares/conf/caddy.conf' });
    win.querySelector('[data-ed-close]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const recentBtn = win.querySelector('[data-ed-open-recent="/shares/conf/caddy.conf"]');
    expect(recentBtn).toBeTruthy();

    apiGet.mockResolvedValueOnce({
      path: '/shares/conf/caddy.conf',
      name: 'caddy.conf',
      content: ':80 {\n}\n',
      size: 8,
      mtime_ns: 1700000000000000000,
      etag: 'etag-c1',
      eol: 'lf',
      writable: true,
      language: 'ini',
    });
    recentBtn?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('#ed-textarea')).toBeTruthy());
  });

  it('toggles inspector rail, dismisses overlay sheet on Escape and main-pane actions, and passes axe-core on phone', async () => {
    apiGet.mockResolvedValueOnce({
      path: '/shares/conf/compose.yaml',
      name: 'compose.yaml',
      content: 'services:\n  web: {}\n',
      size: 20,
      mtime_ns: 1700000000000000000,
      etag: 'etag-y1',
      eol: 'lf',
      writable: true,
      language: 'yaml',
    });
    await openEditorApp({ path: '/shares/conf/compose.yaml' });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const inspector = /** @type {HTMLElement} */ (win.querySelector('#ed-inspector'));
    expect(inspector.hidden).toBe(false);
    expect(inspector.textContent).toContain('Saves safely without overwriting');
    expect(win.querySelector('#ed-statusbar')?.textContent).toContain('Loaded from disk');

    // Toggle inspector off and back on (desktop)
    win.querySelector('[data-ed-act="toggle-inspector"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(inspector.hidden).toBe(true);
    win.querySelector('[data-ed-act="toggle-inspector"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(inspector.hidden).toBe(false);

    // Phone shell / mobile-mode overlay behavior
    _resetEditorForTesting();
    document.body.classList.add('phone-shell');
    apiGet.mockResolvedValueOnce({
      path: '/shares/conf/compose.yaml',
      name: 'compose.yaml',
      content: 'services:\n  web: {}\n',
      size: 20,
      mtime_ns: 1700000000000000000,
      etag: 'etag-y1',
      eol: 'lf',
      writable: true,
      language: 'yaml',
    });
    await openEditorApp({ path: '/shares/conf/compose.yaml' });
    const phoneWin = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const phoneInspector = /** @type {HTMLElement} */ (phoneWin.querySelector('#ed-inspector'));
    expect(phoneInspector.hidden).toBe(true);

    // Open overlay sheet, verify axe-core, and dismiss via Escape
    phoneWin
      .querySelector('[data-ed-act="toggle-inspector"]')
      ?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(phoneInspector.hidden).toBe(false);
    expect(phoneInspector.querySelector('[data-ed-act="close-inspector"]')).toBeTruthy();

    const a11yPhone = await axe.run(phoneWin, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11yPhone.violations).toEqual([]);

    phoneWin.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(phoneInspector.hidden).toBe(true);

    // Header Open… action dismisses overlay sheet so #ed-path-form is visible
    phoneWin
      .querySelector('[data-ed-act="toggle-inspector"]')
      ?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(phoneInspector.hidden).toBe(false);
    phoneWin.querySelector('[data-ed-act="open-path"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(phoneInspector.hidden).toBe(true);
    expect(phoneWin.querySelector('#ed-path-form')).toBeTruthy();

    // Header Find action dismisses overlay sheet so #ed-find-input is visible
    phoneWin
      .querySelector('[data-ed-act="toggle-inspector"]')
      ?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(phoneInspector.hidden).toBe(false);
    phoneWin.querySelector('[data-ed-act="toggle-find"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(phoneInspector.hidden).toBe(true);
    expect(phoneWin.querySelector('#ed-find-input')).toBeTruthy();

    // Back button closes the overlay sheet
    phoneWin
      .querySelector('[data-ed-act="toggle-inspector"]')
      ?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(phoneInspector.hidden).toBe(false);
    phoneInspector
      .querySelector('[data-ed-act="close-inspector"]')
      ?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(phoneInspector.hidden).toBe(true);
  });
});
