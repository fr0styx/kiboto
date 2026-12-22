/**
 * Kiboto Authentication & Lock Screen Component
 * Handles Dual-Mode Login, MFA/TOTP Challenge Interception, and Inactivity Auto-Lock.
 */
import { ApiError, auth, pageHeaders } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { t } from '../i18n.js';
import { state } from '../state.js';
import { escapeHtml } from '../utils.js';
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

function ensureSsoLogin() {
  if (_ssoLoaded) return;
  _ssoLoaded = true;
  import('./sso.js')
    .then((m) => m.initSsoLogin())
    .then((ok) => {
      if (ok === false) _ssoLoaded = false;
    })
    .catch(() => {
      _ssoLoaded = false;
    }); // M6
}

const DEFAULT_IDLE_TIMEOUT_MS = 4 * 60 * 60 * 1000; // 4 hours default (can be set to Never / 7d in UI)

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
  const loginBtn = document.getElementById('login-btn');
  const loginPwd = document.getElementById('login-password');
  if (!auth.hasToken?.() || (typeof window !== 'undefined' && window.location.search.includes('sso_error='))) {
    ensureSsoLogin();
  }
  const loginUser = /** @type {HTMLInputElement} */ (document.getElementById('login-username'));

  // Handle auth:required
  KibotoEventBus.on('auth:required', () => {
    document.documentElement.classList.remove('has-auth-session');
    document.documentElement.classList.add('auth-required');
    if (overlay) {
      overlay.style.removeProperty('opacity');
      overlay.style.display = 'flex';
      ensureSsoLogin();
      if (!_formDrawn) {
        _formDrawn = true;
        renderLoginChooser();
      }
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

  // Selected user card click / change account handlers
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
    userSelectedCard.addEventListener('mouseenter', () => {
      userSelectedCard.style.background = 'var(--role-primary-selected-hover, rgba(51,205,184,0.18))';
      userSelectedCard.style.borderColor = 'var(--role-primary, rgba(79,216,196,0.5))';
    });
    userSelectedCard.addEventListener('mouseleave', () => {
      userSelectedCard.style.background = 'var(--role-primary-selected, rgba(51,205,184,0.1))';
      userSelectedCard.style.borderColor = 'var(--kb-stroke-4, rgba(79,216,196,0.3))';
    });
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
      if (isRecovery) {
        codeInput.placeholder = t('ui.6_digit_code_e_g', '6-Digit Code (e.g. 123456)');
        codeInput.maxLength = 6;
        btnToggleRecovery.textContent = t('ui.use_8_character_recovery_code', 'Use 8-character recovery code');
      } else {
        codeInput.placeholder = t('ui.8_char_recovery_code_xxxx', '8-Char recovery code (xxxx-xxxx)');
        codeInput.maxLength = 10;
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
    passkeyBtn.addEventListener('click', () => signInWithPasskey(''));
  }
  const usePasskey = document.getElementById('mfa-use-passkey');
  if (usePasskey) {
    usePasskey.addEventListener('click', (e) => {
      e.preventDefault();
      signInWithPasskey(_pendingMfaToken || '');
    });
  }

  // The credentials step is a real form (for password managers); sign-in runs from the
  // button and Enter handlers, so the browser's own submit never reloads the page.
  const credsForm = document.getElementById('login-step-credentials');
  if (credsForm && credsForm.tagName === 'FORM') {
    credsForm.addEventListener('submit', (e) => e.preventDefault());
  }

  // Login form submit
  if (loginBtn) {
    loginBtn.addEventListener('click', () => doLogin());
  }
  if (loginPwd) {
    loginPwd.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') doLogin();
    });
  }
  if (loginUser) {
    loginUser.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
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
  let kept;
  try {
    const res = await win.fetch('/api/network/host/keep', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ canary_id: key }),
    });
    kept = res.ok && Boolean((await res.json()).kept);
  } catch (e) {
    kept = false; // said below
  }
  showToast(
    kept
      ? t('net.trial_kept', 'The new network settings are kept.')
      : t('net.trial_over', 'These network settings were not kept: the trial was already over.'),
    kept ? 'success' : 'error'
  );
  return kept;
}

