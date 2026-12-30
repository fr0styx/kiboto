/**
 * Unit + accessibility tests for the Wave 3 native Docs office suite app.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { apiGet, apiPost, apiPut, apiDelete, showToast, showDangerConfirm, signedUrl, canOpen, currentUser } =
  vi.hoisted(() => ({
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPut: vi.fn(),
    apiDelete: vi.fn(),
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
    api: { get: apiGet, post: apiPost, put: apiPut, delete: apiDelete },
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
import { KibotoEventBus } from '../event-bus.js';
import {
  WIN_ID,
  _resetDocsForTesting,
  closeDocsApp,
  docFolderWords,
  docWhen,
  isOfficeImportName,
  isSupportedDocName,
  officeImportInfo,
  plainDocName,
  extractDeckTheme,
  extractDocOutline,
  openDocsApp,
  parseCsvText,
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

  it('names files and folders in plain words and says when they changed', () => {
    expect(plainDocName('Garden project.kdoc.md')).toBe('Garden project');
    expect(plainDocName('Budget.ksheet.json')).toBe('Budget');
    expect(plainDocName('Trip.kdeck.md')).toBe('Trip');
    expect(plainDocName('report.docx')).toBe('report.docx');
    expect(plainDocName('.kdoc.md')).toBe('.kdoc.md');
    expect(docFolderWords('/mnt/pool/homes/sam/Documents/Garden project.kdoc.md')).toBe('Sam › Documents');
    expect(docFolderWords('/mnt/pool/Household/Kitchen/Recipes.kdoc.md')).toBe('Household › Kitchen');
    expect(docFolderWords('/share/Plan.kdoc.md')).toBe('share');
    expect(docFolderWords('Plan.kdoc.md')).toBe('/');
    const now = new Date();
    const noon = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 12, 0).getTime() / 1000;
    expect(docWhen(noon)).toMatch(/^Today /);
    expect(docWhen(noon - 86400)).toBe('Yesterday');
    expect(docWhen(noon - 3 * 86400)).not.toMatch(/^(Today|Yesterday)/);
    expect(docWhen(noon - 400 * 86400)).toMatch(/\d{4}/);
    expect(docWhen(0)).toBe('');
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
    apiDelete.mockReset();
    window.sessionStorage?.clear();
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
    // the name without Kiboto's own file ending; the full path stays in the tile's title
    expect(win.textContent).toContain('Plan');
    expect(win.textContent).not.toContain('Plan.kdoc.md');
    expect(win.querySelector('[data-docapp-open="/share/Plan.kdoc.md"]')?.getAttribute('title')).toBe(
      '/share/Plan.kdoc.md'
    );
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

    // Heading levels come from one Heading list, which shows "Heading" again after use
    const heading = /** @type {HTMLSelectElement} */ (win.querySelector('#docapp-heading-select'));
    expect([...heading.options].map((o) => o.textContent?.trim())).toEqual([
      'Heading',
      'Heading 1',
      'Heading 2',
      'Heading 3',
    ]);
    heading.value = 'h2';
    heading.dispatchEvent(new Event('change', { bubbles: true }));
    expect(win.querySelector('#docapp-doc-textarea').value).toContain('## ');
    expect(/** @type {HTMLSelectElement} */ (win.querySelector('#docapp-heading-select')).value).toBe('');
    expect(win.querySelector('[data-docapp-act="export-html"]')?.textContent).toContain('Save as web page');
    // the title without the file ending, the folder in words
    expect(win.querySelector('.docapp-filename')?.textContent).toBe('Notes');
    expect(win.querySelector('.docapp-statusbar-path')?.textContent).toBe('share');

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
    expect(win.querySelector('.docapp-engine-card').textContent).toContain('Kiboto’s own editor is ready');
    expect(win.querySelector('.docapp-engine-card').textContent).toContain('Find one in Apps');

    // Tinted preview tiles in Grid view (doc, sheet, deck)
    expect(win.querySelectorAll('.docapp-tile')).toHaveLength(3);
    expect(win.querySelector('.docapp-tile-preview.is-doc')).not.toBeNull();
    expect(win.querySelector('.docapp-tile-preview.is-sheet')).not.toBeNull();
    expect(win.querySelector('.docapp-tile-preview.is-deck')).not.toBeNull();
    // each tile says its type in words, not a file ending
    expect([...win.querySelectorAll('.docapp-tile-ext')].map((e) => e.textContent?.trim())).toEqual(
      expect.arrayContaining(['Document', 'Spreadsheet', 'Presentation'])
    );

    // the phone's New button opens the drawer with the New menu
    win.querySelector('[data-docapp-act="phone-new"]').click();
    expect(win.querySelector('.docapp-new-menu')).not.toBeNull();
    win.querySelector('[data-docapp-act="toggle-new-menu"]').click();
    expect(win.querySelector('.docapp-new-menu')).toBeNull();

    // + New quick creation menu
    win.querySelector('[data-docapp-act="toggle-new-menu"]').click();
    expect(win.querySelector('.docapp-new-menu')).not.toBeNull();
    win.querySelector('.docapp-new-menu [data-docapp-new="sheet"]').click();
    expect(win.querySelector('#docapp-create-form')).not.toBeNull();
    win.querySelector('[data-docapp-act="cancel-create"]').click();

    // Type filter chip filters tiles
    win.querySelector('.docapp-chips-row [data-docapp-filter="sheet"]').click();
    expect(win.querySelectorAll('.docapp-tile')).toHaveLength(1);
    expect(win.querySelector('.docapp-tile-name').textContent).toBe('Budget 2027');

    // Reset filter and live-search
    win.querySelector('.docapp-chips-row [data-docapp-filter="all"]').click();
    const search = win.querySelector('#docapp-search-input');
    search.value = 'lasagne';
    search.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelectorAll('.docapp-tile')).toHaveLength(1));
    expect(win.querySelector('.docapp-tile-name').textContent).toBe('Lasagne');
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

