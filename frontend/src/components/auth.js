/**
 * Kiboto Authentication & Lock Screen Component
 * Handles Dual-Mode Login, MFA/TOTP Challenge Interception, Passkey Conditional UI, and Inactivity Auto-Lock.
 */
import { auth, pageHeaders } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { t } from '../i18n.js';
import { state } from '../state.js';
import { showToast } from '../toast.js';
import { fetchCurrentProfile, getCurrentUser, setCurrentUser, promptRequiredMfa } from './session.js';
import { flushDesktopPrefs } from '../account-desktop-prefs.js';
import { openSetupWizard } from './setup-wizard-gate.js';
import { afterSignIn, askHomeOnKeptSession, helperNote, ownPasswordOnKeptSession } from './first-password.js';
import { passkeysAvailable } from '../passkeys-check.js';
import { listenLockSync, sayLock } from './lock-sync.js';

import { formatDate, formatTime } from '../format.js';

let _pendingMfaToken = null;
let _selectedUser = null;
// The sign-in form is on screen and drawn. Every background request that finds nobody signed in
// raises auth:required; drawing the form again at each one put the chooser back while a person
// was typing a name or a password.
let _formDrawn = false;
// The person picked a way to sign in themselves (another account, the list, Switch) while the list of
// accounts was being asked for: its late answer leaves the form as they set it.
let _personPicked = false;
let _autoLockTimer = null;
let _isLocked = false;
let _clockInterval = null;
// The second step of an unlock is on screen: its code goes to /api/auth/unlock, for this same session
let _unlockStep = false;
let _timeoutAtLock = '';
let _ssoLoaded = false;
let _loginInFlight = false;
let _passkeyInFlight = false;
let _unlockInFlight = false;

const DEFAULT_IDLE_TIMEOUT_MS = 4 * 60 * 60 * 1000; // 4 hours default (can be set to Never / 7d in UI)
let _cachedIdleTimeoutMs = DEFAULT_IDLE_TIMEOUT_MS;
let _lastActivityAt = 0;
let _idleTrackerBound = false;

function ensureSsoLogin() {
  if (_ssoLoaded) return;
  _ssoLoaded = true;
  import('./sso.js')
    .then((m) => m.initSsoLogin())
    .then((ok) => {
      if (ok === false) _ssoLoaded = false;
      syncAltDivider();
    })
    .catch(() => {
      _ssoLoaded = false;
    }); // M6
}

export function isLcdMode() {
  return !!(
    state?.isLcdDirect ||
    (typeof window !== 'undefined' && window.location.search.includes('mode=lcd')) ||
    (typeof document !== 'undefined' && document.body && document.body.classList.contains('lcd-direct'))
  );
}

export function isDesktopLocked() {
  return _isLocked;
}

let _chromeMod = null;

function loginLabels() {
  return {
    localHttps: t('login.transport_local_https', 'Local · HTTPS'),
    https: t('login.transport_https', 'HTTPS'),
    local: t('login.transport_local', 'Local network'),
    dark: t('login.theme_dark', 'Dark'),
    light: t('login.theme_light', 'Light'),
    showPw: t('login.show_password', 'Show password'),
    hidePw: t('login.hide_password', 'Hide password'),
    bgTitle: t('login.bg_title', 'Sign-in background'),
    bgDefault: t('login.bg_default', 'Default'),
    bgPlain: t('login.bg_plain', 'Plain'),
    bgClose: t('login.bg_close', 'Close'),
    bgCats: {
      all: t('login.bg_cat_all', 'All'),
      scenic: t('login.bg_cat_scenic', 'Scenic'),
      gradient: t('login.bg_cat_gradient', 'Gradients'),
      live: t('login.bg_cat_live', 'Live'),
      cyber: t('login.bg_cat_neon', 'Neon'),
      oled: t('login.bg_cat_black', 'Black'),
    },
    presetName: (wp) => t(wp.nameKey, wp.fallbackName),
  };
}

function loadChrome() {
  if (_chromeMod) return Promise.resolve(_chromeMod);
  return import('./login-chrome.js').then((m) => {
    _chromeMod = m;
    return m;
  });
}

function syncAltDivider() {
  const divider = document.getElementById('login-alt-divider');
  if (!divider) return;
  const pk = document.getElementById('login-passkey-btn');
  const sso = document.getElementById('login-sso-btn');
  divider.hidden = !((pk && !pk.hidden) || (sso && !sso.hidden));
}

/** Updates the top identity/trust pill, heading hostname, and bottom utility controls from cached hints. */
export function updateLoginChrome() {
  syncAltDivider();
  if (_chromeMod) {
    _chromeMod.paintLoginChrome(loginLabels());
    _chromeMod.bindLoginThemeToggle(loginLabels);
    _chromeMod.bindLoginBgPicker(loginLabels);
    _chromeMod.syncLoginWallpaper();
    return Promise.resolve();
  }
  return loadChrome()
    .then((m) => {
      m.paintLoginChrome(loginLabels());
      m.bindLoginThemeToggle(loginLabels);
      m.bindLoginBgPicker(loginLabels);
      m.syncLoginWallpaper();
    })
    .catch(() => {});
}

function clearLoginWallpaper() {
  if (_chromeMod) {
    _chromeMod.clearLoginWallpaperOverride();
    return;
  }
  const wpLayer = document.getElementById('desktop-wallpaper');
  if (wpLayer && wpLayer.dataset.loginBg) {
    wpLayer.style.removeProperty('background-image');
    wpLayer.style.removeProperty('background-size');
    wpLayer.style.removeProperty('background-position');
    wpLayer.style.removeProperty('background-repeat');
    wpLayer.style.removeProperty('display');
    delete wpLayer.dataset.loginBg;
  }
}

const resetPasswordField = (i, tId, cId) => _chromeMod?.resetPasswordField(i, tId, cId);
const pulseKibError = () => _chromeMod?.pulseKibError();
const bindPasswordField = (i, tId, cId) => {
  if (document.getElementById(tId) || document.getElementById(cId)) {
    loadChrome()
      .then((m) => m.bindPasswordField(i, tId, cId, loginLabels))
      .catch(() => {});
  }
};
function setBusy(el, on) {
  if (!el) return;
  if ('disabled' in el) el.disabled = on;
  if (on) el.setAttribute('aria-busy', 'true');
  else el.removeAttribute('aria-busy');
}
function fadeOutOverlay(el, markSuccess = false) {
  if (!el) return;
  if (markSuccess) {
    el.classList.remove('is-error', 'is-pw-focus');
    el.classList.add('is-success');
  }
  el.style.transition = 'opacity 0.25s ease';
  el.style.opacity = '0';
  setTimeout(() => {
    el.style.display = 'none';
    el.style.opacity = '1';
    if (markSuccess) el.classList.remove('is-success');
  }, 250);
}

