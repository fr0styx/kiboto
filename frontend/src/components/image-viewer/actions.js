/**
 * What the viewer does to a photo file: Recycle Bin (with Undo), rename, move, share link, copy
 * the picture, downloads. Each uses the same server calls as File Explorer.
 */
import { api } from '../../api.js';
import { signedUrl, SHORT_URL_SECS } from '../../signed-url.js';
import { t } from '../../i18n.js';
import { copyText } from '../../utils.js';
import { showToast, showActionToast, showPromptToast, showConfirmToast } from '../../toast.js';
import { originalUrl, editedDownloadUrl } from './photo-api.js';

const nameOf = (/** @type {string} */ p) => String(p).replace(/\/+$/, '').split('/').pop() || p;
const dirOf = (/** @type {string} */ p) => p.slice(0, p.lastIndexOf('/')) || '/';

/**
 * Moves photos to the Recycle Bin. Answers the bin ids (for Undo) of those that went.
 * @param {string[]} paths
 */
export async function moveToBin(paths) {
  /** @type {string[]} */
  const ids = [];
  const failed = [];
  for (const path of paths) {
    try {
      let res;
      try {
        res = await api.post('/api/fs/delete', { path });
      } catch (err) {
        if (/** @type {any} */ (err)?.error !== 'too_large_for_bin' || !(await askTooLarge(path))) throw err;
        res = await api.post('/api/fs/delete', { path, large_ok: true });
      }
      if (res && res.trash_id) ids.push(res.trash_id);
    } catch (err) {
      failed.push(`${nameOf(path)}: ${/** @type {any} */ (err)?.message || ''}`);
    }
  }
  if (failed.length)
    showToast(t('iv.bin_failed', "Couldn't move to the Recycle Bin: {error}", { error: failed[0] }), 'error');
  return ids;
}

function askTooLarge(/** @type {string} */ path) {
  return new Promise((resolve) => {
    showConfirmToast(
      t('fm.too_large_title', 'Larger than the Recycle Bin keeps'),
      t(
        'fm.too_large_msg',
        '“{name}” is larger than a Recycle Bin keeps, which is a tenth of its drive. In the bin it stays for one day, then it goes for good. Move it there anyway?',
        { name: nameOf(path) }
      ),
      () => resolve(true),
      () => resolve(false),
      { okText: t('fm.move_to_bin', 'Move to Recycle Bin') }
    );
  });
}

/** Brings items back from the Recycle Bin. @param {string[]} ids */
export async function restoreFromBin(ids) {
  let restored = 0;
  for (const id of ids) {
    try {
      await api.post('/api/fs/trash/restore', { item_id: id });
      restored++;
    } catch (err) {
      showToast(
        t('toast.restore_failed', 'Restore failed: {error}', { error: /** @type {any} */ (err)?.message || '' }),
        'error'
      );
    }
  }
  return restored;
}

/** A toast that says what went to the bin, with Undo. @param {string[]} ids @param {() => void} onUndone */
export function offerBinUndo(ids, onUndone) {
  showActionToast(
    t(
      'fm.moved_to_bin',
      '{count, plural, one {Moved # item to the Recycle Bin} other {Moved # items to the Recycle Bin}}',
      {
        count: ids.length,
      }
    ),
    t('fm.undo', 'Undo'),
    async () => {
      const n = await restoreFromBin(ids);
      if (n) {
        showToast(
          t('fm.restored_count', '{count, plural, one {Restored # item} other {Restored # items}}', { count: n }),
          'success'
        );
        onUndone();
      }
    }
  );
}

/**
 * Asks for a new name and renames. Answers the new path, or null.
 * @param {string} path @returns {Promise<string|null>}
 */
export function renamePhoto(path) {
  return new Promise((resolve) => {
    showPromptToast(
      t('iv.rename_title', 'Rename photo'),
      t('iv.rename_msg', 'New name for “{name}”:', { name: nameOf(path) }),
      nameOf(path),
      async (/** @type {string} */ value) => {
        const name = String(value || '').trim();
        if (!name || name === nameOf(path)) return resolve(null);
        try {
          await api.post('/api/fs/rename', { path, new_name: name });
          showToast(t('iv.renamed', 'Renamed to {name}', { name }), 'success');
          resolve(`${dirOf(path) === '/' ? '' : dirOf(path)}/${name}`);
        } catch (err) {
          showToast(
            t('iv.rename_failed', "Couldn't rename: {error}", { error: /** @type {any} */ (err)?.message || '' }),
            'error'
          );
          resolve(null);
        }
      },
      () => resolve(null),
      { okText: t('iv.rename', 'Rename') }
    );
  });
}

