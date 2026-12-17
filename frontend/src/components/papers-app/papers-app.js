/**
 * Built-in native Papers app (Wave 2).
 * Household paperwork inbox, local OCR & heuristic metadata filing, 1-click Accept & File
 * into Papers/<YYYY>/<Category>/, optional auto-file high-confidence toggle, expiry tracker,
 * FTS5 search (system-disk SQLite — zero pool/HDD wakes), and built-in PDF tools.
 * Loaded lazily on first open (0 B first-load budget).
 */
import { api } from '../../api.js';
import { formatBytes, formatDate, formatFixed, formatNumber } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { canOpen, currentUser } from '../../route-access.js';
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

const dm = () => /** @type {any} */ (window).DockManager;
const appTitle = () => t('ppr.title', 'Papers');

/** @type {'inbox' | 'filed' | 'expiring' | 'search'} */
let _tab = 'inbox';
/** @type {'all' | 'personal' | 'household'} */
let _scope = 'all';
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
let _busy = false;
let _errorMsg = '';
let _reqSeq = 0;
let _detailSeq = 0;
/** @type {ReturnType<typeof setTimeout> | null} */
let _searchTimer = null;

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
  renderDropzone();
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
    renderDetail();
  } finally {
    _uploading = false;
    if (isOpen()) renderDropzone();
  }
}

