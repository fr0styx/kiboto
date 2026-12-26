/**
 * Desktop Refresh PR 5: App state registry, logout-only draft scrubber, inline asleep handling
 * (Files / Docs / Editor), Terminal disconnected restore, and 24-app serializeState/restoreState.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const apiMocks = vi.hoisted(() => ({
  get: vi.fn(async () => ({})),
  post: vi.fn(async () => ({})),
  put: vi.fn(async () => ({})),
  delete: vi.fn(async () => ({})),
  del: vi.fn(async () => ({})),
  request: vi.fn(async () => ({})),
}));

vi.mock('../api.js', () => {
  class ApiError extends Error {
    constructor(msg, opts = {}) {
      super(msg);
      Object.assign(this, opts);
    }
  }
  const auth = {
    getToken: () => 'tok',
    getUser: () => ({ id: 'u1', user_id: 'u1', username: 'alice', role_id: 'admin', is_admin: true, scopes: ['*'] }),
    clearToken: vi.fn(),
  };
  return {
    api: apiMocks,
    default: apiMocks,
    auth,
    ApiError,
    pageHeaders: () => ({}),
    onAuth: () => () => {},
  };
});

vi.mock('../route-access.js', () => ({
  canOpen: () => true,
  hasScope: () => true,
  currentUser: () => ({ id: 'u1', user_id: 'u1', username: 'alice', role_id: 'admin', is_admin: true, scopes: ['*'] }),
  may: () => true,
  RIGHTS: { admin: 'admin', alerts: 'alerts' },
  getAuthProfileReady: () =>
    Promise.resolve({ id: 'u1', user_id: 'u1', username: 'alice', role_id: 'admin', is_admin: true, scopes: ['*'] }),
}));

vi.mock('../components/terminal-app/term-view.js', () => ({
  createTerminalView: vi.fn((pane) => {
    const lines = [];
    if (pane) pane.dataset.mockTerm = '1';
    return {
      writeln: vi.fn((s) => lines.push(s)),
      write: vi.fn(),
      clear: vi.fn(),
      focus: vi.fn(),
      fit: vi.fn(),
      dispose: vi.fn(),
      size: () => ({ cols: 80, rows: 24 }),
      searchNext: vi.fn(),
      searchPrev: vi.fn(),
      clearSearch: vi.fn(),
      getSelection: () => '',
      setFontSize: vi.fn(),
      setCursorStyle: vi.fn(),
      setTheme: vi.fn(),
      _lines: lines,
    };
  }),
}));

const { KibotoEventBus } = await import('../event-bus.js');
const { DockManager } = await import('../components/dock/dock-manager.js');
const { KNOWN_APPS } = await import('../components/dock/apps.js');
const {
  OPEN_WINDOWS_KEY,
  TAB_SESSION_KEY,
  windowSession,
  saveOpenWindowsState,
  restoreOpenWindowsState,
  setWindowRestorationComplete,
  saveWindowBounds,
  applySavedBounds,
  clearMobileInlineBounds,
} = await import('../components/dock/window-state.js');
const registry = await import('../components/dock/app-state-registry.js');

const ALL_24_APP_IDS = [
  'containers',
  'vm',
  'notes',
  'papers',
  'calendar',
  'monitor',
  'security-hub',
  'sync',
  'contacts',
  'kib',
  'drive-health',
  'jobs',
  'activity',
  'console',
  'photos',
  'videos',
  'cameras',
  'myapps',
  'management',
  'notif-settings',
  'docs',
  'editor',
  'terminal',
];

function makeAsleepError(path) {
  const err = new Error('The drive is asleep.');
  /** @type {any} */ (err).status = 409;
  /** @type {any} */ (err).error = 'drive_asleep';
  /** @type {any} */ (err).asleep = true;
  /** @type {any} */ (err).path = path;
  return err;
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  document.body.innerHTML =
    '<div id="os-dock-container" class="dock-pos-bottom"><div id="os-dock" class="os-dock active"></div></div>';
  DockManager.windows = {};
  DockManager.activeId = null;
  window.DockManager = DockManager;
  windowSession.resetForTesting();
  registry.attachAppStateRegistry();
  setWindowRestorationComplete(true);
  vi.clearAllMocks();
  apiMocks.get.mockResolvedValue({});
  apiMocks.post.mockResolvedValue({});
  apiMocks.put.mockResolvedValue({});
});

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