/** Cancels any pending Passkey Conditional UI request. */
export function abortConditionalPasskey() {
  _chromeMod?.abortConditional();
}

/** Starts guarded Passkey Conditional UI on the login screen when supported. */
export function startConditionalPasskey() {
  if (isLcdMode() || !document.documentElement.classList.contains('auth-required') || !passkeysAvailable()) {
    return Promise.resolve(false);
  }
  return loadChrome()
    .then((m) =>
      m.runConditionalPasskey({
        isBusy: () => _passkeyInFlight,
        onSuccess: (data) => {
          _pendingMfaToken = null;
          finishSignIn(data);
        },
      })
    )
    .catch(() => false);
}

export function initAuth() {
  if (isLcdMode()) {
    try {
      sessionStorage.removeItem('kiboto_desktop_locked');
      localStorage.removeItem('kiboto_desktop_locked');
    } catch (e) {}
    return;
  }

  const overlay = document.getElementById('login-overlay');
  const dock = document.getElementById('os-dock-container');
  const loginBtn = /** @type {HTMLButtonElement | null} */ (document.getElementById('login-btn'));
  const loginPwd = /** @type {HTMLInputElement | null} */ (document.getElementById('login-password'));
  if (!auth.hasToken?.() || (typeof window !== 'undefined' && window.location.search.includes('sso_error='))) {
    ensureSsoLogin();
  }
  const loginUser = /** @type {HTMLInputElement | null} */ (document.getElementById('login-username'));

  if (document.documentElement.classList.contains('auth-required')) updateLoginChrome();
  bindPasswordField('login-password', 'login-pw-toggle', 'login-caps-hint');
  window.addEventListener('kiboto:lang-changed', updateLoginChrome);

  if (loginPwd && overlay) {
    loginPwd.addEventListener('focus', () => overlay.classList.add('is-pw-focus'));
    loginPwd.addEventListener('blur', () => overlay.classList.remove('is-pw-focus'));
  }

  if (document.documentElement.classList.contains('auth-required')) {
    setBehindLockInert(true);
    startConditionalPasskey();
  }

  // Handle auth:required
  KibotoEventBus.on('auth:required', () => {
    document.documentElement.classList.remove('has-auth-session');
    document.documentElement.classList.add('auth-required');
    setBehindLockInert(true);
    if (overlay) {
      overlay.classList.remove('is-success', 'is-error');
      overlay.style.removeProperty('opacity');
      overlay.style.display = 'flex';
      updateLoginChrome();
      ensureSsoLogin();
      if (!_formDrawn) {
        _formDrawn = true;
        renderLoginChooser();
      }
      startConditionalPasskey();
    }
    if (dock) dock.style.display = 'none';
  });

  // The server says this session is locked (another tab locked it, or this tab was opened on a
  // locked session): the lock screen comes up here too. Not while someone signs in as another person.
  KibotoEventBus.on('auth:session-locked', () => {
    if (_isLocked || document.documentElement.classList.contains('auth-required')) return;
    lockDesktop({ tellServer: false });
  });
  // another tab of this browser locked, unlocked, or signed out of the same session: follow at once
  listenLockSync((what) => {
    if (what === 'locked') {
      KibotoEventBus.emit('auth:session-locked', { url: '' });
    } else if (what === 'logout') {
      auth.clearToken();
      setCurrentUser(null);
      forgetLock();
      showSignIn();
      const lockOverlay = document.getElementById('lock-overlay');
      if (lockOverlay) lockOverlay.style.display = 'none';
      KibotoEventBus.emit('auth:logout');
    } else if (_isLocked) {
      checkUnlockedElsewhere();
    }
  });
  // a tab that comes back to the front asks once whether the session was unlocked meanwhile
  const backInFront = () => {
    if (_isLocked && document.visibilityState !== 'hidden') checkUnlockedElsewhere();
  };
  window.addEventListener('focus', backInFront);
  document.addEventListener('visibilitychange', backInFront);

  // Handle auth:login
  KibotoEventBus.on('auth:login', () => {
    _formDrawn = false;
    fetchCurrentProfile();
    resetInactivityTimer();
  });

  // Dual-mode toggle links
  const btnToggleManual = document.getElementById('login-toggle-manual');
  if (btnToggleManual) {
    btnToggleManual.addEventListener('click', (e) => {
      e.preventDefault();
      _personPicked = true;
      setLoginMode('manual');
      if (loginUser) {
        loginUser.value = '';
        loginUser.focus();
      }
    });
  }

  // Selected user card click / change account handlers (CSS handles hover states)
  const userSelectedCard = document.getElementById('login-user-selected-card');
  const changeUserBtn = document.getElementById('login-change-user-btn');

  const triggerChangeUser = (e) => {
    if (e) e.preventDefault();
    _personPicked = true;
    const chooserContainer = document.getElementById('login-users-chooser');
    const cards = chooserContainer ? chooserContainer.querySelectorAll('.login-user-card') : [];
    if (cards.length > 1) {
      setLoginMode('chooser');
    } else {
      setLoginMode('manual');
      if (loginUser) {
        loginUser.value = '';
        loginUser.focus();
      }
    }
  };

  if (userSelectedCard) {
    // the card is a plain box a mouse may click; Switch inside it is the one control (A11-UX-21)
    userSelectedCard.addEventListener('click', triggerChangeUser);
  }
  if (changeUserBtn) {
    changeUserBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      triggerChangeUser(e);
    });
  }

  const btnToggleChooser = document.getElementById('login-toggle-chooser');
  if (btnToggleChooser) {
    btnToggleChooser.addEventListener('click', (e) => {
      e.preventDefault();
      _personPicked = true;
      setLoginMode('chooser');
    });
  }

  // 2FA Challenge submit
  const mfaForm = document.getElementById('form-mfa-challenge');
  if (mfaForm) {
    mfaForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      await submitMfaChallenge();
    });
  }

  const btnToggleRecovery = document.getElementById('mfa-toggle-recovery');
  if (btnToggleRecovery) {
    btnToggleRecovery.addEventListener('click', (e) => {
      e.preventDefault();
      const codeInput = /** @type {HTMLInputElement} */ (document.getElementById('mfa-challenge-code'));
      // UX-20: the mode lives on the field, never in its (translated) placeholder
      const isRecovery = codeInput.dataset.mode === 'recovery';
      codeInput.dataset.mode = isRecovery ? 'totp' : 'recovery';
      _showMfaError('');
      if (isRecovery) {
        codeInput.placeholder = t('ui.6_digit_code_e_g', '6-Digit Code (e.g. 123456)');
        codeInput.maxLength = 6;
        codeInput.inputMode = 'numeric';
        btnToggleRecovery.textContent = t('ui.use_8_character_recovery_code', 'Use 8-character recovery code');
      } else {
        codeInput.placeholder = t('ui.8_char_recovery_code_xxxx', '8-Char recovery code (xxxx-xxxx)');
        codeInput.maxLength = 10;
        codeInput.inputMode = 'text';
        btnToggleRecovery.textContent = t('ui.use_6_digit_authenticator_code', 'Use 6-digit authenticator code');
      }
      codeInput.value = '';
      codeInput.focus();
    });
  }

  const btnBackToLogin = document.getElementById('mfa-back-btn');
  if (btnBackToLogin) {
    btnBackToLogin.addEventListener('click', (e) => {
      e.preventDefault();
      _pendingMfaToken = null;
      _showMfaError('');
      if (_unlockStep) {
        backToLockScreen();
        return;
      }
      document.getElementById('login-step-credentials').style.display = 'block';
      document.getElementById('login-step-mfa').style.display = 'none';
    });
  }

  // RES-3: passkeys, on their own or as the second step
  const passkeyBtn = document.getElementById('login-passkey-btn');
  if (passkeyBtn && passkeysAvailable()) {
    passkeyBtn.hidden = false;
    syncAltDivider();
    passkeyBtn.addEventListener('click', () => signInWithPasskey(''));
  }
  const usePasskey = document.getElementById('mfa-use-passkey');
  if (usePasskey) {
    usePasskey.addEventListener('click', (e) => {
      e.preventDefault();
      signInWithPasskey(_pendingMfaToken || '');
    });
  }

  // The credentials step is a real form (for password managers and Enter key submission).
  const credsForm = document.getElementById('login-step-credentials');
  if (credsForm && credsForm.tagName === 'FORM') {
    credsForm.addEventListener('submit', (e) => {
      e.preventDefault();
      doLogin();
    });
  }

  // Fallback click/Enter wiring for legacy test fixtures where #login-btn is type="button"
  if (loginBtn) {
    loginBtn.addEventListener('click', () => {
      if (!credsForm || credsForm.tagName !== 'FORM' || loginBtn.type !== 'submit') {
        doLogin();
      }
    });
  }
  if (loginPwd) {
    loginPwd.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && (!credsForm || credsForm.tagName !== 'FORM' || loginBtn?.type !== 'submit')) {
        doLogin();
      }
    });
  }
  if (loginUser) {
    loginUser.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        if (loginPwd) loginPwd.focus();
      }
    });
  }

  // Initialize Lock Overlay
  initLockOverlay();

  // Initialize Inactivity Tracker
  initInactivityTracker();

  // Enforce lock if persisted in sessionStorage
  if (sessionStorage.getItem('kiboto_desktop_locked') === 'true') {
    lockDesktop();
  }

  // Intercept browser back/forward and bfcache navigation while locked
  window.addEventListener('popstate', () => {
    if (sessionStorage.getItem('kiboto_desktop_locked') === 'true' || _isLocked) {
      lockDesktop();
    }
  });

  window.addEventListener('pageshow', () => {
    if (sessionStorage.getItem('kiboto_desktop_locked') === 'true' || _isLocked) {
      lockDesktop();
    }
  });

  // Try fetching current profile if we have active session; an administrator on a kept session is
  // asked which network is home when the first start saw a public one (OS10-OS-3)
  fetchCurrentProfile().then((me) => {
    helperNote(me);
    if (!ownPasswordOnKeptSession(me)) askHomeOnKeptSession(me);
  });
  keepNetworkFromLink();
}

