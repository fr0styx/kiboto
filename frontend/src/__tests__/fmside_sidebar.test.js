// fmside-1: Files' sidebar in sections. The rules each section is built by (how full a drive is, which places
// share a drive, the system's folders apart and named, the rows of Drives), the sidebar an administrator and an
// adult see, folding a section (remembered, every window follows, the focus stays), Cloud's "+", and the folder
// tree inside the sections: the folder on screen marked in the one tree it belongs to and brought into view,
// the folders the person opened remembered and opened again without waking a drive.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn(), invalidateCache: vi.fn() },
  auth: { getToken: () => 'test-token' },
  pageHeaders: () => ({}),
  ApiError: class ApiError extends Error {},
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showActionToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const { api } = await import('../api.js');
const S = await import('../components/fm-side-sections.js');
const { filesChoices, saveFilesView } = await import('../components/fm-view-prefs.js');
const { KibotoEventBus } = await import('../event-bus.js');
const { FolderTree } = await import('../components/fm-folder-tree.js');

const GB = 1024 ** 3;
const space = (free, total) => ({ space: { free: free * GB, total: total * GB, at: 1 } });
const ADMIN = ['*'];
const person = (scopes, files = {}) => ({
  id: 'u',
  role_id: scopes === ADMIN ? 'superadmin' : 'share_user',
  scopes,
  preferences: { files },
});

afterEach(() => {
  document.body.innerHTML = '';
  document.body.className = '';
  delete (/** @type {any} */ (globalThis).kibotoUser);
  vi.useRealTimers();
});