describe('app-state-registry & logout-only draft scrubber', () => {
  it('enforces <= 2048 B cap, v:1 plain JSON, and strips secret/content/scrollback keys', () => {
    registry.setStateHooks('demo-app', {
      serializeState: () => ({
        tab: 'files',
        nested: { ok: true, count: 3, badNum: NaN, token: 'secret-tok', password: 'pw' },
        content: 'raw file body',
        scrollback: 'terminal secrets',
        list: [1, 'a', undefined],
      }),
      restoreState: vi.fn(),
    });

    const snap = registry.collectAppState('demo-app');
    expect(snap).toEqual({
      v: 1,
      tab: 'files',
      nested: { ok: true, count: 3 },
      list: [1, 'a'],
    });

    // Oversized state (> 2048 B) is rejected cleanly (returns null)
    registry.setStateHooks('huge-app', {
      serializeState: () => ({ v: 1, pad: 'x'.repeat(registry.MAX_APP_STATE_BYTES + 10) }),
    });
    expect(registry.collectAppState('huge-app')).toBeNull();

    // Non-object / array / throwing serializer -> null
    registry.setStateHooks('bad-app', { serializeState: () => ['not', 'object'] });
    expect(registry.collectAppState('bad-app')).toBeNull();
    registry.setStateHooks('throw-app', {
      serializeState: () => {
        throw new Error('boom');
      },
    });
    expect(registry.collectAppState('throw-app')).toBeNull();

    registry.unregisterStateHooks('demo-app');
    expect(registry.collectAppState('demo-app')).toBeNull();
  });

  it('queues snapshots before chunk registration and drains them with { restoring: true }', () => {
    const restore = vi.fn();
    expect(registry.applyAppState('late-app', { v: 1, view: 'inbox' })).toBe(false);
    expect(registry.applyAppState('late-app', { v: 2, view: 'bad' })).toBe(false);

    registry.setStateHooks('late-app', { serializeState: () => ({ v: 1 }), restoreState: restore });
    expect(restore).toHaveBeenCalledTimes(1);
    expect(restore).toHaveBeenCalledWith({ v: 1, view: 'inbox' }, { restoring: true });
    registry.unregisterStateHooks('late-app');
  });

  it('scrubs drafts and recents ONLY on auth:logout or user.id change, NEVER on transient 401', () => {
    sessionStorage.setItem('kiboto:docs:draft:alice:/mnt/user/a.kdoc.md', '{"content":"hi"}');
    sessionStorage.setItem('kiboto:editor:draft:alice:/mnt/user/b.txt', '{"content":"yo"}');
    localStorage.setItem('kiboto_editor_recent_v1:alice', '[{"path":"/mnt/user/b.txt"}]');
    localStorage.setItem('unrelated_key', 'keep-me');

    // Transient 401 / auth:required MUST NOT scrub drafts or recents
    KibotoEventBus.emit('auth:required', { url: '/api/stats' });
    expect(sessionStorage.getItem('kiboto:docs:draft:alice:/mnt/user/a.kdoc.md')).toBeTruthy();
    expect(sessionStorage.getItem('kiboto:editor:draft:alice:/mnt/user/b.txt')).toBeTruthy();
    expect(localStorage.getItem('kiboto_editor_recent_v1:alice')).toBeTruthy();

    // Same user session:user MUST NOT scrub
    KibotoEventBus.emit('session:user', { user_id: 'u1', username: 'alice' });
    KibotoEventBus.emit('session:user', { user_id: 'u1', username: 'alice' });
    expect(sessionStorage.getItem('kiboto:docs:draft:alice:/mnt/user/a.kdoc.md')).toBeTruthy();

    // Switching to another user.id MUST scrub
    KibotoEventBus.emit('session:user', { user_id: 'u2', username: 'bob' });
    expect(sessionStorage.getItem('kiboto:docs:draft:alice:/mnt/user/a.kdoc.md')).toBeNull();
    expect(sessionStorage.getItem('kiboto:editor:draft:alice:/mnt/user/b.txt')).toBeNull();
    expect(localStorage.getItem('kiboto_editor_recent_v1:alice')).toBeNull();
    expect(localStorage.getItem('unrelated_key')).toBe('keep-me');

    // Explicit auth:logout MUST scrub (including fallback path in window-state.js)
    sessionStorage.setItem('kiboto:docs:draft:bob:/mnt/user/c.kdoc.md', '{"content":"x"}');
    localStorage.setItem('kiboto_editor_recent_v1:bob', '[]');
    delete (/** @type {any} */ (DockManager)._appState);
    KibotoEventBus.emit('auth:logout');
    expect(sessionStorage.getItem('kiboto:docs:draft:bob:/mnt/user/c.kdoc.md')).toBeNull();
    expect(localStorage.getItem('kiboto_editor_recent_v1:bob')).toBeNull();
  });

  it('registers notif-settings in KNOWN_APPS and persists/restores window state via window-state.js', async () => {
    expect(KNOWN_APPS['notif-settings']).toBeDefined();
    expect(KNOWN_APPS['notif-settings'].fromClosed).toBe(false);
    expect(KNOWN_APPS['notif-settings'].icon).toBe('#i-bell');

    const el = document.createElement('div');
    el.id = 'management-window';
    document.body.appendChild(el);
    DockManager.register('management', el, '#i-management', 'Settings');
    registry.setStateHooks('management', {
      serializeState: () => ({ v: 1, pane: 'mgmt-pane-storage', sec: 'mgmt-sec-storage', q: 'zfs', sc: 120 }),
      restoreState: vi.fn(),
    });
    saveOpenWindowsState();
    const saved = JSON.parse(localStorage.getItem(OPEN_WINDOWS_KEY) || '{}');
    const savedV3 = JSON.parse(sessionStorage.getItem(TAB_SESSION_KEY) || '{}');
    expect(saved.windows.management.activePane).toBe('mgmt-pane-storage');
    expect(savedV3.windows.management.state).toMatchObject({
      v: 1,
      pane: 'mgmt-pane-storage',
      sec: 'mgmt-sec-storage',
      q: 'zfs',
      sc: 120,
      activePane: 'mgmt-pane-storage',
    });

    // Verify WIN_ALIAS and snap presets on applySavedBounds + clearMobileInlineBounds
    saveWindowBounds('fm', { left: 40, top: 80, width: 640, height: 420, snapped: 'left' });
    const fmEl = document.createElement('div');
    fmEl.id = 'file-manager-window';
    document.body.appendChild(fmEl);
    applySavedBounds(fmEl, 'file-manager-window');
    expect(fmEl.dataset.snapped).toBe('left');
    expect(parseInt(fmEl.style.width, 10)).toBeGreaterThan(0);
    clearMobileInlineBounds(fmEl);
    expect(fmEl.style.left).toBe('');

    // Verify restoreOpenWindowsState defers entry.state until open*() consumes it (both visible and minimized stubs)
    const restoredSpy = vi.fn();
    registry.setStateHooks('management', { serializeState: () => ({ v: 1 }), restoreState: restoredSpy });
    const notesSpy = vi.fn();
    registry.setStateHooks('notes', { serializeState: () => ({ v: 1 }), restoreState: notesSpy });
    savedV3.openApps = ['management', 'notes'];
    savedV3.windows.notes = {
      id: 'notes',
      appId: 'notes',
      title: 'Notes',
      icon: '#i-notes',
      minimized: true,
      state: { v: 1, q: 'draft-filter' },
    };
    sessionStorage.setItem(TAB_SESSION_KEY, JSON.stringify(savedV3));
    DockManager.windows = {};
    window.openManagementWindow = vi.fn();
    await restoreOpenWindowsState();
    expect(restoredSpy).not.toHaveBeenCalled();
    expect(notesSpy).not.toHaveBeenCalled();
    expect(registry.peekPendingAppState('management')?.snap).toMatchObject({
      v: 1,
      pane: 'mgmt-pane-storage',
      q: 'zfs',
    });
    expect(DockManager.windows.notes?.lazyStub).toBe(true);
    expect(registry.peekPendingAppState('notes')?.snap).toMatchObject({ v: 1, q: 'draft-filter' });
    registry.applyPendingAppState('management');
    expect(restoredSpy).toHaveBeenCalledWith(expect.objectContaining({ v: 1, pane: 'mgmt-pane-storage', q: 'zfs' }), {
      restoring: true,
    });
  });
});

