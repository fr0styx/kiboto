import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const apiMocks = {
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  delete: vi.fn(),
};

vi.mock('../api.js', () => ({
  api: apiMocks,
  default: apiMocks,
  signedUrl: (u) => `${u}${u.includes('?') ? '&' : '?'}sig=1`,
  ApiError: class ApiError extends Error {},
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  isConfirmModalOpen: () => false,
}));
vi.mock('../components/dock.js', () => ({
  makeDraggable: vi.fn(),
  bringToFront: vi.fn(),
  applyWindowSnap: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));

const { KibotoEventBus } = await import('../event-bus.js');
const { ROUTES } = await import('../router.js');
const { APPS, appById } = await import('../app-registry.js');
const { fileAppActions, primaryAppForFile, isOfficeFile, openFileInApp } =
  await import('../components/fm-file-apps.js');
const { actionList, flatList } = await import('../components/fm-menu-list.js');
const { openFilePreviewModal: openFilePreview, closeFilePreviewModal } =
  await import('../components/file-preview-modal.js');
const { offeredShortcuts } = await import('../components/desktop-shortcuts.js');
const { applyWidgetConfig } = await import('../components/widgets.js');
const { getPhonePinnedApps } = await import('../components/start/start-button.js');
const { DEFAULT_PINS } = await import('../components/start/start-model.js');
const spotlight = await import('../components/spotlight.js');
const cams = await import('../components/cameras-app.js');
const frigate = await import('../components/frigate-events.js');
const { showToast } = await import('../toast.js');

const ADMIN = { id: 'u1', username: 'admin', role_id: 'superadmin', scopes: ['*'], ai: { chat: true }, cameras: true };
const GUEST = { id: 'u9', username: 'guest', role_id: 'guest', scopes: ['shares:read'] };
const KID = { id: 'u3', username: 'kid', role_id: 'kid', scopes: ['shares:read'] };

describe('Cross-app file associations & QuickLook', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    KibotoEventBus.emit('session:user', ADMIN);
  });
  afterEach(() => {
    closeFilePreviewModal();
    KibotoEventBus.emit('session:user', null);
  });

  it('routes Docs-native files directly to Docs and surfaces app actions per extension', () => {
    for (const f of ['plan.kdoc.md', 'slides.kdeck.md', 'sheet.ksheet.json', 'data.csv', 'tab.tsv']) {
      expect(primaryAppForFile(f, ADMIN)?.id).toBe('docs');
      expect(fileAppActions(f, ADMIN).map((a) => a.act)).toContain('open-docs');
    }
    expect(primaryAppForFile('notes.pdf', ADMIN)).toBeNull();
    expect(fileAppActions('invoice.pdf', ADMIN).map((a) => a.act)).toContain('file-in-papers');
    expect(fileAppActions('alice.vcf', ADMIN).map((a) => a.act)).toContain('import-contacts');
    expect(fileAppActions('invite.ics', ADMIN).map((a) => a.act)).toContain('import-calendar');
    for (const off of ['a.docx', 'b.xlsx', 'c.pptx', 'd.odt', 'e.ods', 'f.odp']) {
      expect(isOfficeFile(off)).toBe(true);
      expect(fileAppActions(off, ADMIN).map((a) => a.act)).toContain('open-docs');
    }
    // Guest cannot open docs/papers/contacts
    expect(fileAppActions('plan.kdoc.md', GUEST)).toEqual([]);
    expect(fileAppActions('invoice.pdf', GUEST)).toEqual([]);
    expect(fileAppActions('alice.vcf', GUEST)).toEqual([]);
  });

  it('emits clean app:open payloads for file and folder cross-app actions', () => {
    const spy = vi.spyOn(KibotoEventBus, 'emit');
    openFileInApp('open-docs', '/share/a.kdoc.md');
    openFileInApp('file-in-papers', '/share/bill.pdf');
    openFileInApp('import-contacts', '/share/card.vcf');
    openFileInApp('import-calendar', '/share/event.ics');
    openFileInApp('sync-folder', '/share/Projects');
    expect(spy).toHaveBeenCalledWith('app:open', { id: 'docs', arg: { path: '/share/a.kdoc.md' } });
    expect(spy).toHaveBeenCalledWith('app:open', { id: 'papers', arg: { importPath: '/share/bill.pdf' } });
    expect(spy).toHaveBeenCalledWith('app:open', { id: 'contacts', arg: { importPath: '/share/card.vcf' } });
    expect(spy).toHaveBeenCalledWith('app:open', { id: 'calendar', arg: { importPath: '/share/event.ics' } });
    expect(spy).toHaveBeenCalledWith('app:open', { id: 'sync', arg: { addLocal: '/share/Projects' } });
    spy.mockRestore();
  });

  it('includes Sync this folder in folder menus when canSync is true', () => {
    const dirList = flatList(
      actionList({ item: { name: 'Projects', is_dir: true }, count: 1, canSync: true, user: ADMIN })
    );
    expect(dirList.map((e) => e.act)).toContain('sync-folder');
    const noSync = flatList(
      actionList({ item: { name: 'Projects', is_dir: true }, count: 1, canSync: false, user: KID })
    );
    expect(noSync.map((e) => e.act)).not.toContain('sync-folder');
  });

  it('shows Office preview card in QuickLook instead of hex dump and gates #ql-edit-btn', async () => {
    apiMocks.get.mockResolvedValue({ status: 'ok', type: 'hex', size: 4096, hex_dump: ['0000: 50 4b 03 04'] });
    await openFilePreview('/share/report.docx', 'report.docx');
    const body = document.getElementById('quicklook-body');
    expect(body?.querySelector('.quicklook-hex')).toBeNull();
    expect(body?.querySelector('[data-ql-office="docs"]')).not.toBeNull();
    expect(body?.querySelector('[data-ql-office="download"]')).not.toBeNull();
    closeFilePreviewModal();

    // PDF gets 1-click File in Papers button in toolbar
    apiMocks.get.mockResolvedValue({ status: 'ok', type: 'pdf', size: 2048 });
    await openFilePreview('/share/bill.pdf', 'bill.pdf');
    const btn = /** @type {HTMLButtonElement | null} */ (document.getElementById('ql-app-action-btn'));
    expect(btn?.hidden).toBe(false);
    expect(btn?.dataset.qlAppAct).toBe('file-in-papers');
    closeFilePreviewModal();

    // Helper cannot see #ql-edit-btn on text files
    KibotoEventBus.emit('session:user', { id: 'h1', role_id: 'helper', is_helper: true, scopes: ['system:view'] });
    apiMocks.get.mockResolvedValue({ status: 'ok', type: 'text', size: 120, lines_count: 3, content: 'hello' });
    await openFilePreview('/share/readme.txt', 'readme.txt');
    expect(/** @type {HTMLElement | null} */ (document.getElementById('ql-edit-btn'))?.hidden).toBe(true);
  });
});

