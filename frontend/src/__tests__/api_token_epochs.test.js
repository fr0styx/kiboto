// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach } from 'vitest';

afterEach(() => {
  vi.restoreAllMocks();
  vi.resetModules();
  window.history.replaceState(null, '', '/');
});

describe('the token and the GET cache', () => {
  it('the front-panel renderer adopts its lcd_token while api.js loads', async () => {
    window.history.replaceState(null, '', '/?mode=lcd&lcd_token=panel-token');
    const { auth } = await import('../api.js');
    expect(auth.getToken()).toBe('panel-token');
    expect(window.location.search).not.toContain('lcd_token');
  });

  it('a change in flight when the session runs out is sent again after the next sign-in', async () => {
    const { api, auth } = await import('../api.js');
    const { KibotoEventBus } = await import('../event-bus.js');
    auth.setToken('session');
    const releases = [];
    const seen = [];
    vi.spyOn(window, 'fetch').mockImplementation((url, cfg) => {
      seen.push(`${(cfg && cfg.method) || 'GET'} ${url}`);
      if (seen.length <= 2)
        return new Promise((resolve) => releases.push(() => resolve(new Response('{}', { status: 401 }))));
      return Promise.resolve(
        new Response('{"ok":true}', { status: 200, headers: { 'Content-Type': 'application/json' } })
      );
    });
    const write = api.post('/api/settings', { a: 1 });
    const poll = api.get('/api/fans').catch(() => {});
    await Promise.resolve();
    releases[1](); // the poll's 401 signs the user out first
    await poll;
    releases[0](); // then the write's 401 comes back
    await new Promise((r) => setTimeout(r, 0));
    KibotoEventBus.emit('auth:login', {});
    await expect(write).resolves.toBeTruthy();
    expect(seen.filter((s) => s.startsWith('POST'))).toHaveLength(2);
  });
});
