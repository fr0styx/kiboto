// One definition of each kind of screen (UX-15). Code asks these; CSS uses the same numbers.
//
// compact: windows fill the screen and are not dragged (a narrow window, the phone shell, or
//   the "mobile mode" someone chose in the dock). CSS: @media (max-width: 768px).
// phone: the phone shell with its launcher and tabs. CSS: body.phone-shell. A narrow screen, or a
//   phone turned sideways: a finger as the pointer on a short screen (OS10-UI-4).
// touch: the main pointer is a finger, at any width; controls get touch-sized targets
//   (styles/61-touch.css). A portrait tablet is not compact, but it is touch.

// The three widths every layout uses (UX-37): phone up to 600 px, compact up to 768, tablet up to
// 1024; frontend/src/__tests__/b16_phone.test.js keeps the CSS on these.
export const PHONE_MAX = 600;
export const COMPACT_MAX = 768;
export const TABLET_MAX = 1024;
export const BREAKPOINTS = [PHONE_MAX, COMPACT_MAX, TABLET_MAX];
export const PHONE_QUERY = '(max-width: 600px)';
export const COMPACT_QUERY = '(max-width: 768px)';
export const TOUCH_QUERY = '(pointer: coarse)';
// A phone on its side is 844-932 px wide but under 500 px tall; a tablet or a touch laptop is taller
// than that either way round, so it keeps the desktop.
export const PHONE_MAX_HEIGHT = 500;
export const SHORT_TOUCH_QUERY = `(pointer: coarse) and (max-height: ${PHONE_MAX_HEIGHT}px)`;

const body = () => (typeof document !== 'undefined' ? document.body : null);
const matches = (query) => typeof window !== 'undefined' && Boolean(window.matchMedia?.(query).matches);

export function isCompact() {
  const b = body();
  if (b && (b.classList.contains('mobile-mode') || b.classList.contains('phone-shell'))) return true;
  return typeof window !== 'undefined' && window.innerWidth <= COMPACT_MAX;
}

/** The device's own short side is a phone's. A tablet whose on-screen keyboard leaves a short page
 *  still has a tall screen, so typing on it never turns the desktop into the phone shell. */
function phoneSizedScreen() {
  const s = typeof window !== 'undefined' ? window.screen : null;
  if (!s || !s.width || !s.height) return true; // nothing to go on: the page's own height decides
  return Math.min(s.width, s.height) <= PHONE_MAX_HEIGHT;
}

/** A phone turned sideways: touch, a short page and a phone-sized screen. */
export function isShortTouch() {
  return matches(SHORT_TOUCH_QUERY) && phoneSizedScreen();
}

/** The phone shell's screens: narrow, or a phone on its side (the shell stays as it turns). */
export function isPhone() {
  return matches(PHONE_QUERY) || isShortTouch();
}

export function isTouch() {
  return matches(TOUCH_QUERY);
}

export const RESPONSIVE_QUERY = '(max-width: 1024px), (pointer: coarse)';
export const TABLET_QUERY = `(min-width: ${COMPACT_MAX + 1}px) and (max-width: ${TABLET_MAX}px)`;
export const TABLET_SHELL_QUERY = `(max-width: ${TABLET_MAX}px)`;
let _responsiveCssPromise = null;
let _tabletCssPromise = null;
let _stackedModeCssPromise = null;
let _responsiveWatchInstalled = false;

/** A tablet viewport (769-1024 px) that is not a phone turned sideways. */
export function isTablet() {
  return matches(TABLET_QUERY) && !isShortTouch();
}

/** Unified shell classification matching index.html pre-boot: phone, tablet (601-1024px), or desktop. */
export function shellKind() {
  if (isPhone()) return 'phone';
  if (matches(TABLET_SHELL_QUERY)) return 'tablet';
  return 'desktop';
}

/** Load mobile/touch stylesheets once when a narrow viewport, touch pointer, or mobile mode is active.
 *  Resolves true once they are in, false when they could not be loaded (the next call tries again). */
