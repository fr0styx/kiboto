/**
 * Kiboto - the one search's start-up: Ctrl/Cmd+K opens the Start menu with its search focused, and
 * Spotlight's index (Settings pages, actions, typed commands) loads lazily when first searched or opened.
 */
import { setSearchIndex, toggleStart } from './start/start-button.js';

let _spotlightMod = null;
let _spotlightLoading = null;
let _keyBound = false;

function loadSpotlight() {
  if (_spotlightMod) return Promise.resolve(_spotlightMod);
  _spotlightLoading ||= import('./spotlight.js').then(
    (m) => {
      _spotlightMod = m;
      m.initSpotlight();
      return m;
    },
    (err) => {
      _spotlightLoading = null;
      throw err;
    }
  );
  return _spotlightLoading;
}

const lazySpotlightIndex = {
  matches: (q, match) => (_spotlightMod ? _spotlightMod.spotlightIndex.matches(q, match) : []),
  isCommand: (q) => (_spotlightMod ? _spotlightMod.spotlightIndex.isCommand(q) : /^[>?]/.test(String(q || '').trim())),
  load: () => loadSpotlight().then((m) => m.spotlightIndex.load()),
};

export function openCommandPalette(initialQuery = '') {
  return loadSpotlight()
    .then((m) => m.openSpotlight(initialQuery))
    .catch(() => {});
}

export function initCommandPalette() {
  if (typeof window !== 'undefined') {
    /** @type {any} */ (window).openSpotlight = openCommandPalette;
  }
  if (!_spotlightMod) {
    setSearchIndex(lazySpotlightIndex);
  }
  if (_keyBound || typeof window === 'undefined') return;
  _keyBound = true;
  /** @type {any} */ (window).__kbSpotlightKeyBound = true;
  window.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      // Remote desktop's keyboard takes the key for the machine without stopping it (OS9-UI-20)
      const target = /** @type {Element | null} */ (e.target instanceof Element ? e.target : null);
      if (e.defaultPrevented || target?.closest('.vm-rdp-screen')) return;
      e.preventDefault();
      loadSpotlight().catch(() => {});
      toggleStart({ search: true, opener: document.activeElement });
    }
  });
}

export { openCommandPalette as openSpotlight, initCommandPalette as initSpotlight };