/** Says on the sign-in page where the first-time password is found, while nobody has signed in yet. */
export async function showFirstRunHint() {
  const line = document.getElementById('login-first-run');
  if (!line) return;
  let state;
  try {
    const res = await window.fetch('/api/auth/first-run');
    state = res.ok ? await res.json() : null;
  } catch (e) {
    state = null; // the page works without the hint
  }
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
      if (!settled()) setLoginMode('manual', { focus: focus() });
      return;
    }

    // Render user tiles
    chooserContainer.innerHTML = users
      .map((u) => {
        const letter = (u.display_name?.[0] || u.username?.[0] || 'U').toUpperCase();
        return `
        <button type="button" class="login-user-card" data-username="${escapeHtml(u.username)}" data-display="${escapeHtml(u.display_name || u.username)}">
          <div style="width:36px; height:36px; border-radius:50%; background:linear-gradient(135deg, var(--role-primary, #0a7a70), var(--role-primary-pressed, #08695f)); display:flex; align-items:center; justify-content:center; font-weight:800; color:var(--role-on-primary, #fff); font-size:14px; border:1px solid var(--kb-line-20);">
            ${escapeHtml(letter)}
          </div>
          <div style="text-align:left; flex:1; min-width:0;">
            <div style="font-weight:700; color:var(--kb-text-strong); font-size:13.5px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">${escapeHtml(u.display_name || u.username)}</div>
            <div style="font-size:var(--kb-fs-xs); color:var(--muted);">@${escapeHtml(u.username)}</div>
          </div>
          <div style="color:var(--muted); font-size:14px;" aria-hidden="true">➔</div>
        </button>
      `;
      })
      .join('');

    // Attach click handlers to user cards
    chooserContainer.querySelectorAll('.login-user-card').forEach((card) => {
      card.addEventListener('click', () => {
        selectUserForLogin(card.dataset.username, card.dataset.display);
      });
    });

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
  const loginUser = /** @type {HTMLInputElement} */ (document.getElementById('login-username'));
  const loginPwd = document.getElementById('login-password');
  const manualFields = document.getElementById('login-manual-fields');
  const btnToggleManual = document.getElementById('login-toggle-manual');

  if (loginUser) loginUser.value = username;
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
  const loginUser = /** @type {HTMLInputElement} */ (document.getElementById('login-username'));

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
    if (btnToggleChooser) btnToggleChooser.style.display = 'block';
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
}

async function doLogin() {
  const loginBtn = document.getElementById('login-btn');
  const loginPwd = /** @type {HTMLInputElement} */ (document.getElementById('login-password'));
  const loginUser = document.getElementById('login-username');
  const rememberMe = /** @type {HTMLInputElement} */ (document.getElementById('login-remember-me'));

  if (!loginPwd) return;

  const username = _selectedUser ? _selectedUser.username : loginUser?.value?.trim() || 'admin';
  const password = loginPwd.value;
  const isRemembered = rememberMe ? rememberMe.checked : true;

  _showLoginError('');
  if (loginBtn) loginBtn.textContent = t('login.authenticating', 'Signing in…');

  try {
    const res = await window.fetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        username,
        password,
        remember_me: isRemembered,
      }),
      credentials: 'include',
    });

    const data = await res.json();

    // Check if 2FA challenge is required
    if (res.ok && data.status === 'mfa_required' && data.mfa_token) {
      _pendingMfaToken = data.mfa_token;
      showMfaChallengeView(username);
      showSecondStepChoices(data);
      if (loginBtn) loginBtn.textContent = t('login.btn', 'Sign in');
      return;
    }

    if (res.ok && (data.status === 'ok' || data.token)) {
      if (loginBtn) loginBtn.textContent = t('login.btn', 'Sign in');
      loginPwd.value = '';
      finishSignIn(data);
    } else {
      // The message stays on screen and is announced (role="alert") until the next attempt.
      // in the reader's language: what the server said, or what its error code means (OS9-UI-6)
      let msg =
        res.status === 401
          ? t('login.invalid_msg', 'Wrong username or password.')
          : ApiError.fromBody(res.status, data).message || t('login.invalid_msg', 'Wrong username or password.');
      if (res.status === 429) {
        const retry = parseInt(res.headers.get('Retry-After') || '0', 10);
        msg = t('login.too_many', 'Too many attempts. Try again in {seconds} s.', { seconds: Math.max(retry, 1) });
      }
      _showLoginError(msg);
      if (loginBtn) loginBtn.textContent = t('login.btn', 'Sign in');
    }
  } catch (e) {
    _showLoginError(t('login.error_network', "Couldn't reach Kiboto. Check the connection and try again."));
    if (loginBtn) loginBtn.textContent = t('login.btn', 'Sign in');
  }
}

