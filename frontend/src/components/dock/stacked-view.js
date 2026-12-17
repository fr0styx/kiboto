// The top bar's "stacked view" button (mobile mode): windows fill the screen one at a time.
//
// It only helps where device.js's RESPONSIVE_QUERY matches (a tablet width or a finger as the
// pointer); on a wide screen with a mouse the button is hidden, a stored choice is ignored and
// cleared, and a window that grows past tablet width leaves the stacked view. Portrait phones
// (<= 600 px, data-shell="phone") are owned exclusively by phone-shell.js and never activate
// body.mobile-mode, preventing desktop/stacked/phone rule collisions.
import { t } from '../../i18n.js';
import {
  COMPACT_MAX,
  PHONE_MAX,
  PHONE_QUERY,
  RESPONSIVE_QUERY,
  SHORT_TOUCH_QUERY,
  TABLET_MAX,
  ensureResponsiveStyles,
  ensureStackedModeStyles,
  isPhone,
  isShortTouch,
} from '../../device.js';

export const STACKED_STORE = 'kiboto_mobile_mode';

/** True on portrait phones (<= 600 px) where phone-shell.js owns layout exclusively. */
export function isPortraitPhone() {
  if (typeof window === 'undefined') return false;
  if (typeof window.matchMedia === 'function') {
    const mq = window.matchMedia(PHONE_QUERY);
    if (mq && typeof mq.matches === 'boolean') return mq.matches;
  }
  return window.innerWidth <= PHONE_MAX;
}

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
  if (isPortraitPhone()) return false;
  let stored = readStore();
  if (stored === '1' && !stackedViewHelps()) {
    writeStore(null);
    stored = null;
  }
  // compact tablets (601-768 px) and landscape phones start stacked automatically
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
    const next = Boolean(on) && !isPortraitPhone();
    document.body.classList.toggle('mobile-mode', next);
    btn?.classList.toggle('active', next);
    btn?.setAttribute('aria-pressed', String(next)); // a toggle says whether it is on (OS10-UI-17e)
    if (next) onEnter();
    else onLeave();
    window.refreshDesktopIconPositions?.();
  };
  const showButton = () => {
    if (btn) btn.hidden = !stackedViewHelps() || isPortraitPhone();
  };

  const needsStackedCss = () => window.innerWidth > COMPACT_MAX || isShortTouch();
  const loadStackedCss = () => (needsStackedCss() ? ensureStackedModeStyles() : Promise.resolve(true));

  const startOn = stackedViewAtStart();
  if (startOn) {
    ensureResponsiveStyles();
    if (needsStackedCss()) ensureStackedModeStyles();
    document.body.classList.add('mobile-mode');
    btn?.classList.add('active');
  } else if (isPortraitPhone()) {
    document.body.classList.remove('mobile-mode');
    btn?.classList.remove('active');
  }
  btn?.setAttribute('aria-pressed', String(startOn));
  showButton();

  btn?.addEventListener('click', async () => {
    if (isPortraitPhone()) return;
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
  const phoneMq = typeof window.matchMedia === 'function' ? window.matchMedia(PHONE_QUERY) : null;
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
    if (isPortraitPhone()) {
      if (document.body.classList.contains('mobile-mode')) {
        setTitle(false);
        apply(false);
      }
      return;
    }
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
  watchMq(phoneMq, onChange);
  watchMq(wideMq, syncStackedCss);
  watchMq(shortMq, syncStackedCss);
  return startOn;
}