describe('sheet-formula upgraded functions and cross-sheet refs', () => {
  it('supports & concat, MEDIAN, CONCAT, SUMIF, COUNTIF, IFERROR, logic, text, and math functions', () => {
    const rows = [
      ['Food', '10', '20', '30'],
      ['Rent', '40', '50', ''],
      ['Food', '15', '', ''],
      ['="Sum: " & SUM(B1:B3)', '=MEDIAN(B1:D1)', '=MEDIAN(B1:B2)', '=CONCAT("Hi", " ", UPPER(TRIM("  kiboto  ")))'],
      ['=SUMIF(A1:A3, "Food", B1:B3)', '=COUNTIF(B1:B3, ">12")', '=IFERROR(1/0, "Safe")', '=IFERROR(2+3, "Safe")'],
      ['=AND(1, 2>1)', '=OR(0, 1)', '=NOT(0)', '=LEN(LOWER("ABC"))'],
      ['=LEFT("Kiboto", 3)', '=RIGHT("Kiboto", 2)', '=INT(4.9)', '=MOD(10, 3)'],
      ['=SQRT(16)', '=POWER(2, 5)', '=ROUNDUP(1.21, 1)', '=ROUNDDOWN(1.29, 1)'],
      ['=SQRT(-1)', '=MOD(5, 0)', '=CONCATENATE("a", 1)', '=MEDIAN(D2:D3)'],
    ];
    const res = evaluateSheet(rows);
    expect(res[3][0].display).toBe('Sum: 65');
    expect(res[3][1].display).toBe('20');
    expect(res[3][2].display).toBe('25');
    expect(res[3][3].display).toBe('Hi KIBOTO');
    expect(res[4][0].display).toBe('25');
    expect(res[4][1].display).toBe('2');
    expect(res[4][2].display).toBe('Safe');
    expect(res[4][3].display).toBe('5');
    expect(res[5][0].display).toBe('1');
    expect(res[5][1].display).toBe('1');
    expect(res[5][2].display).toBe('1');
    expect(res[5][3].display).toBe('3');
    expect(res[6][0].display).toBe('Kib');
    expect(res[6][1].display).toBe('to');
    expect(res[6][2].display).toBe('4');
    expect(res[6][3].display).toBe('1');
    expect(res[7][0].display).toBe('4');
    expect(res[7][1].display).toBe('32');
    expect(res[7][2].display).toBe('1.3');
    expect(res[7][3].display).toBe('1.2');
    expect(res[8][0].display).toBe('#NUM!');
    expect(res[8][1].display).toBe('#DIV/0!');
    expect(res[8][2].display).toBe('a1');
    expect(res[8][3].display).toBe('#NUM!');
  });

  it('evaluates cross-sheet references and catches cross-sheet cycles', () => {
    const sheets = {
      sheet1: [
        ['=Sheet2!A1 + 5', "=SUM('Q2 Data'!A1:A2)", '=Missing!A1'],
        ['=Sheet2!A2', '', ''],
      ],
      sheet2: [['10'], ['=Sheet1!A2']],
      'q2 data': [['100'], ['250']],
    };
    const lookup = (name) => {
      const k = name.toLowerCase();
      return sheets[k] ? { key: k, rows: sheets[k] } : null;
    };
    const res = evaluateSheet(sheets.sheet1, { sheetKey: 'sheet1', sheetLookup: lookup });
    expect(res[0][0].display).toBe('15');
    expect(res[0][1].display).toBe('350');
    expect(res[0][2].display).toBe('#REF!');
    expect(res[1][0].display).toBe('#CYCLE!');
  });
});

describe('Markdown power renderer, outline extraction, CSV parser, and deck themes', () => {
  it('renders XSS-safe strikethrough, interactive checklists, heading anchors, and :::col blocks', () => {
    const md = [
      '# Intro',
      '~~<img src=x onerror=alert(1)>~~',
      '- [ ] First task',
      '- [x] Done task',
      '```md',
      '# Ignored heading inside fence',
      '```',
      '## Details',
      ':::col',
      'Left **bold**',
      ':::col',
      'Right <script>alert(1)</script>',
      ':::',
    ].join('\n');

    const outline = extractDocOutline(md);
    expect(outline).toEqual([
      { id: 'docapp-h-0', level: 1, text: 'Intro', line: 0 },
      { id: 'docapp-h-1', level: 2, text: 'Details', line: 7 },
    ]);

    const rendered = renderDocMarkdown(md);
    expect(rendered).toContain('<del>&lt;img src=x onerror=alert(1)&gt;</del>');
    expect(rendered).toContain('id="docapp-h-0" data-docapp-heading-line="0"');
    expect(rendered).toContain('id="docapp-h-1" data-docapp-heading-line="7"');
    expect(rendered).toContain('data-docapp-task-line="2"');
    expect(rendered).toContain('data-docapp-task-line="3" checked');
    expect(rendered).toContain('class="docapp-cols"');
    expect(rendered).not.toContain('<script>');

    const roRendered = renderDocMarkdown('- [ ] Locked', { readOnly: true });
    expect(roRendered).toContain('disabled title="Read-only"');
  });

  it('parses RFC 4180 CSV text and extracts deck theme safely', () => {
    const parsed = parseCsvText('Name,Notes\n"Alice","Line 1\n""quoted"", ok"\nBob,Plain\n');
    expect(parsed).toEqual([
      ['Name', 'Notes'],
      ['Alice', 'Line 1\n"quoted", ok'],
      ['Bob', 'Plain'],
    ]);
    expect(extractDeckTheme('<!-- kdeck:theme=lagoon -->\n\n# Hi')).toBe('lagoon');
    expect(extractDeckTheme('<!-- kdeck:theme=invalid -->\n\n# Hi')).toBe('default');
    expect(splitDeckSlides('<!-- kdeck:theme=midnight -->\n\n# One\n\n---\n\n# Two')).toEqual(['# One', '# Two']);
  });
});

