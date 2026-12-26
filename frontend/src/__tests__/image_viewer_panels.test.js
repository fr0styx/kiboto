/** The picture viewer's panels over the picture: compare, crop and straighten, timeline, look-alikes. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fakeImageLoads, fakeCanvas, sizeOf, pointer } from './helpers/fake-images.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showActionToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const { api } = await import('../api.js');
const { loadTexts, t } = await import('../i18n.js');
await loadTexts('fprev');
const toast = await import('../toast.js');
const { resetPhotoApi } = await import('../components/image-viewer/photo-api.js');
const { createPanel, statusHtml } = await import('../components/image-viewer/panel.js');
const { openCompare } = await import('../components/image-viewer/compare.js');
const { openEditor } = await import('../components/image-viewer/editor.js');
const { openTimeline } = await import('../components/image-viewer/timeline.js');
const { openLookalikes } = await import('../components/image-viewer/lookalikes.js');

const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));
const notFound = () => Object.assign(new Error('Not Found'), { status: 404, body: { detail: 'Not Found' } });
const PHOTOS = ['a.jpg', 'b.jpg', 'c.heic'].map((name, i) => ({ name, path: `/p/${name}`, mtime: 100 + i }));
/** @type {HTMLElement} */
let body;
/** @type {null | (() => void)} */
let restoreImages = null;

beforeEach(() => {
  resetPhotoApi();
  document.body.innerHTML = '<div id="vb"></div>';
  body = /** @type {HTMLElement} */ (document.getElementById('vb'));
  vi.mocked(toast.showToast).mockClear();
  vi.mocked(toast.showActionToast).mockClear();
  HTMLElement.prototype.setPointerCapture = vi.fn();
});
afterEach(() => {
  restoreImages?.();
  restoreImages = null;
  vi.restoreAllMocks();
  vi.useRealTimers();
  // @ts-ignore
  delete HTMLElement.prototype.setPointerCapture;
});

describe('a panel', () => {
  it('has a title, closes with its button and gives focus back', () => {
    const opener = document.createElement('button');
    document.body.append(opener);
    opener.focus();
    const onClose = vi.fn();
    const p = createPanel(body, 'Look <here>', { onClose, cls: 'x-test' });
    expect(p.el.classList.contains('x-test')).toBe(true);
    expect(p.el.getAttribute('aria-label')).toBe('Look <here>');
    expect(p.el.querySelector('.iv-panel-title')?.textContent).toBe('Look <here>');
    expect(document.activeElement).toBe(p.el);
    /** @type {HTMLElement} */ (p.el.querySelector('.iv-panel-close')).click();
    expect(p.closed).toBe(true);
    expect(body.querySelector('.iv-panel')).toBeNull();
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(document.activeElement).toBe(opener);
    p.close(); // a second close does nothing
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(statusHtml('<b>')).toBe('<p class="iv-panel-status" role="status">&lt;b&gt;</p>');
  });
});

