// Music's own settings (Settings › Apps › Music, 20 Dec): Kiboto's own music server, Navidrome and
// Connect a phone with the address as a QR code, in a dialog over Settings; Cinema settings only links here.
import { describe, it, expect, vi, afterEach } from 'vitest';

vi.mock('../components/management/docker.js', () => ({ openAppDeployModal: vi.fn(async () => {}) }));

const ms = await import('../components/music-settings.js');
const apps = await import('../components/management/apps-page.js');

const HTTPS = { protocol: 'https:', host: 'kiboto.local:8443' };
const HTTP = { protocol: 'http:', host: 'kiboto.local:8080' };
const OWN = {
  on: true,
  admin: true,
  may_use: true,
  user: 'alex',
  path: '/rest',
  passwords: [],
  folders: ['Music'],
  songs: 12,
  albums: 2,
  scanned_at: 1765800000,
  scanning: false,
};
const NAVI = { installed: false, running: false, connected: false, admin: true, people: [] };
const flush = () => new Promise((r) => setTimeout(r, 0));

afterEach(() => {
  document.body.innerHTML = '';
  delete (/** @type {any} */ (window).openManagementSection);
});

describe('Connect a phone', () => {
  it('gives the https:// address, the person’s user name and a box for the QR code', () => {
    expect(ms.playerAddress(HTTPS)).toBe('https://kiboto.local:8443');
    const box = document.createElement('div');
    box.innerHTML = String(ms.connectHtml(OWN, HTTPS));
    expect(box.querySelector('code')?.textContent).toBe('https://kiboto.local:8443');
    expect(box.querySelector('[data-mus-qr]')?.getAttribute('data-mus-qr')).toBe('https://kiboto.local:8443');
    expect(box.querySelector('[data-mus-qr]')?.getAttribute('role')).toBe('img');
    expect(box.textContent).toContain('Sign in with your user name alex');
    expect(box.querySelector('[data-mus="passwords"]')).not.toBeNull();
  });

  it('shows no address or code over plain http://, and says where to get HTTPS', () => {
    expect(ms.playerAddress(HTTP)).toBe('');
    const box = document.createElement('div');
    box.innerHTML = String(ms.connectHtml(OWN, HTTP));
    expect(box.querySelector('[data-mus-qr], code')).toBeNull();
    expect(box.textContent).toContain('https:// address');
    expect(box.querySelector('[data-mus="away"]')).not.toBeNull();
  });

  it('is not there while the server is off, or for someone who may not use it', () => {
    expect(ms.connectHtml({ ...OWN, on: false }, HTTPS)).toBe('');
    expect(ms.connectHtml({ ...OWN, may_use: false }, HTTPS)).toBe('');
    expect(ms.connectHtml(null, HTTPS)).toBe('');
  });

  it('draws the address as a QR code, and drops the box when no code can be drawn', async () => {
    const box = document.createElement('div');
    box.innerHTML = String(ms.connectHtml(OWN, HTTPS));
    expect(await ms.fillConnectQr(box)).toBe(true);
    expect(box.querySelector('[data-mus-qr] svg')).not.toBeNull();
    const empty = document.createElement('div');
    empty.innerHTML = '<div class="mus-qrbox"><span data-mus-qr=""></span></div>';
    expect(await ms.fillConnectQr(empty)).toBe(false);
    expect(empty.querySelector('.mus-qrbox')).toBeNull();
    expect(await ms.fillConnectQr(document.createElement('div'))).toBe(false);
  });
});

