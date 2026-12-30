/**
 * Moving pictures in the Photos grid (smallgap): an animated GIF, WebP, PNG (APNG) or AVIF moves in
 * the viewer, and now in its tile too, while the pointer is over it or it has the keyboard focus, on
 * a computer: the original plays over the still and the still comes back on leave. One plays at a
 * time. Such tiles carry a small "moving" mark.
 *
 * Which pictures move is read from the first bytes of the file (64 KB at most, one file at a time,
 * only for tiles in view, kept for the session): a GIF with a loop or a second frame, a PNG with an
 * animation chunk before its picture, a WebP whose header says so, an AVIF that is a picture
 * sequence. Only files of at most 8 MB on a drive that is awake are looked at and played; the file
 * comes from the address the viewer uses (/api/fs/preview/image, the same access rules as opening the
 * photo). Never under "reduce motion" (the system's, or Appearance's energy saving, which keeps the
 * desktop still); a phone (no hover) is left as it was.
 */
import { html } from '../../html.js';
import { signedUrl } from '../../signed-url.js';
import { prefersReducedMotion } from '../../motion.js';

export const MOVING_MAX = 8 * 1024 * 1024;
export const SNIFF_BYTES = 65536;
const EXTS = new Set(['gif', 'webp', 'png', 'apng', 'avif']);
const ascii = (b, at, n) => String.fromCharCode(...b.subarray(at, at + n));

/** @type {Map<string, boolean>} what the first bytes said, per file and version */
const known = new Map();
/** @type {Map<string, string>} the file's address, per key, for the tiles drawn */
const addresses = new Map();
/** @type {string[]} keys waiting to be looked at, newest last */
const queue = [];
let busy = false;
/** @type {HTMLElement | null} */
let playing = null;

/** Forgets what was learnt (tests). */
export function forgetMoving() {
  known.clear();
  addresses.clear();
  queue.length = 0;
  busy = false;
  playing = null;
}

const extOf = (name) => (/\.([a-z0-9]+)$/i.exec(String(name || '')) || ['', ''])[1].toLowerCase();

/** The key of a photo's file as it is now (a changed file is looked at again). */
export const movingKey = (/** @type {{path: string, mtime?: number}} */ p) => `${p.path}|${p.mtime || 0}`;

/** A computer with a pointer that hovers (phones are left as they were). */
export function hoverDevice() {
  try {
    return Boolean(window.matchMedia?.('(hover: hover) and (pointer: fine)').matches);
  } catch {
    return false;
  }
}

/** Reduce motion: the system's setting, or Appearance's energy saving (it keeps the desktop still). */
export function stillPlease() {
  if (prefersReducedMotion()) return true;
  const eco = (el) => el?.getAttribute?.('data-performance-mode') === 'eco';
  return eco(document.body) || eco(document.documentElement);
}

/** Whether a photo may be a moving one worth looking at: its kind, its size, its drive awake. */
export function mayMove(/** @type {any} */ p) {
  if (!p || p.asleep || !EXTS.has(extOf(p.name || p.path))) return false;
  const size = Number(p.size) || 0;
  return size > 0 && size <= MOVING_MAX;
}

/** The original's address, as the viewer loads a picture every browser shows. */
export function originalUrl(/** @type {{path: string, mtime?: number}} */ p) {
  const v = p.mtime ? `&v=${encodeURIComponent(String(p.mtime))}` : '';
  return signedUrl(`/api/fs/preview/image?path=${encodeURIComponent(p.path)}${v}`);
}

function gifMoves(b) {
  if (ascii(b, 0, 4) !== 'GIF8' || b.length < 13) return false;
  for (let i = 13; i < b.length - 11; i += 1) if (b[i] === 0x4e && ascii(b, i, 11) === 'NETSCAPE2.0') return true;
  let at = 13 + (b[10] & 0x80 ? 3 * 2 ** ((b[10] & 7) + 1) : 0);
  let frames = 0;
  const skipBlocks = () => {
    while (at < b.length && b[at] !== 0) at += b[at] + 1;
    at += 1;
  };
  while (at < b.length) {
    const kind = b[at];
    if (kind === 0x21) {
      at += 2;
      skipBlocks();
    } else if (kind === 0x2c) {
      frames += 1;
      if (frames > 1) return true;
      const flags = b[at + 9];
      at += 10 + (flags & 0x80 ? 3 * 2 ** ((flags & 7) + 1) : 0) + 1; // + the LZW code size
      skipBlocks();
    } else return false;
  }
  return false;
}

function pngMoves(b) {
  if (b[0] !== 0x89 || ascii(b, 1, 3) !== 'PNG') return false;
  let at = 8;
  while (at + 8 <= b.length) {
    const len = ((b[at] << 24) | (b[at + 1] << 16) | (b[at + 2] << 8) | b[at + 3]) >>> 0;
    const type = ascii(b, at + 4, 4);
    if (type === 'acTL') return true;
    if (type === 'IDAT' || type === 'IEND') return false;
    at += 12 + len;
  }
  return false;
}

