import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api, auth } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import {
  initJobsCentre,
  openJobsCentre,
  closeJobsCentre,
  refreshJobs,
  _resetJobsCentreForTesting,
} from '../components/jobs-centre.js';
import { transferCenter } from '../components/transfer-center.js';

function jsonRes(body, { status = 200, headers = {} } = {}) {
  return new Response(status === 304 ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}

describe('NBR: api.js ETag/304 LRU store and scoped cache invalidation', () => {
  beforeEach(() => {
    auth.clearToken();
    api.invalidateCache();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('stores ETag from 200 GET, sends If-None-Match, and returns cached data on 304', async () => {
    const fetchSpy = vi
      .spyOn(window, 'fetch')
      .mockResolvedValueOnce(jsonRes({ count: 3 }, { headers: { ETag: 'W/"tag1"' } }))
      .mockResolvedValueOnce(new Response(null, { status: 304, headers: { ETag: 'W/"tag1"' } }));

    const first = await api.get('/api/sync-hub/badge');
    expect(first).toEqual({ count: 3 });

    const second = await api.get('/api/sync-hub/badge');
    expect(second).toEqual({ count: 3 });
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(fetchSpy.mock.calls[1][1].headers['If-None-Match']).toBe('W/"tag1"');
  });

  it('evicts oldest ETag entry past 64-entry LRU cap and clears on logout', async () => {
    const fetchSpy = vi.spyOn(window, 'fetch').mockImplementation(async (url) => {
      return jsonRes({ url }, { headers: { ETag: `W/"${url}"` } });
    });

    for (let i = 0; i < 65; i += 1) {
      await api.get(`/api/items/${i}`);
    }
    // Entry 0 was evicted; entry 1 is still cached (check 1 before re-inserting 0 evicts 1!)
    await api.get('/api/items/1');
    expect(fetchSpy.mock.calls[65][1].headers['If-None-Match']).toBe('W/"/api/items/1"');

    await api.get('/api/items/0');
    expect(fetchSpy.mock.calls[66][1].headers['If-None-Match']).toBeUndefined();

    // Logout clears ETag store
    auth.clearToken();
    await api.get('/api/items/1');
    expect(fetchSpy.mock.calls[67][1].headers['If-None-Match']).toBeUndefined();
  });

  it('scopes mutation invalidation by top-level API domain without wiping unrelated caches', async () => {
    const fetchSpy = vi.spyOn(window, 'fetch').mockImplementation(async (url, init) => {
      if (init?.method && init.method !== 'GET') return jsonRes({ ok: true });
      return jsonRes({ url, n: fetchSpy.mock.calls.length }, { headers: { ETag: `W/"e-${url}"` } });
    });

    const jobs1 = await api.get('/api/jobs', { ttlMs: 60000 });
    const auth1 = await api.get('/api/auth/me', { ttlMs: 60000 });
    const media1 = await api.get('/api/media/list', { ttlMs: 60000 });
    const video1 = await api.get('/api/videos/home', { ttlMs: 60000 });
    expect(fetchSpy).toHaveBeenCalledTimes(4);

    // PUT /api/auth/me/preferences only invalidates /api/auth/*
    await api.put('/api/auth/me/preferences?minimal=1', { desktop: {} });
    expect(await api.get('/api/jobs', { ttlMs: 60000 })).toEqual(jobs1);
    expect(await api.get('/api/media/list', { ttlMs: 60000 })).toEqual(media1);
    const auth2 = await api.get('/api/auth/me', { ttlMs: 60000 });
    expect(auth2.n).not.toBe(auth1.n);

    // PUT /api/media/progress invalidates /api/media/* and /api/videos/* only
    const callsBeforeMedia = fetchSpy.mock.calls.length;
    await api.put('/api/media/progress', { id: 1, pos: 12 });
    expect(await api.get('/api/jobs', { ttlMs: 60000 })).toEqual(jobs1);
    const video2 = await api.get('/api/videos/home', { ttlMs: 60000 });
    expect(video2.n).not.toBe(video1.n);
    expect(fetchSpy.mock.calls.length).toBe(callsBeforeMedia + 2);

    // POST /api/fs/live/watch does not invalidate unrelated caches
    const callsBeforeWatch = fetchSpy.mock.calls.length;
    await api.post('/api/fs/live/watch', { path: '/mnt' });
    expect(await api.get('/api/jobs', { ttlMs: 60000 })).toEqual(jobs1);
    expect(fetchSpy.mock.calls.length).toBe(callsBeforeWatch + 1);

    // Prefix invalidation only removes matching prefix
    api.invalidateCache('/api/media/');
    expect(await api.get('/api/jobs', { ttlMs: 60000 })).toEqual(jobs1);
    expect(fetchSpy.mock.calls.length).toBe(callsBeforeWatch + 1);

    // Full invalidation clears everything
    api.invalidateCache();
    await api.get('/api/jobs', { ttlMs: 60000 });
    expect(fetchSpy.mock.calls.length).toBe(callsBeforeWatch + 2);
  });

  it('invalidates cross-domain browse/roots/docker caches for fs, exact shares, remotes, and family-signin writes', async () => {
    const fetchSpy = vi.spyOn(window, 'fetch').mockImplementation(async (url, init) => {
      if (init?.method && init.method !== 'GET') return jsonRes({ ok: true });
      return jsonRes({ url, n: fetchSpy.mock.calls.length }, { headers: { ETag: `W/"e-${url}"` } });
    });

    const browse1 = await api.get('/api/browse?path=/mnt', { ttlMs: 60000 });
    const roots1 = await api.get('/api/fs/roots', { ttlMs: 60000 });
    const dockerAccess1 = await api.get('/api/docker/app-center/access', { ttlMs: 60000 });
    const syncBadge1 = await api.get('/api/sync-hub/badge', { ttlMs: 60000 });

    // POST /api/fs/rename invalidates /api/browse?... without wiping /api/sync-hub/badge
    await api.post('/api/fs/rename', { src: '/a', dst: '/b' });
    const browse2 = await api.get('/api/browse?path=/mnt', { ttlMs: 60000 });
    expect(browse2.n).not.toBe(browse1.n);
    expect(await api.get('/api/sync-hub/badge', { ttlMs: 60000 })).toEqual(syncBadge1);

    // Exact collection path POST /api/shares invalidates /api/fs/roots & /api/browse
    await api.post('/api/shares', { name: 'media' });
    const roots2 = await api.get('/api/fs/roots', { ttlMs: 60000 });
    const browse3 = await api.get('/api/browse?path=/mnt', { ttlMs: 60000 });
    expect(roots2.n).not.toBe(roots1.n);
    expect(browse3.n).not.toBe(browse2.n);

    // POST /api/remotes/r1 invalidates /api/fs/roots
    await api.post('/api/remotes/r1', { type: 's3' });
    const roots3 = await api.get('/api/fs/roots', { ttlMs: 60000 });
    expect(roots3.n).not.toBe(roots2.n);

    // PUT /api/family-signin invalidates /api/docker/app-center/access
    await api.put('/api/family-signin', { enabled: true });
    const dockerAccess2 = await api.get('/api/docker/app-center/access', { ttlMs: 60000 });
    expect(dockerAccess2.n).not.toBe(dockerAccess1.n);
    expect(await api.get('/api/sync-hub/badge', { ttlMs: 60000 })).toEqual(syncBadge1);
  });

  it('does not re-insert stale ETag on in-flight 304 after logout or invalidation', async () => {
    /** @type {(res: Response) => void} */
    let resolve304 = () => {};
    const fetchSpy = vi
      .spyOn(window, 'fetch')
      .mockResolvedValueOnce(jsonRes({ v: 1 }, { headers: { ETag: 'W/"t1"' } }))
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolve304 = resolve;
          })
      )
      .mockResolvedValueOnce(jsonRes({ v: 2 }, { headers: { ETag: 'W/"t2"' } }));

    expect(await api.get('/api/sync-hub/badge')).toEqual({ v: 1 });

    // Start second GET (will send If-None-Match: W/"t1")
    const inflight = api.get('/api/sync-hub/badge');
    // Logout / clearToken while 304 is in flight
    auth.clearToken();
    resolve304(new Response(null, { status: 304, headers: { ETag: 'W/"t1"' } }));
    await inflight;

    // Next GET must NOT carry the stale pre-logout ETag
    expect(await api.get('/api/sync-hub/badge')).toEqual({ v: 2 });
    expect(fetchSpy.mock.calls[2][1].headers['If-None-Match']).toBeUndefined();
  });
});

