/** The picture viewer inside Quick Look: shows at once, saves turns and marks, moves with care, stays accessible. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showActionToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const { api } = await import('../api.js');
const toast = await import('../toast.js');
const { openFilePreviewModal, closeFilePreviewModal, triggerCopy } =
  await import('../components/file-preview-modal.js');
const { resetPhotoApi } = await import('../components/image-viewer/photo-api.js');

const q = (/** @type {string} */ s) => /** @type {HTMLElement} */ (document.querySelector(s));
const key = (/** @type {string} */ k, extra = {}) =>
  window.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...extra }));
const tick = (ms = 10) => new Promise((r) => setTimeout(r, ms));
const PHOTOS = ['a.jpg', 'b.jpg', 'c.jpg'].map((name, i) => ({
  name,
  path: `/mnt/user/Photos/${name}`,
  is_dir: false,
  size: 1000,
  mtime: 1700000000 + i,
}));
const notFound = () => Object.assign(new Error('Not Found'), { status: 404, body: { detail: 'Not Found' } });

/** A server: /api/fs/preview answers; photo endpoints answer from `photo` or are missing (404). */
function serve(photo = {}, preview = {}) {
  return vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url.startsWith('/api/fs/preview')) {
      const name = decodeURIComponent(url).split('/').pop();
      return {
        status: 'ok',
        type: 'image',
        name,
        size: 1000,
        ext: '.jpg',
        dimensions: '4000 × 3000',
        exif: {},
        ...preview,
      };
    }
    for (const [prefix, answer] of Object.entries(photo)) {
      if (url.startsWith(prefix)) return typeof answer === 'function' ? answer(url) : answer;
    }
    if (url.startsWith('/api/fs/labels')) return { names: {}, items: {} };
    throw notFound();
  });
}

