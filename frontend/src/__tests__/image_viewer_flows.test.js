/** The picture viewer in its window: detail past the screen copy, keys, gestures, panels, pairs, file actions. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fakeImageLoads, fakeCanvas, sizeOf, pointer } from './helpers/fake-images.js';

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
const { t } = await import('../i18n.js');
const toast = await import('../toast.js');
const fm = await import('../components/file-manager.js');
const { openFilePreviewModal, closeFilePreviewModal } = await import('../components/file-preview-modal.js');
const { resetPhotoApi } = await import('../components/image-viewer/photo-api.js');

const q = (/** @type {string} */ s) => /** @type {HTMLElement} */ (document.querySelector(s));
const key = (/** @type {string} */ k, extra = {}) =>
  window.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...extra }));
const tick = (ms = 10) => new Promise((r) => setTimeout(r, ms));
const photo = (/** @type {string} */ name, i = 0) => ({
  name,
  path: `/mnt/user/Photos/${name}`,
  is_dir: false,
  size: 1000,
  mtime: 1700000000 + i,
});
const PHOTOS = ['a.jpg', 'b.jpg', 'c.jpg'].map(photo);
const notFound = () => Object.assign(new Error('Not Found'), { status: 404, body: { detail: 'Not Found' } });
const title = () => q('#quicklook-title-text').textContent;
const chip = () => q('#iv-res-chip');
const imgSrc = () => String(q('#quicklook-img').getAttribute('src'));

/** A server: /api/fs/preview answers; photo endpoints answer from `photo` or are missing (404). */
function serve(/** @type {Record<string, any>} */ photo = {}, /** @type {any} */ preview = {}) {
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
        ...(typeof preview === 'function' ? preview(url) : preview),
      };
    }
    for (const [prefix, answer] of Object.entries(photo)) {
      if (url.startsWith(prefix)) return typeof answer === 'function' ? answer(url) : answer;
    }
    if (url.startsWith('/api/fs/labels')) return { names: {}, items: {} };
    throw notFound();
  });
}
const MARKS = { '/api/fs/photo/meta': { favourite: false, rating: 0, tags: [], caption: '' } };

/** Lays out the picture area: a 1000 x 600 viewport, the picture fitted at 1000 x 750 shown as 800 x 600. */
function layout() {
  sizeOf(q('#quicklook-viewport'), 1000, 600);
  sizeOf(q('#quicklook-img'), 800, 600);
}
/** @type {Array<() => void>} */
let undo = [];

beforeEach(() => {
  resetPhotoApi();
  document.body.innerHTML = '';
  vi.mocked(toast.showToast).mockClear();
  vi.mocked(toast.showActionToast).mockClear();
  vi.mocked(toast.showConfirmToast).mockReset();
  vi.mocked(toast.showPromptToast).mockReset();
  HTMLElement.prototype.setPointerCapture = vi.fn();
  undo.push(fakeImageLoads({ width: 1000, height: 750 }));
});
afterEach(() => {
  closeFilePreviewModal();
  undo.forEach((f) => f());
  undo = [];
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  // @ts-ignore
  delete HTMLElement.prototype.setPointerCapture;
});

