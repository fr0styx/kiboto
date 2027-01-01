import { api } from '../api.js';
import { signedUrl, SHORT_URL_SECS } from '../signed-url.js';
import { escapeHtml, copyText, scrollMotion } from '../utils.js';
import { loadTexts, t } from '../i18n.js';
import { serverSaid } from '../server-text.js';
import { showToast } from '../toast.js';
import { KibotoEventBus } from '../event-bus.js';
import { canOpen, currentUser } from '../route-access.js';
import { fileAppActions, isOfficeFile, openFileInApp, renderOfficePreviewCard } from './fm-file-apps.js';

import { formatBytes } from '../format.js';
import {
  ICONS,
  filterQuickActions,
  isListableArchiveName,
  isPreviewableName,
  loadFolderGallery,
  renderArchiveTable,
  renderCsvTable,
  renderJsonTree,
  renderMarkdown,
  renderQuickActionsHtml,
} from './viewer-kit.js';
// the picture viewer lives in its own modules; this file hands a picture over to it
import { createImageViewer } from './image-viewer/viewer.js';
import { imageToolButtons } from './image-viewer/toolbar.js';
import { isPicture } from './image-viewer/formats.js';
import { holdFocus, focusInOtherDialog } from './image-viewer/focus.js';
import { syncFullscreen } from './image-viewer/fullscreen.js';
import '../styles/files-lazy.css'; // shared with the explorer (PERF-9)
import '../styles/viewer-lazy.css'; // the viewer's own sheet loads with this code (PERF-9)
let _activePreviewModal = null;
import { setIconLabel } from '../ui/primitives.js';

await loadTexts('fprev');
let _previewAbortController = null;
let _previewKeydownListener = null;
let _previewCmdKListener = null;
let _quickActionsOpen = false;
let _quickActionsQuery = '';
let _quickActionsIdx = 0;
/** @type {HTMLElement | null} */
let _quickActionsOpener = null;
/** @type {Array<{ id: string, label: string, hint?: string, keywords?: string, danger?: boolean, run: () => void | Promise<void> }>} */
let _quickActionsList = [];
let _qlUserKey = '';
let _activeVideoController = null;
// Each open gets a number; one that finishes loading after a newer open gives up (NUX-25)
let _openSeq = 0;

// Session state for gallery navigation and pan/zoom transforms
let _gallery = [];
let _currentIndex = 0;
let _currentPath = null;
let _currentName = null;
let _currentAiMeta = null;
let _currentMeta = null;
let _currentOcrText = '';

let _isMaximized = false;
let _isInfoOpen = false;
let _isFilmstripOpen = true;
/** @type {ReturnType<typeof createImageViewer> | null} */
let _imageViewer = null; // the picture viewer of the open window (image-viewer/viewer.js)
let _imageActive = false; // the shown item is a picture, drawn by _imageViewer
/** @type {null | (() => void)} */
let _releaseFocus = null;

const VIDEO_EXTS = new Set([
  '.mp4',
  '.m4v',
  '.mkv',
  '.webm',
  '.mov',
  '.avi',
  '.ts',
  '.m2ts',
  '.mts',
  '.wmv',
  '.mpg',
  '.mpeg',
  '.3gp',
  '.ogv',
]);
// .ts is a video only when the server says so (it is also TypeScript): not in the folder's playlist
const MEDIA_EXTS = new Set([...VIDEO_EXTS, '.mp3', '.wav', '.ogg', '.oga', '.flac', '.aac', '.m4a', '.opus']);
MEDIA_EXTS.delete('.ts');

function isImageFile(filename) {
  return Boolean(filename) && isPicture(filename);
}

function isPreviewableFile(filename) {
  if (!filename) return false;
  return isPicture(filename) || isPreviewableName(filename);
}

// On a phone the toolbar scrolls sideways. Fade the cut-off edge and show a chevron
// button, so the tools past the edge (Download, Fullscreen) can be found.
export function bindToolbarScrollHint(toolbar, moreBtn) {
  if (!toolbar) return;
  const update = () => {
    const max = toolbar.scrollWidth - toolbar.clientWidth;
    const left = toolbar.scrollLeft > 2;
    const right = max - toolbar.scrollLeft > 2;
    toolbar.classList.toggle('ql-more-left', left);
    toolbar.classList.toggle('ql-more-right', right);
    if (moreBtn) {
      moreBtn.hidden = !left && !right;
      moreBtn.classList.toggle('is-back', !right && left);
    }
  };
  toolbar.addEventListener('scroll', update, { passive: true });
  if (moreBtn) {
    moreBtn.addEventListener('click', () => {
      const atEnd = toolbar.scrollWidth - toolbar.clientWidth - toolbar.scrollLeft <= 2;
      toolbar.scrollBy({ left: atEnd ? -toolbar.scrollWidth : toolbar.clientWidth * 0.8, behavior: scrollMotion() });
    });
  }
  if (typeof ResizeObserver !== 'undefined') {
    const ro = new ResizeObserver(update);
    ro.observe(toolbar);
    toolbar.querySelectorAll('.quicklook-btn-group').forEach((g) => ro.observe(g));
  }
  update();
  return update;
}

/** Tells the server a file was opened, for the person's recent files (kept in memory there only). */
function noteOpened(path) {
  Promise.resolve()
    .then(() => api.post('/api/fs/recent', { path }))
    .catch(() => {}); // the list is a convenience: a failure says nothing
}

// Videos play in the Videos app (the same test as file-preview-loader.js, not imported from it:
// a lazy module that imports a small first-load helper makes the bundler split it out)
const VIDEO_APP_NAME = /\.(mp4|m4v|mkv|webm|mov|avi|m2ts|mts|wmv|mpe?g|3gp|ogv)$/i;

export async function openFilePreviewModal(path, name, aiMeta = null, fileList = null) {
  if (VIDEO_APP_NAME.test(name || path || '') && !(aiMeta && aiMeta.standbySafe)) {
    const m = await import('./videos/videos-app.js');
    return m.openFromFiles(path, name, fileList);
  }
  return openInViewer(path, name, aiMeta, fileList);
}

