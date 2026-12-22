/** The Files picture viewer's info panel shows the people Photos found in the photo (same answer,
 *  same rules as Photos' viewer): only for a photo Kib's index knows, and only when there are any. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fakeImageLoads } from './helpers/fake-images.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showActionToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
}));
vi.mock('../components/file-manager.js', () => ({
  executeTransferWithConflictCheck: vi.fn(),
  openShareLinkModal: vi.fn(),
}));

const { api } = await import('../api.js');
const { openFilePreviewModal, closeFilePreviewModal } = await import('../components/file-preview-modal.js');
const { resetPhotoApi } = await import('../components/image-viewer/photo-api.js');

const q = (/** @type {string} */ s) => /** @type {HTMLElement|null} */ (document.querySelector(s));
const photo = (/** @type {string} */ name) => ({ name, path: `/mnt/user/Photos/${name}`, is_dir: false, size: 1000 });
const PHOTOS = [photo('a.jpg'), photo('b.jpg')];
const notFound = () => Object.assign(new Error('Not Found'), { status: 404, body: { detail: 'Not Found' } });
const asked = /** @type {string[]} */ ([]);

/** The server: the photo's details; Kib knows a.jpg only; the people found in a.jpg. */
function serve(/** @type {any} */ people) {
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    asked.push(url);
    if (url.startsWith('/api/fs/preview'))
      return { status: 'ok', type: 'image', size: 1000, ext: '.jpg', dimensions: '400 × 300', exif: {} };
    if (url.startsWith('/api/fs/photo/insights'))
      return url.includes('a.jpg') ? { indexed: true, caption: 'A walk' } : { indexed: false };
    if (url.startsWith('/api/photos/photo-people')) return people;
    if (url.startsWith('/api/fs/labels')) return { names: {}, items: {} };
    throw notFound();
  });
}
let undo = /** @type {Array<() => void>} */ ([]);

beforeEach(() => {
  resetPhotoApi();
  asked.length = 0;
  document.body.innerHTML = '';
  undo.push(fakeImageLoads({ width: 400, height: 300 }));
});
afterEach(() => {
  closeFilePreviewModal();
  undo.forEach((f) => f());
  undo = [];
  vi.restoreAllMocks();
});

describe("the Files picture viewer's people", () => {
  it('shows the faces Photos found, cut from the index picture, after what Kib sees', async () => {
    serve({ enabled: true, file_id: 9, people: [{ person_id: 1, name: 'Sam', box: [0.4, 0.2, 0.2, 0.2] }] });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await vi.waitFor(() => expect(q('#quicklook-inspector-content .iv-people')).not.toBeNull());
    const sec = /** @type {HTMLElement} */ (q('#quicklook-inspector-content .iv-people'));
    expect(sec.textContent).toContain('Sam');
    expect(/** @type {HTMLElement} */ (sec.querySelector('.pa-vi-face')).style.backgroundImage).toContain(
      '/api/media/thumbnail/9'
    );
    expect(sec.querySelector('[data-vi-name]')).toBeNull(); // names are given in Photos
    expect(asked).toContain('/api/photos/photo-people?path=%2Fmnt%2Fuser%2FPhotos%2Fa.jpg');
  });

  it('asks nothing for a photo the index does not know, and shows nothing when nobody is found', async () => {
    serve({ enabled: false, people: [] });
    await openFilePreviewModal(PHOTOS[1].path, PHOTOS[1].name, null, PHOTOS);
    await vi.waitFor(() => expect(asked.some((u) => u.startsWith('/api/fs/photo/insights'))).toBe(true));
    await new Promise((r) => setTimeout(r, 20));
    expect(asked.some((u) => u.startsWith('/api/photos/photo-people'))).toBe(false);
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await vi.waitFor(() => expect(asked.some((u) => u.startsWith('/api/photos/photo-people'))).toBe(true));
    await new Promise((r) => setTimeout(r, 20));
    expect(q('#quicklook-inspector-content .iv-people')).toBeNull();
  });
});