describe('detail past the screen copy', () => {
  it('zooming in loads the original file and says which picture is shown', async () => {
    serve();
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    layout();
    expect(chip().hidden).toBe(true);
    q('#ql-zoom-in').click();
    expect(chip().hidden).toBe(false);
    expect(chip().textContent).toBe(t('iv.src_screen'));
    q('#ql-zoom-in').click();
    // the detail waits 160 ms for the zoom to settle, then loads: wait for it, not a fixed time (a busy machine)
    await vi.waitFor(() => expect(imgSrc()).toBe('/api/fs/download?path=%2Fmnt%2Fuser%2FPhotos%2Fa.jpg'), {
      timeout: 5000,
    });
    expect(chip().textContent).toBe(t('iv.src_original'));
    expect(q('#quicklook-zoom-pill').textContent).toMatch(/^\d+%$/);
    // the pill goes back to fit
    q('#quicklook-zoom-pill').click();
    expect(q('#quicklook-zoom-pill').textContent).toBe(t('preview.fit'));
    expect(chip().hidden).toBe(true);
  });

  it('a HEIC file: the full size the server makes; a capped one says so; a failed one too', async () => {
    const heic = [photo('IMG_1.HEIC'), photo('IMG_2.HEIC', 1)];
    const restore = undo.pop();
    restore?.();
    undo.push(fakeImageLoads({ width: 1000, height: 750, fail: (u) => u.includes('IMG_2') && !u.includes('max_dim') }));
    serve({}, (/** @type {string} */ url) => (url.includes('IMG_2') ? { full_capped_at: 8000 } : {}));
    await openFilePreviewModal(heic[0].path, heic[0].name, null, heic);
    await tick();
    layout();
    q('#ql-zoom-in').click();
    q('#ql-zoom-in').click();
    await vi.waitFor(
      () => expect(imgSrc()).toContain('/api/fs/image?path=%2Fmnt%2Fuser%2FPhotos%2FIMG_1.HEIC&size=full'),
      { timeout: 5000 }
    );
    expect(chip().textContent).toBe(t('iv.src_full', '', { format: 'HEIC' }));
    q('#ql-nav-next').click(); // the arrow keys pan a zoomed photo
    await tick();
    expect(title()).toBe('IMG_2.HEIC');
    layout();
    q('#ql-zoom-in').click();
    q('#ql-zoom-in').click();
    // the full size and the plain preview both failed: the screen copy stays and says so
    await vi.waitFor(() => expect(chip().textContent).toBe(t('iv.src_failed')), { timeout: 5000 });
  });

  it('on mobile data a big original is loaded only when the person says so', async () => {
    Object.defineProperty(navigator, 'connection', { configurable: true, value: { type: 'cellular' } });
    undo.push(() => delete (/** @type {any} */ (navigator).connection));
    serve({}, { size: 40 * 1024 * 1024 });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    layout();
    q('#ql-zoom-in').click();
    q('#ql-zoom-in').click();
    await vi.waitFor(() => expect(toast.showConfirmToast).toHaveBeenCalledTimes(1), { timeout: 5000 });
    expect(imgSrc()).toContain('max_dim='); // nothing loaded before the answer
    const [, , ok, no] = vi.mocked(toast.showConfirmToast).mock.calls[0];
    no();
    expect(chip().textContent).toBe(t('iv.src_declined'));
    ok();
    await tick();
    expect(imgSrc()).toContain('/api/fs/download?path=');
    expect(chip().textContent).toBe(t('iv.src_original'));
  });

  it('a very large photo is drawn from tiles; without tiles it falls back to the original', async () => {
    const canvas = fakeCanvas();
    undo.push(canvas.restore);
    const request = vi.spyOn(api, 'request').mockResolvedValue(
      /** @type {any} */ ({
        ok: true,
        text: async () => JSON.stringify({ tiles: true, width: 12000, height: 9000, tile_size: 512 }),
      })
    );
    serve({}, { tiles_url: '/api/fs/image/tiles?path=x', dimensions: '12000 × 9000' });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    layout();
    q('#ql-zoom-in').click();
    q('#ql-zoom-in').click();
    await vi.waitFor(() => expect(request).toHaveBeenCalledWith('/api/fs/image/tiles?path=x', { method: 'GET' }), {
      timeout: 5000,
    });
    expect(q('#quicklook-viewport canvas.iv-tiles')).not.toBeNull();
    expect(chip().textContent).toBe(t('iv.src_tiles'));
    // turning hides the tiles (they don't turn)
    q('#ql-rotate-cw').click();
    expect(q('canvas.iv-tiles').classList.contains('is-hidden')).toBe(true);
    // the next photo: its tile answer is no description at all
    request.mockResolvedValue(/** @type {any} */ ({ ok: true, text: async () => '' }));
    vi.spyOn(api, 'post').mockResolvedValue({ status: 'ok' });
    key('ArrowRight');
    await tick();
    expect(q('canvas.iv-tiles')).toBeNull();
    layout();
    q('#ql-zoom-in').click();
    q('#ql-zoom-in').click();
    await vi.waitFor(() => expect(imgSrc()).toContain('/api/fs/download?path='), { timeout: 5000 });
  });

  it('1:1 shows one photo pixel per screen pixel and Z goes back and forth', async () => {
    serve();
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    layout();
    q('#ql-actual-size').click();
    expect(q('#quicklook-img').style.transform).toContain('scale(5)'); // 4000 px in 800
    expect(q('#quicklook-zoom-pill').textContent).toBe('100%');
    key('z');
    expect(q('#quicklook-img').style.transform).toContain('scale(1)');
    key('Z');
    expect(q('#quicklook-img').style.transform).toContain('scale(5)');
    key('0'); // no marks on this server: 0 fits
    expect(q('#quicklook-img').style.transform).toContain('scale(1)');
    key('1'); // and 1 is full size
    expect(q('#quicklook-img').style.transform).toContain('scale(5)');
    key('-');
    key('_');
    key('=');
    key('+');
    expect(q('#quicklook-img').style.transform).toContain('scale(5)');
  });
});