function webpMoves(b) {
  if (ascii(b, 0, 4) !== 'RIFF' || ascii(b, 8, 4) !== 'WEBP') return false;
  return ascii(b, 12, 4) === 'VP8X' && Boolean(b[20] & 0x02);
}

function avifMoves(b) {
  if (ascii(b, 4, 4) !== 'ftyp') return false;
  const size = Math.min(b.length, ((b[0] << 24) | (b[1] << 16) | (b[2] << 8) | b[3]) >>> 0);
  if (ascii(b, 8, 4) === 'avis') return true;
  for (let at = 16; at + 4 <= size; at += 4) if (ascii(b, at, 4) === 'avis') return true;
  return false;
}

/** Whether a file's first bytes say it holds more than one picture. */
export function bytesMove(/** @type {Uint8Array} */ b, name = '') {
  const ext = extOf(name);
  if (ext === 'gif') return gifMoves(b);
  if (ext === 'png' || ext === 'apng') return pngMoves(b);
  if (ext === 'webp') return webpMoves(b);
  if (ext === 'avif') return avifMoves(b);
  return false;
}

/** The first SNIFF_BYTES of a file (a range when the server takes one; else the start of it). */
async function firstBytes(url, fetcher = fetch) {
  const res = await fetcher(url, { headers: { Range: `bytes=0-${SNIFF_BYTES - 1}` }, credentials: 'same-origin' });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const reader = res.body?.getReader?.();
  if (!reader) return new Uint8Array(await res.arrayBuffer()).subarray(0, SNIFF_BYTES);
  const parts = [];
  let got = 0;
  while (got < SNIFF_BYTES) {
    const { done, value } = await reader.read();
    if (done || !value) break;
    parts.push(value);
    got += value.length;
  }
  reader.cancel?.().catch?.(() => {});
  const out = new Uint8Array(Math.min(got, SNIFF_BYTES));
  let at = 0;
  for (const part of parts) {
    const n = Math.min(part.length, out.length - at);
    out.set(part.subarray(0, n), at);
    at += n;
    if (at >= out.length) break;
  }
  return out;
}

export const LONG_PRESS_MS = 350;

const badgeHtml = () =>
  html`<span class="pa-tile-moving" data-mv-toggle aria-hidden="true"><svg class="zi"><use href="/zi-sprite.svg#zi-play" /></svg><span class="pa-tile-live">LIVE</span></span>`;

/** The tile's "LIVE" moving mark (once its file is known to move, desktop and touch alike). */
export function movingBadgeHtml(/** @type {any} */ p) {
  return isMoving(p) ? badgeHtml() : '';
}

/** Whether a photo is known to move (its tile carries the mark). */
export const isMoving = (/** @type {any} */ p) => Boolean(p && known.get(movingKey(p)) === true);

/** The attribute a tile that may move carries: its key, so the grid can look at it and play it. */
export function movingAttr(/** @type {any} */ p) {
  if (!mayMove(p)) return '';
  const key = movingKey(p);
  addresses.set(key, originalUrl(p));
  return key;
}

function markTiles(root, key) {
  root.querySelectorAll('.pa-tile[data-mv]').forEach((el) => {
    const tile = /** @type {HTMLElement} */ (el);
    if (tile.dataset.mv !== key || tile.querySelector('.pa-tile-moving')) return;
    const tpl = document.createElement('template');
    tpl.innerHTML = String(badgeHtml());
    if (tpl.content.firstElementChild) tile.appendChild(tpl.content.firstElementChild);
  });
}

/** Looks at the files waiting, one at a time; marks the tiles of those that move. */
export async function lookAtQueue(root, fetcher = fetch) {
  if (busy) return;
  busy = true;
  try {
    while (queue.length) {
      const key = /** @type {string} */ (queue.pop());
      if (known.has(key)) continue;
      const url = addresses.get(key);
      if (!url) continue;
      let moves = false;
      try {
        moves = bytesMove(await firstBytes(url, fetcher), key.split('|')[0]);
      } catch {
        moves = false; // unreadable now: it stays a still picture
      }
      known.set(key, moves);
      if (moves) markTiles(root, key);
    }
  } finally {
    busy = false;
  }
}

/** Asks for a tile's file to be looked at (it came into view). */
export function wantLook(root, key, fetcher = fetch) {
  if (!key || known.has(key) || queue.includes(key)) return;
  queue.push(key);
  void lookAtQueue(root, fetcher);
}

