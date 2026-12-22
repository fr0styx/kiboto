/** The sign-in form asks the server for the list of accounts as it opens. On a busy machine the answer
 * comes after the person has started: it must not move them. It took the focus to the name field
 * while a password was being typed, and the rest of the password went there, in plain sight. */
import { describe, it, expect, vi, beforeAll, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ auth: { setToken: vi.fn(), clearToken: vi.fn(), hasToken: () => false } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/session.js', () => ({
  fetchCurrentProfile: vi.fn(async () => null),
  getCurrentUser: () => null,
  setCurrentUser: vi.fn(),
}));
vi.mock('../components/setup-wizard-gate.js', () => ({ openSetupWizard: vi.fn() }));
vi.mock('../components/sso.js', () => ({ initSsoLogin: vi.fn() }));

const A = await import('../components/auth.js');

const byId = (id) => /** @type {HTMLInputElement} */ (document.getElementById(id));
const shown = (id) => byId(id).style.display;
const settle = () => new Promise((done) => setTimeout(done, 0));
const DOM = `
  <div id="login-overlay">
    <form id="login-step-credentials">
      <p id="login-first-run" hidden></p>
      <div id="login-users-chooser" style="display: flex;"></div>
      <div id="login-user-selected-card" style="display: none;">
        <div id="login-selected-initial"></div><div id="login-selected-name"></div>
        <button type="button" id="login-change-user-btn">Switch</button>
      </div>
      <div id="login-manual-fields" style="display: none;"><input id="login-username"></div>
      <input type="password" id="login-password">
      <button type="button" id="login-btn">Sign in</button>
      <p id="login-error" hidden></p>
      <a href="#" id="login-toggle-manual">Sign in with a different account</a>
      <a href="#" id="login-toggle-chooser" style="display: none;">Back to the list of accounts</a>
    </form>
  </div>`;

/** The list of accounts answers only when the test says so. */
let answer;
function listWaits() {
  window.fetch = /** @type {any} */ (
    vi.fn((url) => {
      if (url === '/api/auth/users-list') {
        return new Promise((done) => {
          answer = (users) => done({ ok: true, json: async () => users });
        });
      }
      return Promise.resolve({ ok: true, json: async () => ({ waiting: false }) });
    })
  );
}

describe('a late list of accounts on the sign-in form', () => {
  beforeAll(() => {
    document.body.innerHTML = DOM;
    window.fetch = /** @type {any} */ (vi.fn(async () => ({ ok: true, json: async () => ({}) })));
    A.initAuth();
  });
  beforeEach(() => {
    /** @type {HTMLElement} */ (document.activeElement)?.blur?.();
    byId('login-username').value = '';
    byId('login-password').value = '';
    byId('login-users-chooser').style.display = 'flex';
    byId('login-manual-fields').style.display = 'none';
    byId('login-user-selected-card').style.display = 'none';
    byId('login-toggle-manual').style.display = '';
    listWaits();
  });

  it('leaves the person in the password field after they chose to type an account name', async () => {
    const drawn = A.renderLoginChooser();
    byId('login-toggle-manual').click();
    byId('login-username').value = 'admin';
    byId('login-password').focus();
    answer([]); // the list is off (the default): the form would turn to the name field
    await drawn;
    await settle();
    expect(document.activeElement).toBe(byId('login-password'));
    expect(shown('login-manual-fields')).toBe('block');
    expect(byId('login-username').value).toBe('admin');
  });

  it('keeps the form as the person set it when the list of several accounts comes late', async () => {
    const drawn = A.renderLoginChooser();
    byId('login-toggle-manual').click();
    byId('login-password').focus();
    answer([
      { username: 'sam', display_name: 'Sam' },
      { username: 'den', display_name: 'Den' },
    ]);
    await drawn;
    expect(shown('login-manual-fields')).toBe('block'); // not put back to the list
    expect(shown('login-users-chooser')).toBe('none');
    expect(document.activeElement).toBe(byId('login-password'));
    expect(byId('login-users-chooser').querySelectorAll('.login-user-card')).toHaveLength(2); // there for Back
  });

  it('does not take the focus from the password field that is being typed in', async () => {
    const drawn = A.renderLoginChooser();
    byId('login-password').focus();
    answer([]);
    await drawn;
    expect(shown('login-manual-fields')).toBe('block'); // the name field shows, filled in
    expect(byId('login-username').value).toBe('admin');
    expect(document.activeElement).toBe(byId('login-password'));
  });

  it('picks the only account but leaves the focus where the person is', async () => {
    const drawn = A.renderLoginChooser();
    byId('login-password').focus();
    answer([{ username: 'sam', display_name: 'Sam' }]);
    await drawn;
    expect(byId('login-username').value).toBe('sam');
    expect(shown('login-user-selected-card')).toBe('flex');
    expect(document.activeElement).toBe(byId('login-password'));
  });

  it('still puts the focus in the first field when nobody has started', async () => {
    const drawn = A.renderLoginChooser();
    answer([]);
    await drawn;
    expect(shown('login-manual-fields')).toBe('block');
    expect(document.activeElement).toBe(byId('login-username'));

    byId('login-username').blur();
    listWaits();
    const again = A.renderLoginChooser();
    answer([{ username: 'sam', display_name: 'Sam' }]);
    await again;
    expect(document.activeElement).toBe(byId('login-password'));
  });

  it('after a switch of account fills in no name, nor the one the person is typing', async () => {
    const empty = A.renderLoginChooser({ forceChooser: true });
    answer([{ username: 'sam', display_name: 'Sam' }]);
    await empty;
    expect(byId('login-username').value).toBe('');
    expect(document.activeElement).toBe(byId('login-username'));

    listWaits();
    byId('login-username').value = '';
    const typing = A.renderLoginChooser({ forceChooser: true });
    byId('login-username').focus();
    byId('login-username').value = 'de';
    answer([{ username: 'sam', display_name: 'Sam' }]);
    await typing;
    expect(byId('login-username').value).toBe('de');
    expect(document.activeElement).toBe(byId('login-username'));
  });

  it('a list that cannot be fetched leaves a chosen form alone too', async () => {
    window.fetch = /** @type {any} */ (
      vi.fn((url) =>
        url === '/api/auth/users-list'
          ? new Promise((_, fail) => (answer = () => fail(new Error('offline'))))
          : Promise.resolve({ ok: true, json: async () => ({}) })
      )
    );
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const drawn = A.renderLoginChooser();
    byId('login-toggle-manual').click();
    byId('login-username').value = 'den';
    byId('login-password').focus();
    answer();
    await drawn;
    expect(document.activeElement).toBe(byId('login-password'));
    expect(byId('login-username').value).toBe('den');
    warn.mockRestore();
  });
});
