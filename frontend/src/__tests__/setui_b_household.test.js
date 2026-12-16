/**
 * setui-b: household and personal settings each in their own place. The NAS's time zone is set under
 * System › Date and time (not by a box under a person's own clock); the household wallpaper and Start
 * pins are in People › Everyone's desktop (not among a person's own look); a person's own TMDb and
 * OpenSubtitles keys are in Video settings (My account links there).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const setDefault = vi.hoisted(() => vi.fn());
vi.mock('../components/wallpaper-pane.js', () => ({ setHouseholdDefault: setDefault }));
const install = vi.hoisted(() => vi.fn());
vi.mock('../components/management/media-online.js', () => ({ installMediaOnline: install }));
const preview = vi.hoisted(() => ({ applyDashboardLayout: vi.fn(), persistDashboardLayout: vi.fn() }));
vi.mock('../components/mini-preview.js', () => preview);

const { api } = await import('../api.js');
const { state } = await import('../state.js');
const { KibotoEventBus } = await import('../event-bus.js');
const zone = await import('../components/management/server-zone.js');
const hhd = await import('../components/household-desktop.js');
const { BUILTIN_WALLPAPERS } = await import('../components/wallpaper-presets.js');
const vset = await import('../components/videos/videos-settings.js');
const { PAGE_LOADERS } = await import('../components/management/moved-pages.js');

const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const flush = () => new Promise((r) => setTimeout(r, 0));
const doc = () => new DOMParser().parseFromString(MW, 'text/html');
const ADMIN = { username: 'sam', role_id: 'superadmin', scopes: ['*'] };
const MEMBER = { username: 'jo', role_id: 'share_user', scopes: ['shares:read'] };

describe('the NAS’s time zone, in System › Date and time', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '<div id="server-zone-mount" hidden></div>';
  });

  it('the page holds it on every host, beside the machine’s own clock', () => {
    const d = doc();
    const pane = d.getElementById('mgmt-pane-sys-time');
    expect(pane?.querySelector('#server-zone-mount')).not.toBeNull();
    expect(pane?.querySelector('#machine-clock-mount')).not.toBeNull();
    const item = d.querySelector('[data-settings-page="system/time"]');
    expect(item?.hasAttribute('data-machine-only')).toBe(false); // a Companion host has a zone too
    expect(item?.hasAttribute('hidden')).toBe(false);
    expect(d.getElementById('tz-apply-server')).toBeNull(); // no longer under a person's own clock
  });

  it('draws the NAS’s zone and saves a new one with the front screen’s clock', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ timezone: 'Europe/Berlin' });
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    expect(await zone.renderServerZone()).toBe(true);
    const sel = /** @type {HTMLSelectElement} */ (document.getElementById('server-zone-select'));
    expect(sel.value).toBe('Europe/Berlin');
    expect(document.getElementById('server-zone-mount')?.hidden).toBe(false);
    sel.value = 'Asia/Tokyo';
    sel.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(put).toHaveBeenCalledWith('/api/system/identity', { timezone: 'Asia/Tokyo' }));
    await vi.waitFor(() => expect(preview.persistDashboardLayout).toHaveBeenCalled());
    expect(state.currentTimezone).toBe('Asia/Tokyo');
  });

  it('a refused change goes back and says why; no answer, no control', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ timezone: 'UTC' });
    vi.spyOn(api, 'put').mockRejectedValue(new Error('nope'));
    await zone.renderServerZone();
    const sel = /** @type {HTMLSelectElement} */ (document.getElementById('server-zone-select'));
    sel.value = 'Asia/Tokyo';
    sel.dispatchEvent(new Event('change'));
    const err = /** @type {HTMLElement} */ (document.querySelector('[data-zone-error]'));
    await vi.waitFor(() => expect(err.hidden).toBe(false));
    expect(err.textContent).toContain('nope');
    expect(sel.value).toBe('UTC');
    vi.spyOn(api, 'get').mockRejectedValue(new Error('403'));
    expect(await zone.renderServerZone()).toBe(false);
    expect(document.getElementById('server-zone-mount')?.hidden).toBe(true);
    document.body.innerHTML = '';
    expect(await zone.renderServerZone()).toBe(false);
  });

  it('opening the page draws it', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ timezone: 'UTC' });
    PAGE_LOADERS['mgmt-pane-sys-time']();
    await vi.waitFor(() => expect(document.getElementById('server-zone-select')).not.toBeNull());
    expect(get).toHaveBeenCalledWith('/api/system/identity');
  });
});