describe('when the picture does not load', () => {
  it('tries the file itself, then says it cannot be shown', async () => {
    undo.pop()?.();
    undo.push(fakeImageLoads({ fail: () => true }));
    serve();
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    expect(imgSrc()).toBe('/api/fs/download?path=%2Fmnt%2Fuser%2FPhotos%2Fa.jpg');
    await tick();
    expect(q('#iv-hint').hidden).toBe(false);
    expect(q('#iv-hint').textContent).toBe(t('iv.load_failed'));
  });

  it('an edited photo whose edited copy fails shows the plain screen copy', async () => {
    undo.pop()?.();
    undo.push(fakeImageLoads({ fail: (u) => u.includes('edited=1') }));
    serve({ '/api/fs/photo/meta': { favourite: false, rating: 0, edited: true, edit: { rotate: 90 } } });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    expect(imgSrc()).toContain('/api/fs/preview/image?path=%2Fmnt%2Fuser%2FPhotos%2Fa.jpg&max_dim=');
    expect(q('#quicklook-img').dataset.edited).toBe('0');
  });

  it('details that fail leave the picture and say so', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url.startsWith('/api/fs/preview')) throw new Error('drive gone');
      throw notFound();
    });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    expect(q('#quicklook-img')).not.toBeNull();
    expect(q('#quicklook-meta').textContent).toBe(t('iv.details_failed', '', { error: 'drive gone' }));
  });
});