/** The viewer itself, for any file (a video too, when it is reached from a song in the same folder). */
export async function openInViewer(path, name, aiMeta = null, fileList = null) {
  closeFilePreviewModal({ immediate: true });
  const seq = ++_openSeq;

  _currentPath = path;
  _currentName = name || (path ? path.split('/').filter(Boolean).pop() : 'Preview');
  // a sleeping-disk preview belongs to the file it was opened for, not to the next one
  _currentAiMeta = aiMeta && aiMeta.standbySafe ? { ...aiMeta, forPath: path } : aiMeta;
  _currentMeta = null;
  const standby = Boolean(aiMeta && aiMeta.standbySafe);
  if (path && !standby && !aiMeta?.trash) noteOpened(path);

  _isMaximized = false;
  _isInfoOpen = false;
  _isFilmstripOpen = true;

  // Extract gallery playlist of sibling previewable files
  let candidateList = fileList;
  if (!candidateList && !standby && typeof window !== 'undefined') {
    if (typeof window.getActiveFmInstance === 'function') {
      const inst = window.getActiveFmInstance();
      // only the explorer's listing of this file's own folder
      if (inst && Array.isArray(inst.fileList) && inst.fileList.some((f) => f && f.path === _currentPath)) {
        candidateList = inst.fileList;
      }
    }
  }

  if (Array.isArray(candidateList) && candidateList.length > 0) {
    _gallery = candidateList.filter((f) => {
      if (!f || f.is_dir || f.name === '..') return false;
      return isPreviewableFile(f.name);
    });
  } else {
    _gallery = [];
  }

  // Opened from search, AI results or another window: next/previous follow the file's own folder
  // (not for a sleeping-disk preview: listing the folder would wake the disk)
  if (_gallery.length <= 1 && !fileList && !standby && isPreviewableName(_currentName)) {
    try {
      const siblings = await Promise.race([
        loadFolderGallery(_currentPath, (u) => api.get(u), { imagesOnly: false }),
        new Promise((resolve) => setTimeout(() => resolve([]), 2500)),
      ]);
      // a second open while the folder loaded (a double-click in a big folder) owns the viewer now:
      // this one stops, so no second window is left behind that its close button can't reach
      if (seq !== _openSeq) return;
      if (siblings.length > 1) _gallery = siblings;
    } catch (_) {
      // the single file still opens
    }
  }

  if (_gallery.length === 0) {
    _gallery = [{ path: _currentPath, name: _currentName }];
    _currentIndex = 0;
  } else {
    _currentIndex = _gallery.findIndex((item) => item.path === _currentPath);
    if (_currentIndex === -1) {
      _currentIndex = 0;
      _gallery.unshift({ path: _currentPath, name: _currentName });
    }
  }

  if (seq !== _openSeq) return;
  const overlay = document.createElement('div');
  overlay.id = 'quicklook-modal-overlay';
  overlay.className = 'quicklook-modal-overlay';
  const isPhone = document.body.classList.contains('phone-shell');
  if (isPhone) {
    overlay.classList.add('kb-phone-fullscreen');
  }
  overlay.innerHTML = `
    <div class="quicklook-modal" role="dialog" aria-modal="true" aria-label="${escapeHtml(_currentName)}" id="quicklook-modal-dialog" tabindex="-1">
      <div class="quicklook-header" id="quicklook-header">
        <div class="quicklook-title">
          <span class="quicklook-title-icon">${ICONS.eye}</span>
          <span class="quicklook-title-text" id="quicklook-title-text" title="${escapeHtml(_currentName)}">${escapeHtml(_currentName)}</span>
          <span class="quicklook-meta" id="quicklook-meta">${t('ql.loading', 'Loading preview…')}</span>
          <span class="quicklook-counter-pill" id="quicklook-counter-pill" style="display:none;"></span>
        </div>
        <div class="quicklook-toolbar" id="quicklook-toolbar">
          <div class="quicklook-btn-group" id="quicklook-image-tools" style="display:none;">
            ${imageToolButtons()}
          </div>
          <div class="quicklook-btn-group">
            <button type="button" class="quicklook-btn" id="ql-info-toggle" style="display:none;" title="${t('preview.info', 'Photo details & EXIF')}" data-i18n-title="preview.info" aria-label="${t('preview.info', 'Photo details & EXIF')}" data-i18n-aria-label="preview.info" aria-pressed="false">${ICONS.info}</button>
            <button type="button" class="quicklook-btn" id="ql-filmstrip-toggle" style="display:none;" title="${t('preview.filmstrip', 'Toggle Filmstrip')}" data-i18n-title="preview.filmstrip" aria-label="${t('preview.filmstrip', 'Toggle Filmstrip')}" data-i18n-aria-label="preview.filmstrip" aria-pressed="true">${ICONS.filmstrip}</button>
            <button type="button" class="btn-pill-toggle is-small" id="ql-copy-ocr-btn" hidden title="${t('ql.copy_ocr', 'Copy detected text')}" data-i18n-title="ql.copy_ocr" aria-label="${t('ql.copy_ocr', 'Copy detected text')}" data-i18n-aria-label="ql.copy_ocr">${ICONS.copy} <span>${t('ql.copy_ocr', 'Copy detected text')}</span></button>
            <button type="button" class="btn-pill-toggle is-small" id="ql-app-action-btn" hidden></button>
            <button type="button" class="quicklook-btn" id="ql-edit-btn" hidden title="${t('preview.edit', 'Open in Editor')}" data-i18n-title="preview.edit" aria-label="${t('preview.edit', 'Open in Editor')}" data-i18n-aria-label="preview.edit">${ICONS.edit}</button>
            <button type="button" class="quicklook-btn" id="quicklook-copy-btn" title="${t('preview.copy', 'Copy image')}" aria-label="${t('preview.copy', 'Copy image')}">${ICONS.copy}</button>
            <button type="button" class="quicklook-btn" id="ql-download-btn" title="${t('preview.download', 'Download')}" data-i18n-title="preview.download" aria-label="${t('preview.download', 'Download')}" data-i18n-aria-label="preview.download">${ICONS.download}</button>
            <button type="button" class="btn-pill-toggle is-small ql-actions-btn" id="ql-actions-btn" title="${t('ql.actions_tip', 'Quick actions (⌘K)')}" data-i18n-title="ql.actions_tip" aria-label="${t('ql.actions_tip', 'Quick actions (⌘K)')}" data-i18n-aria-label="ql.actions_tip" aria-haspopup="dialog" aria-expanded="false"><span>${t('ql.actions', 'Actions')}</span> <kbd class="ql-kbd">${/mac/i.test(typeof navigator !== 'undefined' ? navigator.platform || navigator.userAgent || '' : '') ? '⌘K' : 'Ctrl+K'}</kbd></button>
            <button type="button" class="quicklook-btn" id="ql-maximize-btn" title="${t('preview.maximize', 'Fullscreen (F)')}" aria-label="${t('preview.maximize', 'Fullscreen (F)')}">${ICONS.maximize}</button>
          </div>
        </div>
        <button type="button" class="quicklook-toolbar-more" id="quicklook-toolbar-more" hidden title="${t('preview.more_tools', 'More tools')}" data-i18n-title="preview.more_tools" aria-label="${t('preview.more_tools', 'More tools')}" data-i18n-aria-label="preview.more_tools"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg></button>
        <button type="button" class="quicklook-btn quicklook-phone-more" id="quicklook-phone-more" title="${t('preview.more_tools', 'More tools')}" data-i18n-title="preview.more_tools" aria-label="${t('preview.more_tools', 'More tools')}" data-i18n-aria-label="preview.more_tools"><svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/></svg></button>
        <button type="button" class="quicklook-close-btn" id="quicklook-close-btn" title="${t('preview.close', 'Close (esc)')}" data-i18n-title="preview.close" aria-label="${t('preview.close', 'Close (esc)')}" data-i18n-aria-label="preview.close">${ICONS.close}</button>
      </div>
      <div class="quicklook-body" id="quicklook-body">
        <div class="qlv-col-muted">
          <div class="spinner qlv-spinner"></div>
          <span class="qlv-xs">${t('ql.loading', 'Loading preview…')}</span>
        </div>
      </div>
      <div class="quicklook-inspector" id="quicklook-inspector">
        <div class="quicklook-inspector-header">
          <span>ℹ️ ${escapeHtml(t('preview.info', 'Photo details & EXIF'))}</span>
          <button type="button" class="quicklook-close-btn" id="ql-inspector-close" style="padding:2px 6px;" aria-label="${t('preview.close', 'Close (esc)')}" data-i18n-aria-label="preview.close">${ICONS.close}</button>
        </div>
        <div class="quicklook-inspector-content" id="quicklook-inspector-content"></div>
      </div>
    </div>
  `;

  if (aiMeta?.trash) {
    // The interactive photo viewer and Quick Actions can delete, rename or move the stored copy.
    overlay
      .querySelectorAll(
        '#quicklook-image-tools, #ql-edit-btn, #ql-app-action-btn, #ql-actions-btn, #quicklook-copy-btn'
      )
      .forEach((el) => el.remove());
  }
  document.body.appendChild(overlay);
  if (isPhone) document.body.classList.add('kb-phone-fs-open');
  _activePreviewModal = overlay;
  bindToolbarScrollHint(overlay.querySelector('#quicklook-toolbar'), overlay.querySelector('#quicklook-toolbar-more'));

  bindModalGlobalEvents(overlay);
  _imageViewer = aiMeta?.trash ? null : createImageViewer(imageHost(overlay));
  // keyboard focus moves into the viewer, stays there with Tab, and goes back on close
  _releaseFocus = holdFocus(overlay, overlay.querySelector('#quicklook-modal-dialog'));

  await loadCurrentItem();
}

