/** The lock screen follows the other tabs of the same browser: locking in one locks them at once, and
 * unlocking in one opens the desktop in the others once the server says the session is unlocked. */
import { describe, it, expect, vi, beforeAll, beforeEach } from 'vitest';

// one browser's tabs: every channel of a name hears the others, never itself
class Channel {
  static open = [];
  constructor(name) {
    this.name = name;
    this.onmessage = null;
    Channel.open.push(this);
  }
  postMessage(data) {
    for (const c of Channel.open) if (c !== this && c.name === this.name) c.onmessage?.({ data });
  }
}
globalThis.BroadcastChannel = /** @type {any} */ (Channel);

const profile = { current: /** @type {any} */ (null) };
vi.mock('../api.js', () => ({ auth: { setToken: vi.fn(), clearToken: vi.fn() }, pageHeaders: () => ({}) }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/session.js', () => ({
  fetchCurrentProfile: vi.fn(async () => profile.current),
  getCurrentUser: () => ({ id: 'u1', username: 'alice' }),
  setCurrentUser: vi.fn(),
}));
vi.mock('../components/setup-wizard-gate.js', () => ({ openSetupWizard: vi.fn() }));
vi.mock('../components/sso.js', () => ({ initSsoLogin: vi.fn() }));

const { fetchCurrentProfile } = await import('../components/session.js');
const { KibotoEventBus } = await import('../event-bus.js');
const A = await import('../components/auth.js');

const byId = (id) => document.getElementById(id);
const shown = (id) => byId(id).style.display;
const res = (data, status = 200) => ({
  ok: status < 300,
  status,
  json: async () => data,
  headers: { get: () => null },
});
const DOM = `
  <div id="login-overlay" style="display:none">
    <form id="login-step-credentials"><div id="login-users-chooser"></div><input id="login-username"><input id="login-password">
      <p id="login-error" hidden></p><button id="login-btn" type="button"></button></form>
    <div id="login-step-mfa" style="display:none"><span id="mfa-user-target"></span>
      <form id="form-mfa-challenge"><input id="mfa-challenge-code"><button id="btn-submit-mfa">Verify</button></form>
      <a id="mfa-toggle-recovery" href="#"></a><a id="mfa-back-btn" href="#"></a></div>
  </div>
  <div id="os-dock-container"></div>
  <div id="lock-overlay" style="display:none"><span id="lock-clock"></span><span id="lock-date"></span>
    <input id="lock-password"><p id="lock-error"></p><button id="lock-unlock-btn"></button><button id="lock-switch-btn"></button>
    <select id="lock-timeout-select"><option value="14400000">4h</option></select></div>`;

let fetchMock;
let otherTab;
let heard;
const settle = () => new Promise((done) => setTimeout(done, 0));

