import { pageHeaders } from '../../api.js';
/**
 * A live conversion (/api/fs/stream/compat) on a media element. Each seek starts a new conversion,
 * so seeks wait a moment for the next one (a run of skip presses becomes one restart) and the old
 * connection is closed first, so the NAS frees its slot before the new one is asked for. A busy NAS
 * answers 503: that is "busy, trying again" with growing pauses, never "can't play".
 */

export const BUSY_DELAYS = [1000, 2000, 4000, 8000, 15000];
let _probeWorks = true; // the server has /api/fs/stream/compat/start (false after a 404 or 405)

/** Forget that the start probe was missing (tests; a server update). */
export function resetHeadProbe() {
  _probeWorks = true;
}

/** The address that says where a live conversion's address really starts, without converting. */
export function startProbeUrl(url) {
  return String(url || '').replace('/api/fs/stream/compat?', '/api/fs/stream/compat/start?');
}

/** @typedef {(url: string, init?: any) => Promise<any>} FetchLike */

/** The HTTP status of a stream address (0 when unreachable), read without keeping the stream open.
 * @param {string} url
 * @param {FetchLike} [fetchImpl] */
export async function streamStatus(url, fetchImpl = globalThis.fetch) {
  if (typeof fetchImpl !== 'function') return 0;
  const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
  try {
    const r = await fetchImpl(url, {
      headers: { Range: 'bytes=0-0', ...pageHeaders() },
      credentials: 'same-origin',
      signal: ctrl ? ctrl.signal : undefined,
    });
    return r.status;
  } catch {
    return 0;
  } finally {
    if (ctrl) ctrl.abort();
  }
}

/** Where a conversion really starts: a copied picture (mode=copy) starts at the keyframe before the
 * asked second, which the NAS works out without converting; a converted one starts where asked.
 * @param {string} url
 * @param {number} asked
 * @param {FetchLike} [fetchImpl] */
export async function streamStart(url, asked, fetchImpl = globalThis.fetch) {
  if (!_probeWorks || typeof fetchImpl !== 'function' || asked <= 0 || !/[?&]mode=copy(&|$)/.test(url)) return asked;
  try {
    const r = await fetchImpl(startProbeUrl(url), { credentials: 'same-origin', headers: pageHeaders() });
    if (r.status === 405 || r.status === 404) {
      _probeWorks = false;
      return asked;
    }
    if (!r.ok) return asked;
    const v = Number((await r.json())?.start);
    return Number.isFinite(v) && v >= 0 && Math.abs(v - asked) < 60 ? v : asked;
  } catch {
    return asked;
  }
}

const SKIP_MIN_S = 0.25; // a gap this small is not worth a seek
const SKIP_MAX_S = 10; // key frames are seconds apart; more means the start probe was wrong
const SKIP_WAIT_MS = 15000;

/**
 * @param {{media: any, urlFor: (start: number) => string, onStatus: (kind: string, detail?: any) => void,
 *   fetchImpl?: FetchLike, delays?: number[], debounceMs?: number, timers?: any}} o
 */
export function createLiveSource(o) {
  const { media, urlFor, onStatus } = o;
  const fetchImpl = o.fetchImpl || globalThis.fetch;
  const delays = o.delays || BUSY_DELAYS;
  const debounceMs = o.debounceMs ?? 350;
  const timers = o.timers || globalThis;
  let target = 0;
  let offset = 0;
  let attempt = 0;
  let okFails = 0;
  let timer = null;
  let seq = 0;
  let alive = true;
  let wantPlay = true;

  function detach() {
    media.removeAttribute('src');
    try {
      media.load();
    } catch {
      // jsdom and old browsers: the src is gone either way
    }
  }

  function load(at) {
    if (!alive) return;
    const my = ++seq;
    offset = at;
    const url = urlFor(at);
    media.src = url;
    if (wantPlay) {
      const p = media.play();
      if (p && typeof p.catch === 'function') p.catch(() => {});
    }
    onStatus('loading', { at });
    streamStart(url, at, fetchImpl).then((s) => {
      if (!alive || my !== seq) return;
      if (s !== offset) {
        offset = s;
        onStatus('offset', { offset });
      }
      // a copied stream starts at the key frame before the asked time: go on from the asked frame once
      // it has arrived, instead of showing again the seconds already seen ("it goes back a few frames")
      if (at - s > SKIP_MIN_S && at - s < SKIP_MAX_S) skipAhead(my, at - s);
    });
  }

  /** Moves the restarted stream to `gap` seconds in once that part is loaded (gives up after a while). */
  function skipAhead(my, gap) {
    let wait = null;
    const done = () => {
      media.removeEventListener?.('progress', tryIt);
      media.removeEventListener?.('timeupdate', tryIt);
      timers.clearTimeout(wait);
    };
    function tryIt() {
      if (!alive || my !== seq || (media.currentTime || 0) >= gap) return done();
      const b = media.buffered;
      if (b && b.length && b.end(b.length - 1) >= gap + 0.3) {
        media.currentTime = gap;
        done();
      }
    }
    media.addEventListener?.('progress', tryIt);
    media.addEventListener?.('timeupdate', tryIt);
    wait = timers.setTimeout(done, SKIP_WAIT_MS);
    tryIt();
  }

  /** Where the viewer is in the file now (the restarted stream's clock plus where it started). */
  const here = () => offset + (Number(media.currentTime) || 0);

  function schedule(fn, ms) {
    timers.clearTimeout(timer);
    timer = timers.setTimeout(fn, ms);
  }

  return {
    get offset() {
      return offset;
    },
    get target() {
      return target;
    },
    /** Starts at once (first play, a new sound track or quality). */
    start(at, play = true) {
      target = Math.max(0, at);
      attempt = 0;
      okFails = 0;
      wantPlay = play;
      timers.clearTimeout(timer);
      load(target);
    },
    /** A seek: the clock shows the new place at once, the stream follows after a short pause. */
    seek(at, play) {
      target = Math.max(0, at);
      offset = target;
      if (play !== undefined) wantPlay = play;
      attempt = 0;
      detach();
      onStatus('seeking', { at: target });
      schedule(() => load(target), debounceMs);
    },
    /** The media element failed: find out whether the NAS is busy (retry) or the file can't be converted. */
    async failed() {
      if (!alive) return;
      // a stream that broke mid-film goes on from where the viewer is, not from where it last started
      // (a hiccup sent them back by everything watched since their last seek)
      target = Math.max(target, here());
      const status = await streamStatus(urlFor(target), fetchImpl);
      if (!alive) return;
      if (status === 503 || status === 0 || status === 429) {
        if (attempt >= delays.length) {
          onStatus('busy_stop', { status });
          return;
        }
        const wait = delays[attempt++];
        onStatus('busy', { inS: Math.round(wait / 1000), attempt });
        schedule(() => load(target), wait);
        return;
      }
      if (status >= 200 && status < 300 && okFails < 1) {
        okFails++; // the NAS answers now: one more go before calling it a failure
        schedule(() => load(target), 800);
        return;
      }
      onStatus('failed', { status });
    },
    /** Play or stay paused once the restarted stream is there. */
    want(play) {
      wantPlay = play;
      if (!play) {
        try {
          media.pause();
        } catch {
          // jsdom
        }
      }
    },
    retry() {
      attempt = 0;
      okFails = 0;
      load(target);
    },
    destroy() {
      alive = false;
      timers.clearTimeout(timer);
      detach();
    },
  };
}
