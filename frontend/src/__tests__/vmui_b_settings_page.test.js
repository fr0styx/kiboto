/** vmui-b: the Virtual Machines settings page. The household switches get a home and an Off (Remote
 *  desktop, console share links with the live links and Stop), the hardware check runs again for
 *  real, and only an administrator gets the switches. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { closeVmSettings, householdHtml, mayShareScreens, openVmSettings } from '../components/vm/settings-page.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true) },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const ADMIN = { scopes: ['*'] };
const LOOKER = { scopes: ['vms:read'] };
const LINK = { id: 's1', mode: 'view', expires_at: 1900000000, created_by_name: 'Sam' };
const as = (user) => {
  /** @type {any} */ (globalThis).kibotoUser = user;
};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const server = { desktop: { enabled: true, running: true }, share: { allowed: true, live: 1 } };

beforeEach(() => {
  vi.clearAllMocks();
  for (const m of [api.get, api.put, api.delete]) m.mockReset();
  server.desktop = { enabled: true, running: true };
  server.share = { allowed: true, live: 1 };
  api.get.mockImplementation(async (url) => {
    if (url === '/api/vm-desktop') return server.desktop;
    if (url === '/api/console-share/settings') return server.share;
    if (url === '/api/vms/vm-a/console-shares') return { allowed: true, links: [LINK] };
    if (url === '/api/vms/kvm/diagnose') return { substate: 'active' };
    return { links: [] };
  });
  api.put.mockImplementation(async (url, body) => {
    if (url === '/api/vm-desktop') server.desktop = { enabled: body.on, running: body.on };
    else server.share = { allowed: body.allowed, live: 0 };
    return {};
  });
  api.delete.mockResolvedValue({ status: 'ok' });
  document.body.innerHTML = `<button id="btn-vm-settings"></button><div id="vm-telemetry-header"></div>
    <div id="vm-lib"><div id="vm-grid"></div></div><div id="vm-page" hidden></div><div id="vm-settings" hidden></div>`;
  vmState.list = [
    { id: 'vm-a', name: 'Den' },
    { id: 'vm-b', name: 'Office PC' },
  ];
  vmState.telemetry = { kvm: { substate: 'module_missing' }, iso_dir: '/pool/vms/isos' };
  as(ADMIN);
});
afterEach(() => as(undefined));

describe('household switches (audit problem 1)', () => {
  it('an administrator gets real switches; anyone else reads the state in words', () => {
    const data = { desktop: { enabled: true }, share: { allowed: false }, tel: { iso_dir: '/pool/vms/isos' } };
    const admin = String(householdHtml(data, true, true));
    expect(admin).toContain('role="switch" data-set="desktop"');
    expect(admin).toContain('data-set="share"');
    const looker = String(householdHtml(data, false, false));
    expect(looker).not.toContain('role="switch"');
    expect(looker).toContain('<span class="vmset-state">On</span>');
    expect(looker).toContain('<span class="vmset-state">Off</span>');
    expect(looker).toContain('/pool/vms/isos');
    expect(looker).toContain('Private: a new machine reaches the internet');
  });

  it('Remote desktop and share links can be turned off from the page', async () => {
    await openVmSettings();
    expect($('#vm-settings').hidden).toBe(false);
    expect($('#vm-lib').hidden).toBe(true);
    const desktop = /** @type {HTMLInputElement} */ ($('input[data-set="desktop"]'));
    expect(desktop.checked).toBe(true);
    desktop.checked = false;
    desktop.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/vm-desktop', { on: false }));
    await vi.waitFor(() =>
      expect(/** @type {HTMLInputElement} */ ($('input[data-set="desktop"]')).checked).toBe(false)
    );
    const share = /** @type {HTMLInputElement} */ ($('input[data-set="share"]'));
    share.checked = false;
    share.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/console-share/settings', { allowed: false }));
    expect(showToast).toHaveBeenCalledWith('Turned off.', 'success');
  });

  it('lists the live links per machine, and Stop ends one', async () => {
    await openVmSettings();
    const group = $('[data-links-vm="vm-a"]');
    expect(group.textContent).toContain('Den');
    expect(group.textContent).toContain('made by Sam');
    expect(document.querySelector('[data-links-vm="vm-b"]')).toBeNull();
    /** @type {HTMLElement} */ (group.querySelector('button[data-stop="s1"]')).click();
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/vms/vm-a/console-shares/s1'));
  });

  it('Check again asks the server afresh and shows the new answer', async () => {
    await openVmSettings();
    expect($('#vmset-kvm').textContent).toContain('not loaded');
    /** @type {HTMLElement} */ ($('button[data-set="kvm"]')).click();
    await vi.waitFor(() => expect($('#vmset-kvm').textContent).toContain('Fast: hardware virtualization is on'));
    expect(api.get).toHaveBeenCalledWith('/api/vms/kvm/diagnose');
  });

  it('an account that may only look gets no switch and no links, and Back returns', async () => {
    as(LOOKER);
    expect(mayShareScreens()).toBe(false);
    await openVmSettings();
    expect(document.querySelector('#vm-settings input[role="switch"]')).toBeNull();
    expect(api.get).not.toHaveBeenCalledWith('/api/console-share/settings');
    expect($('#vm-settings').textContent).toContain('See the machines');
    expect($('#vm-settings').textContent).not.toContain('Change the household switches');
    /** @type {HTMLElement} */ ($('[data-set-back]')).click();
    expect($('#vm-settings').hidden).toBe(true);
    expect($('#vm-lib').hidden).toBe(false);
    closeVmSettings();
  });
});
