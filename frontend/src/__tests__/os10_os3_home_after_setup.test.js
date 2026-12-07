// OS10-OS-3: the first sign-in always runs the setup wizard, so the "which network is home" question
// came only at the next password sign-in, days later; on a public-address network the shares stayed
// blocked meanwhile. It is asked at the end of the wizard and on a kept session for administrators,
// and the wizard's own sign-in keeps "Keep me signed in".
import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const setToken = vi.fn();
const order = [];
const askHomeNetworkAtSignIn = vi.fn(async () => {
  order.push('home');
  return null;
});
const stateObj = {
  stats: { security: { is_default_password: true } },
  latestStats: { security: { is_default_password: true } },
};

vi.mock('../api.js', () => ({
  api: { get: apiGet, post: apiPost, put: vi.fn().mockResolvedValue({}) },
  auth: { setToken },
}));
vi.mock('../state.js', () => ({ state: stateObj }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn() }));
vi.mock('../management-dom.js', () => ({ onManagementDom: vi.fn(), ensureManagementDom: vi.fn() }));
vi.mock('../components/share-access.js', () => ({ grantShares: vi.fn() }));
vi.mock('../components/restore-box.js', () => ({ openRestoreBox: vi.fn() }));
vi.mock('../components/pool-copy-card.js', () => ({ lookWhenShown: vi.fn() }));
vi.mock('../components/home-network.js', () => ({ askHomeNetworkAtSignIn }));

function buildDom(remember) {
  document.body.innerHTML = `
    <input type="checkbox" id="login-remember-me" ${remember ? 'checked' : ''} />
    <div id="setup-wizard-modal" class="open">
      <div class="smart-modal-body">
        <div data-setup-step="1">
          <input id="setup-server-name" value="HomeNAS" />
          <button id="setup-restore-box">Restore</button>
          <button id="setup-restore-drives" hidden>Drives</button>
        </div>
        <div data-setup-step="2">
          <div id="setup-restore-note" hidden></div>
          <input id="setup-current-pwd" value="initial-pass" />
          <input id="setup-new-pwd" value="StrongPass123!" />
          <input id="setup-confirm-pwd" value="StrongPass123!" />
        </div>
        <div data-setup-step="3"><div id="setup-storage-info"></div></div>
        <div data-setup-step="4"><div id="setup-share-host"></div><div id="setup-share-form"></div></div>
        <div data-setup-step="5"></div>
        <div data-setup-step="6"><select id="setup-timezone"></select><input id="setup-notif-url" value="" /></div>
        <div id="setup-wizard-err" style="display:none"></div>
        <div class="swz-row-box">
          <button id="setup-wizard-skip">Skip</button>
          <button id="setup-wizard-submit">Complete setup & save</button>
        </div>
      </div>
    </div>
  `;
}

beforeEach(() => {
  vi.resetModules();
  vi.clearAllMocks();
  order.length = 0;
  localStorage.clear();
  sessionStorage.clear();
  stateObj.stats.security.is_default_password = true;
  stateObj.latestStats.security.is_default_password = true;
  apiGet.mockImplementation(async (url) => {
    if (url === '/api/auth/me') return { id: 'u1', username: 'admin', role: 'superadmin' };
    if (url === '/api/storage/platform') return { platform: 'kiboto', capabilities: { is_observer_mode: false } };
    if (url === '/api/storage/pools') return { pools: [], system_disk_kept_free: true };
    return {};
  });
  apiPost.mockImplementation(async (url) => (url === '/api/auth/login' ? { token: 'new-tok' } : { ok: true }));
  delete (/** @type {any} */ (window).openGettingStarted);
});

