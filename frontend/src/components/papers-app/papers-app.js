/**
 * Built-in native Papers app — 3-pane document filing desk.
 * Modeled on Kiboto's approved FilesHome, FilesFolder, Jobs, and ActivityHousehold boards:
 * recessed left sidebar, center browse & triage canvas (List + Grid views, category dot chips,
 * calm expiring-soon banner, teal multi-select merge bar), and right inspector & filing side sheet.
 * Loaded lazily on first open (0 B first-load budget).
 */
import { api } from '../../api.js';
import { formatBytes, formatDate, formatFixed, formatNumber } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { canOpen, currentUser } from '../../route-access.js';
import { watchSideScroll } from '../../side-scroll.js';
import { SHORT_URL_SECS, signedUrl } from '../../signed-url.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import '../../styles/papers-lazy.css';

await loadTexts('papers');

export const WIN_ID = 'papers-window';
export const DOCK_ID = 'papers';
export const ICON = '#i-papers';

const DEFAULT_CATEGORIES = [
  'Tax',
  'Utilities',
  'Insurance',
  'Medical',
  'Banking',
  'Housing',
  'Receipts',
  'Legal',
  'Warranty',
  'Education',
  'Travel',
  'Identity',
  'General',
];

const CAT_KEY_MAP = {
  Tax: 'ppr.cat_tax',
  Utilities: 'ppr.cat_utilities',
  Insurance: 'ppr.cat_insurance',
  Medical: 'ppr.cat_medical',
  Banking: 'ppr.cat_banking',
  Housing: 'ppr.cat_housing',
  Receipts: 'ppr.cat_receipts',
  Legal: 'ppr.cat_legal',
  Warranty: 'ppr.cat_warranty',
  Education: 'ppr.cat_education',
  Travel: 'ppr.cat_travel',
  Identity: 'ppr.cat_identity',
  General: 'ppr.cat_general',
};

const CAT_TINT_MAP = {
  Tax: 'violet',
  Utilities: 'amber',
  Insurance: 'green',
  Medical: 'coral',
  Banking: 'blue',
  Housing: 'amber',
  Receipts: 'teal',
  Legal: 'violet',
  Warranty: 'blue',
  Education: 'teal',
  Travel: 'green',
  Identity: 'coral',
  General: 'neutral',
};

const SVG_PATHS = {
  plus: '<path d="M12 5v14M5 12h14"/>',
  inbox:
    '<polyline points="22 12 16 12 14 15 10 15 8 12 2 12"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
  layers:
    '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/>',
  check: '<path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/>',
  clock: '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
  user: '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
  users:
    '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
  search: '<circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>',
  list: '<line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/>',
  grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/>',
  menu: '<line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="18" x2="21" y2="18"/>',
  back: '<polyline points="15 18 9 12 15 6"/>',
  file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/>',
  rotate: '<polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>',
  download:
    '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/>',
  eye: '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>',
  trash:
    '<polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
  chevron: '<polyline points="6 9 12 15 18 9"/>',
};

function iconSvg(name) {
  const path = SVG_PATHS[name] || SVG_PATHS.file;
  return raw(`<svg class="ppr-svg" viewBox="0 0 24 24" aria-hidden="true">${path}</svg>`);
}

function catTint(cat) {
  return CAT_TINT_MAP[cat] || 'neutral';
}

const dm = () => /** @type {any} */ (window).DockManager;
const appTitle = () => t('ppr.title', 'Papers');

/** @type {'inbox' | 'filed' | 'expiring' | 'search'} */
let _tab = 'inbox';
/** @type {'all' | 'personal' | 'household'} */
let _scope = 'all';
/** @type {'list' | 'grid'} */
let _viewMode = 'list';
let _category = '';
let _query = '';
/** @type {any[]} */
let _papers = [];
let _counts = { all: 0, inbox: 0, filed: 0, expiring: 0 };
/** @type {string[]} */
let _allCategories = [...DEFAULT_CATEGORIES];
/** @type {any} */
let _settings = {
  auto_file_enabled: false,
  auto_file_threshold: 0.85,
  default_scope: 'personal',
  pdf_tools_available: true,
  can_write_household: true,
};
let _selectedId = '';
/** @type {any} */
let _selectedDetail = null;
/** @type {Set<string>} */
let _mergeIds = new Set();
let _uploading = false;
let _dragOver = false;
let _busy = false;
let _sidebarOpen = false;
let _inspectorOpen = false;
let _errorMsg = '';
let _reqSeq = 0;
let _detailSeq = 0;
/** @type {ReturnType<typeof setTimeout> | null} */
let _searchTimer = null;
/** @type {(() => void) | null} */
let _stopSideScroll = null;
/** @type {(() => void) | null} */
let _stopTableScroll = null;

function isOpen() {
  return Boolean(document.getElementById(WIN_ID));
}

function catLabel(cat) {
  const key = CAT_KEY_MAP[cat];
  return key ? t(key, cat) : String(cat || '');
}

function formatAmount(amount, currency) {
  if (amount === null || amount === undefined || Number.isNaN(Number(amount))) return '';
  const num = formatFixed(Number(amount), 2);
  const cur = String(currency || '').trim();
  return cur ? `${cur} ${num}` : num;
}

function expiryBadge(paper) {
  const days = paper?.days_until_expiry;
  if (days === null || days === undefined) return null;
  const n = Number(days);
  if (Number.isNaN(n)) return null;
  if (n < 0) {
    return {
      cls: 'is-crit',
      text: t('ppr.expired_ago', '{days, plural, one {Expired # day ago} other {Expired # days ago}}', {
        days: Math.abs(n),
      }),
    };
  }
  if (n === 0) {
    return { cls: 'is-crit', text: t('ppr.expires_today', 'Expires today') };
  }
  if (n <= 30) {
    return {
      cls: 'is-warn',
      text: t('ppr.expires_in', '{days, plural, one {Expires in # day} other {Expires in # days}}', { days: n }),
    };
  }
  return {
    cls: '',
    text: t('ppr.expires_in', '{days, plural, one {Expires in # day} other {Expires in # days}}', { days: n }),
  };
}

function activePaper() {
  if (_selectedDetail && _selectedDetail.id === _selectedId) return _selectedDetail;
  return _papers.find((p) => p.id === _selectedId) || null;
}

function uploadScope() {
  if (_scope === 'household' && _settings.can_write_household) return 'household';
  return 'personal';
}

function listParams() {
  const view = _tab === 'search' ? 'all' : _tab;
  const qs = new URLSearchParams();
  qs.set('view', view);
  qs.set('scope', _scope);
  if (_category) qs.set('category', _category);
  if (_query.trim()) qs.set('q', _query.trim());
  qs.set('expiring_days', '90');
  return qs.toString();
}

function currentHeading() {
  if (_category) return catLabel(_category);
  if (_tab === 'inbox') return t('ppr.tab_inbox', 'Inbox');
  if (_tab === 'filed') return t('ppr.tab_filed', 'Filed');
  if (_tab === 'expiring') return t('ppr.tab_expiring_soon', 'Expiring soon');
  return t('ppr.tab_all', 'All papers');
}

function syncWindowClasses() {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  win.classList.toggle('is-sidebar-open', _sidebarOpen);
  win.classList.toggle('is-inspector-open', _inspectorOpen);
}

