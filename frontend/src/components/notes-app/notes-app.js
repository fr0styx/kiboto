/**
 * Built-in native 3-pane Notes app (Wave 2 — canvas design revamp).
 * Hybrid system-disk SQLite store (`notes.db`, FTS5, zero HDD wakes) with strictly private
 * "Mine" notebooks, shared "Household" notebooks (kids read-only, guests excluded), interactive
 * Markdown checklists, tags, 20-version revision history, 30-day Recently Deleted, `.md` export,
 * and optional per-notebook `.md` folder mirroring.
 * Loaded lazily on first open (0 B first-load budget).
 */
import * as apiMod from '../../api.js';
const { api } = apiMod;
import { invalidateSwrPrefix, readSwr, writeSwr, isSwrSame, sanitizeNotesSwr } from '../../app-swr.js';
import { KibotoEventBus } from '../../event-bus.js';
import { setStateHooks, applyPendingAppState } from '../dock/app-state-registry.js';
import { formatDate, formatDateTime, formatNumber, formatTime, toDate } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { addLateIcons } from '../../icons/late-icons.js';
import { canOpen, currentUser } from '../../route-access.js';
import { SHORT_URL_SECS, signedUrl } from '../../signed-url.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import '../../styles/notes-lazy.css';
import { attachMasterDetail, attachMobileOverflowBar, isPhoneLayout } from '../../ui/mobile-primitives.js';
import * as lk from './notes-lock.js';

await loadTexts('notes');
addLateIcons();

export const WIN_ID = 'notes-window';
export const DOCK_ID = 'notes';
export const ICON = '#i-notes';

const AUTOSAVE_MS = 650;
const SEARCH_DEBOUNCE_MS = 220;
const PREVIEW_DEBOUNCE_MS = 100;
const SAFE_LINK_RE = /^https?:\/\//i;
const SAFE_NOTE_IMG_RE = /^\/api\/notes\/(?:images\/[a-f0-9]{16,32}|locked\/[a-zA-Z0-9_-]+\/images\/[a-f0-9]{16,32})$/i;
const LOCKED_NOTE_IMG_RE = /^\/api\/notes\/locked\/[a-zA-Z0-9_-]+\/images\/[a-f0-9]{16,32}$/i;
const NOTE_IMG_REF_IN_TEXT_RE =
  /\/api\/notes\/(?:images\/[a-f0-9]{16,32}|locked\/[a-zA-Z0-9_-]+\/images\/[a-f0-9]{16,32})/i;
const MAX_IMAGE_UPLOAD_BYTES = 10 * 1024 * 1024;
const IMAGE_EXT_RE = /\.(?:png|jpe?g|webp|gif|heic|heif|svg|svgz)$/i;
const SVG_EXT_RE = /\.svgz?$/i;
const CHECKLIST_LINE_RE = /^(\s*[-*+]\s+\[)([ xX])(\]\s*)(.*)$/;

const ICON_PATHS = {
  plus: 'M12 5v14M5 12h14',
  search: 'M11 4a7 7 0 1 0 0 14a7 7 0 1 0 0-14M21 21l-4.3-4.3',
  x: 'M18 6L6 18M6 6l12 12',
  check: 'M20 6L9 17l-5-5',
  pin: 'M12 17v5M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z',
  history: 'M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l3 2',
  folder: 'M3 6a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z',
  download: 'M12 3v12M7 10l5 5 5-5M5 21h14',
  trash: 'M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6',
  book: 'M4 19.5A2.5 2.5 0 0 1 6.5 17H20M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z',
  lock: 'M7 11V7a5 5 0 0 1 10 0v4M5 11h14a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-8a1 1 0 0 1 1-1z',
  users:
    'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 3a4 4 0 1 0 0 8a4 4 0 1 0 0-8M22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8',
  back: 'M19 12H5M12 19l-7-7 7-7',
  checklist: 'M9 11l3 3L22 4M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11',
  heading: 'M6 4v16M18 4v16M6 12h12',
  bold: 'M6 4h8a4 4 0 0 1 0 8H6zM6 12h9a4 4 0 0 1 0 8H6z',
  italic: 'M19 4h-9M14 20H5M15 4L9 20',
  code: 'M16 18l6-6-6-6M8 6l-6 6 6 6',
  link: 'M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1',
  sort: 'M3 6h18M7 12h10M11 18h2',
  note: 'M5 3h10l4 4v14H5zM9 9h6M9 13h6M9 17h3',
  copy: 'M9 9h10v10H9zM5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1',
  upload: 'M12 21V9M7 14l5-5 5 5M5 3h14',
  table: 'M3 5h18v14H3zM3 10h18M9 5v14M15 5v14',
  outline: 'M4 6h16M4 12h10M4 18h14',
  focus: 'M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5',
  template: 'M4 4h16v16H4zM4 9h16M9 9v11',
  diff: 'M9 6h6M12 3v6M9 18h6M4 12h16',
  more: 'M5 12h.01M12 12h.01M19 12h.01',
  image:
    'M4 5h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1zM8.5 10a1.5 1.5 0 1 0 0 .01M21 15l-5-5-6 6-2-2-5 5',
};

/**
 * Trusted crisp line icon (names only, never user data).
 * @param {keyof typeof ICON_PATHS} name
 * @param {string} [cls]
 */
function ntIcon(name, cls = '') {
  return raw(
    `<svg class="nt-svg${cls ? ` ${cls}` : ''}" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="${ICON_PATHS[name] || ''}"/></svg>`
  );
}

const dm = () => /** @type {any} */ (window).DockManager;
const appTitle = () => t('nt.title', 'Notes');
const isPhoneMode = () => isPhoneLayout();
/** @type {ReturnType<typeof attachMobileOverflowBar> | null} */
let _overflowBar = null;
/** @type {ReturnType<typeof attachMasterDetail> | null} */
let _masterDetail = null;

/** @type {any} */
let _overview = null;
/** @type {'all' | 'pinned' | 'notebook' | 'tag' | 'deleted'} */
let _navMode = 'all';
let _activeNotebookId = '';
let _activeTag = '';
let _search = '';
/** @type {'all' | 'pinned' | 'checklists'} */
let _listFilter = 'all';
/** @type {'updated' | 'title'} */
let _listSort = 'updated';
let _selectedId = '';
/** @type {'edit' | 'split' | 'preview'} */
let _viewMode = 'split';
/** @type {'none' | 'history' | 'mirror' | 'links'} */
let _drawer = 'none';
/** @type {'nav' | 'list' | 'detail'} */
let _phoneStep = 'list';
/** @type {any} */
let _draft = null;
let _dirty = false;
let _saving = false;
/** @type {Promise<boolean> | null} */
let _activeSavePromise = null;
let _justSaved = false;
let _saveQueued = false;
let _busy = false;
let _phoneDrawerFromList = false;
let _beforeUnloadBound = false;
let _errorMsg = '';
/** @type {any[]} */
let _revisions = [];
/** @type {any[]} */
let _deleted = [];
/** @type {{ mode: 'create' | 'rename', scope: 'personal' | 'household', notebookId: string, name: string } | null} */
let _nbForm = null;
/** @type {{ notebookId: string, enabled: boolean, folderPath: string } | null} */
let _mirrorForm = null;
/** @type {{ noteId: string, outgoing: any[], backlinks: any[] }} */
let _noteLinks = { noteId: '', outgoing: [], backlinks: [] };
/** @type {any[]} */
let _templates = [];
let _tplOpen = false;
let _tplLoaded = false;
/** @type {{ name: string, scope: 'personal' | 'household' } | null} */
let _saveTplForm = null;
/** @type {number | null} */
let _revDiffId = null;
/** @type {any} */
let _revDiff = null;
let _revDiffLoading = false;
/** @type {{ start: number, end: number, query: string, items: { id: string, title: string, scope: string }[], activeIndex: number } | null} */
let _wikiAc = null;
let _outlineOpen = false;
let _focusMode = false;
let _importTargetNbId = '';
let _overviewSeq = 0;
let _panelSeq = 0;
let _bodyLoadingId = '';
let _bodyLoadFailedId = '';
/** @type {Map<string, string>} */
const _noteBodies = new Map();
/** @type {Map<string, Promise<{ ok: boolean, body?: string, etag?: string, error?: any }>>} */
const _inflightBodies = new Map();
/** @type {Map<string, string>} locked image API URL -> revoked-on-lock Object URL */
const _lockedBlobUrls = new Map();
/** @type {Map<string, Promise<string>>} */
const _lockedBlobInflight = new Map();
let _lockedHydrateSeq = 0;
/** @type {any[]} */
let _noteAssets = [];
let _noteAssetsId = '';
let _noteAssetsSeq = 0;
/** @type {{ src: string, alt: string, locked: boolean } | null} */
let _lightbox = null;
let _uploadingImages = 0;

function requestPageHeaders() {
  try {
    const fn = /** @type {any} */ (apiMod).pageHeaders;
    return typeof fn === 'function' ? fn() : {};
  } catch {
    return {};
  }
}

function revokeLockedImageUrls() {
  _lockedHydrateSeq += 1;
  _lockedBlobInflight.clear();
  for (const blobUrl of _lockedBlobUrls.values()) {
    try {
      URL.revokeObjectURL(blobUrl);
    } catch {
      /* ignore */
    }
  }
  _lockedBlobUrls.clear();
  const win = document.getElementById(WIN_ID);
  if (win) {
    for (const img of win.querySelectorAll('img[data-nt-locked-img]')) {
      img.removeAttribute('src');
    }
  }
  if (_lightbox?.locked) {
    _lightbox = null;
    renderLightbox();
  }
}

/** @param {string} rawUrl @param {number} seq @param {string} draftId */
function fetchLockedImageBlobUrl(rawUrl, seq, draftId) {
  const cached = _lockedBlobUrls.get(rawUrl);
  if (cached) return Promise.resolve(cached);
  const inflight = _lockedBlobInflight.get(rawUrl);
  if (inflight) return inflight;
  const p = (async () => {
    try {
      const res = await fetch(rawUrl, {
        credentials: 'same-origin',
        headers: requestPageHeaders(),
      });
      if (!res.ok) return '';
      const blob = await res.blob();
      if (seq !== _lockedHydrateSeq || !isOpen() || !_draft || _draft.id !== draftId) {
        return '';
      }
      const objUrl = URL.createObjectURL(blob);
      _lockedBlobUrls.set(rawUrl, objUrl);
      return objUrl;
    } catch {
      return '';
    } finally {
      _lockedBlobInflight.delete(rawUrl);
    }
  })();
  _lockedBlobInflight.set(rawUrl, p);
  return p;
}

/** @param {Element | null} [root] */
function hydrateLockedImages(root = null) {
  const container = root || document.getElementById('nt-detail-pane');
  if (!container || !_draft) return;
  const imgs = Array.from(container.querySelectorAll('img[data-nt-locked-img]'));
  if (!imgs.length) return;
  const seq = _lockedHydrateSeq;
  const draftId = _draft.id;
  for (const el of imgs) {
    const img = /** @type {HTMLImageElement} */ (el);
    const rawUrl = img.getAttribute('data-nt-locked-img') || '';
    if (!LOCKED_NOTE_IMG_RE.test(rawUrl)) continue;
    const cached = _lockedBlobUrls.get(rawUrl);
    if (cached) {
      if (img.src !== cached) img.src = cached;
      continue;
    }
    void fetchLockedImageBlobUrl(rawUrl, seq, draftId).then((objUrl) => {
      if (!objUrl || seq !== _lockedHydrateSeq || !isOpen() || !_draft || _draft.id !== draftId) return;
      const win = document.getElementById(WIN_ID);
      if (!win) return;
      for (const node of win.querySelectorAll('img[data-nt-locked-img]')) {
        if (node.getAttribute('data-nt-locked-img') === rawUrl) {
          /** @type {HTMLImageElement} */ (node).src = objUrl;
        }
      }
    });
  }
}

function rememberNoteBody(note) {
  if (!note || note.locked || typeof note.body !== 'string' || !note.id) return;
  const key = `${note.id}:${note.etag || ''}`;
  if (_noteBodies.size >= 200) {
    const oldest = _noteBodies.keys().next().value;
    if (oldest !== undefined) _noteBodies.delete(oldest);
  }
  _noteBodies.set(key, note.body);
}

/** Returns true if a summary note needs an async GET /api/notes/{id} to load its Markdown body. */
function hydrateCachedBody(note) {
  if (!note || note.locked || !note.id) return false;
  if (typeof note.body === 'string') {
    rememberNoteBody(note);
    return false;
  }
  const cacheKey = `${note.id}:${note.etag || ''}`;
  if (_noteBodies.has(cacheKey)) {
    note.body = _noteBodies.get(cacheKey) || '';
    return false;
  }
  return true;
}

/**
 * Ensures a summary note from `/api/notes/overview` has its full Markdown `body` before editing/previewing.
 * Deduplicates concurrent fetches for the same `note.id` so overlapping refreshes never drop the body,
 * and returns `{ ok, stale }` so callers never populate an editable empty draft on failure.
 */
async function ensureNoteBody(note) {
  if (!note || note.locked || !note.id) return { ok: true, stale: false };
  if (!hydrateCachedBody(note)) return { ok: true, stale: false };
  const noteId = String(note.id);
  let req = _inflightBodies.get(noteId);
  if (!req) {
    req = (async () => {
      try {
        const res = await api.get(`/api/notes/${encodeURIComponent(noteId)}`);
        const full = res?.note;
        if (full && typeof full.body === 'string') {
          return { ok: true, body: full.body, etag: full.etag || '' };
        }
        return { ok: false, error: new Error('Missing note body') };
      } catch (error) {
        return { ok: false, error };
      }
    })();
    _inflightBodies.set(noteId, req);
    const clear = () => {
      if (_inflightBodies.get(noteId) === req) _inflightBodies.delete(noteId);
    };
    req.then(clear, clear);
  }
  const result = await req;
  if (!isOpen()) return { ok: false, stale: true };
  if (result.ok && typeof result.body === 'string') {
    note.body = result.body;
    if (result.etag) note.etag = result.etag;
    rememberNoteBody(note);
    const currentInList = notesList().find((n) => n.id === noteId);
    if (currentInList && currentInList !== note) {
      currentInList.body = result.body;
      if (result.etag) currentInList.etag = result.etag;
    }
    return { ok: true, stale: _selectedId !== noteId };
  }
  return { ok: false, stale: _selectedId !== noteId, error: result.error };
}
/** @type {ReturnType<typeof setTimeout> | null} */
let _saveTimer = null;
/** @type {ReturnType<typeof setTimeout> | null} */
let _searchTimer = null;
/** @type {ReturnType<typeof setTimeout> | null} */
let _previewTimer = null;

function isOpen() {
  return Boolean(document.getElementById(WIN_ID));
}

/** @param {BeforeUnloadEvent} e */
function onNotesBeforeUnload(e) {
  if (_dirty && _draft && _draft.can_edit) {
    e.preventDefault();
    e.returnValue = '';
  }
}

function bindBeforeUnload() {
  if (_beforeUnloadBound) return;
  window.addEventListener('beforeunload', onNotesBeforeUnload);
  _beforeUnloadBound = true;
}

function unbindBeforeUnload() {
  if (!_beforeUnloadBound) return;
  window.removeEventListener('beforeunload', onNotesBeforeUnload);
  _beforeUnloadBound = false;
}

function wipeLockedOnSessionLock() {
  lk.reset();
  revokeLockedImageUrls();
  if (_draft?.locked) {
    _noteAssets = [];
    _noteAssetsId = '';
    _noteAssetsSeq += 1;
    clearTimers();
    _draft = null;
    _dirty = false;
    _justSaved = false;
    _saveQueued = false;
    const titleEl = /** @type {HTMLInputElement | null} */ (document.getElementById('nt-title-input'));
    if (titleEl) titleEl.value = '';
    const bodyEl = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('nt-body-input'));
    if (bodyEl) bodyEl.value = '';
    const prevEl = document.getElementById('nt-preview-pane');
    if (prevEl) prevEl.innerHTML = '';
  }
  if (_overview && Array.isArray(_overview.notes)) {
    _overview.notes = _overview.notes.filter((n) => !n?.locked);
  }
  if (isOpen()) renderAll();
}

KibotoEventBus.on('auth:locked', wipeLockedOnSessionLock);
KibotoEventBus.on('auth:session-locked', wipeLockedOnSessionLock);
KibotoEventBus.on('auth:logout', () => closeNotesApp({ skipFlush: true }));

function clearTimers() {
  if (_saveTimer) {
    clearTimeout(_saveTimer);
    _saveTimer = null;
  }
  if (_searchTimer) {
    clearTimeout(_searchTimer);
    _searchTimer = null;
  }
  if (_previewTimer) {
    clearTimeout(_previewTimer);
    _previewTimer = null;
  }
}

function isPhoneShell() {
  return Boolean(document.body?.classList?.contains('phone-shell'));
}

function clearPhoneHeader() {
  /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(WIN_ID);
}

function openNotebooksSheet() {
  const nbs = notebooksList();
  const items = [
    {
      id: 'nt-all',
      label: t('nt.all_notes', 'All notes'),
      iconHref: '#i-notes',
      onClick: () => {
        _navMode = 'all';
        _activeNotebookId = '';
        _activeTag = '';
        setPhoneStep('list');
        void loadOverview();
      },
    },
    {
      id: 'nt-pinned',
      label: t('nt.pinned', 'Pinned'),
      iconHref: '#i-notes',
      onClick: () => {
        _navMode = 'pinned';
        _activeNotebookId = '';
        _activeTag = '';
        setPhoneStep('list');
        void loadOverview();
      },
    },
  ];
  for (const nb of nbs) {
    items.push({
      id: `nt-nb-${nb.id}`,
      label: nb.name,
      subtitle: nb.locked
        ? t('ntl.state_locked', 'Locked')
        : nb.scope === 'household'
          ? t('nt.household', 'Household')
          : t('nt.my_notes', 'Mine'),
      iconHref: nb.locked ? '#i-key' : '#i-notes',
      onClick: () => {
        _navMode = 'notebook';
        _activeNotebookId = String(nb.id);
        _activeTag = '';
        setPhoneStep('list');
        void loadOverview();
      },
    });
  }
  items.push(
    {
      id: 'nt-manage-nav',
      label: t('nt.notebooks_nav', 'Notebooks'),
      subtitle: t('nt.tags', 'Tags'),
      iconHref: '#i-sliders',
      onClick: () => setPhoneStep('nav'),
    },
    {
      id: 'nt-deleted',
      label: t('nt.recently_deleted', 'Recently deleted'),
      iconHref: '#i-trash',
      onClick: () => {
        _navMode = 'deleted';
        _activeNotebookId = '';
        _activeTag = '';
        setPhoneStep('list');
        void loadDeleted();
      },
    }
  );
  void import('../../mobile-sheet.js').then(({ openMobileSheet }) => {
    openMobileSheet({ title: t('nt.notebooks_nav', 'Notebooks'), items });
  });
}

function openNoteMoreSheet() {
  if (!_draft) return;
  const canEdit = Boolean(_draft.can_edit);
  const canCreate = Boolean(targetCreateNotebook());
  const lockedNote = Boolean(_draft.locked);
  /** @param {string} act */
  const clickToolbarAct = (act) => {
    const win = document.getElementById(WIN_ID);
    /** @type {HTMLElement | null} */ (win?.querySelector(`[data-nt-act="${act}"]`))?.click();
  };
  const items = [
    {
      id: 'nt-outline',
      label: t('nt.outline', 'Outline'),
      iconHref: '#i-notes',
      onClick: () => {
        _outlineOpen = !_outlineOpen;
        renderDetail();
      },
    },
  ];
  if (!lockedNote) {
    items.push(
      {
        id: 'nt-links',
        label: t('nt.links_title', 'Links & Backlinks'),
        iconHref: '#i-globe',
        onClick: () => clickToolbarAct('toggle-links'),
      },
      {
        id: 'nt-history',
        label: t('nt.history', 'Revision history'),
        iconHref: '#i-clock',
        onClick: () => clickToolbarAct('toggle-history'),
      }
    );
  }
  items.push({
    id: 'nt-focus',
    label: _focusMode ? t('nt.focus_exit', 'Exit focus (Esc)') : t('nt.focus_mode', 'Focus'),
    iconHref: '#i-screen',
    onClick: () => {
      _focusMode = !_focusMode;
      syncChromeFromState();
      syncPhoneHeader();
    },
  });
  if (!lockedNote && canCreate) {
    items.push({
      id: 'nt-duplicate',
      label: t('nt.duplicate', 'Duplicate'),
      iconHref: '#i-notes',
      onClick: () => clickToolbarAct('duplicate-note'),
    });
  }
  items.push({
    id: 'nt-export-md',
    label: t('nt.export_md', 'Export as .md'),
    iconHref: '/zi-sprite.svg#zi-download',
    onClick: () => clickToolbarAct('export-md'),
  });
  if (!lockedNote) {
    items.push({
      id: 'nt-save-tpl',
      label: t('nt.tpl_save', 'Save as template'),
      iconHref: '#i-notes',
      onClick: () => clickToolbarAct('open-save-tpl'),
    });
    if (canEdit) {
      items.push({
        id: 'nt-mirror',
        label: t('nt.mirror_settings', 'Markdown folder mirror'),
        iconHref: '/zi-sprite.svg#zi-folder',
        onClick: () => clickToolbarAct('open-note-mirror'),
      });
      if (canOpen('docs', currentUser())) {
        items.push({
          id: 'nt-export-docs',
          label: t('nt.export_to_docs', 'Export to Docs'),
          iconHref: '#i-notes',
          onClick: () => clickToolbarAct('export-to-docs'),
        });
      }
    }
  }
  if (canEdit) {
    items.push({
      id: 'nt-pin',
      label: _draft.pinned ? t('nt.unpin', 'Unpin') : t('nt.pin', 'Pin'),
      iconHref: '#i-notes',
      onClick: () => void togglePinCurrent(),
    });
    const nb = activeNotebook();
    if (nb && nb.scope === 'personal') {
      items.push({
        id: 'nt-lock',
        label: nb.locked ? t('ntl.lock_now', 'Lock now') : t('ntl.lock_go', 'Lock notebook'),
        iconHref: '#i-key',
        onClick: () => {
          if (nb.locked) {
            void lk.handleAction('ntl-lock-now', lockCtx());
          } else {
            _drawer = 'none';
            _phoneDrawerFromList = false;
            setPhoneStep('detail');
            void lk.handleAction('ntl-start-lock', lockCtx());
          }
        },
      });
    }
    items.push({
      id: 'nt-delete',
      label: t('nt.delete', 'Delete'),
      iconHref: '#i-trash',
      destructive: true,
      onClick: () => void deleteCurrentNote(),
    });
  }
  void import('../../mobile-sheet.js').then(({ openMobileSheet }) => {
    openMobileSheet({ title: _draft?.title || t('nt.untitled', 'Untitled note'), items });
  });
}

const MORE_ICON_HTML =
  '<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>';
const CHECK_SQUARE_ICON_HTML =
  '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="4"/><path d="m9 12 2 2 4-4"/></svg>';

function syncPhoneHeader() {
  const ps = /** @type {any} */ (globalThis).kibotoPhoneShell;
  const win = document.getElementById(WIN_ID);
  if (!ps?.setHeader || !isPhoneShell() || !win || !win.classList.contains('open')) return;
  if (_drawer !== 'none' || _focusMode) {
    ps.setHeader({
      pageId: WIN_ID,
      title:
        _drawer === 'history'
          ? t('nt.history', 'Revision history')
          : _drawer === 'links'
            ? t('nt.links_title', 'Links & Backlinks')
            : _draft?.title || appTitle(),
      onBack: () => /** @type {any} */ (win).pageBack?.(),
      actions: [],
    });
    return;
  }
  if (_phoneStep === 'detail' && _draft) {
    ps.setHeader({
      pageId: WIN_ID,
      title: _draft.title || t('nt.untitled', 'Untitled note'),
      onBack: () => /** @type {any} */ (win).pageBack?.(),
      actions: [
        {
          id: 'nt-more',
          iconHtml: MORE_ICON_HTML,
          ariaLabel: t('nt.more_actions', 'More actions'),
          onClick: () => openNoteMoreSheet(),
        },
      ],
    });
    return;
  }
  const canCreate = Boolean(targetCreateNotebook());
  const actions = [
    {
      id: 'nt-notebooks',
      iconHref: '#i-notes',
      ariaLabel: t('nt.notebooks_nav', 'Notebooks'),
      onClick: () => openNotebooksSheet(),
    },
  ];
  if (canCreate && _navMode !== 'deleted') {
    actions.push({
      id: 'nt-new',
      iconHref: '#i-plus',
      ariaLabel: t('nt.new_note', 'New note'),
      onClick: () => void createNewNote(),
    });
  }
  ps.setHeader({
    pageId: WIN_ID,
    title: currentSectionLabel(),
    onTitleClick: () => openNotebooksSheet(),
    titleAriaLabel: t('nt.notebooks_nav', 'Notebooks'),
    onBack: _phoneStep === 'nav' ? () => setPhoneStep('list') : null,
    actions,
  });
}

/** @param {'nav' | 'list' | 'detail'} step */
function setPhoneStep(step) {
  _phoneStep = step;
  const shell = document.getElementById('nt-shell');
  if (shell) shell.dataset.ntStep = step;
  if (_masterDetail) {
    _masterDetail.setPane(step === 'detail' ? 'detail' : 'list', {
      title: step === 'detail' ? _draft?.title || t('nt.untitled', 'Untitled note') : '',
    });
  }
  syncPhoneHeader();
}