describe('Cameras route, 7 labels, race guard, and Frigate form checks', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('registers #/cameras route and app-registry route: cameras', () => {
    expect(typeof ROUTES.cameras).toBe('function');
    expect(appById('cameras')?.route).toBe('cameras');
    const spy = vi.spyOn(KibotoEventBus, 'emit');
    ROUTES.cameras();
    expect(spy).toHaveBeenCalledWith('app:open', { id: 'cameras' });
    spy.mockRestore();
  });

  it('renders all 7 Frigate labels and prevents stale tab response overwrite', async () => {
    const html = cams.eventsHtml([], '');
    for (const lbl of ['person', 'car', 'dog', 'cat', 'bicycle', 'motorcycle', 'bird']) {
      expect(html).toContain(`data-cams-label="${lbl}"`);
    }
    /** @type {any} */
    let resolveEvents;
    const eventsPromise = new Promise((r) => {
      resolveEvents = r;
    });
    apiMocks.get.mockImplementation((url) => {
      if (url === '/api/cameras') {
        return Promise.resolve({ installed: true, running: true, cameras: ['front'], problem: '', admin: true });
      }
      if (url.startsWith('/api/cameras/events')) return eventsPromise;
      return Promise.resolve({});
    });
    const win = await cams.openCamerasApp();
    // Click events (slow), then immediately switch back to live
    const slow = cams.show('events');
    await cams.show('live');
    resolveEvents({ events: [{ id: 'e1', camera: 'front', label: 'dog', start: 1700000000, score: 0.9 }] });
    await slow;
    expect(win.querySelector('.cams-grid')).not.toBeNull();
    expect(win.querySelector('.cams-events')).toBeNull();
  });

  it('sends form url on Frigate test and blocks saving when zero cameras are selected', async () => {
    apiMocks.get.mockResolvedValue({
      enabled: true,
      url: 'http://frigate:5000',
      labels: ['person'],
      cameras: [],
      min_score: 0.7,
      cooldown_min: 5,
      last_check: 0,
      last_error: '',
      choices: ['person', 'car'],
      installed: true,
    });
    apiMocks.post.mockResolvedValue({ ok: true, version: '0.16', cameras: ['front', 'back'] });
    const mount = document.createElement('div');
    document.body.append(mount);
    await frigate.renderFrigateEvents(mount);
    /** @type {HTMLInputElement} */ (mount.querySelector('[name="url"]')).value = 'http://192.168.1.99:5000';
    /** @type {HTMLElement} */ (mount.querySelector('[data-frigate="test"]')).click();
    await vi.waitFor(() =>
      expect(apiMocks.post).toHaveBeenCalledWith('/api/notifications/frigate/test', {
        url: 'http://192.168.1.99:5000',
      })
    );
    // Uncheck every camera checkbox -> refuses save with error toast
    const boxes = [...mount.querySelectorAll('.frigate-cams input[type="checkbox"]')];
    expect(boxes.length).toBe(2);
    for (const cb of boxes) {
      /** @type {HTMLInputElement} */ (cb).checked = false;
      cb.dispatchEvent(new Event('change'));
    }
    /** @type {HTMLElement} */ (mount.querySelector('[data-frigate="save"]')).click();
    expect(apiMocks.put).not.toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('at least one camera'), 'error');
  });
});