/** What the picture viewer may do with this window: the list, moving in it, the shared buttons. */
function imageHost(overlay) {
  return {
    overlay,
    gallery: () => _gallery,
    index: () => _currentIndex,
    go: (i) => {
      if (i >= 0 && i < _gallery.length && i !== _currentIndex) {
        _currentIndex = i;
        loadCurrentItem();
      }
    },
    setGallery: (items, i, reload) => {
      _gallery = items;
      _currentIndex = Math.max(0, Math.min(i, items.length - 1));
      if (reload) loadCurrentItem();
    },
    close: () => closeFilePreviewModal(),
    toggleInspector: (force = null) => toggleInspector(force),
    inspectorOpen: () => _isInfoOpen,
    toggleMaximize: () => toggleMaximize(),
    isMaximized: () => _isMaximized,
    setMeta: (text) => {
      const el = overlay.querySelector('#quicklook-meta');
      if (el) el.textContent = text;
    },
    setOcrText: (text) => setOcrText(text),
  };
}

function bindModalGlobalEvents(overlay) {
  const closeBtn = overlay.querySelector('#quicklook-close-btn');
  const handleClose = () => closeFilePreviewModal();

  closeBtn?.addEventListener('click', handleClose);
  overlay.addEventListener('click', (e) => {
    if (e.target === overlay) handleClose();
  });

  const maxBtn = overlay.querySelector('#ql-maximize-btn');
  maxBtn?.addEventListener('click', () => toggleMaximize());

  const infoBtn = overlay.querySelector('#ql-info-toggle');
  infoBtn?.addEventListener('click', () => toggleInspector());

  const inspectorClose = overlay.querySelector('#ql-inspector-close');
  inspectorClose?.addEventListener('click', () => toggleInspector(false));

  const filmstripBtn = overlay.querySelector('#ql-filmstrip-toggle');
  filmstripBtn?.addEventListener('click', () => toggleFilmstrip());

  const downloadBtn = overlay.querySelector('#ql-download-btn');
  downloadBtn?.addEventListener('click', () => triggerDownload());

  const copyBtn = overlay.querySelector('#quicklook-copy-btn');
  copyBtn?.addEventListener('click', () => triggerCopy());
  const copyOcrBtn = overlay.querySelector('#ql-copy-ocr-btn');
  copyOcrBtn?.addEventListener('click', () => triggerCopyOcr());
  const appActionBtn = /** @type {HTMLButtonElement | null} */ (overlay.querySelector('#ql-app-action-btn'));
  appActionBtn?.addEventListener('click', () => {
    const targetPath = _currentPath;
    const act = appActionBtn.dataset.qlAppAct || '';
    closeFilePreviewModal();
    if (targetPath && act) openFileInApp(act, targetPath);
  });
  const editBtn = overlay.querySelector('#ql-edit-btn');
  editBtn?.addEventListener('click', () => {
    const targetPath = _currentPath;
    closeFilePreviewModal();
    if (targetPath) KibotoEventBus.emit('app:open', { id: 'editor', arg: { path: targetPath } });
  });

  const actionsBtn = overlay.querySelector('#ql-actions-btn');
  actionsBtn?.addEventListener('click', () => {
    if (_quickActionsOpen) closeQuickActions();
    else openQuickActions();
  });

  const phoneMoreBtn = overlay.querySelector('#quicklook-phone-more');
  phoneMoreBtn?.addEventListener('click', () => {
    openQuickLookMoreSheet(overlay);
  });

  _previewCmdKListener = (e) => {
    if (!_activePreviewModal) return;
    if (focusInOtherDialog(_activePreviewModal)) return;
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      e.stopPropagation();
      if (_quickActionsOpen) closeQuickActions();
      else openQuickActions();
      return;
    }
    if (!_quickActionsOpen) return;
    const filtered = filterQuickActions(_quickActionsList, _quickActionsQuery);
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      closeQuickActions();
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      e.stopPropagation();
      if (filtered.length) {
        _quickActionsIdx = (_quickActionsIdx + 1) % filtered.length;
        updateQuickActionsList();
      }
      return;
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      e.stopPropagation();
      if (filtered.length) {
        _quickActionsIdx = (_quickActionsIdx - 1 + filtered.length) % filtered.length;
        updateQuickActionsList();
      }
      return;
    }
    if (e.key === 'Enter') {
      e.preventDefault();
      e.stopPropagation();
      const chosen = filtered[_quickActionsIdx] || filtered[0];
      if (chosen) {
        closeQuickActions({ restoreFocus: false });
        void chosen.run();
      }
    }
  };
  window.addEventListener('keydown', _previewCmdKListener, true);

  _previewKeydownListener = (e) => {
    // a dialog over the viewer (rename, confirm, share) has the keys
    if (focusInOtherDialog(_activePreviewModal)) return;
    // Ignore keybindings if the user is typing in an active text input or textarea
    const activeTag = document.activeElement ? document.activeElement.tagName.toLowerCase() : '';
    if (
      activeTag === 'input' ||
      activeTag === 'textarea' ||
      /** @type {HTMLElement} */ (document.activeElement)?.isContentEditable
    ) {
      if (e.key === 'Escape') closeFilePreviewModal();
      return;
    }

    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      if (_imageActive && _imageViewer && _imageViewer.handleEscape()) return; // a panel or the slideshow first
      closeFilePreviewModal();
      return;
    }

    // Native media controls own Space and the arrow keys while they have focus.
    if (_currentAiMeta?.trash && (activeTag === 'video' || activeTag === 'audio')) return;

    // The video and audio player has its own keys; page keys still move through the folder
    if (_activeVideoController) {
      if (
        e.key === 'PageDown' ||
        e.key === 'PageUp' ||
        (e.shiftKey && (e.key === 'ArrowRight' || e.key === 'ArrowLeft'))
      ) {
        if (_gallery.length > 1) {
          e.preventDefault();
          e.stopPropagation();
          navigateGallery(e.key === 'PageDown' || e.key === 'ArrowRight' ? 1 : -1);
        }
        return;
      }
      _activeVideoController.handleKey(e);
      return;
    }

    // Pictures: the picture viewer's keys (image-viewer/viewer.js)
    if (_imageActive && _imageViewer) {
      if (_imageViewer.handleKey(e)) {
        e.preventDefault();
        e.stopPropagation();
      }
      return;
    }

    // Documents and other files
    if (e.code === 'Space') {
      e.preventDefault();
      e.stopPropagation();
      closeFilePreviewModal();
      return;
    }

    if ((e.key === 'ArrowRight' || e.key === 'ArrowLeft') && _gallery.length > 1) {
      e.preventDefault();
      e.stopPropagation();
      navigateGallery(e.key === 'ArrowRight' ? 1 : -1);
      return;
    }

    if (e.key === 'f' || e.key === 'F' || e.key === 'm' || e.key === 'M') {
      e.preventDefault();
      toggleMaximize();
    }
  };
  window.addEventListener('keydown', _previewKeydownListener);
}