function escText(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * Formats a note's updated timestamp into a calm human relative label ("Today 09:13", "Yesterday 18:40", or short date).
 * @param {number | string | Date} value
 */
function formatNoteDate(value) {
  const d = toDate(value);
  if (!d || Number.isNaN(d.getTime())) return '--';
  const now = new Date();
  const sameDay = (a, b) =>
    a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
  if (sameDay(d, now)) {
    return t('nt.today_at', 'Today {time}', { time: formatTime(d) });
  }
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  if (sameDay(d, yesterday)) {
    return t('nt.yesterday_at', 'Yesterday {time}', { time: formatTime(d) });
  }
  return formatDate(d);
}

function normWikiTitle(value) {
  return String(value || '')
    .trim()
    .replace(/\s+/g, ' ')
    .toLowerCase();
}

function unescBasic(value) {
  return String(value || '')
    .replace(/&#39;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&gt;/g, '>')
    .replace(/&lt;/g, '<')
    .replace(/&amp;/g, '&');
}

function linkTargetsList() {
  if (Array.isArray(_overview?.link_targets)) return _overview.link_targets;
  return notesList()
    .filter((n) => String(n.title || '').trim())
    .map((n) => ({ id: n.id, title: n.title, scope: n.scope }));
}

/**
 * Escapes raw search snippet text first, then turns non-HTML \x02/\x03 sentinels into <mark class="nt-hl">.
 * @param {string} snippet
 */
/**
 * A note's preview line as plain words: a Markdown table's pipes and --- rows, ** and ` marks and link targets left out.
 * @param {string} text
 */
export function plainExcerpt(text) {
  return (
    String(text || '')
      // a wiki link shows its own words (the alias when it has one) before table pipes are taken out
      .replace(/\[\[([^\]|]*)(?:\|([^\]]*))?\]\]/g, (_m, target, alias) => alias || target)
      .split('|')
      .filter((cell) => !/^\s*:?-{2,}:?\s*$/.test(cell))
      .join(' ')
      .replace(/\*\*|__|`/g, '')
      .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
      .replace(/\s{2,}/g, ' ')
      .trim()
  );
}

export function renderHighlightedSnippet(snippet) {
  const escaped = escText(snippet || '');
  return escaped.replace(/\u0002([\s\S]*?)\u0003/g, '<mark class="nt-hl">$1</mark>').replace(/[\u0002\u0003]/g, '');
}

/**
 * Computes CJK-aware word/char/reading-time stats, checklist totals, and heading outline outside code fences.
 * @param {string} body
 */
export function computeWritingStats(body) {
  const text = String(body || '').replace(/\r\n?/g, '\n');
  const chars = text.length;
  const cjkMatches = text.match(/[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]/g);
  const cjkCount = cjkMatches ? cjkMatches.length : 0;
  const nonCjk = text.replace(/[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]/g, ' ').trim();
  const latinCount = nonCjk ? nonCjk.split(/\s+/).filter(Boolean).length : 0;
  const words = cjkCount + latinCount;
  const mins = words > 0 ? Math.max(1, Math.ceil(words / 200)) : 0;

  let done = 0;
  let total = 0;
  /** @type {{ idx: number, level: number, text: string }[]} */
  const headings = [];
  let inFence = false;
  const lines = text.split('\n');
  lines.forEach((line, idx) => {
    if (/^\s*```/.test(line)) {
      inFence = !inFence;
      return;
    }
    if (inFence) return;
    const cl = CHECKLIST_LINE_RE.exec(line);
    if (cl) {
      total += 1;
      if (cl[2].toLowerCase() === 'x') done += 1;
      return;
    }
    const h = /^(#{1,4})\s+(.+)$/.exec(line);
    if (h) {
      headings.push({ idx, level: h[1].length, text: h[2].trim() });
    }
  });
  return { words, chars, mins, done, total, headings };
}

function resolveWikiTarget(rawTarget, targets, preferScope) {
  const norm = normWikiTitle(rawTarget);
  if (!norm) return null;
  let found = null;
  for (const item of targets) {
    if (normWikiTitle(item.title) === norm) {
      if (!found || (preferScope && item.scope === preferScope && found.scope !== preferScope)) {
        found = item;
      }
    }
  }
  return found;
}

/**
 * @param {string} text
 * @param {{ editable?: boolean, targets?: { id: string, title: string, scope?: string }[], preferScope?: string }} [opts]
 */
function renderInlineMarkdown(text, opts = {}) {
  const editable = Boolean(opts.editable);
  const targets = Array.isArray(opts.targets) ? opts.targets : [];
  const preferScope = opts.preferScope || '';
  /** @type {string[]} */
  const slots = [];
  const stash = (markup) => {
    const idx = slots.push(markup) - 1;
    return `\u0000NTMK${idx}\u0000`;
  };
  let out = escText(text);
  out = out.replace(/`([^`]+)`/g, (_m, code) => stash(`<code>${code}</code>`));
  out = out.replace(/\[\[([^[\]|\n]{1,240})(?:\|([^[\]\n]{0,240}))?\]\]/g, (_m, targetEsc, aliasEsc) => {
    const rawTarget = unescBasic(targetEsc).trim();
    if (!rawTarget) return _m;
    const labelEsc = aliasEsc && aliasEsc.trim() ? aliasEsc.trim() : targetEsc.trim();
    const hit = resolveWikiTarget(rawTarget, targets, preferScope);
    if (hit) {
      const tip = escText(t('nt.wiki_open', 'Open {title}', { title: hit.title }));
      return stash(
        `<button type="button" class="nt-wikilink is-resolved" data-nt-wiki-id="${escText(hit.id)}" title="${tip}">${labelEsc}</button>`
      );
    }
    if (editable) {
      const tip = escText(t('nt.wiki_create', 'Create note “{title}”', { title: rawTarget }));
      return stash(
        `<button type="button" class="nt-wikilink is-missing" data-nt-wiki-create="${escText(rawTarget)}" title="${tip}">${labelEsc}</button>`
      );
    }
    const roTip = escText(t('nt.wiki_readonly', 'Note does not exist (read-only)'));
    return stash(`<button type="button" class="nt-wikilink is-missing" disabled title="${roTip}">${labelEsc}</button>`);
  });
  out = out.replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (_m, alt, url) => {
    const rawUrl = String(url || '').replace(/&amp;/g, '&');
    if (SAFE_NOTE_IMG_RE.test(rawUrl)) {
      if (LOCKED_NOTE_IMG_RE.test(rawUrl)) {
        return stash(
          `<img class="nt-md-img nt-md-img-locked" data-nt-locked-img="${escText(rawUrl)}" data-nt-lightbox="1" alt="${alt}" loading="lazy" decoding="async" />`
        );
      }
      return stash(
        `<img class="nt-md-img" src="${escText(signedUrl(rawUrl))}" data-nt-lightbox="1" alt="${alt}" loading="lazy" decoding="async" referrerpolicy="no-referrer" />`
      );
    }
    if (!SAFE_LINK_RE.test(rawUrl)) return alt;
    return stash(
      `<img class="nt-md-img" src="${escText(rawUrl)}" alt="${alt}" data-nt-lightbox="1" loading="lazy" decoding="async" referrerpolicy="no-referrer" />`
    );
  });
  out = out.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_m, label, url) => {
    const rawUrl = String(url || '').replace(/&amp;/g, '&');
    if (!SAFE_LINK_RE.test(rawUrl)) return label;
    return stash(`<a href="${escText(rawUrl)}" target="_blank" rel="noopener noreferrer">${label}</a>`);
  });
  out = out.replace(/(^|[\s(])#([\p{L}\p{N}][\p{L}\p{N}_-]{0,39})(?![\p{L}\p{N}_/-])/gu, (_m, lead, tg) => {
    const lower = String(tg).toLowerCase();
    const tip = escText(t('nt.filter_by_tag', 'Filter by #{tag}', { tag: lower }));
    return `${lead}${stash(`<button type="button" class="nt-inline-tag" data-nt-tag="${escText(lower)}" title="${tip}">#${tg}</button>`)}`;
  });
  out = out.replace(/\*\*\*([^*]+)\*\*\*/g, '<strong><em>$1</em></strong>');
  out = out.replace(/(^|[\s(])___([^_\s][^_]*?[^_\s]|[^_\s])___(?=$|[\s).,!?:;])/g, '$1<strong><em>$2</em></strong>');
  out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  out = out.replace(/(^|[\s(])__([^_\s][^_]*?[^_\s]|[^_\s])__(?=$|[\s).,!?:;])/g, '$1<strong>$2</strong>');
  out = out.replace(/\*([^*]+)\*/g, '<em>$1</em>');
  out = out.replace(/(^|[\s(])_([^_\s][^_]*?[^_\s]|[^_\s])_(?=$|[\s).,!?:;])/g, '$1<em>$2</em>');
  out = out.replace(/~~([^~]+)~~/g, '<del>$1</del>');
  for (let pass = 0; pass < 4 && /\u0000NTMK\d+\u0000/.test(out); pass += 1) {
    out = out.replace(/\u0000NTMK(\d+)\u0000/g, (_m, i) => slots[Number(i)] || '');
  }
  return out;
}

const TABLE_SEP_RE = /^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$/;

function splitTableRow(line) {
  let trimmed = String(line || '').trim();
  if (trimmed.startsWith('|')) trimmed = trimmed.slice(1);
  if (trimmed.endsWith('|')) trimmed = trimmed.slice(0, -1);
  return trimmed.split('|').map((c) => c.trim());
}

function parseTableAlignments(sepLine) {
  return splitTableRow(sepLine).map((cell) => {
    const c = cell.trim();
    if (c.startsWith(':') && c.endsWith(':')) return 'is-center';
    if (c.endsWith(':')) return 'is-right';
    return 'is-left';
  });
}

function indentClassFor(line) {
  const m = /^(\s*)/.exec(line);
  const spaces = (m ? m[1] : '').replace(/\t/g, '  ').length;
  const lvl = Math.min(3, Math.floor(spaces / 2));
  return lvl > 0 ? ` nt-indent-${lvl}` : '';
}

/**
 * Renders Markdown safely with GFM tables, nested lists, callouts, wikilinks, tags, and interactive checklists.
 * @param {string} source
 * @param {boolean} editable
 * @param {{ id: string, title: string, scope?: string }[] | null} [linkTargets]
 */
export function renderNotePreviewHtml(source, editable, linkTargets = null) {
  const targets = Array.isArray(linkTargets) ? linkTargets : linkTargetsList();
  const inlineOpts = { editable, targets, preferScope: _draft?.scope || '' };
  const lines = String(source || '')
    .replace(/\r\n?/g, '\n')
    .split('\n');
  /** @type {string[]} */
  const parts = [];
  /** @type {'ul' | 'ol' | 'check' | null} */
  let listKind = null;
  /** @type {string[]} */
  let para = [];
  /** @type {string[] | null} */
  let code = null;

  const flushPara = () => {
    if (para.length) parts.push(`<p>${renderInlineMarkdown(para.join(' '), inlineOpts)}</p>`);
    para = [];
  };
  const flushList = () => {
    if (!listKind) return;
    parts.push(listKind === 'ol' ? '</ol>' : '</ul>');
    listKind = null;
  };

  for (let idx = 0; idx < lines.length; idx += 1) {
    const line = lines[idx];
    if (code !== null) {
      if (/^\s*```/.test(line)) {
        parts.push(`<pre><code>${escText(code.join('\n'))}</code></pre>`);
        code = null;
      } else {
        code.push(line);
      }
      continue;
    }
    if (/^\s*```/.test(line)) {
      flushPara();
      flushList();
      code = [];
      continue;
    }

    // GFM pipe table: header line containing '|' followed by separator row
    if (
      line.includes('|') &&
      idx + 1 < lines.length &&
      lines[idx + 1].includes('|') &&
      TABLE_SEP_RE.test(lines[idx + 1])
    ) {
      flushPara();
      flushList();
      const headers = splitTableRow(line);
      const aligns = parseTableAlignments(lines[idx + 1]);
      idx += 2;
      /** @type {string[][]} */
      const bodyRows = [];
      while (idx < lines.length && lines[idx].trim() && lines[idx].includes('|')) {
        bodyRows.push(splitTableRow(lines[idx]));
        idx += 1;
      }
      idx -= 1;
      const thHtml = headers
        .map((cell, ci) => `<th class="${aligns[ci] || 'is-left'}">${renderInlineMarkdown(cell, inlineOpts)}</th>`)
        .join('');
      const tbHtml = bodyRows
        .map(
          (row) =>
            `<tr>${headers
              .map(
                (_h, ci) =>
                  `<td class="${aligns[ci] || 'is-left'}">${renderInlineMarkdown(row[ci] ?? '', inlineOpts)}</td>`
              )
              .join('')}</tr>`
        )
        .join('');
      parts.push(
        `<div class="nt-table-wrap"><table class="nt-table"><thead><tr>${thHtml}</tr></thead><tbody>${tbHtml}</tbody></table></div>`
      );
      continue;
    }

    // Callout blocks: > [!NOTE], > [!TIP], > [!WARNING]
    const callout = /^\s*>\s*\[!(NOTE|TIP|WARNING)\]\s*(.*)$/i.exec(line);
    if (callout) {
      flushPara();
      flushList();
      const kind = callout[1].toLowerCase();
      const titleMap = {
        note: t('nt.callout_note', 'Note'),
        tip: t('nt.callout_tip', 'Tip'),
        warning: t('nt.callout_warning', 'Warning'),
      };
      /** @type {string[]} */
      const bodyLines = [];
      if (callout[2].trim()) bodyLines.push(callout[2].trim());
      while (
        idx + 1 < lines.length &&
        /^\s*>/.test(lines[idx + 1]) &&
        !/^\s*>\s*\[!(NOTE|TIP|WARNING)\]/i.test(lines[idx + 1])
      ) {
        idx += 1;
        bodyLines.push(lines[idx].replace(/^\s*>\s?/, ''));
      }
      const innerHtml = bodyLines.map((bl) => `<p>${renderInlineMarkdown(bl, inlineOpts)}</p>`).join('');
      parts.push(
        `<div class="nt-callout is-${kind}"><div class="nt-callout-title">${escText(titleMap[kind] || callout[1])}</div><div class="nt-callout-body">${innerHtml}</div></div>`
      );
      continue;
    }

    const cl = CHECKLIST_LINE_RE.exec(line);
    if (cl) {
      flushPara();
      if (listKind !== 'check') {
        flushList();
        parts.push('<ul class="nt-checklist">');
        listKind = 'check';
      }
      const checked = cl[2].toLowerCase() === 'x';
      const labelHtml = renderInlineMarkdown(cl[4] || '', inlineOpts);
      const plainLabel = escText(cl[4] || t('nt.checklist_item', 'Checklist item'));
      const disAttr = editable ? '' : ' disabled';
      const chkAttr = checked ? ' checked' : '';
      const doneCls = checked ? ' class="nt-check-done"' : '';
      const indCls = indentClassFor(line);
      parts.push(
        `<li class="nt-check-row${indCls}"><label class="nt-check-label"><input type="checkbox" class="nt-check-box" data-nt-check-line="${idx}" aria-label="${plainLabel}"${chkAttr}${disAttr} /><span${doneCls}>${labelHtml}</span></label></li>`
      );
      continue;
    }

    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    const ul = /^\s*[-*+]\s+(.*)$/.exec(line);
    const ol = /^\s*\d+[.)]\s+(.*)$/.exec(line);
    if (heading) {
      flushPara();
      flushList();
      const lvl = heading[1].length;
      parts.push(`<h${lvl} data-nt-heading-idx="${idx}">${renderInlineMarkdown(heading[2], inlineOpts)}</h${lvl}>`);
    } else if (ul || ol) {
      flushPara();
      const kind = ul ? 'ul' : 'ol';
      if (listKind !== kind) {
        flushList();
        parts.push(`<${kind}>`);
        listKind = kind;
      }
      const indCls = indentClassFor(line);
      parts.push(
        `<li${indCls ? ` class="${indCls.trim()}"` : ''}>${renderInlineMarkdown((ul || ol)[1], inlineOpts)}</li>`
      );
    } else if (/^\s*>\s?/.test(line)) {
      flushPara();
      flushList();
      /** @type {string[]} */
      const qLines = [line.replace(/^\s*>\s?/, '')];
      while (
        idx + 1 < lines.length &&
        /^\s*>\s?/.test(lines[idx + 1]) &&
        !/^\s*>\s*\[!(NOTE|TIP|WARNING)\]/i.test(lines[idx + 1])
      ) {
        idx += 1;
        qLines.push(lines[idx].replace(/^\s*>\s?/, ''));
      }
      parts.push(`<blockquote>${qLines.map((ql) => renderInlineMarkdown(ql, inlineOpts)).join('<br />')}</blockquote>`);
    } else if (/^\s*(---|\*\*\*)\s*$/.test(line)) {
      flushPara();
      flushList();
      parts.push('<hr />');
    } else if (!line.trim()) {
      flushPara();
      flushList();
    } else {
      flushList();
      para.push(line.trim());
    }
  }

  if (code !== null) parts.push(`<pre><code>${escText(code.join('\n'))}</code></pre>`);
  flushPara();
  flushList();
  return parts.join('\n') || `<p class="nt-help">${escText(t('nt.empty_preview', 'Nothing written yet.'))}</p>`;
}

function notebooksList() {
  return Array.isArray(_overview?.notebooks) ? _overview.notebooks : [];
}

function notesList() {
  return Array.isArray(_overview?.notes) ? _overview.notes : [];
}

function visibleNotes() {
  let list = notesList();
  if (_listFilter === 'pinned') {
    list = list.filter((n) => Boolean(n.pinned));
  } else if (_listFilter === 'checklists') {
    list = list.filter((n) => Number(n.checklist_total || 0) > 0);
  }
  if (_listSort === 'title') {
    return [...list].sort((a, b) =>
      String(a.title || t('nt.untitled', 'Untitled note')).localeCompare(
        String(b.title || t('nt.untitled', 'Untitled note'))
      )
    );
  }
  return list;
}

function tagsList() {
  return Array.isArray(_overview?.tags) ? _overview.tags : [];
}

function activeNotebook() {
  if (_navMode !== 'notebook' || !_activeNotebookId) return null;
  return notebooksList().find((nb) => nb.id === _activeNotebookId) || null;
}

function selectedNote() {
  if (!_selectedId) return null;
  return notesList().find((n) => n.id === _selectedId) || null;
}

function targetCreateNotebook() {
  const nb = activeNotebook();
  if (nb && lk.canWriteInto(nb)) return nb;
  if (nb && nb.locked) return null; // a locked notebook, locked here: its passphrase first
  const open = notebooksList().filter((x) => !x.locked);
  return open.find((x) => x.scope === 'personal' && x.can_edit) || open.find((x) => x.can_edit) || null;
}

function currentSectionLabel() {
  if (_navMode === 'deleted') return t('nt.recently_deleted', 'Recently deleted');
  if (_navMode === 'pinned') return t('nt.pinned', 'Pinned');
  if (_navMode === 'tag' && _activeTag) return `#${_activeTag}`;
  const nb = activeNotebook();
  if (nb) return nb.name;
  return t('nt.all_notes', 'All notes');
}

function syncDraftFromNote(note) {
  const prevId = _draft?.id || '';
  const nextId = note?.id || '';
  const switched = prevId !== nextId || Boolean(_draft?.locked) !== Boolean(note?.locked);
  _wikiAc = null;
  if (switched) {
    revokeLockedImageUrls();
    _noteAssets = [];
    _noteAssetsId = '';
    _noteAssetsSeq += 1;
  }
  if (!note) {
    _draft = null;
    _dirty = false;
    _justSaved = false;
    return;
  }
  const bodyLoaded = Boolean(note.locked) || typeof note.body === 'string';
  _draft = {
    id: note.id,
    notebook_id: note.notebook_id,
    notebook_name: note.notebook_name,
    scope: note.scope,
    title: note.title || '',
    body: bodyLoaded ? note.body || '' : '',
    tags: Array.isArray(note.tags) ? [...note.tags] : [],
    pinned: Boolean(note.pinned),
    etag: note.etag || '',
    can_edit: bodyLoaded && Boolean(note.can_edit),
    body_loaded: bodyLoaded,
    updated_at: note.updated_at,
    backlink_count: Number(note.backlink_count || 0),
    asset_count: Number(note.asset_count || 0),
    locked: Boolean(note.locked),
  };
  _dirty = false;
  _justSaved = false;
  const hasImages = _draft.asset_count > 0 || NOTE_IMG_REF_IN_TEXT_RE.test(_draft.body || '');
  if (bodyLoaded && hasImages && _noteAssetsId !== _draft.id) {
    void loadNoteAssets(_draft);
  }
}

async function hydrateAndSyncNote(note, { expectedSeq = null } = {}) {
  if (!note) {
    _bodyLoadingId = '';
    _bodyLoadFailedId = '';
    syncDraftFromNote(null);
    return true;
  }
  const targetId = String(note.id);
  if (!hydrateCachedBody(note)) {
    if (_bodyLoadingId === targetId) _bodyLoadingId = '';
    if (_bodyLoadFailedId === targetId) _bodyLoadFailedId = '';
    syncDraftFromNote(note);
    return true;
  }
  _bodyLoadingId = targetId;
  _bodyLoadFailedId = '';
  syncDraftFromNote(note);
  const res = await ensureNoteBody(note);
  if (!isOpen() || _selectedId !== targetId) return false;
  if (expectedSeq !== null && expectedSeq !== _overviewSeq) return false;
  if (_bodyLoadingId === targetId) _bodyLoadingId = '';
  if (!res.ok) {
    _bodyLoadFailedId = targetId;
    _errorMsg = (res.error && res.error.message) || t('nt.load_failed', 'Could not load notes.');
    syncDraftFromNote(note);
    return false;
  }
  _bodyLoadFailedId = '';
  syncDraftFromNote(note);
  return true;
}

function overviewQueryPath() {
  const params = new URLSearchParams();
  if (_navMode === 'notebook' && _activeNotebookId) params.set('notebook_id', _activeNotebookId);
  if (_navMode === 'tag' && _activeTag) params.set('tag', _activeTag);
  if (_navMode === 'pinned') params.set('pinned', 'true');
  if (_search.trim()) params.set('q', _search.trim());
  const qs = params.toString();
  return qs ? `/api/notes/overview?${qs}` : '/api/notes/overview';
}

function applyNotesSwrSnapshot(snap, preferredId = '') {
  if (!snap || typeof snap !== 'object') return false;
  const safe = sanitizeNotesSwr(snap);
  _overview = safe;
  _errorMsg = '';
  const list = notesList();
  if (preferredId && list.some((n) => n.id === preferredId)) {
    _selectedId = preferredId;
  } else if (_selectedId && list.some((n) => n.id === _selectedId)) {
    /* keep selection */
  } else {
    _selectedId = list[0]?.id || '';
  }
  const sel = selectedNote();
  if (sel) {
    const needsBody = hydrateCachedBody(sel);
    syncDraftFromNote(sel);
    if (needsBody) {
      const targetId = String(sel.id);
      void hydrateAndSyncNote(sel).then((ok) => {
        if (ok && isOpen() && _selectedId === targetId && !_dirty) renderDetail();
      });
    }
  } else {
    syncDraftFromNote(null);
  }
  return true;
}

async function loadOverview({ preserveDraft = false, skipDetailRender = false, fromSwr = null } = {}) {
  const seq = ++_overviewSeq;
  const prevId = _selectedId;
  const prevHadError = Boolean(_errorMsg);
  const prevBodyLoaded = Boolean(_draft?.body_loaded);
  const qPath = overviewQueryPath();
  let selectionChanged = false;
  let dataUnchanged = false;
  try {
    const res = await api.get(qPath);
    if (seq !== _overviewSeq || !isOpen()) return;
    if (qPath === '/api/notes/overview') {
      writeSwr('notes:overview', sanitizeNotesSwr(res));
    }
    dataUnchanged = Boolean(fromSwr && !prevHadError && res !== fromSwr && isSwrSame(fromSwr, res));
    _overview = res;
    _errorMsg = '';
    const lockedNb = activeNotebook();
    if (lockedNb && lockedNb.locked) {
      dataUnchanged = false;
      await lk.fillLocked(res, lockedNb, _search, lockCtx());
      if (seq !== _overviewSeq || !isOpen()) return;
    }
    const list = notesList();
    if (_navMode === 'notebook' && _activeNotebookId && !notebooksList().some((n) => n.id === _activeNotebookId)) {
      _navMode = 'all';
      _activeNotebookId = '';
    }
    const stillThere = _selectedId ? list.find((n) => n.id === _selectedId) : null;
    if (stillThere) {
      if (!preserveDraft && !(_dirty && _draft?.id === stillThere.id)) {
        if (hydrateCachedBody(stillThere)) {
          if (!dataUnchanged) {
            renderSidebar();
            renderList();
          }
          await hydrateAndSyncNote(stillThere, { expectedSeq: seq });
          if (seq !== _overviewSeq || !isOpen()) return;
        } else {
          if (_bodyLoadFailedId === stillThere.id) _bodyLoadFailedId = '';
          if (!dataUnchanged || !prevBodyLoaded) syncDraftFromNote(stillThere);
        }
      }
    } else if (list.length) {
      if (!(_dirty && _draft)) {
        _selectedId = list[0].id;
        selectionChanged = _selectedId !== prevId;
        if (hydrateCachedBody(list[0])) {
          renderSidebar();
          renderList();
          await hydrateAndSyncNote(list[0], { expectedSeq: seq });
          if (seq !== _overviewSeq || !isOpen()) return;
        } else {
          if (_bodyLoadFailedId === list[0].id) _bodyLoadFailedId = '';
          syncDraftFromNote(list[0]);
        }
        if (_drawer === 'history') void loadRevisions(_selectedId);
        if (_drawer === 'links') void loadNoteLinks(_selectedId);
      }
    } else if (!(_dirty && _draft)) {
      _selectedId = '';
      selectionChanged = prevId !== '';
      syncDraftFromNote(null);
      _revisions = [];
    }
  } catch (err) {
    if (seq !== _overviewSeq || !isOpen()) return;
    if (err?.status === 403) invalidateSwrPrefix('notes:');
    if (err?.status === 401 || err?.status === 403) {
      _overview = null;
      if (!_dirty) syncDraftFromNote(null);
    }
    _errorMsg = (err && err.message) || t('nt.load_failed', 'Could not load notes.');
    selectionChanged = true;
  }
  if (!isOpen()) return;
  if (dataUnchanged && !selectionChanged && (prevBodyLoaded || _dirty || !notesList().length)) {
    return;
  }
  if ((skipDetailRender && !selectionChanged) || (_dirty && _draft?.id === _selectedId)) {
    renderSidebar();
    renderList();
    renderStatusText();
    if (_errorMsg) showToast(_errorMsg, 'error');
  } else {
    renderAll();
  }
}