beforeEach(() => {
  resetPhotoApi();
  document.body.innerHTML = '';
  vi.mocked(toast.showToast).mockClear();
  vi.mocked(toast.showActionToast).mockClear();
});
afterEach(() => {
  closeFilePreviewModal();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe('the picture shows at once', () => {
  it('draws the screen copy (with its version) before the details arrive', async () => {
    let release = /** @type {any} */ (null);
    vi.spyOn(api, 'get').mockImplementation((url) => {
      if (url.startsWith('/api/fs/preview')) return new Promise((r) => (release = r));
      return Promise.reject(notFound());
    });
    const opened = openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    const img = /** @type {HTMLImageElement} */ (q('#quicklook-img'));
    expect(img).not.toBeNull();
    expect(img.getAttribute('src')).toContain('/api/fs/preview/image?path=%2Fmnt%2Fuser%2FPhotos%2Fa.jpg&max_dim=');
    expect(img.getAttribute('src')).toContain('&v=1700000000');
    release({ status: 'ok', type: 'image', size: 2048, ext: '.jpg', dimensions: '10 × 10', exif: { camera: 'X' } });
    await opened;
    expect(q('#quicklook-meta').textContent).toContain('10 × 10');
  });

  it('a strip of 300 photos keeps only a window of thumbnails, with the explorer addresses', async () => {
    serve();
    const many = Array.from({ length: 300 }, (_, i) => ({
      name: `p${i}.jpg`,
      path: `/mnt/user/P/p${i}.jpg`,
      is_dir: false,
      mtime: 1 + i,
    }));
    await openFilePreviewModal(many[150].path, many[150].name, null, many);
    const thumbs = document.querySelectorAll('#quicklook-filmstrip .quicklook-thumb-item');
    expect(thumbs.length).toBeLessThanOrEqual(40);
    expect(thumbs[0].tagName).toBe('BUTTON');
    const active = q('#quicklook-filmstrip .quicklook-thumb-item.active');
    expect(active.getAttribute('aria-current')).toBe('true');
    expect(active.querySelector('img').getAttribute('src')).toBe(
      '/api/fs/preview/image?path=%2Fmnt%2Fuser%2FP%2Fp150.jpg&thumb=1&v=151'
    );
  });

  it('says the position to screen readers and moves focus into the viewer and back', async () => {
    serve();
    const opener = document.createElement('button');
    document.body.append(opener);
    opener.focus();
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    expect(document.activeElement).toBe(q('#quicklook-modal-dialog'));
    key('ArrowRight');
    await tick();
    expect(q('#iv-live').textContent).toBe('2 of 3: b.jpg');
    expect(q('#iv-live').getAttribute('aria-live')).toBe('polite');
    closeFilePreviewModal();
    expect(document.activeElement).toBe(opener);
  });
});

describe('moving through a folder', () => {
  it('says so at the end of the folder instead of jumping back silently', async () => {
    serve();
    await openFilePreviewModal(PHOTOS[2].path, PHOTOS[2].name, null, PHOTOS);
    key('ArrowRight');
    await tick();
    expect(q('#quicklook-title-text').textContent).toBe('c.jpg');
    expect(q('#iv-hint').hidden).toBe(false);
    expect(q('#iv-hint').textContent).toContain('last photo');
    key('ArrowRight');
    await tick();
    expect(q('#quicklook-title-text').textContent).toBe('a.jpg');
  });

  it('arrow keys pan a zoomed photo instead of changing photo', async () => {
    serve();
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    const size = (/** @type {HTMLElement} */ el, w, h) => {
      Object.defineProperty(el, 'clientWidth', { configurable: true, value: w });
      Object.defineProperty(el, 'clientHeight', { configurable: true, value: h });
    };
    size(q('#quicklook-viewport'), 1000, 600);
    size(q('#quicklook-img'), 900, 600);
    q('#ql-zoom-in').click();
    q('#ql-zoom-in').click();
    key('ArrowRight');
    await tick();
    expect(q('#quicklook-title-text').textContent).toBe('a.jpg');
    expect(q('#quicklook-img').style.transform).toMatch(/translate3d\(-\d/);
  });
});

describe('turning saves the file', () => {
  it('saves a quarter turn with Undo and shows the new picture', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    serve();
    const post = vi
      .spyOn(api, 'post')
      .mockResolvedValue({ status: 'ok', method: 'exif_orientation', undo: { token: 'turn-1', expires: 1 } });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    q('#ql-rotate-cw').click();
    expect(q('#quicklook-img').style.transform).toContain('rotate(90deg)'); // shown at once
    await vi.advanceTimersByTimeAsync(1000);
    expect(post).toHaveBeenCalledWith('/api/fs/image/rotate', { path: PHOTOS[0].path, turns: 1 });
    expect(toast.showActionToast).toHaveBeenCalledWith('Turned and saved.', 'Undo', expect.any(Function));
    // Undo sends the token back
    post.mockResolvedValue({ status: 'ok' });
    await vi.mocked(toast.showActionToast).mock.calls[0][2]();
    expect(post).toHaveBeenLastCalledWith('/api/fs/image/rotate/undo', { path: PHOTOS[0].path, token: 'turn-1' });
  });

  it('several quick presses become one save; mirror travels along', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    serve();
    const post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'ok', undo: { token: 't' } });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    q('#ql-rotate-ccw').click();
    q('#ql-flip-h').click();
    await vi.advanceTimersByTimeAsync(1000);
    expect(post.mock.calls.filter((c) => c[0] === '/api/fs/image/rotate')).toHaveLength(1);
    // shown: mirrored, then three quarter turns right; the server turns first: one right, then the mirror
    expect(post).toHaveBeenCalledWith('/api/fs/image/rotate', { path: PHOTOS[0].path, turns: 1, flip: 'h' });
  });

  it('a file too large to keep for Undo is saved without an Undo button', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    serve();
    vi.spyOn(api, 'post').mockResolvedValue({ status: 'ok', undo: null });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    q('#ql-rotate-cw').click();
    await vi.advanceTimersByTimeAsync(1000);
    expect(toast.showActionToast).not.toHaveBeenCalled();
    expect(toast.showToast).toHaveBeenCalledWith('Turned and saved.', 'success');
  });

  it('a format the server only turns as an edit: its sentence, the picture back, and Edit instead', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    serve({ '/api/fs/photo/meta': { favourite: false, rating: 0, tags: [], caption: '', edit: null } });
    const said = 'This picture would lose quality if it were turned in the file. Save the turn as an edit instead.';
    vi.spyOn(api, 'post').mockRejectedValue(
      Object.assign(new Error(said), { status: 415, error: 'photo_edit_instead', body: { detail: 'x' } })
    );
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    q('#ql-rotate-cw').click();
    await vi.advanceTimersByTimeAsync(1000);
    expect(q('#quicklook-img').style.transform).not.toContain('rotate(90deg)');
    expect(toast.showActionToast).toHaveBeenCalledWith(said, 'Edit instead', expect.any(Function));
  });

  it('on a server without the turn route it turns for viewing and says so', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    serve();
    vi.spyOn(api, 'post').mockRejectedValue(notFound());
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    q('#ql-rotate-cw').click();
    await vi.advanceTimersByTimeAsync(1000);
    expect(toast.showToast).toHaveBeenCalledWith("Turned for viewing only: this server can't save turns yet.", 'info');
  });
});

