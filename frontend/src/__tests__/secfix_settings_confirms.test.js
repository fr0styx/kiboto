/** Settings audit: changes that reach other people, the outside world or a person's whole look
 *  ask first, in plain words, with the red button for the dangerous ones. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const tick = () => new Promise((r) => setTimeout(r, 0));
const ok = () => /** @type {HTMLButtonElement} */ (document.getElementById('confirm-toast-ok')).click();
const cancel = () => /** @type {HTMLButtonElement} */ (document.getElementById('confirm-toast-cancel')).click();
const asked = () => document.getElementById('confirm-toast-title')?.textContent || '';
const red = () => document.getElementById('confirm-toast-modal')?.dataset.destructive;

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

describe('a new role', () => {
  it('says what the role can do; storage admin and administrator ask with the red button', async () => {
    const { askRoleChange } = await import('../components/role-change.js');
    let answer = askRoleChange('Ana', 'storage_admin', 'Storage admin: drives, pools and shares');
    expect(asked()).toContain('Change their role?');
    const msg = document.getElementById('confirm-toast-msg')?.textContent || '';
    expect(msg).toContain('Ana becomes: Storage admin: drives, pools and shares.');
    expect(msg).toContain('open every private folder');
    expect(red()).toBe('true');
    cancel();
    expect(await answer).toBe(false);
    answer = askRoleChange('Ana', 'superadmin', 'Administrator');
    expect(document.getElementById('confirm-toast-msg')?.textContent).toContain('add and remove people');
    ok();
    expect(await answer).toBe(true);
    answer = askRoleChange('Ana', 'backup_operator', 'Backup manager');
    expect(document.getElementById('confirm-toast-msg')?.textContent).toContain("anyone's files");
    ok();
    expect(await answer).toBe(true);
    answer = askRoleChange('Ana', 'kid', 'Kid');
    expect(red()).toBe('false');
    ok();
    expect(await answer).toBe(true);
  });
});

describe('an invite', () => {
  it('is revoked only after a yes', async () => {
    const { askRevokeInvite } = await import('../components/invites-admin.js');
    const go = vi.fn();
    askRevokeInvite(go);
    expect(asked()).toContain('Revoke this invite?');
    expect(red()).toBe('true');
    cancel();
    expect(go).not.toHaveBeenCalled();
    askRevokeInvite(go);
    ok();
    expect(go).toHaveBeenCalledTimes(1);
  });
});

describe('company sign-in', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="sec-sso-card"></div><div id="sec-ldap-card"></div>';
  });

  it('turning on single sign-on asks; saving it while on does not', async () => {
    const { api } = await import('../api.js');
    vi.spyOn(api, 'get').mockResolvedValue({ enabled: false, redirect_uri: 'http://nas/cb', admin_groups: [] });
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    const { renderSsoPanel } = await import('../components/sso.js');
    await renderSsoPanel();
    const card = /** @type {HTMLElement} */ (document.getElementById('sec-sso-card'));
    /** @type {HTMLInputElement} */ (card.querySelector('input[name="enabled"]')).checked = true;
    card.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await tick();
    expect(asked()).toContain('Turn on single sign-on?');
    expect(red()).toBe('true');
    expect(put).not.toHaveBeenCalled();
    ok();
    await vi.waitFor(() =>
      expect(put).toHaveBeenCalledWith('/api/auth/oidc/settings', expect.objectContaining({ enabled: true }))
    );
  });

  it('turning on directory sign-in asks once; off saves at once', async () => {
    const { api } = await import('../api.js');
    vi.spyOn(api, 'get').mockResolvedValue({ enabled: false, admin_groups: [] });
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    const { renderLdapPanel } = await import('../components/sso.js');
    await renderLdapPanel();
    const card = /** @type {HTMLElement} */ (document.getElementById('sec-ldap-card'));
    const form = /** @type {HTMLFormElement} */ (card.querySelector('form'));
    /** @type {HTMLInputElement} */ (card.querySelector('input[name="enabled"]')).checked = true;
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await tick();
    expect(asked()).toContain('Turn on directory sign-in?');
    expect(put).not.toHaveBeenCalled();
    ok();
    await vi.waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    form.dispatchEvent(new Event('submit', { cancelable: true })); // on already: saved without asking
    await vi.waitFor(() => expect(put).toHaveBeenCalledTimes(2));
  });
});

describe('a token that can do everything', () => {
  beforeEach(() => {
    vi.resetModules();
    document.body.innerHTML = `
      <div id="management-modal-overlay"></div>
      <input id="new-token-name" value="Backup script">
      <select id="new-token-kind"><option value="files-read">Read</option><option value="full" selected>All</option></select>
      <button id="btn-generate-token">Generate</button>
      <div id="api-tokens-list"></div>
      <div id="api-token-created" hidden></div>`;
  });

  it('is made only after a yes that names the token', async () => {
    const apiModule = await import('../api.js');
    const post = vi.spyOn(apiModule.api, 'post').mockResolvedValue({ token: 'kb_test_value' });
    vi.spyOn(apiModule.api, 'get').mockResolvedValue([]);
    await import('../components/settings.js');
    document.getElementById('btn-generate-token')?.click();
    await tick();
    expect(asked()).toContain('Make a token that can do everything?');
    expect(document.getElementById('confirm-toast-msg')?.textContent).toContain('"Backup script"');
    expect(post).not.toHaveBeenCalled();
    ok();
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith('/api/tokens', { name: 'Backup script', preset: 'full', expires_in_days: 90 })
    );
  });
});

describe("Appearance's resets", () => {
  it('the theme colour, the look and the desktop each ask before they reset', async () => {
    document.body.innerHTML = `
      <div id="mgmt-pane-theme">
        <button id="desktop-theme-reset-accent-btn"></button>
        <button id="theme-reset-all-btn"></button>
        <button id="desktop-reset-btn"></button>
      </div>`;
    const settings = await import('../components/settings.js');
    const toast = await import('../toast.js');
    const undo = vi.spyOn(toast, 'showActionToast').mockImplementation(() => {});
    settings.initDesktopThemeControls();
    const { state } = await import('../state.js');
    state.desktopCustomAccent = '';
    document.getElementById('desktop-theme-reset-accent-btn')?.click(); // already the theme's colour (setcv-c)
    expect(document.getElementById('confirm-toast-ok')).toBeNull();
    state.desktopCustomAccent = '#a855f7';
    for (const [id, title] of [
      ['desktop-theme-reset-accent-btn', 'Back to the theme colour?'],
      ['theme-reset-all-btn', 'Reset the look?'],
      ['desktop-reset-btn', 'Reset the desktop?'],
    ]) {
      document.getElementById(id)?.click();
      expect(asked()).toContain(title);
      expect(document.getElementById('confirm-toast-ok')?.textContent).toBe('Reset');
      ok();
    }
    expect(undo).toHaveBeenCalledTimes(2); // the look and the desktop keep their Undo
  });

  it('the widgets ask before they reset, and reset after a yes', async () => {
    document.body.innerHTML = '<button id="widget-reset-defaults-btn"></button>';
    const widgets = await import('../components/widgets.js');
    const toast = await import('../toast.js');
    const said = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{}'));
    widgets.setupWidgetSettingsEvents();
    document.getElementById('widget-reset-defaults-btn')?.click();
    expect(asked()).toContain('Reset the widgets?');
    cancel();
    expect(said).not.toHaveBeenCalled();
    document.getElementById('widget-reset-defaults-btn')?.click();
    ok();
    expect(said).toHaveBeenCalledWith('Widgets reset to defaults', 'info');
  });
});
