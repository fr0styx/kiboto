import '../error-text.js';
import { ApiError } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { loadLook, lookFor, wallpaperFor } from '../look.js';
import { escapeHtml } from '../utils.js';
/**
 * Lazy visual & progressive helpers for the Login and Lock screens (0 bytes on signed-in first load).
 * Handles the top server/transport trust pill, light/dark preview toggle, theme-synced wallpaper, and Passkey Conditional UI.
 */
import '../styles/login-chrome-lazy.css';
import { passkeysAvailable } from '../passkeys-check.js';
import { collectionFor, collectionPicture } from './look-collections.js';
import { CHOICE_KEY, LOGIN_BG_KEY, resolvePublicWallpaperUrl, syncLiveLayer } from './wallpapers.js';

let _conditionalPkAbort = null;
const LOGIN_BG_RE =
  /^(?:\/wallpapers\/[a-z0-9-]+\.(?:svg|webp)|\/api\/wallpapers\/download\/[\w.%!'()*~-]+(?:\?[\w.%=&-]*)?)$/;
const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1', '::1', '[::1]', '0.0.0.0']);

let _serverLoginBg = '';
let _signinLookListenerBound = false;
let _loginThemeToggleSeq = 0;

function isLocalHost(host) {
  const h = String(host || '').toLowerCase();
  return (
    !h ||
    h === 'localhost' ||
    h === '::1' ||
    h === '[::1]' ||
    /\.(local|lan|home|ts\.net)$/.test(h) ||
    /^(127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(h)
  );
}

/** Validates a public pre-auth login background URL (/wallpapers/* or /api/wallpapers/download/*). */
export function isValidLoginBg(url) {
  return typeof url === 'string' && LOGIN_BG_RE.test(url);
}

function readStorage(key) {
  try {
    return localStorage.getItem(key) || '';
  } catch {
    return '';
  }
}

/** Resolves the public pre-auth wallpaper URL (or 'none' for theme gradient only) for the sign-in screen. */
export function resolveLoginWallpaper(username = '') {
  const activeUrl = readStorage('kiboto_active_wallpaper_url');
  const personWp = username ? wallpaperFor(username) : null;

  // 1. Explicit Sign-in screen background chosen inside Settings -> Look
  const rawLoginOverride = personWp ? personWp.loginWp : readStorage(LOGIN_BG_KEY);
  const resolvedOverride = resolvePublicWallpaperUrl(rawLoginOverride, activeUrl);
  if (resolvedOverride === 'none' || isValidLoginBg(resolvedOverride)) return resolvedOverride;

  // 2. Follow the user's active desktop / theme wallpaper
  const rawDesktopChoice = personWp ? personWp.wp : readStorage(CHOICE_KEY);
  const resolvedDesktop = resolvePublicWallpaperUrl(rawDesktopChoice, activeUrl);
  if (resolvedDesktop === 'none' || isValidLoginBg(resolvedDesktop)) return resolvedDesktop;

  // 3. Cached public desktop wallpaper URL (never /api/wallpapers/mine/* when signed out)
  if (!personWp && isValidLoginBg(activeUrl)) return activeUrl;

  // 4. Collection theme's signature wallpaper when a Collection look is active
  const activeLook = (username && lookFor(username)) || loadLook();
  if (activeLook?.theme && collectionFor(activeLook.theme)) {
    return `/wallpapers/${collectionPicture(activeLook.theme)}.webp`;
  }

  // 5. Server-supplied household built-in preset fallback
  if (isValidLoginBg(_serverLoginBg)) return _serverLoginBg;

  return 'none';
}

/** Resolves the best display hostname for the sign-in heading and top trust pill. */
export function resolveLoginHostname(serverHostname = '') {
  const direct = String(serverHostname || '').trim();
  if (direct) return direct;
  let cached = '';
  try {
    cached = (localStorage.getItem('kiboto_box_name') || localStorage.getItem('kiboto_server_name') || '').trim();
  } catch {
    /* storage unavailable */
  }
  if (cached) return cached;
  const locHost = typeof window !== 'undefined' ? String(window.location?.hostname || '').trim() : '';
  if (locHost && !LOOPBACK_HOSTS.has(locHost.toLowerCase())) return locHost;
  return 'Kiboto';
}

/** Applies a public wallpaper URL or plain theme gradient ('none') behind the login screen. */
export function applyLoginWallpaper(value) {
  const earlyWp = document.getElementById('kiboto-wallpaper-early-style');
  if (earlyWp && earlyWp.parentNode) earlyWp.parentNode.removeChild(earlyWp);
  const wpLayer = document.getElementById('desktop-wallpaper');
  if (!wpLayer) return;

  const overlay = document.getElementById('login-overlay');
  if (isValidLoginBg(value)) {
    wpLayer.style.display = 'block';
    wpLayer.style.setProperty('background-image', `url('${value}')`);
    wpLayer.style.setProperty('background-size', 'cover');
    wpLayer.style.setProperty('background-position', 'center center');
    wpLayer.style.setProperty('background-repeat', 'no-repeat');
    wpLayer.dataset.loginBg = value;
    overlay?.classList.add('has-wallpaper');
    document.documentElement.classList.add('has-login-wp');
    if (document.documentElement.classList.contains('auth-required')) {
      document.body?.style.removeProperty('background-image');
    }
    syncLiveLayer(wpLayer, value);
    return;
  }
  // Theme gradient only ('none' or empty)
  wpLayer.style.removeProperty('background-image');
  wpLayer.style.display = 'none';
  wpLayer.dataset.loginBg = 'none';
  overlay?.classList.remove('has-wallpaper');
  document.documentElement.classList.remove('has-login-wp');
  syncLiveLayer(wpLayer, '');
  if (document.documentElement.classList.contains('auth-required')) {
    document.body?.style.removeProperty('background-image');
  }
}

/** Records the server-supplied built-in household wallpaper fallback and refreshes the login stage. */
export function applyServerLoginBg(url) {
  _serverLoginBg = isValidLoginBg(url) ? url : '';
  if (document.documentElement.classList.contains('auth-required')) {
    syncLoginWallpaper();
  }
}

/** Syncs the login background layer to the active theme/user wallpaper (or Look override). */
export function syncLoginWallpaper(username = '') {
  if (!_signinLookListenerBound) {
    _signinLookListenerBound = true;
    KibotoEventBus.on?.('signin:look-changed', (detail) => {
      if (document.documentElement.classList.contains('auth-required')) {
        syncLoginWallpaper(detail?.username || '');
      }
    });
  }
  if (!document.documentElement.classList.contains('auth-required')) return;
  const userInput = /** @type {HTMLInputElement | null} */ (document.getElementById('login-username'));
  const targetUser = username || userInput?.value?.trim() || '';
  applyLoginWallpaper(resolveLoginWallpaper(targetUser));
}

/** Removes login-only wallpaper overrides upon sign-in (preserving matching desktop wallpaper to avoid flash). */
export function clearLoginWallpaperOverride() {
  const wpLayer = document.getElementById('desktop-wallpaper');
  const activeUrl = readStorage('kiboto_active_wallpaper_url');
  const loginBg = wpLayer?.dataset?.loginBg || '';
  const sameAsDesktop = Boolean(loginBg && loginBg !== 'none' && loginBg === activeUrl);
  const earlyWp = document.getElementById('kiboto-wallpaper-early-style');
  if (earlyWp && earlyWp.parentNode && !sameAsDesktop) {
    earlyWp.parentNode.removeChild(earlyWp);
  }
  document.getElementById('login-overlay')?.classList.remove('has-wallpaper');
  document.documentElement.classList.remove('has-login-wp');
  if (wpLayer && wpLayer.dataset.loginBg) {
    delete wpLayer.dataset.loginBg;
    if (!sameAsDesktop) {
      wpLayer.style.removeProperty('background-image');
      wpLayer.style.removeProperty('background-size');
      wpLayer.style.removeProperty('background-position');
      wpLayer.style.removeProperty('background-repeat');
      wpLayer.style.removeProperty('display');
      syncLiveLayer(wpLayer, '');
    }
  }
}

/** Syncs the "or" divider visibility based on whether passkey or SSO buttons are shown. */
export function syncAltDivider() {
  const divider = document.getElementById('login-alt-divider');
  if (!divider) return;
  const pk = document.getElementById('login-passkey-btn');
  const sso = document.getElementById('login-sso-btn');
  divider.hidden = !((pk && !pk.hidden) || (sso && !sso.hidden));
}

/** Updates the top identity/trust pill, heading hostname, and bottom utility controls from cached hints. */
export function paintLoginChrome(labels) {
  const nameEl = document.getElementById('login-server-name');
  const headingEl = document.getElementById('login-heading');
  const editionEl = document.getElementById('login-edition');
  const editionSep = document.getElementById('login-edition-sep');
  const transportEl = document.getElementById('login-transport-txt');

  const hostLabel = resolveLoginHostname();
  let edition = '';
  try {
    edition = localStorage.getItem('kiboto_edition') || '';
  } catch {
    /* storage unavailable */
  }
  if (nameEl) nameEl.textContent = hostLabel;
  if (headingEl) headingEl.textContent = hostLabel;
  if (editionEl && editionSep) {
    editionEl.textContent = edition;
    editionEl.hidden = !edition;
    editionSep.hidden = !edition;
  }
  if (transportEl && typeof window !== 'undefined') {
    const https = window.location?.protocol === 'https:';
    transportEl.textContent = https
      ? isLocalHost(window.location?.hostname)
        ? labels.localHttps
        : labels.https
      : labels.local;
  }

  const themeBtn = document.getElementById('login-theme-toggle');
  const themeLbl = document.getElementById('login-theme-label');
  const isLight = Boolean(
    document.body?.classList.contains('theme-light') || document.documentElement.classList.contains('kb-light-first')
  );
  if (themeBtn) themeBtn.setAttribute('aria-pressed', String(isLight));
  if (themeLbl) themeLbl.textContent = isLight ? labels.dark : labels.light;
  syncAltDivider();
}

/** Binds the light/dark preview toggle button on the login screen. */
export function bindLoginThemeToggle(getLabels) {
  const btn = document.getElementById('login-theme-toggle');
  if (!btn || btn.dataset.bound) return;
  btn.dataset.bound = '1';
  btn.addEventListener('click', () => {
    const seq = ++_loginThemeToggleSeq;
    const isLightNow = Boolean(
      document.body?.classList.contains('theme-light') || document.documentElement.classList.contains('kb-light-first')
    );
    const nextLight = !isLightNow;
    const cs = document.querySelector('meta[name="color-scheme"]');
    const applyModeClasses = () => {
      document.body?.classList.toggle('theme-light', nextLight);
      document.documentElement.classList.toggle('kb-light-first', nextLight);
      if (cs) cs.setAttribute('content', nextLight ? 'light' : 'dark');
    };
    const readyNow = Boolean(!nextLight || document.head?.querySelector('link[rel="stylesheet"][href*="light-lazy-"]'));
    if (readyNow) {
      applyModeClasses();
      paintLoginChrome(getLabels());
    } else {
      btn.setAttribute('aria-pressed', 'true');
    }
    import('../look.js')
      .then(async ({ applyLook, ensureLightSheet, loadLook, storeLook }) => {
        if (nextLight && ensureLightSheet) await ensureLightSheet(document);
        if (seq !== _loginThemeToggleSeq) return;
        const next = { ...loadLook(), mode: nextLight ? 'light' : 'dark' };
        storeLook(next);
        if (nextLight) applyModeClasses();
        applyLook(next, document);
        paintLoginChrome(getLabels());
        syncLoginWallpaper();
      })
      .catch(() => {});
  });
}

/** Aborts any pending Passkey Conditional UI request. */
export function abortConditional() {
  if (!_conditionalPkAbort) return;
  try {
    _conditionalPkAbort.abort();
  } catch {
    /* already aborted */
  }
  _conditionalPkAbort = null;
}

/** Starts guarded Passkey Conditional UI when supported by the browser. */
export async function runConditionalPasskey({ onSuccess, isBusy }) {
  if (_conditionalPkAbort || isBusy()) return false;
  if (!document.documentElement.classList.contains('auth-required')) return false;
  if (!passkeysAvailable()) return false;
  if (
    typeof PublicKeyCredential === 'undefined' ||
    typeof PublicKeyCredential.isConditionalMediationAvailable !== 'function'
  ) {
    return false;
  }
  let ok;
  try {
    ok = Boolean(await PublicKeyCredential.isConditionalMediationAvailable());
  } catch {
    ok = false;
  }
  if (!ok || _conditionalPkAbort || !document.documentElement.classList.contains('auth-required')) return false;

  const ac = new AbortController();
  _conditionalPkAbort = ac;
  const remember = /** @type {HTMLInputElement | null} */ (document.getElementById('login-remember-me'));
  try {
    const { passkeyConditionalSignIn } = await import('../passkeys.js');
    const data = await passkeyConditionalSignIn({
      rememberMe: remember ? remember.checked : true,
      signal: ac.signal,
    });
    if (ac.signal.aborted || !data) return false;
    if (_conditionalPkAbort === ac) _conditionalPkAbort = null;
    onSuccess(data);
    return true;
  } catch {
    if (_conditionalPkAbort === ac) _conditionalPkAbort = null;
    return false;
  }
}

/** Wires Show/Hide password toggle and Caps Lock indicator for a password input. */
export function bindPasswordField(inputId, toggleId, capsId, getLabels) {
  const input = /** @type {HTMLInputElement | null} */ (document.getElementById(inputId));
  const toggle = document.getElementById(toggleId);
  const caps = document.getElementById(capsId);
  if (toggle && input && !toggle.dataset.bound) {
    toggle.dataset.bound = '1';
    toggle.addEventListener('click', () => {
      const reveal = input.type === 'password';
      input.type = reveal ? 'text' : 'password';
      toggle.classList.toggle('is-revealed', reveal);
      toggle.setAttribute('aria-pressed', String(reveal));
      const lbl = getLabels();
      toggle.setAttribute('aria-label', reveal ? lbl.hidePw : lbl.showPw);
      input.focus();
    });
  }
  if (input && caps && !input.dataset.capsBound) {
    input.dataset.capsBound = '1';
    const checkCaps = (ev) => {
      if (typeof ev.getModifierState === 'function') caps.hidden = !ev.getModifierState('CapsLock');
    };
    input.addEventListener('keydown', checkCaps);
    input.addEventListener('keyup', checkCaps);
    input.addEventListener('blur', () => {
      caps.hidden = true;
    });
  }
}

let _kibErrTimer = null;

/** Briefly triggers the Kib mascot error shake on #login-overlay. */
export function pulseKibError() {
  const overlay = document.getElementById('login-overlay');
  if (!overlay) return;
  clearTimeout(_kibErrTimer);
  overlay.classList.remove('is-error');
  overlay.classList.add('is-error');
  _kibErrTimer = setTimeout(() => overlay.classList.remove('is-error'), 400);
}

/** Resets a password input back to masked state and hides any Caps Lock hint. */
export function resetPasswordField(inputId, toggleId, capsId) {
  const input = /** @type {HTMLInputElement | null} */ (document.getElementById(inputId));
  const toggle = document.getElementById(toggleId);
  const caps = document.getElementById(capsId);
  if (input) input.type = 'password';
  if (toggle) {
    toggle.classList.remove('is-revealed');
    toggle.setAttribute('aria-pressed', 'false');
  }
  if (caps) caps.hidden = true;
}

/** Renders account chooser tiles with zero inline styles and wires selection callbacks. */
export function renderUserTiles(users, container, onPick) {
  container.innerHTML = users
    .map((u) => {
      const letter = (u.display_name?.[0] || u.username?.[0] || 'U').toUpperCase();
      return `<button type="button" class="login-user-card" data-username="${escapeHtml(u.username)}" data-display="${escapeHtml(u.display_name || u.username)}"><div class="lgn-card-avatar">${escapeHtml(letter)}</div><div class="lgn-card-meta"><div class="lgn-card-name">${escapeHtml(u.display_name || u.username)}</div><div class="lgn-card-handle">@${escapeHtml(u.username)}</div></div><div class="lgn-card-arrow" aria-hidden="true">➔</div></button>`;
    })
    .join('');
  container.querySelectorAll('.login-user-card').forEach((card) => {
    card.addEventListener('click', () => {
      const el = /** @type {HTMLElement} */ (card);
      onPick(el.dataset.username, el.dataset.display);
    });
  });
}

/** Confirms a pending network address trial from the ?keep-network= query link. */
export async function confirmKeepNetwork(win, key) {
  let kept;
  try {
    const res = await win.fetch('/api/network/host/keep', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ canary_id: key }),
    });
    kept = res.ok && Boolean((await res.json()).kept);
  } catch {
    kept = false;
  }
  return kept;
}

