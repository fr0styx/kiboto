/** RAW photos developed on this Kiboto (rawcv-b): the viewer's RAW side of a pair and a RAW zoomed past
 *  its preview show the developed picture once it loaded, Details' "Download as JPEG", and the
 *  household's switch with how much is kept. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: async () => ({}), put: async () => ({}), post: async () => ({}), delete: async () => ({}) },
}));
const toasts = [];
vi.mock('../toast.js', () => ({
  showToast: (msg, type) => toasts.push([msg, type]),
  showActionToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const dev = await import('../components/photos-app/raw-develop.js');
const pv = await import('../components/photos-app/viewer.js');
const info = await import('../components/photos-app/viewer-info.js');
const sel = await import('../components/photos-app/select.js');
const settings = await import('../components/photos-app/settings.js');

const DIR = '/mnt/user/Photos/2026/October';
const RAW = { path: `${DIR}/IMG_1.NEF`, name: 'IMG_1.NEF', file_id: 11, size: 25165824, mtime: 1700000001 };
const jpeg = (extra = {}) => ({
  path: `${DIR}/IMG_1.JPG`,
  name: 'IMG_1.JPG',
  file_id: 1,
  mtime: 1700000000,
  width: 6000,
  height: 4000,
  ...extra,
});
const solo = () => ({ ...RAW, width: 6000, height: 4000, thumb: true });
const flush = () => new Promise((r) => setTimeout(r, 0));

/** jsdom loads no pictures: this one "loads" every address, or fails those `bad` names. */
let bad = /** @type {RegExp|null} */ (null);
const loaded = [];
class FakeImage {
  constructor() {
    /** @type {any} */ this.onload = null;
    /** @type {any} */ this.onerror = null;
  }
  set src(url) {
    loaded.push(url);
    setTimeout(() => (bad && bad.test(url) ? this.onerror?.() : this.onload?.()), 0);
  }
}

let develops = true;
beforeEach(() => {
  toasts.length = 0;
  loaded.length = 0;
  bad = null;
  develops = true;
  vi.stubGlobal('Image', FakeImage);
  sel.useHooks({
    overview: () => ({ can_album: true, can_link: true, can_name: true, raw_develop: develops }),
    refresh: vi.fn(),
  });
  document.body.innerHTML = `<div id="photos-window" class="pa-window"></div>`;
});
afterEach(() => {
  const back = document.querySelector('.pa-vw [data-vw-act="back"]');
  if (back) /** @type {HTMLElement} */ (back).click();
  vi.unstubAllGlobals();
});
const vw = () => /** @type {HTMLElement} */ (document.querySelector('.pa-vw'));
const img = () => /** @type {HTMLImageElement} */ (vw().querySelector('[data-vw-img]'));

describe('the addresses and when to swap', () => {
  it('asks the server for the developed picture of a file', () => {
    expect(dev.developedAddress(RAW, 'full')).toBe(
      `/api/fs/image?path=${encodeURIComponent(RAW.path)}&size=full&developed=1&v=1700000001`
    );
    expect(dev.developedAddress({ path: '/a b.cr3' }, 2048)).toBe(
      '/api/fs/image?path=%2Fa%20b.cr3&size=2048&developed=1'
    );
  });

  it('swaps only when zoomed past the pixels shown and the photo holds more', () => {
    const item = { width: 6000, height: 4000 };
    expect(dev.pastThePreview({ zoom: 1 }, { fit: 0.5, nw: 1600 }, item)).toBe(false);
    expect(dev.pastThePreview({ zoom: 3 }, { fit: 0.5, nw: 1600 }, item)).toBe(true);
    expect(dev.pastThePreview({ zoom: 3 }, { fit: 0.5, nw: 6000 }, item)).toBe(false); // already full size
    expect(dev.pastThePreview({ zoom: 3 }, { fit: 0.5, nw: 1600 }, {})).toBe(false); // size unknown
  });

  it('asks again a few times while this Kiboto develops another photo, then gives up', async () => {
    const waits = [];
    bad = /busy/;
    expect(await dev.loadPicture('/busy', async (ms) => void waits.push(ms))).toBe(false);
    expect(loaded).toEqual(['/busy', '/busy', '/busy']);
    expect(waits).toEqual([5000, 5000]);
    expect(await dev.loadPicture('/fine', async () => {})).toBe(true);
  });
});