/**
 * Picks a folder and moves the photo there (in the background, with the usual name check).
 * Answers true when the move started.
 * @param {string} path @returns {Promise<boolean>}
 */
export function movePhoto(path) {
  const w = /** @type {any} */ (window);
  if (typeof w.openFolderBrowser !== 'function') {
    showToast(t('iv.move_unavailable', 'Open File Explorer to move this photo.'), 'info');
    return Promise.resolve(false);
  }
  return new Promise((resolve) => {
    w.openFolderBrowser(dirOf(path), async (/** @type {string} */ dest) => {
      const target = String(dest || '').replace(/\/+$/, '') || '/';
      if (target === dirOf(path)) return resolve(false);
      try {
        const fm = await import('../file-manager.js');
        await fm.executeTransferWithConflictCheck([path], target, 'move');
        resolve(true);
      } catch (err) {
        showToast(
          t('toast.transfer_failed', 'Transfer failed: {error}', { error: /** @type {any} */ (err)?.message || '' }),
          'error'
        );
        resolve(false);
      }
    });
  });
}

/** Opens File Explorer's share-link dialog for the photo. @param {string} path @param {HTMLElement|null} anchor */
export async function sharePhoto(path, anchor) {
  try {
    const fm = await import('../file-manager.js');
    fm.openShareLinkModal(path, nameOf(path), anchor);
  } catch (err) {
    showToast(
      t('iv.share_failed', "Couldn't make a share link: {error}", { error: /** @type {any} */ (err)?.message || '' }),
      'error'
    );
  }
}

/** Loads a picture for drawing into a canvas. @param {string} src @returns {Promise<HTMLImageElement>} */
function loadImage(src) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error('load'));
    img.src = src;
  });
}

/**
 * The picture as a PNG: browsers put image/png on the clipboard, not JPEG or WebP, so the shown
 * picture is drawn into a canvas and saved as PNG.
 * @param {HTMLImageElement|null} shown @param {string} fallbackSrc @returns {Promise<Blob>}
 */
export async function pngOf(shown, fallbackSrc) {
  const img = shown && shown.complete && shown.naturalWidth ? shown : await loadImage(fallbackSrc);
  const scale = Math.min(1, Math.sqrt(40e6 / Math.max(1, img.naturalWidth * img.naturalHeight))); // stay under 40 MP
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(img.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(img.naturalHeight * scale));
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('canvas');
  ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
  return new Promise((resolve, reject) =>
    canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('png'))), 'image/png')
  );
}

/**
 * Copies the picture (as PNG) to the clipboard; where the browser can't, copies the path.
 * @param {string} path @param {HTMLImageElement|null} shown @param {string} fallbackSrc
 */
export async function copyPicture(path, shown, fallbackSrc) {
  const clip = typeof navigator !== 'undefined' ? navigator.clipboard : null;
  if (typeof ClipboardItem !== 'undefined' && clip && typeof clip.write === 'function') {
    try {
      // the item gets the promise at once, so Safari keeps the click's permission while it draws
      await clip.write([new ClipboardItem({ 'image/png': pngOf(shown, fallbackSrc) })]);
      showToast(t('ql.copied_image', 'Picture copied.'), 'success');
      return true;
    } catch (_) {
      // not allowed here (no HTTPS, an older browser): the path instead
    }
  }
  try {
    await copyText(path);
    showToast(t('ql.copied_path', 'Path copied.'), 'info');
  } catch (_) {
    showToast(t('toast.failed_to_copy', 'Failed to copy'), 'error');
  }
  return false;
}

/** Starts a download of a URL under a name ('' keeps the name the server gives). @param {string} href @param {string} name */
export function download(href, name) {
  const a = document.createElement('a');
  a.href = signedUrl(href, SHORT_URL_SECS); // one of Kiboto's own addresses needs the page key's signature (ADR 0025)
  a.download = name === '' ? '' : name || 'download';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

/** The untouched file. @param {string} path */
export const downloadOriginal = (path) => download(originalUrl(path), nameOf(path));

/** The picture with the saved crop/straighten/turn applied, made by the server. @param {{path: string, mtime?: any}} item */
export function downloadEdited(item) {
  download(editedDownloadUrl(item), ''); // JPEG or WebP: the server names it
}