/**
 * A trial of new address settings is kept by opening the machine at its new address: the link
 * shown to the administrator carries the trial's key (Network). It works before anyone has
 * signed in there, and the key does not stay in the address bar.
 */
export async function keepNetworkFromLink(win = window) {
  const params = new URLSearchParams(win.location.search);
  const key = params.get('keep-network');
  if (!key) return null;
  params.delete('keep-network');
  const rest = params.toString();
  win.history.replaceState(null, '', win.location.pathname + (rest ? `?${rest}` : '') + win.location.hash);
  const { confirmKeepNetwork } = await loadChrome();
  const kept = await confirmKeepNetwork(win, key);
  showToast(
    kept
      ? t('net.trial_kept', 'The new network settings are kept.')
      : t('net.trial_over', 'These network settings were not kept: the trial was already over.'),
    kept ? 'success' : 'error'
  );
  return kept;
}

/** Applies public hostname and built-in login background hints from /api/auth/first-run. */
export function applyServerMeta(meta) {
  if (!meta || typeof meta !== 'object') return;
  const host = typeof meta.hostname === 'string' ? meta.hostname.trim() : '';
  if (host) {
    try {
      localStorage.setItem('kiboto_server_name', host);
    } catch {
      /* storage unavailable */
    }
    const nameEl = document.getElementById('login-server-name');
    const headingEl = document.getElementById('login-heading');
    if (nameEl) nameEl.textContent = host;
    if (headingEl) headingEl.textContent = host;
  }
  const bg = typeof meta.login_bg === 'string' ? meta.login_bg.trim() : '';
  if (/^\/wallpapers\/[a-z0-9-]+\.(?:svg|webp)$/.test(bg)) {
    if (_chromeMod) _chromeMod.applyServerLoginBg(bg);
    else
      loadChrome()
        .then((m) => m.applyServerLoginBg(bg))
        .catch(() => {});
  }
}

