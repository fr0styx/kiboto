import { ApiError } from '../api.js';
import { escapeHtml } from '../utils.js';
/**
 * Lazy visual & progressive helpers for the Login and Lock screens (0 bytes on signed-in first load).
 * Handles the top server/transport trust pill, light/dark preview toggle, and Passkey Conditional UI.
 */
import '../styles/login-chrome-lazy.css';
import { passkeysAvailable } from '../passkeys-check.js';

let _conditionalPkAbort = null;
const LOGIN_BG_STORAGE = 'kiboto_login_wallpaper';
const LOGIN_BG_RE = /^\/wallpapers\/[a-z0-9-]+\.(?:svg|webp)$/;
const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1', '::1', '[::1]', '0.0.0.0']);
const BG_CATEGORIES = /** @type {const} */ (['all', 'scenic', 'gradient', 'live', 'cyber', 'oled']);

let _serverLoginBg = '';
let _bgCatalog = null;
let _bgActiveCat = 'all';
let _bgGetLabels = null;
let _bgDocBound = false;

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

/** Validates a built-in login background URL under /wallpapers/. */
export function isValidLoginBg(url) {
  return typeof url === 'string' && LOGIN_BG_RE.test(url);
}

function readStoredLoginBg() {
  try {
    const raw = localStorage.getItem(LOGIN_BG_STORAGE) || '';
    if (raw === 'none' || isValidLoginBg(raw)) return raw;
  } catch {
    /* storage unavailable */
  }
  return '';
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

/** Applies a built-in wallpaper, plain ('none'), or default ('') behind the login screen. */
export function applyLoginWallpaper(value) {
  const earlyWp = document.getElementById('kiboto-wallpaper-early-style');
  if (earlyWp && earlyWp.parentNode) earlyWp.parentNode.removeChild(earlyWp);
  const wpLayer = document.getElementById('desktop-wallpaper');
  if (!wpLayer) return;

  if (value === 'none') {
    wpLayer.style.setProperty('background-image', 'none');
    wpLayer.style.display = 'none';
    wpLayer.dataset.loginBg = 'none';
    if (document.documentElement.classList.contains('auth-required')) {
      document.body?.style.removeProperty('background-image');
    }
    return;
  }
  if (isValidLoginBg(value)) {
    wpLayer.style.display = 'block';
    wpLayer.style.setProperty('background-image', `url('${value}')`);
    wpLayer.style.setProperty('background-size', 'cover');
    wpLayer.style.setProperty('background-position', 'center center');
    wpLayer.style.setProperty('background-repeat', 'no-repeat');
    wpLayer.dataset.loginBg = value;
    return;
  }
  if (_serverLoginBg) {
    applyLoginWallpaper(_serverLoginBg);
    return;
  }
  if (wpLayer.dataset.loginBg) {
    wpLayer.style.removeProperty('background-image');
    wpLayer.style.removeProperty('background-size');
    wpLayer.style.removeProperty('background-position');
    wpLayer.style.removeProperty('background-repeat');
    wpLayer.style.removeProperty('display');
    delete wpLayer.dataset.loginBg;
  }
}

/** Applies the server-supplied built-in login background if the browser has no saved choice. */
export function applyServerLoginBg(url) {
  _serverLoginBg = isValidLoginBg(url) ? url : '';
  if (_serverLoginBg && !readStoredLoginBg() && document.documentElement.classList.contains('auth-required')) {
    applyLoginWallpaper(_serverLoginBg);
  }
}

/** Syncs the login-only background layer when the login screen is shown. */
export function syncLoginWallpaper() {
  if (!document.documentElement.classList.contains('auth-required')) return;
  const stored = readStoredLoginBg();
  if (stored) applyLoginWallpaper(stored);
  else if (_serverLoginBg) applyLoginWallpaper(_serverLoginBg);
}

/** Closes the background picker and removes login-only wallpaper overrides upon sign-in. */
export function clearLoginWallpaperOverride() {
  closeBgPopover(false);
  const wpLayer = document.getElementById('desktop-wallpaper');
  const hadLoginBg = Boolean(wpLayer?.dataset?.loginBg || readStoredLoginBg());
  if (hadLoginBg) {
    const earlyWp = document.getElementById('kiboto-wallpaper-early-style');
    if (earlyWp && earlyWp.parentNode) earlyWp.parentNode.removeChild(earlyWp);
  }
  if (wpLayer && wpLayer.dataset.loginBg) {
    wpLayer.style.removeProperty('background-image');
    wpLayer.style.removeProperty('background-size');
    wpLayer.style.removeProperty('background-position');
    wpLayer.style.removeProperty('background-repeat');
    wpLayer.style.removeProperty('display');
    delete wpLayer.dataset.loginBg;
  }
}

function closeBgPopover(restoreFocus = false) {
  const popover = document.getElementById('login-bg-popover');
  const toggle = document.getElementById('login-bg-toggle');
  if (popover && !popover.hidden) {
    popover.hidden = true;
  }
  if (toggle) {
    toggle.setAttribute('aria-expanded', 'false');
    if (restoreFocus) toggle.focus();
  }
}

function renderBgPopover() {
  const popover = document.getElementById('login-bg-popover');
  if (!popover || !_bgCatalog) return;
  const labels = _bgGetLabels ? _bgGetLabels() : {};
  const stored = readStoredLoginBg();

  const head = document.createElement('div');
  head.className = 'lgn-bg-head';

  const title = document.createElement('h2');
  title.id = 'login-bg-title';
  title.className = 'lgn-bg-title';
  title.textContent = labels.bgTitle || '';

  const actions = document.createElement('div');
  actions.className = 'lgn-bg-actions';

  const makeChip = (choice, text, active) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = active ? 'lgn-bg-chip is-active' : 'lgn-bg-chip';
    btn.dataset.bgChoice = choice;
    btn.setAttribute('aria-pressed', String(active));
    btn.textContent = text;
    btn.addEventListener('click', () => {
      try {
        if (choice) localStorage.setItem(LOGIN_BG_STORAGE, choice);
        else localStorage.removeItem(LOGIN_BG_STORAGE);
      } catch {
        /* storage unavailable */
      }
      applyLoginWallpaper(choice);
      renderBgPopover();
    });
    return btn;
  };

  actions.append(
    makeChip('', labels.bgDefault || '', !stored),
    makeChip('none', labels.bgPlain || '', stored === 'none')
  );

  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'lgn-bg-close';
  closeBtn.setAttribute('aria-label', labels.bgClose || '');
  closeBtn.textContent = '×';
  closeBtn.addEventListener('click', () => closeBgPopover(true));
  actions.append(closeBtn);

  head.append(title, actions);

  const cats = document.createElement('div');
  cats.className = 'lgn-bg-cats';
  const catLabels = labels.bgCats || {};
  for (const cat of BG_CATEGORIES) {
    const active = _bgActiveCat === cat;
    const pill = document.createElement('button');
    pill.type = 'button';
    pill.className = active ? 'lgn-bg-cat is-active' : 'lgn-bg-cat';
    pill.dataset.bgCat = cat;
    pill.setAttribute('aria-pressed', String(active));
    pill.textContent = catLabels[cat] || cat;
    pill.addEventListener('click', () => {
      _bgActiveCat = cat;
      renderBgPopover();
    });
    cats.append(pill);
  }

  const grid = document.createElement('div');
  grid.className = 'lgn-bg-grid';
  const list = _bgActiveCat === 'all' ? _bgCatalog : _bgCatalog.filter((wp) => wp.category === _bgActiveCat);
  for (const wp of list) {
    const url = `/wallpapers/${wp.file}`;
    if (!isValidLoginBg(url)) continue;
    const active = stored === url;
    const tile = document.createElement('button');
    tile.type = 'button';
    tile.className = active ? 'lgn-bg-tile is-active' : 'lgn-bg-tile';
    tile.dataset.bgUrl = url;
    tile.setAttribute('aria-pressed', String(active));

    const img = document.createElement('img');
    img.className = 'lgn-bg-thumb';
    img.src = url;
    img.alt = '';
    img.loading = 'lazy';
    img.decoding = 'async';

    const name = document.createElement('span');
    name.className = 'lgn-bg-name';
    name.textContent = labels.presetName ? labels.presetName(wp) : wp.fallbackName;

    tile.append(img, name);
    tile.addEventListener('click', () => {
      try {
        localStorage.setItem(LOGIN_BG_STORAGE, url);
      } catch {
        /* storage unavailable */
      }
      applyLoginWallpaper(url);
      renderBgPopover();
    });
    grid.append(tile);
  }

  popover.replaceChildren(head, cats, grid);
}