describe('NBR: polling hygiene in jobs-centre and transfer-center', () => {
  const origHidden = Object.getOwnPropertyDescriptor(Document.prototype, 'hidden');

  function setHidden(val) {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => val });
  }

  beforeEach(() => {
    vi.useFakeTimers();
    _resetJobsCentreForTesting();
    setHidden(false);
    document.body.innerHTML = '<button id="topbar-jobs-btn"><span id="topbar-jobs-count" hidden></span></button>';
  });

  afterEach(() => {
    closeJobsCentre();
    _resetJobsCentreForTesting();
    if (origHidden) Object.defineProperty(Document.prototype, 'hidden', origHidden);
    else delete (/** @type {any} */ (document).hidden);
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('jobs-centre skips 2s open poll when hidden and skips 15s badge poll while drawer is open', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({ active: [], history: [] });
    initJobsCentre();
    expect(getSpy).toHaveBeenCalledTimes(1);

    openJobsCentre();
    const afterOpen = getSpy.mock.calls.length;

    // Visible + open: 2s timer fires once per 2s; at 16s only 8 open-timer ticks (not 8 + 1 badge tick)
    await vi.advanceTimersByTimeAsync(16000);
    expect(getSpy.mock.calls.length - afterOpen).toBe(8);

    // Hidden + open: 0 polls
    const beforeHidden = getSpy.mock.calls.length;
    setHidden(true);
    await vi.advanceTimersByTimeAsync(20000);
    expect(getSpy.mock.calls.length).toBe(beforeHidden);
  });

  it('jobs-centre backs off to 60s when closed and idle, snaps to 15s when active, refreshes on jobs:pulse, and never polls on rAF transfers:changed', async () => {
    let payload = { active: [], history: [] };
    const getSpy = vi.spyOn(api, 'get').mockImplementation(() => Promise.resolve(payload));

    initJobsCentre();
    await vi.advanceTimersByTimeAsync(0);
    expect(getSpy).toHaveBeenCalledTimes(1);

    // Closed + idle for 5 minutes (300s): 5 polls at 60s instead of 20 at 15s (-75%)
    const afterInit = getSpy.mock.calls.length;
    await vi.advanceTimersByTimeAsync(300000);
    expect(getSpy.mock.calls.length - afterInit).toBe(5);

    // Rapid rAF-rate transfers:changed emissions must NOT trigger /api/jobs fetches
    const beforeXfer = getSpy.mock.calls.length;
    for (let i = 0; i < 20; i += 1) {
      KibotoEventBus.emit('transfers:changed', null);
    }
    await vi.advanceTimersByTimeAsync(200);
    expect(getSpy.mock.calls.length).toBe(beforeXfer);

    // Immediate refresh on jobs:pulse without waiting 60s
    payload = { active: [{ id: 'job:1', kind: 'backup', title: 'Backup', status: 'running' }], history: [] };
    const beforeEv = getSpy.mock.calls.length;
    KibotoEventBus.emit('jobs:pulse');
    await vi.advanceTimersByTimeAsync(0);
    expect(getSpy.mock.calls.length - beforeEv).toBe(1);
    await vi.advanceTimersByTimeAsync(100); // clear event coalesce window

    // Active job present -> snapped back to 15s cadence (4 polls over 60s)
    const afterActive = getSpy.mock.calls.length;
    await vi.advanceTimersByTimeAsync(60000);
    expect(getSpy.mock.calls.length - afterActive).toBe(4);

    // Once job finishes, backs off to 60s again
    payload = { active: [], history: [{ id: 'job:1', kind: 'backup', title: 'Backup', status: 'done' }] };
    KibotoEventBus.emit('jobs:pulse');
    await vi.advanceTimersByTimeAsync(150);

    const afterIdleAgain = getSpy.mock.calls.length;
    await vi.advanceTimersByTimeAsync(120000);
    expect(getSpy.mock.calls.length - afterIdleAgain).toBe(2);
  });

  it('jobs-centre coalesces jobs:pulse bursts (10 events -> <=2 fetches) and discards out-of-order responses', async () => {
    const resolvers = [];
    const getSpy = vi.spyOn(api, 'get').mockImplementation(
      () =>
        new Promise((resolve) => {
          resolvers.push(resolve);
        })
    );

    initJobsCentre();
    expect(getSpy).toHaveBeenCalledTimes(1);
    resolvers.shift()({ active: [], history: [] });
    await vi.advanceTimersByTimeAsync(0);

    // Burst of 10 rapid jobs:pulse events within 100ms coalesces into at most 2 fetches (1 leading + 1 trailing)
    const beforeBurst = getSpy.mock.calls.length;
    for (let i = 0; i < 10; i += 1) {
      KibotoEventBus.emit('jobs:pulse');
    }
    expect(getSpy.mock.calls.length - beforeBurst).toBe(1);
    resolvers.shift()({ active: [], history: [] });
    await vi.advanceTimersByTimeAsync(150);
    expect(getSpy.mock.calls.length - beforeBurst).toBe(2);
    resolvers.shift()({ active: [], history: [] });
    await vi.advanceTimersByTimeAsync(0);

    // Out-of-order monotonic sequence guard: stale response from req1 must not overwrite newer req2
    const p1 = refreshJobs({ force: true });
    const p2 = refreshJobs({ force: true });
    const r1 = resolvers.shift();
    const r2 = resolvers.shift();
    r2({ active: [{ id: 'new', kind: 'backup', title: 'New', status: 'running' }], history: [] });
    await p2;
    expect(document.getElementById('topbar-jobs-count').textContent).toBe('1');

    r1({ active: [], history: [] });
    await p1;
    expect(document.getElementById('topbar-jobs-count').textContent).toBe('1');
  });

  it('jobs-centre tears down on auth:logout/auth:required, resumes on session:user, and refreshes on visibilitychange', async () => {
    let payload = { active: [{ id: 'j1', kind: 'backup', title: 'Backup', status: 'running' }], history: [] };
    const getSpy = vi.spyOn(api, 'get').mockImplementation(() => Promise.resolve(payload));

    initJobsCentre();
    await vi.advanceTimersByTimeAsync(0);
    expect(document.getElementById('topbar-jobs-count').textContent).toBe('1');

    // SPA logout stops timers and clears badge/state
    KibotoEventBus.emit('auth:logout');
    expect(document.getElementById('topbar-jobs-count').hidden).toBe(true);
    const afterLogout = getSpy.mock.calls.length;
    await vi.advanceTimersByTimeAsync(120000);
    expect(getSpy.mock.calls.length).toBe(afterLogout);

    // Returning to visible while signed out does not poll
    setHidden(true);
    setHidden(false);
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.advanceTimersByTimeAsync(150);
    expect(getSpy.mock.calls.length).toBe(afterLogout);

    // SPA re-login via auth:login restarts polling cleanly when token is present
    payload = { active: [], history: [] };
    auth.setToken('relogin-tok', { memory: true });
    try {
      KibotoEventBus.emit('auth:login');
      await vi.advanceTimersByTimeAsync(150);
      expect(getSpy.mock.calls.length).toBeGreaterThan(afterLogout);

      // Second logout + re-login via session:user also resumes cleanly
      KibotoEventBus.emit('auth:required');
      const afterReq = getSpy.mock.calls.length;
      KibotoEventBus.emit('session:user', { username: 'admin' });
      await vi.advanceTimersByTimeAsync(150);
      expect(getSpy.mock.calls.length).toBeGreaterThan(afterReq);

      // Returning to visible triggers an immediate coalesced refresh
      const beforeVis = getSpy.mock.calls.length;
      setHidden(true);
      setHidden(false);
      document.dispatchEvent(new Event('visibilitychange'));
      await vi.advanceTimersByTimeAsync(0);
      expect(getSpy.mock.calls.length - beforeVis).toBe(1);
    } finally {
      auth.clearToken();
    }
  });

  it('transfer-center closes idle SSE when hidden >30s and reconnects when visible, but keeps SSE when active', () => {
    const created = [];
    class FakeEventSource {
      constructor(url) {
        this.url = url;
        this.readyState = 1;
        this.closed = false;
        this.listeners = new Map();
        created.push(this);
      }
      addEventListener(ev, fn) {
        this.listeners.set(ev, fn);
      }
      close() {
        this.closed = true;
        this.readyState = 2;
      }
    }
    const prevES = globalThis.EventSource;
    globalThis.EventSource = /** @type {any} */ (FakeEventSource);
    transferCenter.source = null;
    transferCenter.tasks.clear();
    transferCenter._pausedWhileHidden = false;
    clearTimeout(transferCenter._idleHideTimer);
    transferCenter._idleHideTimer = null;

    try {
      auth.setToken('t', { memory: true });
      transferCenter.connect();
      expect(created).toHaveLength(1);

      // Hide tab with 0 active transfers: closes after 30s
      setHidden(true);
      document.dispatchEvent(new Event('visibilitychange'));
      vi.advanceTimersByTime(29999);
      expect(created[0].closed).toBe(false);
      vi.advanceTimersByTime(1);
      expect(created[0].closed).toBe(true);
      expect(transferCenter.source).toBeNull();

      // Return to tab: reconnects immediately
      setHidden(false);
      document.dispatchEvent(new Event('visibilitychange'));
      expect(created).toHaveLength(2);
      expect(created[1].closed).toBe(false);

      // Hide tab with an active transfer: stays open past 30s
      transferCenter.tasks.set('t1', { id: 't1', status: 'running' });
      setHidden(true);
      document.dispatchEvent(new Event('visibilitychange'));
      vi.advanceTimersByTime(60000);
      expect(created[1].closed).toBe(false);

      // Logout while hidden closes stream and prevents visibility resume from reconnecting
      transferCenter.tasks.clear();
      auth.clearToken();
      KibotoEventBus.emit('auth:logout');
      expect(created[1].closed).toBe(true);
      expect(transferCenter.source).toBeNull();
      setHidden(false);
      document.dispatchEvent(new Event('visibilitychange'));
      expect(created).toHaveLength(2);
    } finally {
      auth.clearToken();
      transferCenter.tasks.clear();
      transferCenter.source?.close();
      transferCenter.source = null;
      globalThis.EventSource = prevES;
    }
  });
});
