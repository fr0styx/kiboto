/**
 * Pure file-naming, layout, popover, and toast helpers extracted from file-manager.js.
 * Re-exported by file-manager.js to preserve all existing import paths.
 */
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { t } from '../i18n.js';
import { formatBytes as formatSize } from '../format.js';
import { thumbKind } from './viewer-kit.js';
import { uploadUrl } from './fm-upload.js';

/** Asks the server to make this folder's photo and video thumbnails ahead of the scroll (NPERF-8). */
export function prefetchThumbs(res) {
  const entries = res?.dirs || [];
  const media = entries.some((f) => !f.is_dir && ['image', 'video'].includes(thumbKind(f.name)));
  if (media) api.post('/api/fs/thumbs/prefetch', { path: res.current }).catch(() => {});
  return media;
}

export function formatBytes(bytes) {
  return formatSize(bytes, { decimals: 2 });
}

export function fsUploadUrl(dir, name) {
  return uploadUrl(dir, name);
}

/** What POST /api/fs/rename takes: the item and its new name. */
export function renameBody(path, newName) {
  return { path, new_name: String(newName).trim() };
}

/** The name a person knows an item by. In the Recycle Bin the stored name starts with a timestamp. */
export function shownName(path, file = null) {
  const stored = String(path).replace(/\/+$/, '').split('/').pop() || String(path);
  if (file?.original_path) return String(file.original_path).replace(/\/+$/, '').split('/').pop() || stored;
  return String(path).includes('/.RecycleBin/') ? stored.replace(/^\d[\d-]*_/, '') || stored : stored;
}

/** True when every one of the paths is in a Recycle Bin: deleting them is for good. */
export function allInBin(paths) {
  return paths.length > 0 && paths.every((p) => String(p).includes('/.RecycleBin/'));
}

export function binConfirmText(paths, files = []) {
  const inBin = allInBin(paths);
  if (paths.length === 1) {
    const name = shownName(paths[0], files[0]);
    return inBin
      ? t('fm.confirm_delete_one_permanent', "“{name}” will be deleted for good. This can't be undone.", { name })
      : t('fm.confirm_delete_one', 'Move “{name}” to the Recycle Bin?', { name });
  }
  return inBin
    ? t(
        'fm.confirm_bulk_delete_permanent',
        "{count, plural, one {# item will be deleted for good. This can't be undone.} other {# items will be deleted for good. This can't be undone.}}",
        { count: paths.length }
      )
    : t('fm.confirm_bulk_delete', 'Move {count, plural, one {# item} other {# items}} to the Recycle Bin?', {
        count: paths.length,
      });
}

/** A message inside the file grid: a grid holds rows of cells. `wide`: across every column of the
 *  icon view too (a banner), not in the first tile's width. */
export function gridMessage(content, wide = false) {
  const row = document.createElement('div');
  row.setAttribute('role', 'row');
  if (wide) row.className = 'fm-msg-row';
  const cell = document.createElement('div');
  cell.setAttribute('role', 'gridcell');
  cell.append(content);
  row.append(cell);
  return row;
}

/**
 * A warning banner across the file area (a folder on a sleeping disk, one that couldn't be opened):
 * the warning icon, the sentence on one line where it fits, the buttons at its end. It was a narrow
 * centred column, one word a line in the icon view, with its button in a tile at the top left.
 * @param {string} cls the banner's own class (fm-asleep, fm-load-failed)
 * @param {string} text
 * @param {Array<[string, () => void]>} buttons label and action of each, in order
 * @param {string} [role]
 */
export function warnBanner(cls, text, buttons, role = 'status') {
  const box = document.createElement('div');
  box.className = `fm-banner ${cls}`;
  box.setAttribute('role', role);
  const icon = document.createElement('span');
  icon.className = 'fm-banner-icon';
  icon.setAttribute('aria-hidden', 'true');
  icon.textContent = '\u26a0'; // drawn as the warning icon (icons.js)
  const words = document.createElement('p');
  words.className = 'fm-banner-text';
  words.textContent = text;
  const end = document.createElement('div');
  end.className = 'fm-banner-actions';
  for (const [label, act] of buttons) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-pill-toggle is-small';
    btn.textContent = label;
    btn.addEventListener('click', act);
    end.append(btn);
  }
  box.append(icon, words, end);
  return box;
}

