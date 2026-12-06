// One definition of each kind of screen (UX-15). Code asks these; CSS uses the same numbers.
//
// compact: windows fill the screen and are not dragged (a narrow window, the phone shell, or
//   the "mobile mode" someone chose in the dock). CSS: @media (max-width: 768px).
// phone: the phone shell with its launcher and tabs. CSS: body.phone-shell.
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

const body = () => (typeof document !== 'undefined' ? document.body : null);
const matches = (query) => typeof window !== 'undefined' && Boolean(window.matchMedia?.(query).matches);

export function isCompact() {
  const b = body();
  if (b && (b.classList.contains('mobile-mode') || b.classList.contains('phone-shell'))) return true;
  return typeof window !== 'undefined' && window.innerWidth <= COMPACT_MAX;
}

export function isPhone() {
  return matches(PHONE_QUERY);
}

export function isTouch() {
  return matches(TOUCH_QUERY);
}

export const RESPONSIVE_QUERY = '(max-width: 1024px), (pointer: coarse)';
let _responsiveCssPromise = null;
let _responsiveWatchInstalled = false;

/** Load mobile/tablet/touch stylesheets once when a narrow viewport, touch pointer, or mobile mode is active.
 *  Resolves true once they are in, false when they could not be loaded (the next call tries again). */
export function ensureResponsiveStyles() {
  if (_responsiveCssPromise) return _responsiveCssPromise;
  _responsiveCssPromise = import('./styles/responsive-lazy.css').then(
    () => true,
    () => {
      _responsiveCssPromise = null;
      return false;
    }
  );
  return _responsiveCssPromise;
}

/** Watch viewport & pointer changes so desktop loads zero mobile CSS while resize/touch loads it immediately. */
export function initResponsiveStyles() {
  const b = body();
  const needsNow =
    matches(RESPONSIVE_QUERY) ||
    (typeof window !== 'undefined' && window.innerWidth <= TABLET_MAX) ||
    Boolean(b && (b.classList.contains('mobile-mode') || b.classList.contains('phone-shell')));
  if (needsNow) {
    ensureResponsiveStyles();
  }
  if (_responsiveWatchInstalled || typeof window === 'undefined' || !window.matchMedia) return;
  _responsiveWatchInstalled = true;
  const mq = window.matchMedia(RESPONSIVE_QUERY);
  const onChange = (ev) => {
    if (ev.matches) ensureResponsiveStyles();
  };
  if (typeof mq.addEventListener === 'function') mq.addEventListener('change', onChange);
  else if (typeof mq.addListener === 'function') mq.addListener(onChange);
}
