/**
 * Kiboto - Main Frontend Entrypoint (v0.8.0)
 * Modular architecture orchestrating telemetry streaming, layout management, and desktop widgets.
 */
import { installHiddenPause, pageHidden } from './hidden-pause.js';
import {
  ensureManagementDom,
  ensureManagementSection,
  loadWithSection,
  onManagementDom,
  prefetchManagementSection,
  prefetchManagementShell,
  resolveLazySectionId,
} from './management-dom.js';
import { ensureDrawerDom, whenDrawerDom } from './drawer-dom.js';
import './style.css';

import { initClientLogger } from './client-logger.js';
import { startIconizer } from './icons.js';
import { installDomActions } from './dom-actions.js';
import {
  COMPACT_QUERY,
  PHONE_QUERY,
  SHORT_TOUCH_QUERY,
  initResponsiveStyles,
  isCompact,
  isPhone,
  requestPhoneShell,
} from './device.js';
import { installDialogFocusRestore } from './a11y-dialogs.js';

initResponsiveStyles();
installDialogFocusRestore();
installDomActions();
initClientLogger();
// Emoji in the interface are drawn as icons from here on (UX-14)
startIconizer();

import { KibotoEventBus } from './event-bus.js';
import { auth, api, setConfirmationHandler, setPrivateFolderHandler } from './api.js';
import { signedUrl } from './signed-url.js';
import { state } from './state.js';

// Server-required confirmation for destructive actions (backend/confirmations.py), asked in the
// person's language, red when it deletes or erases (NUX-2); its words load when the first one is asked
// (langsplit-a), and so does the list of what each one asks (confirm-text.js, out of the first load)
setConfirmationHandler((info) =>
  Promise.all([import('./confirm-text.js'), loadTexts('confirm'), import('./toast.js')]).then(
    ([{ confirmTextFor }, , { showConfirmToast }]) =>
      new Promise((resolve) => {
        const { title, msg, options } = confirmTextFor(info);
        showConfirmToast(
          title,
          msg,
          () => resolve(true),
          () => resolve(false),
          options
        );
      })
  )
);
// Another person's private folder asks an administrator for their own password first (FM-25a)
setPrivateFolderHandler((info) =>
  import('./components/private-folder-pass.js').then((m) => m.askPrivateFolderPass(info)).catch(() => false)
);

import {
  initDockSystem,
  DockManager,
  prefetchKnownApp,
  restoreOpenWindowsState,
  setWindowRestorationComplete,
} from './components/dock.js';
import { windowSession } from './components/dock/window-state.js';
import { initAuth } from './components/auth.js';
import { bindSigninLook } from './look.js';
import { applyDesktopTheme, applyLcdTheme } from './components/desktop-theme.js';
// the telemetry dashboard (~20 kB) loads with the first stats or click wiring, not with the page
let _dashboard = null;
const dashboard = () => (_dashboard ||= import('./components/dashboard.js'));
const applyStats = (s, opts) =>
  dashboard()
    .then((m) => m.applyStats(s, opts))
    .catch(() => {});

let _deferredStatsApply = false;
let _lastDeferredRemotesTs = 0;

function applyStatsOrDefer(s) {
  if (
    !state.isLcdDirect &&
    typeof document !== 'undefined' &&
    document.body?.classList?.contains('kb-window-interacting')
  ) {
    if (s && s.remotes_event && s.remotes_event.timestamp !== _lastDeferredRemotesTs) {
      _lastDeferredRemotesTs = s.remotes_event.timestamp;
      KibotoEventBus.emit('fm:refresh');
      KibotoEventBus.emit('storage:mount_changed', s.remotes_event);
    }
    state.setStats(s);
    _deferredStatsApply = true;
    return;
  }
  _deferredStatsApply = false;
  applyStats(s);
}

KibotoEventBus.on('window:interact', (detail) => {
  if ((!detail || detail.active === false) && _deferredStatsApply) {
    _deferredStatsApply = false;
    const flush = () => {
      if (typeof document !== 'undefined' && document.body?.classList?.contains('kb-window-interacting')) {
        _deferredStatsApply = true;
        return;
      }
      if (!state.latestStats) return;
      const payload = { ...state.latestStats };
      delete payload.remotes_event;
      applyStats(payload, { force: true });
    };
    if (typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
      window.requestAnimationFrame(flush);
    } else {
      flush();
    }
  }
});
const initDashboardClicks = () =>
  dashboard()
    .then((m) => m.initDashboardClicks())
    .catch(() => {});