async function loadCurrentItem() {
  if (!_activePreviewModal) return;

  closeQuickActions({ restoreFocus: false });
  stopPlayer();

  const currentItem = _gallery[_currentIndex] || { path: _currentPath, name: _currentName };
  _currentPath = currentItem.path;
  _currentName = currentItem.name;

  const titleEl = _activePreviewModal.querySelector('#quicklook-title-text');
  const metaEl = _activePreviewModal.querySelector('#quicklook-meta');
  const counterPill = _activePreviewModal.querySelector('#quicklook-counter-pill');
  const bodyEl = _activePreviewModal.querySelector('#quicklook-body');
  const imgTools = _activePreviewModal.querySelector('#quicklook-image-tools');
  const infoBtn = _activePreviewModal.querySelector('#ql-info-toggle');
  const filmstripBtn = _activePreviewModal.querySelector('#ql-filmstrip-toggle');
  const appActionTop = /** @type {HTMLButtonElement | null} */ (
    _activePreviewModal.querySelector('#ql-app-action-btn')
  );
  if (appActionTop) {
    appActionTop.hidden = true;
    appActionTop.dataset.qlAppAct = '';
  }
  const editBtnTop = _activePreviewModal.querySelector('#ql-edit-btn');
  if (editBtnTop) editBtnTop.hidden = true;
  setOcrText('');

  if (titleEl) {
    titleEl.textContent = _currentName;
    titleEl.title = _currentName; // the whole name on hover when the bar cuts it short
  }
  if (metaEl) metaEl.textContent = t('ui.loading', 'Loading…');

  // Update gallery counter
  if (_gallery.length > 1 && counterPill) {
    counterPill.textContent = `${_currentIndex + 1} / ${_gallery.length}`;
    counterPill.style.display = 'inline-block';
  } else if (counterPill) {
    counterPill.style.display = 'none';
  }

  // Synchronize background File Explorer selection to match currently viewed item
  if (typeof window !== 'undefined' && typeof window.getActiveFmInstance === 'function') {
    const inst = window.getActiveFmInstance();
    if (inst && Array.isArray(inst.fileList) && inst.fileList.some((f) => f.path === _currentPath)) {
      inst.selectedPaths.clear();
      inst.selectedPaths.add(_currentPath);
      inst.lastSelectedIndex = inst.fileList.findIndex((f) => f.path === _currentPath);
      if (typeof inst.updateRowSelectionUI === 'function') inst.updateRowSelectionUI();
      if (typeof inst.updateSelectionToolbar === 'function') inst.updateSelectionToolbar();
    }
  }

  // Handle Standby Guard preview (only for the file it was opened for)
  _imageActive = false;
  if (_currentAiMeta && _currentAiMeta.standbySafe && _currentAiMeta.forPath === _currentPath) {
    if (imgTools) imgTools.style.display = 'none';
    if (infoBtn) infoBtn.style.display = 'none';
    if (filmstripBtn) filmstripBtn.style.display = 'none';

    setIconLabel(metaEl, '💤', t('ui.nvme_rag_cache_zero_disk', 'Search without waking drives'));
    const isPhoto = isImageFile(_currentName);
    const thumbHtml =
      isPhoto && _currentAiMeta.thumbnailUrl
        ? `<img src="${escapeHtml(signedUrl(_currentAiMeta.thumbnailUrl))}" class="quicklook-img qlv-box" alt="${escapeHtml(_currentName)}" decoding="async" />`
        : '';
    const excerptHtml = _currentAiMeta.excerpt
      ? `<pre class="quicklook-code qlv-size"><code>${escapeHtml(_currentAiMeta.excerpt)}</code></pre>`
      : '';
    bodyEl.innerHTML = `
      <div class="qlv-col">
        <div class="qlv-asleep-banner">
          <span>💤 <strong>${t('ql.asleep_title', 'The disk is asleep:')}</strong> ${t('ql.asleep_msg', 'this preview comes from the fast drive, so the disks stay asleep.')}</span>
          <button type="button" class="btn-pill-toggle qlv-wake-btn" id="btn-quicklook-wake-load">⚡ ${t('ql.wake_load', 'Wake the disk and load the whole file')}</button>
        </div>
        ${thumbHtml}
        ${excerptHtml}
        <div class="qlv-xs-muted-mono">${escapeHtml(_currentPath)}</div>
      </div>
    `;
    const wakeBtn = bodyEl.querySelector('#btn-quicklook-wake-load');
    if (wakeBtn) {
      const forPath = _currentPath;
      wakeBtn.addEventListener('click', () => {
        if (forPath !== _currentPath) return; // the viewer moved on meanwhile
        _currentAiMeta = null;
        loadCurrentItem();
      });
    }
    return;
  }

  if (_previewAbortController) {
    _previewAbortController.abort();
  }
  _previewAbortController = new AbortController();

  // a picture shows at once (its screen copy was preloaded); size and EXIF follow
  if (isImageFile(_currentName) && _imageViewer) {
    _imageActive = true;
    _imageViewer.open(currentItem, bodyEl);
  }

  try {
    const res = await api.get(`/api/fs/preview?path=${encodeURIComponent(_currentPath)}`, {
      signal: _previewAbortController.signal,
    });

    if (!res || res.status !== 'ok') {
      throw new Error(serverSaid(res) || t('ui.preview_error', 'Preview error'));
    }

    _currentMeta = res;
    const directOcr =
      (typeof res.ocr_text === 'string' && res.ocr_text) ||
      (typeof _currentAiMeta?.ocr_text === 'string' && _currentAiMeta.ocr_text) ||
      '';
    if (directOcr) setOcrText(directOcr);
    labelCopyButton(copyKind(res, _currentName));
    const szStr = res.size !== undefined ? ` • ${formatSize(res.size)}` : '';

    if (res.type === 'image' && _imageViewer) {
      if (!_imageActive) {
        _imageActive = true;
        _imageViewer.open(currentItem, bodyEl);
      }
      _imageViewer.details(res);
    } else {
      _imageActive = false;
      if (imgTools) imgTools.style.display = 'none';
      if (infoBtn) infoBtn.style.display = 'none';
      if (filmstripBtn) filmstripBtn.style.display = 'none';
      const user = currentUser();
      const editBtnEl = document.getElementById('ql-edit-btn');
      if (editBtnEl) editBtnEl.hidden = res.type !== 'text' || !canOpen('editor', user);
      const appBtnEl = /** @type {HTMLButtonElement | null} */ (document.getElementById('ql-app-action-btn'));
      if (appBtnEl) {
        const actions = fileAppActions(_currentName || '', user);
        const primary = actions[0] || null;
        if (primary && !isOfficeFile(_currentName || '')) {
          appBtnEl.dataset.qlAppAct = primary.act;
          appBtnEl.textContent = primary.label;
          appBtnEl.title = primary.label;
          appBtnEl.setAttribute('aria-label', primary.label);
          appBtnEl.hidden = false;
        } else {
          appBtnEl.hidden = true;
          appBtnEl.dataset.qlAppAct = '';
        }
      }

      if (res.type === 'image' && _currentAiMeta?.trash) {
        metaEl.textContent = formatSize(res.size);
        const image = new Image();
        image.className = 'quicklook-img';
        image.alt = _currentName;
        image.onerror = () => {
          bodyEl.textContent = t('ui.preview_error', 'Preview error');
        };
        const version = _currentAiMeta.version ? `&v=${encodeURIComponent(_currentAiMeta.version)}` : '';
        image.src = signedUrl(
          `/api/fs/preview/image?path=${encodeURIComponent(_currentPath)}&max_dim=2048&no_wake=1${version}`
        );
        bodyEl.replaceChildren(image);
      } else if (res.type === 'media') {
        await renderMedia(bodyEl, metaEl, res);
      } else if (res.type === 'pdf') {
        metaEl.textContent = `${t('ql.pdf', 'PDF document')}${szStr}`;
        const rawPage = Number(_currentAiMeta?.page || 0);
        const pageHash = Number.isFinite(rawPage) && rawPage > 0 ? `#page=${Math.floor(rawPage)}` : '';
        const pdfUrl = `${signedUrl(`/api/fs/download?path=${encodeURIComponent(_currentPath)}`)}${pageHash}`;
        bodyEl.innerHTML = `<iframe class="qlv-box-2" src="${pdfUrl}"></iframe>`;
        addGalleryNav(bodyEl);
      } else if (res.type === 'text') {
        const lines = res.lines_count || 1;
        metaEl.textContent = `${t('ql.lines', '{count, plural, one {# line} other {# lines}}', { count: lines })}${szStr}${res.truncated ? ` ${t('ql.first_64kb', '(first 64 KB)')}` : ''}`;
        if (/\.(md|markdown)$/i.test(_currentName || '')) {
          bodyEl.innerHTML = `<article class="quicklook-markdown">${renderMarkdown(res.content || '')}</article>`;
        } else if (/\.(csv|tsv)$/i.test(_currentName || '')) {
          const delim = /\.tsv$/i.test(_currentName || '') ? '\t' : ',';
          const rowCount = Math.max(0, (res.lines_count || 1) - 1);
          const truncNote = t(
            'ql.csv_truncated',
            'Showing first {shown} of {total, plural, one {# row} other {# rows}}',
            {
              shown: 200,
              total: rowCount,
            }
          );
          bodyEl.innerHTML = renderCsvTable(res.content || '', {
            delimiter: delim,
            maxRows: 200,
            truncatedText: truncNote,
          });
        } else if (/\.json$/i.test(_currentName || '')) {
          const tree = renderJsonTree(res.content || '', {
            itemsLabel: (n) => t('ql.json_items', '{count, plural, one {# item} other {# items}}', { count: n }),
            keysLabel: (n) => t('ql.json_keys', '{count, plural, one {# key} other {# keys}}', { count: n }),
          });
          bodyEl.innerHTML = tree || `<pre class="quicklook-code"><code>${escapeHtml(res.content || '')}</code></pre>`;
        } else {
          bodyEl.innerHTML = `<pre class="quicklook-code"><code>${escapeHtml(res.content || '')}</code></pre>`;
        }
        addGalleryNav(bodyEl);
      } else if ((res.type === 'hex' || res.type === 'binary') && isOfficeFile(_currentName || '')) {
        const ext =
          String(_currentName || '')
            .split('.')
            .pop()
            ?.toUpperCase() || '';
        const canDocs = !_currentAiMeta?.trash && canOpen('docs', user);
        metaEl.textContent = `${t('ql.office_kind', '{ext} document', { ext })}${szStr}`;
        renderOfficePreviewCard(bodyEl, {
          canDocs,
          onOpenDocs: () => {
            const targetPath = _currentPath;
            closeFilePreviewModal();
            if (targetPath) openFileInApp('open-docs', targetPath);
          },
          onDownload: () => triggerDownload(),
        });
        addGalleryNav(bodyEl);
      } else if (res.type === 'hex' && isArchiveName(_currentName)) {
        await renderArchivePreview(bodyEl, metaEl, szStr);
        addGalleryNav(bodyEl);
      } else if (res.type === 'hex') {
        metaEl.textContent = `${t('ql.hex', 'Binary file, first 1 KB')}${szStr}`;
        const dumpText = Array.isArray(res.hex_dump) ? res.hex_dump.join('\n') : '';
        bodyEl.innerHTML = `<pre class="quicklook-hex"><code>${escapeHtml(dumpText)}</code></pre>`;
        addGalleryNav(bodyEl);
      } else {
        metaEl.textContent = `${t('ql.binary', 'Binary file')}${szStr}`;
        bodyEl.innerHTML = `
          <div class="qlv-col-muted">
            <div class="qlv-fs36">📄</div>
            <span>${t('ql.none', 'There is no preview for this kind of file.')}</span>
          </div>
        `;
        addGalleryNav(bodyEl);
      }
    }
  } catch (err) {
    if (err.name === 'AbortError') return;
    if (_imageActive && _imageViewer) {
      _imageViewer.detailsFailed(err); // the picture stays; only its details are missing
      return;
    }
    metaEl.textContent = t('ui.preview_error', 'Preview error');
    bodyEl.innerHTML = `
      <div class="qlv-err-box">
        <div class="qlv-fs32">⚠️</div>
        <span class="qlv-xs-semi">${escapeHtml(err.message || 'Unable to preview file')}</span>
      </div>
    `;
  }
}

