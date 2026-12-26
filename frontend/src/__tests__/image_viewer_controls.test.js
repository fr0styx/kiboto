/** The picture viewer's controls on their own: gestures, the More menu, slideshow, strip, tiles, file actions, details. */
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
const { loadTexts, t } = await import('../i18n.js');
await loadTexts('fprev');
const toast = await import('../toast.js');
const fm = await import('../components/file-manager.js');
const { attachPictureGestures } = await import('../components/image-viewer/gestures.js');
const { openMenu, closeMenu } = await import('../components/image-viewer/menu.js');
const { createSlideshow } = await import('../components/image-viewer/slideshow.js');
const { createFilmstrip } = await import('../components/image-viewer/filmstrip.js');
const { TileLayer, parseDzi } = await import('../components/image-viewer/deep-zoom.js');
const actions = await import('../components/image-viewer/actions.js');
const photoApi = await import('../components/image-viewer/photo-api.js');
const { renderInspector, orientationText, takenText, pairWord } =
  await import('../components/image-viewer/info-panel.js');

const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));
const notFound = () => Object.assign(new Error('Not Found'), { status: 404, body: { detail: 'Not Found' } });
/** @type {Array<() => void>} */
let undo = [];

beforeEach(() => {
  photoApi.resetPhotoApi();
  document.body.innerHTML = '';
  vi.mocked(toast.showToast).mockClear();
  vi.mocked(toast.showActionToast).mockClear();
  vi.mocked(toast.showConfirmToast).mockReset();
  vi.mocked(toast.showPromptToast).mockReset();
  HTMLElement.prototype.setPointerCapture = vi.fn();
});
afterEach(() => {
  undo.forEach((f) => f());
  undo = [];
  closeMenu();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  // @ts-ignore
  delete HTMLElement.prototype.setPointerCapture;
});

describe('gestures on the picture', () => {
  const box = { viewW: 1000, viewH: 600, fitW: 1000, fitH: 600 };
  function setup(zoom = 1) {
    const el = document.createElement('div');
    document.body.append(el);
    let view = { zoom, panX: 0, panY: 0 };
    const h = {
      view: () => view,
      box: () => box,
      setView: vi.fn((v) => (view = v)),
      onSwipe: vi.fn(),
      onSwipeDown: vi.fn(),
      onSwipeUp: vi.fn(),
      onDoubleTap: vi.fn(),
      ignore: (/** @type {HTMLElement} */ t) => t.classList.contains('skip'),
    };
    const off = attachPictureGestures(el, h);
    return { el, h, off, view: () => view };
  }

  it('swipes at fit: sideways for the next photo, down to close, up for the details', () => {
    const { el, h } = setup();
    el.dispatchEvent(pointer('pointerdown', 500, 300));
    el.dispatchEvent(pointer('pointerup', 300, 310));
    expect(h.onSwipe).toHaveBeenLastCalledWith(1);
    el.dispatchEvent(pointer('pointerdown', 300, 300));
    el.dispatchEvent(pointer('pointerup', 500, 290));
    expect(h.onSwipe).toHaveBeenLastCalledWith(-1);
    el.dispatchEvent(pointer('pointerdown', 300, 100));
    el.dispatchEvent(pointer('pointerup', 310, 300));
    expect(h.onSwipeDown).toHaveBeenCalledTimes(1);
    el.dispatchEvent(pointer('pointerdown', 300, 400));
    el.dispatchEvent(pointer('pointerup', 290, 200));
    expect(h.onSwipeUp).toHaveBeenCalledTimes(1);
    // a mouse drag at fit is no swipe; nor is a right button, a cancelled touch or an ignored target
    el.dispatchEvent(pointer('pointerdown', 500, 300, { kind: 'mouse' }));
    el.dispatchEvent(pointer('pointerup', 100, 300, { kind: 'mouse' }));
    el.dispatchEvent(pointer('pointerdown', 500, 300, { kind: 'mouse', button: 2 }));
    el.dispatchEvent(pointer('pointerdown', 500, 300));
    el.dispatchEvent(pointer('pointercancel', 100, 300));
    const skip = document.createElement('span');
    skip.className = 'skip';
    el.append(skip);
    skip.dispatchEvent(pointer('pointerdown', 500, 300));
    skip.dispatchEvent(pointer('pointerup', 100, 300));
    expect(h.onSwipe).toHaveBeenCalledTimes(2);
  });

  it('two quick taps zoom where they were; one tap does nothing', () => {
    const { el, h } = setup();
    el.getBoundingClientRect = () => /** @type {DOMRect} */ ({ left: 0, top: 0, width: 1000, height: 600 });
    el.dispatchEvent(pointer('pointerdown', 600, 400));
    el.dispatchEvent(pointer('pointerup', 602, 401));
    expect(h.onDoubleTap).not.toHaveBeenCalled();
    el.dispatchEvent(pointer('pointerdown', 601, 400));
    el.dispatchEvent(pointer('pointerup', 601, 400));
    expect(h.onDoubleTap).toHaveBeenCalledWith(101, 100);
  });

  const nextFrame = () => new Promise((r) => requestAnimationFrame(() => r(undefined)));

  it('drags a zoomed picture only as far as it goes', async () => {
    const { el, h, view } = setup(2);
    el.dispatchEvent(pointer('pointerdown', 500, 300, { kind: 'mouse' }));
    expect(el.classList.contains('is-grabbing')).toBe(true);
    el.dispatchEvent(pointer('pointermove', 450, 280, { kind: 'mouse' }));
    await nextFrame();
    expect(view()).toEqual({ zoom: 2, panX: -50, panY: -20 });
    el.dispatchEvent(pointer('pointermove', -5000, 300, { kind: 'mouse' }));
    await nextFrame();
    expect(view().panX).toBe(-500);
    el.dispatchEvent(pointer('pointermove', 0, 0, { kind: 'mouse', id: 9 })); // another pointer: ignored
    el.dispatchEvent(pointer('pointerup', -5000, 300, { kind: 'mouse' }));
    expect(el.classList.contains('is-grabbing')).toBe(false);
    expect(h.onSwipe).not.toHaveBeenCalled();
  });

  it('a pinch zooms around the fingers; the finger left carries on panning', async () => {
    const { el, h, view, off } = setup();
    el.getBoundingClientRect = () => /** @type {DOMRect} */ ({ left: 0, top: 0, width: 1000, height: 600 });
    el.dispatchEvent(pointer('pointerdown', 400, 300, { id: 1 }));
    el.dispatchEvent(pointer('pointerdown', 600, 300, { id: 2 }));
    el.dispatchEvent(pointer('pointermove', 300, 300, { id: 1 }));
    el.dispatchEvent(pointer('pointermove', 700, 300, { id: 2 }));
    await nextFrame();
    expect(view().zoom).toBeCloseTo(2, 6);
    el.dispatchEvent(pointer('pointerup', 700, 300, { id: 2 }));
    el.dispatchEvent(pointer('pointermove', 350, 300, { id: 1 }));
    await nextFrame();
    expect(view().panX).toBeCloseTo(50, 6);
    el.dispatchEvent(pointer('pointerup', 350, 300, { id: 1 }));
    expect(h.onSwipe).not.toHaveBeenCalled();
    off();
    const calls = h.setView.mock.calls.length;
    el.dispatchEvent(pointer('pointerdown', 400, 300, { id: 1 }));
    el.dispatchEvent(pointer('pointermove', 300, 300, { id: 1 }));
    expect(h.setView.mock.calls.length).toBe(calls); // removed
  });
});

