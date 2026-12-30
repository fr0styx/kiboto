/**
 * Built-in native Papers app — 3-pane document filing desk.
 * Modeled on Kiboto's approved FilesHome, FilesFolder, Jobs, and ActivityHousehold boards:
 * recessed left sidebar, center browse & triage canvas (List + Grid views, category dot chips,
 * multi-facet filter & sort strip, calm expiring & duplicate banners, unified bulk actions bar,
 * Spending & Tax Summary view, Auto-matching Rules canvas), and right inspector & filing side sheet
 * (ASN, custom fields, duplicate jump links, editable OCR, re-extract, and rule editor).
 * Loaded lazily on first open (0 B first-load budget).
 */
import { api } from '../../api.js';
import { invalidateSwrPrefix, readSwr, writeSwr, isSwrSame } from '../../app-swr.js';
import { setStateHooks, applyPendingAppState } from '../dock/app-state-registry.js';
import { formatBytes, formatDate, formatFixed, formatNumber } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { addLateIcons } from '../../icons/late-icons.js';
import { canOpen, currentUser } from '../../route-access.js';
import { watchSideScroll } from '../../side-scroll.js';
import { SHORT_URL_SECS, signedUrl } from '../../signed-url.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import '../../styles/papers-lazy.css';
import { attachFilterChipBar, attachMobileCardTables, attachMobileOverflowBar } from '../../ui/mobile-primitives.js';

await loadTexts('papers');
addLateIcons();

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

const CUSTOM_FIELD_PRESETS = [
  'Policy #',
  'Account #',
  'Tax Year',
  'Invoice #',
  'Warranty Period',
  'Provider',
  'Patient',
  'Property',
];

const MAX_CUSTOM_FIELDS = 12;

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
  chart:
    '<line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/>',
  bookmark: '<path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/>',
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
  filter: '<path d="M3 5h18l-7 8v6l-4 2v-8z"/>',
  copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
  x: '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
  arrowUp: '<line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/>',
  arrowDown: '<line x1="12" y1="5" x2="12" y2="19"/><polyline points="19 12 12 19 5 12"/>',
  mail: '<rect x="3" y="5" width="18" height="14" rx="2"/><polyline points="3 7 12 13 21 7"/>',
  next: '<polyline points="9 18 15 12 9 6"/>',
  external:
    '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/>',
  sparkles: '<path d="M12 3l1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2z"/>',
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

/** @type {'inbox' | 'filed' | 'expiring' | 'search' | 'summary' | 'rules' | 'mail'} */
let _tab = 'inbox';
/** The tabs that show no paper list: the summary, the rules and From e-mail. */
const toolTab = () => _tab === 'summary' || _tab === 'rules' || _tab === 'mail';
/** @type {any} papers-mail.js once imported (From e-mail, later-papers: its own words and sheet) */
let _mailMod = null;
let _mailPaused = 0;
/** @type {'all' | 'personal' | 'household'} */
let _scope = 'all';
/** @type {'list' | 'grid'} */
let _viewMode = 'list';
let _category = '';
let _year = '';
let _tag = '';
let _sender = '';
let _duplicatesOnly = false;
let _sort = 'updated';
/** @type {'asc' | 'desc'} */
let _order = 'desc';
let _query = '';
/** @type {any[]} */
let _papers = [];
let _counts = { all: 0, inbox: 0, filed: 0, expiring: 0, duplicates: 0 };
/** @type {{ years: string[], tags: string[], senders: string[] }} */
let _facets = { years: [], tags: [], senders: [] };
/** @type {any[]} */
let _savedViews = [];
let _activeSavedViewId = '';
let _savingView = false;
/** @type {any[]} */
let _rules = [];
let _selectedRuleId = '';
let _editingNewRule = false;
/** @type {any} */
let _summary = null;
let _summaryYear = '';
let _summaryCurrency = '';
/** @type {{ file: File, scope: string, message: string, duplicates: any[] } | null} */
let _dupConflict = null;
/** @type {string[]} */
let _allCategories = [...DEFAULT_CATEGORIES];
/** @type {any} */
let _settings = {
  auto_file_enabled: false,
  auto_file_threshold: 0.85,
  default_scope: 'personal',
  pdf_tools_available: true,
  can_write_household: true,
  ocr_available: false,
  ocr_engine: null,
  ocr_model: null,
};
let _selectedId = '';
/** @type {any} */
let _selectedDetail = null;
/** @type {Array<{ key: string, value: string }>} */
let _cfDraft = [];
let _cfDraftPaperId = '';
let _editingOcr = false;
/** @type {string | null} */
let _ocrDraft = null;
let _ocrRunning = false;
let _previewOpen = false;
let _previewPage = 1;
/** @type {'fit' | '100' | '150'} */
let _previewZoom = 'fit';
/** @type {0 | 90 | 180 | 270} */
let _previewRot = 0;
let _previewDrawerOpen = false;
let _previewOcrSearch = '';
let _keysHelpOpen = false;
/** @type {(() => void) | null} */
let _stopLightboxKeys = null;
/** @type {Set<string>} */
let _mergeIds = new Set();
let _total = 0;
let _loadingMore = false;
let _uploading = false;
let _dragOver = false;
let _busy = false;
let _sidebarOpen = false;
/** a phone folds the year, tag, sender and order filters under one button (board PapersPhone) */
let _filtersOpen = false;
let _inspectorOpen = false;
let _errorMsg = '';
let _reqSeq = 0;
let _detailSeq = 0;
/** @type {ReturnType<typeof setTimeout> | null} */
let _searchTimer = null;
/** @type {(() => void) | null} */
let _stopSideScroll = null;
/** @type {(() => void) | null} */
let _stopFilterScroll = null;
/** @type {(() => void) | null} */
let _stopTableScroll = null;
/** @type {ReturnType<typeof attachMobileOverflowBar> | null} */
let _overflowBar = null;
/** @type {(() => void) | null} */
let _stopCardTables = null;

function isOpen() {
  return Boolean(document.getElementById(WIN_ID));
}

function isPhoneShell() {
  return Boolean(document.body?.classList?.contains('phone-shell'));
}

function clearPhoneHeader() {
  /** @type {any} */ (globalThis).kibotoPhoneShell?.clearHeader?.(WIN_ID);
}

function openPapersViewsSheet() {
  const selectTab = (tabId) => {
    _tab = tabId;
    _activeSavedViewId = '';
    _savingView = false;
    _sidebarOpen = false;
    _inspectorOpen = false;
    renderAll();
    if (tabId === 'rules') void loadRules();
    else if (tabId === 'summary') void loadSummary();
    else if (tabId === 'mail') void loadMail();
    else void loadList();
  };
  const items = [
    {
      id: 'ppr-inbox',
      label: t('ppr.tab_inbox', 'Inbox'),
      subtitle: _counts.inbox ? String(_counts.inbox) : '',
      iconHref: '#i-papers',
      onClick: () => selectTab('inbox'),
    },
    {
      id: 'ppr-filed',
      label: t('ppr.tab_filed', 'Filed'),
      subtitle: _counts.filed ? String(_counts.filed) : '',
      iconHref: '#i-storage',
      onClick: () => selectTab('filed'),
    },
    {
      id: 'ppr-expiring',
      label: t('ppr.tab_expiring', 'Expiring soon'),
      subtitle: _counts.expiring ? String(_counts.expiring) : '',
      iconHref: '#i-clock',
      onClick: () => selectTab('expiring'),
    },
    {
      id: 'ppr-all',
      label: t('ppr.tab_all', 'All papers'),
      subtitle: _counts.all ? String(_counts.all) : '',
      iconHref: '#i-papers',
      onClick: () => selectTab('search'),
    },
    {
      id: 'ppr-sidebar-open',
      label: t('ppr.menu_toggle', 'Folders and views'),
      iconHref: '/zi-sprite.svg#zi-folder',
      onClick: () => {
        _sidebarOpen = true;
        syncWindowClasses();
        syncPhoneHeader();
      },
    },
    {
      id: 'ppr-summary',
      label: t('ppr.tab_summary', 'Summary'),
      iconHref: '#i-activity',
      onClick: () => selectTab('summary'),
    },
    {
      id: 'ppr-rules',
      label: t('ppr.nav_rules', 'Rules'),
      iconHref: '#i-sliders',
      onClick: () => selectTab('rules'),
    },
  ];
  if (canOpen('papers', currentUser())) {
    items.push({
      id: 'ppr-mail',
      label: t('ppr.nav_mail', 'From e-mail'),
      iconHref: '#i-globe',
      onClick: () => selectTab('mail'),
    });
  }
  if (!toolTab()) {
    const nextView = _viewMode === 'grid' ? 'list' : 'grid';
    items.push(
      {
        id: 'ppr-toggle-view',
        label: nextView === 'grid' ? t('ppr.view_grid', 'Grid') : t('ppr.view_list', 'List'),
        iconHref: '#i-grid',
        onClick: () => {
          _viewMode = nextView;
          renderHeader();
          renderList();
        },
      },
      {
        id: 'ppr-export-csv',
        label: t('ppr.export_csv', 'Export CSV'),
        iconHref: '/zi-sprite.svg#zi-download',
        onClick: () => document.getElementById('ppr-export-csv')?.click(),
      }
    );
  }
  items.push({
    id: 'ppr-ask-kib',
    label: t('ppr.ask_kib', 'Ask Kib'),
    iconHref: '#i-kib',
    onClick: () => /** @type {HTMLElement | null} */ (document.querySelector('[data-ppr-act="ask-kib"]'))?.click(),
  });
  void import('../../mobile-sheet.js').then(({ openMobileSheet }) => {
    openMobileSheet({ title: t('ppr.nav_label', 'Papers views'), items });
  });
}

function syncPhoneHeader() {
  const ps = /** @type {any} */ (globalThis).kibotoPhoneShell;
  const win = document.getElementById(WIN_ID);
  if (!ps?.setHeader || !isPhoneShell() || !win || !win.classList.contains('open')) return;
  if (_inspectorOpen) {
    const p = activePaper();
    const title = p ? String(p.title || p.original_filename || appTitle()) : currentHeading();
    ps.setHeader({
      pageId: WIN_ID,
      title,
      onBack: () => /** @type {any} */ (win).pageBack?.(),
      primaryAction: p
        ? {
            label: t('ppr.preview_btn', 'Preview'),
            onClick: () => {
              const link = /** @type {HTMLAnchorElement | null} */ (
                win.querySelector('.ppr-sheet-actions a[data-ppr-signed-path]')
              );
              if (link) link.click();
            },
          }
        : null,
      actions: [],
    });
    return;
  }
  if (_sidebarOpen) {
    ps.setHeader({
      pageId: WIN_ID,
      title: t('ppr.nav_label', 'Papers views'),
      onBack: () => /** @type {any} */ (win).pageBack?.(),
      actions: [],
    });
    return;
  }
  ps.setHeader({
    pageId: WIN_ID,
    title: currentHeading(),
    onTitleClick: () => openPapersViewsSheet(),
    titleAriaLabel: t('ppr.nav_label', 'Papers views'),
    onBack: null,
    actions: [
      {
        id: 'ppr-views',
        iconHref: '#i-papers',
        ariaLabel: t('ppr.menu_toggle', 'Folders and views'),
        onClick: () => openPapersViewsSheet(),
      },
      {
        id: 'ppr-upload',
        iconHref: '#i-plus',
        ariaLabel: t('ppr.upload_btn', 'Add paper'),
        onClick: () => /** @type {HTMLInputElement | null} */ (document.getElementById('ppr-upload-file'))?.click(),
      },
    ],
  });
}

function catLabel(cat) {
  const key = CAT_KEY_MAP[cat];
  if (key) return t(key, cat);
  const own = String(cat || '');
  return own.charAt(0).toUpperCase() + own.slice(1);
}

function formatAmount(amount, currency) {
  if (amount === null || amount === undefined || Number.isNaN(Number(amount))) return '';
  const num = formatFixed(Number(amount), 2);
  const cur = String(currency || '').trim();
  if (/^[A-Za-z]{3}$/.test(cur)) {
    try {
      return formatNumber(Number(amount), { style: 'currency', currency: cur.toUpperCase() });
    } catch {
      /* not a currency the browser knows: say its code */
    }
  }
  return cur ? `${cur} ${num}` : num;
}

/** Where a paper goes, in folder words: "Papers › 2026 › Insurance" (no file name, categories by their names). */
function friendlyPath(path) {
  const parts = String(path || '')
    .split('/')
    .filter(Boolean);
  if (parts.length > 1 && /\.[A-Za-z0-9]{1,5}$/.test(parts[parts.length - 1])) parts.pop();
  // a category's folder ("insurance") reads as the category's name
  const known = Object.keys(CAT_KEY_MAP);
  return parts
    .map((part) => {
      const cat = known.find((name) => name.toLowerCase() === part.toLowerCase());
      return cat ? catLabel(cat) : part;
    })
    .join(' › ');
}

/** How sure the reader was, in words (the number stays in the badge's title). */
function sureWords(confidence) {
  const c = Number(confidence || 0);
  if (c >= 0.9) return t('ppr.sure_high', 'Kiboto is sure');
  if (c >= 0.6) return t('ppr.sure_mid', 'Kiboto is fairly sure');
  return t('ppr.sure_low', 'Kiboto is not sure');
}