export function ensureResponsiveStyles() {
  if (isPhone() || isTouch()) {
    import('./virtual-keyboard.js').then((m) => m.initVirtualKeyboard()).catch(() => {});
  }
  if (_responsiveCssPromise) return _responsiveCssPromise;
  if (
    typeof document !== 'undefined' &&
    document.head?.querySelector('link[rel="stylesheet"][href*="responsive-lazy-"]')
  ) {
    _responsiveCssPromise = Promise.resolve(true);
    return _responsiveCssPromise;
  }
  _responsiveCssPromise = import('./styles/responsive-lazy.css').then(
    () => true,
    () => {
      _responsiveCssPromise = null;
      return false;
    }
  );
  return _responsiveCssPromise;
}

/** Load tablet-only (769-1024 px) overrides so phones never download or parse them. */
export function ensureTabletStyles() {
  if (_tabletCssPromise) return _tabletCssPromise;
  _tabletCssPromise = import('./styles/tablet-lazy.css').then(
    () => true,
    () => {
      _tabletCssPromise = null;
      return false;
    }
  );
  return _tabletCssPromise;
}

/** Load body.mobile-mode stacked overrides for >768px viewports & landscape phones. */
export function ensureStackedModeStyles() {
  if (_stackedModeCssPromise) return _stackedModeCssPromise;
  _stackedModeCssPromise = import('./styles/stacked-mode-lazy.css').then(
    () => true,
    () => {
      _stackedModeCssPromise = null;
      return false;
    }
  );
  return _stackedModeCssPromise;
}

/** Watch viewport & pointer changes so desktop loads zero mobile CSS and phones load zero tablet CSS. */
export function syncShellDataset() {
  if (typeof document === 'undefined' || !document.documentElement) return;
  const kind = shellKind();
  if (document.documentElement.dataset.shell !== kind) document.documentElement.dataset.shell = kind;
  const phoneVp = isPhone();
  if (document.documentElement.classList.contains('phone-preboot') !== phoneVp) {
    document.documentElement.classList.toggle('phone-preboot', phoneVp);
  }
}

export function initResponsiveStyles() {
  syncShellDataset();
  const b = body();
  const needsNow =
    matches(RESPONSIVE_QUERY) ||
    (typeof window !== 'undefined' && window.innerWidth <= TABLET_MAX) ||
    Boolean(b && (b.classList.contains('mobile-mode') || b.classList.contains('phone-shell')));
  if (needsNow) {
    ensureResponsiveStyles();
  }
  const needsTablet =
    isTablet() ||
    (typeof window !== 'undefined' &&
      window.innerWidth > COMPACT_MAX &&
      window.innerWidth <= TABLET_MAX &&
      !isShortTouch());
  if (needsTablet) {
    ensureTabletStyles();
  }
  if (_responsiveWatchInstalled || typeof window === 'undefined' || !window.matchMedia) return;
  _responsiveWatchInstalled = true;
  const mq = window.matchMedia(RESPONSIVE_QUERY);
  const onChange = (ev) => {
    if (ev.matches) ensureResponsiveStyles();
  };
  if (typeof mq.addEventListener === 'function') mq.addEventListener('change', onChange);
  else if (typeof mq.addListener === 'function') mq.addListener(onChange);
  const tq = window.matchMedia(TABLET_QUERY);
  const onTabletChange = (ev) => {
    if (ev.matches && !isShortTouch()) ensureTabletStyles();
  };
  if (typeof tq.addEventListener === 'function') tq.addEventListener('change', onTabletChange);
  else if (typeof tq.addListener === 'function') tq.addListener(onTabletChange);
  for (const q of [PHONE_QUERY, SHORT_TOUCH_QUERY, TABLET_SHELL_QUERY]) {
    const lq = window.matchMedia(q);
    if (typeof lq.addEventListener === 'function') lq.addEventListener('change', syncShellDataset);
    else if (typeof lq.addListener === 'function') lq.addListener(syncShellDataset);
  }
}

let _phoneShellInit = null;
let _phoneShellWanted = false;
let _phoneShellStarted = false;

/** Register phone-shell's initializer when the render-blocking phone script evaluates. */
export function registerPhoneShell(initFn) {
  _phoneShellInit = initFn;
  if (_phoneShellWanted && !_phoneShellStarted) {
    _phoneShellStarted = true;
    initFn();
  }
}

/** Run phone-shell immediately if already loaded, or arm it to run synchronously as soon as it lands. */
export function requestPhoneShell() {
  if (_phoneShellStarted) return true;
  if (_phoneShellInit) {
    _phoneShellStarted = true;
    _phoneShellInit();
    return true;
  }
  _phoneShellWanted = true;
  return false;
}
