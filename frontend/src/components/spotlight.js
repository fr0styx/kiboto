/**
 * Kiboto - Universal Command Palette (Spotlight / Raycast)
 * Global shortcut Cmd+K / Ctrl+K with fuzzy search across applications,
 * containers, file paths, and hardware quick-actions.
 */

import { escapeHtml } from '../utils.js';
import { api } from '../api.js';
import { state } from '../state.js';
import { showToast, showConfirmToast } from '../toast.js';

import { getLanguage, t } from '../i18n.js';
import { KibotoEventBus } from '../event-bus.js';
import { ADVANCED_SPOTLIGHT, advancedOn } from '../advanced.js';
import { canOpen, canRun, currentUser } from '../route-access.js';
import { appById } from '../app-registry.js';
import { openStart, setSearchIndex, startEnabled, toggleStart } from './start/start-button.js';
// Destructive actions always ask first (FE-07).
function confirmThen(title, msg, action) {
  return new Promise((resolve, reject) => {
    showConfirmToast(
      title,
      msg,
      async () => {
        try {
          await action();
          resolve(true);
        } catch (e) {
          reject(e);
        }
      },
      () => resolve(false)
    );
  });
}

function emptyTrash() {
  return confirmThen(
    t('confirm.fs_trash_empty.title', 'Empty the Recycle Bin'),
    t('confirm.fs_trash_empty.msg', "Permanently delete everything in every Recycle Bin? This can't be undone."),
    async () => {
      try {
        await api.delete('/api/fs/trash/empty', { confirmed: true });
        showToast(
          t('toast.trash_emptied_storage_reclaimed', 'Recycle Bin emptied. The space is free again.'),
          'success'
        );
      } catch (e) {
        showToast(
          t('toast.failed_to_empty_trash', 'Could not empty the Recycle Bin: {message}', { message: e.message }),
          'error'
        );
      }
    }
  );
}

let _spotlightItems = [];
let _filteredItems = [];
let _selectedIndex = 0;
let _isOpen = false;

export function initSpotlight() {
  // the desktop's right-click menu and Settings' "Search settings" open it without loading this file
  /** @type {any} */ (window).openSpotlight = openSpotlight;
  if (document.getElementById('spotlight-palette-overlay')) return;

  const overlayHtml = `
    <div id="spotlight-palette-overlay" style="display:none;">
      <div id="spotlight-palette-window" role="dialog" aria-modal="true" data-i18n-aria-label="ui.command_palette" aria-label="${t('ui.command_palette', 'Command palette')}">
        <div class="spotlight-search-bar">
          <span class="spotlight-search-icon" aria-hidden="true">🔍</span>
          <input type="text" id="spotlight-input" role="combobox" aria-expanded="false" aria-controls="spotlight-results" aria-autocomplete="list" aria-label="${t('spotlight.label', 'Search apps, folders and actions')}" data-i18n-aria-label="spotlight.label" data-i18n-placeholder="spotlight.label" placeholder="${t('spotlight.label', 'Search apps, folders and actions')}" autocomplete="off" spellcheck="false">
          <span class="spotlight-kbd-badge">ESC</span>
        </div>
        <div id="spotlight-results" role="listbox" data-i18n-aria-label="spotlight.results" aria-label="${t('spotlight.results', 'Results')}"></div>
        <div class="spotlight-footer">
          <div style="display:flex; gap:10px;">
            <span><kbd class="spotlight-kbd-badge">↑</kbd> <kbd class="spotlight-kbd-badge">↓</kbd> <span data-i18n="sp.nav">${t('sp.nav', 'Navigate')}</span></span>
            <span><kbd class="spotlight-kbd-badge">↵</kbd> <span data-i18n="sp.select">${t('sp.select', 'Select')}</span></span>
          </div>
          <span data-i18n="sp.brand">Kiboto spotlight</span>
        </div>
      </div>
    </div>
  `;

  document.body.insertAdjacentHTML('beforeend', overlayHtml);

  const overlay = document.getElementById('spotlight-palette-overlay');

  // Backdrop click to close
  overlay.addEventListener('click', (e) => {
    if (e.target === overlay) closeSpotlight();
  });

  // Global Keyboard Shortcuts
  window.addEventListener('keydown', (e) => {
    // Cmd+K or Ctrl+K to toggle
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (startEnabled()) {
        if (_isOpen) closeSpotlight();
        toggleStart({ search: true, opener: document.activeElement }); // Start's search is the one search
      } else toggleSpotlight();
      return;
    }

    if (!_isOpen) return;

    if (e.key === 'Escape') {
      e.preventDefault();
      closeSpotlight();
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      moveSpotlightSelection(1);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      moveSpotlightSelection(-1);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (!_ime?.busy(e)) executeSelectedSpotlightItem(); // the Enter that confirms a Chinese word runs nothing
    }
  });

  wireInput();
  _buildDefaultSpotlightItems();
  window.addEventListener('kiboto:lang-changed', relabelSpotlight);
}