async function loadDeleted() {
  const seq = ++_panelSeq;
  try {
    const res = await api.get('/api/notes/deleted');
    if (seq !== _panelSeq || !isOpen()) return;
    _deleted = Array.isArray(res?.items) ? res.items : [];
    _errorMsg = '';
  } catch (err) {
    if (seq !== _panelSeq || !isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.load_failed', 'Could not load notes.');
  }
  if (isOpen()) renderAll();
}

async function loadRevisions(noteId, { drawerOnly = false } = {}) {
  if (!noteId) {
    _revisions = [];
    if (drawerOnly) renderDrawerOnly();
    else renderDetail();
    return;
  }
  const seq = ++_panelSeq;
  let failed = false;
  try {
    const res = await api.get(`/api/notes/${encodeURIComponent(noteId)}/revisions`);
    if (seq !== _panelSeq || !isOpen()) return;
    _revisions = Array.isArray(res?.revisions) ? res.revisions : [];
  } catch (err) {
    if (seq !== _panelSeq || !isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.history_failed', 'Could not load revision history.');
    failed = true;
  }
  if (!isOpen()) return;
  if (drawerOnly && !failed) renderDrawerOnly();
  else renderDetail();
}

async function loadNoteLinks(noteId, { drawerOnly = false } = {}) {
  if (!noteId) {
    _noteLinks = { noteId: '', outgoing: [], backlinks: [] };
    if (drawerOnly) renderDrawerOnly();
    else renderDetail();
    return;
  }
  const seq = ++_panelSeq;
  if (drawerOnly) renderDrawerOnly();
  let failed = false;
  try {
    const res = await api.get(`/api/notes/${encodeURIComponent(noteId)}/links`);
    if (seq !== _panelSeq || !isOpen()) return;
    _noteLinks = {
      noteId,
      outgoing: Array.isArray(res?.outgoing) ? res.outgoing : [],
      backlinks: Array.isArray(res?.backlinks) ? res.backlinks : [],
    };
    if (_draft && _draft.id === noteId) {
      _draft.backlink_count = _noteLinks.backlinks.length;
    }
  } catch (err) {
    if (seq !== _panelSeq || !isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.links_failed', 'Could not load note links.');
    failed = true;
  }
  if (!isOpen()) return;
  if (drawerOnly && !failed) renderDrawerOnly();
  else renderDetail();
}

async function loadRevisionDiff(noteId, revId) {
  if (!noteId || !revId) return;
  if (_revDiffId === revId && !_revDiffLoading) {
    _revDiffId = null;
    _revDiff = null;
    renderDrawerOnly();
    return;
  }
  const seq = ++_panelSeq;
  _revDiffId = revId;
  _revDiff = null;
  _revDiffLoading = true;
  renderDrawerOnly();
  try {
    const res = await api.get(
      `/api/notes/${encodeURIComponent(noteId)}/revisions/${encodeURIComponent(String(revId))}/diff`
    );
    if (seq !== _panelSeq || !isOpen()) return;
    _revDiff = res || null;
  } catch (err) {
    if (seq !== _panelSeq || !isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.diff_failed', 'Could not load diff.');
    _revDiffId = null;
    _revDiff = null;
    renderDetail();
    return;
  } finally {
    _revDiffLoading = false;
  }
  if (isOpen()) renderDrawerOnly();
}

function localIsoDate() {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

function builtinTemplates() {
  const date = localIsoDate();
  return [
    {
      id: 'builtin-meeting',
      builtin: true,
      name: t('nt.tpl_meeting_name', 'Meeting notes'),
      title: t('nt.tpl_meeting_title', 'Meeting – {date}', { date }),
      body: t('nt.tpl_meeting_body', '## Agenda\n- \n\n## Decisions\n- \n\n## Action items\n- [ ] ', { date }),
      tags: ['meeting'],
    },
    {
      id: 'builtin-weekly',
      builtin: true,
      name: t('nt.tpl_weekly_name', 'Weekly plan'),
      title: t('nt.tpl_weekly_title', 'Week of {date}', { date }),
      body: t('nt.tpl_weekly_body', '## Priorities\n- [ ] \n- [ ] \n\n## Notes\n', { date }),
      tags: ['weekly'],
    },
    {
      id: 'builtin-checklist',
      builtin: true,
      name: t('nt.tpl_checklist_name', 'Checklist'),
      title: t('nt.tpl_checklist_title', 'Checklist – {date}', { date }),
      body: t('nt.tpl_checklist_body', '- [ ] \n- [ ] \n- [ ] ', { date }),
      tags: [],
    },
    {
      id: 'builtin-recipe',
      builtin: true,
      name: t('nt.tpl_recipe_name', 'Recipe'),
      title: t('nt.tpl_recipe_title', 'New recipe'),
      body: t('nt.tpl_recipe_body', '## Ingredients\n- \n\n## Steps\n1. '),
      tags: ['recipe'],
    },
    {
      id: 'builtin-home',
      builtin: true,
      name: t('nt.tpl_home_name', 'Home log'),
      title: t('nt.tpl_home_title', 'Home log – {date}', { date }),
      body: t('nt.tpl_home_body', '| Item | Date | Notes |\n| --- | --- | --- |\n| Filter | {date} | ', { date }),
      tags: ['home'],
    },
  ];
}

function substituteTemplateVars(str) {
  const date = localIsoDate();
  return String(str || '').replace(/\{\{\s*date\s*\}\}/gi, date);
}

async function loadTemplates() {
  try {
    const res = await api.get('/api/notes/templates');
    if (!isOpen()) return;
    _templates = Array.isArray(res?.templates) ? res.templates : [];
    _tplLoaded = true;
    renderSidebar();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.tpl_failed', 'Could not update templates.');
    renderDetail();
  }
}

async function createNoteWithContent({ title = '', body = '', tags = [], notebookId = '' }) {
  if (_busy) return;
  if (_dirty && !(await saveDraftNow({ silent: true }))) return;
  const nb =
    (notebookId &&
      notebooksList().find((n) => n.id === notebookId && n.can_edit && (!n.locked || lk.isOpenHere(n.id)))) ||
    targetCreateNotebook();
  if (!nb) return;
  _busy = true;
  let createdOk = false;
  try {
    const mergedTags = _navMode === 'tag' && _activeTag ? [...new Set([...tags, _activeTag])] : tags;
    const res = await api.post(lk.createUrl(nb), {
      notebook_id: nb.id,
      scope: nb.scope,
      title,
      body,
      tags: mergedTags,
      pinned: _navMode === 'pinned',
    });
    if (!isOpen()) return;
    const created = res?.note;
    if (_navMode === 'deleted') _navMode = 'all';
    _listFilter = 'all';
    _tplOpen = false;
    if (created) {
      _selectedId = created.id;
      syncDraftFromNote(created);
    }
    createdOk = true;
    if (isPhoneMode() && _viewMode === 'preview') _viewMode = 'edit';
    setPhoneStep('detail');
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.save_failed', 'Could not save note.');
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) {
      renderAll();
      if (createdOk) {
        const focusEl = /** @type {HTMLElement | null} */ (
          title ? document.getElementById('nt-body-input') : document.getElementById('nt-title-input')
        );
        focusEl?.focus();
      }
    }
  }
}

async function submitSaveTemplate() {
  if (!_draft || !_saveTplForm || _busy) return;
  const name = _saveTplForm.name.trim();
  if (!name) return;
  _busy = true;
  try {
    await api.post('/api/notes/templates', {
      scope: _saveTplForm.scope,
      name,
      title_template: _draft.title || '',
      body: _draft.body || '',
      tags: Array.isArray(_draft.tags) ? _draft.tags : [],
    });
    if (!isOpen()) return;
    _saveTplForm = null;
    _tplLoaded = false;
    showToast(t('nt.tpl_saved', 'Template saved'), 'success');
    if (_tplOpen) await loadTemplates();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.tpl_failed', 'Could not update templates.');
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

async function deleteCustomTemplate(tplId) {
  if (!tplId || _busy) return;
  _busy = true;
  try {
    await api.delete(`/api/notes/templates/${encodeURIComponent(tplId)}`);
    if (!isOpen()) return;
    _templates = _templates.filter((x) => x.id !== tplId);
    showToast(t('nt.tpl_deleted', 'Template deleted'), 'success');
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.tpl_failed', 'Could not update templates.');
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

async function duplicateCurrentNote() {
  if (!_draft || _busy) return;
  if (_dirty && _draft.can_edit && !(await saveDraftNow({ silent: true }))) return;
  _busy = true;
  try {
    const res = await api.post(`/api/notes/${encodeURIComponent(_draft.id)}/duplicate`, {});
    if (!isOpen()) return;
    const dup = res?.note;
    if (dup) {
      _selectedId = dup.id;
      if (_navMode === 'notebook' && dup.notebook_id && _activeNotebookId !== dup.notebook_id) {
        _activeNotebookId = dup.notebook_id;
      } else if (_navMode === 'pinned') {
        _navMode = 'all';
      }
      syncDraftFromNote(dup);
    }
    showToast(t('nt.duplicated_toast', 'Note duplicated'), 'success');
    setPhoneStep('detail');
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.save_failed', 'Could not save note.');
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

async function performMoveNote(targetNbId) {
  if (!_draft || !_draft.can_edit || !targetNbId || targetNbId === _draft.notebook_id || _busy) return;
  if (_saveTimer) {
    clearTimeout(_saveTimer);
    _saveTimer = null;
  }
  _busy = true;
  try {
    const payload = _dirty
      ? {
          notebook_id: targetNbId,
          title: _draft.title,
          body: _draft.body,
          tags: Array.isArray(_draft.tags) ? [..._draft.tags] : [],
          pinned: Boolean(_draft.pinned),
          if_match: _draft.etag || '',
        }
      : {
          notebook_id: targetNbId,
          if_match: _draft.etag || '',
        };
    const res = await api.put(`/api/notes/${encodeURIComponent(_draft.id)}`, payload);
    if (!isOpen()) return;
    const saved = res?.note;
    if (saved) {
      syncDraftFromNote(saved);
      showToast(t('nt.moved_toast', 'Moved to {notebook}', { notebook: saved.notebook_name || '' }), 'success');
    }
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.save_failed', 'Could not save note.');
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

function handleMoveNotebookChange(selectEl) {
  if (!_draft || !_draft.can_edit) return;
  const targetId = selectEl.value;
  if (!targetId || targetId === _draft.notebook_id) return;
  const targetNb = notebooksList().find((nb) => nb.id === targetId);
  if (!targetNb || !targetNb.can_edit) {
    selectEl.value = _draft.notebook_id;
    return;
  }
  if (_draft.scope === 'personal' && targetNb.scope === 'household') {
    showDangerConfirm(
      t('nt.move_shared_title', 'Move note to Household?'),
      t('nt.move_shared_msg', 'Everyone in your household will be able to read this note.'),
      () => {
        void performMoveNote(targetId);
      },
      () => {
        if (isOpen() && _draft) selectEl.value = _draft.notebook_id;
      },
      { okText: t('nt.move_confirm', 'Move') }
    );
    return;
  }
  void performMoveNote(targetId);
}

async function handleBulkChecklist(action) {
  if (!_draft || !_draft.can_edit || _busy) return;
  if (_dirty) await saveDraftNow({ silent: true });
  _busy = true;
  renderDetail();
  try {
    const res = await api.post(`${lk.noteUrl(_draft)}/checklist/bulk`, { action });
    if (!isOpen()) return;
    if (res?.note) syncDraftFromNote(res.note);
    await loadOverview();
    if (_drawer === 'history' && _selectedId) void loadRevisions(_selectedId, { drawerOnly: true });
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.save_failed', 'Could not save note.');
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

async function handleImportFiles(fileList) {
  if (!fileList || !fileList.length || _busy) return;
  if (_dirty && _draft?.can_edit) await saveDraftNow({ silent: true });
  if (!isOpen()) return;
  const nb =
    (_importTargetNbId && notebooksList().find((x) => x.id === _importTargetNbId && x.can_edit)) ||
    targetCreateNotebook();
  if (!nb) return;
  const fd = new FormData();
  fd.append('notebook_id', nb.id);
  fd.append('scope', nb.scope);
  for (const file of Array.from(fileList)) {
    fd.append('files', file, file.name);
  }
  _busy = true;
  try {
    const res = await api.post('/api/notes/import', fd);
    if (!isOpen()) return;
    const imported = Array.isArray(res?.imported) ? res.imported : [];
    const skipped = Array.isArray(res?.skipped) ? res.skipped : [];
    if (skipped.length) {
      showToast(
        t('nt.import_partial', 'Imported {ok}, skipped {skip}', {
          ok: formatNumber(imported.length),
          skip: formatNumber(skipped.length),
        }),
        imported.length ? 'success' : 'error'
      );
    } else {
      showToast(
        t('nt.import_done', 'Imported {n, plural, one {# note} other {# notes}}', { n: imported.length }),
        'success'
      );
    }
    if (imported.length && imported[0].id) {
      _selectedId = imported[0].id;
      if (_navMode === 'deleted') _navMode = 'all';
    }
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.import_failed', 'Could not import files.');
  } finally {
    _busy = false;
    _importTargetNbId = '';
    if (isOpen()) renderAll();
  }
}

/** @param {any} note */
async function loadNoteAssets(note) {
  if (!note || !note.id) return;
  const targetId = String(note.id);
  const seq = ++_noteAssetsSeq;
  try {
    const res = await api.get(lk.imageListUrl(note));
    if (!isOpen() || seq !== _noteAssetsSeq || !_draft || _draft.id !== targetId) return;
    _noteAssets = Array.isArray(res?.assets) ? res.assets : [];
    _noteAssetsId = targetId;
    renderAssetsStripOnly();
  } catch {
    if (seq === _noteAssetsSeq && _draft?.id === targetId) {
      _noteAssets = [];
      _noteAssetsId = targetId;
      renderAssetsStripOnly();
    }
  }
}

/** @param {FileList | File[] | null | undefined} rawFiles @param {DataTransferItemList | null | undefined} [items] */
function extractImageFiles(rawFiles, items = null) {
  /** @type {File[]} */
  const out = [];
  if (items && items.length) {
    for (const item of Array.from(items)) {
      if (item.kind !== 'file') continue;
      const file = item.getAsFile?.();
      if (!file) continue;
      const type = String(file.type || item.type || '').toLowerCase();
      if (type.startsWith('image/') || IMAGE_EXT_RE.test(file.name || '')) out.push(file);
    }
  }
  if (!out.length && rawFiles && rawFiles.length) {
    for (const file of Array.from(rawFiles)) {
      const type = String(file.type || '').toLowerCase();
      if (type.startsWith('image/') || IMAGE_EXT_RE.test(file.name || '')) out.push(file);
    }
  }
  return out;
}

/** @param {string} needle @param {string} replacement */
function replaceDraftPlaceholder(needle, replacement) {
  if (!_draft) return;
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('nt-body-input'));
  const cur = ta ? ta.value : String(_draft.body || '');
  const idx = cur.indexOf(needle);
  const next = idx >= 0 ? `${cur.slice(0, idx)}${replacement}${cur.slice(idx + needle.length)}` : cur;
  _draft.body = next;
  if (ta) {
    ta.value = next;
    if (idx >= 0) {
      const pos = idx + replacement.length;
      ta.selectionStart = ta.selectionEnd = pos;
    }
  }
}

/** @param {FileList | File[]} fileList */
async function uploadNoteImages(fileList) {
  if (!_draft || !_draft.can_edit || !_draft.body_loaded) return;
  const files = Array.from(fileList || []);
  if (!files.length) return;
  for (const file of files) {
    const lowName = String(file.name || '').toLowerCase();
    const lowType = String(file.type || '').toLowerCase();
    if (SVG_EXT_RE.test(lowName) || lowType.includes('svg')) {
      showToast(t('nt.image_svg_rejected', 'SVG images are not supported.'));
      continue;
    }
    if (Number(file.size || 0) > MAX_IMAGE_UPLOAD_BYTES) {
      showToast(t('nt.image_too_large', 'Image must be 10 MB or smaller.'));
      continue;
    }
    if (!_draft || !_draft.can_edit) break;
    const targetNote = { id: _draft.id, notebook_id: _draft.notebook_id, locked: Boolean(_draft.locked) };
    const tok = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
    const placeholder = `![${t('nt.image_uploading', 'Uploading image…')}](uploading:${tok})`;
    const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('nt-body-input'));
    const srcBody = ta ? ta.value : String(_draft.body || '');
    const start = ta ? (ta.selectionStart ?? srcBody.length) : srcBody.length;
    const end = ta ? (ta.selectionEnd ?? start) : srcBody.length;
    const lead = start > 0 && srcBody[start - 1] !== '\n' ? '\n' : '';
    const trail = end < srcBody.length && srcBody[end] !== '\n' ? '\n' : '';
    const inserted = `${lead}${placeholder}${trail}`;
    const withPlaceholder = `${srcBody.slice(0, start)}${inserted}${srcBody.slice(end)}`;
    _draft.body = withPlaceholder;
    if (ta) {
      ta.value = withPlaceholder;
      ta.selectionStart = ta.selectionEnd = start + inserted.length;
    }
    renderPreviewOnly();

    const fd = new FormData();
    fd.append('file', file, file.name || 'image.png');
    const stem = String(file.name || '')
      .replace(/\.[^.]+$/, '')
      .trim();
    if (stem) fd.append('alt', stem.slice(0, 120));

    _uploadingImages += 1;
    try {
      const res = await api.post(lk.imageUploadUrl(targetNote), fd);
      if (!isOpen() || !_draft || _draft.id !== targetNote.id) continue;
      const asset = res?.asset;
      if (asset && asset.markdown) {
        replaceDraftPlaceholder(placeholder, asset.markdown);
        if (!_noteAssets.some((a) => a.id === asset.id)) {
          _noteAssets = [..._noteAssets, asset];
        }
        _noteAssetsId = targetNote.id;
        _draft.asset_count = _noteAssets.length;
        _dirty = true;
        _justSaved = false;
        renderPreviewOnly();
        renderAssetsStripOnly();
        renderFooterOnly();
        renderStatusText();
        scheduleAutosave();
      } else {
        replaceDraftPlaceholder(inserted, '');
        renderPreviewOnly();
      }
    } catch (err) {
      if (isOpen() && _draft && _draft.id === targetNote.id) {
        replaceDraftPlaceholder(inserted, '');
        renderPreviewOnly();
      }
      showToast((err && err.message) || t('nt.image_upload_failed', 'Could not upload image.'));
    } finally {
      _uploadingImages = Math.max(0, _uploadingImages - 1);
    }
  }
}

/** @param {string} assetId */
async function deleteNoteAsset(assetId) {
  if (!_draft || !_draft.can_edit || !assetId) return;
  const targetNote = { id: _draft.id, notebook_id: _draft.notebook_id, locked: Boolean(_draft.locked) };
  const asset = _noteAssets.find((a) => a.id === assetId);
  try {
    await api.delete(lk.imageDeleteUrl(targetNote, assetId));
    if (!isOpen() || !_draft || _draft.id !== targetNote.id) return;
    _noteAssets = _noteAssets.filter((a) => a.id !== assetId);
    _draft.asset_count = _noteAssets.length;
    if (asset?.url) {
      const escapedUrl = String(asset.url).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      const refRe = new RegExp(`!?\\[[^\\]]*\\]\\(${escapedUrl}\\)\\n?`, 'g');
      const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('nt-body-input'));
      const cur = ta ? ta.value : String(_draft.body || '');
      const next = cur.replace(refRe, '');
      if (next !== cur) {
        _draft.body = next;
        if (ta) ta.value = next;
        _dirty = true;
        _justSaved = false;
        scheduleAutosave();
      }
      const oldBlob = _lockedBlobUrls.get(asset.url);
      if (oldBlob) {
        try {
          URL.revokeObjectURL(oldBlob);
        } catch {
          /* ignore */
        }
        _lockedBlobUrls.delete(asset.url);
      }
    }
    renderAssetsStripOnly();
    renderPreviewOnly();
    renderFooterOnly();
  } catch (err) {
    showToast((err && err.message) || t('nt.image_delete_failed', 'Could not remove image.'));
  }
}

function renderAssetsStripMarkup() {
  if (!_draft || !_noteAssets.length) return '';
  const canEdit = Boolean(_draft.can_edit);
  return html`${_noteAssets.map((a) => {
    const rawUrl = String(a.url || '');
    const isLk = Boolean(a.locked) || LOCKED_NOTE_IMG_RE.test(rawUrl);
    const alt = String(a.filename || t('nt.image_short', 'Image'));
    const imgMarkup = isLk
      ? html`<img class="nt-asset-thumb" data-nt-locked-img="${rawUrl}" alt="${alt}" loading="lazy" decoding="async" />`
      : html`<img class="nt-asset-thumb" src="${signedUrl(rawUrl)}" alt="${alt}" loading="lazy" decoding="async" referrerpolicy="no-referrer" />`;
    return html`<div class="nt-asset-chip" data-nt-asset-id="${a.id}">
      <button type="button" class="nt-asset-thumb-btn" data-nt-asset-view="${a.id}" aria-label="${t('nt.image_preview', 'Image preview')}: ${alt}">
        ${imgMarkup}
      </button>
      ${
        canEdit
          ? html`<button type="button" class="nt-asset-del" data-nt-asset-del="${a.id}" title="${t('nt.remove_image', 'Remove image')}" aria-label="${t('nt.remove_image', 'Remove image')}">
              ${ntIcon('x', 'nt-svg-xs')}
            </button>`
          : ''
      }
    </div>`;
  })}`;
}

function renderAssetsStripOnly() {
  const el = document.getElementById('nt-assets-strip');
  if (!el) return;
  el.innerHTML = renderAssetsStripMarkup();
  hydrateLockedImages(el);
}

/** @param {string} src @param {string} alt @param {boolean} locked */
function openLightbox(src, alt, locked) {
  if (!src) return;
  _lightbox = { src, alt: alt || t('nt.image_preview', 'Image preview'), locked: Boolean(locked) };
  renderLightbox();
}

function closeLightbox() {
  if (!_lightbox) return;
  _lightbox = null;
  renderLightbox();
}

function renderLightbox() {
  const slot = document.getElementById('nt-lightbox-slot');
  if (!slot) return;
  if (!_lightbox) {
    slot.innerHTML = '';
    return;
  }
  slot.innerHTML = html`<div id="nt-lightbox" class="nt-lightbox" role="dialog" aria-modal="true" aria-label="${t('nt.image_preview', 'Image preview')}">
    <div class="nt-lightbox-card">
      <img class="nt-lightbox-img" src="${_lightbox.src}" alt="${_lightbox.alt}" decoding="async" referrerpolicy="no-referrer" />
      <div class="nt-lightbox-bar">
        <span>${_lightbox.alt}</span>
        <button type="button" class="nt-lightbox-close" data-nt-act="close-lightbox" aria-label="${t('nt.close', 'Close')}">
          ${t('nt.close', 'Close')}
        </button>
      </div>
    </div>
  </div>`;
}

async function openWikiNoteById(noteId) {
  if (!noteId) return;
  if (_dirty && !(await saveDraftNow({ silent: true }))) return;
  if (!isOpen()) return;
  _selectedId = noteId;
  _revDiffId = null;
  _revDiff = null;
  _wikiAc = null;
  const inList = selectedNote();
  if (inList) {
    if (hydrateCachedBody(inList)) {
      await hydrateAndSyncNote(inList);
      if (!isOpen() || _selectedId !== noteId) return;
    } else {
      syncDraftFromNote(inList);
    }
    setPhoneStep('detail');
    if (_drawer === 'links') void loadNoteLinks(noteId, { drawerOnly: true });
    if (_drawer === 'history') void loadRevisions(noteId, { drawerOnly: true });
    renderAll();
    return;
  }
  _navMode = 'all';
  _activeNotebookId = '';
  _activeTag = '';
  _listFilter = 'all';
  if (_search) {
    _search = '';
    const searchEl = /** @type {HTMLInputElement | null} */ (document.getElementById('nt-search-input'));
    if (searchEl) searchEl.value = '';
    const clearBtn = document.getElementById('nt-search-clear');
    if (clearBtn) clearBtn.hidden = true;
  }
  setPhoneStep('detail');
  await loadOverview();
  if (_drawer === 'links') void loadNoteLinks(_selectedId, { drawerOnly: true });
  if (_drawer === 'history') void loadRevisions(_selectedId, { drawerOnly: true });
}

function draftMatchesSnapshot(draft, snap) {
  if (!draft || !snap || draft.id !== snap.id) return false;
  if (draft.title !== snap.title || draft.body !== snap.body || Boolean(draft.pinned) !== Boolean(snap.pinned)) {
    return false;
  }
  const a = Array.isArray(draft.tags) ? draft.tags : [];
  const b = Array.isArray(snap.tags) ? snap.tags : [];
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

/**
 * Persists the current dirty draft, serializing concurrent calls.
 * Returns `true` when nothing is dirty or all queued edits saved cleanly, `false` on error.
 * @param {{ silent?: boolean }} [opts]
 * @returns {Promise<boolean>}
 */
async function saveDraftNow({ silent = false } = {}) {
  if (_saveTimer) {
    clearTimeout(_saveTimer);
    _saveTimer = null;
  }
  if (!_draft || !_draft.can_edit || _draft.body_loaded === false || _bodyLoadingId === _draft.id || !_dirty)
    return true;
  if (_saving && _activeSavePromise) {
    _saveQueued = true;
    const ok = await _activeSavePromise;
    if (!ok) return false;
    if (isOpen() && _dirty && _draft && _draft.can_edit) {
      return await saveDraftNow({ silent });
    }
    return !_dirty;
  }

  const runSave = async () => {
    let savedCleanly = true;
    let passSilent = silent;
    _saving = true;
    try {
      while (
        isOpen() &&
        _draft &&
        _draft.can_edit &&
        _draft.body_loaded !== false &&
        _bodyLoadingId !== _draft.id &&
        _dirty
      ) {
        _saveQueued = false;
        const snap = {
          id: _draft.id,
          title: _draft.title,
          body: _draft.body,
          tags: Array.isArray(_draft.tags) ? [..._draft.tags] : [],
          pinned: Boolean(_draft.pinned),
          if_match: _draft.etag || '',
        };
        renderStatusText();
        let needsFollowUp = false;
        try {
          const res = await api.put(lk.noteUrl({ ..._draft, id: snap.id }), {
            title: snap.title,
            body: snap.body,
            tags: snap.tags,
            pinned: snap.pinned,
            if_match: snap.if_match,
          });
          if (!isOpen()) return true;
          const saved = res?.note;
          if (saved) rememberNoteBody(saved);
          if (saved && _draft && _draft.id === saved.id) {
            _draft.etag = saved.etag;
            _draft.updated_at = saved.updated_at;
            if (draftMatchesSnapshot(_draft, snap)) {
              _draft.tags = Array.isArray(saved.tags) ? [...saved.tags] : _draft.tags;
              _dirty = false;
              _justSaved = true;
              renderTagBarOnly();
            } else {
              _dirty = true;
              needsFollowUp = true;
            }
          }
          _errorMsg = '';
          if (!passSilent) showToast(t('nt.saved', 'Note saved'), 'success');
          await loadOverview({ preserveDraft: true, skipDetailRender: true });
          if (_drawer === 'history' && _selectedId === snap.id) void loadRevisions(snap.id, { drawerOnly: true });
          if (_drawer === 'links' && _selectedId === snap.id) void loadNoteLinks(snap.id, { drawerOnly: true });
        } catch (err) {
          savedCleanly = false;
          if (!isOpen()) return false;
          _errorMsg = (err && err.message) || t('nt.save_failed', 'Could not save note.');
          renderDetail();
          break;
        }
        passSilent = true;
        if (!needsFollowUp && !_saveQueued) break;
      }
      return savedCleanly && !_dirty;
    } finally {
      _saving = false;
      _activeSavePromise = null;
      if (isOpen()) renderStatusText();
    }
  };

  _activeSavePromise = runSave();
  return await _activeSavePromise;
}

function scheduleAutosave() {
  if (_saveTimer) clearTimeout(_saveTimer);
  _saveTimer = setTimeout(() => {
    _saveTimer = null;
    void saveDraftNow({ silent: true });
  }, AUTOSAVE_MS);
}

async function createNewNote() {
  if (_busy) return;
  if (_dirty && !(await saveDraftNow({ silent: true }))) return;
  const nb = targetCreateNotebook();
  if (!nb) return;
  _busy = true;
  let createdOk = false;
  try {
    const res = await api.post(lk.createUrl(nb), {
      notebook_id: nb.id,
      scope: nb.scope,
      title: '',
      body: '',
      tags: _navMode === 'tag' && _activeTag ? [_activeTag] : [],
      pinned: _navMode === 'pinned',
    });
    if (!isOpen()) return;
    const created = res?.note;
    if (_navMode === 'deleted') _navMode = 'all';
    _listFilter = 'all';
    if (created) {
      _selectedId = created.id;
      syncDraftFromNote(created);
    }
    createdOk = true;
    if (isPhoneMode() && _viewMode === 'preview') _viewMode = 'edit';
    setPhoneStep('detail');
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.save_failed', 'Could not save note.');
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) {
      renderAll();
      if (createdOk) {
        const titleInput = /** @type {HTMLInputElement | null} */ (document.getElementById('nt-title-input'));
        titleInput?.focus();
      }
    }
  }
}

async function handleToggleChecklist(lineIndex, checked) {
  if (!_draft || !_draft.can_edit || _busy) return;
  const lines = String(_draft.body || '')
    .replace(/\r\n?/g, '\n')
    .split('\n');
  if (lineIndex < 0 || lineIndex >= lines.length) return;
  const match = CHECKLIST_LINE_RE.exec(lines[lineIndex]);
  if (!match) return;
  const prevBody = _draft.body;
  const prevDirty = _dirty;
  const prevJustSaved = _justSaved;
  lines[lineIndex] = `${match[1]}${checked ? 'x' : ' '}${match[3]}${match[4]}`;
  const nextBody = lines.join('\n');
  _draft.body = nextBody;

  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('nt-body-input'));
  if (ta && ta.value !== _draft.body) ta.value = _draft.body;
  renderPreviewOnly();
  renderFooterOnly();

  if (_saving) {
    _dirty = true;
    _justSaved = false;
    _saveQueued = true;
    renderStatusText();
    return;
  }
  if (_dirty) {
    _dirty = true;
    _justSaved = false;
    await saveDraftNow({ silent: true });
    return;
  }

  const noteId = _draft.id;
  const snapBody = nextBody;
  _saving = true;
  renderStatusText();
  let needsFollowUp = false;
  try {
    const res = await api.post(`${lk.noteUrl({ ..._draft, id: noteId })}/checklist`, {
      line_index: lineIndex,
      checked,
    });
    if (!isOpen()) return;
    const saved = res?.note;
    if (saved && _draft && _draft.id === saved.id) {
      _draft.etag = saved.etag;
      _draft.updated_at = saved.updated_at;
      if (!_dirty && _draft.body === snapBody) {
        syncDraftFromNote(saved);
        _justSaved = true;
      } else {
        _dirty = true;
        needsFollowUp = true;
      }
    }
    await loadOverview({ preserveDraft: true, skipDetailRender: true });
  } catch (err) {
    if (!isOpen()) return;
    if (_draft && _draft.id === noteId && _draft.body === snapBody) {
      _draft.body = prevBody;
      _dirty = prevDirty;
      _justSaved = prevJustSaved;
      const bodyTa = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('nt-body-input'));
      if (bodyTa) bodyTa.value = prevBody;
    }
    _errorMsg = (err && err.message) || t('nt.save_failed', 'Could not save note.');
    renderDetail();
  } finally {
    _saving = false;
    if (isOpen()) renderStatusText();
    if (isOpen() && (_saveQueued || needsFollowUp) && _dirty) {
      _saveQueued = false;
      void saveDraftNow({ silent: true });
    }
  }
}

/**
 * Inserts or wraps Markdown formatting cleanly at the cursor without replacing `#nt-body-input`.
 * @param {'heading' | 'bold' | 'italic' | 'bullet' | 'wikilink' | 'code' | 'link' | 'checklist' | 'table'} kind
 */
function applyMarkdownFormat(kind) {
  if (!_draft || !_draft.can_edit) return;
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('nt-body-input'));
  const src = ta ? ta.value : String(_draft.body || '');

  if (kind === 'checklist') {
    const prefix = src && !src.endsWith('\n') ? '\n' : '';
    const next = `${src}${prefix}- [ ] `;
    _draft.body = next;
    _dirty = true;
    _justSaved = false;
    if (ta) {
      ta.value = next;
      ta.focus();
      ta.selectionStart = ta.selectionEnd = next.length;
      renderPreviewOnly();
      renderFooterOnly();
      renderStatusText();
    } else {
      renderDetail();
    }
    scheduleAutosave();
    return;
  }

  if (!ta) return;
  const start = ta.selectionStart ?? src.length;
  const end = ta.selectionEnd ?? start;
  const sel = src.slice(start, end);
  let before = src.slice(0, start);
  let after = src.slice(end);
  let inserted = '';
  let selStart = start;
  let selEnd = start;

  if (kind === 'heading') {
    const lineStart = before.lastIndexOf('\n') + 1;
    const prefix = src.slice(lineStart, start);
    if (/^#{1,3}\s/.test(prefix)) {
      before = `${src.slice(0, lineStart)}#${prefix}`;
      selStart = start + 1;
      selEnd = end + 1;
    } else {
      before = `${src.slice(0, lineStart)}## ${prefix}`;
      selStart = start + 3;
      selEnd = end + 3;
    }
    inserted = sel;
  } else if (kind === 'bold') {
    const inner = sel || t('nt.fmt_bold', 'Bold');
    inserted = `**${inner}**`;
    selStart = start + 2;
    selEnd = selStart + inner.length;
  } else if (kind === 'italic') {
    const inner = sel || t('nt.fmt_italic', 'Italic');
    inserted = `*${inner}*`;
    selStart = start + 1;
    selEnd = selStart + inner.length;
  } else if (kind === 'bullet') {
    const lineStart = before.lastIndexOf('\n') + 1;
    const prefix = src.slice(lineStart, start);
    before = `${src.slice(0, lineStart)}- ${prefix}`;
    inserted = sel;
    selStart = start + 2;
    selEnd = end + 2;
  } else if (kind === 'wikilink') {
    const inner = sel || '';
    inserted = `[[${inner}]]`;
    selStart = start + 2;
    selEnd = selStart + inner.length;
  } else if (kind === 'code') {
    const inner = sel || t('nt.fmt_code', 'Code');
    if (inner.includes('\n')) {
      inserted = `\n\`\`\`\n${inner}\n\`\`\`\n`;
      selStart = start + 5;
      selEnd = selStart + inner.length;
    } else {
      inserted = `\`${inner}\``;
      selStart = start + 1;
      selEnd = selStart + inner.length;
    }
  } else if (kind === 'link') {
    const inner = sel || t('nt.fmt_link', 'Link');
    inserted = `[${inner}](https://)`;
    selStart = start + inner.length + 3;
    selEnd = selStart + 8;
  } else if (kind === 'table') {
    const lead = before && !before.endsWith('\n') ? '\n\n' : '';
    inserted = `${lead}| Column 1 | Column 2 |\n| --- | --- |\n| Value | Value |\n`;
    selStart = start + lead.length + 2;
    selEnd = selStart + 8;
  }

  const next = `${before}${inserted}${after}`;
  _draft.body = next;
  _dirty = true;
  _justSaved = false;
  ta.value = next;
  ta.focus();
  ta.selectionStart = selStart;
  ta.selectionEnd = selEnd;
  renderPreviewOnly();
  renderFooterOnly();
  renderStatusText();
  scheduleAutosave();
}

async function togglePinCurrent() {
  if (!_draft || !_draft.can_edit || _busy) return;
  _draft.pinned = !_draft.pinned;
  _dirty = true;
  _justSaved = false;
  await saveDraftNow({ silent: true });
  if (isOpen()) renderDetail();
}

async function deleteCurrentNote({ sure = false } = {}) {
  if (!_draft || !_draft.can_edit || _busy) return;
  if (_draft.locked && !sure) {
    // a locked note can't wait in Recently Deleted with the plain ones: it goes for good, so ask first
    showDangerConfirm(lk.say.deleteTitle(), lk.say.deleteMsg(), () => void deleteCurrentNote({ sure: true }), null, {
      okText: t('nt.delete', 'Delete'),
      allowHtml: false,
    });
    return;
  }
  const url = lk.noteUrl(_draft);
  const wasLocked = Boolean(_draft.locked);
  clearTimers();
  _busy = true;
  try {
    await api.delete(url);
    if (!isOpen()) return;
    showToast(wasLocked ? lk.say.deleted() : t('nt.deleted_toast', 'Moved to Recently Deleted'), 'success');
    _selectedId = '';
    _draft = null;
    _dirty = false;
    _justSaved = false;
    _drawer = 'none';
    if (isPhoneMode()) setPhoneStep('list');
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.delete_failed', 'Could not delete note.');
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

async function submitNotebookForm() {
  if (!_nbForm || _busy) return;
  const name = _nbForm.name.trim();
  if (!name) return;
  _busy = true;
  try {
    if (_nbForm.mode === 'create') {
      const res = await api.post('/api/notes/notebooks', { scope: _nbForm.scope, name });
      if (!isOpen()) return;
      _nbForm = null;
      showToast(t('nt.notebook_created', 'Notebook created'), 'success');
      if (res?.notebook?.id) {
        _navMode = 'notebook';
        _activeNotebookId = res.notebook.id;
      }
    } else {
      await api.put(`/api/notes/notebooks/${encodeURIComponent(_nbForm.notebookId)}`, { name });
      if (!isOpen()) return;
      _nbForm = null;
      showToast(t('nt.notebook_renamed', 'Notebook renamed'), 'success');
    }
    await loadOverview();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.notebook_failed', 'Could not update notebook.');
    renderAll();
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

function confirmDeleteNotebook(nb) {
  if (!nb || !nb.can_edit || _busy) return;
  showDangerConfirm(
    t('nt.delete_nb_title', 'Delete notebook?'),
    nb.locked
      ? lk.say.deleteNotebookMsg(nb.name)
      : t('nt.delete_nb_msg', 'Notes inside "{name}" will move to Recently Deleted for 30 days.', { name: nb.name }),
    async () => {
      _busy = true;
      try {
        await api.delete(`/api/notes/notebooks/${encodeURIComponent(nb.id)}`);
        if (!isOpen()) return;
        showToast(t('nt.notebook_deleted', 'Notebook deleted'), 'success');
        if (_activeNotebookId === nb.id) {
          _navMode = 'all';
          _activeNotebookId = '';
        }
        _drawer = 'none';
        await loadOverview();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('nt.notebook_failed', 'Could not update notebook.');
        renderAll();
      } finally {
        _busy = false;
        if (isOpen()) renderAll();
      }
    },
    null,
    { okText: t('nt.delete', 'Delete'), allowHtml: false }
  );
}

async function saveMirrorSettings() {
  if (!_mirrorForm || _busy) return;
  _busy = true;
  renderDetail();
  try {
    const res = await api.put(`/api/notes/notebooks/${encodeURIComponent(_mirrorForm.notebookId)}/mirror`, {
      enabled: _mirrorForm.enabled,
      folder_path: _mirrorForm.folderPath.trim(),
    });
    if (!isOpen()) return;
    const synced = Number(res?.notebook?.synced || 0);
    showToast(
      _mirrorForm.enabled
        ? t('nt.mirror_saved_on', 'Mirror enabled ({n, plural, one {# note} other {# notes}} synced)', { n: synced })
        : t('nt.mirror_saved_off', 'Folder mirroring turned off'),
      'success'
    );
    _errorMsg = '';
    await loadOverview({ preserveDraft: true });
    const updatedNb = notebooksList().find((x) => x.id === _mirrorForm?.notebookId);
    if (updatedNb && _mirrorForm) {
      _mirrorForm = {
        notebookId: updatedNb.id,
        enabled: Boolean(updatedNb.mirror_enabled),
        folderPath: updatedNb.mirror_path || '',
      };
    }
    renderDetail();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.mirror_failed', 'Could not update folder mirror.');
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

async function syncMirrorNow() {
  if (!_mirrorForm || _busy) return;
  _busy = true;
  renderDetail();
  try {
    const res = await api.post(`/api/notes/notebooks/${encodeURIComponent(_mirrorForm.notebookId)}/mirror/sync`, {});
    if (!isOpen()) return;
    showToast(
      t('nt.mirror_synced', 'Synced {n, plural, one {# note} other {# notes}} to folder', {
        n: Number(res?.synced || 0),
      }),
      'success'
    );
    _errorMsg = '';
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.mirror_failed', 'Could not update folder mirror.');
  } finally {
    _busy = false;
    if (isOpen()) renderDetail();
  }
}

/* --- Rendering -------------------------------------------------------------------------------- */

function renderStatusHtml() {
  if (!_draft) return '';
  if (!_draft.can_edit) {
    return html`${ntIcon('lock', 'nt-svg-xs')}<span>${t('nt.read_only', 'Read-only')}</span>`;
  }
  if (_saving) {
    return html`<span class="nt-status-dot is-busy"></span><span>${t('nt.saving', 'Saving…')}</span>`;
  }
  if (_dirty) {
    return html`<span class="nt-status-dot is-dirty"></span><span>${t('nt.unsaved', 'Unsaved changes')}</span>`;
  }
  const label = _justSaved ? t('nt.saved_just_now', 'Saved just now') : t('nt.saved_status', 'Saved');
  return html`${ntIcon('check', 'nt-svg-xs nt-status-ok')}<span>${label}</span>`;
}

function renderStatusText() {
  const el = document.getElementById('nt-save-status');
  if (!el || !_draft) return;
  el.innerHTML = renderStatusHtml();
  for (const copy of document.querySelectorAll(`#${WIN_ID} [data-nt-status-copy]`)) copy.innerHTML = el.innerHTML;
}

function normalizeTagToken(rawVal) {
  return String(rawVal || '')
    .trim()
    .replace(/^#+/, '')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}_-]+/gu, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 40);
}

/**
 * Strips inline `#tag` occurrences outside fenced code blocks so removing a tag chip never ghosts back.
 * @param {string} body
 * @param {string} tag
 */
function stripInlineTagFromBody(body, tag) {
  const targetLow = String(tag || '')
    .trim()
    .toLowerCase();
  if (!targetLow) return body;
  const lines = String(body || '')
    .replace(/\r\n?/g, '\n')
    .split('\n');
  let inFence = false;
  const tagRe = /(^|[\s(])#([\p{L}\p{N}][\p{L}\p{N}_-]{0,39})(?![\p{L}\p{N}_/-])/gu;
  const nextLines = lines.map((line) => {
    if (/^\s*```/.test(line)) {
      inFence = !inFence;
      return line;
    }
    if (inFence) return line;
    return line
      .replace(tagRe, (m, lead, found) => (String(found).toLowerCase() === targetLow ? lead : m))
      .replace(/ {2,}/g, ' ')
      .replace(/[ \t]+$/g, '');
  });
  return nextLines.join('\n');
}

function renderTagBarMarkup() {
  if (!_draft) return '';
  const canEdit = Boolean(_draft.can_edit) && _draft.body_loaded !== false && _bodyLoadingId !== _draft.id;
  return html`${(_draft.tags || []).map(
    (tg) => html`<span class="nt-tag-chip">
      <span>#${tg}</span>
      ${
        canEdit
          ? html`<button type="button" class="nt-tag-rm" data-nt-rm-tag="${tg}" aria-label="${t('nt.remove_tag', 'Remove tag {tag}', { tag: tg })}">${ntIcon('x', 'nt-svg-xxs')}</button>`
          : ''
      }
    </span>`
  )}
  ${
    canEdit
      ? html`<input
          type="text"
          id="nt-tag-input"
          class="nt-tag-input"
          maxlength="40"
          placeholder="${t('nt.add_tag_ph', '+ Tag')}"
          aria-label="${t('nt.add_tag_ph', '+ Tag')}"
        />`
      : ''
  }`;
}

function renderTagBarOnly() {
  const bar = document.getElementById('nt-tag-bar');
  if (!bar || !_draft) return;
  const active = document.activeElement;
  const preserveInputVal = active instanceof HTMLInputElement && active.id === 'nt-tag-input' ? active.value : null;
  bar.innerHTML = renderTagBarMarkup();
  if (preserveInputVal !== null) {
    const nextInp = /** @type {HTMLInputElement | null} */ (document.getElementById('nt-tag-input'));
    if (nextInp) {
      nextInp.value = preserveInputVal;
      nextInp.focus();
    }
  }
}

/** @param {HTMLInputElement} inputEl */
function commitTagInput(inputEl) {
  if (!_draft || !_draft.can_edit) return;
  const clean = normalizeTagToken(inputEl.value);
  if (!clean) {
    if (inputEl.value.trim()) inputEl.value = '';
    return;
  }
  inputEl.value = '';
  if (!_draft.tags.includes(clean)) {
    _draft.tags = [..._draft.tags, clean];
    _dirty = true;
    _justSaved = false;
    renderTagBarOnly();
    void saveDraftNow({ silent: true });
  }
}

async function exportCurrentNoteToDocs() {
  if (!_draft || _draft.locked || _busy) return;
  if (_dirty && _draft.can_edit && !(await saveDraftNow({ silent: true }))) return;
  const user = currentUser();
  if (!user || !canOpen('docs', user)) return;
  _busy = true;
  renderDetail();
  try {
    let folder = '';
    try {
      const st = await api.get('/api/docs/status');
      if (st && typeof st.default_folder === 'string' && st.default_folder.trim()) {
        folder = st.default_folder.trim();
      }
    } catch {
      // Fallback to home_directory below
    }
    if (!folder && user.home_directory) {
      folder = `${String(user.home_directory).replace(/\/+$/, '')}/Documents`;
    }
    if (!folder) {
      showToast(t('nt.export_docs_no_folder', 'Could not determine your Documents folder.'), 'error');
      return;
    }
    const baseName = String(_draft.title || '').trim() || t('nt.untitled', 'Untitled note');
    const cleanBody = String(_draft.body || '').trim();
    const content = cleanBody.startsWith('#') ? cleanBody : `# ${baseName}\n\n${cleanBody}`;
    let created = null;
    try {
      created = await api.post('/api/docs/create', {
        folder,
        name: baseName,
        kind: 'doc',
        format_hint: 'kdoc',
        content,
      });
    } catch (err) {
      if (err && err.status === 409) {
        const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14);
        created = await api.post('/api/docs/create', {
          folder,
          name: `${baseName}-${stamp}`,
          kind: 'doc',
          format_hint: 'kdoc',
          content,
        });
      } else {
        throw err;
      }
    }
    if (!isOpen()) return;
    if (created?.path) {
      showToast(t('nt.exported_to_docs', 'Exported to Docs'), 'success');
      KibotoEventBus.emit('app:open', { id: 'docs', arg: { path: created.path } });
    }
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('nt.export_docs_failed', 'Could not export note to Docs.');
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) renderDetail();
  }
}

function renderPreviewOnly() {
  const pane = document.getElementById('nt-preview-pane');
  if (!pane || !_draft) return;
  pane.innerHTML = html`${raw(renderNotePreviewHtml(_draft.body || '', Boolean(_draft.can_edit)))}`;
  hydrateLockedImages(pane);
}

function renderDrawerOnly() {
  const slot = document.getElementById('nt-drawer-slot');
  if (!slot) {
    renderDetail();
    syncPhoneHeader();
    return;
  }
  slot.innerHTML = renderDrawer();
  syncPhoneHeader();
}

function updateDrawerToggleStates() {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  const histBtn = win.querySelector('[data-nt-act="toggle-history"]');
  if (histBtn) {
    histBtn.classList.toggle('is-active', _drawer === 'history');
    histBtn.setAttribute('aria-pressed', _drawer === 'history' ? 'true' : 'false');
  }
  const linksBtn = win.querySelector('[data-nt-act="toggle-links"]');
  if (linksBtn) {
    linksBtn.classList.toggle('is-active', _drawer === 'links');
    linksBtn.setAttribute('aria-pressed', _drawer === 'links' ? 'true' : 'false');
  }
}

function renderFooterMarkup() {
  if (!_draft) return '';
  const canEdit = Boolean(_draft.can_edit);
  const st = computeWritingStats(_draft.body || '');
  const noDoneTitle = !canEdit
    ? t('nt.read_only', 'Read-only')
    : st.done === 0
      ? t('nt.no_done_items', 'No completed items')
      : '';
  return html`
    <div class="nt-footer-left">
      <span class="nt-stats-text">${t(
        'nt.words_read',
        '{words, plural, one {# word} other {# words}} · {mins} min read',
        {
          words: st.words,
          mins: formatNumber(st.mins),
        }
      )}</span>
      <span class="nt-status nt-foot-status nt-phone-only" data-nt-status-copy="1">${renderStatusHtml()}</span>
      ${
        st.total > 0
          ? html`<div class="nt-check-summary">
              <progress
                class="nt-prog"
                value="${st.done}"
                max="${st.total}"
                aria-label="${t('nt.check_progress', '{done}/{total} done', {
                  done: formatNumber(st.done),
                  total: formatNumber(st.total),
                })}"
              ></progress>
              <span class="nt-prog-text">${formatNumber(st.done)}/${formatNumber(st.total)}</span>
              <button
                type="button"
                class="nt-foot-act"
                data-nt-bulk-check="uncheck_all"
                ${!canEdit || st.done === 0 || _busy ? raw('disabled') : raw('')}
                title="${noDoneTitle || t('nt.uncheck_all', 'Uncheck all')}"
              >${t('nt.uncheck_all', 'Uncheck all')}</button>
              <button
                type="button"
                class="nt-foot-act"
                data-nt-bulk-check="clear_completed"
                ${!canEdit || st.done === 0 || _busy ? raw('disabled') : raw('')}
                title="${noDoneTitle || t('nt.clear_done', 'Clear done')}"
              >${t('nt.clear_done', 'Clear done')}</button>
            </div>`
          : ''
      }
    </div>
    <div class="nt-footer-right">
      ${
        st.headings.length >= 2
          ? html`<button
              type="button"
              class="nt-foot-act ${_outlineOpen ? 'is-active' : ''}"
              data-nt-act="toggle-outline"
              aria-pressed="${_outlineOpen ? 'true' : 'false'}"
              title="${t('nt.outline', 'Outline')}"
            >
              ${ntIcon('outline', 'nt-svg-xs')}
              <span>${t('nt.outline', 'Outline')}</span>
            </button>`
          : ''
      }
      <button
        type="button"
        class="nt-foot-act nt-focus-btn ${_focusMode ? 'is-active' : ''}"
        data-nt-act="toggle-focus"
        aria-pressed="${_focusMode ? 'true' : 'false'}"
        title="${_focusMode ? t('nt.focus_exit', 'Exit focus (Esc)') : t('nt.focus_mode', 'Focus')}"
      >
        ${ntIcon('focus', 'nt-svg-xs')}
        <span>${t('nt.focus_mode', 'Focus')}</span>
      </button>
    </div>
  `;
}

function renderOutlineMarkup() {
  if (!_draft || !_outlineOpen) return '';
  const st = computeWritingStats(_draft.body || '');
  if (st.headings.length < 2) return '';
  return html`<nav class="nt-outline-panel" aria-label="${t('nt.outline_label', 'Note outline')}">
    ${st.headings.map(
      (h) => html`<button
        type="button"
        class="nt-outline-item nt-outline-l${h.level}"
        data-nt-jump-heading="${h.idx}"
      >${h.text}</button>`
    )}
  </nav>`;
}

function renderFooterOnly() {
  const footer = document.getElementById('nt-footer-bar');
  if (footer) footer.innerHTML = renderFooterMarkup();
  const outlineSlot = document.getElementById('nt-outline-slot');
  if (outlineSlot) outlineSlot.innerHTML = renderOutlineMarkup();
}

function renderWikiAcOnly() {
  const slot = document.getElementById('nt-wiki-ac-slot');
  if (!slot) return;
  if (!_wikiAc || !_wikiAc.items.length) {
    slot.innerHTML = '';
    return;
  }
  const activeIdx = _wikiAc.activeIndex;
  slot.innerHTML = html`<div class="nt-wiki-ac" role="listbox" aria-label="${t('nt.wiki_ac_label', 'Link to note')}">
    ${_wikiAc.items.map(
      (item, i) => html`<button
        type="button"
        class="nt-wiki-ac-item ${i === activeIdx ? 'is-active' : ''}"
        role="option"
        aria-selected="${i === activeIdx ? 'true' : 'false'}"
        data-nt-wiki-pick="${i}"
      >
        <span class="nt-wiki-ac-title">${item.title}</span>
        <span class="nt-wiki-ac-scope">${item.scope === 'household' ? t('nt.household', 'Household') : t('nt.my_notes', 'Mine')}</span>
      </button>`
    )}
  </div>`;
}

function isPosInCodeFence(text, pos) {
  let inFence = false;
  const before = text.slice(0, pos).split('\n');
  for (let i = 0; i < before.length - 1; i += 1) {
    if (/^\s*```/.test(before[i])) inFence = !inFence;
  }
  return inFence;
}

function updateWikiAutocomplete(ta) {
  if (!_draft || !_draft.can_edit || !ta) {
    _wikiAc = null;
    renderWikiAcOnly();
    return;
  }
  const pos = ta.selectionStart ?? 0;
  if (pos !== (ta.selectionEnd ?? pos) || isPosInCodeFence(ta.value, pos)) {
    if (_wikiAc) {
      _wikiAc = null;
      renderWikiAcOnly();
    }
    return;
  }
  const lineStart = ta.value.lastIndexOf('\n', pos - 1) + 1;
  const lineBefore = ta.value.slice(lineStart, pos);
  const m = /\[\[([^\]|\n]*)$/.exec(lineBefore);
  if (!m) {
    if (_wikiAc) {
      _wikiAc = null;
      renderWikiAcOnly();
    }
    return;
  }
  const q = m[1].trim().toLowerCase();
  const items = linkTargetsList()
    .filter(
      (item) =>
        item.id !== _draft.id &&
        (!q ||
          String(item.title || '')
            .toLowerCase()
            .includes(q))
    )
    .slice(0, 8);
  if (!items.length) {
    _wikiAc = null;
    renderWikiAcOnly();
    return;
  }
  _wikiAc = {
    start: pos - m[0].length,
    end: pos,
    query: m[1],
    items,
    activeIndex: 0,
  };
  renderWikiAcOnly();
}

function acceptWikiAc(index) {
  if (!_wikiAc || !_draft || !_draft.can_edit) return;
  const item = _wikiAc.items[index];
  const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('nt-body-input'));
  if (!item || !ta) return;
  const before = ta.value.slice(0, _wikiAc.start);
  let after = ta.value.slice(_wikiAc.end);
  if (after.startsWith(']]')) after = after.slice(2);
  const ins = `[[${item.title}]]`;
  const next = `${before}${ins}${after}`;
  const cursor = before.length + ins.length;
  _draft.body = next;
  _dirty = true;
  _justSaved = false;
  _wikiAc = null;
  ta.value = next;
  ta.focus();
  ta.selectionStart = ta.selectionEnd = cursor;
  renderWikiAcOnly();
  renderPreviewOnly();
  renderFooterOnly();
  renderStatusText();
  scheduleAutosave();
}

function handleBodyKeydown(e, ta) {
  if (!_draft || !_draft.can_edit) return;
  if (e.isComposing || e.keyCode === 229) return;

  if (_wikiAc && _wikiAc.items.length) {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      _wikiAc.activeIndex = (_wikiAc.activeIndex + 1) % _wikiAc.items.length;
      renderWikiAcOnly();
      return;
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      _wikiAc.activeIndex = (_wikiAc.activeIndex - 1 + _wikiAc.items.length) % _wikiAc.items.length;
      renderWikiAcOnly();
      return;
    }
    if (e.key === 'Enter' || e.key === 'Tab') {
      e.preventDefault();
      acceptWikiAc(_wikiAc.activeIndex);
      return;
    }
    if (e.key === 'Escape') {
      e.preventDefault();
      _wikiAc = null;
      renderWikiAcOnly();
      return;
    }
  }

  const mod = e.ctrlKey || e.metaKey;
  if (mod && !e.altKey) {
    const key = e.key.toLowerCase();
    if (key === 'b') {
      e.preventDefault();
      applyMarkdownFormat('bold');
      return;
    }
    if (key === 'i') {
      e.preventDefault();
      applyMarkdownFormat('italic');
      return;
    }
    if (key === 'k') {
      e.preventDefault();
      applyMarkdownFormat('link');
      return;
    }
    if (key === 's') {
      e.preventDefault();
      void saveDraftNow({ silent: false });
      return;
    }
  }

  const start = ta.selectionStart ?? 0;
  const end = ta.selectionEnd ?? start;
  const val = ta.value;

  // Tab / Shift+Tab indent ONLY on list/checklist lines (never trap focus on plain text)
  if (e.key === 'Tab' && !mod && !e.altKey) {
    const lineStart = val.lastIndexOf('\n', start - 1) + 1;
    const lineEndIdx = val.indexOf('\n', end);
    const lineEnd = lineEndIdx === -1 ? val.length : lineEndIdx;
    const line = val.slice(lineStart, lineEnd);
    if (/^\s*(?:[-*+]|\d+[.)])\s/.test(line)) {
      e.preventDefault();
      let newLine = line;
      let delta = 0;
      if (e.shiftKey) {
        if (line.startsWith('  ')) {
          newLine = line.slice(2);
          delta = -2;
        } else if (line.startsWith(' ') || line.startsWith('\t')) {
          newLine = line.slice(1);
          delta = -1;
        }
      } else {
        newLine = `  ${line}`;
        delta = 2;
      }
      if (delta !== 0) {
        const next = val.slice(0, lineStart) + newLine + val.slice(lineEnd);
        _draft.body = next;
        _dirty = true;
        _justSaved = false;
        ta.value = next;
        ta.selectionStart = Math.max(lineStart, start + delta);
        ta.selectionEnd = Math.max(lineStart, end + delta);
        renderPreviewOnly();
        renderFooterOnly();
        renderStatusText();
        scheduleAutosave();
      }
      return;
    }
  }

  // Enter: auto-continue list / checklist or exit empty marker
  if (e.key === 'Enter' && !mod && !e.altKey && !e.shiftKey && start === end) {
    const lineStart = val.lastIndexOf('\n', start - 1) + 1;
    const lineBefore = val.slice(lineStart, start);
    const clEmpty = /^(\s*)([-*+])\s+\[[ xX]\]\s*$/.exec(lineBefore);
    const ulEmpty = /^(\s*)([-*+])\s+$/.exec(lineBefore);
    const olEmpty = /^(\s*)(\d+)([.)])\s+$/.exec(lineBefore);
    if (clEmpty || ulEmpty || olEmpty) {
      e.preventDefault();
      const next = val.slice(0, lineStart) + val.slice(start);
      _draft.body = next;
      _dirty = true;
      _justSaved = false;
      ta.value = next;
      ta.selectionStart = ta.selectionEnd = lineStart;
      renderPreviewOnly();
      renderFooterOnly();
      renderStatusText();
      scheduleAutosave();
      return;
    }
    const cl = /^(\s*)([-*+])\s+\[[ xX]\]\s+/.exec(lineBefore);
    const ul = /^(\s*)([-*+])\s+/.exec(lineBefore);
    const ol = /^(\s*)(\d+)([.)])\s+/.exec(lineBefore);
    let cont = '';
    if (cl) cont = `\n${cl[1]}${cl[2]} [ ] `;
    else if (ul) cont = `\n${ul[1]}${ul[2]} `;
    else if (ol) cont = `\n${ol[1]}${Number.parseInt(ol[2], 10) + 1}${ol[3]} `;
    if (cont) {
      e.preventDefault();
      const next = val.slice(0, start) + cont + val.slice(end);
      const cursor = start + cont.length;
      _draft.body = next;
      _dirty = true;
      _justSaved = false;
      ta.value = next;
      ta.selectionStart = ta.selectionEnd = cursor;
      renderPreviewOnly();
      renderFooterOnly();
      renderStatusText();
      scheduleAutosave();
    }
  }
}

function renderSidebar() {
  const el = document.getElementById('nt-sidebar');
  if (!el) return;
  const counts = _overview?.counts || { all: 0, pinned: 0, deleted: 0 };
  const canEditHousehold = Boolean(_overview?.me?.can_edit_household);
  const canCreate = Boolean(targetCreateNotebook());
  const personalNbs = notebooksList().filter((n) => n.scope === 'personal');
  const householdNbs = notebooksList().filter((n) => n.scope === 'household');
  const tags = tagsList();

  const renderNbRows = (list) =>
    list.map((nb) => {
      const active = _navMode === 'notebook' && _activeNotebookId === nb.id;
      return html`<div class="nt-nav-row">
        <button
          type="button"
          class="nt-nav-btn ${active ? 'is-active' : ''}"
          data-nt-nav="notebook"
          data-nt-nb="${nb.id}"
          aria-current="${active ? 'page' : 'false'}"
        >
          <span class="nt-nav-label">
            ${
              nb.locked
                ? lk.lockIcon(lk.isOpenHere(nb.id) ? 'open' : 'lock', 'nt-svg-s nt-nav-ic')
                : nb.mirror_enabled
                  ? html`<span class="nt-mirror-dot" title="${t('nt.mirror_on_badge', 'Mirrored to folder')}"></span>`
                  : ntIcon('book', 'nt-svg-s nt-nav-ic')
            }
            <span class="nt-nav-name">${nb.name}</span>
          </span>
          <span class="nt-nav-count">${formatNumber(nb.note_count || 0)}</span>
        </button>
      </div>`;
    });

  const renderForm = (scope) => {
    if (!_nbForm || _nbForm.mode !== 'create' || _nbForm.scope !== scope) return '';
    return html`<form class="nt-nb-form" data-nt-nb-form="1">
      <input
        type="text"
        class="nt-input"
        id="nt-nb-name-input"
        maxlength="80"
        value="${_nbForm.name}"
        placeholder="${t('nt.notebook_name_ph', 'Notebook name')}"
        aria-label="${t('nt.notebook_name_ph', 'Notebook name')}"
      />
      <div class="nt-nb-form-actions">
        <button type="button" class="nt-btn" data-nt-act="cancel-nb-form">${t('nt.cancel', 'Cancel')}</button>
        <button type="submit" class="nt-btn nt-btn-primary">${t('nt.create', 'Create')}</button>
      </div>
    </form>`;
  };

  el.innerHTML = html`
    <div class="nt-phone-top nt-phone-only">
      <h2 class="nt-phone-h1">${appTitle()}</h2>
    </div>

    <div class="nt-side-cta">
      <div class="nt-side-cta-row">
        <button
          type="button"
          id="nt-new-note-btn"
          class="nt-btn nt-btn-primary nt-new-note-btn"
          data-nt-act="new-note"
          ${!canCreate || _busy ? raw('disabled') : raw('')}
          title="${canCreate ? t('nt.new_note', 'New note') : t('nt.household_readonly', 'Only adults can edit Household notebooks')}"
        >
          ${ntIcon('plus', 'nt-svg-s')}
          <span>${t('nt.new_note', 'New note')}</span>
        </button>
        <button
          type="button"
          id="nt-templates-btn"
          class="nt-btn nt-tpl-toggle ${_tplOpen ? 'is-active' : ''}"
          data-nt-act="toggle-templates"
          aria-expanded="${_tplOpen ? 'true' : 'false'}"
          ${!canCreate || _busy ? raw('disabled') : raw('')}
          title="${canCreate ? t('nt.templates_title', 'Note templates') : t('nt.household_readonly', 'Only adults can edit Household notebooks')}"
        >
          ${ntIcon('template', 'nt-svg-xs')}
          <span>${t('nt.templates_short', 'Templates')}</span>
        </button>
      </div>
      ${
        _tplOpen
          ? html`<div class="nt-tpl-panel" role="region" aria-label="${t('nt.templates_title', 'Note templates')}">
              <div class="nt-tpl-group-label">${t('nt.tpl_builtin', 'Built-in')}</div>
              ${builtinTemplates().map(
                (tpl) => html`<button type="button" class="nt-tpl-item" data-nt-use-builtin="${tpl.id}">
                  <span>${tpl.name}</span>
                </button>`
              )}
              <div class="nt-tpl-group-label">${t('nt.tpl_custom', 'Saved')}</div>
              ${
                _templates.length
                  ? _templates.map(
                      (tpl) => html`<div class="nt-tpl-custom-row">
                        <button type="button" class="nt-tpl-item" data-nt-use-tpl="${tpl.id}">
                          <span>${tpl.name}</span>
                        </button>
                        <button
                          type="button"
                          class="nt-icon-btn nt-tpl-del"
                          data-nt-del-tpl="${tpl.id}"
                          ${!tpl.can_edit || _busy ? raw('disabled') : raw('')}
                          title="${tpl.can_edit ? t('nt.tpl_delete', 'Delete template') : t('nt.read_only', 'Read-only')}"
                          aria-label="${t('nt.tpl_delete', 'Delete template')}"
                        >${ntIcon('x', 'nt-svg-xxs')}</button>
                      </div>`
                    )
                  : html`<p class="nt-tpl-empty">${t('nt.tpl_empty_custom', 'No saved templates yet.')}</p>`
              }
            </div>`
          : ''
      }
    </div>

    <div class="nt-side-section">
      <button
        type="button"
        class="nt-nav-btn ${_navMode === 'all' ? 'is-active' : ''}"
        data-nt-nav="all"
        aria-current="${_navMode === 'all' ? 'page' : 'false'}"
      >
        <span class="nt-nav-label">
          ${ntIcon('note', 'nt-svg-s nt-nav-ic')}
          <span class="nt-nav-name">${t('nt.all_notes', 'All notes')}</span>
        </span>
        <span class="nt-nav-count">${formatNumber(counts.all || 0)}</span>
      </button>
      <button
        type="button"
        class="nt-nav-btn ${_navMode === 'pinned' ? 'is-active' : ''}"
        data-nt-nav="pinned"
        aria-current="${_navMode === 'pinned' ? 'page' : 'false'}"
      >
        <span class="nt-nav-label">
          ${ntIcon('pin', 'nt-svg-s nt-nav-ic')}
          <span class="nt-nav-name">${t('nt.pinned', 'Pinned')}</span>
        </span>
        <span class="nt-nav-count">${formatNumber(counts.pinned || 0)}</span>
      </button>
    </div>

    <div class="nt-side-section">
      <div class="nt-side-head">
        <div class="nt-side-head-text">
          <h2 class="nt-side-heading">${t('nt.my_notes', 'Mine')}</h2>
          <span class="nt-side-sub">${t('nt.only_you', 'Only you')}</span>
        </div>
        <button
          type="button"
          class="nt-side-add"
          data-nt-new-nb="personal"
          title="${t('nt.new_personal_nb', 'New personal notebook')}"
          aria-label="${t('nt.new_personal_nb', 'New personal notebook')}"
        >${ntIcon('plus', 'nt-svg-s')}</button>
      </div>
      ${renderNbRows(personalNbs)}
      ${renderForm('personal')}
    </div>

    <div class="nt-side-section">
      <div class="nt-side-head">
        <div class="nt-side-head-text">
          <h2 class="nt-side-heading">${t('nt.household', 'Household')}</h2>
          <span class="nt-side-sub">${t('nt.everyone_at_home', 'Everyone at home')}</span>
        </div>
        <button
          type="button"
          class="nt-side-add"
          data-nt-new-nb="household"
          ${!canEditHousehold ? raw('disabled') : raw('')}
          title="${canEditHousehold ? t('nt.new_household_nb', 'New household notebook') : t('nt.household_readonly', 'Only adults can edit Household notebooks')}"
          aria-label="${t('nt.new_household_nb', 'New household notebook')}"
        >${ntIcon('plus', 'nt-svg-s')}</button>
      </div>
      ${renderNbRows(householdNbs)}
      ${renderForm('household')}
    </div>

    ${
      tags.length
        ? html`<div class="nt-side-section">
            <div class="nt-side-head">
              <div class="nt-side-head-text">
                <h2 class="nt-side-heading">${t('nt.tags', 'Tags')}</h2>
              </div>
            </div>
            <div class="nt-tags-wrap">
              ${tags.map((tg) => {
                const active = _navMode === 'tag' && _activeTag === tg.name;
                return html`<button
                  type="button"
                  class="nt-tag-pill ${active ? 'is-active' : ''}"
                  data-nt-tag="${tg.name}"
                  aria-pressed="${active ? 'true' : 'false'}"
                >
                  <span>#${tg.name}</span>
                  <span class="nt-tag-count">${formatNumber(tg.count || 0)}</span>
                </button>`;
              })}
            </div>
          </div>`
        : ''
    }

    <div class="nt-side-footer">
      <button
        type="button"
        class="nt-foot-btn"
        data-nt-act="new-notebook-footer"
        title="${t('nt.new_notebook', 'New notebook')}"
      >
        ${ntIcon('plus', 'nt-svg-s')}
        <span>${t('nt.new_notebook', 'New notebook')}</span>
      </button>
      <div class="nt-side-io-row">
        <button
          type="button"
          class="nt-foot-btn"
          data-nt-act="import-md"
          ${!canCreate || _busy ? raw('disabled') : raw('')}
          title="${canCreate ? t('nt.import_md', 'Import .md') : t('nt.household_readonly', 'Only adults can edit Household notebooks')}"
        >
          ${ntIcon('upload', 'nt-svg-xs')}
          <span>${t('nt.import_short', 'Import')}</span>
        </button>
        <button
          type="button"
          class="nt-foot-btn"
          data-nt-act="export-all-zip"
          title="${t('nt.export_all_zip', 'Export all (.zip)')}"
        >
          ${ntIcon('download', 'nt-svg-xs')}
          <span>${t('nt.export_all_short', 'Export all')}</span>
        </button>
      </div>
      <button
        type="button"
        class="nt-nav-btn ${_navMode === 'deleted' ? 'is-active' : ''}"
        data-nt-nav="deleted"
        aria-current="${_navMode === 'deleted' ? 'page' : 'false'}"
        title="${t('nt.deleted_sub', 'Deleted notes stay recoverable here for 30 days.')}"
      >
        <span class="nt-nav-label">
          ${ntIcon('trash', 'nt-svg-s nt-nav-ic')}
          <span class="nt-nav-name">${t('nt.recently_deleted', 'Recently deleted')}</span>
        </span>
        <span class="nt-nav-count">${formatNumber(counts.deleted || 0)}</span>
      </button>
      <p class="nt-zero-wake">${t('nt.zero_wake_note', 'Stored on the system drive · never wakes sleeping disks')}</p>
    </div>
  `;
}

function renderList() {
  const itemsEl = document.getElementById('nt-list-items');
  const barSlot = document.getElementById('nt-nb-bar-slot');
  const controlsSlot = document.getElementById('nt-list-controls');
  const phoneTitleEl = document.getElementById('nt-phone-list-title');
  const clearBtn = document.getElementById('nt-search-clear');
  if (!itemsEl || !barSlot) return;
  const prevListScroll = itemsEl.scrollTop;

  const nb = activeNotebook();
  const canCreate = Boolean(targetCreateNotebook());
  const list = visibleNotes();
  const lockedHere = Boolean(nb && nb.locked && !lk.isOpenHere(nb.id));

  if (phoneTitleEl) phoneTitleEl.textContent = currentSectionLabel();
  if (clearBtn) clearBtn.hidden = !_search.trim();

  const phoneNewBtn = /** @type {HTMLButtonElement | null} */ (document.getElementById('nt-phone-new-btn'));
  if (phoneNewBtn) phoneNewBtn.disabled = !canCreate || _busy;

  if (controlsSlot) {
    controlsSlot.innerHTML =
      _navMode === 'deleted' || lockedHere
        ? ''
        : html`<div class="nt-list-controls">
            <div class="nt-filter-pills" role="group" aria-label="${t('nt.filter_label', 'Filter notes')}">
              <button
                type="button"
                class="nt-filter-pill ${_listFilter === 'all' ? 'is-active' : ''}"
                data-nt-filter="all"
                aria-pressed="${_listFilter === 'all' ? 'true' : 'false'}"
              >${t('nt.filter_all', 'All')}</button>
              <button
                type="button"
                class="nt-filter-pill ${_listFilter === 'pinned' ? 'is-active' : ''}"
                data-nt-filter="pinned"
                aria-pressed="${_listFilter === 'pinned' ? 'true' : 'false'}"
              >${t('nt.pinned', 'Pinned')}</button>
              <button
                type="button"
                class="nt-filter-pill ${_listFilter === 'checklists' ? 'is-active' : ''}"
                data-nt-filter="checklists"
                aria-pressed="${_listFilter === 'checklists' ? 'true' : 'false'}"
              >${t('nt.filter_checklists', 'Checklists')}</button>
            </div>
            <button
              type="button"
              class="nt-sort-btn"
              data-nt-act="toggle-sort"
              aria-label="${t('nt.sort_label', 'Sort notes')}"
              title="${t('nt.sort_label', 'Sort notes')}"
            >
              ${ntIcon('sort', 'nt-svg-xs')}
              <span>${_listSort === 'title' ? t('nt.sort_title', 'A–Z') : t('nt.sort_updated', 'Newest')}</span>
            </button>
          </div>`;
  }

  const renameBar =
    _nbForm && _nbForm.mode === 'rename' && nb && _nbForm.notebookId === nb.id
      ? html`<form class="nt-nb-form nt-nb-form-inline" data-nt-nb-form="1">
          <input
            type="text"
            class="nt-input"
            id="nt-nb-name-input"
            maxlength="80"
            value="${_nbForm.name}"
            aria-label="${t('nt.rename_notebook', 'Rename notebook')}"
          />
          <div class="nt-nb-form-actions">
            <button type="button" class="nt-btn" data-nt-act="cancel-nb-form">${t('nt.cancel', 'Cancel')}</button>
            <button type="submit" class="nt-btn nt-btn-primary">${t('nt.save', 'Save')}</button>
          </div>
        </form>`
      : '';

  const nbSiblingCount = nb ? notebooksList().filter((x) => x.scope === nb.scope).length : 0;

  barSlot.innerHTML = html`
    ${
      nb
        ? html`<div class="nt-nb-bar">
            <span class="nt-nb-bar-title">${nb.name}</span>
            ${lk.openLine(nb)}
            <div class="nt-nb-bar-acts">
              ${
                nb.locked
                  ? ''
                  : html`<button
                      type="button"
                      class="nt-ghost-btn"
                      data-nt-act="import-nb"
                      ${!nb.can_edit || _busy ? raw('disabled') : raw('')}
                      title="${nb.can_edit ? t('nt.import_md', 'Import .md') : t('nt.household_readonly', 'Only adults can edit Household notebooks')}"
                    >
                      ${ntIcon('upload', 'nt-svg-xs')}
                      <span>${t('nt.import_md', 'Import .md')}</span>
                    </button>`
              }
              ${
                lockedHere
                  ? ''
                  : html`<button
                      type="button"
                      class="nt-ghost-btn"
                      data-nt-act="export-nb-zip"
                      title="${t('nt.export_zip', 'Export .zip')}"
                    >
                      ${ntIcon('download', 'nt-svg-xs')}
                      <span>${t('nt.export_zip', 'Export .zip')}</span>
                    </button>`
              }
              <button
                type="button"
                class="nt-ghost-btn"
                data-nt-act="rename-nb"
                ${!nb.can_edit ? raw('disabled') : raw('')}
                title="${nb.can_edit ? t('nt.rename_notebook', 'Rename notebook') : t('nt.household_readonly', 'Only adults can edit Household notebooks')}"
              >${t('nt.rename', 'Rename')}</button>
              ${
                nb.locked
                  ? ''
                  : html`<button
                      type="button"
                      class="nt-ghost-btn ${nb.mirror_enabled ? 'is-active' : ''}"
                      data-nt-act="open-mirror"
                      ${!nb.can_edit ? raw('disabled') : raw('')}
                      title="${nb.can_edit ? t('nt.mirror_settings', 'Markdown folder mirror') : t('nt.household_readonly', 'Only adults can edit Household notebooks')}"
                    >
                      ${nb.mirror_enabled ? html`<span class="nt-mirror-dot"></span>` : ntIcon('folder', 'nt-svg-xs')}
                      <span>${t('nt.mirror_short', 'Mirror')}</span>
                    </button>`
              }
              ${nb.mirror_enabled ? '' : lk.barButtons(nb, _busy)}
              <button
                type="button"
                class="nt-ghost-btn is-danger"
                data-nt-act="delete-nb"
                ${!nb.can_edit || nbSiblingCount <= 1 ? raw('disabled') : raw('')}
                title="${!nb.can_edit ? t('nt.household_readonly', 'Only adults can edit Household notebooks') : nbSiblingCount <= 1 ? t('nt.last_notebook_hint', 'Keep at least one notebook in this section') : t('nt.delete_notebook', 'Delete notebook')}"
              >${t('nt.delete', 'Delete')}</button>
            </div>
          </div>`
        : ''
    }
    ${renameBar}
  `;

  itemsEl.innerHTML = html`
    ${
      lockedHere && nb
        ? lk.unlockPanel(nb)
        : _navMode === 'deleted'
          ? html`<div class="nt-empty">
            <p class="nt-empty-title">${t('nt.trash_viewing', 'Viewing Recently Deleted')}</p>
            <p class="nt-empty-sub">${t('nt.deleted_sub', 'Deleted notes stay recoverable here for 30 days.')}</p>
          </div>`
          : list.length
            ? list.map((n) => {
                const selected = n.id === _selectedId;
                const total = Number(n.checklist_total || 0);
                const done = Number(n.checklist_done || 0);
                const allDone = total > 0 && done >= total;
                return html`<button
                type="button"
                class="nt-card ${selected ? 'is-selected' : ''}"
                data-nt-select="${n.id}"
                aria-current="${selected ? 'true' : 'false'}"
              >
                <div class="nt-card-head">
                  <span class="nt-card-title">${n.title || t('nt.untitled', 'Untitled note')}</span>
                  ${
                    n.pinned
                      ? html`<span class="nt-pin-mark" title="${t('nt.pinned_badge', 'Pinned')}">
                          ${ntIcon('pin', 'nt-svg-xs')}
                          <span>${t('nt.pinned_badge', 'Pinned')}</span>
                        </span>`
                      : ''
                  }
                </div>
                <div class="nt-card-excerpt">${
                  _search.trim() && n.match_snippet
                    ? raw(renderHighlightedSnippet(n.match_snippet))
                    : plainExcerpt(n.excerpt) || t('nt.no_excerpt', 'No additional text')
                }</div>
                <div class="nt-card-meta">
                  <span class="nt-card-date">${formatNoteDate(n.updated_at)}</span>
                  ${
                    total > 0
                      ? html`<span class="nt-check-pill ${allDone ? 'is-done' : ''}">
                          ${t('nt.check_progress', '{done}/{total} done', {
                            done: formatNumber(done),
                            total: formatNumber(total),
                          })}
                        </span>`
                      : ''
                  }
                  ${(n.tags || []).slice(0, 2).map((tg) => html`<span class="nt-chip">#${tg}</span>`)}
                </div>
              </button>`;
              })
            : html`<div class="nt-empty">
              <p class="nt-empty-title">${t('nt.no_notes', 'No notes yet')}</p>
              <p class="nt-empty-sub">${t('nt.no_notes_sub', 'Create a note or try a different search filter.')}</p>
            </div>`
    }
  `;
  if (prevListScroll > 0) itemsEl.scrollTop = prevListScroll;
}

function renderDrawer() {
  if (lk.drawerOpen()) return lk.drawerHtml(activeNotebook());
  if (_drawer === 'none') return '';
  if (_drawer === 'history') {
    const canEdit = Boolean(_draft?.can_edit);
    return html`<aside class="nt-drawer" aria-label="${t('nt.history', 'Revision history')}">
      <div class="nt-drawer-head">
        <div class="nt-drawer-head-text">
          <h2 class="nt-drawer-title">${t('nt.history_count', 'History ({n, plural, one {# revision} other {# revisions}})', { n: _revisions.length })}</h2>
        </div>
        <button type="button" class="nt-icon-btn" data-nt-act="close-drawer" aria-label="${t('nt.close', 'Close')}">
          ${ntIcon('x', 'nt-svg-s')}
        </button>
      </div>
      <div class="nt-drawer-body">
        ${
          _revisions.length
            ? html`<ol class="nt-rev-timeline">
                ${_revisions.map(
                  (r) => html`<li class="nt-rev-item">
                    <div class="nt-rev-card">
                      <div class="nt-rev-meta">${formatDateTime(r.saved_at)}</div>
                      <div class="nt-rev-title">${r.title || t('nt.untitled', 'Untitled note')}</div>
                      <div class="nt-rev-excerpt">${r.excerpt || t('nt.no_excerpt', 'No additional text')}</div>
                      <div class="nt-rev-acts">
                        <button
                          type="button"
                          class="nt-btn nt-btn-sm ${_revDiffId === r.id ? 'is-active' : ''}"
                          data-nt-diff-rev="${r.id}"
                          aria-expanded="${_revDiffId === r.id ? 'true' : 'false'}"
                          title="${_revDiffId === r.id ? t('nt.hide_diff', 'Hide diff') : t('nt.compare', 'Compare')}"
                        >${_revDiffId === r.id ? t('nt.hide_diff', 'Hide diff') : t('nt.compare', 'Compare')}</button>
                        <button
                          type="button"
                          class="nt-btn nt-btn-primary nt-btn-sm"
                          data-nt-restore-rev="${r.id}"
                          ${!canEdit || _busy ? raw('disabled') : raw('')}
                          title="${canEdit ? t('nt.restore_rev', 'Restore this revision') : t('nt.read_only', 'Read-only')}"
                        >${t('nt.restore', 'Restore')}</button>
                      </div>
                      ${
                        _revDiffId === r.id
                          ? html`<div class="nt-rev-diff">
                              ${
                                _revDiffLoading
                                  ? html`<p class="nt-help">${t('nt.diff_loading', 'Loading diff…')}</p>`
                                  : _revDiff
                                    ? html`
                                        <div class="nt-diff-head">
                                          <span class="nt-diff-stat is-add">+${formatNumber(_revDiff.stats?.added || 0)}</span>
                                          <span class="nt-diff-stat is-del">−${formatNumber(_revDiff.stats?.removed || 0)}</span>
                                          ${
                                            _revDiff.title_changed
                                              ? html`<span class="nt-diff-title-note">${t('nt.diff_title_was', 'Title was: {title}', { title: _revDiff.revision?.title || t('nt.untitled', 'Untitled note') })}</span>`
                                              : ''
                                          }
                                        </div>
                                        ${
                                          (_revDiff.tags_added || []).length || (_revDiff.tags_removed || []).length
                                            ? html`<div class="nt-diff-tags">
                                                ${(_revDiff.tags_added || []).map((tg) => html`<span class="nt-diff-tag is-add">+#${tg}</span>`)}
                                                ${(_revDiff.tags_removed || []).map((tg) => html`<span class="nt-diff-tag is-del">−#${tg}</span>`)}
                                              </div>`
                                            : ''
                                        }
                                        ${
                                          (_revDiff.hunks || []).length
                                            ? (_revDiff.hunks || []).map(
                                                (hunk) => html`<div class="nt-diff-hunk">
                                                  ${(hunk.rows || []).map(
                                                    (row) => html`<div class="nt-diff-row is-${row.kind}">
                                                      <span class="nt-diff-sign">${row.kind === 'add' ? '+' : row.kind === 'del' ? '−' : ' '}</span>
                                                      <span class="nt-diff-text">${row.text || ' '}</span>
                                                    </div>`
                                                  )}
                                                </div>`
                                              )
                                            : !_revDiff.title_changed &&
                                                !(_revDiff.tags_added || []).length &&
                                                !(_revDiff.tags_removed || []).length
                                              ? html`<p class="nt-help">${t('nt.diff_none', 'No differences from current version.')}</p>`
                                              : ''
                                        }
                                        ${
                                          _revDiff.truncated
                                            ? html`<p class="nt-help">${t('nt.diff_truncated', 'Showing first 400 diff lines.')}</p>`
                                            : ''
                                        }
                                      `
                                    : ''
                              }
                            </div>`
                          : ''
                      }
                    </div>
                  </li>`
                )}
              </ol>`
            : html`<p class="nt-help">${t('nt.no_history', 'Automatic snapshots appear here after you edit this note.')}</p>`
        }
      </div>
    </aside>`;
  }

  if (_drawer === 'links') {
    const canEdit = Boolean(_draft?.can_edit);
    const outgoing = _noteLinks.noteId === _selectedId ? _noteLinks.outgoing : [];
    const backlinks = _noteLinks.noteId === _selectedId ? _noteLinks.backlinks : [];
    return html`<aside class="nt-drawer" aria-label="${t('nt.links_title', 'Links & Backlinks')}">
      <div class="nt-drawer-head">
        <div class="nt-drawer-head-text">
          <h2 class="nt-drawer-title">${t('nt.links_title', 'Links & Backlinks')}</h2>
        </div>
        <button type="button" class="nt-icon-btn" data-nt-act="close-drawer" aria-label="${t('nt.close', 'Close')}">
          ${ntIcon('x', 'nt-svg-s')}
        </button>
      </div>
      <div class="nt-drawer-body">
        <div class="nt-links-sec">
          <h3 class="nt-links-heading">${t('nt.backlinks', 'Backlinks')} (${formatNumber(backlinks.length)})</h3>
          ${
            backlinks.length
              ? backlinks.map(
                  (bl) => html`<button type="button" class="nt-link-card" data-nt-wiki-id="${bl.note_id}">
                    <div class="nt-link-card-title">${bl.title || t('nt.untitled', 'Untitled note')}</div>
                    <div class="nt-link-card-sub">${bl.notebook_name || (bl.scope === 'household' ? t('nt.household', 'Household') : t('nt.my_notes', 'Mine'))}</div>
                    ${bl.excerpt ? html`<div class="nt-link-card-excerpt">${bl.excerpt}</div>` : ''}
                  </button>`
                )
              : html`<p class="nt-help">${t('nt.no_backlinks', 'No other notes link here yet.')}</p>`
          }
        </div>
        <div class="nt-links-sec">
          <h3 class="nt-links-heading">${t('nt.outgoing_links', 'Outgoing links')} (${formatNumber(outgoing.length)})</h3>
          ${
            outgoing.length
              ? outgoing.map((ol) =>
                  ol.resolved && ol.note_id
                    ? html`<button type="button" class="nt-link-card" data-nt-wiki-id="${ol.note_id}">
                        <div class="nt-link-card-title">${ol.title || ol.target_title}</div>
                        <div class="nt-link-card-sub">${ol.notebook_name || (ol.scope === 'household' ? t('nt.household', 'Household') : t('nt.my_notes', 'Mine'))}</div>
                      </button>`
                    : html`<button
                        type="button"
                        class="nt-link-card is-missing"
                        data-nt-wiki-create="${ol.target_title}"
                        ${!canEdit || _busy ? raw('disabled') : raw('')}
                        title="${canEdit ? t('nt.wiki_create', 'Create note “{title}”', { title: ol.target_title }) : t('nt.wiki_readonly', 'Note does not exist (read-only)')}"
                      >
                        <div class="nt-link-card-title">${ol.target_title}</div>
                        <div class="nt-link-card-sub">${t('nt.wiki_missing', 'Not created yet')}</div>
                      </button>`
                )
              : html`<p class="nt-help">${t('nt.no_outgoing', 'No outgoing [[links]] in this note yet.')}</p>`
          }
        </div>
      </div>
    </aside>`;
  }

  if (_drawer === 'mirror' && _mirrorForm) {
    const nb = notebooksList().find((x) => x.id === _mirrorForm?.notebookId);
    const isOn = Boolean(nb?.mirror_enabled);
    return html`<aside class="nt-drawer" aria-label="${t('nt.mirror_settings', 'Markdown folder mirror')}">
      <div class="nt-drawer-head">
        <div class="nt-drawer-head-text">
          <h2 class="nt-drawer-title">${t('nt.mirror_settings', 'Markdown folder mirror')}</h2>
        </div>
        <button type="button" class="nt-icon-btn" data-nt-act="close-drawer" aria-label="${t('nt.close', 'Close')}">
          ${ntIcon('x', 'nt-svg-s')}
        </button>
      </div>
      <div class="nt-drawer-body">
        <div class="nt-mirror-status ${isOn ? 'is-on' : ''}">
          <span class="nt-mirror-status-dot"></span>
          <span>${isOn ? t('nt.mirror_status_on', 'Mirroring is on') : t('nt.mirror_status_off', 'Mirroring is off')}</span>
        </div>
        <p class="nt-help">
          ${t('nt.mirror_help', 'Optionally mirror notes in "{name}" as .md files into a share folder. Drives are never woken unless mirroring is turned on.', { name: nb?.name || '' })}
        </p>
        <label class="nt-check-toggle">
          <input
            type="checkbox"
            id="nt-mirror-enabled"
            ${_mirrorForm.enabled ? raw('checked') : raw('')}
          />
          <span>${t('nt.mirror_enable', 'Mirror notebook to .md folder')}</span>
        </label>
        <label class="nt-field">
          <span class="nt-field-label">${t('nt.mirror_folder', 'Share folder path')}</span>
          <input
            type="text"
            id="nt-mirror-path"
            class="nt-input"
            value="${_mirrorForm.folderPath}"
            placeholder="${t('nt.mirror_folder_ph', '/mnt/user/Documents/Notes')}"
          />
        </label>
        <div class="nt-drawer-acts">
          <button
            type="button"
            class="nt-btn nt-btn-primary"
            data-nt-act="save-mirror"
            ${_busy ? raw('disabled') : raw('')}
            title="${t('nt.mirror_save', 'Save mirror settings')}"
          >${t('nt.save', 'Save')}</button>
          <button
            type="button"
            class="nt-btn"
            data-nt-act="sync-mirror"
            ${_busy || !nb?.mirror_enabled ? raw('disabled') : raw('')}
            title="${nb?.mirror_enabled ? t('nt.mirror_sync_now', 'Sync all notes now') : t('nt.mirror_enable_first', 'Enable and save mirroring first')}"
          >${t('nt.sync_now', 'Sync now')}</button>
        </div>
      </div>
    </aside>`;
  }
  return '';
}

function renderTrashPane() {
  return html`<div class="nt-trash-pane">
    <div class="nt-trash-head">
      <div class="nt-trash-head-left">
        <button type="button" class="nt-back-btn nt-phone-only" data-nt-step-to="nav">
          ${ntIcon('back', 'nt-svg-s')}
          <span>${t('nt.back_notebooks', 'Notebooks')}</span>
        </button>
        <div>
          <h2 class="nt-trash-title">${t('nt.recently_deleted', 'Recently deleted')}</h2>
          <p class="nt-help">${t('nt.deleted_sub', 'Deleted notes stay recoverable here for 30 days.')}</p>
        </div>
      </div>
      <button
        type="button"
        class="nt-btn nt-btn-danger"
        data-nt-act="empty-deleted"
        ${!_deleted.length || _busy ? raw('disabled') : raw('')}
        title="${_deleted.length ? t('nt.empty_deleted', 'Empty') : t('nt.no_deleted', 'Recently Deleted is empty')}"
      >${t('nt.empty_deleted', 'Empty')}</button>
    </div>
    ${
      _deleted.length
        ? html`<div class="nt-trash-list">
            ${_deleted.map(
              (item) => html`<div class="nt-trash-item">
                <div class="nt-trash-info">
                  <span class="nt-card-title">${item.title || t('nt.untitled', 'Untitled note')}</span>
                  <span class="nt-rev-meta">${item.notebook_name || ''} · ${formatDateTime(item.deleted_at)}</span>
                </div>
                <div class="nt-trash-acts">
                  <button
                    type="button"
                    class="nt-btn"
                    data-nt-restore-del="${item.id}"
                    ${_busy ? raw('disabled') : raw('')}
                    title="${t('nt.restore', 'Restore')}"
                  >${t('nt.restore', 'Restore')}</button>
                  <button
                    type="button"
                    class="nt-btn nt-btn-danger"
                    data-nt-purge-del="${item.id}"
                    ${_busy ? raw('disabled') : raw('')}
                    title="${t('nt.delete_forever', 'Delete forever')}"
                  >${t('nt.delete_forever', 'Delete forever')}</button>
                </div>
              </div>`
            )}
          </div>`
        : html`<div class="nt-empty">
            <p class="nt-empty-title">${t('nt.no_deleted', 'Recently Deleted is empty')}</p>
            <p class="nt-empty-sub">${t('nt.deleted_sub', 'Deleted notes stay recoverable here for 30 days.')}</p>
          </div>`
    }
  </div>`;
}

function renderDetail() {
  const el = document.getElementById('nt-detail-pane');
  if (!el) return;

  const canRetryBody = Boolean(
    _bodyLoadFailedId && _draft && _draft.id === _bodyLoadFailedId && _draft.body_loaded === false
  );
  const errBanner = _errorMsg
    ? html`<div class="nt-banner-error" role="alert">
        <span>${_errorMsg}</span>
        ${
          canRetryBody
            ? html`<button type="button" class="nt-btn nt-btn-sm" data-nt-act="retry-note-body">${t('ui.retry', 'Retry')}</button>`
            : ''
        }
        <button type="button" class="nt-icon-btn" data-nt-act="dismiss-error" aria-label="${t('nt.close', 'Close')}">
          ${ntIcon('x', 'nt-svg-s')}
        </button>
      </div>`
    : '';

  if (_navMode === 'deleted') {
    el.innerHTML = html`${errBanner}${renderTrashPane()}`;
    return;
  }

  if (!_draft) {
    const canCreate = Boolean(targetCreateNotebook());
    el.innerHTML = html`${errBanner}
      <div class="nt-toolbar nt-phone-only">
        <button type="button" class="nt-back-btn" data-nt-step-to="list">
          ${ntIcon('back', 'nt-svg-s')}
          <span>${t('nt.back_notes', 'Notes')}</span>
        </button>
      </div>
      <div class="nt-workspace">
        <div class="nt-empty">
          <h2 class="nt-empty-title">${t('nt.pick_note', 'Select a note')}</h2>
          <p class="nt-empty-sub">${t('nt.pick_note_sub', 'Choose a note from the list or start a new Markdown note.')}</p>
          ${
            canCreate
              ? html`<div class="nt-empty-actions">
                  <button type="button" class="nt-btn nt-btn-primary" data-nt-act="new-note">
                    ${ntIcon('plus', 'nt-svg-s')}
                    <span>${t('nt.starter_blank', 'Blank note')}</span>
                  </button>
                  <button type="button" class="nt-btn" data-nt-use-builtin="builtin-checklist">
                    ${ntIcon('checklist', 'nt-svg-s')}
                    <span>${t('nt.tpl_checklist_name', 'Checklist')}</span>
                  </button>
                  <button type="button" class="nt-btn" data-nt-use-builtin="builtin-meeting">
                    ${ntIcon('template', 'nt-svg-s')}
                    <span>${t('nt.tpl_meeting_name', 'Meeting notes')}</span>
                  </button>
                  <button type="button" class="nt-btn" data-nt-act="import-md">
                    ${ntIcon('upload', 'nt-svg-s')}
                    <span>${t('nt.import_md', 'Import Markdown')}</span>
                  </button>
                </div>`
              : ''
          }
        </div>
        <div id="nt-drawer-slot" class="nt-drawer-slot">${renderDrawer()}</div>
      </div>`;
    return;
  }

  const canEdit = Boolean(_draft.can_edit);
  const showEditor = _viewMode === 'edit' || _viewMode === 'split';
  const showPreview = _viewMode === 'preview' || _viewMode === 'split';
  const gridCls = _viewMode === 'split' ? 'nt-editor-grid is-split' : 'nt-editor-grid is-single';
  const noteNb = notebooksList().find((x) => x.id === _draft?.notebook_id);
  const mirrorOn = Boolean(noteNb?.mirror_enabled);
  const canCreate = Boolean(targetCreateNotebook());
  const canEditHousehold = Boolean(_overview?.me?.can_edit_household);
  const personalNbs = notebooksList().filter((n) => n.scope === 'personal');
  const householdNbs = notebooksList().filter((n) => n.scope === 'household');
  const backlinkCount =
    _noteLinks.noteId === _draft.id ? _noteLinks.backlinks.length : Number(_draft.backlink_count || 0);
  const lockedNote = Boolean(_draft.locked); // no links, history, copies or templates: they would leave it readable

  el.innerHTML = html`
    ${errBanner}
    <div class="nt-toolbar">
      <div class="nt-toolbar-left">
        <button type="button" class="nt-back-btn nt-phone-only" data-nt-step-to="list">
          ${ntIcon('back', 'nt-svg-s')}
          <span>${t('nt.back_notes', 'Notes')}</span>
        </button>
        <div class="nt-crumb">
          <select
            id="nt-nb-select"
            class="nt-crumb-select"
            aria-label="${t('nt.move_notebook', 'Move to notebook')}"
            ${!canEdit || _busy || lockedNote ? raw('disabled') : raw('')}
            title="${lockedNote ? lk.say.stays() : canEdit ? t('nt.move_notebook', 'Move to notebook') : t('nt.read_only', 'Read-only')}"
          >
            ${
              personalNbs.length
                ? html`<optgroup label="${t('nt.my_notes', 'Mine')}">
                    ${personalNbs.map(
                      (nb) => html`<option
                        value="${nb.id}"
                        ${nb.id === _draft.notebook_id ? raw('selected') : raw('')}
                        ${(!nb.can_edit || nb.locked) && nb.id !== _draft.notebook_id ? raw('disabled') : raw('')}
                      >${nb.name}</option>`
                    )}
                  </optgroup>`
                : ''
            }
            ${
              householdNbs.length
                ? html`<optgroup label="${t('nt.household', 'Household')}">
                    ${householdNbs.map(
                      (nb) => html`<option
                        value="${nb.id}"
                        ${nb.id === _draft.notebook_id ? raw('selected') : raw('')}
                        ${!nb.can_edit && nb.id !== _draft.notebook_id ? raw('disabled') : raw('')}
                      >${nb.name}</option>`
                    )}
                  </optgroup>`
                : ''
            }
          </select>
        </div>
        <span id="nt-save-status" class="nt-status">${renderStatusHtml()}</span>
      </div>
      <div class="nt-toolbar-right">
        <div class="nt-seg" role="group" aria-label="${t('nt.view_mode', 'Editor view')}">
          <button
            type="button"
            class="nt-seg-btn ${_viewMode === 'edit' ? 'is-active' : ''}"
            data-nt-view="edit"
            aria-pressed="${_viewMode === 'edit' ? 'true' : 'false'}"
          >${t('nt.mode_edit', 'Write')}</button>
          <button
            type="button"
            class="nt-seg-btn ${_viewMode === 'preview' ? 'is-active' : ''}"
            data-nt-view="preview"
            aria-pressed="${_viewMode === 'preview' ? 'true' : 'false'}"
          >${t('nt.mode_preview', 'Preview')}</button>
          <button
            type="button"
            class="nt-seg-btn ${_viewMode === 'split' ? 'is-active' : ''}"
            data-nt-view="split"
            data-mobile-overflow="1"
            aria-pressed="${_viewMode === 'split' ? 'true' : 'false'}"
          >${t('nt.mode_split', 'Split')}</button>
        </div>

        <div class="nt-tool-group">
          <button
            type="button"
            class="nt-ghost-btn ${_draft.pinned ? 'is-active' : ''}"
            data-nt-act="pin"
            data-mobile-overflow="1"
            aria-pressed="${_draft.pinned ? 'true' : 'false'}"
            ${!canEdit || _busy ? raw('disabled') : raw('')}
            title="${canEdit ? (_draft.pinned ? t('nt.unpin', 'Unpin note') : t('nt.pin', 'Pin note')) : t('nt.read_only', 'Read-only')}"
          >
            ${ntIcon('pin', 'nt-svg-xs')}
            <span>${_draft.pinned ? t('nt.pinned_badge', 'Pinned') : t('nt.pin_short', 'Pin')}</span>
          </button>
          ${
            lockedNote
              ? ''
              : html`<button
            type="button"
            class="nt-ghost-btn ${_drawer === 'links' ? 'is-active' : ''}"
            data-nt-act="toggle-links"
            data-mobile-overflow="1"
            aria-pressed="${_drawer === 'links' ? 'true' : 'false'}"
            title="${t('nt.links_title', 'Links & Backlinks')}"
          >
            ${ntIcon('link', 'nt-svg-xs')}
            <span>${t('nt.links_short', 'Links')}</span>
            ${backlinkCount > 0 ? html`<span class="nt-link-badge">${formatNumber(backlinkCount)}</span>` : ''}
          </button>
          <button
            type="button"
            class="nt-ghost-btn ${_drawer === 'history' ? 'is-active' : ''}"
            data-nt-act="toggle-history"
            data-mobile-overflow="1"
            aria-pressed="${_drawer === 'history' ? 'true' : 'false'}"
            title="${t('nt.history', 'Revision history')}"
          >
            ${ntIcon('history', 'nt-svg-xs')}
            <span>${t('nt.history_short', 'History')}</span>
          </button>
          <button
            type="button"
            class="nt-ghost-btn"
            data-nt-act="duplicate-note"
            data-mobile-overflow="1"
            ${!canCreate || _busy ? raw('disabled') : raw('')}
            title="${canCreate ? t('nt.duplicate', 'Duplicate') : t('nt.read_only', 'Read-only')}"
          >
            ${ntIcon('copy', 'nt-svg-xs')}
            <span>${t('nt.duplicate', 'Duplicate')}</span>
          </button>`
          }
          <button
            type="button"
            class="nt-ghost-btn"
            data-nt-act="export-md"
            data-mobile-overflow="1"
            title="${t('nt.export_md', 'Export as .md')}"
          >
            ${ntIcon('download', 'nt-svg-xs')}
            <span>${t('nt.export_plain', 'Export')}</span>
          </button>
          ${
            lockedNote
              ? ''
              : html`<details class="nt-more-menu" id="nt-more-menu">
            <summary class="nt-ghost-btn" title="${t('nt.more_actions', 'More')}">
              ${ntIcon('more', 'nt-svg-xs')}
              <span>${t('nt.more_actions', 'More')}</span>
            </summary>
            <div class="nt-more-pop">
              <button
                type="button"
                class="nt-ghost-btn nt-menu-item ${_saveTplForm ? 'is-active' : ''}"
                data-nt-act="open-save-tpl"
                data-mobile-overflow="1"
                aria-pressed="${_saveTplForm ? 'true' : 'false'}"
                ${_busy ? raw('disabled') : raw('')}
                title="${t('nt.tpl_save', 'Save as template')}"
              >
                ${ntIcon('template', 'nt-svg-xs')}
                <span>${t('nt.tpl_save_short', 'Template')}</span>
              </button>
              <button
                type="button"
                class="nt-ghost-btn nt-menu-item ${_drawer === 'mirror' || mirrorOn ? 'is-active' : ''}"
                data-nt-act="open-note-mirror"
                data-mobile-overflow="1"
                aria-pressed="${_drawer === 'mirror' ? 'true' : 'false'}"
                ${!canEdit ? raw('disabled') : raw('')}
                title="${canEdit ? t('nt.mirror_settings', 'Markdown folder mirror') : t('nt.read_only', 'Read-only')}"
              >
                ${mirrorOn ? html`<span class="nt-mirror-dot"></span>` : ntIcon('folder', 'nt-svg-xs')}
                <span>${t('nt.mirror_short', 'Mirror')}</span>
              </button>
              ${
                canOpen('docs', currentUser()) && canEdit
                  ? html`<button
                      type="button"
                      class="nt-ghost-btn nt-menu-item"
                      data-nt-act="export-to-docs"
                      data-mobile-overflow="1"
                      ${_busy ? raw('disabled') : raw('')}
                      title="${t('nt.export_to_docs', 'Export to Docs')}"
                    >
                      ${ntIcon('note', 'nt-svg-xs')}
                      <span>${t('nt.export_to_docs', 'Export to Docs')}</span>
                    </button>`
                  : ''
              }
            </div>
          </details>`
          }
          <button
            type="button"
            class="nt-ghost-btn is-danger"
            data-nt-act="delete-note"
            data-mobile-overflow="1"
            data-mobile-destructive="1"
            ${!canEdit || _busy ? raw('disabled') : raw('')}
            title="${lockedNote ? lk.say.deleteNote() : canEdit ? t('nt.delete_note', 'Move note to Recently Deleted') : t('nt.read_only', 'Read-only')}"
          >
            ${ntIcon('trash', 'nt-svg-xs')}
            <span>${t('nt.delete', 'Delete')}</span>
          </button>
        </div>
      </div>
    </div>

    ${
      _saveTplForm
        ? html`<form class="nt-save-tpl-bar" data-nt-tpl-form="1">
            <input
              type="text"
              id="nt-tpl-name-input"
              class="nt-input"
              maxlength="80"
              value="${_saveTplForm.name}"
              placeholder="${t('nt.tpl_name_ph', 'Template name')}"
              aria-label="${t('nt.tpl_name_ph', 'Template name')}"
            />
            <select
              id="nt-tpl-scope-select"
              class="nt-crumb-select"
              aria-label="${t('nt.tpl_save', 'Save as template')}"
            >
              <option value="personal" ${_saveTplForm.scope === 'personal' ? raw('selected') : raw('')}>${t('nt.my_notes', 'Mine')}</option>
              <option
                value="household"
                ${_saveTplForm.scope === 'household' ? raw('selected') : raw('')}
                ${!canEditHousehold ? raw('disabled') : raw('')}
              >${t('nt.household', 'Household')}</option>
            </select>
            <button type="button" class="nt-btn nt-btn-sm" data-nt-act="cancel-save-tpl">${t('nt.cancel', 'Cancel')}</button>
            <button type="submit" class="nt-btn nt-btn-primary nt-btn-sm" ${_busy ? raw('disabled') : raw('')} title="${t('nt.save', 'Save')}">${t('nt.save', 'Save')}</button>
          </form>`
        : ''
    }
    <div class="nt-workspace">
      <div class="nt-canvas-col">
        <div class="nt-editor-head ${_viewMode === 'split' ? '' : 'is-measure'}">
          <input
            type="text"
            id="nt-title-input"
            class="nt-title-input"
            maxlength="240"
            value="${_draft.title}"
            placeholder="${t('nt.title_ph', 'Note title')}"
            aria-label="${t('nt.title_ph', 'Note title')}"
            ${!canEdit ? raw('readonly') : raw('')}
          />
          <div id="nt-tag-bar" class="nt-tag-bar">${renderTagBarMarkup()}</div>
          ${
            canEdit && showEditor
              ? html`<div class="nt-fmt-bar" role="toolbar" aria-label="${t('nt.fmt_bar', 'Formatting')}">
                  <button type="button" class="nt-fmt-btn" data-nt-fmt="heading" title="${t('nt.fmt_heading', 'Heading')}">
                    ${ntIcon('heading', 'nt-svg-xs')}
                    <span>${t('nt.fmt_heading', 'Heading')}</span>
                  </button>
                  <button type="button" class="nt-fmt-btn" data-nt-fmt="bold" title="${t('nt.fmt_bold', 'Bold')}">
                    ${ntIcon('bold', 'nt-svg-xs')}
                    <span>${t('nt.fmt_bold', 'Bold')}</span>
                  </button>
                  <button type="button" class="nt-fmt-btn" data-nt-fmt="italic" title="${t('nt.fmt_italic', 'Italic')}">
                    ${ntIcon('italic', 'nt-svg-xs')}
                    <span>${t('nt.fmt_italic', 'Italic')}</span>
                  </button>
                  <button type="button" class="nt-fmt-btn" data-nt-act="add-check" title="${t('nt.insert_checklist', 'Insert checklist item')}">
                    ${ntIcon('checklist', 'nt-svg-xs')}
                    <span>${t('nt.checklist_short', 'Checklist')}</span>
                  </button>
                  <button type="button" class="nt-fmt-btn" data-nt-fmt="code" title="${t('nt.fmt_code', 'Code')}">
                    ${ntIcon('code', 'nt-svg-xs')}
                    <span>${t('nt.fmt_code', 'Code')}</span>
                  </button>
                  <button type="button" class="nt-fmt-btn" data-nt-fmt="link" title="${t('nt.fmt_link', 'Link')}">
                    ${ntIcon('link', 'nt-svg-xs')}
                    <span>${t('nt.fmt_link', 'Link')}</span>
                  </button>
                  <button type="button" class="nt-fmt-btn" data-nt-fmt="table" title="${t('nt.fmt_table', 'Table')}">
                    ${ntIcon('table', 'nt-svg-xs')}
                    <span>${t('nt.fmt_table', 'Table')}</span>
                  </button>
                  <button type="button" class="nt-fmt-btn" data-nt-act="insert-image" title="${t('nt.insert_image', 'Insert image')}">
                    ${ntIcon('image', 'nt-svg-xs')}
                    <span>${t('nt.image_short', 'Image')}</span>
                  </button>
                </div>`
              : ''
          }
        </div>

        <div id="nt-outline-slot" class="nt-outline-slot">${renderOutlineMarkup()}</div>
        <div class="${gridCls}">
          ${
            showEditor
              ? html`<div id="nt-editor" class="nt-editor-pane">
                  <textarea
                    id="nt-body-input"
                    class="nt-textarea"
                    placeholder="${t('nt.body_ph', 'Write in Markdown… Use - [ ] for interactive checklists and #tags.')}"
                    aria-label="${t('nt.body_label', 'Note content')}"
                    ${!canEdit ? raw('readonly') : raw('')}
                  >${_draft.body}</textarea>
                  <div id="nt-wiki-ac-slot" class="nt-wiki-ac-slot"></div>
                </div>`
              : ''
          }
          ${
            showPreview
              ? html`<div id="nt-preview-pane" class="nt-preview" role="region" aria-label="${t('nt.preview_label', 'Note preview')}">${raw(renderNotePreviewHtml(_draft.body || '', canEdit))}</div>`
              : ''
          }
        </div>
        <div id="nt-assets-strip" class="nt-assets-strip" role="region" aria-label="${t('nt.images_attached', 'Attached images')}">${renderAssetsStripMarkup()}</div>
        ${
          showEditor && canEdit
            ? html`<div class="nt-kbd-bar" role="toolbar" aria-label="${t('nt.fmt_bar', 'Formatting')}">
                <button type="button" class="nt-kbd-key" data-nt-fmt="heading" title="${t('nt.fmt_heading', 'Heading')}" aria-label="${t('nt.fmt_heading', 'Heading')}">#</button>
                <button type="button" class="nt-kbd-key" data-nt-fmt="bold" title="${t('nt.fmt_bold', 'Bold')}" aria-label="${t('nt.fmt_bold', 'Bold')}">B</button>
                <button type="button" class="nt-kbd-key" data-nt-fmt="italic" title="${t('nt.fmt_italic', 'Italic')}" aria-label="${t('nt.fmt_italic', 'Italic')}">I</button>
                <button type="button" class="nt-kbd-key" data-nt-act="add-check" title="${t('nt.insert_checklist', 'Insert checklist item')}" aria-label="${t('nt.insert_checklist', 'Insert checklist item')}">${raw(CHECK_SQUARE_ICON_HTML)}</button>
                <button type="button" class="nt-kbd-key" data-nt-fmt="bullet" title="${t('nt.kbd_list', 'List')}" aria-label="${t('nt.kbd_list', 'List')}">${t('nt.kbd_list', 'List')}</button>
                <button type="button" class="nt-kbd-key" data-nt-fmt="link" title="${t('nt.fmt_link', 'Link')}" aria-label="${t('nt.fmt_link', 'Link')}">${t('nt.fmt_link', 'Link')}</button>
                <button type="button" class="nt-kbd-key" data-nt-fmt="wikilink" title="${t('nt.links_title', 'Links & Backlinks')}" aria-label="${t('nt.links_title', 'Links & Backlinks')}">[[ ]]</button>
                <button type="button" class="nt-kbd-key" data-nt-fmt="code" title="${t('nt.fmt_code', 'Code')}" aria-label="${t('nt.fmt_code', 'Code')}">&lt;/&gt;</button>
                <button type="button" class="nt-kbd-key" data-nt-fmt="table" title="${t('nt.fmt_table', 'Table')}" aria-label="${t('nt.fmt_table', 'Table')}">${t('nt.fmt_table', 'Table')}</button>
                <button type="button" class="nt-kbd-key" data-nt-act="insert-image" title="${t('nt.insert_image', 'Insert image')}" aria-label="${t('nt.insert_image', 'Insert image')}">${ntIcon('image', 'nt-svg-s')}</button>
                <button type="button" class="nt-kbd-key" data-nt-kbd="undo" title="${t('nt.kbd_undo', 'Undo')}" aria-label="${t('nt.kbd_undo', 'Undo')}">${t('nt.kbd_undo', 'Undo')}</button>
                <button type="button" class="nt-kbd-key${_focusMode ? ' is-active' : ''}" data-nt-act="toggle-focus" aria-pressed="${_focusMode ? 'true' : 'false'}" title="${t('nt.focus_mode', 'Focus')}">${t('nt.focus_mode', 'Focus')}</button>
              </div>`
            : ''
        }
        <div id="nt-footer-bar" class="nt-footer-bar">${renderFooterMarkup()}</div>
      </div>
      <div id="nt-drawer-slot" class="nt-drawer-slot">${renderDrawer()}</div>
    </div>
  `;
  _overflowBar?.destroy();
  _overflowBar = attachMobileOverflowBar(/** @type {HTMLElement | null} */ (el.querySelector('.nt-toolbar-right')));
  hydrateLockedImages(el);
}

function renderAll() {
  if (_previewTimer) {
    clearTimeout(_previewTimer);
    _previewTimer = null;
  }
  renderSidebar();
  renderList();
  renderDetail();
  syncPhoneHeader();
}

/* --- Window lifecycle & events ---------------------------------------------------------------- */

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  const ctl = (act, cls, key, words) =>
    html`<button type="button" class="win-btn ${cls}" data-ntw="${act}" title="${t(key, words)}" data-i18n-title="${key}" aria-label="${t(key, words)}" data-i18n-aria-label="${key}"></button>`;
  document.body.insertAdjacentHTML(
    'beforeend',
    html`<div id="${WIN_ID}" class="os-window notes-window" role="dialog" aria-labelledby="nt-win-title" data-phone-head="1">
      <div class="os-window-header">
        <div class="os-window-title">
          <svg class="ic nt-ic" aria-hidden="true"><use href="${ICON}"/></svg>
          <span id="nt-win-title" data-i18n="nt.title">${appTitle()}</span>
        </div>
        <div class="os-window-controls">
          ${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}
          ${ctl('max', 'max-btn', 'ui.maximize', 'Maximize')}
          ${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}
        </div>
      </div>
      <div id="nt-shell" class="nt-shell" data-nt-step="${_phoneStep}">
        <nav id="nt-sidebar" class="nt-sidebar" aria-label="${t('nt.notebooks_nav', 'Notebooks')}"></nav>
        <section id="nt-list-pane" class="nt-list-pane" data-phone-pane="list" aria-label="${t('nt.notes_list', 'Notes list')}">
          <div class="nt-phone-list-head nt-phone-only">
            <button type="button" class="nt-back-btn" data-nt-step-to="nav">
              ${ntIcon('back', 'nt-svg-s')}
              <span>${t('nt.back_notebooks', 'Notebooks')}</span>
            </button>
            <strong id="nt-phone-list-title" class="nt-phone-list-title">${appTitle()}</strong>
            <button
              type="button"
              id="nt-phone-new-btn"
              class="nt-btn nt-btn-primary nt-btn-sm"
              data-nt-act="new-note"
              title="${t('nt.new_note', 'New note')}"
            >
              ${ntIcon('plus', 'nt-svg-xs')}
              <span>${t('nt.new_note_short', 'Note')}</span>
            </button>
          </div>
          <div class="nt-list-top">
            <div class="nt-search-wrap">
              ${ntIcon('search', 'nt-svg-s nt-search-ic')}
              <input
                type="search"
                id="nt-search-input"
                class="nt-search"
                value=""
                placeholder="${t('nt.search_ph', 'Search notes…')}"
                aria-label="${t('nt.search_ph', 'Search notes…')}"
              />
              <button
                type="button"
                id="nt-search-clear"
                class="nt-search-clear"
                data-nt-act="clear-search"
                aria-label="${t('nt.clear_search', 'Clear search')}"
                hidden
              >${ntIcon('x', 'nt-svg-xs')}</button>
            </div>
          </div>
          <div id="nt-list-controls"></div>
          <div id="nt-nb-bar-slot"></div>
          <div id="nt-list-items" class="nt-list"></div>
        </section>
        <section id="nt-detail-pane" class="nt-detail-pane" data-phone-pane="detail" aria-label="${t('nt.editor_region', 'Note editor')}"></section>
        <input
          type="file"
          id="nt-import-input"
          class="nt-sr-only"
          accept=".md,.markdown,.txt,text/markdown,text/plain"
          aria-label="${t('nt.import_md', 'Import .md')}"
          multiple
        />
        <input
          type="file"
          id="nt-image-input"
          class="nt-sr-only"
          accept="image/png,image/jpeg,image/webp,image/gif,image/heic,image/heif,.png,.jpg,.jpeg,.webp,.gif,.heic,.heif"
          aria-label="${t('nt.insert_image', 'Insert image')}"
          multiple
        />
      </div>
      <div id="nt-lightbox-slot"></div>
    </div>`
  );
  win = document.getElementById(WIN_ID);
  if (!win) return null;
  const header = win.querySelector('.os-window-header');
  if (header) makeDraggable?.(win, header, DOCK_ID);
  /** @type {any} */ (win).pageBack = () => {
    if (_lightbox) {
      closeLightbox();
      return true;
    }
    if (_focusMode) {
      _focusMode = false;
      syncChromeFromState();
      syncPhoneHeader();
      return true;
    }
    if (_drawer !== 'none') {
      _drawer = 'none';
      renderDrawerOnly();
      syncPhoneHeader();
      return true;
    }
    if (_outlineOpen) {
      _outlineOpen = false;
      renderDetail();
      return true;
    }
    if (_phoneStep === 'detail' || _phoneStep === 'nav') {
      setPhoneStep('list');
      return true;
    }
    return false;
  };
  win.addEventListener('mousedown', (ev) => {
    const tEl = ev.target instanceof Element ? ev.target : null;
    if (tEl?.closest('.nt-kbd-key')) ev.preventDefault();
  });
  bindWindowEvents(win);
  return win;
}

/** What the lock module may do in this window. */
function lockCtx() {
  return {
    notebook: () => activeNotebook(),
    rerender: () => renderAll(),
    reload: () => loadOverview(),
    toast: (msg, kind = 'error') => showToast(msg, kind),
    isDirty: () => Boolean(_dirty && _draft && _draft.can_edit),
    beforeLeave: async () => {
      if (_dirty && !(await saveDraftNow({ silent: true }))) return false;
      revokeLockedImageUrls();
      _selectedId = '';
      syncDraftFromNote(null);
      return true;
    },
    onRelock: () => {
      revokeLockedImageUrls();
      _noteAssets = [];
      _noteAssetsId = '';
      _noteAssetsSeq += 1;
    },
  };
}

function bindWindowEvents(win) {
  win.addEventListener('submit', (e) => {
    const lockForm = e.target instanceof Element ? e.target.closest('[data-ntl-form], [data-ntl-open-form]') : null;
    if (lockForm instanceof HTMLFormElement) {
      e.preventDefault();
      void lk.handleSubmit(lockForm, lockCtx());
      return;
    }
    const tplForm = e.target instanceof Element ? e.target.closest('[data-nt-tpl-form]') : null;
    if (tplForm) {
      e.preventDefault();
      const input = /** @type {HTMLInputElement | null} */ (tplForm.querySelector('#nt-tpl-name-input'));
      const sel = /** @type {HTMLSelectElement | null} */ (tplForm.querySelector('#nt-tpl-scope-select'));
      if (_saveTplForm) {
        if (input) _saveTplForm.name = input.value;
        if (sel) _saveTplForm.scope = sel.value === 'household' ? 'household' : 'personal';
      }
      void submitSaveTemplate();
      return;
    }
    const form = e.target instanceof Element ? e.target.closest('[data-nt-nb-form]') : null;
    if (!form) return;
    e.preventDefault();
    const input = /** @type {HTMLInputElement | null} */ (form.querySelector('#nt-nb-name-input'));
    if (_nbForm && input) _nbForm.name = input.value;
    void submitNotebookForm();
  });

  win.addEventListener('input', (e) => {
    const target = e.target;
    if (!(target instanceof HTMLElement)) return;
    if (target.id === 'nt-search-input' && target instanceof HTMLInputElement) {
      _search = target.value;
      const clearBtn = document.getElementById('nt-search-clear');
      if (clearBtn) clearBtn.hidden = !_search.trim();
      if (_searchTimer) clearTimeout(_searchTimer);
      _searchTimer = setTimeout(() => {
        _searchTimer = null;
        if (_navMode !== 'deleted') void loadOverview({ preserveDraft: true, skipDetailRender: true });
      }, SEARCH_DEBOUNCE_MS);
      return;
    }
    if (target.id === 'nt-nb-name-input' && target instanceof HTMLInputElement && _nbForm) {
      _nbForm.name = target.value;
      return;
    }
    if (target.id === 'nt-mirror-path' && target instanceof HTMLInputElement && _mirrorForm) {
      _mirrorForm.folderPath = target.value;
      return;
    }
    if (target.id === 'nt-title-input' && target instanceof HTMLInputElement && _draft && _draft.can_edit) {
      const statusChanged = !_dirty || _justSaved;
      _draft.title = target.value;
      _dirty = true;
      _justSaved = false;
      if (statusChanged) renderStatusText();
      scheduleAutosave();
      return;
    }
    if (target.id === 'nt-tpl-name-input' && target instanceof HTMLInputElement && _saveTplForm) {
      _saveTplForm.name = target.value;
      return;
    }
    if (target.id === 'nt-body-input' && target instanceof HTMLTextAreaElement && _draft && _draft.can_edit) {
      const statusChanged = !_dirty || _justSaved;
      _draft.body = target.value;
      _dirty = true;
      _justSaved = false;
      if (statusChanged) renderStatusText();
      if (_previewTimer) clearTimeout(_previewTimer);
      const draftId = _draft.id;
      _previewTimer = setTimeout(() => {
        _previewTimer = null;
        if (!_draft || _draft.id !== draftId) return;
        renderPreviewOnly();
        renderFooterOnly();
      }, PREVIEW_DEBOUNCE_MS);
      updateWikiAutocomplete(target);
      scheduleAutosave();
    }
  });

  win.addEventListener('change', (e) => {
    const target = e.target;
    if (lk.handleChange(e)) return;
    if (target instanceof HTMLSelectElement) {
      if (target.id === 'nt-nb-select') {
        handleMoveNotebookChange(target);
        return;
      }
      if (target.id === 'nt-tpl-scope-select' && _saveTplForm) {
        _saveTplForm.scope = target.value === 'household' ? 'household' : 'personal';
        return;
      }
    }
    if (!(target instanceof HTMLInputElement)) return;
    if (target.id === 'nt-import-input') {
      const files = target.files;
      if (files && files.length) void handleImportFiles(files);
      target.value = '';
      return;
    }
    if (target.id === 'nt-image-input') {
      const files = target.files;
      if (files && files.length) void uploadNoteImages(files);
      target.value = '';
      return;
    }
    if (target.id === 'nt-mirror-enabled' && _mirrorForm) {
      _mirrorForm.enabled = target.checked;
      return;
    }
    const lineAttr = target.getAttribute('data-nt-check-line');
    if (lineAttr !== null) {
      const idx = Number.parseInt(lineAttr, 10);
      if (Number.isInteger(idx) && idx >= 0) void handleToggleChecklist(idx, target.checked);
    }
  });

  win.addEventListener('keydown', (e) => {
    const target = e.target;
    if (target instanceof HTMLTextAreaElement && target.id === 'nt-body-input') {
      handleBodyKeydown(e, target);
      if (e.defaultPrevented) return;
    }
    if (e.key === 'Escape' && _lightbox) {
      e.preventDefault();
      closeLightbox();
      return;
    }
    const openMore = /** @type {HTMLDetailsElement | null} */ (win.querySelector('#nt-more-menu[open]'));
    if (e.key === 'Escape' && openMore) {
      e.preventDefault();
      openMore.open = false;
      openMore.querySelector('summary')?.focus();
      return;
    }
    if (e.key === 'Escape' && _focusMode) {
      e.preventDefault();
      _focusMode = false;
      const shell = document.getElementById('nt-shell');
      if (shell) shell.classList.remove('is-focus');
      renderFooterOnly();
      return;
    }
    if (e.key === 'Escape' && (_drawer !== 'none' || lk.drawerOpen())) {
      e.preventDefault();
      lk.closeDrawer();
      _drawer = 'none';
      _revDiffId = null;
      _revDiff = null;
      if (isPhoneMode() && (_phoneDrawerFromList || !_draft)) {
        _phoneDrawerFromList = false;
        setPhoneStep('list');
      }
      renderDetail();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === 's') {
      if (_draft && _draft.can_edit) {
        e.preventDefault();
        void saveDraftNow({ silent: false });
      }
      return;
    }
    if (target instanceof HTMLInputElement && target.id === 'nt-tag-input' && (e.key === 'Enter' || e.key === ',')) {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      commitTagInput(target);
    }
  });

  win.addEventListener('paste', (e) => {
    const target = e.target instanceof Element ? e.target : null;
    if (!target || (!target.closest('#nt-editor') && target.id !== 'nt-body-input')) return;
    if (!_draft || !_draft.can_edit) return;
    const ce = /** @type {ClipboardEvent} */ (e);
    const files = extractImageFiles(ce.clipboardData?.files, ce.clipboardData?.items);
    if (!files.length) return;
    e.preventDefault();
    void uploadNoteImages(files);
  });

  win.addEventListener('dragover', (e) => {
    const target = e.target instanceof Element ? e.target : null;
    const editor = target?.closest('#nt-editor');
    if (!editor || !_draft || !_draft.can_edit) return;
    const de = /** @type {DragEvent} */ (e);
    const types = Array.from(de.dataTransfer?.types || []);
    if (!types.includes('Files') && !de.dataTransfer?.files?.length) return;
    e.preventDefault();
    editor.classList.add('is-drag-over');
  });

  win.addEventListener('dragleave', (e) => {
    const target = e.target instanceof Element ? e.target : null;
    const editor = target?.closest('#nt-editor');
    if (!editor) return;
    const rel = /** @type {DragEvent} */ (e).relatedTarget;
    if (rel instanceof Node && editor.contains(rel)) return;
    editor.classList.remove('is-drag-over');
  });

  win.addEventListener('drop', (e) => {
    const target = e.target instanceof Element ? e.target : null;
    const editor = target?.closest('#nt-editor');
    if (!editor) return;
    editor.classList.remove('is-drag-over');
    if (!_draft || !_draft.can_edit) return;
    const de = /** @type {DragEvent} */ (e);
    const files = extractImageFiles(de.dataTransfer?.files, de.dataTransfer?.items);
    if (!files.length) return;
    e.preventDefault();
    void uploadNoteImages(files);
  });

  win.addEventListener('mousedown', (e) => {
    const target = e.target instanceof Element ? e.target : null;
    if (!target) return;
    if (target.closest('[data-nt-wiki-pick]')) {
      e.preventDefault();
      return;
    }
    if (_wikiAc && !target.closest('.nt-wiki-ac') && target.id !== 'nt-body-input') {
      _wikiAc = null;
      renderWikiAcOnly();
    }
  });

  win.addEventListener('focusout', (e) => {
    const target = e.target instanceof Element ? e.target : null;
    if (!target) return;
    if (target instanceof HTMLInputElement && target.id === 'nt-tag-input') {
      if (target.value.trim()) commitTagInput(target);
      return;
    }
    if (target.id !== 'nt-body-input' || !_wikiAc) return;
    const next = e.relatedTarget instanceof Element ? e.relatedTarget : null;
    if (next && next.closest('.nt-wiki-ac')) return;
    _wikiAc = null;
    renderWikiAcOnly();
  });

  win.addEventListener('click', (e) => {
    const target = e.target instanceof Element ? e.target : null;
    if (!target) return;

    const moreMenu = /** @type {HTMLDetailsElement | null} */ (win.querySelector('#nt-more-menu'));
    if (moreMenu?.open && !target.closest('#nt-more-menu summary')) moreMenu.open = false;

    const wbtn = target.closest('[data-ntw]')?.getAttribute('data-ntw');
    if (wbtn === 'close') {
      closeNotesApp();
      return;
    }
    if (wbtn === 'min') {
      clearPhoneHeader();
      win.classList.add('window-minimized');
      win.classList.remove('open');
      dm()?.minimize?.(DOCK_ID);
      return;
    }
    if (wbtn === 'max') {
      if (win.dataset.snapped === 'maximize') restoreWindowSnap(win, DOCK_ID);
      else applyWindowSnap(win, 'maximize', DOCK_ID);
      return;
    }

    const stepTo = target.closest('[data-nt-step-to]')?.getAttribute('data-nt-step-to');
    if (stepTo === 'nav' || stepTo === 'list' || stepTo === 'detail') {
      _drawer = 'none';
      setPhoneStep(stepTo);
      if (stepTo === 'nav' && _navMode === 'deleted') {
        _navMode = 'all';
        void loadOverview();
      }
      return;
    }

    const navBtn = target.closest('[data-nt-nav]');
    if (navBtn) {
      const mode = navBtn.getAttribute('data-nt-nav') || 'all';
      const nbId = navBtn.getAttribute('data-nt-nb') || '';
      void (async () => {
        if (_dirty && !(await saveDraftNow({ silent: true }))) return;
        _drawer = 'none';
        lk.closeDrawer();
        _nbForm = null;
        _wikiAc = null;
        _listFilter = 'all';
        if (mode === 'deleted') {
          _navMode = 'deleted';
          _activeNotebookId = '';
          _activeTag = '';
          setPhoneStep('detail');
          await loadDeleted();
        } else if (mode === 'notebook') {
          _navMode = 'notebook';
          _activeNotebookId = nbId;
          _activeTag = '';
          setPhoneStep('list');
          await loadOverview();
        } else if (mode === 'pinned') {
          _navMode = 'pinned';
          _activeNotebookId = '';
          _activeTag = '';
          setPhoneStep('list');
          await loadOverview();
        } else {
          _navMode = 'all';
          _activeNotebookId = '';
          _activeTag = '';
          setPhoneStep('list');
          await loadOverview();
        }
      })();
      return;
    }

    const tagBtn = target.closest('[data-nt-tag]');
    if (tagBtn) {
      const tg = tagBtn.getAttribute('data-nt-tag') || '';
      void (async () => {
        if (_dirty && !(await saveDraftNow({ silent: true }))) return;
        _navMode = 'tag';
        _activeTag = tg;
        _activeNotebookId = '';
        _listFilter = 'all';
        setPhoneStep('list');
        await loadOverview();
      })();
      return;
    }

    const filterBtn = target.closest('[data-nt-filter]');
    if (filterBtn) {
      const f = filterBtn.getAttribute('data-nt-filter');
      if (f === 'all' || f === 'pinned' || f === 'checklists') {
        _listFilter = f;
        renderList();
      }
      return;
    }

    const newNbBtn = target.closest('[data-nt-new-nb]');
    if (newNbBtn) {
      const scope = newNbBtn.getAttribute('data-nt-new-nb') === 'household' ? 'household' : 'personal';
      _nbForm = { mode: 'create', scope, notebookId: '', name: '' };
      renderSidebar();
      /** @type {HTMLInputElement | null} */ (document.getElementById('nt-nb-name-input'))?.focus();
      return;
    }

    const selectCard = target.closest('[data-nt-select]');
    if (selectCard) {
      const id = selectCard.getAttribute('data-nt-select') || '';
      if (!id) return;
      setPhoneStep('detail');
      if (id === _selectedId) return;
      void (async () => {
        if (_dirty && !(await saveDraftNow({ silent: true }))) return;
        if (!isOpen()) return;
        _selectedId = id;
        _revDiffId = null;
        _revDiff = null;
        _saveTplForm = null;
        _wikiAc = null;
        const found = selectedNote();
        if (found && hydrateCachedBody(found)) {
          _bodyLoadingId = id;
          syncDraftFromNote(found);
          renderAll();
          await hydrateAndSyncNote(found);
          if (!isOpen() || _selectedId !== id) return;
        } else {
          _bodyLoadingId = '';
          if (_bodyLoadFailedId === id) _bodyLoadFailedId = '';
          syncDraftFromNote(found);
        }
        if (_drawer === 'history') await loadRevisions(id);
        if (_drawer === 'links') await loadNoteLinks(id);
        if (isOpen() && _selectedId === id) renderAll();
      })();
      return;
    }

    const viewBtn = target.closest('[data-nt-view]');
    if (viewBtn) {
      const mode = viewBtn.getAttribute('data-nt-view');
      if (mode === 'edit' || mode === 'split' || mode === 'preview') {
        _viewMode = mode;
        _wikiAc = null;
        renderDetail();
      }
      return;
    }

    const kbdAct = target.closest('[data-nt-kbd]')?.getAttribute('data-nt-kbd');
    if (kbdAct === 'undo') {
      const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('nt-body-input'));
      if (ta) {
        ta.focus();
        try {
          document.execCommand?.('undo');
        } catch {
          /* ignore */
        }
      }
      return;
    }
    if (target.id === 'nt-lightbox') {
      closeLightbox();
      return;
    }

    const assetDelId = target.closest('[data-nt-asset-del]')?.getAttribute('data-nt-asset-del');
    if (assetDelId) {
      void deleteNoteAsset(assetDelId);
      return;
    }

    const assetViewId = target.closest('[data-nt-asset-view]')?.getAttribute('data-nt-asset-view');
    if (assetViewId) {
      const chip = target.closest('.nt-asset-chip');
      const imgEl = /** @type {HTMLImageElement | null} */ (chip?.querySelector('img.nt-asset-thumb') || null);
      const asset = _noteAssets.find((a) => a.id === assetViewId);
      const srcUrl = imgEl?.getAttribute('src') || (asset && !asset.locked ? signedUrl(asset.url) : '');
      if (srcUrl) openLightbox(srcUrl, asset?.filename || imgEl?.alt || '', Boolean(asset?.locked || _draft?.locked));
      return;
    }

    const mdImg = target.closest('img.nt-md-img[data-nt-lightbox]');
    if (mdImg instanceof HTMLImageElement) {
      const srcUrl = mdImg.getAttribute('src') || '';
      if (srcUrl) openLightbox(srcUrl, mdImg.alt || '', mdImg.hasAttribute('data-nt-locked-img'));
      return;
    }

    const fmtBtn = target.closest('[data-nt-fmt]')?.getAttribute('data-nt-fmt');
    if (
      fmtBtn === 'heading' ||
      fmtBtn === 'bold' ||
      fmtBtn === 'italic' ||
      fmtBtn === 'bullet' ||
      fmtBtn === 'wikilink' ||
      fmtBtn === 'code' ||
      fmtBtn === 'link' ||
      fmtBtn === 'table'
    ) {
      applyMarkdownFormat(fmtBtn);
      return;
    }

    const rmTag = target.closest('[data-nt-rm-tag]')?.getAttribute('data-nt-rm-tag');
    if (rmTag && _draft && _draft.can_edit) {
      _draft.tags = (_draft.tags || []).filter((x) => x !== rmTag);
      const nextBody = stripInlineTagFromBody(_draft.body || '', rmTag);
      if (nextBody !== _draft.body) {
        _draft.body = nextBody;
        const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('nt-body-input'));
        if (ta && ta.value !== nextBody) ta.value = nextBody;
        renderPreviewOnly();
        renderFooterOnly();
      }
      _dirty = true;
      _justSaved = false;
      renderTagBarOnly();
      void saveDraftNow({ silent: true });
      return;
    }

    const revRestore = target.closest('[data-nt-restore-rev]')?.getAttribute('data-nt-restore-rev');
    if (revRestore && _draft && _draft.can_edit && !_busy) {
      const revId = Number.parseInt(revRestore, 10);
      if (!Number.isInteger(revId)) return;
      void (async () => {
        if (_dirty && _draft?.can_edit && !(await saveDraftNow({ silent: true }))) return;
        if (!isOpen() || !_draft) return;
        _busy = true;
        renderDetail();
        try {
          const res = await api.post(
            `/api/notes/${encodeURIComponent(_draft.id)}/revisions/${encodeURIComponent(String(revId))}/restore`,
            {}
          );
          if (!isOpen()) return;
          if (res?.note) syncDraftFromNote(res.note);
          showToast(t('nt.rev_restored', 'Revision restored'), 'success');
          await loadOverview();
          await loadRevisions(_selectedId);
        } catch (err) {
          if (!isOpen()) return;
          _errorMsg = (err && err.message) || t('nt.restore_failed', 'Could not restore note.');
          renderDetail();
        } finally {
          _busy = false;
          if (isOpen()) renderAll();
        }
      })();
      return;
    }

    const delRestore = target.closest('[data-nt-restore-del]')?.getAttribute('data-nt-restore-del');
    if (delRestore && !_busy) {
      void (async () => {
        _busy = true;
        renderDetail();
        try {
          await api.post(`/api/notes/deleted/${encodeURIComponent(delRestore)}/restore`, {});
          if (!isOpen()) return;
          showToast(t('nt.restored', 'Note restored'), 'success');
          await loadOverview();
          await loadDeleted();
        } catch (err) {
          if (!isOpen()) return;
          _errorMsg = (err && err.message) || t('nt.restore_failed', 'Could not restore note.');
          renderDetail();
        } finally {
          _busy = false;
          if (isOpen()) renderAll();
        }
      })();
      return;
    }

    const delPurge = target.closest('[data-nt-purge-del]')?.getAttribute('data-nt-purge-del');
    if (delPurge && !_busy) {
      showDangerConfirm(
        t('nt.purge_title', 'Delete note forever?'),
        t('nt.confirm_purge', 'Permanently delete this note? This cannot be undone.'),
        async () => {
          _busy = true;
          renderDetail();
          try {
            await api.delete(`/api/notes/deleted/${encodeURIComponent(delPurge)}`);
            if (!isOpen()) return;
            await loadOverview();
            await loadDeleted();
          } catch (err) {
            if (!isOpen()) return;
            _errorMsg = (err && err.message) || t('nt.delete_failed', 'Could not delete note.');
            renderDetail();
          } finally {
            _busy = false;
            if (isOpen()) renderAll();
          }
        },
        null,
        { okText: t('nt.delete_forever', 'Delete forever') }
      );
      return;
    }

    const wikiPick = target.closest('[data-nt-wiki-pick]')?.getAttribute('data-nt-wiki-pick');
    if (wikiPick !== undefined && wikiPick !== null) {
      const idx = Number.parseInt(wikiPick, 10);
      if (Number.isInteger(idx) && idx >= 0) acceptWikiAc(idx);
      return;
    }

    const wikiId = target.closest('[data-nt-wiki-id]')?.getAttribute('data-nt-wiki-id');
    if (wikiId) {
      void openWikiNoteById(wikiId);
      return;
    }

    const wikiCreate = target.closest('[data-nt-wiki-create]')?.getAttribute('data-nt-wiki-create');
    if (wikiCreate) {
      void createNoteWithContent({ title: wikiCreate, body: '' });
      return;
    }

    const diffRevAttr = target.closest('[data-nt-diff-rev]')?.getAttribute('data-nt-diff-rev');
    if (diffRevAttr && _draft) {
      const revId = Number.parseInt(diffRevAttr, 10);
      if (Number.isInteger(revId) && revId > 0) void loadRevisionDiff(_draft.id, revId);
      return;
    }

    const useBuiltin = target.closest('[data-nt-use-builtin]')?.getAttribute('data-nt-use-builtin');
    if (useBuiltin) {
      const tpl = builtinTemplates().find((x) => x.id === useBuiltin);
      if (tpl) void createNoteWithContent({ title: tpl.title, body: tpl.body, tags: tpl.tags });
      return;
    }

    const useCustom = target.closest('[data-nt-use-tpl]')?.getAttribute('data-nt-use-tpl');
    if (useCustom) {
      const tpl = _templates.find((x) => x.id === useCustom);
      if (tpl) {
        void createNoteWithContent({
          title: substituteTemplateVars(tpl.title_template || tpl.name || ''),
          body: substituteTemplateVars(tpl.body || ''),
          tags: Array.isArray(tpl.tags) ? tpl.tags : [],
        });
      }
      return;
    }

    const delTpl = target.closest('[data-nt-del-tpl]')?.getAttribute('data-nt-del-tpl');
    if (delTpl) {
      void deleteCustomTemplate(delTpl);
      return;
    }

    const bulkCheck = target.closest('[data-nt-bulk-check]')?.getAttribute('data-nt-bulk-check');
    if (bulkCheck === 'uncheck_all' || bulkCheck === 'check_all' || bulkCheck === 'clear_completed') {
      void handleBulkChecklist(bulkCheck);
      return;
    }

    const jumpHeading = target.closest('[data-nt-jump-heading]')?.getAttribute('data-nt-jump-heading');
    if (jumpHeading !== undefined && jumpHeading !== null) {
      const hIdx = Number.parseInt(jumpHeading, 10);
      if (Number.isInteger(hIdx) && hIdx >= 0) {
        const previewHeading = document.querySelector(`#nt-preview-pane [data-nt-heading-idx="${hIdx}"]`);
        previewHeading?.scrollIntoView?.({ behavior: 'smooth', block: 'start' });
        const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('nt-body-input'));
        if (ta) {
          const lines = ta.value.split('\n');
          let pos = 0;
          for (let i = 0; i < Math.min(hIdx, lines.length); i += 1) pos += lines[i].length + 1;
          ta.focus();
          ta.selectionStart = ta.selectionEnd = pos;
        }
      }
      return;
    }

    const act = target.closest('[data-nt-act]')?.getAttribute('data-nt-act');
    if (!act) return;
    if (act.startsWith('ntl-')) {
      if (act === 'ntl-start-lock' || act === 'ntl-start-remove') {
        _drawer = 'none';
        _phoneDrawerFromList = isPhoneMode();
        setPhoneStep('detail'); // the form is a drawer of the note pane, a page of its own on phones
      } else if (act === 'ntl-cancel' && isPhoneMode() && (_phoneDrawerFromList || !_draft)) {
        _phoneDrawerFromList = false;
        setPhoneStep('list');
      }
      void lk.handleAction(act, lockCtx());
      return;
    }
    if (act === 'new-note') {
      void createNewNote();
    } else if (act === 'new-notebook-footer') {
      _nbForm = { mode: 'create', scope: 'personal', notebookId: '', name: '' };
      renderSidebar();
      /** @type {HTMLInputElement | null} */ (document.getElementById('nt-nb-name-input'))?.focus();
    } else if (act === 'clear-search') {
      _search = '';
      const searchEl = /** @type {HTMLInputElement | null} */ (document.getElementById('nt-search-input'));
      if (searchEl) {
        searchEl.value = '';
        searchEl.focus();
      }
      const clearBtn = document.getElementById('nt-search-clear');
      if (clearBtn) clearBtn.hidden = true;
      if (_navMode !== 'deleted') void loadOverview({ preserveDraft: true, skipDetailRender: true });
    } else if (act === 'toggle-sort') {
      _listSort = _listSort === 'updated' ? 'title' : 'updated';
      renderList();
    } else if (act === 'cancel-nb-form') {
      _nbForm = null;
      renderAll();
    } else if (act === 'rename-nb') {
      const nb = activeNotebook();
      if (nb && nb.can_edit) {
        _nbForm = { mode: 'rename', scope: nb.scope, notebookId: nb.id, name: nb.name };
        renderList();
        /** @type {HTMLInputElement | null} */ (document.getElementById('nt-nb-name-input'))?.focus();
      }
    } else if (act === 'delete-nb') {
      confirmDeleteNotebook(activeNotebook());
    } else if (act === 'open-mirror') {
      const nb = activeNotebook();
      if (nb && nb.can_edit) {
        _mirrorForm = { notebookId: nb.id, enabled: Boolean(nb.mirror_enabled), folderPath: nb.mirror_path || '' };
        _drawer = 'mirror';
        _phoneDrawerFromList = isPhoneMode();
        setPhoneStep('detail');
        renderDetail();
      }
    } else if (act === 'open-note-mirror') {
      const nb = notebooksList().find((x) => x.id === _draft?.notebook_id);
      if (nb && nb.can_edit) {
        _mirrorForm = { notebookId: nb.id, enabled: Boolean(nb.mirror_enabled), folderPath: nb.mirror_path || '' };
        _drawer = _drawer === 'mirror' ? 'none' : 'mirror';
        renderDetail();
      }
    } else if (act === 'save-mirror') {
      void saveMirrorSettings();
    } else if (act === 'sync-mirror') {
      void syncMirrorNow();
    } else if (act === 'add-check' && _draft && _draft.can_edit) {
      applyMarkdownFormat('checklist');
    } else if (act === 'insert-image' && _draft && _draft.can_edit) {
      /** @type {HTMLInputElement | null} */ (document.getElementById('nt-image-input'))?.click();
    } else if (act === 'close-lightbox') {
      closeLightbox();
    } else if (act === 'pin') {
      void togglePinCurrent();
    } else if (act === 'toggle-history') {
      if (_drawer === 'history') {
        _drawer = 'none';
        _revDiffId = null;
        _revDiff = null;
        renderDrawerOnly();
        updateDrawerToggleStates();
      } else {
        void (async () => {
          if (_dirty && _draft?.can_edit) await saveDraftNow({ silent: true });
          if (!isOpen()) return;
          _drawer = 'history';
          renderDrawerOnly();
          updateDrawerToggleStates();
          await loadRevisions(_selectedId, { drawerOnly: true });
        })();
      }
    } else if (act === 'toggle-links') {
      if (_drawer === 'links') {
        _drawer = 'none';
        renderDrawerOnly();
        updateDrawerToggleStates();
      } else {
        void (async () => {
          if (_dirty && _draft?.can_edit) await saveDraftNow({ silent: true });
          if (!isOpen()) return;
          _drawer = 'links';
          renderDrawerOnly();
          updateDrawerToggleStates();
          await loadNoteLinks(_selectedId, { drawerOnly: true });
        })();
      }
    } else if (act === 'toggle-templates') {
      _tplOpen = !_tplOpen;
      renderSidebar();
      if (_tplOpen && !_tplLoaded) void loadTemplates();
    } else if (act === 'open-save-tpl' && _draft) {
      if (_saveTplForm) {
        _saveTplForm = null;
      } else {
        const canEditHh = Boolean(_overview?.me?.can_edit_household);
        _saveTplForm = {
          name: (_draft.title || '').trim(),
          scope: _draft.scope === 'household' && canEditHh ? 'household' : 'personal',
        };
      }
      renderDetail();
      if (_saveTplForm) /** @type {HTMLInputElement | null} */ (document.getElementById('nt-tpl-name-input'))?.focus();
    } else if (act === 'cancel-save-tpl') {
      _saveTplForm = null;
      renderDetail();
    } else if (act === 'duplicate-note') {
      void duplicateCurrentNote();
    } else if (act === 'import-md' || act === 'import-nb') {
      const nb = act === 'import-nb' ? activeNotebook() : targetCreateNotebook();
      if (nb && nb.can_edit) {
        _importTargetNbId = nb.id;
        /** @type {HTMLInputElement | null} */ (document.getElementById('nt-import-input'))?.click();
      }
    } else if (act === 'export-nb-zip') {
      void (async () => {
        if (_dirty && _draft?.can_edit && !(await saveDraftNow({ silent: true }))) return;
        const nb = activeNotebook();
        if (nb && nb.locked) {
          void api.downloadBlob(lk.exportNotebookUrl(nb.id), 'kiboto-notes-locked.zip').catch((err) => {
            showToast((err && err.message) || t('nt.load_failed', 'Could not load notes.'));
          });
        } else if (nb) {
          window.open(
            signedUrl(`/api/notes/notebooks/${encodeURIComponent(nb.id)}/export.zip`, SHORT_URL_SECS),
            '_blank',
            'noopener'
          );
        }
      })();
    } else if (act === 'export-all-zip') {
      void (async () => {
        if (_dirty && _draft?.can_edit && !(await saveDraftNow({ silent: true }))) return;
        window.open(signedUrl('/api/notes/export.zip', SHORT_URL_SECS), '_blank', 'noopener');
      })();
    } else if (act === 'toggle-outline') {
      _outlineOpen = !_outlineOpen;
      renderFooterOnly();
    } else if (act === 'toggle-focus') {
      _focusMode = !_focusMode;
      const shell = document.getElementById('nt-shell');
      if (shell) shell.classList.toggle('is-focus', _focusMode);
      renderFooterOnly();
    } else if (act === 'close-drawer') {
      lk.closeDrawer();
      _drawer = 'none';
      _revDiffId = null;
      _revDiff = null;
      if (isPhoneMode() && (_phoneDrawerFromList || !_draft)) {
        _phoneDrawerFromList = false;
        setPhoneStep('list');
      }
      renderDetail();
    } else if (act === 'export-to-docs') {
      const more = /** @type {HTMLDetailsElement | null} */ (win.querySelector('#nt-more-menu[open]'));
      if (more) more.open = false;
      void exportCurrentNoteToDocs();
    } else if (act === 'export-md' && _draft && _draft.locked) {
      void (async () => {
        if (_dirty && _draft?.can_edit && !(await saveDraftNow({ silent: true }))) return;
        if (!_draft) return;
        void api.downloadBlob(`${lk.noteUrl(_draft)}/export.md`, 'note.md').catch((err) => {
          showToast((err && err.message) || t('nt.load_failed', 'Could not load notes.'));
        });
      })();
    } else if (act === 'export-md' && _draft) {
      void (async () => {
        if (_dirty && _draft?.can_edit && !(await saveDraftNow({ silent: true }))) return;
        if (!_draft) return;
        window.open(
          signedUrl(`/api/notes/${encodeURIComponent(_draft.id)}/export.md`, SHORT_URL_SECS),
          '_blank',
          'noopener'
        );
      })();
    } else if (act === 'delete-note') {
      void deleteCurrentNote();
    } else if (act === 'empty-deleted') {
      showDangerConfirm(
        t('nt.empty_title', 'Empty Recently Deleted?'),
        t('nt.confirm_empty', 'Permanently delete all notes in Recently Deleted? This cannot be undone.'),
        async () => {
          _busy = true;
          renderDetail();
          try {
            await api.delete('/api/notes/deleted');
            if (!isOpen()) return;
            await loadOverview();
            await loadDeleted();
          } catch (err) {
            if (!isOpen()) return;
            _errorMsg = (err && err.message) || t('nt.delete_failed', 'Could not delete note.');
            renderDetail();
          } finally {
            _busy = false;
            if (isOpen()) renderAll();
          }
        },
        null,
        { okText: t('nt.empty_deleted', 'Empty') }
      );
    } else if (act === 'dismiss-error') {
      _errorMsg = '';
      renderDetail();
    } else if (act === 'retry-note-body') {
      const retryNote = selectedNote();
      if (!retryNote) return;
      _errorMsg = '';
      void (async () => {
        await hydrateAndSyncNote(retryNote);
        if (isOpen()) renderAll();
      })();
    }
  });
}

function showWindow() {
  const win = ensureWindow();
  if (!win) return null;
  win.classList.remove('window-minimized');
  win.classList.add('open');
  const d = dm();
  if (d) {
    d.register?.(DOCK_ID, win, ICON, appTitle(), false);
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = closeNotesApp;
    d.restore?.(DOCK_ID);
  }
  bringToFront?.(win);
  syncPhoneHeader();
  return win;
}

/** @param {{ skipFlush?: boolean }} [opts] */
export function closeNotesApp(opts = {}) {
  clearPhoneHeader();
  const skipFlush = Boolean(opts && typeof opts === 'object' && opts.skipFlush);
  if (!skipFlush && _dirty && _draft && _draft.can_edit) {
    const snap = {
      url: lk.noteUrl(_draft),
      title: _draft.title,
      body: _draft.body,
      tags: Array.isArray(_draft.tags) ? [..._draft.tags] : [],
      pinned: Boolean(_draft.pinned),
      if_match: _draft.etag || '',
    };
    void Promise.resolve(
      api.put(snap.url, {
        title: snap.title,
        body: snap.body,
        tags: snap.tags,
        pinned: snap.pinned,
        if_match: snap.if_match,
      })
    ).catch(() => {});
  }
  clearTimers();
  unbindBeforeUnload();
  _activeSavePromise = null;
  _phoneDrawerFromList = false;
  _overflowBar?.destroy();
  _overflowBar = null;
  _masterDetail?.destroy();
  _masterDetail = null;
  _overviewSeq += 1;
  _panelSeq += 1;
  _bodyLoadingId = '';
  _bodyLoadFailedId = '';
  _noteBodies.clear();
  _inflightBodies.clear();
  _overview = null;
  _navMode = 'all';
  _activeNotebookId = '';
  _activeTag = '';
  _search = '';
  _listFilter = 'all';
  _listSort = 'updated';
  _selectedId = '';
  _viewMode = 'split';
  _drawer = 'none';
  _phoneStep = 'list';
  _draft = null;
  _dirty = false;
  _saving = false;
  _justSaved = false;
  _saveQueued = false;
  _busy = false;
  _errorMsg = '';
  _revisions = [];
  _deleted = [];
  _nbForm = null;
  _mirrorForm = null;
  _noteLinks = { noteId: '', outgoing: [], backlinks: [] };
  _templates = [];
  _tplOpen = false;
  _tplLoaded = false;
  _saveTplForm = null;
  _revDiffId = null;
  _revDiff = null;
  _revDiffLoading = false;
  _wikiAc = null;
  _outlineOpen = false;
  _focusMode = false;
  _importTargetNbId = '';
  revokeLockedImageUrls();
  _noteAssets = [];
  _noteAssetsId = '';
  _noteAssetsSeq += 1;
  _lightbox = null;
  _uploadingImages = 0;
  lk.reset();
  const win = document.getElementById(WIN_ID);
  dm()?.unregister?.(DOCK_ID);
  if (win) {
    /** @type {any} */ (win)._cleanupDraggable?.();
    win.remove();
  }
}

function syncChromeFromState() {
  const searchEl = /** @type {HTMLInputElement | null} */ (document.getElementById('nt-search-input'));
  if (searchEl && searchEl.value !== _search) searchEl.value = _search;
  const clearBtn = document.getElementById('nt-search-clear');
  if (clearBtn) clearBtn.hidden = !_search;
  const shell = document.getElementById('nt-shell');
  if (shell) shell.classList.toggle('is-focus', _focusMode);
}

/**
 * Opens Notes, preserving an active dirty draft if already open, and supports deep-linking / quick capture.
 * @param {{ noteId?: string, action?: string, title?: string, body?: string, tags?: string[], notebookId?: string } | null} [opts]
 */
export async function openNotesApp(opts = null) {
  const user = currentUser();
  if (!user || !canOpen('notes', user)) return;
  const alreadyOpen = isOpen();
  if (!alreadyOpen) {
    _phoneStep = 'list';
    _viewMode = isPhoneMode() ? 'preview' : 'split';
  }
  showWindow();
  bindBeforeUnload();
  const shell = document.getElementById('nt-shell');
  if (shell && !_masterDetail) {
    _masterDetail = attachMasterDetail(shell, {
      initialPane: 'list',
      pageId: WIN_ID,
      manageHeader: false,
      backLabel: () => t('nt.back_notes', 'Notes'),
      onBack: () => setPhoneStep('list'),
    });
  }
  if (!alreadyOpen) {
    applyPendingAppState(DOCK_ID);
  }
  syncChromeFromState();
  setPhoneStep(_phoneStep);

  const hasOpts = Boolean(opts && typeof opts === 'object');
  if (hasOpts && opts.notebookId && opts.action !== 'new') {
    if (_dirty && !(await saveDraftNow({ silent: true }))) return;
    _navMode = 'notebook';
    _activeNotebookId = String(opts.notebookId);
    _activeTag = '';
  }

  let swrSnap = null;
  if (
    _navMode !== 'deleted' &&
    overviewQueryPath() === '/api/notes/overview' &&
    !(alreadyOpen && _dirty) &&
    opts?.action !== 'new'
  ) {
    const cached = readSwr('notes:overview');
    if (cached?.data && applyNotesSwrSnapshot(cached.data, opts?.noteId ? String(opts.noteId) : '')) {
      swrSnap = structuredClone(cached.data);
      renderAll();
    }
  }

  await loadOverview({ preserveDraft: alreadyOpen && _dirty, fromSwr: swrSnap });
  if (!isOpen()) return;
  if (_navMode === 'deleted') {
    await loadDeleted();
    if (!isOpen()) return;
  }

  if (hasOpts && opts.action === 'new') {
    await createNoteWithContent({
      title: String(opts.title || ''),
      body: String(opts.body || ''),
      tags: Array.isArray(opts.tags) ? opts.tags : [],
      notebookId: String(opts.notebookId || ''),
    });
    return;
  }
  if (hasOpts && opts.noteId) {
    const targetId = String(opts.noteId);
    if (_dirty && targetId !== _selectedId && !(await saveDraftNow({ silent: true }))) return;
    let found = notesList().find((n) => n.id === targetId) || null;
    if (!found && _navMode !== 'all') {
      _navMode = 'all';
      _activeNotebookId = '';
      _activeTag = '';
      _search = '';
      syncChromeFromState();
      await loadOverview({ preserveDraft: false });
      if (!isOpen()) return;
      found = notesList().find((n) => n.id === targetId) || null;
    }
    if (!found) {
      try {
        const res = await api.get(`/api/notes/${encodeURIComponent(targetId)}`);
        if (!isOpen()) return;
        found = res?.note || null;
      } catch {
        found = null;
      }
    }
    if (found) {
      _selectedId = found.id;
      await hydrateAndSyncNote(found);
      if (!isOpen() || _selectedId !== found.id) return;
      setPhoneStep('detail');
      renderAll();
    }
  }
}

export default { openNotesApp, closeNotesApp };
setStateHooks(DOCK_ID, {
  serializeState: () => ({
    v: 1,
    navMode: _navMode,
    notebookId: String(_activeNotebookId || ''),
    tag: String(_activeTag || '').slice(0, 80),
    q: String(_search || '').slice(0, 120),
    listFilter: _listFilter,
    listSort: _listSort,
    selectedId: String(_selectedId || ''),
    viewMode: _viewMode,
    outlineOpen: Boolean(_outlineOpen),
    focusMode: Boolean(_focusMode),
  }),
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object') return;
    if (typeof snap.navMode === 'string') _navMode = /** @type {any} */ (snap.navMode);
    if (typeof snap.notebookId === 'string') _activeNotebookId = snap.notebookId;
    if (typeof snap.tag === 'string') _activeTag = snap.tag.slice(0, 80);
    if (typeof snap.q === 'string') _search = snap.q.slice(0, 120);
    if (typeof snap.listFilter === 'string') _listFilter = /** @type {any} */ (snap.listFilter);
    if (typeof snap.listSort === 'string') _listSort = /** @type {any} */ (snap.listSort);
    if (typeof snap.selectedId === 'string') _selectedId = snap.selectedId;
    if (snap.viewMode === 'edit' || snap.viewMode === 'split' || snap.viewMode === 'preview') _viewMode = snap.viewMode;
    _outlineOpen = Boolean(snap.outlineOpen);
    _focusMode = Boolean(snap.focusMode);
    syncChromeFromState();
    if (document.getElementById(WIN_ID)?.classList?.contains('open')) {
      if (_navMode === 'deleted') void loadDeleted();
      else renderAll();
    }
  },
});
