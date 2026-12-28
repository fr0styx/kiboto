import { describe, it, expect, vi, afterEach, afterAll } from 'vitest';
import { api, auth, setSessionUserProvider } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { isOffline } from '../connection.js';
import { loadLanguage } from '../i18n.js';

const ok = (body = {}) =>
  new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });

describe('API client resilience (FE-16)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
    setSessionUserProvider(null);
  });

  // The language file starts loading on import; this file is quick enough to end before it
  // arrives, and a warning logged while the worker closes fails the run.
  afterAll(() => loadLanguage('en'));

  it('times out reads after 15 s', async () => {
    vi.useFakeTimers();
    vi.spyOn(window, 'fetch').mockImplementation(
      (url, opts) =>
        new Promise((_, reject) => {
          opts.signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
        })
    );
    const p = api.get('/api/slow').catch((e) => e);
    await vi.advanceTimersByTimeAsync(15001);
    const err = await p;
    expect(err.error).toBe('timeout');
  });

  it('shows the offline state on network errors and clears it on the next success', async () => {
    vi.spyOn(window, 'fetch')
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValueOnce(ok({ a: 1 }));
    await api.get('/api/x').catch(() => {});
    expect(isOffline()).toBe(true);
    expect(document.getElementById('kb-offline-banner').hidden).toBe(false);
    await api.get('/api/x');
    expect(isOffline()).toBe(false);
  });

  describe('while the page signs in again after a password change', () => {
    const refused = () => new Response('{}', { status: 401 });
    const server = () => {
      const seen = { sent: [], signedIn: false };
      vi.spyOn(window, 'fetch').mockImplementation(async (url, opts) => {
        if (opts.method !== 'GET') seen.sent.push([String(url), opts.body]);
        if (String(url).includes('/auth/login')) return seen.signedIn ? ok({ token: 't' }) : refused();
        return seen.signedIn ? ok({ saved: true }) : refused();
      });
      return seen;
    };

    it('sends a change made meanwhile once more with the new session', async () => {
      setSessionUserProvider(() => 'alice');
      const seen = server();
      const done = [];
      let early, late;
      await auth.whileSigningInAgain(async () => {
        early = api.put('/api/notes/1', { text: 'a' }).then((r) => done.push(r));
        await vi.waitFor(() => expect(seen.sent).toHaveLength(1));
        await new Promise((r) => setTimeout(r));
        expect(done).toEqual([]);
        seen.signedIn = true;
        auth.setToken((await api.post('/api/auth/login', {}, {})).token);
        late = api.put('/api/notes/2', { text: 'b' });
      });
      await early;
      await expect(late).resolves.toEqual({ saved: true });
      expect(done).toEqual([{ saved: true }]);
      expect(seen.sent.filter(([url]) => url.includes('/notes/1'))).toEqual([
        ['/api/notes/1', '{"text":"a"}'],
        ['/api/notes/1', '{"text":"a"}'],
      ]);
      expect(seen.sent.filter(([url]) => url.includes('/notes/2'))).toHaveLength(1);
    });

    it('keeps the change for the sign-in page when that sign-in fails', async () => {
      setSessionUserProvider(() => 'alice');
      const seen = server();
      let change;
      const asked = vi.fn();
      const off = KibotoEventBus.on('auth:required', asked);
      await auth.whileSigningInAgain(async () => {
        change = api.put('/api/notes/1', { text: 'a' });
        await vi.waitFor(() => expect(seen.sent).toHaveLength(1));
        expect(asked).not.toHaveBeenCalled();
      });
      await vi.waitFor(() => expect(asked).toHaveBeenCalled());
      seen.signedIn = true;
      auth.setToken('y');
      KibotoEventBus.emit('auth:login');
      await expect(change).resolves.toEqual({ saved: true });
      if (typeof off === 'function') off();
    });

    it('does not wait for itself when its own call is refused', async () => {
      server();
      const asked = vi.fn();
      const off = KibotoEventBus.on('auth:required', asked);
      const work = auth.whileSigningInAgain(() => api.post('/api/security', {}, { signsIn: true }));
      await vi.waitFor(() => expect(asked).toHaveBeenCalledTimes(1)); // the sign-in page, as for any other call
      auth.setToken('z');
      setSessionUserProvider(null);
      window.fetch.mockImplementation(async () => ok({ saved: true }));
      KibotoEventBus.emit('auth:login');
      await expect(work).resolves.toEqual({ saved: true });
      if (typeof off === 'function') off();
    });
  });

  it('retries a write after the same user signs in again', async () => {
    auth.setToken('x');
    setSessionUserProvider(() => 'alice');
    const fetchSpy = vi
      .spyOn(window, 'fetch')
      .mockResolvedValueOnce(new Response('{}', { status: 401 }))
      .mockResolvedValueOnce(ok({ saved: true }));
    const p = api.post('/api/notes', { text: 'hi' });
    await vi.waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));
    auth.setToken('y'); // new sign-in
    KibotoEventBus.emit('auth:login');
    await expect(p).resolves.toEqual({ saved: true });
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it('does not retry a write as a different user', async () => {
    auth.setToken('x');
    let who = 'alice';
    setSessionUserProvider(() => who);
    vi.spyOn(window, 'fetch').mockResolvedValue(new Response('{}', { status: 401 }));
    const p = api.post('/api/notes', { text: 'hi' }).catch((e) => e);
    await new Promise((r) => setTimeout(r, 0));
    who = 'bob';
    auth.setToken('z');
    KibotoEventBus.emit('auth:login');
    const err = await p;
    expect(err.status).toBe(401);
  });
});
