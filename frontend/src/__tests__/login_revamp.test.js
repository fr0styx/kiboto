/** Batch 5: Login & Lock Screen Direction A revamp + 15 functional, a11y, mobile & perf fixes. */
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const pkMocks = {
  passkeySignIn: vi.fn(),
  passkeyConditionalSignIn: vi.fn(),
  passkeysAvailable: vi.fn(() => true),
};
vi.mock('../passkeys.js', async (orig) => {
  const actual = await orig();
  return {
    ...actual,
    passkeySignIn: (...a) => pkMocks.passkeySignIn(...a),
    passkeyConditionalSignIn: (...a) => pkMocks.passkeyConditionalSignIn(...a),
  };
});
vi.mock('../passkeys-check.js', () => ({ passkeysAvailable: () => pkMocks.passkeysAvailable() }));
vi.mock('../api.js', async (orig) => {
  const actual = await orig();
  return {
    ...actual,
    auth: { setToken: vi.fn(), clearToken: vi.fn(), hasToken: () => false },
    pageHeaders: () => ({}),
  };
});
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/session.js', () => ({
  fetchCurrentProfile: vi.fn(async () => null),
  getCurrentUser: () => ({ id: 'u1', username: 'alex', display_name: 'Alex' }),
  setCurrentUser: vi.fn(),
  promptRequiredMfa: vi.fn(),
}));
vi.mock('../components/setup-wizard-gate.js', () => ({ openSetupWizard: vi.fn() }));
vi.mock('../components/sso.js', () => ({ initSsoLogin: vi.fn(async () => true) }));
vi.mock('../look.js', () => ({
  loadLook: vi.fn(() => ({
    mode: 'dark',
    theme: 'lagoon',
    tint: 0,
    trueBlack: false,
    accent: '',
    wallpaperAccent: false,
  })),
  storeLook: vi.fn(),
  applyLook: vi.fn(),
}));

