import { isCompact } from './device.js';
/**
 * Keyboard focus for desktop windows (FE-11).
 *
 * - Opening or restoring a window moves focus into it; minimizing or closing it returns
 *   focus to whatever had it before (or the dock).
 * - Esc closes the top window, unless focus is in a text field, a terminal or a VM
 *   console (those need Esc themselves), a dialog is open, or something else on the page
 *   used the key (a menu or picker closed, focus moved).
 * - Alt+` cycles through open windows.
 */
const FOCUSABLE =
  '[autofocus], input:not([type="hidden"]):not([disabled]), select:not([disabled]), textarea:not([disabled]), ' +
  'button:not([disabled]), a[href], area[href], [tabindex]:not([tabindex="-1"])';
const KEEP_ESCAPE = '.xterm, canvas, .vm-console-window, #vm-console-window, [data-keep-escape]';
// a real <dialog> closes itself on Esc, but only after the key went round: it has to count as open here
const DIALOGS = '#confirm-toast-modal, .prompt-toast-modal, [role="dialog"][aria-modal="true"], dialog[open]';

const _openers = new WeakMap();

function visible(el) {
  if (!el || !el.isConnected) return false;
  if (
    el.classList.contains('window-minimized') ||
    el.classList.contains('window-minimizing') ||
    el.classList.contains('window-closing')
  )
    return false;
  const st = typeof getComputedStyle === 'function' ? getComputedStyle(el) : null;
  return !(st && (st.display === 'none' || st.visibility === 'hidden'));
}

/**
 * Whether a dialog is on screen: also false when an ancestor hides it (a dialog kept inside a
 * hidden overlay used to switch Escape off for the whole page).
 */
function shown(el) {
  if (!visible(el)) return false;
  if (typeof el.checkVisibility === 'function') return el.checkVisibility({ visibilityProperty: true });
  for (let up = el.parentElement; up; up = up.parentElement) {
    const st = getComputedStyle(up);
    if (st.display === 'none' || st.visibility === 'hidden') return false;
  }
  return true;
}

const WINDOWS =
  '.os-window, .smart-modal-window, .file-manager-window, .mgmt-app-window, .chassis-front-panel, #container-inspector-window, #stack-inspector-window, #app-deploy-modal-window, #cloud-remote-window';
// panels that stack with the desktop windows without being dock windows; each closes itself on Esc
// when it is on top (the notification centre: dock/shortcuts.js; Start: start/start-panel.js)
const FLOATING = '#notif-center-panel, #kb-start';

/** The z-index an element is drawn at: its own, else that of the nearest ancestor that sets one. */
function stackZ(el) {
  for (let n = el; n && n !== document.body && n !== document.documentElement; n = n.parentElement) {
    const z = getComputedStyle(n).zIndex;
    if (z && z !== 'auto') return parseInt(z, 10) || 0;
  }
  return 0;
}

/**
 * Whether a panel is on screen above every open desktop window. The notification centre stacks
 * with the windows but is not one of the dock's: Esc is the window's when a window is above it, and
 * the panel's when it is above them all.
 */
export function aboveWindows(el) {
  if (!el || !shown(el)) return false;
  const z = stackZ(el);
  return Array.from(document.querySelectorAll(WINDOWS)).every(
    (w) => w === el || w.contains(el) || el.contains(w) || !shown(w) || stackZ(w) < z
  );
}

/** Changes that mean a handler used the Escape key: something opened, closed, hid or showed. */
const ESC_WATCH = ['class', 'style', 'hidden', 'open', 'aria-hidden', 'aria-expanded'];

/** Whether anything on the page reacted to this Escape: a change in the page or focus moved. */
export function escapeUsed(watch, focusBefore) {
  const changes = watch ? watch.takeRecords() : [];
  if (watch) watch.disconnect();
  return changes.length > 0 || document.activeElement !== focusBefore;
}

function winOf(entry) {
  const el = entry && entry.el;
  if (!el) return null;
  return el.matches(WINDOWS) ? el : el.querySelector(WINDOWS) || el;
}

const TITLES = '.os-window-title, .smart-modal-title, .mgmt-window-title, [data-window-title]';