/** The entries are built with their texts, so a change of language builds them again; what
 *  other code registered stays (SET-12: Spotlight kept the old language until a reload). */
export function relabelSpotlight() {
  const before = _spotlightItems;
  _buildDefaultSpotlightItems();
  const own = new Set(_spotlightItems.map((i) => i.id));
  before.forEach((i) => {
    if (!own.has(i.id)) _spotlightItems.push(i);
  });
  if (_pages) [..._pages.pageItems(), ..._pages.tabItems(), ..._pages.taskItems()].forEach(registerSpotlightItem); // the page names in the new language
}

let _pages = null;
/** The Settings pages as entries (SET-20) and the shared matcher, loaded the first time Spotlight
 *  (or Start's search) opens. */
export async function loadSpotlightPages() {
  await loadMatcher();
  if (!_pages) _pages = await import('./spotlight-pages.js');
  [..._pages.pageItems(), ..._pages.tabItems(), ..._pages.taskItems()].forEach(registerSpotlightItem);
}

/** @type {typeof import('./search-match.js') | null} */
let _match = null;
/** @type {{busy: (e: KeyboardEvent) => boolean} | null} */
let _ime = null;
let _lastQuery = '';

/** The matcher Start's search uses too (search-match.js); not in the first load. */
async function loadMatcher() {
  _match = _match || (await import('./search-match.js'));
  wireInput();
  return _match;
}

/** The search box searches once the matcher is here, and not while a word is being composed. */
function wireInput() {
  const input = /** @type {HTMLInputElement | null} */ (document.getElementById('spotlight-input'));
  if (!_match || !input || input.dataset.wired) return;
  input.dataset.wired = '1';
  _ime = _match.imeSafe(input, filterSpotlightResults);
}

// Spotlight's apps, in this order. Their data comes from the app registry; the ids they had stay, so
// the rights and Advanced tables keyed by them (route-access.js, advanced.js) keep working.
const SPOTLIGHT_APPS = ['management', 'fm', 'console', 'drive-health', 'containers', 'recycle', 'kib', 'activity'];
const SPOTLIGHT_ID = { management: 'app-mc', console: 'app-screen', 'drive-health': 'app-smart' };
const GLYPH = {
  management: '🖥️',
  fm: '📁',
  console: '📟',
  'drive-health': '💽',
  containers: '📦',
  recycle: '🗑️',
  kib: '🧠',
  activity: '🕘',
};

/** A registry app as a Spotlight entry: it opens as the dock opens it (app:open, dock/apps.js), and
 *  only for those its route lets in. */
export function spotlightAppItem(id) {
  const entry = appById(id);
  return {
    id: SPOTLIGHT_ID[id] || `app-${id}`,
    title: entry.title(), // the one name every launcher shows
    subtitle: entry.subtitle ? entry.subtitle() : '',
    icon: GLYPH[id] || '',
    category: 'app',
    keywords: entry.keywords || [],
    route: entry.route,
    registry: true, // Start's search lists the registry's apps itself
    run: () => KibotoEventBus.emit('app:open', { id }),
  };
}

// The typed commands, the same in every language
const CMD = { snap: '>snap pool <id>', locate: '>locate drive <dev>', trash: '>trash empty' };