/** What Organize Media really did: files already at the target are kept, never replaced (SET-28). */
export function organizeResultToasts(res, planned = 0) {
  const done = res?.success_count ?? planned;
  const kept = res?.kept_count || 0;
  const failed = res?.failed_count || 0;
  showToast(
    t('media.org_done', '{count, plural, one {Media sorted: # file.} other {Media sorted: # files.}}', { count: done }),
    kept || failed ? 'warning' : 'success'
  );
  if (kept)
    showToast(
      t(
        'media.org_kept',
        '{count, plural, one {# file was already there and was kept.} other {# files were already there and were kept.}}',
        { count: kept }
      ),
      'warning'
    );
  if (failed) {
    const why =
      res.failures?.[0]?.code === 'no_link'
        ? ' ' + t('media.org_no_link', 'A link is not possible there; nothing was moved.')
        : '';
    showToast(
      t(
        'media.org_not_sorted',
        '{count, plural, one {# file could not be sorted.} other {# files could not be sorted.}}',
        { count: failed }
      ) + why,
      'error'
    );
  }
}

/** Why a folder didn't open: the server's own reason when it gave one, else in the reader's words. */
export function loadFailReason(err) {
  const detail = err?.detail?.message || (typeof err?.detail === 'string' ? err.detail : '');
  if (detail) return detail;
  if (err?.status === 403) return t('fm.err_access_denied', "You don't have access to this folder.");
  if (err?.status === 404) return t('fm.err_gone', 'It is not there any more.');
  return err?.message || t('fm.err_load_dir', 'Failed to load directory');
}

/** The File Explorer's first-open size: roomy, inside the screen, never below the smallest size. */
export function firstOpenSize(screenW, screenH) {
  return {
    width: Math.max(480, Math.min(1000, screenW - 48)),
    height: Math.max(320, Math.min(640, screenH - 140)),
  };
}

let _lastPointer = null;
if (typeof document !== 'undefined') {
  document.addEventListener(
    'pointerdown',
    (e) => {
      _lastPointer = { x: e.clientX, y: e.clientY, el: e.target instanceof Element ? e.target : null, t: Date.now() };
    },
    true
  );
}

/** Places a pop-over below its anchor, right edges aligned, flipped above and kept on screen. */
export function placePopover(pop, anchorRect, gap = 8, margin = 12) {
  const w = pop.offsetWidth || 480;
  const h = pop.offsetHeight || 360;
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  let left = anchorRect.right - w;
  let top = anchorRect.bottom + gap;
  if (top + h > vh - margin && anchorRect.top - gap - h >= margin) top = anchorRect.top - gap - h;
  left = Math.max(margin, Math.min(left, vw - w - margin));
  top = Math.max(margin, Math.min(top, vh - h - margin));
  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(top)}px`;
}

export function shareAnchorRect(anchorEl) {
  const el =
    anchorEl ||
    (_lastPointer && Date.now() - _lastPointer.t < 3000
      ? _lastPointer.el?.closest('button, .fm-ctx-item, [data-act]')
      : null);
  const rect = el && el.isConnected ? el.getBoundingClientRect() : null;
  if (rect && (rect.width || rect.height)) return rect;
  if (_lastPointer && Date.now() - _lastPointer.t < 3000) {
    return { left: _lastPointer.x, right: _lastPointer.x, top: _lastPointer.y, bottom: _lastPointer.y };
  }
  return { left: window.innerWidth / 2 + 240, right: window.innerWidth / 2 + 240, top: 80, bottom: 80 };
}

/** Opens the card that turns share links on from anywhere (Away from home; SET-24). */
export function openShareLinksSettings() {
  const open = /** @type {any} */ (window).openManagementWindow;
  if (typeof open === 'function') open('mgmt-sec-away', 'mgmt-pane-network-wireguard');
}

/** A link that works only at home gets a way to change that, which closes the dialog first. */
export function showAwayButton(modal, res, close) {
  const away = /** @type {HTMLElement | null} */ (modal.querySelector('#fm-share-away'));
  if (!away) return;
  away.hidden = Boolean(res.public_url);
  away.onclick = () => {
    close();
    openShareLinksSettings();
  };
}
