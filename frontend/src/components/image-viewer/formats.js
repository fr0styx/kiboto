/**
 * Picture formats the viewer knows: the list scripts/photo_formats.py writes from the server's
 * own (backend/services/photo_formats.py). /api/fs/formats then says which of them this server
 * can actually make a picture of (JPEG XL only with a plugin), and that answer wins.
 */
import { getFormats } from './photo-api.js';
import { PHOTO_CONVERT, PHOTO_NATIVE, PHOTO_RAW } from '../../photo-formats.generated.js';

const dotted = (/** @type {string[]} */ list) => list.map((e) => `.${e}`);

/** Camera raw files: shown from the preview the camera stored inside them. */
export const RAW_EXTS = dotted(PHOTO_RAW);
/** Formats a browser can't show (or not everywhere): full size comes converted from the server. */
export const CONVERTED_EXTS = [...dotted(PHOTO_CONVERT), ...RAW_EXTS];
/** Formats a browser shows as they are. */
export const NATIVE_EXTS = dotted(PHOTO_NATIVE);

let _imageExts = new Set([...NATIVE_EXTS, ...CONVERTED_EXTS]);
let _loaded = false;

/** @param {string} name */
export const extOf = (name) => {
  const m = /\.[^./\\]+$/.exec(String(name || ''));
  return m ? m[0].toLowerCase() : '';
};

/** @param {string} name */
export const isRaw = (name) => RAW_EXTS.includes(extOf(name));
/** @param {string} name */
export const needsConversion = (name) => CONVERTED_EXTS.includes(extOf(name));
/** @param {string} name */
export const isPicture = (name) => _imageExts.has(extOf(name));

/** The upper-case format word for a file (HEIC, RAW, TIFF), for honest labels. */
export function formatWord(/** @type {string} */ name) {
  const ext = extOf(name);
  if (RAW_EXTS.includes(ext)) return 'RAW';
  if (ext === '.tif' || ext === '.tiff') return 'TIFF';
  if (ext === '.heif') return 'HEIC';
  return ext.replace('.', '').toUpperCase();
}

/** Takes the server's list when it has one (once per session). */
export async function loadFormats() {
  if (_loaded) return _imageExts;
  _loaded = true;
  try {
    const res = await getFormats();
    const list = serverFormats(res);
    if (list.length) _imageExts = new Set(list);
  } catch (_) {
    // the built-in list stays
  }
  return _imageExts;
}

/**
 * The extensions a /api/fs/formats answer says the viewer can show: every native one, and the
 * others only where the server can make a picture (formats[ext].thumbnail).
 * @param {any} res @returns {string[]}
 */
export function serverFormats(res) {
  const list = res && (Array.isArray(res.image) ? res.image : Array.isArray(res.images) ? res.images : null);
  if (!list || !list.length) return [];
  const rows = res.formats && typeof res.formats === 'object' ? res.formats : null;
  const shown = (/** @type {string} */ e) => {
    const row = rows && rows[e];
    return !row || row.group === 'native' || row.thumbnail !== false;
  };
  return list
    .map((e) => String(e).toLowerCase().replace(/^\./, ''))
    .filter(shown)
    .map((e) => `.${e}`);
}