/** Binds the lazy built-in login background picker button and popover. */
export function bindLoginBgPicker(getLabels) {
  _bgGetLabels = getLabels;
  const toggle = document.getElementById('login-bg-toggle');
  if (!toggle || toggle.dataset.bound) return;
  toggle.dataset.bound = '1';

  toggle.addEventListener('click', async () => {
    const popover = document.getElementById('login-bg-popover');
    if (!popover) return;
    if (!popover.hidden) {
      closeBgPopover(false);
      return;
    }
    if (!_bgCatalog) {
      try {
        const mod = await import('./wallpaper-presets.js');
        _bgCatalog = mod.BUILTIN_WALLPAPERS;
      } catch {
        return;
      }
    }
    renderBgPopover();
    popover.hidden = false;
    toggle.setAttribute('aria-expanded', 'true');
  });

  if (!_bgDocBound) {
    _bgDocBound = true;
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      const popover = document.getElementById('login-bg-popover');
      if (popover && !popover.hidden) {
        e.preventDefault();
        closeBgPopover(true);
      }
    });
    document.addEventListener('click', (e) => {
      const popover = document.getElementById('login-bg-popover');
      const btn = document.getElementById('login-bg-toggle');
      if (!popover || popover.hidden) return;
      const target = /** @type {Node | null} */ (e.target);
      if (target && (popover.contains(target) || btn?.contains(target))) return;
      closeBgPopover(false);
    });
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
  if (_bgCatalog) {
    const popover = document.getElementById('login-bg-popover');
    if (popover && !popover.hidden) renderBgPopover();
  }
  syncAltDivider();
}

/** Binds the light/dark preview toggle button on the login screen. */
export function bindLoginThemeToggle(getLabels) {
  const btn = document.getElementById('login-theme-toggle');
  if (!btn || btn.dataset.bound) return;
  btn.dataset.bound = '1';
  btn.addEventListener('click', () => {
    const nextLight = !document.body?.classList.contains('theme-light');
    document.body?.classList.toggle('theme-light', nextLight);
    document.documentElement.classList.toggle('kb-light-first', nextLight);
    const cs = document.querySelector('meta[name="color-scheme"]');
    if (cs) cs.setAttribute('content', nextLight ? 'light' : 'dark');
    paintLoginChrome(getLabels());
    import('../look.js')
      .then(({ applyLook, loadLook, storeLook }) => {
        const next = { ...loadLook(), mode: nextLight ? 'light' : 'dark' };
        storeLook(next);
        applyLook(next, document);
        paintLoginChrome(getLabels());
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
