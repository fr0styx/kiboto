/**
 * Unit + accessibility tests for the Wave 2 native Papers app.
 */
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const apiDelete = vi.fn();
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
  api: { get: apiGet, post: apiPost, put: apiPut, delete: apiDelete },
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

    // Download & Preview links MUST use signedUrl
    expect(signedUrl).toHaveBeenCalledWith('/api/papers/ppr-1/download', 600);
    expect(signedUrl).toHaveBeenCalledWith('/api/papers/ppr-1/download?inline=1', 600);
    const dlLink = /** @type {HTMLAnchorElement | null} */ (win?.querySelector('a[download]'));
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
    expect(win.querySelector('.ppr-row-inline-meta')?.textContent).toContain('USD 1245.50');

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
});