describe('Guarded & security-sensitive apps: Files, Docs, Editor, Terminal', () => {
  it('Files passes no_wake=1 on restore, shows inline asleep banner on 409, and defers minimized loadPath', async () => {
    const fmMod = await import('../components/file-manager.js');
    apiMocks.get.mockImplementation(async (url) => {
      if (String(url).includes('/api/browse') && String(url).includes('no_wake=1')) {
        throw makeAsleepError('/mnt/user/Archive');
      }
      if (String(url).includes('/api/browse')) {
        return { current: '/mnt/user/Archive', roots: ['/mnt/user'], dirs: [], can_write: true };
      }
      return { roots: ['/mnt/user'] };
    });

    // 1. Minimized restore MUST NOT call /api/browse until un-minimized
    const minInst = fmMod.openNewFileManagerWindow('/mnt/user/Archive', {
      dockId: 'fm',
      minimized: true,
      restoring: true,
      state: { v: 1, path: '/mnt/user/Archive', sc: 90 },
    });
    expect(apiMocks.get.mock.calls.filter(([u]) => String(u).includes('/api/browse'))).toHaveLength(0);

    // Un-minimize triggers deferred load with no_wake=1 -> 409 -> inline asleep banner
    minInst._flushDeferredLoad();
    await vi.waitFor(() => {
      const browseCalls = apiMocks.get.mock.calls.filter(([u]) => String(u).includes('/api/browse'));
      expect(browseCalls.length).toBeGreaterThanOrEqual(1);
      expect(String(browseCalls[0][0])).toContain('no_wake=1');
    });
    await vi.waitFor(() => {
      expect(minInst.windowEl?.querySelector('.fm-asleep')).not.toBeNull();
    });

    // Clicking "Wake it and open" calls /api/browse WITHOUT no_wake=1
    const wakeBtn = /** @type {HTMLButtonElement | null} */ (minInst.windowEl?.querySelector('.fm-asleep button'));
    expect(wakeBtn).not.toBeNull();
    wakeBtn?.click();
    await vi.waitFor(() => {
      const wakeCall = apiMocks.get.mock.calls.find(
        ([u]) => String(u).includes('/api/browse') && !String(u).includes('no_wake=1')
      );
      expect(wakeCall).toBeTruthy();
    });

    // serializeState + restoreState + destroy cleanup
    const snap = registry.collectAppState('fm');
    expect(snap?.v).toBe(1);
    expect(snap?.path).toBe('/mnt/user/Archive');
    minInst.destroy();
    expect(registry.collectAppState('fm')).toBeNull();
  });

  it('Docs passes no_wake=1 on restore, renders inline asleep card on 409, and reconnects draft on wake', async () => {
    const docsMod = await import('../components/docs-app/docs-app.js');
    docsMod._resetDocsForTesting();

    const filePath = '/mnt/user/Archive/roadmap.kdoc.md';
    sessionStorage.setItem(
      `kiboto:docs:draft:alice:${filePath}`,
      JSON.stringify({ kind: 'doc', etag: 'e1', savedAt: Date.now(), content: '# Unsaved draft' })
    );

    apiMocks.get.mockImplementation(async (url) => {
      const u = String(url);
      if (u.startsWith('/api/docs/open') && u.includes('no_wake=1')) {
        throw makeAsleepError(filePath);
      }
      if (u.startsWith('/api/docs/open')) {
        return {
          status: 'ok',
          path: filePath,
          name: 'roadmap.kdoc.md',
          kind: 'doc',
          content: '# Saved',
          etag: 'e1',
          writable: true,
        };
      }
      return { recent: [], templates: [] };
    });

    await docsMod.openDocsApp();
    registry.applyAppState(
      'docs',
      { v: 1, view: 'editor', path: filePath, docMode: 'preview', navFilter: 'doc', layoutMode: 'list', sc: 50 },
      { restoring: true }
    );

    await vi.waitFor(() => {
      expect(document.querySelector('[data-docapp-asleep]')).not.toBeNull();
    });
    const noWakeCall = apiMocks.get.mock.calls.find(
      ([u]) => String(u).includes('/api/docs/open') && String(u).includes('no_wake=1')
    );
    expect(noWakeCall).toBeTruthy();

    // Serialize while asleep still preserves path and NEVER includes file content
    const snapWhileAsleep = registry.collectAppState('docs');
    expect(snapWhileAsleep).toMatchObject({ v: 1, path: filePath, docMode: 'preview' });
    expect(snapWhileAsleep).not.toHaveProperty('content');

    // Click "Wake & reopen" -> fetches without no_wake=1 and reconnects sessionStorage draft banner
    const wakeBtn = /** @type {HTMLButtonElement | null} */ (document.querySelector('[data-docapp-act="wake-reopen"]'));
    expect(wakeBtn).not.toBeNull();
    wakeBtn?.click();
    await vi.waitFor(() => {
      expect(document.querySelector('[data-docapp-act="restore-draft"]')).not.toBeNull();
    });
    docsMod._resetDocsForTesting();
  });

  it('Editor caps restored tabs at 10, lazy-loads inactive tabs only on click, shows inline 409 card, and restores etag draft', async () => {
    const edMod = await import('../components/editor-app/editor-app.js');
    edMod._resetEditorForTesting?.();

    const tabs = Array.from({ length: 12 }, (_, i) => ({
      path: `/mnt/user/Archive/f${i}.txt`,
      name: `f${i}.txt`,
      previewMode: 'edit',
      cursor: i * 2,
      sc: i * 10,
    }));

    sessionStorage.setItem(
      'kiboto:editor:draft:alice:/mnt/user/Archive/f1.txt',
      JSON.stringify({ etag: 'et-f1', content: 'drafted text', savedAt: Date.now() })
    );

    apiMocks.get.mockImplementation(async (url) => {
      const u = String(url);
      if (u.includes('f0.txt') && u.includes('no_wake=1')) {
        throw makeAsleepError('/mnt/user/Archive/f0.txt');
      }
      if (u.includes('f0.txt')) {
        return { path: '/mnt/user/Archive/f0.txt', name: 'f0.txt', content: 'woken!', etag: 'et-f0', writable: true };
      }
      if (u.includes('f1.txt')) {
        return { path: '/mnt/user/Archive/f1.txt', name: 'f1.txt', content: 'original', etag: 'et-f1', writable: true };
      }
      return { path: '/mnt/user/Archive/other.txt', name: 'other.txt', content: '', etag: 'e', writable: true };
    });

    await edMod.openEditorApp();
    registry.applyAppState(
      'editor',
      { v: 1, tabs, activePath: '/mnt/user/Archive/f0.txt', inspectorOpen: false },
      { restoring: true }
    );

    // Wait for active tab f0.txt to hit 409 asleep banner
    await vi.waitFor(() => {
      expect(document.querySelector('[data-ed-asleep="/mnt/user/Archive/f0.txt"]')).not.toBeNull();
    });

    // ONLY f0.txt was fetched (with no_wake=1); all 9 inactive tabs were NOT fetched!
    const readCalls = apiMocks.get.mock.calls.filter(([u]) => String(u).includes('/api/fs/editor/read'));
    expect(readCalls).toHaveLength(1);
    expect(String(readCalls[0][0])).toContain('f0.txt');
    expect(String(readCalls[0][0])).toContain('no_wake=1');

    // Tab strip capped at 10 tabs max, and serialized state has zero content
    const tabBtns = document.querySelectorAll('[data-ed-tab]');
    expect(tabBtns.length).toBe(10);
    const snap = registry.collectAppState('editor');
    expect(snap?.tabs?.length).toBe(10);
    expect(JSON.stringify(snap)).not.toContain('drafted text');

    // Clicking Wake & reopen on f0.txt wakes without no_wake=1
    const wakeBtn = /** @type {HTMLButtonElement | null} */ (document.querySelector('[data-ed-act="wake-reopen"]'));
    wakeBtn?.click();
    await vi.waitFor(() => {
      const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
      expect(ta?.value).toBe('woken!');
    });

    // Clicking inactive lazy tab f1.txt loads it on demand AND restores matching sessionStorage draft
    const secondTab = /** @type {HTMLElement} */ (document.querySelectorAll('[data-ed-tab]')[1]);
    secondTab.click();
    await vi.waitFor(() => {
      const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
      expect(ta?.value).toBe('drafted text');
    });
  });

  it('Terminal restores tab descriptors in Disconnected state without auto-spawning PTY or persisting scrollback', async () => {
    const termMod = await import('../components/terminal-app/terminal-app.js');
    apiMocks.get.mockResolvedValue({ host_allowed: true, containers: [], max_tabs: 8 });
    await termMod.openTerminalApp();

    registry.applyAppState(
      'terminal',
      {
        v: 1,
        activeIdx: 1,
        tabs: [
          { kind: 'host', cid: '', name: 'Host shell', label: 'Host shell', shell: '', user: '' },
          { kind: 'container', cid: 'c123', name: 'nginx', label: 'nginx-prod', shell: '/bin/sh', user: 'root' },
        ],
      },
      { restoring: true }
    );

    await vi.waitFor(() => {
      expect(document.querySelectorAll('[data-tm-tab]').length).toBe(2);
    });

    // NEVER requests host/container WebSocket permit on restore!
    expect(apiMocks.post).not.toHaveBeenCalled();

    // Toolbar shows Reconnect button (status === 'closed')
    expect(document.querySelector('[data-tm-act="reconnect"]')).not.toBeNull();

    // Serialized state keeps descriptors and NEVER persists scrollback
    const snap = registry.collectAppState('terminal');
    expect(snap).toEqual({
      v: 1,
      activeIdx: 1,
      tabs: [
        { kind: 'host', cid: '', name: 'Host shell', label: 'Host shell', shell: '', user: '' },
        { kind: 'container', cid: 'c123', name: 'nginx-prod', label: 'nginx-prod', shell: '/bin/sh', user: 'root' },
      ],
    });
    expect(snap).not.toHaveProperty('scrollback');
  });
});