// Prev/next buttons for views other than images (video, audio, documents)
function addGalleryNav(bodyEl) {
  if (_gallery.length <= 1 || bodyEl.querySelector('.quicklook-nav-btn')) return;
  const mk = (cls, dir, label, icon) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = `quicklook-nav-btn ${cls}`;
    b.setAttribute('aria-label', label);
    b.title = label;
    b.innerHTML = icon;
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      navigateGallery(dir);
    });
    return b;
  };
  bodyEl.prepend(mk('quicklook-prev-btn', -1, t('preview.prev', 'Previous (Left Arrow)'), ICONS.prev));
  bodyEl.append(mk('quicklook-next-btn', 1, t('preview.next', 'Next (Right Arrow)'), ICONS.next));
}

function toggleMaximize() {
  const modal = _activePreviewModal?.querySelector('#quicklook-modal-dialog');
  const maxBtn = _activePreviewModal?.querySelector('#ql-maximize-btn');
  if (!modal) return;
  _isMaximized = !_isMaximized;
  modal.classList.toggle('maximized', _isMaximized);
  // real full screen where the browser allows it; leaving it (Esc) un-maximizes too
  syncFullscreen(document.documentElement, _isMaximized, () => _isMaximized && toggleMaximize());
  if (maxBtn) {
    maxBtn.innerHTML = _isMaximized ? ICONS.restore : ICONS.maximize;
    maxBtn.title = _isMaximized ? t('preview.restore', 'Exit fullscreen') : t('preview.maximize', 'Fullscreen');
  }
}

function toggleInspector(forceState = null) {
  const inspector = _activePreviewModal?.querySelector('#quicklook-inspector');
  const infoBtn = _activePreviewModal?.querySelector('#ql-info-toggle');
  if (!inspector) return;
  _isInfoOpen = forceState !== null ? forceState : !_isInfoOpen;
  inspector.classList.toggle('open', _isInfoOpen);
  infoBtn?.classList.toggle('active', _isInfoOpen);
  infoBtn?.setAttribute('aria-pressed', String(_isInfoOpen));
}

function toggleFilmstrip() {
  const filmstrip = _activePreviewModal?.querySelector('#quicklook-filmstrip');
  const stripBtn = _activePreviewModal?.querySelector('#ql-filmstrip-toggle');
  if (!filmstrip) return;
  _isFilmstripOpen = !_isFilmstripOpen;
  filmstrip.classList.toggle('collapsed', !_isFilmstripOpen);
  stripBtn?.classList.toggle('active', _isFilmstripOpen);
  stripBtn?.setAttribute('aria-pressed', String(_isFilmstripOpen));
}

function navigateGallery(direction) {
  if (_gallery.length <= 1) return;
  _currentIndex = (_currentIndex + direction + _gallery.length) % _gallery.length;
  loadCurrentItem();
}