describe('marks: favourite and stars', () => {
  it('F and the number keys save to the photo sidecar', async () => {
    serve({ '/api/fs/photo/meta': { favourite: false, rating: 0, tags: [], caption: '' } });
    const put = vi.spyOn(api, 'put').mockImplementation(async (_url, body) => body);
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    expect(q('#ql-fav-btn').hidden).toBe(false);
    key('f');
    await tick();
    const metaUrl = `/api/fs/photo/meta?path=${encodeURIComponent(PHOTOS[0].path)}`;
    expect(put).toHaveBeenCalledWith(metaUrl, { favourite: true });
    expect(q('#ql-fav-btn').getAttribute('aria-pressed')).toBe('true');
    key('4');
    await tick();
    expect(put).toHaveBeenLastCalledWith(metaUrl, { rating: 4 });
    q('#ql-info-toggle').click();
    expect(q('#ql-info-toggle').getAttribute('aria-pressed')).toBe('true');
    expect(document.querySelectorAll('.iv-star.is-on').length).toBe(4);
  });

  it('without the marks endpoint, F stays full screen and the heart is hidden', async () => {
    serve();
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    expect(q('#ql-fav-btn').hidden).toBe(true);
    key('f');
    expect(q('#quicklook-modal-dialog').classList.contains('maximized')).toBe(true);
  });

  it('shows what Kib found, the place on a map drawn here, and the look-alikes count', async () => {
    serve({
      '/api/fs/photo/insights': {
        caption: 'A dog on a beach',
        tags: ['dog', 'beach'],
        ocr_text: 'NO SWIMMING',
        place: { name: 'Lisbon', country: 'Portugal', lat: 38.72, lon: -9.14 },
        similar_count: 3,
        duplicate_of: ['/mnt/user/Backup/a.jpg', '/mnt/user/Old/a.jpg'],
      },
    });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    const panel = q('#quicklook-inspector-content');
    expect(panel.textContent).toContain('A dog on a beach');
    expect(panel.textContent).toContain('NO SWIMMING');
    expect(panel.textContent).toContain('Lisbon, Portugal');
    expect(panel.querySelector('.iv-map svg')).not.toBeNull();
    expect(panel.textContent).toContain('3 look-alikes among your photos');
    expect(panel.textContent).toContain('The same picture as a.jpg and 1 other');
    expect(q('#quicklook-img').getAttribute('alt')).toBe('A dog on a beach');
  });
});

describe('pairs', () => {
  it('a RAW+JPEG pair is one photo with a badge', async () => {
    const files = [...PHOTOS, { name: 'a.dng', path: '/mnt/user/Photos/a.dng', is_dir: false, mtime: 5 }];
    serve({
      '/api/fs/photo/pairs': {
        folder: '/mnt/user/Photos',
        asleep: false,
        groups: [
          {
            primary: '/mnt/user/Photos/a.jpg',
            members: ['/mnt/user/Photos/a.jpg', '/mnt/user/Photos/a.dng'],
            kind: 'raw_jpeg',
            raw: ['/mnt/user/Photos/a.dng'],
          },
        ],
      },
    });
    await openFilePreviewModal(files[0].path, files[0].name, null, files);
    await tick();
    expect(q('#quicklook-counter-pill').textContent).toBe('1 / 3');
    expect(q('#iv-badges').textContent).toContain('RAW+JPEG');
    expect(q('#quicklook-filmstrip .iv-strip-badge').textContent).toBe('RAW');
  });
});

describe('what the server says about the picture', () => {
  it('a Motion Photo (its clip inside the file) gets the Live badge', async () => {
    serve({
      '/api/fs/photo/pairs': {
        groups: [{ primary: PHOTOS[0].path, members: [PHOTOS[0].path], kind: 'motion', video: 'embedded', raw: [] }],
      },
    });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    expect(q('#iv-badges [data-badge="live"]')).not.toBeNull();
  });

  it('details that came while the drive slept are asked again once the picture is in', async () => {
    let asked = 0;
    const get = serve({}, {});
    get.mockImplementation(async (url) => {
      if (url.startsWith('/api/fs/preview')) {
        asked += 1;
        return asked === 1
          ? { status: 'ok', type: 'image', ext: '.jpg', size: 1000, metadata_deferred: true }
          : {
              status: 'ok',
              type: 'image',
              ext: '.jpg',
              size: 1000,
              width: 3000,
              height: 4000,
              dimensions: '3000 × 4000',
            };
      }
      if (url.startsWith('/api/fs/labels')) return { names: {}, items: {} };
      throw notFound();
    });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    expect(asked).toBe(1);
    const img = /** @type {HTMLImageElement} */ (q('#quicklook-img'));
    Object.defineProperty(img, 'naturalWidth', { value: 768, configurable: true });
    Object.defineProperty(img, 'naturalHeight', { value: 1024, configurable: true });
    img.dispatchEvent(new Event('load'));
    await tick();
    expect(asked).toBe(2);
    expect(q('#quicklook-meta').textContent).toContain('3000 × 4000');
  });

  it('the orientation is said in words the server chose', async () => {
    serve(
      {},
      {
        orientation: {
          value: 6,
          label: 'Turned a quarter right',
          text: { msg_key: 'srv.photo_orient_quarter_right', params: {} },
        },
      }
    );
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    expect(q('#quicklook-inspector-content').textContent).toContain('Turned a quarter right');
  });
});

