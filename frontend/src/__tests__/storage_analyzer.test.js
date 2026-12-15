import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { squarify, childrenOf, analysisHtml } = await import('../components/storage-analyzer.js');
const { openDiagTool, closeDiagSheet } = await import('../components/management/diag-tools.js');
const { KibotoEventBus } = await import('../event-bus.js');

const RESULT = {
  files: 4,
  bytes: 8710,
  complete: true,
  scanned_at: 1762700000,
  folders: [
    { path: 'Movies', bytes: 8000, files: 2 },
    { path: 'Movies/Old', bytes: 3000, files: 1 },
    { path: 'Photos', bytes: 700, files: 1 },
  ],
  largest: [{ path: 'Movies/a.mkv', bytes: 5000 }],
  kinds: { video: { bytes: 8000, files: 2 }, photo: { bytes: 700, files: 1 }, mystery: { bytes: 10, files: 1 } },
};
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

describe('Storage analyzer', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('lays the treemap out to fill the space, biggest first', () => {
    const cells = squarify([{ bytes: 6 }, { bytes: 3 }, { bytes: 1 }, { bytes: 0 }], 0, 0, 100, 100);
    expect(cells).toHaveLength(3);
    const area = cells.reduce((s, c) => s + c.w * c.h, 0);
    expect(Math.round(area)).toBe(10000);
    expect(Math.round(cells[0].w * cells[0].h)).toBe(6000);
    expect(squarify([])).toEqual([]);
  });

  it("shows a folder's children and what lies loose beside them", () => {
    expect(childrenOf(RESULT, '').map((c) => c.path)).toEqual(['Movies', 'Photos', '']);
    const movies = childrenOf(RESULT, 'Movies');
    expect(movies.map((c) => [c.path, c.bytes, !!c.loose])).toEqual([
      ['Movies/Old', 3000, false],
      ['Movies', 5000, true],
    ]);
  });

  it('says when nothing is added up yet or one is running, and draws folders, kinds and files', () => {
    expect(analysisHtml('media', { result: null, running: false })).toContain('Nothing added up for this folder yet');
    expect(analysisHtml('media', { result: RESULT, running: true })).toContain('data-space-running');
    const html = analysisHtml('media', { result: { ...RESULT, complete: false }, running: false }, 'Movies');
    expect(html).toContain('Stopped before the end');
    expect(html).toContain('data-space-up');
    expect(html).toContain('in media/Movies · choose one to look inside');
    expect(html).toContain('<strong class="space-path">a.mkv</strong>'); // the name, then its folders
    expect(html).toContain('space-kind-other'); // an unknown kind is drawn as Other
    expect(html).toContain('data-space-show');
    expect(analysisHtml('media', { result: RESULT }, '', false)).not.toContain('data-space-show');
    expect(html).toContain('Its drives wake up if they are asleep'); // honest about what Add up does
  });

  it("opens in Diagnostics' side sheet from a folder's Space button: Add up, drill in and out, Show", async () => {
    document.body.innerHTML =
      '<div id="management-window"><div class="management-window-body"><button id="sp">Space</button></div></div>';
    api.get.mockImplementation(async (url) =>
      url === '/api/storage/shares'
        ? {
            shares: [
              { name: 'media', mountpoint: '/mnt/user/media' },
              { name: 'Family', mountpoint: '/mnt/user/Family' },
            ],
          }
        : { share: 'media', running: false, result: RESULT }
    );
    const sheet = await openDiagTool('space', {
      from: document.getElementById('sp'),
      share: 'media',
      root: '/mnt/user/media',
    });
    expect(sheet.querySelector('#dgs-title').textContent).toBe('Where the space goes');
    expect(sheet.querySelector('[data-dgs-sub]').textContent).toContain('media · 8.5 KB in 4 files · added up');
    expect(sheet.querySelector('[data-dgs-refresh]').hidden).toBe(true); // Add up again is its refresh
    const sel = sheet.querySelector('[data-space-share]');
    expect([...sel.options].map((o) => o.value)).toEqual(['media', 'Family']);
    expect(sel.value).toBe('media');
    expect(sheet.textContent).toContain('Biggest folders');
    sheet.querySelector('[data-space-open="Movies"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(sheet.querySelector('[data-space-up]')).not.toBeNull();
    sheet.querySelector('[data-space-up]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(sheet.querySelector('[data-space-up]')).toBeNull();
    sheet
      .querySelector('[data-space-open="Movies"]')
      .dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    expect(sheet.querySelector('[data-space-up]')).not.toBeNull();
    const opened = [];
    const seen = (d) => opened.push(d);
    KibotoEventBus.on('window:open', seen);
    sheet.querySelector('[data-space-show="Movies/a.mkv"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(opened).toEqual([{ id: 'file-manager-window', path: '/mnt/user/media/Movies' }]));
    KibotoEventBus.off('window:open', seen);
    const apps = [];
    const app = (d) => apps.push(d);
    KibotoEventBus.on('app:open', app);
    sheet.querySelector('[data-space-dups]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(apps).toEqual([{ id: 'duplicates' }]));
    KibotoEventBus.off('app:open', app);
    api.post.mockResolvedValue({ job_id: 'job:1' });
    sheet.querySelector('[data-space-start]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await tick();
    expect(api.post).toHaveBeenCalledWith('/api/storage/analysis', { share: 'media' });
    expect(sheet.querySelector('[data-space-running]')).not.toBeNull();
    expect(sheet.querySelector('[data-space-start]').disabled).toBe(true);
    api.post.mockRejectedValue(new Error('busy'));
    sheet.querySelector('[data-space-start]').disabled = false;
    sheet.querySelector('[data-space-start]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await tick();
    expect(showToast).toHaveBeenCalledWith("Couldn't start: busy", 'error');
    closeDiagSheet();
  });

  it('in Diagnostics starts at the first folder, switches folder, and says a refused read', async () => {
    document.body.innerHTML = '<div id="management-window"><div class="management-window-body"></div></div>';
    api.get.mockImplementation(async (url) => {
      if (url === '/api/storage/shares')
        return { shares: [{ name: 'Family', mountpoint: '/mnt/user/Family' }, { name: 'media' }] };
      if (url.endsWith('/media')) throw new Error('Permission denied');
      return { share: 'Family', running: false, result: null };
    });
    const sheet = await openDiagTool('space');
    expect(sheet.querySelector('[data-space-share]').value).toBe('Family');
    expect(sheet.querySelector('[data-space-start]').textContent).toBe('Add up');
    expect(sheet.querySelector('[data-dgs-sub]').textContent).toBe('Family');
    const sel = sheet.querySelector('[data-space-share]');
    sel.value = 'media';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(sheet.querySelector('[role="alert"]')?.textContent).toBe('Permission denied'));
    closeDiagSheet();
    api.get.mockRejectedValue(new Error('no shares'));
    const empty = await openDiagTool('space');
    expect(empty.querySelector('[data-space-share]')).toBeNull(); // no folder to show
    closeDiagSheet();
  });

  it('on a narrow sheet (a phone) draws the map at its own width, so its names stay readable', async () => {
    document.body.innerHTML = '<div id="management-window"><div class="management-window-body"></div></div>';
    api.get.mockImplementation(async (url) =>
      url === '/api/storage/shares'
        ? { shares: [{ name: 'media' }] }
        : { share: 'media', running: false, result: RESULT }
    );
    const width = vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(350);
    try {
      const sheet = await openDiagTool('space');
      await vi.waitFor(() =>
        expect(sheet.querySelector('.space-treemap')?.getAttribute('viewBox')).toBe('0 0 350 210')
      );
    } finally {
      width.mockRestore();
      closeDiagSheet();
    }
  });
});