function triggerDownload() {
  if (!_currentPath) return;
  const a = document.createElement('a');
  a.href = signedUrl(`/api/fs/download?path=${encodeURIComponent(_currentPath)}`, SHORT_URL_SECS);
  a.download = _currentName || 'download';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

/** What Copy does for this file: its text, the picture, or (for everything else) its path. */
export function copyKind(meta, name) {
  if (meta && meta.type === 'text') return 'text';
  if ((meta && meta.type === 'image') || isImageFile(name || '')) return 'image';
  return 'path';
}

export function isArchiveName(name) {
  return /\.(zip|7z|rar|tar|tgz|gz|bz2|xz|zst)$/i.test(name || '');
}

const COPY_LABEL = {
  text: () => t('ql.copy_text', 'Copy text'),
  image: () => t('preview.copy', 'Copy image'),
  path: () => t('ql.copy_path', 'Copy path'),
};

function labelCopyButton(kind) {
  const btn = document.getElementById('quicklook-copy-btn');
  if (!btn) return;
  const label = COPY_LABEL[kind]();
  btn.title = label;
  btn.setAttribute('aria-label', label);
  btn.dataset.copyKind = kind;
}

function setOcrText(text) {
  _currentOcrText = typeof text === 'string' ? text.trim() : '';
  const btn = _activePreviewModal?.querySelector('#ql-copy-ocr-btn');
  if (btn) /** @type {HTMLElement} */ (btn).hidden = !_currentOcrText;
}

export async function triggerCopyOcr() {
  if (!_currentOcrText) return;
  try {
    await copyText(_currentOcrText);
    showToast(t('ql.copied_ocr', 'Detected text copied.'), 'success');
  } catch (_) {
    showToast(t('toast.failed_to_copy_text', 'Failed to copy text'), 'error');
  }
}

async function renderArchivePreview(bodyEl, metaEl, szStr) {
  const forPath = _currentPath;
  metaEl.textContent = `${t('ql.archive_kind', 'Archive')}${szStr}`;
  const fallbackHtml = `
    <div class="qlv-col-muted">
      <div class="qlv-fs36">🗜️</div>
      <span>${escapeHtml(t('ql.archive', 'A compressed archive. Choose Extract in the menu to unpack it, or download it.'))}</span>
    </div>
  `;
  if (!isListableArchiveName(_currentName)) {
    bodyEl.innerHTML = fallbackHtml;
    return;
  }
  try {
    const listed = await api.get(
      `/api/preview/archive-list?path=${encodeURIComponent(forPath)}${_currentAiMeta?.trash ? '&no_wake=1' : ''}`,
      {
        signal: _previewAbortController?.signal,
      }
    );
    if (forPath !== _currentPath || !_activePreviewModal) return;
    const entries = Array.isArray(listed?.entries) ? listed.entries : [];
    const total = Number(listed?.total_entries ?? entries.length);
    metaEl.textContent = `${t('ql.archive_kind', 'Archive')} • ${t('ql.archive_entries', '{count, plural, one {# item} other {# items}}', { count: total })}${szStr}`;
    const truncNote = listed?.truncated
      ? t('ql.archive_truncated', 'Showing first {shown} of {total, plural, one {# entry} other {# entries}}', {
          shown: entries.length,
          total,
        })
      : '';
    bodyEl.innerHTML = renderArchiveTable(entries, {
      emptyText: t('ql.archive_empty', 'This archive is empty.'),
      nameHeader: t('ql.archive_col_name', 'Name'),
      sizeHeader: t('ql.archive_col_size', 'Size'),
      truncatedText: truncNote,
      formatSize,
    });
  } catch (err) {
    if (err?.name === 'AbortError') return;
    bodyEl.innerHTML = fallbackHtml;
  }
}

export async function triggerCopy() {
  if (!_currentPath || _currentAiMeta?.trash) return;
  const kind = copyKind(_currentMeta, _currentName);
  if (kind === 'text') {
    try {
      await copyText(_currentMeta.content || '');
      showToast(t('ql.copied_text', 'Text copied.'), 'success');
    } catch (_) {
      showToast(t('toast.failed_to_copy_text', 'Failed to copy text'), 'error');
    }
    return;
  }
  if (kind === 'path') {
    // a video or an archive was fetched whole to try it as a picture: copy the path at once
    await copyText(_currentPath);
    showToast(t('ql.copied_path', 'Path copied.'), 'info');
    return;
  }

  if (_imageActive && _imageViewer) {
    await _imageViewer.copy(); // as PNG, the format the clipboard takes (image-viewer/actions.js)
    return;
  }
  await copyText(_currentPath);
  showToast(t('ql.copied_path', 'Path copied.'), 'info');
}

/** Stops the video or song playing (it saves where it was). */
function stopPlayer() {
  if (_activeVideoController) {
    try {
      _activeVideoController.destroy();
    } catch (err) {
      console.warn('Player cleanup failed:', err);
    }
    _activeVideoController = null;
  }
}

/** Videos and songs play in the player module, loaded the first time one opens. */
async function renderMedia(bodyEl, metaEl, res) {
  const forPath = _currentPath;
  const ext = String(res.ext || '').toLowerCase();
  const kind = VIDEO_EXTS.has(ext) ? 'video' : 'audio';
  metaEl.textContent = kind === 'video' ? t('ql.video', 'Video') : t('ql.audio', 'Audio');
  if (_currentAiMeta?.trash) {
    // The regular player records playback history and looks for files alongside the original.
    const player = document.createElement(kind);
    player.controls = true;
    player.className = 'quicklook-img';
    player.src = signedUrl(`/api/fs/stream?path=${encodeURIComponent(forPath)}`);
    bodyEl.replaceChildren(player);
    return;
  }
  const { renderMediaPlayer } = await import('./player/player.js');
  if (forPath !== _currentPath || !_activePreviewModal) return; // moved on to another file meanwhile
  const controller = await renderMediaPlayer(bodyEl, {
    path: forPath,
    name: _currentName,
    kind,
    res,
    metaEl,
    gallery: _gallery,
    index: _currentIndex,
    sizeText: formatSize,
    stale: () => forPath !== _currentPath || !_activePreviewModal,
    navigate: (dir) => navigateGallery(dir),
    openIndex: (i) => {
      if (i >= 0 && i < _gallery.length) {
        _currentIndex = i;
        loadCurrentItem();
      }
    },
    openPath: (path, name) => {
      const i = _gallery.findIndex((g) => g.path === path);
      if (i >= 0) {
        _currentIndex = i;
        loadCurrentItem();
      } else {
        openInViewer(path, name);
      }
    },
    download: () => triggerDownload(),
    addGalleryNav: (el) => addGalleryNav(el),
  });
  if (forPath !== _currentPath || !_activePreviewModal) {
    controller?.destroy();
    return;
  }
  _activeVideoController = controller;
}

function _shouldExitImmediately(immediate) {
  if (immediate) return true;
  if (typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent || '')) return true;
  try {
    if (typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches) {
      return true;
    }
  } catch {}
  return false;
}

/** Opens the unified mobile bottom sheet for Quick Look secondary toolbar actions (#zi-* SVG icons). */
export async function openQuickLookMoreSheet(overlay = _activePreviewModal) {
  if (!overlay) return;
  const shown = (el) => Boolean(el && !el.hidden && el.style.display !== 'none');
  /** @type {Array<{id: string, label: string, iconHref: string, onClick: () => void}>} */
  const items = [];
  const appBtn = /** @type {HTMLButtonElement | null} */ (overlay.querySelector('#ql-app-action-btn'));
  if (shown(appBtn) && appBtn?.textContent?.trim()) {
    items.push({
      id: 'app',
      label: appBtn.textContent.trim(),
      iconHref: '/zi-sprite.svg#zi-app-window',
      onClick: () => appBtn.click(),
    });
  }
  const editBtn = /** @type {HTMLButtonElement | null} */ (overlay.querySelector('#ql-edit-btn'));
  if (shown(editBtn)) {
    items.push({
      id: 'edit',
      label: t('preview.edit', 'Open in Editor'),
      iconHref: '/zi-sprite.svg#zi-pencil',
      onClick: () => editBtn?.click(),
    });
  }
  const infoBtn = /** @type {HTMLButtonElement | null} */ (overlay.querySelector('#ql-info-toggle'));
  if (shown(infoBtn)) {
    items.push({
      id: 'info',
      label: t('preview.info', 'Photo details & EXIF'),
      iconHref: '/zi-sprite.svg#zi-info',
      onClick: () => toggleInspector(),
    });
  }
  const filmstripBtn = /** @type {HTMLButtonElement | null} */ (overlay.querySelector('#ql-filmstrip-toggle'));
  if (shown(filmstripBtn)) {
    items.push({
      id: 'filmstrip',
      label: t('preview.filmstrip', 'Filmstrip'),
      iconHref: '/zi-sprite.svg#zi-image',
      onClick: () => toggleFilmstrip(),
    });
  }
  const copyOcrBtn = /** @type {HTMLButtonElement | null} */ (overlay.querySelector('#ql-copy-ocr-btn'));
  if (shown(copyOcrBtn)) {
    items.push({
      id: 'copy-ocr',
      label: t('ql.copy_ocr', 'Copy detected text'),
      iconHref: '/zi-sprite.svg#zi-clipboard-list',
      onClick: () => triggerCopyOcr(),
    });
  }
  const copyBtn = /** @type {HTMLButtonElement | null} */ (overlay.querySelector('#quicklook-copy-btn'));
  if (shown(copyBtn)) {
    items.push({
      id: 'copy',
      label: copyBtn?.getAttribute('aria-label') || t('preview.copy', 'Copy image'),
      iconHref: '/zi-sprite.svg#zi-clipboard-list',
      onClick: () => triggerCopy(),
    });
  }
  const downloadBtn = /** @type {HTMLButtonElement | null} */ (overlay.querySelector('#ql-download-btn'));
  if (shown(downloadBtn)) {
    items.push({
      id: 'download',
      label: t('preview.download', 'Download'),
      iconHref: '/zi-sprite.svg#zi-download',
      onClick: () => triggerDownload(),
    });
  }
  const ivMore = /** @type {HTMLButtonElement | null} */ (overlay.querySelector('#ql-more-btn'));
  if (_imageActive && ivMore && !ivMore.hidden) {
    items.push({
      id: 'image-more',
      label: t('preview.more_tools', 'More tools'),
      iconHref: '/zi-sprite.svg#zi-sliders-horizontal',
      onClick: () => ivMore.click(),
    });
  }
  if (!document.body.classList.contains('phone-shell')) {
    items.push({
      id: 'maximize',
      label: _isMaximized ? t('preview.restore', 'Exit fullscreen') : t('preview.maximize', 'Fullscreen'),
      iconHref: '/zi-sprite.svg#zi-maximize',
      onClick: () => toggleMaximize(),
    });
  }
  const { openMobileSheet } = await import('../mobile-sheet.js');
  openMobileSheet({
    title: _currentName || t('preview.more_tools', 'More tools'),
    items,
  });
}

