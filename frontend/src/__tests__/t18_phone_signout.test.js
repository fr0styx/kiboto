/** My account's Sign out and password form work on a phone, where settings.js (the desktop drawer's
 *  code, which used to wire them) never loads (NPERF-5). */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const reload = vi.hoisted(() => vi.fn());
vi.mock('../components/account-security.js', async (importOriginal) => {
  const real = /** @type {any} */ (await importOriginal());
  return { ...real, installAccountSecurity: (doc = document) => real.installAccountSecurity(doc, reload) };
});
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/users.js', () => ({ loadAccountParts: vi.fn() }));
vi.mock('../components/management/user-data.js', () => ({ installMyData: vi.fn() }));
vi.mock('../components/my-activity.js', () => ({ renderMyActivity: vi.fn() }));
vi.mock('../components/management/media-online.js', () => ({ installMediaOnline: vi.fn() }));
vi.mock('../components/management/photo-settings-row.js', () => ({ installPhotoSettingsRow: vi.fn() }));
vi.mock('../components/management/security.js', () => ({ fetchAndRenderSecurityPosture: vi.fn() }));
vi.mock('../components/activity-log.js', () => ({ maySeeActivity: () => false, renderActivityLink: vi.fn() }));
vi.mock('../components/settings.js', () => {
  throw new Error('a phone never loads the drawer code');
});

const { api } = await import('../api.js');
const { showConfirmToast } = await import('../toast.js');
const { loadAccountPane, loadSecurityPane } = await import('../components/management/admin-panes.js');
const { installAccountSecurity } = await import('../components/account-security.js');

const byId = (id) => /** @type {HTMLElement} */ (document.getElementById(id));

describe('Sign out on a phone (trial 18)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    vi.spyOn(api, 'get').mockResolvedValue({});
    document.body.innerHTML = `
      <div id="mgmt-pane-account">
        <input id="sec-new-pwd"><input id="sec-confirm-pwd"><input id="sec-cur-pwd">
        <button id="sec-save-btn">Save</button><button id="sec-logout-btn">Sign out</button>
      </div>
      <div id="mgmt-pane-security"><button id="btn-disable-default-admin"></button></div>`;
  });

  it('opening My account wires Sign out; a tap ends the session on the server', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    localStorage.setItem('kiboto_signed_in', '1');
    loadAccountPane();
    await vi.waitFor(() => expect(byId('sec-logout-btn').dataset.bound).toBe('true'));
    byId('sec-logout-btn').click();
    await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    expect(post).toHaveBeenCalledWith('/api/auth/logout', {});
    expect(localStorage.getItem('kiboto_signed_in')).toBeNull();
  });

  it('a session already gone still signs this page out', async () => {
    vi.spyOn(api, 'post').mockRejectedValue(new Error('401'));
    installAccountSecurity();
    byId('sec-logout-btn').click();
    await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
  });

  it('opening the page again does not wire the button twice', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    installAccountSecurity();
    installAccountSecurity();
    installAccountSecurity();
    byId('sec-logout-btn').click();
    await vi.waitFor(() => expect(reload).toHaveBeenCalled());
    expect(post.mock.calls.filter(([url]) => url === '/api/auth/logout')).toHaveLength(1);
  });

  it("Security's turn-off-admin button works on a phone too", async () => {
    loadSecurityPane();
    await vi.waitFor(() => expect(byId('btn-disable-default-admin').dataset.bound).toBe('true'));
    byId('btn-disable-default-admin').click();
    expect(showConfirmToast).toHaveBeenCalledTimes(1);
  });
});
