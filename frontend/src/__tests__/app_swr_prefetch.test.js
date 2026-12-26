import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

const ORIGINAL_FETCH = globalThis.fetch;

function mockUser(user) {
  return vi.doMock('../route-access.js', async () => {
    const actual = await vi.importActual('../route-access.js');
    return { ...actual, currentUser: () => user };
  });
}

describe('Milestone 1: app-swr, api scrubber, i18n fast-path & launcher prefetch', () => {
  beforeEach(() => {
    vi.resetModules();
    localStorage.clear();
    sessionStorage.clear();
    document.documentElement.className = 'has-auth-session';
    document.body.className = '';
    document.body.innerHTML = '';
    globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200 }));
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.doUnmock('../route-access.js');
    globalThis.fetch = ORIGINAL_FETCH;
  });

  it('scopes SWR keys by canonical user id and disables localStorage without userKey or auth', async () => {
    let user = null;
    vi.doMock('../route-access.js', async () => {
      const actual = await vi.importActual('../route-access.js');
      return { ...actual, currentUser: () => user };
    });

    const { auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    swr._resetSwrForTesting();

    // No token -> disabled completely
    expect(swr.writeSwr('videos:home', { hero: 1 })).toBe(false);
    expect(swr.readSwr('videos:home')).toBeNull();

    // Token present, but userKey empty -> NO 'anon' fallback in localStorage!
    auth.setToken('tok-1', { memory: true });
    expect(swr.getSwrUserKey()).toBe('');
    expect(swr.writeSwr('videos:home', { hero: 1 })).toBe(true);
    expect(Object.keys(localStorage).filter((k) => k.startsWith(swr.SWR_STORAGE_PREFIX))).toEqual([]);
    expect(swr.readSwr('videos:home')?.data).toEqual({ hero: 1 });

    // auth-required blocks reads/writes
    document.documentElement.classList.add('auth-required');
    expect(swr.readSwr('videos:home')).toBeNull();
    expect(swr.writeSwr('videos:home', { hero: 2 })).toBe(false);
    document.documentElement.classList.remove('auth-required');

    // Canonical user.id scopes persisted key
    user = { id: 42, username: 'alice', scopes: ['*'] };
    expect(swr.getSwrUserKey()).toBe('42');
    expect(swr.writeSwr('videos:home', { hero: 42 })).toBe(true);
    const storedKey = `${swr.SWR_STORAGE_PREFIX}42:videos:home`;
    expect(localStorage.getItem(storedKey)).not.toBeNull();

    // Switching user isolates & cannot read user 42's entry
    user = { id: 99, username: 'bob', scopes: ['*'] };
    expect(swr.readSwr('videos:home')).toBeNull();

    // Fallback to kiboto_desktop_owner when currentUser() is null
    user = null;
    localStorage.setItem('kiboto_desktop_owner', '42');
    expect(swr.readSwr('videos:home')?.data).toEqual({ hero: 42 });
  });

  it('keeps sessionOnly/memoryOnly and kib:conversations out of localStorage and strips locked notes', async () => {
    mockUser({ id: 'u1', username: 'alice', scopes: ['*'] });
    const { auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    swr._resetSwrForTesting();
    auth.setToken('tok-1', { memory: true });

    swr.writeSwr('kib:conversations', [{ id: 'c1', secret: 'x' }], { sessionOnly: true });
    swr.writeSwr('kib:conversations:extra', [{ id: 'c2' }]); // automatic defense-in-depth
    swr.writeSwr('custom:mem', { v: 1 }, { memoryOnly: true });

    expect(swr.readSwr('kib:conversations', undefined, { sessionOnly: true })?.data).toEqual([
      { id: 'c1', secret: 'x' },
    ]);
    expect(swr.readSwr('custom:mem', undefined, { memoryOnly: true })?.data).toEqual({ v: 1 });
    expect(Object.keys(localStorage).filter((k) => k.startsWith(swr.SWR_STORAGE_PREFIX))).toEqual([]);

    // Locked notes are stripped both in sanitizeNotesSwr and writeSwr('notes:overview')
    swr.writeSwr('notes:overview', {
      notes: [
        { id: 'n1', title: 'Public', body: 'ok', locked: false },
        { id: 'n2', title: 'Secret', body: 'private', locked: true },
      ],
      notebooks: [
        { id: 'nb1', name: 'Open', locked: false },
        { id: 'nb2', name: 'Vault', locked: true, secret: 'nope', count: 3 },
      ],
    });
    const hit = swr.readSwr('notes:overview');
    expect(hit?.data.notes.map((n) => n.id)).toEqual(['n1']);
    expect(hit?.data.notebooks[1]).toEqual({ id: 'nb2', name: 'Vault', locked: true, count: 3 });
  });

  it('synchronously scrubs localStorage on auth events and API mutations even before app-swr loads', async () => {
    mockUser({ id: 'u1', username: 'alice', scopes: ['*'] });
    const { auth, api } = await import('../api.js');
    const { KibotoEventBus } = await import('../event-bus.js');

    // Seed persisted entries BEFORE app-swr.js is imported
    localStorage.setItem('kiboto_desktop_owner', 'u1');
    auth.setToken('tok-1', { memory: true });
    localStorage.setItem(
      'kiboto_swr_v1:u1:videos:home',
      JSON.stringify({ v: 1, ts: Date.now(), u: Date.now(), d: { a: 1 } })
    );
    localStorage.setItem(
      'kiboto_swr_v1:u1:contacts:overview',
      JSON.stringify({ v: 1, ts: Date.now(), u: Date.now(), d: { b: 2 } })
    );

    // Mutation on /api/videos scrubs videos:* but keeps contacts:overview
    await api.post('/api/videos/lists', { name: 'Watch' });
    expect(localStorage.getItem('kiboto_swr_v1:u1:videos:home')).toBeNull();
    expect(localStorage.getItem('kiboto_swr_v1:u1:contacts:overview')).not.toBeNull();

    // Auth lifecycle events scrub everything synchronously
    for (const trigger of [
      () => KibotoEventBus.emit('auth:logout'),
      () => KibotoEventBus.emit('auth:locked'),
      () => KibotoEventBus.emit('auth:session-locked'),
      () => KibotoEventBus.emit('auth:required'),
      () => auth.setToken('tok-2', { memory: true }),
      () => auth.clearToken(),
    ]) {
      localStorage.setItem(
        'kiboto_swr_v1:u1:contacts:overview',
        JSON.stringify({ v: 1, ts: Date.now(), u: Date.now(), d: { b: 2 } })
      );
      trigger();
      expect(localStorage.getItem('kiboto_swr_v1:u1:contacts:overview')).toBeNull();
    }

    // session:user switch scrubs old user's entries
    auth.setToken('tok-3', { memory: true });
    localStorage.setItem(
      'kiboto_swr_v1:u1:notes:overview',
      JSON.stringify({ v: 1, ts: Date.now(), u: Date.now(), d: {} })
    );
    KibotoEventBus.emit('session:user', { id: 'u1' });
    expect(localStorage.getItem('kiboto_swr_v1:u1:notes:overview')).not.toBeNull();
    KibotoEventBus.emit('session:user', { id: 'u2' });
    expect(localStorage.getItem('kiboto_swr_v1:u1:notes:overview')).toBeNull();

    // Now import app-swr.js and verify pre-load mutation invalidation invalidates stale mem entries
    const swr = await import('../app-swr.js');
    swr._resetSwrForTesting();
    localStorage.setItem('kiboto_desktop_owner', 'u2');
    swr.writeSwr('notes:overview', { notes: [{ id: '1' }] });
    await api.delete('/api/notes/1');
    expect(swr.readSwr('notes:overview')).toBeNull();
  });

  it('enforces 128 KB cap, 32-entry LRU eviction, expiry, delete/prefix clear, and isSwrSame', async () => {
    mockUser({ id: 'u1', username: 'alice', scopes: ['*'] });
    const { auth } = await import('../api.js');
    const swr = await import('../app-swr.js');
    swr._resetSwrForTesting();
    auth.setToken('tok', { memory: true });

    // 128 KB cap keeps oversized payload out of localStorage
    const big = { blob: 'x'.repeat(140 * 1024) };
    expect(swr.writeSwr('big:item', big)).toBe(false);
    expect(localStorage.getItem('kiboto_swr_v1:u1:big:item')).toBeNull();

    // 32-entry LRU cap
    vi.useFakeTimers();
    vi.setSystemTime(1_000_000);
    for (let i = 0; i < 35; i++) {
      vi.setSystemTime(1_000_000 + i * 100);
      expect(swr.writeSwr(`lru:${i}`, { i })).toBe(true);
    }
    const lsKeys = Object.keys(localStorage).filter((k) => k.startsWith(swr.SWR_STORAGE_PREFIX));
    expect(lsKeys).toHaveLength(swr.MAX_SWR_LS_ENTRIES);
    expect(localStorage.getItem('kiboto_swr_v1:u1:lru:0')).toBeNull();
    expect(localStorage.getItem('kiboto_swr_v1:u1:lru:34')).not.toBeNull();

    // Expiry check
    vi.setSystemTime(1_000_000 + 34 * 100 + 5000);
    expect(swr.readSwr('lru:34', 1000)).toBeNull();

    // deleteSwr, invalidateSwrPrefix, clearAllSwr
    swr.writeSwr('alpha:1', { a: 1 });
    swr.writeSwr('alpha:2', { a: 2 });
    swr.writeSwr('beta:1', { b: 1 });
    swr.deleteSwr('alpha:1');
    expect(swr.readSwr('alpha:1')).toBeNull();
    swr.invalidateSwrPrefix('alpha:');
    expect(swr.readSwr('alpha:2')).toBeNull();
    expect(swr.readSwr('beta:1')?.data).toEqual({ b: 1 });
    swr.clearAllSwr();
    expect(swr.readSwr('beta:1')).toBeNull();

    // isSwrSame
    expect(swr.isSwrSame({ a: [1, { x: 2 }] }, { a: [1, { x: 2 }] })).toBe(true);
    expect(swr.isSwrSame({ a: [1, { x: 2 }] }, { a: [1, { x: 3 }] })).toBe(false);
    expect(swr.isSwrSame([1, 2], { 0: 1, 1: 2 })).toBe(false);
  });

  it('runs built-in zero-disk-wake warmers with 20s cooldown and role permission gating', async () => {
    let user = { id: 'u1', username: 'alice', scopes: ['*'], role_id: 'superadmin' };
    vi.doMock('../route-access.js', async () => {
      const actual = await vi.importActual('../route-access.js');
      return { ...actual, currentUser: () => user };
    });

    const { auth, api } = await import('../api.js');
    const swr = await import('../app-swr.js');
    swr._resetSwrForTesting();
    auth.setToken('tok', { memory: true });

    const calls = [];
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      calls.push(url);
      if (url === '/api/photos/timeline/months') return { months: [{ month: '2026-12', count: 120 }] };
      if (url === '/api/notes/overview') {
        return {
          notes: [
            { id: '1', locked: false, title: 'Ok' },
            { id: '2', locked: true, title: 'Hidden' },
          ],
          notebooks: [],
        };
      }
      return { items: [], ok: true };
    });

    // Warm photos -> overview + months + timeline:0
    expect(await swr.warmAppData('photos')).toBe(true);
    expect(calls).toContain('/api/photos/overview');
    expect(calls).toContain('/api/photos/timeline/months');
    expect(calls).toContain('/api/photos/timeline?offset=0&limit=120&group=day');
    expect(swr.readSwr('photos:timeline:0')).not.toBeNull();

    // Cooldown prevents duplicate warm within 20s
    const beforeCount = calls.length;
    expect(await swr.warmAppData('photos')).toBe(false);
    expect(calls.length).toBe(beforeCount);

    // Notes strips locked entries
    expect(await swr.warmAppData('notes')).toBe(true);
    expect(swr.readSwr('notes:overview')?.data.notes.map((n) => n.id)).toEqual(['1']);

    // Custom warmer registration
    const customFn = vi.fn(async () => ({ ok: true }));
    swr.registerAppWarm('custom-test-app', customFn);
    expect(await swr.warmAppData('custom-test-app')).toBe(true);
    expect(customFn).toHaveBeenCalledTimes(1);

    // All remaining built-in warmers execute read-only zero-wake endpoints
    for (const id of [
      'videos',
      'contacts',
      'papers',
      'docs',
      'calendar',
      'vm',
      'monitor',
      'security-hub',
      'sync',
      'terminal',
      'cameras',
      'myapps',
      'activity',
      'jobs',
      'drive-health',
      'containers',
      'boxes',
      'netboot',
      'console',
      'netmap',
      'drives/damaged',
      'fm',
    ]) {
      expect(await swr.warmAppData(id, { force: true })).toBe(true);
    }
    expect(calls.some((u) => u.includes('/api/browse'))).toBe(false);
    expect(calls.some((u) => u.includes('refresh=1'))).toBe(false);

    // Guest user lacks permission for security-hub -> blocked cleanly
    user = { id: 'g1', username: 'guest', role_id: 'guest', scopes: ['shares:read'] };
    const preGuest = calls.length;
    expect(await swr.warmAppData('security-hub', { force: true })).toBe(false);
    expect(calls.length).toBe(preGuest);
  });

  it('pre-warms i18n parts via warmTexts and keeps loadTexts contract intact', async () => {
    localStorage.setItem('kiboto_language', 'en');
    const i18n = await import('../i18n.js');
    await i18n.setLanguage('en');
    expect(await i18n.warmTexts('drives')).toBe(true);
    // Repeated loadTexts returns the cached resolved promise
    expect(i18n.loadTexts('drives')).toBe(i18n.loadTexts('drives'));
    expect(await i18n.warmTexts('')).toBe(true);
  });

  it('prefetches start-panel tiles/options (skipping absent), dock items without permanent lock, and desktop icons', async () => {
    mockUser({ id: 'u1', role_id: 'share_user', display_name: 'Robin', scopes: ['*'] });
    const { auth } = await import('../api.js');
    auth.setToken('tok', { memory: true });

    // 1. Start panel prefetch
    const { APPS, APP_GROUPS, APP_VIEWS } = await import('../app-registry.js');
    const { canOpen, hasScope } = await import('../route-access.js');
    const startPanel = await import('../components/start/start-panel.js');
    const prefetched = [];
    document.body.innerHTML =
      '<div id="os-dock-container"><div id="os-dock"><button id="kb-start-btn"></button></div></div>';
    startPanel.toggleStart(
      {
        button: document.getElementById('kb-start-btn'),
        apps: APPS,
        groups: APP_GROUPS,
        views: APP_VIEWS,
        user: () => ({ id: 'u1', role_id: 'share_user', display_name: 'Robin', scopes: ['*'] }),
        canOpen,
        hasScope,
        hasLcd: () => false,
        open: vi.fn(),
        pinDock: vi.fn(),
        isDockPinned: () => false,
        canPinDock: () => true,
        prefetch: (id) => prefetched.push(id),
      },
      { opener: document.getElementById('kb-start-btn') }
    );
    const videosTile = document.querySelector('.kb-start-tile[data-key="videos"]');
    expect(videosTile).not.toBeNull();
    videosTile.dispatchEvent(new Event('pointerenter'));
    expect(prefetched).toContain('videos');

    // Search view item resolves item.entry.app; absent console is skipped
    const input = document.getElementById('kb-start-search');
    input.value = 'trash';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    const trashOpt = document.querySelector('.kb-start-opt');
    expect(trashOpt).not.toBeNull();
    trashOpt.dispatchEvent(new Event('focusin', { bubbles: true }));
    expect(prefetched).toContain('fm');

    input.value = 'front panel';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    const beforeAbsent = prefetched.length;
    document.querySelector('.kb-start-opt')?.dispatchEvent(new Event('pointerenter'));
    expect(prefetched.length).toBe(beforeAbsent);
    startPanel.close();

    // 2. Desktop icon delegation & idle warmup helper (load-when.js)
    const lw = await import('../load-when.js');
    expect(lw.connectionAllowsWarmup({ connection: { saveData: true } })).toBe(false);
    expect(lw.connectionAllowsWarmup({ connection: { effectiveType: '2g' } })).toBe(false);
    expect(lw.connectionAllowsWarmup({ connection: { effectiveType: '4g' } })).toBe(true);

    localStorage.setItem('kiboto_dock_pinned_apps_v1', JSON.stringify(['fm', 'photos', 'videos']));
    expect(lw.collectIdleWarmupIds(localStorage, 4)).toEqual(['photos', 'videos', 'notes', 'contacts']);

    vi.useFakeTimers();
    const warmed = [];
    lw.scheduleIdleAppWarmup({
      restoreReady: Promise.resolve(),
      prefetch: (id) => warmed.push(id),
      hasAuth: () => true,
      flags: {},
      delayMs: 100,
      stepMs: 50,
    });
    await vi.runAllTimersAsync();
    expect(warmed).toContain('photos');
    expect(warmed).toContain('videos');
  });

  it('dock-manager allows re-prefetching after 15s cooldown instead of locking once forever', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(100_000);
    const { DockManager } = await import('../components/dock/dock-manager.js');
    const lw = await import('../lazy-windows.js');
    const chunkHits = [];
    const hookHits = [];
    lw.registerPrefetch('photos', () => {
      chunkHits.push(Date.now());
      return Promise.resolve({});
    });
    lw.setPrefetchHooks((id, key) => hookHits.push({ id, key, at: Date.now() }));

    localStorage.setItem('kiboto_dock_pinned_apps_v1', JSON.stringify(['photos']));
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    DockManager.windows = {};
    DockManager.render();

    const btn = document.querySelector('.dock-item[data-window-id="photos"]');
    expect(btn).not.toBeNull();
    btn.dispatchEvent(new Event('pointerenter'));
    await Promise.resolve();
    await Promise.resolve();
    expect(chunkHits).toHaveLength(1);
    expect(hookHits).toHaveLength(1);

    // Throttled inside 15s cooldown
    btn.dispatchEvent(new Event('focus'));
    expect(hookHits).toHaveLength(1);

    // After 15s cooldown, dock item re-triggers prefetchWindow so SWR data can re-warm
    vi.setSystemTime(120_000);
    btn.dispatchEvent(new Event('pointerenter'));
    await Promise.resolve();
    expect(chunkHits).toHaveLength(1); // chunk stays memoized
    expect(hookHits).toHaveLength(2); // warm hook runs again
    lw.setPrefetchHooks(null);
  });

  it('dock/apps prefetchKnownApp & warmAppExtras warm locale parts and SWR data gated on permissions', async () => {
    let user = { id: 'u1', username: 'alice', scopes: ['*'] };
    vi.doMock('../route-access.js', async () => {
      const actual = await vi.importActual('../route-access.js');
      return { ...actual, currentUser: () => user };
    });
    const { auth, api } = await import('../api.js');
    auth.setToken('tok', { memory: true });
    localStorage.setItem('kiboto_desktop_owner', 'u1');
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({ items: [], ok: true });

    const { prefetchKnownApp, warmAppExtras } = await import('../components/dock/apps.js');
    const lw = await import('../lazy-windows.js');
    lw.setPrefetchHooks((id, key) => warmAppExtras(key || id));

    await warmAppExtras('contacts');
    expect(getSpy).toHaveBeenCalledWith('/api/contacts/overview', { ttlMs: 15_000 });

    // Alias normalization (rb-desktop-icon -> fm, vms/netboot -> netboot)
    await warmAppExtras('rb-desktop-icon');
    expect(getSpy).toHaveBeenCalledWith('/api/fs/recent?limit=8', { ttlMs: 15_000 });

    // prefetchKnownApp warms both chunk and SWR data for jobs
    await prefetchKnownApp('jobs');
    await vi.waitFor(() => expect(getSpy).toHaveBeenCalledWith('/api/jobs', { ttlMs: 10_000 }));

    // Unpermitted guest user does not warm security-hub
    user = { id: 'g1', role_id: 'guest', scopes: ['shares:read'] };
    expect(warmAppExtras('security-hub')).toBeUndefined();
    lw.setPrefetchHooks(null);
  });
  it('tolerates partial mocks of api.js, route-access.js, and event-bus.js', async () => {
    vi.doMock('../api.js', () => ({ api: { get: vi.fn(async () => ({})) } }));
    vi.doMock('../route-access.js', () => ({}));
    vi.doMock('../event-bus.js', () => ({ KibotoEventBus: {} }));

    const swr = await import('../app-swr.js');
    expect(swr.readSwr('videos:home')).toBeNull();
    expect(swr.writeSwr('videos:home', { ok: true })).toBe(false);
    expect(await swr.warmAppData('videos')).toBe(false);
    swr.clearAllSwr();

    vi.doUnmock('../api.js');
    vi.doUnmock('../event-bus.js');
  });

  it('invalidates front: on /api/lcd/page and kib: on /api/fs/delete, covers calendar boundary envelope, and preserves docs:home on error', async () => {
    mockUser({ id: 'u1', username: 'alice', scopes: ['*'] });
    const { auth, api } = await import('../api.js');
    const swr = await import('../app-swr.js');
    swr._resetSwrForTesting();
    localStorage.setItem('kiboto_desktop_owner', 'u1');
    auth.setToken('tok', { memory: true });

    // (a) POST /api/lcd/page invalidates front:screen
    swr.writeSwr('front:screen', { page: 1 });
    await api.post('/api/lcd/page', { page: 2 });
    expect(swr.readSwr('front:screen')).toBeNull();
    expect(localStorage.getItem('kiboto_swr_v1:u1:front:screen')).toBeNull();

    // (b) POST /api/fs/delete invalidates kib:status
    swr.writeSwr('kib:status', { indexed: 5 });
    await api.post('/api/fs/delete', { path: '/x' });
    expect(swr.readSwr('kib:status')).toBeNull();
    expect(localStorage.getItem('kiboto_swr_v1:u1:kib:status')).toBeNull();

    // (c) calendarMonthRange() covers outer boundary weeks (-7d before 1st, +14d after end of month)
    const [start, end] = swr.calendarMonthRange(new Date(2026, 11, 15)); // Dec 2026
    expect(start).toBe('2026-11-24');
    expect(end).toBe('2027-01-14');

    // (d) BUILTIN_WARMERS.docs does not overwrite valid cached docs:home if /api/docs/recent fails
    const cachedDocs = { recent: { items: [{ path: '/keep.md' }] }, status: { ok: true }, engine: null };
    swr.writeSwr('docs:home', cachedDocs);
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/docs/recent') throw new Error('transient 503');
      return { ok: true };
    });
    expect(await swr.warmAppData('docs', { force: true })).toBe(false);
    expect(swr.readSwr('docs:home')?.data).toEqual(cachedDocs);
  });

  it('scheduleIdleAppWarmup waits delayMs before scheduling idleLoad (avoiding cold-open contention)', async () => {
    vi.useFakeTimers();
    const lw = await import('../load-when.js');
    const warmed = [];
    const prevIdle = window.requestIdleCallback;
    const idleSpy = vi.fn((cb) => {
      cb({ didTimeout: false, timeRemaining: () => 50 });
      return 1;
    });
    window.requestIdleCallback = idleSpy;
    try {
      document.documentElement.className = 'has-auth-session';
      lw.scheduleIdleAppWarmup({
        restoreReady: Promise.resolve(),
        prefetch: (id) => warmed.push(id),
        hasAuth: () => true,
        flags: {},
        delayMs: 3500,
        stepMs: 1500,
      });
      await vi.advanceTimersByTimeAsync(3499);
      expect(warmed).toEqual([]);
      expect(idleSpy).not.toHaveBeenCalled();

      await vi.advanceTimersByTimeAsync(1001);
      expect(idleSpy).toHaveBeenCalledTimes(1);
      expect(warmed.length).toBeGreaterThan(0);
    } finally {
      if (prevIdle === undefined) delete window.requestIdleCallback;
      else window.requestIdleCallback = prevIdle;
    }
  });

  it('drops in-flight warmer writes after logout+user switch or mutation, and clears _inflightWarms on swr:invalidated', async () => {
    const { KibotoEventBus } = await import('../event-bus.js');
    const ra = await import('../route-access.js');
    const { auth, api } = await import('../api.js');
    const swr = await import('../app-swr.js');
    swr._resetSwrForTesting();

    // (a) User A in-flight warmer resolving after logout + User B login writes NOTHING
    auth.setToken('tok-a', { memory: true });
    KibotoEventBus.emit('session:user', { id: 'uA', username: 'alice', scopes: ['*'], role_id: 'superadmin' });
    localStorage.setItem('kiboto_desktop_owner', 'uA');

    let resolveUserA;
    let calls = 0;
    const getSpy = vi.spyOn(api, 'get').mockImplementation(() => {
      calls += 1;
      if (calls === 1) return new Promise((r) => (resolveUserA = r));
      return Promise.resolve({ up_next: [{ title: 'User B Fresh' }] });
    });

    const warmA = swr.warmAppData('videos', { force: true });
    await Promise.resolve();

    // Logout User A -> login User B while warmA is still in flight
    auth.clearToken();
    KibotoEventBus.emit('auth:logout');
    localStorage.removeItem('kiboto_desktop_owner');
    expect(ra.currentUser()).toBeNull();

    auth.setToken('tok-b', { memory: true });
    KibotoEventBus.emit('session:user', { id: 'uB', username: 'bob', scopes: ['*'], role_id: 'superadmin' });
    localStorage.setItem('kiboto_desktop_owner', 'uB');

    // User A's stale response finally resolves -> MUST NOT poison User B's _mem or localStorage
    resolveUserA({ up_next: [{ title: 'User A Secret' }] });
    expect(await warmA).toBe(false);
    expect(swr.readSwr('videos:home')).toBeNull();
    expect(Object.keys(localStorage).filter((k) => k.startsWith(swr.SWR_STORAGE_PREFIX))).toEqual([]);

    // (b) In-flight warmer resolving after a mutation writes NOTHING, AND swr:invalidated clears _inflightWarms
    let resolvePreMut;
    let resolvePostMut;
    let mutCalls = 0;
    getSpy.mockImplementation(() => {
      mutCalls += 1;
      if (mutCalls === 1) return new Promise((r) => (resolvePreMut = r));
      return new Promise((r) => (resolvePostMut = r));
    });

    const warmBefore = swr.warmAppData('videos', { force: true });
    await Promise.resolve();
    // Coalesced while still valid
    expect(swr.warmAppData('videos', { force: true })).toBe(warmBefore);

    // Mutation triggers swr:invalidated -> clears _inflightWarms and bumps videos: prefix epoch
    await api.post('/api/videos/mark', { path: '/x.mkv' });

    // Post-mutation warm starts a NEW promise (does NOT coalesce onto warmBefore)
    const warmAfter = swr.warmAppData('videos', { force: true });
    expect(warmAfter).not.toBe(warmBefore);

    // Stale pre-mutation response resolves -> MUST be dropped
    resolvePreMut({ up_next: [{ title: 'Pre-Mutation Stale' }] });
    await warmBefore;
    expect(swr.readSwr('videos:home')).toBeNull();
    expect(localStorage.getItem(`${swr.SWR_STORAGE_PREFIX}uB:videos:home`)).toBeNull();

    // Fresh post-mutation response resolves -> accepted
    resolvePostMut({ up_next: [{ title: 'Post-Mutation Fresh' }] });
    expect(await warmAfter).toBe(true);
    expect(swr.readSwr('videos:home')?.data).toEqual({ up_next: [{ title: 'Post-Mutation Fresh' }] });
  });

  it('blocks readSwr, writeSwr, warmAppData, warmAppExtras, and idle warmup while html.is-desktop-locked is set', async () => {
    mockUser({ id: 'u1', username: 'alice', scopes: ['*'], role_id: 'superadmin' });
    const { auth, api } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const { warmAppExtras, prefetchKnownApp } = await import('../components/dock/apps.js');
    const lw = await import('../load-when.js');
    swr._resetSwrForTesting();
    auth.setToken('tok-lock', { memory: true });
    localStorage.setItem('kiboto_desktop_owner', 'u1');

    // Seed before lock
    expect(swr.writeSwr('videos:home', { items: ['a'] })).toBe(true);
    expect(swr.readSwr('videos:home')?.data).toEqual({ items: ['a'] });

    // Lock desktop
    document.documentElement.classList.add('is-desktop-locked');
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({ ok: true });

    expect(swr.readSwr('videos:home')).toBeNull();
    expect(swr.writeSwr('videos:home', { items: ['b'] })).toBe(false);
    expect(await swr.warmAppData('videos', { force: true })).toBe(false);
    expect(warmAppExtras('videos')).toBeUndefined();
    expect(prefetchKnownApp('videos')).toBeUndefined();
    expect(getSpy).not.toHaveBeenCalled();

    // Idle warmup skips while locked
    vi.useFakeTimers();
    const warmed = [];
    lw.scheduleIdleAppWarmup({
      restoreReady: Promise.resolve(),
      prefetch: (id) => warmed.push(id),
      hasAuth: () => true,
      delayMs: 50,
      stepMs: 25,
    });
    await vi.runAllTimersAsync();
    expect(warmed).toEqual([]);
    vi.useRealTimers();

    // Unlock restores normal SWR behavior
    document.documentElement.classList.remove('is-desktop-locked');
    expect(swr.readSwr('videos:home')?.data).toEqual({ items: ['a'] });
  });

  it('resets activeUser on auth:logout/auth:required, blocks warmers when activeUser is null, and ignores stale kiboto_desktop_owner', async () => {
    const { KibotoEventBus } = await import('../event-bus.js');
    const ra = await import('../route-access.js');
    const { auth, api } = await import('../api.js');
    const swr = await import('../app-swr.js');
    const { warmAppExtras } = await import('../components/dock/apps.js');
    swr._resetSwrForTesting();

    auth.setToken('tok-admin', { memory: true });
    localStorage.setItem('kiboto_desktop_owner', 'u-admin');
    KibotoEventBus.emit('session:user', { id: 'u-admin', username: 'admin', scopes: ['*'], role_id: 'superadmin' });
    expect(ra.currentUser()?.id).toBe('u-admin');
    expect(swr.writeSwr('security:summary', { secret: true })).toBe(true);

    // auth:logout resets activeUser() and revokes kiboto_desktop_owner trust
    KibotoEventBus.emit('auth:logout');
    expect(ra.currentUser()).toBeNull();
    expect(globalThis.kibotoUser).toBeNull();

    // Simulate stale kiboto_desktop_owner still left in localStorage + new token before session:user fires
    localStorage.setItem('kiboto_desktop_owner', 'u-admin');
    auth.setToken('tok-next', { memory: true });

    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({ ok: true });
    await Promise.resolve();
    getSpy.mockClear();
    expect(swr.getSwrUserKey()).toBe('');
    expect(swr.readSwr('security:summary')).toBeNull();
    expect(swr.writeSwr('security:summary', { leak: true })).toBe(false);
    expect(await swr.warmAppData('security-hub', { force: true })).toBe(false);
    expect(warmAppExtras('security-hub')).toBeUndefined();
    expect(getSpy).not.toHaveBeenCalled();

    // auth:required also clears activeUser()
    KibotoEventBus.emit('session:user', { id: 'u-kid', username: 'kid', scopes: [], role_id: 'kid' });
    expect(ra.currentUser()?.id).toBe('u-kid');
    KibotoEventBus.emit('auth:required');
    expect(ra.currentUser()).toBeNull();
  });

  it('scrubs matching SWR cache from _mem and localStorage on HTTP 403 (including activity_password) and warms activity with 7-day since', async () => {
    mockUser({ id: 'u1', username: 'alice', scopes: ['*', 'audit:read'], role_id: 'superadmin' });
    const { auth, api } = await import('../api.js');
    const swr = await import('../app-swr.js');
    swr._resetSwrForTesting();
    auth.setToken('tok-403', { memory: true });
    localStorage.setItem('kiboto_desktop_owner', 'u1');

    // (a) Activity warmer passes 7-day since + limit=50 for /mine and limit=100 for /api/activity
    const warmUrls = [];
    const getSpy = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      warmUrls.push(url);
      return { items: [{ key: 'k1', person: 'alice' }], names: {} };
    });
    const nowSec = Math.floor(Date.now() / 1000);
    expect(await swr.warmAppData('activity', { force: true })).toBe(true);
    const mineUrl = warmUrls.find((u) => u.startsWith('/api/activity/mine?'));
    const allUrl = warmUrls.find((u) => u.startsWith('/api/activity?'));
    expect(mineUrl).toBeTruthy();
    expect(allUrl).toBeTruthy();
    const mineParams = new URLSearchParams(mineUrl.split('?')[1]);
    const allParams = new URLSearchParams(allUrl.split('?')[1]);
    expect(mineParams.get('limit')).toBe('50');
    expect(allParams.get('limit')).toBe('100');
    expect(Math.abs(nowSec - 7 * 86400 - Number(mineParams.get('since')))).toBeLessThan(10);
    expect(Math.abs(nowSec - 7 * 86400 - Number(allParams.get('since')))).toBeLessThan(10);
    getSpy.mockRestore();

    // (b) 403 activity_password immediately deletes activity:all from both _mem and localStorage
    swr.writeSwr('activity:all', { items: [{ key: 'secret-log' }] });
    expect(swr.readSwr('activity:all')?.data.items).toHaveLength(1);
    expect(localStorage.getItem(`${swr.SWR_STORAGE_PREFIX}u1:activity:all`)).not.toBeNull();

    globalThis.fetch = vi.fn(
      async () =>
        new Response(JSON.stringify({ error: 'activity_password', detail: 'Password required' }), {
          status: 403,
          headers: { 'Content-Type': 'application/json' },
        })
    );
    await expect(api.get('/api/activity?since=1000&limit=100')).rejects.toMatchObject({
      status: 403,
      error: 'activity_password',
    });
    expect(swr.readSwr('activity:all')).toBeNull();
    expect(localStorage.getItem(`${swr.SWR_STORAGE_PREFIX}u1:activity:all`)).toBeNull();
  });
});