async function loadList() {
  const seq = ++_reqSeq;
  try {
    const res = await api.get(`/api/papers?${listParams()}`);
    if (seq !== _reqSeq || !isOpen()) return;
    _papers = Array.isArray(res?.items) ? res.items : [];
    _counts = res?.counts || { all: 0, inbox: 0, filed: 0, expiring: 0 };
    if (Array.isArray(res?.all_categories) && res.all_categories.length) {
      _allCategories = res.all_categories;
    }
    if (res?.settings && typeof res.settings === 'object') {
      _settings = { ..._settings, ...res.settings };
    }
    _errorMsg = '';
    const validIds = new Set(_papers.map((p) => p.id));
    for (const id of [..._mergeIds]) {
      if (!validIds.has(id)) _mergeIds.delete(id);
    }
    if (_selectedId && !validIds.has(_selectedId)) {
      _selectedId = _papers[0]?.id || '';
      _selectedDetail = null;
      if (!_selectedId) _inspectorOpen = false;
    } else if (!_selectedId && _papers.length) {
      _selectedId = _papers[0].id;
    }
  } catch (err) {
    if (seq !== _reqSeq || !isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.load_failed', 'Could not load papers.');
  }
  renderAll();
  if (_selectedId) {
    await loadDetail(_selectedId);
  }
}

async function loadDetail(paperId) {
  if (!paperId) {
    _selectedDetail = null;
    renderDetail();
    return;
  }
  const seq = ++_detailSeq;
  try {
    const res = await api.get(`/api/papers/${encodeURIComponent(paperId)}`);
    if (seq !== _detailSeq || !isOpen() || _selectedId !== paperId) return;
    _selectedDetail = res?.paper || null;
  } catch (err) {
    if (seq !== _detailSeq || !isOpen() || _selectedId !== paperId) return;
    _errorMsg = (err && err.message) || t('ppr.load_failed', 'Could not load papers.');
    renderBanners();
  }
  renderDetail();
}

function readMetadataForm() {
  const win = document.getElementById(WIN_ID);
  if (!win) return {};
  const val = (id) =>
    /** @type {HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement | null} */ (win.querySelector(`#${id}`))
      ?.value ?? '';
  const rawAmt = val('ppr-f-amount').trim();
  const parsedAmt = rawAmt === '' ? null : Number(rawAmt);
  const rawTags = val('ppr-f-tags')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  return {
    title: val('ppr-f-title').trim(),
    sender: val('ppr-f-sender').trim(),
    doc_date: val('ppr-f-date').trim(),
    amount: rawAmt === '' || Number.isNaN(parsedAmt) ? null : parsedAmt,
    currency: val('ppr-f-currency').trim().toUpperCase(),
    category: val('ppr-f-category').trim() || 'General',
    expiry_date: val('ppr-f-expiry').trim(),
    tags: rawTags,
    scope: val('ppr-f-scope') === 'household' ? 'household' : 'personal',
    notes: val('ppr-f-notes'),
  };
}

async function handleFilesUpload(fileList) {
  const files = Array.from(fileList || []).filter(Boolean);
  if (!files.length || _uploading) return;
  _uploading = true;
  _errorMsg = '';
  renderSidebar();
  renderBanners();
  let lastId = '';
  const scope = uploadScope();
  try {
    for (const file of files) {
      const fd = new FormData();
      fd.append('file', file);
      fd.append('scope', scope);
      const res = await api.post('/api/papers/upload', fd);
      if (!isOpen()) return;
      if (res?.paper?.id) {
        lastId = res.paper.id;
        if (res.auto_filed) {
          showToast(t('ppr.upload_auto_filed', 'Auto-filed to {path}', { path: res.paper.display_path }), 'success');
        } else {
          showToast(t('ppr.upload_done', 'Uploaded to Inbox'), 'success');
        }
      }
    }
    if (lastId) _selectedId = lastId;
    await loadList();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.upload_failed', 'Could not upload document.');
    showToast(_errorMsg, 'error');
    renderBanners();
    renderDetail();
  } finally {
    _uploading = false;
    if (isOpen()) {
      renderSidebar();
      renderBanners();
    }
  }
}

async function handleToggleAutoFile(enabled) {
  if (_busy) return;
  _busy = true;
  renderSidebar();
  try {
    const res = await api.put('/api/papers/settings', { auto_file_enabled: Boolean(enabled) });
    if (!isOpen()) return;
    _settings = { ..._settings, ...res };
    showToast(t('ppr.auto_file_saved', 'Auto-file preference saved'), 'success');
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.save_failed', 'Could not save changes.');
    showToast(_errorMsg, 'error');
    renderBanners();
  } finally {
    _busy = false;
    if (isOpen()) {
      renderSidebar();
      renderDetail();
    }
  }
}

async function handleSaveOrFile(doFile) {
  const paper = activePaper();
  if (!paper || !paper.can_edit || _busy) return;
  const payload = readMetadataForm();
  _busy = true;
  _errorMsg = '';
  renderDetail();
  try {
    const url = doFile
      ? `/api/papers/${encodeURIComponent(paper.id)}/file`
      : `/api/papers/${encodeURIComponent(paper.id)}`;
    const res = doFile ? await api.post(url, payload) : await api.put(url, payload);
    if (!isOpen()) return;
    _selectedDetail = res?.paper || _selectedDetail;
    showToast(
      doFile
        ? t('ppr.filed_toast', 'Filed to {path}', { path: res?.paper?.display_path || '' })
        : t('ppr.saved_toast', 'Metadata saved'),
      'success'
    );
    await loadList();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg =
      (err && err.message) ||
      (doFile ? t('ppr.file_failed', 'Could not file document.') : t('ppr.save_failed', 'Could not save changes.'));
    showToast(_errorMsg, 'error');
    renderBanners();
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) renderDetail();
  }
}

function handleDeletePaper() {
  const paper = activePaper();
  if (!paper || !paper.can_edit || _busy) return;
  showDangerConfirm(
    t('ppr.delete_confirm_title', 'Delete this paper?'),
    t('ppr.delete_confirm_msg', 'This removes the index entry and stored file for {title}.', {
      title: paper.title,
    }),
    async () => {
      if (!isOpen() || _busy) return;
      _busy = true;
      renderDetail();
      try {
        await api.delete(`/api/papers/${encodeURIComponent(paper.id)}`);
        if (!isOpen()) return;
        _mergeIds.delete(paper.id);
        _selectedId = '';
        _selectedDetail = null;
        _inspectorOpen = false;
        showToast(t('ppr.delete_done', 'Paper deleted'), 'success');
        await loadList();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ppr.delete_failed', 'Could not delete paper.');
        showToast(_errorMsg, 'error');
        renderBanners();
        renderDetail();
      } finally {
        _busy = false;
        if (isOpen()) renderDetail();
      }
    },
    () => {},
    { confirmText: t('ppr.delete_btn', 'Delete') }
  );
}

async function handleRotatePdf() {
  const paper = activePaper();
  if (!paper || !paper.is_pdf || !paper.can_edit || _busy) return;
  _busy = true;
  _errorMsg = '';
  renderDetail();
  try {
    const res = await api.post(`/api/papers/${encodeURIComponent(paper.id)}/rotate`, { angle: 90 });
    if (!isOpen()) return;
    _selectedDetail = res?.paper || _selectedDetail;
    showToast(t('ppr.rotate_done', 'PDF rotated clockwise'), 'success');
    await loadList();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.rotate_failed', 'Could not rotate PDF.');
    showToast(_errorMsg, 'error');
    renderBanners();
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) renderDetail();
  }
}