describe('the dialog', () => {
  function http(replies) {
    return {
      get: vi.fn(async (url) => {
        const r = replies[url];
        if (r instanceof Error) throw r;
        return r;
      }),
      put: vi.fn(async () => ({ ...OWN, on: false })),
      post: vi.fn(async () => OWN),
    };
  }

  it('opens with the music server above Navidrome, and Connect a phone under them', async () => {
    const api = http({ '/api/music/own': OWN, '/api/music/phone': NAVI });
    const dlg = await ms.openMusicSettings(api);
    expect(dlg.id).toBe('music-settings-dialog');
    const text = dlg.textContent || '';
    expect(text.indexOf('Kiboto’s own music server')).toBeLessThan(text.indexOf('Navidrome'));
    expect(dlg.querySelector('[data-mus-connect-mount]')).not.toBeNull();
    // drawn as the Settings boards draw a page: sections of rows, the control at each row's end
    expect([...dlg.querySelectorAll('.mus-sec-h')].map((h) => h.textContent)).toEqual([
      'Kiboto’s own music server',
      'Navidrome',
      'Connect a phone',
    ]);
    const rows = [...dlg.querySelectorAll('.mus-row')];
    expect(rows.map((r) => r.querySelector('.mus-row-l')?.textContent)).toEqual([
      'Open to phone players',
      'Music library',
      'Navidrome for phone players',
      'Needs an https:// address', // the test page is http://
    ]);
    expect(rows[0].lastElementChild?.matches('[data-mown-switch]')).toBe(true);
    expect(rows[1].textContent).toContain('Songs: 12 · albums: 2');
    expect(rows[1].lastElementChild?.matches('[data-mown="scan"]')).toBe(true);
    expect(rows[2].lastElementChild?.matches('[data-mph="install"]')).toBe(true);
    expect(dlg.querySelector('.mus-foot [data-mus-close]')).not.toBeNull();
  });

  it('leaves Navidrome out for someone who may not see it; turning the server off takes Connect a phone away', async () => {
    const api = http({ '/api/music/own': OWN, '/api/music/phone': new Error('403') });
    const dlg = await ms.openMusicSettings(api);
    expect(dlg.textContent).not.toContain('Navidrome');
    const mount = /** @type {HTMLElement} */ (dlg.querySelector('[data-mus-connect-mount]'));
    mount.innerHTML = String(ms.connectHtml(OWN, HTTPS)); // as on an https:// page
    const sw = /** @type {HTMLInputElement} */ (dlg.querySelector('[data-mown-switch]'));
    sw.checked = false;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/music/own', { on: false }));
    await vi.waitFor(() => expect(mount.innerHTML.trim()).toBe(''));
    expect(api.get).not.toHaveBeenCalledWith('/api/music/phone', expect.anything());
    expect(dlg.textContent).toContain('Kiboto gives phone players no answer');
  });

  it('opens My account for passwords and Away from home for HTTPS, closing itself; Close and Escape close it', async () => {
    const open = vi.fn();
    /** @type {any} */ (window).openManagementSection = open;
    const after = vi.fn();
    const api = http({ '/api/music/own': OWN, '/api/music/phone': NAVI });
    let dlg = await ms.openMusicSettings(api, after);
    const mount = /** @type {HTMLElement} */ (dlg.querySelector('[data-mus-connect-mount]'));
    mount.innerHTML = String(ms.connectHtml(OWN, HTTPS));
    /** @type {HTMLElement} */ (dlg.querySelector('[data-mus="passwords"]')).click();
    expect(open).toHaveBeenCalledWith('settings/you/account');
    expect(document.getElementById('music-settings-dialog')).toBeNull();
    expect(after).toHaveBeenCalled();
    dlg = await ms.openMusicSettings(api);
    dlg.querySelector('[data-mus-connect-mount]').innerHTML = String(ms.connectHtml(OWN, HTTP));
    /** @type {HTMLElement} */ (dlg.querySelector('[data-mus="away"]')).click();
    expect(open).toHaveBeenCalledWith('settings/away');
    dlg = await ms.openMusicSettings(api);
    /** @type {HTMLElement} */ (dlg.querySelector('[data-mus-close]')).click();
    expect(document.getElementById('music-settings-dialog')).toBeNull();
    dlg = await ms.openMusicSettings(api);
    dlg.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(document.getElementById('music-settings-dialog')).toBeNull();
    dlg = await ms.openMusicSettings(api);
    dlg.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', bubbles: true }));
    expect(document.getElementById('music-settings-dialog')).not.toBeNull();
    await flush();
  });
});

describe('Settings › Apps', () => {
  it('has a Music card for adults, with its own icon, that opens these settings', async () => {
    const row = apps.APP_ROWS.find((r) => r.id === 'music');
    expect(row?.name()).toBe('Music');
    expect(row?.route).toBe('videos');
    expect(row?.who).toBe('adults');
    document.body.innerHTML = '<ul id="apps-list-mount"></ul>';
    await apps.renderAppsPage(document, { role_id: 'admin', scopes: ['*'] });
    const card = document.querySelector('[data-app-row="music"]');
    expect(card?.querySelector('.apps-card-ic svg use')?.getAttribute('href')).toContain('#zi-music');
    expect(document.querySelector('[data-app-row="videos"] .apps-card-ic use')?.getAttribute('href')).toBe('#i-video');
  });

  it('says on the card whether the music server is on, and how many songs it has for an administrator', async () => {
    const { api } = await import('../api.js');
    const row = apps.APP_ROWS.find((r) => r.id === 'music');
    const get = vi.spyOn(api, 'get');
    get.mockResolvedValueOnce({ on: false, admin: true });
    expect(await row?.status?.()).toEqual(['Music server off', 'idle']);
    get.mockResolvedValueOnce({ on: true, admin: true, songs: 1520 });
    expect(await row?.status?.()).toEqual(['1520 songs']);
    get.mockResolvedValueOnce({ on: true, admin: false });
    expect(await row?.status?.()).toEqual(['Music server on']);
    get.mockRejectedValueOnce(new Error('403'));
    expect(await row?.status?.()).toBeNull();
    get.mockRestore();
  });
});
