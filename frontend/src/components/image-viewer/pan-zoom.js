/**
 * Pan and zoom arithmetic for the picture viewer, kept free of the DOM so it can be tested.
 *
 * zoom is relative to "fit" (1 = the whole picture on screen); pan is in CSS pixels from the
 * viewport's centre. The box describes the viewport and the picture's size at fit.
 */

export const MIN_ZOOM = 0.2;
export const MAX_ZOOM = 64; // deep zoom goes far past the screen copy

/** @typedef {{zoom: number, panX: number, panY: number}} View */
/** @typedef {{viewW: number, viewH: number, fitW: number, fitH: number}} Box */

/** @param {number} v @param {number} lo @param {number} hi */
export const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

/**
 * How much one wheel event zooms: proportional to the scroll distance, so a mouse notch, a
 * trackpad swipe and a trackpad pinch (a wheel event with ctrlKey) each feel right.
 * @param {{deltaY: number, deltaMode?: number, ctrlKey?: boolean}} e
 */
export function wheelFactor(e) {
  const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1;
  const dy = clamp((e.deltaY || 0) * unit, -240, 240);
  return Math.exp(-dy * (e.ctrlKey ? 0.01 : 0.0018));
}

/**
 * Keeps the picture on screen: it can't be dragged further than its own edge, and a picture
 * smaller than the viewport stays centred on that axis.
 * @param {View} v @param {Box} box @returns {View}
 */
export function clampPan(v, box) {
  const maxX = Math.max(0, (box.fitW * v.zoom - box.viewW) / 2);
  const maxY = Math.max(0, (box.fitH * v.zoom - box.viewH) / 2);
  return { zoom: v.zoom, panX: clamp(v.panX, -maxX, maxX) + 0, panY: clamp(v.panY, -maxY, maxY) + 0 }; // + 0: no -0
}

/**
 * Zooms by a factor keeping the point (cx, cy) — relative to the viewport centre — where it is.
 * @param {View} v @param {number} factor @param {number} cx @param {number} cy @param {Box} box
 * @param {{min?: number, max?: number}} [limits]
 * @returns {View}
 */
export function zoomAt(v, factor, cx, cy, box, limits = {}) {
  const zoom = clamp(v.zoom * factor, limits.min ?? MIN_ZOOM, limits.max ?? MAX_ZOOM);
  const r = zoom / v.zoom;
  return clampPan({ zoom, panX: cx - (cx - v.panX) * r, panY: cy - (cy - v.panY) * r }, box);
}

/**
 * The extra scale a quarter turn needs so the turned picture still fits.
 * @param {number} rotation degrees @param {number} w fit width @param {number} h fit height
 * @param {number} viewW @param {number} viewH
 */
export function turnFit(rotation, w, h, viewW, viewH) {
  if (!w || !h || !viewW || !viewH || Math.abs(rotation) % 180 !== 90) return 1;
  return Math.min(viewW / h, viewH / w);
}

/**
 * The zoom (relative to fit) that shows one picture pixel per CSS pixel.
 * @param {number} naturalW the picture's real width @param {number} fitW its width at fit
 */
export function oneToOne(naturalW, fitW) {
  return naturalW > 0 && fitW > 0 ? naturalW / fitW : 1;
}

/**
 * Width and height of the original, turned to match what is shown: a camera can store a
 * portrait photo as a landscape image with an orientation tag.
 * @param {{w: number, h: number}|null} dims @param {number} shownW @param {number} shownH
 */
export function orientedDims(dims, shownW, shownH) {
  if (!dims || !dims.w || !dims.h) return null;
  if (!shownW || !shownH) return dims;
  const shownPortrait = shownH > shownW;
  const dimsPortrait = dims.h > dims.w;
  return shownPortrait === dimsPortrait ? dims : { w: dims.h, h: dims.w };
}

/** "6240 × 4160" or "6240x4160" -> {w, h} */
export function parseDims(/** @type {any} */ text) {
  const m = /(\d+)\s*[×x]\s*(\d+)/.exec(String(text || ''));
  return m ? { w: Number(m[1]), h: Number(m[2]) } : null;
}

/**
 * Pan for an arrow key while zoomed: a tenth of the viewport per press.
 * @param {View} v @param {string} key @param {Box} box @returns {View|null}
 */
export function panByKey(v, key, box) {
  const step = { ArrowLeft: [1, 0], ArrowRight: [-1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[key];
  if (!step) return null;
  return clampPan(
    { zoom: v.zoom, panX: v.panX + step[0] * box.viewW * 0.1, panY: v.panY + step[1] * box.viewH * 0.1 },
    box
  );
}

/** True when the picture is larger than the viewport on some axis, so there is something to pan. */
export function canPan(/** @type {View} */ v, /** @type {Box} */ box) {
  return box.fitW * v.zoom > box.viewW + 1 || box.fitH * v.zoom > box.viewH + 1;
}