describe('compare', () => {
  const host = { gallery: () => PHOTOS, index: () => 0 };
  const panes = () => /** @type {HTMLElement[]} */ (Array.from(body.querySelectorAll('.iv-cmp-pane')));
  const caption = (/** @type {number} */ n) => panes()[n].querySelector('figcaption')?.textContent;
  const imgOf = (/** @type {number} */ n) => /** @type {HTMLImageElement} */ (panes()[n].querySelector('img'));
  const act = (/** @type {string} */ a) => /** @type {HTMLElement} */ (body.querySelector(`[data-cmp="${a}"]`)).click();
  const keyOn = (/** @type {HTMLElement} */ el, /** @type {string} */ k) =>
    el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }));

  it('shows this photo and the next side by side; the right one steps, skipping the left', () => {
    const p = openCompare({ body, item: PHOTOS[0], host, onClose: vi.fn() });
    expect(p.el.classList.contains('iv-compare')).toBe(true);
    expect(caption(0)).toBe('a.jpg · 1 / 3');
    expect(caption(1)).toBe('b.jpg · 2 / 3');
    expect(imgOf(0).getAttribute('src')).toContain('/api/fs/preview/image?path=%2Fp%2Fa.jpg&max_dim=');
    expect(imgOf(1).alt).toBe('b.jpg');
    act('next');
    expect(caption(1)).toBe('c.heic · 3 / 3');
    act('next'); // a.jpg is on the left: skipped
    expect(caption(1)).toBe('b.jpg · 2 / 3');
    act('prev');
    expect(caption(1)).toBe('c.heic · 3 / 3');
    act('swap');
    expect(caption(0)).toBe('c.heic · 3 / 3');
    expect(caption(1)).toBe('a.jpg · 1 / 3');
  });

  it('the last photo is compared with the one before it', () => {
    openCompare({ body, item: PHOTOS[2], host: { gallery: () => PHOTOS, index: () => 2 }, onClose: vi.fn() });
    expect(caption(0)).toBe('c.heic · 3 / 3');
    expect(caption(1)).toBe('b.jpg · 2 / 3');
  });

  it('zoom is linked: both sides follow, and past the screen copy the detail loads', () => {
    const p = openCompare({ body, item: PHOTOS[1], host: { gallery: () => PHOTOS, index: () => 1 }, onClose: vi.fn() });
    for (const pane of panes()) {
      sizeOf(/** @type {HTMLElement} */ (pane.querySelector('.iv-cmp-view')), 500, 400);
      sizeOf(/** @type {HTMLElement} */ (pane.querySelector('img')), 500, 400);
    }
    keyOn(p.el, '+');
    expect(imgOf(0).style.transform).toContain('scale(1.25)');
    expect(imgOf(1).style.transform).toContain('scale(1.25)');
    expect(imgOf(0).dataset.full).toBeUndefined();
    keyOn(p.el, '+');
    keyOn(p.el, '+'); // 1.95: past the screen copy
    expect(imgOf(0).getAttribute('src')).toBe('/api/fs/download?path=%2Fp%2Fb.jpg');
    // the HEIC on the right: the server's large copy, not the file the browser can't show
    expect(imgOf(1).getAttribute('src')).toContain('/api/fs/image?path=%2Fp%2Fc.heic&size=3072');
    keyOn(p.el, '-');
    expect(imgOf(1).style.transform).toContain('scale(1.5625)');
    keyOn(p.el, '0');
    expect(imgOf(0).style.transform).toBe('translate3d(0px, 0px, 0) scale(1)');
    keyOn(p.el, 'ArrowLeft');
    expect(caption(1)).toBe('a.jpg · 1 / 3');
    keyOn(p.el, 'ArrowRight');
    expect(caption(1)).toBe('c.heic · 3 / 3');
  });

  it('the wheel and a double-click zoom both sides around the pointer', () => {
    openCompare({ body, item: PHOTOS[0], host, onClose: vi.fn() });
    const vp = /** @type {HTMLElement} */ (panes()[0].querySelector('.iv-cmp-view'));
    sizeOf(vp, 500, 400);
    sizeOf(imgOf(0), 500, 400);
    const wheel = new WheelEvent('wheel', { deltaY: -200, clientX: 10, clientY: 10, cancelable: true });
    vp.dispatchEvent(wheel);
    expect(wheel.defaultPrevented).toBe(true);
    const z = Number(/scale\(([\d.]+)\)/.exec(imgOf(1).style.transform)?.[1]);
    expect(z).toBeGreaterThan(1);
    vp.dispatchEvent(new MouseEvent('dblclick', { clientX: 0, clientY: 0, bubbles: true }));
    expect(imgOf(1).style.transform).toContain('scale(1)'); // zoomed: back to fit
    vp.dispatchEvent(new MouseEvent('dblclick', { clientX: 0, clientY: 0, bubbles: true }));
    expect(imgOf(1).style.transform).toContain('scale(2.5)');
  });

  it('a swipe steps the right photo, a swipe down closes', () => {
    const onClose = vi.fn();
    openCompare({ body, item: PHOTOS[0], host, onClose });
    const vp = /** @type {HTMLElement} */ (panes()[1].querySelector('.iv-cmp-view'));
    vp.dispatchEvent(pointer('pointerdown', 300, 100));
    vp.dispatchEvent(pointer('pointerup', 100, 110));
    expect(caption(1)).toBe('c.heic · 3 / 3');
    vp.dispatchEvent(pointer('pointerdown', 100, 100));
    vp.dispatchEvent(pointer('pointerup', 105, 300));
    expect(onClose).toHaveBeenCalled();
    expect(body.querySelector('.iv-compare')).toBeNull();
  });
});