/**
 * UX-7: a desktop window is a region named by its title, and the title is a level-2 heading,
 * so screen readers can list and jump between open windows.
 */
export function labelWindow(win) {
  if (!win || win.dataset.windowLabelled === '1') return;
  const title = win.querySelector(TITLES);
  if (!win.getAttribute('role')) win.setAttribute('role', 'region');
  if (title) {
    if (!title.id) title.id = `${win.id || 'win'}-title-${Math.random().toString(36).slice(2, 7)}`;
    if (!win.getAttribute('aria-labelledby') && !win.getAttribute('aria-label'))
      win.setAttribute('aria-labelledby', title.id);
    if (!/^H[1-6]$/.test(title.tagName) && !title.getAttribute('role')) {
      title.setAttribute('role', 'heading');
      title.setAttribute('aria-level', '2');
    }
  }
  win.dataset.windowLabelled = '1';
}

/**
 * A window title the bar cut short ("…") shows in full on hover: the pointer over a title (or a part
 * of it) that does not fit gets a title attribute with the whole text. A title the window set itself
 * stays as it is.
 */
export function tipLongTitle(e) {
  const el = e?.target instanceof Element ? e.target.closest(`:is(${TITLES}) > span, ${TITLES}`) : null;
  if (!el || (el.hasAttribute('title') && !el.hasAttribute('data-auto-tip'))) return;
  if (el.scrollWidth > el.clientWidth + 1) {
    el.setAttribute('title', (el.textContent || '').replace(/\s+/g, ' ').trim());
    el.setAttribute('data-auto-tip', '');
  } else if (el.hasAttribute('data-auto-tip')) {
    el.removeAttribute('title');
    el.removeAttribute('data-auto-tip');
  }
}

/** A desktop window with no place of its own opens centred below the top bar, not under it. */
export function placeIfUnplaced(win) {
  if (
    !win ||
    !win.classList ||
    !win.classList.contains('os-window') ||
    win.dataset?.snapped ||
    win.classList.contains('maximized') ||
    win.classList.contains('is-maximized')
  )
    return;
  if (isCompact() || !visible(win)) return;
  if (win.style.top && win.style.left) return;
  const st = typeof getComputedStyle === 'function' ? getComputedStyle(win) : null;
  const r = win.getBoundingClientRect();
  // Bail only if genuinely positioned (fixed/absolute), rendered non-zero, and clear of the top bar & left edge
  const isPositioned = Boolean(st && (st.position === 'fixed' || st.position === 'absolute'));
  if (isPositioned && r.width > 0 && r.height > 0 && r.top >= 52 && r.left >= 0) return;
  const styleW = parseFloat(win.style.width) || (st ? parseFloat(st.width) : 0) || 0;
  const styleH = parseFloat(win.style.height) || (st ? parseFloat(st.height) : 0) || 0;
  const w = r.width > 0 ? r.width : win.offsetWidth || styleW;
  const h = r.height > 0 ? r.height : win.offsetHeight || styleH;
  if (w <= 0 || h <= 0) return; // hidden / unmeasured 0x0: never stamp bogus fallback geometry
  win.style.position = 'fixed';
  win.style.left = `${Math.max(24, Math.round((window.innerWidth - w) / 2))}px`;
  win.style.top = `${Math.max(56, Math.round((window.innerHeight - h) / 2) - 20)}px`;
}

export function focusWindow(win) {
  if (!win) return;
  const active = document.activeElement;
  if (active && active !== document.body && !win.contains(active)) _openers.set(win, active);
  if (document.body?.classList?.contains('phone-shell')) {
    if (!win.hasAttribute('tabindex')) win.setAttribute('tabindex', '-1');
    win.focus({ preventScroll: true });
    return;
  }
  const body = win.querySelector('.os-window-body, .modal-body, .fm-body') || win;
  // a window may name its own first stop (Photos: the view shown, not its search box)
  const first = body.querySelector('[data-focus-first]');
  const target = [first, ...body.querySelectorAll(FOCUSABLE)].find(
    (el) => el && visible(el) && !el.closest('.os-window-header')
  );
  if (target) {
    target.focus({ preventScroll: true });
    keepFocusThroughFirstRender(win, target);
  } else {
    if (!win.hasAttribute('tabindex')) win.setAttribute('tabindex', '-1');
    win.focus({ preventScroll: true });
  }
}