import {
  initDriveHealthLazy,
  initFolderBrowserLazy,
  initModalsLazy,
  initFanControl,
  initLcdDirectStyles,
  initLedControl,
  initManagementExtrasLazy,
  initScreensaverLazy,
  initVmConsoleDirectStyles,
} from './direct-loaders.js';
// LCD layout & mini-preview stay off the critical boot bundle until LCD mode, drawer, or signed-in desktop needs them
let _miniPreviewMod = null;
const loadMiniPreview = () => (_miniPreviewMod ||= import('./components/mini-preview.js'));
const applyDashboardLayout = () =>
  loadMiniPreview()
    .then((m) => m.applyDashboardLayout())
    .catch(() => {});
const fetchDashboardLayout = () =>
  loadMiniPreview()
    .then((m) => m.fetchDashboardLayout())
    .catch(() => {});
const fitMiniPreviewScale = () => {
  if (!_miniPreviewMod) return;
  _miniPreviewMod.then((m) => m.fitMiniPreviewScale()).catch(() => {});
};
import { initWallpapers, loadWallpapers } from './components/wallpapers.js';
import { initSetupWizardLauncher } from './components/setup-wizard-gate.js';
import { initCommandPalette } from './components/command-palette.js';
import { lazyWindow, prefetchWindow, setFallbackPrefetch, setPrefetchHooks, whenTextsReady } from './lazy-windows.js';
import { warmAppExtras } from './components/dock/apps.js';
import { arbitrateInitialRoute, initRouter } from './router.js';
// Phone shell (~48 KB) loads immediately on phone/compact viewports, and only on resize for desktop
let _phoneShellPromise = null;
function loadPhoneShell() {
  if (requestPhoneShell()) return Promise.resolve();
  _phoneShellPromise ||= import('./components/phone-shell.js').then(
    (m) => {
      requestPhoneShell();
      return m;
    },
    (err) => {
      _phoneShellPromise = null;
      throw err;
    }
  );
  return _phoneShellPromise;
}
function bootPhoneShell() {
  if (isPhone() || isCompact() || document.documentElement.dataset.shell === 'phone') {
    loadPhoneShell().catch(() => {});
    return;
  }
  document.documentElement.classList.add('phone-checked');
  if (typeof window.matchMedia !== 'function') return;
  const mqs = [PHONE_QUERY, COMPACT_QUERY, SHORT_TOUCH_QUERY].map((q) => window.matchMedia(q));
  const onChange = () => {
    if (isPhone() || isCompact() || document.documentElement.dataset.shell === 'phone') {
      for (const mq of mqs) mq.removeEventListener?.('change', onChange);
      loadPhoneShell().catch(() => {});
    }
  };
  for (const mq of mqs) {
    if (typeof mq.addEventListener === 'function') mq.addEventListener('change', onChange);
    else if (typeof mq.addListener === 'function') mq.addListener(onChange);
  }
}
import { setStartPrefetcher, warmPhoneApps } from './components/start/start-button.js';
import './file-preview-loader.js'; // window.openFilePreviewModal before the viewer loads
import './app-access-loader.js'; // window.openAppAccess(name) for the Apps menu, before its dialog loads
import { installWindowFocus } from './window-focus.js';
import { installStaleBuildGuard, watchServerBuild } from './stale-build.js';
import { watchDom } from './dom-watch.js';
import { drawKept } from './boot-hints.js';
import { initI18n, loadRestOfLanguage, loadTexts, textsComplete } from './i18n.js';

import { initA11y } from './a11y.js';

import './i18n.js';
import { renderLcdBadge, renderStreamBadge } from './status-badges.js';
import { HARDWARE_READ, canOpen, currentUser, mayUse } from './route-access.js';

// B6 first-load budget: the hardware-settings drawer and the users code are not needed for the
// first paint. They load right after it, or at once when someone opens the drawer first.
let _settingsMod = null;
function loadSettings() {
  _settingsMod ||= ensureDrawerDom()
    .then(() => import('./components/settings.js'))
    .then((m) => {
      m.initSettingsOnce();
      // the drawer's live screen preview follows the dashboard from now on
      loadMiniPreview()
        .then((mp) => {
          mp.applyDashboardLayout();
          mp.fitMiniPreviewScale();
        })
        .catch((err) => {
          console.warn('[Kiboto] drawer preview', err);
        });
      return m;
    });
  return _settingsMod;
}
let _usersMod = null;
function loadUsers() {
  _usersMod ||= import('./components/users.js').then((m) => {
    m.initUsersManagement();
    return m;
  });
  return _usersMod;
}
window.openDrawer = (tab = null) => loadSettings().then((m) => m.openDrawer(tab));
function loadLater() {
  for (const id of ['drawer-toggle-btn', 'suite-toolkit-btn', 'toolkit-suite-btn']) {
    const btn = document.getElementById(id);
    if (!btn) continue;
    const early = (e) => {
      btn.removeEventListener('click', early, true);
      if (_settingsMod) return; // already wired: its own listener opens the drawer
      e.stopPropagation();
      loadSettings().then((m) => m.openDrawer());
    };
    btn.addEventListener('click', early, true);
  }
  const idle = (fn) =>
    window.requestIdleCallback ? window.requestIdleCallback(fn, { timeout: 2000 }) : setTimeout(fn, 800);
  // only for someone signed in at the desktop: not on the sign-in screen or a phone (NPERF-5)
  const later = (fn) => idle(() => forDesktopUser(fn, document, desktopFlags()));
  later(() => {
    loadUsers();
    loadSettings();
  });
}

