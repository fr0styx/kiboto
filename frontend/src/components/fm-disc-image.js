/**
 * A disc image (.iso) opened as a read-only folder in the File Explorer (ADR 0022). The location
 * of a folder inside an image is "<image>::<folder inside>", for example
 * "/mnt/user/isos/debian.iso::/install". The server reads the image's directory without mounting
 * it; a file inside is served as a byte range of the image. Nothing inside can change: files are
 * opened, downloaded or copied out into a folder (the copy is a transfer task like any other).
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { transferCenter } from './transfer-center.js';

export const SEP = '::';
const IMAGE_NAME = /\.iso$/i;
const PAGE = 5000;

/** True for a file the explorer can open as a folder. @param {string} name */
export function isImageName(name) {
  return IMAGE_NAME.test(String(name || ''));
}

/**
 * The image and the folder inside of a location, or null for a plain path. The first "::" after
 * a name ending in .iso splits it, so a folder named "a::b" elsewhere stays a plain path.
 * @param {string} path
 * @returns {{ image: string, inner: string } | null}
 */
export function splitImagePath(path) {
  const s = String(path || '');
  let at = s.indexOf(SEP);
  while (at > 0) {
    const image = s.slice(0, at);
    if (isImageName(image)) {
      const rest = s.slice(at + SEP.length).replace(/\/+$/, '');
      return { image, inner: rest.startsWith('/') ? rest : `/${rest}` };
    }
    at = s.indexOf(SEP, at + 1);
  }
  return null;
}

/** @param {string} path */
export function isImagePath(path) {
  return splitImagePath(path) !== null;
}

/** @param {string} image @param {string} [inner] */
export function imagePath(image, inner = '/') {
  const rest = String(inner || '/');
  return `${image}${SEP}${rest.startsWith('/') ? rest : `/${rest}`}`;
}

/** The folder above a location; the image's top goes to the folder the image is in. @param {string} path */
export function imageParent(path) {
  const loc = splitImagePath(path);
  if (!loc) return null;
  if (loc.inner === '/') return loc.image.slice(0, loc.image.lastIndexOf('/')) || '/';
  return imagePath(loc.image, loc.inner.slice(0, loc.inner.lastIndexOf('/')) || '/');
}

/** A crumb's name: "debian.iso" rather than "debian.iso::". @param {string} name */
export function crumbName(name) {
  const s = String(name || '');
  return s.endsWith(SEP) && isImageName(s.slice(0, -SEP.length)) ? s.slice(0, -SEP.length) : s;
}

/** @param {string} name */
function extOf(name) {
  const i = name.lastIndexOf('.');
  return i > 0 ? name.slice(i).toLowerCase() : '';
}

/**
 * One folder inside an image, shaped like a /api/browse answer so the explorer lists it as it
 * lists any folder. `background` asks without waking a sleeping disk (428 instead).
 * @param {string} path
 * @param {{ signal?: AbortSignal, background?: boolean, dirsOnly?: boolean }} [opts]
 */
export async function imageListing(path, opts = {}) {
  const loc = splitImagePath(path);
  if (!loc) throw new Error('not a disc image location');
  const q = `image=${encodeURIComponent(loc.image)}&inner=${encodeURIComponent(loc.inner)}&limit=${PAGE}`;
  /** @type {any} */
  const ask = { signal: opts.signal };
  if (opts.background) ask._confirmRetry = true;
  const res = await api.get(`/api/fs/image/browse?${q}`, ask);
  const entries = Array.isArray(res?.entries) ? res.entries : [];
  const dirs = entries
    .filter((e) => !opts.dirsOnly || e.is_dir)
    .map((e) => ({
      name: String(e.name),
      path: imagePath(loc.image, e.inner),
      is_dir: Boolean(e.is_dir),
      size: Number(e.size) || 0,
      mtime: Number(e.mtime) || 0,
      mode: e.is_dir ? '0555' : '0444',
      is_symlink: false,
      ext: e.is_dir ? '' : extOf(String(e.name)),
      readable: e.readable !== false,
      in_image: true,
    }));
  const current = imagePath(loc.image, res?.inner || loc.inner);
  if (!opts.dirsOnly) {
    const up = { name: '..', path: imageParent(current), is_dir: true, size: 0, mtime: 0, mode: '0555' };
    dirs.unshift({ ...up, is_symlink: false, ext: '', readable: true, in_image: true });
  }
  return {
    current,
    dirs,
    total: dirs.length,
    can_write: false,
    disc_image: {
      image: loc.image,
      label: String(res?.label || ''),
      format: String(res?.format || 'iso9660'),
      hybrid: Boolean(res?.hybrid),
      more: Math.max(0, (Number(res?.total) || 0) - entries.length),
    },
  };
}

