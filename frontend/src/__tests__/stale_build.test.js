import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../toast.js', () => ({ showConfirmToast: vi.fn(), showToast: vi.fn() }));

import { showConfirmToast } from '../toast.js';
import { reportOnline } from '../connection.js';
import {
  isStaleBuildError,
  noteServerBuild,
  offerReload,
  installStaleBuildGuard,
  partDidNotLoad,
  _resetStaleBuildForTesting,
} from '../stale-build.js';

describe('page older than an update', () => {
  beforeEach(() => {
    _resetStaleBuildForTesting();
    showConfirmToast.mockClear();
  });

  it('recognises failed module downloads in each browser', () => {
    expect(isStaleBuildError(new TypeError('Failed to fetch dynamically imported module: /assets/x-1.js'))).toBe(true); // Chrome
    expect(isStaleBuildError(new TypeError('Importing a module script failed.'))).toBe(true); // Safari
    expect(isStaleBuildError(new TypeError('error loading dynamically imported module: /assets/x.js'))).toBe(true); // Firefox
    expect(isStaleBuildError(new Error('Unauthorized'))).toBe(false);
    expect(isStaleBuildError(null)).toBe(false);
  });

  it('offers a reload once a minute, and Reload reloads', async () => {
    const win = { location: { reload: vi.fn() } };
    expect(offerReload(win)).toBe(true);
    expect(offerReload(win)).toBe(false);
    await vi.waitFor(() => expect(showConfirmToast).toHaveBeenCalledTimes(1));
    showConfirmToast.mock.calls[0][2]();
    expect(win.location.reload).toHaveBeenCalled();
  });

  /** A page of build "old1" whose server answers `health` (null: not at all); its own script is there or not. */
  const guarded = (health, scriptStatus = 200) => {
    const handlers = {};
    const win = {
      addEventListener: (type, fn) => {
        handlers[type] = fn;
      },
      location: { reload: vi.fn() },
      document: { querySelector: () => ({ getAttribute: () => '/assets/index-1.js' }), querySelectorAll: () => [] },
      fetch: vi.fn(async (_url, opts) => {
        if (!health) throw new TypeError('Failed to fetch');
        return opts?.method === 'HEAD' ? { status: scriptStatus } : { status: 200, json: async () => health };
      }),
    };
    noteServerBuild('old1', win);
    installStaleBuildGuard(win);
    return { handlers, win };
  };
  const stale = () => ({
    reason: new TypeError('Importing a module script failed.'),
    preventDefault: vi.fn(),
  });

  it('listens for failed loads, not other rejections, and offers the version that answers now', async () => {
    const { handlers } = guarded({ build: 'new2', version: '2.2.0' });
    const other = { reason: new Error('boom'), preventDefault: vi.fn() };
    handlers.unhandledrejection(other);
    expect(showConfirmToast).not.toHaveBeenCalled();
    expect(other.preventDefault).not.toHaveBeenCalled();
    const e = stale();
    handlers.unhandledrejection(e);
    expect(e.preventDefault).toHaveBeenCalled();
    await vi.waitFor(() => expect(showConfirmToast).toHaveBeenCalledTimes(1));
    _resetStaleBuildForTesting();
    noteServerBuild('old1');
    const pre = { preventDefault: vi.fn() };
    handlers['vite:preloadError'](pre);
    expect(pre.preventDefault).toHaveBeenCalled();
    await vi.waitFor(() => expect(showConfirmToast).toHaveBeenCalledTimes(2));
  });

  it('a Kiboto that is only away is not an update: the connection line shows instead', async () => {
    const { handlers, win } = guarded(null);
    handlers.unhandledrejection(stale());
    await vi.waitFor(() => expect(document.getElementById('kb-offline-banner')?.hidden).toBe(false));
    expect(win.fetch).toHaveBeenCalled();
    expect(showConfirmToast).not.toHaveBeenCalled();
    reportOnline();
  });

  it('the same version answering again is not an update, but the click gets an answer', async () => {
    const { win } = guarded({ build: 'old1', version: '2.2.0' });
    expect(await partDidNotLoad(win)).toBe(false);
    await vi.waitFor(() => expect(showConfirmToast).toHaveBeenCalledTimes(1));
    const [title, body, reload, , opts] = showConfirmToast.mock.calls[0];
    expect(title).toBe('This part did not load');
    expect(`${title} ${body}`).not.toMatch(/updated|version/i);
    expect(opts.okText).toBe('Reload');
    reload();
    expect(win.location.reload).toHaveBeenCalled();
    await partDidNotLoad(win); // once a minute, however many clicks fail
    expect(showConfirmToast).toHaveBeenCalledTimes(1);
  });

  it('a proxy that answers for Kiboto is not Kiboto', async () => {
    expect(await partDidNotLoad(guarded({ status: 502 }, 404).win)).toBe(false);
    expect(document.getElementById('kb-offline-banner')?.hidden).toBe(false);
    expect(showConfirmToast).not.toHaveBeenCalled();
    reportOnline();
  });

  it('without a build id, this page’s own script being gone says it', async () => {
    expect(await partDidNotLoad(guarded({ build: '', version: '2.2.0' }, 200).win)).toBe(false);
    expect(await partDidNotLoad(guarded({ build: '', version: '2.2.0' }, 404).win)).toBe(true);
  });
});

