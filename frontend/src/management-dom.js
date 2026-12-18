// FE-04 + Batch 2.1b: Mission Control's shell loads on first open (~200 KiB instead of 403 KiB),
// and eight large self-contained sections hydrate lazily on demand.
import { applyTranslations, loadTexts } from './i18n.js';
import { KibotoEventBus } from './event-bus.js';
import { ensureDrawerDom } from './drawer-dom.js';

const SECTION_LOADERS = new Map([
  ['mgmt-sec-ai', () => import('virtual:mgmt-section/mgmt-sec-ai')],
  ['mgmt-sec-wallpaper', () => import('virtual:mgmt-section/mgmt-sec-wallpaper')],
  ['mgmt-sec-ups', () => import('virtual:mgmt-section/mgmt-sec-ups')],
  ['mgmt-sec-network', () => import('virtual:mgmt-section/mgmt-sec-network')],
  ['mgmt-sec-away', () => import('virtual:mgmt-section/mgmt-sec-away')],
  ['mgmt-sec-activity', () => import('virtual:mgmt-section/mgmt-sec-activity')],
  ['mgmt-sec-system', () => import('virtual:mgmt-section/mgmt-sec-system')],
  ['mgmt-sec-shares', () => import('virtual:mgmt-section/mgmt-sec-shares')],
]);

/** @type {Record<string, Array<() => unknown>>} */
const sectionNeeds = {};

/**
 * What a lazy section's page is drawn with at once (its gallery's code and list, its cards' code and
 * styles): loaded with the section's markup, so the page shows whole in its first frame instead of
 * filling in while what is under it moves (a refresh with Settings › Look open). A need that fails
 * does not keep the page from showing.
 * @param {string} sectionId
 * @param {() => unknown} load
 */
export function loadWithSection(sectionId, load) {
  if (typeof load === 'function') (sectionNeeds[sectionId] ||= []).push(load);
}

// a need that does not come (a list the server is slow to send) holds the page no longer than this
const NEED_WAIT_MS = 4000;

const needsOf = (sectionId) =>
  (sectionNeeds[sectionId] || []).map((load) =>
    Promise.race([
      Promise.resolve()
        .then(load)
        .catch(() => {}),
      new Promise((done) => setTimeout(done, NEED_WAIT_MS)),
    ])
  );

const waiters = [];
/** @type {Record<string, Array<() => void>>} */
const sectionWaiters = {};
/** @type {Record<string, Promise<void>>} */
const sectionPending = {};
/** @type {Record<string, Promise<void>>} */
const sectionPrefetch = {};
const loadMgmtShell = () => import('virtual:mgmt-shell');
let pending = null;
let shellPrefetch = null;

export function isManagementDomReady() {
  return !!document.getElementById('management-modal-overlay');
}

const LAZY_MAP = {
  ai: 'ai',
  kib: 'ai',
  appearance: 'wallpaper',
  wallpaper: 'wallpaper',
  'settings/you/look': 'wallpaper',
  'you/look': 'wallpaper',
  'mgmt-pane-theme': 'wallpaper',
  'mgmt-pane-wallpaper': 'wallpaper',
  'mgmt-pane-widgets': 'wallpaper',
  'mgmt-pane-glass': 'wallpaper',
  'mgmt-pane-dock': 'wallpaper',
  'mgmt-pane-screensaver': 'wallpaper',
  'mgmt-sec-theme': 'wallpaper',
  'mgmt-sec-glass': 'wallpaper',
  'mgmt-sec-dock': 'wallpaper',
  'mgmt-sec-screensaver': 'wallpaper',
  power: 'ups',
  ups: 'ups',
  away: 'away',
  sharing: 'away',
  network: 'network',
  ports: 'network',
  performance: 'activity',
  events: 'activity',
  system: 'system',
  shares: 'shares',
  folders: 'shares',
  'mgmt-pane-storage-shares': 'shares',
  'mgmt-pane-network-wireguard': 'away',
  'mgmt-pane-network': 'network',
  'mgmt-pane-events': 'activity',
  'mgmt-pane-metrics': 'activity',
};

export function isLazyManagementSection(sectionId) {
  return Boolean(sectionId && SECTION_LOADERS.has(sectionId));
}

export function resolveLazySectionId(id) {
  if (!id || typeof id !== 'string') return null;
  if (SECTION_LOADERS.has(id)) return id;
  if (LAZY_MAP[id]) return `mgmt-sec-${LAZY_MAP[id]}`;
  if (id.startsWith('mgmt-pane-ai-')) return 'mgmt-sec-ai';
  if (id.startsWith('mgmt-pane-sys-')) return 'mgmt-sec-system';
  return null;
}