/** Says on the sign-in page where the first-time password is found, while nobody has signed in yet. */
export async function showFirstRunHint() {
  const line = document.getElementById('login-first-run');
  const hasMetaTarget = Boolean(
    line || document.getElementById('login-heading') || document.getElementById('login-server-name')
  );
  if (!hasMetaTarget) return;
  let state;
  try {
    const res = await window.fetch('/api/auth/first-run');
    state = res.ok ? await res.json() : null;
  } catch (e) {
    state = null; // the page works without the hint
  }
  applyServerMeta(state);
  if (!line) return;
  line.hidden = !state?.waiting;
  if (!state?.waiting) return;
  line.textContent =
    state.where === 'machine'
      ? t(
          'login.first_run_machine',
          "First time here? Sign in as admin with the code shown on this machine's screen. It is also shown when you sign in to the machine over SSH. You then choose your own password."
        )
      : t(
          'login.first_run_file',
          "First time here? Sign in as admin with the password in the file initial-admin-password in Kiboto's data folder. You then choose your own password."
        );
}

export async function renderLoginChooser(options = {}) {
  const { forceChooser = false } = options;
  showFirstRunHint();
  const chooserContainer = document.getElementById('login-users-chooser');

  if (!chooserContainer) return;

  _personPicked = false;
  // On a busy machine the answer comes after the person has started: it never moves them. The focus
  // jumped to the name field while a password was typed, which then went on there, in plain sight.
  const settled = () => _personPicked;
  const focus = () => !_personPicked && !inSignInForm();
  try {
    const res = await window.fetch('/api/auth/users-list');
    if (!res.ok) throw new Error('Could not fetch user list');
    const users = await res.json();

    if (!Array.isArray(users) || users.length === 0) {
      chooserContainer.textContent = '';
      if (!settled()) setLoginMode('manual', { focus: focus() });
      return;
    }

    const { renderUserTiles } = await loadChrome();
    renderUserTiles(users, chooserContainer, (u, d) => selectUserForLogin(u, d));

    if (settled()) return;
    if (forceChooser) {
      if (users.length > 1) {
        setLoginMode('chooser');
      } else {
        // no name filled in for the next person: only what they typed themselves
        const loginUser = /** @type {HTMLInputElement} */ (document.getElementById('login-username'));
        const typed = loginUser ? loginUser.value : '';
        setLoginMode('manual', { focus: focus() });
        if (loginUser) loginUser.value = typed;
      }
    } else {
      // Default to first user or admin if single user
      if (users.length === 1) {
        selectUserForLogin(users[0].username, users[0].display_name, { focus: focus() });
      } else {
        setLoginMode('chooser');
      }
    }
  } catch (err) {
    console.warn('[LOGIN] Fallback to manual login mode:', err);
    if (!settled()) setLoginMode('manual', { focus: focus() });
  }
}

/** The focus is in the sign-in form: the person is typing there, or about to. */
function inSignInForm() {
  const form = document.getElementById('login-step-credentials');
  const el = document.activeElement;
  return Boolean(form && el && el !== document.body && form.contains(el));
}

function selectUserForLogin(username, displayName, { focus = true } = {}) {
  _selectedUser = { username, displayName };
  const chooserContainer = document.getElementById('login-users-chooser');
  const userSelectedCard = document.getElementById('login-user-selected-card');
  const selectedName = document.getElementById('login-selected-name');
  const selectedInitial = document.getElementById('login-selected-initial');
  const loginUser = /** @type {HTMLInputElement | null} */ (document.getElementById('login-username'));
  const loginPwd = document.getElementById('login-password');
  const manualFields = document.getElementById('login-manual-fields');
  const btnToggleManual = document.getElementById('login-toggle-manual');

  if (loginUser) {
    loginUser.value = username;
    // Notify bindSigninLook so the chosen person's look previews immediately
    loginUser.dispatchEvent(new Event('input', { bubbles: true }));
    loginUser.dispatchEvent(new Event('change', { bubbles: true }));
  }
  if (chooserContainer) chooserContainer.style.display = 'none';
  if (manualFields) manualFields.style.display = 'none';

  if (userSelectedCard) {
    userSelectedCard.style.display = 'flex';
    if (selectedName) selectedName.textContent = displayName || username;
    if (selectedInitial) selectedInitial.textContent = (displayName?.[0] || username?.[0] || 'U').toUpperCase();
  }

  if (btnToggleManual) btnToggleManual.style.display = 'block';
  if (loginPwd && focus) {
    loginPwd.focus();
  }
}

function setLoginMode(mode, { focus = true } = {}) {
  const chooserContainer = document.getElementById('login-users-chooser');
  const manualFields = document.getElementById('login-manual-fields');
  const userSelectedCard = document.getElementById('login-user-selected-card');
  const btnToggleManual = document.getElementById('login-toggle-manual');
  const btnToggleChooser = document.getElementById('login-toggle-chooser');
  const loginUser = /** @type {HTMLInputElement | null} */ (document.getElementById('login-username'));

  if (mode === 'chooser') {
    _selectedUser = null;
    if (chooserContainer) chooserContainer.style.display = 'flex';
    if (manualFields) manualFields.style.display = 'none';
    if (userSelectedCard) userSelectedCard.style.display = 'none';
    if (btnToggleManual) btnToggleManual.style.display = 'block';
    if (btnToggleChooser) btnToggleChooser.style.display = 'none';
  } else {
    // manual mode
    _selectedUser = null;
    if (chooserContainer) chooserContainer.style.display = 'none';
    if (manualFields) manualFields.style.display = 'block';
    if (userSelectedCard) userSelectedCard.style.display = 'none';
    if (btnToggleManual) btnToggleManual.style.display = 'none';
    const hasChooserUsers = Boolean(chooserContainer && chooserContainer.querySelector('.login-user-card'));
    if (btnToggleChooser) btnToggleChooser.style.display = hasChooserUsers ? 'block' : 'none';
    if (loginUser) {
      if (!loginUser.value) loginUser.value = 'admin';
      if (focus) loginUser.focus();
    }
  }
}

function _showLoginError(msg) {
  const el = document.getElementById('login-error');
  if (!el) return;
  el.textContent = msg || '';
  el.hidden = !msg;
  if (msg) pulseKibError();
}

function _showMfaError(msg) {
  const el = document.getElementById('mfa-error');
  if (!el) return false;
  el.textContent = msg || '';
  el.hidden = !msg;
  if (msg) pulseKibError();
  return true;
}

