// multi-4 (ADR 0030): opening another box from this one, and the top bar's box switcher. The pass leaves
// the address bar at once and is posted once; a session opened from another box asks this box's own
// password before a sensitive page; the switcher offers Open only where that box lets the person act.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn(), request: vi.fn() },
  auth: { setToken: vi.fn(), hasToken: vi.fn(() => true) },
  setPrivateFolderHandler: vi.fn(),
  ApiError: class extends Error {},
}));
vi.mock('../components/admin-password.js', () => ({ postWithOwnPassword: vi.fn() }));
vi.mock('../components/elevation-password.js', () => ({ askElevationPassword: vi.fn() }));
vi.mock('../components/private-folder-pass.js', () => ({ askPrivateFolderPass: vi.fn(async () => 'folder') }));
vi.mock('../components/app-menu.js', () => ({ openAppMenu: vi.fn() }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showBottomSheet: vi.fn() }));

const { api, auth, setPrivateFolderHandler } = await import('../api.js');
const { askElevationPassword } = await import('../components/elevation-password.js');
const { openAppMenu } = await import('../components/app-menu.js');
const { showToast } = await import('../toast.js');
const { KibotoEventBus } = await import('../event-bus.js');
const B = await import('../components/boxes/box-boot.js');
const P = await import('../components/boxes/box-pass.js');
const S = await import('../components/boxes/box-switcher.js');
const A = await import('../components/boxes/boxes-act.js');

const PASS = 'p'.repeat(43);
const flush = async (n = 8) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};
const CELLAR = {
  id: 'eeeeeeeeeeeeeeee',
  name: 'cellar',
  state: 'ok',
  there: { watch: true, manage: true, paused: false },
  ops: ['manage.pass'],
  me: { linked_as: 'den', can_link: true },
  alerts: { items: [] },
};
const GARAGE = {
  id: 'cccccccccccccccc',
  name: 'garage',
  state: 'away',
  there: { watch: true, manage: false, paused: false },
  ops: [],
  me: { linked_as: '', can_link: true },
};
const LIST = { enabled: true, this: { id: '1111111111111111', name: 'attic' }, boxes: [CELLAR, GARAGE] };

afterEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
  document.body.className = '';
  document.documentElement.className = '';
});

describe('the pass in the address', () => {
  it('leaves the address bar at once and only a well-formed pass is used', () => {
    const hist = { replaceState: vi.fn() };
    expect(B.takePass({ hash: `#kb-box-pass=${PASS}`, pathname: '/', search: '?a=1' }, hist)).toBe(PASS);
    expect(hist.replaceState).toHaveBeenCalledWith(null, '', '/?a=1');
    expect(B.takePass({ hash: '#kb-box-pass=../../x', pathname: '/', search: '' }, hist)).toBe('');
    expect(hist.replaceState).toHaveBeenCalledTimes(2); // a bad one leaves the address too
    expect(B.takePass({ hash: '#/boxes', pathname: '/', search: '' }, hist)).toBe('');
    expect(hist.replaceState).toHaveBeenCalledTimes(2);
  });

  it('is posted once; signed in, the page starts again as that account', async () => {
    const reload = vi.fn();
    globalThis.fetch = vi.fn(async () => ({ ok: true, json: async () => ({ token: 't', page_key: 'k' }) }));
    expect(await P.useBoxPass(PASS, reload)).toBe(true);
    const [url, init] = /** @type {any} */ (globalThis.fetch).mock.calls[0];
    expect(url).toBe('/api/auth/box-pass');
    expect(JSON.parse(init.body)).toEqual({ pass: PASS });
    expect(init.method).toBe('POST');
    expect(auth.setToken).toHaveBeenCalledWith('t', { pageKey: 'k' });
    expect(reload).toHaveBeenCalled();
  });

  it('a refused pass says why on the sign-in screen', async () => {
    document.documentElement.classList.add('auth-required');
    document.body.innerHTML = '<p id="login-error" hidden></p>';
    globalThis.fetch = vi.fn(async () => ({ ok: false, json: async () => ({ error: 'box_pass_second_step' }) }));
    const reload = vi.fn();
    expect(await P.useBoxPass(PASS, reload)).toBe(false);
    const el = /** @type {HTMLElement} */ (document.getElementById('login-error'));
    expect(el.hidden).toBe(false);
    expect(el.textContent).toBe(P.passWord('box_pass_second_step'));
    expect(reload).not.toHaveBeenCalled();
    expect(auth.setToken).not.toHaveBeenCalled();
  });

  it('signed in already, a refusal or no network is a toast', async () => {
    globalThis.fetch = vi.fn(async () => {
      throw new Error('offline');
    });
    expect(await P.useBoxPass(PASS, vi.fn())).toBe(false);
    expect(showToast).toHaveBeenCalledWith(P.passWord(''), 'error');
    expect(P.passWord('box_pass_outside')).not.toBe(P.passWord(''));
    expect(P.passWord('rate_limited')).not.toBe(P.passWord(''));
  });
});

