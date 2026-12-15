// RAW photos developed on this NAS (backend/services/raw_develop.py), when the household turned it on
// (the overview's raw_develop). The viewer shows the preview the camera stored in a RAW file first;
// the developed picture replaces it when the person opens the RAW of a pair (the JPEG / RAW switch)
// or zooms past what the preview holds, and "Download as JPEG" saves it. The server develops one RAW
// file at a time: a picture asked while another is made is asked again a little later (503).
import { signedUrl, SHORT_URL_SECS } from '../../signed-url.js';
import { versionOf } from '../image-viewer/photo-api.js';

const enc = encodeURIComponent;
const RETRIES = 3;
const RETRY_MS = 5000;

/**
 * The address of the developed picture: size 'full', 'screen' or a pixel count (rounded up by the server).
 * @param {{path: string, mtime?: number|string}} item @param {string|number} size
 */
export function developedAddress(item, size) {
  const v = versionOf(item);
  return `/api/fs/image?path=${enc(item.path)}&size=${enc(String(size))}&developed=1${v ? `&v=${enc(v)}` : ''}`;
}

export const developedUrl = (
  /** @type {{path: string, mtime?: number|string}} */ item,
  /** @type {string|number} */ size
) => signedUrl(developedAddress(item, size));

/**
 * Whether the viewer should swap the preview for the developed picture: zoomed in past the pixels the
 * picture shown holds, and the photo itself is larger than that picture.
 * @param {{zoom: number}} view @param {{fit: number, nw: number}} box @param {{width?: number, height?: number}} item
 */
export function pastThePreview(view, box, item) {
  const real = Math.max(Number(item.width) || 0, Number(item.height) || 0);
  return view.zoom * box.fit > 1 && real > box.nw + 1;
}

/**
 * Loads a picture in the background and answers whether it came (asked again a few times: the NAS
 * develops one RAW file at a time). `wait` is for tests.
 * @param {string} url @param {(ms: number) => Promise<void>} [wait]
 * @returns {Promise<boolean>}
 */
export async function loadPicture(url, wait = (ms) => new Promise((r) => setTimeout(r, ms))) {
  for (let i = 0; i < RETRIES; i++) {
    const ok = await new Promise((resolve) => {
      const pic = new Image();
      pic.decoding = 'async';
      pic.onload = () => resolve(true);
      pic.onerror = () => resolve(false);
      pic.src = url;
    });
    if (ok) return true;
    if (i < RETRIES - 1) await wait(RETRY_MS);
  }
  return false;
}

/**
 * "Download as JPEG": the RAW file developed at its full size (or its preview where the household does
 * not develop), saved as <name>.jpg. Answers '' when it was saved, else the server's error slug.
 * @param {{path: string, name?: string, mtime?: number|string}} item
 * @param {{fetch?: typeof fetch, wait?: (ms: number) => Promise<void>, save?: (blob: Blob, name: string) => void}} [deps]
 */
export async function downloadJpeg(item, deps = {}) {
  const get = deps.fetch || ((/** @type {string} */ u) => fetch(u, { credentials: 'same-origin' }));
  const wait = deps.wait || ((ms) => new Promise((r) => setTimeout(r, ms)));
  const save = deps.save || saveBlob;
  const name = `${String(item.name || item.path.split('/').pop() || 'photo').replace(/\.[^.]+$/, '')}.jpg`;
  for (let i = 0; i < 12; i++) {
    const res = await get(signedUrl(`${developedAddress(item, 'full')}&download=1`, SHORT_URL_SECS));
    if (res.ok) {
      save(await res.blob(), name);
      return '';
    }
    if (res.status !== 503) {
      const body = await res.json().catch(() => null);
      return String(body?.error || 'raw_failed');
    }
    await wait(RETRY_MS);
  }
  return 'raw_busy';
}

function saveBlob(/** @type {Blob} */ blob, /** @type {string} */ name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}
