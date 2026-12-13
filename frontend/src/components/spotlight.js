/**
 * Spotlight's index: what the one search finds beyond the apps (the Settings pages, actions and
 * typed commands), handed to the Start menu as its search index (start-button.js setSearchIndex).
 * Ctrl/Cmd+K opens Start with its search focused, and openSpotlight(words) opens Start with those
 * words searched: Spotlight's own window is gone, Start's search is the one search.
 */

import { api } from '../api.js';
import { state } from '../state.js';
import { showToast, showConfirmToast } from '../toast.js';

import { getLanguage, t } from '../i18n.js';
import { KibotoEventBus } from '../event-bus.js';
import { canOpen, canRun, currentUser } from '../route-access.js';
import { appById } from '../app-registry.js';
import { openStart, setSearchIndex, toggleStart } from './start/start-button.js';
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
let _ready = false;

/** Ctrl/Cmd+K and window.openSpotlight open Start; the entries are built in the current language. */
export function initSpotlight() {
  // the desktop's right-click menu and Settings' "Search settings" open it without loading this file
  /** @type {any} */ (window).openSpotlight = openSpotlight;
  if (_ready) return;
  _ready = true;
  window.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      // Remote desktop's keyboard takes the key for the machine without stopping it (OS9-UI-20)
      const target = /** @type {Element | null} */ (e.target instanceof Element ? e.target : null);
      if (e.defaultPrevented || target?.closest('.vm-rdp-screen')) return;
      e.preventDefault();
      toggleStart({ search: true, opener: document.activeElement }); // Start's search is the one search
    }
  });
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
  if (_settings) registerSpotlightItems(_settings.startItems());
}

let _pages = null;
/** @type {typeof import('./settings-search/settings-index.js') | null} */
let _settings = null;
/** The Settings pages as entries (SET-20), every single setting and the apps' own settings with the
 *  way to them (setui-a), and the shared matcher, loaded the first time Spotlight (or Start's search) opens. */
export async function loadSpotlightPages() {
  await loadMatcher();
  if (!_pages) _pages = await import('./spotlight-pages.js');
  [..._pages.pageItems(), ..._pages.tabItems(), ..._pages.taskItems()].forEach(registerSpotlightItem);
  if (!_settings) {
    _settings = await import('./settings-search/settings-index.js').catch(() => null);
    if (_settings) registerSpotlightItems(_settings.startItems());
  }
}

/** @type {typeof import('./search-match.js') | null} */
let _match = null;

/** The matcher Start's search uses too (search-match.js); not in the first load. */
async function loadMatcher() {
  _match = _match || (await import('./search-match.js'));
  return _match;
}

// Spotlight's apps, in this order. Their data comes from the app registry; the ids they had stay, so
// the rights tables keyed by them (route-access.js) keep working.
const SPOTLIGHT_APPS = ['management', 'fm', 'console', 'drive-health', 'containers', 'kib', 'activity', 'calendar'];
const SPOTLIGHT_ID = { management: 'app-mc', console: 'app-screen', 'drive-health': 'app-smart' };
const GLYPH = {
  management: '🖥️',
  fm: '📁',
  console: '📟',
  'drive-health': '💽',
  containers: '📦',
  kib: '🧠',
  activity: '🕘',
  calendar: '📅',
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
        // This machine's parts are pages of System now (setui-b): its services first
        /** @type {any} */ (window).openManagementSection?.('settings/system/services');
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
      route: 'hardware', // it promises hardware readings: only for people who may read them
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

/** Opens Start with these words in its search (the old Spotlight callers: the desktop's menu,
 *  "Search settings", the typed-command entries). */
export function openSpotlight(initialQuery = '') {
  openStart({ query: initialQuery, opener: document.activeElement });
}

/** Whether this person may see an entry (UX-23, NUX-5): the command's rights and the page's. */
function allowed(item) {
  if (item.may && !item.may()) return false; // a setting: the checks of Settings' own search
  if (!canRun(item.id, currentUser())) return false;
  return !item.route || canOpen(item.route, currentUser());
}

// a typed command is allowed as the entry that teaches it (">snap pool tank" as "Snapshot a pool")
const TYPED_AS = { 'dyn-snap': 'act-snap-pool', 'dyn-locate': 'act-locate-drive', 'dyn-trash': 'dyn-trash-empty' };
const ASK = /^(\?|ask:|photo:|img:|doc:)/i;
const PREFIX = { '>': 'action', '@': 'container', ':': 'setting' };
const SETTINGS_SHOWN = 6; // single settings among Start's results, after the pages

/** Whether the words are a typed command (">", "@", ":", "?", "ask:", "photo:" …), not a name. */
export function isCommand(query) {
  const q = String(query || '').trim();
  return Boolean(PREFIX[q[0]]) || ASK.test(q);
}

/** "? words" or "photo: words" as the entry that asks Kib, or finds photos, with those words. */
function askKibItem(query) {
  const who = currentUser();
  if (who && !who.ai?.chat) return null; // only for people the household lets ask Kib (OS9-UI-23i)
  if (who?.preferences?.kib?.start_search === false) return null; // turned off in Kib's settings (kibcv-a)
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
  // a question ("…?") goes to Kib too, as Kib's settings say (Ask Kib from Start search, kibcv-a)
  const asks = ASK.test(q) || (q.length > 3 && q.endsWith('?'));
  const item = q.startsWith('>') ? parseNaturalLanguageAction(q) : asks ? askKibItem(q) : null;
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
  // single settings (settings-index.js startItems): the best few, or more after ":"; none for no words
  const most = !q ? 0 : kind === 'setting' ? 40 : SETTINGS_SHOWN;
  const single = (/** @type {any} */ i) => String(i.id).startsWith('set:');
  matched = [...matched.filter((i) => !single(i)), ...matched.filter(single).slice(0, most)];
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

export function registerSpotlightItem(item) {
  if (item && item.id) {
    _spotlightItems = _spotlightItems.filter((i) => i.id !== item.id);
    _spotlightItems.push(item);
  }
}

/** Many entries at once (every setting): one pass, each replacing the entry of its id. */
function registerSpotlightItems(items) {
  const ids = new Set(items.map((i) => i.id));
  _spotlightItems = [..._spotlightItems.filter((i) => !ids.has(i.id)), ...items];
}