describe("this box's password for a session opened from another box", () => {
  it('asks once and posts it; the request is sent again only when confirmed', async () => {
    /** @type {any} */ (askElevationPassword).mockImplementation(async (_info, attempt) =>
      attempt({ current_password: 'pw' })
    );
    /** @type {any} */ (api.post).mockResolvedValue({ ok: true, confirmed: true });
    expect(await P.confirmHere({ error: 'box_session_confirm' })).toBe(true);
    expect(api.post).toHaveBeenCalledWith('/api/auth/box-session/confirm', { current_password: 'pw' });
    /** @type {any} */ (askElevationPassword).mockResolvedValue(null); // cancelled
    expect(await P.confirmHere({ error: 'box_session_confirm' })).toBe(false);
  });

  it('inside a modal window the question goes into that window, where it can be answered', async () => {
    document.body.innerHTML = '<dialog id="win" open></dialog><dialog id="side" open></dialog>';
    const win = /** @type {any} */ (document.getElementById('win'));
    win.matches = (sel) => sel === ':modal' || Element.prototype.matches.call(win, sel); // jsdom has no showModal
    /** @type {any} */ (askElevationPassword).mockImplementation(() => {
      const o = document.createElement('div');
      o.id = 'elevation-password-overlay';
      o.innerHTML = '<input type="password">';
      document.body.append(o);
      return Promise.resolve({ ok: true });
    });
    expect(await P.confirmHere({ error: 'box_session_confirm' })).toBe(true);
    expect(document.getElementById('win')?.contains(document.getElementById('elevation-password-overlay'))).toBe(true);
  });

  it('box-boot sends each question to its own dialog', async () => {
    /** @type {any} */ (askElevationPassword).mockResolvedValue({ ok: true });
    expect(await B.askBeforeRetry({ error: 'box_session_confirm' })).toBe(true);
    expect(await B.askBeforeRetry({ error: 'private_folder_password' })).toBe('folder');
  });
});

describe('who gets the switcher', () => {
  it('people who may see the Boxes window, and sessions opened from a box', () => {
    expect(B.mayWatch({ scopes: ['*'] })).toBe(true);
    expect(B.mayWatch({ scopes: ['system:view'] })).toBe(true);
    expect(B.mayWatch({ scopes: ['shares:read'] })).toBe(false);
    expect(B.mayWatch({ scopes: [], opened_from: 'attic' })).toBe(true);
    expect(B.mayWatch(null)).toBe(false);
  });

  it('box-boot wires the dialog and starts the switcher only for them', async () => {
    window.history.replaceState(null, '', '/');
    /** @type {any} */ (api.get).mockResolvedValue({ enabled: false, this: null, boxes: [] });
    B.boxBoot();
    expect(setPrivateFolderHandler).toHaveBeenCalledWith(B.askBeforeRetry);
    KibotoEventBus.emit('session:user', { scopes: ['shares:read'] });
    await flush();
    expect(api.get).not.toHaveBeenCalled();
    KibotoEventBus.emit('session:user', { scopes: ['system:view'] });
    await flush();
    expect(api.get).toHaveBeenCalledWith('/api/boxes');
  });

  it('shows while Manage several boxes is on with a box, or when opened from a box', () => {
    expect(S.shown(LIST, {})).toBe(true);
    expect(S.shown({ enabled: true, boxes: [] }, {})).toBe(false);
    expect(S.shown({ enabled: false, boxes: [CELLAR] }, {})).toBe(false);
    expect(S.shown(null, { opened_from: 'attic' })).toBe(true);
  });
});