describe('the More menu', () => {
  function setup(/** @type {any[]} */ items) {
    const host = document.createElement('div');
    host.className = 'quicklook-modal';
    const anchor = document.createElement('button');
    host.append(anchor);
    document.body.append(host);
    anchor.getBoundingClientRect = () => /** @type {DOMRect} */ ({ bottom: 40, right: 300 });
    host.getBoundingClientRect = () => /** @type {DOMRect} */ ({ top: 0, right: 320 });
    const close = openMenu(anchor, items, 'More');
    return { host, anchor, close, menu: /** @type {HTMLElement} */ (host.querySelector('.iv-menu')) };
  }
  const items = () => [
    { id: 'a', label: 'Alpha', onSelect: vi.fn() },
    { id: 'b', label: 'Beta', pressed: true, onSelect: vi.fn() },
    { id: 'c', label: 'Gone', hidden: true, onSelect: vi.fn() },
    { id: 'd', label: 'Delete', danger: true, onSelect: vi.fn() },
  ];

  it('lists the shown items under its button and runs the one picked', () => {
    const list = items();
    const { menu, anchor } = setup(list);
    expect(menu.style.top).toBe('46px');
    expect(menu.style.right).toBe('20px');
    const buttons = Array.from(menu.querySelectorAll('.iv-menu-item'));
    expect(buttons.map((b) => b.textContent)).toEqual(['Alpha', 'Beta', 'Delete']);
    expect(buttons[1].getAttribute('role')).toBe('menuitemcheckbox');
    expect(buttons[1].getAttribute('aria-checked')).toBe('true');
    expect(buttons[2].classList.contains('is-danger')).toBe(true);
    expect(document.activeElement).toBe(buttons[0]);
    /** @type {HTMLElement} */ (buttons[2]).click();
    expect(list[3].onSelect).toHaveBeenCalled();
    expect(document.querySelector('.iv-menu')).toBeNull();
    expect(anchor.getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(anchor);
  });

  it('arrow keys move, Escape closes, a click outside closes, Cancel closes', () => {
    let { menu, anchor } = setup(items());
    const key = (/** @type {string} */ k) =>
      /** @type {HTMLElement} */ (document.activeElement).dispatchEvent(
        new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true })
      );
    key('ArrowDown');
    expect(document.activeElement?.textContent).toBe('Beta');
    key('End');
    expect(document.activeElement?.classList.contains('iv-menu-cancel')).toBe(true);
    key('ArrowDown'); // round to the top
    expect(document.activeElement?.textContent).toBe('Alpha');
    key('ArrowUp');
    key('Home');
    expect(document.activeElement?.textContent).toBe('Alpha');
    key('x'); // other keys stay in the menu
    expect(document.querySelector('.iv-menu')).not.toBeNull();
    key('Escape');
    expect(document.querySelector('.iv-menu')).toBeNull();
    expect(document.activeElement).toBe(anchor);
    ({ menu } = setup(items()));
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    expect(menu.isConnected).toBe(false);
    ({ menu } = setup(items()));
    /** @type {HTMLElement} */ (menu.querySelector('.iv-menu-cancel')).click();
    expect(menu.isConnected).toBe(false);
  });

  it('is a sheet on a phone (no position of its own); opening another closes the first', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    const first = setup(items()).menu;
    expect(first.style.top).toBe('');
    const second = setup(items()).menu;
    expect(first.isConnected).toBe(false);
    expect(second.isConnected).toBe(true);
  });
});