installStaleBuildGuard(); // a page older than an update offers a reload instead of silent clicks
let _sseRetryCount = 0;
let _sse = null;
let _sseReconnectTimer = null;
let _sseFallbackTimer = null;
let _sseGotFrame = false;
let _pollingTimer = null;
let _pollAbortController = null;
let _secBadgeInFlight = null;
let _secBadgeAt = 0;
let _secBadgeUser = '';
let _lastLcdStatus = null;
let _lastLcdAsleep = null;
let _lcdStatusSeq = 0;
const SEC_BADGE_COOLDOWN_MS = 2000;
let _dashboardClicksReady = false;
let _widgetsReady = false;

function ensureDashboardClicks() {
  if (_dashboardClicksReady || !document.getElementById('screen')) return;
  _dashboardClicksReady = true;
  initDashboardClicks();
}

KibotoEventBus.on('console:dom-ready', () => {
  ensureDashboardClicks();
  applyLcdTheme(state.lcdTheme, state.lcdCustomAccent, state.lcdTextClarity);
  applyDashboardLayout();
  if (state.latestStats) applyStats(state.latestStats, { force: true });
});

function ensureWidgets() {
  if (_widgetsReady) return;
  _widgetsReady = true;
  // the desktop widgets (the largest module of the first load) come right after it (PERF-9)
  import('./components/widgets.js').then(
    (m) => m.initWidgets(),
    (err) => {
      _widgetsReady = false;
      console.warn('[Widgets] not loaded:', err);
    }
  );
}

function startTelemetry() {
  startSSE();
  if (_sseFallbackTimer) clearTimeout(_sseFallbackTimer);
  _sseFallbackTimer = setTimeout(() => {
    _sseFallbackTimer = null;
    if (!_sseGotFrame && (auth.hasToken() || state.isLcdDirect)) tick();
  }, 1500);
}

async function checkLcdStatus() {
  if (state.isLcdDirect) return;
  if (isPhone()) return;
  if (state.latestStats?.hardware?.has_lcd === false) return;
  if (!mayUse(HARDWARE_READ)) return; // a kid's account may not read it: no request that only says no (kidview)
  const seq = ++_lcdStatusSeq;
  try {
    const data = await api.get('/api/lcd_status');
    if (seq !== _lcdStatusSeq) return;
    _lastLcdStatus = data;
    const liveAsleep = typeof state.latestStats?.lcd?.asleep === 'boolean' ? state.latestStats.lcd.asleep : null;
    _lastLcdAsleep = liveAsleep ?? Boolean(data.screen_off);
    renderLcdBadge(document.getElementById('lcd-renderer-badge'), {
      ...data,
      screen_off: Boolean(data.screen_off || liveAsleep),
    });
  } catch (e) {
    console.warn('Failed to query LCD status', e);
  }
}

async function checkSecurityBadge(force = false) {
  const pill = document.getElementById('topbar-security-pill');
  if (!pill) return;
  const u = currentUser();
  if (state.isLcdDirect || state.isVmConsoleDirect || !auth.hasToken()) {
    pill.classList.add('hidden');
    return;
  }
  if (!u) return;
  if (!canOpen('security-hub', u)) {
    pill.classList.add('hidden');
    pill.classList.remove('is-attention');
    KibotoEventBus.emit('boot:shown', { name: 'sec', shown: false });
    KibotoEventBus.emit('boot:shown', { name: 'sec-att', shown: false });
    return;
  }
  const uname = u.username || '';
  if (!force && uname === _secBadgeUser && (_secBadgeInFlight || Date.now() - _secBadgeAt < SEC_BADGE_COOLDOWN_MS)) {
    return _secBadgeInFlight;
  }
  _secBadgeUser = uname;
  _secBadgeAt = Date.now();
  _secBadgeInFlight = (async () => {
    try {
      const data = await api.get('/api/security-hub/badge');
      const count = Number(data?.attention_count || 0);
      const shown = count > 0;
      const attn = shown && data?.status === 'attention';
      const countEl = document.getElementById('topbar-security-count');
      if (countEl) countEl.textContent = String(count);
      pill.classList.toggle('is-attention', attn);
      pill.classList.toggle('hidden', !shown);
      KibotoEventBus.emit('boot:shown', { name: 'sec', shown });
      KibotoEventBus.emit('boot:shown', { name: 'sec-att', shown: attn });
    } catch {
      pill.classList.add('hidden');
      pill.classList.remove('is-attention');
    }
  })().finally(() => {
    _secBadgeInFlight = null;
  });
  return _secBadgeInFlight;
}