const REFOCUS_CHECKS_MS = [150, 400, 900, 1600];
/** @type {WeakMap<HTMLElement, number>} how often a window got its focus back; at most 3 */
const _refocused = new WeakMap();

/**
 * A window that draws its content after it opens (File Explorer's Home, for one) can remove the
 * element that just got focus, and focus then falls to the page. For a short while after opening,
 * put focus back inside the window when that happens; never when the person has moved it elsewhere.
 * @param {HTMLElement} win
 * @param {HTMLElement} target
 */
function keepFocusThroughFirstRender(win, target, tries = 0) {
  if (tries >= REFOCUS_CHECKS_MS.length) return;
  const wait = REFOCUS_CHECKS_MS[tries] - (tries ? REFOCUS_CHECKS_MS[tries - 1] : 0);
  setTimeout(() => {
    const active = document.activeElement;
    const lost = (!active || active === document.body) && !target.isConnected;
    if (lost && win.isConnected && visible(win)) {
      const n = _refocused.get(win) || 0;
      if (n < 3) {
        _refocused.set(win, n + 1);
        focusWindow(win);
      }
      return;
    }
    if (active && active !== document.body && active !== target) return; // focus moved on: leave it
    keepFocusThroughFirstRender(win, target, tries + 1);
  }, wait);
}

export function returnFocus(win, dock = null) {
  if (!win) return;
  const active = document.activeElement;
  if (active && active !== document.body && !win.contains(active)) return; // focus already moved on
  const opener = _openers.get(win);
  _openers.delete(win);
  if (opener && opener.isConnected && visible(opener)) {
    opener.focus({ preventScroll: true });
    return;
  }
  // Like a desktop: the window now on top gets focus; the dock only when none is left
  const nextId = dock ? topWindowId(dock) : null;
  const next = nextId ? winOf(dock.windows[nextId]) : null;
  if (next && next !== win) {
    focusWindow(next);
    return;
  }
  const fallback = document.querySelector('#os-dock-container button, #os-dock-container [tabindex="0"]');
  if (fallback) fallback.focus({ preventScroll: true, focusVisible: false });
}

function topWindowId(dock) {
  let best = null;
  let bestZ = -Infinity;
  for (const [id, entry] of Object.entries(dock.windows || {})) {
    if (entry.minimized || entry.closed) continue;
    const win = winOf(entry);
    if (!visible(win)) continue;
    const z = parseInt(getComputedStyle(win).zIndex, 10) || 0;
    if (z >= bestZ) {
      best = id;
      bestZ = z;
    }
  }
  return best;
}

/**
 * While a refresh brings the windows back, focus goes to the window that had it, not to each one
 * as it comes (File Explorer, back first under Settings, took focus and its glow for a moment).
 */
function otherThanRestoredFocus(dock, id) {
  const ws = dock?.windowSession;
  if (ws?.phase !== 'HYDRATING') return false;
  const ses = ws.readTabSession?.();
  const canon = (x) => (typeof ws.canonicalWindowId === 'function' ? ws.canonicalWindowId(x) : x);
  const cid = canon(id);
  // a window the address opens (not one brought back) takes focus as it always did
  return Boolean(ses?.focusedId && ses.windows?.[cid]) && cid !== canon(ses.focusedId);
}