describe('People › Everyone’s desktop', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    setDefault.mockClear();
    document.body.innerHTML = '<section><div id="household-mount"></div></section><section id="next"></section>';
  });

  it('an administrator gets the household wallpaper and the Start pins, after Household rules', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({
      files: ['lake.png', 'home.png'],
      household: 'home.png',
      can_manage: true,
    });
    const asked = vi.fn();
    const off = KibotoEventBus.on('settings:household-start', asked);
    expect(await hhd.renderHouseholdDesktop(ADMIN)).toBe(true);
    const section = /** @type {HTMLElement} */ (document.getElementById('hhd-section'));
    expect(section.hidden).toBe(false);
    expect(section.previousElementSibling?.querySelector('#household-mount')).not.toBeNull();
    expect(section.textContent).toContain('Everyone’s desktop');
    const sel = /** @type {HTMLSelectElement} */ (document.getElementById('hhd-wallpaper-select'));
    expect([...sel.options].map((o) => o.value)).toEqual([
      '',
      ...BUILTIN_WALLPAPERS.map((wp) => `preset:${wp.id}`),
      'lake.png',
      'home.png',
    ]);
    expect(sel.value).toBe('home.png');
    sel.value = 'lake.png';
    sel.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(setDefault).toHaveBeenCalledWith('lake.png'));
    sel.value = '';
    sel.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(setDefault).toHaveBeenCalledWith(null));
    expect(asked.mock.calls[0][0]).toBe(document.getElementById('hhd-start'));
    await hhd.renderHouseholdDesktop(ADMIN);
    expect(document.querySelectorAll('#hhd-section')).toHaveLength(1);
    off();
  });

  it('nobody else gets it, and nothing is drawn without Household rules', async () => {
    const get = vi.spyOn(api, 'get');
    expect(await hhd.renderHouseholdDesktop(MEMBER)).toBe(false);
    expect(await hhd.renderHouseholdDesktop(null)).toBe(false);
    expect(document.getElementById('hhd-section')).toBeNull();
    expect(get).not.toHaveBeenCalled();
    document.body.innerHTML = '';
    expect(await hhd.renderHouseholdDesktop(ADMIN)).toBe(false);
  });

  it('a wallpaper list that cannot be read leaves only the pins', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new Error('down'));
    await hhd.renderHouseholdDesktop(ADMIN);
    expect(document.getElementById('hhd-wallpaper')?.hidden).toBe(true);
  });
});

describe('your own TMDb and OpenSubtitles keys, in Video settings', () => {
  it('My account links to Video settings instead of holding the card', () => {
    const d = doc();
    expect(d.getElementById('account-media-mount')).toBeNull();
    const btn = d.getElementById('acc-open-video-settings');
    expect(btn?.closest('#mgmt-pane-account')).not.toBeNull();
  });

  it('Video settings draws the card in For you, for adults', async () => {
    install.mockClear();
    const body = document.createElement('div');
    const lib = { adult: true, folders: [] };
    body.innerHTML = String(vset.settingsHtml({ lib, online: null, ratings: null, offline: null }));
    const mount = body.querySelector('.is-me [data-vset-own-online]');
    expect(mount).not.toBeNull();
    const bound = vset.bindSettings({ body, get: vi.fn(), data: { lib }, reload: vi.fn() });
    expect(install).not.toHaveBeenCalled(); // drawn the first time Add… opens it
    /** @type {HTMLElement} */ (body.querySelector('[data-vset-toggle="vset-own"]')).click();
    await vi.waitFor(() => expect(install).toHaveBeenCalledWith(mount));
    bound.destroy();
  });
});