describe('mouse, wheel and touch', () => {
  it('the wheel zooms, a trackpad pans a zoomed photo, a double-click toggles', async () => {
    serve();
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    layout();
    const vp = q('#quicklook-viewport');
    vp.dispatchEvent(new WheelEvent('wheel', { deltaY: -300, cancelable: true }));
    const zoomed = q('#quicklook-img').style.transform;
    expect(zoomed).not.toContain('scale(1)');
    vp.dispatchEvent(new WheelEvent('wheel', { deltaX: 40, deltaY: 0, cancelable: true }));
    expect(q('#quicklook-img').style.transform).toMatch(/translate3d\(-40px/);
    vp.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    expect(q('#quicklook-img').style.transform).toContain('scale(1)');
    vp.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    expect(q('#quicklook-img').style.transform).toContain('scale(2.5)');
  });

  it('a swipe changes photo, a swipe up opens the details, a swipe down closes', async () => {
    serve();
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    const vp = q('#quicklook-viewport');
    vp.dispatchEvent(pointer('pointerdown', 600, 300));
    vp.dispatchEvent(pointer('pointerup', 300, 300));
    await tick();
    expect(title()).toBe('b.jpg');
    vp.dispatchEvent(pointer('pointerdown', 300, 400));
    vp.dispatchEvent(pointer('pointerup', 300, 200));
    expect(q('#quicklook-inspector').classList.contains('open')).toBe(true);
    vp.dispatchEvent(pointer('pointerdown', 300, 100));
    vp.dispatchEvent(pointer('pointerup', 300, 300));
    expect(q('#quicklook-modal-overlay')).toBeNull();
  });

  it('the arrows on the picture move, and the first photo says so before going round', async () => {
    serve();
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    q('#ql-nav-prev').click();
    expect(q('#iv-hint').textContent).toBe(t('iv.start_hint'));
    q('#ql-nav-prev').click();
    await tick();
    expect(title()).toBe('c.jpg');
    q('#ql-nav-next').click();
    await tick();
    expect(title()).toBe('c.jpg'); // the last one: says so first
    key('PageUp');
    await tick();
    expect(title()).toBe('b.jpg');
    key('PageDown');
    await tick();
    expect(title()).toBe('c.jpg');
    key('Home');
    await tick();
    expect(title()).toBe('a.jpg');
    key('End');
    await tick();
    expect(title()).toBe('c.jpg');
  });
});

describe('keys', () => {
  it('turns with R, opens details with I, full screen with M; Space closes', async () => {
    serve();
    vi.spyOn(api, 'post').mockResolvedValue({ status: 'ok' });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    key('r');
    expect(q('#quicklook-img').style.transform).toContain('rotate(90deg)');
    key('R', { shiftKey: true });
    expect(q('#quicklook-img').style.transform).toContain('rotate(0deg)');
    key('R');
    expect(q('#quicklook-img').style.transform).toContain('rotate(90deg)');
    key('i');
    expect(q('#ql-info-toggle').getAttribute('aria-pressed')).toBe('true');
    key('I');
    expect(q('#ql-info-toggle').getAttribute('aria-pressed')).toBe('false');
    key('m');
    expect(q('#quicklook-modal-dialog').classList.contains('maximized')).toBe(true);
    key('M');
    expect(q('#quicklook-modal-dialog').classList.contains('maximized')).toBe(false);
    key('2'); // no marks here: not the viewer's
    key('q', { altKey: true });
    key(' ');
    expect(q('#quicklook-modal-overlay')).toBeNull();
  });

  it('a focused list or button keeps its own keys; Ctrl+C copies the picture', async () => {
    serve();
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    const sel = document.createElement('select');
    q('#quicklook-modal-dialog').append(sel);
    sel.focus();
    key('ArrowRight');
    await tick();
    expect(title()).toBe('a.jpg');
    q('#ql-zoom-in').focus();
    key(' ');
    expect(q('#quicklook-modal-overlay')).not.toBeNull();
    Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true });
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
    key('c', { ctrlKey: true });
    await tick();
    expect(writeText).toHaveBeenCalledWith(PHOTOS[0].path); // no picture clipboard here: the path
    key('x', { metaKey: true }); // other shortcuts are not the viewer's
    // @ts-ignore
    delete navigator.clipboard;
    // @ts-ignore
    delete window.isSecureContext;
  });

  it('Space pauses a running slideshow instead of closing', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    serve();
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    q('#ql-slideshow-btn').click();
    key(' ');
    expect(q('.iv-show-bar [data-show="pause"]').getAttribute('aria-label')).toBe(t('iv.show_resume'));
    expect(q('#quicklook-modal-overlay')).not.toBeNull();
    // at the end of the folder a slideshow goes round without asking
    key('End');
    await tick();
    key(' ');
    await vi.advanceTimersByTimeAsync(5100);
    expect(title()).toBe('a.jpg');
    key('P');
    expect(q('.iv-show-bar')).toBeNull();
  });
});

describe('marks', () => {
  it('a mark that fails to save is put back and the reason said', async () => {
    serve(MARKS);
    vi.spyOn(api, 'put').mockRejectedValue(Object.assign(new Error('read-only'), { status: 500 }));
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    q('#ql-fav-btn').click();
    expect(q('#ql-fav-btn').getAttribute('aria-pressed')).toBe('true'); // shown at once
    await tick();
    expect(q('#ql-fav-btn').getAttribute('aria-pressed')).toBe('false');
    expect(toast.showToast).toHaveBeenCalledWith(t('iv.mark_failed', '', { error: 'read-only' }), 'error');
  });

  it('stars and favourites say what was saved; stars from the details panel too', async () => {
    serve(MARKS);
    const put = vi.spyOn(api, 'put').mockImplementation(async (_u, b) => b);
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    key('0');
    await tick();
    expect(toast.showToast).toHaveBeenLastCalledWith(t('iv.rated', '', { n: 0 }), 'success');
    key('F');
    await tick();
    expect(toast.showToast).toHaveBeenLastCalledWith(t('iv.fav_added'), 'success');
    key('f');
    await tick();
    expect(toast.showToast).toHaveBeenLastCalledWith(t('iv.fav_removed'), 'success');
    /** @type {HTMLElement} */ (q('#quicklook-inspector-content [data-rate="3"]')).click();
    await tick();
    expect(put).toHaveBeenLastCalledWith(expect.stringContaining('/api/fs/photo/meta'), { rating: 3 });
  });

  it('without the marks endpoint the heart says the server cannot save them', async () => {
    serve();
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    q('#ql-fav-btn').click();
    expect(toast.showToast).toHaveBeenCalledWith(t('iv.marks_unavailable'), 'info');
  });

  it('a colour label is saved from the details panel', async () => {
    serve();
    const put = vi.spyOn(api, 'put').mockResolvedValue({ names: {}, items: { [PHOTOS[0].path]: 'blue' } });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    /** @type {HTMLElement} */ (q('#quicklook-inspector-content [data-label-pick="blue"]')).click();
    await tick();
    expect(put).toHaveBeenCalledWith('/api/fs/labels', expect.objectContaining({ colour: 'blue' }));
  });

  it('an HDR photo on an HDR screen shows the original file', async () => {
    vi.stubGlobal('matchMedia', (/** @type {string} */ m) => ({ matches: m.includes('dynamic-range') }));
    serve({ '/api/fs/photo/insights': { hdr: true } });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    expect(q('#quicklook-img').classList.contains('is-hdr')).toBe(true);
    expect(imgSrc()).toBe('/api/fs/download?path=%2Fmnt%2Fuser%2FPhotos%2Fa.jpg');
  });
});