describe('the menu', () => {
  const light = (card) => ({ tone: card.state === 'ok' ? 'ok' : 'warn', word: card.state });

  it('offers Open only where that box lets the person act', () => {
    const open = vi.fn();
    const show = vi.fn();
    const menu = S.menuOf(LIST, {}, { light, mayOpen: A.mayOpen, open, show });
    expect(menu.title).toBe('attic');
    expect(menu.items.map((i) => i.key)).toEqual([`open:${CELLAR.id}`, `look:${GARAGE.id}`, 'all']);
    menu.items[0].onClick();
    expect(open).toHaveBeenCalledWith(CELLAR);
    menu.items[1].onClick();
    expect(show).toHaveBeenCalledWith(GARAGE.id);
    menu.items[2].onClick();
    expect(show).toHaveBeenCalledWith('');
    expect(menu.items[0].label).toContain('cellar');
    expect(menu.items[1].label).toContain('away');
  });

  it('a paused box, an older box or an unlinked person get no Open', () => {
    expect(A.mayOpen(CELLAR)).toBe(true);
    expect(A.mayOpen({ ...CELLAR, there: { ...CELLAR.there, paused: true } })).toBe(false);
    expect(A.mayOpen({ ...CELLAR, ops: [] })).toBe(false);
    expect(A.mayOpen({ ...CELLAR, me: { linked_as: '', can_link: true } })).toBe(false);
  });

  it('says where a session was opened from', () => {
    const menu = S.menuOf(
      { enabled: false },
      { opened_from: 'attic' },
      {
        light,
        mayOpen: A.mayOpen,
        open: vi.fn(),
        show: vi.fn(),
      }
    );
    expect(menu.subtitle).toContain('attic');
    expect(menu.items).toEqual([]);
  });

  it('the worst light of the other boxes', () => {
    expect(S.worst([CELLAR, GARAGE], light)).toEqual({ tone: 'warn', word: 'away' });
    expect(S.worst([], light)).toBe(null);
  });
});

describe('opening that box', () => {
  it('opens the tab at once and sends it to that box with the pass', async () => {
    const tab = { opener: {}, location: { replace: vi.fn() }, close: vi.fn() };
    /** @type {any} */ (api.post).mockResolvedValue({ url: `https://cellar.example/#kb-box-pass=${PASS}` });
    await A.openThere(CELLAR.id, () => tab);
    expect(tab.opener).toBe(null);
    expect(api.post).toHaveBeenCalledWith(`/api/boxes/${CELLAR.id}/open`, {});
    expect(tab.location.replace).toHaveBeenCalledWith(`https://cellar.example/#kb-box-pass=${PASS}`);
  });

  it('a refusal closes the empty tab and is thrown', async () => {
    const tab = { opener: {}, location: { replace: vi.fn() }, close: vi.fn() };
    /** @type {any} */ (api.post).mockRejectedValue(new Error('Link your account on this box first.'));
    await expect(A.openThere(CELLAR.id, () => tab)).rejects.toThrow('Link your account');
    expect(tab.close).toHaveBeenCalled();
    /** @type {any} */ (api.post).mockResolvedValue({});
    await expect(A.openThere(CELLAR.id, () => tab)).rejects.toThrow();
  });

  it('the Boxes window offers Open on a linked box page', () => {
    expect(String(A.meHtml(CELLAR))).toContain('data-bxa-open-box');
    expect(String(A.meHtml({ ...CELLAR, ops: [] }))).not.toContain('data-bxa-open-box');
  });
});