describe('Cmd+K Ask Kib, verb-first quick actions, defaults, shortcuts & AI widget', () => {
  beforeEach(async () => {
    vi.clearAllMocks();
    localStorage.clear();
    document.body.innerHTML = '';
    spotlight.initSpotlight();
    await spotlight.loadSpotlightPages();
  });
  afterEach(() => {
    KibotoEventBus.emit('session:user', null);
    delete (/** @type {any} */ (window).openKibWindow);
    delete (/** @type {any} */ (window).openManagementWindow);
  });

  it('routes ? and photo: queries cleanly through window.openKibWindow with { query }', async () => {
    KibotoEventBus.emit('session:user', ADMIN);
    const openKib = vi.fn(async () => {});
    /** @type {any} */ (window).openKibWindow = openKib;

    const askItem = spotlight.spotlightMatches('? tax return')[0];
    await askItem.run();
    expect(openKib).toHaveBeenCalledWith('mgmt-pane-ai-chat', { query: 'tax return' });

    const photoItem = spotlight.spotlightMatches('photo: sunset beach')[0];
    await photoItem.run();
    expect(openKib).toHaveBeenCalledWith('mgmt-pane-ai-rag', { query: 'sunset beach' });
  });

  it('registers all 8 verb-first quick actions gated by canOpen and user.cameras', () => {
    KibotoEventBus.emit('session:user', ADMIN);
    const allIds = spotlight.spotlightMatches('>').map((i) => i.id);
    for (const id of [
      'act-new-note',
      'act-new-doc',
      'act-new-sheet',
      'act-new-event',
      'act-add-contact',
      'act-upload-paper',
      'act-sync-all',
      'act-open-cameras',
    ]) {
      expect(allIds).toContain(id);
    }

    // Guest cannot see notes/docs/papers/contacts/sync/cameras quick actions
    KibotoEventBus.emit('session:user', GUEST);
    const guestIds = spotlight.spotlightMatches('>').map((i) => i.id);
    expect(guestIds).not.toContain('act-new-note');
    expect(guestIds).not.toContain('act-new-doc');
    expect(guestIds).not.toContain('act-sync-all');
    expect(guestIds).not.toContain('act-open-cameras');
  });

  it('surfaces everyday personal-cloud defaults, derived desktop shortcuts, and AI index widget route', () => {
    for (const id of ['fm', 'photos', 'notes', 'docs', 'papers', 'calendar', 'contacts', 'sync', 'videos']) {
      expect(DEFAULT_PINS.superadmin).toContain(id);
      expect(DEFAULT_PINS.share_user).toContain(id);
    }
    const phoneIds = getPhonePinnedApps().map((a) => a.id);
    for (const id of ['photos', 'videos', 'notes', 'docs', 'papers', 'calendar', 'contacts', 'sync']) {
      expect(phoneIds).toContain(id);
    }

    // Desktop shortcuts include built-in apps derived from APPS
    KibotoEventBus.emit('session:user', ADMIN);
    const shortcutApps = offeredShortcuts(ADMIN)
      .map((s) => s.app)
      .filter(Boolean);
    for (const id of ['notes', 'docs', 'papers', 'calendar', 'contacts', 'sync', 'photos', 'videos']) {
      expect(shortcutApps).toContain(id);
    }
    expect(APPS.some((a) => a.id === 'cameras')).toBe(true);

    // AI accelerator widget opens mgmt-pane-ai-index
    document.body.innerHTML =
      '<div id="desktop-widgets-container"><div class="desktop-widget" id="widget-ai-accelerator"></div></div>';
    /** @type {any} */ (window).openManagementWindow = vi.fn();
    applyWidgetConfig();
    document.getElementById('widget-ai-accelerator')?.click();
    expect(/** @type {any} */ (window).openManagementWindow).toHaveBeenCalledWith('mgmt-sec-ai', 'mgmt-pane-ai-index');
  });
});