describe('slideshow', () => {
  function setup(count = 4) {
    const stage = document.createElement('div');
    document.body.append(stage);
    let at = 0;
    const host = {
      stage,
      count: () => count,
      index: () => at,
      show: vi.fn((i) => (at = i)),
      onChange: vi.fn(),
    };
    return { stage, host, show: createSlideshow(host) };
  }
  const bar = () => /** @type {HTMLElement} */ (document.querySelector('.iv-show-bar'));
  const btn = (/** @type {string} */ w) => /** @type {HTMLElement} */ (bar().querySelector(`[data-show="${w}"]`));

  it('moves on at the chosen pace, pauses, and remembers the pace', async () => {
    vi.useFakeTimers();
    localStorage.removeItem('kiboto_slideshow');
    const { host, show } = setup();
    expect(show.start()).toBe(true);
    expect(show.start()).toBe(false); // already running
    expect(host.onChange).toHaveBeenCalledWith(true);
    await vi.advanceTimersByTimeAsync(5000);
    expect(host.show).toHaveBeenLastCalledWith(1);
    btn('pause').click();
    expect(btn('pause').getAttribute('aria-label')).toBe(t('iv.show_resume'));
    await vi.advanceTimersByTimeAsync(20000);
    expect(host.show).toHaveBeenCalledTimes(1);
    btn('pause').click();
    const pace = /** @type {HTMLSelectElement} */ (bar().querySelector('select'));
    pace.value = '3';
    pace.dispatchEvent(new Event('change', { bubbles: true }));
    expect(JSON.parse(String(localStorage.getItem('kiboto_slideshow')))).toEqual({ pace: 3, shuffle: false });
    await vi.advanceTimersByTimeAsync(3000);
    expect(host.show).toHaveBeenLastCalledWith(2);
    show.restartTimer();
    btn('stop').click();
    expect(show.running).toBe(false);
    expect(bar()).toBeNull();
    expect(host.onChange).toHaveBeenLastCalledWith(false);
    localStorage.removeItem('kiboto_slideshow');
  });

  it('shuffles through every other photo, and the bar hides when the pointer rests', async () => {
    vi.useFakeTimers();
    localStorage.setItem('kiboto_slideshow', JSON.stringify({ pace: 10, shuffle: false }));
    const { stage, host, show } = setup(5);
    expect(show.toggle()).toBe(true);
    btn('shuffle').click();
    expect(btn('shuffle').getAttribute('aria-pressed')).toBe('true');
    await vi.advanceTimersByTimeAsync(2600);
    expect(bar().classList.contains('is-idle')).toBe(true);
    expect(stage.classList.contains('iv-idle')).toBe(true);
    stage.dispatchEvent(new Event('pointermove'));
    expect(bar().classList.contains('is-idle')).toBe(false);
    await vi.advanceTimersByTimeAsync(40000);
    const seen = host.show.mock.calls.map((c) => c[0]);
    expect(new Set(seen)).toEqual(new Set([1, 2, 3, 4]));
    expect(show.toggle()).toBe(false);
    localStorage.removeItem('kiboto_slideshow');
  });

  it('waits while the tab is hidden; one photo has no slideshow; bad saved choices fall back', async () => {
    vi.useFakeTimers();
    localStorage.setItem('kiboto_slideshow', '{not json');
    const one = setup(1);
    expect(one.show.start()).toBe(false);
    document.body.innerHTML = '';
    const { host, show } = setup(2);
    show.start();
    Object.defineProperty(document, 'hidden', { configurable: true, value: true });
    await vi.advanceTimersByTimeAsync(15000);
    expect(host.show).not.toHaveBeenCalled();
    Object.defineProperty(document, 'hidden', { configurable: true, value: false });
    await vi.advanceTimersByTimeAsync(5000);
    expect(host.show).toHaveBeenCalledWith(1);
    show.togglePause();
    show.stop();
    show.stop(); // twice is fine
    localStorage.removeItem('kiboto_slideshow');
  });
});