export async function tick() {
  if (!state.isLcdDirect && pageHidden()) {
    return;
  }
  if (!auth.hasToken() && !state.isLcdDirect) {
    return;
  }
  if (_pollAbortController) {
    _pollAbortController.abort();
  }
  _pollAbortController = new AbortController();
  try {
    const s = await api.get('/api/stats', { signal: _pollAbortController.signal });
    applyStatsOrDefer(s);
  } catch (e) {
    if (e.name !== 'AbortError') {
      console.warn('Polling stats failed', e);
    }
  }
}

export function stopSSE() {
  if (_sseFallbackTimer) {
    clearTimeout(_sseFallbackTimer);
    _sseFallbackTimer = null;
  }
  if (_sseReconnectTimer) {
    clearTimeout(_sseReconnectTimer);
    _sseReconnectTimer = null;
  }
  if (_pollingTimer) {
    clearInterval(_pollingTimer);
    _pollingTimer = null;
  }
  if (_pollAbortController) {
    _pollAbortController.abort();
    _pollAbortController = null;
  }
  if (_sse) {
    _sse.close();
    _sse = null;
  }
}

export function startSSE() {
  if (!auth.hasToken() && !state.isLcdDirect) {
    return;
  }
  _sseGotFrame = false;
  if (_sseFallbackTimer) {
    clearTimeout(_sseFallbackTimer);
    _sseFallbackTimer = null;
  }
  if (_sseReconnectTimer) {
    clearTimeout(_sseReconnectTimer);
    _sseReconnectTimer = null;
  }
  if (_sse) {
    _sse.close();
    _sse = null;
  }

  // EventSource can't send headers: the browser UI signs the address with its page key (ADR 0025);
  // only the LCD renderer (in-memory internal token) identifies itself in the URL.
  const token = auth.getToken();
  const url = token
    ? `/api/stats/stream?lcd_token=${encodeURIComponent(token)}&v=2`
    : signedUrl('/api/stats/stream?v=2');
  _sse = new EventSource(url);

  _sse.onopen = () => {
    _sseRetryCount = 0;
    if (_pollingTimer) {
      clearInterval(_pollingTimer);
      _pollingTimer = null;
    }
    renderStreamBadge(document.getElementById('stream-status-badge'), true);
  };

  _sse.onmessage = (e) => {
    _sseGotFrame = true;
    if (_sseFallbackTimer) {
      clearTimeout(_sseFallbackTimer);
      _sseFallbackTimer = null;
    }
    try {
      const s = JSON.parse(e.data);
      applyStatsOrDefer(s);
    } catch (err) {
      console.error('Failed to parse SSE payload:', err);
    }
  };

  _sse.onerror = () => {
    if (_sseFallbackTimer) {
      clearTimeout(_sseFallbackTimer);
      _sseFallbackTimer = null;
    }
    _sseRetryCount++;
    if (_sse) {
      _sse.close();
      _sse = null;
    }
    renderStreamBadge(document.getElementById('stream-status-badge'), false);
    if (!auth.hasToken() && !state.isLcdDirect) {
      return;
    }
    if (!_pollingTimer) {
      tick();
      _pollingTimer = setInterval(tick, 3000);
    }
    const delay = Math.min(10000, 2000 * Math.pow(1.5, _sseRetryCount));
    _sseReconnectTimer = setTimeout(() => {
      startSSE();
    }, delay);
  };
}

/** forDesktopUser from load-when.js, loaded when first needed: it is only used once the page has
 *  settled, so it stays out of the first load (FE-01 budget). */
const loadWhen = () => import('./load-when.js');
function forDesktopUser(fn, doc, flags) {
  return loadWhen().then((m) => m.forDesktopUser(fn, doc, flags));
}

/** The pages that never fetch the desktop's windows ahead of use (NPERF-5). */
function desktopFlags() {
  return { lcd: state.isLcdDirect, console: state.isVmConsoleDirect };
}