describe('the rules of the sections', () => {
  it('says how full a drive is by the alert thresholds, and nothing for a drive never read', () => {
    expect(S.usage({ ...space(16, 100) })).toMatchObject({ pct: 84, level: 'ok' });
    expect(S.usage({ ...space(15, 100) })).toMatchObject({ pct: 85, level: 'warn' });
    expect(S.usage({ ...space(5, 100) })).toMatchObject({ pct: 95, level: 'crit' });
    expect(S.usage({})).toBeNull();
    expect(S.usage({ space: { free: 1, total: 0 } })).toBeNull();
  });

  it('tells places on one drive by their free space, whatever total each reports', () => {
    expect(S.sameDrive({ ...space(366, 1000) }, { ...space(366.2, 400) })).toBe(true); // a dataset's own total
    expect(S.sameDrive({ ...space(366, 1000) }, { ...space(7000, 12000) })).toBe(false);
    expect(S.sameDrive({ ...space(366, 1000) }, {})).toBe(false);
  });

  it("puts the system's folders apart for an administrator only, each once, named for what it is", () => {
    const household = [
      { path: '/mnt/user/appdata', name: 'appdata' },
      { path: '/mnt/user/isos', name: 'isos' },
      { path: '/mnt/user/Media', name: 'Media' },
      { path: '/mnt/user/system', name: 'system' },
      { path: '/mnt/user/domains/', name: 'domains' },
    ];
    const extra = [{ path: '/mnt/user/appdata' }, { path: '/mnt/user/system' }];
    const admin = S.splitPlaces(household, { admin: true, extra });
    expect(admin.shares.map((p) => p.name)).toEqual(['Media']);
    expect(admin.system.map((p) => [p.name, p.folder])).toEqual([
      ['App data', 'appdata'],
      ['System files', 'system'],
      ['Disc images', 'isos'],
      ['Machine disks', 'domains'],
    ]);
    // everyone else keeps every folder they may open, where it was
    expect(S.splitPlaces(household, { admin: false, extra }).shares).toHaveLength(5);
    expect(S.splitPlaces(null, { admin: false }).shares).toEqual([]);
    // Unraid's App data and System files with no household folder of that name still show
    expect(S.splitPlaces([], { admin: true, extra }).system.map((p) => p.name)).toEqual(['App data', 'System files']);
    expect(S.systemKind({ path: '/mnt/user/Photos' })).toBe('');
  });

  it('lists each drive once: the pools, the main storage when it is a drive of its own, the boot drive', () => {
    const pools = [
      { path: '/mnt/fast', name: 'fast', ...space(366, 1000) },
      { path: '/mnt/disks/stick', name: 'stick', type: 'disk' },
    ];
    const array = { path: '/mnt/user', name: 'User Array', ...space(7000, 12000) };
    const rows = S.driveRows({ pools, array, household: [], onUnraid: true, boot: true });
    expect(rows.map((r) => [r.name, r.kind])).toEqual([
      ['fast', 'drive'],
      ['stick', 'usb'],
      ['Array', 'drive'],
      ['Boot drive', 'chip'],
    ]);
    expect(rows[2].main).toBe(true);
    // elsewhere it is the main storage; the same drive as a pool, or holding one, is not listed again
    expect(S.driveRows({ array, household: [] }).map((r) => r.name)).toEqual(['Main storage']);
    expect(S.driveRows({ pools: [{ ...pools[0], ...space(7000, 9000) }], array, household: [] })).toHaveLength(1);
    expect(S.driveRows({ pools: [{ path: '/mnt/user/cache' }], array, household: [] })).toHaveLength(1);
    // an older server lists the main pool under Shared folders, with its free space there
    expect(S.driveRows({ array, household: null })).toEqual([]);
  });

  it('says a free space on a place row only when no drive row says it', () => {
    const drives = [{ path: '/mnt/fast', ...space(366, 1000) }];
    expect(S.freeOnRow({ ...space(366, 500) }, drives)).toBe('');
    expect(S.freeOnRow({ ...space(7000, 12000) }, drives)).toBe('6.8 TB free');
    expect(S.freeOnRow({}, drives)).toBe('');
  });

  it("draws a drive's bar with its words, and a system folder with its folder name", () => {
    const low = S.driveInner({ name: 'fast', ...space(4, 100) });
    const box = document.createElement('div');
    box.innerHTML = String(low.inner);
    expect(box.querySelector('.fm-side-bar.is-crit .fm-store-fill')?.getAttribute('data-pct')).toBe('95');
    expect(box.querySelector('.fm-place-free')?.textContent).toBe('4 GB free');
    expect(box.querySelector('.sr-only')?.textContent).toBe('Almost full'); // never the colour alone
    expect(low.title).toBe('fast · 4 GB free of 100 GB · Almost full');
    box.innerHTML = String(S.driveInner({ name: 'Boot drive' }).inner);
    expect(box.querySelector('.fm-side-bar')).toBeNull();
    expect(S.systemInner({ name: 'App data', folder: 'appdata' }).title).toBe('App data · appdata');
    expect(String(S.systemInner({ name: 'x', folder: 'x' }).inner)).not.toContain('fm-side-hint');
  });

  it('remembers open folders: closing one forgets the folders inside it, and only the latest are kept', () => {
    let list = S.rememberOpen([], '/a', true);
    list = S.rememberOpen(list, '/a/b/', true);
    list = S.rememberOpen(list, '/c', true);
    expect(list).toEqual(['/a', '/a/b', '/c']);
    expect(S.rememberOpen(list, '/a', false)).toEqual(['/c']);
    const many = Array.from({ length: 70 }, (_, i) => `/f${i}`).reduce((l, p) => S.rememberOpen(l, p, true), []);
    expect(many).toHaveLength(S.TREE_OPEN_MAX);
    expect(many[0]).toBe('/f10');
    expect(S.rememberOpen(null, '/x', false)).toEqual([]);
  });

  it('folds System until the person opens it, and keeps their choice with the account', () => {
    expect(filesChoices({}).side_folded).toEqual(['system']);
    expect(filesChoices({ side_folded: ['views', 'nope'] }).side_folded).toEqual(['views']);
    expect(filesChoices({ tree_open: ['/a', 'b', '/x/../y', 4] }).tree_open).toEqual(['/a']);
    expect([...S.foldedSet(undefined)]).toEqual(['system']);
    /** @type {any} */ (globalThis).kibotoUser = person(ADMIN);
    const saved = saveFilesView({ view: 'list', side_folded: ['cloud', 'x'], tree_open: ['/a', 'rel'] }, 0);
    expect(saved).toMatchObject({ side_folded: ['cloud'], tree_open: ['/a'] });
  });
});