describe('the strip of thumbnails', () => {
  const items = Array.from({ length: 200 }, (_, i) => ({ path: `/p/${i}.jpg`, name: `${i}.jpg`, mtime: i + 1 }));

  it('draws the window around the shown photo, follows the keys and picks with a click', () => {
    const el = document.createElement('div');
    document.body.append(el);
    const onPick = vi.fn();
    const strip = createFilmstrip(el, { items, index: 100, onPick });
    expect(el.getAttribute('role')).toBe('toolbar');
    expect(strip.drawnCount).toBe(40);
    const active = /** @type {HTMLElement} */ (el.querySelector('.active'));
    expect(active.dataset.idx).toBe('100');
    expect(active.getAttribute('aria-label')).toBe(t('iv.strip_item', '', { name: '100.jpg', n: 101, total: 200 }));
    /** @type {HTMLElement} */ (el.querySelector('[data-idx="101"]')).click();
    expect(onPick).toHaveBeenCalledWith(101);
    active.click(); // the shown one: nothing
    expect(onPick).toHaveBeenCalledTimes(1);
    active.focus();
    el.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(document.activeElement?.getAttribute('data-idx')).toBe('101');
    el.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', bubbles: true })); // not the strip's
    expect(document.activeElement?.getAttribute('data-idx')).toBe('101');
    strip.setIndex(150);
    expect(el.querySelector('.active')?.getAttribute('data-idx')).toBe('150');
    strip.setItems(
      items.slice(0, 3).map((it) => ({ ...it, badge: 'RAW' })),
      2
    );
    expect(strip.drawnCount).toBe(3);
    expect(el.querySelector('.iv-strip-badge')?.textContent).toBe('RAW');
  });

  it('with a layout: scrolls the shown one into the middle and draws what scrolling reveals', () => {
    const el = document.createElement('div');
    document.body.append(el);
    sizeOf(el, 520, 60);
    const scrolls = /** @type {any[]} */ ([]);
    el.scrollTo = /** @type {any} */ (
      (/** @type {any} */ o) => {
        scrolls.push(o);
        el.scrollLeft = o.left;
      }
    );
    Object.defineProperty(el, 'scrollLeft', { configurable: true, writable: true, value: 0 });
    const strip = createFilmstrip(el, { items, index: 50, onPick: vi.fn() });
    expect(scrolls[0]).toEqual({ left: 50 * 52 - (260 - 26), behavior: 'auto' });
    el.dispatchEvent(new Event('scroll'));
    expect(el.querySelector('[data-idx="50"]')).not.toBeNull();
    expect(el.querySelector('[data-idx="0"]')).toBeNull();
    expect(/** @type {HTMLElement} */ (el.firstElementChild).hidden).toBe(false); // the pad before
    strip.setIndex(52);
    expect(scrolls[1].behavior).toBe('smooth'); // close by: a smooth scroll
    /** @type {HTMLElement} */ (el.querySelector('[data-idx="52"]')).focus();
    const key = (/** @type {string} */ k) => el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true }));
    key('Home');
    expect(document.activeElement?.getAttribute('data-idx')).toBe('0');
    key('End');
    expect(document.activeElement?.getAttribute('data-idx')).toBe('199');
    key('ArrowLeft');
    expect(document.activeElement?.getAttribute('data-idx')).toBe('198');
    expect(/** @type {HTMLElement} */ (el.lastElementChild).hidden).toBe(true); // nothing after
  });
});

describe('Deep Zoom tiles on a canvas', () => {
  const dzi = /** @type {any} */ (parseDzi('{"width": 4096, "height": 2048, "tile_size": 512}'));

  it('draws the tiles in view as they arrive and forgets the oldest past 400', async () => {
    restoreAll(fakeImageLoads({ width: 512, height: 512 }));
    const canvas = fakeCanvas();
    undo.push(canvas.restore);
    vi.stubGlobal('requestAnimationFrame', (/** @type {any} */ f) => setTimeout(f, 0));
    vi.stubGlobal('cancelAnimationFrame', (/** @type {any} */ id) => clearTimeout(id));
    const vp = document.createElement('div');
    document.body.append(vp);
    sizeOf(vp, 1000, 500);
    const layer = new TileLayer(vp, dzi, '/p/big.tif');
    expect(vp.querySelector('canvas.iv-tiles')).not.toBeNull();
    // the whole picture at 1000 px wide: level 10 (1024 px), 2 tiles
    layer.place({ left: 0, top: 0, width: 1000, height: 500 });
    await tick();
    expect([...layer.cache.keys()]).toEqual(['10/0/0', '10/1/0']);
    await tick(); // the tiles arrived: drawn
    await tick();
    expect(canvas.calls.filter((c) => c[0] === 'drawImage').length).toBeGreaterThanOrEqual(2);
    layer.setHidden(true);
    expect(layer.canvas.classList.contains('is-hidden')).toBe(true);
    layer.draw(); // hidden: nothing drawn
    layer.setHidden(false);
    // off screen: nothing to draw
    layer.place({ left: 5000, top: 0, width: 1000, height: 500 });
    await tick();
    for (let i = 0; i < 405; i++) layer.tile(12, i, 0);
    expect(layer.cache.size).toBe(400);
    expect(layer.cache.has('10/0/0')).toBe(false);
    layer.tile(12, 404, 0); // known: moved to the end
    expect([...layer.cache.keys()].pop()).toBe('12/404/0');
    layer.schedule();
    layer.destroy();
    expect(vp.querySelector('canvas')).toBeNull();
    expect(layer.cache.size).toBe(0);
  });
});