function _buildDefaultSpotlightItems() {
  _spotlightItems = [
    // Applications: from the app registry (app-registry.js)
    ...SPOTLIGHT_APPS.map(spotlightAppItem),

    {
      id: 'app-machine',
      title: t('machine.title', 'This machine'),
      subtitle: t('sp.machine_sub', 'System services, power profile, clock sync and host diagnostics'),
      icon: '🖥️',
      category: 'settings',
      keywords: ['machine', 'diagnostics', 'services', 'systemd', 'ntp', 'clock', 'kernel', 'sysctl', 'power', 'host'],
      run: () => {
        if (typeof window.openManagementWindow === 'function') {
          window.openManagementWindow('mgmt-sec-system-group', 'mgmt-pane-machine');
        }
      },
    },

    // Direct Hardware & System Actions
    {
      id: 'act-refresh',
      title: t('sp.refresh', 'Refresh system readings'),
      subtitle: t('sp.refresh_sub', 'Read hardware, temperatures and drives now'),
      icon: '🔄',
      category: 'action',
      keywords: ['refresh', 'reload', 'poll', 'telemetry', '>refresh'],
      run: () => {
        window.location.reload();
      },
    },
    // Tier 2: Spotlight Natural Language Actions
    {
      id: 'act-snap-pool',
      title: `${t('sp.snap', 'Snapshot a pool')} (${CMD.snap})`,
      subtitle: t('sp.snap_sub', 'Take a snapshot of a storage pool now'),
      icon: '📸',
      category: 'action',
      keywords: ['snap', 'snapshot', 'pool', 'zfs', 'btrfs', '>snap'],
      run: () => {
        openSpotlight('>snap pool ');
      },
    },
    {
      id: 'act-locate-drive',
      title: `${t('sp.locate', 'Find a drive by its light')} (${CMD.locate})`,
      subtitle: t('sp.locate_sub', 'Blink the bay light to find the drive’s slot'),
      icon: '💡',
      category: 'action',
      keywords: ['locate', 'drive', 'disk', 'led', 'bay', 'strobe', '>locate'],
      run: () => {
        openSpotlight('>locate drive ');
      },
    },
    {
      id: 'act-trash-empty',
      title: `${t('confirm.fs_trash_empty.title', 'Empty the Recycle Bin')} (${CMD.trash})`,
      subtitle: t('spotlight.empty_bins_sub', "Permanently delete what every share's Recycle Bin holds"),
      icon: '🗑️',
      category: 'action',
      keywords: ['trash', 'empty', 'recycle', 'purge', 'clean', '>trash'],
      run: () => emptyTrash(),
    },
  ];
}