/** A sidebar with an Unraid server's places like a household's, for `scopes`. */
async function sidebar(scopes, files = {}, fm = {}) {
  const { FmSidebarTree } = await import('../components/file-manager-helpers.js');
  KibotoEventBus.emit('session:user', person(scopes, files)); // route-access.js and the preferences both read it
  document.body.innerHTML = '<div id="side"><div class="fm-tree-scroll"></div></div>';
  const win = {
    currentPath: '/mnt/user/Media/Photos',
    loadPath: vi.fn(),
    renderViewport: vi.fn(),
    filesView: () => ({ view: 'list', sort: 'name', sort_dir: 'asc', hidden: false }),
    ...fm,
  };
  const side = new FmSidebarTree(win, document.getElementById('side'));
  side.roots = ['/mnt/user', '/boot'];
  side.array = { path: '/mnt/user', ...space(7000, 12000) };
  side.home = { path: '/mnt/user/homes/sam', name: 'sam', ...space(366, 500) };
  side.household = [
    { path: '/mnt/user/appdata', name: 'appdata', ...space(366, 500) },
    { path: '/mnt/user/isos', name: 'isos', ...space(366, 500) },
    { path: '/mnt/user/Media', name: 'Media', ...space(366, 500) },
    { path: '/mnt/user/Photos', name: 'Photos', ...space(366, 500), asleep: true },
    { path: '/mnt/user/system', name: 'system', ...space(366, 500) },
    { path: '/mnt/user/vault', name: 'vault', ...space(7000, 12000) },
  ];
  side.pools = [{ path: '/mnt/fast', name: 'fast', ...space(366, 1000) }];
  side.remotes = [{ name: 'onedrive', path: '/mnt/remotes/onedrive', state: 'connected' }];
  return { side, win };
}

const names = (sel) => [...document.querySelectorAll(`${sel} .fm-tree-label`)].map((e) => e.textContent?.trim());
const body = (id) => /** @type {HTMLElement} */ (document.querySelector(`[data-side="${id}"] .fm-side-body`));
const toggle = (id) => /** @type {HTMLElement} */ (document.querySelector(`[data-side-toggle="${id}"]`));