const _WRITE_SCOPES = new Set(['*', 'shares:manage', 'shares:user_write', 'storage:write', 'storage:admin']);

function _canWriteFiles(user) {
  if (!user) return false;
  const role = String(user.role_id || user.role || '').toLowerCase();
  if (role === 'admin' || role === 'owner') return true;
  const scopes = Array.isArray(user.scopes) ? user.scopes : [];
  return scopes.some((s) => _WRITE_SCOPES.has(s));
}

function _parentDirOf(filePath) {
  const s = String(filePath || '').replace(/\/+$/, '');
  const idx = s.lastIndexOf('/');
  return idx > 0 ? s.slice(0, idx) : '/';
}

/** Builds contextual Cmd+K Quick Actions for the currently previewed file. */
export function buildQuickActions() {
  if (!_currentPath || _currentAiMeta?.trash) return [];
  const user = currentUser();
  const canWrite = _canWriteFiles(user);
  const path = _currentPath;
  const name = _currentName || path.split('/').pop() || '';
  /** @type {Array<{ id: string, label: string, hint?: string, keywords?: string, danger?: boolean, run: () => void | Promise<void> }>} */
  const actions = [];

  const isText =
    _currentMeta?.type === 'text' ||
    /\.(txt|md|markdown|json|jsonc|csv|tsv|ya?ml|toml|ini|conf|cfg|log|sh|py|js|mjs|ts|css|html|xml|sql)$/i.test(name);
  if (isText && canOpen('editor', user)) {
    actions.push({
      id: 'edit',
      label: t('preview.edit', 'Open in Editor'),
      hint: t('ql.act_editor_hint', 'Editor'),
      keywords: 'edit code text editor',
      run: () => {
        closeFilePreviewModal();
        KibotoEventBus.emit('app:open', { id: 'editor', arg: { path } });
      },
    });
  }

  const appBtn = /** @type {HTMLButtonElement | null} */ (_activePreviewModal?.querySelector('#ql-app-action-btn'));
  if (appBtn && !appBtn.hidden && appBtn.dataset.qlAppAct && appBtn.textContent?.trim()) {
    const act = appBtn.dataset.qlAppAct;
    actions.push({
      id: 'open-app',
      label: appBtn.textContent.trim(),
      keywords: 'open app',
      run: () => {
        closeFilePreviewModal();
        openFileInApp(act, path);
      },
    });
  }

  if (_currentOcrText) {
    actions.push({
      id: 'copy-ocr',
      label: t('ql.copy_ocr', 'Copy detected text'),
      hint: 'OCR',
      keywords: 'ocr text copy scan',
      run: () => triggerCopyOcr(),
    });
  }

  actions.push({
    id: 'copy-path',
    label: t('ql.copy_path', 'Copy path'),
    keywords: 'path clipboard copy',
    run: async () => {
      try {
        await copyText(path);
        showToast(t('ql.copied_path', 'Path copied.'), 'info');
      } catch {
        showToast(t('toast.failed_to_copy', 'Failed to copy'), 'error');
      }
    },
  });

  if (canOpen('kib', user) || typeof (/** @type {any} */ (window).askKibAbout) === 'function') {
    actions.push({
      id: 'ask-kib',
      label: t('ql.ask_kib', 'Ask Kib about this file'),
      hint: 'AI',
      keywords: 'ai kib ask chat summarize',
      run: () => {
        closeFilePreviewModal();
        if (typeof (/** @type {any} */ (window).askKibAbout) === 'function') {
          /** @type {any} */ (window).askKibAbout(path, name);
        } else {
          import('./management/ai.js').then((m) => m.askKibAbout?.(path, name)).catch(() => {});
        }
      },
    });
  }

  actions.push({
    id: 'show-in-files',
    label: t('ql.show_in_files', 'Show in Files'),
    keywords: 'folder reveal files explorer',
    run: () => {
      const parentDir = _parentDirOf(path);
      closeFilePreviewModal();
      if (typeof (/** @type {any} */ (window).openFileManager) === 'function') {
        /** @type {any} */ (window).openFileManager(parentDir);
      } else {
        KibotoEventBus.emit('app:open', { id: 'fm', arg: parentDir });
      }
    },
  });

  actions.push({
    id: 'download',
    label: t('preview.download', 'Download'),
    keywords: 'save export download',
    run: () => triggerDownload(),
  });

  if (canWrite) {
    actions.push({
      id: 'share',
      label: t('ql.share_link', 'Share link'),
      keywords: 'link share public',
      run: async () => {
        if (typeof (/** @type {any} */ (window).openShareLinkModal) === 'function') {
          /** @type {any} */ (window).openShareLinkModal(path, name);
          return;
        }
        try {
          const fm = await import('./file-manager.js');
          fm.openShareLinkModal?.(path, name, null);
        } catch {
          showToast(t('ql.share_failed', 'Could not open share dialog.'), 'error');
        }
      },
    });

    actions.push({
      id: 'rename',
      label: t('ql.rename', 'Rename'),
      keywords: 'rename name',
      run: async () => {
        const { showPromptToast } = await import('../toast.js');
        showPromptToast(
          t('ql.rename_title', 'Rename file'),
          t('ql.rename_msg', 'New name for “{name}”:', { name }),
          name,
          async (val) => {
            const nextName = String(val || '').trim();
            if (!nextName || nextName === name) return;
            try {
              await api.post('/api/fs/rename', { path, new_name: nextName });
              const parentDir = _parentDirOf(path);
              const nextPath = `${parentDir === '/' ? '' : parentDir}/${nextName}`;
              _currentPath = nextPath;
              _currentName = nextName;
              if (_gallery[_currentIndex]) {
                _gallery[_currentIndex] = { ..._gallery[_currentIndex], path: nextPath, name: nextName };
              }
              const titleEl = _activePreviewModal?.querySelector('#quicklook-title-text');
              if (titleEl) {
                titleEl.textContent = nextName;
                titleEl.setAttribute('title', nextName);
              }
              showToast(t('ql.renamed', 'Renamed to {name}', { name: nextName }), 'success');
            } catch (err) {
              showToast(
                t('ql.rename_failed', 'Rename failed: {error}', { error: /** @type {any} */ (err)?.message || '' }),
                'error'
              );
            }
          }
        );
      },
    });

    actions.push({
      id: 'trash',
      label: t('fm.move_to_bin', 'Move to Trash'),
      keywords: 'delete trash bin remove',
      danger: true,
      run: async () => {
        const { moveToBin, offerBinUndo } = await import('./image-viewer/actions.js');
        const ids = await moveToBin([path]);
        if (!ids.length) return;
        offerBinUndo(ids, () => {});
        _gallery = _gallery.filter((g) => g.path !== path);
        if (!_gallery.length) {
          closeFilePreviewModal();
          return;
        }
        _currentIndex = Math.min(_currentIndex, _gallery.length - 1);
        void loadCurrentItem();
      },
    });
  }

  return actions;
}

