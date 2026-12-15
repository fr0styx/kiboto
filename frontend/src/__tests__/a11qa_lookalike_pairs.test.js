/** A11-QA-12: a RAW + JPEG pair is one photo in Look-alikes: its RAW goes to the Bin with its JPEG. */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showActionToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const { api } = await import('../api.js');
const toast = await import('../toast.js');
const { resetPhotoApi } = await import('../components/image-viewer/photo-api.js');
const { openLookalikes } = await import('../components/image-viewer/lookalikes.js');
const sets = await import('../components/dup-sets.js');

const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));

beforeEach(() => {
  vi.restoreAllMocks();
  vi.mocked(toast.showConfirmToast).mockClear();
  resetPhotoApi();
  document.body.innerHTML = '<div id="vb"></div>';
});

describe('look-alikes and RAW + JPEG pairs', () => {
  it("the picture viewer's look-alikes move a pair's RAW file with its JPEG", async () => {
    const body = /** @type {HTMLElement} */ (document.getElementById('vb'));
    vi.spyOn(api, 'get').mockResolvedValue({
      groups: [
        {
          keeper: '/p/b.jpg',
          members: [
            { path: '/p/b.jpg', size: 50 },
            { path: '/p/a.jpg', size: 10, raws: ['/p/a.nef'] },
          ],
        },
      ],
    });
    const post = vi.spyOn(api, 'post').mockImplementation(async (_u, b) => ({ trash_id: `bin-${b.path}` }));
    const ctx = {
      body,
      folder: '/p',
      item: { path: '/p/a.jpg' },
      onClose: vi.fn(),
      removed: vi.fn(),
      restored: vi.fn(),
    };
    await openLookalikes(ctx);
    /** @type {HTMLButtonElement} */ (body.querySelector('[data-la="keep"]')).click();
    await tick();
    expect(post.mock.calls.map((c) => c[1])).toEqual([{ path: '/p/a.jpg' }, { path: '/p/a.nef' }]);
  });

  it("Photos' look-alikes count the RAW in the question and mark the pair", async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ bin: { keep_days: 30 } });
    const set = {
      id: 'g',
      kind: 'photo-alike',
      files: [
        { path: '/p/b.jpg', name: 'b.jpg', size: 1000 },
        { path: '/p/a.jpg', name: 'a.jpg', size: 1000, raw: { path: '/p/a.nef', size: 3000 } },
      ],
    };
    expect(String(sets.setHtml(set, '/p/b.jpg', { photos: true }))).toContain('>RAW<');
    sets.confirmMove('photos', [set], { g: '/p/b.jpg' }, () => {}, { photos: true });
    await vi.waitFor(() => expect(toast.showConfirmToast).toHaveBeenCalled());
    expect(vi.mocked(toast.showConfirmToast).mock.calls.at(-1)?.[1]).toContain(
      'Pictures to move to the Bin: 2 (3.9 KB)'
    );
  });
});