async function doLogin() {
  if (_loginInFlight) return;
  const loginBtn = /** @type {HTMLButtonElement | null} */ (document.getElementById('login-btn'));
  const loginPwd = /** @type {HTMLInputElement | null} */ (document.getElementById('login-password'));
  const loginUser = /** @type {HTMLInputElement | null} */ (document.getElementById('login-username'));
  const rememberMe = /** @type {HTMLInputElement | null} */ (document.getElementById('login-remember-me'));

  if (!loginPwd) return;

  const username = _selectedUser ? _selectedUser.username : loginUser?.value?.trim() || 'admin';
  const password = loginPwd.value;
  const isRemembered = rememberMe ? rememberMe.checked : true;

  _loginInFlight = true;
  _showLoginError('');
  setBusy(loginBtn, true);
  if (loginBtn) loginBtn.textContent = t('login.authenticating', 'Signing in…');

  try {
    const { runLoginRequest } = await loadChrome();
    const out = await runLoginRequest({
      username,
      password,
      rememberMe: isRemembered,
      msgs: {
        invalid: t('login.invalid_msg', 'Wrong username or password.'),
        tooMany: (seconds) => t('login.too_many', 'Too many attempts. Try again in {seconds} s.', { seconds }),
        network: t('login.error_network', "Couldn't reach Kiboto. Check the connection and try again."),
      },
    });
    if (out.kind === 'mfa') {
      _pendingMfaToken = out.data.mfa_token;
      resetPasswordField('login-password', 'login-pw-toggle', 'login-caps-hint');
      showMfaChallengeView(username);
      showSecondStepChoices(out.data);
      return;
    }
    if (out.kind === 'ok') {
      loginPwd.value = '';
      resetPasswordField('login-password', 'login-pw-toggle', 'login-caps-hint');
      finishSignIn(out.data);
    } else {
      _showLoginError(out.msg);
    }
  } finally {
    _loginInFlight = false;
    setBusy(loginBtn, false);
    if (loginBtn) loginBtn.textContent = t('login.btn', 'Sign in');
  }
}

/** After a good sign-in (password, code or passkey): keep the session, show the desktop, and open
 * the setup wizard or the two-step setup when the account needs it. */
export function finishSignIn(data) {
  abortConditionalPasskey();
  const overlay = document.getElementById('login-overlay');
  const dock = document.getElementById('os-dock-container');
  const wasLocked = _isLocked;
  if (wasLocked) {
    // a passkey as the unlock's second step: a new session, which is not locked
    _unlockStep = false;
    clearLockState();
    sayLock('unlocked');
  } else {
    setBehindLockInert(false);
  }
  if (data.token) auth.setToken(data.token, { pageKey: data.page_key });
  if (data.user) setCurrentUser(data.user);
  if (wasLocked) KibotoEventBus.emit('auth:unlocked');
  if (data.previous_signin)
    import('./last-signin.js').then((m) => m.sayLastSignIn(data.previous_signin)).catch(() => {});
  if (data.shares_note)
    // settings came back: the shared folders from other computers (Kiboto OS)
    import('./shares-after-restore.js').then((m) => m.sayAtSignIn(data.shares_note)).catch(() => {});
  clearLoginWallpaper();
  document.documentElement.classList.remove('auth-required');
  document.documentElement.classList.add('has-auth-session');
  if (dock) dock.style.display = '';
  fadeOutOverlay(overlay, true);
  KibotoEventBus.emit('auth:login');
  // the setup wizard, the own-password dialog or two-step setup (SET-19)
  setTimeout(
    () => afterSignIn(data, { wizard: () => openSetupWizard(null, false), mfa: (d) => promptRequiredMfa(d) }),
    350
  );
}

/** Signs in with a passkey (RES-3): alone, or as the second step with the password step's token. */
export async function signInWithPasskey(mfaToken = '') {
  if (_passkeyInFlight) return false;
  abortConditionalPasskey();
  _passkeyInFlight = true;
  const remember = /** @type {HTMLInputElement | null} */ (document.getElementById('login-remember-me'));
  const pkBtn = /** @type {HTMLButtonElement | null} */ (document.getElementById('login-passkey-btn'));
  const mfaPk = document.getElementById('mfa-use-passkey');
  _showLoginError('');
  _showMfaError('');
  setBusy(pkBtn, true);
  setBusy(mfaPk, true);
  try {
    const { passkeySignIn } = await import('../passkeys.js'); // loaded only when used (first-load budget)
    const data = await passkeySignIn({ mfaToken, rememberMe: remember ? remember.checked : true });
    _pendingMfaToken = null;
    finishSignIn(data);
    return true;
  } catch (err) {
    const e = /** @type {any} */ (err);
    if (e && e.name === 'NotAllowedError') return false; // the person closed the browser's passkey window
    const msg = (e && e.message) || String(e);
    if (mfaToken) {
      if (!_showMfaError(msg)) showToast(msg, 'error');
    } else {
      _showLoginError(msg);
    }
    return false;
  } finally {
    _passkeyInFlight = false;
    setBusy(pkBtn, false);
    setBusy(mfaPk, false);
  }
}

/** The second step: offer the passkey when the account has one, and the code only when it has that. */
export function showSecondStepChoices(data, available = passkeysAvailable()) {
  const use = document.getElementById('mfa-use-passkey');
  if (use) use.hidden = !(data.passkey && available);
  const form = document.getElementById('form-mfa-challenge');
  const recovery = document.getElementById('mfa-toggle-recovery');
  const codeOff = data.code === false;
  if (form) form.hidden = codeOff;
  if (recovery) recovery.hidden = codeOff;
}

function showMfaChallengeView(username) {
  const credsStep = document.getElementById('login-step-credentials');
  const mfaStep = document.getElementById('login-step-mfa');
  const mfaUserTxt = document.getElementById('mfa-user-target');
  const codeInput = /** @type {HTMLInputElement | null} */ (document.getElementById('mfa-challenge-code'));

  _showMfaError('');
  if (credsStep) credsStep.style.display = 'none';
  if (mfaStep) mfaStep.style.display = 'block';
  if (mfaUserTxt) mfaUserTxt.textContent = t('signin.mfa_for', 'Signing in as @{username}', { username });
  if (codeInput) {
    codeInput.value = '';
    codeInput.focus();
  }
}

/** A recovery code when the person switched to that mode, or when it isn't a 6-digit code (UX-20). */
export function isRecoveryCode(codeInput, rawCode) {
  return codeInput?.dataset?.mode === 'recovery' || !/^\d{6}$/.test(String(rawCode || '').replace(/\s/g, ''));
}

