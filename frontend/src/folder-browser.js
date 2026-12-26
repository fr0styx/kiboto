import { KibotoEventBus } from './event-bus.js';
import './ui/primitives.js';
import { showToast } from './toast.js';
import { api, ApiError } from './api.js';
import { DockManager, bringToFront } from './components/dock.js';
import { makeDraggable } from './components/dock/window-drag.js';
import { trapFocus } from './utils.js';

import { applyTranslations, t } from './i18n.js';
let _fbDom = null;
let _openFbImpl = null;
let _fbClickBound = false;

export function ensureFolderBrowserDom() {
  if (document.getElementById('folder-browser-modal')) {
    initFolderBrowser();
    return Promise.resolve();
  }
  _fbDom ||= import('./windows/folder-browser.html?raw').then(
    ({ default: markup }) => markup,
    (err) => {
      _fbDom = null;
      throw err;
    }
  );
  return _fbDom.then((markup) => {
    if (!document.getElementById('folder-browser-modal')) {
      const slot = document.getElementById('folder-browser-slot');
      if (slot) slot.insertAdjacentHTML('beforebegin', markup);
      else document.body.insertAdjacentHTML('beforeend', markup);
      slot?.remove();
      applyTranslations(document.getElementById('folder-browser-modal') || document);
    }
    initFolderBrowser();
  });
}

export function openFolderBrowser(initialPath, onSelect = null) {
  if (document.getElementById('folder-browser-modal')) {
    initFolderBrowser();
    if (_openFbImpl) _openFbImpl(initialPath, onSelect);
    return;
  }
  ensureFolderBrowserDom()
    .then(() => {
      if (_openFbImpl) _openFbImpl(initialPath, onSelect);
    })
    .catch(() => {});
}