describe('All built-in apps register valid <= 2048 B v:1 state hooks (zero-wake)', () => {
  it('round-trips serializeState & restoreState across all remaining built-in apps', async () => {
    // Load all remaining app modules so their setStateHooks registrations run
    await Promise.all([
      import('../components/containers-manager.js'),
      import('../components/vm-manager.js'),
      import('../components/notes-app/notes-app.js'),
      import('../components/papers-app/papers-app.js'),
      import('../components/calendar-app/calendar-app.js'),
      import('../components/monitor-app/monitor-app.js'),
      import('../components/security-app/security-app.js'),
      import('../components/sync-app/sync-app.js'),
      import('../components/contacts-app/contacts-app.js'),
      import('../components/kib-window.js'),
      import('../components/drive-health.js'),
      import('../components/jobs-app.js'),
      import('../components/activity-app.js'),
      import('../components/front-screen-app.js'),
      import('../components/photos-app/photos-app.js'),
      import('../components/videos/videos-app.js'),
      import('../components/cameras-app.js'),
      import('../components/my-apps.js'),
      import('../components/management.js'),
      import('../components/notif-center/settings.js'),
    ]);

    // Check every single app ID is registered and serializes valid <= 2048 B v:1 state
    for (const id of ALL_24_APP_IDS) {
      const snap = registry.collectAppState(id);
      expect(snap, `Expected valid v:1 state for ${id}`).not.toBeNull();
      expect(snap?.v).toBe(1);
      expect(JSON.stringify(snap).length).toBeLessThanOrEqual(registry.MAX_APP_STATE_BYTES);
    }

    // Round-trip key zero-wake apps with concrete non-default states
    expect(
      registry.applyAppState('containers', {
        v: 1,
        filter: 'running',
        q: 'plex',
        sortCol: 'name',
        sortDir: 'desc',
        chosen: 'plex',
      })
    ).toBe(true);
    expect(registry.collectAppState('containers')).toMatchObject({
      v: 1,
      filter: 'running',
      q: 'plex',
      sortCol: 'name',
      sortDir: 'desc',
      chosen: 'plex',
    });

    expect(
      registry.applyAppState('notes', {
        v: 1,
        navMode: 'tag',
        notebookId: 'nb1',
        tag: 'home',
        q: 'wifi',
        listFilter: 'pinned',
        listSort: 'title',
        selectedId: 'n42',
        viewMode: 'preview',
        outlineOpen: true,
        focusMode: true,
      })
    ).toBe(true);
    expect(registry.collectAppState('notes')).toMatchObject({
      v: 1,
      navMode: 'tag',
      tag: 'home',
      selectedId: 'n42',
      viewMode: 'preview',
      outlineOpen: true,
      focusMode: true,
    });

    expect(
      registry.applyAppState('papers', {
        v: 1,
        tab: 'filed',
        scope: 'household',
        viewMode: 'grid',
        category: 'tax',
        year: '2026',
        tag: 'receipt',
        sender: 'utility',
        duplicatesOnly: true,
        sort: 'amount',
        order: 'asc',
        q: 'electric',
        savedViewId: 'sv1',
      })
    ).toBe(true);
    expect(registry.collectAppState('papers')).toMatchObject({
      v: 1,
      tab: 'filed',
      viewMode: 'grid',
      category: 'tax',
      duplicatesOnly: true,
      q: 'electric',
    });

    expect(
      registry.applyAppState('calendar', {
        v: 1,
        view: 'month',
        day: '2026-12-17',
        page: 'main',
        layer: 'family',
        q: 'dentist',
      })
    ).toBe(true);
    expect(registry.collectAppState('calendar')).toMatchObject({
      v: 1,
      view: 'month',
      day: '2026-12-17',
      q: 'dentist',
    });

    expect(
      registry.applyAppState('monitor', {
        v: 1,
        tab: 'processes',
        range: '7d',
        procSort: 'cpu',
        procFilter: 'node',
        appSort: 'mem',
        appsRunningOnly: true,
        paused: true,
      })
    ).toBe(true);
    expect(registry.collectAppState('monitor')).toMatchObject({
      v: 1,
      tab: 'processes',
      range: '7d',
      procFilter: 'node',
      paused: true,
    });

    expect(
      registry.applyAppState('security-hub', {
        v: 1,
        tab: 'network',
        portFilter: 'open',
        blockFilter: 'active',
        blockSearch: '192.168.1.50',
      })
    ).toBe(true);
    expect(registry.collectAppState('security-hub')).toMatchObject({
      v: 1,
      tab: 'network',
      blockSearch: '192.168.1.50',
    });

    expect(registry.applyAppState('sync', { v: 1, tab: 'history', historyPairFilter: 'pair-1' })).toBe(true);
    expect(registry.collectAppState('sync')).toMatchObject({ v: 1, tab: 'history', historyPairFilter: 'pair-1' });

    expect(
      registry.applyAppState('contacts', {
        v: 1,
        bookFilter: 'household',
        groupFilter: 'family',
        favoritesOnly: true,
        sortBy: 'updated',
        q: 'maria',
        mode: 'contacts',
        selectedKey: 'household:maria',
      })
    ).toBe(true);
    expect(registry.collectAppState('contacts')).toMatchObject({
      v: 1,
      bookFilter: 'household',
      favoritesOnly: true,
      selectedKey: 'household:maria',
    });

    // Ask Kib tracks conversation ID + Find query
    document.body.insertAdjacentHTML('beforeend', '<input id="ai-rag-query-input" value="" />');
    KibotoEventBus.emit('kib:chat', { id: 'conv-99' });
    expect(
      registry.applyAppState('kib', { v: 1, pane: 'mgmt-pane-ai-chat', convId: 'conv-99', findQ: 'invoices' })
    ).toBe(true);
    expect(registry.collectAppState('kib')).toMatchObject({ v: 1, convId: 'conv-99', findQ: 'invoices' });

    // Photos restores library view only (never auto-opens lightbox)
    expect(registry.applyAppState('photos', { v: 1, view: 'albums', folder: '/mnt/user/Photos' })).toBe(true);
    expect(registry.collectAppState('photos')).toMatchObject({ v: 1, view: 'albums', folder: '/mnt/user/Photos' });

    // Cinema, Drive Health, Jobs, Activity, Front Panel, VM, Cameras, My Apps, Notif Settings
    expect(registry.applyAppState('videos', { v: 1, view: 'home' })).toBe(true);
    expect(registry.applyAppState('drive-health', { v: 1, view: 'home', dev: '' })).toBe(true);
    expect(registry.applyAppState('jobs', { v: 1, view: 'finished', scope: 'mine' })).toBe(true);
    expect(registry.applyAppState('activity', { v: 1, view: 'mine', category: 'files', span: 'month' })).toBe(true);
    expect(registry.applyAppState('console', { v: 1, tab: 'light' })).toBe(true);
    expect(registry.applyAppState('vm', { v: 1, q: 'debian', sc: 0 })).toBe(true);
    expect(registry.applyAppState('cameras', { v: 1, tab: 'live' })).toBe(true);
    expect(registry.applyAppState('myapps', { v: 1, q: 'jellyfin' })).toBe(true);
    expect(registry.applyAppState('notif-settings', { v: 1, view: 'house', q: 'backup' })).toBe(true);

    // Drive Health restore NEVER passes refresh=1 or wake=true
    const dhMod = await import('../components/drive-health.js');
    apiMocks.get.mockResolvedValue({ drives: [], notes: {}, pool_map: {} });
    await dhMod.openDriveHealth();
    apiMocks.get.mockClear();
    registry.applyAppState('drive-health', { v: 1, view: 'drive', dev: 'sda' }, { restoring: true });
    await vi.waitFor(() => {
      expect(apiMocks.get.mock.calls.some(([u]) => String(u).includes('/api/disk_detail'))).toBe(true);
    });
    for (const [u] of apiMocks.get.mock.calls) {
      expect(String(u)).not.toContain('refresh=1');
      expect(String(u)).not.toContain('wake=true');
    }
  });

  it('covers dock fallback launchers, management detail state, and restore branches cleanly', async () => {
    const { APP_VIEW_OPENERS } = await import('../components/dock/app-view-openers.js');

    // Dock fallback launchers when open* globals are not yet bound
    delete (/** @type {any} */ (window).openFileManager);
    delete (/** @type {any} */ (window).openContainersManager);
    delete (/** @type {any} */ (window).openContainersWindow);
    delete (/** @type {any} */ (window).openVmManager);
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div id="file-manager-window"></div><div id="containers-manager-window"></div><div id="vm-manager-window"></div>'
    );
    KNOWN_APPS.fm.launch('/mnt/user');
    KNOWN_APPS.containers.launch();
    KNOWN_APPS.vm.launch();
    expect(DockManager.windows.fm).toBeDefined();
    expect(DockManager.windows.containers).toBeDefined();
    expect(DockManager.windows.vm).toBeDefined();

    // notif-settings launch & APP_VIEW_OPENERS.notif.settings
    await expect(KNOWN_APPS['notif-settings'].launch('me')).resolves.toBeTruthy();
    await expect(APP_VIEW_OPENERS.notif.settings()).resolves.toBeTruthy();

    // Management detail pane + search + scroll round-trip
    document.body.insertAdjacentHTML(
      'beforeend',
      `<div id="management-hub-view" style="display:none"></div>
       <div id="management-detail-container" style="display:block">
         <div id="mgmt-sec-storage" class="mgmt-detail-card" style="display:block">
           <button class="mgmt-inner-tab active" data-tab-target="mgmt-pane-storage-pools"></button>
         </div>
       </div>
       <input id="mgmt-search-input" value="raid" />
       <div id="mgmt-content-pane"></div>`
    );
    const openMgmt = vi.fn();
    window.openManagementWindow = openMgmt;
    const mgmtSnap = registry.collectAppState('management');
    expect(mgmtSnap).toMatchObject({
      v: 1,
      pane: 'mgmt-pane-storage-pools',
      sec: 'mgmt-sec-storage',
      q: 'raid',
    });
    registry.applyAppState('management', {
      v: 1,
      pane: 'mgmt-pane-storage-pools',
      sec: 'mgmt-sec-storage',
      q: 'zfs',
      sc: 75,
    });
    expect(openMgmt).toHaveBeenCalledWith('mgmt-sec-storage', 'mgmt-pane-storage-pools');
    expect(/** @type {HTMLInputElement} */ (document.getElementById('mgmt-search-input')).value).toBe('zfs');
    registry.applyAppState('management', { v: 1, pane: 'hub', sec: '', q: '', sc: 0 });
    expect(openMgmt).toHaveBeenCalledWith(null);

    // Drive Health home + settings restore branches (still zero refresh=1 / wake=true)
    const dhMod = await import('../components/drive-health.js');
    apiMocks.get.mockResolvedValue({ drives: [], notes: {}, pool_map: {} });
    await dhMod.openDriveHealth();
    apiMocks.get.mockClear();
    registry.applyAppState('drive-health', { v: 1, view: 'settings', dev: '' }, { restoring: true });
    registry.applyAppState('drive-health', { v: 1, view: 'home', dev: '' }, { restoring: true });
    await vi.waitFor(() => expect(apiMocks.get).toHaveBeenCalled());
    for (const [u] of apiMocks.get.mock.calls) {
      expect(String(u)).not.toContain('refresh=1');
      expect(String(u)).not.toContain('wake=true');
    }

    // Activity & Jobs & Front Panel & VM & My Apps DOM restore paths
    document.body.insertAdjacentHTML(
      'beforeend',
      `<div id="activity-window" class="open"></div>
       <div id="vm-manager-window-extra"><input id="vm-search-input" value="" /></div>
       <div id="my-apps-window"><input data-myapps-q value="" /></div>`
    );
    registry.applyAppState('vm', { v: 1, q: 'ubuntu', sc: 20 });
    expect(/** @type {HTMLInputElement} */ (document.getElementById('vm-search-input')).value).toBe('ubuntu');
    registry.applyAppState('myapps', { v: 1, q: 'immich' });
    expect(/** @type {HTMLInputElement} */ (document.querySelector('[data-myapps-q]')).value).toBe('immich');
    const jobsMod = await import('../components/jobs-app.js');
    jobsMod.openJobsApp();
    registry.applyAppState('jobs', { v: 1, view: 'finished', scope: 'mine' });
    expect(registry.collectAppState('jobs')).toMatchObject({ v: 1, view: 'finished', scope: 'mine' });
    jobsMod._resetJobsAppForTesting();
  });
});