/** After a good sign-in (password, code or passkey): keep the session, show the desktop, and open
 * the setup wizard or the two-step setup when the account needs it. */
export function finishSignIn(data) {
  const overlay = document.getElementById('login-overlay');
  const dock = document.getElementById('os-dock-container');
  const wasLocked = _isLocked;
  if (wasLocked) {
    // a passkey as the unlock's second step: a new session, which is not locked
    _unlockStep = false;
    clearLockState();
    sayLock('unlocked');
  }
  if (data.token) auth.setToken(data.token, { pageKey: data.page_key });
  if (data.user) setCurrentUser(data.user);
  if (wasLocked) KibotoEventBus.emit('auth:unlocked');
  if (data.previous_signin)
    import('./last-signin.js').then((m) => m.sayLastSignIn(data.previous_signin)).catch(() => {});
  if (data.shares_note)
    // settings came back: the shared folders from other computers (Kiboto OS)
    import('./shares-after-restore.js').then((m) => m.sayAtSignIn(data.shares_note)).catch(() => {});
  document.documentElement.classList.remove('auth-required');
  document.documentElement.classList.add('has-auth-session');
  if (dock) dock.style.display = '';
  if (overlay) {
    overlay.style.transition = 'opacity 0.25s ease';
    overlay.style.opacity = '0';
    setTimeout(() => {
      overlay.style.display = 'none';
      overlay.style.opacity = '1';
    }, 250);
  }
  KibotoEventBus.emit('auth:login');
  // the setup wizard, the own-password dialog or two-step setup (SET-19)
  setTimeout(
    () => afterSignIn(data, { wizard: () => openSetupWizard(null, false), mfa: (d) => promptRequiredMfa(d) }),
    350
  );
}

/** Signs in with a passkey (RES-3): alone, or as the second step with the password step's token. */
export async function signInWithPasskey(mfaToken = '') {
  const remember = /** @type {HTMLInputElement | null} */ (document.getElementById('login-remember-me'));
  _showLoginError('');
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
    if (mfaToken) showToast(msg, 'error');
    else _showLoginError(msg);
    return false;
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
  const codeInput = /** @type {HTMLInputElement} */ (document.getElementById('mfa-challenge-code'));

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
  const codeInput = /** @type {HTMLInputElement} */ (document.getElementById('mfa-challenge-code'));
  const btnSubmit = /** @type {HTMLButtonElement} */ (document.getElementById('btn-submit-mfa'));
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

  if (btnSubmit) {
    btnSubmit.disabled = true;
    btnSubmit.textContent = t('signin.verifying', 'Checking…');
  }

  try {
    const res = await window.fetch(_unlockStep ? '/api/auth/unlock' : '/api/auth/mfa/challenge', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...pageHeaders() },
      credentials: 'include',
      body: JSON.stringify(payload),
    });

    const data = await res.json();
    if (res.ok && data.status === 'ok') {
      _unlockStep = false;
      if (data.token) auth.setToken(data.token, { pageKey: data.page_key });
      if (data.user) setCurrentUser(data.user);

      document.documentElement.classList.remove('auth-required');
      document.documentElement.classList.add('has-auth-session');
      if (dock) dock.style.display = '';

      if (overlay) {
        overlay.style.transition = 'opacity 0.25s ease';
        overlay.style.opacity = '0';
        setTimeout(() => {
          overlay.style.display = 'none';
          overlay.style.opacity = '1';
        }, 250);
      }

      _pendingMfaToken = null;
      codeInput.value = '';
      if (_isLocked) {
        clearLockState();
        resetInactivityTimer();
        sayLock('unlocked');
        KibotoEventBus.emit('auth:unlocked');
      }
      KibotoEventBus.emit('auth:login');
    } else {
      // the reason in the reader's language (OS9-UI-6)
      const detail = ApiError.fromBody(res.status, data).message;
      showToast(t('toast.2fa_verification_failed', '2FA Verification Failed: {detail}', { detail }), 'error');
      codeInput.value = '';
      codeInput.focus();
    }
  } catch (err) {
    showToast(t('toast.verification_error', 'Verification error: {error}', { error: err.message }), 'error');
  } finally {
    if (btnSubmit) {
      btnSubmit.disabled = false;
      btnSubmit.textContent = t('signin.verify', 'Verify and sign in');
    }
  }
}

