/** smallgap: a moving picture (animated GIF, PNG, WebP, AVIF) plays in its Photos tile on hover or
 *  focus, on a computer, one at a time, never under reduce motion; a small mark shows which move. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  bytesMove,
  forgetMoving,
  isMoving,
  lookAtQueue,
  mayMove,
  movingAttr,
  movingKey,
  nowPlaying,
  originalUrl,
  play,
  stop,
  stillPlease,
  wantLook,
  watchMoving,
  MOVING_MAX,
  SNIFF_BYTES,
} from '../components/photos-app/moving.js';
import { tileHtml } from '../components/photos-app/grid.js';
import { jtileHtml } from '../components/photos-app/timeline.js';

const flush = async (n = 12) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const bytes = (...parts) => {
  const out = [];
  for (const p of parts) {
    if (typeof p === 'string') for (const ch of p) out.push(ch.charCodeAt(0));
    else if (Array.isArray(p)) out.push(...p);
    else out.push(p);
  }
  return new Uint8Array(out);
};
const u32 = (n) => [(n >>> 24) & 255, (n >>> 16) & 255, (n >>> 8) & 255, n & 255];
const pngChunk = (type, len = 0) => [
  ...u32(len),
  ...Array.from(type, (c) => c.charCodeAt(0)),
  ...new Array(len).fill(0),
  0,
  0,
  0,
  0,
];

// a GIF without a colour table: header, screen (no table), then blocks
const GIF_HEAD = ['GIF89a', 1, 0, 1, 0, 0, 0, 0];
const FRAME = [0x2c, 0, 0, 0, 0, 1, 0, 1, 0, 0, 2, 2, 0x4c, 0x01, 0];
const GIF_ONE = bytes(...GIF_HEAD, FRAME, 0x3b);
const GIF_TWO = bytes(...GIF_HEAD, [0x21, 0xf9, 4, 0, 0, 0, 0, 0], FRAME, [0x21, 0xf9, 4, 0, 0, 0, 0, 0], FRAME, 0x3b);
const GIF_LOOP = bytes(...GIF_HEAD, [0x21, 0xff, 11], 'NETSCAPE2.0', [3, 1, 0, 0, 0], FRAME, 0x3b);
const PNG_SIG = [0x89, 'PNG', 13, 10, 26, 10];
const APNG = bytes(...PNG_SIG, pngChunk('IHDR', 13), pngChunk('acTL', 8), pngChunk('IDAT', 4));
const PNG = bytes(...PNG_SIG, pngChunk('IHDR', 13), pngChunk('IDAT', 4), pngChunk('acTL', 8));
const webp = (flags) => bytes('RIFF', [0, 0, 0, 0], 'WEBP', 'VP8X', [10, 0, 0, 0], flags, [0, 0, 0]);
const avif = (major, brands = []) => bytes(u32(16 + 4 * brands.length), 'ftyp', major, [0, 0, 0, 0], ...brands);

const g = /** @type {any} */ (globalThis);
let media = { hover: true, reduce: false };
const realMatch = window.matchMedia;

beforeEach(() => {
  forgetMoving();
  media = { hover: true, reduce: false };
  window.matchMedia = /** @type {any} */ (
    (q) => ({
      matches: q.includes('hover') ? media.hover : q.includes('reduced-motion') ? media.reduce : false,
      media: q,
      addEventListener() {},
      removeEventListener() {},
    })
  );
  document.body.removeAttribute('data-performance-mode');
});
afterEach(() => {
  window.matchMedia = realMatch;
  document.body.innerHTML = '';
  delete g.IntersectionObserver;
});