describe('the end of setup', () => {
  it('signs in again as long as the sign-in before it', async () => {
    for (const remember of [false, true]) {
      apiPost.mockClear();
      stateObj.stats.security.is_default_password = true; // the first run, each time
      stateObj.latestStats.security.is_default_password = true;
      buildDom(remember);
      const mod = await import('../components/setup-wizard.js');
      mod.initSetupWizard();
      const next = document.getElementById('setup-wizard-next');
      next.click();
      next.click();
      await vi.waitFor(() =>
        expect(apiPost).toHaveBeenCalledWith('/api/auth/login', {
          username: 'admin',
          password: 'StrongPass123!',
          remember_me: remember,
        })
      );
      vi.resetModules();
    }
  });

  it('a page without the sign-in form keeps the session long, as the form does by default', async () => {
    buildDom(true);
    document.getElementById('login-remember-me').remove();
    const { rememberedAtSignIn } = await import('../components/setup-wizard.js');
    expect(rememberedAtSignIn()).toBe(true);
  });

  it('asks which network is home once setup is saved, then opens Getting started', async () => {
    buildDom(true);
    /** @type {any} */ (window).openGettingStarted = vi.fn(() => order.push('getting-started'));
    const mod = await import('../components/setup-wizard.js');
    mod.initSetupWizard();
    document.getElementById('setup-wizard-submit').click();
    await vi.waitFor(() => expect(order).toEqual(['home', 'getting-started']));
    expect(document.getElementById('setup-wizard-modal').classList.contains('open')).toBe(false);
  });

  it('"Ask me later" at the end of setup holds through a reload of that tab (VM trial 18)', async () => {
    /** @type {any} */ (window).openGettingStarted = vi.fn();
    const { askHomeThenGettingStarted } = await import('../components/setup-wizard.js');
    const { askHomeOnKeptSession } = await import('../components/first-password.js');
    await askHomeThenGettingStarted(); // the question, put off
    expect(sessionStorage.getItem('kiboto_home_asked')).toBe('1');
    expect(askHomeOnKeptSession({ id: 'u1', username: 'sam', scopes: ['*'] })).toBeNull(); // the reload
    expect(askHomeNetworkAtSignIn).toHaveBeenCalledTimes(1);
  });

  it('setup is done even when the question cannot load', async () => {
    askHomeNetworkAtSignIn.mockRejectedValueOnce(new Error('offline'));
    /** @type {any} */ (window).openGettingStarted = vi.fn();
    const { askHomeThenGettingStarted } = await import('../components/setup-wizard.js');
    await askHomeThenGettingStarted();
    expect(/** @type {any} */ (window).openGettingStarted).toHaveBeenCalledTimes(1);
  });
});

describe('a kept session', () => {
  const admin = { id: 'u1', username: 'sam', scopes: ['*'] };

  it('an administrator is asked once per tab, also after being asked at sign-in', async () => {
    const { askHomeOnKeptSession, afterSignIn } = await import('../components/first-password.js');
    await askHomeOnKeptSession(admin);
    expect(askHomeNetworkAtSignIn).toHaveBeenCalledTimes(1);
    await askHomeOnKeptSession(admin); // "Ask me later", then a reload
    expect(askHomeNetworkAtSignIn).toHaveBeenCalledTimes(1);
    sessionStorage.clear();
    afterSignIn({ user: admin }, { wizard: vi.fn(), mfa: vi.fn() });
    await vi.waitFor(() => expect(askHomeNetworkAtSignIn).toHaveBeenCalledTimes(2));
    expect(askHomeOnKeptSession(admin)).toBeNull(); // asked at sign-in: the reload does not ask again
  });

  it('not for someone else, not while a step after signing in is due, not when signed out', async () => {
    const { askHomeOnKeptSession } = await import('../components/first-password.js');
    expect(askHomeOnKeptSession(null)).toBeNull();
    expect(askHomeOnKeptSession({ id: 'u2', scopes: ['files:read'] })).toBeNull();
    expect(askHomeOnKeptSession({ ...admin, is_default_password: true })).toBeNull(); // the wizard opens
    expect(askHomeOnKeptSession({ ...admin, must_change_password: true })).toBeNull();
    expect(askHomeOnKeptSession({ ...admin, mfa_setup_required: true })).toBeNull();
    expect(askHomeOnKeptSession({ ...admin, session_locked: true })).toBeNull();
    expect(askHomeNetworkAtSignIn).not.toHaveBeenCalled();
    await askHomeOnKeptSession({ id: 'u3', scopes: ['system:config'] });
    expect(askHomeNetworkAtSignIn).toHaveBeenCalledTimes(1);
  });

  it('with storage blocked it still asks', async () => {
    const { askHomeOnKeptSession } = await import('../components/first-password.js');
    const blocked = {
      getItem: () => {
        throw new Error('blocked');
      },
      setItem: () => {
        throw new Error('blocked');
      },
    };
    await askHomeOnKeptSession(admin, /** @type {any} */ (blocked));
    expect(askHomeNetworkAtSignIn).toHaveBeenCalledTimes(1);
  });
});