const ROOT = process.cwd();
const readFile = (rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8');
const { KibotoEventBus } = await import('../event-bus.js');
const toast = await import('../toast.js');
const look = await import('../look.js');
const A = await import('../components/auth.js');
const pkReal = await vi.importActual('../passkeys.js');

const FULL_DOM = `
  <div id="desktop-wallpaper"></div>
  <div id="kb-offline-banner">Offline</div>
  <div id="os-dock-container"></div>
  <div id="desktop-shell">Desktop</div>
  <div id="login-overlay">
    <header id="login-trust-pill">
      <span id="login-server-name">Kiboto</span>
      <span id="login-edition-sep" hidden>·</span>
      <span id="login-edition" hidden></span>
      <span id="login-transport-txt">Local network</span>
    </header>
    <main class="lgn-div1">
      <form id="login-step-credentials" novalidate>
        <h1 id="login-heading" data-sample>Kiboto</h1>
        <p id="login-first-run" hidden></p>
        <div id="login-users-chooser" style="display: flex;"></div>
        <div id="login-user-selected-card" style="display: none;">
          <div id="login-selected-initial">A</div>
          <div id="login-selected-name">—</div>
          <button type="button" id="login-change-user-btn">Switch</button>
        </div>
        <div id="login-manual-fields">
          <input type="text" id="login-username" autocomplete="username webauthn">
        </div>
        <input type="password" id="login-password" autocomplete="current-password">
        <button type="button" id="login-pw-toggle" aria-pressed="false">Show</button>
        <p id="login-caps-hint" hidden>Caps Lock is on</p>
        <input type="checkbox" id="login-remember-me" checked>
        <p id="login-error" role="alert" hidden></p>
        <p id="login-sso-error" role="alert" hidden></p>
        <button type="submit" id="login-btn">Sign in</button>
        <div id="login-alt-divider" hidden>or</div>
        <button type="button" id="login-passkey-btn" hidden>Passkey</button>
        <button type="button" id="login-sso-btn" hidden><span id="login-sso-label">SSO</span></button>
        <a href="#" id="login-toggle-manual" style="display: none;">Other</a>
        <a href="#" id="login-toggle-chooser" style="display: none;">Back</a>
      </form>
      <div id="login-step-mfa" style="display: none;">
        <p id="mfa-user-target"></p>
        <form id="form-mfa-challenge">
          <input type="text" id="mfa-challenge-code" inputmode="numeric">
          <p id="mfa-error" role="alert" hidden></p>
          <button type="submit" id="btn-submit-mfa">Verify</button>
        </form>
        <a href="#" id="mfa-use-passkey" hidden>Use passkey</a>
        <a href="#" id="mfa-toggle-recovery">Recovery</a>
        <a href="#" id="mfa-back-btn">Back</a>
      </div>
    </main>
    <div class="lgn-utility-wrap">
      <div id="login-bg-popover" class="lgn-bg-popover" role="dialog" aria-labelledby="login-bg-title" hidden></div>
      <footer id="login-utility-bar">
        <select id="login-lang-select" class="language-picker-select">
          <option value="en">English</option>
          <option value="de">Deutsch</option>
        </select>
        <button type="button" id="login-theme-toggle" aria-pressed="false">
          <span id="login-theme-label">Light</span>
        </button>
        <button type="button" id="login-bg-toggle" aria-expanded="false" aria-controls="login-bg-popover">
          <span id="login-bg-label">Background</span>
        </button>
      </footer>
    </div>
  </div>
  <div id="lock-overlay" style="display: none;">
    <div class="lck-div1">
      <div id="lock-clock"></div><div id="lock-date"></div>
      <div id="lock-avatar">A</div><div id="lock-display-name">Alex</div><div id="lock-role-badge">Admin</div>
      <form id="lock-unlock-form">
        <input type="text" id="lock-username-hint" autocomplete="username">
        <input type="password" id="lock-password">
        <button type="button" id="lock-pw-toggle" aria-pressed="false">Show</button>
        <button type="submit" id="lock-unlock-btn">Unlock</button>
        <p id="lock-caps-hint" hidden>Caps Lock is on</p>
      </form>
      <select id="lock-timeout-select"><option value="14400000">4h</option><option value="900000">15m</option></select>
      <div id="lock-error" role="alert" style="display: none;"></div>
      <button type="button" id="lock-switch-btn">Switch</button>
    </div>
  </div>
`;

describe('Direction A markup, mascot, light/OLED/Eco/mobile contracts', () => {
  it('preserves verbatim Kib #3 Neo-Flat Pop geometry, canonical tokens, and sprite icons', () => {
    const html = readFile('frontend/index.html');
    const loginStart = html.indexOf('<div id="login-overlay">');
    const lockStart = html.indexOf('<div id="lock-overlay">');
    const lockEnd = html.indexOf('<svg width="0"', lockStart);
    const slice = html.slice(loginStart, lockEnd);

    expect(slice).toContain(
      'M19 7H45A13 13 0 0 1 58 20V38.5A2.5 2.5 0 0 1 55.5 41H8.5A2.5 2.5 0 0 1 6 38.5V20A13 13 0 0 1 19 7Z'
    );
    expect(slice).toContain(
      'M8.5 43.5H55.5A2.5 2.5 0 0 1 58 46V46A13 13 0 0 1 45 59H19A13 13 0 0 1 6 46V46A2.5 2.5 0 0 1 8.5 43.5Z'
    );
    expect(slice).toContain(
      'M19 14H45A6.5 6.5 0 0 1 51.5 20.5V28A6.5 6.5 0 0 1 45 34.5H19A6.5 6.5 0 0 1 12.5 28V20.5A6.5 6.5 0 0 1 19 14Z'
    );
    expect(slice).toContain('x="21.5" y="18.5" width="6.2" height="10.5" rx="3.1"');
    expect(slice).toContain('x="36.3" y="18.5" width="6.2" height="10.5" rx="3.1"');
    expect(slice).toContain('cx="48.8" cy="51.25" r="3.2"');
    expect(slice).toContain('M18 9.2 H46');
    expect(slice).toContain('transform="translate(2 2)"');
    expect(slice).toContain('var(--kib-nf-case)');
    expect(slice).toContain('var(--kib-nf-led)');
    expect(slice).not.toContain('#i-chip');
    expect(slice).not.toContain('🛡️');
    expect(slice).not.toContain('⏱️');
    expect(slice).toContain('href="#i-shield"');
    expect(slice).toContain('href="#i-clock"');
    expect(slice).toContain('id="mfa-error"');
    expect(slice).toContain('id="login-lang-select"');
    expect(slice).toContain('id="login-theme-toggle"');
    expect(slice).toContain('type="submit" id="login-btn"');
    expect(slice).toContain('autocomplete="username webauthn"');
    expect(slice).toContain('inputmode="numeric"');
    expect(slice).toContain('id="lock-unlock-form"');
    expect(slice).toContain('id="lock-error" class="lck-error" role="alert"');
    expect(slice).not.toMatch(/id="login-user-selected-card"[^>]*role="button"/);

    // Critical inline style checks
    expect(html).toContain('html.kb-light-first #login-overlay');
    expect(html).toContain(':not(#lock-overlay):not(#login-overlay):not(#kb-offline-banner)');
    expect(html).toContain('html.auth-required .kb-skip-link');
  });

  it('defines canonical Kib tokens in 01-themes.css and deduplicates #lock-overlay with a11y/mobile CSS', () => {
    const themes = readFile('frontend/src/styles/01-themes.css');
    expect(themes).toContain('--kib-nf-case: #0f8a7d;');
    expect(themes).toContain('--kib-nf-led: #f6b44c;');
    expect(themes).toContain('body.theme-oled:not(.theme-light) :is(#login-overlay, #lock-overlay)');

    const lockCss =
      readFile('frontend/src/styles/30-users-lock-screen.css') + readFile('frontend/src/styles/login-chrome-lazy.css');
    expect(lockCss).toContain('min-height: 44px;');
    expect(lockCss).toContain('prefers-reduced-motion: reduce');
    expect(lockCss).toContain('prefers-reduced-transparency: reduce');
    expect(lockCss).toContain('forced-colors: active');
    expect(lockCss).toContain('.ufl-phone-quick { display: none; }');
  });
});

describe('Login & Lock interactive fixes', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    sessionStorage.clear();
    document.documentElement.className = 'auth-required';
    document.body.className = '';
    document.body.innerHTML = FULL_DOM;
    window.fetch = /** @type {any} */ (
      vi.fn(async (url) => {
        if (url === '/api/auth/users-list') return { ok: true, json: async () => [] };
        if (url === '/api/auth/first-run') return { ok: true, json: async () => ({ waiting: false }) };
        return {
          ok: true,
          status: 200,
          json: async () => ({ status: 'ok', token: 'tok' }),
          headers: { get: () => null },
        };
      })
    );
    A.initAuth();
  });

  afterEach(() => {
    A.abortConditionalPasskey();
  });

  it('renders inline MFA errors instead of invisible toasts and toggles recovery inputMode', async () => {
    window.fetch = /** @type {any} */ (
      vi.fn(async (url) => {
        if (url === '/api/auth/login') {
          return {
            ok: true,
            status: 200,
            json: async () => ({ status: 'mfa_required', mfa_token: 'mfa_1', passkey: true }),
            headers: { get: () => null },
          };
        }
        return {
          ok: false,
          status: 401,
          json: async () => ({ detail: 'Invalid verification code' }),
          headers: { get: () => null },
        };
      })
    );
    /** @type {HTMLInputElement} */ (document.getElementById('login-password')).value = 'secret';
    document
      .getElementById('login-step-credentials')
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(document.getElementById('login-step-mfa').style.display).toBe('block'));

    // Submit wrong MFA code -> inline #mfa-error visible, toast not used
    const codeInput = /** @type {HTMLInputElement} */ (document.getElementById('mfa-challenge-code'));
    codeInput.value = '000000';
    document
      .getElementById('form-mfa-challenge')
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(document.getElementById('mfa-error').hidden).toBe(false));
    expect(document.getElementById('mfa-error').textContent).toContain('Invalid verification code');
    expect(toast.showToast).not.toHaveBeenCalled();

    // Recovery mode toggles inputMode to text and clears error
    document.getElementById('mfa-toggle-recovery').click();
    expect(codeInput.inputMode).toBe('text');
    expect(document.getElementById('mfa-error').hidden).toBe(true);
    document.getElementById('mfa-toggle-recovery').click();
    expect(codeInput.inputMode).toBe('numeric');

    // Passkey MFA error renders inline in #mfa-error
    pkMocks.passkeySignIn.mockRejectedValueOnce(new Error('Unknown passkey'));
    await A.signInWithPasskey('mfa_1');
    expect(document.getElementById('mfa-error').hidden).toBe(false);
    expect(document.getElementById('mfa-error').textContent).toContain('Unknown passkey');
    expect(toast.showToast).not.toHaveBeenCalled();
  });

  it('enforces in-flight mutex and aria-busy on #login-btn during form submit', async () => {
    let resolveFetch;
    window.fetch = /** @type {any} */ (
      vi.fn(
        () =>
          new Promise((r) => {
            resolveFetch = () => r({ ok: false, status: 401, json: async () => ({}), headers: { get: () => null } });
          })
      )
    );
    const form = document.getElementById('login-step-credentials');
    const btn = /** @type {HTMLButtonElement} */ (document.getElementById('login-btn'));
    /** @type {HTMLInputElement} */ (document.getElementById('login-password')).value = 'wrong';

    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    expect(btn.disabled).toBe(true);
    expect(btn.getAttribute('aria-busy')).toBe('true');
    await vi.waitFor(() => expect(window.fetch).toHaveBeenCalledTimes(1));

    resolveFetch();
    await vi.waitFor(() => expect(btn.disabled).toBe(false));
    expect(btn.hasAttribute('aria-busy')).toBe(false);
    expect(document.getElementById('login-error').hidden).toBe(false);
  });

  it('toggles password visibility and Caps Lock hint on login and lock inputs', async () => {
    await A.updateLoginChrome();
    for (const [pwId, togId, capsId] of [
      ['login-password', 'login-pw-toggle', 'login-caps-hint'],
      ['lock-password', 'lock-pw-toggle', 'lock-caps-hint'],
    ]) {
      const pw = /** @type {HTMLInputElement} */ (document.getElementById(pwId));
      const tog = document.getElementById(togId);
      const caps = document.getElementById(capsId);

      expect(pw.type).toBe('password');
      tog.click();
      expect(pw.type).toBe('text');
      expect(tog.getAttribute('aria-pressed')).toBe('true');
      expect(tog.classList.contains('is-revealed')).toBe(true);
      tog.click();
      expect(pw.type).toBe('password');
      expect(tog.getAttribute('aria-pressed')).toBe('false');

      const evOn = new KeyboardEvent('keydown', { key: 'A' });
      evOn.getModifierState = (k) => k === 'CapsLock';
      pw.dispatchEvent(evOn);
      expect(caps.hidden).toBe(false);

      pw.dispatchEvent(new Event('blur'));
      expect(caps.hidden).toBe(true);
    }
  });

  it('updates trust pill chrome and toggles light/dark preview theme', async () => {
    localStorage.setItem('kiboto_server_name', 'Home Box');
    localStorage.setItem('kiboto_edition', 'Kiboto OS');
    await A.updateLoginChrome();
    expect(document.getElementById('login-server-name').textContent).toBe('Home Box');
    expect(document.getElementById('login-edition').hidden).toBe(false);
    expect(document.getElementById('login-edition').textContent).toBe('Kiboto OS');

    const btn = document.getElementById('login-theme-toggle');
    btn.click();
    expect(document.body.classList.contains('theme-light')).toBe(true);
    expect(document.documentElement.classList.contains('kb-light-first')).toBe(true);
    expect(btn.getAttribute('aria-pressed')).toBe('true');
    await vi.waitFor(() => expect(look.storeLook).toHaveBeenCalledWith(expect.objectContaining({ mode: 'light' })));
  });

  it('dispatches input and change on #login-username when selecting a user card (bindSigninLook)', async () => {
    window.fetch = /** @type {any} */ (
      vi.fn(async (url) => {
        if (url === '/api/auth/users-list') {
          return {
            ok: true,
            json: async () => [
              { username: 'sam', display_name: 'Sam' },
              { username: 'alex', display_name: 'Alex' },
            ],
          };
        }
        return { ok: true, json: async () => ({ waiting: false }) };
      })
    );
    const changes = [];
    document.getElementById('login-username').addEventListener('change', (e) => {
      changes.push(/** @type {HTMLInputElement} */ (e.target).value);
    });
    await A.renderLoginChooser();
    const cards = document.querySelectorAll('.login-user-card');
    expect(cards).toHaveLength(2);
    expect(cards[0].innerHTML).not.toContain('style="');
    /** @type {HTMLElement} */ (cards[1]).click();
    expect(changes).toEqual(['alex']);
  });

  it('sets behind-login DOM inert while sparing #kb-offline-banner and restores on finishSignIn', () => {
    KibotoEventBus.emit('auth:required');
    expect(document.getElementById('desktop-shell').hasAttribute('inert')).toBe(true);
    expect(document.getElementById('kb-offline-banner').hasAttribute('inert')).toBe(false);
    expect(document.getElementById('login-overlay').hasAttribute('inert')).toBe(false);

    A.finishSignIn({ status: 'ok', token: 'tok' });
    expect(document.getElementById('desktop-shell').hasAttribute('inert')).toBe(false);
  });

  it('supports Passkey Conditional UI and signals unknown credentials on 404', async () => {
    const signalUnknown = vi.fn(async () => {});
    const origPkc = globalThis.PublicKeyCredential;
    globalThis.PublicKeyCredential = /** @type {any} */ ({
      isConditionalMediationAvailable: vi.fn(async () => true),
      signalUnknownCredential: signalUnknown,
    });
    try {
      const credGet = vi.fn(async () => ({
        id: 'cred-404',
        toJSON: () => ({ id: 'cred-404' }),
      }));
      const fetch404 = vi.fn(async (url) => {
        if (url.endsWith('/options')) {
          return {
            ok: true,
            status: 200,
            json: async () => ({ ticket: 't1', options: { publicKey: { challenge: 'AQID', rpId: 'nas.local' } } }),
          };
        }
        return { ok: false, status: 404, statusText: 'Not Found', json: async () => ({ detail: 'Unknown passkey' }) };
      });
      await expect(
        pkReal.passkeyConditionalSignIn({
          fetchImpl: fetch404,
          credentials: /** @type {any} */ ({ get: credGet }),
        })
      ).rejects.toThrow();
      expect(credGet).toHaveBeenCalledWith(expect.objectContaining({ mediation: 'conditional' }));
      expect(signalUnknown).toHaveBeenCalledWith({ rpId: 'nas.local', credentialId: 'cred-404' });
    } finally {
      globalThis.PublicKeyCredential = origPkc;
    }
  });

  it('does not read localStorage on mousemove or scroll in inactivity tracker', () => {
    const spy = vi.spyOn(Storage.prototype, 'getItem');
    A.resetInactivityTimer();
    spy.mockClear();
    for (let i = 0; i < 50; i++) {
      window.dispatchEvent(new Event('mousemove'));
      window.dispatchEvent(new Event('scroll'));
    }
    expect(spy).not.toHaveBeenCalled();
    spy.mockRestore();
  });

  it('renders hostname below Kib mascot without data-i18n overwrite and separates Username label in .lgn-field', () => {
    const html = readFile('frontend/index.html');
    expect(html).toContain('<h1 class="lgn-fs16-strong" id="login-heading" data-sample>Kiboto</h1>');
    expect(html).not.toContain('data-i18n="login.heading"');
    expect(html).toMatch(
      /<div class="lgn-x-2" id="login-manual-fields">\s*<div class="lgn-field">\s*<label for="login-username"/
    );
    expect(html).not.toContain('class="lgn-x-2 lgn-field" id="login-manual-fields"');
  });

  it('paints server hostname into both #login-heading and #login-server-name and applies server login_bg', async () => {
    document.documentElement.classList.add('auth-required');
    window.fetch = /** @type {any} */ (
      vi.fn(async (url) => {
        if (url === '/api/auth/first-run') {
          return {
            ok: true,
            json: async () => ({
              waiting: false,
              where: 'file',
              hostname: 'Studio NAS',
              login_bg: '/wallpapers/scenic-alpine-lake.webp',
            }),
          };
        }
        return { ok: true, json: async () => [] };
      })
    );
    await A.showFirstRunHint();
    expect(document.getElementById('login-heading').textContent).toBe('Studio NAS');
    expect(document.getElementById('login-server-name').textContent).toBe('Studio NAS');
    expect(localStorage.getItem('kiboto_server_name')).toBe('Studio NAS');
    await vi.waitFor(() =>
      expect(document.getElementById('desktop-wallpaper').style.backgroundImage).toContain(
        '/wallpapers/scenic-alpine-lake.webp'
      )
    );
  });

  it('opens lazy built-in login background picker, persists choice, supports Plain/Default, and clears on sign-in', async () => {
    document.documentElement.classList.add('auth-required');
    await A.updateLoginChrome();

    const toggle = document.getElementById('login-bg-toggle');
    const popover = document.getElementById('login-bg-popover');
    expect(popover.hidden).toBe(true);

    toggle.click();
    await vi.waitFor(() => expect(popover.hidden).toBe(false));
    expect(toggle.getAttribute('aria-expanded')).toBe('true');

    // Category filter pills present and filter tiles
    const catBtn = /** @type {HTMLElement} */ (popover.querySelector('[data-bg-cat="gradient"]'));
    expect(catBtn).not.toBeNull();
    catBtn.click();
    const tiles = popover.querySelectorAll('.lgn-bg-tile');
    expect(tiles.length).toBeGreaterThan(0);

    // Pick a built-in wallpaper
    const firstTile = /** @type {HTMLElement} */ (tiles[0]);
    const pickedUrl = firstTile.dataset.bgUrl;
    firstTile.click();
    expect(localStorage.getItem('kiboto_login_wallpaper')).toBe(pickedUrl);
    expect(document.getElementById('desktop-wallpaper').style.backgroundImage).toContain(pickedUrl);
    expect(popover.querySelector(`[data-bg-url="${pickedUrl}"]`).getAttribute('aria-pressed')).toBe('true');

    // Plain chip sets 'none'
    /** @type {HTMLElement} */ (popover.querySelector('[data-bg-choice="none"]')).click();
    expect(localStorage.getItem('kiboto_login_wallpaper')).toBe('none');
    expect(document.getElementById('desktop-wallpaper').style.display).toBe('none');

    // Default chip clears kiboto_login_wallpaper
    /** @type {HTMLElement} */ (popover.querySelector('[data-bg-choice=""]')).click();
    expect(localStorage.getItem('kiboto_login_wallpaper')).toBeNull();

    // Pick again then test Escape closes popover
    /** @type {HTMLElement} */ (popover.querySelector('.lgn-bg-tile')).click();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(popover.hidden).toBe(true);
    expect(toggle.getAttribute('aria-expanded')).toBe('false');

    // Reopen and verify finishSignIn closes popover and removes login-only wallpaper override
    toggle.click();
    await vi.waitFor(() => expect(popover.hidden).toBe(false));
    A.finishSignIn({ status: 'ok', token: 'tok' });
    expect(popover.hidden).toBe(true);
    expect(document.getElementById('desktop-wallpaper').dataset.loginBg).toBeUndefined();
    expect(document.getElementById('desktop-wallpaper').style.backgroundImage).toBe('');
  });

  it('paints saved login wallpaper on Frame 0 in index.html head script and suppresses when plain', () => {
    const html = readFile('frontend/index.html');
    const headScript = html.match(/<script>([\s\S]*?)<\/script>/)[1];
    document.head.innerHTML = '<meta name="color-scheme" content="dark"><meta name="theme-color" content="#0a1113">';
    document.documentElement.className = '';
    localStorage.clear();
    localStorage.setItem('kiboto_login_wallpaper', '/wallpapers/gradient-lagoon-silk.svg');
    new Function(headScript)();
    expect(document.getElementById('kiboto-wallpaper-early-style')?.textContent).toContain(
      '/wallpapers/gradient-lagoon-silk.svg'
    );

    // Plain ('none') suppresses early wallpaper even if desktop wallpaper was cached
    document.getElementById('kiboto-wallpaper-early-style')?.remove();
    document.documentElement.className = '';
    localStorage.setItem('kiboto_active_wallpaper_url', '/wallpapers/scenic-alpine-lake.webp');
    localStorage.setItem('kiboto_login_wallpaper', 'none');
    new Function(headScript)();
    expect(document.getElementById('kiboto-wallpaper-early-style')).toBeNull();
  });

  it('keeps .user-profile-flyout solid opaque across dark, light, and OLED stylesheets', () => {
    const baseCss = readFile('frontend/src/styles/30-users-lock-screen.css');
    const lightCss = readFile('frontend/src/styles/57-light-surfaces.css');
    const oledCss = readFile('frontend/src/styles/01-themes.css');
    expect(baseCss).toMatch(
      /\.user-profile-flyout\s*\{[^}]*background:\s*var\(--card\);[^}]*backdrop-filter:\s*none;/s
    );
    expect(lightCss).toMatch(/body\.theme-light\s+\.user-profile-flyout\s*\{[^}]*background:\s*var\(--role-n0\);/s);
    expect(oledCss).toMatch(
      /body\.theme-oled:not\(\.theme-light\)\s+\.user-profile-flyout\s*\{[^}]*background:\s*var\(--c-bg\);/s
    );
  });
});
