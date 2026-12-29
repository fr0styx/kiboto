/**
 * Addresses the browser loads by itself, signed with the page key (ADR 0025 step 2). Its own module,
 * apart from api.js, reading the key api.js keeps in this origin's storage: pages and tests that
 * stand in for api.js still sign (or, without a key, leave the address as it was).
 */
import { hmacSha256Hex } from './sha256.js';

const KEPT_AS = 'kiboto_page_key'; // where api.js keeps the page key (localStorage)

function keptPageKey() {
  try {
    return window.localStorage.getItem(KEPT_AS) || '';
  } catch (e) {
    return '';
  }
}

// A picture's or a film's src, a download link, an EventSource: the browser sends no header with
// them, so the page signs each with its key: kv=<expiry>.<mac>, the mac an HMAC of the address
// (decoded path and raw query). Such an address opens only itself, only for reading, only until it
// expires (backend/page_key.py checks it).
export const URL_SIGN_PARAM = 'kv';
const HOUR_SECS = 3600;
/** For an address used at once (a download, a new tab): ten minutes. */
export const SHORT_URL_SECS = 600;
let _clockSkewMs = 0; // the server's clock minus this one's, from the answers' Date header

/** Keeps how far this device's clock is from the server's, so a signed address's expiry is the server's time. */
export function noteServerDate(value, now = Date.now()) {
  const at = Date.parse(value || '');
  if (Number.isFinite(at)) _clockSkewMs = at - now;
}

/** The time on the server's clock, in ms: for what the server dated (a silence, an alert). */
export const serverNow = () => Date.now() + _clockSkewMs;

/**
 * `url` signed for the browser to load by itself, when it is one of Kiboto's /api addresses and the
 * page holds a key (else as it was). A picture, film or live stream is signed for 12 to 24 hours
 * (to the next half day, so a picture keeps one address the browser can cache that long); give
 * SHORT_URL_SECS for a download or a new tab. Sign an address last: a change after signing breaks it.
 * @param {string} url
 * @param {number} [ttlSecs]
 */
export function signedUrl(url, ttlSecs = 0) {
  const key = typeof url === 'string' && url ? keptPageKey() : '';
  if (!key) return url;
  let u;
  try {
    u = new URL(url, window.location.href);
  } catch (e) {
    return url;
  }
  if (u.origin !== window.location.origin || !u.pathname.startsWith('/api/')) return url;
  const now = Math.floor((Date.now() + _clockSkewMs) / 1000);
  const half = 12 * HOUR_SECS;
  const expires = ttlSecs > 0 ? now + ttlSecs : Math.ceil((now + half) / half) * half;
  const query = u.search
    .slice(1)
    .split('&')
    .filter((p) => p && !p.startsWith(`${URL_SIGN_PARAM}=`))
    .join('&');
  let path = u.pathname;
  try {
    path = decodeURIComponent(path);
  } catch (e) {
    /* the server decodes it the same way or refuses it */
  }
  const mac = hmacSha256Hex(key, `kv1\n${expires}\n${path}${query ? `?${query}` : ''}`).slice(0, 32);
  const signed = `${u.pathname}?${query ? `${query}&` : ''}${URL_SIGN_PARAM}=${expires}.${mac}${u.hash}`;
  return url.startsWith('/') && !url.startsWith('//') ? signed : `${u.origin}${signed}`;
}