function restoreAll(/** @type {() => void} */ f) {
  undo.push(f);
}

describe('file actions', () => {
  it('a file larger than the bin keeps is moved only when the person says so', async () => {
    const post = vi.spyOn(api, 'post').mockImplementation(async (_url, b) => {
      if (!b.large_ok) throw Object.assign(new Error('too large'), { error: 'too_large_for_bin' });
      return { trash_id: 'bin-1' };
    });
    vi.mocked(toast.showConfirmToast).mockImplementationOnce((_t, _m, ok) => ok());
    expect(await actions.moveToBin(['/p/huge.mov'])).toEqual(['bin-1']);
    expect(post).toHaveBeenLastCalledWith('/api/fs/delete', { path: '/p/huge.mov', large_ok: true });
    vi.mocked(toast.showConfirmToast).mockImplementationOnce((_t, _m, _ok, no) => no());
    expect(await actions.moveToBin(['/p/huge.mov'])).toEqual([]);
    expect(toast.showToast).toHaveBeenCalledWith(t('iv.bin_failed', '', { error: 'huge.mov: too large' }), 'error');
  });

  it('a failed restore is said; nothing restored, nothing undone', async () => {
    vi.spyOn(api, 'post').mockRejectedValue(new Error('gone'));
    const done = vi.fn();
    actions.offerBinUndo(['x'], done);
    await vi.mocked(toast.showActionToast).mock.calls[0][2]();
    expect(toast.showToast).toHaveBeenCalledWith(t('toast.restore_failed', '', { error: 'gone' }), 'error');
    expect(done).not.toHaveBeenCalled();
  });

  it('renames with the name typed, and not when it is the same or empty', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    const answer = (/** @type {any} */ v) =>
      vi.mocked(toast.showPromptToast).mockImplementationOnce((_t, _m, _d, ok) => ok(v));
    answer(' new.jpg ');
    expect(await actions.renamePhoto('/p/old.jpg')).toBe('/p/new.jpg');
    expect(post).toHaveBeenCalledWith('/api/fs/rename', { path: '/p/old.jpg', new_name: 'new.jpg' });
    expect(toast.showToast).toHaveBeenCalledWith(t('iv.renamed', '', { name: 'new.jpg' }), 'success');
    answer('top.jpg');
    expect(await actions.renamePhoto('/old.jpg')).toBe('/top.jpg');
    answer('old.jpg');
    expect(await actions.renamePhoto('/p/old.jpg')).toBeNull();
    answer('');
    expect(await actions.renamePhoto('/p/old.jpg')).toBeNull();
    vi.mocked(toast.showPromptToast).mockImplementationOnce((_t, _m, _d, _ok, cancel) => cancel());
    expect(await actions.renamePhoto('/p/old.jpg')).toBeNull();
    post.mockRejectedValue(new Error('exists'));
    answer('b.jpg');
    expect(await actions.renamePhoto('/p/old.jpg')).toBeNull();
    expect(toast.showToast).toHaveBeenLastCalledWith(t('iv.rename_failed', '', { error: 'exists' }), 'error');
  });

  it('moves through the folder picker, and says so where there is none', async () => {
    expect(await actions.movePhoto('/p/a.jpg')).toBe(false);
    expect(toast.showToast).toHaveBeenCalledWith(t('iv.move_unavailable'), 'info');
    let dest = '/q/';
    vi.stubGlobal('openFolderBrowser', (/** @type {string} */ start, /** @type {any} */ cb) => {
      expect(start).toBe('/p');
      cb(dest);
    });
    expect(await actions.movePhoto('/p/a.jpg')).toBe(true);
    expect(fm.executeTransferWithConflictCheck).toHaveBeenCalledWith(['/p/a.jpg'], '/q', 'move');
    dest = '/p';
    expect(await actions.movePhoto('/p/a.jpg')).toBe(false); // the same folder
    dest = '/r';
    vi.mocked(fm.executeTransferWithConflictCheck).mockRejectedValueOnce(new Error('no space'));
    expect(await actions.movePhoto('/p/a.jpg')).toBe(false);
    expect(toast.showToast).toHaveBeenLastCalledWith(t('toast.transfer_failed', '', { error: 'no space' }), 'error');
  });

  it("opens File Explorer's share dialog", async () => {
    const anchor = document.createElement('button');
    await actions.sharePhoto('/p/a.jpg', anchor);
    expect(fm.openShareLinkModal).toHaveBeenCalledWith('/p/a.jpg', 'a.jpg', anchor);
    vi.mocked(fm.openShareLinkModal).mockImplementationOnce(() => {
      throw new Error('no links');
    });
    await actions.sharePhoto('/p/a.jpg', null);
    expect(toast.showToast).toHaveBeenCalledWith(t('iv.share_failed', '', { error: 'no links' }), 'error');
  });

  it('copies the picture as PNG drawn from the loaded one, or the path where it cannot', async () => {
    const images = fakeImageLoads({ width: 8000, height: 8000 });
    const canvas = fakeCanvas();
    undo.push(canvas.restore);
    const toBlob = vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation(function (cb) {
      cb(new Blob(['x'], { type: 'image/png' }));
    });
    const png = await actions.pngOf(null, '/fallback.webp');
    expect(png.type).toBe('image/png');
    const drawn = /** @type {HTMLCanvasElement} */ (toBlob.mock.contexts[0]);
    expect(drawn.width * drawn.height).toBeLessThanOrEqual(40e6 + 20000); // under 40 MP
    toBlob.mockImplementation((cb) => cb(null));
    await expect(actions.pngOf(null, '/fallback.webp')).rejects.toThrow('png');
    images();
    restoreAll(fakeImageLoads({ fail: () => true }));
    await expect(actions.pngOf(null, '/broken.webp')).rejects.toThrow('load');
    // without the clipboard's picture support: the path
    Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true });
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
    expect(await actions.copyPicture('/p/a.jpg', null, '/x')).toBe(false);
    expect(writeText).toHaveBeenCalledWith('/p/a.jpg');
    expect(toast.showToast).toHaveBeenLastCalledWith(t('ql.copied_path'), 'info');
    writeText.mockRejectedValue(new Error('denied'));
    await actions.copyPicture('/p/a.jpg', null, '/x');
    expect(toast.showToast).toHaveBeenLastCalledWith(t('toast.failed_to_copy'), 'error');
    // @ts-ignore
    delete navigator.clipboard;
    // @ts-ignore
    delete window.isSecureContext;
  });
});

