/**
 * Picture subtitles in files beside a film (a Blu-ray .sup, a DVD .idx with its .sub), drawn over the
 * video by libpgs-js on a canvas of their own. The library and its worker are kept in the repository
 * (frontend/vendor/libpgs/, pinned, unchanged, with their licence) and loaded the first time such a
 * file is shown; nothing is downloaded from anywhere else. The NAS hands the pictures over as Blu-ray
 * PGS: a .sup as it is, a DVD's made PGS from its .sub (GET /api/fs/subtitles/picture). Its words are a
 * part of their own ("vidpick").
 */
import { loadTexts, t } from '../../i18n.js';
import { signedUrl } from '../../signed-url.js';

// this module's words, before anything of it draws (frontend/scripts/locale-parts.mjs "vidpick")
await loadTexts('vidpick');

/** @type {Promise<any> | null} */
let lib = null;

/** libpgs's renderer class, loaded once on first use (a failed load is tried again next time). */
export function loadLibpgs(importer = () => import('../../../vendor/libpgs/libpgs.js')) {
  if (!lib) {
    lib = importer().then(
      (m) => m.PgsRenderer,
      (err) => {
        lib = null;
        throw err;
      }
    );
  }
  return lib;
}

/** Forgets the loaded library (tests). */
export function resetLibpgs() {
  lib = null;
}

/** Where the browser finds libpgs's worker (the build keeps the file as it is, beside the pages). */
export function workerUrl() {
  return new URL('../../../vendor/libpgs/libpgs.worker.js', import.meta.url).href;
}

/** Whether this browser can draw picture subtitles over `video` (libpgs reads them in a worker). */
export function canDraw(video, g = globalThis) {
  const V = g.HTMLVideoElement;
  return Boolean(video && typeof g.Worker === 'function' && V && video instanceof V && video.parentElement);
}

/** The sentence a person reads when picture subtitles can't be drawn here. */
export function cantDrawText() {
  return t('vidpick.cant_draw', "This browser can't draw picture subtitles.");
}

/**
 * The box the picture takes inside the video element (object-fit: contain), in the element's parent.
 * @param {{videoWidth: number, videoHeight: number, clientWidth: number, clientHeight: number, offsetLeft: number, offsetTop: number}} v
 */
export function pictureBox(v) {
  const { videoWidth: vw, videoHeight: vh, clientWidth: bw, clientHeight: bh } = v;
  if (!vw || !vh || !bw || !bh) return null;
  const scale = Math.min(bw / vw, bh / vh);
  const w = vw * scale;
  const h = vh * scale;
  return { x: v.offsetLeft + (bw - w) / 2, y: v.offsetTop + (bh - h) / 2, w, h };
}

/** Keeps `canvas` on the picture's own box (a DVD's subtitles are drawn in the frame's pixels). */
function followPicture(video, canvas) {
  const place = () => {
    const b = pictureBox(video);
    if (!b) return;
    for (const [k, v] of Object.entries(b)) canvas.style.setProperty(`--kbp-pic-${k}`, `${Math.round(v)}px`);
  };
  canvas.classList.add('is-fill');
  place();
  const ro = typeof ResizeObserver === 'function' ? new ResizeObserver(place) : null;
  ro?.observe(video);
  video.addEventListener('resize', place); // the film's size is known, or changed (another quality)
  return () => {
    ro?.disconnect();
    video.removeEventListener('resize', place);
  };
}

/**
 * Draws the PGS at `url` (an /api/ address, signed here) over `video`.
 * `offset`: seconds added to the video's clock to reach the file's (a converted stream's start minus
 * the person's timing nudge). `fill`: the pictures are stretched over the film's picture rather than
 * kept in their own shape: a DVD's subtitles are drawn in the frame's pixels (720×576) and shown at the
 * film's shape (often 16:9), as the picture is; a Blu-ray's keep theirs, as libpgs does.
 * Resolves with {setOffset(seconds), destroy()} once the pictures are read; throws when they can't be
 * drawn or read.
 * @param {HTMLVideoElement} video
 * @param {string} url
 * @param {{offset?: number, fill?: boolean, load?: () => Promise<any>}} [opts]
 */
export async function startPictures(video, url, { offset = 0, fill = false, load = loadLibpgs } = {}) {
  if (!canDraw(video) || typeof url !== 'string' || !url.startsWith('/api/')) throw new Error(cantDrawText());
  const PgsRenderer = await load();
  const canvas = document.createElement('canvas');
  canvas.className = 'kbp-pictures';
  canvas.setAttribute('aria-hidden', 'true');
  video.after(canvas);
  const unfollow = fill ? followPicture(video, canvas) : () => {};
  /** @type {any} */
  let renderer = null;
  try {
    renderer = new PgsRenderer({ video, canvas, workerUrl: workerUrl(), timeOffset: offset });
    await renderer.loadFromUrl(signedUrl(url));
    // libpgs draws only when the subtitle on screen changes, and starts counting at the first one: from
    // "none" first, so a subtitle showing right now (the first of the film included) is drawn at once
    renderer.renderAtTimestamp(-1);
    renderer.renderAtTimestamp((video.currentTime || 0) + offset);
  } catch (err) {
    renderer?.dispose();
    unfollow();
    canvas.remove();
    throw err;
  }
  let over = false;
  return {
    setOffset(seconds) {
      if (!over) renderer.timeOffset = seconds; // libpgs draws the picture of the new time at once
    },
    destroy() {
      if (over) return;
      over = true;
      renderer.dispose();
      unfollow();
      canvas.remove();
    },
  };
}