async function submitMfaChallenge() {
  const codeInput = /** @type {HTMLInputElement | null} */ (document.getElementById('mfa-challenge-code'));
  const btnSubmit = /** @type {HTMLButtonElement | null} */ (document.getElementById('btn-submit-mfa'));
  const overlay = document.getElementById('login-overlay');
  const dock = document.getElementById('os-dock-container');

  if (!codeInput || !_pendingMfaToken) return;
  const rawCode = codeInput.value.trim();
  if (!rawCode) return;

  const isRecovery = isRecoveryCode(codeInput, rawCode);
  const payload = {
    mfa_token: _pendingMfaToken,
    code: isRecovery ? undefined : rawCode,
    recovery_code: isRecovery ? rawCode : undefined,
  };

  _showMfaError('');
  setBusy(btnSubmit, true);
  if (btnSubmit) btnSubmit.textContent = t('signin.verifying', 'Checking…');

  try {
    const { runMfaRequest } = await loadChrome();
    const out = await runMfaRequest({
      url: _unlockStep ? '/api/auth/unlock' : '/api/auth/mfa/challenge',
      headers: pageHeaders(),
      payload,
      msgs: {
        failed: (detail) => t('toast.2fa_verification_failed', '2FA Verification Failed: {detail}', { detail }),
        error: (error) => t('toast.verification_error', 'Verification error: {error}', { error }),
      },
    });
    if (out.kind === 'ok') {
      const { data } = out;
      abortConditionalPasskey();
      _unlockStep = false;
      if (data.token) auth.setToken(data.token, { pageKey: data.page_key });
      if (data.user) setCurrentUser(data.user);
      clearLoginWallpaper();
      document.documentElement.classList.remove('auth-required');
      document.documentElement.classList.add('has-auth-session');
      if (dock) dock.style.display = '';
      fadeOutOverlay(overlay, true);
      _pendingMfaToken = null;
      codeInput.value = '';
      if (_isLocked) {
        clearLockState();
        resetInactivityTimer();
        sayLock('unlocked');
        KibotoEventBus.emit('auth:unlocked');
      } else {
        setBehindLockInert(false);
      }
      KibotoEventBus.emit('auth:login');
    } else {
      if (!_showMfaError(out.msg)) showToast(out.msg, 'error');
      codeInput.value = '';
      codeInput.focus();
    }
  } finally {
    setBusy(btnSubmit, false);
    if (btnSubmit) btnSubmit.textContent = t('signin.verify', 'Verify and sign in');
  }
}

// ==============================================================================
// Inactivity Auto-Lock & Manual Lock Screen Overlay
// ==============================================================================

export function initLockOverlay() {
  const lockForm = document.getElementById('lock-unlock-form');
  const unlockBtn = /** @type {HTMLButtonElement | null} */ (document.getElementById('lock-unlock-btn'));
  const unlockPwd = /** @type {HTMLInputElement | null} */ (document.getElementById('lock-password'));
  const switchBtn = document.getElementById('lock-switch-btn');
  const timeoutSelect = /** @type {HTMLSelectElement | null} */ (document.getElementById('lock-timeout-select'));

  bindPasswordField('lock-password', 'lock-pw-toggle', 'lock-caps-hint');

  if (lockForm && !lockForm.dataset.bound) {
    lockForm.dataset.bound = '1';
    lockForm.addEventListener('submit', (e) => {
      e.preventDefault();
      unlockDesktop();
    });
  }
  if (unlockBtn && !unlockBtn.dataset.bound) {
    unlockBtn.dataset.bound = '1';
    unlockBtn.addEventListener('click', () => {
      if (!lockForm || unlockBtn.type !== 'submit') unlockDesktop();
    });
  }
  if (unlockPwd && !unlockPwd.dataset.enterBound) {
    unlockPwd.dataset.enterBound = '1';
    unlockPwd.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && (!lockForm || unlockBtn?.type !== 'submit')) unlockDesktop();
    });
  }
  if (switchBtn && !switchBtn.dataset.bound) {
    switchBtn.dataset.bound = '1';
    switchBtn.addEventListener('click', switchUser);
  }

  if (timeoutSelect && !timeoutSelect.dataset.bound) {
    timeoutSelect.dataset.bound = '1';
    const cur = localStorage.getItem('kiboto_auto_lock_timeout_ms') || String(DEFAULT_IDLE_TIMEOUT_MS);
    timeoutSelect.value = cur;
    timeoutSelect.addEventListener('change', () => {
      localStorage.setItem('kiboto_auto_lock_timeout_ms', timeoutSelect.value);
      resetInactivityTimer();
      // a locked session reaches nothing else on the server: it is saved there once unlocked
      if (!_isLocked) saveLockTimeout(timeoutSelect.value);
    });
  }

  // Global hotkey: Ctrl+Alt+L to lock screen (safe cross-platform hotkey avoiding Cmd+L/Ctrl+L browser collisions)
  window.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.altKey && e.key.toLowerCase() === 'l') {
      e.preventDefault();
      lockDesktop();
    }
  });
}

/**
 * The auto-lock time, for the person's other browsers too: it is one of the desktop settings kept with
 * their own account (account-desktop-prefs.js). It used to be written to the household's client
 * preferences, which only administrators may write: everyone else got a silent refusal, and an
 * administrator's own choice became the household's (setui-b).
 */
function saveLockTimeout(_val) {
  KibotoEventBus.emit('desktop-prefs:changed');
}

const LOCK_INERT = 'data-lock-inert';

/**
 * While locked or signed out, everything but the lock, sign-in, and offline-banner screens is inert:
 * the CSS only stops it being drawn, and parts that set their own visibility (the phone's Home widgets)
 * were still read by screen readers and reached with Tab behind the lock screen (OS10-UI-15). Only what
 * the lock/login made inert is let go again.
 */
export function setBehindLockInert(on, body = document.body) {
  for (const el of Array.from(body.children)) {
    if (el.id === 'lock-overlay' || el.id === 'login-overlay' || el.id === 'kb-offline-banner') continue;
    if (on && !el.hasAttribute('inert')) {
      el.setAttribute('inert', '');
      el.setAttribute(LOCK_INERT, '');
    } else if (!on && el.hasAttribute(LOCK_INERT)) {
      el.removeAttribute('inert');
      el.removeAttribute(LOCK_INERT);
    }
  }
}

/** The lock screen's state ends in this tab (unlocked, switched account, signed out). */
function clearLockState() {
  _isLocked = false;
  sessionStorage.removeItem('kiboto_desktop_locked');
  document.documentElement.classList.remove('is-desktop-locked');
  document.body.classList.remove('desktop-locked');
  setBehindLockInert(false);
  clearInterval(_clockInterval);
}

/** The server locks this session too: until it is unlocked, it answers the lock screen's own
 * requests only, in every tab, including one opened later. */