export function installWindowFocus(dock) {
  if (!dock || dock.__focusInstalled) return;
  dock.__focusInstalled = true;
  const later = (fn) => (typeof requestAnimationFrame === 'function' ? requestAnimationFrame(fn) : setTimeout(fn, 0));
  const wrap = (name, after) => {
    const orig = dock[name];
    if (typeof orig !== 'function') return;
    dock[name] = function (id, ...rest) {
      const before = winOf(this.windows?.[id]);
      const wasTop = this.activeId === id;
      const result = orig.call(this, id, ...rest);
      after(this, id, before, rest, wasTop);
      return result;
    };
  };
  // Coalesce same-tick focusWindow calls (e.g. register + restore firing back-to-back)
  let queuedFocus = null;
  const scheduleFocus = (d, id) => {
    const already = Boolean(queuedFocus);
    queuedFocus = { d, id };
    if (already) return;
    later(() => {
      const next = queuedFocus;
      queuedFocus = null;
      if (next && !otherThanRestoredFocus(next.d, next.id)) focusWindow(winOf(next.d.windows?.[next.id]));
    });
  };
  const beforePaint = (fn) => (typeof queueMicrotask === 'function' ? queueMicrotask(fn) : Promise.resolve().then(fn));
  wrap('restore', (d, id) => {
    beforePaint(() => placeIfUnplaced(winOf(d.windows?.[id])));
    later(() => {
      placeIfUnplaced(winOf(d.windows?.[id]));
      labelWindow(winOf(d.windows?.[id]));
    });
    scheduleFocus(d, id);
  });
  wrap('register', (d, id, before, rest) => {
    if (!rest[3]) beforePaint(() => placeIfUnplaced(winOf(d.windows?.[id])));
    later(() => labelWindow(winOf(d.windows?.[id])));
    if (!rest[3]) scheduleFocus(d, id);
  });
  document.addEventListener('pointerover', tipLongTitle, { passive: true });
  // The window on top went away: the next one is on top now, and the Dock marks it
  const left = (d, id, before, rest, wasTop) => {
    returnFocus(before, d);
    if (!wasTop) return;
    later(() => {
      const now = d.windows?.[d.activeId];
      if (now && !now.minimized && !now.closed) return; // another one came forward meanwhile
      if (d.windowSession?.phase === 'HYDRATING') return;
      const next = topWindowId(d);
      if (next) d.focusWindow?.(next);
      else d.setActiveId?.(null);
    });
  };
  wrap('minimize', left);
  wrap('unregister', left);

  // When Esc goes down: remember the top window and start watching the page. About 40 places
  // handle Escape themselves (menus, dialogs, pickers) and few mark the key as handled, so the
  // closer below asks the page instead: if anything reacted to this key, the key was theirs.
  let escTop = null;
  let escFocus = null;
  let escWatch = null;
  document.addEventListener(
    'keydown',
    (e) => {
      if (e.key !== 'Escape') return;
      escTop = topWindowId(dock);
      escFocus = document.activeElement;
      if (escWatch) escWatch.disconnect();
      escWatch = typeof MutationObserver === 'function' ? new MutationObserver(() => {}) : null;
      if (escWatch)
        escWatch.observe(document.documentElement, {
          subtree: true,
          childList: true,
          attributes: true,
          attributeFilter: ESC_WATCH,
        });
    },
    true
  );
  // Last of all (on window, after every element's and the document's own handlers): an Esc that
  // nothing used closes the window on top
  window.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    const used = escapeUsed(escWatch, escFocus);
    escWatch = null;
    if (e.defaultPrevented || used) return;
    const t = e.target instanceof Element ? e.target : null;
    if (t && (t.matches('input, textarea, select, [contenteditable="true"]') || t.closest(KEEP_ESCAPE))) return;
    // a window that calls itself a dialog (Settings does) is a window: while it was open,
    // Escape closed nothing, Settings included (SET-12)
    const frames = new Set(Object.values(dock.windows || {}).map((w) => w && w.el));
    if (Array.from(document.querySelectorAll(DIALOGS)).some((el) => shown(el) && !frames.has(el))) return;
    if (Array.from(document.querySelectorAll(FLOATING)).some(aboveWindows)) return; // that panel's own Esc
    const id = topWindowId(dock);
    if (!id || id !== escTop) return;
    e.preventDefault();
    if (typeof dock.closeWindow === 'function') dock.closeWindow(id);
    else dock.minimize(id);
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === '`' && e.altKey) {
      const open = Object.entries(dock.windows || {}).filter(([, w]) => !w.minimized && !w.closed && visible(winOf(w)));
      if (open.length < 2) return;
      e.preventDefault();
      open.sort(
        (a, b) =>
          (parseInt(getComputedStyle(winOf(a[1])).zIndex, 10) || 0) -
          (parseInt(getComputedStyle(winOf(b[1])).zIndex, 10) || 0)
      );
      dock.restore(open[0][0]); // the one at the back comes to the front
    }
  });
}