function currencyLabel(cur) {
  const clean = String(cur || '').trim();
  return clean || t('ppr.currency_unspecified', 'Unspecified');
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

function syncCfDraftFromPaper(paper) {
  const pid = paper?.id || '';
  if (pid === _cfDraftPaperId) return;
  _cfDraftPaperId = pid;
  _editingOcr = false;
  _ocrDraft = null;
  const rawCf = paper?.custom_fields && typeof paper.custom_fields === 'object' ? paper.custom_fields : {};
  _cfDraft = Object.entries(rawCf).map(([k, v]) => ({ key: String(k), value: String(v ?? '') }));
}

function uploadScope() {
  if (_scope === 'household' && _settings.can_write_household) return 'household';
  return 'personal';
}

function hasActiveFilters() {
  return Boolean(
    _category ||
    _year ||
    _tag ||
    _sender ||
    _duplicatesOnly ||
    _query.trim() ||
    _scope !== 'all' ||
    _sort !== 'updated' ||
    _order !== 'desc'
  );
}

function listParams() {
  const view = _tab === 'search' || toolTab() ? 'all' : _tab;
  const qs = new URLSearchParams();
  qs.set('view', view);
  qs.set('scope', _scope);
  if (_category) qs.set('category', _category);
  if (_year) qs.set('year', _year);
  if (_tag) qs.set('tag', _tag);
  if (_sender) qs.set('sender', _sender);
  if (_duplicatesOnly) qs.set('duplicates_only', 'true');
  if (_query.trim()) qs.set('q', _query.trim());
  qs.set('expiring_days', '90');
  if (_sort && _sort !== 'updated') {
    qs.set('sort', _sort);
    qs.set('order', _order);
  } else if (_order === 'asc') {
    qs.set('sort', 'updated');
    qs.set('order', 'asc');
  }
  return qs.toString();
}

function currentHeading() {
  if (_tab === 'summary') return t('ppr.summary_heading', 'Spending & tax summary');
  if (_tab === 'rules') return t('ppr.rules_heading', 'Auto-matching rules');
  if (_tab === 'mail') return t('ppr.mail_heading', 'From e-mail');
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
  win.classList.toggle('is-filters-open', _filtersOpen);
  syncPhoneHeader();
}

const DEFAULT_LIST_QS = 'view=inbox&scope=all&expiring_days=90';

function listSwrKey(qs) {
  return qs === DEFAULT_LIST_QS ? 'papers:list' : `papers:list:${qs}`;
}

function applyListPayload(res, { preserveSelectedId = '', append = false } = {}) {
  const incoming = Array.isArray(res?.items) ? res.items : [];
  if (append) {
    const seen = new Set(_papers.map((p) => p.id));
    _papers = [..._papers, ...incoming.filter((p) => !seen.has(p.id))];
  } else {
    _papers = incoming;
  }
  _total = Number.isFinite(Number(res?.total)) ? Number(res.total) : _papers.length;
  _counts = {
    all: 0,
    inbox: 0,
    filed: 0,
    expiring: 0,
    duplicates: 0,
    ...(res?.counts || {}),
  };
  if (res?.facets && typeof res.facets === 'object') {
    _facets = {
      years: Array.isArray(res.facets.years) ? res.facets.years : [],
      tags: Array.isArray(res.facets.tags) ? res.facets.tags : [],
      senders: Array.isArray(res.facets.senders) ? res.facets.senders : [],
    };
  }
  if (Array.isArray(res?.saved_views)) {
    _savedViews = res.saved_views;
  }
  if (Array.isArray(res?.all_categories) && res.all_categories.length) {
    _allCategories = res.all_categories;
  }
  if (res?.settings && typeof res.settings === 'object') {
    _settings = { ..._settings, ...res.settings };
  }
  _mailPaused = Number(res?.mail_paused || 0);
  _errorMsg = '';
  const validIds = new Set(_papers.map((p) => p.id));
  for (const id of [..._mergeIds]) {
    if (!validIds.has(id)) _mergeIds.delete(id);
  }
  if (preserveSelectedId) {
    _selectedId = preserveSelectedId;
  } else if (_selectedId && !validIds.has(_selectedId)) {
    _selectedId = _papers[0]?.id || '';
    _selectedDetail = null;
    _cfDraftPaperId = '';
    if (!_selectedId) _inspectorOpen = false;
  } else if (!_selectedId && _papers.length) {
    _selectedId = _papers[0].id;
  }
}

async function loadList({ preserveSelectedId = '', append = false, fromSwr = null, fromSwrDetail = null } = {}) {
  if (_tab === 'summary') {
    await loadSummary();
    return;
  }
  if (_tab === 'rules') {
    await loadRules();
    return;
  }
  if (_tab === 'mail') {
    await loadMail();
    return;
  }
  const seq = ++_reqSeq;
  const baseQs = listParams();
  const prevHadError = Boolean(_errorMsg);
  const preSelectedId = !append && fromSwr ? preserveSelectedId || _selectedId : '';
  let parallelDetailPromise = null;
  if (!append && preSelectedId) {
    parallelDetailPromise = loadDetail(preSelectedId, { fromSwr: fromSwrDetail });
  }
  if (append) {
    _loadingMore = true;
    renderList();
  }
  let skipRender = false;
  try {
    const offsetQs = append ? `&offset=${_papers.length}` : '';
    const res = await api.get(`/api/papers?${baseQs}${offsetQs}`);
    if (seq !== _reqSeq || !isOpen()) return;
    if (!append) {
      writeSwr(listSwrKey(baseQs), res);
    }
    applyListPayload(res, { preserveSelectedId, append });
    skipRender = Boolean(fromSwr && !prevHadError && res !== fromSwr && isSwrSame(fromSwr, res));
  } catch (err) {
    if (seq !== _reqSeq || !isOpen()) return;
    if (err?.status === 403) invalidateSwrPrefix('papers:');
    if (err?.status === 401 || err?.status === 403) {
      _papers = [];
      _selectedDetail = null;
    }
    _errorMsg = (err && err.message) || t('ppr.load_failed', 'Could not load papers.');
  } finally {
    _loadingMore = false;
  }
  if (!skipRender) {
    if (_editingOcr) {
      syncWindowClasses();
      renderSidebar();
      renderHeader();
      renderChips();
      renderFilterStrip();
      renderBanners();
      renderList();
    } else {
      renderAll();
    }
  }
  if (!append) {
    if (_selectedId) {
      if (_selectedId === preSelectedId && parallelDetailPromise) {
        await parallelDetailPromise;
      } else {
        await loadDetail(_selectedId);
      }
    } else if (!skipRender) {
      _selectedDetail = null;
      _cfDraftPaperId = '';
    }
  }
}

async function loadDetail(paperId, { fromSwr = null } = {}) {
  if (!paperId) {
    _selectedDetail = null;
    _cfDraftPaperId = '';
    renderDetail();
    return;
  }
  const seq = ++_detailSeq;
  const prevHadError = Boolean(_errorMsg);
  try {
    const res = await api.get(`/api/papers/${encodeURIComponent(paperId)}`);
    if (seq !== _detailSeq || !isOpen() || _selectedId !== paperId) return;
    if (res?.paper) {
      writeSwr(`papers:detail:${paperId}`, res);
    }
    const nextDetail = res?.paper || null;
    if (fromSwr && nextDetail && !prevHadError && nextDetail !== fromSwr && isSwrSame(fromSwr, nextDetail)) {
      _selectedDetail = nextDetail;
      return;
    }
    _selectedDetail = nextDetail;
    if (!_editingOcr) {
      _cfDraftPaperId = '';
      syncCfDraftFromPaper(_selectedDetail);
    }
  } catch (err) {
    if (seq !== _detailSeq || !isOpen() || _selectedId !== paperId) return;
    if (err?.status === 403) invalidateSwrPrefix('papers:');
    if (err?.status === 401 || err?.status === 403 || err?.status === 404) {
      _selectedDetail = null;
    }
    _errorMsg = (err && err.message) || t('ppr.load_failed', 'Could not load papers.');
    renderBanners();
  }
  if (!_editingOcr) renderDetail();
}

async function loadSummary() {
  const seq = ++_reqSeq;
  const qs = new URLSearchParams();
  qs.set('scope', _scope);
  if (_summaryYear) qs.set('year', _summaryYear);
  try {
    const res = await api.get(`/api/papers/summary?${qs.toString()}`);
    if (seq !== _reqSeq || !isOpen()) return;
    _summary = res || null;
    const curs = Array.isArray(res?.by_currency) ? res.by_currency.map((c) => String(c.currency || '')) : [];
    if (curs.length && !curs.includes(_summaryCurrency)) {
      _summaryCurrency = curs[0];
    } else if (!curs.length) {
      _summaryCurrency = '';
    }
    _errorMsg = '';
  } catch (err) {
    if (seq !== _reqSeq || !isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.load_failed', 'Could not load papers.');
  }
  renderAll();
}

/** From e-mail's own module (later-papers), with how it draws Papers again and opens the side sheet. */
async function mailModule() {
  if (!_mailMod) {
    _mailMod = await import('./papers-mail.js');
    _mailMod.attach({
      rerender: () => {
        if (!isOpen() || _tab !== 'mail') return;
        renderHeader();
        renderList();
        renderDetail();
      },
      openSheet: () => {
        _inspectorOpen = true;
        syncWindowClasses();
      },
      closeSheet: () => {
        _inspectorOpen = false;
        syncWindowClasses();
      },
    });
  }
  return _mailMod;
}

async function loadMail() {
  const seq = ++_reqSeq;
  const mod = await mailModule();
  await mod.load();
  if (seq !== _reqSeq || !isOpen()) return;
  _errorMsg = '';
  renderAll();
}

async function loadRules() {
  const seq = ++_reqSeq;
  try {
    const res = await api.get('/api/papers/rules');
    if (seq !== _reqSeq || !isOpen()) return;
    _rules = Array.isArray(res?.rules) ? res.rules : [];
    if (_selectedRuleId && !_rules.some((r) => r.id === _selectedRuleId)) {
      _selectedRuleId = _rules[0]?.id || '';
    } else if (!_selectedRuleId && !_editingNewRule && _rules.length) {
      _selectedRuleId = _rules[0].id;
    }
    _errorMsg = '';
  } catch (err) {
    if (seq !== _reqSeq || !isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.load_failed', 'Could not load papers.');
  }
  renderAll();
}

function readCustomFieldsFromDom() {
  const win = document.getElementById(WIN_ID);
  if (!win) return {};
  /** @type {Record<string, string>} */
  const out = {};
  const rows = win.querySelectorAll('[data-ppr-cf-row]');
  rows.forEach((row) => {
    const kEl = /** @type {HTMLInputElement | null} */ (row.querySelector('[data-ppr-cf-key]'));
    const vEl = /** @type {HTMLInputElement | null} */ (row.querySelector('[data-ppr-cf-val]'));
    const k = (kEl?.value || '').trim();
    const v = (vEl?.value || '').trim();
    if (k) out[k] = v;
  });
  return out;
}

function snapshotCfDraftFromDom() {
  const win = document.getElementById(WIN_ID);
  if (!win) return;
  const rows = win.querySelectorAll('[data-ppr-cf-row]');
  if (!rows.length) return;
  _cfDraft = Array.from(rows).map((row) => {
    const kEl = /** @type {HTMLInputElement | null} */ (row.querySelector('[data-ppr-cf-key]'));
    const vEl = /** @type {HTMLInputElement | null} */ (row.querySelector('[data-ppr-cf-val]'));
    return { key: kEl?.value || '', value: vEl?.value || '' };
  });
}

function readMetadataForm() {
  const win = document.getElementById(WIN_ID);
  if (!win) return {};
  const val = (id) =>
    /** @type {HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement | null} */ (win.querySelector(`#${id}`))
      ?.value ?? '';
  const rawAmt = val('ppr-f-amount').trim();
  const parsedAmt = rawAmt === '' ? null : Number(rawAmt);
  const rawAsn = val('ppr-f-asn').trim();
  const parsedAsn = rawAsn === '' ? null : Number.parseInt(rawAsn, 10);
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
    asn: rawAsn === '' || Number.isNaN(parsedAsn) ? null : parsedAsn,
    custom_fields: readCustomFieldsFromDom(),
  };
}

function extractConflictDuplicates(err) {
  if (!err || Number(err.status) !== 409) return null;
  const body = err.body;
  if (body && Array.isArray(body.duplicates) && body.duplicates.length) {
    return {
      message: String(body.message || body.detail || err.message || ''),
      duplicates: body.duplicates,
    };
  }
  if (body?.detail && Array.isArray(body.detail.duplicates) && body.detail.duplicates.length) {
    return {
      message: String(body.detail.message || err.message || ''),
      duplicates: body.detail.duplicates,
    };
  }
  return null;
}

async function uploadSingleFile(file, scope, allowDuplicate) {
  const fd = new FormData();
  fd.append('file', file);
  fd.append('scope', scope);
  if (allowDuplicate) fd.append('allow_duplicate', '1');
  return api.post('/api/papers/upload', fd);
}

async function handleFilesUpload(fileList, { allowDuplicate = false, scopeOverride = '' } = {}) {
  const files = Array.from(fileList || []).filter(Boolean);
  if (!files.length || _uploading) return;
  _uploading = true;
  _errorMsg = '';
  _dupConflict = null;
  renderSidebar();
  renderBanners();
  let lastId = '';
  const scope = scopeOverride === 'household' || scopeOverride === 'personal' ? scopeOverride : uploadScope();
  try {
    for (const file of files) {
      try {
        const res = await uploadSingleFile(file, scope, allowDuplicate);
        if (!isOpen()) return;
        if (res?.paper?.id) {
          lastId = res.paper.id;
          if (res.auto_filed) {
            showToast(t('ppr.upload_auto_filed', 'Auto-filed to {path}', { path: res.paper.display_path }), 'success');
          } else {
            showToast(t('ppr.upload_done', 'Uploaded to Inbox'), 'success');
          }
        }
      } catch (fileErr) {
        if (!isOpen()) return;
        const dup = extractConflictDuplicates(fileErr);
        if (dup) {
          _dupConflict = { file, scope, message: dup.message, duplicates: dup.duplicates };
          if (lastId) {
            _selectedId = lastId;
            if (toolTab()) _tab = 'inbox';
            await loadList();
          } else {
            renderBanners();
          }
          return;
        }
        throw fileErr;
      }
    }
    if (lastId) {
      _selectedId = lastId;
      if (toolTab()) _tab = 'inbox';
    }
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
    _cfDraftPaperId = '';
    syncCfDraftFromPaper(_selectedDetail);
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

async function handleAssignAsn() {
  const paper = activePaper();
  if (!paper || !paper.can_edit || paper.asn != null || _busy) return;
  _busy = true;
  _errorMsg = '';
  renderDetail();
  try {
    const res = await api.post(`/api/papers/${encodeURIComponent(paper.id)}/assign-asn`, {});
    if (!isOpen()) return;
    _selectedDetail = res?.paper || _selectedDetail;
    showToast(t('ppr.asn_assigned', 'Assigned ASN-{asn}', { asn: String(res?.paper?.asn ?? '') }), 'success');
    await loadList();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.save_failed', 'Could not save changes.');
    showToast(_errorMsg, 'error');
    renderBanners();
  } finally {
    _busy = false;
    if (isOpen()) renderDetail();
  }
}

async function handleSaveOcr() {
  const paper = activePaper();
  const win = document.getElementById(WIN_ID);
  if (!paper || !paper.can_edit || _busy || !win) return;
  const area = /** @type {HTMLTextAreaElement | null} */ (win.querySelector('#ppr-ocr-edit'));
  if (!area) return;
  const draftText = area.value;
  _ocrDraft = draftText;
  _busy = true;
  _errorMsg = '';
  renderDetail();
  try {
    const res = await api.put(`/api/papers/${encodeURIComponent(paper.id)}`, { ocr_text: draftText });
    if (!isOpen()) return;
    _selectedDetail = res?.paper || _selectedDetail;
    _editingOcr = false;
    _ocrDraft = null;
    showToast(t('ppr.ocr_saved', 'Indexed text updated'), 'success');
    await loadList();
  } catch (err) {
    if (!isOpen()) return;
    _editingOcr = true;
    _ocrDraft = draftText;
    _errorMsg = (err && err.message) || t('ppr.save_failed', 'Could not save changes.');
    showToast(_errorMsg, 'error');
    renderBanners();
  } finally {
    _busy = false;
    if (isOpen()) renderDetail();
  }
}

async function handleReprocess() {
  const paper = activePaper();
  if (!paper || !paper.can_edit || _busy) return;
  _busy = true;
  _errorMsg = '';
  renderDetail();
  try {
    const res = await api.post(`/api/papers/${encodeURIComponent(paper.id)}/reprocess`, { reread_file: false });
    if (!isOpen()) return;
    _selectedDetail = res?.paper || _selectedDetail;
    _cfDraftPaperId = '';
    syncCfDraftFromPaper(_selectedDetail);
    showToast(t('ppr.reprocess_done', 'Details re-extracted'), 'success');
    await loadList();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.save_failed', 'Could not save changes.');
    showToast(_errorMsg, 'error');
    renderBanners();
  } finally {
    _busy = false;
    if (isOpen()) renderDetail();
  }
}

function resetPreviewState() {
  _previewOpen = false;
  _previewPage = 1;
  _previewZoom = 'fit';
  _previewRot = 0;
  _previewDrawerOpen = false;
  _previewOcrSearch = '';
}

function paperSupportsPreview(p) {
  if (!p) return false;
  const mime = String(p.mime_type || '').toLowerCase();
  if (mime.startsWith('text/')) return false;
  return Boolean(p.is_pdf || mime.startsWith('image/'));
}

async function handleRunOcr() {
  const paper = activePaper();
  if (!paper || !paper.can_edit || _busy || _ocrRunning || !_settings.ocr_available) return;
  if (!paperSupportsPreview(paper)) return;
  const existingText = (typeof paper.ocr_text === 'string' ? paper.ocr_text : paper.ocr_preview || '').trim();
  _busy = true;
  _ocrRunning = true;
  _errorMsg = '';
  renderDetail();
  renderLightbox();
  try {
    const res = await api.post(`/api/papers/${encodeURIComponent(paper.id)}/ocr`, {
      force: Boolean(existingText),
      max_pages: 12,
      reextract_meta: true,
      no_wake: false,
    });
    if (!isOpen()) return;
    _selectedDetail = res?.paper || _selectedDetail;
    _cfDraftPaperId = '';
    syncCfDraftFromPaper(_selectedDetail);
    showToast(t('ppr.ocr_done', 'Local OCR complete'), 'success');
    await loadList();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.ocr_failed', 'Local OCR failed.');
    showToast(_errorMsg, 'error');
    renderBanners();
  } finally {
    _busy = false;
    _ocrRunning = false;
    if (isOpen()) {
      renderDetail();
      renderLightbox();
    }
  }
}

async function handleCopyOcr() {
  const paper = activePaper();
  if (!paper) return;
  const text = typeof paper.ocr_text === 'string' ? paper.ocr_text : paper.ocr_preview || '';
  if (!text.trim()) return;
  try {
    await navigator.clipboard?.writeText?.(text);
    showToast(t('ppr.ocr_copied', 'Text copied'), 'success');
  } catch {
    showToast(t('ppr.save_failed', 'Could not save changes.'), 'error');
  }
}

function renderHighlightedOcr(text, query) {
  const clean = String(text || '');
  const q = String(query || '').trim();
  if (!q) return { nodes: html`${clean}`, count: 0 };
  const lower = clean.toLowerCase();
  const qLower = q.toLowerCase();
  /** @type {any[]} */
  const parts = [];
  let pos = 0;
  let count = 0;
  let idx = lower.indexOf(qLower, pos);
  while (idx !== -1) {
    if (idx > pos) parts.push(html`${clean.slice(pos, idx)}`);
    parts.push(html`<mark class="ppr-ocr-mark">${clean.slice(idx, idx + q.length)}</mark>`);
    count += 1;
    pos = idx + q.length;
    idx = lower.indexOf(qLower, pos);
  }
  if (pos < clean.length) parts.push(html`${clean.slice(pos)}`);
  return { nodes: parts, count };
}

function renderLightbox() {
  const win = document.getElementById(WIN_ID);
  const host = win?.querySelector('#ppr-lightbox-host');
  if (!host) return;
  const p = activePaper();
  if (!_previewOpen || !p || !paperSupportsPreview(p)) {
    host.innerHTML = '';
    return;
  }
  const totalPages = Math.max(1, Number(p.page_count || 1));
  if (_previewPage > totalPages) _previewPage = totalPages;
  if (_previewPage < 1) _previewPage = 1;
  const pageUrl = signedUrl(
    `/api/papers/${encodeURIComponent(p.id)}/page/${_previewPage}?w=1200${p.sha256 ? `&v=${encodeURIComponent(p.sha256.slice(0, 12))}` : ''}`
  );
  const previewPath = `/api/papers/${encodeURIComponent(p.id)}/download?inline=1`;
  const ocrText = typeof p.ocr_text === 'string' ? p.ocr_text : p.ocr_preview || '';
  const hasOcr = Boolean(ocrText.trim());
  const canEdit = Boolean(p.can_edit);
  const ocrUnavailable = !_settings.ocr_available;
  const ocrDisabled = !canEdit || _busy || _ocrRunning || ocrUnavailable;
  const ocrBtnLabel = _ocrRunning
    ? t('ppr.ocr_running', 'Running OCR…')
    : hasOcr
      ? t('ppr.ocr_rerun_btn', 'Re-run OCR')
      : t('ppr.ocr_run_btn', 'Run local OCR');
  const ocrBtnTitle = ocrUnavailable
    ? t('ppr.ocr_unavailable_hint', 'Configure a local vision model in Settings › AI to enable OCR')
    : t('ppr.ocr_run_title', 'Extract text locally using your configured vision model');
  const hl = renderHighlightedOcr(ocrText, _previewOcrSearch);

  host.innerHTML = html`<div
    class="ppr-lightbox"
    id="ppr-lightbox"
    role="dialog"
    aria-modal="true"
    aria-labelledby="ppr-lb-title"
  >
    <div class="ppr-lb-bar">
      <h2 class="ppr-lb-title" id="ppr-lb-title">${p.title}</h2>
      <div class="ppr-lb-controls">
        <div class="ppr-lb-group" role="group" aria-label="${t('ppr.preview_open_btn', 'Open document preview')}">
          <button
            type="button"
            class="ppr-lb-btn"
            data-ppr-act="lb-prev"
            aria-label="${t('ppr.preview_prev', 'Previous page')}"
            title="${t('ppr.preview_prev', 'Previous page')}"
            ${_previewPage <= 1 ? raw('disabled') : raw('')}
          >
            ${iconSvg('back')}
          </button>
          <span class="ppr-lb-page-label">
            ${t('ppr.preview_page_of', 'Page {page} of {total}', {
              page: formatNumber(_previewPage),
              total: formatNumber(totalPages),
            })}
          </span>
          <button
            type="button"
            class="ppr-lb-btn"
            data-ppr-act="lb-next"
            aria-label="${t('ppr.preview_next', 'Next page')}"
            title="${t('ppr.preview_next', 'Next page')}"
            ${_previewPage >= totalPages ? raw('disabled') : raw('')}
          >
            ${iconSvg('next')}
          </button>
        </div>

        <div class="ppr-lb-group" role="group" aria-label="${t('ppr.preview_zoom_fit', 'Fit')}">
          <button
            type="button"
            class="ppr-lb-btn"
            data-ppr-lb-zoom="fit"
            aria-pressed="${_previewZoom === 'fit' ? 'true' : 'false'}"
          >
            ${t('ppr.preview_zoom_fit', 'Fit')}
          </button>
          <button
            type="button"
            class="ppr-lb-btn"
            data-ppr-lb-zoom="100"
            aria-pressed="${_previewZoom === '100' ? 'true' : 'false'}"
          >
            ${t('ppr.preview_zoom_actual', '100%')}
          </button>
          <button
            type="button"
            class="ppr-lb-btn"
            data-ppr-lb-zoom="150"
            aria-pressed="${_previewZoom === '150' ? 'true' : 'false'}"
          >
            ${t('ppr.preview_zoom_large', '150%')}
          </button>
        </div>

        <button
          type="button"
          class="ppr-lb-btn"
          data-ppr-act="lb-rotate"
          aria-label="${t('ppr.preview_rotate_view', 'Rotate 90°')}"
          title="${t('ppr.preview_rotate_view', 'Rotate 90°')}"
        >
          ${iconSvg('rotate')}
          <span>${t('ppr.preview_rotate_view', 'Rotate 90°')}</span>
        </button>

        <a
          class="ppr-lb-btn"
          href="#"
          data-ppr-signed-path="${previewPath}"
          target="_blank"
          rel="noopener noreferrer"
          title="${t('ppr.preview_new_tab', 'Open in new tab')}"
        >
          ${iconSvg('external')}
          <span>${t('ppr.preview_new_tab', 'Open in new tab')}</span>
        </a>

        <button
          type="button"
          class="ppr-lb-btn"
          data-ppr-act="lb-toggle-ocr"
          aria-expanded="${_previewDrawerOpen ? 'true' : 'false'}"
        >
          ${iconSvg('file')}
          <span>${t('ppr.preview_ocr_drawer', 'OCR text')}</span>
        </button>

        <button
          type="button"
          class="ppr-lb-btn"
          data-ppr-act="lb-close"
          aria-label="${t('ppr.preview_close', 'Close preview')}"
          title="${t('ppr.preview_close', 'Close preview')}"
        >
          ${iconSvg('x')}
        </button>
      </div>
    </div>

    <div class="ppr-lb-body">
      <div class="ppr-lb-stage">
        <img
          class="ppr-lb-img"
          src="${pageUrl}"
          data-zoom="${_previewZoom}"
          data-rot="${_previewRot}"
          alt="${t('ppr.preview_page_alt', 'Page {page} preview of {title}', { page: _previewPage, title: p.title })}"
          decoding="async"
        />
      </div>
      ${
        _previewDrawerOpen
          ? html`<aside class="ppr-lb-drawer" aria-label="${t('ppr.preview_ocr_drawer', 'OCR text')}">
              <div class="ppr-lb-drawer-head">
                <h3 class="ppr-lb-drawer-title">${t('ppr.preview_ocr_drawer', 'OCR text')}</h3>
                <span class="ppr-lb-ocr-matches" id="ppr-lb-ocr-matches">
                  ${
                    _previewOcrSearch.trim()
                      ? t('ppr.preview_matches', '{count, plural, one {# match} other {# matches}}', {
                          count: hl.count,
                        })
                      : ''
                  }
                </span>
              </div>
              <input
                type="search"
                id="ppr-lb-ocr-search"
                class="ppr-input"
                value="${_previewOcrSearch}"
                placeholder="${t('ppr.preview_search_ph', 'Search extracted text…')}"
                aria-label="${t('ppr.preview_search_ph', 'Search extracted text…')}"
              />
              <div class="ppr-lb-drawer-actions">
                <button
                  type="button"
                  class="ppr-btn is-sm"
                  data-ppr-act="lb-copy-ocr"
                  title="${!hasOcr ? t('ppr.ocr_empty', 'No extracted text stored for this document.') : t('ppr.ocr_copy_btn', 'Copy text')}"
                  ${!hasOcr ? raw('disabled') : raw('')}
                >
                  ${iconSvg('copy')}
                  <span>${t('ppr.ocr_copy_btn', 'Copy text')}</span>
                </button>
                <button
                  type="button"
                  class="ppr-btn is-sm"
                  data-ppr-act="run-ocr"
                  title="${ocrBtnTitle}"
                  ${ocrDisabled ? raw('disabled') : raw('')}
                >
                  ${_ocrRunning ? html`<span class="ppr-spinner" aria-hidden="true"></span>` : iconSvg('sparkles')}
                  <span>${ocrBtnLabel}</span>
                </button>
              </div>
              ${
                ocrUnavailable
                  ? html`<p class="ppr-ocr-hint">${t('ppr.ocr_unavailable_hint', 'Configure a local vision model in Settings › AI to enable OCR')}</p>`
                  : ''
              }
              <pre class="ppr-lb-ocr-pre" id="ppr-lb-ocr-pre">${
                hasOcr ? hl.nodes : t('ppr.ocr_empty', 'No extracted text stored for this document.')
              }</pre>
            </aside>`
          : ''
      }
    </div>
  </div>`;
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
        _cfDraftPaperId = '';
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
      _cfDraftPaperId = '';
      syncCfDraftFromPaper(_selectedDetail);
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

function selectedPapers() {
  return _papers.filter((p) => _mergeIds.has(p.id));
}

async function handleMergeSelected() {
  const sel = selectedPapers();
  if (sel.length < 2 || sel.some((p) => !p.is_pdf) || _busy) return;
  const pdfIds = sel.map((p) => p.id);
  _busy = true;
  _errorMsg = '';
  renderList();
  renderDetail();
  try {
    const res = await api.post('/api/papers/merge', {
      paper_ids: pdfIds,
      title: t('ppr.merge_default_name', 'Merged document'),
      scope: uploadScope(),
    });
    if (!isOpen()) return;
    _mergeIds.clear();
    if (res?.paper?.id) {
      _tab = 'inbox';
      _selectedId = res.paper.id;
      _selectedDetail = res.paper;
      _cfDraftPaperId = '';
      syncCfDraftFromPaper(_selectedDetail);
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

async function handleBulkAction(action, extra = {}) {
  const ids = [..._mergeIds];
  if (!ids.length || _busy) return;
  _busy = true;
  _errorMsg = '';
  renderMergeBar();
  try {
    const res = await api.post('/api/papers/bulk', {
      paper_ids: ids,
      action,
      ...extra,
    });
    if (!isOpen()) return;
    const processed = Number(res?.processed || 0);
    const skipped = Number(res?.skipped || 0);
    if (action === 'delete') {
      _mergeIds.clear();
      if (_selectedId && Array.isArray(res?.paper_ids) && res.paper_ids.includes(_selectedId)) {
        _selectedId = '';
        _selectedDetail = null;
        _cfDraftPaperId = '';
      }
    }
    showToast(
      skipped > 0
        ? t('ppr.bulk_done_skipped', 'Updated {processed} papers ({skipped} skipped)', { processed, skipped })
        : t('ppr.bulk_done', 'Updated {processed} papers', { processed }),
      'success'
    );
    await loadList();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.save_failed', 'Could not save changes.');
    showToast(_errorMsg, 'error');
    renderBanners();
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

function handleBulkDelete() {
  const count = selectedPapers().filter((p) => p.can_edit).length;
  if (!count || _busy) return;
  showDangerConfirm(
    t('ppr.bulk_delete_confirm_title', 'Delete selected papers?'),
    t('ppr.bulk_delete_confirm_msg', 'This removes {count} selected papers and their stored files.', { count }),
    () => {
      void handleBulkAction('delete');
    },
    () => {},
    { confirmText: t('ppr.bulk_delete', 'Delete') }
  );
}

async function downloadZipBlob(url, defaultFilename, body) {
  const res = await api.request(url, { method: 'POST', body });
  if (!res.ok) {
    let errMsg = t('ppr.export_zip_failed', 'Could not export ZIP archive.');
    try {
      const data = await res.json();
      if (data && typeof data.detail === 'string' && data.detail.trim()) errMsg = data.detail.trim();
    } catch {
      /* non-JSON error body */
    }
    throw new Error(errMsg);
  }
  const blob = await res.blob();
  const disposition = res.headers?.get?.('content-disposition') || '';
  let filename = defaultFilename;
  const match = disposition.match(/filename="?([^";]+)"?/);
  if (match && match[1]) filename = match[1];
  const blobUrl = window.URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = blobUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => {
    try {
      window.URL.revokeObjectURL(blobUrl);
    } catch {
      /* ignore */
    }
  }, 60_000);
}

async function handleBulkExportZip() {
  const ids = [..._mergeIds];
  if (!ids.length || _busy) return;
  _busy = true;
  _errorMsg = '';
  renderMergeBar();
  try {
    await downloadZipBlob('/api/papers/export.zip', 'kiboto-papers-export.zip', { paper_ids: ids });
    if (!isOpen()) return;
    showToast(t('ppr.export_zip_done', 'ZIP archive downloaded'), 'success');
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.export_zip_failed', 'Could not export ZIP archive.');
    showToast(_errorMsg, 'error');
    renderBanners();
  } finally {
    _busy = false;
    if (isOpen()) renderMergeBar();
  }
}

async function handleSaveView() {
  const win = document.getElementById(WIN_ID);
  if (!win || _busy) return;
  const inp = /** @type {HTMLInputElement | null} */ (win.querySelector('#ppr-save-view-name'));
  const name = (inp?.value || '').trim();
  if (!name) return;
  /** @type {Record<string, any>} */
  const filters = {};
  if (_tab !== 'search' && !toolTab()) filters.view = _tab;
  if (_scope !== 'all') filters.scope = _scope;
  if (_category) filters.category = _category;
  if (_year) filters.year = _year;
  if (_tag) filters.tag = _tag;
  if (_sender) filters.sender = _sender;
  if (_duplicatesOnly) filters.duplicates_only = true;
  if (_query.trim()) filters.q = _query.trim();
  if (_sort && _sort !== 'updated') filters.sort = _sort;
  if (_order !== 'desc') filters.order = _order;

  _busy = true;
  renderFilterStrip();
  try {
    const res = await api.post('/api/papers/views', { name, filters });
    if (!isOpen()) return;
    _savingView = false;
    if (res?.view) {
      _savedViews = [res.view, ..._savedViews.filter((v) => v.id !== res.view.id)];
      _activeSavedViewId = res.view.id;
    }
    showToast(t('ppr.save_view_done', 'Smart view saved'), 'success');
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.save_failed', 'Could not save changes.');
    showToast(_errorMsg, 'error');
    renderBanners();
  } finally {
    _busy = false;
    if (isOpen()) {
      renderSidebar();
      renderFilterStrip();
    }
  }
}

async function handleDeleteSavedView(viewId) {
  if (!viewId || _busy) return;
  _busy = true;
  try {
    await api.delete(`/api/papers/views/${encodeURIComponent(viewId)}`);
    if (!isOpen()) return;
    _savedViews = _savedViews.filter((v) => v.id !== viewId);
    if (_activeSavedViewId === viewId) _activeSavedViewId = '';
    showToast(t('ppr.delete_view_done', 'Smart view removed'), 'success');
    renderSidebar();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.delete_failed', 'Could not delete paper.');
    showToast(_errorMsg, 'error');
    renderBanners();
  } finally {
    _busy = false;
  }
}

function applySavedView(view) {
  const f = view?.filters && typeof view.filters === 'object' ? view.filters : {};
  const v = f.view;
  _tab = v === 'inbox' || v === 'filed' || v === 'expiring' ? v : 'search';
  _scope = f.scope === 'personal' || f.scope === 'household' ? f.scope : 'all';
  _category = String(f.category || '');
  _year = String(f.year || '');
  _tag = String(f.tag || '');
  _sender = String(f.sender || '');
  _duplicatesOnly = Boolean(f.duplicates_only);
  _query = String(f.q || '');
  _sort = String(f.sort || 'updated');
  _order = f.order === 'asc' ? 'asc' : 'desc';
  _activeSavedViewId = String(view?.id || '');
  _savingView = false;
  _editingOcr = false;
  _ocrDraft = null;
  _editingNewRule = false;
  _inspectorOpen = false;
  _sidebarOpen = false;
  const searchEl = /** @type {HTMLInputElement | null} */ (document.getElementById('ppr-search'));
  if (searchEl) searchEl.value = _query;
  syncWindowClasses();
  void loadList();
}

function readRuleForm() {
  const win = document.getElementById(WIN_ID);
  if (!win) return null;
  const val = (id) =>
    /** @type {HTMLInputElement | HTMLSelectElement | null} */ (win.querySelector(`#${id}`))?.value ?? '';
  const chk = (id) => Boolean(/** @type {HTMLInputElement | null} */ (win.querySelector(`#${id}`))?.checked);
  const rawPrio = Number.parseInt(val('ppr-r-priority'), 10);
  return {
    name: val('ppr-r-name').trim(),
    enabled: chk('ppr-r-enabled'),
    priority: Number.isNaN(rawPrio) ? 100 : rawPrio,
    match_field: val('ppr-r-field') || 'any',
    match_mode: val('ppr-r-mode') || 'contains',
    match_text: val('ppr-r-text').trim(),
    set_sender: val('ppr-r-sender').trim(),
    set_category: val('ppr-r-category').trim(),
    add_tags: val('ppr-r-tags')
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean),
    set_scope: val('ppr-r-scope'),
    auto_file: chk('ppr-r-autofile'),
  };
}

async function handleSaveRule() {
  if (_busy) return;
  const payload = readRuleForm();
  if (!payload) return;
  _busy = true;
  _errorMsg = '';
  renderDetail();
  try {
    let res;
    if (_editingNewRule || !_selectedRuleId) {
      res = await api.post('/api/papers/rules', payload);
    } else {
      res = await api.put(`/api/papers/rules/${encodeURIComponent(_selectedRuleId)}`, payload);
    }
    if (!isOpen()) return;
    _editingNewRule = false;
    if (res?.rule?.id) _selectedRuleId = res.rule.id;
    showToast(t('ppr.rule_saved', 'Rule saved'), 'success');
    await loadRules();
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.save_failed', 'Could not save changes.');
    showToast(_errorMsg, 'error');
    renderBanners();
  } finally {
    _busy = false;
    if (isOpen()) renderAll();
  }
}

function handleDeleteRule(rule) {
  if (!rule || _busy) return;
  showDangerConfirm(
    t('ppr.rule_delete_title', 'Delete this rule?'),
    t('ppr.rule_delete_msg', 'Remove the auto-matching rule {name}?', { name: rule.name }),
    async () => {
      if (!isOpen() || _busy) return;
      _busy = true;
      renderDetail();
      try {
        await api.delete(`/api/papers/rules/${encodeURIComponent(rule.id)}`);
        if (!isOpen()) return;
        if (_selectedRuleId === rule.id) _selectedRuleId = '';
        _inspectorOpen = false;
        showToast(t('ppr.rule_deleted', 'Rule deleted'), 'success');
        await loadRules();
      } catch (err) {
        if (!isOpen()) return;
        _errorMsg = (err && err.message) || t('ppr.delete_failed', 'Could not delete paper.');
        showToast(_errorMsg, 'error');
        renderBanners();
      } finally {
        _busy = false;
        if (isOpen()) renderAll();
      }
    },
    () => {},
    { confirmText: t('ppr.delete_btn', 'Delete') }
  );
}

async function handleApplyRulesToInbox() {
  if (_busy) return;
  _busy = true;
  _errorMsg = '';
  renderList();
  try {
    const res = await api.post('/api/papers/rules/apply', {});
    if (!isOpen()) return;
    showToast(
      t('ppr.rules_apply_done', 'Rules checked: {matched} matched, {updated} updated, {filed} filed', {
        matched: Number(res?.matched || 0),
        updated: Number(res?.updated || 0),
        filed: Number(res?.filed || 0),
      }),
      'success'
    );
    const [countsRes] = await Promise.all([
      api.get(`/api/papers?view=inbox&scope=${encodeURIComponent(_scope)}&expiring_days=90`).catch(() => null),
      loadRules(),
    ]);
    if (isOpen() && countsRes?.counts) {
      _counts = { all: 0, inbox: 0, filed: 0, expiring: 0, duplicates: 0, ...countsRes.counts };
    }
  } catch (err) {
    if (!isOpen()) return;
    _errorMsg = (err && err.message) || t('ppr.save_failed', 'Could not save changes.');
    showToast(_errorMsg, 'error');
    renderBanners();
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
    { id: 'summary', label: t('ppr.tab_summary', 'Summary'), count: null, icon: 'chart', warn: false },
  ];
  const scopes = [
    { id: 'all', label: t('ppr.scope_all', 'All'), icon: 'layers' },
    { id: 'personal', label: t('ppr.scope_mine', 'My papers'), icon: 'user' },
    { id: 'household', label: t('ppr.scope_household', 'Household'), icon: 'users' },
  ];
  el.innerHTML = html`<div class="ppr-sidebar-top">
      <button
        type="button"
        class="ppr-add-btn is-quiet"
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
                v.count !== null && (v.count > 0 || v.id === 'inbox' || v.id === 'search')
                  ? html`<span class="ppr-nav-count ${v.warn ? 'is-warn' : ''}">${formatNumber(v.count || 0)}</span>`
                  : ''
              }
            </button>`
          )}
        </div>
      </div>

      ${
        _savedViews.length
          ? html`<div class="ppr-nav-group">
              <p class="ppr-nav-heading" id="ppr-nav-saved-lbl">${t('ppr.group_saved_views', 'Saved views')}</p>
              <div class="ppr-nav-list" role="group" aria-labelledby="ppr-nav-saved-lbl">
                ${_savedViews.map(
                  (sv) => html`<div class="ppr-saved-row">
                    <button
                      type="button"
                      class="ppr-nav-item ${_activeSavedViewId === sv.id ? 'is-active' : ''}"
                      data-ppr-saved-view="${sv.id}"
                    >
                      ${iconSvg('bookmark')}
                      <span class="ppr-nav-label">${sv.name}</span>
                    </button>
                    <button
                      type="button"
                      class="ppr-saved-del"
                      data-ppr-del-view="${sv.id}"
                      aria-label="${t('ppr.delete_view_aria', 'Remove saved view {name}', { name: sv.name })}"
                      title="${t('ppr.delete_view_aria', 'Remove saved view {name}', { name: sv.name })}"
                    >
                      ${iconSvg('x')}
                    </button>
                  </div>`
                )}
              </div>
            </div>`
          : ''
      }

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
      <div class="ppr-sidebar-rules-row">
        <button
          type="button"
          class="ppr-nav-item ${_tab === 'rules' ? 'is-active' : ''}"
          aria-pressed="${_tab === 'rules' ? 'true' : 'false'}"
          data-ppr-tab="rules"
        >
          <svg class="ic ppr-ic" aria-hidden="true"><use href="#i-sliders" /></svg>
          <span class="ppr-nav-label">${t('ppr.nav_rules', 'Rules')}</span>
        </button>
        ${
          _settings.can_write_household
            ? html`<button
                type="button"
                class="ppr-nav-item ${_tab === 'mail' ? 'is-active' : ''}"
                aria-pressed="${_tab === 'mail' ? 'true' : 'false'}"
                data-ppr-tab="mail"
              >
                ${iconSvg('mail')}
                <span class="ppr-nav-label">${t('ppr.nav_mail', 'From e-mail')}</span>
                ${
                  _mailPaused > 0
                    ? html`<span
                        class="ppr-nav-count is-warn"
                        title="${t('ppr.mail_paused_count', 'Paused: {count}', { count: formatNumber(_mailPaused) })}"
                        >${formatNumber(_mailPaused)}</span
                      >`
                    : ''
                }
              </button>`
            : ''
        }
      </div>
      <label class="ppr-autofile" for="ppr-autofile-cb">
        <span>${t('ppr.auto_file_plain', 'File sure matches by themselves')}</span>
        <input
          type="checkbox"
          id="ppr-autofile-cb"
          class="ppr-switch"
          ${_settings.auto_file_enabled ? raw('checked') : raw('')}
          ${_busy ? raw('disabled') : raw('')}
        />
      </label>
      <p class="ppr-autofile-hint">
        ${t('ppr.auto_file_plain_hint', 'When Kiboto is sure what a new paper is, it files it without asking.')}
      </p>
    </div>`;
}

function renderHeader() {
  const titleEl = document.getElementById('ppr-view-title');
  if (titleEl) titleEl.textContent = currentHeading();
  const countEl = document.getElementById('ppr-head-count');
  if (countEl) {
    if (_tab === 'rules') {
      countEl.textContent = formatNumber(_rules.length);
    } else if (_tab === 'mail') {
      countEl.textContent = _mailMod ? _mailMod.countText() : '';
    } else if (_tab === 'summary') {
      countEl.textContent = t('ppr.doc_count', '{count, plural, one {# document} other {# documents}}', {
        count: Number(_summary?.total_docs || 0),
      });
    } else if (_total > _papers.length) {
      countEl.textContent = t('ppr.showing_of', 'Showing {shown} of {total}', {
        shown: formatNumber(_papers.length),
        total: formatNumber(_total),
      });
    } else {
      countEl.textContent = t('ppr.doc_count', '{count, plural, one {# document} other {# documents}}', {
        count: _papers.length,
      });
    }
  }
  const csvLink = /** @type {HTMLAnchorElement | null} */ (document.getElementById('ppr-export-csv'));
  if (csvLink) {
    const hideCsv = toolTab();
    csvLink.hidden = hideCsv;
    if (!hideCsv) {
      csvLink.dataset.pprSignedPath = `/api/papers/export.csv?${listParams()}`;
      csvLink.setAttribute('href', '#');
    }
  }
  const viewWrap = document.getElementById('ppr-view-seg');
  if (viewWrap) {
    const hideSeg = toolTab();
    viewWrap.hidden = hideSeg;
    if (hideSeg) {
      viewWrap.innerHTML = '';
    } else {
      viewWrap.innerHTML = html`<button
          type="button"
          class="ppr-seg-btn ${_viewMode === 'list' ? 'is-active' : ''}"
          aria-pressed="${_viewMode === 'list' ? 'true' : 'false'}"
          data-ppr-view="list"
          data-mobile-overflow="1"
        >
          ${iconSvg('list')}
          <span>${t('ppr.view_list', 'List')}</span>
        </button>
        <button
          type="button"
          class="ppr-seg-btn ${_viewMode === 'grid' ? 'is-active' : ''}"
          aria-pressed="${_viewMode === 'grid' ? 'true' : 'false'}"
          data-ppr-view="grid"
          data-mobile-overflow="1"
        >
          ${iconSvg('grid')}
          <span>${t('ppr.view_grid', 'Grid')}</span>
        </button>`;
    }
  }
}

function renderChips() {
  const row = document.getElementById('ppr-chips-row');
  if (!row) return;
  const hide = toolTab();
  row.hidden = hide;
  if (hide) {
    row.innerHTML = '';
    return;
  }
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

function renderFilterFold() {
  const fold = document.getElementById('ppr-filter-fold');
  if (!fold) return;
  const on = [_year, _tag, _sender, _duplicatesOnly].filter(Boolean).length;
  fold.hidden = toolTab();
  fold.setAttribute('aria-expanded', _filtersOpen ? 'true' : 'false');
  fold.innerHTML = html`${iconSvg('filter')}
    <span class="ppr-filter-fold-text">${
      on
        ? t('ppr.filters_on', 'Filters ({count})', { count: formatNumber(on) })
        : t('ppr.filters_none', 'Filters: all years, tags and senders')
    }</span>
    ${iconSvg('chevron')}`;
}

function renderFilterStrip() {
  renderFilterFold();
  const strip = document.getElementById('ppr-filter-strip');
  if (!strip) return;
  const hide = toolTab();
  strip.hidden = hide;
  if (hide) {
    strip.innerHTML = '';
    return;
  }
  const years = _year && !_facets.years.includes(_year) ? [_year, ..._facets.years] : _facets.years;
  const tags = _tag && !_facets.tags.includes(_tag) ? [_tag, ..._facets.tags] : _facets.tags;
  const senders = _sender && !_facets.senders.includes(_sender) ? [_sender, ..._facets.senders] : _facets.senders;
  const active = hasActiveFilters();
  const dupCount = Number(_counts.duplicates || 0);

  strip.innerHTML = html`<select
      id="ppr-flt-year"
      class="ppr-flt-select"
      aria-label="${t('ppr.filter_year', 'Year')}"
    >
      <option value="">${t('ppr.filter_all_years', 'All years')}</option>
      ${years.map((y) => html`<option value="${y}" ${_year === y ? raw('selected') : raw('')}>${y}</option>`)}
    </select>
    <select id="ppr-flt-tag" class="ppr-flt-select" aria-label="${t('ppr.filter_tag', 'Tag')}">
      <option value="">${t('ppr.filter_all_tags', 'All tags')}</option>
      ${tags.map((tg) => html`<option value="${tg}" ${_tag === tg ? raw('selected') : raw('')}>#${tg}</option>`)}
    </select>
    <select id="ppr-flt-sender" class="ppr-flt-select" aria-label="${t('ppr.filter_sender', 'Sender')}">
      <option value="">${t('ppr.filter_all_senders', 'All senders')}</option>
      ${senders.map((s) => html`<option value="${s}" ${_sender === s ? raw('selected') : raw('')}>${s}</option>`)}
    </select>
    <select id="ppr-flt-sort" class="ppr-flt-select" aria-label="${t('ppr.sort_label', 'Sort by')}">
      <option value="updated" ${_sort === 'updated' ? raw('selected') : raw('')}>${t('ppr.sort_updated', 'Recently updated')}</option>
      <option value="doc_date" ${_sort === 'doc_date' ? raw('selected') : raw('')}>${t('ppr.sort_doc_date', 'Document date')}</option>
      <option value="amount" ${_sort === 'amount' ? raw('selected') : raw('')}>${t('ppr.sort_amount', 'Amount')}</option>
      <option value="expiry_date" ${_sort === 'expiry_date' ? raw('selected') : raw('')}>${t('ppr.sort_expiry', 'Expiry date')}</option>
      <option value="title" ${_sort === 'title' ? raw('selected') : raw('')}>${t('ppr.sort_title', 'Title')}</option>
      <option value="asn" ${_sort === 'asn' ? raw('selected') : raw('')}>${t('ppr.sort_asn', 'ASN')}</option>
    </select>
    <button
      type="button"
      class="ppr-btn is-sm"
      data-ppr-act="toggle-order"
      aria-label="${_order === 'asc' ? t('ppr.sort_order_asc', 'Ascending order') : t('ppr.sort_order_desc', 'Descending order')}"
      title="${_order === 'asc' ? t('ppr.sort_order_asc', 'Ascending order') : t('ppr.sort_order_desc', 'Descending order')}"
    >
      ${_order === 'asc' ? iconSvg('arrowUp') : iconSvg('arrowDown')}
    </button>
    ${
      dupCount > 0 || _duplicatesOnly
        ? html`<button
            type="button"
            class="ppr-chip ${_duplicatesOnly ? 'is-active' : ''}"
            aria-pressed="${_duplicatesOnly ? 'true' : 'false'}"
            data-ppr-act="toggle-dups"
          >
            ${iconSvg('copy')}
            <span>${t('ppr.filter_duplicates', 'Duplicates ({count})', { count: formatNumber(dupCount) })}</span>
          </button>`
        : ''
    }
    ${
      active && !_savingView
        ? html`<button type="button" class="ppr-btn is-sm" data-ppr-act="open-save-view">
              ${iconSvg('bookmark')}
              <span>${t('ppr.save_view_btn', 'Save view')}</span>
            </button>
            <button type="button" class="ppr-btn is-sm" data-ppr-act="clear-filters">
              ${t('ppr.clear_filters', 'Clear filters')}
            </button>`
        : ''
    }
    ${
      _savingView
        ? html`<form class="ppr-save-view-form" id="ppr-save-view-form">
            <input
              type="text"
              id="ppr-save-view-name"
              class="ppr-save-view-input"
              maxlength="80"
              placeholder="${t('ppr.save_view_ph', 'View name…')}"
              aria-label="${t('ppr.save_view_ph', 'View name…')}"
            />
            <button
              type="submit"
              class="ppr-btn is-primary is-sm"
              title="${_busy ? t('ppr.busy_title', 'Action in progress') : t('ppr.save_view_btn', 'Save view')}"
              ${_busy ? raw('disabled') : raw('')}
            >
              ${t('ppr.save_view_confirm', 'Save')}
            </button>
            <button type="button" class="ppr-btn is-sm" data-ppr-act="cancel-save-view">
              ${t('ppr.save_view_cancel', 'Cancel')}
            </button>
          </form>`
        : ''
    }`;
}

function renderBanners() {
  const el = document.getElementById('ppr-banner-slot');
  if (!el) return;
  const expCount = Number(_counts.expiring || 0);
  const showExpiring = expCount > 0 && _tab !== 'expiring' && !toolTab();
  const soonList =
    expCount === 1
      ? _papers.filter(
          (p) => p.expiry_date && Number.isFinite(Number(p.days_until_expiry)) && Number(p.days_until_expiry) <= 90
        )
      : [];
  const soonest = soonList.length === 1 ? soonList[0] : null;
  const showDrop = _uploading || _dragOver;
  const dup = _dupConflict;
  el.innerHTML = html`${_errorMsg ? html`<div class="ppr-banner is-err" role="alert">${_errorMsg}</div>` : ''}
    ${
      dup
        ? html`<div class="ppr-dup-banner" role="alert">
            <span class="ppr-expiring-ic" aria-hidden="true">${iconSvg('copy')}</span>
            <div class="ppr-dup-banner-body">
              <p class="ppr-dup-banner-title">${t('ppr.dup_banner_title', 'Duplicate file detected')}</p>
              <p class="ppr-dup-banner-sub">${dup.message} (${dup.duplicates[0]?.title || ''})</p>
            </div>
            <div class="ppr-dup-banner-actions">
              <button type="button" class="ppr-btn is-sm" data-ppr-act="open-dup-existing">
                ${t('ppr.dup_open_existing', 'Open existing')}
              </button>
              <button
                type="button"
                class="ppr-btn is-primary is-sm"
                data-ppr-act="upload-dup-anyway"
                title="${_uploading ? t('ppr.uploading', 'Scanning and extracting…') : t('ppr.dup_upload_anyway', 'Upload copy anyway')}"
                ${_uploading ? raw('disabled') : raw('')}
              >
                ${t('ppr.dup_upload_anyway', 'Upload copy anyway')}
              </button>
              <button type="button" class="ppr-btn is-sm" data-ppr-act="dismiss-dup">
                ${t('ppr.dup_dismiss', 'Dismiss')}
              </button>
            </div>
          </div>`
        : ''
    }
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
              ${
                soonest
                  ? html`<span class="ppr-wide-only">${t(
                      'ppr.expiring_one',
                      '1 paper expires soon: {title}, on {date}',
                      {
                        title: soonest.title,
                        date: formatDate(soonest.expiry_date, { day: 'numeric', month: 'long' }, ''),
                      }
                    )}</span><span class="ppr-phone-only">${t('ppr.expiring_banner', '{count, plural, one {# paper expires soon} other {# papers expire soon}}', { count: expCount })}</span>`
                  : t(
                      'ppr.expiring_banner',
                      '{count, plural, one {# paper expires soon} other {# papers expire soon}}',
                      {
                        count: expCount,
                      }
                    )
              }
            </p>
            <button type="button" class="ppr-btn is-sm" data-ppr-tab="expiring">
              ${t('ppr.view_expiring', 'Review')}
            </button>
          </div>`
        : ''
    }
    ${
      _mailPaused > 0 && !toolTab()
        ? html`<div class="ppr-expiring-banner" role="status">
            <span class="ppr-expiring-ic" aria-hidden="true">${iconSvg('mail')}</span>
            <p class="ppr-expiring-text">
              ${t('ppr.mail_paused_banner', 'Papers stopped taking in from a mailbox after failed looks.')}
            </p>
            <button type="button" class="ppr-btn is-sm" data-ppr-tab="mail">${t('ppr.mail_open', 'Open From e-mail')}</button>
          </div>`
        : ''
    }`;
}

function renderMergeBar() {
  const mergeBar = document.getElementById('ppr-merge-bar');
  if (!mergeBar) return;
  const sel = selectedPapers();
  const selCount = sel.length;
  if (toolTab() || selCount === 0) {
    mergeBar.hidden = true;
    mergeBar.innerHTML = '';
    return;
  }
  const editableCount = sel.filter((p) => p.can_edit).length;
  const fileableCount = sel.filter((p) => p.can_edit && p.status === 'inbox').length;
  const pdfCount = sel.filter((p) => p.is_pdf).length;
  const editDisabled = _busy || editableCount === 0;
  const editReason = _busy
    ? t('ppr.busy_title', 'Action in progress')
    : editableCount === 0
      ? t('ppr.bulk_no_editable', 'No selected papers can be edited')
      : '';
  const fileDisabled = _busy || fileableCount === 0;
  const fileTitle = _busy
    ? t('ppr.busy_title', 'Action in progress')
    : editableCount === 0
      ? t('ppr.bulk_no_editable', 'No selected papers can be edited')
      : fileableCount === 0
        ? t('ppr.bulk_no_inbox', 'No selected inbox papers to file')
        : t('ppr.bulk_file_title', 'File selected editable papers');
  const mergeDisabled = _busy || !_settings.pdf_tools_available || selCount < 2 || pdfCount !== selCount;
  const mergeTitle = _busy
    ? t('ppr.busy_title', 'Action in progress')
    : !_settings.pdf_tools_available
      ? t('ppr.merge_unavailable', 'PDF tools are unavailable on this server')
      : selCount < 2
        ? t('ppr.merge_need_pdfs', 'Select at least 2 PDFs to merge')
        : pdfCount !== selCount
          ? t('ppr.merge_pdfs_only', 'Only PDF documents can be merged')
          : t('ppr.merge_title', 'Merge selected PDF documents into a new PDF in Inbox');

  mergeBar.hidden = false;
  mergeBar.innerHTML = html`<span class="ppr-merge-count">
      ${t('ppr.selected_count', '{count, plural, one {# selected} other {# selected}}', { count: selCount })}
    </span>
    <button
      type="button"
      class="ppr-btn is-sm"
      data-ppr-act="bulk-file"
      title="${fileTitle}"
      ${fileDisabled ? raw('disabled') : raw('')}
    >
      ${t('ppr.bulk_file', 'File')}
    </button>
    <span class="ppr-bulk-group">
      <select
        id="ppr-bulk-cat"
        class="ppr-bulk-select"
        aria-label="${t('ppr.bulk_category_ph', 'Set category…')}"
        ${editDisabled ? raw('disabled') : raw('')}
      >
        <option value="">${t('ppr.bulk_category_ph', 'Set category…')}</option>
        ${_allCategories.map((cat) => html`<option value="${cat}">${catLabel(cat)}</option>`)}
      </select>
      <button
        type="button"
        class="ppr-btn is-sm"
        data-ppr-act="bulk-category"
        title="${editReason || t('ppr.bulk_apply_cat_title', 'Assign chosen category to selected editable papers')}"
        ${editDisabled ? raw('disabled') : raw('')}
      >
        ${t('ppr.bulk_apply_cat', 'Apply')}
      </button>
    </span>
    <span class="ppr-bulk-group">
      <input
        type="text"
        id="ppr-bulk-tag"
        class="ppr-bulk-input"
        placeholder="${t('ppr.bulk_tag_ph', 'Add tag…')}"
        aria-label="${t('ppr.bulk_tag_ph', 'Add tag…')}"
        ${editDisabled ? raw('disabled') : raw('')}
      />
      <button
        type="button"
        class="ppr-btn is-sm"
        data-ppr-act="bulk-tag-add"
        title="${editReason || t('ppr.bulk_add_tag_title', 'Add tag to selected editable papers')}"
        ${editDisabled ? raw('disabled') : raw('')}
      >
        ${t('ppr.bulk_add_tag', 'Add tag')}
      </button>
    </span>
    <button
      type="button"
      class="ppr-btn is-primary is-sm"
      data-ppr-act="merge-selected"
      title="${mergeTitle}"
      ${mergeDisabled ? raw('disabled') : raw('')}
    >
      ${t('ppr.merge_selected', '{count, plural, one {Merge # PDF} other {Merge # PDFs}}', { count: pdfCount })}
    </button>
    <button
      type="button"
      class="ppr-btn is-sm"
      data-ppr-act="bulk-export-zip"
      title="${_busy ? t('ppr.busy_title', 'Action in progress') : t('ppr.bulk_export_zip_title', 'Download selected papers and index.csv as a ZIP archive')}"
      ${_busy ? raw('disabled') : raw('')}
    >
      ${t('ppr.bulk_export_zip', 'Export ZIP')}
    </button>
    <button
      type="button"
      class="ppr-btn is-danger is-sm"
      data-ppr-act="bulk-delete"
      title="${editReason || t('ppr.bulk_delete_title', 'Delete selected editable papers')}"
      ${editDisabled ? raw('disabled') : raw('')}
    >
      ${t('ppr.bulk_delete', 'Delete')}
    </button>
    <button type="button" class="ppr-btn is-sm" data-ppr-act="clear-merge">
      ${t('ppr.clear_selection', 'Clear selection')}
    </button>`;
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

function renderSummaryCanvas(listEl) {
  const s = _summary;
  const years = Array.isArray(s?.years) ? s.years : [];
  const byCur = Array.isArray(s?.by_currency) ? s.by_currency : [];
  const activeCur = _summaryCurrency;
  const activeCurObj = byCur.find((c) => String(c.currency || '') === activeCur) || null;
  const cats = (Array.isArray(s?.by_category) ? s.by_category : []).filter(
    (r) => String(r.currency || '') === activeCur
  );
  const maxCatTotal = cats.reduce((m, r) => Math.max(m, Number(r.total || 0)), 0) || 1;
  const months = (Array.isArray(s?.by_month) ? s.by_month : []).filter((r) => String(r.currency || '') === activeCur);
  const senders = (Array.isArray(s?.top_senders) ? s.top_senders : []).filter(
    (r) => String(r.currency || '') === activeCur
  );
  const csvQs = new URLSearchParams({ scope: _scope });
  if (_summaryYear) csvQs.set('year', _summaryYear);
  const csvPath = `/api/papers/export.csv?${csvQs.toString()}`;

  listEl.innerHTML = html`<div class="ppr-summary-wrap">
    <div class="ppr-summary-controls">
      <div class="ppr-cur-pills">
        <select id="ppr-sum-year" class="ppr-flt-select" aria-label="${t('ppr.filter_year', 'Year')}">
          <option value="">${t('ppr.filter_all_years', 'All years')}</option>
          ${years.map((y) => html`<option value="${y}" ${_summaryYear === y ? raw('selected') : raw('')}>${y}</option>`)}
        </select>
        ${byCur.map(
          (c) => html`<button
            type="button"
            class="ppr-chip ${String(c.currency || '') === activeCur ? 'is-active' : ''}"
            aria-pressed="${String(c.currency || '') === activeCur ? 'true' : 'false'}"
            data-ppr-sum-cur="${String(c.currency || '')}"
          >
            ${currencyLabel(c.currency)}
          </button>`
        )}
      </div>
      <a class="ppr-btn is-sm" href="#" data-ppr-signed-path="${csvPath}" download="kiboto-papers-export.csv">
        ${iconSvg('download')}
        <span>${t('ppr.export_csv', 'Export CSV')}</span>
      </a>
    </div>

    <div class="ppr-summary-metrics">
      <div class="ppr-metric-tile">
        <p class="ppr-metric-label">${t('ppr.summary_total', 'Total amount')}</p>
        <p class="ppr-metric-value">${activeCurObj ? formatAmount(activeCurObj.total, activeCurObj.currency) : '—'}</p>
      </div>
      <div class="ppr-metric-tile">
        <p class="ppr-metric-label">${t('ppr.summary_priced', 'Priced documents')}</p>
        <p class="ppr-metric-value">${formatNumber(Number(s?.priced_docs || 0))}</p>
      </div>
      <div class="ppr-metric-tile">
        <p class="ppr-metric-label">${t('ppr.summary_unpriced', 'Unpriced documents')}</p>
        <p class="ppr-metric-value">${formatNumber(Number(s?.unpriced_docs || 0))}</p>
      </div>
    </div>

    ${
      !byCur.length
        ? html`<div class="ppr-empty" role="status">
            <span class="ppr-empty-ic" aria-hidden="true">${iconSvg('chart')}</span>
            <p class="ppr-empty-title">${t('ppr.summary_empty_title', 'No spending data yet')}</p>
            <p class="ppr-empty-sub">
              ${t('ppr.summary_empty_body', 'Papers with an extracted or entered amount appear here, grouped by currency.')}
            </p>
          </div>`
        : html`<section class="ppr-card" aria-label="${t('ppr.summary_by_category', 'By category')}">
              <h2 class="ppr-card-title">${t('ppr.summary_by_category', 'By category')}</h2>
              <div class="ppr-cat-bars">
                ${cats.map(
                  (c) => html`<button type="button" class="ppr-cat-drill" data-ppr-drill-cat="${c.category}">
                    <span class="ppr-cat-cell">
                      <span class="ppr-dot" data-ppr-tint="${catTint(c.category)}" aria-hidden="true"></span>
                      <span>${catLabel(c.category)}</span>
                    </span>
                    <progress
                      class="ppr-meter"
                      max="${String(maxCatTotal)}"
                      value="${String(Number(c.total || 0))}"
                      aria-hidden="true"
                    ></progress>
                    <span class="ppr-amount-cell">${formatAmount(c.total, c.currency)} (${formatNumber(c.count)})</span>
                  </button>`
                )}
              </div>
            </section>

            <div class="ppr-summary-grid">
              <section class="ppr-card" aria-label="${t('ppr.summary_by_month', 'Monthly breakdown')}">
                <h2 class="ppr-card-title">${t('ppr.summary_by_month', 'Monthly breakdown')}</h2>
                <table class="kb-datatable kb-datatable--compact ppr-table">
                  <thead>
                    <tr>
                      <th scope="col">${t('ppr.summary_col_month', 'Month')}</th>
                      <th scope="col" class="is-end">${t('ppr.summary_col_docs', 'Docs')}</th>
                      <th scope="col" class="is-end">${t('ppr.summary_col_total', 'Total')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${months.map(
                      (m) => html`<tr>
                        <td class="ppr-date-cell">${m.month}</td>
                        <td class="ppr-amount-cell is-end">${formatNumber(m.count)}</td>
                        <td class="ppr-amount-cell is-end">${formatAmount(m.total, m.currency)}</td>
                      </tr>`
                    )}
                  </tbody>
                </table>
              </section>

              <section class="ppr-card" aria-label="${t('ppr.summary_top_senders', 'Top senders')}">
                <h2 class="ppr-card-title">${t('ppr.summary_top_senders', 'Top senders')}</h2>
                <table class="kb-datatable kb-datatable--compact ppr-table">
                  <thead>
                    <tr>
                      <th scope="col">${t('ppr.field_sender', 'Sender')}</th>
                      <th scope="col" class="is-end">${t('ppr.summary_col_docs', 'Docs')}</th>
                      <th scope="col" class="is-end">${t('ppr.summary_col_total', 'Total')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${senders.map(
                      (sd) => html`<tr>
                        <td>
                          <button type="button" class="ppr-drill-link" data-ppr-drill-sender="${sd.sender}">
                            ${sd.sender}
                          </button>
                        </td>
                        <td class="ppr-amount-cell is-end">${formatNumber(sd.count)}</td>
                        <td class="ppr-amount-cell is-end">${formatAmount(sd.total, sd.currency)}</td>
                      </tr>`
                    )}
                  </tbody>
                </table>
              </section>
            </div>`
    }
  </div>`;
}

function ruleFieldLabel(field) {
  if (field === 'title') return t('ppr.rule_field_title', 'Title');
  if (field === 'sender') return t('ppr.rule_field_sender', 'Sender');
  if (field === 'filename') return t('ppr.rule_field_filename', 'Filename');
  if (field === 'ocr_text') return t('ppr.rule_field_ocr', 'OCR text');
  return t('ppr.rule_field_any', 'Any field');
}

function ruleModeLabel(mode) {
  if (mode === 'all_words') return t('ppr.rule_mode_all_words', 'All words');
  if (mode === 'any_word') return t('ppr.rule_mode_any_word', 'Any word');
  if (mode === 'exact') return t('ppr.rule_mode_exact', 'Exact match');
  return t('ppr.rule_mode_contains', 'Contains');
}

function ruleActionsSummary(r) {
  const parts = [];
  if (r.set_sender) parts.push(r.set_sender);
  if (r.set_category) parts.push(catLabel(r.set_category));
  if (Array.isArray(r.add_tags) && r.add_tags.length) parts.push(r.add_tags.map((tg) => `#${tg}`).join(' '));
  if (r.set_scope)
    parts.push(r.set_scope === 'household' ? t('ppr.scope_household', 'Household') : t('ppr.scope_mine', 'My papers'));
  if (r.auto_file) parts.push(t('ppr.status_filed', 'Filed'));
  return parts.join(' · ') || '—';
}

function renderRulesCanvas(listEl) {
  const hasEnabled = _rules.some((r) => r.enabled);
  const canApply = !_busy && hasEnabled && Number(_counts.inbox || 0) > 0;
  const applyTitle = _busy
    ? t('ppr.busy_title', 'Action in progress')
    : !canApply
      ? t('ppr.rules_apply_disabled', 'Add an enabled rule and have papers in Inbox to run rules')
      : t('ppr.rules_apply_title', 'Run enabled rules against all editable papers in Inbox');

  const toolbar = html`<div class="ppr-canvas-toolbar">
    <div class="ppr-canvas-actions">
      <button type="button" class="ppr-btn is-primary is-sm" data-ppr-act="new-rule">
        ${iconSvg('plus')}
        <span>${t('ppr.rules_new', 'New rule')}</span>
      </button>
      <button
        type="button"
        class="ppr-btn is-sm"
        data-ppr-act="apply-rules"
        title="${applyTitle}"
        ${!canApply ? raw('disabled') : raw('')}
      >
        ${t('ppr.rules_apply', 'Run on Inbox')}
      </button>
    </div>
  </div>`;

  if (!_rules.length) {
    listEl.innerHTML = html`${toolbar}
      <div class="ppr-empty" role="status">
        <span class="ppr-empty-ic" aria-hidden="true">
          <svg class="ic ppr-ic" aria-hidden="true"><use href="#i-sliders" /></svg>
        </span>
        <p class="ppr-empty-title">${t('ppr.rules_empty_title', 'No auto-matching rules yet')}</p>
        <p class="ppr-empty-sub">
          ${t('ppr.rules_empty_body', 'Create rules to automatically assign sender, category, tags, or file matching uploads.')}
        </p>
      </div>`;
    return;
  }

  listEl.innerHTML = html`${toolbar}
    <div class="ppr-table-wrap" data-side-scroll="1">
      <table class="kb-datatable ppr-table">
        <thead>
          <tr>
            <th scope="col">${t('ppr.rule_name', 'Rule name')}</th>
            <th scope="col">${t('ppr.rule_col_match', 'Match')}</th>
            <th scope="col">${t('ppr.rule_col_actions', 'Actions')}</th>
            <th scope="col" class="is-end">${t('ppr.rule_col_priority', 'Priority')}</th>
            <th scope="col">${t('ppr.col_status', 'Status')}</th>
          </tr>
        </thead>
        <tbody>
          ${_rules.map((r) => {
            const active = !_editingNewRule && r.id === _selectedRuleId;
            return html`<tr class="${active ? 'is-active' : ''}">
              <td>
                <button
                  type="button"
                  class="ppr-row-btn"
                  data-ppr-rule-select="${r.id}"
                  aria-pressed="${active ? 'true' : 'false'}"
                >
                  <span class="ppr-row-title">${r.name}</span>
                </button>
              </td>
              <td class="ppr-date-cell">${ruleFieldLabel(r.match_field)} · ${ruleModeLabel(r.match_mode)}: ${r.match_text}</td>
              <td class="ppr-date-cell">${ruleActionsSummary(r)}</td>
              <td class="ppr-amount-cell is-end">${formatNumber(r.priority)}</td>
              <td class="ppr-status-cell">
                <span class="ppr-badge ${r.enabled ? 'is-ok' : ''}">
                  ${r.enabled ? t('ppr.rule_enabled', 'Enabled') : t('ppr.rule_disabled', 'Paused')}
                </span>
              </td>
            </tr>`;
          })}
        </tbody>
      </table>
    </div>`;
  const tableWrap = /** @type {HTMLElement | null} */ (listEl.querySelector('.ppr-table-wrap'));
  if (tableWrap) _stopTableScroll = watchSideScroll(tableWrap);
}

function renderList() {
  renderMergeBar();
  if (_stopTableScroll) {
    _stopTableScroll();
    _stopTableScroll = null;
  }
  const listEl = document.getElementById('ppr-list');
  if (!listEl) return;
  const prevListScroll = listEl.scrollTop;

  if (_tab === 'summary') {
    renderSummaryCanvas(listEl);
    return;
  }
  if (_tab === 'rules') {
    renderRulesCanvas(listEl);
    return;
  }
  if (_tab === 'mail') {
    if (_mailMod) _mailMod.renderCanvas(listEl);
    return;
  }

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
    const hasFilter = hasActiveFilters();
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
    const allGridSelected = _papers.length > 0 && _papers.every((p) => _mergeIds.has(p.id));
    listEl.innerHTML = html`<div class="ppr-grid-select-bar">
        <label class="ppr-rule-check-row" for="ppr-select-all">
          <input
            type="checkbox"
            id="ppr-select-all"
            class="ppr-item-check"
            ${allGridSelected ? raw('checked') : raw('')}
          />
          <span>${t('ppr.select_all_visible', 'Select all visible papers')}</span>
        </label>
      </div>
      <div class="ppr-grid">
      ${_papers.map((p) => {
        const active = p.id === _selectedId;
        const checked = _mergeIds.has(p.id);
        const amt = formatAmount(p.amount, p.currency);
        const tint = catTint(p.category);
        const metaParts = [p.sender || catLabel(p.category), p.doc_date ? formatDate(p.doc_date) : ''].filter(Boolean);
        return html`<div class="ppr-grid-item ${active ? 'is-active' : ''} ${checked ? 'is-checked' : ''}">
          <label class="ppr-grid-check-wrap">
            <input
              type="checkbox"
              class="ppr-item-check"
              data-ppr-merge-id="${p.id}"
              aria-label="${t('ppr.select_paper', 'Select {title}', { title: p.title })}"
              ${checked ? raw('checked') : raw('')}
            />
          </label>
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
                ${p.asn != null ? html`<span class="ppr-asn-badge">ASN-${p.asn}</span>` : ''}
                ${amt ? html`<span class="ppr-card-amt">${amt}</span>` : ''}
              </span>
            </span>
          </button>
        </div>`;
      })}
    </div>
    ${
      _total > _papers.length
        ? html`<div class="ppr-load-more-row">
            <span class="ppr-load-more-count">
              ${t('ppr.showing_of', 'Showing {shown} of {total}', {
                shown: formatNumber(_papers.length),
                total: formatNumber(_total),
              })}
            </span>
            <button
              type="button"
              class="ppr-btn is-sm"
              data-ppr-act="load-more"
              title="${_loadingMore ? t('ppr.loading_more', 'Loading…') : t('ppr.load_more', 'Load more')}"
              ${_loadingMore ? raw('disabled') : raw('')}
            >
              ${_loadingMore ? t('ppr.loading_more', 'Loading…') : t('ppr.load_more', 'Load more')}
            </button>
          </div>`
        : ''
    }`;
    return;
  }

  const allSelected = _papers.length > 0 && _papers.every((p) => _mergeIds.has(p.id));
  // every paper in the Inbox is in the Inbox: the column would say so on each row
  const showStatus = _tab !== 'inbox';
  listEl.innerHTML = html`<div class="ppr-table-wrap" data-side-scroll="1">
    <table class="kb-datatable ppr-table">
      <thead>
        <tr>
          <th scope="col" class="ppr-col-check">
            <label class="ppr-check-hit">
              <input
                type="checkbox"
                id="ppr-select-all"
                class="ppr-item-check"
                aria-label="${t('ppr.select_all_visible', 'Select all visible papers')}"
                ${allSelected ? raw('checked') : raw('')}
              />
            </label>
          </th>
          <th scope="col">${t('ppr.col_document', 'Document')}</th>
          <th scope="col" class="ppr-col-cat">${t('ppr.field_category', 'Category')}</th>
          <th scope="col" class="ppr-col-date">${t('ppr.col_date', 'Date')}</th>
          <th scope="col" class="ppr-col-amount is-end">${t('ppr.field_amount', 'Amount')}</th>
          ${showStatus ? html`<th scope="col" class="ppr-col-status">${t('ppr.col_status', 'Status')}</th>` : ''}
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
          const shortDate = p.doc_date ? formatDate(p.doc_date, { day: 'numeric', month: 'short' }, '') : '';
          const rowExp = expiryBadge(p);
          return html`<tr class="${active ? 'is-active' : ''}">
            <td class="ppr-col-check">
              <label class="ppr-check-hit">
                <input
                  type="checkbox"
                  class="ppr-item-check"
                  data-ppr-merge-id="${p.id}"
                  aria-label="${t('ppr.select_paper', 'Select {title}', { title: p.title })}"
                  ${_mergeIds.has(p.id) ? raw('checked') : raw('')}
                />
              </label>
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
                  <span class="ppr-row-title">
                    ${p.asn != null ? html`<span class="ppr-asn-badge">ASN-${p.asn}</span> ` : ''}${p.title}
                  </span>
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
                  <span class="ppr-row-meta">
                    <span class="ppr-dot" data-ppr-tint="${tint}" aria-hidden="true"></span>
                    <span>${[catLabel(p.category), shortDate].filter(Boolean).join(' · ')}</span>
                    ${rowExp && Number(p.days_until_expiry) <= 90 ? html`<span class="ppr-row-exp ${rowExp.cls || 'is-warn'}">${rowExp.text}</span>` : ''}
                  </span>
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
            ${showStatus ? html`<td class="ppr-status-cell">${renderStatusBadge(p)}</td>` : ''}
          </tr>`;
        })}
      </tbody>
    </table>
  </div>
  ${
    _total > _papers.length
      ? html`<div class="ppr-load-more-row">
          <span class="ppr-load-more-count">
            ${t('ppr.showing_of', 'Showing {shown} of {total}', {
              shown: formatNumber(_papers.length),
              total: formatNumber(_total),
            })}
          </span>
          <button
            type="button"
            class="ppr-btn is-sm"
            data-ppr-act="load-more"
            title="${_loadingMore ? t('ppr.loading_more', 'Loading…') : t('ppr.load_more', 'Load more')}"
            ${_loadingMore ? raw('disabled') : raw('')}
          >
            ${_loadingMore ? t('ppr.loading_more', 'Loading…') : t('ppr.load_more', 'Load more')}
          </button>
        </div>`
      : ''
  }`;
  const tableWrap = /** @type {HTMLElement | null} */ (listEl.querySelector('.ppr-table-wrap'));
  if (tableWrap) _stopTableScroll = watchSideScroll(tableWrap);
  if (prevListScroll > 0) listEl.scrollTop = prevListScroll;
}

function renderRuleEditor(el) {
  const existing = _editingNewRule ? null : _rules.find((r) => r.id === _selectedRuleId) || null;
  if (!_editingNewRule && !existing) {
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
        <span class="ppr-empty-ic" aria-hidden="true">
          <svg class="ic ppr-ic" aria-hidden="true"><use href="#i-sliders" /></svg>
        </span>
        <p class="ppr-empty-title">${t('ppr.rules_heading', 'Auto-matching rules')}</p>
        <p class="ppr-empty-sub">${t('ppr.rule_select_prompt', 'Select a rule to edit or create a new one.')}</p>
      </div>`;
    return;
  }

  const r = existing || {
    id: '',
    name: '',
    enabled: true,
    priority: 100,
    match_field: 'any',
    match_mode: 'contains',
    match_text: '',
    set_sender: '',
    set_category: '',
    add_tags: [],
    set_scope: '',
    auto_file: false,
  };
  const busyReason = _busy ? t('ppr.busy_title', 'Action in progress') : '';
  const hhDisabled = !_settings.can_write_household;

  el.innerHTML = html`<button
      type="button"
      class="ppr-sheet-back"
      data-ppr-act="close-inspector"
      aria-label="${t('ppr.close_inspector', 'Close details')}"
    >
      ${iconSvg('back')}
      <span>${t('ppr.back_to_list', 'Back')}</span>
    </button>
    <form class="ppr-card" id="ppr-rule-form">
      <h2 class="ppr-card-title">
        ${existing ? t('ppr.rule_editor_edit', 'Edit rule') : t('ppr.rule_editor_new', 'New rule')}
      </h2>
      <div class="ppr-form-grid">
        <div class="ppr-field is-full">
          <label class="ppr-label" for="ppr-r-name">${t('ppr.rule_name', 'Rule name')}</label>
          <input id="ppr-r-name" class="ppr-input" type="text" maxlength="100" value="${r.name}" required />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-r-field">${t('ppr.rule_match_field', 'Match field')}</label>
          <select id="ppr-r-field" class="ppr-select">
            <option value="any" ${r.match_field === 'any' ? raw('selected') : raw('')}>${t('ppr.rule_field_any', 'Any field')}</option>
            <option value="title" ${r.match_field === 'title' ? raw('selected') : raw('')}>${t('ppr.rule_field_title', 'Title')}</option>
            <option value="sender" ${r.match_field === 'sender' ? raw('selected') : raw('')}>${t('ppr.rule_field_sender', 'Sender')}</option>
            <option value="filename" ${r.match_field === 'filename' ? raw('selected') : raw('')}>${t('ppr.rule_field_filename', 'Filename')}</option>
            <option value="ocr_text" ${r.match_field === 'ocr_text' ? raw('selected') : raw('')}>${t('ppr.rule_field_ocr', 'OCR text')}</option>
          </select>
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-r-mode">${t('ppr.rule_match_mode', 'Match mode')}</label>
          <select id="ppr-r-mode" class="ppr-select">
            <option value="contains" ${r.match_mode === 'contains' ? raw('selected') : raw('')}>${t('ppr.rule_mode_contains', 'Contains')}</option>
            <option value="all_words" ${r.match_mode === 'all_words' ? raw('selected') : raw('')}>${t('ppr.rule_mode_all_words', 'All words')}</option>
            <option value="any_word" ${r.match_mode === 'any_word' ? raw('selected') : raw('')}>${t('ppr.rule_mode_any_word', 'Any word')}</option>
            <option value="exact" ${r.match_mode === 'exact' ? raw('selected') : raw('')}>${t('ppr.rule_mode_exact', 'Exact match')}</option>
          </select>
        </div>
        <div class="ppr-field is-full">
          <label class="ppr-label" for="ppr-r-text">${t('ppr.rule_match_text', 'Match text')}</label>
          <input id="ppr-r-text" class="ppr-input" type="text" maxlength="200" value="${r.match_text}" required />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-r-sender">${t('ppr.rule_set_sender', 'Set sender')}</label>
          <input id="ppr-r-sender" class="ppr-input" type="text" maxlength="120" value="${r.set_sender}" />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-r-category">${t('ppr.rule_set_category', 'Set category')}</label>
          <select id="ppr-r-category" class="ppr-select">
            <option value="">${t('ppr.rule_keep_unchanged', 'Keep unchanged')}</option>
            ${_allCategories.map(
              (cat) =>
                html`<option value="${cat}" ${r.set_category === cat ? raw('selected') : raw('')}>${catLabel(cat)}</option>`
            )}
          </select>
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-r-tags">${t('ppr.rule_add_tags', 'Add tags (comma-separated)')}</label>
          <input
            id="ppr-r-tags"
            class="ppr-input"
            type="text"
            value="${Array.isArray(r.add_tags) ? r.add_tags.join(', ') : ''}"
          />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-r-scope">${t('ppr.rule_set_scope', 'Set scope')}</label>
          <select id="ppr-r-scope" class="ppr-select">
            <option value="">${t('ppr.rule_keep_unchanged', 'Keep unchanged')}</option>
            <option value="personal" ${r.set_scope === 'personal' ? raw('selected') : raw('')}>${t('ppr.scope_mine', 'My papers')}</option>
            <option
              value="household"
              ${r.set_scope === 'household' ? raw('selected') : raw('')}
              ${hhDisabled ? raw('disabled') : raw('')}
            >
              ${t('ppr.scope_household', 'Household')}
            </option>
          </select>
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-r-priority">${t('ppr.rule_priority', 'Priority')}</label>
          <input id="ppr-r-priority" class="ppr-input" type="number" min="0" max="10000" value="${String(r.priority)}" />
        </div>
        <div class="ppr-field is-full">
          <label class="ppr-rule-check-row" for="ppr-r-enabled">
            <input id="ppr-r-enabled" type="checkbox" ${r.enabled ? raw('checked') : raw('')} />
            <span>${t('ppr.rule_enabled', 'Enabled')}</span>
          </label>
          <label class="ppr-rule-check-row" for="ppr-r-autofile">
            <input id="ppr-r-autofile" type="checkbox" ${r.auto_file ? raw('checked') : raw('')} />
            <span>${t('ppr.rule_auto_file', 'Auto-file matching uploads')}</span>
          </label>
        </div>
      </div>
      <div class="ppr-form-footer">
        ${
          existing
            ? html`<button
                type="button"
                class="ppr-btn is-danger"
                data-ppr-act="delete-rule"
                title="${busyReason || t('ppr.delete_btn', 'Delete')}"
                ${_busy ? raw('disabled') : raw('')}
              >
                ${t('ppr.delete_btn', 'Delete')}
              </button>`
            : ''
        }
        <button
          type="submit"
          class="ppr-btn is-primary"
          title="${busyReason || t('ppr.save_btn', 'Save changes')}"
          ${_busy ? raw('disabled') : raw('')}
        >
          ${t('ppr.save_btn', 'Save changes')}
        </button>
      </div>
    </form>`;
}

function renderDetail() {
  const el = document.getElementById('ppr-detail');
  if (!el) return;

  if (_tab === 'rules') {
    renderRuleEditor(el);
    return;
  }
  if (_tab === 'mail') {
    if (_mailMod) _mailMod.renderInspector(el);
    return;
  }
  if (_tab === 'summary') {
    el.innerHTML = html`<div class="ppr-empty" role="status">
      <span class="ppr-empty-ic" aria-hidden="true">${iconSvg('chart')}</span>
      <p class="ppr-empty-title">${t('ppr.summary_heading', 'Spending & tax summary')}</p>
      <p class="ppr-empty-sub">
        ${t('ppr.summary_empty_body', 'Papers with an extracted or entered amount appear here, grouped by currency.')}
      </p>
    </div>`;
    return;
  }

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

  syncCfDraftFromPaper(p);
  const canEdit = Boolean(p.can_edit);
  const editBlocked = !canEdit || _busy;
  const editReason = _busy
    ? t('ppr.busy_title', 'Action in progress')
    : !canEdit
      ? t('ppr.readonly_title', 'You have read-only access to this document')
      : '';
  const asnDisabled = editBlocked || p.asn != null;
  const asnReason =
    editReason ||
    (p.asn != null
      ? t('ppr.asn_already_set', 'Archive serial number is already assigned')
      : t('ppr.asn_next_title', 'Assign the next available archive serial number'));
  const cfAtLimit = _cfDraft.length >= MAX_CUSTOM_FIELDS;
  const cfAddDisabled = editBlocked || cfAtLimit;
  const cfAddTitle =
    editReason ||
    (cfAtLimit
      ? t('ppr.cf_limit_title', 'Maximum of 12 custom fields reached')
      : t('ppr.cf_add_title', 'Add a custom key-value field'));

  const pct = Math.round(Number(p.confidence || 0) * 100);
  const exp = expiryBadge(p);
  const tint = catTint(p.category);
  const dlPath = `/api/papers/${encodeURIComponent(p.id)}/download`;
  const previewPath = `/api/papers/${encodeURIComponent(p.id)}/download?inline=1`;
  const tagsVal = Array.isArray(p.tags) ? p.tags.join(', ') : '';
  const ocrText = typeof p.ocr_text === 'string' ? p.ocr_text : p.ocr_preview || '';
  const isImageOrPdf = Boolean(p.is_pdf || String(p.mime_type || '').startsWith('image/'));
  const noEmbeddedText = !ocrText.trim() && isImageOrPdf;
  const cats = _allCategories.includes(p.category) ? _allCategories : [..._allCategories, p.category];
  const hhScopeDisabled = !_settings.can_write_household && p.scope !== 'household';
  const dups = Array.isArray(p.duplicates) ? p.duplicates : [];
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
          ${p.asn != null ? html`<span class="ppr-asn-badge">ASN-${p.asn}</span>` : ''}
          ${
            p.status === 'inbox'
              ? html`<span class="ppr-badge" title="${t('ppr.confidence_badge', '{pct}% match', { pct: formatNumber(pct) })}">
                  ${sureWords(p.confidence)}
                </span>`
              : ''
          }
          ${exp ? html`<span class="ppr-badge ${exp.cls}">${exp.text}</span>` : ''}
        </div>
      </div>
    </div>

    ${
      isImageOrPdf
        ? html`<div class="ppr-preview-wrap">
            <button
              type="button"
              class="ppr-preview-card"
              data-ppr-act="open-preview"
              aria-label="${t('ppr.preview_open_btn', 'Open document preview')}"
            >
              <img
                class="ppr-preview-img"
                src="${signedUrl(`/api/papers/${encodeURIComponent(p.id)}/page/1?w=400${p.sha256 ? `&v=${encodeURIComponent(p.sha256.slice(0, 12))}` : ''}`)}"
                alt="${t('ppr.preview_page_alt', 'Page {page} preview of {title}', { page: 1, title: p.title })}"
                loading="lazy"
                decoding="async"
              />
              ${
                p.page_count > 0
                  ? html`<span class="ppr-preview-badge">
                      ${t('ppr.page_count', '{count, plural, one {# page} other {# pages}}', { count: p.page_count })}
                    </span>`
                  : ''
              }
            </button>
          </div>`
        : ''
    }

    ${
      dups.length
        ? html`<div class="ppr-dup-box" role="status">
            <p class="ppr-dup-box-title">${t('ppr.dup_inspector_heading', 'Matching copies')}</p>
            <div class="ppr-dup-links">
              ${dups.map(
                (d) => html`<button type="button" class="ppr-dup-link" data-ppr-select="${d.id}">
                  <span>${d.title}</span>
                  <span class="ppr-badge">${d.status === 'filed' ? t('ppr.status_filed', 'Filed') : t('ppr.status_inbox', 'Inbox')}</span>
                </button>`
              )}
            </div>
          </div>`
        : ''
    }

    <div class="ppr-sheet-actions">
      <a
        class="ppr-btn is-sm"
        href="#"
        data-ppr-signed-path="${previewPath}"
        target="_blank"
        rel="noopener noreferrer"
      >
        ${iconSvg('eye')}
        <span>${t('ppr.preview_btn', 'Preview')}</span>
      </a>
      <a
        class="ppr-btn is-sm"
        href="#"
        data-ppr-signed-path="${dlPath}"
        download="${p.original_filename}"
      >
        ${iconSvg('download')}
        <span>${t('ppr.download_btn', 'Download')}</span>
      </a>
      <button
        type="button"
        class="ppr-btn is-sm"
        data-ppr-act="ask-kib"
        data-ppr-paper-id="${p.id}"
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
          ${p.status === 'inbox' ? t('ppr.will_file_in', 'Will be filed in') : t('ppr.filed_in', 'Filed in')}
        </span>
      </div>
      <p class="ppr-path-note" title="${p.status === 'filed' ? p.display_path : p.suggested_path}">${friendlyPath(p.status === 'filed' ? p.display_path : p.suggested_path)}</p>
    </div>
    ${
      p.mail
        ? html`<div class="ppr-dest-box">
            <div class="ppr-dest-top">
              <span class="ppr-dest-label">${t('ppr.mail_came', 'Came by e-mail')}</span>
            </div>
            <p class="ppr-path-note">${p.mail.subject || t('ppr.mail_no_subject', '(no subject)')}</p>
            <p class="ppr-sheet-file">
              ${[p.mail.from, p.mail.date ? formatDate(p.mail.date) : ''].filter(Boolean).join(' · ')}
            </p>
          </div>`
        : ''
    }

    <form class="ppr-card" id="ppr-meta-form">
      <h3 class="ppr-card-title">${t('ppr.details_read', 'Details Kiboto read')}</h3>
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
          <label class="ppr-label" for="ppr-f-expiry">${t('ppr.field_expiry_plain', 'Expires or renews')}</label>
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
            min="0"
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
            maxlength="8"
            value="${p.currency || ''}"
            ${editBlocked ? raw('disabled') : raw('')}
          />
        </div>
        <div class="ppr-field">
          <label class="ppr-label" for="ppr-f-scope">${t('ppr.field_scope_plain', 'Who sees it')}</label>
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
          <label class="ppr-label" for="ppr-f-asn">${t('ppr.field_asn_plain', 'Archive number')}</label>
          <div class="ppr-asn-row">
            <input
              id="ppr-f-asn"
              class="ppr-input"
              type="number"
              min="1"
              max="9999999"
              value="${p.asn !== null && p.asn !== undefined ? String(p.asn) : ''}"
              ${editBlocked ? raw('disabled') : raw('')}
            />
            <button
              type="button"
              class="ppr-btn is-sm"
              data-ppr-act="assign-asn"
              title="${asnReason}"
              ${asnDisabled ? raw('disabled') : raw('')}
            >
              ${t('ppr.asn_next', 'Next #')}
            </button>
          </div>
        </div>
        <div class="ppr-field is-full">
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

      <div class="ppr-cf-section">
        <div class="ppr-cf-head">
          <span class="ppr-label">${t('ppr.custom_fields_heading', 'Custom fields')}</span>
          <button
            type="button"
            class="ppr-btn is-sm"
            data-ppr-act="add-cf"
            title="${cfAddTitle}"
            ${cfAddDisabled ? raw('disabled') : raw('')}
          >
            ${iconSvg('plus')}
            <span>${t('ppr.cf_add', 'Add field')}</span>
          </button>
        </div>
        <datalist id="ppr-cf-presets">
          ${CUSTOM_FIELD_PRESETS.map((pr) => html`<option value="${pr}"></option>`)}
        </datalist>
        ${
          _cfDraft.length
            ? html`<div class="ppr-cf-rows">
                ${_cfDraft.map(
                  (entry, idx) => html`<div class="ppr-cf-row" data-ppr-cf-row="${idx}">
                    <input
                      type="text"
                      class="ppr-input"
                      list="ppr-cf-presets"
                      maxlength="40"
                      data-ppr-cf-key="1"
                      placeholder="${t('ppr.cf_key_ph', 'Field name')}"
                      aria-label="${t('ppr.cf_key_ph', 'Field name')}"
                      value="${entry.key}"
                      ${editBlocked ? raw('disabled') : raw('')}
                    />
                    <input
                      type="text"
                      class="ppr-input"
                      maxlength="200"
                      data-ppr-cf-val="1"
                      placeholder="${t('ppr.cf_val_ph', 'Value')}"
                      aria-label="${t('ppr.cf_val_ph', 'Value')}"
                      value="${entry.value}"
                      ${editBlocked ? raw('disabled') : raw('')}
                    />
                    <button
                      type="button"
                      class="ppr-btn is-sm"
                      data-ppr-cf-rm="${idx}"
                      aria-label="${t('ppr.cf_remove', 'Remove field')}"
                      title="${editReason || t('ppr.cf_remove', 'Remove field')}"
                      ${editBlocked ? raw('disabled') : raw('')}
                    >
                      ${iconSvg('x')}
                    </button>
                  </div>`
                )}
              </div>`
            : ''
        }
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
                  ${t('ppr.accept_file_btn', 'Accept & file')}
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

    <details class="ppr-fold" ${_editingOcr ? raw('open') : raw('')}>
      <summary>
        <span>${t('ppr.ocr_heading', 'Indexed text (OCR)')}</span>
        ${iconSvg('chevron')}
      </summary>
      <div class="ppr-ocr-tools">
        ${
          _editingOcr
            ? html`<button
                  type="button"
                  class="ppr-btn is-primary is-sm"
                  data-ppr-act="save-ocr"
                  title="${editReason || t('ppr.ocr_save_btn', 'Save text')}"
                  ${editBlocked ? raw('disabled') : raw('')}
                >
                  ${t('ppr.ocr_save_btn', 'Save text')}
                </button>
                <button type="button" class="ppr-btn is-sm" data-ppr-act="cancel-ocr">
                  ${t('ppr.ocr_cancel_btn', 'Cancel')}
                </button>`
            : html`<button
                type="button"
                class="ppr-btn is-sm"
                data-ppr-act="edit-ocr"
                title="${editReason || t('ppr.ocr_edit_btn', 'Edit text')}"
                ${editBlocked ? raw('disabled') : raw('')}
              >
                ${t('ppr.ocr_edit_btn', 'Edit text')}
              </button>`
        }
        <button
          type="button"
          class="ppr-btn is-sm"
          data-ppr-act="reprocess"
          title="${editReason || t('ppr.reprocess_title', 'Re-run metadata extraction and enabled rules from indexed text')}"
          ${editBlocked ? raw('disabled') : raw('')}
        >
          ${t('ppr.reprocess_btn', 'Re-extract details')}
        </button>
        ${
          isImageOrPdf
            ? html`<button
                type="button"
                class="ppr-btn is-sm"
                data-ppr-act="run-ocr"
                title="${
                  !_settings.ocr_available
                    ? t('ppr.ocr_unavailable_hint', 'Configure a local vision model in Settings › AI to enable OCR')
                    : editReason || t('ppr.ocr_run_title', 'Extract text locally using your configured vision model')
                }"
                ${editBlocked || _ocrRunning || !_settings.ocr_available ? raw('disabled') : raw('')}
              >
                ${_ocrRunning ? html`<span class="ppr-spinner" aria-hidden="true"></span>` : ''}
                <span>${
                  _ocrRunning
                    ? t('ppr.ocr_running', 'Running OCR…')
                    : ocrText.trim()
                      ? t('ppr.ocr_rerun_btn', 'Re-run OCR')
                      : t('ppr.ocr_run_btn', 'Run local OCR')
                }</span>
              </button>`
            : ''
        }
      </div>
      ${
        isImageOrPdf && !_settings.ocr_available
          ? html`<p class="ppr-ocr-hint">${t('ppr.ocr_unavailable_hint', 'Configure a local vision model in Settings › AI to enable OCR')}</p>`
          : ''
      }
      ${
        _editingOcr
          ? html`<textarea
              id="ppr-ocr-edit"
              class="ppr-textarea ppr-ocr-edit"
              aria-label="${t('ppr.ocr_heading', 'Indexed text (OCR)')}"
              ${editBlocked ? raw('disabled') : raw('')}
            >${_ocrDraft !== null ? _ocrDraft : ocrText}</textarea>`
          : html`${
              noEmbeddedText
                ? html`<p class="ppr-ocr-notice" role="status">${t('ppr.ocr_no_embedded', 'No embedded text found — edit notes or text below')}</p>`
                : ''
            }<pre class="ppr-ocr-pre">${ocrText.trim() || (noEmbeddedText ? t('ppr.ocr_no_embedded', 'No embedded text found — edit notes or text below') : t('ppr.ocr_empty', 'No extracted text stored for this document.'))}</pre>`
      }
    </details>`;
  syncPhoneHeader();
}

function renderAll() {
  syncWindowClasses();
  renderSidebar();
  renderHeader();
  renderChips();
  renderFilterStrip();
  renderBanners();
  renderList();
  renderDetail();
  renderLightbox();
  syncPhoneHeader();
}

function wireEvents(win) {
  win.addEventListener('click', (ev) => {
    const target = /** @type {HTMLElement | null} */ (ev.target);
    if (!target) return;

    const signedLink = /** @type {HTMLAnchorElement | null} */ (target.closest('a[data-ppr-signed-path]'));
    if (signedLink) {
      const basePath = signedLink.dataset.pprSignedPath || '';
      if (basePath) {
        signedLink.href = signedUrl(basePath, SHORT_URL_SECS);
      }
      return;
    }

    if (_tab === 'mail' && _mailMod?.onClick(target, win)) return;

    const wact = target.closest('[data-pprw]')?.getAttribute('data-pprw');
    if (wact === 'min') {
      clearPhoneHeader();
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
    if (
      tabId &&
      (tabId === 'inbox' ||
        tabId === 'filed' ||
        tabId === 'expiring' ||
        tabId === 'search' ||
        tabId === 'summary' ||
        tabId === 'rules' ||
        tabId === 'mail')
    ) {
      _tab = tabId;
      _activeSavedViewId = '';
      _savingView = false;
      _editingOcr = false;
      _ocrDraft = null;
      _editingNewRule = false;
      _sidebarOpen = false;
      _inspectorOpen = false;
      syncWindowClasses();
      void loadList();
      return;
    }

    const savedViewId = target.closest('[data-ppr-saved-view]')?.getAttribute('data-ppr-saved-view');
    if (savedViewId) {
      const view = _savedViews.find((v) => v.id === savedViewId);
      if (view) applySavedView(view);
      return;
    }

    const delViewId = target.closest('[data-ppr-del-view]')?.getAttribute('data-ppr-del-view');
    if (delViewId) {
      void handleDeleteSavedView(delViewId);
      return;
    }

    const scopeId = target.closest('[data-ppr-scope]')?.getAttribute('data-ppr-scope');
    if (scopeId && (scopeId === 'all' || scopeId === 'personal' || scopeId === 'household')) {
      _scope = scopeId;
      _activeSavedViewId = '';
      _sidebarOpen = false;
      syncWindowClasses();
      void loadList();
      return;
    }

    const catEl = target.closest('[data-ppr-cat]');
    if (catEl) {
      const nextCat = catEl.getAttribute('data-ppr-cat') || '';
      _category = _category === nextCat && nextCat !== '' ? '' : nextCat;
      _activeSavedViewId = '';
      if (toolTab()) _tab = 'search';
      _sidebarOpen = false;
      syncWindowClasses();
      void loadList();
      return;
    }

    const sumCurEl = target.closest('[data-ppr-sum-cur]');
    if (sumCurEl) {
      _summaryCurrency = sumCurEl.getAttribute('data-ppr-sum-cur') || '';
      renderList();
      return;
    }

    const drillCat = target.closest('[data-ppr-drill-cat]')?.getAttribute('data-ppr-drill-cat');
    if (drillCat) {
      _tab = 'search';
      _category = drillCat;
      _year = _summaryYear;
      _sender = '';
      _tag = '';
      _duplicatesOnly = false;
      _query = '';
      _savingView = false;
      _editingOcr = false;
      _ocrDraft = null;
      _activeSavedViewId = '';
      const searchEl = /** @type {HTMLInputElement | null} */ (win.querySelector('#ppr-search'));
      if (searchEl) searchEl.value = '';
      void loadList();
      return;
    }

    const drillSender = target.closest('[data-ppr-drill-sender]')?.getAttribute('data-ppr-drill-sender');
    if (drillSender) {
      _tab = 'search';
      _sender = drillSender;
      _year = _summaryYear;
      _category = '';
      _tag = '';
      _duplicatesOnly = false;
      _query = '';
      _savingView = false;
      _editingOcr = false;
      _ocrDraft = null;
      _activeSavedViewId = '';
      const searchEl = /** @type {HTMLInputElement | null} */ (win.querySelector('#ppr-search'));
      if (searchEl) searchEl.value = '';
      void loadList();
      return;
    }

    const ruleSelectId = target.closest('[data-ppr-rule-select]')?.getAttribute('data-ppr-rule-select');
    if (ruleSelectId) {
      _selectedRuleId = ruleSelectId;
      _editingNewRule = false;
      _inspectorOpen = true;
      syncWindowClasses();
      renderList();
      renderDetail();
      return;
    }

    const viewId = target.closest('[data-ppr-view]')?.getAttribute('data-ppr-view');
    if (viewId === 'list' || viewId === 'grid') {
      _viewMode = viewId;
      renderHeader();
      renderList();
      return;
    }

    const zoomVal = target.closest('[data-ppr-lb-zoom]')?.getAttribute('data-ppr-lb-zoom');
    if (zoomVal === 'fit' || zoomVal === '100' || zoomVal === '150') {
      _previewZoom = zoomVal;
      renderLightbox();
      return;
    }

    const selectId = target.closest('[data-ppr-select]')?.getAttribute('data-ppr-select');
    if (selectId) {
      _selectedId = selectId;
      _cfDraftPaperId = '';
      _editingOcr = false;
      _ocrDraft = null;
      resetPreviewState();
      _inspectorOpen = true;
      _errorMsg = '';
      syncWindowClasses();
      renderBanners();
      renderList();
      void loadDetail(selectId);
      return;
    }

    const cfRm = target.closest('[data-ppr-cf-rm]')?.getAttribute('data-ppr-cf-rm');
    if (cfRm !== null && cfRm !== undefined) {
      snapshotCfDraftFromDom();
      const idx = Number.parseInt(cfRm, 10);
      if (!Number.isNaN(idx)) {
        _cfDraft.splice(idx, 1);
        renderDetail();
      }
      return;
    }

    const act = target.closest('[data-ppr-act]')?.getAttribute('data-ppr-act');
    if (!act) return;
    if (act === 'pick-upload') {
      /** @type {HTMLInputElement | null} */ (win.querySelector('#ppr-upload-file'))?.click();
    } else if (act === 'toggle-sidebar') {
      _sidebarOpen = !_sidebarOpen;
      syncWindowClasses();
    } else if (act === 'toggle-filters') {
      _filtersOpen = !_filtersOpen;
      syncWindowClasses();
      renderFilterFold();
    } else if (act === 'close-sidebar') {
      _sidebarOpen = false;
      syncWindowClasses();
    } else if (act === 'close-inspector') {
      _inspectorOpen = false;
      syncWindowClasses();
    } else if (act === 'clear-filters') {
      _category = '';
      _year = '';
      _tag = '';
      _sender = '';
      _duplicatesOnly = false;
      _sort = 'updated';
      _order = 'desc';
      _scope = 'all';
      _query = '';
      _activeSavedViewId = '';
      _savingView = false;
      const searchEl = /** @type {HTMLInputElement | null} */ (win.querySelector('#ppr-search'));
      if (searchEl) searchEl.value = '';
      void loadList();
    } else if (act === 'toggle-order') {
      _order = _order === 'asc' ? 'desc' : 'asc';
      _activeSavedViewId = '';
      void loadList();
    } else if (act === 'toggle-dups') {
      _duplicatesOnly = !_duplicatesOnly;
      _activeSavedViewId = '';
      void loadList();
    } else if (act === 'open-save-view') {
      _savingView = true;
      renderFilterStrip();
      /** @type {HTMLInputElement | null} */ (win.querySelector('#ppr-save-view-name'))?.focus();
    } else if (act === 'cancel-save-view') {
      _savingView = false;
      renderFilterStrip();
    } else if (act === 'open-dup-existing') {
      const existingId = _dupConflict?.duplicates?.[0]?.id;
      _dupConflict = null;
      if (existingId) {
        _tab = 'search';
        _scope = 'all';
        _category = '';
        _year = '';
        _tag = '';
        _sender = '';
        _duplicatesOnly = false;
        _query = '';
        _activeSavedViewId = '';
        _savingView = false;
        _editingNewRule = false;
        _editingOcr = false;
        _ocrDraft = null;
        _cfDraftPaperId = '';
        _selectedId = existingId;
        _inspectorOpen = true;
        const searchEl = /** @type {HTMLInputElement | null} */ (win.querySelector('#ppr-search'));
        if (searchEl) searchEl.value = '';
        renderAll();
        void loadList({ preserveSelectedId: existingId });
      } else {
        renderBanners();
      }
    } else if (act === 'upload-dup-anyway') {
      const conflict = _dupConflict;
      if (conflict?.file)
        void handleFilesUpload([conflict.file], { allowDuplicate: true, scopeOverride: conflict.scope });
    } else if (act === 'dismiss-dup') {
      _dupConflict = null;
      renderBanners();
    } else if (act === 'load-more') {
      if (!_loadingMore && _total > _papers.length) void loadList({ append: true });
    } else if (act === 'ask-kib') {
      const btn = target.closest('[data-ppr-act="ask-kib"]');
      const paperIdAttr = btn?.getAttribute('data-ppr-paper-id') || '';
      const p = paperIdAttr ? activePaper() : null;
      if (p && p.id === paperIdAttr) {
        const snippet = (typeof p.ocr_text === 'string' ? p.ocr_text : p.ocr_preview || '').trim().slice(0, 600);
        /** @type {any} */ (window).openKibWindow?.('mgmt-pane-ai-chat', {
          paperContext: {
            paperId: p.id,
            title: p.title || '',
            sender: p.sender || '',
            docDate: p.doc_date || '',
            amount: p.amount ?? null,
            currency: p.currency || '',
            ocrSnippet: snippet,
          },
        });
      } else {
        /** @type {any} */ (window).openKibWindow?.('mgmt-pane-ai-chat');
      }
    } else if (act === 'save-meta') {
      if (target.closest('button')?.getAttribute('type') !== 'submit') void handleSaveOrFile(false);
    } else if (act === 'assign-asn') {
      void handleAssignAsn();
    } else if (act === 'add-cf') {
      snapshotCfDraftFromDom();
      if (_cfDraft.length < MAX_CUSTOM_FIELDS) {
        _cfDraft.push({ key: '', value: '' });
        renderDetail();
      }
    } else if (act === 'edit-ocr') {
      const paper = activePaper();
      _editingOcr = true;
      _ocrDraft = typeof paper?.ocr_text === 'string' ? paper.ocr_text : paper?.ocr_preview || '';
      renderDetail();
    } else if (act === 'cancel-ocr') {
      _editingOcr = false;
      _ocrDraft = null;
      renderDetail();
    } else if (act === 'save-ocr') {
      void handleSaveOcr();
    } else if (act === 'reprocess') {
      void handleReprocess();
    } else if (act === 'run-ocr') {
      void handleRunOcr();
    } else if (act === 'toggle-keys') {
      _keysHelpOpen = !_keysHelpOpen;
      /** @type {any} */ (win)?._renderKeysPopover?.();
    } else if (act === 'close-keys') {
      _keysHelpOpen = false;
      /** @type {any} */ (win)?._renderKeysPopover?.();
    } else if (act === 'open-preview') {
      const p = activePaper();
      if (p && paperSupportsPreview(p)) {
        _previewOpen = true;
        _previewPage = 1;
        _previewZoom = 'fit';
        _previewRot = 0;
        renderLightbox();
      }
    } else if (act === 'lb-close') {
      _previewOpen = false;
      renderLightbox();
    } else if (act === 'lb-prev') {
      if (_previewPage > 1) {
        _previewPage -= 1;
        renderLightbox();
      }
    } else if (act === 'lb-next') {
      const p = activePaper();
      const totalPages = Math.max(1, Number(p?.page_count || 1));
      if (_previewPage < totalPages) {
        _previewPage += 1;
        renderLightbox();
      }
    } else if (act === 'lb-rotate') {
      _previewRot = /** @type {0 | 90 | 180 | 270} */ ((_previewRot + 90) % 360);
      renderLightbox();
    } else if (act === 'lb-toggle-ocr') {
      _previewDrawerOpen = !_previewDrawerOpen;
      renderLightbox();
    } else if (act === 'lb-copy-ocr') {
      void handleCopyOcr();
    } else if (act === 'delete') {
      handleDeletePaper();
    } else if (act === 'rotate-pdf') {
      void handleRotatePdf();
    } else if (act === 'split-pdf') {
      void handleSplitPdf();
    } else if (act === 'merge-selected') {
      void handleMergeSelected();
    } else if (act === 'bulk-file') {
      void handleBulkAction('file');
    } else if (act === 'bulk-category') {
      const catSel = /** @type {HTMLSelectElement | null} */ (win.querySelector('#ppr-bulk-cat'));
      const cat = (catSel?.value || '').trim();
      if (cat) void handleBulkAction('update', { category: cat });
    } else if (act === 'bulk-tag-add') {
      const tagInp = /** @type {HTMLInputElement | null} */ (win.querySelector('#ppr-bulk-tag'));
      const tag = (tagInp?.value || '').trim();
      if (tag) void handleBulkAction('tag_add', { tags: [tag] });
    } else if (act === 'bulk-export-zip') {
      void handleBulkExportZip();
    } else if (act === 'bulk-delete') {
      handleBulkDelete();
    } else if (act === 'clear-merge') {
      _mergeIds.clear();
      renderList();
    } else if (act === 'new-rule') {
      _editingNewRule = true;
      _inspectorOpen = true;
      syncWindowClasses();
      renderList();
      renderDetail();
    } else if (act === 'delete-rule') {
      const rule = _rules.find((r) => r.id === _selectedRuleId);
      if (rule) handleDeleteRule(rule);
    } else if (act === 'apply-rules') {
      void handleApplyRulesToInbox();
    }
  });

  win.addEventListener('submit', (ev) => {
    const form = /** @type {HTMLFormElement | null} */ (ev.target);
    if (_mailMod?.onSubmit(form, win)) {
      ev.preventDefault();
      return;
    }
    if (form?.id === 'ppr-meta-form') {
      ev.preventDefault();
      const paper = activePaper();
      void handleSaveOrFile(paper?.status === 'inbox');
    } else if (form?.id === 'ppr-save-view-form') {
      ev.preventDefault();
      void handleSaveView();
    } else if (form?.id === 'ppr-rule-form') {
      ev.preventDefault();
      void handleSaveRule();
    }
  });

  win.addEventListener('input', (ev) => {
    if (_tab === 'mail') _mailMod?.onInput(ev.target, win);
    const inp = /** @type {HTMLInputElement | null} */ (ev.target);
    if (inp?.id === 'ppr-lb-ocr-search') {
      _previewOcrSearch = inp.value;
      const p = activePaper();
      const ocrText = typeof p?.ocr_text === 'string' ? p.ocr_text : p?.ocr_preview || '';
      const pre = win.querySelector('#ppr-lb-ocr-pre');
      const matchesEl = win.querySelector('#ppr-lb-ocr-matches');
      if (pre && ocrText.trim()) {
        const hl = renderHighlightedOcr(ocrText, _previewOcrSearch);
        pre.innerHTML = html`${hl.nodes}`;
        if (matchesEl) {
          matchesEl.textContent = _previewOcrSearch.trim()
            ? t('ppr.preview_matches', '{count, plural, one {# match} other {# matches}}', { count: hl.count })
            : '';
        }
      } else if (matchesEl) {
        matchesEl.textContent = '';
      }
    }
  });

  win.addEventListener('change', (ev) => {
    const target = /** @type {HTMLInputElement | HTMLSelectElement | null} */ (ev.target);
    if (_tab === 'mail' && _mailMod?.onChange(target, win)) return;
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
    if (target.id === 'ppr-flt-year') {
      _year = target.value;
      _activeSavedViewId = '';
      void loadList();
      return;
    }
    if (target.id === 'ppr-flt-tag') {
      _tag = target.value;
      _activeSavedViewId = '';
      void loadList();
      return;
    }
    if (target.id === 'ppr-flt-sender') {
      _sender = target.value;
      _activeSavedViewId = '';
      void loadList();
      return;
    }
    if (target.id === 'ppr-flt-sort') {
      _sort = target.value || 'updated';
      _activeSavedViewId = '';
      void loadList();
      return;
    }
    if (target.id === 'ppr-sum-year') {
      _summaryYear = target.value;
      void loadSummary();
      return;
    }
    if (target.id === 'ppr-select-all') {
      const checked = /** @type {HTMLInputElement} */ (target).checked;
      if (checked) {
        _papers.forEach((p) => _mergeIds.add(p.id));
      } else {
        _papers.forEach((p) => _mergeIds.delete(p.id));
      }
      renderList();
      return;
    }
    const mergeId = target.getAttribute('data-ppr-merge-id');
    if (mergeId) {
      const checked = /** @type {HTMLInputElement} */ (target).checked;
      if (checked) _mergeIds.add(mergeId);
      else _mergeIds.delete(mergeId);
      target.closest('.ppr-grid-item')?.classList.toggle('is-checked', checked);
      const selAll = /** @type {HTMLInputElement | null} */ (win.querySelector('#ppr-select-all'));
      if (selAll) selAll.checked = _papers.length > 0 && _papers.every((p) => _mergeIds.has(p.id));
      renderMergeBar();
    }
  });

  win.addEventListener('input', (ev) => {
    const target = /** @type {HTMLInputElement | HTMLTextAreaElement | null} */ (ev.target);
    if (target?.id === 'ppr-ocr-edit') {
      _ocrDraft = target.value;
      return;
    }
    if (target?.id === 'ppr-search') {
      _query = target.value;
      _activeSavedViewId = '';
      if (toolTab()) _tab = 'search';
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
              <a
                class="ppr-btn is-sm"
                id="ppr-export-csv"
                data-mobile-overflow="1"
                href="#"
                data-ppr-signed-path="/api/papers/export.csv"
                download="kiboto-papers-export.csv"
                title="${t('ppr.export_csv_title', 'Export matching papers as a spreadsheet-safe CSV')}"
              >
                ${iconSvg('download')}
                <span>${t('ppr.export_csv', 'Export CSV')}</span>
              </a>
              <button
                type="button"
                class="ppr-kib-head-btn"
                data-ppr-act="ask-kib"
                data-mobile-overflow="1"
                title="${t('ppr.ask_kib_title', 'Open Ask Kib to ask questions about your paperwork')}"
              >
                <svg class="ic ppr-ic" aria-hidden="true"><use href="#i-kib" /></svg>
                <span class="ppr-kib-head-text">${t('ppr.ask_kib', 'Ask Kib')}</span>
              </button>
              <button
                type="button"
                class="ppr-btn is-sm ppr-keys-btn"
                data-ppr-act="toggle-keys"
                aria-expanded="false"
                aria-label="${t('ppr.keys_title', 'Keyboard shortcuts')}"
                title="${t('ppr.keys_tip', 'Shortcuts: j/k navigate · Enter preview · a approve · t tags · / search · Esc close')}"
              >
                ?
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
            <button
              type="button"
              class="ppr-filter-fold ppr-phone-only"
              id="ppr-filter-fold"
              data-ppr-act="toggle-filters"
              aria-controls="ppr-filter-strip"
              aria-expanded="false"
            ></button>
            <div
              class="ppr-filter-strip"
              id="ppr-filter-strip"
              data-side-scroll="1"
              role="group"
              aria-label="${t('ppr.sort_label', 'Sort by')}"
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
      <div class="ppr-keys-host" id="ppr-keys-host"></div>
      <div class="ppr-lightbox-host" id="ppr-lightbox-host"></div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  const hdr = /** @type {HTMLElement | null} */ (win.querySelector('.os-window-header'));
  if (hdr) makeDraggable?.(win, hdr, DOCK_ID);
  const chipRow = /** @type {HTMLElement | null} */ (win.querySelector('#ppr-chips-row'));
  if (chipRow) {
    const chipBar = attachFilterChipBar(chipRow);
    _stopSideScroll = () => chipBar.destroy();
  }
  const filterStrip = /** @type {HTMLElement | null} */ (win.querySelector('#ppr-filter-strip'));
  if (filterStrip) {
    const filterBar = attachFilterChipBar(filterStrip);
    _stopFilterScroll = () => filterBar.destroy();
  }
  const headTools = /** @type {HTMLElement | null} */ (win.querySelector('.ppr-head-tools'));
  if (headTools) _overflowBar = attachMobileOverflowBar(headTools);
  const mainEl = /** @type {HTMLElement | null} */ (win.querySelector('.ppr-main'));
  // the papers list is its own compact rows on a phone (board PapersPhone); other tables become cards
  if (mainEl) _stopCardTables = attachMobileCardTables(mainEl, 'table.kb-datatable:not(.ppr-table)');
  const renderKeysPopover = () => {
    const host = document.getElementById('ppr-keys-host');
    const btn = win?.querySelector('[data-ppr-act="toggle-keys"]');
    btn?.setAttribute('aria-expanded', _keysHelpOpen ? 'true' : 'false');
    if (!host) return;
    if (!_keysHelpOpen) {
      host.innerHTML = '';
      return;
    }
    const rows = [
      ['j / k', t('ppr.key_jk', 'Next / previous document')],
      ['Enter', t('ppr.key_enter', 'Open preview or inspector')],
      ['a', t('ppr.key_approve', 'Approve & file inbox item')],
      ['t', t('ppr.key_tags', 'Focus tags input')],
      ['/', t('ppr.key_search', 'Focus search')],
      ['Esc', t('ppr.key_esc', 'Close preview / drawer or clear selection')],
    ];
    host.innerHTML = html`<div class="ppr-keys-pop" role="dialog" aria-label="${t('ppr.keys_title', 'Keyboard shortcuts')}">
      <div class="ppr-keys-head">
        <strong>${t('ppr.keys_title', 'Keyboard shortcuts')}</strong>
        <button type="button" class="ppr-btn is-sm" data-ppr-act="close-keys" aria-label="${t('common.close', 'Close')}">×</button>
      </div>
      <dl class="ppr-keys-list">
        ${rows.map(([k, desc]) => html`<div class="ppr-keys-row"><dt><kbd>${k}</kbd></dt><dd>${desc}</dd></div>`)}
      </dl>
    </div>`;
  };
  /** @type {any} */ (win)._renderKeysPopover = renderKeysPopover;

  const isTypingTarget = (el) => {
    if (!el || !(el instanceof HTMLElement)) return false;
    const tag = el.tagName;
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el.isContentEditable;
  };

  const isWindowVisibleAndActive = (activeEl) => {
    if (!isOpen() || !win) return false;
    if (win.classList.contains('window-minimized') || win.style.display === 'none') return false;
    if (activeEl && win.contains(activeEl)) return true;
    if (activeEl && activeEl !== document && activeEl !== document.body) return false;
    const dmActive = /** @type {any} */ (window).DockManager?.activeId;
    if (dmActive) return dmActive === DOCK_ID;
    if (win.classList.contains('active-window')) return true;
    return !document.querySelector('.os-window.open.active-window:not(#papers-window)');
  };

  const onLightboxKey = (ev) => {
    const activeEl = /** @type {Node | null} */ (ev.target || document.activeElement);
    if (!isWindowVisibleAndActive(activeEl)) return;
    if (_previewOpen) {
      if (ev.key === 'Escape') {
        ev.preventDefault();
        ev.stopPropagation();
        _previewOpen = false;
        renderLightbox();
        return;
      }
      if (isTypingTarget(activeEl)) return;
      if (ev.key === 'ArrowLeft' && _previewPage > 1) {
        ev.preventDefault();
        _previewPage -= 1;
        renderLightbox();
      } else if (ev.key === 'ArrowRight') {
        const p = activePaper();
        const totalPages = Math.max(1, Number(p?.page_count || 1));
        if (_previewPage < totalPages) {
          ev.preventDefault();
          _previewPage += 1;
          renderLightbox();
        }
      }
      return;
    }

    // Focus/visibility already verified by isWindowVisibleAndActive(activeEl)

    if (ev.key === 'Escape') {
      if (_keysHelpOpen) {
        ev.preventDefault();
        _keysHelpOpen = false;
        renderKeysPopover();
        return;
      }
      if (_inspectorOpen) {
        ev.preventDefault();
        _inspectorOpen = false;
        syncWindowClasses();
        syncPhoneHeader();
        return;
      }
      if (_mergeIds.size > 0 || _selectedId) {
        ev.preventDefault();
        _mergeIds.clear();
        _selectedId = '';
        _selectedDetail = null;
        renderList();
        renderDetail();
        return;
      }
      return;
    }

    if (isTypingTarget(activeEl) || ev.ctrlKey || ev.metaKey || ev.altKey) return;

    const key = ev.key;
    if (key === '?') {
      ev.preventDefault();
      _keysHelpOpen = !_keysHelpOpen;
      renderKeysPopover();
    } else if (key === '/') {
      ev.preventDefault();
      const searchEl = /** @type {HTMLInputElement | null} */ (win?.querySelector('#ppr-search'));
      searchEl?.focus();
      searchEl?.select?.();
    } else if (key === 'j' || key === 'k') {
      if (!_papers.length) return;
      ev.preventDefault();
      const curIdx = _papers.findIndex((p) => p.id === _selectedId);
      const nextIdx =
        key === 'j' ? (curIdx < 0 ? 0 : Math.min(_papers.length - 1, curIdx + 1)) : curIdx <= 0 ? 0 : curIdx - 1;
      const nextPaper = _papers[nextIdx];
      if (nextPaper && nextPaper.id !== _selectedId) {
        _selectedId = nextPaper.id;
        _selectedDetail = null;
        renderList();
        renderDetail();
        void loadDetail(nextPaper.id);
        win
          ?.querySelector(`[data-ppr-select="${CSS.escape ? CSS.escape(nextPaper.id) : nextPaper.id}"]`)
          ?.scrollIntoView?.({ block: 'nearest' });
      }
    } else if (key === 'Enter') {
      const p = activePaper();
      if (!p) return;
      // Don't hijack Enter on interactive buttons/links inside Papers
      if (activeEl instanceof HTMLElement && /^(BUTTON|A)$/.test(activeEl.tagName)) return;
      ev.preventDefault();
      if (paperSupportsPreview(p)) {
        _previewOpen = true;
        _previewPage = 1;
        _previewZoom = 'fit';
        _previewRot = 0;
        renderLightbox();
      } else {
        _inspectorOpen = true;
        syncWindowClasses();
        renderDetail();
      }
    } else if (key === 'a') {
      const p = activePaper();
      if (p && p.status === 'inbox' && p.can_edit) {
        ev.preventDefault();
        void handleSaveOrFile(true);
      }
    } else if (key === 't') {
      const p = activePaper();
      if (!p) return;
      ev.preventDefault();
      if (!_inspectorOpen) {
        _inspectorOpen = true;
        syncWindowClasses();
        renderDetail();
      }
      const tagInput = /** @type {HTMLInputElement | null} */ (document.getElementById('ppr-f-tags'));
      tagInput?.focus();
    }
  };
  document.addEventListener('keydown', onLightboxKey);
  _stopLightboxKeys = () => document.removeEventListener('keydown', onLightboxKey);

  /** @type {any} */ (win).pageBack = () => {
    if (_previewOpen) {
      _previewOpen = false;
      renderLightbox();
      return true;
    }
    if (_sidebarOpen) {
      _sidebarOpen = false;
      syncWindowClasses();
      syncPhoneHeader();
      return true;
    }
    if (_inspectorOpen) {
      _inspectorOpen = false;
      syncWindowClasses();
      syncPhoneHeader();
      return true;
    }
    return false;
  };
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
  syncPhoneHeader();
  return win;
}

export function closePapersApp() {
  clearPhoneHeader();
  if (_searchTimer) {
    clearTimeout(_searchTimer);
    _searchTimer = null;
  }
  if (_stopSideScroll) {
    _stopSideScroll();
    _stopSideScroll = null;
  }
  if (_stopFilterScroll) {
    _stopFilterScroll();
    _stopFilterScroll = null;
  }
  if (_stopTableScroll) {
    _stopTableScroll();
    _stopTableScroll = null;
  }
  if (_overflowBar) {
    _overflowBar.destroy();
    _overflowBar = null;
  }
  if (_stopCardTables) {
    _stopCardTables();
    _stopCardTables = null;
  }
  if (_stopLightboxKeys) {
    _stopLightboxKeys();
    _stopLightboxKeys = null;
  }
  _reqSeq += 1;
  _detailSeq += 1;
  _tab = 'inbox';
  _scope = 'all';
  _viewMode = 'list';
  _category = '';
  _year = '';
  _tag = '';
  _sender = '';
  _duplicatesOnly = false;
  _sort = 'updated';
  _order = 'desc';
  _query = '';
  _papers = [];
  _total = 0;
  _loadingMore = false;
  _counts = { all: 0, inbox: 0, filed: 0, expiring: 0, duplicates: 0 };
  _facets = { years: [], tags: [], senders: [] };
  _savedViews = [];
  _activeSavedViewId = '';
  _savingView = false;
  _rules = [];
  _selectedRuleId = '';
  _editingNewRule = false;
  _summary = null;
  _summaryYear = '';
  _summaryCurrency = '';
  _dupConflict = null;
  _allCategories = [...DEFAULT_CATEGORIES];
  _settings = {
    auto_file_enabled: false,
    auto_file_threshold: 0.85,
    default_scope: 'personal',
    pdf_tools_available: true,
    can_write_household: true,
    ocr_available: false,
    ocr_engine: null,
    ocr_model: null,
  };
  _selectedId = '';
  _selectedDetail = null;
  _keysHelpOpen = false;
  _cfDraft = [];
  _cfDraftPaperId = '';
  _editingOcr = false;
  _ocrDraft = null;
  _ocrRunning = false;
  resetPreviewState();
  _mergeIds = new Set();
  _uploading = false;
  _dragOver = false;
  _busy = false;
  _sidebarOpen = false;
  _inspectorOpen = false;
  _errorMsg = '';
  _mailPaused = 0;
  _mailMod?.reset?.();

  const d = dm();
  d?.unregister?.(DOCK_ID);
  const win = document.getElementById(WIN_ID);
  if (win) win.remove();
}

async function importFromNasPath(importPath) {
  if (!importPath) return;
  _uploading = true;
  _errorMsg = '';
  renderAll();
  try {
    const res = await api.post('/api/papers/import-file', {
      path: String(importPath),
      scope: uploadScope(),
    });
    const paper = res?.paper;
    if (paper?.id) {
      _selectedId = paper.id;
      _selectedDetail = paper;
      _inspectorOpen = true;
      showToast(
        res?.auto_filed
          ? t('ppr.auto_filed_toast', 'Auto-filed to {path}', { path: paper.display_path })
          : t('ppr.imported_toast', 'Added {title} to Papers', { title: paper.title || paper.original_filename }),
        'success'
      );
      await loadList({ preserveSelectedId: paper.id });
    }
  } catch (err) {
    _errorMsg = (err && err.message) || t('ppr.upload_failed', 'Could not add paper.');
    showToast(_errorMsg, 'error');
    renderBanners();
  } finally {
    _uploading = false;
    renderAll();
  }
}

/**
 * Opens Papers, optionally importing an existing NAS file path directly from Files.
 * @param {{ importPath?: string } | null} [opts]
 */
/** @param {{ importPath?: string, upload?: boolean } | null} [opts] */
export async function openPapersApp(opts = null) {
  const user = currentUser();
  if (!user || !canOpen('papers', user)) return;
  showWindow();
  applyPendingAppState(DOCK_ID);
  let swrListSnap = null;
  let swrDetailSnap = null;
  if (!toolTab()) {
    const qs = listParams();
    const cachedList = readSwr(listSwrKey(qs));
    if (cachedList?.data && typeof cachedList.data === 'object') {
      swrListSnap = structuredClone(cachedList.data);
      applyListPayload(cachedList.data);
      if (_selectedId) {
        const cachedDetail = readSwr(`papers:detail:${_selectedId}`);
        if (cachedDetail?.data?.paper) {
          swrDetailSnap = structuredClone(cachedDetail.data.paper);
          _selectedDetail = cachedDetail.data.paper;
          _cfDraftPaperId = '';
          syncCfDraftFromPaper(_selectedDetail);
        }
      }
    }
  }
  renderAll();
  await loadList({ fromSwr: swrListSnap, fromSwrDetail: swrDetailSnap });
  if (!isOpen()) return;
  if (opts && typeof opts === 'object' && typeof opts.importPath === 'string' && opts.importPath.trim()) {
    await importFromNasPath(opts.importPath.trim());
  } else if (opts && typeof opts === 'object' && opts.upload) {
    /** @type {HTMLInputElement | null} */ (document.getElementById('ppr-upload-file'))?.click();
  }
}

export default { openPapersApp, closePapersApp };
setStateHooks(DOCK_ID, {
  serializeState: () => ({
    v: 1,
    tab: _tab,
    scope: _scope,
    viewMode: _viewMode,
    category: String(_category || ''),
    year: String(_year || ''),
    tag: String(_tag || '').slice(0, 80),
    sender: String(_sender || '').slice(0, 80),
    duplicatesOnly: Boolean(_duplicatesOnly),
    sort: _sort,
    order: _order,
    q: String(_query || '').slice(0, 120),
    savedViewId: String(_activeSavedViewId || ''),
  }),
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object') return;
    if (typeof snap.tab === 'string') _tab = /** @type {any} */ (snap.tab);
    if (typeof snap.scope === 'string') _scope = /** @type {any} */ (snap.scope);
    if (snap.viewMode === 'list' || snap.viewMode === 'grid') _viewMode = snap.viewMode;
    if (typeof snap.category === 'string') _category = snap.category;
    if (typeof snap.year === 'string') _year = snap.year;
    if (typeof snap.tag === 'string') _tag = snap.tag.slice(0, 80);
    if (typeof snap.sender === 'string') _sender = snap.sender.slice(0, 80);
    _duplicatesOnly = Boolean(snap.duplicatesOnly);
    if (typeof snap.sort === 'string') _sort = /** @type {any} */ (snap.sort);
    if (snap.order === 'asc' || snap.order === 'desc') _order = snap.order;
    if (typeof snap.q === 'string') _query = snap.q.slice(0, 120);
    if (typeof snap.savedViewId === 'string') _activeSavedViewId = snap.savedViewId;
    if (document.getElementById(WIN_ID)?.classList?.contains('open')) renderAll();
  },
});
