/**
 * setui-b: settings that had no UI get one, and a setting kept in two places keeps one. Kib's eight
 * API-only settings are under Kib's settings › Household › More settings; the NUT server card is drawn
 * with the UPS page; Unraid's own notifications have a switch; the port dialog says the Wake-on-LAN
 * state and opens the one card instead of a second switch.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const answers = vi.hoisted(() => /** @type {Record<string, any>} */ ({}));
const put = vi.hoisted(() => vi.fn());
const post = vi.hoisted(() => vi.fn());
vi.mock('../api.js', async (orig) => ({
  .../** @type {any} */ (await orig()),
  api: {
    get: vi.fn(async (url) => {
      const a = answers[url];
      if (a instanceof Error) throw a;
      if (a === undefined) throw Object.assign(new Error('not here'), { status: 404 });
      return a;
    }),
    put,
    post,
  },
}));

const more = await import('../components/kib-more.js');
const { renderNutServer } = await import('../components/nut-server.js');
const notif = await import('../components/management/notifications.js');
const { portPayload } = await import('../components/management/net-host.js');
const { openWakeOnLanCard } = await import('../components/management/network.js');
const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  vi.clearAllMocks();
  for (const k of Object.keys(answers)) delete answers[k];
});

describe('Kib’s settings › Household › More settings', () => {
  it('has a field for each of the eight settings Kib had only in its API', () => {
    expect(more.fields().map((f) => f.id)).toEqual([
      'compute_preference',
      'idle_unload_minutes',
      'caption_language',
      'embedding_host',
      'llm_endpoint',
      'llm_model',
      'rerank_top_n',
      'transcribe_max_minutes',
      'photo_vector_model',
    ]);
  });

  it('fills the form from the saved settings and saves only what changed, typed', async () => {
    document.body.innerHTML = '<div id="kib-more-mount" hidden></div>';
    answers['/api/ai/config'] = { compute_preference: 'auto', idle_unload_minutes: 15, rerank_top_n: 30 };
    put.mockResolvedValueOnce({ compute_preference: 'gpu', idle_unload_minutes: 5 });
    expect(await more.renderKibMore(true)).toBe(true);
    const box = /** @type {HTMLElement} */ (document.getElementById('kib-more-mount'));
    expect(box.hidden).toBe(false);
    const field = (k) => /** @type {HTMLInputElement} */ (box.querySelector(`[data-kibm="${k}"]`));
    expect(field('idle_unload_minutes').value).toBe('15');
    expect(field('llm_endpoint').value).toBe('');
    field('compute_preference').value = 'gpu';
    field('idle_unload_minutes').value = '5';
    /** @type {HTMLElement} */ (box.querySelector('[data-kibm-save]')).click();
    await vi.waitFor(() =>
      expect(put).toHaveBeenCalledWith('/api/ai/config', { compute_preference: 'gpu', idle_unload_minutes: 5 })
    );
    put.mockClear();
    /** @type {HTMLElement} */ (box.querySelector('[data-kibm-save]')).click(); // nothing changed since
    await flush();
    expect(put).not.toHaveBeenCalled();
  });

  it('says why a save was refused; nothing for who may not manage Kib or with no settings', async () => {
    document.body.innerHTML = '<div id="kib-more-mount"></div>';
    answers['/api/ai/config'] = {};
    put.mockRejectedValueOnce(new Error('The embedding host must be an http(s) URL.'));
    await more.renderKibMore(true);
    const box = /** @type {HTMLElement} */ (document.getElementById('kib-more-mount'));
    /** @type {HTMLInputElement} */ (box.querySelector('[data-kibm="embedding_host"]')).value = 'ftp://x';
    /** @type {HTMLElement} */ (box.querySelector('[data-kibm-save]')).click();
    const err = /** @type {HTMLElement} */ (box.querySelector('[data-kibm-error]'));
    await vi.waitFor(() => expect(err.hidden).toBe(false));
    expect(err.textContent).toContain('http(s)');
    expect(await more.renderKibMore(false)).toBe(false);
    expect(box.hidden).toBe(true);
    delete answers['/api/ai/config'];
    expect(await more.renderKibMore(true)).toBe(false);
    expect(box.hidden).toBe(true);
    document.body.innerHTML = '';
    expect(await more.renderKibMore(true)).toBe(false);
  });
});

describe('the NUT server card on the UPS page', () => {
  it('is drawn for who may set it, and left out for everyone else', async () => {
    const mount = document.createElement('div');
    answers['/api/ups/nut-server'] = { enabled: false, port: 3493, user: 'monuser' };
    await renderNutServer(mount);
    expect(mount.hidden).toBe(false);
    expect(mount.querySelector('[data-nut]')).not.toBeNull();
    answers['/api/ups/nut-server'] = Object.assign(new Error('Forbidden'), { status: 403 });
    await renderNutServer(mount);
    expect(mount.hidden).toBe(true);
  });

  it('opening the UPS page draws it (only a drawer nothing opened did before)', async () => {
    const ups = await import('../components/management/ups.js');
    document.body.innerHTML = '<details><div id="nut-server-mount"></div></details>';
    answers['/api/ups/nut-server'] = { enabled: true, port: 3493, user: 'monuser' };
    try {
      ups.initUpsDrawerControls();
    } catch (_) {
      /* the rest of the UPS page is not built here */
    }
    await vi.waitFor(() => expect(document.querySelector('#nut-server-mount [data-nut]')).not.toBeNull());
  });
});

describe('Unraid’s own notifications', () => {
  it('a switch shows the setting and saves it', async () => {
    document.body.innerHTML =
      '<input type="checkbox" id="notif-master-enabled"><label data-host="unraid"><input type="checkbox" id="notif-unraid-notify" checked></label>';
    answers['/api/notifications/config'] = { enabled: true, unraid_notify: false };
    await notif.fetchAndRenderNotificationConfig();
    const box = /** @type {HTMLInputElement} */ (document.getElementById('notif-unraid-notify'));
    expect(box.checked).toBe(false);
    box.checked = true;
    post.mockResolvedValueOnce({});
    await notif.saveNotificationsConfig({ quiet: true });
    expect(post).toHaveBeenCalledWith('/api/notifications/config', expect.objectContaining({ unraid_notify: true }));
  });
});

describe('Wake-on-LAN in one place', () => {
  it('the port dialog’s save never sends it, so a save cannot turn it off', () => {
    const caps = { managed: true, can_change: { mtu: true, speed: true, wake_on_lan: true } };
    expect(portPayload({ alias: 'a', mtu: 1500, autoneg: true, speed: null }, caps)).not.toHaveProperty('wol_enabled');
    expect(portPayload({ alias: 'a', wol_enabled: true }, caps)).toHaveProperty('wol_enabled', true);
  });

  it('its button closes the dialog and goes to the card', () => {
    document.body.innerHTML =
      '<div id="network-port-config-overlay" style="display: flex;"></div><section id="wake-on-lan-card"></section>';
    const card = /** @type {HTMLElement} */ (document.getElementById('wake-on-lan-card'));
    card.scrollIntoView = vi.fn();
    expect(openWakeOnLanCard()).toBe(true);
    expect(card.scrollIntoView).toHaveBeenCalled();
    expect(document.activeElement).toBe(card);
    document.body.innerHTML = '';
    expect(openWakeOnLanCard()).toBe(false);
  });
});