/** Executes /api/auth/login and returns { kind: 'ok'|'mfa'|'err', data?, msg? }. */
export async function runLoginRequest({ username, password, rememberMe, msgs }) {
  try {
    const res = await window.fetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password, remember_me: rememberMe }),
      credentials: 'include',
    });
    const data = await res.json();
    if (res.ok && data.status === 'mfa_required' && data.mfa_token) return { kind: 'mfa', data };
    if (res.ok && (data.status === 'ok' || data.token)) return { kind: 'ok', data };
    let msg = res.status === 401 ? msgs.invalid : ApiError.fromBody(res.status, data).message || msgs.invalid;
    if (res.status === 429) {
      const retry = parseInt(res.headers.get('Retry-After') || '0', 10);
      msg = msgs.tooMany(Math.max(retry, 1));
    }
    return { kind: 'err', msg };
  } catch {
    return { kind: 'err', msg: msgs.network };
  }
}

/** Executes /api/auth/mfa/challenge or /api/auth/unlock for the second step. */
export async function runMfaRequest({ url, headers, payload, msgs }) {
  try {
    const res = await window.fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...headers },
      credentials: 'include',
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (res.ok && data.status === 'ok') return { kind: 'ok', data };
    return { kind: 'err', msg: msgs.failed(ApiError.fromBody(res.status, data).message) };
  } catch (err) {
    return { kind: 'err', msg: msgs.error(/** @type {any} */ (err).message) };
  }
}

/** Executes /api/auth/unlock with the person's password. */
export async function runUnlockRequest({ password, headers, msgs }) {
  try {
    const res = await window.fetch('/api/auth/unlock', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...headers },
      body: JSON.stringify({ password }),
      credentials: 'include',
    });
    const data = await res.json();
    if (res.ok && data.status === 'mfa_required') return { kind: 'mfa', data };
    if (res.ok && data.status === 'ok') return { kind: 'ok', data };
    const retry = parseInt(res.headers?.get?.('Retry-After') || String(data.retry_after || 0), 10) || 0;
    const msg =
      res.status === 429 && retry
        ? msgs.tooMany(retry)
        : res.status === 429 && data.detail
          ? ApiError.fromBody(res.status, data).message
          : msgs.wrong;
    return { kind: 'err', msg };
  } catch {
    return { kind: 'err', msg: msgs.conn };
  }
}