describe('crop and straighten', () => {
  const item = { path: '/p/a.jpg', name: 'a.jpg', mtime: 5 };
  const ed = (/** @type {string} */ a) => /** @type {HTMLElement} */ (body.querySelector(`[data-ed="${a}"]`));

  /** Opens the editor on a loaded 1600x1200 picture in a 824x624 stage (frame 800x600). */
  async function open(/** @type {any} */ extra = {}) {
    const images = fakeImageLoads({ width: 1600, height: 1200 });
    const canvas = fakeCanvas();
    restoreImages = () => (images(), canvas.restore());
    const ctx = { body, item, edited: false, edit: null, onClose: vi.fn(), onEdited: vi.fn(), ...extra };
    const panel = openEditor(ctx);
    sizeOf(/** @type {HTMLElement} */ (body.querySelector('.iv-ed-stage')), 824, 624);
    await tick();
    return { panel, ctx };
  }

  it('draws the picture in its frame with the crop box over all of it', async () => {
    await open();
    const crop = /** @type {HTMLElement} */ (body.querySelector('.iv-crop'));
    expect(crop.style.left).toBe('12px');
    expect(crop.style.width).toBe('800px');
    expect(crop.style.height).toBe('600px');
    expect(body.querySelector('.iv-ed-angle-out')?.textContent).toBe('0.0°');
    // not edited yet: nothing to download edited or revert
    expect(ed('dl-edited').hidden).toBe(true);
    expect(ed('revert').hidden).toBe(true);
  });

  it('saves a turn and a straighten beside the photo, as degrees', async () => {
    const put = vi.spyOn(api, 'put').mockResolvedValue({ edit: { rotate: 90 } });
    const { ctx } = await open();
    ed('right').click();
    const angle = /** @type {HTMLInputElement} */ (body.querySelector('.iv-ed-angle'));
    angle.value = '12.34';
    angle.dispatchEvent(new Event('input'));
    expect(body.querySelector('.iv-ed-angle-out')?.textContent).toBe('12.3°');
    ed('save').click();
    await tick();
    expect(put).toHaveBeenCalledWith('/api/fs/photo/edit?path=%2Fp%2Fa.jpg', {
      rotate: 90,
      straighten: 12.3,
      crop: null,
    });
    expect(toast.showToast).toHaveBeenCalledWith(t('iv.ed_saved'), 'success');
    expect(ctx.onEdited).toHaveBeenCalledWith(true, { edit: { rotate: 90 } });
    expect(body.querySelector('.iv-editor')).toBeNull();
  });

  it('a shape crops the middle; dragging a corner keeps it in the frame', async () => {
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    await open();
    const aspect = /** @type {HTMLSelectElement} */ (body.querySelector('.iv-ed-aspect'));
    aspect.value = '1:1';
    aspect.dispatchEvent(new Event('change'));
    const crop = /** @type {HTMLElement} */ (body.querySelector('.iv-crop'));
    expect(crop.style.width).toBe('600px');
    expect(crop.style.left).toBe('112px');
    // the bottom-right corner dragged 80 px left and 60 px up
    const handle = /** @type {HTMLElement} */ (crop.querySelector('[data-h="se"]'));
    handle.dispatchEvent(pointer('pointerdown', 700, 600, { kind: 'mouse' }));
    expect(HTMLElement.prototype.setPointerCapture).toHaveBeenCalled();
    crop.dispatchEvent(pointer('pointermove', 620, 540, { kind: 'mouse' }));
    crop.dispatchEvent(pointer('pointerup', 620, 540, { kind: 'mouse' }));
    crop.dispatchEvent(pointer('pointermove', 0, 0, { kind: 'mouse' })); // after letting go: nothing
    expect(crop.style.width).toBe('520px');
    ed('save').click();
    await tick();
    expect(put.mock.calls[0][1]).toEqual({
      rotate: 0,
      straighten: 0,
      crop: { x: 0.125, y: 0, w: 0.65, h: 0.9 },
    });
  });

  it('a shape stays through a turn, measured in the turned frame; Start over drops everything', async () => {
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    await open();
    const aspect = /** @type {HTMLSelectElement} */ (body.querySelector('.iv-ed-aspect'));
    aspect.value = 'original';
    aspect.dispatchEvent(new Event('change'));
    expect(/** @type {HTMLElement} */ (body.querySelector('.iv-crop')).style.width).toBe('800px');
    aspect.value = '16:9';
    aspect.dispatchEvent(new Event('change'));
    ed('left').click(); // a turned frame (450 x 600): the 16:9 crop is made again for it
    const crop = /** @type {HTMLElement} */ (body.querySelector('.iv-crop'));
    expect(crop.style.width).toBe('450px');
    expect(parseFloat(crop.style.height)).toBeCloseTo((450 * 9) / 16, 3);
    ed('reset').click();
    expect(/** @type {HTMLInputElement} */ (body.querySelector('.iv-ed-angle')).value).toBe('0');
    ed('save').click();
    await tick();
    expect(put.mock.calls[0][1]).toEqual({ rotate: 0, straighten: 0, crop: null });
  });

  it('starts from the saved edit and can revert to the original', async () => {
    const put = vi.spyOn(api, 'put').mockResolvedValue({ edit: null });
    const { ctx } = await open({
      edited: true,
      edit: { rotate: 270, straighten: 4.5, crop: { x: 0.1, y: 0.2, w: 0.5, h: 0.5 } },
    });
    expect(/** @type {HTMLInputElement} */ (body.querySelector('.iv-ed-angle')).value).toBe('4.5');
    expect(ed('dl-edited').hidden).toBe(false);
    ed('save').click();
    await tick();
    expect(put.mock.calls[0][1]).toEqual({
      rotate: 270,
      straighten: 4.5,
      crop: { x: 0.1, y: 0.2, w: 0.5, h: 0.5 },
    });
    put.mockClear();
    await open({ edited: true, edit: { rotate: 90 }, onEdited: ctx.onEdited });
    ed('revert').click();
    await tick();
    expect(put).toHaveBeenCalledWith('/api/fs/photo/edit?path=%2Fp%2Fa.jpg', { rotate: 0, straighten: 0, crop: null });
    expect(toast.showToast).toHaveBeenCalledWith(t('iv.ed_reverted'), 'success');
    expect(ctx.onEdited).toHaveBeenLastCalledWith(false, { edit: null });
  });

  it('says so when the server has no edits, or the save failed; the panel stays', async () => {
    const put = vi.spyOn(api, 'put').mockRejectedValue(notFound());
    await open();
    ed('save').click();
    await tick();
    expect(toast.showToast).toHaveBeenCalledWith(t('iv.ed_unavailable'), 'info');
    expect(body.querySelector('.iv-editor')).not.toBeNull();
    resetPhotoApi();
    put.mockRejectedValue(Object.assign(new Error('disk full'), { status: 500 }));
    ed('save').click();
    await tick();
    expect(toast.showToast).toHaveBeenLastCalledWith(t('iv.ed_failed', '', { error: 'disk full' }), 'error');
  });

  it('downloads the original or the edited picture', async () => {
    const clicks = /** @type {HTMLAnchorElement[]} */ ([]);
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function () {
      clicks.push(/** @type {any} */ (this));
    });
    await open({ edited: true, edit: { rotate: 0 } });
    ed('dl-original').click();
    ed('dl-edited').click();
    expect(clicks[0].getAttribute('href')).toBe('/api/fs/download?path=%2Fp%2Fa.jpg');
    expect(clicks[0].download).toBe('a.jpg');
    expect(clicks[1].getAttribute('href')).toBe('/api/fs/image?path=%2Fp%2Fa.jpg&size=full&edited=1&v=5&download=1');
    expect(clicks[1].download).toBe('');
    expect(document.querySelector('a[download]')).toBeNull(); // the links don't stay
  });
});