function tellServerLocked() {
  window
    .fetch('/api/auth/lock', { method: 'POST', credentials: 'include', keepalive: true, headers: pageHeaders() })
    .catch(() => {});
}

/** Another tab said it unlocked, or this one is back in front: the desktop opens here only when
 * the server says the session is no longer locked (the message itself unlocks nothing). */
async function checkUnlockedElsewhere() {
  const data = await fetchCurrentProfile();
  if (!_isLocked || !data || data.session_locked) return;
  // the unlock's second step may be on screen here: it is not needed any more
  _unlockStep = false;
  _pendingMfaToken = null;
  const overlay = document.getElementById('login-overlay');
  if (overlay && !document.documentElement.classList.contains('auth-required')) overlay.style.display = 'none';
  const credsStep = document.getElementById('login-step-credentials');
  const mfaStep = document.getElementById('login-step-mfa');
  if (credsStep) credsStep.style.display = 'block';
  if (mfaStep) mfaStep.style.display = 'none';
  clearLockState();
  const lockOverlay = document.getElementById('lock-overlay');
  if (lockOverlay) lockOverlay.style.display = 'none';
  const pwdInput = /** @type {HTMLInputElement | null} */ (document.getElementById('lock-password'));
  if (pwdInput) pwdInput.value = '';
  resetPasswordField('lock-password', 'lock-pw-toggle', 'lock-caps-hint');
  resetInactivityTimer();
  KibotoEventBus.emit('auth:unlocked');
}

/** Back from the unlock's second step to the lock screen. */
function backToLockScreen() {
  _unlockStep = false;
  const overlay = document.getElementById('login-overlay');
  if (overlay) overlay.style.display = 'none';
  const credsStep = document.getElementById('login-step-credentials');
  const mfaStep = document.getElementById('login-step-mfa');
  if (credsStep) credsStep.style.display = 'block';
  if (mfaStep) mfaStep.style.display = 'none';
  lockDesktop({ tellServer: false });
}

if (typeof window !== 'undefined') {
  window.lockDesktopScreen = lockDesktop;
  window.lockDesktop = lockDesktop;
}

/**
 * Shows the lock screen. The server is told (tellServer), so the session is locked there too;
 * not when the lock came from the server's own answer.
 * @param {{ tellServer?: boolean } | Event} [opts]
 */
export function lockDesktop(opts) {
  if (isLcdMode()) return;
  const lockOverlay = document.getElementById('lock-overlay');
  if (!lockOverlay) return;

  if (!(opts && 'tellServer' in opts && opts.tellServer === false)) {
    tellServerLocked();
    sayLock('locked'); // the other tabs of this browser lock at once, not at their next request
  }
  _isLocked = true;
  sessionStorage.setItem('kiboto_desktop_locked', 'true');
  document.documentElement.classList.add('is-desktop-locked');
  document.body.classList.add('desktop-locked');
  setBehindLockInert(true);
  loadChrome().catch(() => {});
  lockOverlay.style.display = 'flex';
  lockOverlay.style.opacity = '1';

  try {
    if (!history.state || !history.state.kiboto_locked) {
      history.pushState({ kiboto_locked: true }, '', window.location.href);
    }
  } catch (e) {}

  updateLockClock();
  clearInterval(_clockInterval);
  _clockInterval = setInterval(updateLockClock, 1000);

  const userHint = /** @type {HTMLInputElement | null} */ (document.getElementById('lock-username-hint'));
  if (userHint) userHint.value = getCurrentUser()?.username || '';
  const pwdInput = /** @type {HTMLInputElement | null} */ (document.getElementById('lock-password'));
  const errorEl = document.getElementById('lock-error');
  const timeoutSelect = /** @type {HTMLSelectElement | null} */ (document.getElementById('lock-timeout-select'));
  if (timeoutSelect) {
    timeoutSelect.value = localStorage.getItem('kiboto_auto_lock_timeout_ms') || String(DEFAULT_IDLE_TIMEOUT_MS);
    _timeoutAtLock = timeoutSelect.value;
  }
  if (errorEl) errorEl.style.display = 'none';
  resetPasswordField('lock-password', 'lock-pw-toggle', 'lock-caps-hint');
  if (pwdInput) {
    pwdInput.value = '';
    setTimeout(() => pwdInput.focus(), 100);
  }

  KibotoEventBus.emit('auth:locked');
}

export async function unlockDesktop() {
  if (_unlockInFlight) return;
  const pwdInput = /** @type {HTMLInputElement | null} */ (document.getElementById('lock-password'));
  const errorEl = document.getElementById('lock-error');
  const lockOverlay = document.getElementById('lock-overlay');
  const unlockBtn = /** @type {HTMLButtonElement | null} */ (document.getElementById('lock-unlock-btn'));

  if (!pwdInput) return;
  const password = pwdInput.value;
  if (!password) return;

  _unlockInFlight = true;
  setBusy(unlockBtn, true);

  try {
    const { runUnlockRequest } = await loadChrome();
    const out = await runUnlockRequest({
      password,
      headers: pageHeaders(),
      msgs: {
        tooMany: (seconds) => t('login.too_many', 'Too many attempts. Try again in {seconds} s.', { seconds }),
        wrong: t('ui.incorrect_password', 'Incorrect password'),
        conn: t('ui.connection_error', 'Connection error'),
      },
    });
    if (out.kind === 'mfa') {
      _pendingMfaToken = out.data.mfa_token;
      _unlockStep = true;
      if (lockOverlay) lockOverlay.style.display = 'none';
      clearInterval(_clockInterval);
      const overlay = document.getElementById('login-overlay');
      if (overlay) {
        overlay.style.removeProperty('opacity');
        overlay.style.display = 'flex';
      }
      showSecondStepChoices(out.data);
      showMfaChallengeView(getCurrentUser()?.username || '');
      pwdInput.value = '';
      resetPasswordField('lock-password', 'lock-pw-toggle', 'lock-caps-hint');
      return;
    }
    if (out.kind === 'ok') {
      const timeoutSelect = /** @type {HTMLSelectElement | null} */ (document.getElementById('lock-timeout-select'));
      clearLockState();
      fadeOutOverlay(lockOverlay);
      if (timeoutSelect) {
        localStorage.setItem('kiboto_auto_lock_timeout_ms', timeoutSelect.value);
        if (timeoutSelect.value !== _timeoutAtLock) saveLockTimeout(timeoutSelect.value);
      }
      pwdInput.value = '';
      resetPasswordField('lock-password', 'lock-pw-toggle', 'lock-caps-hint');
      resetInactivityTimer();
      fetchCurrentProfile();
      sayLock('unlocked');
      KibotoEventBus.emit('auth:unlocked');
    } else {
      if (errorEl) {
        errorEl.textContent = out.msg;
        errorEl.style.display = 'block';
      }
      pwdInput.select();
    }
  } finally {
    _unlockInFlight = false;
    setBusy(unlockBtn, false);
  }
}