describe('PR 5 runtime regression tests (blockers 1-4)', () => {
  it('(a) wires app-state-registry onto DockManager in real runtime paths without manual test setup', async () => {
    delete (/** @type {any} */ (DockManager)._appState);
    delete (/** @type {any} */ (DockManager).setStateHooks);
    expect(/** @type {any} */ (DockManager)._appState).toBeUndefined();

    const fmMod = await import('../components/file-manager.js');
    apiMocks.get.mockResolvedValue({ current: '/mnt/user/Docs', roots: ['/mnt/user'], dirs: [], can_write: true });
    const inst = fmMod.openNewFileManagerWindow('/mnt/user/Docs', { dockId: 'fm' });
    expect(/** @type {any} */ (DockManager)._appState).toBeDefined();

    saveOpenWindowsState();
    const savedV3 = JSON.parse(sessionStorage.getItem(TAB_SESSION_KEY) || '{}');
    expect(savedV3.windows.fm?.state).toMatchObject({ v: 1, path: '/mnt/user/Docs' });
    inst.destroy();
  });

  it('(b) deferred restore survives open*() in docs, videos, photos, and activity without clobbering', async () => {
    const docsMod = await import('../components/docs-app/docs-app.js');
    const videosMod = await import('../components/videos/videos-app.js');
    const photosMod = await import('../components/photos-app/photos-app.js');
    const activityMod = await import('../components/activity-app.js');

    // 1. Docs: pending editor path MUST open with no_wake=1 and NOT be clobbered to home
    docsMod._resetDocsForTesting();
    const docPath = '/mnt/user/Archive/spec.kdoc.md';
    apiMocks.get.mockImplementation(async (url) => {
      if (String(url).startsWith('/api/docs/open') && String(url).includes('no_wake=1')) {
        throw makeAsleepError(docPath);
      }
      return { recent: [], templates: [] };
    });
    /** @type {any} */ (DockManager)._pending = {
      docs: { v: 1, view: 'editor', path: docPath, docMode: 'preview' },
    };
    await docsMod.openDocsApp();
    expect(document.querySelector('[data-docapp-asleep]')).not.toBeNull();
    expect(
      apiMocks.get.mock.calls.some(([u]) => String(u).includes('/api/docs/open') && String(u).includes('no_wake=1'))
    ).toBe(true);
    docsMod._resetDocsForTesting();

    // 2. Videos (Cinema): pending settings view applies AFTER ensureHome() creates _home
    apiMocks.get.mockResolvedValue({ sections: [], continue_watching: [], up_next: [], counts: {} });
    /** @type {any} */ (DockManager)._pending = { videos: { v: 1, view: 'settings' } };
    const vidWin = videosMod.openVideosApp();
    expect(vidWin).toBeTruthy();
    expect(registry.collectAppState('videos')).toEqual({ v: 1, view: 'settings' });
    vidWin.remove();

    // 3. Photos: pending albums view + folder survives S.overview prefs load
    apiMocks.get.mockResolvedValue({
      prefs: { start: 'library', folder: '/mnt/user/Other' },
      counts: {},
      albums: [],
      items: [],
    });
    /** @type {any} */ (DockManager)._pending = {
      photos: { v: 1, view: 'albums', folder: '/mnt/user/Photos/Vacation' },
    };
    await photosMod.openPhotos();
    expect(registry.collectAppState('photos')).toEqual({
      v: 1,
      view: 'albums',
      folder: '/mnt/user/Photos/Vacation',
    });

    // 4. Activity: pending mine/files/month filters survive ensureWindow()
    apiMocks.get.mockResolvedValue({ items: [], total: 0 });
    /** @type {any} */ (DockManager)._pending = {
      activity: { v: 1, view: 'mine', category: 'files', span: 'month' },
    };
    const actWin = activityMod.openActivityApp();
    expect(/** @type {any} */ (actWin)._actFilters).toEqual({ category: 'files', span: 'month' });
    actWin.remove();
  });

  it('(c) Files minimized restore makes 0 loadPath calls and visible restore makes exactly 1 loadPath call', async () => {
    const fmMod = await import('../components/file-manager.js');
    apiMocks.get.mockImplementation(async (url) => {
      if (String(url).includes('/api/browse')) {
        return { current: '/mnt/user/Projects', roots: ['/mnt/user'], dirs: [], can_write: true };
      }
      return { roots: ['/mnt/user'] };
    });

    /** @type {any} */ (DockManager)._pending = {
      fm: { v: 1, path: '/mnt/user/Projects', sort: 'mtime', order: 'desc', sc: 40 },
    };
    const minFm = fmMod.openNewFileManagerWindow('/mnt/user/Projects', {
      dockId: 'fm',
      minimized: true,
      restoring: true,
    });
    expect(apiMocks.get.mock.calls.filter(([u]) => String(u).includes('/api/browse'))).toHaveLength(0);
    expect(minFm.sortKey).toBe('mtime');
    expect(minFm.sortDir).toBe('desc');
    minFm.destroy();

    apiMocks.get.mockClear();
    /** @type {any} */ (DockManager)._pending = {
      fm: { v: 1, path: '/mnt/user/Projects', sort: 'size', order: 'asc', sc: 12 },
    };
    const visFm = fmMod.openNewFileManagerWindow('/mnt/user/Projects', {
      dockId: 'fm',
      minimized: false,
      restoring: true,
    });
    await visFm._opening;
    const browseCalls = apiMocks.get.mock.calls.filter(([u]) => String(u).includes('/api/browse'));
    expect(browseCalls).toHaveLength(1);
    expect(String(browseCalls[0][0])).toContain('no_wake=1');
    visFm.destroy();
  });

  it('(d) Editor #ed-textarea input writes draft, wake-reopen recovers draft + cursor, and keyboard tab switch loads lazy tab', async () => {
    const edMod = await import('../components/editor-app/editor-app.js');
    edMod._resetEditorForTesting?.();

    const p0 = '/mnt/user/Archive/a.txt';
    const p1 = '/mnt/user/Archive/b.txt';
    apiMocks.get.mockImplementation(async (url) => {
      const u = String(url);
      if (u.includes('a.txt') && u.includes('no_wake=1')) throw makeAsleepError(p0);
      if (u.includes('a.txt')) return { path: p0, name: 'a.txt', content: 'saved-a', etag: 'et-a', writable: true };
      if (u.includes('b.txt')) return { path: p1, name: 'b.txt', content: 'saved-b', etag: 'et-b', writable: true };
      return { path: p0, name: 'a.txt', content: '', etag: 'e', writable: true };
    });

    await edMod.openEditorApp({ path: p0 });
    const ta = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
    expect(ta).not.toBeNull();
    if (ta) {
      ta.value = 'typed-unsaved-a';
      ta.dispatchEvent(new Event('input', { bubbles: true }));
    }
    await vi.waitFor(() => expect(sessionStorage.getItem(`kiboto:editor:draft:alice:${p0}`)).toBeTruthy());
    const storedRaw = sessionStorage.getItem(`kiboto:editor:draft:alice:${p0}`);
    expect(JSON.parse(storedRaw || '{}')).toMatchObject({ etag: 'et-a', content: 'typed-unsaved-a' });

    edMod._resetEditorForTesting?.();
    apiMocks.get.mockClear();
    /** @type {any} */ (DockManager)._pending = {
      editor: {
        v: 1,
        activePath: p0,
        inspectorOpen: false,
        tabs: [
          { path: p0, name: 'a.txt', previewMode: 'edit', cursor: 5, sc: 0 },
          { path: p1, name: 'b.txt', previewMode: 'edit', cursor: 2, sc: 0 },
        ],
      },
    };
    await edMod.openEditorApp();
    await vi.waitFor(() => expect(document.querySelector(`[data-ed-asleep="${p0}"]`)).not.toBeNull());

    /** @type {HTMLButtonElement | null} */ (document.querySelector('[data-ed-act="wake-reopen"]'))?.click();
    await vi.waitFor(() => {
      const wokenTa = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
      expect(wokenTa?.value).toBe('typed-unsaved-a');
      expect(wokenTa?.selectionStart).toBe(5);
    });

    const firstTab = /** @type {HTMLElement | null} */ (document.querySelector('[data-ed-tab]'));
    expect(firstTab).not.toBeNull();
    firstTab?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    await vi.waitFor(() => {
      const secondTa = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ed-textarea'));
      expect(secondTa?.value).toBe('saved-b');
    });
  });
});