describe('which files move', () => {
  it('reads GIF, PNG, WebP and AVIF headers', () => {
    expect(bytesMove(GIF_ONE, 'a.gif')).toBe(false);
    expect(bytesMove(GIF_TWO, 'a.gif')).toBe(true);
    expect(bytesMove(GIF_LOOP, 'a.GIF')).toBe(true);
    expect(bytesMove(APNG, 'a.png')).toBe(true);
    expect(bytesMove(PNG, 'a.png')).toBe(false);
    expect(bytesMove(webp(0x02), 'a.webp')).toBe(true);
    expect(bytesMove(webp(0x10), 'a.webp')).toBe(false);
    expect(bytesMove(avif('avis'), 'a.avif')).toBe(true);
    expect(bytesMove(avif('avif', ['mif1', 'avis']), 'a.avif')).toBe(true);
    expect(bytesMove(avif('avif', ['mif1']), 'a.avif')).toBe(false);
    expect(bytesMove(GIF_TWO, 'a.jpg')).toBe(false);
    expect(bytesMove(bytes('nothing'), 'a.gif')).toBe(false);
  });

  it('only looks at pictures of a moving kind, up to 8 MB, on a drive that is awake', () => {
    expect(mayMove({ path: '/p/a.gif', name: 'a.gif', size: 1000 })).toBe(true);
    expect(mayMove({ path: '/p/a.jpg', name: 'a.jpg', size: 1000 })).toBe(false);
    expect(mayMove({ path: '/p/a.gif', name: 'a.gif', size: MOVING_MAX + 1 })).toBe(false);
    expect(mayMove({ path: '/p/a.gif', name: 'a.gif', size: 0 })).toBe(false);
    expect(mayMove({ path: '/p/a.gif', name: 'a.gif', size: 10, asleep: true })).toBe(false);
  });

  it('plays the original from the address the viewer uses', () => {
    expect(originalUrl({ path: '/photos/a b.gif', mtime: 5 })).toContain(
      '/api/fs/preview/image?path=%2Fphotos%2Fa%20b.gif&v=5'
    );
  });
});