describe('timeline', () => {
  const day = (/** @type {string} */ date, /** @type {string[]} */ names) => ({
    date,
    count: names.length,
    items: names.map((n) => ({ path: `/p/${n}`, taken_at: `${date}T10:00:00` })),
  });
  const ctxOf = (extra = {}) => ({
    body,
    folder: '/mnt/user/Photos',
    item: { path: '/p/b.jpg' },
    onClose: vi.fn(),
    setOrder: vi.fn(),
    ...extra,
  });

  it('shows the photos by day, starts at the shown photo, and a pick sets the order', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({
      state: 'ready',
      total: 3,
      next_offset: null,
      days: [day('2026-05-02', ['a.jpg', 'b.jpg']), day('2026-05-01', ['c.jpg'])],
    });
    const ctx = ctxOf();
    const p = await openTimeline(ctx);
    expect(p.el.getAttribute('aria-label')).toBe(t('iv.timeline_title', '', { folder: 'Photos' }));
    const heads = Array.from(body.querySelectorAll('.iv-tl-head')).map((h) => h.textContent);
    expect(heads.length).toBe(2);
    expect(heads[0]).toContain('2026');
    expect(heads[0]).toContain(t('iv.tl_count', '', { n: 2 }));
    const cells = /** @type {HTMLElement[]} */ (Array.from(body.querySelectorAll('.iv-tl-cell')));
    expect(cells.length).toBe(3);
    const current = /** @type {HTMLElement} */ (body.querySelector('.iv-tl-cell.is-current'));
    expect(current.dataset.i).toBe('1');
    expect(document.activeElement).toBe(current);
    expect(current.querySelector('img')?.getAttribute('src')).toBe('/api/fs/preview/image?path=%2Fp%2Fb.jpg&thumb=1');
    expect(/** @type {HTMLElement} */ (body.querySelector('.iv-tl-note')).hidden).toBe(true);
    cells[2].click();
    expect(p.closed).toBe(true);
    expect(ctx.setOrder).toHaveBeenCalledWith(
      [
        expect.objectContaining({ path: '/p/a.jpg' }),
        expect.objectContaining({ path: '/p/b.jpg' }),
        expect.objectContaining({ path: '/p/c.jpg', name: 'c.jpg' }),
      ],
      2
    );
  });

  it('a long day scrolls to the shown photo and draws more rows when scrolled', async () => {
    const names = Array.from({ length: 400 }, (_, i) => `p${i}.jpg`);
    vi.spyOn(api, 'get').mockResolvedValue({ state: 'ready', days: [day('2026-01-01', names)] });
    vi.stubGlobal(
      'requestAnimationFrame',
      (/** @type {any} */ f) =>
        (f(), 1)
    );
    await openTimeline(ctxOf({ item: { path: '/p/p300.jpg' } }));
    const scroller = /** @type {HTMLElement} */ (body.querySelector('.iv-tl-scroll'));
    expect(scroller.scrollTop).toBeGreaterThan(0);
    expect(body.querySelector('.iv-tl-cell.is-current')?.getAttribute('data-i')).toBe('300');
    expect(body.querySelectorAll('.iv-tl-cell').length).toBeLessThan(400); // only the rows near the screen
    scroller.scrollTop = 0;
    scroller.dispatchEvent(new Event('scroll'));
    expect(body.querySelector('.iv-tl-cell[data-i="0"]')).not.toBeNull();
    vi.unstubAllGlobals();
  });

  it('while the server reads the dates it says so and asks again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const get = vi
      .spyOn(api, 'get')
      .mockResolvedValueOnce({ state: 'scanning', days: [day('2026-05-02', ['a.jpg'])] })
      .mockRejectedValueOnce(new Error('busy'))
      .mockResolvedValue({ state: 'ready', days: [day('2026-05-02', ['a.jpg']), day('2026-05-01', ['c.jpg'])] });
    await openTimeline(ctxOf());
    const note = /** @type {HTMLElement} */ (body.querySelector('.iv-tl-note'));
    expect(note.hidden).toBe(false);
    expect(note.textContent).toBe(t('iv.tl_scanning'));
    await vi.advanceTimersByTimeAsync(5100); // the failed ask: tried again later
    expect(body.querySelectorAll('.iv-tl-cell').length).toBe(1);
    await vi.advanceTimersByTimeAsync(5100);
    expect(get).toHaveBeenCalledTimes(3);
    expect(note.hidden).toBe(true);
    expect(body.querySelectorAll('.iv-tl-cell').length).toBe(2);
  });

  it('says when the drive sleeps, when nothing is there, and when it cannot load', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ state: 'asleep', days: [day('2026-05-02', ['a.jpg'])] });
    await openTimeline(ctxOf());
    expect(body.querySelector('.iv-tl-note')?.textContent).toBe(t('iv.tl_asleep'));
    body.innerHTML = '';
    get.mockResolvedValue({ state: 'ready', days: [] });
    await openTimeline(ctxOf());
    expect(body.querySelector('.iv-tl-note')?.textContent).toBe(t('iv.tl_empty'));
    expect(/** @type {HTMLElement} */ (body.querySelector('.iv-tl-scroll')).hidden).toBe(true);
    body.innerHTML = '';
    get.mockRejectedValue(Object.assign(new Error('boom'), { status: 500 }));
    await openTimeline(ctxOf());
    expect(body.querySelector('.iv-panel-status')?.textContent).toBe(t('iv.tl_failed', '', { error: 'boom' }));
    body.innerHTML = '';
    get.mockRejectedValue(notFound());
    await openTimeline(ctxOf());
    expect(body.querySelector('.iv-panel-status')?.textContent).toBe(t('iv.tl_unavailable'));
  });

  it('closed while loading: nothing is drawn', async () => {
    let release = /** @type {any} */ (null);
    vi.spyOn(api, 'get').mockImplementation(() => new Promise((r) => (release = r)));
    const opened = openTimeline(ctxOf());
    await tick();
    /** @type {HTMLElement} */ (body.querySelector('.iv-panel-close')).click();
    release({ state: 'ready', days: [day('2026-05-02', ['a.jpg'])] });
    const p = await opened;
    expect(p.closed).toBe(true);
    expect(body.querySelector('.iv-tl-cell')).toBeNull();
  });
});