describe('Docs power suite UI flows', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    _resetDocsForTesting();
    apiGet.mockReset();
    apiPost.mockReset();
    apiPut.mockReset();
    apiDelete.mockReset();
    showToast.mockReset();
    showDangerConfirm.mockReset();
    window.sessionStorage?.clear();
    canOpen.mockReturnValue(true);
    currentUser.mockReturnValue({ role_id: 'share_user', username: 'alice' });
  });

  afterEach(() => {
    _resetDocsForTesting();
    vi.useRealTimers();
  });

  it('renders starter template strip in create panel and submits selected template_id', async () => {
    apiGet.mockImplementation((url) => {
      if (url === '/api/docs/recent') return Promise.resolve({ items: [] });
      if (url === '/api/docs/engine') return Promise.resolve({ installed: false, running: false });
      if (url === '/api/docs/templates') {
        return Promise.resolve({
          items: [
            { id: 'blank', kind: 'doc', title: 'Blank', description: 'Empty' },
            { id: 'meeting_notes', kind: 'doc', title: 'Meeting notes', description: 'Agenda' },
          ],
        });
      }
      return Promise.resolve({});
    });
    apiPost.mockResolvedValueOnce({
      path: '/home/alice/Sync.kdoc.md',
      name: 'Sync.kdoc.md',
      kind: 'doc',
      content: '# Sync\n\n- [ ] Action\n',
      size: 24,
      mtime_ns: 10,
      etag: '10:24',
      writable: true,
      versions_count: 0,
      sheet: null,
      slides: null,
    });

    await openDocsApp();
    const win = document.getElementById(WIN_ID);
    win.querySelector('[data-docapp-new="doc"]').click();
    await vi.waitFor(() => expect(win.querySelector('[data-docapp-tpl="meeting_notes"]')).not.toBeNull());

    win.querySelector('[data-docapp-tpl="meeting_notes"]').click();
    const nameIn = win.querySelector('#docapp-new-name');
    nameIn.value = 'Sync';
    nameIn.dispatchEvent(new Event('input', { bubbles: true }));
    const folderIn = win.querySelector('#docapp-new-folder');
    folderIn.value = '/home/alice';
    folderIn.dispatchEvent(new Event('input', { bubbles: true }));

    win.querySelector('#docapp-create-form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith(
        '/api/docs/create',
        expect.objectContaining({
          folder: '/home/alice',
          name: 'Sync',
          kind: 'doc',
          template_id: 'meeting_notes',
        })
      )
    );
  });

  it('supports Doc checklists, Find & Replace, Outline TOC, reading time, Print cleanup, Undo/Redo, and session draft recovery', async () => {
    const docPayload = {
      path: '/home/alice/Guide.kdoc.md',
      name: 'Guide.kdoc.md',
      kind: 'doc',
      content: '# Heading One\n\nAlpha beta alpha.\n\n- [ ] Task one\n\n## Section Two\n',
      size: 64,
      mtime_ns: 50,
      etag: '50:64',
      writable: true,
      versions_count: 0,
      sheet: null,
      slides: null,
    };
    apiGet.mockResolvedValue(docPayload);

    await openDocsApp({ path: '/home/alice/Guide.kdoc.md' });
    const win = document.getElementById(WIN_ID);

    // Status bar shows reading time
    expect(win.querySelector('#docapp-doc-counts').textContent).toContain('min read');

    // Interactive checklist click toggles [ ] -> [x] and enables Undo
    const cb = win.querySelector('[data-docapp-task-line="4"]');
    expect(cb.checked).toBe(false);
    cb.checked = true;
    cb.dispatchEvent(new Event('change', { bubbles: true }));
    expect(win.querySelector('#docapp-doc-textarea').value).toContain('- [x] Task one');

    // Undo reverts checklist toggle; Redo re-applies it
    win.querySelector('[data-docapp-act="undo"]').click();
    expect(win.querySelector('#docapp-doc-textarea').value).toContain('- [ ] Task one');
    win.querySelector('[data-docapp-act="redo"]').click();
    expect(win.querySelector('#docapp-doc-textarea').value).toContain('- [x] Task one');

    // Find & Replace via Ctrl+F
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'f', ctrlKey: true, bubbles: true }));
    const findIn = win.querySelector('#docapp-find-input');
    expect(findIn).not.toBeNull();
    findIn.value = 'alpha';
    findIn.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('#docapp-find-count').textContent).toContain('2'));

    // Replace all
    const repIn = win.querySelector('#docapp-replace-input');
    repIn.value = 'gamma';
    repIn.dispatchEvent(new Event('input', { bubbles: true }));
    win.querySelector('[data-docapp-find="replace-all"]').click();
    expect(win.querySelector('#docapp-doc-textarea').value).toContain('gamma beta gamma.');

    // Outline TOC in Inspector
    win.querySelector('[data-docapp-act="toggle-outline"]').click();
    expect(win.querySelectorAll('[data-docapp-jump-heading]')).toHaveLength(2);

    // Print / PDF mounts #docapp-print-root and cleans up on afterprint
    const printSpy = vi.spyOn(window, 'print').mockImplementation(() => {});
    win.querySelector('[data-docapp-act="print-doc"]').click();
    expect(document.getElementById('docapp-print-root')).not.toBeNull();
    expect(document.body.classList.contains('docapp-printing')).toBe(true);
    window.dispatchEvent(new Event('afterprint'));
    expect(document.getElementById('docapp-print-root')).toBeNull();
    expect(document.body.classList.contains('docapp-printing')).toBe(false);
    printSpy.mockRestore();

    // Session draft recovery banner on reopen
    window.sessionStorage.setItem(
      'kiboto:docs:draft:alice:/home/alice/Guide.kdoc.md',
      JSON.stringify({ kind: 'doc', etag: '50:64', savedAt: Date.now(), content: '# Recovered draft' })
    );
    _resetDocsForTesting();
    await openDocsApp({ path: '/home/alice/Guide.kdoc.md' });
    const win2 = document.getElementById(WIN_ID);
    expect(win2.querySelector('[data-docapp-act="restore-draft"]')).not.toBeNull();
    win2.querySelector('[data-docapp-act="restore-draft"]').click();
    expect(win2.querySelector('#docapp-doc-textarea').value).toBe('# Recovered draft');
  });

  it('supports Spreadsheet formatting, freeze header, sort, multi-sheet tabs, keyboard nav, and 0 axe violations', async () => {
    apiGet.mockResolvedValue({
      path: '/home/alice/Book.ksheet.json',
      name: 'Book.ksheet.json',
      kind: 'sheet',
      content: '{}',
      size: 80,
      mtime_ns: 99,
      etag: '99:80',
      writable: true,
      versions_count: 0,
      sheet: {
        format: 'ksheet',
        delimiter: ',',
        active_sheet: 0,
        rows: [
          ['Item', 'Price'],
          ['Zebra', '30'],
          ['Apple', '10'],
        ],
        sheets: [
          {
            name: 'Items',
            freeze_header: true,
            formats: { '1:1': { bold: true, num: 'currency' } },
            rows: [
              ['Item', 'Price'],
              ['Zebra', '30'],
              ['Apple', '10'],
            ],
          },
          {
            name: 'Totals',
            freeze_header: false,
            formats: {},
            rows: [['Grand', '=SUM(Items!B2:B3)']],
          },
        ],
      },
      slides: null,
    });

    await openDocsApp({ path: '/home/alice/Book.ksheet.json' });
    const win = document.getElementById(WIN_ID);

    // Frozen header class present
    expect(win.querySelector('.docapp-sheet-table.is-frozen-header')).not.toBeNull();

    // Sort A->Z keeps row 0 frozen and moves Apple above Zebra, remapping Zebra's bold format
    win.querySelector('[data-docapp-sheet="sort-asc"]').click();
    expect(win.querySelector('[data-docapp-cell="0:0"]').textContent.trim()).toBe('Item');
    expect(win.querySelector('[data-docapp-cell="1:0"]').textContent.trim()).toBe('Apple');
    expect(win.querySelector('[data-docapp-cell="2:0"]').textContent.trim()).toBe('Zebra');
    expect(win.querySelector('[data-docapp-cell="2:1"]').classList.contains('is-bold')).toBe(true);

    // Switch to Totals tab and verify cross-sheet formula evaluates to 40
    win.querySelector('[data-docapp-sheet-tab="1"]').click();
    expect(win.querySelector('[data-docapp-cell="0:1"]').textContent.trim()).toBe('40');

    // Add & Duplicate & Delete sheet tab
    win.querySelector('[data-docapp-sheet="add-tab"]').click();
    expect(win.querySelectorAll('[data-docapp-sheet-tab]')).toHaveLength(3);
    win.querySelector('[data-docapp-sheet="del-tab"]').click();
    expect(win.querySelectorAll('[data-docapp-sheet-tab]')).toHaveLength(2);

    // Keyboard nav ArrowRight moves selection from A1 to B1
    const wrap = win.querySelector('#docapp-sheet-wrap');
    wrap.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(win.querySelector('#docapp-fx-addr').textContent).toBe('B1');

    // Toggle bold & number format
    win.querySelector('[data-docapp-sheet-fmt="bold"]').click();
    expect(win.querySelector('[data-docapp-cell="0:1"]').classList.contains('is-bold')).toBe(true);

    const results = await axe.run(win);
    expect(results.violations).toEqual([]);
  });

  it('supports Presentation layout presets, deck themes, speaker notes drawer, enhanced Presenter View, and 0 axe violations', async () => {
    vi.useFakeTimers();
    apiGet.mockResolvedValue({
      path: '/home/alice/Deck.kdeck.md',
      name: 'Deck.kdeck.md',
      kind: 'deck',
      content: '<!-- kdeck:theme=lagoon -->\n\n# Slide One\n\n---\n\n# Slide Two',
      size: 60,
      mtime_ns: 20,
      etag: '20:60',
      writable: true,
      versions_count: 0,
      sheet: null,
      slides: ['# Slide One', '# Slide Two'],
      deck_theme: 'lagoon',
    });

    await openDocsApp({ path: '/home/alice/Deck.kdeck.md' });
    const win = document.getElementById(WIN_ID);

    expect(win.querySelector('.docapp-slide-canvas.is-theme-lagoon')).not.toBeNull();

    // Insert Two Columns layout preset
    const layoutSel = win.querySelector('#docapp-slide-layout');
    layoutSel.value = 'two_col';
    layoutSel.dispatchEvent(new Event('change', { bubbles: true }));
    expect(win.querySelectorAll('.docapp-slide-thumb')).toHaveLength(3);
    expect(win.querySelector('.docapp-slide-canvas .docapp-cols')).not.toBeNull();

    // Open speaker notes drawer and edit notes -> syncs ??? into slide textarea
    win.querySelector('[data-docapp-deck="toggle-notes"]').click();
    const notesTa = win.querySelector('#docapp-slide-notes');
    notesTa.value = 'Remember key metric';
    notesTa.dispatchEvent(new Event('input', { bubbles: true }));
    expect(win.querySelector('#docapp-slide-textarea').value).toContain('???\nRemember key metric');

    // Switch deck theme to midnight
    const themeSel = win.querySelector('#docapp-deck-theme');
    themeSel.value = 'midnight';
    themeSel.dispatchEvent(new Event('change', { bubbles: true }));
    expect(win.querySelector('.docapp-slide-canvas.is-theme-midnight')).not.toBeNull();

    // Enter Presenter View: progress bar, live timer ticks, Next Slide preview
    win.querySelector('[data-docapp-deck="present"]').click();
    expect(win.querySelector('progress.docapp-pres-progress')).not.toBeNull();
    expect(win.querySelector('.docapp-presenter-next')).not.toBeNull();
    expect(win.querySelector('#docapp-pres-timer').textContent).toBe('00:00');
    vi.advanceTimersByTime(3000);
    expect(win.querySelector('#docapp-pres-timer').textContent).toBe('00:03');

    // Pause timer & Reset
    win.querySelector('[data-docapp-pres="toggle-timer"]').click();
    vi.advanceTimersByTime(2000);
    expect(win.querySelector('#docapp-pres-timer').textContent).toBe('00:03');
    win.querySelector('[data-docapp-pres="reset-timer"]').click();
    expect(win.querySelector('#docapp-pres-timer').textContent).toBe('00:00');

    vi.useRealTimers();
    const results = await axe.run(win);
    expect(results.violations).toEqual([]);

    // Exit Presenter View cleanly
    win.querySelector('[data-docapp-pres="exit"]').click();
    expect(win.querySelector('#docapp-presenter')).toBeNull();
  });

  it('supports recent removal, inline Rename, Save As, and snapshot version Restore Copy & Replace', async () => {
    apiGet.mockImplementation((url) => {
      if (url === '/api/docs/recent') {
        return Promise.resolve({
          items: [{ path: '/home/alice/Doc1.kdoc.md', name: 'Doc1.kdoc.md', kind: 'doc', size: 12, updated_at: 100 }],
        });
      }
      if (url === '/api/docs/engine') return Promise.resolve({ installed: false, running: false });
      if (url.startsWith('/api/docs/open')) {
        return Promise.resolve({
          path: '/home/alice/Doc1.kdoc.md',
          name: 'Doc1.kdoc.md',
          kind: 'doc',
          content: '# V2',
          size: 4,
          mtime_ns: 200,
          etag: '200:4',
          writable: true,
          versions_count: 1,
          sheet: null,
          slides: null,
        });
      }
      if (url.startsWith('/api/fs/versions?')) {
        return Promise.resolve({
          can_copy: true,
          can_replace: true,
          versions: [{ id: 'snap-1', label: 'Earlier', size: 10, created: 100 }],
        });
      }
      return Promise.resolve({});
    });
    apiDelete.mockResolvedValueOnce({ status: 'ok', removed: true });

    await openDocsApp();
    const win = document.getElementById(WIN_ID);

    // Home grid with remove button has 0 axe violations
    const homeAxe = await axe.run(win);
    expect(homeAxe.violations).toEqual([]);

    // Remove recent item calls DELETE /api/docs/recent
    win.querySelector('[data-docapp-remove-recent="/home/alice/Doc1.kdoc.md"]').click();
    await vi.waitFor(() =>
      expect(apiDelete).toHaveBeenCalledWith('/api/docs/recent?path=%2Fhome%2Falice%2FDoc1.kdoc.md')
    );

    // Open doc, test Rename, Save As, and Version Restore Copy + Replace
    await openDocsApp({ path: '/home/alice/Doc1.kdoc.md' });
    win.querySelector('[data-docapp-act="toggle-versions"]').click();
    await vi.waitFor(() => expect(win.querySelector('[data-docapp-ver-copy="snap-1"]')).not.toBeNull());

    apiPost.mockResolvedValueOnce({ status: 'ok', path: '/home/alice/Doc1 (restored).kdoc.md', overwrote: false });
    win.querySelector('[data-docapp-ver-copy="snap-1"]').click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/fs/versions/restore', {
        path: '/home/alice/Doc1.kdoc.md',
        version: 'snap-1',
        overwrite: false,
      })
    );

    // Replace asks showDangerConfirm first, then calls restore with overwrite: true
    win.querySelector('[data-docapp-ver-replace="snap-1"]').click();
    expect(showDangerConfirm).toHaveBeenCalledTimes(1);
    apiPost.mockResolvedValueOnce({ status: 'ok', path: '/home/alice/Doc1.kdoc.md', overwrote: true });
    const confirmReplace = showDangerConfirm.mock.calls[0][2];
    confirmReplace();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/fs/versions/restore', {
        path: '/home/alice/Doc1.kdoc.md',
        version: 'snap-1',
        overwrite: true,
      })
    );

    await vi.waitFor(() =>
      expect(showToast).toHaveBeenCalledWith(expect.stringContaining('earlier version'), 'success')
    );

    // Inspector inline Rename
    if (!win.querySelector('.docapp-inspector')) {
      win.querySelector('[data-docapp-act="toggle-inspector"]').click();
    }
    win.querySelector('[data-docapp-act="toggle-rename"]').click();
    const rnInput = win.querySelector('#docapp-rename-input');
    rnInput.value = 'RenamedDoc';
    rnInput.dispatchEvent(new Event('input', { bubbles: true }));
    apiPost.mockResolvedValueOnce({
      path: '/home/alice/RenamedDoc.kdoc.md',
      name: 'RenamedDoc.kdoc.md',
      kind: 'doc',
      content: '# V2',
      size: 4,
      mtime_ns: 201,
      etag: '201:4',
      writable: true,
      versions_count: 1,
      sheet: null,
      slides: null,
    });
    win.querySelector('#docapp-rename-form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/docs/rename', {
        path: '/home/alice/Doc1.kdoc.md',
        new_name: 'RenamedDoc',
      })
    );

    // Inspector inline Save As
    win.querySelector('[data-docapp-act="toggle-saveas"]').click();
    const saName = win.querySelector('#docapp-saveas-name');
    saName.value = 'CopyDoc';
    saName.dispatchEvent(new Event('input', { bubbles: true }));
    apiPost.mockResolvedValueOnce({
      path: '/home/alice/CopyDoc.kdoc.md',
      name: 'CopyDoc.kdoc.md',
      kind: 'doc',
      content: '# V2',
      size: 4,
      mtime_ns: 202,
      etag: '202:4',
      writable: true,
      versions_count: 0,
      sheet: null,
      slides: null,
    });
    win.querySelector('#docapp-saveas-form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith(
        '/api/docs/save-as',
        expect.objectContaining({
          folder: '/home/alice',
          name: 'CopyDoc',
          kind: 'doc',
          overwrite: false,
        })
      )
    );
  });
});

