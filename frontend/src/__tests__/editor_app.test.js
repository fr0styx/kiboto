import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import axe from 'axe-core';

const { apiGet, apiPost, apiPut, showToast, currentUserMock } = vi.hoisted(() => ({
  apiGet: vi.fn(),
  apiPost: vi.fn(),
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
      post: apiPost,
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
  LANG_LABELS,
  applyIndent,
  computeAutoIndent,
  computeLineDiff,
  copyPathFor,
  diffStats,
  encodingLabel,
  expandReplacement,
  findAllMatches,
  highlightCode,
  isEditableName,
  isMarkdownFile,
  languageLabel,
  lineColToOffset,
  parseLineColInput,
  searchMatches,
  validateJsonClient,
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

  it('validates JSON locally, maps line/col offsets, computes diff stats, searches regex/whole-word, and indents blocks', () => {
    expect(Object.keys(LANG_LABELS).length).toBe(19);
    expect(encodingLabel('utf-8-sig')).toBe('UTF-8 BOM');
    expect(encodingLabel('cp1252')).toBe('Windows-1252');

    expect(validateJsonClient('{"ok": true}')).toEqual({ valid: true, error: null, line: null, col: null });
    const badJson = validateJsonClient('{\n  "a": }');
    expect(badJson.valid).toBe(false);
    expect(badJson.line).toBeGreaterThanOrEqual(1);

    expect(lineColToOffset('abc\ndef\nghi', 1, 1)).toBe(0);
    expect(lineColToOffset('abc\ndef\nghi', 2, 3)).toBe(6);
    expect(lineColToOffset('abc\ndef', 99, 99)).toBe(7);
    expect(parseLineColInput('42')).toEqual({ line: 42, col: 1 });
    expect(parseLineColInput('42:10')).toEqual({ line: 42, col: 10 });
    expect(parseLineColInput('0')).toBeNull();
    expect(parseLineColInput('abc')).toBeNull();

    const diff = computeLineDiff('a\nb\nc', 'a\nb2\nc\nd');
    expect(diffStats(diff)).toEqual({ added: 2, removed: 1 });

    // Whole word and regex search with capture expansion and zero-length guard
    const ww = searchMatches('cat scatter cat', 'cat', { wholeWord: true });
    expect(ww.error).toBeNull();
    expect(ww.matches.map((m) => m.start)).toEqual([0, 12]);

    const rx = searchMatches('v1=10 v2=20', '(v\\d)=([0-9]+)', { regex: true });
    expect(rx.error).toBeNull();
    expect(rx.matches.length).toBe(2);
    expect(expandReplacement('$1:$2 ($& $$)', rx.matches[0], true)).toBe('v1:10 (v1=10 $)');

    // Zero-length regex must not hang
    const zero = searchMatches('ab', '^|a*', { regex: true });
    expect(zero.error).toBeNull();
    expect(zero.matches.length).toBeGreaterThan(0);

    // Invalid regex and >256 char regex fail safely
    expect(searchMatches('abc', '[unclosed', { regex: true }).error).toBeTruthy();
    expect(searchMatches('abc', 'a'.repeat(257), { regex: true }).error).toBeTruthy();

    // Multi-line indent/outdent and Enter auto-indent
    const ind = applyIndent('one\ntwo\nthree', 0, 7, { unit: '  ' });
    expect(ind.value).toBe('  one\n  two\nthree');
    const out = applyIndent(ind.value, ind.start, ind.end, { outdent: true, unit: '  ' });
    expect(out.value).toBe('one\ntwo\nthree');
    expect(applyIndent('a', 1, 1, { unit: '\t' }).value).toBe('a\t');

    expect(computeAutoIndent('services:', 9, 'yaml', '  ')).toBe('  ');
    expect(computeAutoIndent('  items: [', 10, 'yaml', '  ')).toBe('    ');
    expect(computeAutoIndent('if (ok) {', 9, 'javascript', '    ')).toBe('    ');
    expect(computeAutoIndent('Note:', 5, 'plaintext', '  ')).toBe('');

    // Leading blank line at offset 0 must not corrupt buffer (lastIndexOf('\n', -1) trap)
    const leadInd = applyIndent('\nabc', 0, 4, { unit: '  ' });
    expect(leadInd.value).toBe('  \n  abc');
    const leadOut = applyIndent('\n  abc', 0, 6, { outdent: true, unit: '  ' });
    expect(leadOut.value).toBe('\nabc');
    expect(computeAutoIndent('\n  abc', 0, 'yaml', '  ')).toBe('');

    // Static nested-quantifier ReDoS guard rejects (a+)+ and ((a*))+ but allows [+]
    expect(searchMatches('aaaa', '(a+)+', { regex: true }).error).toBeTruthy();
    expect(searchMatches('aaaa', '((a*))+', { regex: true }).error).toBeTruthy();
    expect(searchMatches('a+b', '[+]+', { regex: true }).error).toBeNull();
  });
});

describe('editor-app UI', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.classList.remove('phone-shell', 'mobile-mode');
    apiGet.mockReset();
    apiPost.mockReset();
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
      encoding: 'utf-8',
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

    // The phone row keeps Find and Save; Open, Wrap and Inspector leave it for the ··· sheet (EditorPhone board)
    const headerBtn = (act) =>
      /** @type {HTMLElement} */ (phoneWin.querySelector(`#ed-header-actions [data-ed-act="${act}"]`));
    expect(headerBtn('toggle-find').style.display).toBe('');
    expect(headerBtn('toggle-find').hasAttribute('data-mobile-overflow')).toBe(false);
    for (const act of ['open-path', 'toggle-wrap', 'toggle-inspector'])
      expect(headerBtn(act).style.display).toBe('none');
    // the status line is made of parts, so a phone can leave the long ones out as a whole
    const bar = /** @type {HTMLElement} */ (phoneWin.querySelector('#ed-statusbar'));
    expect(bar.querySelector('.ed-status-part.is-lang')?.textContent).toContain('YAML');
    expect(bar.querySelector('.ed-status-part.is-pos')?.textContent).toContain('Col 1');
    expect(bar.querySelector('.ed-status-part.is-size')).toBeTruthy();
    expect(bar.querySelectorAll('.ed-status-part.is-more').length).toBe(4);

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

  it('validates JSON locally, formats via /api/fs/editor/check, and runs debounced YAML checks without recreating textarea', async () => {
    apiGet.mockResolvedValueOnce({
      path: '/shares/conf/app.json',
      name: 'app.json',
      content: '{"a":1}',
      size: 7,
      mtime_ns: 100,
      etag: 'etag-j1',
      eol: 'lf',
      encoding: 'utf-8',
      writable: true,
      language: 'json',
    });
    await openEditorApp({ path: '/shares/conf/app.json' });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    expect(win.querySelector('#ed-info-validation')?.textContent).toBe('Valid');

    // Introduce invalid JSON -> statusbar error pill appears, Format disabled with title, click jumps preserving textarea
    ta.value = '{\n  "a": }';
    ta.dispatchEvent(new Event('input'));
    const errPill = /** @type {HTMLButtonElement | null} */ (
      win.querySelector('#ed-statusbar [data-ed-act="jump-validation-error"]')
    );
    expect(errPill).toBeTruthy();
    const fmtBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ed-act="format-doc"]'));
    expect(fmtBtn?.disabled).toBe(true);
    expect(fmtBtn?.title).toBeTruthy();

    errPill?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('#ed-textarea')).toBe(ta);

    // Fix JSON and format in-place
    ta.value = '{"b":2,"a":1}';
    ta.dispatchEvent(new Event('input'));
    expect(win.querySelector('#ed-info-validation')?.textContent).toBe('Valid');
    apiPost.mockResolvedValueOnce({ valid: true, formatted: '{\n  "b": 2,\n  "a": 1\n}\n' });
    win.querySelector('[data-ed-act="format-doc"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledTimes(1));
    expect(apiPost).toHaveBeenCalledWith('/api/fs/editor/check', {
      content: '{"b":2,"a":1}',
      language: 'json',
      format: true,
      indent: 2,
    });
    expect(win.querySelector('#ed-textarea')).toBe(ta);
    expect(ta.value).toBe('{\n  "b": 2,\n  "a": 1\n}\n');

    // Debounced YAML check (450 ms)
    vi.useFakeTimers();
    try {
      apiGet.mockResolvedValueOnce({
        path: '/shares/conf/svc.yaml',
        name: 'svc.yaml',
        content: 'a: [1\n',
        size: 6,
        mtime_ns: 100,
        etag: 'etag-y2',
        eol: 'lf',
        encoding: 'utf-8',
        writable: true,
        language: 'yaml',
      });
      apiPost.mockResolvedValueOnce({ valid: false, error: 'expected ]', line: 1, col: 6 });
      await openEditorApp({ path: '/shares/conf/svc.yaml' });
      await vi.advanceTimersByTimeAsync(500);
      expect(apiPost).toHaveBeenLastCalledWith('/api/fs/editor/check', {
        content: 'a: [1\n',
        language: 'yaml',
        format: false,
      });
      expect(win.querySelector('#ed-statusbar [data-ed-act="jump-validation-error"]')?.textContent).toContain('Ln 1');
    } finally {
      vi.useRealTimers();
    }
  });

  it('supports Go to Line via Ctrl+G and statusbar button without recreating textarea', async () => {
    apiGet.mockResolvedValueOnce({
      path: '/shares/docs/lines.txt',
      name: 'lines.txt',
      content: 'first line\nsecond line\nthird line',
      size: 33,
      mtime_ns: 100,
      etag: 'etag-l1',
      eol: 'lf',
      encoding: 'utf-8',
      writable: true,
      language: 'plaintext',
    });
    await openEditorApp({ path: '/shares/docs/lines.txt' });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    expect(win.querySelector('.ed-shortcuts-card')?.textContent).toContain('G');

    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'g', ctrlKey: true, bubbles: true }));
    const input = /** @type {HTMLInputElement} */ (win.querySelector('#ed-path-input'));
    expect(input).toBeTruthy();
    input.value = '2:5';
    win.querySelector('#ed-path-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    expect(win.querySelector('#ed-textarea')).toBe(ta);
    expect(ta.selectionStart).toBe(15);
    expect(win.querySelector('[data-ed-act="goto-line"]')?.textContent).toContain('Ln 2, Col 5');
  });

  it('supports Diff vs. Saved with zero snapshots, Revert confirm banner, and Conflict Compare with disk', async () => {
    apiGet.mockResolvedValueOnce({
      path: '/shares/conf/settings.ini',
      name: 'settings.ini',
      content: 'A=1\nB=2\n',
      size: 8,
      mtime_ns: 100,
      etag: 'etag-s1',
      eol: 'lf',
      encoding: 'utf-8',
      writable: true,
      language: 'ini',
    });
    await openEditorApp({ path: '/shares/conf/settings.ini' });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));

    // Revert is disabled when clean with a helpful title
    const revertBtnClean = /** @type {HTMLButtonElement} */ (win.querySelector('[data-ed-act="request-revert"]'));
    expect(revertBtnClean.disabled).toBe(true);
    expect(revertBtnClean.title).toBeTruthy();

    ta.value = 'A=1\nB=99\nC=3\n';
    ta.dispatchEvent(new Event('input'));

    // Compare versions with zero snapshots still shows Last saved version + stats
    apiGet.mockResolvedValueOnce({ versions: [] });
    win.querySelector('[data-ed-act="toggle-diff"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('.ed-diff-stats')).toBeTruthy());
    expect(win.querySelector('#ed-version-select')?.textContent).toContain('Last saved version');
    expect(win.querySelector('.ed-diff-stats')?.textContent).toContain('+2');
    expect(win.querySelector('.ed-diff-stats')?.textContent).toContain('−1');
    win.querySelector('[data-ed-act="toggle-diff"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));

    // Trigger 409 conflict and click Compare with disk (preserves unsaved content)
    apiPut.mockRejectedValueOnce(new ApiError(409, 'Conflict', 'editor_conflict'));
    win.querySelector('[data-ed-act="save"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-ed-act="compare-disk"]')).toBeTruthy());

    apiGet.mockResolvedValueOnce({
      path: '/shares/conf/settings.ini',
      name: 'settings.ini',
      content: 'A=disk\nB=2\n',
      size: 11,
      mtime_ns: 200,
      etag: 'etag-disk',
      eol: 'lf',
      encoding: 'utf-8',
      writable: true,
      language: 'ini',
    });
    win.querySelector('[data-ed-act="compare-disk"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('.ed-diff-body')?.textContent).toContain('A=disk'));
    win.querySelector('[data-ed-act="toggle-diff"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const taAfterDiff = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    expect(taAfterDiff.value).toBe('A=1\nB=99\nC=3\n');

    // Revert with inline confirm banner restores saved content without recreating textarea
    win.querySelector('[data-ed-act="request-revert"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('[data-ed-act="confirm-revert"]')).toBeTruthy();
    win.querySelector('[data-ed-act="confirm-revert"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('#ed-textarea')).toBe(taAfterDiff);
    expect(taAfterDiff.value).toBe('A=1\nB=2\n');
    expect(win.querySelector('.ed-state-pill.is-saved')).toBeTruthy();
  });

  it('supports Regex & Whole-Word Find/Replace, selection prefill, and Enter cycling preserving textarea', async () => {
    await openEditorApp({ newFile: true });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    ta.value = 'item1=10 item2=20 item10=30';
    ta.dispatchEvent(new Event('input'));
    ta.setSelectionRange(0, 5);

    // Ctrl+F prefills single-line selection
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'f', ctrlKey: true, bubbles: true }));
    const findIn = /** @type {HTMLInputElement} */ (win.querySelector('#ed-find-input'));
    expect(findIn.value).toBe('item1');
    expect(win.querySelector('#ed-textarea')).toBe(ta);

    // Whole-word toggle matches only 'item1' and not 'item10'
    win.querySelector('[data-ed-act="find-word"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('#ed-find-count')?.textContent).toContain('1 of 1');
    win.querySelector('[data-ed-act="find-word"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));

    // Regex mode with invalid pattern disables buttons with title
    win.querySelector('[data-ed-act="find-regex"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const findIn2 = /** @type {HTMLInputElement} */ (win.querySelector('#ed-find-input'));
    findIn2.value = '[broken';
    findIn2.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => expect(findIn2.classList.contains('is-error')).toBe(true));
    const nextBtn = /** @type {HTMLButtonElement} */ (win.querySelector('[data-ed-act="find-next"]'));
    expect(nextBtn.disabled).toBe(true);
    expect(nextBtn.title).toBeTruthy();

    // Valid regex + $1 capture replacement via Enter in #ed-replace-input
    findIn2.value = '(item\\d+)=([0-9]+)';
    findIn2.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('#ed-find-count')?.textContent).toContain('1 of 3'));
    findIn2.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    expect(win.querySelector('#ed-find-count')?.textContent).toContain('2 of 3');

    const replIn = /** @type {HTMLInputElement} */ (win.querySelector('#ed-replace-input'));
    replIn.value = '$1:$2';
    replIn.dispatchEvent(new Event('input', { bubbles: true }));
    replIn.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    expect(win.querySelector('#ed-textarea')).toBe(ta);
    expect(ta.value).toBe('item1=10 item2:20 item10=30');
  });

  it('supports encoding selector & reopen (including read-only reopen) and language/indent/size prefs per user', async () => {
    apiGet.mockResolvedValueOnce({
      path: '/shares/docs/legacy.txt',
      name: 'legacy.txt',
      content: 'café',
      size: 4,
      mtime_ns: 100,
      etag: 'etag-ro',
      eol: 'lf',
      encoding: 'cp1252',
      writable: false,
      language: 'plaintext',
    });
    await openEditorApp({ path: '/shares/docs/legacy.txt' });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    expect(win.querySelector('#ed-statusbar')?.textContent).toContain('Windows-1252');

    // On read-only file: changing #ed-encoding-select does NOT mark dirty, and Reopen calls API with ?encoding=
    const encSel = /** @type {HTMLSelectElement} */ (win.querySelector('#ed-encoding-select'));
    encSel.value = 'iso-8859-1';
    encSel.dispatchEvent(new Event('change', { bubbles: true }));
    expect(win.querySelector('.ed-state-pill.is-ro')).toBeTruthy();

    apiGet.mockResolvedValueOnce({
      path: '/shares/docs/legacy.txt',
      name: 'legacy.txt',
      content: 'café-latin1',
      size: 11,
      mtime_ns: 100,
      etag: 'etag-ro',
      eol: 'lf',
      encoding: 'iso-8859-1',
      writable: false,
      language: 'plaintext',
    });
    win.querySelector('[data-ed-act="reopen-encoding"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledTimes(2));
    expect(apiGet.mock.calls[1][0]).toContain('encoding=iso-8859-1');

    // Language override toggles Markdown preview button without recreating #ed-textarea
    const ta2 = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    const langSel = /** @type {HTMLSelectElement} */ (win.querySelector('#ed-lang-select'));
    langSel.value = 'markdown';
    langSel.dispatchEvent(new Event('change', { bubbles: true }));
    expect(win.querySelector('#ed-textarea')).toBe(ta2);
    expect(win.querySelector('[data-ed-act="cycle-preview"]')).toBeTruthy();

    // Indent & text size prefs update data attributes in place and persist per-user
    const ws = /** @type {HTMLElement} */ (win.querySelector('#ed-workspace'));
    const indSel = /** @type {HTMLSelectElement} */ (win.querySelector('#ed-indent-select'));
    indSel.value = 'spaces-4';
    indSel.dispatchEvent(new Event('change', { bubbles: true }));
    const sizeSel = /** @type {HTMLSelectElement} */ (win.querySelector('#ed-size-select'));
    sizeSel.value = 'lg';
    sizeSel.dispatchEvent(new Event('change', { bubbles: true }));

    expect(win.querySelector('#ed-textarea')).toBe(ta2);
    expect(ws.getAttribute('data-tab-size')).toBe('4');
    expect(ws.getAttribute('data-ed-size')).toBe('lg');
    expect(window.localStorage.getItem('kiboto_editor_prefs_v1:sam')).toContain('spaces-4');

    // Switching user resets prefs to that user's defaults (no leakage)
    currentUserMock.mockReturnValue({ username: 'alex' });
    KibotoEventBus.emit('session:user', { username: 'alex' });
    expect(ws.getAttribute('data-tab-size')).toBe('2');
    expect(ws.getAttribute('data-ed-size')).toBe('md');

    // Accessibility check with all new controls present
    const a11yUpgraded = await axe.run(win, { rules: { 'color-contrast': { enabled: false } } });
    expect(a11yUpgraded.violations).toEqual([]);
  });

  it('handles writable encoding save, Tab/Shift+Tab multi-line indent, Enter auto-indent, and statusbar indent cycle', async () => {
    apiGet.mockResolvedValueOnce({
      path: '/shares/conf/deploy.yaml',
      name: 'deploy.yaml',
      content: 'services:',
      size: 9,
      mtime_ns: 100,
      etag: 'etag-d1',
      eol: 'lf',
      encoding: 'utf-8',
      writable: true,
      language: 'yaml',
    });
    await openEditorApp({ path: '/shares/conf/deploy.yaml' });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));

    // Enter after ':' in YAML auto-indents by 2 spaces
    ta.setSelectionRange(9, 9);
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
    expect(ta.value).toBe('services:\n  ');

    // Multi-line Tab & Shift+Tab block indent
    ta.value = 'one\ntwo';
    ta.dispatchEvent(new Event('input'));
    ta.setSelectionRange(0, 7);
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }));
    expect(ta.value).toBe('  one\n  two');
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true }));
    expect(ta.value).toBe('one\ntwo');

    // Statusbar indent cycle button updates data-tab-size without recreating textarea
    const ws = /** @type {HTMLElement} */ (win.querySelector('#ed-workspace'));
    win.querySelector('[data-ed-act="cycle-indent"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(ws.getAttribute('data-tab-size')).toBe('4');
    expect(win.querySelector('[data-ed-act="cycle-indent"]')?.textContent).toBe('Spaces: 4');
    win.querySelector('[data-ed-act="cycle-indent"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(win.querySelector('[data-ed-act="cycle-indent"]')?.textContent).toBe('Tabs');
    expect(win.querySelector('#ed-textarea')).toBe(ta);

    // Writable encoding change marks dirty and sends chosen encoding on Save
    const encSel = /** @type {HTMLSelectElement} */ (win.querySelector('#ed-encoding-select'));
    encSel.value = 'utf-8-sig';
    encSel.dispatchEvent(new Event('change', { bubbles: true }));
    expect(win.querySelector('.ed-state-pill.is-dirty')).toBeTruthy();

    apiPut.mockResolvedValueOnce({
      status: 'ok',
      path: '/shares/conf/deploy.yaml',
      name: 'deploy.yaml',
      size: 10,
      mtime_ns: 200,
      etag: 'etag-d2',
      eol: 'lf',
      encoding: 'utf-8-sig',
      language: 'yaml',
    });
    win.querySelector('[data-ed-act="save"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledTimes(1));
    expect(apiPut.mock.calls[0][1].encoding).toBe('utf-8-sig');
    expect(win.querySelector('#ed-statusbar')?.textContent).toContain('UTF-8 BOM');
  });

  it('clears error pill on language switch, handles literal $/self-match replace, guards format race, Ctrl+H RO, and localStorage SecurityError', async () => {
    // Ctrl+F with no open tab is safely ignored
    await openEditorApp();
    const emptyWin = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    emptyWin.dispatchEvent(new KeyboardEvent('keydown', { key: 'f', ctrlKey: true, bubbles: true }));
    expect(emptyWin.querySelector('#ed-find-input')).toBeNull();

    // Open invalid JSON, switch language to plaintext -> error pill disappears immediately
    apiGet.mockResolvedValueOnce({
      path: '/shares/conf/bad.json',
      name: 'bad.json',
      content: '{"a": }',
      size: 7,
      mtime_ns: 100,
      etag: 'etag-b1',
      eol: 'lf',
      encoding: 'utf-8',
      writable: true,
      language: 'json',
    });
    await openEditorApp({ path: '/shares/conf/bad.json' });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    expect(win.querySelector('#ed-statusbar [data-ed-act="jump-validation-error"]')).toBeTruthy();

    const langSel = /** @type {HTMLSelectElement} */ (win.querySelector('#ed-lang-select'));
    langSel.value = 'plaintext';
    langSel.dispatchEvent(new Event('change', { bubbles: true }));
    expect(win.querySelector('#ed-statusbar [data-ed-act="jump-validation-error"]')).toBeNull();

    // Saving preserves manual language override when path is unchanged
    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    ta.value = 'foo foo';
    ta.dispatchEvent(new Event('input'));
    apiPut.mockResolvedValueOnce({
      status: 'ok',
      path: '/shares/conf/bad.json',
      name: 'bad.json',
      size: 7,
      mtime_ns: 200,
      etag: 'etag-b2',
      eol: 'lf',
      encoding: 'utf-8',
      language: 'json',
    });
    win.querySelector('[data-ed-act="save"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledTimes(1));
    expect(/** @type {HTMLSelectElement} */ (win.querySelector('#ed-lang-select')).value).toBe('plaintext');

    // Literal $&/$1 replacement when regex is OFF + advance past self-matching replacement
    win.querySelector('[data-ed-act="toggle-find"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const findIn = /** @type {HTMLInputElement} */ (win.querySelector('#ed-find-input'));
    const replIn = /** @type {HTMLInputElement} */ (win.querySelector('#ed-replace-input'));
    findIn.value = 'foo';
    findIn.dispatchEvent(new Event('input', { bubbles: true }));
    replIn.value = 'foo$&1';
    replIn.dispatchEvent(new Event('input', { bubbles: true }));
    win.querySelector('[data-ed-act="replace-one"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(/** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea')).value).toBe('foo$&1 foo');
    // Second replace advances to the second 'foo', not re-matching the first 'foo$&1'
    win.querySelector('[data-ed-act="replace-one"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(/** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea')).value).toBe('foo$&1 foo$&1');

    // formatActiveTab async race: switching tabs while format is in-flight must NOT overwrite the new active tab
    apiGet.mockResolvedValueOnce({
      path: '/shares/conf/race.json',
      name: 'race.json',
      content: '{"x":1}',
      size: 7,
      mtime_ns: 100,
      etag: 'etag-r1',
      eol: 'lf',
      encoding: 'utf-8',
      writable: true,
      language: 'json',
    });
    await openEditorApp({ path: '/shares/conf/race.json' });
    /** @type {(v: any) => void} */
    let resolveFormat = () => {};
    apiPost.mockImplementationOnce(
      () =>
        new Promise((r) => {
          resolveFormat = r;
        })
    );
    win.querySelector('[data-ed-act="format-doc"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    // Switch to another tab before format resolves
    win.querySelector('[data-ed-act="new-tab"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const newTa = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    newTa.value = 'keep-me';
    newTa.dispatchEvent(new Event('input'));
    resolveFormat({ valid: true, formatted: '{\n  "x": 1\n}\n' });
    await Promise.resolve();
    await Promise.resolve();
    expect(/** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea')).value).toBe('keep-me');

    // Read-only Ctrl+H focuses #ed-find-input (not disabled #ed-replace-input)
    apiGet.mockResolvedValueOnce({
      path: '/shares/conf/ro.txt',
      name: 'ro.txt',
      content: 'readonly',
      size: 8,
      mtime_ns: 100,
      etag: 'etag-ro2',
      eol: 'lf',
      encoding: 'utf-8',
      writable: false,
      language: 'plaintext',
    });
    await openEditorApp({ path: '/shares/conf/ro.txt' });
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'h', ctrlKey: true, bubbles: true }));
    expect(document.activeElement?.id).toBe('ed-find-input');

    // localStorage SecurityError must never crash wrap/indent changes
    const spySet = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('Blocked', 'SecurityError');
    });
    try {
      expect(() =>
        win.querySelector('[data-ed-act="toggle-wrap"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      ).not.toThrow();
    } finally {
      spySet.mockRestore();
    }
  });

  it('surfaces Diff button when dirty, supports YAML format, JSONC validation, admin Terminal launch, draft cleanup, and Save As dedupe', async () => {
    currentUserMock.mockReturnValue({ id: 'u1', username: 'admin', role_id: 'admin', scopes: ['*'] });
    const emitSpy = vi.spyOn(KibotoEventBus, 'emit');
    try {
      apiGet.mockResolvedValueOnce({
        path: '/shares/conf/app.jsonc',
        name: 'app.jsonc',
        content: '// comment\n{"a": 1}\n',
        size: 20,
        mtime_ns: 100,
        etag: 'e-jc',
        eol: 'lf',
        encoding: 'utf-8',
        writable: true,
        language: 'jsonc',
      });
      await openEditorApp({ path: '/shares/conf/app.jsonc' });
      const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
      expect(win.querySelector('#ed-info-validation')?.textContent).toBe('Valid');
      // Clean tab has no header Diff button; admin sees Open folder in Terminal button
      expect(win.querySelector('#ed-header-actions [data-ed-act="toggle-diff"]')).toBeNull();
      const termBtn = win.querySelector('[data-ed-act="open-folder-terminal"]');
      expect(termBtn).toBeTruthy();
      termBtn?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(emitSpy).toHaveBeenCalledWith('app:open', {
        id: 'terminal',
        arg: { host: true, cwd: '/shares/conf' },
      });

      // Dirty tab shows Diff button beside Save; replaceCurrent/replaceAll write draft; closeTab/reloadTab clear draft
      const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
      ta.value = '// comment\n{"a": 2}\n';
      ta.selectionStart = 5;
      ta.scrollTop = 42;
      ta.dispatchEvent(new Event('input'));
      expect(win.querySelector('#ed-header-actions [data-ed-act="toggle-diff"]')).toBeTruthy();

      // Open a second YAML tab -> departing tab's cursor/scroll preserved; YAML tab has Format button
      apiGet.mockResolvedValueOnce({
        path: '/shares/conf/deploy.yaml',
        name: 'deploy.yaml',
        content: 'a: 1\n',
        size: 5,
        mtime_ns: 100,
        etag: 'e-y',
        eol: 'lf',
        encoding: 'utf-8',
        writable: true,
        language: 'yaml',
      });
      await openEditorApp({ path: '/shares/conf/deploy.yaml' });
      expect(win.querySelector('[data-ed-act="format-doc"]')).toBeTruthy();

      // Reload clears draft for app.jsonc
      const tabs = win.querySelectorAll('[data-ed-tab]');
      tabs[0]?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      apiGet.mockResolvedValueOnce({
        path: '/shares/conf/app.jsonc',
        name: 'app.jsonc',
        content: '// comment\n{"a": 1}\n',
        size: 20,
        mtime_ns: 200,
        etag: 'e-jc2',
        eol: 'lf',
        encoding: 'utf-8',
        writable: true,
        language: 'jsonc',
      });
      win.querySelector('[data-ed-act="reload"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      await vi.waitFor(() =>
        expect(window.sessionStorage.getItem('kiboto:editor:draft:admin:/shares/conf/app.jsonc')).toBeNull()
      );

      // Save As overwriting another open tab's path dedupes the duplicate tab
      apiPut.mockResolvedValueOnce({
        status: 'ok',
        path: '/shares/conf/deploy.yaml',
        name: 'deploy.yaml',
        size: 20,
        mtime_ns: 300,
        etag: 'e-y2',
        eol: 'lf',
        encoding: 'utf-8',
        language: 'yaml',
      });
      win.querySelector('[data-ed-act="save-as"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      const pathInput = /** @type {HTMLInputElement} */ (win.querySelector('#ed-path-input'));
      pathInput.value = '/shares/conf/deploy.yaml';
      win.querySelector('#ed-path-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      await vi.waitFor(() => expect(win.querySelectorAll('[data-ed-tab]').length).toBe(1));

      // Non-admin user does not see Open folder in Terminal button
      currentUserMock.mockReturnValue({ id: 'u2', username: 'guest', role_id: 'share_user', scopes: ['shares:read'] });
      apiGet.mockResolvedValueOnce({
        path: '/shares/conf/readme.txt',
        name: 'readme.txt',
        content: 'hi',
        size: 2,
        mtime_ns: 100,
        etag: 'e-r',
        eol: 'lf',
        encoding: 'utf-8',
        writable: false,
        language: 'plaintext',
      });
      await openEditorApp({ path: '/shares/conf/readme.txt' });
      expect(win.querySelector('[data-ed-act="open-folder-terminal"]')).toBeNull();
    } finally {
      emitSpy.mockRestore();
      currentUserMock.mockReturnValue({ username: 'alice' });
    }
  });

  it('supports developer shortcuts, auto-pair, Ctrl+P Quick Open, and Ask Kib to fix on validation errors', async () => {
    apiGet.mockImplementation(async (url) => {
      if (url.startsWith('/api/fs/editor/read?')) {
        return {
          path: '/shares/conf/broken.json',
          name: 'broken.json',
          content: '{\n  "a": 1\n  "b": 2\n}',
          size: 22,
          mtime_ns: 100,
          etag: 'e-b',
          eol: 'lf',
          encoding: 'utf-8',
          writable: true,
          language: 'json',
        };
      }
      if (url.startsWith('/api/browse?')) {
        return {
          files: [{ name: 'sibling.yaml', path: '/shares/conf/sibling.yaml', is_dir: false }],
        };
      }
      return {};
    });

    await openEditorApp({ path: '/shares/conf/broken.json' });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // Validation banner offers "Ask Kib to fix"
    const askKibSpy = vi.fn();
    window.askKibAbout = askKibSpy;
    try {
      await vi.waitFor(() => expect(win.querySelector('[data-ed-act="ask-kib-fix"]')).toBeTruthy());
      /** @type {HTMLElement} */ (win.querySelector('[data-ed-act="ask-kib-fix"]')).click();
      expect(askKibSpy).toHaveBeenCalledWith(
        '/shares/conf/broken.json',
        'broken.json',
        expect.stringContaining('broken.json')
      );
    } finally {
      delete window.askKibAbout;
    }

    // Developer shortcuts on #ed-textarea
    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    ta.value = 'alpha\nbeta';
    ta.selectionStart = 6;
    ta.selectionEnd = 10;
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', altKey: true, bubbles: true }));
    expect(ta.value).toBe('beta\nalpha');

    ta.selectionStart = 0;
    ta.selectionEnd = 0;
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: '/', ctrlKey: true, bubbles: true }));
    expect(ta.value).toBe('# beta\nalpha');

    ta.selectionStart = 0;
    ta.selectionEnd = 0;
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'K', ctrlKey: true, shiftKey: true, bubbles: true }));
    expect(ta.value).toBe('alpha');

    // Auto-pair quotes
    ta.selectionStart = 5;
    ta.selectionEnd = 5;
    ta.value = 'x = ';
    ta.selectionStart = 4;
    ta.selectionEnd = 4;
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: '"', bubbles: true }));
    expect(ta.value).toBe('x = ""');

    // Ctrl+P Quick Open lists sibling files and closes on Escape
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'p', ctrlKey: true, bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('.ed-qo-list')?.textContent).toContain('sibling.yaml'));
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(win.querySelector('.ed-qo-dialog')).toBeNull();
  });

  it('uses minimal-diff execCommand insertText when available and resets Quick Open state on close', async () => {
    apiGet.mockImplementation(async (url) => {
      if (url.startsWith('/api/fs/editor/read?')) {
        return {
          path: '/shares/conf/app.py',
          name: 'app.py',
          content: 'x = 1',
          size: 5,
          mtime_ns: 100,
          etag: 'e-py',
          eol: 'lf',
          encoding: 'utf-8',
          writable: true,
          language: 'python',
        };
      }
      if (url.startsWith('/api/browse?')) {
        return { files: [{ name: 'other.py', path: '/shares/conf/other.py', is_dir: false }] };
      }
      return {};
    });
    await openEditorApp({ path: '/shares/conf/app.py' });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const ta = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ed-textarea'));
    const origExec = document.execCommand;
    const execSpy = vi.fn((cmd, _ui, text) => {
      if (cmd !== 'insertText') return false;
      ta.value = `${ta.value.slice(0, ta.selectionStart)}${text}${ta.value.slice(ta.selectionEnd)}`;
      return true;
    });
    document.execCommand = execSpy;
    try {
      ta.selectionStart = 0;
      ta.selectionEnd = 0;
      ta.dispatchEvent(new KeyboardEvent('keydown', { key: '/', ctrlKey: true, bubbles: true }));
      expect(execSpy).toHaveBeenCalledWith('insertText', false, '# ');
      expect(ta.value).toBe('# x = 1');
    } finally {
      document.execCommand = origExec;
    }

    // Open Quick Open, close editor, reopen -> Quick Open must not remain open
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'p', ctrlKey: true, bubbles: true }));
    expect(win.querySelector('.ed-qo-dialog')).toBeTruthy();
    closeEditorApp(true);
    await openEditorApp({ path: '/shares/conf/app.py' });
    const win2 = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    expect(win2.querySelector('.ed-qo-dialog')).toBeNull();
  });
});