/** The address of a file inside an image. @param {string} path @param {boolean} [download] */
export function imageFileUrl(path, download = false) {
  const loc = splitImagePath(path);
  if (!loc) return '';
  const q = `image=${encodeURIComponent(loc.image)}&inner=${encodeURIComponent(loc.inner)}`;
  return `/api/fs/image/file?${q}${download ? '&download=1' : ''}`;
}

/**
 * Opens a file inside an image in a new tab (the browser shows what it can and downloads the
 * rest), or downloads it. A file the reader could not place in the image is said so.
 * @param {{ path: string, readable?: boolean }} file
 * @param {boolean} [download]
 */
export function openImageFile(file, download = false) {
  if (file.readable === false) {
    showToast(t('fmiso.unreadable', "This file can't be opened from the disc image."), 'warning');
    return null;
  }
  return window.open(imageFileUrl(file.path, download), '_blank', 'noopener');
}

/**
 * Copies entries out of disc images into a folder, as transfer tasks. A name already taken there
 * is kept beside it ("name (2)"). Returns { started }.
 * @param {string[]} sources locations inside images
 * @param {string} destinationDir
 */
export async function copyOutOfImage(sources, destinationDir) {
  if (isImagePath(destinationDir)) {
    showToast(t('fmiso.read_only', 'A disc image is read-only. Copy files out of it to change them.'), 'warning');
    return { started: false };
  }
  /** @type {Map<string, string[]>} */
  const byImage = new Map();
  for (const s of sources) {
    const loc = splitImagePath(s);
    if (!loc || loc.inner === '/') continue;
    byImage.set(loc.image, [...(byImage.get(loc.image) || []), loc.inner]);
  }
  let started = false;
  for (const [image, inner] of byImage) {
    try {
      const res = await api.post('/api/fs/image/extract', {
        image,
        inner_paths: inner,
        destination_dir: destinationDir,
        on_conflict: 'keep_both',
      });
      const name = image.split('/').pop() || image;
      transferCenter.followServerTask(
        res,
        { action: 'archive_extract', kind: 'archive_extract', sources: [image], destination: destinationDir },
        { label: t('fmiso.copying', 'Copying out of {name}', { name }) }
      );
      started = true;
    } catch (err) {
      showToast(
        t('fmiso.copy_failed', "Couldn't copy out of the disc image: {error}", { error: err.message }),
        'error'
      );
    }
  }
  return { started };
}

/** What the strip above the list says for an image listing. @param {any} info */
export function imageNote(info) {
  const name = String(info?.image || '')
    .split('/')
    .pop();
  const parts = [t('fmiso.note', 'Inside {name}. Read-only. Copy files out to change them.', { name })];
  if (info?.hybrid) {
    parts.push(t('fmiso.hybrid', 'This image is also a startup disk: only its disc part is shown.'));
  }
  if (info?.more > 0) {
    parts.push(
      t('fmiso.more', '{count, plural, one {# more item is} other {# more items are}} not shown.', { count: info.more })
    );
  }
  return parts.join(' ');
}

/**
 * Shows or hides the read-only strip above the list for the listing `res`.
 * @param {any} fm the File Explorer window
 * @param {any} res
 */
export function imageBar(fm, res) {
  const info = res && res.disc_image;
  let bar = fm.windowEl && fm.windowEl.querySelector('.fm-image-bar');
  if (!info) {
    if (bar) bar.hidden = true;
    return null;
  }
  const header = fm.colMtime && fm.colMtime.closest('.fm-header-row');
  if (!bar && header) {
    bar = document.createElement('div');
    bar.className = 'fm-bin-bar fm-image-bar';
    bar.setAttribute('role', 'note');
    const note = document.createElement('span');
    note.className = 'fm-image-note';
    bar.append(note);
    header.before(bar);
  }
  if (!bar) return null;
  bar.hidden = false;
  /** @type {HTMLElement} */ (bar.querySelector('.fm-image-note')).textContent = imageNote(info);
  return bar;
}

/** Why an image could not be opened, in words. @param {any} err */
export function imageFailReason(err) {
  const code = err?.error || '';
  if (code === 'too_complex') return t('fmiso.too_complex', 'This disc image has too many files to open here.');
  if (code === 'unsupported' || code === 'not_an_image') {
    return t('fmiso.unsupported', "This file can't be opened as a disc image. Download it to open it on a computer.");
  }
  if (code === 'no_reader') return t('fmiso.no_reader', "This system can't read disc images yet.");
  if (code === 'busy') return t('fmiso.busy', 'Other disc images are being opened right now. Try again in a minute.');
  if (code === 'overclaimed') {
    return t(
      'fmiso.overclaimed',
      "This disc image's files claim more space than the image holds, so it can't be opened."
    );
  }
  return '';
}
