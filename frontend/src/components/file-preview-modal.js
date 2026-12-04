import { api } from '../api.js';
import { escapeHtml, copyText } from '../utils.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';

import { formatBytes, formatDateTime } from '../format.js';
import {
  ICONS,
  isImageName,
  isPreviewableName,
  displayImageUrl,
  originalImageUrl,
  thumbUrl,
  screenMaxDim,
  loadFolderGallery,
  renderMarkdown,
  attachGestures,
} from './viewer-kit.js';
import '../styles/files-lazy.css'; // shared with the explorer (PERF-9)
import '../styles/viewer-lazy.css'; // the viewer's own sheet loads with this code (PERF-9)
let _activePreviewModal = null;
import { setIconLabel } from '../ui/primitives.js';
let _previewAbortController = null;
let _previewKeydownListener = null;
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

let _zoom = 1.0;
let _panX = 0;
let _panY = 0;
let _rotation = 0;
let _flipH = false;
let _isDragging = false;
let _dragStartX = 0;
let _dragStartY = 0;
let _isMaximized = false;
let _isInfoOpen = false;
let _isFilmstripOpen = true;

const IMAGE_EXTS = new Set([
  '.jpg',
  '.jpeg',
  '.png',
  '.webp',
  '.gif',
  '.svg',
  '.bmp',
  '.ico',
  '.tiff',
  '.heic',
  '.heif',
  '.dng',
]);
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
  if (!filename) return false;
  const ext = '.' + filename.split('.').pop().toLowerCase();
  return IMAGE_EXTS.has(ext);
}

