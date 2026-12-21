import { describe, it, expect, vi, afterEach } from 'vitest';
import { PROBE_TIMEOUTS_MS, RETRY_TIMEOUT_MS, isOffline, reportOffline, reportOnline } from '../connection.js';
import { checkServerBuild, watchServerBuild, _resetStaleBuildForTesting } from '../stale-build.js';

const hang = (_u, opts) =>
  new Promise((_res, rej) => {
    opts.signal.addEventListener('abort', () => rej(new DOMException('aborted', 'AbortError')));
  });
const q = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));

describe('Retry on the "Can\'t reach Kiboto" banner (netretry-1)', () => {
  afterEach(() => {
    reportOnline();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('says it is checking, waits up to 15 s, then says it failed and offers a reload', async () => {
    vi.useFakeTimers();
    const fetchSpy = vi.spyOn(window, 'fetch').mockImplementation(hang);
    reportOffline();
    q('.kb-offline-retry').click();
    expect(q('.kb-offline-retry').textContent).toBe('Checking…');
    expect(/** @type {HTMLButtonElement} */ (q('.kb-offline-retry')).disabled).toBe(true);
    await vi.advanceTimersByTimeAsync(RETRY_TIMEOUT_MS - 1);
    expect(fetchSpy.mock.calls[0][1].signal.aborted).toBe(false); // a slow NAS still gets its 15 s
    await vi.advanceTimersByTimeAsync(1);
    expect(q('.kb-offline-retry').textContent).toBe('Retry now');
    expect(q('.kb-offline-msg').textContent).toBe("Still can't reach Kiboto. Trying again…");
    expect(q('.kb-offline-reload')).not.toBeNull();
    expect(isOffline()).toBe(true);
  });

  it('keeps that state while other requests keep failing, and hides when the server answers', async () => {
    vi.useFakeTimers();
    vi.spyOn(window, 'fetch')
      .mockImplementationOnce(hang)
      .mockResolvedValue(new Response('ok', { status: 200 }));
    reportOffline();
    q('.kb-offline-retry').click();
    reportOffline(); // a poll failing meanwhile must not wipe "Checking…"
    expect(q('.kb-offline-retry').textContent).toBe('Checking…');
    await vi.advanceTimersByTimeAsync(RETRY_TIMEOUT_MS);
    reportOffline();
    expect(q('.kb-offline-reload')).not.toBeNull();
    await vi.advanceTimersByTimeAsync(5000); // the next automatic probe, one backoff step on
    expect(isOffline()).toBe(false);
    expect(q('#kb-offline-banner').hidden).toBe(true);
    reportOffline(); // the next outage starts clean
    expect(q('.kb-offline-reload')).toBeNull();
    expect(q('.kb-offline-msg').textContent).toBe("Can't reach Kiboto. Reconnecting…");
  });

  it('gives each automatic probe a little longer than the one before', () => {
    expect(PROBE_TIMEOUTS_MS).toEqual([4000, 6000, 10000, 15000]);
  });
});

describe('a reconnect looks at the server build at once (netretry-1)', () => {
  afterEach(() => {
    _resetStaleBuildForTesting();
    vi.restoreAllMocks();
    document.body.replaceChildren();
  });

  it('offers the reload right after "Can\'t reach Kiboto" when an update restarted it', async () => {
    const builds = ['aaa', 'bbb'];
    vi.spyOn(window, 'fetch').mockImplementation(
      async () => new Response(JSON.stringify({ build: builds[0] }), { status: 200 })
    );
    expect(await checkServerBuild()).toBe(false); // remembers the build the page loaded with
    const fakeWin = new EventTarget();
    Object.assign(fakeWin, { setInterval: () => 0, location: { reload: vi.fn() } });
    const spy = vi
      .spyOn(window, 'fetch')
      .mockImplementation(async () => new Response(JSON.stringify({ build: builds[1] }), { status: 200 }));
    watchServerBuild(/** @type {any} */ (fakeWin), document);
    spy.mockClear();
    fakeWin.dispatchEvent(new Event('kiboto:online'));
    await vi.waitFor(() => expect(spy).toHaveBeenCalledWith('/api/health', { cache: 'no-store' }));
    await vi.waitFor(() => expect(document.body.textContent).toContain('Kiboto was updated'));
  });

  it('takes the "Reconnected" toast away so it does not cover the offer, and leaves other toasts', async () => {
    const mk = (text) => {
      const el = document.createElement('div');
      el.className = 'top-toast-item';
      el.textContent = text;
      document.body.appendChild(el);
      return el;
    };
    const reconnected = mk('Done Reconnected to Kiboto.');
    const other = mk('Saved');
    vi.spyOn(window, 'fetch').mockResolvedValueOnce(new Response(JSON.stringify({ build: 'one' }), { status: 200 }));
    await checkServerBuild();
    vi.spyOn(window, 'fetch').mockResolvedValueOnce(new Response(JSON.stringify({ build: 'two' }), { status: 200 }));
    expect(await checkServerBuild()).toBe(true);
    expect(reconnected.isConnected).toBe(false);
    expect(other.isConnected).toBe(true);
  });
});