export function initFolderBrowser() {
  const existing = document.getElementById('folder-browser-modal');
  if (!existing || existing.dataset.kbFbBound) return;
  existing.dataset.kbFbBound = '1';
  const fbWin = existing.querySelector('.smart-modal-window');
  const fbHdr = existing.querySelector('.smart-modal-header');
  if (fbWin && makeDraggable) makeDraggable(fbWin, fbHdr, 'folder-browser');
  const $ = (id) => document.getElementById(id);
  // Folder Browser Modal Logic
  // the card-copy drawer's Browse button and folder field: the drawer is loaded later than this
  // page (drawer-dom.js), so they are looked up when used, never kept from now (#71)
  const copyDst = () => /** @type {HTMLInputElement | null} */ ($('btn-copy-dst'));
  const fbModal = $('folder-browser-modal');
  const fbCurrentPath = $('fb-current-path');
  const fbList = $('fb-list');
  const fbCancel = $('fb-cancel');
  const fbClose = $('fb-close');
  const fbSelect = $('fb-select');
  const fbCreateFolderBtn = $('fb-create-folder');
  const fbNewFolderName = /** @type {HTMLInputElement} */ ($('fb-new-folder-name'));

  // the server's main folder once Files has asked (/api/fs/roots); else the server's own default
  // (an empty path): /mnt/user is Unraid's and missing on Kiboto's own OS
  const home = () => String(/** @type {any} */ (window)._fmHome || '');
  let currentBrowsePath = '';
  let currentBrowseDirs = [];
  let browseRoots = [];

  // Only paths inside an allowed root (enforced server-side) are navigable.
  const isWithinRoots = (p) => {
    const norm = p.replace(/\/+$/, '') || '/';
    return browseRoots.some((r) => {
      const root = r.replace(/\/+$/, '') || '/';
      return norm === root || norm.startsWith(root + '/');
    });
  };
  let fbSortReverse = false;

  const fbSearchBar = /** @type {HTMLInputElement} */ ($('fb-search-bar'));
  const fbSortBtn = $('fb-sort-btn');

  if (fbSearchBar) fbSearchBar.addEventListener('input', renderBrowseList);
  if (fbSortBtn) {
    fbSortBtn.addEventListener('click', () => {
      fbSortReverse = !fbSortReverse;
      fbSortBtn.textContent = fbSortReverse ? 'Z-A' : 'A-Z';
      renderBrowseList();
    });
  }

  function renderBrowseBreadcrumbs(fullPath) {
    if (!fbCurrentPath) return;
    fbCurrentPath.innerHTML = '';
    const parts = fullPath.split('/').filter((p) => p.length > 0);
    let builtPath = '/';

    const rootLink = document.createElement('span');
    rootLink.textContent = '/';
    rootLink.style.padding = '2px 4px';
    rootLink.style.borderRadius = '4px';
    rootLink.style.color = 'var(--muted)';
    fbCurrentPath.appendChild(rootLink);

    parts.forEach((part, i) => {
      builtPath += part + '/';
      const p = builtPath;
      const span = document.createElement('span');
      span.textContent = part;
      span.style.padding = '2px 4px';
      span.style.borderRadius = '4px';
      if (isWithinRoots(p)) {
        span.style.cursor = 'pointer';
        span.onmouseover = () => (span.style.background = 'var(--kb-hover, rgba(255,255,255,0.1))');
        span.onmouseout = () => (span.style.background = 'transparent');
        span.onclick = () => loadBrowsePath(p);
      } else {
        span.style.color = 'var(--muted)';
      }

      fbCurrentPath.appendChild(span);

      if (i < parts.length - 1) {
        const sep = document.createElement('span');
        sep.textContent = '/';
        sep.style.color = 'var(--muted)';
        fbCurrentPath.appendChild(sep);
      }
    });
  }

  function renderBrowseList() {
    if (!fbList) return;
    fbList.innerHTML = '';
    const filterText = fbSearchBar ? fbSearchBar.value.toLowerCase() : '';
    let upDir = currentBrowseDirs.find((d) => d.name === '..');
    let otherDirs = currentBrowseDirs.filter((d) => d.name !== '..');

    if (filterText) {
      otherDirs = otherDirs.filter((d) => d.name.toLowerCase().includes(filterText));
    }
    if (fbSortReverse) {
      otherDirs.reverse();
    }

    let displayDirs = [];
    if (upDir && !filterText) displayDirs.push(upDir);
    displayDirs = displayDirs.concat(otherDirs);

    if (displayDirs.length === 0) {
      const none = document.createElement('div');
      none.style.cssText = 'padding: 10px 14px; color: var(--muted); font-size: var(--kb-fs-xs);';
      none.textContent = t('modal.fb_none', 'No folders found.');
      fbList.appendChild(none);
      return;
    }

    displayDirs.forEach((d) => {
      const div = document.createElement('div');
      div.style.padding = '10px 14px';
      div.style.borderBottom = '1px solid var(--kb-stroke-1, rgba(255,255,255,0.05))';
      div.style.cursor = 'pointer';
      div.style.display = 'flex';
      div.style.alignItems = 'center';
      div.style.gap = '10px';
      div.onmouseover = () => (div.style.background = 'var(--kb-hover, rgba(255,255,255,0.03))');
      div.onmouseout = () => (div.style.background = 'transparent');

      const icon = document.createElement('span');
      icon.textContent = d.name === '..' ? '⤴️' : '📁';
      icon.style.fontSize = '14px';
      icon.style.opacity = d.name === '..' ? '0.6' : '1';

      const text = document.createElement('span');
      text.textContent = d.name;
      text.style.fontSize = 'var(--kb-fs-xs)';
      text.style.color = d.name === '..' ? 'var(--muted)' : 'var(--role-n11, #fff)';

      div.appendChild(icon);
      div.appendChild(text);

      div.addEventListener('click', () => {
        if (fbSearchBar) fbSearchBar.value = '';
        loadBrowsePath(d.path);
      });
      fbList.appendChild(div);
    });
  }

  async function loadBrowsePath(targetPath, isFallback = false) {
    try {
      const res = await api.request(`/api/browse?path=${encodeURIComponent(targetPath || '')}`);
      if (res.ok) {
        const data = await res.json();
        if (Array.isArray(data.roots) && data.roots.length) browseRoots = data.roots;
        currentBrowsePath = data.current;
        currentBrowseDirs = data.dirs;
        renderBrowseBreadcrumbs(currentBrowsePath);
        renderBrowseList();
      } else if (!isFallback) {
        // Path missing or outside the allowed folders: fall back to the default root.
        loadBrowsePath('', true);
      } else {
        // in the reader's language, with what to do next (OS10-UI-17c)
        const err = await ApiError.from(res);
        showToast(t('toast.failed_to_load_folder', 'Failed to load folder: {error}', { error: err.message }), 'error');
      }
    } catch (e) {
      if (typeof showToast === 'function')
        showToast(t('toast.failed_to_load_folder', 'Failed to load folder: {error}', { error: String(e) }), 'error');
      else console.error(e);
    }
  }

  let customSelectCallback = null;
  let _unbindFbTrap = null;

  function openFbModal(initialPath, onSelect = null) {
    customSelectCallback = typeof onSelect === 'function' ? onSelect : null;
    loadBrowsePath(initialPath || home());
    if (fbModal) {
      fbModal.classList.remove('window-minimized');
      fbModal.style.removeProperty('display');
      fbModal.classList.add('open');
      if (DockManager) {
        DockManager.register('fb', fbModal, '#i-storage', 'Folder Browser');
        DockManager.forgetOnReload?.('fb'); // its caller waits for the answer: not reopened after a reload
      }
      const modalWin = fbModal.querySelector('.smart-modal-window') || fbModal;
      if (bringToFront) bringToFront(modalWin);
      if (_unbindFbTrap) {
        try {
          _unbindFbTrap();
        } catch (_) {}
        _unbindFbTrap = null;
      }
      _unbindFbTrap = trapFocus(modalWin, closeFbModal);
      const searchInput = fbModal.querySelector('#fb-search-bar');
      if (searchInput) setTimeout(() => searchInput.focus(), 60);
    }
  }

  _openFbImpl = openFbModal;

  function closeFbModal() {
    if (_unbindFbTrap) {
      try {
        _unbindFbTrap();
      } catch (_) {}
      _unbindFbTrap = null;
    }
    customSelectCallback = null;
    if (DockManager) DockManager.unregister('fb');
    if (fbModal) {
      fbModal.classList.remove('open');
      fbModal.classList.add('window-minimized');
      fbModal.style.setProperty('display', 'none', 'important');
    }
  }

  if (!_fbClickBound) {
    _fbClickBound = true;
    document.addEventListener('click', (e) => {
      const target = /** @type {HTMLElement | null} */ (e.target);
      if (!target?.closest?.('#btn-browse-dst')) return;
      e.preventDefault();
      const field = copyDst();
      openFolderBrowser(field && field.value ? field.value : home(), null);
    });
  }

  if (fbCancel) {
    fbCancel.addEventListener('click', closeFbModal);
    fbCancel.addEventListener('touchend', (e) => {
      e.preventDefault();
      closeFbModal();
    });
  }
  if (fbClose) {
    fbClose.addEventListener('click', closeFbModal);
    fbClose.addEventListener('touchend', (e) => {
      e.preventDefault();
      closeFbModal();
    });
  }
  if (fbModal) {
    fbModal.addEventListener('click', (e) => {
      if (e.target === fbModal) closeFbModal();
    });
  }
  const minBtn = document.getElementById('fb-min');
  if (minBtn) {
    const handleMin = (e) => {
      if (e && e.type === 'touchend') e.preventDefault();
      if (DockManager) DockManager.minimize('fb');
    };
    minBtn.addEventListener('click', handleMin);
    minBtn.addEventListener('touchend', handleMin);
  }

  if (fbSelect) {
    fbSelect.addEventListener('click', () => {
      const cb = customSelectCallback;
      const selected = currentBrowsePath;
      if (cb) {
        closeFbModal();
        try {
          cb(selected);
        } catch (err) {
          console.error(err);
        }
        // the folder is the caller's alone: 'folder_selected' is the card copy's destination, and
        // sending it here saved another dialog's folder there ("Button configuration saved")
        return;
      }
      const field = copyDst();
      if (field) {
        field.value = selected;
      }
      closeFbModal();
      KibotoEventBus.dispatchEvent(new CustomEvent('folder_selected', { detail: selected }));
    });
  }

  if (fbCreateFolderBtn && fbNewFolderName) {
    fbCreateFolderBtn.addEventListener('click', async () => {
      const folderName = fbNewFolderName.value.trim();
      if (!folderName) return;
      if (folderName.includes('/') || folderName.includes('..')) return;

      const newPath = currentBrowsePath + (currentBrowsePath.endsWith('/') ? '' : '/') + folderName;
      try {
        fbCreateFolderBtn.textContent = '...';
        const res = await api.request('/api/mkdir', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: { path: newPath },
        });
        if (res.ok) {
          fbNewFolderName.value = '';
          fbNewFolderName.placeholder = t('modal.fb_new_folder', 'New folder name…');
          loadBrowsePath(currentBrowsePath); // Reload current path to show the new folder in the list
        } else {
          const errData = await res.json().catch(() => ({}));
          fbNewFolderName.value = '';
          fbNewFolderName.placeholder = t('modal.fb_create_failed', 'Could not create the folder: {error}', {
            error: errData.detail || errData.error || res.status,
          });
        }
      } catch (e) {
        fbNewFolderName.value = '';
        fbNewFolderName.placeholder = t('ui.network_error', 'Network error');
      } finally {
        fbCreateFolderBtn.textContent = t('modal.fb_create', '+ Create');
      }
    });

    // allow enter key
    fbNewFolderName.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        fbCreateFolderBtn.click();
      }
    });
  }
}

window.openFolderBrowser = openFolderBrowser;
if (document.readyState === 'loading') {
  window.addEventListener('DOMContentLoaded', initFolderBrowser);
} else {
  initFolderBrowser();
}
