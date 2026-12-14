/**
 * Styled subtitles (ASS/SSA) drawn as the file means them: fonts, colours, positions, signs and
 * karaoke, by JASSUB (libass built to WebAssembly) on a canvas over the video. The library, its
 * worker and its WebAssembly files are kept in the repository (frontend/vendor/jassub/, pinned, with
 * their licences) and loaded the first time a film's styled track is shown; nothing is downloaded
 * from anywhere else. Fonts come from the film itself (an MKV keeps them as attachments) and, for
 * every other name, from the fallback font kept beside JASSUB; JASSUB never asks the computer or the
 * internet for fonts. Without what JASSUB needs (a worker, an off-screen canvas, frame callbacks,
 * WebAssembly) the player shows the words of the same track as ordinary subtitles.
 */

/** @type {Promise<any> | null} */
let lib = null;

/** JASSUB's class, loaded once on first use (a failed load is tried again next time). */
export function loadJassub(importer = () => import('../../../vendor/jassub/jassub.js')) {
  if (!lib) {
    lib = importer().then(
      (m) => m.default,
      (err) => {
        lib = null;
        throw err;
      }
    );
  }
  return lib;
}

/** Forgets the loaded library (tests). */
export function resetJassub() {
  lib = null;
}

/** Whether this browser can draw styled subtitles over `video`. */
export function canStyle(video, g = globalThis) {
  const C = g.HTMLCanvasElement;
  const V = g.HTMLVideoElement;
  return Boolean(
    video &&
    typeof g.Worker === 'function' &&
    typeof g.WebAssembly === 'object' &&
    typeof g.ResizeObserver === 'function' &&
    C &&
    typeof C.prototype.transferControlToOffscreen === 'function' &&
    V &&
    typeof V.prototype.requestVideoFrameCallback === 'function' &&
    video instanceof V
  );
}

// a film's own fonts, up to these limits (some anime releases carry dozens); past them libass uses
// the fallback font, as it does for any name the film does not carry
export const MAX_FONTS = 40;
export const MAX_FONT_BYTES = 48 * 1024 * 1024;

/** The film's fonts to load, in order, within the limits: [{url, size}] → [url]. */
export function fontUrls(fonts, sign = (u) => u) {
  const out = [];
  let total = 0;
  for (const f of Array.isArray(fonts) ? fonts : []) {
    if (!f || typeof f.url !== 'string' || !f.url.startsWith('/api/')) continue;
    const size = Number(f.size) || 0;
    if (out.length >= MAX_FONTS || total + size > MAX_FONT_BYTES) break;
    total += size;
    out.push(sign(f.url));
  }
  return out;
}

/**
 * Draws the ASS/SSA text `content` over `video`.
 * `offset`: seconds added to the video's clock to reach the file's (a converted stream's start minus
 * the person's timing nudge). Returns {setOffset(seconds), destroy()}; throws when JASSUB can't start.
 * @param {HTMLVideoElement} video
 * @param {string} content
 * @param {{fonts?: string[], offset?: number, load?: () => Promise<any>}} [opts]
 */
export async function startStyled(video, content, { fonts = [], offset = 0, load = loadJassub } = {}) {
  const JASSUB = await load();
  const renderer = new JASSUB({
    video,
    subContent: content,
    fonts,
    timeOffset: offset,
    queryFonts: false, // never the computer's fonts (a permission prompt) nor Google Fonts
  });
  try {
    await renderer.ready;
  } catch (err) {
    renderer.destroy().catch(() => {});
    throw err;
  }
  let over = false;
  return {
    setOffset(seconds) {
      if (over || renderer.timeOffset === seconds) return;
      renderer.timeOffset = seconds;
      if (video.paused) renderer.resize(true).catch(() => {}); // a still picture shows the change too
    },
    destroy() {
      if (over) return;
      over = true;
      renderer.destroy().catch(() => {});
    },
  };
}
