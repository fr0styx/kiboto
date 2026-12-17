// The top bar's "stacked view" button (mobile mode): windows fill the screen one at a time.
//
// It only helps where device.js's RESPONSIVE_QUERY matches (a tablet width or a finger as the
// pointer); on a wide screen with a mouse the button is hidden, a stored choice is ignored and
// cleared, and a window that grows past tablet width leaves the stacked view. The stacked
// layout lives in the responsive stylesheets, which a desktop never loads up front: turning the
// view on loads them first, so the screen is never left without its layout.
import { t } from '../../i18n.js';
import {
  COMPACT_MAX,
  RESPONSIVE_QUERY,
  SHORT_TOUCH_QUERY,
  TABLET_MAX,
  ensureResponsiveStyles,
  ensureStackedModeStyles,
  isPhone,
  isShortTouch,
} from '../../device.js';

export const STACKED_STORE = 'kiboto_mobile_mode';

/** True on a tablet-width window or a touch screen, where a stacked view helps. */
export function stackedViewHelps() {
  if (typeof window === 'undefined') return false;
  if (typeof window.matchMedia === 'function') return Boolean(window.matchMedia(RESPONSIVE_QUERY).matches);
  return window.innerWidth <= TABLET_MAX;
}

function readStore() {
  try {
    return localStorage.getItem(STACKED_STORE);
  } catch {
    return null;
  }
}

function writeStore(value) {
  try {
    if (value === null) localStorage.removeItem(STACKED_STORE);
    else localStorage.setItem(STACKED_STORE, value);
  } catch {}
}

/** Whether the page starts in the stacked view; a stored '1' counts only where the view helps. */
export function stackedViewAtStart() {
  let stored = readStore();
  if (stored === '1' && !stackedViewHelps()) {
    writeStore(null);
    stored = null;
  }
  // a phone opened on its side starts stacked too, as it does upright (OS10-UI-4)
  return stored === '1' || (stored === null && (window.innerWidth <= COMPACT_MAX || isPhone()));
}

/**
 * Wire the button. `onEnter` clears the windows' desktop bounds; `onLeave` puts them back.
 * Returns whether the stacked view is on at start.
 */
export function initStackedViewToggle({ onEnter = () => {}, onLeave = () => {} } = {}) {
  const btn = document.getElementById('mobile-view-toggle-btn');
  const setTitle = (on) => {
    if (!btn) return;
    btn.title = on
      ? t('dock.stacked_on', 'Stacked view: click for desktop windows')
      : t('dock.stacked_off', 'Switch to the stacked view');
  };
  const apply = (on) => {
    document.body.classList.toggle('mobile-mode', on);
    btn?.classList.toggle('active', on);
    btn?.setAttribute('aria-pressed', String(on)); // a toggle says whether it is on (OS10-UI-17e)
    if (on) onEnter();
    else onLeave();
    window.refreshDesktopIconPositions?.();
  };
  const showButton = () => {
    if (btn) btn.hidden = !stackedViewHelps();
  };

  const needsStackedCss = () => window.innerWidth > COMPACT_MAX || isShortTouch();
  const loadStackedCss = () => (needsStackedCss() ? ensureStackedModeStyles() : Promise.resolve(true));

  const startOn = stackedViewAtStart();
  if (startOn) {
    ensureResponsiveStyles();
    if (needsStackedCss()) ensureStackedModeStyles();
    document.body.classList.add('mobile-mode');
    btn?.classList.add('active');
  }
  btn?.setAttribute('aria-pressed', String(startOn));
  showButton();

  btn?.addEventListener('click', async () => {
    if (document.body.classList.contains('mobile-mode')) {
      writeStore('0');
      setTitle(false);
      apply(false);
      return;
    }
    // the stacked layout must be in place before the class turns it on
    if ((await ensureResponsiveStyles()) === false) return;
    if ((await loadStackedCss()) === false) return;
    writeStore('1');
    setTitle(true);
    apply(true);
  });

  const mq = typeof window.matchMedia === 'function' ? window.matchMedia(RESPONSIVE_QUERY) : null;
  const wideMq =
    typeof window.matchMedia === 'function' ? window.matchMedia(`(min-width: ${COMPACT_MAX + 1}px)`) : null;
  const shortMq = typeof window.matchMedia === 'function' ? window.matchMedia(SHORT_TOUCH_QUERY) : null;
  const syncStackedCss = () => {
    if (document.body.classList.contains('mobile-mode') && needsStackedCss()) {
      ensureStackedModeStyles();
    }
  };
  const onChange = () => {
    showButton();
    // grown past tablet width with a mouse: no button to leave by, so leave now
    if (!stackedViewHelps() && document.body.classList.contains('mobile-mode')) {
      writeStore(null);
      setTitle(false);
      apply(false);
    } else {
      syncStackedCss();
    }
  };
  const watchMq = (query, handler) => {
    if (query && typeof query.addEventListener === 'function') query.addEventListener('change', handler);
    else if (query && typeof query.addListener === 'function') query.addListener(handler);
  };
  watchMq(mq, onChange);
  watchMq(wideMq, syncStackedCss);
  watchMq(shortMq, syncStackedCss);
  return startOn;
}