describe('Download as JPEG', () => {
  const res = (status, body = {}) => ({ ok: status === 200, status, json: async () => body, blob: async () => 'B' });

  it('waits while this Kiboto is busy, then saves name.jpg', async () => {
    const answers = [res(503), res(200)];
    const asked = [];
    const saved = [];
    const err = await dev.downloadJpeg(RAW, {
      fetch: async (u) => (asked.push(u), answers.shift()),
      wait: async () => {},
      save: (blob, name) => saved.push([blob, name]),
    });
    expect(err).toBe('');
    expect(saved).toEqual([['B', 'IMG_1.jpg']]);
    expect(asked[0]).toContain('&developed=1');
    expect(asked[0]).toContain('&size=full');
    expect(asked[0]).toContain('&download=1');
  });

  it('answers the server’s reason, or busy after a while', async () => {
    const save = vi.fn();
    const wait = async () => {};
    expect(await dev.downloadJpeg(RAW, { fetch: async () => res(413, { error: 'raw_too_large' }), wait, save })).toBe(
      'raw_too_large'
    );
    expect(await dev.downloadJpeg(RAW, { fetch: async () => res(500, null), wait, save })).toBe('raw_failed');
    expect(await dev.downloadJpeg({ path: '/x/a.dng' }, { fetch: async () => res(503), wait, save })).toBe('raw_busy');
    expect(save).not.toHaveBeenCalled();
  });

  it('is offered in Details for a RAW photo and the RAW of a pair only', () => {
    expect(info.rawFileOf(jpeg({ raw: RAW }))).toEqual(RAW);
    expect(info.rawFileOf(solo()).path).toBe(RAW.path);
    expect(info.rawFileOf(jpeg())).toBe(null);
    const box = document.createElement('div');
    box.innerHTML = info.infoHtml();
    const onJpeg = vi.fn();
    info.drawInfo(box, { item: jpeg({ raw: RAW }) }, { onCaption() {}, onNamed() {}, onFiles() {}, onJpeg }, ['facts']);
    /** @type {HTMLElement} */ (box.querySelector('[data-vi-jpeg]')).click();
    expect(onJpeg).toHaveBeenCalledWith(RAW);
    info.drawInfo(box, { item: jpeg() }, { onCaption() {}, onNamed() {}, onFiles() {} }, ['facts']);
    expect(box.querySelector('[data-vi-jpeg]')).toBe(null);
  });
});

describe('the viewer', () => {
  it('shows the RAW of a pair developed once it loaded, and says so', async () => {
    pv.openViewer([jpeg({ raw: { ...RAW } })], 0);
    const rawBtn = /** @type {HTMLElement} */ (vw().querySelector('[data-vw-side="raw"]'));
    expect(rawBtn.title).toBe('The RAW file, developed on this Kiboto');
    rawBtn.click();
    expect(img().getAttribute('src')).toContain('/api/fs/preview/image'); // the preview first
    await vi.waitFor(() => expect(img().getAttribute('src')).toContain('developed=1'));
    expect(img().getAttribute('src')).toContain(encodeURIComponent('IMG_1.NEF'));
  });

  it('keeps the preview where the household does not develop, or the picture can not be made', async () => {
    develops = false;
    pv.openViewer([jpeg({ raw: { ...RAW } })], 0);
    const rawBtn = /** @type {HTMLElement} */ (vw().querySelector('[data-vw-side="raw"]'));
    expect(rawBtn.title).toBe('The preview the camera stored in the RAW file');
    rawBtn.click();
    await flush();
    expect(loaded.some((u) => u.includes('developed=1'))).toBe(false);
    expect(img().getAttribute('src')).not.toContain('developed=1');
  });

  it('develops a RAW photo at full size when zoomed past its preview', async () => {
    pv.openViewer([solo()], 0);
    Object.defineProperty(img(), 'naturalWidth', { value: 1600, configurable: true });
    Object.defineProperty(img(), 'naturalHeight', { value: 1067, configurable: true });
    const stage = /** @type {HTMLElement} */ (vw().querySelector('[data-vw-stage]'));
    stage.getBoundingClientRect = () => /** @type {any} */ ({ width: 1000, height: 700, left: 0, top: 0 });
    stage.dispatchEvent(new WheelEvent('wheel', { deltaY: -3, clientX: 500, clientY: 350, cancelable: true }));
    await flush();
    expect(loaded.some((u) => u.includes('developed=1'))).toBe(false); // the preview still holds enough
    stage.dispatchEvent(new MouseEvent('dblclick', { clientX: 500, clientY: 350, bubbles: true }));
    await vi.waitFor(() => expect(img().getAttribute('src')).toContain('size=full&developed=1'));
  });

  it('never develops a JPEG zoomed in', async () => {
    pv.openViewer([jpeg()], 0);
    Object.defineProperty(img(), 'naturalWidth', { value: 1600, configurable: true });
    const stage = /** @type {HTMLElement} */ (vw().querySelector('[data-vw-stage]'));
    stage.getBoundingClientRect = () => /** @type {any} */ ({ width: 1000, height: 700, left: 0, top: 0 });
    stage.dispatchEvent(new MouseEvent('dblclick', { clientX: 500, clientY: 350, bubbles: true }));
    await flush();
    expect(loaded.some((u) => u.includes('developed=1'))).toBe(false);
  });
});

describe('the household settings', () => {
  it('offers the switch with what it does, and how much is kept', () => {
    const box = document.createElement('div');
    box.innerHTML = String(
      settings.developHtml({ develop: true, develop_ready: true, develop_cache_mb: 4096, develop_used: 1048576 })
    );
    const sw = /** @type {HTMLInputElement} */ (box.querySelector('[data-house="develop"]'));
    expect(sw.checked).toBe(true);
    expect(sw.disabled).toBe(false);
    const pick = /** @type {HTMLSelectElement} */ (box.querySelector('[data-develop-mb]'));
    expect(pick.value).toBe('4096');
    expect([...pick.options].map((o) => o.value)).toEqual(['512', '1024', '2048', '4096', '8192']);
    expect(box.textContent).toContain('In use: 1 MB');
  });

  it('can not be turned on without LibRaw', () => {
    const box = document.createElement('div');
    box.innerHTML = String(settings.developHtml({ develop: false, develop_ready: false, develop_cache_mb: 2048 }));
    const sw = /** @type {HTMLInputElement} */ (box.querySelector('[data-house="develop"]'));
    expect(sw.disabled).toBe(true);
    expect(box.textContent).toContain('LibRaw is not on this Kiboto');
  });
});