/** Read-only chunk warmup for Mission Control: no DOM insertion, translations, waiters, or events. */
export function prefetchManagementShell() {
  if (isManagementDomReady()) return Promise.resolve();
  if (!shellPrefetch) {
    shellPrefetch = Promise.all([loadMgmtShell(), loadTexts('settings')])
      .then(() => undefined)
      .catch(() => {
        shellPrefetch = null;
      });
  }
  return shellPrefetch;
}

/** Read-only chunk warmup for a lazy Management section: no DOM insertion, waiters, or events. */
export function prefetchManagementSection(sectionId) {
  const sec = resolveLazySectionId(sectionId);
  const loadSection = sec ? SECTION_LOADERS.get(sec) : null;
  if (!sec || typeof loadSection !== 'function' || isManagementSectionReady(sec)) return Promise.resolve();
  if (!sectionPrefetch[sec]) {
    sectionPrefetch[sec] = Promise.resolve()
      .then(() => loadSection())
      .then(() => undefined)
      .catch(() => {
        delete sectionPrefetch[sec];
      });
  }
  return sectionPrefetch[sec];
}

export function isManagementSectionReady(sectionId) {
  if (!sectionId) return isManagementDomReady();
  const el = document.getElementById(sectionId);
  if (el) return !el.hasAttribute('data-lazy-section');
  return isManagementDomReady();
}

function drainSectionWaiters(sectionId) {
  const list = sectionWaiters[sectionId];
  if (!list || !list.length) return;
  for (const fn of list.splice(0)) {
    try {
      fn();
    } catch (err) {
      console.error('Mission Control section setup failed (%s):', sectionId, err);
    }
  }
}

/**
 * Runs fn once Mission Control's markup (and optional lazy section) is in the page.
 * Keeps single-arg compatibility for tests mocking onManagementDom: (fn) => fn().
 * @param {() => void} fn
 * @param {string} [sectionId]
 */
export function onManagementDom(fn, sectionId = '') {
  if (sectionId && isLazyManagementSection(sectionId)) {
    if (isManagementSectionReady(sectionId)) {
      fn();
      return;
    }
    (sectionWaiters[sectionId] ||= []).push(fn);
    return;
  }
  if (isManagementDomReady()) fn();
  else waiters.push(fn);
}

/** Hydrates a lazy Management section chunk once and runs its deferred initializers. */
export function ensureManagementSection(sectionId) {
  const loadSection = typeof sectionId === 'string' ? SECTION_LOADERS.get(sectionId) : null;
  if (!sectionId || typeof loadSection !== 'function') return ensureManagementDom();
  if (isManagementSectionReady(sectionId)) {
    drainSectionWaiters(sectionId);
    return Promise.resolve();
  }
  if (!sectionPending[sectionId]) {
    sectionPending[sectionId] = Promise.all([
      ensureManagementDom(),
      isManagementSectionReady(sectionId) ? Promise.resolve(null) : loadSection(),
      ...needsOf(sectionId),
    ])
      .then(([, mod]) => {
        const markup = mod?.default;
        const placeholder = document.getElementById(sectionId);
        if (markup && placeholder && placeholder.hasAttribute('data-lazy-section')) {
          placeholder.outerHTML = markup;
        }
        const el = document.getElementById(sectionId);
        applyTranslations(el || document);
        drainSectionWaiters(sectionId);
        KibotoEventBus.emit('dom:management-section-ready', { id: sectionId, el });
      })
      .catch((err) => {
        delete sectionPending[sectionId];
        throw err;
      });
  }
  return sectionPending[sectionId];
}

export function ensureManagementDom(sectionId = '') {
  if (sectionId && isLazyManagementSection(sectionId)) return ensureManagementSection(sectionId);
  if (isManagementDomReady()) return Promise.resolve();
  if (!pending) {
    // the Settings window's words come first, so its markup is translated as it goes in (langsplit-a)
    const parts = [loadMgmtShell(), ensureDrawerDom(), loadTexts('settings')];
    pending = Promise.all(parts).then(([{ default: markup }]) => {
      if (!isManagementDomReady()) {
        const slot = document.getElementById('management-window-slot');
        // The shell is Mission Control's window and about 17 dialogs beside it (HTTPS guide, create
        // pool or share, backup job, WireGuard QR …): every one of them is translated, not only the
        // window, or they stay English until the language is changed.
        const tpl = document.createElement('template');
        tpl.innerHTML = markup;
        const added = [...tpl.content.children];
        if (slot) slot.before(tpl.content);
        else document.body.append(tpl.content);
        slot?.remove();
        for (const el of added) applyTranslations(el);
      } else {
        applyTranslations(document.getElementById('management-modal-overlay') || document);
      }
      for (const fn of waiters.splice(0)) {
        try {
          fn();
        } catch (err) {
          console.error('Mission Control setup failed:', err);
        }
      }
      for (const secId of Object.keys(sectionWaiters)) {
        if (isManagementSectionReady(secId)) drainSectionWaiters(secId);
      }
      KibotoEventBus.emit('dom:management-ready');
    });
  }
  return pending;
}