describe('the photo endpoints', () => {
  it('reads tiles as text, and remembers a server without them', async () => {
    const request = vi
      .spyOn(api, 'request')
      .mockResolvedValueOnce(/** @type {any} */ ({ ok: true, text: async () => '<Image/>' }))
      .mockResolvedValueOnce(/** @type {any} */ ({ ok: false, status: 500, json: async () => ({ detail: 'x' }) }))
      .mockResolvedValueOnce(
        /** @type {any} */ ({
          ok: false,
          status: 404,
          json: async () => {
            throw new Error('not json');
          },
        })
      );
    expect(await photoApi.getTiles('/p/a.tif')).toBe('<Image/>');
    expect(request.mock.calls[0][0]).toBe('/api/fs/image/tiles?path=%2Fp%2Fa.tif');
    await expect(photoApi.getTiles('/p/a.tif', '/t?path=1')).rejects.toThrow('HTTP 500');
    expect(await photoApi.getTiles('/p/a.tif')).toBeNull();
    expect(photoApi.hasFeature('tiles')).toBe(false);
    expect(await photoApi.getTiles('/p/a.tif')).toBeNull();
    expect(request).toHaveBeenCalledTimes(3); // asked once
  });

  it('a 404 with its own detail is an answer, not a missing route; 405 is missing', async () => {
    const get = vi
      .spyOn(api, 'get')
      .mockRejectedValue(Object.assign(new Error('No such photo'), { status: 404, body: { detail: 'No such photo' } }));
    await expect(photoApi.getMeta('/p/a.jpg')).rejects.toThrow('No such photo');
    expect(photoApi.hasFeature('meta')).toBe(true);
    get.mockRejectedValue({ status: 405 });
    expect(await photoApi.getMeta('/p/a.jpg')).toBeNull();
    expect(photoApi.hasFeature('meta')).toBe(false);
    photoApi.markMissing('lookalikes');
    expect(await photoApi.getLookalikes('/p')).toBeNull();
  });

  it('reads the answers in their older shapes too', async () => {
    const get = vi.spyOn(api, 'get');
    get.mockResolvedValueOnce({ indexed: false });
    expect(await photoApi.getInsights('/p/a.jpg')).toBeNull();
    get.mockResolvedValueOnce([{ primary: '/a', members: ['/a', '/b'] }, { bad: 1 }]);
    expect(await photoApi.getPairs('/p')).toEqual([{ primary: '/a', members: ['/a', '/b'] }]);
    get.mockResolvedValueOnce({ pairs: [{ primary: '/c', members: [] }] });
    expect(await photoApi.getPairs('/p')).toEqual([{ primary: '/c', members: [] }]);
    get.mockResolvedValueOnce({ nothing: true });
    expect(await photoApi.getPairs('/p')).toBeNull();
    get.mockResolvedValueOnce({ state: 'scanning' });
    expect(await photoApi.getWholeTimeline('/p')).toEqual({ state: 'scanning' });
    get.mockResolvedValueOnce({ days: [{ date: 'd', items: [{ path: '/x' }] }], next_offset: 1000 });
    get.mockResolvedValueOnce({ oops: true });
    expect((await photoApi.getWholeTimeline('/p')).days.length).toBe(1);
    get.mockResolvedValueOnce({ image: ['jpg'] });
    expect(await photoApi.getFormats()).toEqual({ image: ['jpg'] });
    expect(get).toHaveBeenLastCalledWith('/api/fs/formats', { ttlMs: 600000 });
    get.mockResolvedValueOnce({ status: 'ok' });
    await photoApi.getPreview('/p/a b.jpg');
    expect(get).toHaveBeenLastCalledWith('/api/fs/preview?path=%2Fp%2Fa%20b.jpg');
  });

  it('builds addresses: a changed file gets a new version; GIFs come whole', () => {
    expect(photoApi.screenUrl({ path: '/p/a.gif', mtime: 3 }, 800)).toBe('/api/fs/download?path=%2Fp%2Fa.gif&v=3');
    expect(photoApi.screenUrl({ path: '/p/a.gif' }, 800)).toBe('/api/fs/download?path=%2Fp%2Fa.gif');
    expect(photoApi.thumbAddress({ path: '/p/a.svg' })).toBe('/api/fs/download?path=%2Fp%2Fa.svg');
    expect(photoApi.screenUrl({ path: '/p/a.jpg' }, 100)).toBe('/api/fs/preview/image?path=%2Fp%2Fa.jpg&max_dim=320');
    // Photos on a screen that shows HDR; a GIF comes whole either way
    expect(photoApi.screenUrl({ path: '/p/a.jpg' }, 100, true)).toBe(
      '/api/fs/preview/image?path=%2Fp%2Fa.jpg&max_dim=320&hdr=1'
    );
    expect(photoApi.screenUrl({ path: '/p/a.gif' }, 800, true)).toBe('/api/fs/download?path=%2Fp%2Fa.gif');
    photoApi.bumpVersion('/p/a.jpg');
    expect(photoApi.versionOf({ path: '/p/a.jpg', mtime: 1 })).toMatch(/^k/);
    expect(photoApi.motionUrl('/p/a.jpg')).toBe('/api/fs/photo/motion?path=%2Fp%2Fa.jpg');
    expect(photoApi.editTurns({ rotate: -90 })).toBe(3);
    expect(photoApi.editTurns(null)).toBe(0);
  });

  it('saves an edit with the turn in degrees and turns the file as shown', async () => {
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    await photoApi.putEdit('/p/a.jpg', { rotate: -1, crop: null });
    expect(put).toHaveBeenCalledWith('/api/fs/photo/edit?path=%2Fp%2Fa.jpg', { rotate: 270, crop: null });
    await photoApi.putMeta('/p/a.jpg', { rating: 2 });
    expect(put).toHaveBeenLastCalledWith('/api/fs/photo/meta?path=%2Fp%2Fa.jpg', { rating: 2 });
  });
});