async function handleSplitPdf() {
  const paper = activePaper();
  const win = document.getElementById(WIN_ID);
  if (!paper || !paper.is_pdf || !paper.can_edit || _busy || !win) return;
  const pagesInput = /** @type {HTMLInputElement | null} */ (win.querySelector('#ppr-split-pages'));
  const pages = (pagesInput?.value || '').trim();
  if (!pages) {
    _errorMsg = t('ppr.split_need_pages', 'Enter a page range first, such as 1-2.');
    showToast(_errorMsg, 'error');
    renderBanners();
    renderDetail();
    return;
  }
  _busy = true;
  _errorMsg = '';
  renderDetail();
  try {
    const res = await api.post(`/api/papers/${encodeURIComponent(paper.id)}/split`, { pages });
    if (!isOpen()) return;
    if (res?.paper?.id) {
      _tab = 'inbox';
      _selectedId = res.paper.id;
      _selectedDetail = res.paper;
    }
    showToast(t('ppr.split_done', 'Extracted pages saved to Inbox'), 'success');
    await loadList();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.split_failed', 'Could not split PDF.');
    showToast(_errorMsg, 'error');
    renderBanners();
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) renderDetail();
  }
}

async function handleMergeSelected() {
  const ids = [..._mergeIds];
  if (ids.length < 2 || _busy) return;
  _busy = true;
  _errorMsg = '';
  renderList();
  renderDetail();
  try {
    const res = await api.post('/api/papers/merge', {
      paper_ids: ids,
      title: t('ppr.merge_default_name', 'Merged document'),
      scope: uploadScope(),
    });
    if (!isOpen()) return;
    _mergeIds.clear();
    if (res?.paper?.id) {
      _tab = 'inbox';
      _selectedId = res.paper.id;
      _selectedDetail = res.paper;
    }
    showToast(t('ppr.merge_done', 'Merged PDF saved to Inbox'), 'success');
    await loadList();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.merge_failed', 'Could not merge selected PDFs.');
    showToast(_errorMsg, 'error');
    renderBanners();
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

function renderSidebar() {
  const el = document.getElementById('ppr-sidebar');
  if (!el) return;
  const views = [
    { id: 'inbox', label: t('ppr.tab_inbox', 'Inbox'), count: _counts.inbox, icon: 'inbox', warn: false },
    { id: 'search', label: t('ppr.tab_all', 'All papers'), count: _counts.all, icon: 'layers', warn: false },
    { id: 'filed', label: t('ppr.tab_filed', 'Filed'), count: _counts.filed, icon: 'check', warn: false },
    {
      id: 'expiring',
      label: t('ppr.tab_expiring_soon', 'Expiring soon'),
      count: _counts.expiring,
      icon: 'clock',
      warn: Number(_counts.expiring || 0) > 0,
    },
  ];
  const scopes = [
    { id: 'all', label: t('ppr.scope_all', 'All'), icon: 'layers' },
    { id: 'personal', label: t('ppr.scope_mine', 'My papers'), icon: 'user' },
    { id: 'household', label: t('ppr.scope_household', 'Household'), icon: 'users' },
  ];
  el.innerHTML = html`<div class="ppr-sidebar-top">
      <button
        type="button"
        class="ppr-add-btn"
        data-ppr-act="pick-upload"
        title="${_uploading ? t('ppr.uploading', 'Scanning and extracting…') : t('ppr.upload_hint', 'Drop PDF, image, or text files here, or choose files to scan and file.')}"
        ${_uploading ? raw('disabled') : raw('')}
      >
        ${iconSvg('plus')}
        <span>${_uploading ? t('ppr.uploading', 'Scanning and extracting…') : t('ppr.add_paper', 'Add paper')}</span>
      </button>
      <input
        type="file"
        id="ppr-upload-file"
        class="ppr-hidden-file"
        accept=".pdf,.png,.jpg,.jpeg,.webp,.txt,application/pdf,image/png,image/jpeg,image/webp,text/plain"
        multiple
        aria-label="${t('ppr.upload_btn', 'Upload document')}"
      />
    </div>
    <div class="ppr-nav-scroll">
      <div class="ppr-nav-group">
        <p class="ppr-nav-heading" id="ppr-nav-views-lbl">${t('ppr.group_views', 'Views')}</p>
        <div class="ppr-nav-list" role="tablist" aria-labelledby="ppr-nav-views-lbl">
          ${views.map(
            (v) => html`<button
              type="button"
              role="tab"
              aria-selected="${_tab === v.id ? 'true' : 'false'}"
              class="ppr-nav-item ${_tab === v.id ? 'is-active' : ''}"
              data-ppr-tab="${v.id}"
            >
              ${iconSvg(v.icon)}
              <span class="ppr-nav-label">${v.label}</span>
              ${
                v.count > 0 || v.id === 'inbox' || v.id === 'search'
                  ? html`<span class="ppr-nav-count ${v.warn ? 'is-warn' : ''}">${formatNumber(v.count || 0)}</span>`
                  : ''
              }
            </button>`
          )}
        </div>
      </div>

      <div class="ppr-nav-group">
        <p class="ppr-nav-heading" id="ppr-nav-scopes-lbl">${t('ppr.group_scopes', 'Scopes')}</p>
        <div class="ppr-nav-list" role="group" aria-labelledby="ppr-nav-scopes-lbl">
          ${scopes.map(
            (sc) => html`<button
              type="button"
              class="ppr-nav-item ${_scope === sc.id ? 'is-active' : ''}"
              aria-pressed="${_scope === sc.id ? 'true' : 'false'}"
              data-ppr-scope="${sc.id}"
            >
              ${iconSvg(sc.icon)}
              <span class="ppr-nav-label">${sc.label}</span>
            </button>`
          )}
        </div>
      </div>

      <div class="ppr-nav-group">
        <p class="ppr-nav-heading" id="ppr-nav-cats-lbl">${t('ppr.group_categories', 'Categories')}</p>
        <div class="ppr-nav-list" role="group" aria-labelledby="ppr-nav-cats-lbl">
          <button
            type="button"
            class="ppr-nav-item ${_category === '' ? 'is-active' : ''}"
            aria-pressed="${_category === '' ? 'true' : 'false'}"
            data-ppr-cat=""
          >
            <span class="ppr-dot" data-ppr-tint="neutral" aria-hidden="true"></span>
            <span class="ppr-nav-label">${t('ppr.category_all', 'All categories')}</span>
          </button>
          ${_allCategories.map(
            (cat) => html`<button
              type="button"
              class="ppr-nav-item ${_category === cat ? 'is-active' : ''}"
              aria-pressed="${_category === cat ? 'true' : 'false'}"
              data-ppr-cat="${cat}"
            >
              <span class="ppr-dot" data-ppr-tint="${catTint(cat)}" aria-hidden="true"></span>
              <span class="ppr-nav-label">${catLabel(cat)}</span>
            </button>`
          )}
        </div>
      </div>
    </div>

    <div class="ppr-sidebar-foot">
      <label class="ppr-autofile" for="ppr-autofile-cb">
        <span>${t('ppr.auto_file_label', 'Auto-file high confidence')}</span>
        <input
          type="checkbox"
          id="ppr-autofile-cb"
          class="ppr-switch"
          ${_settings.auto_file_enabled ? raw('checked') : raw('')}
          ${_busy ? raw('disabled') : raw('')}
        />
      </label>
      <p class="ppr-autofile-hint">
        ${t('ppr.auto_file_short', 'High-confidence uploads file themselves automatically when turned on.')}
      </p>
    </div>`;
}

function renderHeader() {
  const titleEl = document.getElementById('ppr-view-title');
  if (titleEl) titleEl.textContent = currentHeading();
  const countEl = document.getElementById('ppr-head-count');
  if (countEl) {
    countEl.textContent = t('ppr.doc_count', '{count, plural, one {# document} other {# documents}}', {
      count: _papers.length,
    });
  }
  const viewWrap = document.getElementById('ppr-view-seg');
  if (viewWrap) {
    viewWrap.innerHTML = html`<button
        type="button"
        class="ppr-seg-btn ${_viewMode === 'list' ? 'is-active' : ''}"
        aria-pressed="${_viewMode === 'list' ? 'true' : 'false'}"
        data-ppr-view="list"
      >
        ${iconSvg('list')}
        <span>${t('ppr.view_list', 'List')}</span>
      </button>
      <button
        type="button"
        class="ppr-seg-btn ${_viewMode === 'grid' ? 'is-active' : ''}"
        aria-pressed="${_viewMode === 'grid' ? 'true' : 'false'}"
        data-ppr-view="grid"
      >
        ${iconSvg('grid')}
        <span>${t('ppr.view_grid', 'Grid')}</span>
      </button>`;
  }
}

function renderChips() {
  const row = document.getElementById('ppr-chips-row');
  if (!row) return;
  row.innerHTML = html`<button
      type="button"
      class="ppr-chip ${_category === '' ? 'is-active' : ''}"
      aria-pressed="${_category === '' ? 'true' : 'false'}"
      data-ppr-cat=""
    >
      ${t('ppr.scope_all', 'All')}
    </button>
    ${_allCategories.map(
      (cat) => html`<button
        type="button"
        class="ppr-chip ${_category === cat ? 'is-active' : ''}"
        aria-pressed="${_category === cat ? 'true' : 'false'}"
        data-ppr-cat="${cat}"
      >
        <span class="ppr-dot" data-ppr-tint="${catTint(cat)}" aria-hidden="true"></span>
        <span>${catLabel(cat)}</span>
      </button>`
    )}`;
}

function renderBanners() {
  const el = document.getElementById('ppr-banner-slot');
  if (!el) return;
  const expCount = Number(_counts.expiring || 0);
  const showExpiring = expCount > 0 && _tab !== 'expiring';
  const showDrop = _uploading || _dragOver;
  el.innerHTML = html`${_errorMsg ? html`<div class="ppr-banner is-err" role="alert">${_errorMsg}</div>` : ''}
    ${
      showDrop
        ? html`<div class="ppr-drop-banner" role="status">
          ${iconSvg('file')}
          <span>
            ${
              _uploading
                ? t('ppr.uploading', 'Scanning and extracting…')
                : t('ppr.drop_release', 'Drop files here to scan and file')
            }
          </span>
        </div>`
        : ''
    }
    ${
      showExpiring
        ? html`<div class="ppr-expiring-banner" role="status">
            <span class="ppr-expiring-ic" aria-hidden="true">${iconSvg('clock')}</span>
            <p class="ppr-expiring-text">
              ${t('ppr.expiring_banner', '{count, plural, one {# paper expires soon} other {# papers expire soon}}', {
                count: expCount,
              })}
            </p>
            <button type="button" class="ppr-btn is-sm" data-ppr-tab="expiring">
              ${t('ppr.view_expiring', 'Review')}
            </button>
          </div>`
        : ''
    }`;
}

function renderMergeBar() {
  const mergeBar = document.getElementById('ppr-merge-bar');
  if (!mergeBar) return;
  const mergeCount = _mergeIds.size;
  if (mergeCount >= 2 && _settings.pdf_tools_available) {
    mergeBar.hidden = false;
    mergeBar.innerHTML = html`<span class="ppr-merge-count">
        ${t('ppr.selected_count', '{count, plural, one {# selected} other {# selected}}', { count: mergeCount })}
      </span>
      <button
        type="button"
        class="ppr-btn is-primary is-sm"
        data-ppr-act="merge-selected"
        title="${_busy ? t('ppr.busy_title', 'Action in progress') : t('ppr.merge_title', 'Merge selected PDF documents into a new PDF in Inbox')}"
        ${_busy ? raw('disabled') : raw('')}
      >
        ${t('ppr.merge_selected', '{count, plural, one {Merge # PDF} other {Merge # PDFs}}', { count: mergeCount })}
      </button>
      <button type="button" class="ppr-btn is-sm" data-ppr-act="clear-merge">
        ${t('ppr.clear_selection', 'Clear selection')}
      </button>`;
  } else {
    mergeBar.hidden = true;
    mergeBar.innerHTML = '';
  }
}

function renderStatusBadge(p) {
  const exp = expiryBadge(p);
  if (exp && (exp.cls === 'is-warn' || exp.cls === 'is-crit')) {
    return html`<span class="ppr-badge ${exp.cls}">${exp.text}</span>`;
  }
  if (p.status === 'inbox') {
    return html`<span class="ppr-badge is-brand">${t('ppr.status_inbox', 'Inbox')}</span>`;
  }
  return html`<span class="ppr-badge is-ok">${t('ppr.status_filed', 'Filed')}</span>`;
}

function renderList() {
  renderMergeBar();
  if (_stopTableScroll) {
    _stopTableScroll();
    _stopTableScroll = null;
  }
  const listEl = document.getElementById('ppr-list');
  if (!listEl) return;

  if (!_papers.length) {
    const emptyMap = {
      inbox: [
        t('ppr.empty_inbox_title', 'Inbox is clear'),
        t(
          'ppr.empty_inbox_body',
          'Upload a bill, receipt, contract, or policy to extract key details and file it cleanly.'
        ),
      ],
      filed: [
        t('ppr.empty_filed_title', 'No filed papers yet'),
        t(
          'ppr.empty_filed_body',
          'Accept and file documents from your Inbox to archive them into Papers by year and category.'
        ),
      ],
      expiring: [
        t('ppr.empty_expiring_title', 'Nothing expiring soon'),
        t('ppr.empty_expiring_body', 'Documents with an expiry or renewal date within the next 90 days appear here.'),
      ],
      search: [
        t('ppr.empty_search_title', 'No matching papers'),
        t('ppr.empty_search_body', 'Try a different search term, category, or scope filter.'),
      ],
    };
    const [title, body] = emptyMap[_tab] || emptyMap.search;
    const hasFilter = Boolean(_category || _query.trim() || _scope !== 'all');
    listEl.innerHTML = html`<div class="ppr-empty" role="status">
      <span class="ppr-empty-ic" aria-hidden="true">${iconSvg('file')}</span>
      <p class="ppr-empty-title">${title}</p>
      <p class="ppr-empty-sub">${body}</p>
      ${
        hasFilter
          ? html`<button type="button" class="ppr-btn is-sm" data-ppr-act="clear-filters">
              ${t('ppr.clear_filters', 'Clear filters')}
            </button>`
          : html`<button type="button" class="ppr-btn is-primary is-sm" data-ppr-act="pick-upload">
              ${iconSvg('plus')}
              <span>${t('ppr.add_paper', 'Add paper')}</span>
            </button>`
      }
    </div>`;
    return;
  }

  if (_viewMode === 'grid') {
    listEl.innerHTML = html`<div class="ppr-grid">
      ${_papers.map((p) => {
        const active = p.id === _selectedId;
        const checked = _mergeIds.has(p.id);
        const amt = formatAmount(p.amount, p.currency);
        const tint = catTint(p.category);
        const metaParts = [p.sender || catLabel(p.category), p.doc_date ? formatDate(p.doc_date) : ''].filter(Boolean);
        return html`<div class="ppr-grid-item ${active ? 'is-active' : ''} ${checked ? 'is-checked' : ''}">
          ${
            p.is_pdf
              ? html`<label class="ppr-grid-check-wrap">
                  <input
                    type="checkbox"
                    class="ppr-item-check"
                    data-ppr-merge-id="${p.id}"
                    aria-label="${t('ppr.select_merge', 'Select {title} for PDF merge', { title: p.title })}"
                    ${checked ? raw('checked') : raw('')}
                  />
                </label>`
              : ''
          }
          <button
            type="button"
            class="ppr-card-tile"
            data-ppr-select="${p.id}"
            aria-pressed="${active ? 'true' : 'false'}"
          >
            <span class="ppr-card-thumb" data-ppr-tint="${tint}">
              ${iconSvg('file')}
              ${
                p.page_count > 0
                  ? html`<span class="ppr-card-pages">${t('ppr.page_count', '{count, plural, one {# page} other {# pages}}', { count: p.page_count })}</span>`
                  : ''
              }
            </span>
            <span class="ppr-card-body">
              <span class="ppr-card-title">${p.title}</span>
              <span class="ppr-card-meta">${metaParts.join(' · ')}</span>
              <span class="ppr-card-foot">
                ${renderStatusBadge(p)}
                ${amt ? html`<span class="ppr-card-amt">${amt}</span>` : ''}
              </span>
            </span>
          </button>
        </div>`;
      })}
    </div>`;
    return;
  }

  listEl.innerHTML = html`<div class="ppr-table-wrap" data-side-scroll="1">
    <table class="kb-datatable ppr-table">
      <thead>
        <tr>
          <th scope="col" class="ppr-col-check">
            <span class="ppr-sr-only">${t('ppr.merge_title', 'Select PDF')}</span>
          </th>
          <th scope="col">${t('ppr.col_document', 'Document')}</th>
          <th scope="col" class="ppr-col-cat">${t('ppr.field_category', 'Category')}</th>
          <th scope="col" class="ppr-col-date">${t('ppr.field_date', 'Document date')}</th>
          <th scope="col" class="ppr-col-amount is-end">${t('ppr.field_amount', 'Amount')}</th>
          <th scope="col">${t('ppr.col_status', 'Status')}</th>
        </tr>
      </thead>
      <tbody>
        ${_papers.map((p) => {
          const active = p.id === _selectedId;
          const amt = formatAmount(p.amount, p.currency);
          const dateStr = p.doc_date ? formatDate(p.doc_date) : '';
          const tint = catTint(p.category);
          const scopeText =
            p.scope === 'household' ? t('ppr.scope_household', 'Household') : t('ppr.scope_mine', 'My papers');
          const subParts = [p.sender, scopeText].filter(Boolean);
          const inlineParts = [amt, dateStr].filter(Boolean);
          return html`<tr class="${active ? 'is-active' : ''}">
            <td class="ppr-col-check">
              ${
                p.is_pdf
                  ? html`<label class="ppr-check-hit">
                      <input
                        type="checkbox"
                        class="ppr-item-check"
                        data-ppr-merge-id="${p.id}"
                        aria-label="${t('ppr.select_merge', 'Select {title} for PDF merge', { title: p.title })}"
                        ${_mergeIds.has(p.id) ? raw('checked') : raw('')}
                      />
                    </label>`
                  : ''
              }
            </td>
            <td>
              <button
                type="button"
                class="ppr-row-btn"
                data-ppr-select="${p.id}"
                aria-pressed="${active ? 'true' : 'false'}"
              >
                <span class="ppr-doc-icon" data-ppr-tint="${tint}" aria-hidden="true">${iconSvg('file')}</span>
                <span class="ppr-row-text">
                  <span class="ppr-row-title">${p.title}</span>
                  ${
                    subParts.length || inlineParts.length
                      ? html`<span class="ppr-row-sub">
                          ${subParts.join(' · ')}
                          ${
                            inlineParts.length
                              ? html`<span class="ppr-row-inline-meta">${subParts.length ? ' · ' : ''}${inlineParts.join(' · ')}</span>`
                              : ''
                          }
                        </span>`
                      : ''
                  }
                </span>
              </button>
            </td>
            <td class="ppr-col-cat">
              <span class="ppr-cat-cell">
                <span class="ppr-dot" data-ppr-tint="${tint}" aria-hidden="true"></span>
                <span>${catLabel(p.category)}</span>
              </span>
            </td>
            <td class="ppr-col-date ppr-date-cell">${dateStr || '—'}</td>
            <td class="ppr-col-amount ppr-amount-cell is-end is-mono">${amt || '—'}</td>
            <td class="ppr-status-cell">${renderStatusBadge(p)}</td>
          </tr>`;
        })}
      </tbody>
    </table>
  </div>`;
  const tableWrap = /** @type {HTMLElement | null} */ (listEl.querySelector('.ppr-table-wrap'));
  if (tableWrap) _stopTableScroll = watchSideScroll(tableWrap);
}

function renderDetail() {
  const el = document.getElementById('ppr-detail');
  if (!el) return;
  const p = activePaper();
  if (!p) {
    el.innerHTML = html`<button
        type="button"
        class="ppr-sheet-back"
        data-ppr-act="close-inspector"
        aria-label="${t('ppr.close_inspector', 'Close details')}"
      >
        ${iconSvg('back')}
        <span>${t('ppr.back_to_list', 'Back')}</span>
      </button>
      <div class="ppr-empty" role="status">
        <span class="ppr-empty-ic" aria-hidden="true">${iconSvg('file')}</span>
        <p class="ppr-empty-title">
          ${t('ppr.doc_count', '{count, plural, one {# document} other {# documents}}', { count: _papers.length })}
        </p>
        <p class="ppr-empty-sub">
          ${t('ppr.select_prompt', 'Select a paper to inspect metadata, file it, or run PDF tools.')}
        </p>
      </div>`;
    return;
  }

  const canEdit = Boolean(p.can_edit);
  const editBlocked = !canEdit || _busy;
  const editReason = _busy
    ? t('ppr.busy_title', 'Action in progress')
    : !canEdit
      ? t('ppr.readonly_title', 'You have read-only access to this document')
      : '';
  const pct = Math.round(Number(p.confidence || 0) * 100);
  const exp = expiryBadge(p);
  const tint = catTint(p.category);
  const dlHref = signedUrl(`/api/papers/${encodeURIComponent(p.id)}/download`, SHORT_URL_SECS);
  const previewHref = signedUrl(`/api/papers/${encodeURIComponent(p.id)}/download?inline=1`, SHORT_URL_SECS);
  const tagsVal = Array.isArray(p.tags) ? p.tags.join(', ') : '';
  const ocrText = typeof p.ocr_text === 'string' ? p.ocr_text : p.ocr_preview || '';
  const cats = _allCategories.includes(p.category) ? _allCategories : [..._allCategories, p.category];
  const hhScopeDisabled = !_settings.can_write_household && p.scope !== 'household';
  const fileMetaParts = [
    p.original_filename,
    formatBytes(Number(p.size_bytes || 0)),
    p.page_count > 0
      ? t('ppr.page_count', '{count, plural, one {# page} other {# pages}}', { count: p.page_count })
      : '',
  ].filter(Boolean);

  el.innerHTML = html`<button
      type="button"
      class="ppr-sheet-back"
      data-ppr-act="close-inspector"
      aria-label="${t('ppr.close_inspector', 'Close details')}"
    >
      ${iconSvg('back')}
      <span>${t('ppr.back_to_list', 'Back')}</span>
    </button>
    ${
      !canEdit
        ? html`<div class="ppr-banner" role="status">
            ${t('ppr.readonly_note', 'Read-only Household paper. Adults can edit, file, or delete it.')}
          </div>`
        : ''
    }

    <div class="ppr-sheet-hero">
      <span class="ppr-sheet-thumb" data-ppr-tint="${tint}" aria-hidden="true">${iconSvg('file')}</span>
      <div class="ppr-sheet-head-text">
        <h2 class="ppr-detail-title">${p.title}</h2>
        <p class="ppr-sheet-file">${fileMetaParts.join(' · ')}</p>
        <div class="ppr-badges">
          <span class="ppr-badge ${p.status === 'filed' ? 'is-ok' : 'is-brand'}">
            ${p.status === 'filed' ? t('ppr.status_filed', 'Filed') : t('ppr.status_inbox', 'Inbox')}
          </span>
          ${
            p.status === 'inbox'
              ? html`<span class="ppr-badge is-brand">
                  ${t('ppr.confidence_badge', '{pct}% match', { pct: formatNumber(pct) })}
                </span>`
              : ''
          }
          ${exp ? html`<span class="ppr-badge ${exp.cls}">${exp.text}</span>` : ''}
        </div>
      </div>
    </div>

    <div class="ppr-sheet-actions">
      <a class="ppr-btn is-sm" href="${previewHref}" target="_blank" rel="noopener noreferrer">
        ${iconSvg('eye')}
        <span>${t('ppr.preview_btn', 'Preview')}</span>
      </a>
      <a class="ppr-btn is-sm" href="${dlHref}" download="${p.original_filename}">
        ${iconSvg('download')}
        <span>${t('ppr.download_btn', 'Download')}</span>
      </a>
      <button
        type="button"
        class="ppr-btn is-sm"
        data-ppr-act="ask-kib"
        title="${t('ppr.ask_kib_title', 'Open Ask Kib to ask questions about your paperwork')}"
      >
        <svg class="ic ppr-ic" aria-hidden="true"><use href="#i-kib" /></svg>
        <span>${t('ppr.ask_kib_paper', 'Ask Kib about this paper')}</span>
      </button>
      <button
        type="button"
        class="ppr-btn is-danger is-sm"
        data-ppr-act="delete"
        title="${editReason || t('ppr.delete_btn', 'Delete')}"
        ${editBlocked ? raw('disabled') : raw('')}
      >
        ${iconSvg('trash')}
        <span>${t('ppr.delete_btn', 'Delete')}</span>
      </button>
    </div>

    <div class="ppr-dest-box">
      <div class="ppr-dest-top">
        <span class="ppr-dest-label">
          ${p.status === 'inbox' ? t('ppr.suggested_path', 'Filing path') : t('ppr.stored_path', 'Archived path')}
        </span>
      </div>
      <p class="ppr-path-note">${p.status === 'filed' ? p.display_path : p.suggested_path}</p>
    </div>

    <form class="ppr-card" id="ppr-meta-form">
      <h3 class="ppr-card-title">${t('ppr.details_heading', 'Extracted details')}</h3>
      <div class="ppr-form-grid">
        <div class="ppr-field is-full">
          <label class="ppr-label" for="ppr-f-title">${t('ppr.field_title', 'Title')}</label>
          <input
            id="ppr-f-title"
            class="ppr-input"
            type="text"
            value="${p.title || ''}"
            ${editBlocked ? raw('disabled') : raw('')}
          />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-f-sender">${t('ppr.field_sender', 'Sender')}</label>
          <input
            id="ppr-f-sender"
            class="ppr-input"
            type="text"
            value="${p.sender || ''}"
            ${editBlocked ? raw('disabled') : raw('')}
          />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-f-category">${t('ppr.field_category', 'Category')}</label>
          <select id="ppr-f-category" class="ppr-select" ${editBlocked ? raw('disabled') : raw('')}>
            ${cats.map(
              (cat) =>
                html`<option value="${cat}" ${p.category === cat ? raw('selected') : raw('')}>${catLabel(cat)}</option>`
            )}
          </select>
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-f-date">${t('ppr.field_date', 'Document date')}</label>
          <input
            id="ppr-f-date"
            class="ppr-input"
            type="date"
            value="${p.doc_date || ''}"
            ${editBlocked ? raw('disabled') : raw('')}
          />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-f-expiry">${t('ppr.field_expiry', 'Expiry / renewal date')}</label>
          <input
            id="ppr-f-expiry"
            class="ppr-input"
            type="date"
            value="${p.expiry_date || ''}"
            ${editBlocked ? raw('disabled') : raw('')}
          />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-f-amount">${t('ppr.field_amount', 'Amount')}</label>
          <input
            id="ppr-f-amount"
            class="ppr-input"
            type="number"
            step="0.01"
            value="${p.amount !== null && p.amount !== undefined ? String(p.amount) : ''}"
            ${editBlocked ? raw('disabled') : raw('')}
          />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-f-currency">${t('ppr.field_currency', 'Currency')}</label>
          <input
            id="ppr-f-currency"
            class="ppr-input"
            type="text"
            maxlength="4"
            value="${p.currency || ''}"
            ${editBlocked ? raw('disabled') : raw('')}
          />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-f-scope">${t('ppr.field_scope', 'Scope')}</label>
          <select id="ppr-f-scope" class="ppr-select" ${editBlocked ? raw('disabled') : raw('')}>
            <option value="personal" ${p.scope === 'personal' ? raw('selected') : raw('')}>
              ${t('ppr.scope_mine', 'My papers')}
            </option>
            <option
              value="household"
              ${p.scope === 'household' ? raw('selected') : raw('')}
              ${hhScopeDisabled ? raw('disabled') : raw('')}
            >
              ${t('ppr.scope_household', 'Household')}
            </option>
          </select>
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-f-tags">${t('ppr.field_tags', 'Tags (comma-separated)')}</label>
          <input
            id="ppr-f-tags"
            class="ppr-input"
            type="text"
            value="${tagsVal}"
            ${editBlocked ? raw('disabled') : raw('')}
          />
        </div>
        <div class="ppr-field is-full">
          <label class="ppr-label" for="ppr-f-notes">${t('ppr.field_notes', 'Notes')}</label>
          <textarea id="ppr-f-notes" class="ppr-textarea" ${editBlocked ? raw('disabled') : raw('')}>${p.notes || ''}</textarea>
        </div>
      </div>
      <div class="ppr-form-footer">
        ${
          p.status === 'inbox'
            ? html`<button
                  type="button"
                  class="ppr-btn"
                  data-ppr-act="save-meta"
                  title="${editReason || t('ppr.save_title', 'Save metadata changes')}"
                  ${editBlocked ? raw('disabled') : raw('')}
                >
                  ${t('ppr.save_btn', 'Save changes')}
                </button>
                <button
                  type="submit"
                  class="ppr-btn is-primary"
                  data-ppr-act="accept-file"
                  title="${editReason || t('ppr.accept_file_title', 'Save metadata and archive this document to its folder')}"
                  ${editBlocked ? raw('disabled') : raw('')}
                >
                  ${t('ppr.accept_file_btn', 'Accept & File')}
                </button>`
            : html`<button
                type="submit"
                class="ppr-btn is-primary"
                data-ppr-act="save-meta"
                title="${editReason || t('ppr.save_title', 'Save metadata changes')}"
                ${editBlocked ? raw('disabled') : raw('')}
              >
                ${t('ppr.save_btn', 'Save changes')}
              </button>`
        }
      </div>
    </form>

    ${
      p.is_pdf && _settings.pdf_tools_available
        ? html`<section class="ppr-card" aria-label="${t('ppr.pdf_tools_heading', 'PDF tools')}">
            <h3 class="ppr-card-title">${t('ppr.pdf_tools_heading', 'PDF tools')}</h3>
            <div class="ppr-pdf-inline">
              <div>
                <button
                  type="button"
                  class="ppr-btn is-sm"
                  data-ppr-act="rotate-pdf"
                  title="${editReason || t('ppr.rotate_title', 'Rotate all pages clockwise by 90 degrees')}"
                  ${editBlocked ? raw('disabled') : raw('')}
                >
                  ${iconSvg('rotate')}
                  <span>${t('ppr.rotate_btn', 'Rotate 90°')}</span>
                </button>
              </div>
              <div class="ppr-split-row">
                <div class="ppr-field">
                  <label class="ppr-label" for="ppr-split-pages">${t('ppr.split_label', 'Extract pages')}</label>
                  <input
                    id="ppr-split-pages"
                    class="ppr-input"
                    type="text"
                    placeholder="${t('ppr.split_ph', 'e.g. 1-2 or 3')}"
                    ${editBlocked ? raw('disabled') : raw('')}
                  />
                </div>
                <button
                  type="button"
                  class="ppr-btn is-sm"
                  data-ppr-act="split-pdf"
                  title="${editReason || t('ppr.split_title', 'Extract the entered page range into a new PDF in Inbox')}"
                  ${editBlocked ? raw('disabled') : raw('')}
                >
                  ${t('ppr.split_btn', 'Split PDF')}
                </button>
              </div>
            </div>
          </section>`
        : ''
    }

    <details class="ppr-fold">
      <summary>
        <span>${t('ppr.ocr_heading', 'Indexed text (OCR)')}</span>
        ${iconSvg('chevron')}
      </summary>
      <pre class="ppr-ocr-pre">${ocrText.trim() || t('ppr.ocr_empty', 'No extracted text stored for this document.')}</pre>
    </details>`;
}

function renderAll() {
  syncWindowClasses();
  renderSidebar();
  renderHeader();
  renderChips();
  renderBanners();
  renderList();
  renderDetail();
}

function wireEvents(win) {
  win.addEventListener('click', (ev) => {
    const target = /** @type {HTMLElement | null} */ (ev.target);
    if (!target) return;

    const wact = target.closest('[data-pprw]')?.getAttribute('data-pprw');
    if (wact === 'min') {
      const d = dm();
      if (d?.minimize) d.minimize(DOCK_ID);
      else win.classList.add('window-minimized');
      return;
    }
    if (wact === 'max') {
      if (win.dataset.snapped) restoreWindowSnap?.(win, DOCK_ID);
      else applyWindowSnap?.(win, 'maximize', DOCK_ID);
      return;
    }
    if (wact === 'close') {
      closePapersApp();
      return;
    }

    const tabId = target.closest('[data-ppr-tab]')?.getAttribute('data-ppr-tab');
    if (tabId && (tabId === 'inbox' || tabId === 'filed' || tabId === 'expiring' || tabId === 'search')) {
      _tab = tabId;
      _sidebarOpen = false;
      _inspectorOpen = false;
      syncWindowClasses();
      void loadList();
      return;
    }

    const scopeId = target.closest('[data-ppr-scope]')?.getAttribute('data-ppr-scope');
    if (scopeId && (scopeId === 'all' || scopeId === 'personal' || scopeId === 'household')) {
      _scope = scopeId;
      _sidebarOpen = false;
      syncWindowClasses();
      void loadList();
      return;
    }

    const catEl = target.closest('[data-ppr-cat]');
    if (catEl) {
      const nextCat = catEl.getAttribute('data-ppr-cat') || '';
      _category = _category === nextCat && nextCat !== '' ? '' : nextCat;
      _sidebarOpen = false;
      syncWindowClasses();
      void loadList();
      return;
    }

    const viewId = target.closest('[data-ppr-view]')?.getAttribute('data-ppr-view');
    if (viewId === 'list' || viewId === 'grid') {
      _viewMode = viewId;
      renderHeader();
      renderList();
      return;
    }

    const selectId = target.closest('[data-ppr-select]')?.getAttribute('data-ppr-select');
    if (selectId) {
      _selectedId = selectId;
      _inspectorOpen = true;
      _errorMsg = '';
      syncWindowClasses();
      renderBanners();
      renderList();
      void loadDetail(selectId);
      return;
    }

    const act = target.closest('[data-ppr-act]')?.getAttribute('data-ppr-act');
    if (!act) return;
    if (act === 'pick-upload') {
      /** @type {HTMLInputElement | null} */ (win.querySelector('#ppr-upload-file'))?.click();
    } else if (act === 'toggle-sidebar') {
      _sidebarOpen = !_sidebarOpen;
      syncWindowClasses();
    } else if (act === 'close-sidebar') {
      _sidebarOpen = false;
      syncWindowClasses();
    } else if (act === 'close-inspector') {
      _inspectorOpen = false;
      syncWindowClasses();
    } else if (act === 'clear-filters') {
      _category = '';
      _scope = 'all';
      _query = '';
      const searchEl = /** @type {HTMLInputElement | null} */ (win.querySelector('#ppr-search'));
      if (searchEl) searchEl.value = '';
      void loadList();
    } else if (act === 'ask-kib') {
      /** @type {any} */ (window).openKibWindow?.('mgmt-pane-ai-chat');
    } else if (act === 'save-meta') {
      if (target.closest('button')?.getAttribute('type') !== 'submit') void handleSaveOrFile(false);
    } else if (act === 'delete') {
      handleDeletePaper();
    } else if (act === 'rotate-pdf') {
      void handleRotatePdf();
    } else if (act === 'split-pdf') {
      void handleSplitPdf();
    } else if (act === 'merge-selected') {
      void handleMergeSelected();
    } else if (act === 'clear-merge') {
      _mergeIds.clear();
      renderList();
    }
  });

  win.addEventListener('submit', (ev) => {
    const form = /** @type {HTMLFormElement | null} */ (ev.target);
    if (form?.id === 'ppr-meta-form') {
      ev.preventDefault();
      const paper = activePaper();
      void handleSaveOrFile(paper?.status === 'inbox');
    }
  });

  win.addEventListener('change', (ev) => {
    const target = /** @type {HTMLInputElement | HTMLSelectElement | null} */ (ev.target);
    if (!target) return;
    if (target.id === 'ppr-upload-file') {
      const files = /** @type {HTMLInputElement} */ (target).files;
      if (files?.length) void handleFilesUpload(files);
      target.value = '';
      return;
    }
    if (target.id === 'ppr-autofile-cb') {
      void handleToggleAutoFile(/** @type {HTMLInputElement} */ (target).checked);
      return;
    }
    const mergeId = target.getAttribute('data-ppr-merge-id');
    if (mergeId) {
      const checked = /** @type {HTMLInputElement} */ (target).checked;
      if (checked) _mergeIds.add(mergeId);
      else _mergeIds.delete(mergeId);
      target.closest('.ppr-grid-item')?.classList.toggle('is-checked', checked);
      renderMergeBar();
    }
  });

  win.addEventListener('input', (ev) => {
    const target = /** @type {HTMLInputElement | null} */ (ev.target);
    if (target?.id === 'ppr-search') {
      _query = target.value;
      if (_searchTimer) clearTimeout(_searchTimer);
      _searchTimer = setTimeout(() => {
        if (isOpen()) void loadList();
      }, 150);
    }
  });

  const dz = win.querySelector('#ppr-dropzone');
  if (dz) {
    dz.addEventListener('dragover', (ev) => {
      ev.preventDefault();
      if (!_dragOver) {
        _dragOver = true;
        dz.classList.add('is-dragover');
        renderBanners();
      }
    });
    dz.addEventListener('dragleave', (ev) => {
      const rel = /** @type {DragEvent} */ (ev).relatedTarget;
      if (!rel || !dz.contains(/** @type {Node} */ (rel))) {
        _dragOver = false;
        dz.classList.remove('is-dragover');
        renderBanners();
      }
    });
    dz.addEventListener('drop', (ev) => {
      ev.preventDefault();
      _dragOver = false;
      dz.classList.remove('is-dragover');
      renderBanners();
      const files = /** @type {DragEvent} */ (ev).dataTransfer?.files;
      if (files?.length) void handleFilesUpload(files);
    });
  }
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  const ctl = (act, cls, key, words) =>
    html`<button
      type="button"
      class="win-btn ${cls}"
      data-pprw="${act}"
      title="${t(key, words)}"
      data-i18n-title="${key}"
      aria-label="${t(key, words)}"
      data-i18n-aria-label="${key}"
    ></button>`;
  document.body.insertAdjacentHTML(
    'beforeend',
    html`<div
      id="${WIN_ID}"
      class="os-window papers-window"
      role="dialog"
      aria-labelledby="ppr-win-title"
      data-phone-head="1"
    >
      <div class="os-window-header">
        <div class="os-window-title">
          <svg class="ic ppr-ic" aria-hidden="true"><use href="${ICON}" /></svg>
          <span id="ppr-win-title" data-i18n="ppr.title">${appTitle()}</span>
        </div>
        <div class="os-window-controls">
          ${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}
          ${ctl('max', 'max-btn', 'ui.maximize', 'Maximize')}
          ${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}
        </div>
      </div>

      <div class="ppr-body">
        <button
          type="button"
          class="ppr-sidebar-backdrop"
          data-ppr-act="close-sidebar"
          aria-label="${t('diagnostics.close_btn', 'Close')}"
        ></button>

        <aside class="ppr-sidebar" id="ppr-sidebar" aria-label="${t('ppr.nav_label', 'Papers views')}"></aside>

        <main class="ppr-main" id="ppr-dropzone" aria-label="${t('ppr.list_label', 'Document list')}">
          <header class="ppr-head">
            <button
              type="button"
              class="ppr-menu-btn"
              data-ppr-act="toggle-sidebar"
              aria-label="${t('ppr.menu_toggle', 'Folders and views')}"
              title="${t('ppr.menu_toggle', 'Folders and views')}"
            >
              ${iconSvg('menu')}
            </button>
            <div class="ppr-head-title-wrap">
              <h1 class="ppr-h1" id="ppr-view-title">${t('ppr.tab_inbox', 'Inbox')}</h1>
              <span class="ppr-head-count" id="ppr-head-count"></span>
            </div>
            <label class="ppr-search-wrap" for="ppr-search">
              ${iconSvg('search')}
              <input
                type="search"
                id="ppr-search"
                class="ppr-search-input"
                placeholder="${t('ppr.search_box_ph', 'Search sender, amount, or text inside papers')}"
                aria-label="${t('ppr.search_box_ph', 'Search sender, amount, or text inside papers')}"
              />
            </label>
            <div class="ppr-head-tools">
              <div
                class="ppr-view-seg"
                id="ppr-view-seg"
                role="group"
                aria-label="${t('ppr.view_mode_label', 'View mode')}"
              ></div>
              <button
                type="button"
                class="ppr-kib-head-btn"
                data-ppr-act="ask-kib"
                title="${t('ppr.ask_kib_title', 'Open Ask Kib to ask questions about your paperwork')}"
              >
                <svg class="ic ppr-ic" aria-hidden="true"><use href="#i-kib" /></svg>
                <span class="ppr-kib-head-text">${t('ppr.ask_kib', 'Ask Kib')}</span>
              </button>
            </div>
          </header>

          <div class="ppr-subbar">
            <div
              class="ppr-chips-row"
              id="ppr-chips-row"
              data-side-scroll="1"
              role="group"
              aria-label="${t('ppr.category_filter', 'Filter by category')}"
            ></div>
            <div class="ppr-merge-bar" id="ppr-merge-bar" hidden></div>
          </div>

          <div class="ppr-banner-slot" id="ppr-banner-slot"></div>

          <div class="ppr-list-wrap" id="ppr-list"></div>
        </main>

        <section
          class="ppr-inspector"
          id="ppr-detail"
          aria-label="${t('ppr.detail_label', 'Document details')}"
        ></section>
      </div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  const hdr = /** @type {HTMLElement | null} */ (win.querySelector('.os-window-header'));
  if (hdr) makeDraggable?.(win, hdr);
  const chipRow = /** @type {HTMLElement | null} */ (win.querySelector('#ppr-chips-row'));
  if (chipRow) _stopSideScroll = watchSideScroll(chipRow);
  wireEvents(win);
  return win;
}

function showWindow() {
  const win = ensureWindow();
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  const d = dm();
  if (d) {
    d.register?.(DOCK_ID, win, ICON, appTitle(), false);
    if (d.windows?.[DOCK_ID]) {
      d.windows[DOCK_ID].onClose = closePapersApp;
    }
    d.restore?.(DOCK_ID);
  }
  bringToFront?.(win);
  return win;
}

export function closePapersApp() {
  if (_searchTimer) {
    clearTimeout(_searchTimer);
    _searchTimer = null;
  }
  if (_stopSideScroll) {
    _stopSideScroll();
    _stopSideScroll = null;
  }
  if (_stopTableScroll) {
    _stopTableScroll();
    _stopTableScroll = null;
  }
  _reqSeq += 1;
  _detailSeq += 1;
  _tab = 'inbox';
  _scope = 'all';
  _viewMode = 'list';
  _category = '';
  _query = '';
  _papers = [];
  _counts = { all: 0, inbox: 0, filed: 0, expiring: 0 };
  _allCategories = [...DEFAULT_CATEGORIES];
  _settings = {
    auto_file_enabled: false,
    auto_file_threshold: 0.85,
    default_scope: 'personal',
    pdf_tools_available: true,
    can_write_household: true,
  };
  _selectedId = '';
  _selectedDetail = null;
  _mergeIds = new Set();
  _uploading = false;
  _dragOver = false;
  _busy = false;
  _sidebarOpen = false;
  _inspectorOpen = false;
  _errorMsg = '';

  const d = dm();
  d?.unregister?.(DOCK_ID);
  const win = document.getElementById(WIN_ID);
  if (win) win.remove();
}

export async function openPapersApp() {
  const user = currentUser();
  if (!user || !canOpen('papers', user)) return;
  showWindow();
  renderAll();
  await loadList();
}

export default { openPapersApp, closePapersApp };
