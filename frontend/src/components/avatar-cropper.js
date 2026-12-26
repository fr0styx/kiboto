/**
 * My account's circle cropper: the person moves and zooms their picture under a round window.
 * Mouse, touch (one finger moves, two pinch) and keys (arrows move, + and - zoom, Shift for bigger
 * steps) all work; a slider zooms too. What it gives the server is the square under the circle as
 * fractions of the upright picture (backend/services/avatars.py Crop): its left edge (x, of the
 * width), top edge (y, of the height) and side (s, of the shorter side).
 */
import { t } from '../i18n.js';

/** The smallest square, as a share of the shorter side (five times zoom). */
export const MIN_SIDE = 0.2;

/**
 * The square kept inside the picture: side between MIN_SIDE and 1 of the shorter side.
 * @param {{w: number, h: number}} img the picture's size in pixels
 * @param {{left: number, top: number, side: number}} sq the square in pixels
 */
export function clampSquare(img, sq) {
  const short = Math.min(img.w, img.h);
  const side = Math.max(short * MIN_SIDE, Math.min(short, sq.side));
  return {
    side,
    left: Math.max(0, Math.min(img.w - side, sq.left)),
    top: Math.max(0, Math.min(img.h - side, sq.top)),
  };
}

/** The biggest square, in the middle: where every picture starts. */
export function centredSquare(img) {
  const side = Math.min(img.w, img.h);
  return { side, left: (img.w - side) / 2, top: (img.h - side) / 2 };
}

/** The square with a new side, around the same middle. */
export function zoomSquare(img, sq, side) {
  const mx = sq.left + sq.side / 2;
  const my = sq.top + sq.side / 2;
  return clampSquare(img, { side, left: mx - side / 2, top: my - side / 2 });
}

/** What the server takes: fractions, rounded to five places. */
export function cropOf(img, sq) {
  const r = (n) => Math.round(n * 1e5) / 1e5;
  return { x: r(sq.left / img.w), y: r(sq.top / img.h), s: r(sq.side / Math.min(img.w, img.h)) };
}

/**
 * What a key does to the square; null for a key the cropper leaves alone.
 * @param {{w: number, h: number}} img
 * @param {{left: number, top: number, side: number}} sq
 * @param {string} key
 * @param {boolean} big Shift held: bigger steps
 */
export function keyStep(img, sq, key, big) {
  const step = sq.side * (big ? 0.1 : 0.02);
  const zoom = big ? 1.25 : 1.06;
  const moves = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
  if (moves[key]) return clampSquare(img, { ...sq, left: sq.left + moves[key][0], top: sq.top + moves[key][1] });
  if (key === '+' || key === '=' || key === 'PageUp') return zoomSquare(img, sq, sq.side / zoom);
  if (key === '-' || key === '_' || key === 'PageDown') return zoomSquare(img, sq, sq.side * zoom);
  if (key === 'Home') return centredSquare(img);
  return null;
}

/**
 * Draws the cropper into `box` for a picture at `src`. Resolves once the picture has loaded (with
 * the cropper) or failed (with null: the server then takes the middle).
 * @param {HTMLElement} box
 * @param {string} src
 * @param {HTMLElement | null} [preview] a circle that shows what will be kept, as it changes
 * @returns {Promise<{ crop: () => {x: number, y: number, s: number}, destroy: () => void } | null>}
 */
export function openCropper(box, src, preview = null) {
  box.innerHTML = '';
  const stage = document.createElement('div');
  stage.className = 'avc-stage';
  stage.tabIndex = 0;
  stage.setAttribute('role', 'group');
  stage.setAttribute(
    'aria-label',
    t('myac.crop_label', 'Picture position: drag, or use the arrow keys to move and + or - to zoom')
  );
  const img = document.createElement('img');
  img.className = 'avc-img';
  img.alt = '';
  img.draggable = false;
  const ring = document.createElement('div');
  ring.className = 'avc-ring';
  ring.setAttribute('aria-hidden', 'true');
  stage.append(img, ring);
  const zoomRow = document.createElement('label');
  zoomRow.className = 'avc-zoom';
  const zoomText = document.createElement('span');
  zoomText.textContent = t('myac.zoom', 'Zoom');
  const slider = document.createElement('input');
  slider.type = 'range';
  slider.min = '0';
  slider.max = '100';
  slider.value = '0';
  zoomRow.append(zoomText, slider);
  box.append(stage, zoomRow);

  const safeSrc = safeImageSrc(src);
  if (!safeSrc) {
    box.innerHTML = '';
    return Promise.resolve(null);
  }
  return new Promise((resolve) => {
    img.onerror = () => {
      box.innerHTML = '';
      resolve(null);
    };
    img.onload = () => resolve(wire(stage, img, slider, miniOf(preview, safeSrc)));
    img.setAttribute('src', safeSrc);
  });
}