describe('file actions', () => {
  it('Delete moves the photo to the Recycle Bin with Undo and shows the next one', async () => {
    serve();
    const post = vi
      .spyOn(api, 'post')
      .mockImplementation(async (url) => (url === '/api/fs/delete' ? { trash_id: 'bin-7' } : { status: 'ok' }));
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    key('Delete');
    await tick(30);
    expect(post).toHaveBeenCalledWith('/api/fs/delete', { path: PHOTOS[0].path });
    expect(q('#quicklook-title-text').textContent).toBe('b.jpg');
    expect(q('#quicklook-counter-pill').textContent).toBe('1 / 2');
    const [, undoLabel, undo] = vi.mocked(toast.showActionToast).mock.calls[0];
    expect(undoLabel).toBe('Undo');
    await undo();
    expect(post).toHaveBeenLastCalledWith('/api/fs/trash/restore', { item_id: 'bin-7' });
  });

  it('copies the picture as PNG (the type the clipboard takes)', async () => {
    serve();
    const write = vi.fn().mockResolvedValue(undefined);
    const items = [];
    vi.stubGlobal(
      'ClipboardItem',
      class {
        constructor(/** @type {any} */ data) {
          items.push(Object.keys(data));
          Object.values(data).forEach((p) => Promise.resolve(p).catch(() => {}));
        }
      }
    );
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { write, writeText: vi.fn() } });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await triggerCopy();
    expect(items).toEqual([['image/png']]);
    expect(write).toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it('the More menu lists every action, as menu items', async () => {
    serve();
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    q('#ql-more-btn').click();
    const menu = q('.iv-menu');
    expect(menu.getAttribute('role')).toBe('menu');
    const labels = Array.from(menu.querySelectorAll('[role^="menuitem"]')).map((b) => b.textContent);
    for (const l of [
      'Slideshow (P)',
      'Share link',
      'Rename',
      'Move to…',
      'Move to Recycle Bin',
      'Download original',
      'Copy image',
    ])
      expect(labels).toContain(l);
    expect(q('#ql-more-btn').getAttribute('aria-expanded')).toBe('true');
  });
});

describe('slideshow and full screen', () => {
  it('P starts a slideshow that moves on by itself and goes full screen', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    serve();
    const fs = vi.fn().mockResolvedValue(undefined);
    document.documentElement.requestFullscreen = fs;
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    key('p');
    expect(q('.iv-show-bar')).not.toBeNull();
    expect(q('#ql-slideshow-btn').getAttribute('aria-pressed')).toBe('true');
    expect(fs).toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(5100);
    expect(q('#quicklook-title-text').textContent).toBe('b.jpg');
    key('Escape'); // ends the slideshow first, the viewer stays
    expect(q('.iv-show-bar')).toBeNull();
    expect(q('#quicklook-modal-overlay')).not.toBeNull();
    // @ts-ignore
    delete document.documentElement.requestFullscreen;
  });
});

describe('the sleeping-disk preview', () => {
  it('does not list the folder (that would wake the disk), and the next photo shows its own picture', async () => {
    const get = serve();
    await openFilePreviewModal(
      PHOTOS[0].path,
      PHOTOS[0].name,
      { standbySafe: true, thumbnailUrl: '/api/media/thumbnail/1', excerpt: '' },
      PHOTOS
    );
    expect(get.mock.calls.some(([u]) => String(u).startsWith('/api/browse'))).toBe(false);
    expect(q('#btn-quicklook-wake-load')).not.toBeNull();
    key('ArrowRight');
    await tick();
    // b.jpg is not the sleeping-disk file: it loads as itself, not with a.jpg's thumbnail
    expect(q('#btn-quicklook-wake-load')).toBeNull();
    expect(q('#quicklook-img').getAttribute('src')).toContain('b.jpg');
  });

  it('with no list given, opens alone without browsing the folder', async () => {
    const get = serve();
    window.getActiveFmInstance = () => ({ fileList: [{ name: 'other.jpg', path: '/elsewhere/other.jpg' }] });
    await openFilePreviewModal('/mnt/user/Photos/a.jpg', 'a.jpg', { standbySafe: true, thumbnailUrl: '/t' });
    expect(get.mock.calls.some(([u]) => String(u).startsWith('/api/browse'))).toBe(false);
    expect(q('#quicklook-counter-pill').style.display).toBe('none');
    // @ts-ignore
    delete window.getActiveFmInstance;
  });
});
