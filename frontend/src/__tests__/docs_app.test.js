/**
 * Unit + accessibility tests for the Wave 3 native Docs office suite app.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { apiGet, apiPost, apiPut, showToast, showDangerConfirm, signedUrl, canOpen, currentUser } = vi.hoisted(() => ({
  apiGet: vi.fn(),
  apiPost: vi.fn(),
  apiPut: vi.fn(),
  showToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  signedUrl: vi.fn((u) => `${u}${u.includes('?') ? '&' : '?'}kv=sig`),
  canOpen: vi.fn(() => true),
  currentUser: vi.fn(() => ({ role_id: 'share_user', username: 'alice' })),
}));

const { applyWindowSnap, restoreWindowSnap, bringToFront, makeDraggable } = vi.hoisted(() => ({
  applyWindowSnap: vi.fn((win) => {
    win.dataset.snapped = 'maximize';
  }),
  restoreWindowSnap: vi.fn((win) => {
    delete win.dataset.snapped;
  }),
  bringToFront: vi.fn(),
  makeDraggable: vi.fn(),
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
    api: { get: apiGet, post: apiPost, put: apiPut },
  };
});

vi.mock('../toast.js', () => ({ showToast, showDangerConfirm }));
vi.mock('../signed-url.js', () => ({ SHORT_URL_SECS: 600, signedUrl }));
vi.mock('../route-access.js', () => ({ canOpen, currentUser }));
vi.mock('../i18n.js', () => ({
  getLanguage: () => 'en',
  loadTexts: vi.fn(() => Promise.resolve()),
  t: (_key, fallback, params = {}) =>
    String(fallback || _key).replace(/\{(\w+)(?:,\s*plural,[^}]+)?\}/g, (_m, k) =>
      params[k] !== undefined ? String(params[k]) : ''
    ),
}));
vi.mock('../components/dock.js', () => ({
  applyWindowSnap,
  restoreWindowSnap,
  bringToFront,
  makeDraggable,
}));

import { ApiError } from '../api.js';
import {
  WIN_ID,
  _resetDocsForTesting,
  closeDocsApp,
  isSupportedDocName,
  openDocsApp,
  renderDocMarkdown,
  splitDeckSlides,
} from '../components/docs-app/docs-app.js';
import {
  colIndexToLetter,
  evaluateCell,
  evaluateSheet,
  letterToColIndex,
  parseCellRef,
} from '../components/docs-app/sheet-formula.js';

describe('sheet-formula engine', () => {
  it('contains zero eval or new Function calls in source', () => {
    const rawSrc = readFileSync(resolve(__dirname, '../components/docs-app/sheet-formula.js'), 'utf8');
    const codeOnly = rawSrc.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
    expect(codeOnly).not.toMatch(/\beval\s*\(/);
    expect(codeOnly).not.toMatch(/\bnew\s+Function\b/);
  });

  it('converts column indices and parses cell references', () => {
    expect(colIndexToLetter(0)).toBe('A');
    expect(colIndexToLetter(25)).toBe('Z');
    expect(colIndexToLetter(26)).toBe('AA');
    expect(letterToColIndex('A')).toBe(0);
    expect(letterToColIndex('AA')).toBe(26);
    expect(parseCellRef('$B$3')).toEqual({ row: 2, col: 1 });
    expect(parseCellRef('bad')).toBeNull();
  });

  it('evaluates SUM, AVG, MIN, MAX, COUNT, IF, ROUND, ABS and arithmetic with precedence', () => {
    const rows = [
      ['10', '20', '=SUM(A1:B1)', '=AVG(A1:B1)'],
      ['30', '40', '=MIN(A1:B2)', '=MAX(A1:B2)'],
      ['=COUNT(A1:B2)', '=IF(C1>=30, "High", "Low")', '=(A1+B1)*2 - 5', '=ROUND(ABS(-3.14159), 2)'],
      ['=10/0', '=UNKNOWN(1)', '=A1+', 'hello'],
    ];
    const res = evaluateSheet(rows);
    expect(res[0][2].display).toBe('30');
    expect(res[0][3].display).toBe('15');
    expect(res[1][2].display).toBe('10');
    expect(res[1][3].display).toBe('40');
    expect(res[2][0].display).toBe('4');
    expect(res[2][1].display).toBe('High');
    expect(res[2][2].display).toBe('55');
    expect(res[2][3].display).toBe('3.14');
    expect(res[3][0].display).toBe('#DIV/0!');
    expect(res[3][1].display).toBe('#NAME?');
    expect(res[3][2].display).toBe('#ERROR!');
    expect(res[3][3].display).toBe('hello');
  });

  it('guards against direct and indirect circular references with #CYCLE!', () => {
    const rows = [
      ['=A1', '=C1+1', '=B1+1'],
      ['=SUM(A2:B2)', '5', ''],
    ];
    const direct = evaluateCell(rows, 0, 0);
    expect(direct.display).toBe('#CYCLE!');
    expect(direct.error).toBe('#CYCLE!');

    const indirect = evaluateCell(rows, 0, 1);
    expect(indirect.display).toBe('#CYCLE!');

    const rangeSelf = evaluateCell(rows, 1, 0);
    expect(rangeSelf.display).toBe('#CYCLE!');
  });

  it('handles large numbers, short-circuit IF avoiding #DIV/0!, and deep nesting caps', () => {
    const rows = [
      ['10', '0', '=IF(B1=0, 0, A1/B1)', '=IF(B1=0, 1000000*2, A1/B1)'],
      ['1234567.89', '=A2+0.11', `${'('.repeat(80)}1${')'.repeat(80)}`, `=${'-'.repeat(80)}1`],
    ];
    const res = evaluateSheet(rows);
    expect(res[0][2].display).toBe('0');
    expect(res[0][3].display).toBe('2000000');
    expect(res[1][1].display).toBe('1234568');
    expect(evaluateCell([['=' + '('.repeat(80) + '1' + ')'.repeat(80)]], 0, 0).display).toBe('#ERROR!');
    expect(res[1][3].display).toBe('#ERROR!');
  });
});

describe('docs-app markdown and slide helpers', () => {
  it('renders headings, tables, callouts, and escapes XSS safely', () => {
    const md = [
      '# Title <script>alert(1)</script>',
      '',
      '> [!NOTE]',
      '> Important **bold** and *italic* with [bad](javascript:alert(1)) and [ok](https://example.org)',
      '',
      '| A | B |',
      '| --- | --- |',
      '| 1 | 2 |',
    ].join('\n');
    const htmlOut = renderDocMarkdown(md);
    expect(htmlOut).not.toContain('<script>');
    expect(htmlOut).toContain('&lt;script&gt;');
    expect(htmlOut).not.toContain('javascript:');
    expect(htmlOut).toContain('href="https://example.org"');
    expect(htmlOut).toContain('class="docapp-callout"');
    expect(htmlOut).toContain('<table>');
  });

  it('splits slides while preserving fenced code blocks containing ---', () => {
    const slides = splitDeckSlides('# One\n\n```yaml\n---\na: 1\n```\n\n---\n\n# Two');
    expect(slides).toHaveLength(2);
    expect(slides[0]).toContain('a: 1');
    expect(slides[1]).toContain('# Two');
    expect(isSupportedDocName('notes.kdoc.md')).toBe(true);
    expect(isSupportedDocName('photo.jpg')).toBe(false);
  });
});

describe('docs-app UI modes and accessibility', () => {
  /** @type {any} */
  let dockMock;

  beforeEach(() => {
    document.body.innerHTML = '';
    _resetDocsForTesting();
    apiGet.mockReset();
    apiPost.mockReset();
    apiPut.mockReset();
    showToast.mockReset();
    showDangerConfirm.mockReset();
    signedUrl.mockClear();
    canOpen.mockReturnValue(true);
    currentUser.mockReturnValue({ role_id: 'share_user', username: 'alice' });
    applyWindowSnap.mockClear();
    restoreWindowSnap.mockClear();
    dockMock = {
      windows: {},
      register: vi.fn((id, el, icon, title) => {
        dockMock.windows[id] = { id, el, icon, title, onClose: null };
      }),
      restore: vi.fn(),
      minimize: vi.fn(),
      unregister: vi.fn((id) => {
        delete dockMock.windows[id];
      }),
    };
    window.DockManager = dockMock;
    globalThis.URL.createObjectURL = vi.fn(() => 'blob:mock');
    globalThis.URL.revokeObjectURL = vi.fn();
  });

  afterEach(() => {
    _resetDocsForTesting();
    delete window.DockManager;
  });

  it('blocks guests via canOpen guard', async () => {
    canOpen.mockReturnValue(false);
    await openDocsApp();
    expect(document.getElementById(WIN_ID)).toBeNull();
    expect(apiGet).not.toHaveBeenCalled();
  });

  it('renders Home Hub with recent docs, engine pill, Files picker, and 0 axe violations', async () => {
    apiGet.mockImplementation((url) => {
      if (url === '/api/docs/recent') {
        return Promise.resolve({
          items: [
            { path: '/share/Plan.kdoc.md', name: 'Plan.kdoc.md', kind: 'doc', size: 420, updated_at: 1700000000 },
          ],
        });
      }
      if (url === '/api/docs/engine') {
        return Promise.resolve({
          installed: true,
          running: true,
          engine: 'collabora',
          label: 'Collabora Online',
          container_name: 'collabora',
          app_center_id: 'office-suite',
          supported_heavy_formats: ['.docx', '.xlsx', '.pptx'],
        });
      }
      return Promise.resolve({});
    });

    await openDocsApp();
    const win = document.getElementById(WIN_ID);
    expect(win).not.toBeNull();
    expect(win.textContent).toContain('Plan.kdoc.md');
    expect(win.textContent).toContain('Collabora Online');
    expect(dockMock.register).toHaveBeenCalledWith('docs', win, '#i-docs', 'Docs', false);

    // Toggle maximize via real snap helpers
    win.querySelector('[data-docapp-win="max"]').click();
    expect(applyWindowSnap).toHaveBeenCalledWith(win, 'maximize', 'docs');
    win.querySelector('[data-docapp-win="max"]').click();
    expect(restoreWindowSnap).toHaveBeenCalledWith(win, 'docs');

    const results = await axe.run(win);
    expect(results.violations).toEqual([]);
  });

  it('supports Document editing, formatting, save, 409 conflict, earlier versions, and 0 axe violations', async () => {
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/docs/open')) {
        return Promise.resolve({
          path: '/share/Notes.kdoc.md',
          name: 'Notes.kdoc.md',
          kind: 'doc',
          content: '# Hello\n\nInitial paragraph.',
          size: 27,
          mtime_ns: 100,
          etag: '100:27',
          writable: true,
          versions_count: 1,
          sheet: null,
          slides: null,
        });
      }
      if (url.startsWith('/api/fs/versions')) {
        return Promise.resolve({
          versions: [{ id: 'zfs:snap1', label: 'Yesterday', created: 1700000000, size: 25 }],
        });
      }
      return Promise.resolve({});
    });

    await openDocsApp({ path: '/share/Notes.kdoc.md' });
    const win = document.getElementById(WIN_ID);
    expect(win.querySelector('#docapp-doc-textarea').value).toContain('# Hello');

    // Apply formatting button
    win.querySelector('[data-docapp-fmt="bold"]').click();
    expect(win.querySelector('#docapp-doc-textarea').value).toContain('**bold text**');

    // Check earlier versions drawer uses signedUrl
    win.querySelector('[data-docapp-act="toggle-versions"]').click();
    await vi.waitFor(() => expect(win.textContent).toContain('Yesterday'));
    expect(signedUrl).toHaveBeenCalled();

    // Conflict 409 displays banner
    apiPut.mockRejectedValueOnce(new ApiError(409, 'Changed on disk', 'docs_conflict'));
    win.querySelector('[data-docapp-act="save"]').click();
    await vi.waitFor(() => expect(win.querySelector('[data-docapp-act="force-save"]')).not.toBeNull());

    // Dirty close prompts showDangerConfirm with callback
    closeDocsApp();
    expect(showDangerConfirm).toHaveBeenCalledTimes(1);

    const results = await axe.run(win);
    expect(results.violations).toEqual([]);
  });

  it('supports Spreadsheet formula evaluation, row/col ops, CSV export, and 0 axe violations', async () => {
    apiGet.mockResolvedValueOnce({
      path: '/share/Budget.ksheet.json',
      name: 'Budget.ksheet.json',
      kind: 'sheet',
      content: '{}',
      size: 64,
      mtime_ns: 200,
      etag: '200:64',
      writable: true,
      versions_count: 0,
      sheet: {
        format: 'ksheet',
        delimiter: ',',
        rows: [
          ['Item', 'Amount', 'Status'],
          ['Rent', '1200', '=IF(B2>1000, "High", "OK")'],
          ['Total', '=SUM(B2:B2)', '=AVG(B2:B2)'],
        ],
      },
      slides: null,
    });
    apiPost.mockResolvedValueOnce({
      filename: 'Budget.csv',
      csv: 'Item,Amount,Status\nRent,1200,High\nTotal,1200,1200\n',
      row_count: 3,
      col_count: 3,
    });

    await openDocsApp({ path: '/share/Budget.ksheet.json' });
    const win = document.getElementById(WIN_ID);
    expect(win.textContent).toContain('High');
    expect(win.textContent).toContain('1200');

    // Add row and export CSV
    win.querySelector('[data-docapp-sheet="add-row"]').click();
    expect(win.querySelectorAll('tbody tr')).toHaveLength(4);

    win.querySelector('[data-docapp-act="export-csv"]').click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/docs/export-csv', expect.any(Object)));

    const results = await axe.run(win);
    expect(results.violations).toEqual([]);
  });

  it('supports Presentation slide navigation, add slide, Presenter View keyboard nav, and 0 axe violations', async () => {
    apiGet.mockResolvedValueOnce({
      path: '/share/Pitch.kdeck.md',
      name: 'Pitch.kdeck.md',
      kind: 'deck',
      content: '# Intro\n\n---\n\n# Details',
      size: 28,
      mtime_ns: 300,
      etag: '300:28',
      writable: true,
      versions_count: 0,
      sheet: null,
      slides: ['# Intro', '# Details'],
    });

    await openDocsApp({ path: '/share/Pitch.kdeck.md' });
    const win = document.getElementById(WIN_ID);
    expect(win.querySelectorAll('.docapp-slide-thumb')).toHaveLength(2);

    // Add a slide -> 3 slides
    win.querySelector('[data-docapp-deck="add"]').click();
    expect(win.querySelectorAll('.docapp-slide-thumb')).toHaveLength(3);

    // Enter Presenter View and navigate via ArrowRight / ArrowLeft / Escape
    win.querySelector('[data-docapp-deck="present"]').click();
    expect(win.querySelector('#docapp-presenter')).not.toBeNull();
    expect(win.querySelector('#docapp-pres-counter').textContent).toContain('2');

    const resultsPresenter = await axe.run(win);
    expect(resultsPresenter.violations).toEqual([]);

    const pres1 = win.querySelector('#docapp-presenter');
    expect(document.activeElement).toBe(pres1);
    pres1.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(win.querySelector('#docapp-pres-counter').textContent).toContain('3');

    const pres2 = win.querySelector('#docapp-presenter');
    expect(document.activeElement).toBe(pres2);
    pres2.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    expect(win.querySelector('#docapp-pres-counter').textContent).toContain('2');

    const pres = win.querySelector('#docapp-presenter');
    expect(document.activeElement).toBe(pres);
    pres.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(win.querySelector('#docapp-presenter')).toBeNull();
    expect(document.activeElement).toBe(win.querySelector('[data-docapp-deck="present"]'));
  });

  it('blocks null currentUser and uses real /api/fs/roots + /api/browse shapes without waking disks', async () => {
    currentUser.mockReturnValueOnce(null);
    await openDocsApp();
    expect(document.getElementById(WIN_ID)).toBeNull();

    apiGet.mockImplementation((url) => {
      if (url === '/api/docs/recent') return Promise.resolve({ items: [] });
      if (url === '/api/docs/engine') return Promise.resolve({ installed: false, running: false, engine: null });
      if (url === '/api/fs/roots') {
        return Promise.resolve({
          home: { name: 'My Folder', path: '/home/alice' },
          household: [{ name: 'Household', path: '/shares/household', level: 'write' }],
          array: { name: 'User Array', path: '/mnt/user' },
          special: [{ name: 'Recycle Bin', path: '/mnt/user/.RecycleBin', icon: 'trash' }],
        });
      }
      if (url.startsWith('/api/browse?path=')) {
        return Promise.resolve({
          current: '/home/alice',
          dirs: [
            { name: '..', path: '/home', is_dir: true },
            { name: '.RecycleBin', path: '/home/alice/.RecycleBin', is_dir: true },
            { name: 'Notes.kdoc.md', path: '/home/alice/Notes.kdoc.md', is_dir: false, size: 120 },
          ],
        });
      }
      return Promise.resolve({});
    });

    await openDocsApp();
    const win = document.getElementById(WIN_ID);
    win.querySelector('[data-docapp-act="open-picker"]').click();
    await vi.waitFor(() => expect(win.textContent).toContain('My Folder'));
    expect(win.textContent).toContain('Household');

    // Recycle Bin excluded, and /api/browse NOT called yet until user clicks a root
    expect(win.textContent).not.toContain('Recycle Bin');
    expect(apiGet).not.toHaveBeenCalledWith(expect.stringContaining('/api/browse'));

    // Clicking root browses res.dirs and filters out '..' and '.RecycleBin'
    win.querySelector('[data-docapp-browse="/home/alice"]').click();
    await vi.waitFor(() => expect(win.textContent).toContain('Notes.kdoc.md'));
    expect(win.querySelector('.docapp-list [data-docapp-browse="/home"]')).toBeNull();
    expect(win.querySelector('[data-docapp-browse="/home"]')).toBeNull();
    expect(win.textContent).not.toContain('.RecycleBin');
  });

  it('enables Save button and Unsaved badge immediately on typing and saves cleanly', async () => {
    apiGet.mockResolvedValueOnce({
      path: '/home/alice/Draft.kdoc.md',
      name: 'Draft.kdoc.md',
      kind: 'doc',
      content: '# Draft',
      size: 7,
      mtime_ns: 100,
      etag: '100:7',
      writable: true,
      versions_count: 0,
      sheet: null,
      slides: null,
    });
    apiPut.mockResolvedValueOnce({
      path: '/home/alice/Draft.kdoc.md',
      name: 'Draft.kdoc.md',
      kind: 'doc',
      content: '# Draft\n\nTyped content',
      size: 22,
      mtime_ns: 200,
      etag: '200:22',
      writable: true,
      versions_count: 0,
      sheet: null,
      slides: null,
    });

    await openDocsApp({ path: '/home/alice/Draft.kdoc.md' });
    const win = document.getElementById(WIN_ID);
    const saveBtn = win.querySelector('[data-docapp-act="save"]');
    const badge = win.querySelector('#docapp-unsaved-badge');
    const ta = win.querySelector('#docapp-doc-textarea');

    expect(saveBtn.disabled).toBe(true);
    expect(badge.hidden).toBe(true);

    ta.value = '# Draft\n\nTyped content';
    ta.dispatchEvent(new Event('input', { bubbles: true }));

    expect(saveBtn.disabled).toBe(false);
    expect(badge.hidden).toBe(false);

    saveBtn.click();
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/docs/save', {
        path: '/home/alice/Draft.kdoc.md',
        content: '# Draft\n\nTyped content',
        expected_etag: '100:7',
        force: false,
      })
    );
  });

  it('supports Library sidebar + New menu, tinted tiles, type filters, live search, Grid/List toggle, and 0 axe violations', async () => {
    apiGet.mockImplementation((url) => {
      if (url === '/api/docs/recent') {
        return Promise.resolve({
          items: [
            { path: '/share/Lasagne.kdoc.md', name: 'Lasagne.kdoc.md', kind: 'doc', size: 840, updated_at: 1700000000 },
            {
              path: '/share/Budget 2027.ksheet.json',
              name: 'Budget 2027.ksheet.json',
              kind: 'sheet',
              size: 1200,
              updated_at: 1700000100,
            },
            {
              path: '/share/Slides.kdeck.md',
              name: 'Slides.kdeck.md',
              kind: 'deck',
              size: 640,
              updated_at: 1700000200,
            },
          ],
        });
      }
      if (url === '/api/docs/engine') {
        return Promise.resolve({ installed: false, running: false, engine: null });
      }
      return Promise.resolve({});
    });

    await openDocsApp();
    const win = document.getElementById(WIN_ID);

    // Sidebar + quiet engine status card
    expect(win.querySelector('.docapp-sidebar')).not.toBeNull();
    expect(win.querySelector('.docapp-engine-card').textContent).toContain('Built-in fast editor · 0 MB RAM');
    expect(win.querySelector('.docapp-engine-card').textContent).toContain('Add Collabora in Apps');

    // Tinted preview tiles in Grid view (doc, sheet, deck)
    expect(win.querySelectorAll('.docapp-tile')).toHaveLength(3);
    expect(win.querySelector('.docapp-tile-preview.is-doc')).not.toBeNull();
    expect(win.querySelector('.docapp-tile-preview.is-sheet')).not.toBeNull();
    expect(win.querySelector('.docapp-tile-preview.is-deck')).not.toBeNull();

    // + New quick creation menu
    win.querySelector('[data-docapp-act="toggle-new-menu"]').click();
    expect(win.querySelector('.docapp-new-menu')).not.toBeNull();
    win.querySelector('.docapp-new-menu [data-docapp-new="sheet"]').click();
    expect(win.querySelector('#docapp-create-form')).not.toBeNull();
    win.querySelector('[data-docapp-act="cancel-create"]').click();

    // Type filter chip filters tiles
    win.querySelector('.docapp-chips-row [data-docapp-filter="sheet"]').click();
    expect(win.querySelectorAll('.docapp-tile')).toHaveLength(1);
    expect(win.querySelector('.docapp-tile-name').textContent).toBe('Budget 2027.ksheet.json');

    // Reset filter and live-search
    win.querySelector('.docapp-chips-row [data-docapp-filter="all"]').click();
    const search = win.querySelector('#docapp-search-input');
    search.value = 'lasagne';
    search.dispatchEvent(new Event('input', { bubbles: true }));
    expect(win.querySelectorAll('.docapp-tile')).toHaveLength(1);
    expect(win.querySelector('.docapp-tile-name').textContent).toBe('Lasagne.kdoc.md');
    win.querySelector('#docapp-search-clear').click();
    expect(win.querySelectorAll('.docapp-tile')).toHaveLength(3);

    // Switch to List view
    win.querySelector('[data-docapp-layout="list"]').click();
    expect(win.querySelectorAll('.docapp-recent-row')).toHaveLength(3);

    const results = await axe.run(win);
    expect(results.violations).toEqual([]);
  });

  it('provides distraction-free studio with Saved/Not saved pills, Write/Preview/Split, collapsible sidebar, and Inspector side sheet', async () => {
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/docs/open')) {
        return Promise.resolve({
          path: '/share/Guide.kdoc.md',
          name: 'Guide.kdoc.md',
          kind: 'doc',
          content: '# Guide\n\nClean sheet canvas.',
          size: 29,
          mtime_ns: 100,
          etag: '100:29',
          writable: true,
          versions_count: 0,
          sheet: null,
          slides: null,
        });
      }
      return Promise.resolve({});
    });

    await openDocsApp({ path: '/share/Guide.kdoc.md' });
    const win = document.getElementById(WIN_ID);

    // Sidebar auto-collapsed in studio; toggles cleanly
    expect(win.querySelector('.docapp-frame').classList.contains('is-sidebar-collapsed')).toBe(true);
    win.querySelector('[data-docapp-act="toggle-sidebar"]').click();
    expect(win.querySelector('.docapp-frame').classList.contains('is-sidebar-collapsed')).toBe(false);

    // Saved pill shown when clean, swaps to Not saved on edit
    expect(win.querySelector('#docapp-saved-badge').hidden).toBe(false);
    expect(win.querySelector('#docapp-unsaved-badge').hidden).toBe(true);
    const ta = win.querySelector('#docapp-doc-textarea');
    ta.value = '# Guide\n\nUpdated.';
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    expect(win.querySelector('#docapp-saved-badge').hidden).toBe(true);
    expect(win.querySelector('#docapp-unsaved-badge').hidden).toBe(false);

    // Write | Preview | Split segmented control
    win.querySelector('[data-docapp-docmode="edit"]').click();
    expect(win.querySelector('#docapp-doc-textarea')).not.toBeNull();
    expect(win.querySelector('.docapp-preview-pane')).toBeNull();
    win.querySelector('[data-docapp-docmode="preview"]').click();
    expect(win.querySelector('#docapp-doc-textarea')).toBeNull();
    expect(win.querySelector('.docapp-preview-pane')).not.toBeNull();

    // Right Inspector side sheet
    win.querySelector('[data-docapp-act="toggle-inspector"]').click();
    const insp = win.querySelector('.docapp-inspector');
    expect(insp).not.toBeNull();
    expect(insp.textContent).toContain('/share/Guide.kdoc.md');
    expect(insp.textContent).toContain('ETag');

    const results = await axe.run(win);
    expect(results.violations).toEqual([]);
  });

  it('renders keyboard-scrollable Spreadsheet region with numeric alignment and Presentation speaker notes', async () => {
    apiGet.mockResolvedValueOnce({
      path: '/share/Metrics.ksheet.json',
      name: 'Metrics.ksheet.json',
      kind: 'sheet',
      content: '{}',
      size: 48,
      mtime_ns: 200,
      etag: '200:48',
      writable: true,
      versions_count: 0,
      sheet: {
        format: 'ksheet',
        delimiter: ',',
        rows: [
          ['Quarter', 'Total'],
          ['Q1', '4200'],
        ],
      },
      slides: null,
    });

    await openDocsApp({ path: '/share/Metrics.ksheet.json' });
    const win = document.getElementById(WIN_ID);
    const wrap = win.querySelector('#docapp-sheet-wrap');
    expect(wrap.getAttribute('role')).toBe('region');
    expect(wrap.getAttribute('tabindex')).toBe('0');
    expect(win.querySelector('[data-docapp-cell="1:1"]').classList.contains('is-num')).toBe(true);
    expect(win.querySelector('[data-docapp-cell="1:0"]').classList.contains('is-num')).toBe(false);

    // Presentation mode: Present is the single primary button and ??? splits speaker notes
    apiGet.mockResolvedValueOnce({
      path: '/share/Deck.kdeck.md',
      name: 'Deck.kdeck.md',
      kind: 'deck',
      content: '# Roadmap\n\n???\n\nMention timeline carefully.',
      size: 50,
      mtime_ns: 300,
      etag: '300:50',
      writable: true,
      versions_count: 0,
      sheet: null,
      slides: ['# Roadmap\n\n???\n\nMention timeline carefully.'],
    });
    await openDocsApp({ path: '/share/Deck.kdeck.md' });
    expect(win.querySelector('[data-docapp-deck="present"]').classList.contains('is-primary')).toBe(true);
    expect(win.querySelector('[data-docapp-act="save"]').classList.contains('is-primary')).toBe(false);
    expect(win.querySelector('.docapp-slide-canvas').textContent).not.toContain('Mention timeline carefully.');

    win.querySelector('[data-docapp-deck="present"]').click();
    expect(win.querySelector('.docapp-presenter-notes').textContent).toContain('Mention timeline carefully.');
    expect(win.querySelector('.docapp-presenter-slide').textContent).not.toContain('Mention timeline carefully.');

    const results = await axe.run(win);
    expect(results.violations).toEqual([]);
  });

  it('supports phone shell drawer navigation and passes axe-core with 0 violations', async () => {
    document.body.classList.add('phone-shell', 'mobile-mode');
    apiGet.mockImplementation((url) => {
      if (url === '/api/docs/recent') {
        return Promise.resolve({
          items: [
            { path: '/share/Notes.kdoc.md', name: 'Notes.kdoc.md', kind: 'doc', size: 120, updated_at: 1700000000 },
          ],
        });
      }
      if (url === '/api/docs/engine') {
        return Promise.resolve({ installed: false, running: false, engine: null });
      }
      return Promise.resolve({});
    });

    try {
      await openDocsApp();
      const win = document.getElementById(WIN_ID);
      win.querySelector('[data-docapp-act="toggle-drawer"]').click();
      expect(win.querySelector('.docapp-frame').classList.contains('is-drawer-open')).toBe(true);
      win.querySelector('[data-docapp-act="close-drawer"]').click();
      expect(win.querySelector('.docapp-frame').classList.contains('is-drawer-open')).toBe(false);

      const results = await axe.run(win);
      expect(results.violations).toEqual([]);
    } finally {
      document.body.classList.remove('phone-shell', 'mobile-mode');
    }
  });

  it('places data-phone-head on window root, uses standard traffic-light buttons, guards dirty sidebar navigation, and loads engine on direct open', async () => {
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/docs/open')) {
        return Promise.resolve({
          path: '/share/Spec.kdoc.md',
          name: 'Spec.kdoc.md',
          kind: 'doc',
          content: '# Spec',
          size: 6,
          mtime_ns: 100,
          etag: '100:6',
          writable: true,
          versions_count: 0,
          sheet: null,
          slides: null,
        });
      }
      if (url === '/api/docs/engine') {
        return Promise.resolve({
          installed: true,
          running: true,
          engine: 'collabora',
          label: 'Collabora Online',
          container_name: 'collabora',
          app_center_id: 'office-suite',
          supported_heavy_formats: ['.docx', '.xlsx', '.pptx'],
        });
      }
      if (url === '/api/fs/roots') {
        return Promise.resolve({ home: { name: 'My Folder', path: '/home/alice' } });
      }
      return Promise.resolve({});
    });

    await openDocsApp({ path: '/share/Spec.kdoc.md' });
    const win = document.getElementById(WIN_ID);

    // data-phone-head on root and standard .win-btn traffic lights
    expect(win.getAttribute('data-phone-head')).toBe('1');
    expect(win.querySelector('.os-window-header').getAttribute('data-phone-head')).toBeNull();
    expect(win.querySelector('.win-btn.min-btn')).not.toBeNull();
    expect(win.querySelector('.win-btn.max-btn')).not.toBeNull();
    expect(win.querySelector('.win-btn.close-btn')).not.toBeNull();

    // Direct open fetched /api/docs/engine so Inspector shows Collabora Online
    win.querySelector('[data-docapp-act="toggle-inspector"]').click();
    expect(win.querySelector('.docapp-inspector').textContent).toContain('Open in Collabora Online');

    // Make doc dirty and reveal sidebar
    const ta = win.querySelector('#docapp-doc-textarea');
    ta.value = '# Spec updated';
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    win.querySelector('[data-docapp-act="toggle-sidebar"]').click();

    // Clicking sidebar open-picker while dirty prompts confirm and keeps doc open if cancelled
    win.querySelector('.docapp-sidebar [data-docapp-act="open-picker"]').click();
    expect(showDangerConfirm).toHaveBeenCalledTimes(1);
    expect(win.querySelector('#docapp-doc-textarea')).not.toBeNull();

    // Clicking + New -> Document while dirty prompts confirm and does NOT mutate _createForm if cancelled
    win.querySelector('[data-docapp-act="toggle-new-menu"]').click();
    win.querySelector('.docapp-new-menu [data-docapp-new="doc"]').click();
    expect(showDangerConfirm).toHaveBeenCalledTimes(2);
    expect(win.querySelector('#docapp-create-form')).toBeNull();
    expect(win.querySelector('#docapp-doc-textarea')).not.toBeNull();

    // Confirming open-picker switches cleanly to home picker
    const onConfirmPicker = showDangerConfirm.mock.calls[0][2];
    onConfirmPicker();
    await vi.waitFor(() => expect(win.textContent).toContain('My Folder'));
    expect(win.querySelector('#docapp-create-form')).toBeNull();
  });

  it('ignores Space in Presenter View when focus is on an interactive button', async () => {
    apiGet.mockResolvedValueOnce({
      path: '/share/Slides.kdeck.md',
      name: 'Slides.kdeck.md',
      kind: 'deck',
      content: '# One\n\n---\n\n# Two',
      size: 20,
      mtime_ns: 300,
      etag: '300:20',
      writable: true,
      versions_count: 0,
      sheet: null,
      slides: ['# One', '# Two'],
    });

    await openDocsApp({ path: '/share/Slides.kdeck.md' });
    const win = document.getElementById(WIN_ID);
    win.querySelector('[data-docapp-deck="present"]').click();
    expect(win.querySelector('#docapp-pres-counter').textContent).toContain('1');

    const exitBtn = win.querySelector('[data-docapp-pres="exit"]');
    exitBtn.focus();
    exitBtn.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true }));
    expect(win.querySelector('#docapp-pres-counter').textContent).toContain('1');

    const pres = win.querySelector('#docapp-presenter');
    pres.focus();
    pres.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true }));
    expect(win.querySelector('#docapp-pres-counter').textContent).toContain('2');
  });
});