describe('the top bar', () => {
  beforeEach(() => {
    document.body.innerHTML =
      '<header class="suite-navbar"><div class="suite-telemetry-pills"><button id="phone-alerts-btn"></button></div></header>';
  });

  it('a pill with this box and the worst light; the menu opens from it', async () => {
    /** @type {any} */ (api.get).mockResolvedValue(LIST);
    await S.mountSwitcher({ scopes: ['*'] });
    const pill = /** @type {HTMLButtonElement} */ (document.getElementById('topbar-box-pill'));
    expect(pill.hidden).toBe(false);
    expect(pill.className).toContain('suite-pill');
    expect(pill.textContent).toContain('attic');
    expect(pill.getAttribute('aria-label')).toContain('attic');
    expect(pill.querySelector('.bxv-dot--warn')).not.toBe(null);
    expect(pill.nextElementSibling?.id).toBe('phone-alerts-btn');
    pill.click();
    await flush();
    expect(openAppMenu).toHaveBeenCalled();
    const menu = /** @type {any} */ (openAppMenu).mock.calls[0][1];
    expect(menu.items.length).toBe(3);
  });

  it("a phone gets the top bar's 44 px button", async () => {
    document.body.classList.add('phone-shell');
    /** @type {any} */ (api.get).mockResolvedValue(LIST);
    await S.mountSwitcher({ scopes: ['*'] });
    const pill = /** @type {HTMLButtonElement} */ (document.getElementById('topbar-box-pill'));
    expect(pill.className).toContain('phone-alerts-btn');
    expect(pill.querySelector('svg use')?.getAttribute('href')).toBe('#i-storage');
  });

  it('hides when Manage several boxes goes off', async () => {
    /** @type {any} */ (api.get).mockResolvedValue({ enabled: false, this: null, boxes: [] });
    await S.mountSwitcher({ scopes: ['*'] });
    expect(document.getElementById('topbar-box-pill')).toBe(null);
  });

  it('pauses polling while hidden and resumes once the tab becomes visible', async () => {
    vi.useFakeTimers();
    const origHidden = Object.getOwnPropertyDescriptor(Document.prototype, 'hidden');
    const origVis = Object.getOwnPropertyDescriptor(Document.prototype, 'visibilityState');
    let hidden = true;
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden });
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => (hidden ? 'hidden' : 'visible'),
    });
    try {
      /** @type {any} */ (api.get).mockResolvedValue(LIST);
      await S.mountSwitcher({ scopes: ['*'] });
      expect(api.get).toHaveBeenCalledTimes(1);

      // Even after multiple refresh intervals while hidden, zero extra /api/boxes calls fire
      await vi.advanceTimersByTimeAsync(180000);
      expect(api.get).toHaveBeenCalledTimes(1);

      // Becoming visible triggers a single catch-up fetch
      hidden = false;
      document.dispatchEvent(new Event('visibilitychange'));
      await vi.advanceTimersByTimeAsync(0);
      expect(api.get).toHaveBeenCalledTimes(2);

      // Going hidden then logging out hides the pill and prevents any visibility-resume fetch
      hidden = true;
      await vi.advanceTimersByTimeAsync(60000);
      /** @type {any} */ (auth.hasToken).mockReturnValue(false);
      KibotoEventBus.emit('auth:logout');
      const pill = /** @type {HTMLButtonElement | null} */ (document.getElementById('topbar-box-pill'));
      expect(pill?.hidden).toBe(true);
      hidden = false;
      document.dispatchEvent(new Event('visibilitychange'));
      await vi.advanceTimersByTimeAsync(60000);
      expect(api.get).toHaveBeenCalledTimes(2);
      /** @type {any} */ (auth.hasToken).mockReturnValue(true);
    } finally {
      /** @type {any} */ (api.get).mockResolvedValue({ enabled: false, this: null, boxes: [] });
      await S.mountSwitcher({ scopes: ['*'] });
      if (origHidden) Object.defineProperty(Document.prototype, 'hidden', origHidden);
      if (origVis) Object.defineProperty(Document.prototype, 'visibilityState', origVis);
      vi.useRealTimers();
    }
  });

  it('hides the pill on auth:logout and re-mounts + resumes polling on re-login via boxBoot', async () => {
    vi.useFakeTimers();
    try {
      /** @type {any} */ (api.get).mockResolvedValue(LIST);
      /** @type {any} */ (auth.hasToken).mockReturnValue(true);
      B.boxBoot();
      KibotoEventBus.emit('session:user', { scopes: ['*'] });
      await vi.advanceTimersByTimeAsync(0);
      await Promise.resolve();
      await Promise.resolve();
      const pill = /** @type {HTMLButtonElement | null} */ (document.getElementById('topbar-box-pill'));
      expect(pill?.hidden).toBe(false);
      const callsAfterFirstMount = /** @type {any} */ (api.get).mock.calls.length;

      // Logout hides pill and resets boxBoot started state
      /** @type {any} */ (auth.hasToken).mockReturnValue(false);
      KibotoEventBus.emit('auth:logout');
      expect(pill?.hidden).toBe(true);

      // Re-login re-mounts switcher, reveals pill, and resumes polling
      /** @type {any} */ (auth.hasToken).mockReturnValue(true);
      KibotoEventBus.emit('session:user', { scopes: ['*'] });
      await vi.advanceTimersByTimeAsync(0);
      await Promise.resolve();
      await Promise.resolve();
      expect(pill?.hidden).toBe(false);
      expect(/** @type {any} */ (api.get).mock.calls.length).toBeGreaterThan(callsAfterFirstMount);

      const callsAfterRemount = /** @type {any} */ (api.get).mock.calls.length;
      await vi.advanceTimersByTimeAsync(60000);
      expect(/** @type {any} */ (api.get).mock.calls.length).toBe(callsAfterRemount + 1);
    } finally {
      KibotoEventBus.emit('auth:logout');
      /** @type {any} */ (auth.hasToken).mockReturnValue(true);
      vi.useRealTimers();
    }
  });
});