export function parseNaturalLanguageAction(rawQuery) {
  if (!rawQuery || typeof rawQuery !== 'string') return null;
  const clean = rawQuery.replace(/^>/, '').trim();
  if (!clean) return null;

  // 1. Snapshot: > snap pool <id> or > snapshot <id>
  const snapMatch = clean.match(/^(?:snap|snapshot)(?:\s+(?:pool\s+)?(\S+))?/i);
  if (snapMatch) {
    const rawTarget = snapMatch[1];
    const targetPool =
      !rawTarget || rawTarget.toLowerCase() === 'pool'
        ? state.latestStats?.storage?.pool_id || (state.latestStats?.unraid ? 'unraid_array' : 'default')
        : rawTarget;
    return {
      id: `dyn-snap-${targetPool}`,
      title: t('sp.snap_dyn', 'Snapshot pool: {pool}', { pool: targetPool }),
      subtitle: t('sp.snap_dyn_sub', 'Take a snapshot of the pool {pool} now', { pool: targetPool }),
      icon: '📸',
      category: 'action',
      keywords: ['snap', 'snapshot', targetPool],
      run: async () => {
        try {
          const res = await api.post(`/api/storage/pools/${encodeURIComponent(targetPool)}/snapshots`, {
            name: `snap_${Date.now()}`,
          });
          const snapName = res?.snapshot_name || res?.name || `snap_${Date.now()}`;
          showToast(
            t('toast.snapshot_created_for_pool', "Snapshot '{snapName}' created for pool '{targetPool}'", {
              snapName: snapName,
              targetPool: targetPool,
            }),
            'success'
          );
        } catch (e) {
          const errMsg =
            e?.detail ||
            e?.message ||
            t('storage.snapshots_by_host', 'The host system makes snapshots here, not Kiboto');
          showToast(
            t('toast.snapshot_failed_for', "Snapshot failed for '{targetPool}': {errMsg}", {
              targetPool: targetPool,
              errMsg: errMsg,
            }),
            'error'
          );
        }
      },
    };
  }

  // 3. Locate drive: > locate drive <dev> or > locate <dev>
  const locateMatch = clean.match(/^locate(?:\s+drive)?\s+(\S+)/i);
  if (locateMatch) {
    const dev = locateMatch[1];
    return {
      id: `dyn-locate-${dev}`,
      title: t('sp.locate_dyn', 'Find drive: {dev}', { dev }),
      subtitle: t('sp.locate_dyn_sub', 'Blink the bay light of {dev}', { dev }),
      icon: '💡',
      category: 'action',
      keywords: ['locate', 'drive', dev],
      run: async () => {
        try {
          await api.post('/api/disk/locate', { dev, duration: 15 });
          showToast(
            t('toast.locate_led_strobing_on_drive_for', 'Locate LED strobing on drive {dev} for 15s', { dev: dev }),
            'info'
          );
        } catch (e) {
          if (e?.error === 'cancelled') return; // a sleeping drive stays asleep
          showToast(
            t('toast.failed_to_locate_drive', 'Failed to locate drive {dev}: {message}', {
              dev: dev,
              message: e.message,
            }),
            'error'
          );
        }
      },
    };
  }

  // 4. Empty trash: > trash empty or > empty trash
  if (/^(?:trash\s+empty|empty\s+trash)/i.test(clean)) {
    return {
      id: 'dyn-trash-empty',
      title: t('confirm.fs_trash_empty.title', 'Empty the Recycle Bin'),
      subtitle: t('spotlight.empty_bins_sub', "Permanently delete what every share's Recycle Bin holds"),
      icon: '🗑️',
      category: 'action',
      keywords: ['trash', 'empty', 'recycle'],
      run: () => emptyTrash(),
    };
  }

  return null;
}

const CATEGORIES = {
  app: ['sp.cat_app', 'app'],
  action: ['sp.cat_action', 'action'],
  setting: ['sp.cat_setting', 'setting'],
  ai: ['sp.cat_ai', 'Kib'],
  container: ['sp.cat_container', 'app'],
  folder: ['sp.cat_folder', 'folder'],
  file: ['sp.cat_file', 'file'],
};

/** A result's kind on its badge, in the reader's language (it showed the code word). */
export function categoryWord(category) {
  const known = CATEGORIES[category || 'action'];
  return known ? t(known[0], known[1]) : category;
}

export function openSpotlight(initialQuery = '') {
  if (startEnabled()) {
    // with Start, its search is the one search: the words go there, Spotlight's overlay stays hidden
    closeSpotlight();
    openStart({ query: initialQuery, opener: document.activeElement });
    return;
  }
  initSpotlight();
  const overlay = document.getElementById('spotlight-palette-overlay');
  const input = /** @type {HTMLInputElement} */ (document.getElementById('spotlight-input'));
  if (!overlay || !input) return;

  _isOpen = true;
  overlay.style.display = 'flex';
  input.value = initialQuery;
  filterSpotlightResults(initialQuery);
  setTimeout(() => input.focus(), 30);
  loadSpotlightPages()
    .then(() => {
      if (_isOpen) filterSpotlightResults(/** @type {HTMLInputElement} */ (input).value);
    })
    .catch(() => {});
}

export function closeSpotlight() {
  const overlay = document.getElementById('spotlight-palette-overlay');
  if (overlay) overlay.style.display = 'none';
  _isOpen = false;
}

export function toggleSpotlight() {
  if (_isOpen) closeSpotlight();
  else openSpotlight();
}

/** Whether this person may see an entry (UX-23, NUX-5): Advanced, the command's rights, the page's. */
function allowed(item) {
  if (ADVANCED_SPOTLIGHT.includes(item.id) && !advancedOn()) return false;
  if (!canRun(item.id, currentUser())) return false;
  return !item.route || canOpen(item.route, currentUser());
}

