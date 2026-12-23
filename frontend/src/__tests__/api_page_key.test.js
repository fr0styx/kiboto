// @vitest-environment jsdom
// The page key (ADR 0025): kept from the sign-in answer, sent with every call beside the cookie.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api, auth, pageHeaders, adoptPageKeyFromUrl, keepPageKeyForWorker, PAGE_KEY_HEADER } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';

const json = (body, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

describe('the page key', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    auth.clearToken();
  });

  it('is kept from the sign-in answer and dropped at sign-out', () => {
    expect(pageHeaders()).toEqual({});
    auth.setToken('zks_session', { pageKey: 'k1' });
    expect(auth.getPageKey()).toBe('k1');
    expect(pageHeaders()).toEqual({ [PAGE_KEY_HEADER]: 'k1' });
    expect(auth.getToken()).toBe(null); // the session itself stays in the cookie only
    auth.clearToken();
    expect(auth.getPageKey()).toBe('');
  });

  it('goes with every call', async () => {
    auth.setToken('zks_session', { pageKey: 'k2' });
    const spy = vi.spyOn(window, 'fetch').mockImplementation(async () => json({ ok: true }));
    await api.post('/api/things', { a: 1 });
    await api.get('/api/things');
    for (const [, init] of spy.mock.calls) expect(init.headers[PAGE_KEY_HEADER]).toBe('k2');
  });

  it('a refusal for a missing key asks the person to sign in again', async () => {
    auth.setToken('zks_session', { pageKey: 'stale' });
    vi.spyOn(window, 'fetch').mockResolvedValue(json({ error: 'page_key_missing', detail: 'x' }, 403));
    const asked = vi.fn();
    const off = KibotoEventBus.on('auth:required', asked);
    const err = await api.request('/api/things', { method: 'GET' }).catch((e) => e);
    if (typeof off === 'function') off();
    expect(err.status).toBe(401);
    expect(asked).toHaveBeenCalled();
    expect(auth.getPageKey()).toBe('');
  });

  it('another refusal stays what it is', async () => {
    auth.setToken('zks_session', { pageKey: 'k3' });
    vi.spyOn(window, 'fetch').mockResolvedValue(json({ error: 'forbidden', detail: 'No.' }, 403));
    const res = await api.request('/api/things', { method: 'GET' });
    expect(res.status).toBe(403);
    expect(auth.getPageKey()).toBe('k3');
  });

  it('after single sign-on it is taken from the address and removed from it', () => {
    const replaced = [];
    const win = {
      location: { hash: '#kiboto-page=abc123&tab=files', pathname: '/', search: '?x=1' },
      history: { replaceState: (_s, _t, url) => replaced.push(url) },
    };
    expect(adoptPageKeyFromUrl(win)).toBe(true);
    expect(auth.getPageKey()).toBe('abc123');
    expect(replaced).toEqual(['/?x=1#tab=files']);

    const only = { location: { hash: '#kiboto-page=def', pathname: '/', search: '' }, history: win.history };
    expect(adoptPageKeyFromUrl(only)).toBe(true);
    expect(replaced.at(-1)).toBe('/');
    expect(adoptPageKeyFromUrl({ location: { hash: '#files' } })).toBe(false);
    expect(adoptPageKeyFromUrl(null)).toBe(false);
  });
});

describe('the copy for the service worker', () => {
  it("is put in this origin's cache storage and taken out at sign-out", async () => {
    const store = new Map();
    const dropped = [];
    const caches = {
      open: async (name) => ({
        put: async (url, res) => store.set(`${name} ${url}`, await res.text()),
        delete: async (url) => store.delete(`${name} ${url}`),
      }),
      delete: async (name) => dropped.push(name),
    };
    expect(await keepPageKeyForWorker('k9', caches)).toBe(true);
    expect(store.get('kiboto-page-key /__kiboto_page_key')).toBe('k9');
    expect(dropped).toEqual([]);
    expect(await keepPageKeyForWorker('', caches)).toBe(true);
    expect(store.size).toBe(0);
    // signing out drops the start page the browser kept too (later-sw)
    expect(dropped).toEqual(['kiboto-start-v1']);
    expect(await keepPageKeyForWorker('k9', null)).toBe(false);
    expect(await keepPageKeyForWorker('k9', { open: async () => Promise.reject(new Error('x')) })).toBe(false);
  });
});
