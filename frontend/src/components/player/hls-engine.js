/**
 * HLS through hls.js, for browsers that don't play HLS themselves (Firefox, older Chromium): the NAS's
 * playlist of six-second pieces, fed to the video through Media Source Extensions. Safari and other
 * browsers with HLS of their own never load it. The library is kept in the repository
 * (frontend/vendor/hlsjs/, Apache-2.0, pinned) and loaded the first time such a browser plays a film
 * the NAS converts; nothing is downloaded from anywhere else.
 *
 * All audio tracks in one stream (the person's Videos setting): the NAS's master playlist lists each
 * audio track as its own rendition. The light build can't play those, so such a session loads the
 * library's full build (same version, same folder) and switches the sound with hls.js's audioTrack,
 * without restarting the picture.
 */

/** @type {Promise<any> | null} */
let lib = null;
/** @type {Promise<any> | null} */
let full = null;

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

/** hls.js's full build, with audio renditions, loaded once on first use (all audio tracks in one stream). */
export function loadHlsJsFull(importer = () => import('../../../vendor/hlsjs/hls.min.mjs')) {
  if (!full) {
    full = importer().then(
      (m) => m.default,
      (err) => {
        full = null;
        throw err;
      }
    );
  }
  return full;
}

/** Forgets the loaded library (tests). */
export function resetHlsJs() {
  lib = null;
  full = null;
}

/** The file's audio track an hls.js audio track plays: the N of the NAS's a<N>.m3u8 (null: another). */
export function renditionTrack(track) {
  const m = /(?:^|\/)a(\d{1,2})\.m3u8(?:[?#]|$)/.exec(String((track && track.url) || ''));
  return m ? Number(m[1]) : null;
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

/** @typedef {{destroy: () => void, recover: () => boolean, setAudio: (track: number) => boolean}} HlsPlayback */

/**
 * Plays the playlist at `src` (already signed) in `media` with hls.js, from `at` seconds.
 * onFatal({status, type}) is called once when it can't go on: a piece refused or gone (status 401,
 * 403 or 404: the session ended), or an error hls.js can't get past; a picture the browser couldn't
 * decode is first retried once (recover()).
 * Returns {destroy(), recover(), setAudio(track)}; setAudio switches to the file's audio track `track`
 * when the playlist has it as a rendition (true), else false. Throws when hls.js can't load or can't
 * play in this browser.
 * @param {HTMLMediaElement} media
 * @param {string} src
 * @param {{at?: number, onFatal?: (e: {status: number, type: string}) => void, load?: () => Promise<any>}} [opts]
 * @returns {Promise<HlsPlayback>}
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
    setAudio(track) {
      const list = Array.isArray(hls.audioTracks) ? hls.audioTracks : [];
      const i = list.findIndex((x) => renditionTrack(x) === track);
      if (over || i < 0) return false;
      if (hls.audioTrack !== i) hls.audioTrack = i; // the sound changes at once; the picture goes on
      return true;
    },
    destroy() {
      over = true;
      hls.destroy();
    },
  };
}