// ==============================================================================
// Inactivity Auto-Lock & Manual Lock Screen Overlay
// ==============================================================================

export function initLockOverlay() {
  const unlockBtn = document.getElementById('lock-unlock-btn');
  const unlockPwd = document.getElementById('lock-password');
  const switchBtn = document.getElementById('lock-switch-btn');
  const timeoutSelect = /** @type {HTMLSelectElement} */ (document.getElementById('lock-timeout-select'));

  if (unlockBtn) unlockBtn.addEventListener('click', unlockDesktop);
  if (unlockPwd) {
    unlockPwd.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') unlockDesktop();
    });
  }
  if (switchBtn) {
    switchBtn.addEventListener('click', switchUser);
  }

  if (timeoutSelect) {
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
 * While locked, everything but the lock and sign-in screens is inert: the CSS only stops it being drawn, and parts
 * that set their own visibility (the phone's Home widgets) were still read by screen readers and reached with Tab
 * behind the lock screen (OS10-UI-15). Only what the lock made inert is let go again.
 */
export function setBehindLockInert(on, body = document.body) {
  for (const el of Array.from(body.children)) {
    if (el.id === 'lock-overlay' || el.id === 'login-overlay') continue;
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

  const pwdInput = /** @type {HTMLInputElement} */ (document.getElementById('lock-password'));
  const errorEl = document.getElementById('lock-error');
  const timeoutSelect = /** @type {HTMLSelectElement} */ (document.getElementById('lock-timeout-select'));
  if (timeoutSelect) {
    timeoutSelect.value = localStorage.getItem('kiboto_auto_lock_timeout_ms') || String(DEFAULT_IDLE_TIMEOUT_MS);
    _timeoutAtLock = timeoutSelect.value;
  }
  if (errorEl) errorEl.style.display = 'none';
  if (pwdInput) {
    pwdInput.value = '';
    setTimeout(() => pwdInput.focus(), 100);
  }

  KibotoEventBus.emit('auth:locked');
}

export async function unlockDesktop() {
  const pwdInput = /** @type {HTMLInputElement} */ (document.getElementById('lock-password'));
  const errorEl = document.getElementById('lock-error');
  const lockOverlay = document.getElementById('lock-overlay');
  const unlockBtn = /** @type {HTMLButtonElement} */ (document.getElementById('lock-unlock-btn'));

  if (!pwdInput) return;
  const password = pwdInput.value;
  if (!password) return;

  if (unlockBtn) unlockBtn.disabled = true;

  try {
    // the same person, the same session: only their password (and second step) unlocks it
    const res = await window.fetch('/api/auth/unlock', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...pageHeaders() },
      body: JSON.stringify({ password }),
      credentials: 'include',
    });

    const data = await res.json();
    if (res.ok && data.status === 'mfa_required') {
      _pendingMfaToken = data.mfa_token;
      _unlockStep = true;
      if (lockOverlay) lockOverlay.style.display = 'none';
      clearInterval(_clockInterval);
      const overlay = document.getElementById('login-overlay');
      if (overlay) {
        overlay.style.removeProperty('opacity');
        overlay.style.display = 'flex';
      }
      showSecondStepChoices(data);
      showMfaChallengeView(getCurrentUser()?.username || '');
      pwdInput.value = '';
      return;
    }

    if (res.ok && data.status === 'ok') {
      const timeoutSelect = /** @type {HTMLSelectElement} */ (document.getElementById('lock-timeout-select'));
      clearLockState();

      if (lockOverlay) {
        lockOverlay.style.transition = 'opacity 0.25s ease';
        lockOverlay.style.opacity = '0';
        setTimeout(() => {
          lockOverlay.style.display = 'none';
          lockOverlay.style.opacity = '1';
        }, 250);
      }

      if (timeoutSelect) {
        localStorage.setItem('kiboto_auto_lock_timeout_ms', timeoutSelect.value);
        if (timeoutSelect.value !== _timeoutAtLock) saveLockTimeout(timeoutSelect.value);
      }
      pwdInput.value = '';
      resetInactivityTimer();
      fetchCurrentProfile(); // a tab opened while locked knew only the lock card's part of the account
      sayLock('unlocked');
      KibotoEventBus.emit('auth:unlocked');
    } else {
      if (errorEl) {
        // too many tries: how long to wait, in the reader's language (OS9-UI-6)
        const retry = parseInt(res.headers?.get?.('Retry-After') || String(data.retry_after || 0), 10) || 0;
        errorEl.textContent =
          res.status === 429 && retry
            ? t('login.too_many', 'Too many attempts. Try again in {seconds} s.', { seconds: retry })
            : res.status === 429 && data.detail
              ? ApiError.fromBody(res.status, data).message
              : t('ui.incorrect_password', 'Incorrect password');
        errorEl.style.display = 'block';
      }
      pwdInput.select();
    }
  } catch (err) {
    if (errorEl) {
      errorEl.textContent = t('ui.connection_error', 'Connection error');
      errorEl.style.display = 'block';
    }
  } finally {
    if (unlockBtn) unlockBtn.disabled = false;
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

  const loginPwd = /** @type {HTMLInputElement} */ (document.getElementById('login-password'));
  if (loginPwd) loginPwd.value = '';
  // the person who left is not the one signing in next (with no people list the form shows as it is)
  const loginUser = /** @type {HTMLInputElement} */ (document.getElementById('login-username'));
  if (loginUser) loginUser.value = '';

  document.documentElement.classList.remove('has-auth-session');
  document.documentElement.classList.add('auth-required');

  const overlay = document.getElementById('login-overlay');
  const dock = document.getElementById('os-dock-container');
  if (overlay) {
    overlay.style.removeProperty('opacity');
    overlay.style.display = 'flex';
    ensureSsoLogin();
    _formDrawn = true;
    renderLoginChooser({ forceChooser: true });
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
  if (!_isLocked) await saveLastChanges();
  await endSession();
  forgetLock();
  showSignIn();
  const lockOverlay = document.getElementById('lock-overlay');
  if (lockOverlay) lockOverlay.style.display = 'none';
  KibotoEventBus.emit('auth:logout');
}

export async function logout() {
  await saveLastChanges();
  forgetLock();
  await endSession();
  showSignIn();
  KibotoEventBus.emit('auth:logout');
  KibotoEventBus.emit('auth:required');
}

// Inactivity Idle Tracker
function initInactivityTracker() {
  if (isLcdMode()) return;
  const events = ['mousemove', 'mousedown', 'keydown', 'touchstart', 'scroll'];
  events.forEach((evt) => {
    window.addEventListener(evt, resetInactivityTimer, { passive: true });
  });
  resetInactivityTimer();
}

function resetInactivityTimer() {
  if (_isLocked || isLcdMode()) return;
  clearTimeout(_autoLockTimer);

  const timeoutMs = parseInt(localStorage.getItem('kiboto_auto_lock_timeout_ms') || `${DEFAULT_IDLE_TIMEOUT_MS}`, 10);
  if (timeoutMs > 0) {
    _autoLockTimer = setTimeout(() => {
      // Don't auto-lock if login screen is currently active
      if (!document.documentElement.classList.contains('auth-required')) {
        lockDesktop();
      }
    }, timeoutMs);
  }
}
