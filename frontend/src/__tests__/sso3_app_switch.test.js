// Sign in with Kiboto for App Center apps (sso-3): the install sheet's box and an installed app's switch.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn() },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showDangerConfirm: vi.fn((title, msg, ok) => ok()),
  showConfirmToast: vi.fn((title, msg, ok) => ok()),
}));

import { api } from '../api.js';
import { showConfirmToast, showDangerConfirm, showToast } from '../toast.js';
import { installChoice, installChoiceHtml, mountAppSwitch, switchHtml } from '../components/sso-app-switch.js';

const flush = () => new Promise((r) => setTimeout(r, 0));
const STATE = {
  name: 'grafana',
  app_name: 'Grafana',
  supported: true,
  provider_on: true,
  on: false,
  unfinished: [],
};

describe('the install sheet', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="m" hidden></div>';
  });

  it('shows the box ticked when the app can sign in with Kiboto, and sends what it says', async () => {
    api.get.mockResolvedValue({ app_id: 'grafana', offered: true });
    const mount = /** @type {HTMLElement} */ (document.getElementById('m'));
    const pick = await installChoice(mount, 'grafana', 'Grafana');
    expect(api.get).toHaveBeenCalledWith('/api/sso-provider/catalog/grafana');
    expect(mount.hidden).toBe(false);
    const box = /** @type {HTMLInputElement} */ (mount.querySelector('input[name="ssoc-install"]'));
    expect(box.checked).toBe(true);
    expect(mount.textContent).toContain('Grafana');
    expect(pick()).toBe(true);
    box.checked = false;
    expect(pick()).toBe(false);
  });

  it('shows nothing and sends nothing when it is not offered or not allowed', async () => {
    const mount = /** @type {HTMLElement} */ (document.getElementById('m'));
    api.get.mockResolvedValue({ offered: false });
    expect((await installChoice(mount, 'jellyfin'))()).toBeUndefined();
    expect(mount.hidden).toBe(true);
    api.get.mockRejectedValue(new Error('403'));
    expect((await installChoice(mount, 'grafana'))()).toBeUndefined();
    expect((await installChoice(null, 'grafana'))()).toBeUndefined();
    expect(String(installChoiceHtml('<b>x</b>'))).not.toContain('<b>x</b>');
  });
});

describe("an installed app's switch", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="m"></div>';
  });

  it('draws each state', () => {
    expect(switchHtml({ ...STATE, supported: false })).toBe('');
    expect(String(switchHtml({ ...STATE, provider_on: false }))).toContain('Settings');
    const off = document.createElement('div');
    off.innerHTML = String(switchHtml(STATE));
    expect(off.querySelector('[data-ssoc-act="on"]')).not.toBeNull();
    const on = document.createElement('div');
    on.innerHTML = String(switchHtml({ ...STATE, on: true, unfinished: ['Connecting it'] }));
    expect(on.querySelector('[data-ssoc-act="off"]')).not.toBeNull();
    expect(on.querySelector('[data-ssoc-act="again"]')).not.toBeNull();
    expect(on.textContent).toContain('Connecting it');
  });

  it('turns it on after a confirmation, with the address in the browser', async () => {
    api.get.mockResolvedValue(STATE);
    api.post.mockResolvedValue({ ...STATE, on: true });
    const mount = /** @type {HTMLElement} */ (document.getElementById('m'));
    await mountAppSwitch(mount, 'grafana');
    expect(mount.hidden).toBe(false);
    /** @type {HTMLElement} */ (mount.querySelector('[data-ssoc-act="on"]')).click();
    await flush();
    expect(showConfirmToast).toHaveBeenCalled();
    expect(api.post).toHaveBeenCalledWith('/api/sso-provider/installed/grafana/on', { host: window.location.hostname });
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('Grafana'), 'success');
    expect(mount.querySelector('[data-ssoc-act="off"]')).not.toBeNull();
  });

  it('turns it off after a warning, and says why when that fails', async () => {
    api.get.mockResolvedValue({ ...STATE, on: true });
    api.post.mockRejectedValue(Object.assign(new Error('x'), { body: { detail: 'did not restart' } }));
    const mount = /** @type {HTMLElement} */ (document.getElementById('m'));
    await mountAppSwitch(mount, 'grafana');
    /** @type {HTMLElement} */ (mount.querySelector('[data-ssoc-act="off"]')).click();
    await flush();
    expect(showDangerConfirm).toHaveBeenCalled();
    expect(api.post).toHaveBeenCalledWith('/api/sso-provider/installed/grafana/off', {});
    expect(mount.querySelector('[data-ssoc-msg]')?.textContent).toContain('did not restart');
  });

  it('tries an unfinished part again without asking', async () => {
    api.get.mockResolvedValue({ ...STATE, on: true, unfinished: ['Waiting'] });
    api.post.mockResolvedValue({ ...STATE, on: true });
    const mount = /** @type {HTMLElement} */ (document.getElementById('m'));
    await mountAppSwitch(mount, 'grafana');
    /** @type {HTMLElement} */ (mount.querySelector('[data-ssoc-act="again"]')).click();
    await flush();
    expect(showConfirmToast).not.toHaveBeenCalled();
    expect(api.post).toHaveBeenCalledWith('/api/sso-provider/installed/grafana/on', expect.any(Object));
  });

  it('stays hidden for someone who may not see it', async () => {
    api.get.mockRejectedValue(new Error('403'));
    const mount = /** @type {HTMLElement} */ (document.getElementById('m'));
    await mountAppSwitch(mount, 'grafana');
    expect(mount.hidden).toBe(true);
    await mountAppSwitch(null, 'grafana');
  });
});
