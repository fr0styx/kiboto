/**
 * Unit + accessibility tests for the Wave 2 native Papers app.
 */
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const apiDelete = vi.fn();
const apiRequest = vi.fn();
const showToast = vi.fn();
const showDangerConfirm = vi.fn();
const signedUrl = vi.fn((u) => `${u}${u.includes('?') ? '&' : '?'}kv=sig`);
const applyWindowSnap = vi.fn((win) => {
  win.dataset.snapped = 'maximize';
});
const restoreWindowSnap = vi.fn((win) => {
  delete win.dataset.snapped;
});
const bringToFront = vi.fn();
const makeDraggable = vi.fn();
const canOpen = vi.fn(() => true);
const currentUser = vi.fn(() => ({
  id: 'u-alice',
  username: 'alice',
  role_id: 'share_user',
  scopes: ['shares:user_write'],
}));

vi.mock('../api.js', () => ({
  api: { get: apiGet, post: apiPost, put: apiPut, delete: apiDelete, request: apiRequest },
}));
vi.mock('../signed-url.js', () => ({
  SHORT_URL_SECS: 600,
  signedUrl,
}));
vi.mock('../toast.js', () => ({ showToast, showDangerConfirm }));
vi.mock('../route-access.js', () => ({ canOpen, currentUser }));
vi.mock('../components/dock.js', () => ({
  applyWindowSnap,
  bringToFront,
  makeDraggable,
  restoreWindowSnap,
}));

const SAMPLE_PAPER_1 = {
  id: 'ppr-1',
  owner_id: 'u-alice',
  scope: 'personal',
  status: 'inbox',
  title: 'Harbor Mutual Home Policy',
  original_filename: 'policy.pdf',
  display_path: 'Inbox/policy.pdf',
  mime_type: 'application/pdf',
  size_bytes: 24576,
  page_count: 4,
  sender: 'Harbor Mutual',
  doc_date: '2026-03-14',
  amount: 1245.5,
  currency: 'USD',
  category: 'Insurance',
  expiry_date: '2026-06-01',
  days_until_expiry: 15,
  tags: ['insurance', 'expiring'],
  confidence: 0.92,
  suggested_path: 'Papers/2026/Insurance/policy.pdf',
  notes: 'Annual renewal',
  ocr_preview: 'Annual Home Insurance Policy...',
  ocr_text: 'Annual Home Insurance Policy\nFrom: Harbor Mutual\nTotal Due: $1,245.50',
  is_pdf: true,
  can_edit: true,
};

const SAMPLE_PAPER_2 = {
  ...SAMPLE_PAPER_1,
  id: 'ppr-2',
  scope: 'household',
  status: 'filed',
  title: 'City Water Utility Bill',
  original_filename: 'water.pdf',
  display_path: 'Papers/2026/Utilities/water.pdf',
  category: 'Utilities',
  expiry_date: '',
  days_until_expiry: null,
  confidence: 0.88,
  page_count: 2,
  can_edit: false,
};

function makeListResponse(items = [SAMPLE_PAPER_1, SAMPLE_PAPER_2], overrides = {}) {
  return {
    items,
    counts: { all: items.length, inbox: 1, filed: 1, expiring: 1 },
    categories: ['Insurance', 'Utilities'],
    all_categories: ['Tax', 'Utilities', 'Insurance', 'General'],
    settings: {
      auto_file_enabled: false,
      auto_file_threshold: 0.85,
      default_scope: 'personal',
      pdf_tools_available: true,
      can_write_household: true,
    },
    ...overrides,
  };
}