describe('noticing an update before a click fails', () => {
  beforeEach(() => {
    _resetStaleBuildForTesting();
    showConfirmToast.mockClear();
  });

  const health = (build) => vi.fn(async () => ({ ok: true, json: async () => ({ status: 'ok', build }) }));

  it('offers a reload once when the server runs a new build', async () => {
    const { checkServerBuild } = await import('../stale-build.js');
    const win = { location: { reload: vi.fn() } };
    expect(await checkServerBuild(health('a1cfea5348'), win)).toBe(false); // the build this page loaded with
    expect(await checkServerBuild(health('a1cfea5348'), win)).toBe(false);
    expect(await checkServerBuild(health('eb40b52aa1'), win)).toBe(true);
    expect(await checkServerBuild(health('eb40b52aa1'), win)).toBe(false); // offered once for that build
    await vi.waitFor(() => expect(showConfirmToast).toHaveBeenCalledTimes(1));
  });

  it('stays quiet without a build id or while the server is unreachable', async () => {
    const { checkServerBuild } = await import('../stale-build.js');
    expect(await checkServerBuild(health(''))).toBe(false);
    expect(
      await checkServerBuild(
        vi.fn(async () => {
          throw new TypeError('offline');
        })
      )
    ).toBe(false);
    expect(await checkServerBuild(vi.fn(async () => ({ ok: false })))).toBe(false);
    expect(showConfirmToast).not.toHaveBeenCalled();
  });
});

describe('sign-in and lock screen suppression', () => {
  beforeEach(() => {
    _resetStaleBuildForTesting();
    showConfirmToast.mockClear();
    document.documentElement.classList.remove('auth-required', 'is-desktop-locked');
    document.body.classList.remove('desktop-locked');
  });

  it('does not show the update dialog while on the sign-in screen and offers it after sign-in', async () => {
    const { noteServerBuild, watchServerBuild } = await import('../stale-build.js');
    const { KibotoEventBus } = await import('../event-bus.js');
    const win = new EventTarget();
    Object.assign(win, { setInterval: () => 0, location: { reload: vi.fn() }, document });

    document.documentElement.classList.add('auth-required');
    watchServerBuild(/** @type {any} */ (win), document);

    expect(noteServerBuild('old-build-1', win)).toBe(false);
    expect(noteServerBuild('new-build-2', win)).toBe(false);
    expect(offerReload(win)).toBe(false);
    expect(showConfirmToast).not.toHaveBeenCalled();

    // Still hidden if auth:login fires before auth-required is removed
    KibotoEventBus.emit('auth:login');
    expect(showConfirmToast).not.toHaveBeenCalled();

    // Once signed in and auth-required is cleared, the deferred update notice shows on the desktop
    document.documentElement.classList.remove('auth-required');
    KibotoEventBus.emit('auth:login');
    await vi.waitFor(() => expect(showConfirmToast).toHaveBeenCalledTimes(1));

    // Not re-offered for the same build
    KibotoEventBus.emit('auth:login');
    expect(showConfirmToast).toHaveBeenCalledTimes(1);
  });

  it('suppresses update dialog while desktop is locked and offers it after unlock', async () => {
    const { watchServerBuild } = await import('../stale-build.js');
    const { KibotoEventBus } = await import('../event-bus.js');
    const win = new EventTarget();
    Object.assign(win, { setInterval: () => 0, location: { reload: vi.fn() }, document });

    document.documentElement.classList.add('is-desktop-locked');
    watchServerBuild(/** @type {any} */ (win), document);

    expect(offerReload(win)).toBe(false);
    expect(showConfirmToast).not.toHaveBeenCalled();

    document.documentElement.classList.remove('is-desktop-locked');
    KibotoEventBus.emit('auth:unlocked');
    await vi.waitFor(() => expect(showConfirmToast).toHaveBeenCalledTimes(1));
  });

  it('skips background /api/health polling while on the sign-in screen', async () => {
    const { watchServerBuild, BUILD_FALLBACK_MS } = await import('../stale-build.js');
    vi.useFakeTimers();
    const fetchSpy = vi.spyOn(window, 'fetch');
    const win = new EventTarget();
    Object.assign(win, {
      setInterval: () => 0,
      setTimeout: window.setTimeout.bind(window),
      location: { reload: vi.fn() },
      document,
    });
    document.documentElement.classList.add('auth-required');
    watchServerBuild(/** @type {any} */ (win), document);
    await vi.advanceTimersByTimeAsync(BUILD_FALLBACK_MS + 100);
    win.dispatchEvent(new Event('kiboto:online'));
    document.dispatchEvent(new Event('visibilitychange'));
    expect(fetchSpy).not.toHaveBeenCalled();
    vi.useRealTimers();
    fetchSpy.mockRestore();
  });

  it('hides confirm modals and floating toast containers under html.auth-required', async () => {
    const fs = await import('node:fs');
    const html = fs.readFileSync('frontend/index.html', 'utf8');
    expect(html).toContain('html.auth-required #confirm-toast-modal');
    expect(html).toContain('html.auth-required #confirm-toast-backdrop');
    expect(html).toContain('html.auth-required #global-toast-container');
  });
});
