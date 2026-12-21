// hs-4: people's devices on this NAS's own private network. The list with when each device was seen,
// My account's section and a person's page in People, and the Add a device window (steps per system,
// the one-time key, a pasted sign-in link), with the API stubbed.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn() },
  auth: { getPageKey: () => 'pk-1' },
  PAGE_KEY_HEADER: 'X-Kiboto-Page',
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn((_title, _msg, yes) => yes()),
}));
vi.mock('../utils.js', async (orig) => ({ ...(await orig()), copyText: vi.fn(async () => true) }));
vi.mock('qrcode', () => ({ default: { toString: vi.fn(async (text) => `<svg data-qr="${text.length}"></svg>`) } }));

import { api } from '../api.js';
import { showConfirmToast, showToast } from '../toast.js';
import { copyText } from '../utils.js';
import * as hd from '../components/headscale-devices.js';

const URL = 'https://home.duckdns.org';
const KEY = 'hskey-auth-c0ffeec0ffeec0ffeec0ffeec0ffee0042';
const DAY = 86400;
const NOW_S = 1_800_000_000;
const PHONE = {
  id: '2',
  name: 'sams-pixel',
  hostname: 'pixel',
  ip: '100.64.0.2',
  online: false,
  last_seen: NOW_S - 3600,
  unseen: false,
  expired: false,
};
const OLD = {
  ...PHONE,
  id: '3',
  name: 'old-laptop',
  hostname: 'old-laptop',
  last_seen: NOW_S - 120 * DAY,
  unseen: true,
};
const MINE = {
  on: true,
  running: true,
  url: URL,
  group: 'adults',
  can_add: true,
  devices: [PHONE, OLD],
  window: null,
  added: [],
};

const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
  HTMLDialogElement.prototype.showModal ??= function () {
    this.setAttribute('open', '');
  };
  HTMLDialogElement.prototype.close ??= function () {
    this.removeAttribute('open');
    this.dispatchEvent(new Event('close'));
  };
});

afterEach(() => {
  vi.useRealTimers();
});

describe('the words', () => {
  it('names every system, steps for each, and the command only for computers', () => {
    expect(new Set(hd.SYSTEMS.map(hd.systemName)).size).toBe(hd.SYSTEMS.length);
    expect(hd.systemName('x')).toBe('x');
    for (const os of hd.SYSTEMS) expect(hd.stepsFor(os).length).toBeGreaterThan(1);
    expect(hd.stepsFor('nope')).toEqual(hd.stepsFor('android'));
    expect(hd.commandFor('linux', URL, KEY)).toBe(`sudo tailscale up --login-server=${URL} --auth-key=${KEY}`);
    expect(hd.commandFor('windows', URL, KEY)).toBe(`tailscale login --login-server=${URL} --auth-key=${KEY}`);
    expect(hd.commandFor('macos', URL, KEY)).toContain('tailscale login');
    expect(hd.commandFor('android', URL, KEY)).toBe('');
    expect(hd.commandFor('linux', URL, '')).toBe('');
  });

  it('guesses the system this browser runs on', () => {
    expect(hd.guessSystem('Mozilla/5.0 (Linux; Android 15)')).toBe('android');
    expect(hd.guessSystem('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)')).toBe('ios');
    expect(hd.guessSystem('Mozilla/5.0 (Macintosh; Intel Mac OS X 15_0)')).toBe('macos');
    expect(hd.guessSystem('Mozilla/5.0 (Windows NT 10.0)')).toBe('windows');
    expect(hd.guessSystem('Mozilla/5.0 (X11; Linux x86_64)')).toBe('linux');
    expect(hd.guessSystem('')).toBe('android');
  });

  it('says when a device was seen', () => {
    expect(hd.seenWords({ online: true })).toBe('Online now');
    expect(hd.seenWords({ online: false, last_seen: 0 })).toBe('Not seen yet');
    expect(hd.seenWords(PHONE)).toMatch(/^Last seen /);
    expect(hd.devicesUrl()).toBe('/api/network/headscale/devices');
    expect(hd.devicesUrl('a b')).toBe('/api/network/headscale/devices/people/a%20b');
  });
});

