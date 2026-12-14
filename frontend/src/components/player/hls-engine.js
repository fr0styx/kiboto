/**
 * HLS through hls.js, for browsers that don't play HLS themselves (Firefox, older Chromium): the NAS's
 * playlist of six-second pieces, fed to the video through Media Source Extensions. Safari and other
 * browsers with HLS of their own never load it. The library is kept in the repository
 * (frontend/vendor/hlsjs/, Apache-2.0, pinned) and loaded the first time such a browser plays a film
 * the NAS converts; nothing is downloaded from anywhere else.
 */

/** @type {Promise<any> | null} */
let lib = null;

/** hls.js, loaded once, on first use (a failed load is tried again next time). */
export function loadHlsJs(importer = () => import('../../../vendor/hlsjs/hls.light.min.mjs')) {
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
export function resetHlsJs() {
  lib = null;
}

// The NAS makes a piece when it is first asked for (up to 45 s on a busy NAS, then 503 "busy"), and
// only a few pieces ahead of the newest one asked for: the player asks for half a minute ahead,
// never minutes, and keeps only the last half minute behind it.
const PIECE_POLICY = {
  default: {
    maxTimeToFirstByteMs: 50_000,
    maxLoadTimeMs: 120_000,
    timeoutRetry: { maxNumRetry: 2, retryDelayMs: 0, maxRetryDelayMs: 0 },
    errorRetry: { maxNumRetry: 6, retryDelayMs: 1000, maxRetryDelayMs: 8000 },
  },
};

/** hls.js's settings for the NAS's playlists; startAt: the second to start from (-1: the start). */
export function hlsConfig(startAt = 0) {
  return {
    enableWorker: false, // no worker script: the pieces are small, the page's own thread repacks them
    lowLatencyMode: false,
    startPosition: startAt > 0.5 ? startAt : -1,
    maxBufferLength: 30,
    maxMaxBufferLength: 60,
    backBufferLength: 30,
    fragLoadPolicy: PIECE_POLICY,
  };
}

/**
 * Plays the playlist at `src` (already signed) in `media` with hls.js, from `at` seconds.
 * onFatal({status, type}) is called once when it can't go on: a piece refused or gone (status 401,
 * 403 or 404: the session ended), or an error hls.js can't get past; a picture the browser couldn't
 * decode is first retried once (recover()).
 * Returns {destroy(), recover()}; throws when hls.js can't load or can't play in this browser.
 * @param {HTMLMediaElement} media
 * @param {string} src
 * @param {{at?: number, onFatal?: (e: {status: number, type: string}) => void, load?: () => Promise<any>}} [opts]
 */
export async function playHls(media, src, { at = 0, onFatal = () => {}, load = loadHlsJs } = {}) {
  const Hls = await load();
  if (!Hls || typeof Hls.isSupported !== 'function' || !Hls.isSupported()) {
    throw new Error('hls.js cannot play in this browser');
  }
  const hls = new Hls(hlsConfig(at));
  let recovered = false;
  let over = false;
  const recover = () => {
    if (over || recovered) return false;
    recovered = true;
    hls.recoverMediaError();
    return true;
  };
  hls.on(Hls.Events.ERROR, (_event, data) => {
    if (over || !data) return;
    const status = Number((data.response && data.response.code) || 0);
    // a piece the NAS refuses or no longer has (the session ended) never comes: hls.js would keep asking
    const gone = status === 404 || status === 403 || status === 401;
    if (!data.fatal && !gone) return;
    if (!gone && data.type === Hls.ErrorTypes.MEDIA_ERROR && recover()) return;
    over = true;
    onFatal({ status, type: String(data.type || '') });
  });
  hls.loadSource(src);
  hls.attachMedia(media);
  return {
    recover,
    destroy() {
      over = true;
      hls.destroy();
    },
  };
}