describe('peer review regressions', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    _resetDocsForTesting();
    apiGet.mockReset();
    apiPost.mockReset();
    apiPut.mockReset();
    apiDelete.mockReset();
    showToast.mockReset();
    showDangerConfirm.mockReset();
    window.sessionStorage?.clear();
    canOpen.mockReturnValue(true);
    currentUser.mockReturnValue({ role_id: 'share_user', username: 'alice' });
  });

  afterEach(() => {
    _resetDocsForTesting();
    vi.useRealTimers();
  });

  it('COUNTIF and SUMIF ignore text headers and blank cells for numeric criteria', () => {
    const rows = [
      ['Amount', '10'],
      ['', '20'],
      ['50', '30'],
      ['5', '40'],
      ['=COUNTIF(A1:A4, ">0")', '=COUNTIF(A1:A4, "<100")', '=COUNTIF(A1:A4, "=0")', '=COUNTIF(A1:A4, "<>50")'],
      ['=SUMIF(A1:A4, ">0", B1:B4)', '=SUMIF(A1:A4, "<100", B1:B4)', '', ''],
    ];
    const res = evaluateSheet(rows);
    expect(res[4][0].display).toBe('2'); // 50 and 5 only (not "Amount" or "")
    expect(res[4][1].display).toBe('2'); // 50 and 5 only
    expect(res[4][2].display).toBe('0'); // neither "Amount" nor "" equals 0
    expect(res[4][3].display).toBe('3'); // "Amount", "", and 5 are <> 50
    expect(res[5][0].display).toBe('70'); // 30 + 40
    expect(res[5][1].display).toBe('70'); // 30 + 40
  });

  it('emits accurate parent-document line indices for checkboxes inside :::col blocks', () => {
    const md = ['# Title', ':::col', '- [ ] Left task', ':::col', 'Heading', '- [x] Right task', ':::'].join('\n');
    const htmlOut = renderDocMarkdown(md);
    expect(htmlOut).toContain('data-docapp-task-line="2"');
    expect(htmlOut).toContain('data-docapp-task-line="5" checked');
  });

  it('caps parseCsvText at 5000 rows and 100 columns without stack overflow', () => {
    const bigCsv = Array.from({ length: 5500 }, (_, i) => `r${i},v${i}`).join('\n');
    const parsed = parseCsvText(bigCsv);
    expect(parsed).toHaveLength(5000);
    expect(parsed[0]).toEqual(['r0', 'v0']);
    expect(parsed[4999]).toEqual(['r4999', 'v4999']);
  });

  it('does not hijack native Ctrl+Z / Ctrl+Y inside textareas and cleans up Print fallback timer', async () => {
    vi.useFakeTimers();
    apiGet.mockResolvedValue({
      path: '/home/alice/Doc.kdoc.md',
      name: 'Doc.kdoc.md',
      kind: 'doc',
      content: '# Hello\n\nAlpha alpha',
      size: 20,
      mtime_ns: 10,
      etag: '10:20',
      writable: true,
      versions_count: 0,
      sheet: null,
      slides: null,
    });

    await openDocsApp({ path: '/home/alice/Doc.kdoc.md' });
    const win = document.getElementById(WIN_ID);
    const ta = win.querySelector('#docapp-doc-textarea');

    // Ctrl+Z inside textarea must NOT call preventDefault()
    const undoEv = new KeyboardEvent('keydown', { key: 'z', ctrlKey: true, bubbles: true, cancelable: true });
    ta.dispatchEvent(undoEv);
    expect(undoEv.defaultPrevented).toBe(false);

    const redoEv = new KeyboardEvent('keydown', { key: 'y', ctrlKey: true, bubbles: true, cancelable: true });
    ta.dispatchEvent(redoEv);
    expect(redoEv.defaultPrevented).toBe(false);

    // Find bar updates button titles and keeps focus on Enter
    win.querySelector('[data-docapp-act="toggle-find"]').click();
    const findIn = win.querySelector('#docapp-find-input');
    findIn.focus();
    findIn.value = 'alpha';
    findIn.dispatchEvent(new Event('input', { bubbles: true }));
    vi.advanceTimersByTime(120);
    expect(win.querySelector('[data-docapp-find="next"]').title).not.toBe('No matches');
    findIn.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    expect(document.activeElement).toBe(findIn);

    // Print fallback cleanup timer removes #docapp-print-root even without afterprint
    const printSpy = vi.spyOn(window, 'print').mockImplementation(() => {});
    win.querySelector('[data-docapp-act="print-doc"]').click();
    expect(document.getElementById('docapp-print-root')).not.toBeNull();
    vi.advanceTimersByTime(60000);
    expect(document.getElementById('docapp-print-root')).toBeNull();
    expect(document.body.classList.contains('docapp-printing')).toBe(false);
    printSpy.mockRestore();
  });

  it('supports ^ exponent operator, formula rewriting on sort/delete/tab rename, BOM & semicolon CSV, and inline code stashing', async () => {
    const formulaMod = await import('../components/docs-app/sheet-formula.js');
    // ^ exponent operator (right-associative + #NUM! guard)
    const ev = formulaMod.evaluateSheet([['=2^3', '=2^3^2', '=0^-1']]);
    expect(ev[0][0].display).toBe('8');
    expect(ev[0][1].display).toBe('512');
    expect(ev[0][2].error).toBe('#NUM!');

    // Formula rewriting helpers
    expect(formulaMod.rewriteFormulaForSheetRename('=Budget!B2 + SUM(Budget!B3:B5)', 'Budget', 'Q1 Budget')).toBe(
      "='Q1 Budget'!B2 + SUM('Q1 Budget'!B3:B5)"
    );
    expect(formulaMod.rewriteFormulaForRowDelete('=SUM(B2:B6) + B2', 1, 'Sheet 1', 'Sheet 1')).toBe(
      '=SUM(B2:B5) + #REF!'
    );
    expect(formulaMod.rewriteFormulaForColDelete('=SUM(B2:D2) + C2', 1, 'Sheet 1', 'Sheet 1')).toBe('=SUM(B2:C2) + B2');

    // BOM stripping + semicolon auto-detection
    const parsedSemi = parseCsvText('\uFEFFName;Amount\nRent;1200\nPower;85');
    expect(parsedSemi).toEqual([
      ['Name', 'Amount'],
      ['Rent', '1200'],
      ['Power', '85'],
    ]);

    // renderInlineMd stashes code spans before bold/italic/links and renders ![alt](url)
    const md = renderDocMarkdown('Use `a*b*c` and ![Diagram](https://example.com/pic.png)');
    expect(md).toContain('<code>a*b*c</code>');
    expect(md).not.toContain('<em>b</em>');
    expect(md).toContain('<img class="docapp-md-img" src="https://example.com/pic.png" alt="Diagram"');
  });

  it('resets dirty doc on auth:logout, protects concurrent edits via _editSeq, guards openDocsApp, hides Apps/auditor controls, and supports quick-start + Save As folder picker + Share', async () => {
    // 1. Auditor sees no New/Create buttons and non-admin hides App Center link
    currentUser.mockReturnValue({ role_id: 'auditor', username: 'aud', scopes: ['system:view'] });
    canOpen.mockImplementation((route) => route !== 'apps' && route !== 'links');
    apiGet.mockImplementation((url) => {
      if (url === '/api/docs/recent') return Promise.resolve({ items: [] });
      if (url === '/api/docs/engine') return Promise.resolve({ installed: false, running: false });
      if (url === '/api/docs/status') return Promise.resolve({ default_folder: '/mnt/user/homes/aud/Documents' });
      return Promise.resolve({});
    });
    await openDocsApp();
    let win = document.getElementById(WIN_ID);
    expect(win.querySelector('#docapp-main')).not.toBeNull();
    expect(win.querySelector('[data-docapp-act="open-engine"]')).toBeNull();
    expect(win.querySelector('[data-docapp-quick-tpl]')).toBeNull();
    closeDocsApp(true);

    // 2. Normal user: 1-click quick template creation in default Documents folder + Share button + Save As picker
    currentUser.mockReturnValue({
      role_id: 'share_user',
      username: 'alice',
      home_directory: '/mnt/user/homes/alice',
    });
    canOpen.mockReturnValue(true);
    apiPost.mockResolvedValueOnce({
      path: '/mnt/user/homes/alice/Documents/Meeting Notes.kdoc.md',
      name: 'Meeting Notes.kdoc.md',
      kind: 'doc',
      content: '# Meeting Notes',
      size: 15,
      mtime_ns: 1,
      etag: 'etag-1',
      writable: true,
      versions_count: 0,
      sheet: null,
      slides: null,
    });
    apiGet.mockImplementation((url) => {
      if (url === '/api/docs/recent') return Promise.resolve({ items: [] });
      if (url === '/api/docs/engine') return Promise.resolve({ installed: false, running: false });
      if (url === '/api/docs/status') return Promise.resolve({ default_folder: '/mnt/user/homes/alice/Documents' });
      return Promise.resolve({});
    });
    await openDocsApp();
    win = document.getElementById(WIN_ID);
    win.querySelector('[data-docapp-quick-tpl="doc:meeting_notes"]').click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith(
        '/api/docs/create',
        expect.objectContaining({
          folder: '/mnt/user/homes/alice/Documents',
          kind: 'doc',
          template_id: 'meeting_notes',
        })
      )
    );
    await vi.waitFor(() => expect(win.querySelector('#docapp-doc-textarea')).not.toBeNull());

    // Share button in studio bar calls window.openShareLinkModal
    const shareSpy = vi.fn();
    /** @type {any} */ (window).openShareLinkModal = shareSpy;
    win.querySelector('[data-docapp-act="share-doc"]').click();
    expect(shareSpy).toHaveBeenCalledWith(
      '/mnt/user/homes/alice/Documents/Meeting Notes.kdoc.md',
      'Meeting Notes.kdoc.md',
      expect.anything()
    );
    delete (/** @type {any} */ (window).openShareLinkModal);

    // Save As folder picker button uses window.openFolderBrowser
    win.querySelector('[data-docapp-act="toggle-inspector"]').click();
    win.querySelector('[data-docapp-act="toggle-saveas"]').click();
    /** @type {any} */ (window).openFolderBrowser = vi.fn((_start, cb) => cb('/mnt/user/Shared/Docs'));
    win.querySelector('[data-docapp-act="pick-saveas-folder"]').click();
    expect(/** @type {HTMLInputElement} */ (document.getElementById('docapp-saveas-folder')).value).toBe(
      '/mnt/user/Shared/Docs'
    );
    delete (/** @type {any} */ (window).openFolderBrowser);

    // 3. Edit generation counter (_editSeq): edits typed while PUT is in flight are NEVER clobbered
    let resolveFirstPut;
    apiPut
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveFirstPut = resolve;
          })
      )
      .mockResolvedValueOnce({
        path: '/mnt/user/homes/alice/Documents/Meeting Notes.kdoc.md',
        name: 'Meeting Notes.kdoc.md',
        kind: 'doc',
        content: '# Meeting Notes v2 + extra',
        size: 26,
        mtime_ns: 3,
        etag: 'etag-3',
        writable: true,
        versions_count: 2,
        sheet: null,
        slides: null,
      });
    const ta = /** @type {HTMLTextAreaElement} */ (document.getElementById('docapp-doc-textarea'));
    ta.value = '# Meeting Notes v2';
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    win.querySelector('[data-docapp-act="save"]').click();
    // User keeps typing while PUT #1 is in flight!
    const taLive = /** @type {HTMLTextAreaElement} */ (document.getElementById('docapp-doc-textarea'));
    taLive.value = '# Meeting Notes v2 + extra';
    taLive.dispatchEvent(new Event('input', { bubbles: true }));
    resolveFirstPut({
      path: '/mnt/user/homes/alice/Documents/Meeting Notes.kdoc.md',
      name: 'Meeting Notes.kdoc.md',
      kind: 'doc',
      content: '# Meeting Notes v2',
      size: 18,
      mtime_ns: 2,
      etag: 'etag-2',
      writable: true,
      versions_count: 1,
      sheet: null,
      slides: null,
    });
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledTimes(2));
    expect(/** @type {HTMLTextAreaElement} */ (document.getElementById('docapp-doc-textarea')).value).toBe(
      '# Meeting Notes v2 + extra'
    );

    // 4. openDocsApp(null) keeps active doc open; openDocsApp({ path }) guards dirty doc with okText
    const taDirty = /** @type {HTMLTextAreaElement} */ (document.getElementById('docapp-doc-textarea'));
    taDirty.value = 'Unsaved User A text';
    taDirty.dispatchEvent(new Event('input', { bubbles: true }));
    await openDocsApp(null);
    expect(document.getElementById('docapp-doc-textarea')).not.toBeNull();

    showDangerConfirm.mockClear();
    await openDocsApp({ path: '/mnt/user/homes/alice/Documents/Other.kdoc.md' });
    expect(showDangerConfirm).toHaveBeenCalledWith(
      expect.any(String),
      expect.any(String),
      expect.any(Function),
      expect.any(Function),
      expect.objectContaining({ okText: expect.any(String) })
    );

    // 5. CRITICAL: auth:logout forces closeDocsApp(true) with ZERO confirm modal so User A never leaks to User B
    showDangerConfirm.mockClear();
    KibotoEventBus.emit('auth:logout');
    expect(showDangerConfirm).not.toHaveBeenCalled();
    expect(document.getElementById(WIN_ID)?.classList.contains('open')).toBe(false);
  });

  it('skips /api/docs/engine when /api/docs/status already embeds engine', async () => {
    apiGet.mockImplementation((url) => {
      if (url === '/api/docs/recent') return Promise.resolve({ items: [] });
      if (url === '/api/docs/status') {
        return Promise.resolve({
          default_folder: '/mnt/user/Documents',
          engine: { installed: true, running: true, engine: 'collabora', label: 'Collabora Online' },
        });
      }
      return Promise.resolve({});
    });
    await openDocsApp();
    expect(apiGet).toHaveBeenCalledWith('/api/docs/status');
    expect(apiGet).not.toHaveBeenCalledWith('/api/docs/engine');
  });
});