describe('the list', () => {
  it('marks a device not seen for 90 days and one that was signed out', () => {
    const div = document.createElement('div');
    div.innerHTML = hd.devicesHtml({ ...MINE, devices: [PHONE, OLD, { ...PHONE, id: '4', expired: true }] });
    const rows = div.querySelectorAll('[data-hsd-device]');
    expect(rows.length).toBe(3);
    expect(rows[0].querySelector('.kb-tag')).toBe(null);
    expect(rows[0].textContent).toContain('100.64.0.2');
    expect(rows[1].textContent).toContain('Not seen for 90 days');
    expect(rows[2].textContent).toContain('Signed out');
    expect(div.querySelector('[data-hsd-add]')).not.toBe(null);
    expect(div.querySelector('[data-hsd-remove-all]')).toBe(null); // only on an administrator's view
  });

  it('says what a kid, a guest and an empty list see', () => {
    const div = document.createElement('div');
    div.innerHTML = hd.devicesHtml({ ...MINE, group: 'kids', can_add: false, devices: [] });
    expect(div.textContent).toContain('An administrator adds your devices');
    expect(div.textContent).toContain('None yet');
    expect(div.querySelector('[data-hsd-add]')).toBe(null);
    div.innerHTML = hd.devicesHtml({ ...MINE, group: '', can_add: false, devices: [] });
    expect(div.textContent).toContain('Guests have no devices');
    div.innerHTML = hd.devicesHtml({ ...MINE, running: false });
    expect(div.textContent).toContain('not running right now');
    expect(String(hd.devicesHtml({ on: false }))).toBe('');
    expect(String(hd.devicesHtml(null))).toBe('');
  });

  it('gives an administrator Remove all and the refused rules', () => {
    const div = document.createElement('div');
    div.innerHTML = hd.devicesHtml({ ...MINE, rules_error: 'test failed' }, 'Den');
    expect(div.querySelector('[data-hsd-remove-all]')?.textContent).toContain('Remove all of Den’s devices');
    expect(div.textContent).toContain('refused the newest access rules');
    div.innerHTML = hd.devicesHtml({ ...MINE, devices: [] }, 'Den');
    expect(div.textContent).toContain('No devices yet.');
  });
});

function accountPage() {
  document.body.innerHTML = '<section id="acc-g-services"><div data-admin-only></div></section>';
}

describe('My account', () => {
  it('shows the section only while the server is on, and removes a device after asking', async () => {
    accountPage();
    api.get.mockResolvedValueOnce({ on: false });
    expect(await hd.installMyDevices()).toBe(null);
    expect(document.getElementById('account-hsdev-mount')).toBe(null);
    api.get.mockResolvedValueOnce({ ...MINE, group: '', devices: [] });
    expect(await hd.installMyDevices()).toBe(null);
    api.get.mockRejectedValueOnce(new Error('no'));
    expect(await hd.installMyDevices()).toBe(null);

    api.get.mockResolvedValue(MINE);
    const mount = await hd.installMyDevices();
    expect(mount?.closest('section')?.querySelector('h4')?.textContent).toBe('Devices away from home');
    expect(mount?.querySelectorAll('[data-hsd-device]').length).toBe(2);
    expect(await hd.installMyDevices()).toBe(mount); // drawn once
    api.post.mockResolvedValueOnce({ removed: 1 });
    api.get.mockResolvedValueOnce({ ...MINE, devices: [PHONE] });
    /** @type {HTMLElement} */ (mount?.querySelector('[data-hsd-remove="3"]')).click();
    await flush();
    await flush();
    expect(showConfirmToast).toHaveBeenCalled();
    expect(api.post).toHaveBeenCalledWith('/api/network/headscale/devices/remove', { device_id: '3' });
    expect(mount?.querySelectorAll('[data-hsd-device]').length).toBe(1);
    api.post.mockRejectedValueOnce(new Error('refused'));
    /** @type {HTMLElement} */ (mount?.querySelector('[data-hsd-remove="2"]')).click();
    await flush();
    expect(showToast).toHaveBeenCalledWith('refused', 'error');
  });
});

describe('a person’s page in People', () => {
  it('adds the section after how they sign in, with Remove all for that person', async () => {
    document.body.innerHTML =
      '<div id="person-page"><section aria-labelledby="pp-signin"></section><section id="end"></section></div>';
    const page = /** @type {HTMLElement} */ (document.getElementById('person-page'));
    api.get.mockResolvedValueOnce({ on: false });
    expect(await hd.installDevicesFor(page, { id: 'k-1', display_name: 'Den' })).toBe(null);
    expect(await hd.installDevicesFor(null, { id: 'k-1' })).toBe(null);
    api.get.mockResolvedValue({ ...MINE, group: 'kids' });
    const section = await hd.installDevicesFor(page, { id: 'k-1', display_name: 'Den' });
    expect(api.get).toHaveBeenCalledWith('/api/network/headscale/devices/people/k-1');
    expect(section?.previousElementSibling?.getAttribute('aria-labelledby')).toBe('pp-signin');
    expect(await hd.installDevicesFor(page, { id: 'k-1', display_name: 'Den' })).toBe(section); // one section
    api.post.mockResolvedValueOnce({ removed: 2 });
    /** @type {HTMLElement} */ (section?.querySelector('[data-hsd-remove-all]')).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/network/headscale/devices/remove', { user_id: 'k-1', every: true });
  });
});