describe('pairs: bursts and Live photos', () => {
  it('a burst opens up into the strip', async () => {
    const files = [...PHOTOS, photo('a_2.jpg', 4), photo('a_3.jpg', 5)];
    const members = [files[0].path, files[3].path, files[4].path];
    serve({ '/api/fs/photo/pairs': { groups: [{ primary: files[0].path, members, kind: 'burst' }] } });
    await openFilePreviewModal(files[0].path, files[0].name, null, files);
    await tick();
    expect(q('#quicklook-counter-pill').textContent).toBe('1 / 3');
    expect(q('#quicklook-filmstrip .iv-strip-badge').textContent).toBe('×3');
    q('#iv-badges [data-badge="burst"]').click();
    expect(q('#quicklook-counter-pill').textContent).toBe('1 / 5');
    expect(q('#iv-hint').textContent).toBe(t('iv.burst_shown', '', { n: 3 }));
    expect(q('#quicklook-inspector-content').textContent).toContain('a_2.jpg');
    q('#iv-badges [data-badge="burst"]').click(); // all shown already
    expect(q('#quicklook-counter-pill').textContent).toBe('1 / 5');
  });

  it('a Live photo plays while pointed at and stops when the pointer leaves', async () => {
    const play = vi.fn().mockResolvedValue(undefined);
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(play);
    const files = [...PHOTOS, { ...photo('a.mov', 3) }];
    serve({
      '/api/fs/photo/pairs': {
        groups: [{ primary: files[0].path, members: [files[0].path, files[3].path], kind: 'live' }],
      },
    });
    await openFilePreviewModal(files[0].path, files[0].name, null, files);
    await tick();
    const live = q('#iv-badges [data-badge="live"]');
    live.dispatchEvent(new Event('pointerover', { bubbles: true }));
    const video = /** @type {HTMLVideoElement} */ (q('#quicklook-viewport video.iv-motion'));
    expect(video.getAttribute('src')).toBe('/api/fs/photo/motion?path=%2Fmnt%2Fuser%2FPhotos%2Fa.jpg');
    expect(play).toHaveBeenCalled();
    live.dispatchEvent(new MouseEvent('pointerout', { bubbles: true, relatedTarget: document.body }));
    expect(q('video.iv-motion')).toBeNull();
    // a key press plays it once, to the end
    live.dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 0 }));
    expect(q('video.iv-motion')).not.toBeNull();
    q('video.iv-motion').dispatchEvent(new Event('ended'));
    expect(q('video.iv-motion')).toBeNull();
    // a touch: held, then let go
    live.dispatchEvent(new Event('pointerover', { bubbles: true }));
    live.dispatchEvent(pointer('pointerup', 0, 0));
    expect(q('video.iv-motion')).toBeNull();
    // a double-click on the badge does not zoom
    live.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    expect(q('#quicklook-img').style.transform).toContain('scale(1)');
  });
});

