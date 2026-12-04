import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

describe('Batch 9 (r607): Ask Kib CSS split, epoch-safe API cache, de-blur cascade, and en.js fast-path', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('extracts ai-workspace-lazy.css for kib-window and management/ai without static stack-modal in ai.js', () => {
    const aiLazy = readFileSync(resolve(__dirname, '../styles/ai-workspace-lazy.css'), 'utf8');
    const mgmtLazy = readFileSync(resolve(__dirname, '../styles/management-lazy.css'), 'utf8');
    const kibWin = readFileSync(resolve(__dirname, '../components/kib-window.js'), 'utf8');
    const aiJs = readFileSync(resolve(__dirname, '../components/management/ai.js'), 'utf8');

    expect(aiLazy).toContain('./42-ai-workspace.css');
    expect(aiLazy).toContain('./45-ai-history.css');
    expect(aiLazy).toContain('./84-kib.css');
    expect(mgmtLazy).not.toContain('./42-ai-workspace.css');
    expect(kibWin).toContain("styles/ai-workspace-lazy.css'");
    expect(aiJs).toContain("styles/ai-workspace-lazy.css'");
    expect(aiJs).not.toMatch(/^import\s+.*stack-modal\.js/m);
  });

  it('removes !important backdrop-filter overrides; windows behind keep their glass, dragged ones drop it', () => {
    const a11yCss = readFileSync(resolve(__dirname, '../styles/03-performance-a11y.css'), 'utf8');
    const mgmtWin = readFileSync(resolve(__dirname, '../styles/19-management-window.css'), 'utf8');
    const mobCss = readFileSync(resolve(__dirname, '../styles/25-mobile-ergonomics.css'), 'utf8');
    const cloudCss = readFileSync(resolve(__dirname, '../styles/12-cloud-remote.css'), 'utf8');

    expect(a11yCss).not.toMatch(/:not\(\.active-window\)[^{]*\{[^}]*backdrop-filter:\s*none/);
    expect(a11yCss).toMatch(/\.window-dragging,\s*\.window-resizing \{[^}]*backdrop-filter: none !important/);
    expect(mgmtWin).not.toContain('#management-modal-overlay #management-window');
    expect(mobCss).not.toMatch(/backdrop-filter:\s*blur\(28px\)[^;]*!important/);
    expect(cloudCss).not.toMatch(/backdrop-filter:\s*blur\(28px\)[^;]*!important/);
  });

  it('prevents stale GET cache write-back across mutations, enforces LRU cap, and clears cache on auth changes', async () => {
    const { api, auth } = await import('../api.js');
    auth.clearToken();

    let resolveGet;
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(
        () =>
          new Promise((r) => {
            resolveGet = r;
          })
      )
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: new Headers({ 'content-type': 'application/json' }),
        json: async () => ({ mutated: true }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: new Headers({ 'content-type': 'application/json' }),
        json: async () => ({ version: 2 }),
      });

    vi.stubGlobal('fetch', fetchMock);

    // Start a cached GET, run a direct api.request POST mutation while GET is in-flight
    const p1 = api.get('/api/test-epoch', { ttlMs: 10000 });
    await api.request('/api/test-mutate', { method: 'POST', body: { ok: 1 } });

    // Now let the pre-mutation GET finish; it must NOT populate the cache
    resolveGet({
      ok: true,
      status: 200,
      headers: new Headers({ 'content-type': 'application/json' }),
      json: async () => ({ version: 1 }),
    });
    expect(await p1).toEqual({ version: 1 });

    // Subsequent GET must hit network and receive fresh post-mutation data
    expect(await api.get('/api/test-epoch', { ttlMs: 10000 })).toEqual({ version: 2 });
    expect(fetchMock).toHaveBeenCalledTimes(3);

    // auth.setToken() and auth.clearToken() clear cache and bump epoch
    auth.setToken('tok-1', { memory: true });
    fetchMock.mockResolvedValueOnce({
      ok: true,
      status: 200,
      headers: new Headers({ 'content-type': 'application/json' }),
      json: async () => ({ version: 3 }),
    });
    expect(await api.get('/api/test-epoch', { ttlMs: 10000 })).toEqual({ version: 3 });
    auth.clearToken();

    // LRU cap (>128 entries) evicts oldest without throwing
    fetchMock.mockImplementation(async (url) => ({
      ok: true,
      status: 200,
      headers: new Headers({ 'content-type': 'application/json' }),
      json: async () => ({ url }),
    }));
    for (let i = 0; i < 130; i++) {
      await api.get(`/api/lru-item-${i}`, { ttlMs: 60000 });
    }
    const callsBefore = fetchMock.mock.calls.length;
    await api.get('/api/lru-item-0', { ttlMs: 60000 });
    expect(fetchMock.mock.calls.length).toBe(callsBefore + 1);
  });

  it('passes explicit English fallbacks in widget-names.js and management/security.js', async () => {
    const { getWidgetDisplayName } = await import('../components/widget-names.js');
    expect(getWidgetDisplayName('clock')).toBe('Clock');
    expect(getWidgetDisplayName('unknown_xyz')).toBe('Widget');
    expect(getWidgetDisplayName('')).toBe('Widget');

    const { checkName, checkDetails } = await import('../components/management/security.js');
    expect(checkName({ id: 'ssh_pass', name: 'SSH passwords' })).toBe('SSH passwords');
    expect(checkName({ id: 'custom_id' })).toBe('custom_id');
    expect(checkName({})).toBe('Check');
    expect(checkDetails({ id: 'x', details: 'Plain text' })).toBe('Plain text');
    expect(checkDetails({ id: 'x', details: 'Port {p}', params: { p: 22 }, passed: true })).toBe('Port 22');
    expect(checkDetails({ id: '', params: { p: 1 } })).toBe('');
  });

  it('loads management sections and hardware drawer dependencies in parallel', async () => {
    const { ensureManagementSection } = await import('../management-dom.js');
    await ensureManagementSection('mgmt-sec-ups');
    const sec = document.getElementById('mgmt-sec-ups');
    expect(sec).not.toBeNull();
    expect(sec?.hasAttribute('data-lazy-section')).toBe(false);

    const { openHardwareDrawer, closeHardwareDrawer } = await import('../components/hardware-drawer.js');
    const opened = await openHardwareDrawer(['cooling']);
    expect(opened).toBe(true);
    closeHardwareDrawer();
  });

  it('guards FileManagerWindow background paging against overwriting search filters and grid spacers', async () => {
    const { api } = await import('../api.js');
    const { FileManagerWindow } = await import('../components/file-manager.js');

    let resolvePage;
    const getSpy = vi.spyOn(api, 'get').mockImplementation((url) => {
      if (String(url).includes('offset=1')) {
        return new Promise((r) => {
          resolvePage = r;
        });
      }
      return Promise.resolve({
        current: '/mnt/storage/media',
        total: 2,
        dirs: [{ name: 'a.txt', path: '/mnt/storage/media/a.txt', is_dir: false }],
      });
    });

    const spacer = document.createElement('div');
    const win = document.createElement('div');
    const fm = Object.create(FileManagerWindow.prototype);
    fm.windowEl = win;
    fm.currentPath = '/mnt/storage/media';
    fm.viewMode = 'list';
    fm.showHidden = false;
    fm.sortCol = 'name';
    fm.sortDir = 1;
    fm.allEntries = [];
    fm.fileList = [];
    fm.selectedPaths = new Set();
    fm.history = [];
    fm.historyIndex = -1;
    fm.spacer = spacer;
    fm.abortController = new AbortController();
    fm.updateNavButtons = vi.fn();
    fm.updateSelectionToolbar = vi.fn();
    fm.renderBreadcrumbs = vi.fn();
    fm.updateSortHeaderUI = vi.fn();
    fm.renderViewport = vi.fn();
    fm.applyHidden = function () {
      this.fileList = [...this.allEntries];
    };

    // Exercise normal list view paging update
    await fm.loadPath('/mnt/storage/media');
    resolvePage({ dirs: [{ name: 'b.txt', path: '/mnt/storage/media/b.txt', is_dir: false }] });
    await new Promise((r) => setTimeout(r, 20));
    expect(fm.allEntries.length).toBe(2);
    expect(fm.renderViewport).toHaveBeenCalled();

    // Now exercise paging while user is actively searching: the real filter keeps the search on
    delete fm.applyHidden;
    let resolvePage2;
    getSpy.mockImplementation((url) => {
      if (String(url).includes('offset=1')) {
        return new Promise((r) => {
          resolvePage2 = r;
        });
      }
      return Promise.resolve({
        current: '/mnt/storage/docs',
        total: 2,
        dirs: [{ name: 'one.pdf', path: '/mnt/storage/docs/one.pdf', is_dir: false }],
      });
    });
    await fm.loadPath('/mnt/storage/docs');
    fm.isSearching = true;
    fm.searchQuery = 'one';
    const filtered = [{ name: 'one.pdf', path: '/mnt/storage/docs/one.pdf', is_dir: false }];
    fm.fileList = filtered;
    resolvePage2({ dirs: [{ name: 'two.pdf', path: '/mnt/storage/docs/two.pdf', is_dir: false }] });
    await new Promise((r) => setTimeout(r, 20));
    expect(fm.allEntries.length).toBe(2);
    // the search stays on, and an item read later joins it when it matches (two.pdf does not)
    expect(fm.fileList.map((f) => f.name)).toEqual(['one.pdf']);
    expect(fm.isSearching).toBe(true);
  });
});