// a typed command is allowed as the entry that teaches it (">snap pool tank" as "Snapshot a pool")
const TYPED_AS = { 'dyn-snap': 'act-snap-pool', 'dyn-locate': 'act-locate-drive', 'dyn-trash': 'dyn-trash-empty' };
const ASK = /^(\?|ask:|photo:|img:|doc:)/i;
const PREFIX = { '>': 'action', '@': 'container', ':': 'setting' };

/** Whether the words are a typed command (">", "@", ":", "?", "ask:", "photo:" …), not a name. */
export function isCommand(query) {
  const q = String(query || '').trim();
  return Boolean(PREFIX[q[0]]) || ASK.test(q);
}

/** "? words" or "photo: words" as the entry that asks Kib, or finds photos, with those words. */
function askKibItem(query) {
  const q = query.trim();
  const isPhoto = /^(photo:|img:)/i.test(q);
  const cleanPrompt = q.replace(ASK, '').trim();
  if (!cleanPrompt) return null;
  return {
    id: `dyn-kib-${isPhoto ? 'photo' : 'ask'}`,
    title: isPhoto
      ? t('sp.photo_dyn', 'Photo search: “{q}”', { q: cleanPrompt })
      : t('sp.ask_dyn', 'Ask Kib: “{q}”', { q: cleanPrompt }),
    subtitle: isPhoto
      ? t('sp.photo_dyn_sub', 'Find photos by scene, object or colour, without waking drives')
      : t('sp.ask_dyn_sub', 'An answer from your files, with its sources'),
    icon: isPhoto ? '🖼️' : '✨',
    category: 'ai',
    keywords: ['ai', 'rag', cleanPrompt],
    run: () => {
      if (typeof window.openManagementWindow === 'function') {
        window.openManagementWindow('mgmt-sec-ai', isPhoto ? 'mgmt-pane-ai-visual' : 'mgmt-pane-ai-rag');
        setTimeout(() => {
          if (isPhoto) {
            const visIn =
              /** @type {HTMLInputElement | null} */ (document.getElementById('ai-visual-search-input')) ||
              /** @type {HTMLInputElement | null} */ (document.getElementById('ai-visual-query-input'));
            const ragIn = /** @type {HTMLInputElement | null} */ (document.getElementById('ai-rag-query-input'));
            const visBtn = document.getElementById('btn-ai-visual-search');
            if (visIn) visIn.value = cleanPrompt;
            if (ragIn) ragIn.value = cleanPrompt;
            if (visBtn) visBtn.click();
          } else {
            const askIn = /** @type {HTMLInputElement} */ (document.getElementById('ai-rag-query-input'));
            const askBtn = document.getElementById('btn-ai-rag-ask');
            if (askIn) askIn.value = cleanPrompt;
            if (askBtn) askBtn.click();
          }
        }, 80);
      }
    },
  };
}

/** The entry a typed command makes (a snapshot of a named pool, Ask Kib …), or null. */
function commandItem(query) {
  const q = query.trim();
  const item = q.startsWith('>') ? parseNaturalLanguageAction(q) : ASK.test(q) ? askKibItem(q) : null;
  if (!item) return null;
  const as = Object.keys(TYPED_AS).find((p) => item.id.startsWith(p));
  return !as || allowed({ id: TYPED_AS[as] }) ? item : null;
}

const VIEW = (/** @type {any} */ i) => ({ name: i.title, keys: i.keywords, sub: i.subtitle });

/**
 * Spotlight's entries for the words, best first, with a typed command's entry before them: only
 * those this person may see. Start's search uses it too (without the registry's apps, which Start
 * lists itself).
 * @param {string} query
 * @param {{skipApps?: boolean, match?: {search: typeof import('./search-match.js').search} | null}} [o]
 */