describe('turning: what the server says', () => {
  it('a refusal turns the picture back and gives the reason; a failed Undo too', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    serve();
    const post = vi.spyOn(api, 'post').mockRejectedValue(Object.assign(new Error('locked'), { status: 409 }));
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    q('#ql-flip-h').click();
    await vi.advanceTimersByTimeAsync(1000);
    expect(q('#quicklook-img').style.transform).toContain('scaleX(1)');
    expect(toast.showToast).toHaveBeenCalledWith(t('iv.rotate_failed', '', { error: 'locked' }), 'error');
    post.mockResolvedValue({ status: 'ok', width: 3000, height: 4000, undo: { token: 'tk' } });
    q('#ql-rotate-cw').click();
    await vi.advanceTimersByTimeAsync(1000);
    await vi.advanceTimersByTimeAsync(20); // the new picture arrives
    expect(imgSrc()).toMatch(/&v=k/); // a new version: no old picture from the cache
    post.mockRejectedValue(new Error('expired'));
    await vi.mocked(toast.showActionToast).mock.calls[0][2]();
    expect(toast.showToast).toHaveBeenLastCalledWith(t('iv.rotate_failed', '', { error: 'expired' }), 'error');
    post.mockResolvedValue({ status: 'ok' });
    await vi.mocked(toast.showActionToast).mock.calls[0][2]();
    expect(toast.showToast).toHaveBeenLastCalledWith(t('iv.rotate_undone'), 'success');
  });

  it('a turn waiting to be saved is saved when moving on', async () => {
    serve();
    const post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'ok' });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    q('#ql-rotate-ccw').click();
    key('ArrowRight');
    expect(post).toHaveBeenCalledWith('/api/fs/image/rotate', { path: PHOTOS[0].path, turns: 3 });
  });

  it('"Edit instead" opens crop and straighten with the turn made, and Save keeps it', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const canvas = fakeCanvas();
    undo.push(canvas.restore);
    serve({ '/api/fs/photo/meta': { favourite: false, rating: 0, edit: { rotate: 90, straighten: 2 } } });
    vi.spyOn(api, 'post').mockRejectedValue(
      Object.assign(new Error('Would lose quality'), { status: 415, error: 'photo_edit_instead' })
    );
    const put = vi.spyOn(api, 'put').mockResolvedValue({ edit: { rotate: 180 }, edited: true });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await vi.advanceTimersByTimeAsync(20);
    q('#ql-rotate-cw').click();
    await vi.advanceTimersByTimeAsync(1000);
    await vi.mocked(toast.showActionToast).mock.calls[0][2]();
    await vi.waitFor(() => expect(q('.iv-editor')).not.toBeNull());
    /** @type {HTMLElement} */ (q('.iv-editor [data-ed="save"]')).click();
    await vi.advanceTimersByTimeAsync(20);
    expect(put).toHaveBeenCalledWith(expect.stringContaining('/api/fs/photo/edit'), {
      rotate: 180,
      straighten: 2,
      crop: null,
    });
    expect(q('.iv-editor')).toBeNull();
    await vi.advanceTimersByTimeAsync(20);
    expect(imgSrc()).toContain('edited=1');
  });
});