describe('the tiles', () => {
  const p = { path: '/photos/cat.gif', name: 'cat.gif', size: 5000, mtime: 7 };
  const fetcher = (body) => vi.fn(async () => ({ ok: true, body: null, arrayBuffer: async () => body.buffer }));

  it('a touch device renders LIVE badge and supports badge tap toggle + press-and-hold', async () => {
    media.hover = false;
    expect(movingAttr(p)).toBe(movingKey(p));
    document.body.innerHTML = `<div id="g">${tileHtml(p, 0)}</div>`;
    const root = /** @type {HTMLElement} */ (document.getElementById('g'));
    const tile = /** @type {HTMLElement} */ (root.querySelector('.pa-tile'));
    watchMoving(root, fetcher(GIF_TWO));
    await flush();
    const badge = /** @type {HTMLElement} */ (tile.querySelector('.pa-tile-moving'));
    expect(badge).not.toBeNull();
    expect(badge.textContent).toContain('LIVE');
    const tileClicks = vi.fn();
    root.addEventListener('click', tileClicks);
    // Tap LIVE badge starts playback without bubbling to tile open
    badge.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
    expect(nowPlaying()).toBe(tile);
    expect(tileClicks).not.toHaveBeenCalled();
    // Second tap stops playback
    badge.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
    expect(nowPlaying()).toBeNull();
    // Touch press-and-hold plays until release
    vi.useFakeTimers();
    try {
      const pd = new Event('pointerdown', { bubbles: true });
      Object.assign(pd, { pointerType: 'touch', clientX: 20, clientY: 20 });
      tile.dispatchEvent(pd);
      vi.advanceTimersByTime(360);
      expect(nowPlaying()).toBe(tile);
      tile.dispatchEvent(new Event('pointerup', { bubbles: true }));
      expect(nowPlaying()).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('a computer looks at the file once (the first bytes only), marks the tile', async () => {
    document.body.innerHTML = `<div id="g">${tileHtml(p, 0)}${jtileHtml(p, 0, null)}</div>`;
    const root = /** @type {HTMLElement} */ (document.getElementById('g'));
    const tile = /** @type {HTMLElement} */ (root.querySelector('.pa-tile'));
    expect(tile.dataset.mv).toBe(movingKey(p));
    const get = fetcher(GIF_TWO);
    watchMoving(root, get);
    await flush();
    expect(get).toHaveBeenCalledTimes(1);
    expect(get.mock.calls[0][1].headers.Range).toBe(`bytes=0-${SNIFF_BYTES - 1}`);
    expect(root.querySelectorAll('.pa-tile-moving').length).toBe(2);
    expect(isMoving(p)).toBe(true);
    expect(String(tileHtml(p, 0))).toContain('pa-tile-moving');
    wantLook(root, movingKey(p), get); // known: not looked at again
    await flush();
    expect(get).toHaveBeenCalledTimes(1);
  });

  it('reads a streamed answer only up to its first 64 KB', async () => {
    const chunk = new Uint8Array(40000);
    chunk.set(GIF_LOOP);
    let reads = 0;
    const reader = {
      read: vi.fn(async () => (reads++ < 5 ? { done: false, value: chunk } : { done: true })),
      cancel: vi.fn(async () => {}),
    };
    const get = vi.fn(async () => ({ ok: true, body: { getReader: () => reader } }));
    document.body.innerHTML = `<div id="g">${tileHtml(p, 0)}</div>`;
    const root = /** @type {HTMLElement} */ (document.getElementById('g'));
    wantLook(root, movingKey(p), get);
    await flush();
    expect(reader.read).toHaveBeenCalledTimes(2);
    expect(reader.cancel).toHaveBeenCalled();
    expect(isMoving(p)).toBe(true);
  });

  it('a still picture, or one that cannot be read, stays as it is', async () => {
    document.body.innerHTML = `<div id="g">${tileHtml(p, 0)}</div>`;
    const root = /** @type {HTMLElement} */ (document.getElementById('g'));
    wantLook(root, movingKey(p), fetcher(GIF_ONE));
    await flush();
    expect(root.querySelector('.pa-tile-moving')).toBeNull();
    forgetMoving();
    movingAttr(p);
    wantLook(
      root,
      movingKey(p),
      vi.fn(async () => ({ ok: false, status: 403 }))
    );
    await flush();
    expect(isMoving(p)).toBe(false);
    await lookAtQueue(root); // nothing waits
  });

  it('looks at tiles as they come into view, one file at a time', async () => {
    const seen = [];
    g.IntersectionObserver = class {
      constructor(cb) {
        this.cb = cb;
      }
      observe(el) {
        seen.push(el);
        this.cb([{ isIntersecting: true, target: el }]);
      }
      unobserve() {}
    };
    const q = { ...p, path: '/photos/dog.webp', name: 'dog.webp' };
    document.body.innerHTML = `<div id="g">${tileHtml(p, 0)}${tileHtml(q, 1)}</div>`;
    const root = /** @type {HTMLElement} */ (document.getElementById('g'));
    let open = 0;
    let most = 0;
    const get = vi.fn(async () => {
      open += 1;
      most = Math.max(most, open);
      await new Promise((r) => setTimeout(r, 1));
      open -= 1;
      return { ok: true, body: null, arrayBuffer: async () => GIF_TWO.buffer };
    });
    watchMoving(root, get);
    await flush(30);
    expect(seen.length).toBe(2);
    expect(get).toHaveBeenCalledTimes(2);
    expect(most).toBe(1);
  });

  it('plays on hover and focus, one at a time, and goes back to the still on leave', async () => {
    const q = { ...p, path: '/photos/dog.gif', name: 'dog.gif' };
    document.body.innerHTML = `<div id="g">${tileHtml(p, 0)}${tileHtml(q, 1)}</div>`;
    const root = /** @type {HTMLElement} */ (document.getElementById('g'));
    watchMoving(root, fetcher(GIF_TWO));
    await flush(20);
    const [a, b] = /** @type {HTMLElement[]} */ ([...root.querySelectorAll('.pa-tile')]);
    a.dispatchEvent(new Event('pointerover', { bubbles: true }));
    expect(a.querySelector('.pa-tile-play')?.getAttribute('src')).toContain(
      '/api/fs/preview/image?path=%2Fphotos%2Fcat.gif'
    );
    expect(nowPlaying()).toBe(a);
    b.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
    expect(a.querySelector('.pa-tile-play')).toBeNull();
    expect(b.classList.contains('is-playing')).toBe(true);
    b.dispatchEvent(new FocusEvent('focusout', { bubbles: true, relatedTarget: null }));
    expect(b.querySelector('.pa-tile-play')).toBeNull();
    expect(nowPlaying()).toBeNull();
  });

  it('never plays under reduce motion, the system’s or Appearance’s energy saving', async () => {
    document.body.innerHTML = `<div id="g">${tileHtml(p, 0)}</div>`;
    const root = /** @type {HTMLElement} */ (document.getElementById('g'));
    watchMoving(root, fetcher(GIF_TWO));
    await flush();
    const tile = /** @type {HTMLElement} */ (root.querySelector('.pa-tile'));
    media.reduce = true;
    expect(stillPlease()).toBe(true);
    expect(play(tile)).toBe(false);
    media.reduce = false;
    document.body.setAttribute('data-performance-mode', 'eco');
    expect(play(tile)).toBe(false);
    document.body.removeAttribute('data-performance-mode');
    expect(play(tile)).toBe(true);
    stop(tile);
    expect(tile.querySelector('.pa-tile-play')).toBeNull();
  });
});