async function handleToggleAutoFile(enabled) {
  if (_busy) return;
  _busy = true;
  renderToolbar();
  try {
    const res = await api.put('/api/papers/settings', { auto_file_enabled: Boolean(enabled) });
    if (!isOpen()) return;
    _settings = { ..._settings, ...res };
    showToast(t('ppr.auto_file_saved', 'Auto-file preference saved'), 'success');
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.save_failed', 'Could not save changes.');
    showToast(_errorMsg, 'error');
  } finally {
    _busy = false;
    if (isOpen()) {
      renderToolbar();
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
        showToast(t('ppr.delete_done', 'Paper deleted'), 'success');
        await loadList();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ppr.delete_failed', 'Could not delete paper.');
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
    renderDetail();
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

function renderToolbar() {
  const el = document.getElementById('ppr-toolbar');
  if (!el) return;
  const tabs = [
    { id: 'inbox', label: t('ppr.tab_inbox', 'Inbox'), count: _counts.inbox },
    { id: 'filed', label: t('ppr.tab_filed', 'Filed'), count: _counts.filed },
    { id: 'expiring', label: t('ppr.tab_expiring', 'Expiring'), count: _counts.expiring },
    { id: 'search', label: t('ppr.tab_search', 'Search'), count: _counts.all },
  ];
  const scopes = [
    { id: 'all', label: t('ppr.scope_all', 'All') },
    { id: 'personal', label: t('ppr.scope_personal', 'Personal') },
    { id: 'household', label: t('ppr.scope_household', 'Household') },
  ];
  el.innerHTML = html`<div class="ppr-tabs" role="tablist" aria-label="${t('ppr.nav_label', 'Papers views')}">
      ${tabs.map(
        (tb) => html`<button
          type="button"
          role="tab"
          aria-selected="${_tab === tb.id ? 'true' : 'false'}"
          class="ppr-tab ${_tab === tb.id ? 'is-active' : ''}"
          data-ppr-tab="${tb.id}"
        >
          <span>${tb.label}</span>
          <span class="ppr-tab-count">${formatNumber(tb.count || 0)}</span>
        </button>`
      )}
    </div>
    <div class="ppr-toolbar-right">
      <div class="ppr-scope-group" role="group" aria-label="${t('ppr.scope_label', 'Scope')}">
        ${scopes.map(
          (sc) => html`<button
            type="button"
            class="ppr-scope-btn ${_scope === sc.id ? 'is-active' : ''}"
            aria-pressed="${_scope === sc.id ? 'true' : 'false'}"
            data-ppr-scope="${sc.id}"
          >
            ${sc.label}
          </button>`
        )}
      </div>
      <label class="ppr-autofile" title="${t('ppr.auto_file_hint', 'File uploads automatically when confidence is at least 85%.')}">
        <input
          type="checkbox"
          id="ppr-autofile-cb"
          ${_settings.auto_file_enabled ? raw('checked') : raw('')}
          ${_busy ? raw('disabled') : raw('')}
        />
        <span>${t('ppr.auto_file_label', 'Auto-file high confidence')}</span>
      </label>
      <button
        type="button"
        class="ppr-btn is-sm"
        data-ppr-act="ask-kib"
        title="${t('ppr.ask_kib_title', 'Open Ask Kib to ask questions about your paperwork')}"
      >
        ${t('ppr.ask_kib', 'Ask Kib')}
      </button>
    </div>`;
}

function renderDropzone() {
  const el = document.getElementById('ppr-dropzone');
  if (!el) return;
  const uploadDisabled = _uploading;
  el.innerHTML = html`<p class="ppr-dropzone-text">
      ${
        _uploading
          ? t('ppr.uploading', 'Scanning and extracting…')
          : t('ppr.upload_hint', 'Drop PDF, image, or text files here, or choose files to scan and file.')
      }
    </p>
    <div class="ppr-dropzone-actions">
      <button
        type="button"
        class="ppr-btn is-primary is-sm"
        data-ppr-act="pick-upload"
        title="${uploadDisabled ? t('ppr.uploading', 'Scanning and extracting…') : t('ppr.upload_btn', 'Upload document')}"
        ${uploadDisabled ? raw('disabled') : raw('')}
      >
        ${t('ppr.upload_btn', 'Upload document')}
      </button>
      <input
        type="file"
        id="ppr-upload-file"
        class="ppr-hidden-file"
        accept=".pdf,.png,.jpg,.jpeg,.webp,.txt,application/pdf,image/png,image/jpeg,image/webp,text/plain"
        multiple
        aria-label="${t('ppr.upload_btn', 'Upload document')}"
      />
    </div>`;
}

function renderFilters() {
  const sel = /** @type {HTMLSelectElement | null} */ (document.getElementById('ppr-category-filter'));
  if (!sel) return;
  sel.innerHTML = html`<option value="">${t('ppr.category_all', 'All categories')}</option>
    ${_allCategories.map(
      (cat) => html`<option value="${cat}" ${_category === cat ? raw('selected') : raw('')}>${catLabel(cat)}</option>`
    )}`;
}

function renderMergeBar() {
  const mergeBar = document.getElementById('ppr-merge-bar');
  if (!mergeBar) return;
  const mergeCount = _mergeIds.size;
  if (mergeCount >= 2 && _settings.pdf_tools_available) {
    mergeBar.hidden = false;
    mergeBar.innerHTML = html`<button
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

function renderList() {
  renderMergeBar();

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
    listEl.innerHTML = html`<div class="ppr-empty" role="status">
      <p class="ppr-empty-title">${title}</p>
      <p class="ppr-empty-sub">${body}</p>
    </div>`;
    return;
  }

  listEl.innerHTML = html`${_papers.map((p) => {
    const active = p.id === _selectedId;
    const amt = formatAmount(p.amount, p.currency);
    const exp = expiryBadge(p);
    const pct = Math.round(Number(p.confidence || 0) * 100);
    const subParts = [p.sender, p.doc_date ? formatDate(p.doc_date) : ''].filter(Boolean);
    return html`<div class="ppr-item ${active ? 'is-active' : ''}">
      ${
        p.is_pdf
          ? html`<input
            type="checkbox"
            class="ppr-item-check"
            data-ppr-merge-id="${p.id}"
            aria-label="${t('ppr.select_merge', 'Select {title} for PDF merge', { title: p.title })}"
            ${_mergeIds.has(p.id) ? raw('checked') : raw('')}
          />`
          : ''
      }
      <button type="button" class="ppr-item-btn" data-ppr-select="${p.id}" aria-pressed="${active ? 'true' : 'false'}">
        <span class="ppr-item-top">
          <span class="ppr-item-title">${p.title}</span>
          ${amt ? html`<span class="ppr-item-amount">${amt}</span>` : ''}
        </span>
        ${subParts.length ? html`<span class="ppr-item-sub">${subParts.join(' · ')}</span>` : ''}
        <span class="ppr-badges">
          <span class="ppr-badge">${catLabel(p.category)}</span>
          <span class="ppr-badge">${p.scope === 'household' ? t('ppr.scope_household', 'Household') : t('ppr.scope_personal', 'Personal')}</span>
          ${
            p.status === 'inbox'
              ? html`<span class="ppr-badge is-brand">${t('ppr.confidence_badge', '{pct}% match', { pct: formatNumber(pct) })}</span>`
              : html`<span class="ppr-badge is-ok">${t('ppr.status_filed', 'Filed')}</span>`
          }
          ${exp ? html`<span class="ppr-badge ${exp.cls}">${exp.text}</span>` : ''}
        </span>
      </button>
    </div>`;
  })}`;
}

function renderDetail() {
  const el = document.getElementById('ppr-detail');
  if (!el) return;
  const p = activePaper();
  if (!p) {
    el.innerHTML = html`${_errorMsg ? html`<div class="ppr-banner is-err" role="alert">${_errorMsg}</div>` : ''}
      <div class="ppr-empty" role="status">
        <p class="ppr-empty-title">${t('ppr.doc_count', '{count, plural, one {# document} other {# documents}}', { count: _papers.length })}</p>
        <p class="ppr-empty-sub">${t('ppr.select_prompt', 'Select a paper to inspect metadata, file it, or run PDF tools.')}</p>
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
  const dlHref = signedUrl(`/api/papers/${encodeURIComponent(p.id)}/download`, SHORT_URL_SECS);
  const previewHref = signedUrl(`/api/papers/${encodeURIComponent(p.id)}/download?inline=1`, SHORT_URL_SECS);
  const tagsVal = Array.isArray(p.tags) ? p.tags.join(', ') : '';
  const ocrText = typeof p.ocr_text === 'string' ? p.ocr_text : p.ocr_preview || '';
  const cats = _allCategories.includes(p.category) ? _allCategories : [..._allCategories, p.category];
  const hhScopeDisabled = !_settings.can_write_household && p.scope !== 'household';

  el.innerHTML = html`${_errorMsg ? html`<div class="ppr-banner is-err" role="alert">${_errorMsg}</div>` : ''}
    ${!canEdit ? html`<div class="ppr-banner" role="status">${t('ppr.readonly_note', 'Read-only Household paper. Adults can edit, file, or delete it.')}</div>` : ''}
    <div class="ppr-detail-head">
      <div>
        <h2 class="ppr-detail-title">${p.title}</h2>
        <div class="ppr-badges">
          <span class="ppr-badge ${p.status === 'filed' ? 'is-ok' : 'is-brand'}">
            ${p.status === 'filed' ? t('ppr.status_filed', 'Filed') : t('ppr.status_inbox', 'Inbox')}
          </span>
          <span class="ppr-badge">${formatBytes(Number(p.size_bytes || 0))}</span>
          ${
            p.page_count > 0
              ? html`<span class="ppr-badge">${t('ppr.page_count', '{count, plural, one {# page} other {# pages}}', { count: p.page_count })}</span>`
              : ''
          }
          ${
            p.status === 'inbox'
              ? html`<span class="ppr-badge is-brand">${t('ppr.confidence_badge', '{pct}% match', { pct: formatNumber(pct) })}</span>`
              : ''
          }
          ${exp ? html`<span class="ppr-badge ${exp.cls}">${exp.text}</span>` : ''}
        </div>
      </div>
      <div class="ppr-detail-actions">
        <a class="ppr-btn is-sm" href="${previewHref}" target="_blank" rel="noopener noreferrer">
          ${t('ppr.preview_btn', 'Preview')}
        </a>
        <a class="ppr-btn is-sm" href="${dlHref}" download="${p.original_filename}">
          ${t('ppr.download_btn', 'Download')}
        </a>
        <button
          type="button"
          class="ppr-btn is-danger is-sm"
          data-ppr-act="delete"
          title="${editReason || t('ppr.delete_btn', 'Delete')}"
          ${editBlocked ? raw('disabled') : raw('')}
        >
          ${t('ppr.delete_btn', 'Delete')}
        </button>
      </div>
    </div>

    <form class="ppr-card" id="ppr-meta-form">
      <div class="ppr-card-head">
        <h3 class="ppr-card-title">${p.status === 'inbox' ? t('ppr.suggested_path', 'Filing path') : t('ppr.stored_path', 'Archived path')}</h3>
        <p class="ppr-path-note">${p.status === 'filed' ? p.display_path : p.suggested_path}</p>
      </div>
      <div class="ppr-form-grid">
        <div class="ppr-field is-full">
          <label class="ppr-label" for="ppr-f-title">${t('ppr.field_title', 'Title')}</label>
          <input id="ppr-f-title" class="ppr-input" type="text" value="${p.title || ''}" ${editBlocked ? raw('disabled') : raw('')} />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-f-sender">${t('ppr.field_sender', 'Sender')}</label>
          <input id="ppr-f-sender" class="ppr-input" type="text" value="${p.sender || ''}" ${editBlocked ? raw('disabled') : raw('')} />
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
          <input id="ppr-f-date" class="ppr-input" type="date" value="${p.doc_date || ''}" ${editBlocked ? raw('disabled') : raw('')} />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-f-expiry">${t('ppr.field_expiry', 'Expiry / renewal date')}</label>
          <input id="ppr-f-expiry" class="ppr-input" type="date" value="${p.expiry_date || ''}" ${editBlocked ? raw('disabled') : raw('')} />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-f-amount">${t('ppr.field_amount', 'Amount')}</label>
          <input
            id="ppr-f-amount"
            class="ppr-input"
            type="number"
            step="0.01"
            min="0"
            value="${p.amount !== null && p.amount !== undefined ? String(p.amount) : ''}"
            ${editBlocked ? raw('disabled') : raw('')}
          />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-f-currency">${t('ppr.field_currency', 'Currency')}</label>
          <input id="ppr-f-currency" class="ppr-input" type="text" maxlength="8" value="${p.currency || ''}" ${editBlocked ? raw('disabled') : raw('')} />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-f-tags">${t('ppr.field_tags', 'Tags (comma-separated)')}</label>
          <input id="ppr-f-tags" class="ppr-input" type="text" value="${tagsVal}" ${editBlocked ? raw('disabled') : raw('')} />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-f-scope">${t('ppr.field_scope', 'Scope')}</label>
          <select id="ppr-f-scope" class="ppr-select" ${editBlocked ? raw('disabled') : raw('')}>
            <option value="personal" ${p.scope === 'personal' ? raw('selected') : raw('')}>
              ${t('ppr.scope_personal', 'Personal')}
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
        <div class="ppr-field is-full">
          <label class="ppr-label" for="ppr-f-notes">${t('ppr.field_notes', 'Notes')}</label>
          <textarea id="ppr-f-notes" class="ppr-textarea" ${editBlocked ? raw('disabled') : raw('')}>${p.notes || ''}</textarea>
        </div>
      </div>
      <div class="ppr-form-footer">
        <button
          type="button"
          class="ppr-btn"
          data-ppr-act="save-meta"
          title="${editReason || t('ppr.save_title', 'Save metadata changes')}"
          ${editBlocked ? raw('disabled') : raw('')}
        >
          ${t('ppr.save_btn', 'Save changes')}
        </button>
        ${
          p.status === 'inbox'
            ? html`<button
              type="submit"
              class="ppr-btn is-primary"
              data-ppr-act="accept-file"
              title="${editReason || t('ppr.accept_file_title', 'Save metadata and archive this document to its folder')}"
              ${editBlocked ? raw('disabled') : raw('')}
            >
              ${t('ppr.accept_file_btn', 'Accept & File')}
            </button>`
            : ''
        }
      </div>
    </form>

    ${
      p.is_pdf && _settings.pdf_tools_available
        ? html`<section class="ppr-card" aria-label="${t('ppr.pdf_tools_heading', 'PDF tools')}">
          <h3 class="ppr-card-title">${t('ppr.pdf_tools_heading', 'PDF tools')}</h3>
          <div class="ppr-pdf-row">
            <button
              type="button"
              class="ppr-btn"
              data-ppr-act="rotate-pdf"
              title="${editReason || t('ppr.rotate_title', 'Rotate all pages clockwise by 90 degrees')}"
              ${editBlocked ? raw('disabled') : raw('')}
            >
              ${t('ppr.rotate_btn', 'Rotate 90°')}
            </button>
            <div class="ppr-split-group">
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
                class="ppr-btn"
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

    <section class="ppr-card" aria-label="${t('ppr.ocr_heading', 'Indexed text (OCR)')}">
      <h3 class="ppr-card-title">${t('ppr.ocr_heading', 'Indexed text (OCR)')}</h3>
      <pre class="ppr-ocr-pre">${ocrText.trim() || t('ppr.ocr_empty', 'No extracted text stored for this document.')}</pre>
    </section>`;
}

function renderAll() {
  renderToolbar();
  renderDropzone();
  renderFilters();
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
      if (win.dataset.snapped === 'maximize') restoreWindowSnap?.(win, DOCK_ID);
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
      void loadList();
      if (tabId === 'search') {
        /** @type {HTMLInputElement | null} */ (win.querySelector('#ppr-search'))?.focus();
      }
      return;
    }

    const scopeId = target.closest('[data-ppr-scope]')?.getAttribute('data-ppr-scope');
    if (scopeId && (scopeId === 'all' || scopeId === 'personal' || scopeId === 'household')) {
      _scope = scopeId;
      void loadList();
      return;
    }

    const selectId = target.closest('[data-ppr-select]')?.getAttribute('data-ppr-select');
    if (selectId) {
      _selectedId = selectId;
      _errorMsg = '';
      renderList();
      void loadDetail(selectId);
      return;
    }

    const act = target.closest('[data-ppr-act]')?.getAttribute('data-ppr-act');
    if (!act) return;
    if (act === 'pick-upload') {
      /** @type {HTMLInputElement | null} */ (win.querySelector('#ppr-upload-file'))?.click();
    } else if (act === 'ask-kib') {
      /** @type {any} */ (window).openKibWindow?.('mgmt-pane-ai-chat');
    } else if (act === 'save-meta') {
      void handleSaveOrFile(false);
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
    if (target.id === 'ppr-category-filter') {
      _category = target.value;
      void loadList();
      return;
    }
    const mergeId = target.getAttribute('data-ppr-merge-id');
    if (mergeId) {
      if (/** @type {HTMLInputElement} */ (target).checked) _mergeIds.add(mergeId);
      else _mergeIds.delete(mergeId);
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
      dz.classList.add('is-dragover');
    });
    dz.addEventListener('dragleave', () => {
      dz.classList.remove('is-dragover');
    });
    dz.addEventListener('drop', (ev) => {
      ev.preventDefault();
      dz.classList.remove('is-dragover');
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
      <div class="ppr-toolbar" id="ppr-toolbar"></div>
      <div class="ppr-dropzone" id="ppr-dropzone"></div>
      <div class="ppr-shell">
        <section class="ppr-list-pane" aria-label="${t('ppr.list_label', 'Document list')}">
          <div class="ppr-filter-bar">
            <input
              type="search"
              id="ppr-search"
              class="ppr-input"
              placeholder="${t('ppr.search_ph', 'Search title, sender, tags, or OCR text…')}"
              aria-label="${t('ppr.search_ph', 'Search title, sender, tags, or OCR text…')}"
            />
            <div class="ppr-filter-row">
              <select
                id="ppr-category-filter"
                class="ppr-select"
                aria-label="${t('ppr.category_filter', 'Filter by category')}"
              ></select>
            </div>
          </div>
          <div class="ppr-merge-bar" id="ppr-merge-bar" hidden></div>
          <div class="ppr-list" id="ppr-list"></div>
        </section>
        <section class="ppr-detail-pane" id="ppr-detail" aria-label="${t('ppr.detail_label', 'Document details')}"></section>
      </div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  const hdr = /** @type {HTMLElement | null} */ (win.querySelector('.os-window-header'));
  if (hdr) makeDraggable?.(win, hdr);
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
  _reqSeq += 1;
  _detailSeq += 1;
  _tab = 'inbox';
  _scope = 'all';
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
  _busy = false;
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