document.addEventListener('DOMContentLoaded', () => {
  drawKept(); // the person's name and the desktop's words as last drawn, before the first paint
  if (window.location.search.includes('mode=lcd') || document.body.classList.contains('lcd-direct')) {
    state.isLcdDirect = true;
    document.body.classList.add('lcd-direct');
    try {
      sessionStorage.removeItem('kiboto_desktop_locked');
      localStorage.removeItem('kiboto_desktop_locked');
    } catch (e) {}
    const overlay = document.getElementById('console-modal-overlay');
    const win = document.getElementById('console-window');
    const screen = document.getElementById('screen');
    if (overlay) {
      overlay.style.removeProperty('display');
      overlay.classList.remove('window-minimized');
      overlay.classList.add('open');
    }
    if (win) {
      win.style.removeProperty('display');
      win.classList.remove('window-minimized');
    }
    if (screen) {
      screen.style.visibility = 'visible';
    }
  }

  if (window.location.search.includes('mode=vm-console') || document.body.classList.contains('vm-console-direct')) {
    state.isVmConsoleDirect = true;
    document.body.classList.add('vm-console-direct');
  }

  // Installable app and share-sheet uploads (M1); not on the LCD or a VM console
  if (!state.isLcdDirect && !state.isVmConsoleDirect) {
    import('./pwa.js').then((m) => m.initPwa()).catch(() => {});
    if (window.location.search.includes('confirm-action='))
      import('./confirm-link.js').then((m) => m.initConfirmLink()).catch(() => {}); // D1
    // back from an app's sign-in (sso-1): Kiboto's sign-in first, then on to the app
    if (window.location.search.includes('sso_return='))
      import('./sso-return.js').then((m) => m.initSsoReturn()).catch(() => {});
    // the household's other boxes (ADR 0030): a pass from another box, the top bar's box switcher
    import('./components/boxes/box-boot.js').then((m) => m.boxBoot()).catch(() => {});
  }

  // Optimized Direct Modes: Avoid booting desktop window manager & apps
  if (state.isVmConsoleDirect) {
    initVmConsoleDirectStyles();
    setWindowRestorationComplete(true);
    if (auth.hasToken()) loadRestOfLanguage(); // signed in: the whole language, not only the sign-in words
    initI18n();
    initAuth();
    const vmModule = import('./components/vm-manager.js');
    initA11y();
    if (auth.hasToken()) {
      const params = new URLSearchParams(window.location.search);
      const rawVmId = params.get('vm') || '1';
      const vmId = /^[A-Za-z0-9_-]{1,64}$/.test(rawVmId) ? rawVmId : '1';
      const vmName = params.get('name') || 'Virtual Machine';
      const consoleMode = params.get('consoleMode') === 'cli' ? 'cli' : 'gui';
      vmModule.then((m) => {
        m.initVmManager();
        m.openVmConsole(vmId, vmName, consoleMode);
      });
    } else {
      const overlay = document.getElementById('login-overlay');
      if (overlay) {
        overlay.style.removeProperty('opacity');
        overlay.style.display = 'flex';
      }
    }
    return;
  }

  if (state.isLcdDirect) {
    initLcdDirectStyles();
    setWindowRestorationComplete(true);
    loadRestOfLanguage(); // the front panel needs no sign-in
    import('./components/dock/console-dom.js')
      .then((m) => m.ensureConsoleDom())
      .catch(() => {})
      .finally(() => {
        const overlay = document.getElementById('console-modal-overlay');
        const win = document.getElementById('console-window');
        const screen = document.getElementById('screen');
        if (overlay) {
          overlay.style.removeProperty('display');
          overlay.classList.remove('window-minimized');
          overlay.classList.add('open');
        }
        if (win) {
          win.style.removeProperty('display');
          win.classList.remove('window-minimized');
        }
        if (screen) screen.style.visibility = 'visible';
        initI18n();
        initDashboardClicks();
        initFanControl();
        initLedControl();
        applyLcdTheme(state.lcdTheme, state.lcdCustomAccent, state.lcdTextClarity);
        applyDashboardLayout();
        fetchDashboardLayout();
        tick();
        startSSE();
      });
    return;
  }

  setWindowRestorationComplete(false);
  // before sign-in only the sign-in screen's words of a language other than English load (UI-19);
  // a session that is signed in already loads the whole language at once
  if (auth.hasToken()) loadRestOfLanguage();
  const textsReady = initI18n();
  whenTextsReady(textsReady.then(textsComplete)); // windows build their markup once the whole language is in
  setFallbackPrefetch(prefetchKnownApp);
  setPrefetchHooks((id, key) => warmAppExtras(key || id));
  setStartPrefetcher(prefetchWindow);
  initDockSystem();
  // Dialog chrome (~10 KB) loads on the first modal/dialog added to the page or at idle
  let _dialogChromeLoaded = false;
  let _unwatchDialogChrome = null;
  const loadDialogChrome = () => {
    if (_dialogChromeLoaded) return;
    _dialogChromeLoaded = true;
    _unwatchDialogChrome?.();
    _unwatchDialogChrome = null;
    import('./dialog-chrome.js')
      .then((m) => m.installDialogChrome())
      .catch(() => {
        _dialogChromeLoaded = false;
      });
  };
  _unwatchDialogChrome = watchDom({
    onRecords: (records) => {
      for (const r of records) {
        for (const n of r.addedNodes || []) {
          if (n.nodeType !== 1) continue;
          const el = /** @type {Element} */ (n);
          if (
            el.matches?.('.smart-modal-window, [data-dialog-chrome]') ||
            el.querySelector?.('.smart-modal-window, [data-dialog-chrome]')
          ) {
            loadDialogChrome();
            return;
          }
        }
      }
    },
  });
  (window.requestIdleCallback || ((fn) => setTimeout(fn, 1500)))(loadDialogChrome, { timeout: 2500 });
  installWindowFocus(DockManager);
  // the sign-up form for invite links, over the sign-in screen, in the person's language; loaded only
  // for an invite address, so the first load of everyone else stays small (audit A7)
  if (window.location.hash.startsWith('#/invite/'))
    import('./components/invites.js').then((m) => m.initInviteLanding(textsReady)).catch(() => {});
  const phoneBoot = isPhone();
  initAuth();
  // the fan and LED controls are in the settings drawer, whose markup arrives after the first
  // paint (B6): wiring them now would find no buttons
  whenDrawerDom(() => {
    initFanControl();
    initLedControl();
  });
  initWallpapers();
  onManagementDom(initManagementExtrasLazy); // not in the first load (FE-01)
  loadLater(); // the settings drawer and the users code (B6 first-load budget)
  initSetupWizardLauncher(); // the wizard itself loads when it is needed (PERF-9)
  // Mission Control's markup (FE-04) and code (FE-02) load on first use, or a few seconds
  // after start when the browser is idle
  const loadMgmt = () => import('./components/management.js');
  // Settings › Look's board and Kib's styles come with its part: the page is drawn whole when it shows
  // (through Settings' own code: what it draws with stays Settings' part, not the first load's)
  loadWithSection('mgmt-sec-wallpaper', () => loadMgmt().then((m) => m.loadLookParts()));
  const loadKib = () => import('./components/kib-window.js');
  const ensureManagement = lazyWindow({
    id: 'management',
    iconId: 'management-desktop-icon',
    load: () => Promise.all([ensureManagementDom(), loadMgmt()]).then(([, mod]) => mod),
    prefetchLoad: () => Promise.all([prefetchManagementShell(), loadMgmt()]),
    init: 'initManagement',
    globals: ['openManagementWindow', 'openManagementSection'],
    openGlobal: 'openManagementWindow',
    beforeEnsure: (_name, args) => {
      const secId = resolveLazySectionId(args[0]) || resolveLazySectionId(args[1]);
      return secId ? ensureManagementSection(secId) : null;
    },
  });
  lazyWindow({
    id: 'kib-window',
    load: () => Promise.all([ensureManagementDom('mgmt-sec-ai'), loadKib()]).then(([, mod]) => mod),
    prefetchLoad: () => Promise.all([prefetchManagementShell(), prefetchManagementSection('mgmt-sec-ai'), loadKib()]),
    init: 'initKibWindow',
    globals: ['openKibWindow'],
    openGlobal: 'openKibWindow',
  });
  let managementReady = false;
  KibotoEventBus.on('window:open', (payload) => {
    if (managementReady || !payload || (payload.id !== 'management' && payload.id !== 'management-window')) return;
    ensureManagement().then(() => {
      if (!managementReady && window.openManagementWindow)
        window.openManagementWindow(payload.section || payload.pane, payload.pane, payload.subtab);
      managementReady = true;
    });
  });
  // Mission Control warms up once the first 10 s have passed (load-when.js: idleLoad, NPERF-5)
  loadWhen().then((m) =>
    m.idleLoad(
      () =>
        m.forDesktopUser(
          () =>
            (import('./components/sync-topbar.js').then((t) => t.initSyncTopbar()).catch(() => {}),
            initScreensaverLazy(),
            ensureManagement()).then(
              () => {
                managementReady = true;
              },
              () => {}
            ),
          document,
          desktopFlags()
        ),
      m.MISSION_CONTROL_WARMUP_MS
    )
  );
  initCommandPalette();
  import('./components/jobs-centre.js').then((m) => m.initJobsCentre()).catch(() => {});
  initDriveHealthLazy();
  initFolderBrowserLazy();
  initModalsLazy();
  if (!phoneBoot) import('./components/getting-started.js').then((m) => m.initGettingStarted()).catch(() => {});
  bootPhoneShell();
  if (!state.isLcdDirect && !state.isVmConsoleDirect) watchServerBuild(); // offer a reload after an update
  // File Explorer loads on first use, or right after the first paint (B6 first-load budget)
  const ensureFiles = lazyWindow({
    id: 'file-manager-window',
    iconId: 'fm-desktop-icon',
    load: () => import('./components/file-manager.js'),
    init: 'initFileManager',
    globals: ['openFileManager', 'openNewFileManagerWindow', 'navigateToPath', 'openRecycleBin'],
    openGlobal: 'openFileManager',
  });
  document.getElementById('rb-desktop-icon')?.addEventListener(
    'pointerenter',
    () => {
      prefetchWindow('file-manager-window')?.catch?.(() => {});
    },
    { once: true }
  );
  const iconsBox = document.getElementById('desktop-icons-container');
  if (iconsBox) {
    const warmDesktopIcon = (/** @type {Event} */ e) => {
      if (
        !auth.hasToken() ||
        document.documentElement.classList.contains('auth-required') ||
        document.documentElement.classList.contains('is-desktop-locked')
      )
        return;
      const target = /** @type {HTMLElement | null} */ (e.target);
      const icon = target?.closest?.(
        '[data-action="open-app"][data-app], [data-action="open-drive-health"], .custom-desktop-shortcut[data-shortcut-id]'
      );
      if (!icon) return;
      let appId = '';
      if (icon.dataset.action === 'open-drive-health') appId = 'drive-health';
      else if (icon.dataset.app) appId = icon.dataset.app;
      else if (icon.dataset.shortcutId === 'activity-app-desktop-icon') appId = 'activity';
      else {
        const m = /^start-(.+)-desktop-icon$/.exec(icon.dataset.shortcutId || '');
        if (m) appId = m[1];
      }
      if (appId) Promise.resolve(prefetchWindow(appId)).catch(() => {});
    };
    iconsBox.addEventListener('pointerenter', warmDesktopIcon, true);
    iconsBox.addEventListener('pointerdown', warmDesktopIcon);
    iconsBox.addEventListener('focusin', warmDesktopIcon);
  }
  (window.requestIdleCallback || ((fn) => setTimeout(fn, 1500)))(
    () => {
      forDesktopUser(
        () => {
          if (!windowSession.isSettled() || DockManager.windows?.fm) return;
          ensureFiles();
        },
        document,
        desktopFlags()
      );
      loadWhen()
        .then((m) => {
          if (!m.phoneIdleWarmupOk(document, desktopFlags())) return;
          prefetchWindow('file-manager-window')?.catch?.(() => {});
          warmPhoneApps();
        })
        .catch(() => {});
    },
    { timeout: 3000 }
  );
  // The VM manager (~220 kB) loads the first time it's opened (FE-02)
  lazyWindow({
    id: 'vm',
    iconId: 'vm-desktop-icon',
    load: () => import('./components/vm-manager.js'),
    init: 'initVmManager',
    globals: ['openVmManager'],
    openGlobal: 'openVmManager',
  });
  // The containers window and its table (~175 kB) load the first time it's opened (PERF-5)
  lazyWindow({
    id: 'containers',
    iconId: 'containers-desktop-icon',
    load: () => import('./components/containers-manager.js'),
    init: 'initContainersManager',
    globals: ['openContainersManager', 'openContainersWindow'],
    openGlobal: 'openContainersManager',
  });
  if (!phoneBoot) {
    let ctxLoaded = false;
    const loadContextMenu = (earlyEvent = null) => {
      if (ctxLoaded) return;
      ctxLoaded = true;
      document.removeEventListener('contextmenu', onEarlyContextMenu, true);
      import('./components/desktop-context-menu.js')
        .then(async (m) => {
          await m.ensureDesktopMenusDom?.();
          m.initDesktopContextMenu();
          if (earlyEvent && earlyEvent.target && earlyEvent.defaultPrevented) {
            const target = /** @type {HTMLElement} */ (earlyEvent.target);
            const widgetEl = target.closest?.('.desktop-widget');
            if (!widgetEl && document.getElementById('desktop-context-menu')) {
              m.showDesktopContextMenu?.(earlyEvent.clientX, earlyEvent.clientY);
            }
          }
        })
        .catch(() => {
          ctxLoaded = false;
        });
    };
    const onEarlyContextMenu = (e) => {
      const target = /** @type {HTMLElement | null} */ (e.target);
      if (
        target &&
        typeof target.closest === 'function' &&
        !target.closest(
          'input, textarea, select, [contenteditable="true"], .monaco-editor, #ci-logs-terminal, .terminal, .code-editor, a[href], .desktop-widget, .os-window, .smart-modal-window, .notif-center-window, #os-dock, #os-dock-container, .suite-navbar, .smart-modal-backdrop, .chassis-hero-box, #desktop-ctx-menu, .dock-context-menu, #kb-start'
        )
      ) {
        e.preventDefault();
        e.stopPropagation();
      }
      loadContextMenu(e);
    };
    document.addEventListener('contextmenu', onEarlyContextMenu, true);

    let dndLoaded = false;
    const loadDragDrop = () => {
      if (dndLoaded) return;
      dndLoaded = true;
      window.removeEventListener('dragenter', onEarlyDragEnter, true);
      import('./components/desktop-drag-drop.js')
        .then((m) => m.initDesktopDragAndDrop())
        .catch(() => {
          dndLoaded = false;
        });
    };
    const onEarlyDragEnter = () => loadDragDrop();
    window.addEventListener('dragenter', onEarlyDragEnter, true);

    const onIdleDesktop = window.requestIdleCallback || ((fn) => setTimeout(fn, 1500));
    onIdleDesktop(
      () => {
        loadContextMenu();
        loadDragDrop();
      },
      { timeout: 2500 }
    );
    import('./components/kib-buddy.js').then((m) => m.initKibBuddy()).catch(() => {}); // Kib's face in a desktop corner
  }
  initA11y();

  applyDesktopTheme(state.desktopTheme, state.desktopCustomAccent);
  applyLcdTheme(state.lcdTheme, state.lcdCustomAccent, state.lcdTextClarity);
  bindSigninLook(document.getElementById('login-username')); // the look of the person signing in (APP-D)

  let _idleAppWarmupDone = false;
  const triggerIdleAppWarmup = (rr) => {
    if (_idleAppWarmupDone) return;
    _idleAppWarmupDone = true;
    loadWhen()
      .then((m) =>
        m.scheduleIdleAppWarmup({
          restoreReady: rr,
          prefetch: prefetchWindow,
          hasAuth: () => auth.hasToken(),
          flags: desktopFlags(),
        })
      )
      .catch(() => {});
  };
  let restoreReady = null;
  const hasAuth = auth.hasToken() || state.isLcdDirect;
  if (hasAuth) {
    ensureDashboardClicks();
    ensureWidgets();
    restoreReady = restoreOpenWindowsState();
    triggerIdleAppWarmup(restoreReady);
    if (!phoneBoot) {
      fetchDashboardLayout();
      checkLcdStatus();
      loadWallpapers();
    }
    startTelemetry();
    checkSecurityBadge();
  } else {
    setWindowRestorationComplete(true);
    const overlay = document.getElementById('login-overlay');
    if (overlay) {
      overlay.style.removeProperty('opacity');
      overlay.style.display = 'flex';
    }
  }
  initRouter(textsReady, restoreReady);

  // Keep the header LCD badge synced with SSE sleep/wake transitions instead of polling /api/lcd_status
  KibotoEventBus.on('stats:updated', (s) => {
    if (!_lastLcdStatus || state.isLcdDirect || isPhone()) return;
    if (s?.lcd && typeof s.lcd.asleep === 'boolean' && s.lcd.asleep !== _lastLcdAsleep) {
      const asleep = Boolean(s.lcd.asleep);
      _lastLcdAsleep = asleep;
      _lcdStatusSeq += 1;
      renderLcdBadge(document.getElementById('lcd-renderer-badge'), {
        ..._lastLcdStatus,
        screen_off: asleep,
      });
      if (!asleep) checkLcdStatus();
    }
  });

  // A tab hidden for 30 s closes its live stream; showing it reconnects (PERF-3)
  installHiddenPause({
    start: () => {
      // a locked session's stream is refused: it starts again at unlock
      if (auth.hasToken() && !document.documentElement.classList.contains('is-desktop-locked')) startSSE();
    },
    stop: stopSSE,
    enabled: () => !state.isLcdDirect && !state.isVmConsoleDirect,
  });

  window.addEventListener('resize', fitMiniPreviewScale);

  KibotoEventBus.on('auth:required', () => {
    stopSSE();
  });

  KibotoEventBus.on('auth:locked', () => {
    stopSSE();
  });

  KibotoEventBus.on('auth:unlocked', () => {
    if (auth.hasToken() || state.isLcdDirect) {
      startTelemetry();
      checkSecurityBadge(true);
    }
  });

  // the account is known after the first look: its badge then, and at each change of person
  KibotoEventBus.on('session:user', () => {
    if (auth.hasToken()) {
      ensureDashboardClicks();
      ensureWidgets();
    }
    if (!isPhone()) checkLcdStatus();
    checkSecurityBadge();
  });
  KibotoEventBus.on('security:badge-refresh', () => checkSecurityBadge(true));
  document.getElementById('topbar-security-pill')?.addEventListener('click', () => {
    KibotoEventBus.emit('app:open', { id: 'security-hub' });
  });
  setInterval(() => {
    if (!state.isLcdDirect && pageHidden()) return;
    if (!state.isVmConsoleDirect && auth.hasToken()) checkSecurityBadge();
  }, 60000);

  KibotoEventBus.on('auth:login', () => {
    const langReady = loadRestOfLanguage(); // the rest of the language after the sign-in screen's words (UI-19)
    ensureDashboardClicks();
    ensureWidgets();
    if (!isPhone()) {
      fetchDashboardLayout();
      checkLcdStatus();
      loadWallpapers();
    }
    startTelemetry();
    checkSecurityBadge();
    DockManager.render();
    const restoreReady = restoreOpenWindowsState();
    triggerIdleAppWarmup(restoreReady);
    if (window.location.hash) {
      Promise.all([Promise.resolve(langReady), Promise.resolve(restoreReady)]).finally(() => {
        if (window.location.hash) arbitrateInitialRoute(window.location.hash);
      });
    }
  });
});