describe('zero-RAM Office import UI', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    _resetDocsForTesting();
    currentUser.mockReturnValue({ role_id: 'share_user', username: 'alice', home_directory: '/mnt/user/homes/alice' });
    canOpen.mockReturnValue(true);
    apiGet.mockImplementation((url) => {
      if (url === '/api/docs/recent') return Promise.resolve({ items: [] });
      if (url === '/api/docs/status') {
        return Promise.resolve({
          default_folder: '/mnt/user/homes/alice/Documents',
          engine: {
            installed: false,
            running: false,
            engine: null,
            label: '',
            container_name: '',
            app_center_id: 'office-suite',
            supported_heavy_formats: [],
          },
        });
      }
      if (url === '/api/docs/engine') {
        return Promise.resolve({
          installed: false,
          running: false,
          engine: null,
          label: '',
          container_name: '',
          app_center_id: 'office-suite',
          supported_heavy_formats: [],
        });
      }
      return Promise.resolve({});
    });
  });

  afterEach(() => {
    _resetDocsForTesting();
  });

  it('detects all 6 Office extensions and derives native target names', () => {
    for (const [fname, ext, kind, target] of [
      ['Report.docx', '.docx', 'doc', 'Report.kdoc.md'],
      ['Budget.xlsx', '.xlsx', 'sheet', 'Budget.ksheet.json'],
      ['Pitch.pptx', '.pptx', 'deck', 'Pitch.kdeck.md'],
      ['Letter.odt', '.odt', 'doc', 'Letter.kdoc.md'],
      ['Ledger.ods', '.ods', 'sheet', 'Ledger.ksheet.json'],
      ['Talk.odp', '.odp', 'deck', 'Talk.kdeck.md'],
    ]) {
      expect(isOfficeImportName(fname)).toBe(true);
      const info = officeImportInfo(`/mnt/user/Shared/${fname}`);
      expect(info.ext).toBe(ext);
      expect(info.kind).toBe(kind);
      expect(info.targetName).toBe(target);
    }
    expect(isOfficeImportName('notes.kdoc.md')).toBe(false);
    expect(isOfficeImportName('photo.png')).toBe(false);
  });

  it('renders inline Office Import Card on Office paths without calling /api/docs/open and handles Import & Open with warnings', async () => {
    apiPost.mockResolvedValueOnce({
      status: 'ok',
      path: '/mnt/user/Shared/Report.kdoc.md',
      name: 'Report.kdoc.md',
      kind: 'doc',
      content: '# Imported Report\n',
      size: 18,
      mtime_ns: 1,
      etag: 'etag-imp-1',
      writable: true,
      versions_count: 0,
      sheet: null,
      slides: null,
      imported_from: '/mnt/user/Shared/Report.docx',
      warnings: ['Embedded media (2) was omitted during import.'],
      stats: { source_format: 'docx', paragraphs: 1 },
    });

    await openDocsApp({ path: '/mnt/user/Shared/Report.docx' });
    expect(apiGet).not.toHaveBeenCalledWith(expect.stringContaining('/api/docs/open'));

    const card = document.querySelector('[data-docapp-office-card="1"]');
    expect(card).not.toBeNull();
    expect(card?.textContent).toContain('Report.docx');
    expect(card?.textContent).toContain('Word (.docx)');

    const targetInp = /** @type {HTMLInputElement} */ (document.getElementById('docapp-office-target-name'));
    expect(targetInp.value).toBe('Report.kdoc.md');
    targetInp.value = 'Q4 Report.kdoc.md';
    targetInp.dispatchEvent(new Event('input', { bubbles: true }));

    // Axe accessibility check on the Office Import Card
    const a11y = await axe.run(/** @type {HTMLElement} */ (card));
    expect(a11y.violations).toEqual([]);

    const cta = /** @type {HTMLButtonElement} */ (document.querySelector('[data-docapp-act="office-import-confirm"]'));
    cta.click();

    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/docs/import-path', {
        source_path: '/mnt/user/Shared/Report.docx',
        target_name: 'Q4 Report.kdoc.md',
        overwrite: false,
        no_wake: false,
      })
    );

    const warnBanner = document.querySelector('[data-docapp-import-warnings="1"]');
    expect(warnBanner).not.toBeNull();
    expect(warnBanner?.textContent).toContain('Embedded media (2) was omitted during import.');

    const dismissBtn = /** @type {HTMLButtonElement} */ (
      document.querySelector('[data-docapp-act="dismiss-import-warnings"]')
    );
    dismissBtn.click();
    expect(document.querySelector('[data-docapp-import-warnings="1"]')).toBeNull();
  });

  it('handles 409 conflict, drive_asleep, and cancel on the Office Import Card', async () => {
    await openDocsApp({ path: '/mnt/user/Shared/Budget.xlsx' });

    apiPost.mockRejectedValueOnce(new ApiError(409, 'Already exists', 'docs_exists'));
    /** @type {HTMLButtonElement} */ (document.querySelector('[data-docapp-act="office-import-confirm"]')).click();
    await vi.waitFor(() =>
      expect(document.querySelector('[data-docapp-act="office-import-overwrite"]')).not.toBeNull()
    );

    apiPost.mockRejectedValueOnce(new ApiError(409, 'Drive asleep', 'drive_asleep'));
    /** @type {HTMLButtonElement} */ (document.querySelector('[data-docapp-act="office-import-overwrite"]')).click();
    await vi.waitFor(() => expect(document.querySelector('[data-docapp-act="office-import-wake"]')).not.toBeNull());

    apiPost.mockResolvedValueOnce({
      status: 'ok',
      path: '/mnt/user/Shared/Budget.ksheet.json',
      name: 'Budget.ksheet.json',
      kind: 'sheet',
      content:
        '{"version":2,"active_sheet":0,"sheets":[{"name":"Budget","rows":[["A"]],"freeze_header":false,"formats":{}}]}',
      size: 90,
      mtime_ns: 2,
      etag: 'etag-s2',
      writable: true,
      versions_count: 0,
      sheet: {
        format: 'ksheet',
        delimiter: ',',
        rows: [['A']],
        sheets: [{ name: 'Budget', rows: [['A']], freeze_header: false, formats: {} }],
        active_sheet: 0,
      },
      slides: null,
      warnings: [],
    });
    /** @type {HTMLButtonElement} */ (document.querySelector('[data-docapp-act="office-import-wake"]')).click();
    await vi.waitFor(() => expect(document.querySelector('[data-docapp-office-card="1"]')).toBeNull());

    // Cancel clears card cleanly
    await openDocsApp({ path: '/mnt/user/Shared/Deck.pptx' });
    expect(document.querySelector('[data-docapp-office-card="1"]')).not.toBeNull();
    /** @type {HTMLButtonElement} */ (document.querySelector('[data-docapp-act="office-import-cancel"]')).click();
    expect(document.querySelector('[data-docapp-office-card="1"]')).toBeNull();
  });

  it('imports uploaded Office file via file input and drag-and-drop and validates size/type/409', async () => {
    await openDocsApp();

    // Unsupported extension rejected with error toast
    const fileInput = /** @type {HTMLInputElement} */ (document.getElementById('docapp-office-file-input'));
    expect(fileInput).not.toBeNull();
    Object.defineProperty(fileInput, 'files', {
      configurable: true,
      value: [new File(['abc'], 'photo.png', { type: 'image/png' })],
    });
    fileInput.dispatchEvent(new Event('change', { bubbles: true }));
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('.docx'), 'error');
    expect(apiPost).not.toHaveBeenCalled();

    // Valid upload via multipart POST /api/docs/import -> 409 triggers overwrite confirm -> retry succeeds
    apiPost.mockRejectedValueOnce(new ApiError(409, 'Exists', 'docs_exists')).mockResolvedValueOnce({
      status: 'ok',
      path: '/mnt/user/homes/alice/Documents/Slides.kdeck.md',
      name: 'Slides.kdeck.md',
      kind: 'deck',
      content: '# Slide 1\n',
      size: 10,
      mtime_ns: 3,
      etag: 'etag-d3',
      writable: true,
      versions_count: 0,
      sheet: null,
      slides: ['# Slide 1'],
      deck_theme: 'default',
      warnings: ['Presentation was truncated.'],
    });

    const pptxFile = new File([new Uint8Array([80, 75, 3, 4])], 'Slides.pptx', {
      type: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const dropEv = new Event('drop', { bubbles: true, cancelable: true });
    Object.defineProperty(dropEv, 'dataTransfer', {
      value: { files: [pptxFile], types: ['Files'] },
    });
    win.dispatchEvent(dropEv);

    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/docs/import', expect.any(FormData)));
    await vi.waitFor(() => expect(showDangerConfirm).toHaveBeenCalled());
    const onConfirm = showDangerConfirm.mock.calls[0][2];
    onConfirm();

    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledTimes(2));
    const retryFd = apiPost.mock.calls[1][1];
    expect(retryFd instanceof FormData).toBe(true);
    expect(retryFd.get('overwrite')).toBe('1');
    expect(document.querySelector('[data-docapp-import-warnings="1"]')?.textContent).toContain('truncated');
  });

  it('shows formula autocomplete tooltip when typing = in formula bar and inserts on Tab', async () => {
    apiGet.mockImplementation(async (url) => {
      if (url.startsWith('/api/docs/open?')) {
        return {
          path: '/shares/Docs/calc.ksheet.json',
          name: 'calc.ksheet.json',
          kind: 'sheet',
          writable: true,
          etag: 'e-s',
          sheet: {
            format: 'ksheet',
            delimiter: ',',
            rows: [
              ['A', '10'],
              ['B', '20'],
            ],
            sheets: [
              {
                name: 'Sheet 1',
                rows: [
                  ['A', '10'],
                  ['B', '20'],
                ],
                formats: {},
                col_widths: {},
                freeze_header: false,
              },
            ],
            active_sheet: 0,
          },
        };
      }
      return { recent: [], templates: [], files: [] };
    });

    await openDocsApp({ path: '/shares/Docs/calc.ksheet.json' });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const fx = /** @type {HTMLInputElement} */ (win.querySelector('#docapp-fx-input'));
    expect(fx).toBeTruthy();

    fx.value = '=VL';
    fx.setSelectionRange(3, 3);
    fx.dispatchEvent(new Event('input', { bubbles: true }));

    const ac = /** @type {HTMLElement} */ (win.querySelector('#docapp-fx-ac'));
    expect(ac.hidden).toBe(false);
    expect(ac.textContent).toContain('VLOOKUP(');

    fx.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }));
    expect(fx.value).toBe('=VLOOKUP(');
    expect(ac.hidden).toBe(true);
  });

  it('closes formula autocomplete popup on focusout and clears state on close', async () => {
    apiGet.mockImplementation(async (url) => {
      if (url.startsWith('/api/docs/open?')) {
        return {
          path: '/shares/Docs/ac.ksheet.json',
          name: 'ac.ksheet.json',
          kind: 'sheet',
          writable: true,
          etag: 'e-ac',
          sheet: {
            format: 'ksheet',
            delimiter: ',',
            rows: [['10']],
            sheets: [{ name: 'Sheet 1', rows: [['10']], formats: {}, col_widths: {}, freeze_header: false }],
            active_sheet: 0,
          },
        };
      }
      return { recent: [], templates: [], files: [] };
    });
    await openDocsApp({ path: '/shares/Docs/ac.ksheet.json' });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    const fx = /** @type {HTMLInputElement} */ (win.querySelector('#docapp-fx-input'));
    const ac = /** @type {HTMLElement} */ (win.querySelector('#docapp-fx-ac'));
    fx.value = '=SUM';
    fx.setSelectionRange(4, 4);
    fx.dispatchEvent(new Event('input', { bubbles: true }));
    expect(ac.hidden).toBe(false);
    fx.dispatchEvent(new FocusEvent('focusout', { bubbles: true, relatedTarget: document.body }));
    expect(ac.hidden).toBe(true);
  });
});
