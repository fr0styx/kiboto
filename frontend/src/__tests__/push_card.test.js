import { describe, it, expect, vi, beforeAll, afterAll } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

describe('push card (M1)', () => {
  it('decodes the VAPID key to the 65-byte point browsers expect', async () => {
    const { keyBytes } = await import('../components/push-card.js');
    const raw = new Uint8Array(65).map((_, i) => i);
    const b64u = btoa(String.fromCharCode(...raw))
      .replace(/\+/g, '-')
      .replace(/\//g, '_')
      .replace(/=+$/, '');
    expect(Array.from(keyBytes(b64u))).toEqual(Array.from(raw));
  });

  it('tells iPhone users to install the app first', async () => {
    const { pushSupport } = await import('../components/push-card.js');
    expect(pushSupport({ navigator: { userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)' } })).toEqual({
      ok: false,
      reason: 'ios-install',
    });
    expect(
      pushSupport({ navigator: { serviceWorker: {}, userAgent: 'x' }, PushManager: {}, Notification: {} }).ok
    ).toBe(true);
  });
});

describe('your devices with notifications (E12)', () => {
  beforeAll(async () => {
    vi.stubGlobal('crypto', (await import('node:crypto')).webcrypto); // a secure page has Web Crypto
  });
  afterAll(() => vi.unstubAllGlobals());

  it('names a device the way people know it', async () => {
    const { deviceName } = await import('../components/push-card.js');
    expect(
      deviceName(
        'Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36'
      )
    ).toBe('Chrome on Android');
    expect(
      deviceName(
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 15_1) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15'
      )
    ).toBe('Safari on macOS');
    expect(
      deviceName('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36 Edg/131.0')
    ).toBe('Edge on Windows');
    expect(deviceName('Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0')).toBe(
      'Firefox on Linux'
    );
    expect(deviceName('')).toBe('A browser');
  });

  it('works out the id the server gives a subscription', async () => {
    const { deviceIdOf } = await import('../components/push-card.js');
    // sha256("https://fcm.googleapis.com/fcm/send/abc")[:16], as backend/services/web_push.device_id
    const { createHash } = await import('node:crypto');
    const want = createHash('sha256').update('https://fcm.googleapis.com/fcm/send/abc').digest('hex').slice(0, 16);
    expect(await deviceIdOf('https://fcm.googleapis.com/fcm/send/abc')).toBe(want);
  });

  it('lists them, marks this one, and removes another by its id', async () => {
    const { api } = await import('../api.js');
    api.delete = vi.fn().mockResolvedValue({ removed: true });
    const { createHash } = await import('node:crypto');
    const here = 'https://fcm.googleapis.com/fcm/send/here';
    const hereId = createHash('sha256').update(here).digest('hex').slice(0, 16);
    api.get.mockResolvedValueOnce([
      {
        id: hereId,
        ua: 'Mozilla/5.0 (Linux; Android 15) Chrome/131.0 Mobile',
        created: 1764460800,
        endpoint_host: 'fcm.googleapis.com',
      },
      {
        id: 'aaaaaaaaaaaaaaaa',
        ua: 'Mozilla/5.0 (Windows NT 10.0) Firefox/133.0',
        created: 1764374400,
        endpoint_host: 'updates.push.services.mozilla.com',
      },
    ]);
    const { renderPushDevices } = await import('../components/push-card.js');
    const host = document.createElement('div');
    document.body.append(host);
    await renderPushDevices(host, { endpoint: here });
    const items = [...host.querySelectorAll('.push-device')];
    expect(items).toHaveLength(2);
    expect(items[0].textContent).toContain('Chrome on Android');
    expect(items[0].textContent).toContain('This device');
    expect(items[1].textContent).not.toContain('This device');
    const remove = /** @type {HTMLElement} */ (items[1].querySelector('.btn-pill-toggle'));
    expect(remove.getAttribute('aria-label')).toBe('Remove: Firefox on Windows');
    remove.click();
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/push/devices/aaaaaaaaaaaaaaaa'));
  });

  it('shows nothing when there are no devices or the list could not be read', async () => {
    const { api } = await import('../api.js');
    const { renderPushDevices } = await import('../components/push-card.js');
    const host = document.createElement('div');
    api.get.mockResolvedValueOnce([]);
    await renderPushDevices(host, null);
    api.get.mockRejectedValueOnce(new Error('500'));
    await renderPushDevices(host, null);
    expect(host.children).toHaveLength(0);
  });

  it('lists the devices even on a browser that cannot receive notifications itself', async () => {
    const { api } = await import('../api.js');
    api.get.mockResolvedValueOnce([
      { id: 'bbbbbbbbbbbbbbbb', ua: 'Mozilla/5.0 (Linux; Android 15) Chrome/131.0', created: 1764460800 },
    ]);
    document.body.innerHTML = '<div id="push-device-card"></div>';
    const { renderPushCard } = await import('../components/push-card.js');
    await renderPushCard(); // jsdom has no service worker: unsupported here
    const card = document.getElementById('push-device-card');
    expect(card.textContent).toContain('This browser cannot receive notifications.');
    expect(card.querySelectorAll('.push-device')).toHaveLength(1);
    // the board's row: a drawn phone icon, the name and what it says beside it (no emoji, no page-size title)
    const head = card.querySelector('.push-head');
    expect(head.querySelector('svg.push-ico[aria-hidden="true"] path')).not.toBeNull();
    expect(head.querySelector('.push-words .push-title').textContent).toBe('Notifications on this device');
    expect(head.querySelector('.push-words .push-desc').textContent).toContain('cannot receive');
    expect(card.querySelector('.kb-title')).toBeNull();
    expect(card.textContent).not.toContain('📱');
  });

  it('a browser that can: the words under the name, then the button under the words', async () => {
    const { api } = await import('../api.js');
    api.get.mockResolvedValueOnce([]);
    const reg = { pushManager: { getSubscription: vi.fn().mockResolvedValue(null) } };
    const nav = /** @type {any} */ (globalThis.navigator);
    const had = { sw: Object.getOwnPropertyDescriptor(nav, 'serviceWorker') };
    Object.defineProperty(nav, 'serviceWorker', { value: { ready: Promise.resolve(reg) }, configurable: true });
    const win = /** @type {any} */ (globalThis.window);
    win.PushManager = function PushManager() {};
    win.Notification = function Notification() {};
    try {
      document.body.innerHTML = '<div id="push-device-card"></div>';
      const { renderPushCard } = await import('../components/push-card.js');
      await renderPushCard();
      const card = document.getElementById('push-device-card');
      expect(card.querySelector('.push-desc').textContent).toContain('even when Kiboto is closed');
      const acts = card.querySelector('.kb-row.push-acts');
      expect(acts.previousElementSibling.className).toBe('push-head');
      expect(acts.querySelector('.btn-pill-toggle').textContent).toBe('Turn on for this device');
    } finally {
      if (had.sw) Object.defineProperty(nav, 'serviceWorker', had.sw);
      else delete nav.serviceWorker;
      delete win.PushManager;
      delete win.Notification;
    }
  });
});