describe('the More menu', () => {
  const pick = async (/** @type {string} */ label) => {
    q('#ql-more-btn').click();
    const b = /** @type {HTMLElement|undefined} */ (
      Array.from(document.querySelectorAll('.iv-menu [role^="menuitem"]')).find((x) => x.textContent === label)
    );
    if (!b) throw new Error(`no menu item ${label}`);
    b.click();
    await tick();
  };

  it('compare, edit and look-alikes open as panels; Escape closes a panel first', async () => {
    const canvas = fakeCanvas();
    undo.push(canvas.restore);
    serve({ ...MARKS, '/api/fs/photo/lookalikes': { groups: [] } });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    await pick(t('iv.compare'));
    await vi.waitFor(() => expect(q('.iv-compare')).not.toBeNull());
    key('Escape');
    expect(q('.iv-compare')).toBeNull();
    expect(q('#quicklook-modal-overlay')).not.toBeNull();
    await pick(t('iv.edit'));
    await vi.waitFor(() => expect(q('.iv-editor')).not.toBeNull());
    await pick(t('iv.lookalikes'));
    await vi.waitFor(() => expect(q('.iv-lookalikes .iv-panel-status')).not.toBeNull());
    expect(q('.iv-editor')).toBeNull(); // one panel at a time
    expect(q('.iv-lookalikes').textContent).toContain(t('iv.la_none'));
  });

  it('turns, mirrors, fits, full size, details, full screen and favourite from the menu', async () => {
    serve(MARKS);
    vi.spyOn(api, 'post').mockResolvedValue({ status: 'ok' });
    const put = vi.spyOn(api, 'put').mockImplementation(async (_u, b) => b);
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    layout();
    await pick(t('iv.turn_right'));
    expect(q('#quicklook-img').style.transform).toContain('rotate(90deg)');
    await pick(t('iv.turn_left'));
    await pick(t('iv.mirror'));
    expect(q('#quicklook-img').style.transform).toContain('scaleX(-1)');
    await pick(t('iv.full_size'));
    expect(q('#quicklook-img').style.transform).not.toContain('scale(1)');
    await pick(t('iv.fit'));
    expect(q('#quicklook-img').style.transform).toContain('scale(1)');
    await pick(t('iv.details'));
    expect(q('#quicklook-inspector').classList.contains('open')).toBe(true);
    await pick(t('iv.fullscreen'));
    expect(q('#quicklook-modal-dialog').classList.contains('maximized')).toBe(true);
    await pick(t('iv.favourite'));
    expect(put).toHaveBeenCalledWith(expect.stringContaining('/api/fs/photo/meta'), { favourite: true });
  });

  it('downloads, shares and copies from the menu', async () => {
    serve({ '/api/fs/photo/meta': { favourite: false, edited: true } });
    const clicks = /** @type {string[]} */ ([]);
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function () {
      clicks.push(String(/** @type {any} */ (this).getAttribute('href')));
    });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    await pick(t('iv.download_original'));
    await pick(t('iv.download_edited'));
    expect(clicks[0]).toBe('/api/fs/download?path=%2Fmnt%2Fuser%2FPhotos%2Fa.jpg');
    expect(clicks[1]).toContain('edited=1&');
    await pick(t('iv.share'));
    await vi.waitFor(() => expect(fm.openShareLinkModal).toHaveBeenCalled());
    expect(vi.mocked(fm.openShareLinkModal).mock.calls[0][0]).toBe(PHOTOS[0].path);
    Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true });
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
    await pick(t('preview.copy'));
    expect(writeText).toHaveBeenCalledWith(PHOTOS[0].path);
    // @ts-ignore
    delete navigator.clipboard;
    // @ts-ignore
    delete window.isSecureContext;
  });

  it('rename gives the photo its new name in the title and the list', async () => {
    serve();
    vi.spyOn(api, 'post').mockResolvedValue({});
    vi.mocked(toast.showPromptToast).mockImplementation((_t, _m, _d, ok) => ok('renamed.jpg'));
    await openFilePreviewModal(PHOTOS[1].path, PHOTOS[1].name, null, PHOTOS);
    await pick(t('iv.rename'));
    await tick();
    expect(title()).toBe('renamed.jpg');
    expect(q('#quicklook-filmstrip [data-idx="1"]').getAttribute('title')).toBe('renamed.jpg');
  });

  it('move takes the photo out of the list and shows the next; the last one closes the viewer', async () => {
    serve();
    vi.stubGlobal('openFolderBrowser', (/** @type {string} */ _s, /** @type {any} */ cb) => cb('/mnt/user/Other'));
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS.slice(0, 2));
    await pick(t('fm.move_to'));
    await vi.waitFor(() => expect(title()).toBe('b.jpg'));
    expect(fm.executeTransferWithConflictCheck).toHaveBeenCalledWith([PHOTOS[0].path], '/mnt/user/Other', 'move');
    q('#ql-more-btn').click();
    // one photo left: no slideshow or compare in the menu
    const labels = Array.from(document.querySelectorAll('.iv-menu [role^="menuitem"]')).map((b) => b.textContent);
    expect(labels).not.toContain(t('iv.slideshow_key'));
    expect(labels).not.toContain(t('iv.compare'));
    /** @type {HTMLElement} */ (
      Array.from(document.querySelectorAll('.iv-menu [role^="menuitem"]')).find(
        (b) => b.textContent === t('fm.move_to')
      )
    ).click();
    await vi.waitFor(() => expect(q('#quicklook-modal-overlay')).toBeNull());
  });

  it('the bin button moves the photo away; Undo puts it back in its place', async () => {
    serve();
    vi.spyOn(api, 'post').mockImplementation(async (url) => (url === '/api/fs/delete' ? { trash_id: 'b1' } : {}));
    await openFilePreviewModal(PHOTOS[1].path, PHOTOS[1].name, null, PHOTOS);
    q('#ql-bin-btn').click();
    await vi.waitFor(() => expect(title()).toBe('c.jpg'));
    expect(q('#quicklook-counter-pill').textContent).toBe('2 / 2');
    await vi.mocked(toast.showActionToast).mock.calls[0][2]();
    await tick();
    expect(q('#quicklook-counter-pill').textContent).toBe('2 / 3');
    expect(title()).toBe('b.jpg');
  });
});