describe("an administrator's sidebar", () => {
  beforeEach(() => {
    vi.mocked(api.get).mockReset();
    vi.mocked(api.get).mockResolvedValue({ dirs: [] });
    vi.mocked(api.put).mockReset();
    vi.mocked(api.put).mockResolvedValue({});
  });

  it('is in sections: the top rows, Shared folders, Views, Drives, Cloud, then System folded', async () => {
    const { side } = await sidebar(ADMIN);
    side.render();
    expect(names('.fm-tree-home')).toEqual(['Home', 'My files', 'Recent', 'Shared by me']);
    const order = [...document.querySelectorAll('[data-side]')].map((e) => e.getAttribute('data-side'));
    expect(order).toEqual(['shared', 'views', 'drives', 'cloud', 'system']);
    expect(names('[data-side="shared"]')).toEqual(['Media', 'Photos', 'vault']);
    expect(names('[data-side="views"]')).toEqual(['Free up space', 'Photo library', 'Cinema']);
    expect(names('[data-side="drives"]')).toEqual(['fast', 'Array', 'Boot drive']);
    expect(names('[data-side="cloud"]')).toEqual(['onedrive']);
    expect(names('[data-side="system"]')).toEqual(['App data', 'System files', 'Disc images']);
    // System is folded at first; the rest are open
    expect(toggle('system').getAttribute('aria-expanded')).toBe('false');
    expect(body('system').hidden).toBe(true);
    expect(toggle('shared').getAttribute('aria-expanded')).toBe('true');
    expect(toggle('system').getAttribute('aria-controls')).toBe(body('system').id);
    // each look-alike once: appdata is App data, with its folder name beside it
    expect(document.querySelectorAll('[data-path="/mnt/user/appdata"]')).toHaveLength(1);
    expect(document.querySelector('[data-path="/mnt/user/appdata"] .fm-side-hint')?.textContent).toBe('appdata');
    side.destroy();
  });

  it('says each free space once: on Drives, and on a place only when its drive is not listed', async () => {
    const { side } = await sidebar(ADMIN);
    side.pools = [{ path: '/mnt/fast', name: 'fast', ...space(40, 1000) }]; // 96 % used
    side.render();
    const free = (sel) => document.querySelector(`${sel} .fm-place-free`)?.textContent || '';
    expect(free('[data-side="drives"] [data-path="/mnt/fast"]')).toBe('40 GB free');
    expect(document.querySelector('[data-path="/mnt/fast"] .fm-side-bar')?.classList.contains('is-crit')).toBe(true);
    expect(free('[data-side="drives"] [data-path="/mnt/user"]')).toBe('6.8 TB free');
    expect(document.querySelector('[data-path="/mnt/user"] .fm-side-bar')?.classList.contains('is-ok')).toBe(true);
    // vault is on the array, said on Array's row; the others' drive (366 GB free) is listed nowhere: said on them
    expect(free('[data-side="shared"] [data-path="/mnt/user/vault"]')).toBe('');
    expect(free('[data-side="shared"] [data-path="/mnt/user/Media"]')).toBe('366 GB free');
    expect(document.querySelector('[data-path="/mnt/user/Photos"] .fm-place-asleep')?.textContent).toBe('Asleep');
    side.destroy();
  });

  it('folds a section by its heading, remembers it, tells every window and keeps the focus there', async () => {
    vi.useFakeTimers();
    const { side } = await sidebar(ADMIN);
    side.render();
    const heard = vi.fn();
    KibotoEventBus.on('fm:side', heard);
    toggle('views').focus();
    toggle('views').click();
    expect(heard.mock.calls[0][0]).toEqual({ side_folded: ['views', 'system'] });
    expect(body('views').hidden).toBe(true);
    expect(toggle('views').getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(toggle('views')); // drawn again, the focus is where it was
    toggle('system').click();
    expect(body('system').hidden).toBe(false);
    expect(/** @type {any} */ (globalThis).kibotoUser.preferences.files.side_folded).toEqual(['views']);
    vi.advanceTimersByTime(700);
    expect(api.put).toHaveBeenCalledWith(
      '/api/auth/me/preferences',
      expect.objectContaining({ files: expect.objectContaining({ side_folded: ['views'] }) })
    );
    side.fold('nothing'); // not a section: nothing changes
    expect(heard).toHaveBeenCalledTimes(2);
    KibotoEventBus.off('fm:side', heard);
    side.destroy();
  });

  it("marks a folded section's heading when the folder on screen is in it", async () => {
    const { side } = await sidebar(ADMIN, { side_folded: ['shared'] });
    side.render();
    expect(toggle('shared').classList.contains('has-here')).toBe(true);
    expect(toggle('drives').classList.contains('has-here')).toBe(false); // open: the row itself is marked
    side.destroy();
  });

  it('adds a cloud account with the "+" beside Cloud, a button with a name, not a row', async () => {
    const { side } = await sidebar(ADMIN);
    side.remotes = [];
    side.render();
    expect(document.querySelector('[data-cloud-connect]')).toBeNull();
    const add = /** @type {HTMLElement} */ (
      document.querySelector('[data-side="cloud"] .fm-side-head [data-cloud-add]')
    );
    expect(add.tagName).toBe('BUTTON');
    expect(add.getAttribute('aria-label')).toBe('Add a cloud account or computer');
    vi.mocked(api.get).mockRejectedValueOnce(new Error('offline')); // the dialog's own tests open it
    add.click();
    expect(api.get).toHaveBeenCalledWith('/api/cloud/folders');
    side.destroy();
  });
});

describe("an adult's sidebar", () => {
  it('has no System section and keeps every folder they may open where it was', async () => {
    const { side } = await sidebar(['shares:read']);
    side.roots = ['/mnt/user']; // the server leaves /boot out for them
    side.household = side.household.filter((p) => ['isos', 'Media'].includes(p.name));
    side.render();
    expect(document.querySelector('[data-side="system"]')).toBeNull();
    expect(names('[data-side="shared"]')).toEqual(['isos', 'Media']);
    expect(names('[data-side="drives"]')).toEqual(['fast', 'Array']);
    expect(names('[data-side="views"]')).toEqual(['Photo library', 'Cinema']); // Free up space is not theirs
    side.destroy();
  });

  it('on a phone: the same sections, and no tree even when turned on', async () => {
    document.body.className = 'phone-shell';
    const { side } = await sidebar(['shares:read'], { folder_tree: true });
    side.render();
    expect(document.querySelector('[data-side="shared"]')).not.toBeNull();
    expect(document.querySelector('.fm-ftree-host')).toBeNull();
    side.destroy();
  });
});

describe('the folder tree in the sections', () => {
  beforeEach(() => {
    vi.mocked(api.get).mockReset();
    vi.mocked(api.get).mockImplementation(async (url) => {
      const path = new URL(String(url), 'http://x').searchParams.get('path');
      const kids = {
        '/mnt/user/Media': ['Photos', 'Films'],
        '/mnt/user/Media/Films': ['Old'],
        '/mnt/fast': ['cache'],
      }[path || ''];
      return { dirs: (kids || []).map((n) => ({ name: n, path: `${path}/${n}`, is_dir: true })) };
    });
    vi.mocked(api.put).mockReset();
    vi.mocked(api.put).mockResolvedValue({});
  });

  it('puts a chevron in front of each place and marks the folder on screen in its own tree only', async () => {
    const { side } = await sidebar(ADMIN, { folder_tree: true });
    side.render();
    await vi.waitFor(() =>
      expect(document.querySelector('[data-id="/mnt/user/Media/Photos"]')?.getAttribute('aria-current')).toBe('true')
    );
    const media = /** @type {HTMLElement} */ (
      document.querySelector('[data-side="shared"] [data-id="/mnt/user/Media"]')
    );
    expect(media.getAttribute('role')).toBe('treeitem');
    expect(media.getAttribute('aria-expanded')).toBe('true');
    expect(media.querySelector('.fm-ftree-chev svg')).not.toBeNull();
    // the place is drawn as its section draws it (its own picture), the sleep mark by the tree
    expect(document.querySelector('[data-id="/mnt/user/Photos"] .fm-place-asleep')).not.toBeNull();
    expect(document.querySelectorAll('[data-id="/mnt/user/Photos"] .fm-place-asleep')).toHaveLength(1);
    // Array holds every shared folder but is not opened to them: a place with no chevron
    const array = /** @type {HTMLElement} */ (document.querySelector('[data-side="drives"] [data-id="/mnt/user"]'));
    expect(array.hasAttribute('aria-expanded')).toBe(false);
    expect(array.getAttribute('aria-selected')).toBe('false');
    // only the way to the folder on screen was read, without waking
    const urls = vi
      .mocked(api.get)
      .mock.calls.map(([u]) => String(u))
      .filter((u) => u.startsWith('/api/browse'));
    expect(urls).toEqual([expect.stringContaining('path=%2Fmnt%2Fuser%2FMedia&')]);
    expect(urls[0]).toContain('no_wake=true');
    side.destroy();
  });

  it('opens the main storage elsewhere than Unraid, which can hold folders no shared folder shows', async () => {
    const { side } = await sidebar(ADMIN, { folder_tree: true }, { currentPath: '/srv/pool/Tree Walk' });
    side.roots = ['/srv/pool'];
    side.array = { path: '/srv/pool', ...space(7000, 12000) };
    side.home = null;
    side.household = [{ path: '/srv/pool/shares', name: 'storage', ...space(366, 500) }];
    side.pools = [];
    vi.mocked(api.get).mockImplementation(async (url) => {
      const path = new URL(String(url), 'http://x').searchParams.get('path');
      const kids = path === '/srv/pool' ? ['shares', 'Tree Walk'] : [];
      return { dirs: kids.map((n) => ({ name: n, path: `${path}/${n}`, is_dir: true })) };
    });
    side.render();
    await vi.waitFor(() =>
      expect(document.querySelector('[data-id="/srv/pool/Tree Walk"]')?.getAttribute('aria-current')).toBe('true')
    );
    const main = /** @type {HTMLElement} */ (document.querySelector('[data-side="drives"] [data-id="/srv/pool"]'));
    expect(main.getAttribute('aria-expanded')).toBe('true');
    side.destroy();
  });

  it('remembers the folders the person opens and opens them again, never waking a drive to do it', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const { side } = await sidebar(ADMIN, { folder_tree: true });
    side.render();
    await vi.waitFor(() => expect(document.querySelector('[data-id="/mnt/fast"]')).not.toBeNull());
    const fast = /** @type {HTMLElement} */ (document.querySelector('[data-id="/mnt/fast"] .fm-ftree-chev'));
    fast.click();
    await vi.waitFor(() => expect(document.querySelector('[data-id="/mnt/fast/cache"]')).not.toBeNull());
    expect(filesChoices().tree_open).toEqual(['/mnt/fast']);
    vi.advanceTimersByTime(700);
    expect(api.put).toHaveBeenCalledWith(
      '/api/auth/me/preferences',
      expect.objectContaining({ files: expect.objectContaining({ tree_open: ['/mnt/fast'] }) })
    );
    side.destroy();

    // the next visit: Films and fast open again by themselves; Photos sleeps and is not read
    const again = await sidebar(
      ADMIN,
      {
        folder_tree: true,
        tree_open: ['/mnt/user/Media/Films', '/mnt/user/Media', '/mnt/fast', '/mnt/user/Photos'],
      },
      { currentPath: '/mnt/user/vault' }
    );
    vi.mocked(api.get).mockClear();
    vi.mocked(api.get).mockImplementation(async (url) => {
      const u = new URL(String(url), 'http://x');
      const path = u.searchParams.get('path') || '';
      if (path === '/mnt/user/Photos') throw Object.assign(new Error('asleep'), { status: 409, error: 'drive_asleep' });
      const kids = { '/mnt/user/Media': ['Films'], '/mnt/user/Media/Films': ['Old'], '/mnt/fast': ['cache'] }[path];
      return { dirs: (kids || []).map((n) => ({ name: n, path: `${path}/${n}`, is_dir: true })) };
    });
    again.side.render();
    await vi.waitFor(() => expect(document.querySelector('[data-id="/mnt/user/Media/Films/Old"]')).not.toBeNull());
    await vi.waitFor(() => expect(document.querySelector('[data-id="/mnt/fast/cache"]')).not.toBeNull());
    const urls = vi
      .mocked(api.get)
      .mock.calls.map(([u]) => String(u))
      .filter((u) => u.startsWith('/api/browse'));
    expect(urls.every((u) => u.includes('no_wake=true'))).toBe(true);
    await vi.waitFor(() =>
      expect(document.querySelector('[data-id="/mnt/user/Photos"]')?.getAttribute('aria-expanded')).toBe('false')
    );
    again.side.destroy();
  });

  it('brings the folder on screen into view by scrolling the sidebar only, once per folder', async () => {
    document.body.innerHTML = '<div class="fm-tree-scroll"><div id="host"></div></div>';
    const box = /** @type {HTMLElement} */ (document.querySelector('.fm-tree-scroll'));
    const list = vi.fn(async (path) => ({ list: path === '/r' ? [{ name: 'deep', path: '/r/deep' }] : [], more: 0 }));
    const tree = new FolderTree({ open: vi.fn(), list });
    tree.setRoots([{ path: '/r', name: 'R' }]);
    tree.attach(/** @type {HTMLElement} */ (document.getElementById('host')));
    const rect = (top) =>
      /** @type {DOMRect} */ ({ top, bottom: top + 20, left: 0, right: 100, width: 100, height: 20 });
    box.getBoundingClientRect = () => /** @type {DOMRect} */ ({ ...rect(0), bottom: 300 });
    const where = { top: 400 };
    const stub = () =>
      box.querySelectorAll('.fm-ftree-row').forEach((r) => {
        /** @type {any} */ (r).getClientRects = () => [1];
        r.getBoundingClientRect = () => rect(where.top);
      });
    const render = tree.render.bind(tree);
    tree.render = () => {
      render();
      stub();
    };
    box.scrollTop = 0;
    await tree.reveal('/r/deep');
    expect(box.scrollTop).toBe(128); // 420 - 300 + 8: just into sight
    box.scrollTop = 0;
    await tree.reveal('/r/deep');
    expect(box.scrollTop).toBe(0); // the same folder again: the person's own scrolling stays
    where.top = -50;
    box.scrollTop = 200;
    await tree.reveal('/r');
    expect(box.scrollTop).toBe(142); // above the box: up by 50 + 8
    tree.destroy();
  });

  it('a folded section keeps the folder for when it opens', async () => {
    document.body.innerHTML = '<div class="fm-tree-scroll"><div id="host" hidden></div></div>';
    const tree = new FolderTree({ open: vi.fn(), list: async () => ({ list: [], more: 0 }) });
    tree.setRoots([{ path: '/r', name: 'R', leaf: true }]);
    tree.attach(/** @type {HTMLElement} */ (document.getElementById('host')));
    await tree.reveal('/r/x'); // inside a place that opens no level: nothing to open
    expect(tree.model.open.size).toBe(0);
    await tree.reveal('/r');
    expect(tree._seen).toBe(''); // no box drawn: not brought into view yet
    await tree.toggle('/r');
    expect(tree.model.open.size).toBe(0);
    tree.destroy();
  });
});