describe('look-alikes', () => {
  const ctxOf = (extra = {}) => ({
    body,
    folder: '/p',
    item: { path: '/p/c2.jpg' },
    onClose: vi.fn(),
    removed: vi.fn(),
    restored: vi.fn(),
    ...extra,
  });
  const GROUPS = {
    pending: 2,
    groups: [
      {
        members: [
          { path: '/p/a1.jpg', size: 10 },
          { path: '/p/a2.jpg', size: 20 },
        ],
      },
      {
        members: [
          { path: '/p/c1.jpg', width: 4000, height: 3000, size: 5_000_000 },
          { path: '/p/c2.jpg', width: 2000, height: 1500, size: 1_000_000 },
          { path: '/p/c3.jpg', width: 2000, height: 1500 },
        ],
      },
    ],
  };
  const la = (/** @type {string} */ a) => /** @type {HTMLButtonElement} */ (body.querySelector(`[data-la="${a}"]`));
  const keepers = () =>
    Array.from(body.querySelectorAll('.iv-la-card.is-keep .iv-la-name')).map((el) => el.textContent);

  it('starts with the group of the shown photo, keeps the best and bins the rest with Undo', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(GROUPS);
    const post = vi
      .spyOn(api, 'post')
      .mockImplementation(async (url, b) => (url === '/api/fs/delete' ? { trash_id: `bin-${b.path}` } : {}));
    const ctx = ctxOf();
    await openLookalikes(ctx);
    expect(body.querySelector('.iv-la-count')?.textContent).toBe(t('iv.la_group', '', { n: 1, total: 2 }));
    expect(keepers()).toEqual(['c1.jpg']);
    expect(body.textContent).toContain('4000 × 3000');
    expect(body.textContent).toContain(t('iv.la_pending', '', { n: 2 }).slice(0, 10));
    expect(la('prev').disabled).toBe(true);
    // choose another one to keep
    const radio = /** @type {HTMLInputElement} */ (body.querySelectorAll('input[name="iv-la-keep"]')[1]);
    radio.checked = true;
    radio.dispatchEvent(new Event('change', { bubbles: true }));
    expect(keepers()).toEqual(['c2.jpg']);
    la('keep').click();
    await tick();
    expect(post.mock.calls.map((c) => c[1])).toEqual([{ path: '/p/c1.jpg' }, { path: '/p/c3.jpg' }]);
    expect(ctx.removed).toHaveBeenCalledWith(['/p/c1.jpg', '/p/c3.jpg']);
    expect(body.querySelector('.iv-la-count')?.textContent).toBe(t('iv.la_group', '', { n: 2, total: 2 }));
    expect(keepers()).toEqual(['a2.jpg']); // the larger file
    // Undo brings both back
    const [, , undo] = vi.mocked(toast.showActionToast).mock.calls[0];
    await undo();
    expect(post).toHaveBeenCalledWith('/api/fs/trash/restore', { item_id: 'bin-/p/c1.jpg' });
    expect(post).toHaveBeenCalledWith('/api/fs/trash/restore', { item_id: 'bin-/p/c3.jpg' });
    expect(ctx.restored).toHaveBeenCalled();
    la('prev').click();
    expect(body.querySelector('.iv-la-count')?.textContent).toBe(t('iv.la_group', '', { n: 1, total: 2 }));
    la('skip').click();
    la('skip').click();
    expect(body.querySelector('.iv-panel-status')?.textContent).toBe(t('iv.la_done'));
  });

  it('a photo that will not go to the bin is said, and nothing is taken out of the list', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ groups: [['/p/x.jpg', '/p/y.jpg']] });
    vi.spyOn(api, 'post').mockRejectedValue(new Error('read-only'));
    const ctx = ctxOf();
    await openLookalikes(ctx);
    la('keep').click();
    await tick();
    expect(toast.showToast).toHaveBeenCalledWith(t('iv.bin_failed', '', { error: 'y.jpg: read-only' }), 'error');
    expect(ctx.removed).not.toHaveBeenCalled();
    expect(body.querySelector('.iv-panel-status')?.textContent).toBe(t('iv.la_done'));
  });

  it('says when there are none, when the server cannot look, and when it failed', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ groups: [] });
    await openLookalikes(ctxOf());
    expect(body.querySelector('.iv-panel-status')?.textContent).toBe(t('iv.la_none'));
    body.innerHTML = '';
    get.mockRejectedValue(Object.assign(new Error('timeout'), { status: 504 }));
    await openLookalikes(ctxOf());
    expect(body.querySelector('.iv-panel-status')?.textContent).toBe(t('iv.la_failed', '', { error: 'timeout' }));
    body.innerHTML = '';
    get.mockRejectedValue(notFound());
    await openLookalikes(ctxOf());
    expect(body.querySelector('.iv-panel-status')?.textContent).toBe(t('iv.la_unavailable'));
  });
});
