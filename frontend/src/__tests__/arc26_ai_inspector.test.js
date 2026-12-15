/** Find's side preview (kibcv-d, was the AI search inspector): the photo shows, and its buttons open,
 *  show the folder, download, favourite, share and hand the file to Ask. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { windowPane } from './helpers/window-pane.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showActionToast: vi.fn(),
}));
vi.mock('../utils.js', async (orig) => ({ ...(await orig()), copyText: vi.fn(async () => {}) }));
vi.mock('../components/fm-share-dialog.js', () => ({ openShareLinkModal: vi.fn() }));
const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const share = await import('../components/fm-share-dialog.js');
const { renderAiPreviewInspector } = await import('../components/management/ai.js');
const find = await import('../components/management/kib-find.js');

const byId = (id) => document.getElementById(id);
const pane = () => /** @type {HTMLElement} */ (byId('ai-preview-inspector-pane'));
const press = (act) => /** @type {HTMLElement} */ (pane().querySelector(`[data-kibf="${act}"]`)).click();
const PHOTO = {
  file_id: 7,
  file_path: '/mnt/user/Photos/Beach/beach.jpg',
  file_name: 'beach.jpg',
  file_category: 'photos',
  excerpt: 'sand',
  score: 0.8,
  also_at: ['/mnt/user/Backup/Beach/beach.jpg'],
};

describe('Find’s side preview', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    find._resetFind();
    document.body.innerHTML = windowPane('mgmt-pane-ai-rag'); // the real markup (SET-26)
    find.bindFind(document);
  });
  afterEach(() => vi.restoreAllMocks());

  it('shows the photo, where it is, how it matched and the other copies; Close hides it', () => {
    renderAiPreviewInspector(PHOTO);
    expect(pane().hidden).toBe(false);
    expect(byId('mgmt-pane-ai-rag').classList.contains('has-preview')).toBe(true);
    expect(pane().querySelector('img')?.getAttribute('src')).toBe('/api/media/thumbnail/7');
    expect(pane().querySelector('.kibf-pv-name')?.textContent).toBe('beach.jpg');
    expect(pane().querySelector('.kibf-also')?.textContent).toContain('The same photo is also in');
    expect(pane().querySelector('[data-kibf="also"]')?.textContent).toContain('Beach');
    press('close');
    expect(pane().hidden).toBe(true);
    expect(byId('mgmt-pane-ai-rag').classList.contains('has-preview')).toBe(false);
  });

  it('a document has an icon, not a picture; nothing chosen draws nothing', () => {
    renderAiPreviewInspector({ ...PHOTO, file_category: 'documents', file_name: 'a.pdf', also_at: [] });
    expect(pane().querySelector('img')).toBeNull();
    expect(pane().querySelector('.kibf-pv-img.is-file')).not.toBeNull();
    expect(pane().querySelector('.kibf-also')).toBeNull();
    renderAiPreviewInspector(null);
    expect(pane().querySelector('.kibf-pv-name')?.textContent).toBe('a.pdf');
  });

  it('downloads through the real download address and shares with a link', async () => {
    renderAiPreviewInspector(PHOTO);
    let href = '';
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function () {
      href = this.getAttribute('href');
    });
    press('download');
    await vi.waitFor(() => expect(href).toBe('/api/fs/download?path=%2Fmnt%2Fuser%2FPhotos%2FBeach%2Fbeach.jpg'));
    press('share');
    await vi.waitFor(() =>
      expect(share.openShareLinkModal).toHaveBeenCalledWith(
        '/mnt/user/Photos/Beach/beach.jpg',
        'beach.jpg',
        expect.anything()
      )
    );
  });

  it('opens the file, its folder and another copy’s folder', async () => {
    window.openFilePreviewModal = vi.fn();
    window.openFileManager = vi.fn();
    renderAiPreviewInspector(PHOTO);
    press('open');
    await vi.waitFor(() =>
      expect(window.openFilePreviewModal).toHaveBeenCalledWith(
        '/mnt/user/Photos/Beach/beach.jpg',
        'beach.jpg',
        expect.objectContaining({ fileId: 7, standbySafe: true })
      )
    );
    press('folder');
    await vi.waitFor(() => expect(window.openFileManager).toHaveBeenCalledWith('/mnt/user/Photos/Beach'));
    press('also');
    await vi.waitFor(() => expect(window.openFileManager).toHaveBeenCalledWith('/mnt/user/Backup/Beach'));
    delete window.openFilePreviewModal;
    delete window.openFileManager;
  });

  it('favourites and un-favourites, in words', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValueOnce({ is_favorite: true });
    renderAiPreviewInspector({ ...PHOTO });
    press('favourite');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Added "beach.jpg" to favorites', 'success'));
    expect(pane().querySelector('[data-kibf="favourite"]')?.textContent).toContain('Favorited');
    post.mockResolvedValueOnce({ is_favorite: false });
    press('favourite');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Removed "beach.jpg" from favorites', 'success'));
    post.mockRejectedValueOnce(new Error('offline'));
    press('favourite');
    await vi.waitFor(() => expect(showToast.mock.calls.at(-1)[1]).toBe('error'));
  });
});