describe('timeline order', () => {
  it('the header switch opens the timeline; a pick follows dates; pressed again, back to the folder', async () => {
    const day = (/** @type {string} */ date, /** @type {string[]} */ names) => ({
      date,
      items: names.map((n) => ({ path: `/mnt/user/Photos/${n}`, taken_at: `${date}T10:00:00` })),
    });
    serve({
      '/api/fs/photo/timeline': {
        state: 'ready',
        days: [day('2026-05-03', ['c.jpg', 'x/deep.jpg']), day('2026-05-01', ['a.jpg', 'b.jpg'])],
      },
    });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    const btn = q('#ql-timeline-btn');
    expect(btn.hidden).toBe(false);
    btn.click();
    await vi.waitFor(() => expect(q('.iv-timeline .iv-tl-cell')).not.toBeNull());
    expect(btn.getAttribute('aria-pressed')).toBe('true');
    /** @type {HTMLElement} */ (q('.iv-tl-cell[data-i="1"]')).click();
    await tick();
    expect(title()).toBe('deep.jpg');
    expect(q('#quicklook-counter-pill').textContent).toBe('2 / 4');
    expect(btn.getAttribute('aria-label')).toBe(t('iv.back_to_folder'));
    key('ArrowRight');
    await tick();
    expect(title()).toBe('a.jpg'); // the next by date
    btn.click();
    await tick();
    expect(q('#quicklook-counter-pill').textContent).toBe('1 / 3');
    expect(btn.getAttribute('aria-pressed')).toBe('false');
    // pressed while the timeline is open: it closes
    btn.click();
    await vi.waitFor(() => expect(q('.iv-timeline')).not.toBeNull());
    btn.click();
    expect(q('.iv-timeline')).toBeNull();
  });

  it('look-alikes moved to the bin leave the list; the shown one leaving shows the next', async () => {
    serve({
      '/api/fs/photo/lookalikes': { groups: [[PHOTOS[0].path, PHOTOS[1].path]] },
      '/api/fs/photo/insights': { similar_count: 1 },
    });
    vi.spyOn(api, 'post').mockImplementation(async (url, b) =>
      url === '/api/fs/delete' ? { trash_id: `t-${b.path}` } : {}
    );
    await openFilePreviewModal(PHOTOS[1].path, PHOTOS[1].name, null, PHOTOS);
    await tick();
    // from the details panel's look-alikes button
    q('#quicklook-inspector-content [data-iv-action="lookalikes"]').click();
    await vi.waitFor(() => expect(q('.iv-lookalikes [data-la="keep"]')).not.toBeNull());
    // keep a.jpg: the shown b.jpg goes
    const radio = /** @type {HTMLInputElement} */ (document.querySelector('input[name="iv-la-keep"][value="0"]'));
    radio.checked = true;
    radio.dispatchEvent(new Event('change', { bubbles: true }));
    q('.iv-lookalikes [data-la="keep"]').click();
    await vi.waitFor(() => expect(q('#quicklook-counter-pill').textContent).toBe('2 / 2'));
    expect(title()).toBe('c.jpg');
  });
});

describe('details that came late', () => {
  it('a picture already in when the details say the drive slept: asked again at once', async () => {
    let asked = 0;
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url.startsWith('/api/fs/preview')) {
        asked += 1;
        if (asked === 1) await tick(30); // the picture comes first
        return {
          status: 'ok',
          type: 'image',
          ext: '.jpg',
          size: 1000,
          hdr: false,
          ...(asked === 1 ? { metadata_deferred: true } : { width: 4000, height: 3000, dimensions: '4000 × 3000' }),
        };
      }
      throw notFound();
    });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await vi.waitFor(() => expect(asked).toBe(2));
    await vi.waitFor(() => expect(q('#quicklook-meta').textContent).toContain('4000 × 3000'));
  });

  it('without dimensions in the details, the loaded picture gives them', async () => {
    serve({}, { dimensions: undefined, size: undefined });
    await openFilePreviewModal(PHOTOS[0].path, PHOTOS[0].name, null, PHOTOS);
    await tick();
    expect(q('#quicklook-inspector-content').textContent).toContain('1000 × 750');
  });
});