/** Plays a moving tile's original over its still; the one playing before stops. */
export function play(/** @type {HTMLElement} */ tile) {
  const key = tile.dataset.mv || '';
  if (!key || known.get(key) !== true || stillPlease()) return false;
  if (playing === tile) return true;
  if (playing) stop(playing);
  const img = document.createElement('img');
  img.className = 'pa-tile-play';
  img.alt = '';
  img.decoding = 'async';
  img.src = addresses.get(key) || '';
  tile.appendChild(img);
  tile.classList.add('is-playing');
  playing = tile;
  return true;
}

/** Back to the still. */
export function stop(/** @type {HTMLElement} */ tile) {
  tile.querySelectorAll('.pa-tile-play').forEach((el) => el.remove());
  tile.classList.remove('is-playing');
  if (playing === tile) playing = null;
}

/** The tile playing now (tests). */
export const nowPlaying = () => playing;

/**
 * Watches a view's tiles, once per root: hover and focus play a moving one, leaving it stops it;
 * tiles that may move are looked at when they come into view.
 */
export function watchMoving(/** @type {HTMLElement} */ root, fetcher = fetch) {
  if (!root || root.dataset.mvWatch) return;
  root.dataset.mvWatch = '1';
  const tileOf = (e) =>
    /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target)?.closest?.('.pa-tile[data-mv]'));
  const enter = (e) => {
    if (e.type === 'pointerover' && e.pointerType && e.pointerType !== 'mouse') return;
    if (!hoverDevice() && e.type === 'focusin') return;
    const tile = tileOf(e);
    if (tile) play(tile);
  };
  const leave = (e) => {
    if (e.type === 'pointerout' && e.pointerType && e.pointerType !== 'mouse') return;
    const tile = tileOf(e);
    const to = /** @type {Node | null} */ (e.relatedTarget);
    if (tile && !(to && tile.contains(to))) stop(tile);
  };
  root.addEventListener('pointerover', enter);
  root.addEventListener('focusin', enter);
  root.addEventListener('pointerout', leave);
  root.addEventListener('focusout', leave);

  // Touch & badge support: tap LIVE badge to toggle playback; press-and-hold on touch plays until release.
  /** @type {any} */ let holdTimer = 0;
  /** @type {HTMLElement | null} */ let heldTile = null;
  /** @type {HTMLElement | null} */ let suppressClickTile = null;
  let downX = 0;
  let downY = 0;
  const clearHold = () => {
    if (holdTimer) clearTimeout(holdTimer);
    holdTimer = 0;
  };
  root.addEventListener('pointerdown', (e) => {
    if (e.pointerType === 'mouse') return;
    if (/** @type {Element} */ (e.target)?.closest?.('[data-mv-toggle]')) return;
    const tile = tileOf(e);
    if (!tile || known.get(tile.dataset.mv || '') !== true) return;
    clearHold();
    downX = e.clientX || 0;
    downY = e.clientY || 0;
    holdTimer = setTimeout(() => {
      holdTimer = 0;
      if (play(tile)) {
        heldTile = tile;
        suppressClickTile = tile;
      }
    }, LONG_PRESS_MS);
  });
  root.addEventListener('pointermove', (e) => {
    if (!holdTimer) return;
    if (Math.abs((e.clientX || 0) - downX) > 10 || Math.abs((e.clientY || 0) - downY) > 10) clearHold();
  });
  const endHold = () => {
    clearHold();
    if (heldTile) {
      stop(heldTile);
      heldTile = null;
    }
  };
  root.addEventListener('pointerup', endHold);
  root.addEventListener('pointercancel', endHold);
  root.addEventListener(
    'click',
    (e) => {
      const toggle = /** @type {Element} */ (e.target)?.closest?.('[data-mv-toggle]');
      if (toggle) {
        const tile = tileOf(e);
        if (tile && known.get(tile.dataset.mv || '') === true) {
          e.preventDefault();
          e.stopPropagation();
          if (playing === tile) stop(tile);
          else play(tile);
        }
        return;
      }
      if (suppressClickTile) {
        const tile = tileOf(e);
        const was = suppressClickTile;
        suppressClickTile = null;
        if (tile === was) {
          e.preventDefault();
          e.stopPropagation();
        }
      }
    },
    true
  );
  const seen = new WeakSet();
  const io =
    typeof IntersectionObserver === 'function'
      ? new IntersectionObserver((entries) => {
          for (const en of entries) {
            if (!en.isIntersecting) continue;
            io?.unobserve(en.target);
            wantLook(root, /** @type {HTMLElement} */ (en.target).dataset.mv || '', fetcher);
          }
        })
      : null;
  const note = () =>
    root.querySelectorAll('.pa-tile[data-mv]').forEach((el) => {
      if (seen.has(el)) return;
      seen.add(el);
      if (io) io.observe(el);
      else wantLook(root, /** @type {HTMLElement} */ (el).dataset.mv || '', fetcher);
    });
  note();
  if (typeof MutationObserver === 'function')
    new MutationObserver(note).observe(root, { childList: true, subtree: true });
}