describe('the details panel', () => {
  const META = {
    path: '/p/DSCF1.RAF',
    ext: '.raf',
    size: 30_000_000,
    dimensions: '6240 × 4160',
    megapixels: '26 MP',
    bit_depth: 14,
    color_mode: 'RGB',
    hdr: true,
    color_profile: 'Adobe RGB',
    orientation: { value: 1, label: 'Upright' },
    exif: {
      camera: 'Fujifilm X-T5',
      lens: 'XF 23mm',
      lens_spec: '23mm F1.4',
      shutter_speed: '1/250',
      aperture: 'f/2.8',
      iso: 'ISO 400',
      focal_length: '23 mm',
      focal_length_35mm: '35 mm',
      exposure_bias: '+0.3 EV',
      exposure_program: 'Manual',
      metering_mode: 'Spot',
      flash: 'No flash',
      white_balance: 'Auto',
      scene_type: 'Standard',
      subject_distance: '2 m',
      taken_at: '2026-05-01T10:20:30+02:00',
      utc_offset: '+02:00',
      rating: 3,
      artist: 'Ana',
      copyright: '© Ana',
      software: 'Firmware 2',
      body_serial: '123',
      lens_serial: '456',
      gps: { lat: 38.7, lon: -9.1, altitude_m: 12, direction: 90 },
      maker_settings: {
        title: 'Fujifilm settings',
        rows: [
          { label: 'Film simulation', value: 'Classic Chrome' },
          { label: 'White balance', value: 'Auto, R+1' },
          { label: 'Something new', value: 'yes' },
        ],
      },
    },
  };

  it('shows the camera data, the place and the file, and the marks can be changed', async () => {
    const el = document.createElement('div');
    document.body.append(el);
    const onMark = vi.fn();
    const onLabel = vi.fn();
    const onLookalikes = vi.fn();
    renderInspector(el, {
      meta: META,
      insights: {
        caption: 'Tram',
        tags: ['tram', '', 'street'],
        palette: ['#112233', 'zzz', 'aabbcc'],
        similar_count: 1,
        duplicate_of: '/q/DSCF1.RAF',
      },
      marks: { favourite: true, rating: 2, caption: 'Lisbon', tags: ['trip'], favourite_from: 'kib' },
      label: 'red',
      canMark: true,
      pair: { kind: 'raw_jpeg', members: ['/p/DSCF1.RAF', '/p/DSCF1.JPG'] },
      onMark,
      onLabel,
      onLookalikes,
    });
    const text = el.textContent || '';
    for (const s of [
      'Fujifilm X-T5',
      '23mm F1.4',
      '1/250',
      '400',
      '35 mm',
      'Classic Chrome',
      'Something new',
      'Adobe RGB',
    ])
      expect(text).toContain(s);
    expect(text).not.toContain('Upright'); // upright: nothing to say
    expect(text).toContain('(UTC+02:00)');
    expect(text).toContain('RAF · 14-bit · RGB · HDR');
    expect(text).toContain('★★★☆☆');
    expect(text).toContain('12 m');
    expect(text).toContain('90°');
    expect(text).toContain('DSCF1.JPG');
    expect(text).toContain(t('iv.duplicate_of', '', { name: 'DSCF1.RAF' }));
    // the white balance is in the maker settings: not twice
    expect(text.split('Auto').length - 1).toBe(1);
    expect(el.querySelectorAll('.iv-palette span').length).toBe(2);
    expect(/** @type {HTMLElement} */ (el.querySelector('.iv-palette span')).style.background).toBe('rgb(17, 34, 51)');
    expect(el.querySelector('.quicklook-map-link')?.getAttribute('href')).toContain('mlat=38.7');
    expect(text).toContain(t('iv.fav_from_kib'));
    /** @type {HTMLElement} */ (el.querySelector('[data-mark="favourite"]')).click();
    expect(onMark).toHaveBeenLastCalledWith({ favourite: false });
    /** @type {HTMLElement} */ (el.querySelector('[data-rate="5"]')).click();
    expect(onMark).toHaveBeenLastCalledWith({ rating: 5 });
    /** @type {HTMLElement} */ (el.querySelector('.iv-star-clear')).click();
    expect(onMark).toHaveBeenLastCalledWith({ rating: 0 });
    /** @type {HTMLElement} */ (el.querySelector('[data-label-pick="green"]')).click();
    expect(onLabel).toHaveBeenLastCalledWith('green');
    /** @type {HTMLElement} */ (el.querySelector('[data-label-pick=""]')).click();
    expect(onLabel).toHaveBeenLastCalledWith('');
    /** @type {HTMLElement} */ (el.querySelector('[data-iv-action="lookalikes"]')).click();
    expect(onLookalikes).toHaveBeenCalled();
    const caption = /** @type {HTMLTextAreaElement} */ (el.querySelector('.iv-caption-input'));
    caption.value = '  Tram 28 ';
    caption.dispatchEvent(new Event('change'));
    expect(onMark).toHaveBeenLastCalledWith({ caption: 'Tram 28' });
    const tags = /** @type {HTMLInputElement} */ (el.querySelector('.iv-tags-input'));
    tags.value = 'a, , b ,c';
    tags.dispatchEvent(new Event('change'));
    expect(onMark).toHaveBeenLastCalledWith({ tags: ['a', 'b', 'c'] });
    // copy path
    Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true });
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
    /** @type {HTMLElement} */ (el.querySelector('#ql-copy-path-btn')).click();
    await tick();
    expect(writeText).toHaveBeenCalledWith('/p/DSCF1.RAF');
    expect(toast.showToast).toHaveBeenLastCalledWith(t('common.copied'), 'success');
    writeText.mockRejectedValue(new Error('no'));
    /** @type {HTMLElement} */ (el.querySelector('#ql-copy-path-btn')).click();
    await tick();
    expect(toast.showToast).toHaveBeenLastCalledWith(t('toast.failed_to_copy'), 'error');
    // @ts-ignore
    delete navigator.clipboard;
    // @ts-ignore
    delete window.isSecureContext;
  });

  it('with little known: only what there is, a place by name, the date from Kib', () => {
    const el = document.createElement('div');
    renderInspector(el, {
      meta: { path: '/p/a.jpg', exif: { date_taken: '' } },
      insights: { place: { name: 'Porto' }, taken_at: '2026-01-02T03:04:05' },
      canMark: false,
    });
    const text = el.textContent || '';
    expect(text).toContain('Porto');
    expect(text).toContain('2026');
    expect(el.querySelector('.iv-star')).toBeNull(); // no marks on this server
    expect(el.querySelector('.iv-swatch')).not.toBeNull(); // colour labels work everywhere
    expect(el.querySelector('.quicklook-camera-card')).toBeNull();
    expect(el.querySelector('.iv-map')).toBeNull();
  });

  it('says how the photo stands, when it was taken, and what a pair is called', () => {
    expect(orientationText({ orientation: { value: 6, label: 'Turned' } }, {})).toBe('Turned');
    expect(orientationText({}, { orientation: 'Rotate 90 CW' })).toBe('Rotate 90 CW');
    expect(orientationText({}, {})).toBe('');
    expect(takenText({ date_taken: '2020:01:01' })).toBe('2020:01:01');
    expect(takenText({ taken_at: '2026-05-01T10:20:30' })).toContain('2026');
    expect(takenText({ taken_at: '2026-05-01T10:20:30', utc_offset: '-03:00' })).toContain('UTC−03:00');
    expect(pairWord('raw_jpeg')).toBe(t('iv.pair_raw'));
    expect(pairWord('live')).toBe(t('iv.pair_live'));
    expect(pairWord('burst')).toBe(t('iv.pair_burst'));
    expect(pairWord('other')).toBe('');
  });
});