function isPreviewableFile(filename) {
  if (!filename) return false;
  const ext = '.' + filename.split('.').pop().toLowerCase();
  return IMAGE_EXTS.has(ext) || MEDIA_EXTS.has(ext);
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
      toolbar.scrollBy({ left: atEnd ? -toolbar.scrollWidth : toolbar.clientWidth * 0.8, behavior: 'smooth' });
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

export async function openFilePreviewModal(path, name, aiMeta = null, fileList = null) {
  closeFilePreviewModal();
  const seq = ++_openSeq;

  _currentPath = path;
  _currentName = name || (path ? path.split('/').filter(Boolean).pop() : 'Preview');
  _currentAiMeta = aiMeta;
  _currentMeta = null;

  _zoom = 1.0;
  _panX = 0;
  _panY = 0;
  _rotation = 0;
  _flipH = false;
  _isDragging = false;
  _isMaximized = false;
  _isInfoOpen = false;
  _isFilmstripOpen = true;

  // Extract gallery playlist of sibling previewable files
  let candidateList = fileList;
  if (!candidateList && typeof window !== 'undefined') {
    if (typeof window.getActiveFmInstance === 'function') {
      const inst = window.getActiveFmInstance();
      if (inst && Array.isArray(inst.fileList) && inst.fileList.length > 0) {
        candidateList = inst.fileList;
      }
    }
  }

  if (Array.isArray(candidateList) && candidateList.length > 0) {
    const isCurImg = isImageFile(_currentName);
    _gallery = candidateList.filter((f) => {
      if (!f || f.is_dir || f.name === '..') return false;
      return isCurImg ? isImageFile(f.name) : isPreviewableFile(f.name);
    });
  } else {
    _gallery = [];
  }

  // Opened from search, AI results or another window: next/previous follow the file's own folder
  if (_gallery.length <= 1 && !fileList && isPreviewableName(_currentName)) {
    try {
      const siblings = await Promise.race([
        loadFolderGallery(_currentPath, (u) => api.get(u), { imagesOnly: isImageName(_currentName) }),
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
  overlay.innerHTML = `
    <div class="quicklook-modal" role="dialog" aria-modal="true" aria-label="${escapeHtml(_currentName)}" id="quicklook-modal-dialog">
      <div class="quicklook-header" id="quicklook-header">
        <div class="quicklook-title">
          <span class="quicklook-title-icon">${ICONS.eye}</span>
          <span class="quicklook-title-text" id="quicklook-title-text">${escapeHtml(_currentName)}</span>
          <span class="quicklook-meta" id="quicklook-meta">${t('ql.loading', 'Loading preview…')}</span>
          <span class="quicklook-counter-pill" id="quicklook-counter-pill" style="display:none;"></span>
        </div>
        <div class="quicklook-toolbar" id="quicklook-toolbar">
          <div class="quicklook-btn-group" id="quicklook-image-tools" style="display:none;">
            <button type="button" class="quicklook-btn" id="ql-zoom-out" title="${t('preview.zoom_out', 'Zoom out')}" data-i18n-title="preview.zoom_out" aria-label="${t('preview.zoom_out', 'Zoom out')}" data-i18n-aria-label="preview.zoom_out">${ICONS.zoomOut}</button>
            <span class="quicklook-zoom-pill" id="quicklook-zoom-pill" title="${t('preview.fit', 'Fit to screen')}" data-i18n-title="preview.fit">${t('preview.fit', 'Fit')}</span>
            <button type="button" class="quicklook-btn" id="ql-zoom-in" title="${t('preview.zoom_in', 'Zoom In (+)')}" data-i18n-title="preview.zoom_in" aria-label="${t('preview.zoom_in', 'Zoom In (+)')}" data-i18n-aria-label="preview.zoom_in">${ICONS.zoomIn}</button>
            <button type="button" class="quicklook-btn" id="ql-actual-size" title="${t('preview.actual_size', '100%')}" data-i18n-title="preview.actual_size" aria-label="1:1 (${t('preview.actual_size', '100%')})">1:1</button>
            <button type="button" class="quicklook-btn" id="ql-rotate-ccw" title="${t('preview.rotate_ccw', 'Rotate 90° counter-clockwise')}" data-i18n-title="preview.rotate_ccw" aria-label="${t('preview.rotate_ccw', 'Rotate 90° counter-clockwise')}" data-i18n-aria-label="preview.rotate_ccw">${ICONS.rotateLeft}</button>
            <button type="button" class="quicklook-btn" id="ql-rotate-cw" title="${t('preview.rotate_cw', 'Rotate 90° clockwise')}" data-i18n-title="preview.rotate_cw" aria-label="${t('preview.rotate_cw', 'Rotate 90° clockwise')}" data-i18n-aria-label="preview.rotate_cw">${ICONS.rotateRight}</button>
            <button type="button" class="quicklook-btn" id="ql-flip-h" title="${t('preview.flip', 'Flip horizontally')}" data-i18n-title="preview.flip" aria-label="${t('preview.flip', 'Flip horizontally')}" data-i18n-aria-label="preview.flip">${ICONS.flip}</button>
          </div>
          <div class="quicklook-btn-group">
            <button type="button" class="quicklook-btn" id="ql-info-toggle" style="display:none;" title="${t('preview.info', 'Photo details & EXIF')}" data-i18n-title="preview.info" aria-label="${t('preview.info', 'Photo details & EXIF')}" data-i18n-aria-label="preview.info">${ICONS.info}</button>
            <button type="button" class="quicklook-btn" id="ql-filmstrip-toggle" style="display:none;" title="${t('preview.filmstrip', 'Toggle Filmstrip')}" data-i18n-title="preview.filmstrip" aria-label="${t('preview.filmstrip', 'Toggle Filmstrip')}" data-i18n-aria-label="preview.filmstrip">${ICONS.filmstrip}</button>
            <button type="button" class="quicklook-btn" id="quicklook-copy-btn" title="${t('preview.copy', 'Copy image')}" aria-label="${t('preview.copy', 'Copy image')}">${ICONS.copy}</button>
            <button type="button" class="quicklook-btn" id="ql-download-btn" title="${t('preview.download', 'Download')}" data-i18n-title="preview.download" aria-label="${t('preview.download', 'Download')}" data-i18n-aria-label="preview.download">${ICONS.download}</button>
            <button type="button" class="quicklook-btn" id="ql-maximize-btn" title="${t('preview.maximize', 'Fullscreen (F)')}" aria-label="${t('preview.maximize', 'Fullscreen (F)')}">${ICONS.maximize}</button>
          </div>
        </div>
        <button type="button" class="quicklook-toolbar-more" id="quicklook-toolbar-more" hidden title="${t('preview.more_tools', 'More tools')}" data-i18n-title="preview.more_tools" aria-label="${t('preview.more_tools', 'More tools')}" data-i18n-aria-label="preview.more_tools"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg></button>
        <button type="button" class="quicklook-close-btn" id="quicklook-close-btn" title="${t('preview.close', 'Close (esc)')}" data-i18n-title="preview.close" aria-label="${t('preview.close', 'Close (esc)')}" data-i18n-aria-label="preview.close">${ICONS.close}</button>
      </div>
      <div class="quicklook-body" id="quicklook-body">
        <div class="qlv-col-muted">
          <div class="spinner" style="width:28px; height:28px; border:2px solid var(--kb-line-20); border-top-color:var(--accent-cyan, #33cdb8); border-radius:50%; animation:spin 0.8s linear infinite;"></div>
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

  document.body.appendChild(overlay);
  _activePreviewModal = overlay;
  bindToolbarScrollHint(overlay.querySelector('#quicklook-toolbar'), overlay.querySelector('#quicklook-toolbar-more'));

  bindModalGlobalEvents(overlay);

  await loadCurrentItem();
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

  // Image transform buttons
  overlay.querySelector('#ql-zoom-in')?.addEventListener('click', () => zoomIn());
  overlay.querySelector('#ql-zoom-out')?.addEventListener('click', () => zoomOut());
  overlay.querySelector('#quicklook-zoom-pill')?.addEventListener('click', () => toggleZoomFitActual());
  overlay.querySelector('#ql-actual-size')?.addEventListener('click', () => setActualSize());
  overlay.querySelector('#ql-rotate-cw')?.addEventListener('click', () => rotateCw());
  overlay.querySelector('#ql-rotate-ccw')?.addEventListener('click', () => rotateCcw());
  overlay.querySelector('#ql-flip-h')?.addEventListener('click', () => flipH());

  _previewKeydownListener = (e) => {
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
      closeFilePreviewModal();
      return;
    }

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

    // Default image / document preview keybindings
    if (e.code === 'Space') {
      e.preventDefault();
      e.stopPropagation();
      closeFilePreviewModal();
      return;
    }

    if (e.key === 'ArrowRight') {
      if (_gallery.length > 1) {
        e.preventDefault();
        e.stopPropagation();
        navigateGallery(1);
      }
      return;
    }

    if (e.key === 'ArrowLeft') {
      if (_gallery.length > 1) {
        e.preventDefault();
        e.stopPropagation();
        navigateGallery(-1);
      }
      return;
    }

    if (e.key === '+' || e.key === '=') {
      e.preventDefault();
      zoomIn();
      return;
    }

    if (e.key === '-' || e.key === '_') {
      e.preventDefault();
      zoomOut();
      return;
    }

    if (e.key === '0') {
      e.preventDefault();
      resetZoom();
      return;
    }

    if (e.key === '1') {
      e.preventDefault();
      setActualSize();
      return;
    }

    if (e.key === 'r' || e.key === 'R') {
      e.preventDefault();
      rotateCw();
      return;
    }

    if (e.key === 'i' || e.key === 'I') {
      e.preventDefault();
      toggleInspector();
      return;
    }

    if (e.key === 'f' || e.key === 'F' || e.key === 'm' || e.key === 'M') {
      e.preventDefault();
      toggleMaximize();
      return;
    }
  };
  window.addEventListener('keydown', _previewKeydownListener);
}

async function loadCurrentItem() {
  if (!_activePreviewModal) return;

  stopPlayer();

  const currentItem = _gallery[_currentIndex] || { path: _currentPath, name: _currentName };
  _currentPath = currentItem.path;
  _currentName = currentItem.name;

  // Reset transforms
  _zoom = 1.0;
  _panX = 0;
  _panY = 0;
  _rotation = 0;
  _flipH = false;
  _isDragging = false;

  const titleEl = _activePreviewModal.querySelector('#quicklook-title-text');
  const metaEl = _activePreviewModal.querySelector('#quicklook-meta');
  const counterPill = _activePreviewModal.querySelector('#quicklook-counter-pill');
  const bodyEl = _activePreviewModal.querySelector('#quicklook-body');
  const imgTools = _activePreviewModal.querySelector('#quicklook-image-tools');
  const infoBtn = _activePreviewModal.querySelector('#ql-info-toggle');
  const filmstripBtn = _activePreviewModal.querySelector('#ql-filmstrip-toggle');

  if (titleEl) titleEl.textContent = _currentName;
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

  // Handle Standby Guard preview
  if (_currentAiMeta && _currentAiMeta.standbySafe) {
    if (imgTools) imgTools.style.display = 'none';
    if (infoBtn) infoBtn.style.display = 'none';
    if (filmstripBtn) filmstripBtn.style.display = 'none';

    setIconLabel(metaEl, '💤', t('ui.nvme_rag_cache_zero_disk', 'Search without waking drives'));
    const isPhoto = isImageFile(_currentName);
    const thumbHtml =
      isPhoto && _currentAiMeta.thumbnailUrl
        ? `<img src="${escapeHtml(_currentAiMeta.thumbnailUrl)}" class="quicklook-img qlv-box" alt="${escapeHtml(_currentName)}" />`
        : '';
    const excerptHtml = _currentAiMeta.excerpt
      ? `<pre class="quicklook-code qlv-size"><code>${escapeHtml(_currentAiMeta.excerpt)}</code></pre>`
      : '';
    bodyEl.innerHTML = `
      <div class="qlv-col">
        <div style="width:100%; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; padding:8px 12px; border-radius:8px; background:rgba(16,185,129,0.1); border:1px solid rgba(16,185,129,0.28); font-size:var(--kb-fs-xs); color:var(--lt-t-6ee7b7ff, #6ee7b7);">
          <span>💤 <strong>${t('ql.asleep_title', 'The disk is asleep:')}</strong> ${t('ql.asleep_msg', 'this preview comes from the fast drive, so the disks stay asleep.')}</span>
          <button type="button" class="btn-pill-toggle" id="btn-quicklook-wake-load" style="color: var(--kb-text-accent); border-color: rgba(79,216,196,0.4);">⚡ ${t('ql.wake_load', 'Wake the disk and load the whole file')}</button>
        </div>
        ${thumbHtml}
        ${excerptHtml}
        <div class="qlv-xs-muted-mono">${escapeHtml(_currentPath)}</div>
      </div>
    `;
    const wakeBtn = bodyEl.querySelector('#btn-quicklook-wake-load');
    if (wakeBtn) {
      wakeBtn.addEventListener('click', () => {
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

  try {
    const res = await api.get(`/api/fs/preview?path=${encodeURIComponent(_currentPath)}`, {
      signal: _previewAbortController.signal,
    });

    if (!res || res.status !== 'ok') {
      throw new Error(res?.detail || 'Failed to generate preview');
    }

    _currentMeta = res;
    labelCopyButton(copyKind(res, _currentName));
    const szStr = res.size !== undefined ? ` • ${formatSize(res.size)}` : '';

    if (res.type === 'image') {
      const dimStr = res.dimensions ? ` • ${res.dimensions}` : '';
      metaEl.textContent = `${t('ql.image', 'Image')}${szStr}${dimStr}`;

      if (imgTools) imgTools.style.display = 'flex';
      if (infoBtn) infoBtn.style.display = 'inline-flex';
      if (filmstripBtn && _gallery.length > 1) filmstripBtn.style.display = 'inline-flex';

      // A screen-sized copy loads fast on phones; 1:1 and deep zoom switch to the original
      renderImagePreview(bodyEl, displayImageUrl(_currentPath, screenMaxDim()), res);
      const shownImg = bodyEl.querySelector('#quicklook-img');
      if (shownImg) shownImg.dataset.original = originalImageUrl(_currentPath);
      preloadNeighbours();
      updateInspectorContent(res);
    } else {
      if (imgTools) imgTools.style.display = 'none';
      if (infoBtn) infoBtn.style.display = 'none';
      if (filmstripBtn) filmstripBtn.style.display = 'none';

      if (res.type === 'media') {
        await renderMedia(bodyEl, metaEl, res);
      } else if (res.type === 'pdf') {
        metaEl.textContent = `${t('ql.pdf', 'PDF document')}${szStr}`;
        const pdfUrl = `/api/fs/download?path=${encodeURIComponent(_currentPath)}`;
        bodyEl.innerHTML = `<iframe class="qlv-box-2" src="${pdfUrl}"></iframe>`;
      } else if (res.type === 'text') {
        const lines = res.lines_count || 1;
        metaEl.textContent = `${t('ql.lines', '{count, plural, one {# line} other {# lines}}', { count: lines })}${szStr}${res.truncated ? ` ${t('ql.first_64kb', '(first 64 KB)')}` : ''}`;
        if (/\.(md|markdown)$/i.test(_currentName || '')) {
          bodyEl.innerHTML = `<article class="quicklook-markdown">${renderMarkdown(res.content || '')}</article>`;
        } else {
          bodyEl.innerHTML = `<pre class="quicklook-code"><code>${escapeHtml(res.content || '')}</code></pre>`;
        }
      } else if (res.type === 'hex' && isArchiveName(_currentName)) {
        // an archive is no hex dump to read: say what it is and what to do with it (SET-28)
        metaEl.textContent = `${t('ql.archive_kind', 'Archive')}${szStr}`;
        bodyEl.innerHTML = `
          <div class="qlv-col-muted">
            <div class="qlv-fs36">🗜️</div>
            <span>${escapeHtml(t('ql.archive', 'A compressed archive. Choose Extract in the menu to unpack it, or download it.'))}</span>
          </div>
        `;
      } else if (res.type === 'hex') {
        metaEl.textContent = `${t('ql.hex', 'Binary file, first 1 KB')}${szStr}`;
        const dumpText = Array.isArray(res.hex_dump) ? res.hex_dump.join('\n') : '';
        bodyEl.innerHTML = `<pre class="quicklook-hex"><code>${escapeHtml(dumpText)}</code></pre>`;
      } else {
        metaEl.textContent = `${t('ql.binary', 'Binary file')}${szStr}`;
        addGalleryNav(bodyEl);
        bodyEl.innerHTML = `
          <div class="qlv-col-muted">
            <div class="qlv-fs36">📄</div>
            <span>${t('ql.none', 'There is no preview for this kind of file.')}</span>
          </div>
        `;
      }
    }
  } catch (err) {
    if (err.name === 'AbortError') return;
    metaEl.textContent = t('ui.preview_error', 'Preview error');
    bodyEl.innerHTML = `
      <div style="display:flex; flex-direction:column; align-items:center; gap:8px; color:var(--crit, #ff5c5c);">
        <div class="qlv-fs32">⚠️</div>
        <span class="qlv-xs-semi">${escapeHtml(err.message || 'Unable to preview file')}</span>
      </div>
    `;
  }
}

function preloadNeighbours() {
  if (_gallery.length < 2) return;
  for (const d of [1, -1]) {
    const item = _gallery[(_currentIndex + d + _gallery.length) % _gallery.length];
    if (item && isImageName(item.name)) {
      const pre = new Image();
      pre.decoding = 'async';
      pre.src = displayImageUrl(item.path, screenMaxDim());
    }
  }
}

function useOriginalImage(img) {
  if (img && img.dataset.original && !img.dataset.isOriginal) {
    img.dataset.isOriginal = '1';
    img.src = img.dataset.original;
    return true;
  }
  return false;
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

function renderImagePreview(bodyEl, imgUrl, meta) {
  const showNav = _gallery.length > 1;

  bodyEl.innerHTML = `
    ${showNav ? `<button type="button" class="quicklook-nav-btn quicklook-prev-btn" id="ql-nav-prev" title="${t('preview.prev', 'Previous (Left Arrow)')}" data-i18n-title="preview.prev" aria-label="${t('preview.prev', 'Previous (Left Arrow)')}" data-i18n-aria-label="preview.prev">${ICONS.prev}</button>` : ''}
    <div class="quicklook-viewport" id="quicklook-viewport">
      <img src="${imgUrl}" class="quicklook-img" id="quicklook-img" alt="${escapeHtml(_currentName)}" draggable="false" />
    </div>
    ${showNav ? `<button type="button" class="quicklook-nav-btn quicklook-next-btn" id="ql-nav-next" title="${t('preview.next', 'Next (Right Arrow)')}" data-i18n-title="preview.next" aria-label="${t('preview.next', 'Next (Right Arrow)')}" data-i18n-aria-label="preview.next">${ICONS.next}</button>` : ''}
    ${showNav ? `<div class="quicklook-filmstrip ${_isFilmstripOpen ? '' : 'collapsed'}" id="quicklook-filmstrip"></div>` : ''}
  `;

  const viewport = bodyEl.querySelector('#quicklook-viewport');
  const img = bodyEl.querySelector('#quicklook-img');

  if (img) {
    img.onload = () => {
      const w = img.naturalWidth;
      const h = img.naturalHeight;
      if (w && h) {
        if (!_currentMeta) _currentMeta = {};
        if (!_currentMeta.dimensions) {
          _currentMeta.dimensions = `${w} × ${h}`;
          const mp = Math.round((w * h) / 100000) / 10;
          if (mp > 0 && !_currentMeta.megapixels) _currentMeta.megapixels = `${mp} MP`;
          const metaEl = _activePreviewModal?.querySelector('#quicklook-meta');
          if (metaEl) {
            const szStr = _currentMeta.size !== undefined ? ` • ${formatSize(_currentMeta.size)}` : '';
            metaEl.textContent = `${t('ql.image', 'Image')}${szStr} • ${w} × ${h}`;
          }
          updateInspectorContent(_currentMeta);
        }
      }
    };
  }

  bodyEl.querySelector('#ql-nav-prev')?.addEventListener('click', (e) => {
    e.stopPropagation();
    navigateGallery(-1);
  });
  bodyEl.querySelector('#ql-nav-next')?.addEventListener('click', (e) => {
    e.stopPropagation();
    navigateGallery(1);
  });

  if (viewport && img) {
    bindPanZoomHandlers(viewport, img);
  }

  if (showNav) {
    renderFilmstrip(bodyEl.querySelector('#quicklook-filmstrip'));
  }
}

function bindPanZoomHandlers(viewport, img) {
  // Mouse Wheel Zoom centered at cursor
  viewport.addEventListener(
    'wheel',
    (e) => {
      e.preventDefault();
      const rect = viewport.getBoundingClientRect();
      const mouseX = e.clientX - (rect.left + rect.width / 2);
      const mouseY = e.clientY - (rect.top + rect.height / 2);

      const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
      const nextZoom = Math.min(10.0, Math.max(0.15, _zoom * factor));

      _panX = mouseX - (mouseX - _panX) * (nextZoom / _zoom);
      _panY = mouseY - (mouseY - _panY) * (nextZoom / _zoom);
      _zoom = nextZoom;

      applyTransform(img, viewport, false);
    },
    { passive: false }
  );

  // Touch: swipe for next/previous, pinch to zoom
  attachGestures(viewport, {
    get: () => ({ zoom: _zoom }),
    onSwipe: (dir) => navigateGallery(dir),
    onPinch: (z) => {
      _zoom = z;
      applyTransform(img, viewport, false);
    },
  });

  // Drag to pan
  viewport.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    if (e.target.closest('.quicklook-nav-btn') || e.target.closest('.quicklook-filmstrip')) return;
    if (!e.isPrimary || (e.pointerType !== 'mouse' && _zoom <= 1.05)) return; // a swipe or pinch, not a pan

    _isDragging = true;
    _dragStartX = e.clientX - _panX;
    _dragStartY = e.clientY - _panY;
    try {
      viewport.setPointerCapture(e.pointerId);
    } catch (_) {}
    viewport.style.cursor = 'grabbing';
  });

  viewport.addEventListener('pointermove', (e) => {
    if (!_isDragging) return;
    _panX = e.clientX - _dragStartX;
    _panY = e.clientY - _dragStartY;
    applyTransform(img, viewport, false);
  });

  const endDrag = (e) => {
    if (!_isDragging) return;
    _isDragging = false;
    try {
      viewport.releasePointerCapture(e.pointerId);
    } catch (_) {}
    viewport.style.cursor = _zoom > 1.02 ? 'grab' : 'default';
  };
  viewport.addEventListener('pointerup', endDrag);
  viewport.addEventListener('pointercancel', endDrag);

  // Double click / Double tap toggle
  viewport.addEventListener('dblclick', (e) => {
    if (e.target.closest('.quicklook-nav-btn') || e.target.closest('.quicklook-filmstrip')) return;
    if (_zoom <= 1.05) {
      _zoom = 2.0;
    } else {
      _zoom = 1.0;
      _panX = 0;
      _panY = 0;
    }
    applyTransform(img, viewport, true);
  });
}

function applyTransform(img, viewport, withTransition = false) {
  if (!img) return;
  img.style.transition = withTransition ? 'transform 0.22s cubic-bezier(0.2, 0, 0, 1)' : 'none';
  img.style.transform = `translate3d(${_panX}px, ${_panY}px, 0px) scale(${_zoom}) rotate(${_rotation}deg) scaleX(${_flipH ? -1 : 1})`;
  if (_zoom > 1.6) useOriginalImage(img); // full detail when zooming in

  const zoomPill = _activePreviewModal?.querySelector('#quicklook-zoom-pill');
  if (zoomPill) {
    zoomPill.textContent = Math.abs(_zoom - 1.0) < 0.03 ? t('preview.fit', 'Fit') : `${Math.round(_zoom * 100)}%`;
  }

  if (viewport) {
    viewport.style.cursor = _zoom > 1.02 ? (_isDragging ? 'grabbing' : 'grab') : 'default';
  }
}

function zoomIn() {
  const img = _activePreviewModal?.querySelector('#quicklook-img');
  const viewport = _activePreviewModal?.querySelector('#quicklook-viewport');
  _zoom = Math.min(10.0, _zoom * 1.25);
  applyTransform(img, viewport, true);
}

function zoomOut() {
  const img = _activePreviewModal?.querySelector('#quicklook-img');
  const viewport = _activePreviewModal?.querySelector('#quicklook-viewport');
  _zoom = Math.max(0.15, _zoom / 1.25);
  applyTransform(img, viewport, true);
}

function resetZoom() {
  const img = _activePreviewModal?.querySelector('#quicklook-img');
  const viewport = _activePreviewModal?.querySelector('#quicklook-viewport');
  _zoom = 1.0;
  _panX = 0;
  _panY = 0;
  applyTransform(img, viewport, true);
}

function toggleZoomFitActual() {
  if (Math.abs(_zoom - 1.0) < 0.05) {
    setActualSize();
  } else {
    resetZoom();
  }
}

function setActualSize() {
  const img = _activePreviewModal?.querySelector('#quicklook-img');
  const viewport = _activePreviewModal?.querySelector('#quicklook-viewport');
  if (useOriginalImage(img)) {
    img.addEventListener('load', () => setActualSize(), { once: true });
    return;
  }
  if (img && img.naturalWidth && img.clientWidth) {
    _zoom = img.naturalWidth / img.clientWidth;
  } else {
    _zoom = 1.0;
  }
  _panX = 0;
  _panY = 0;
  applyTransform(img, viewport, true);
}

function rotateCw() {
  const img = _activePreviewModal?.querySelector('#quicklook-img');
  const viewport = _activePreviewModal?.querySelector('#quicklook-viewport');
  _rotation = (_rotation + 90) % 360;
  applyTransform(img, viewport, true);
}

function rotateCcw() {
  const img = _activePreviewModal?.querySelector('#quicklook-img');
  const viewport = _activePreviewModal?.querySelector('#quicklook-viewport');
  _rotation = (_rotation + 270) % 360;
  applyTransform(img, viewport, true);
}

function flipH() {
  const img = _activePreviewModal?.querySelector('#quicklook-img');
  const viewport = _activePreviewModal?.querySelector('#quicklook-viewport');
  _flipH = !_flipH;
  applyTransform(img, viewport, true);
}

function toggleMaximize() {
  const modal = _activePreviewModal?.querySelector('#quicklook-modal-dialog');
  const maxBtn = _activePreviewModal?.querySelector('#ql-maximize-btn');
  if (!modal) return;
  _isMaximized = !_isMaximized;
  modal.classList.toggle('maximized', _isMaximized);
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
}

function toggleFilmstrip() {
  const filmstrip = _activePreviewModal?.querySelector('#quicklook-filmstrip');
  const stripBtn = _activePreviewModal?.querySelector('#ql-filmstrip-toggle');
  if (!filmstrip) return;
  _isFilmstripOpen = !_isFilmstripOpen;
  filmstrip.classList.toggle('collapsed', !_isFilmstripOpen);
  stripBtn?.classList.toggle('active', _isFilmstripOpen);
}

function renderFilmstrip(container) {
  if (!container || _gallery.length <= 1) return;

  container.innerHTML = _gallery
    .map((item, idx) => {
      const isCur = idx === _currentIndex;
      return `
        <div class="quicklook-thumb-item ${isCur ? 'active' : ''}" data-idx="${idx}" title="${escapeHtml(item.name)}">
          <img src="${thumbUrl(item.path)}" alt="${escapeHtml(item.name)}" loading="lazy" decoding="async" data-img-fallback="hide" />
        </div>
      `;
    })
    .join('');

  container.querySelectorAll('.quicklook-thumb-item').forEach((thumb) => {
    thumb.addEventListener('click', (e) => {
      e.stopPropagation();
      const idx = parseInt(thumb.getAttribute('data-idx'), 10);
      if (!isNaN(idx) && idx !== _currentIndex) {
        _currentIndex = idx;
        loadCurrentItem();
      }
    });
  });

  // Scroll active thumbnail into view
  const activeThumb = container.querySelector('.quicklook-thumb-item.active');
  if (activeThumb && typeof activeThumb.scrollIntoView === 'function') {
    activeThumb.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'center' });
  }
}

// Labels for the maker-settings rows the server sends in English
const MAKER_LABEL_KEYS = {
  'Film simulation': 'preview.mk_film_simulation',
  'Dynamic range': 'preview.mk_dynamic_range',
  Highlights: 'preview.mk_highlights',
  Shadows: 'preview.mk_shadows',
  Color: 'preview.mk_color',
  Sharpness: 'preview.mk_sharpness',
  Clarity: 'preview.mk_clarity',
  'Color Chrome effect': 'preview.mk_color_chrome',
  'Color Chrome FX Blue': 'preview.mk_color_chrome_blue',
  'Grain effect': 'preview.mk_grain',
  'White balance': 'preview.white_balance',
  'Shutter type': 'preview.mk_shutter_type',
  'Focus mode': 'preview.mk_focus_mode',
  'Frame count': 'preview.mk_frame_count',
};

/** The wall-clock time the photo was taken, plus its UTC offset when the camera stored one. */
function takenText(exif) {
  if (exif.taken_at) {
    const local = exif.taken_at.slice(0, 19); // keep the camera's clock, not the viewer's zone
    const when = formatDateTime(local, { dateStyle: 'medium', timeStyle: 'medium' }, '');
    if (when) return exif.utc_offset ? `${when} (UTC${exif.utc_offset.replace('-', '−')})` : when;
  }
  return exif.date_taken || '';
}

function inspectorRow(label, value, extra = '') {
  if (value === undefined || value === null || value === '') return '';
  return `<div class="quicklook-prop-row"><span class="quicklook-prop-label">${escapeHtml(label)}</span><span class="quicklook-prop-val">${escapeHtml(String(value))}${extra}</span></div>`;
}

function inspectorSection(title, body) {
  if (!body || !body.trim()) return '';
  return `<section class="quicklook-section"><div class="quicklook-section-title">${escapeHtml(title)}</div>${body}</section>`;
}

function exifTile(label, value, sub = '') {
  if (!value) return '';
  return `<div class="quicklook-exif-tile"><span class="quicklook-exif-label">${escapeHtml(label)}</span><span class="quicklook-exif-val">${escapeHtml(value)}</span>${sub ? `<span class="quicklook-exif-sub">${escapeHtml(sub)}</span>` : ''}</div>`;
}

function updateInspectorContent(meta) {
  const contentEl = _activePreviewModal?.querySelector('#quicklook-inspector-content');
  if (!contentEl) return;
  const exif = meta.exif || {};

  // Camera & lens
  const camera =
    exif.camera || exif.lens
      ? `<div class="quicklook-camera-card">
        <div class="quicklook-section-title">📷 ${escapeHtml(t('preview.camera', 'Camera & lens'))}</div>
        ${exif.camera ? `<div class="quicklook-camera-name">${escapeHtml(exif.camera)}</div>` : ''}
        ${exif.lens ? `<div class="quicklook-camera-lens">${escapeHtml(exif.lens)}</div>` : ''}
        ${exif.lens_spec && exif.lens_spec !== exif.lens ? `<div class="quicklook-camera-spec">${escapeHtml(exif.lens_spec)}</div>` : ''}
      </div>`
      : '';

  const makerHasWb = (exif.maker_settings?.rows || []).some((r) => r.label === 'White balance');

  // Exposure: the four numbers that define the shot, then how the camera got there
  const tiles = [
    exifTile(t('preview.shutter', 'Shutter'), exif.shutter_speed),
    exifTile(t('preview.aperture', 'Aperture'), exif.aperture),
    exifTile(t('preview.iso', 'ISO'), exif.iso ? exif.iso.replace(/^ISO\s*/, '') : ''),
    exifTile(
      t('preview.focal', 'Focal length'),
      exif.focal_length,
      exif.focal_length_35mm ? t('preview.equiv', '{value} full-frame', { value: exif.focal_length_35mm }) : ''
    ),
  ].join('');
  const exposure = inspectorSection(
    t('preview.exposure', 'Exposure'),
    (tiles ? `<div class="quicklook-exif-grid">${tiles}</div>` : '') +
      inspectorRow(t('preview.exposure_comp', 'Exposure comp.'), exif.exposure_bias) +
      inspectorRow(t('preview.mode', 'Mode'), exif.exposure_program) +
      inspectorRow(t('preview.metering', 'Metering'), exif.metering_mode) +
      inspectorRow(t('preview.flash', 'Flash'), exif.flash) +
      // Maker settings carry the white balance with its fine-tune; don't show it twice
      (makerHasWb ? '' : inspectorRow(t('preview.white_balance', 'White balance'), exif.white_balance)) +
      inspectorRow(t('preview.scene', 'Scene'), exif.scene_type) +
      inspectorRow(t('preview.subject_distance', 'Subject distance'), exif.subject_distance)
  );

  // In-camera settings (Fujifilm film simulation and friends)
  const maker =
    exif.maker_settings && Array.isArray(exif.maker_settings.rows)
      ? inspectorSection(
          exif.maker_settings.title === 'Fujifilm settings'
            ? t('preview.maker_fujifilm', 'Fujifilm settings')
            : exif.maker_settings.title,
          exif.maker_settings.rows
            .map((r) =>
              inspectorRow(MAKER_LABEL_KEYS[r.label] ? t(MAKER_LABEL_KEYS[r.label], r.label) : r.label, r.value)
            )
            .join('')
        )
      : '';

  // When and where
  const gps = exif.gps;
  let place = '';
  if (gps && Number.isFinite(gps.lat) && Number.isFinite(gps.lon)) {
    const coords = `${gps.lat.toFixed(5)}, ${gps.lon.toFixed(5)}`;
    const mapUrl = `https://www.openstreetmap.org/?mlat=${gps.lat}&mlon=${gps.lon}#map=16/${gps.lat}/${gps.lon}`;
    place =
      inspectorRow(t('preview.coordinates', 'Coordinates'), coords) +
      inspectorRow(t('preview.altitude', 'Altitude'), gps.altitude_m != null ? `${gps.altitude_m} m` : '') +
      inspectorRow(t('preview.direction', 'Facing'), gps.direction != null ? `${gps.direction}°` : '') +
      `<a class="quicklook-map-link" href="${escapeHtml(mapUrl)}" target="_blank" rel="noopener noreferrer">🗺️ ${escapeHtml(t('preview.open_map', 'Open in OpenStreetMap'))}</a>`;
  }
  const when = inspectorSection(
    t('preview.capture', 'Capture'),
    inspectorRow(t('preview.taken', 'Taken'), takenText(exif)) + place
  );

  // The file itself
  const format = [
    (meta.ext || '').toUpperCase().replace('.', ''),
    meta.bit_depth ? `${meta.bit_depth}-bit` : '',
    meta.color_mode || '',
  ]
    .filter(Boolean)
    .join(' · ');
  const stars = exif.rating ? '★'.repeat(exif.rating) + '☆'.repeat(5 - exif.rating) : '';
  const file = inspectorSection(
    t('preview.specs', 'File specifications'),
    inspectorRow(t('preview.dimensions', 'Dimensions'), meta.dimensions || '—') +
      inspectorRow(t('preview.resolution', 'Resolution'), meta.megapixels) +
      inspectorRow(t('preview.file_size', 'File size'), formatSize(meta.size || 0)) +
      inspectorRow(t('preview.format', 'Format'), format) +
      inspectorRow(t('preview.color_space', 'Color space'), meta.color_profile || exif.color_space) +
      inspectorRow(t('preview.orientation', 'Orientation'), exif.orientation) +
      inspectorRow(t('preview.rating', 'Rating'), stars)
  );

  // Who and what made it
  const author = inspectorSection(
    t('preview.author', 'Author & device'),
    inspectorRow(t('preview.artist', 'Artist'), exif.artist) +
      inspectorRow(t('preview.copyright', 'Copyright'), exif.copyright) +
      inspectorRow(t('preview.software', 'Software'), exif.software) +
      inspectorRow(t('preview.body_serial', 'Camera serial'), exif.body_serial) +
      inspectorRow(t('preview.lens_serial', 'Lens serial'), exif.lens_serial)
  );

  contentEl.innerHTML = `
    ${camera}
    ${exposure}
    ${maker}
    ${when}
    ${file}
    ${author}
    <section class="quicklook-section">
      <div class="quicklook-section-title">${escapeHtml(t('preview.file_path', 'File path'))}</div>
      <div class="quicklook-path-box">${escapeHtml(meta.path || '')}</div>
      <button type="button" class="btn-pill-toggle quicklook-copy-path" id="ql-copy-path-btn">📋 ${escapeHtml(t('preview.copy_path', 'Copy path'))}</button>
    </section>
  `;

  contentEl.querySelector('#ql-copy-path-btn')?.addEventListener('click', async () => {
    try {
      await copyText(meta.path || '');
      showToast(t('common.copied', 'Copied path to clipboard!'), 'success');
    } catch (_) {
      showToast(t('toast.failed_to_copy', 'Failed to copy'), 'error');
    }
  });
}

function navigateGallery(direction) {
  if (_gallery.length <= 1) return;
  _currentIndex = (_currentIndex + direction + _gallery.length) % _gallery.length;
  loadCurrentItem();
}

function triggerDownload() {
  if (!_currentPath) return;
  const a = document.createElement('a');
  a.href = `/api/fs/download?path=${encodeURIComponent(_currentPath)}`;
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

export async function triggerCopy() {
  if (!_currentPath) return;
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

  const isHeif = /\.(heic|heif|dng)$/i.test(_currentPath || ''); // shown as a server-made picture
  const imgUrl = isHeif
    ? `/api/fs/preview/image?path=${encodeURIComponent(_currentPath)}`
    : `/api/fs/download?path=${encodeURIComponent(_currentPath)}`;

  try {
    const resp = await fetch(imgUrl);
    const blob = await resp.blob();
    // Copy as PNG blob if supported
    if (typeof ClipboardItem !== 'undefined') {
      try {
        await navigator.clipboard.write([new ClipboardItem({ [blob.type]: blob })]);
        showToast(t('ql.copied_image', 'Picture copied.'), 'success');
        return;
      } catch (_) {}
    }
    await copyText(_currentPath);
    showToast(t('ql.copied_path', 'Path copied.'), 'info');
  } catch (_) {
    await copyText(_currentPath);
    showToast(t('ql.copied_path', 'Path copied.'), 'info');
  }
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
        openFilePreviewModal(path, name);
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

export function closeFilePreviewModal() {
  stopPlayer();
  if (_previewKeydownListener) {
    window.removeEventListener('keydown', _previewKeydownListener);
    _previewKeydownListener = null;
  }
  if (_previewAbortController) {
    _previewAbortController.abort();
    _previewAbortController = null;
  }
  if (_activePreviewModal) {
    _activePreviewModal.remove();
    _activePreviewModal = null;
  }
  // and any viewer left from an earlier open, whose own close button would otherwise do nothing
  document.querySelectorAll('.quicklook-modal-overlay').forEach((el) => el.remove());
}

function formatSize(bytes) {
  return formatBytes(bytes, { decimals: 2 });
}

window.openFilePreviewModal = openFilePreviewModal;
window.closeFilePreviewModal = closeFilePreviewModal;