export function spotlightMatches(query, { skipApps = false, match = _match } = {}) {
  const q = String(query || '').trim();
  const pool = _spotlightItems.filter((i) => allowed(i) && !(skipApps && i.registry));
  let matched = [];
  const kind = PREFIX[q[0]];
  if (!q) matched = pool;
  else if (kind) {
    const sub = q.slice(1).trim();
    const inKind = pool.filter((i) => i.category === kind);
    matched = !sub ? inKind : match ? match.search(sub, inKind, getLanguage(), VIEW) : [];
  } else if (!ASK.test(q) && match) matched = match.search(q, pool, getLanguage(), VIEW);
  const dyn = commandItem(q);
  return dyn ? [dyn, ...matched.filter((i) => i.id !== dyn.id)] : matched;
}

/** What Start's search finds beyond apps (start-panel.js): handed over, so Start imports nothing here. */
export const spotlightIndex = {
  matches: (/** @type {string} */ q, /** @type {any} */ match) => spotlightMatches(q, { skipApps: true, match }),
  isCommand,
  load: () => loadSpotlightPages(),
};
setSearchIndex(spotlightIndex);

export function filterSpotlightResults(query = '') {
  _lastQuery = query;
  if (query.trim() && !_match)
    loadMatcher()
      .then(() => filterSpotlightResults(_lastQuery)) // the words typed before the matcher arrived
      .catch(() => {});
  _filteredItems = spotlightMatches(query);
  _selectedIndex = 0;
  renderSpotlightResults();
}

function renderSpotlightResults() {
  const resultsContainer = document.getElementById('spotlight-results');
  if (!resultsContainer) return;
  // the search box tells assistive technology which result is chosen (UX-29)
  const input = document.getElementById('spotlight-input');
  if (input) {
    input.setAttribute('aria-expanded', String(_filteredItems.length > 0));
    if (_filteredItems.length) input.setAttribute('aria-activedescendant', `spotlight-opt-${_selectedIndex}`);
    else input.removeAttribute('aria-activedescendant');
  }

  if (_filteredItems.length === 0) {
    resultsContainer.innerHTML =
      '<div style="padding:24px; text-align:center; color:var(--muted); font-size:var(--kb-fs-xs);">' +
      t('sp.no_results', 'Nothing found.') +
      '</div>';
    return;
  }

  resultsContainer.innerHTML = _filteredItems
    .map((item, idx) => {
      const isSelected = idx === _selectedIndex;
      const badgeClass = `spotlight-badge-${item.category || 'app'}`;
      return `
      <div class="spotlight-result-item ${isSelected ? 'active' : ''}" data-idx="${idx}" id="spotlight-opt-${idx}" role="option" aria-selected="${isSelected}">
        <div class="spotlight-item-left">
          <span class="spotlight-item-icon" aria-hidden="true">${item.icon || '⚡'}</span>
          <div>
            <span class="spotlight-item-label">${escapeHtml(item.title)}</span>
            <span class="spotlight-item-sub">${escapeHtml(item.subtitle || '')}</span>
          </div>
        </div>
        <span class="spotlight-badge ${badgeClass}">${escapeHtml(categoryWord(item.category))}</span>
      </div>
    `;
    })
    .join('');

  resultsContainer.querySelectorAll('.spotlight-result-item').forEach((el) => {
    el.addEventListener('click', () => {
      const idx = parseInt(el.dataset.idx, 10);
      _selectedIndex = idx;
      executeSelectedSpotlightItem();
    });
  });
}

function moveSpotlightSelection(delta) {
  if (_filteredItems.length === 0) return;
  _selectedIndex = (_selectedIndex + delta + _filteredItems.length) % _filteredItems.length;
  renderSpotlightResults();

  const activeEl = document.querySelector('.spotlight-result-item.active');
  if (activeEl) activeEl.scrollIntoView({ block: 'nearest' });
}

function executeSelectedSpotlightItem() {
  if (_filteredItems.length === 0 || _selectedIndex < 0 || _selectedIndex >= _filteredItems.length) return;
  const item = _filteredItems[_selectedIndex];
  closeSpotlight();
  if (typeof item.run === 'function') {
    item.run();
  }
}

export function registerSpotlightItem(item) {
  if (item && item.id) {
    _spotlightItems = _spotlightItems.filter((i) => i.id !== item.id);
    _spotlightItems.push(item);
  }
}