describe('papers-app', () => {
  let openPapersApp;
  let closePapersApp;
  let WIN_ID;
  let DOCK_ID;
  let dockMock;

  beforeEach(async () => {
    document.body.innerHTML = '';
    apiGet.mockReset();
    apiPost.mockReset();
    apiPut.mockReset();
    apiDelete.mockReset();
    apiRequest.mockReset();
    showToast.mockReset();
    showDangerConfirm.mockReset();
    signedUrl.mockClear();
    applyWindowSnap.mockClear();
    restoreWindowSnap.mockClear();
    bringToFront.mockClear();
    makeDraggable.mockClear();
    canOpen.mockReset().mockReturnValue(true);
    currentUser.mockReset().mockReturnValue({
      id: 'u-alice',
      username: 'alice',
      role_id: 'share_user',
      scopes: ['shares:user_write'],
    });

    dockMock = {
      windows: {},
      register: vi.fn((id, el) => {
        dockMock.windows[id] = { el };
      }),
      restore: vi.fn(),
      minimize: vi.fn(),
      unregister: vi.fn((id) => {
        delete dockMock.windows[id];
      }),
    };
    /** @type {any} */ (window).DockManager = dockMock;
    /** @type {any} */ (window).openKibWindow = vi.fn();

    const mod = await import('../components/papers-app/papers-app.js');
    openPapersApp = mod.openPapersApp;
    closePapersApp = mod.closePapersApp;
    WIN_ID = mod.WIN_ID;
    DOCK_ID = mod.DOCK_ID;
  });

  afterEach(() => {
    closePapersApp?.();
    delete (/** @type {any} */ (window).DockManager);
    delete (/** @type {any} */ (window).openKibWindow);
    vi.restoreAllMocks();
  });

  it('guards openPapersApp when user is null or excluded by canOpen (e.g. guest)', async () => {
    currentUser.mockReturnValue(null);
    await openPapersApp();
    expect(document.getElementById(WIN_ID)).toBeNull();
    expect(apiGet).not.toHaveBeenCalled();

    currentUser.mockReturnValue({ id: 'u-guest', username: 'guest', role_id: 'guest', scopes: [] });
    canOpen.mockReturnValue(false);
    await openPapersApp();
    expect(document.getElementById(WIN_ID)).toBeNull();
    expect(apiGet).not.toHaveBeenCalled();
  });

  it('re-registers fresh DOM element on pinned-dock reopen and does not call restoreWindowSnap on open', async () => {
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(makeListResponse([SAMPLE_PAPER_1]));
      return Promise.resolve({ paper: SAMPLE_PAPER_1 });
    });
    // Simulate pinned dock entry that remains in DockManager.windows after close
    dockMock.unregister = vi.fn();

    await openPapersApp();
    const firstWin = document.getElementById(WIN_ID);
    expect(restoreWindowSnap).not.toHaveBeenCalled();
    expect(dockMock.windows[DOCK_ID].el).toBe(firstWin);

    closePapersApp();
    expect(document.getElementById(WIN_ID)).toBeNull();

    await openPapersApp();
    const secondWin = document.getElementById(WIN_ID);
    expect(secondWin).not.toBeNull();
    expect(secondWin).not.toBe(firstWin);
    expect(dockMock.register).toHaveBeenLastCalledWith(DOCK_ID, secondWin, '#i-papers', expect.any(String), false);
    expect(dockMock.windows[DOCK_ID].el).toBe(secondWin);
    expect(restoreWindowSnap).not.toHaveBeenCalled();
  });

  it('renders inbox & detail pane, wraps downloads with signedUrl, manages dock lifecycle, and passes axe-core', async () => {
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(makeListResponse());
      if (url === '/api/papers/ppr-1') return Promise.resolve({ paper: SAMPLE_PAPER_1 });
      if (url === '/api/papers/ppr-2') return Promise.resolve({ paper: SAMPLE_PAPER_2 });
      return Promise.resolve({});
    });

    await openPapersApp();

    const win = document.getElementById(WIN_ID);
    expect(win).not.toBeNull();
    expect(dockMock.register).toHaveBeenCalledWith(DOCK_ID, win, '#i-papers', expect.any(String), false);
    expect(dockMock.windows[DOCK_ID].onClose).toBe(closePapersApp);
    expect(dockMock.restore).toHaveBeenCalledWith(DOCK_ID);

    // Download & Preview links mint signedUrl lazily on click (no stale tokens baked at render time)
    const previewLink = /** @type {HTMLAnchorElement | null} */ (
      win?.querySelector('a[data-ppr-signed-path="/api/papers/ppr-1/download?inline=1"]')
    );
    const dlLink = /** @type {HTMLAnchorElement | null} */ (
      win?.querySelector('a[data-ppr-signed-path="/api/papers/ppr-1/download"]')
    );
    expect(dlLink?.getAttribute('href')).toBe('#');
    expect(previewLink?.getAttribute('href')).toBe('#');
    dlLink?.addEventListener('click', (e) => e.preventDefault());
    previewLink?.addEventListener('click', (e) => e.preventDefault());
    dlLink?.click();
    previewLink?.click();
    expect(signedUrl).toHaveBeenCalledWith('/api/papers/ppr-1/download', 600);
    expect(signedUrl).toHaveBeenCalledWith('/api/papers/ppr-1/download?inline=1', 600);
    expect(dlLink?.getAttribute('href')).toContain('kv=sig');

    // Ask Kib button opens AI chat pane
    /** @type {HTMLButtonElement | null} */ (win?.querySelector('[data-ppr-act="ask-kib"]'))?.click();
    expect(/** @type {any} */ (window).openKibWindow).toHaveBeenCalledWith('mgmt-pane-ai-chat');

    // Maximize toggle + minimize via DockManager
    const maxBtn = /** @type {HTMLButtonElement | null} */ (win?.querySelector('[data-pprw="max"]'));
    maxBtn?.click();
    expect(applyWindowSnap).toHaveBeenCalledWith(win, 'maximize', DOCK_ID);
    maxBtn?.click();
    expect(restoreWindowSnap).toHaveBeenCalledWith(win, DOCK_ID);
    /** @type {HTMLButtonElement | null} */ (win?.querySelector('[data-pprw="min"]'))?.click();
    expect(dockMock.minimize).toHaveBeenCalledWith(DOCK_ID);

    // axe-core accessibility audit: 0 violations
    const axeResults = await axe.run(win);
    expect(axeResults.violations).toEqual([]);

    // Selecting read-only household paper disables edit controls with title
    /** @type {HTMLButtonElement | null} */ (win?.querySelector('[data-ppr-select="ppr-2"]'))?.click();
    await vi.waitFor(() => {
      const delBtn = /** @type {HTMLButtonElement | null} */ (win?.querySelector('[data-ppr-act="delete"]'));
      expect(delBtn?.disabled).toBe(true);
      expect(delBtn?.getAttribute('title')).toBeTruthy();
    });

    closePapersApp();
    expect(dockMock.unregister).toHaveBeenCalledWith(DOCK_ID);
    expect(document.getElementById(WIN_ID)).toBeNull();
  });

  it('supports 1-click Accept & File, auto-file toggle, upload, PDF rotate/split/merge, and danger-confirm delete', async () => {
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(makeListResponse());
      if (url === '/api/papers/ppr-1') return Promise.resolve({ paper: SAMPLE_PAPER_1 });
      if (url === '/api/papers/ppr-merged')
        return Promise.resolve({ paper: { ...SAMPLE_PAPER_1, id: 'ppr-merged', title: 'Merged document' } });
      if (url === '/api/papers/ppr-split')
        return Promise.resolve({ paper: { ...SAMPLE_PAPER_1, id: 'ppr-split', title: 'Split' } });
      return Promise.resolve({ paper: SAMPLE_PAPER_1 });
    });
    apiPost.mockImplementation((url) => {
      if (url === '/api/papers/ppr-1/file') {
        return Promise.resolve({
          paper: { ...SAMPLE_PAPER_1, status: 'filed', display_path: 'Papers/2026/Insurance/policy.pdf' },
        });
      }
      if (url === '/api/papers/ppr-1/rotate') return Promise.resolve({ paper: SAMPLE_PAPER_1 });
      if (url === '/api/papers/ppr-1/split') return Promise.resolve({ paper: { ...SAMPLE_PAPER_1, id: 'ppr-split' } });
      if (url === '/api/papers/merge') return Promise.resolve({ paper: { ...SAMPLE_PAPER_1, id: 'ppr-merged' } });
      if (url === '/api/papers/upload') {
        return Promise.resolve({ paper: SAMPLE_PAPER_1, auto_filed: true });
      }
      return Promise.resolve({});
    });
    apiPut.mockImplementation((url, body) => {
      if (url === '/api/papers/settings') return Promise.resolve({ ...makeListResponse().settings, ...body });
      return Promise.resolve({ paper: { ...SAMPLE_PAPER_1, ...body } });
    });
    apiDelete.mockResolvedValue({ status: 'ok' });

    await openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // Toggle auto-file high-confidence setting
    const autoCb = /** @type {HTMLInputElement} */ (win.querySelector('#ppr-autofile-cb'));
    autoCb.checked = true;
    autoCb.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalledWith('/api/papers/settings', { auto_file_enabled: true }));

    // Upload a file via file picker
    const fileInput = /** @type {HTMLInputElement} */ (win.querySelector('#ppr-upload-file'));
    const f = new File(['%PDF-1.4\n'], 'bill.pdf', { type: 'application/pdf' });
    Object.defineProperty(fileInput, 'files', { value: [f], configurable: true });
    fileInput.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/papers/upload', expect.any(FormData)));

    const waitReady = () =>
      vi.waitFor(() => {
        const btn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-act="rotate-pdf"]'));
        expect(btn).not.toBeNull();
        expect(btn?.disabled).toBe(false);
      });

    // Wait for toggle + upload to finish settling
    await waitReady();

    // 1-click Accept & File via form submit
    const form = /** @type {HTMLFormElement} */ (win.querySelector('#ppr-meta-form'));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith(
        '/api/papers/ppr-1/file',
        expect.objectContaining({ title: 'Harbor Mutual Home Policy', category: 'Insurance' })
      )
    );
    await waitReady();

    // Rotate 90° PDF
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="rotate-pdf"]')).click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/papers/ppr-1/rotate', { angle: 90 }));
    await waitReady();

    // Split PDF
    const splitInput = /** @type {HTMLInputElement} */ (win.querySelector('#ppr-split-pages'));
    splitInput.value = '1-2';
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="split-pdf"]')).click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/papers/ppr-1/split', { pages: '1-2' }));
    await waitReady();

    // Select 2 PDFs and Merge
    const checks = /** @type {NodeListOf<HTMLInputElement>} */ (win.querySelectorAll('[data-ppr-merge-id]'));
    expect(checks.length).toBe(2);
    checks[0].checked = true;
    checks[0].dispatchEvent(new Event('change', { bubbles: true }));
    checks[1].checked = true;
    checks[1].dispatchEvent(new Event('change', { bubbles: true }));
    const mergeBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-act="merge-selected"]'));
    expect(mergeBtn).not.toBeNull();
    mergeBtn?.click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith(
        '/api/papers/merge',
        expect.objectContaining({ paper_ids: ['ppr-1', 'ppr-2'] })
      )
    );
    await vi.waitFor(() => {
      const bar = /** @type {HTMLElement | null} */ (win.querySelector('#ppr-merge-bar'));
      const delBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-act="delete"]'));
      expect(bar?.hidden).toBe(true);
      expect(delBtn?.disabled).toBe(false);
    });

    // Delete via showDangerConfirm callback
    showDangerConfirm.mockImplementation((_title, _msg, onConfirm) => {
      onConfirm();
    });
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="delete"]')).click();
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalledWith('/api/papers/ppr-1'));
  });

  it('says where a paper goes and how sure Kiboto is in plain words, with one main button and phone filters folded', async () => {
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(makeListResponse());
      if (url === '/api/papers/ppr-1') return Promise.resolve({ paper: SAMPLE_PAPER_1 });
      return Promise.resolve({ paper: SAMPLE_PAPER_2 });
    });
    await openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // Add paper is a plain button: Accept & file is the main one
    expect(win.querySelector('.ppr-add-btn')?.classList.contains('is-quiet')).toBe(true);

    // Inbox list: Date heading, no Status column (every row would say Inbox), a meta line for phones
    const heads = [...win.querySelectorAll('.ppr-table thead th')].map((th) => th.textContent?.trim());
    expect(heads).toContain('Date');
    expect(heads).not.toContain('Status');
    expect(win.querySelector('.ppr-row-meta')?.textContent).toContain('Insurance');
    expect(win.querySelector('.ppr-row-exp')).not.toBeNull();

    // one paper expires soon: the banner names it
    expect(win.querySelector('.ppr-expiring-banner .ppr-wide-only')?.textContent).toContain(
      'Harbor Mutual Home Policy'
    );

    // the side panel in words
    await vi.waitFor(() => expect(win.querySelector('.ppr-path-note')).not.toBeNull());
    expect(win.querySelector('.ppr-path-note')?.textContent).toBe('Papers › 2026 › Insurance');
    expect(win.querySelector('.ppr-path-note')?.getAttribute('title')).toBe('Papers/2026/Insurance/policy.pdf');
    expect(win.textContent).toContain('Will be filed in');
    expect(win.textContent).toContain('Kiboto is sure');
    expect(win.querySelector('[title="92% match"]')).not.toBeNull();
    expect(win.textContent).toContain('Details Kiboto read');
    expect(win.textContent).toContain('Who sees it');
    expect(win.textContent).toContain('Accept & file');

    // phones fold year, tag and sender filters under one button
    const fold = /** @type {HTMLButtonElement} */ (win.querySelector('#ppr-filter-fold'));
    expect(fold.textContent).toContain('Filters: all years, tags and senders');
    expect(fold.getAttribute('aria-expanded')).toBe('false');
    fold.click();
    expect(win.classList.contains('is-filters-open')).toBe(true);
    expect(/** @type {HTMLButtonElement} */ (win.querySelector('#ppr-filter-fold')).getAttribute('aria-expanded')).toBe(
      'true'
    );
  });

  it('supports 3-pane layout, List/Grid toggle, category chips, expiring banner, and passes axe-core in Grid view', async () => {
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(makeListResponse());
      if (url === '/api/papers/ppr-1') return Promise.resolve({ paper: SAMPLE_PAPER_1 });
      return Promise.resolve({ paper: SAMPLE_PAPER_2 });
    });

    await openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // 3-pane desk structure
    expect(win.querySelector('#ppr-sidebar')).not.toBeNull();
    expect(win.querySelector('.ppr-main')).not.toBeNull();
    expect(win.querySelector('#ppr-detail')).not.toBeNull();
    expect(win.querySelector('.ppr-table')).not.toBeNull();

    // Calm Expiring Soon amber banner appears when expiring > 0 and routes to expiring view
    const expBanner = win.querySelector('.ppr-expiring-banner');
    expect(expBanner).not.toBeNull();
    /** @type {HTMLButtonElement | null} */ (expBanner?.querySelector('[data-ppr-tab="expiring"]'))?.click();
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith(expect.stringContaining('view=expiring')));
    expect(win.querySelector('.ppr-expiring-banner')).toBeNull();

    // Horizontal category chip filtering (watched by watchSideScroll)
    const chipRow = win.querySelector('#ppr-chips-row');
    expect(chipRow?.getAttribute('data-side-watch')).toBe('1');
    const insChip = /** @type {HTMLButtonElement | null} */ (chipRow?.querySelector('[data-ppr-cat="Insurance"]'));
    expect(insChip).not.toBeNull();
    insChip?.click();
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith(expect.stringContaining('category=Insurance')));

    // List view attaches watchSideScroll to table wrapper and includes inline mobile amount metadata
    expect(win.querySelector('.ppr-table-wrap')?.getAttribute('data-side-watch')).toBe('1');
    expect(win.querySelector('.ppr-row-inline-meta')?.textContent).toContain('$1,245.50');

    // Switch to Grid view (FilesHome-style tinted cards), verify .is-checked persists, and run axe-core
    /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-view="grid"]'))?.click();
    expect(win.querySelector('.ppr-grid')).not.toBeNull();
    expect(win.querySelectorAll('.ppr-card-tile').length).toBe(2);
    const gridChk = /** @type {HTMLInputElement | null} */ (win.querySelector('.ppr-grid-item [data-ppr-merge-id]'));
    expect(gridChk).not.toBeNull();
    if (gridChk) {
      gridChk.checked = true;
      gridChk.dispatchEvent(new Event('change', { bubbles: true }));
      expect(gridChk.closest('.ppr-grid-item')?.classList.contains('is-checked')).toBe(true);
      gridChk.checked = false;
      gridChk.dispatchEvent(new Event('change', { bubbles: true }));
      expect(gridChk.closest('.ppr-grid-item')?.classList.contains('is-checked')).toBe(false);
    }

    const axeGrid = await axe.run(win);
    expect(axeGrid.violations).toEqual([]);

    // Switch back to List view
    /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-view="list"]'))?.click();
    expect(win.querySelector('.ppr-table')).not.toBeNull();
  });

  it('supports phone drawer and full-page inspector back navigation with 0 axe-core violations', async () => {
    document.body.classList.add('phone-shell');
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(makeListResponse());
      if (url === '/api/papers/ppr-1') return Promise.resolve({ paper: SAMPLE_PAPER_1 });
      return Promise.resolve({ paper: SAMPLE_PAPER_2 });
    });

    try {
      await openPapersApp();
      const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

      // Toggle sidebar drawer open and close via backdrop
      expect(win.classList.contains('is-sidebar-open')).toBe(false);
      /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-act="toggle-sidebar"]'))?.click();
      expect(win.classList.contains('is-sidebar-open')).toBe(true);
      /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-act="close-sidebar"]'))?.click();
      expect(win.classList.contains('is-sidebar-open')).toBe(false);

      // Selecting a paper opens the full-page inspector on phone, Back closes it
      expect(win.classList.contains('is-inspector-open')).toBe(false);
      /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-select="ppr-2"]'))?.click();
      expect(win.classList.contains('is-inspector-open')).toBe(true);
      const axePhone = await axe.run(win);
      expect(axePhone.violations).toEqual([]);

      /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-act="close-inspector"]'))?.click();
      expect(win.classList.contains('is-inspector-open')).toBe(false);
    } finally {
      document.body.classList.remove('phone-shell');
    }
  });

  it('surfaces load errors in the main banner slot without duplicating them in the inspector', async () => {
    document.body.classList.add('phone-shell');
    apiGet.mockRejectedValue(new Error('Papers index unavailable'));

    try {
      await openPapersApp();
      const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
      const bannerErr = win.querySelector('#ppr-banner-slot .ppr-banner.is-err');
      expect(bannerErr?.textContent).toContain('Papers index unavailable');
      expect(win.querySelector('#ppr-detail .ppr-banner.is-err')).toBeNull();
    } finally {
      document.body.classList.remove('phone-shell');
    }
  });

  it('handles 409 duplicate upload banner, allow_duplicate retry, and Inspector duplicate jump links', async () => {
    const dupPaper = {
      ...SAMPLE_PAPER_1,
      duplicates: [{ id: 'ppr-2', title: 'City Water Utility Bill', status: 'filed', scope: 'household' }],
    };
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(makeListResponse([dupPaper, SAMPLE_PAPER_2]));
      if (url === '/api/papers/ppr-1') return Promise.resolve({ paper: dupPaper });
      return Promise.resolve({ paper: SAMPLE_PAPER_2 });
    });
    apiPost
      .mockRejectedValueOnce(
        Object.assign(new Error('Duplicate'), {
          status: 409,
          body: {
            message: 'A paper with identical file contents already exists.',
            duplicates: [{ id: 'ppr-2', title: 'City Water Utility Bill', status: 'filed' }],
          },
        })
      )
      .mockResolvedValueOnce({ paper: { ...SAMPLE_PAPER_1, id: 'ppr-copy' }, auto_filed: false });

    await openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // Inspector shows duplicate jump link
    const dupLink = /** @type {HTMLButtonElement | null} */ (
      win.querySelector('.ppr-dup-link[data-ppr-select="ppr-2"]')
    );
    expect(dupLink).not.toBeNull();

    // Upload triggers 409 calm duplicate banner
    const fileInput = /** @type {HTMLInputElement} */ (win.querySelector('#ppr-upload-file'));
    const f = new File(['%PDF-1.4\n'], 'dup.pdf', { type: 'application/pdf' });
    Object.defineProperty(fileInput, 'files', { value: [f], configurable: true });
    fileInput.dispatchEvent(new Event('change', { bubbles: true }));

    await vi.waitFor(() => expect(win.querySelector('.ppr-dup-banner')).not.toBeNull());
    expect(win.querySelector('[data-ppr-act="open-dup-existing"]')).not.toBeNull();

    // Clicking "Upload copy anyway" retries with allow_duplicate=1
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="upload-dup-anyway"]')).click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledTimes(2));
    const retryFd = apiPost.mock.calls[1][1];
    expect(retryFd instanceof FormData).toBe(true);
    expect(retryFd.get('allow_duplicate')).toBe('1');
  });

  it('supports multi-facet filter strip, sorting, and saved smart views CRUD', async () => {
    const saved = [
      {
        id: 'vw-1',
        name: '2026 Insurance',
        filters: { year: '2026', category: 'Insurance', sort: 'amount', order: 'asc' },
      },
    ];
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) {
        return Promise.resolve(
          makeListResponse([SAMPLE_PAPER_1, SAMPLE_PAPER_2], {
            facets: { years: ['2026', '2025'], tags: ['insurance', 'expiring'], senders: ['Harbor Mutual'] },
            saved_views: saved,
          })
        );
      }
      return Promise.resolve({ paper: SAMPLE_PAPER_1 });
    });
    apiPost.mockResolvedValue({
      view: { id: 'vw-2', name: 'My View', filters: { year: '2026', tag: 'insurance' } },
    });
    apiDelete.mockResolvedValue({ status: 'ok' });

    await openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // Filter strip has watchSideScroll attached
    expect(win.querySelector('#ppr-filter-strip')?.getAttribute('data-side-watch')).toBe('1');

    // Change year & sort triggers filtered API fetch
    const yearSel = /** @type {HTMLSelectElement} */ (win.querySelector('#ppr-flt-year'));
    yearSel.value = '2026';
    yearSel.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith(expect.stringContaining('year=2026')));

    const sortSel = /** @type {HTMLSelectElement} */ (win.querySelector('#ppr-flt-sort'));
    sortSel.value = 'amount';
    sortSel.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith(expect.stringContaining('sort=amount')));

    // Save current view via inline form
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="open-save-view"]')).click();
    const nameInp = /** @type {HTMLInputElement} */ (win.querySelector('#ppr-save-view-name'));
    nameInp.value = 'My View';
    win.querySelector('#ppr-save-view-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith(
        '/api/papers/views',
        expect.objectContaining({ name: 'My View', filters: expect.objectContaining({ year: '2026' }) })
      )
    );

    // Click existing saved view in sidebar restores filters, then delete it
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-saved-view="vw-1"]')).click();
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith(expect.stringContaining('category=Insurance')));

    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-del-view="vw-1"]')).click();
    await vi.waitFor(() => expect(apiDelete).toHaveBeenCalledWith('/api/papers/views/vw-1'));
  });

  it('supports unified bulk actions bar for all papers, Merge PDF disablement, Export CSV & ZIP', async () => {
    const imgPaper = {
      ...SAMPLE_PAPER_1,
      id: 'ppr-img',
      title: 'Receipt Photo',
      is_pdf: false,
      mime_type: 'image/png',
    };
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(makeListResponse([SAMPLE_PAPER_1, imgPaper]));
      return Promise.resolve({ paper: SAMPLE_PAPER_1 });
    });
    apiPost.mockResolvedValue({ processed: 2, skipped: 0, paper_ids: ['ppr-1', 'ppr-img'] });
    const origCreateUrl = window.URL.createObjectURL;
    const origRevokeUrl = window.URL.revokeObjectURL;
    const createUrlSpy = vi.fn(() => 'blob:kiboto-zip-test');
    const revokeUrlSpy = vi.fn();
    window.URL.createObjectURL = createUrlSpy;
    window.URL.revokeObjectURL = revokeUrlSpy;
    apiRequest.mockResolvedValue({
      ok: true,
      headers: new Headers({ 'content-disposition': 'attachment; filename="kiboto-papers-export.zip"' }),
      blob: () => Promise.resolve(new Blob(['PK'], { type: 'application/zip' })),
    });

    await openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // Export CSV link in header mints signedUrl lazily on click
    const csvLink = /** @type {HTMLAnchorElement | null} */ (win.querySelector('#ppr-export-csv'));
    expect(csvLink?.getAttribute('href')).toBe('#');
    csvLink?.addEventListener('click', (e) => e.preventDefault());
    csvLink?.click();
    expect(csvLink?.getAttribute('href')).toContain('/api/papers/export.csv');
    expect(csvLink?.getAttribute('href')).toContain('kv=sig');

    // Select all visible selects both PDF and non-PDF papers
    const selAll = /** @type {HTMLInputElement} */ (win.querySelector('#ppr-select-all'));
    selAll.checked = true;
    selAll.dispatchEvent(new Event('change', { bubbles: true }));

    // Merge PDFs disabled with explicit title because only 1 PDF is selected
    const mergeBtn = /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="merge-selected"]'));
    expect(mergeBtn.disabled).toBe(true);
    expect(mergeBtn.getAttribute('title')).toBeTruthy();

    const waitBulkIdle = () =>
      vi.waitFor(() => {
        const b = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-act="bulk-file"]'));
        expect(b).not.toBeNull();
        expect(b?.disabled).toBe(false);
      });

    // Bulk File + Category + Tag + Export ZIP + Delete
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="bulk-file"]')).click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/papers/bulk', { paper_ids: ['ppr-1', 'ppr-img'], action: 'file' })
    );
    await waitBulkIdle();

    const bulkCat = /** @type {HTMLSelectElement} */ (win.querySelector('#ppr-bulk-cat'));
    bulkCat.value = 'Tax';
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="bulk-category"]')).click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith(
        '/api/papers/bulk',
        expect.objectContaining({ action: 'update', category: 'Tax' })
      )
    );
    await waitBulkIdle();

    const bulkTag = /** @type {HTMLInputElement} */ (win.querySelector('#ppr-bulk-tag'));
    bulkTag.value = 'audited';
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="bulk-tag-add"]')).click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith(
        '/api/papers/bulk',
        expect.objectContaining({ action: 'tag_add', tags: ['audited'] })
      )
    );
    await waitBulkIdle();

    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="bulk-export-zip"]')).click();
    await vi.waitFor(() =>
      expect(apiRequest).toHaveBeenCalledWith('/api/papers/export.zip', {
        method: 'POST',
        body: { paper_ids: ['ppr-1', 'ppr-img'] },
      })
    );
    await vi.waitFor(() => expect(createUrlSpy).toHaveBeenCalledTimes(1));
    expect(revokeUrlSpy).not.toHaveBeenCalled();
    window.URL.createObjectURL = origCreateUrl;
    window.URL.revokeObjectURL = origRevokeUrl;
    await waitBulkIdle();

    showDangerConfirm.mockImplementation((_t, _m, onConfirm) => onConfirm());
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="bulk-delete"]')).click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/papers/bulk', expect.objectContaining({ action: 'delete' }))
    );
  });

  it('renders Rules canvas & Rule editor and Summary view with native progress bars and 0 axe-core violations', async () => {
    const sampleRule = {
      id: 'rule-1',
      name: 'Electric bill rule',
      enabled: true,
      priority: 10,
      match_field: 'any',
      match_mode: 'contains',
      match_text: 'riverbend',
      set_sender: 'Riverbend Power',
      set_category: 'Utilities',
      add_tags: ['autopay'],
      set_scope: 'household',
      auto_file: false,
    };
    const sampleSummary = {
      year: '',
      years: ['2026', '2025'],
      total_docs: 4,
      priced_docs: 3,
      unpriced_docs: 1,
      by_currency: [
        { currency: 'USD', total: 1320.5, count: 2 },
        { currency: 'EUR', total: 420.0, count: 1 },
      ],
      by_category: [
        { category: 'Insurance', currency: 'USD', total: 1245.5, count: 1 },
        { category: 'Utilities', currency: 'USD', total: 75.0, count: 1 },
        { category: 'Travel', currency: 'EUR', total: 420.0, count: 1 },
      ],
      by_month: [{ month: '2026-03', currency: 'USD', total: 1320.5, count: 2 }],
      top_senders: [{ sender: 'Harbor Mutual', currency: 'USD', total: 1245.5, count: 1 }],
    };
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(makeListResponse());
      if (url === '/api/papers/rules') return Promise.resolve({ rules: [sampleRule] });
      if (url.startsWith('/api/papers/summary')) return Promise.resolve(sampleSummary);
      return Promise.resolve({ paper: SAMPLE_PAPER_1 });
    });
    apiPost.mockImplementation((url) => {
      if (url === '/api/papers/rules')
        return Promise.resolve({ rule: { ...sampleRule, id: 'rule-2', name: 'Tax rule' } });
      if (url === '/api/papers/rules/apply') return Promise.resolve({ matched: 1, updated: 1, filed: 0 });
      return Promise.resolve({});
    });

    await openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // Open Rules canvas from sidebar footer
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-tab="rules"]')).click();
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith('/api/papers/rules'));
    expect(win.querySelector('[data-ppr-rule-select="rule-1"]')).not.toBeNull();

    // Run on Inbox triggers POST /api/papers/rules/apply
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="apply-rules"]')).click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/papers/rules/apply', {}));
    await vi.waitFor(() => {
      const btn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-act="apply-rules"]'));
      expect(btn?.disabled).toBe(false);
    });

    // Create new rule via inspector side sheet
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="new-rule"]')).click();
    /** @type {HTMLInputElement} */ (win.querySelector('#ppr-r-name')).value = 'Tax rule';
    /** @type {HTMLInputElement} */ (win.querySelector('#ppr-r-text')).value = '1040';
    win.querySelector('#ppr-rule-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith(
        '/api/papers/rules',
        expect.objectContaining({ name: 'Tax rule', match_text: '1040' })
      )
    );

    const axeRules = await axe.run(win);
    expect(axeRules.violations).toEqual([]);

    // Open Summary view
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-tab="summary"]')).click();
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith(expect.stringContaining('/api/papers/summary')));
    const progress = win.querySelector('progress.ppr-meter');
    expect(progress).not.toBeNull();
    expect(progress?.getAttribute('style')).toBeNull();

    // Switch currency pill to EUR (strictly separate currencies)
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-sum-cur="EUR"]')).click();
    expect(win.textContent).toContain('€420.00');

    const axeSummary = await axe.run(win);
    expect(axeSummary.violations).toEqual([]);

    // Click category drill-down returns to filtered document list
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-drill-cat="Travel"]')).click();
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith(expect.stringContaining('category=Travel')));
  });

  it('supports ASN next-number assignment, custom fields editor with 12-field limit, editable OCR, and reprocess', async () => {
    const richPaper = {
      ...SAMPLE_PAPER_1,
      asn: null,
      custom_fields: { 'Policy #': 'HM-100' },
    };
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(makeListResponse([richPaper]));
      return Promise.resolve({ paper: richPaper });
    });
    apiPost.mockImplementation((url) => {
      if (url === '/api/papers/ppr-1/assign-asn') return Promise.resolve({ paper: { ...richPaper, asn: 7 } });
      if (url === '/api/papers/ppr-1/reprocess') return Promise.resolve({ paper: { ...richPaper, category: 'Tax' } });
      return Promise.resolve({ paper: richPaper });
    });
    apiPut.mockResolvedValue({ paper: { ...richPaper, ocr_text: 'Edited OCR content' } });

    await openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    const waitDetailIdle = () =>
      vi.waitFor(() => {
        const b = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-act="reprocess"]'));
        expect(b).not.toBeNull();
        expect(b?.disabled).toBe(false);
      });

    // Assign Next ASN
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="assign-asn"]')).click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/papers/ppr-1/assign-asn', {}));
    await waitDetailIdle();

    // Add custom field rows up to 12 and verify + Add field disables with title
    for (let i = 0; i < 11; i += 1) {
      /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="add-cf"]')).click();
    }
    const addCfBtn = /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="add-cf"]'));
    expect(addCfBtn.disabled).toBe(true);
    expect(addCfBtn.getAttribute('title')).toBeTruthy();

    // Edit OCR text & save
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="edit-ocr"]')).click();
    const ocrArea = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ppr-ocr-edit'));
    expect(ocrArea).not.toBeNull();
    ocrArea.value = 'Edited OCR content';
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="save-ocr"]')).click();
    await vi.waitFor(() =>
      expect(apiPut).toHaveBeenCalledWith('/api/papers/ppr-1', { ocr_text: 'Edited OCR content' })
    );
    await waitDetailIdle();

    // Re-extract details calls POST /reprocess with reread_file: false
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="reprocess"]')).click();
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/papers/ppr-1/reprocess', { reread_file: false }));
  });

  it('supports Grid select-all, disables Merge PDFs on mixed PDF+PNG, and disables File on filed-only selection', async () => {
    const pdfA = { ...SAMPLE_PAPER_1, id: 'ppr-pdf-a', status: 'filed', is_pdf: true, can_edit: true };
    const pdfB = { ...SAMPLE_PAPER_1, id: 'ppr-pdf-b', status: 'filed', is_pdf: true, can_edit: true };
    const pngC = {
      ...SAMPLE_PAPER_1,
      id: 'ppr-png-c',
      status: 'filed',
      is_pdf: false,
      mime_type: 'image/png',
      can_edit: true,
    };
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(makeListResponse([pdfA, pdfB, pngC]));
      return Promise.resolve({ paper: pdfA });
    });

    await openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // Switch to Grid view and use Grid Select all visible
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-view="grid"]')).click();
    const gridSelectAll = /** @type {HTMLInputElement | null} */ (
      win.querySelector('.ppr-grid-select-bar #ppr-select-all')
    );
    expect(gridSelectAll).not.toBeNull();
    if (gridSelectAll) {
      gridSelectAll.checked = true;
      gridSelectAll.dispatchEvent(new Event('change', { bubbles: true }));
    }

    // Even with 2 PDFs + 1 PNG selected, Merge PDFs must be disabled with localized title
    const mergeBtn = /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="merge-selected"]'));
    expect(mergeBtn.disabled).toBe(true);
    expect(mergeBtn.getAttribute('title')).toContain('PDF');

    // All selected papers are already filed -> bulk File button must be disabled with explicit title
    const fileBtn = /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="bulk-file"]'));
    expect(fileBtn.disabled).toBe(true);
    expect(fileBtn.getAttribute('title')).toBeTruthy();
  });

  it('localizes Rules field/mode labels, hides header CSV on Rules/Summary, preserves OCR draft on error, and handles Open existing from Rules', async () => {
    const sampleRule = {
      id: 'rule-r2',
      name: 'OCR all words rule',
      enabled: true,
      priority: 10,
      match_field: 'ocr_text',
      match_mode: 'all_words',
      match_text: 'harbor mutual',
      set_sender: 'Harbor Mutual',
      set_category: 'Insurance',
      add_tags: [],
      set_scope: '',
      auto_file: true,
    };
    apiGet.mockImplementation((url) => {
      if (url.startsWith('/api/papers?')) return Promise.resolve(makeListResponse([SAMPLE_PAPER_1]));
      if (url === '/api/papers/rules') return Promise.resolve({ rules: [sampleRule] });
      if (url === '/api/papers/ppr-1') return Promise.resolve({ paper: SAMPLE_PAPER_1 });
      return Promise.resolve({ paper: SAMPLE_PAPER_1 });
    });
    apiPut.mockRejectedValueOnce(new Error('Disk temporarily busy'));

    await openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // Edit OCR text -> save fails -> draft is preserved in textarea!
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="edit-ocr"]')).click();
    const ocrArea = /** @type {HTMLTextAreaElement} */ (win.querySelector('#ppr-ocr-edit'));
    ocrArea.value = 'Unsaved critical OCR correction';
    ocrArea.dispatchEvent(new Event('input', { bubbles: true }));
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="save-ocr"]')).click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Disk temporarily busy', 'error'));
    const preservedArea = /** @type {HTMLTextAreaElement | null} */ (win.querySelector('#ppr-ocr-edit'));
    expect(preservedArea).not.toBeNull();
    expect(preservedArea?.value).toBe('Unsaved critical OCR correction');

    // Open Rules tab -> header CSV hidden + localized labels shown instead of raw slugs
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-tab="rules"]')).click();
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith('/api/papers/rules'));
    expect(/** @type {HTMLElement} */ (win.querySelector('#ppr-export-csv')).hidden).toBe(true);
    const rulesText = win.querySelector('#ppr-list')?.textContent || '';
    expect(rulesText).toContain('OCR text');
    expect(rulesText).toContain('All words');
    expect(rulesText).not.toContain('ocr_text');
    expect(rulesText).not.toContain('all_words');

    // Trigger 409 duplicate while on Rules tab -> Open existing switches away from Rules & opens existing paper
    apiPost.mockRejectedValueOnce(
      Object.assign(new Error('Duplicate'), {
        status: 409,
        body: {
          message: 'Duplicate found',
          duplicates: [{ id: 'ppr-1', title: 'Harbor Mutual Home Policy', status: 'inbox' }],
        },
      })
    );
    const fileInput = /** @type {HTMLInputElement} */ (win.querySelector('#ppr-upload-file'));
    const f = new File(['%PDF-1.4\n'], 'dup2.pdf', { type: 'application/pdf' });
    Object.defineProperty(fileInput, 'files', { value: [f], configurable: true });
    fileInput.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(win.querySelector('[data-ppr-act="open-dup-existing"]')).not.toBeNull());
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="open-dup-existing"]')).click();
    await vi.waitFor(() =>
      expect(win.querySelector('.ppr-detail-title')?.textContent).toContain('Harbor Mutual Home Policy')
    );
    expect(/** @type {HTMLElement} */ (win.querySelector('#ppr-export-csv')).hidden).toBe(false);
  });

  it('passes paperContext to Ask Kib, shows honest empty OCR notice, paginates with Load more, and supports importPath', async () => {
    const imgPaper = {
      ...SAMPLE_PAPER_1,
      id: 'ppr-img',
      title: 'Receipt Scan',
      original_filename: 'receipt.jpg',
      mime_type: 'image/jpeg',
      is_pdf: false,
      ocr_preview: '',
      ocr_text: '',
    };
    apiGet.mockImplementation((url) => {
      if (url.includes('offset=1')) {
        return Promise.resolve({ ...makeListResponse([SAMPLE_PAPER_2]), total: 2 });
      }
      if (url.startsWith('/api/papers?')) {
        return Promise.resolve({ ...makeListResponse([imgPaper]), total: 2 });
      }
      if (url === '/api/papers/ppr-img') return Promise.resolve({ paper: imgPaper });
      return Promise.resolve({});
    });
    apiPost.mockResolvedValueOnce({ paper: SAMPLE_PAPER_2, auto_filed: false });

    await openPapersApp({ importPath: '/mnt/user/Documents/scan.pdf' });
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // importPath triggers server-side import
    expect(apiPost).toHaveBeenCalledWith('/api/papers/import-file', {
      path: '/mnt/user/Documents/scan.pdf',
      scope: 'personal',
    });

    // Select image paper with empty OCR -> honest notice shown
    /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-select="ppr-img"]'))?.click();
    await vi.waitFor(() =>
      expect(win.querySelector('.ppr-ocr-notice')?.textContent).toContain('No embedded text found')
    );

    // Currency maxlength=8 & amount min=0
    expect(win.querySelector('#ppr-f-currency')?.getAttribute('maxlength')).toBe('8');
    expect(win.querySelector('#ppr-f-amount')?.getAttribute('min')).toBe('0');

    // Detail Ask Kib passes contextual paperContext
    const detailAsk = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-paper-id="ppr-img"]'));
    detailAsk?.click();
    expect(/** @type {any} */ (window).openKibWindow).toHaveBeenCalledWith(
      'mgmt-pane-ai-chat',
      expect.objectContaining({
        paperContext: expect.objectContaining({ paperId: 'ppr-img', title: 'Receipt Scan' }),
      })
    );

    // Pagination banner + Load more button appends next page
    expect(win.textContent).toContain('Showing 1 of 2');
    /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-act="load-more"]'))?.click();
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith(expect.stringContaining('offset=1')));
  });

  it('renders inline WebP preview card, full-featured preview lightbox with OCR drawer, and runs local OCR', async () => {
    const txtPaper = {
      ...SAMPLE_PAPER_1,
      id: 'ppr-txt',
      title: 'Plain Text Note',
      original_filename: 'note.txt',
      mime_type: 'text/plain; charset=utf-8',
      is_pdf: false,
      page_count: 1,
    };
    const ocrResultPaper = {
      ...SAMPLE_PAPER_1,
      ocr_text: 'Harbor Mutual Policy Renewed\nTotal Due: $1,245.50\nHarbor Mutual Customer Care',
      ocr_preview: 'Harbor Mutual Policy Renewed...',
    };
    apiGet.mockImplementation((url) => {
      if (url === '/api/papers/ppr-1') return Promise.resolve({ paper: SAMPLE_PAPER_1 });
      if (url === '/api/papers/ppr-txt') return Promise.resolve({ paper: txtPaper });
      return Promise.resolve(
        makeListResponse([SAMPLE_PAPER_1, txtPaper], {
          settings: {
            auto_file_enabled: false,
            auto_file_threshold: 0.85,
            default_scope: 'personal',
            pdf_tools_available: true,
            can_write_household: true,
            ocr_available: true,
            ocr_engine: 'vision',
            ocr_model: 'qwen3-vl:8b',
          },
        })
      );
    });
    apiPost.mockImplementation((url) => {
      if (url === '/api/papers/ppr-1/ocr') {
        return Promise.resolve({ paper: ocrResultPaper, ocr_pages: 2, ocr_engine: 'vision' });
      }
      return Promise.resolve({});
    });

    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    });

    await openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // Inline preview card shown for PDF with signed w=400 WebP URL + lazy/async attrs + page badge
    const previewImg = /** @type {HTMLImageElement | null} */ (win.querySelector('.ppr-preview-img'));
    expect(previewImg).not.toBeNull();
    expect(previewImg?.getAttribute('src')).toBe('/api/papers/ppr-1/page/1?w=400&kv=sig');
    expect(previewImg?.getAttribute('loading')).toBe('lazy');
    expect(previewImg?.getAttribute('decoding')).toBe('async');
    expect(win.querySelector('.ppr-preview-badge')?.textContent).toContain('4 pages');

    // Open in-app Preview Lightbox
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="open-preview"]')).click();
    expect(win.querySelector('#ppr-lightbox')).not.toBeNull();
    const lbImg1 = /** @type {HTMLImageElement | null} */ (win.querySelector('.ppr-lb-img'));
    expect(lbImg1?.getAttribute('src')).toBe('/api/papers/ppr-1/page/1?w=1200&kv=sig');

    // Multi-page navigation via Next/Prev buttons and keyboard arrows
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="lb-next"]')).click();
    expect(win.querySelector('.ppr-lb-img')?.getAttribute('src')).toBe('/api/papers/ppr-1/page/2?w=1200&kv=sig');
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(win.querySelector('.ppr-lb-img')?.getAttribute('src')).toBe('/api/papers/ppr-1/page/3?w=1200&kv=sig');
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    expect(win.querySelector('.ppr-lb-img')?.getAttribute('src')).toBe('/api/papers/ppr-1/page/2?w=1200&kv=sig');
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="lb-prev"]')).click();
    expect(win.querySelector('.ppr-lb-img')?.getAttribute('src')).toBe('/api/papers/ppr-1/page/1?w=1200&kv=sig');

    // Zoom Fit / 100% / 150% and Rotate 90°
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-lb-zoom="150"]')).click();
    expect(win.querySelector('.ppr-lb-img')?.getAttribute('data-zoom')).toBe('150');
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-lb-zoom="100"]')).click();
    expect(win.querySelector('.ppr-lb-img')?.getAttribute('data-zoom')).toBe('100');
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="lb-rotate"]')).click();
    expect(win.querySelector('.ppr-lb-img')?.getAttribute('data-rot')).toBe('90');

    // Toggle searchable OCR drawer, search + highlight, copy text, run OCR
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="lb-toggle-ocr"]')).click();
    const ocrSearch = /** @type {HTMLInputElement | null} */ (win.querySelector('#ppr-lb-ocr-search'));
    expect(ocrSearch).not.toBeNull();
    ocrSearch.value = 'Harbor';
    ocrSearch.dispatchEvent(new Event('input', { bubbles: true }));
    expect(win.querySelectorAll('.ppr-ocr-mark').length).toBe(1);
    expect(win.querySelector('#ppr-lb-ocr-matches')?.textContent).toContain('1');

    // Copy text button copies OCR text
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="lb-copy-ocr"]')).click();
    await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith(SAMPLE_PAPER_1.ocr_text));
    expect(showToast).toHaveBeenCalledWith('Text copied', 'success');

    // Axe accessibility audit with lightbox + OCR drawer open
    const axeRes = await axe.run(win);
    expect(axeRes.violations).toEqual([]);

    // Run OCR from lightbox drawer calls POST /api/papers/ppr-1/ocr
    const lbOcrBtn = /** @type {HTMLButtonElement} */ (win.querySelector('#ppr-lightbox [data-ppr-act="run-ocr"]'));
    expect(lbOcrBtn.disabled).toBe(false);
    lbOcrBtn.click();
    await vi.waitFor(() =>
      expect(apiPost).toHaveBeenCalledWith('/api/papers/ppr-1/ocr', {
        force: true,
        max_pages: 12,
        reextract_meta: true,
        no_wake: false,
      })
    );
    expect(showToast).toHaveBeenCalledWith('Local OCR complete', 'success');

    // Escape closes lightbox; pageBack also closes lightbox first when open
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(win.querySelector('#ppr-lightbox')).toBeNull();
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-act="open-preview"]')).click();
    expect(win.querySelector('#ppr-lightbox')).not.toBeNull();
    expect(/** @type {any} */ (win).pageBack()).toBe(true);
    expect(win.querySelector('#ppr-lightbox')).toBeNull();

    // Selecting a .txt paper hides inline preview card and Run local OCR button
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-ppr-select="ppr-txt"]')).click();
    await vi.waitFor(() => expect(win.querySelector('.ppr-detail-title')?.textContent).toBe('Plain Text Note'));
    expect(win.querySelector('.ppr-preview-card')).toBeNull();
    expect(win.querySelector('[data-ppr-act="run-ocr"]')).toBeNull();
  });

  it('disables Run local OCR with Settings › AI hint when ocr_available is false and surfaces OCR errors', async () => {
    const blankPdf = { ...SAMPLE_PAPER_1, ocr_text: '', ocr_preview: '' };
    apiGet.mockImplementation((url) => {
      if (url === '/api/papers/ppr-1') return Promise.resolve({ paper: blankPdf });
      return Promise.resolve(
        makeListResponse([blankPdf], {
          settings: {
            auto_file_enabled: false,
            auto_file_threshold: 0.85,
            default_scope: 'personal',
            pdf_tools_available: true,
            can_write_household: true,
            ocr_available: false,
            ocr_engine: null,
            ocr_model: null,
          },
        })
      );
    });
    await openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    const ocrBtn = /** @type {HTMLButtonElement | null} */ (win.querySelector('[data-ppr-act="run-ocr"]'));
    expect(ocrBtn).not.toBeNull();
    expect(ocrBtn?.disabled).toBe(true);
    expect(ocrBtn?.title).toContain('Settings › AI');
    expect(win.querySelector('.ppr-ocr-hint')?.textContent).toContain('Settings › AI');

    // Reopen with ocr_available=true and verify error toast when POST /ocr rejects
    closePapersApp();
    apiGet.mockImplementation((url) => {
      if (url === '/api/papers/ppr-1') return Promise.resolve({ paper: blankPdf });
      return Promise.resolve(
        makeListResponse([blankPdf], {
          settings: {
            auto_file_enabled: false,
            auto_file_threshold: 0.85,
            default_scope: 'personal',
            pdf_tools_available: true,
            can_write_household: true,
            ocr_available: true,
            ocr_engine: 'vision',
            ocr_model: 'qwen3-vl:8b',
          },
        })
      );
    });
    apiPost.mockRejectedValueOnce(new Error('Vision model busy'));
    await openPapersApp();
    const win2 = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    /** @type {HTMLButtonElement} */ (win2.querySelector('[data-ppr-act="run-ocr"]')).click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Vision model busy', 'error'));
  });

  it('supports keyboard triage shortcuts (j/k, /, t, ?, Enter, a, Esc) while ignoring text inputs', async () => {
    const p1 = {
      id: 'p-1',
      title: 'Electric Bill',
      status: 'inbox',
      can_edit: true,
      mime: 'application/pdf',
      page_count: 2,
      original_filename: 'electric.pdf',
      tags: ['utilities'],
    };
    const p2 = {
      id: 'p-2',
      title: 'Water Bill',
      status: 'inbox',
      can_edit: true,
      mime: 'application/pdf',
      page_count: 1,
      original_filename: 'water.pdf',
      tags: [],
    };
    apiGet.mockImplementation(async (url) => {
      if (url.startsWith('/api/papers/p-2')) return { paper: p2 };
      if (url.startsWith('/api/papers/p-1')) return { paper: p1 };
      if (url.startsWith('/api/papers')) {
        return {
          items: [p1, p2],
          counts: { all: 2, inbox: 2, filed: 0, expiring: 0, duplicates: 0 },
          facets: { years: ['2026'], tags: ['utilities'], senders: [] },
          settings: { auto_file_enabled: false, default_scope: 'personal', can_write_household: true },
        };
      }
      return {};
    });
    apiPost.mockResolvedValue({ paper: { ...p2, status: 'filed', display_path: 'Papers/2026/Water.pdf' } });

    await openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    // '?' opens shortcuts popover and Escape closes it
    document.dispatchEvent(new KeyboardEvent('keydown', { key: '?', bubbles: true }));
    expect(win.querySelector('.ppr-keys-pop')).toBeTruthy();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(win.querySelector('.ppr-keys-pop')).toBeNull();

    // 'j' moves to p-2, 'k' moves back to p-1, then 'j' again
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'j', bubbles: true }));
    await vi.waitFor(() => expect(apiGet).toHaveBeenCalledWith(expect.stringContaining('/api/papers/p-2')));
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', bubbles: true }));
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'j', bubbles: true }));

    // '/' focuses #ppr-search; typing 'j' inside search input must NOT trigger navigation
    document.dispatchEvent(new KeyboardEvent('keydown', { key: '/', bubbles: true }));
    const searchEl = /** @type {HTMLInputElement} */ (win.querySelector('#ppr-search'));
    expect(document.activeElement).toBe(searchEl);
    searchEl.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', bubbles: true }));
    expect(apiPost).not.toHaveBeenCalled();

    // Blur search, then 't' focuses tags input, 'a' approves/files inbox item
    searchEl.blur();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 't', bubbles: true }));
    expect(document.activeElement?.id).toBe('ppr-f-tags');
    /** @type {HTMLElement} */ (document.activeElement).blur();

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', bubbles: true }));
    await vi.waitFor(() => expect(apiPost).toHaveBeenCalledWith('/api/papers/p-2/file', expect.any(Object)));
  });

  it('ignores global triage shortcuts while minimized or backgrounded and resets ? help on close', async () => {
    apiGet.mockResolvedValue({
      items: [{ id: 'p-1', title: 'Tax', status: 'inbox', can_edit: true, mime: 'application/pdf', page_count: 1 }],
      counts: { all: 1, inbox: 1, filed: 0, expiring: 0, duplicates: 0 },
      facets: { years: ['2026'], tags: [], senders: [] },
      settings: { auto_file_enabled: false, default_scope: 'personal', can_write_household: true },
    });
    await openPapersApp();
    const win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));

    win.classList.add('window-minimized');
    document.dispatchEvent(new KeyboardEvent('keydown', { key: '?', bubbles: true }));
    expect(win.querySelector('.ppr-keys-pop')).toBeNull();
    win.classList.remove('window-minimized');

    // Open shortcuts popover, close app, reopen -> must start closed
    document.dispatchEvent(new KeyboardEvent('keydown', { key: '?', bubbles: true }));
    expect(win.querySelector('.ppr-keys-pop')).toBeTruthy();
    closePapersApp();
    await openPapersApp();
    const win2 = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
    expect(win2.querySelector('.ppr-keys-pop')).toBeNull();
  });
});