function updateQuickActionsList() {
  const listEl = _activePreviewModal?.querySelector('#ql-cmd-list');
  if (!listEl) return;
  const filtered = filterQuickActions(_quickActionsList, _quickActionsQuery);
  if (_quickActionsIdx >= filtered.length) _quickActionsIdx = Math.max(0, filtered.length - 1);
  const markup = filtered.length
    ? filtered
        .map((a, idx) => {
          const active = idx === _quickActionsIdx;
          const cls = `ql-cmd-item${active ? ' is-active' : ''}${a.danger ? ' is-danger' : ''}`;
          const hint = a.hint ? `<span class="ql-cmd-hint">${escapeHtml(a.hint)}</span>` : '';
          return `<button type="button" role="option" aria-selected="${active ? 'true' : 'false'}" class="${cls}" data-ql-cmd-id="${escapeHtml(a.id)}"><span class="ql-cmd-label">${escapeHtml(a.label)}</span>${hint}</button>`;
        })
        .join('')
    : `<div class="ql-cmd-empty">${escapeHtml(t('ql.actions_empty', 'No matching actions.'))}</div>`;
  listEl.innerHTML = markup;
}

export function closeQuickActions({ restoreFocus = true } = {}) {
  const wasOpen = _quickActionsOpen;
  _quickActionsOpen = false;
  _quickActionsQuery = '';
  _quickActionsIdx = 0;
  const existing = _activePreviewModal?.querySelector('#ql-cmd-backdrop');
  if (existing) existing.remove();
  const btn = /** @type {HTMLElement | null} */ (_activePreviewModal?.querySelector('#ql-actions-btn'));
  if (btn) btn.setAttribute('aria-expanded', 'false');
  const target = _quickActionsOpener;
  _quickActionsOpener = null;
  if (wasOpen && restoreFocus && _activePreviewModal) {
    const dialog = _activePreviewModal.querySelector('#quicklook-modal-dialog');
    const toFocus =
      target && target.isConnected && dialog?.contains(target) ? target : btn && btn.isConnected ? btn : null;
    toFocus?.focus?.();
  }
}

export function openQuickActions() {
  if (!_activePreviewModal || _currentAiMeta?.trash) return;
  const activeEl = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const dialogEl = _activePreviewModal.querySelector('#quicklook-modal-dialog');
  const savedOpener =
    activeEl && dialogEl?.contains(activeEl) && !activeEl.closest('#ql-cmd-backdrop')
      ? activeEl
      : /** @type {HTMLElement | null} */ (_activePreviewModal.querySelector('#ql-actions-btn'));
  closeQuickActions({ restoreFocus: false });
  _quickActionsOpener = savedOpener;
  _quickActionsList = buildQuickActions();
  _quickActionsOpen = true;
  _quickActionsQuery = '';
  _quickActionsIdx = 0;
  const dialog = _activePreviewModal.querySelector('#quicklook-modal-dialog');
  if (!dialog) return;
  const markup = renderQuickActionsHtml(_quickActionsList, 0, '', {
    title: t('ql.actions_title', 'Quick actions'),
    placeholder: t('ql.actions_ph', 'Type an action…'),
    emptyText: t('ql.actions_empty', 'No matching actions.'),
  });
  dialog.insertAdjacentHTML('beforeend', markup);
  const btn = _activePreviewModal.querySelector('#ql-actions-btn');
  if (btn) btn.setAttribute('aria-expanded', 'true');
  const backdrop = dialog.querySelector('#ql-cmd-backdrop');
  backdrop?.addEventListener('click', (ev) => {
    const tEl = ev.target instanceof Element ? ev.target : null;
    if (ev.target === backdrop) {
      closeQuickActions();
      return;
    }
    const itemBtn = /** @type {HTMLElement | null} */ (tEl?.closest('[data-ql-cmd-id]'));
    if (itemBtn) {
      const id = itemBtn.dataset.qlCmdId || '';
      const chosen = _quickActionsList.find((a) => a.id === id);
      closeQuickActions({ restoreFocus: false });
      if (chosen) void chosen.run();
    }
  });
  const inp = /** @type {HTMLInputElement | null} */ (dialog.querySelector('#ql-cmd-input'));
  inp?.addEventListener('input', () => {
    _quickActionsQuery = inp.value;
    _quickActionsIdx = 0;
    updateQuickActionsList();
  });
  inp?.focus();
}

export function closeFilePreviewModal(opts = {}) {
  if (_imageViewer) {
    _imageViewer.destroy();
    _imageViewer = null;
  }
  _imageActive = false;
  if (_isMaximized) syncFullscreen(document.documentElement, false);
  stopPlayer();
  closeQuickActions({ restoreFocus: false });
  if (_previewCmdKListener) {
    window.removeEventListener('keydown', _previewCmdKListener, true);
    _previewCmdKListener = null;
  }
  if (_previewKeydownListener) {
    window.removeEventListener('keydown', _previewKeydownListener);
    _previewKeydownListener = null;
  }
  if (_previewAbortController) {
    _previewAbortController.abort();
    _previewAbortController = null;
  }
  const immediate = _shouldExitImmediately(Boolean(opts?.immediate));
  const closingModal = _activePreviewModal;
  _activePreviewModal = null;
  if (closingModal) {
    closingModal.classList.remove('kb-phone-fullscreen');
    if (immediate) {
      closingModal.remove();
    } else {
      closingModal.setAttribute('aria-hidden', 'true');
      closingModal.classList.add('is-closing');
      let done = false;
      const finish = () => {
        if (done) return;
        done = true;
        closingModal.remove();
      };
      closingModal.addEventListener('animationend', (e) => {
        if (e.target === closingModal) finish();
      });
      setTimeout(finish, 180);
    }
  }
  if (_releaseFocus) {
    const release = _releaseFocus;
    _releaseFocus = null;
    release();
  }
  // and any viewer left from an earlier open, whose own close button would otherwise do nothing
  document.querySelectorAll('.quicklook-modal-overlay').forEach((el) => {
    el.classList.remove('kb-phone-fullscreen');
    if (el !== closingModal) el.remove();
  });
  if (!document.querySelector('.kb-phone-fullscreen')) {
    document.body.classList.remove('kb-phone-fs-open');
  }
}

function formatSize(bytes) {
  return formatBytes(bytes, { decimals: 2 });
}

window.openFilePreviewModal = openFilePreviewModal;
window.closeFilePreviewModal = closeFilePreviewModal;

KibotoEventBus.on?.('auth:logout', () => closeFilePreviewModal({ immediate: true }));
KibotoEventBus.on?.('auth:required', () => closeFilePreviewModal({ immediate: true }));
KibotoEventBus.on?.('session:user', (user) => {
  const next = user?.id != null ? `id:${user.id}` : user?.username ? `name:${user.username}` : '';
  if (_qlUserKey && next !== _qlUserKey) closeFilePreviewModal({ immediate: true });
  _qlUserKey = next;
});