function updateLockClock() {
  const clockEl = document.getElementById('lock-clock');
  const dateEl = document.getElementById('lock-date');
  const now = new Date();
  if (clockEl) {
    clockEl.textContent = formatTime(now);
  }
  if (dateEl) {
    dateEl.textContent = formatDate(now, { weekday: 'long', month: 'long', day: 'numeric' });
  }
}

/** The sign-in screen with the people chooser, in place of the desktop and the lock screen. */
function showSignIn() {
  const credsStep = document.getElementById('login-step-credentials');
  const mfaStep = document.getElementById('login-step-mfa');
  if (credsStep) credsStep.style.display = 'block';
  if (mfaStep) mfaStep.style.display = 'none';

  const loginPwd = /** @type {HTMLInputElement | null} */ (document.getElementById('login-password'));
  if (loginPwd) loginPwd.value = '';
  resetPasswordField('login-password', 'login-pw-toggle', 'login-caps-hint');
  // the person who left is not the one signing in next (with no people list the form shows as it is)
  const loginUser = /** @type {HTMLInputElement | null} */ (document.getElementById('login-username'));
  if (loginUser) loginUser.value = '';
  _showLoginError('');
  _showMfaError('');

  document.documentElement.classList.remove('has-auth-session');
  document.documentElement.classList.add('auth-required');
  setBehindLockInert(true);

  const overlay = document.getElementById('login-overlay');
  const dock = document.getElementById('os-dock-container');
  if (overlay) {
    overlay.classList.remove('is-success', 'is-error');
    overlay.style.removeProperty('opacity');
    overlay.style.display = 'flex';
    updateLoginChrome();
    ensureSsoLogin();
    _formDrawn = true;
    renderLoginChooser({ forceChooser: true });
    startConditionalPasskey();
  }
  if (dock) dock.style.display = 'none';
}

/** Ends this browser's session on the server and forgets it here. */
async function endSession() {
  try {
    await window.fetch('/api/auth/logout', { method: 'POST', credentials: 'include' });
  } catch {}
  try {
    localStorage.removeItem('kiboto_desktop_owner');
  } catch {
    /* storage unavailable */
  }
  auth.clearToken();
  setCurrentUser(null);
  sayLock('logout');
}

function forgetLock() {
  clearLockState();
  _unlockStep = false;
  _selectedUser = null;
}

/** A change of the last second is saved while the session is still theirs (never waits long). */
function saveLastChanges() {
  return Promise.race([flushDesktopPrefs(), new Promise((r) => setTimeout(r, 1500))]);
}

/**
 * Switch account (the lock screen, the user menu): the person leaving is signed out, then the
 * sign-in chooser shows. Showing only the chooser left their session open on the server, and a
 * reload brought back their lock screen or desktop. The lock screen stays up until the session has
 * ended. A locked session can save nothing (the server refuses it), so the last desktop changes
 * are saved only for an unlocked one.
 */
export async function switchUser() {
  abortConditionalPasskey();
  if (!_isLocked) await saveLastChanges();
  await endSession();
  forgetLock();
  showSignIn();
  const lockOverlay = document.getElementById('lock-overlay');
  if (lockOverlay) lockOverlay.style.display = 'none';
  KibotoEventBus.emit('auth:logout');
}

export async function logout() {
  abortConditionalPasskey();
  await saveLastChanges();
  forgetLock();
  await endSession();
  showSignIn();
  KibotoEventBus.emit('auth:logout');
  KibotoEventBus.emit('auth:required');
}

// ==============================================================================
// Inactivity Idle Tracker (O(1) timestamp updates, cached timeout, zero per-event storage reads)
// ==============================================================================

function readIdleTimeoutMs() {
  try {
    const raw = localStorage.getItem('kiboto_auto_lock_timeout_ms');
    const parsed = parseInt(raw || `${DEFAULT_IDLE_TIMEOUT_MS}`, 10);
    return Number.isFinite(parsed) && parsed >= 0 ? parsed : DEFAULT_IDLE_TIMEOUT_MS;
  } catch {
    return DEFAULT_IDLE_TIMEOUT_MS;
  }
}

function noteUserActivity() {
  if (_isLocked || isLcdMode()) return;
  _lastActivityAt = Date.now();
  if (!_autoLockTimer && _cachedIdleTimeoutMs > 0) {
    armIdleTimer(_cachedIdleTimeoutMs);
  }
}

function armIdleTimer(delayMs) {
  clearTimeout(_autoLockTimer);
  _autoLockTimer = null;
  if (_isLocked || isLcdMode() || delayMs <= 0) return;
  _autoLockTimer = setTimeout(() => {
    _autoLockTimer = null;
    if (_isLocked || isLcdMode() || _cachedIdleTimeoutMs <= 0) return;
    const elapsed = Date.now() - _lastActivityAt;
    const remaining = _cachedIdleTimeoutMs - elapsed;
    if (remaining > 50) {
      armIdleTimer(remaining);
      return;
    }
    // Don't auto-lock if login screen is currently active
    if (!document.documentElement.classList.contains('auth-required')) {
      lockDesktop();
    }
  }, delayMs);
}

function initInactivityTracker() {
  if (isLcdMode()) return;
  if (!_idleTrackerBound) {
    _idleTrackerBound = true;
    const events = ['mousemove', 'mousedown', 'keydown', 'touchstart', 'scroll'];
    events.forEach((evt) => {
      window.addEventListener(evt, noteUserActivity, { passive: true });
    });
    window.addEventListener('storage', (e) => {
      if (e.key === 'kiboto_auto_lock_timeout_ms') {
        resetInactivityTimer();
      }
    });
  }
  resetInactivityTimer();
}

export function resetInactivityTimer() {
  _cachedIdleTimeoutMs = readIdleTimeoutMs();
  _lastActivityAt = Date.now();
  if (_isLocked || isLcdMode()) {
    clearTimeout(_autoLockTimer);
    _autoLockTimer = null;
    return;
  }
  armIdleTimer(_cachedIdleTimeoutMs);
}