describe('Add a device', () => {
  it('shows the address, the steps and the key once, and closes the unused window', async () => {
    api.post.mockResolvedValueOnce({ key: KEY, until: NOW_S + 900, url: URL });
    const after = vi.fn();
    const dlg = await hd.openAddDevice({ after });
    expect(api.post).toHaveBeenCalledWith('/api/network/headscale/devices/add', {});
    const pickOs = (os) => {
      const pick = /** @type {HTMLSelectElement} */ (dlg?.querySelector('[data-hsd-os]'));
      pick.value = os;
      pick.dispatchEvent(new Event('change', { bubbles: true }));
    };
    pickOs('android');
    expect(dlg?.querySelector('[data-hsd-url]')?.textContent).toBe(URL);
    expect(dlg?.querySelector('[data-hsd-key]')?.textContent).toBe(KEY);
    expect(dlg?.querySelectorAll('.remote-qr').length).toBe(2); // the address and, on your own screen, the key
    pickOs('linux');
    expect(dlg?.querySelector('[data-hsd-key]')?.textContent).toBe(
      `sudo tailscale up --login-server=${URL} --auth-key=${KEY}`
    );
    expect(dlg?.querySelectorAll('.remote-qr').length).toBe(1);
    /** @type {HTMLElement} */ (dlg?.querySelector('[data-hsd-copy="cmd"]')).click();
    await flush();
    expect(copyText).toHaveBeenCalledWith(`sudo tailscale up --login-server=${URL} --auth-key=${KEY}`);
    /** @type {HTMLElement} */ (dlg?.querySelector('[data-hsd-copy="url"]')).click();
    await flush();
    expect(copyText).toHaveBeenCalledWith(URL);
    pickOs('ios');
    expect(dlg?.querySelector('[data-hsd-key]')).toBe(null); // the iPhone signs in on a web page
    api.post.mockResolvedValueOnce({ closed: true });
    /** @type {HTMLElement} */ (dlg?.querySelector('[data-hsd-close]')).click();
    await flush();
    expect(api.post).toHaveBeenLastCalledWith('/api/network/headscale/devices/close', {});
    expect(document.getElementById('hs-dev-dialog')).toBe(null);
    expect(after).toHaveBeenCalled();
  });

  it('for another person: their key without its QR code, and a pasted sign-in link', async () => {
    api.post.mockResolvedValueOnce({ key: KEY, until: NOW_S + 900, url: URL });
    const dlg = await hd.openAddDevice({ userId: 'k-1', name: 'Den' });
    expect(dlg?.querySelector('h2')?.textContent).toBe('Add a device for Den');
    expect(dlg?.querySelectorAll('.remote-qr').length).toBe(1); // the address only
    const form = /** @type {HTMLFormElement} */ (dlg?.querySelector('[data-hsd-paste]'));
    /** @type {HTMLInputElement} */ (form.elements.namedItem('code')).value = ` ${URL}/register/AbCdEf123456 `;
    api.post.mockRejectedValueOnce(new Error('That isn’t a sign-in link from the device.'));
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await flush();
    expect(showToast).toHaveBeenCalledWith('That isn’t a sign-in link from the device.', 'error');
    api.post.mockResolvedValueOnce({ device: { name: 'dens-ipad', hostname: 'ipad' } });
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await flush();
    expect(api.post).toHaveBeenLastCalledWith('/api/network/headscale/devices/register', {
      user_id: 'k-1',
      code: `${URL}/register/AbCdEf123456`,
    });
    expect(dlg?.textContent).toContain('Added: dens-ipad');
    expect(dlg?.textContent).not.toContain(KEY);
    dlg?.close();
    await flush();
    expect(api.post).not.toHaveBeenCalledWith('/api/network/headscale/devices/close', { user_id: 'k-1' });
  });

  it('notices the device that joined, and a window that ended', async () => {
    vi.useFakeTimers();
    api.post.mockResolvedValueOnce({ key: KEY, until: NOW_S + 900, url: URL });
    const after = vi.fn();
    const dlg = await hd.openAddDevice({ after });
    api.get.mockResolvedValueOnce({ ...MINE, window: { until: NOW_S + 900 } });
    await vi.advanceTimersByTimeAsync(5000);
    expect(dlg?.querySelector('[data-hsd-key]')).not.toBe(null);
    api.get.mockRejectedValueOnce(new Error('offline'));
    await vi.advanceTimersByTimeAsync(5000);
    api.get.mockResolvedValueOnce({ ...MINE, added: ['sams-pixel'] });
    await vi.advanceTimersByTimeAsync(5000);
    expect(dlg?.textContent).toContain('Added: sams-pixel');
    expect(after).toHaveBeenCalled();

    api.post.mockResolvedValueOnce({ key: KEY, until: NOW_S + 900, url: URL });
    const next = await hd.openAddDevice({});
    api.get.mockResolvedValueOnce({ ...MINE, window: null });
    await vi.advanceTimersByTimeAsync(5000);
    expect(next?.textContent).toContain('This window has closed');
    expect(next?.textContent).not.toContain(KEY);
  });

  it('says why a window did not open', async () => {
    api.post.mockRejectedValueOnce(new Error('An administrator adds your devices, in People.'));
    expect(await hd.openAddDevice()).toBe(null);
    expect(showToast).toHaveBeenCalledWith('An administrator adds your devices, in People.', 'error');
  });

  it('opens from the list’s Add button', async () => {
    accountPage();
    api.get.mockResolvedValue(MINE);
    const mount = await hd.installMyDevices();
    api.post.mockResolvedValueOnce({ key: KEY, until: NOW_S + 900, url: URL });
    /** @type {HTMLElement} */ (mount?.querySelector('[data-hsd-add]')).click();
    await vi.waitFor(() => expect(document.getElementById('hs-dev-dialog')).not.toBe(null));
  });
});