describe('Sync Hub UI fixes (not_shared, addLocal, triggerSyncAll, non-admin Syncthing, sheet preservation)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    KibotoEventBus.emit('session:user', ADMIN);
  });
  afterEach(() => {
    KibotoEventBus.emit('session:user', null);
    delete (/** @type {any} */ (window).openManagementSection);
  });

  it('maps not_shared cleanly, pre-fills addLocal sheet, continues Sync All on error, and routes non-admin Syncthing', async () => {
    const { openSyncApp, closeSyncApp } = await import('../components/sync-app/sync-app.js');
    const overview = {
      active_count: 0,
      is_syncing: false,
      conflict_count: 0,
      resolved_count: 0,
      failed_count: 0,
      all_paused: false,
      bandwidth: {
        limit_mb_s: 0,
        schedule_enabled: false,
        quiet_start: '22:00',
        quiet_end: '07:00',
        quiet_limit_mb_s: 0,
      },
      cloud_pairs: [
        {
          id: 'p1',
          name: 'A',
          provider: 'Drive',
          local_path: '/pool/A',
          remote_path: 'drive:A',
          direction: 'two-way',
          status: 'idle',
          state: 'active',
          paused: false,
          running: false,
          can_run: true,
        },
        {
          id: 'p2',
          name: 'B',
          provider: 'Drive',
          local_path: '/pool/B',
          remote_path: 'drive:B',
          direction: 'two-way',
          status: 'idle',
          state: 'active',
          paused: false,
          running: false,
          can_run: true,
        },
      ],
      configured_remotes: [],
      devices: {
        syncthing: {
          installed: true,
          running: true,
          connected: true,
          computers: [{ id: 'dev1', name: 'Laptop', state: 'not_shared', folders: [] }],
          folders: [],
        },
        webdav: { enabled: false, running: false, proxy_url: '/webdav/' },
      },
      conflicts: [],
      capabilities: { can_manage_cloud: true, can_manage_devices: true, can_resolve_conflicts: true, is_admin: true },
    };
    apiMocks.get.mockImplementation((url) =>
      url.startsWith('/api/sync-hub/history') ? Promise.resolve({ runs: [], total: 0 }) : Promise.resolve(overview)
    );

    // 1. openSyncApp({ addLocal }) pre-fills new-pair sheet
    await openSyncApp({ addLocal: '/mnt/pool/Projects' });
    const localInput = /** @type {HTMLInputElement | null} */ (document.getElementById('sy-f-local'));
    const nameInput = /** @type {HTMLInputElement | null} */ (document.getElementById('sy-f-name'));
    expect(localInput?.value).toBe('/mnt/pool/Projects');
    expect(nameInput?.value).toBe('Projects');

    // Close sheet and switch to Devices tab: not_shared maps to "Not shared", not "Offline"
    document.querySelector('[data-sy-act="close-sheet"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    document.getElementById('sy-tab-devices')?.click();
    expect(document.getElementById('sy-body')?.textContent).toContain('Not shared');
    expect(document.getElementById('sy-body')?.textContent).not.toContain('Offline');

    // Non-admin Configure Syncthing routes to mgmt-pane-account (My account > Connected services)
    KibotoEventBus.emit('session:user', {
      id: 'u2',
      username: 'sam',
      role_id: 'share_user',
      scopes: ['shares:user_write'],
    });
    const openMgmt = vi.fn();
    /** @type {any} */ (window).openManagementSection = openMgmt;
    document
      .querySelector('[data-sy-act="open-device-settings"]')
      ?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(openMgmt).toHaveBeenCalledWith('mgmt-pane-account');

    // Sync All continues remaining pairs if one fails and refreshes overview
    KibotoEventBus.emit('session:user', ADMIN);
    apiMocks.post
      .mockRejectedValueOnce(new Error('disk asleep'))
      .mockResolvedValueOnce({ status: 'started', pair_id: 'p2' });
    const getBefore = apiMocks.get.mock.calls.filter(([u]) => u === '/api/sync-hub/overview').length;
    document.getElementById('sy-tab-overview')?.click();
    document.querySelector('[data-sy-act="sync-all"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => {
      const getAfter = apiMocks.get.mock.calls.filter(([u]) => u === '/api/sync-hub/overview').length;
      expect(getAfter).toBeGreaterThan(getBefore);
    });
    expect(apiMocks.post).toHaveBeenCalledWith('/api/sync-hub/pairs/p1/run', {});
    expect(apiMocks.post).toHaveBeenCalledWith('/api/sync-hub/pairs/p2/run', {});
    closeSyncApp();
  });
});