describe('the lock screen in every tab of one browser', () => {
  beforeAll(() => {
    document.body.innerHTML = DOM;
    fetchMock = vi.fn(async () => res({ status: 'ok' }));
    window.fetch = fetchMock;
    A.initAuth();
    A.initLockOverlay();
    otherTab = new Channel('kiboto-lock');
    heard = [];
    otherTab.onmessage = (e) => heard.push(e.data);
  });
  beforeEach(async () => {
    profile.current = { id: 'u1', username: 'alice', session_locked: false };
    await A.logout(); // a known state: not locked
    document.documentElement.classList.remove('auth-required');
    heard.length = 0;
    vi.clearAllMocks();
    fetchMock.mockImplementation(async () => res({ status: 'ok' }));
  });

  it('locking here tells the other tabs "locked", and nothing else', () => {
    A.lockDesktop();
    expect(heard).toEqual(['locked']);
    expect(fetchMock.mock.calls.map((c) => c[0])).toContain('/api/auth/lock');
  });

  it('another tab locking brings the lock screen up here at once, without locking the server again', () => {
    otherTab.postMessage('locked');
    expect(A.isDesktopLocked()).toBe(true);
    expect(shown('lock-overlay')).toBe('flex');
    expect(fetchMock).not.toHaveBeenCalled();
    expect(heard).toEqual([]); // and it does not say it on again
  });

  it('another tab unlocking opens the desktop here once the server says the session is unlocked', async () => {
    otherTab.postMessage('locked');
    const unlocked = vi.fn();
    KibotoEventBus.on('auth:unlocked', unlocked);
    otherTab.postMessage('unlocked');
    await vi.waitFor(() => expect(A.isDesktopLocked()).toBe(false));
    expect(fetchCurrentProfile).toHaveBeenCalled();
    expect(shown('lock-overlay')).toBe('none');
    expect(unlocked).toHaveBeenCalled();
    expect(document.documentElement.classList.contains('is-desktop-locked')).toBe(false);
  });

  it('the message alone unlocks nothing: a session the server still holds locked stays on the lock screen', async () => {
    otherTab.postMessage('locked');
    profile.current = { id: 'u1', session_locked: true };
    otherTab.postMessage('unlocked');
    await settle();
    expect(fetchCurrentProfile).toHaveBeenCalled();
    expect(A.isDesktopLocked()).toBe(true);
    profile.current = null; // the server did not answer
    otherTab.postMessage('unlocked');
    await settle();
    expect(A.isDesktopLocked()).toBe(true);
    otherTab.postMessage('hello'); // anything else is not listened to
    await settle();
    expect(fetchCurrentProfile).toHaveBeenCalledTimes(2);
  });

  it('an unlocked tab ignores "unlocked"', async () => {
    otherTab.postMessage('unlocked');
    await settle();
    expect(fetchCurrentProfile).not.toHaveBeenCalled();
  });

  it('unlocking here with the password tells the other tabs', async () => {
    A.lockDesktop();
    heard.length = 0;
    byId('lock-password').value = 'pw';
    fetchMock.mockResolvedValueOnce(res({ status: 'ok', locked: false }));
    await A.unlockDesktop();
    expect(A.isDesktopLocked()).toBe(false);
    expect(heard).toEqual(['unlocked']);
  });

  it('unlocking here with the second step tells them too', async () => {
    A.lockDesktop();
    byId('lock-password').value = 'pw';
    fetchMock.mockResolvedValueOnce(res({ status: 'mfa_required', mfa_token: 'L', code: true }));
    await A.unlockDesktop();
    heard.length = 0;
    byId('mfa-challenge-code').value = '123456';
    fetchMock.mockResolvedValueOnce(res({ status: 'ok' }));
    byId('form-mfa-challenge').dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(heard).toEqual(['unlocked']));
  });

  it("a passkey as the second step (a new session) tells them, so they read the new session's state", () => {
    A.lockDesktop();
    heard.length = 0;
    A.finishSignIn({ status: 'ok', token: 't' });
    expect(A.isDesktopLocked()).toBe(false);
    expect(heard).toEqual(['unlocked']);
  });

  it('a second step left open here closes when another tab unlocked', async () => {
    A.lockDesktop();
    byId('lock-password').value = 'pw';
    fetchMock.mockResolvedValueOnce(res({ status: 'mfa_required', mfa_token: 'L', code: true }));
    await A.unlockDesktop();
    expect(shown('login-step-mfa')).toBe('block');
    otherTab.postMessage('unlocked');
    await vi.waitFor(() => expect(A.isDesktopLocked()).toBe(false));
    expect(shown('login-overlay')).toBe('none');
    expect(shown('login-step-mfa')).toBe('none');
    expect(shown('login-step-credentials')).toBe('block');
  });

  it('a locked tab coming back to the front asks the server once', async () => {
    otherTab.postMessage('locked');
    window.dispatchEvent(new Event('focus'));
    await vi.waitFor(() => expect(A.isDesktopLocked()).toBe(false));
    expect(fetchCurrentProfile).toHaveBeenCalledTimes(1);
    window.dispatchEvent(new Event('focus')); // unlocked: no question
    await settle();
    expect(fetchCurrentProfile).toHaveBeenCalledTimes(1);
  });
});