/** Accepts only local blob URLs or same-origin relative paths for preview images. */
export function safeImageSrc(src) {
  if (typeof src !== 'string') return '';
  const trimmed = src.trim();
  if (!trimmed || /[\s"'<>]/.test(trimmed)) return '';
  if (trimmed.startsWith('/') && !trimmed.startsWith('//')) return trimmed;
  if (/^blob:[^\s"'<>]+$/i.test(trimmed)) return trimmed;
  return '';
}

/** The small copy in the preview circle (null without one). */
function miniOf(preview, src) {
  const safeSrc = safeImageSrc(src);
  if (!preview || !safeSrc) return null;
  const mini = document.createElement('img');
  mini.className = 'avc-img';
  mini.alt = '';
  mini.setAttribute('src', safeSrc);
  const frame = document.createElement('span');
  frame.className = 'avc-mini';
  frame.appendChild(mini);
  preview.replaceChildren(frame);
  return mini;
}

/** Puts the picture under a circle `view` pixels wide. */
function place(el, size, sq, view) {
  const scale = view / sq.side;
  el.style.width = `${size.w * scale}px`;
  el.style.height = `${size.h * scale}px`;
  el.style.transform = `translate(${-sq.left * scale}px, ${-sq.top * scale}px)`;
}

/** Moving, zooming and drawing, once the picture's size is known. */
function wire(stage, img, slider, mini) {
  const size = { w: img.naturalWidth || 1, h: img.naturalHeight || 1 };
  let sq = centredSquare(size);
  const short = Math.min(size.w, size.h);
  const draw = () => {
    place(img, size, sq, stage.clientWidth || 280);
    if (mini) place(mini, size, sq, mini.parentElement?.clientWidth || 96);
    slider.value = String(Math.round(((short / sq.side - 1) / (1 / MIN_SIDE - 1)) * 100));
  };
  const set = (next) => {
    sq = next;
    draw();
  };
  slider.addEventListener('input', () => {
    const zoom = 1 + (Number(slider.value) / 100) * (1 / MIN_SIDE - 1);
    set(zoomSquare(size, sq, short / zoom));
  });
  stage.addEventListener('keydown', (e) => {
    const next = keyStep(size, sq, e.key, e.shiftKey);
    if (!next) return;
    e.preventDefault();
    set(next);
  });
  const pointers = new Map();
  let pinch = 0;
  let cachedStageW = 0;
  let moveRaf = 0;
  let resizeRaf = 0;
  let pendingDx = 0;
  let pendingDy = 0;
  let pinchDirty = false;
  const cancelMoveRaf = () => {
    if (moveRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(moveRaf);
    moveRaf = 0;
  };
  const applyMove = () => {
    moveRaf = 0;
    const scale = (cachedStageW || stage.clientWidth || 280) / sq.side;
    if (pointers.size === 1 && (pendingDx || pendingDy)) {
      const dx = pendingDx;
      const dy = pendingDy;
      pendingDx = 0;
      pendingDy = 0;
      set(
        clampSquare(size, {
          ...sq,
          left: sq.left - dx / scale,
          top: sq.top - dy / scale,
        })
      );
    } else if (pointers.size === 2 && pinch > 0 && pinchDirty) {
      pinchDirty = false;
      const now = spread(pointers);
      set(zoomSquare(size, sq, (sq.side * pinch) / Math.max(now, 1)));
      pinch = now;
    } else {
      pendingDx = 0;
      pendingDy = 0;
      pinchDirty = false;
    }
  };
  stage.addEventListener('pointerdown', (e) => {
    cachedStageW = stage.clientWidth || 280;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    try {
      stage.setPointerCapture?.(e.pointerId);
    } catch (_) {}
    if (pointers.size === 2) {
      if (pendingDx || pendingDy) {
        cancelMoveRaf();
        applyMove();
      }
      pinch = spread(pointers);
    }
  });
  stage.addEventListener('pointermove', (e) => {
    const was = pointers.get(e.pointerId);
    if (!was) return;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.size === 1) {
      pendingDx += e.clientX - was.x;
      pendingDy += e.clientY - was.y;
    } else if (pointers.size === 2 && pinch > 0) {
      pinchDirty = true;
    } else {
      return;
    }
    if (moveRaf) return;
    if (typeof requestAnimationFrame === 'function') moveRaf = requestAnimationFrame(applyMove);
    else applyMove();
  });
  const lift = (e) => {
    if (pendingDx || pendingDy || pinchDirty) {
      cancelMoveRaf();
      if (e.type !== 'pointercancel') applyMove();
      else {
        pendingDx = 0;
        pendingDy = 0;
        pinchDirty = false;
      }
    } else {
      cancelMoveRaf();
    }
    pointers.delete(e.pointerId);
    pinch = pointers.size === 2 ? spread(pointers) : 0;
    if (pointers.size === 0) cachedStageW = 0;
  };
  stage.addEventListener('pointerup', lift);
  stage.addEventListener('pointercancel', lift);
  const onResize = () => {
    if (resizeRaf) return;
    const run = () => {
      resizeRaf = 0;
      cachedStageW = stage.clientWidth || 280;
      draw();
    };
    if (typeof requestAnimationFrame === 'function') resizeRaf = requestAnimationFrame(run);
    else run();
  };
  window.addEventListener('resize', onResize, { passive: true });
  draw();
  return {
    crop: () => cropOf(size, sq),
    destroy: () => {
      cancelMoveRaf();
      if (resizeRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(resizeRaf);
      resizeRaf = 0;
      pointers.clear();
      window.removeEventListener('resize', onResize);
    },
  };
}

/** How far apart two fingers are. */
function spread(pointers) {
  const [a, b] = [...pointers.values()];
  return Math.hypot(a.x - b.x, a.y - b.y);
}
