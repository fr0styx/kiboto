// ftree-1: the folder tree in Files' sidebar. Its state (places, levels, open folders), the WAI-ARIA
// tree keys, the listing it asks for (folders only, never waking a drive on its own), the tree on the
// page, and the sidebar that shows it only when the person turned it on (never on a phone).
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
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
const { TreeModel, keyAction, listFolders, FolderTree, LEVEL_MAX } = await import('../components/fm-folder-tree.js');
const { KibotoEventBus } = await import('../event-bus.js');
const { filesChoices } = await import('../components/fm-view-prefs.js');

const ids = (rows) => rows.map((r) => `${r.id}@${r.level}${r.expanded === null ? '' : r.expanded ? '-' : '+'}`);
const err = (status, error) => Object.assign(new Error(error), { status, error });

/** A tree of places R (/r) and S (/s); /r holds a and b, /r/a holds deep, b and deep hold nothing. */
const KIDS = {
  '/r': [
    { name: 'a', path: '/r/a' },
    { name: 'b', path: '/r/b' },
  ],
  '/r/a': [{ name: 'deep', path: '/r/a/deep' }],
  '/r/b': [],
  '/r/a/deep': [],
  '/s': [],
};

function model() {
  const m = new TreeModel();
  m.setRoots([
    { path: '/r/', name: 'R' },
    { path: '/s', name: 'S', asleep: true },
    { path: '/r', name: 'again' },
    { path: '', name: 'none' },
  ]);
  return m;
}

afterEach(() => {
  document.body.innerHTML = '';
  delete (/** @type {any} */ (globalThis).kibotoUser);
  document.body.className = '';
});

describe('the tree state', () => {
  it('lists each place once, closed, and nothing under it until a level is read', () => {
    const m = model();
    expect(m.roots.map((r) => r.path)).toEqual(['/r', '/s']);
    expect(ids(m.rows())).toEqual(['/r@1+', '/s@1+']);
    expect(m.rows()[1].asleep).toBe(true);
    m.open.add('/r'); // opened, not read yet: nothing under it
    expect(ids(m.rows())).toEqual(['/r@1-', '/s@1+']);
  });

  it('shows the levels of open folders, a read level with no folders as a leaf, and a "more" row', () => {
    const m = model();
    m.setKids('/r', KIDS['/r'], 3);
    m.setKids('/r/b', []);
    m.open.add('/r');
    m.busy.add('/r/a');
    const rows = m.rows();
    expect(ids(rows)).toEqual(['/r@1-', '/r/a@2+', '/r/b@2', '+/r@2', '/s@1+']);
    expect(rows[1]).toMatchObject({ setsize: 3, posinset: 1, busy: true });
    expect(rows[3]).toMatchObject({ more: 3, path: '/r', posinset: 3 });
  });

  it('finds the place a folder is in and the folders to open on the way to it', () => {
    const m = model();
    m.setRoots([...m.roots, { path: '/r/a', name: 'inner place' }]);
    expect(m.rootOf('/r/b/c')?.path).toBe('/r');
    expect(m.rootOf('/r/a/deep')?.path).toBe('/r/a'); // the deepest place wins
    expect(m.rootOf('/elsewhere')).toBeNull();
    expect(m.rootOf('/rr')).toBeNull(); // a name that only starts the same is not inside
    expect(m.chain('/r/b/c/d')).toEqual(['/r', '/r/b', '/r/b/c']);
    expect(m.chain('/r')).toEqual([]);
    expect(m.chain('/nowhere/x')).toEqual([]);
  });
});

describe('the keys (WAI-ARIA tree)', () => {
  const rows = () => {
    const m = model();
    m.setKids('/r', KIDS['/r']);
    m.setKids('/r/b', []);
    m.open.add('/r');
    return m.rows(); // /r (open), /r/a (closed), /r/b (leaf), /s (closed)
  };

  it('moves up and down, to the first and the last row', () => {
    const r = rows();
    expect(keyAction(r, '/r', 'ArrowDown')).toEqual({ focus: '/r/a' });
    expect(keyAction(r, '/s', 'ArrowDown')).toEqual({ focus: '/s' });
    expect(keyAction(r, '/r/a', 'ArrowUp')).toEqual({ focus: '/r' });
    expect(keyAction(r, '/r', 'ArrowUp')).toEqual({ focus: '/r' });
    expect(keyAction(r, '/r/b', 'Home')).toEqual({ focus: '/r' });
    expect(keyAction(r, '/r', 'End')).toEqual({ focus: '/s' });
    expect(keyAction(r, 'gone', 'ArrowDown')).toEqual({ focus: '/r/a' }); // an unknown focus is the first row
  });

  it('Right opens a closed folder, then goes into it; Left closes it, then goes to its parent', () => {
    const r = rows();
    expect(keyAction(r, '/r/a', 'ArrowRight')).toEqual({ expand: '/r/a' });
    expect(keyAction(r, '/r', 'ArrowRight')).toEqual({ focus: '/r/a' });
    expect(keyAction(r, '/r/b', 'ArrowRight')).toEqual({}); // a leaf
    expect(keyAction(r, '/r', 'ArrowLeft')).toEqual({ collapse: '/r' });
    expect(keyAction(r, '/r/b', 'ArrowLeft')).toEqual({ focus: '/r' });
    expect(keyAction(r, '/s', 'ArrowLeft')).toEqual({}); // a closed place has no parent
  });

  it('Enter opens the folder; other keys are left to the window', () => {
    const r = rows();
    expect(keyAction(r, '/r/a', 'Enter')).toEqual({ open: '/r/a' });
    expect(keyAction(r, '/r/a', 'Delete')).toBeNull();
    expect(keyAction(r, '/r/a', 'a')).toBeNull();
    expect(keyAction([], '', 'ArrowDown')).toBeNull();
  });

  it('an open folder still being read has nowhere to go to the right', () => {
    const m = model();
    m.open.add('/r');
    expect(keyAction(m.rows(), '/r', 'ArrowRight')).toEqual({});
  });
});

describe('a level is the folder listing, folders only', () => {
  beforeEach(() => vi.mocked(api.get).mockReset());

  it('asks for folders, hidden ones left out, and never wakes a drive unless the person asked', async () => {
    vi.mocked(api.get).mockResolvedValue({
      dirs: [
        { name: '..', path: '/r', is_dir: true },
        { name: 'a', path: '/r/a', is_dir: true },
        { name: 'b', is_dir: true },
        { name: 'file.txt', path: '/r/file.txt', is_dir: false },
      ],
      total: 9,
    });
    const got = await listFolders('/r', false);
    const url = String(vi.mocked(api.get).mock.calls[0][0]);
    const q = new URL(url, 'http://x').searchParams;
    expect(url.startsWith('/api/browse?')).toBe(true);
    expect(Object.fromEntries(q)).toMatchObject({
      path: '/r',
      dirs_only: '1',
      hidden: '0',
      sort: 'name',
      no_wake: 'true',
      limit: String(LEVEL_MAX),
    });
    expect(got.list).toEqual([
      { name: 'a', path: '/r/a' },
      { name: 'b', path: '/r/b' },
    ]);
    expect(got.more).toBe(9 - 4); // the folders past this page
    await listFolders('/r', true);
    expect(String(vi.mocked(api.get).mock.calls[1][0])).not.toContain('no_wake');
  });

  it('an older answer with no total says nothing more', async () => {
    vi.mocked(api.get).mockResolvedValue({ dirs: [{ name: 'a', path: '/r/a', is_dir: true }] });
    expect((await listFolders('/r', false)).more).toBe(0);
    vi.mocked(api.get).mockResolvedValue(null);
    expect(await listFolders('/r', false)).toEqual({ list: [], more: 0 });
  });
});

describe('the tree on the page', () => {
  let list, open, wireDrop, tree, host;
  const row = (id) => /** @type {HTMLElement} */ (host.querySelector(`[data-id="${id}"]`));
  const key = (k) =>
    /** @type {HTMLElement} */ (document.activeElement).dispatchEvent(
      new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true })
    );

  beforeEach(() => {
    document.body.innerHTML = '<div id="host"></div>';
    host = document.getElementById('host');
    list = vi.fn(async (path) => ({ list: KIDS[path] || [], more: 0 }));
    open = vi.fn();
    wireDrop = vi.fn();
    tree = new FolderTree({ open, wireDrop, icon: '<svg class="ico"></svg>', list });
    tree.setRoots([
      { path: '/r', name: 'R' },
      { path: '/s', name: 'S', asleep: true },
    ]);
    tree.attach(host);
  });

  it('is a tree of closed places with one Tab stop, and reads nothing to draw them', () => {
    const el = host.querySelector('[role="tree"]');
    expect(el?.getAttribute('aria-label')).toBe('Folders');
    const items = [...host.querySelectorAll('[role="treeitem"]')];
    expect(items.map((i) => i.getAttribute('aria-expanded'))).toEqual(['false', 'false']);
    expect(items.map((i) => i.getAttribute('aria-level'))).toEqual(['1', '1']);
    expect(items.map((i) => i.getAttribute('tabindex'))).toEqual(['0', '-1']);
    expect(row('/s').querySelector('.fm-place-asleep')?.textContent).toBe('Asleep');
    expect(list).not.toHaveBeenCalled(); // nothing read, nothing woken
    expect(wireDrop).toHaveBeenCalledTimes(2); // each folder takes a drop
    expect(host.querySelector('button')).toBeNull(); // no buttons inside a treeitem
  });

  it('opens by keyboard: Right reads the level (the person asked), Down moves, Enter opens the folder', async () => {
    row('/r').focus();
    key('ArrowRight');
    expect(list).toHaveBeenCalledWith('/r', true);
    await vi.waitFor(() => expect(row('/r/a')).not.toBeNull());
    expect(row('/r').getAttribute('aria-expanded')).toBe('true');
    expect(row('/r/a').getAttribute('aria-level')).toBe('2');
    expect(document.activeElement).toBe(row('/r'));
    key('ArrowRight');
    expect(document.activeElement).toBe(row('/r/a'));
    key('ArrowDown');
    expect(document.activeElement).toBe(row('/r/b'));
    expect(row('/r/b').getAttribute('aria-expanded')).toBe('false'); // not read yet: it may hold folders
    key('Enter');
    expect(open).toHaveBeenCalledWith('/r/b');
    key('ArrowLeft');
    expect(document.activeElement).toBe(row('/r'));
    key('ArrowLeft');
    expect(row('/r').getAttribute('aria-expanded')).toBe('false');
    expect(row('/r/a')).toBeNull();
    // a key the tree leaves alone goes on to the window
    const e = new KeyboardEvent('keydown', { key: 'F2', bubbles: true, cancelable: true });
    row('/r').dispatchEvent(e);
    expect(e.defaultPrevented).toBe(false);
    const ctrl = new KeyboardEvent('keydown', { key: 'ArrowDown', ctrlKey: true, bubbles: true, cancelable: true });
    row('/r').dispatchEvent(ctrl);
    expect(ctrl.defaultPrevented).toBe(false);
  });

  it('the chevron opens and closes, the rest of the row opens the folder', async () => {
    /** @type {HTMLElement} */ (row('/r').querySelector('.fm-ftree-chev')).click();
    await vi.waitFor(() => expect(row('/r/a')).not.toBeNull());
    expect(open).not.toHaveBeenCalled();
    /** @type {HTMLElement} */ (row('/r/a').querySelector('.fm-tree-label')).click();
    expect(open).toHaveBeenCalledWith('/r/a');
    expect(document.activeElement).toBe(row('/r/a'));
    /** @type {HTMLElement} */ (row('/r').querySelector('.fm-ftree-chev')).click();
    expect(row('/r/a')).toBeNull();
    expect(document.activeElement).toBe(row('/r')); // focus inside a closed folder goes to it
    host.querySelector('[role="tree"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(open).toHaveBeenCalledTimes(1); // a click beside the rows does nothing
  });

  it('a place marked asleep that was read since is awake; the keys go on from a row focused any way', async () => {
    await tree.toggle('/s');
    expect(row('/s').querySelector('.fm-place-asleep')).toBeNull();
    await tree.toggle('/r');
    row('/r/b').focus(); // not by the tree's own keys
    key('ArrowUp');
    expect(document.activeElement).toBe(row('/r/a'));
  });

  it('a level read with no folders becomes a leaf', async () => {
    await tree.toggle('/r');
    await tree.toggle('/r/b');
    expect(row('/r/b').hasAttribute('aria-expanded')).toBe(false);
    expect(row('/r/b').querySelector('.fm-ftree-chev.is-leaf')).not.toBeNull();
  });

  it('marks the folder on screen and opens the way to it without waking a drive', async () => {
    await tree.reveal('/r/a/deep');
    expect(list.mock.calls).toEqual([
      ['/r', false],
      ['/r/a', false],
    ]);
    expect(row('/r/a/deep').getAttribute('aria-selected')).toBe('true');
    expect(row('/r/a/deep').classList.contains('active')).toBe(true);
    expect(row('/r').getAttribute('aria-selected')).toBe('false');
    expect(row('/r/a/deep').getAttribute('tabindex')).toBe('0');
    await tree.reveal('/r/b'); // levels already read are not read again
    expect(list).toHaveBeenCalledTimes(2);
    expect(row('/r/b').getAttribute('aria-selected')).toBe('true');
    await tree.reveal('/elsewhere/x'); // outside every place: nothing marked
    await tree.reveal('');
    expect(host.querySelector('[aria-selected="true"]')).toBeNull();
  });

  it('a newer folder on screen stops the way to an older one', async () => {
    let release;
    list.mockImplementationOnce(() => new Promise((r) => (release = r)));
    const first = tree.reveal('/r/a/deep');
    await tree.reveal('/s');
    release({ list: KIDS['/r'], more: 0 });
    await first;
    expect(list).not.toHaveBeenCalledWith('/r/a', false);
  });

  it('a sleeping drive stays closed and asleep; a cancelled wake stays closed; an unreadable folder is a leaf', async () => {
    list.mockRejectedValueOnce(err(409, 'drive_asleep'));
    await tree.reveal('/s/x');
    expect(row('/s').getAttribute('aria-expanded')).toBe('false');
    await tree.reveal('/s/x/y'); // known asleep: not asked again
    expect(list).toHaveBeenCalledTimes(1);
    list.mockRejectedValueOnce(err(428, 'cancelled')); // the person said not to wake it
    await tree.toggle('/s');
    expect(row('/s').getAttribute('aria-expanded')).toBe('false');
    list.mockRejectedValueOnce(err(500, 'busy')); // no answer: closed, to try again
    await tree.toggle('/r');
    expect(row('/r').getAttribute('aria-expanded')).toBe('false');
    list.mockRejectedValueOnce(err(403, 'forbidden'));
    await tree.toggle('/r');
    expect(row('/r').hasAttribute('aria-expanded')).toBe(false);
    list.mockRejectedValueOnce(Object.assign(new Error('x'), { status: 409, asleep: true }));
    tree.setRoots([...tree.model.roots, { path: '/t', name: 'T' }]);
    await tree.toggle('/t');
    expect(row('/t').querySelector('.fm-place-asleep')).not.toBeNull();
  });

  it('a level with more folders than it shows ends in a row that opens the folder', async () => {
    list.mockResolvedValueOnce({ list: KIDS['/r'], more: 7 });
    await tree.toggle('/r');
    const more = /** @type {HTMLElement} */ (host.querySelector('[data-more]'));
    expect(more.textContent).toContain('7 more');
    expect(more.getAttribute('role')).toBe('treeitem');
    more.click();
    expect(open).toHaveBeenCalledWith('/r');
    expect(wireDrop.mock.calls.some(([el]) => el === more)).toBe(false); // the row is not a folder
  });

  it('reads an open level again when a folder in it changed, and forgets closed ones', async () => {
    await tree.toggle('/r');
    await tree.toggle('/r/a');
    await tree.toggle('/r/a'); // read, then closed
    list.mockClear();
    tree.changed(['/r/b']); // its parent /r is open: read again
    await vi.waitFor(() => expect(list).toHaveBeenCalledWith('/r', false));
    expect(list).not.toHaveBeenCalledWith('/r/a', false);
    tree.changed(['/r/a/new']); // /r/a is closed: forgotten, read when opened
    expect(tree.model.kids.has('/r/a')).toBe(false);
    tree.changed(null); // nobody said what: closed levels forgotten, open ones kept
    expect(tree.model.kids.has('/r')).toBe(true);
    await tree.toggle('/r'); // closed
    tree.changed([]);
    expect(tree.model.kids.has('/r')).toBe(false);
  });

  it('a busy level is not asked twice, and an answer after the tree is gone changes nothing', async () => {
    let release;
    list.mockImplementationOnce(() => new Promise((r) => (release = r)));
    const first = tree.toggle('/r');
    expect(row('/r').getAttribute('aria-busy')).toBe('true');
    expect(await tree.load('/r', true)).toBe(false);
    tree.destroy();
    release({ list: KIDS['/r'], more: 0 });
    await first;
    expect(tree.model.kids.has('/r')).toBe(false);
    expect(host.querySelector('[role="tree"]')).toBeNull();
    tree.attach(host); // a tree that is gone is not drawn again
    expect(host.querySelector('[role="tree"]')).toBeNull();
    list.mockRejectedValueOnce(err(500, 'x'));
    expect(await tree.load('/s', true)).toBe(false);
  });

  it('a tree with no places is hidden', () => {
    tree.setRoots([]);
    tree.render();
    expect(/** @type {HTMLElement} */ (host.querySelector('[role="tree"]')).hidden).toBe(true);
  });
});

describe("Files' sidebar and the setting", () => {
  const person = (files) => ({ id: 'u', role_id: 'adult', scopes: ['shares:read'], preferences: { files } });

  async function sidebar(fm = {}) {
    const { FmSidebarTree } = await import('../components/file-manager-helpers.js');
    document.body.innerHTML = '<div id="side"><div class="fm-tree-scroll"></div></div>';
    const win = { currentPath: '/mnt/user/Photos/2026', loadPath: vi.fn(), renderViewport: vi.fn(), ...fm };
    const side = new FmSidebarTree(win, document.getElementById('side'));
    side.home = { path: '/mnt/user/homes/sam', name: 'sam' };
    side.household = [{ path: '/mnt/user/Photos', name: 'Photos', asleep: false }];
    side.pools = [{ path: '/mnt/den', name: 'Den', asleep: true }];
    return { side, win };
  }

  beforeEach(() => {
    vi.mocked(api.get).mockReset();
    vi.mocked(api.get).mockImplementation(async (url) => {
      const path = new URL(String(url), 'http://x').searchParams.get('path');
      if (path === '/mnt/user/Photos') return { dirs: [{ name: '2026', path: '/mnt/user/Photos/2026', is_dir: true }] };
      return { dirs: [] };
    });
  });

  it('is off until the person turns it on', async () => {
    expect(filesChoices({}).folder_tree).toBe(false);
    expect(filesChoices({ folder_tree: 'yes' }).folder_tree).toBe(false);
    expect(filesChoices({ folder_tree: true }).folder_tree).toBe(true);
    /** @type {any} */ (globalThis).kibotoUser = person({});
    const { side } = await sidebar();
    side.render();
    expect(document.querySelector('.fm-tree-folders')).toBeNull();
    expect(document.querySelector('[role="tree"]')).toBeNull();
    side.destroy();
  });

  it('turned on, puts a tree under each place of the sidebar and opens the way to the folder on screen', async () => {
    /** @type {any} */ (globalThis).kibotoUser = person({ folder_tree: true });
    const { side, win } = await sidebar();
    side.render();
    // fmside-1: no separate Folders group; each section's places are its tree's first level
    expect(document.querySelector('.fm-tree-folders')).toBeNull();
    await vi.waitFor(() => expect(document.querySelectorAll('[role="tree"]')).toHaveLength(3));
    expect(document.querySelector('.fm-tree-home [role="tree"]')).not.toBeNull(); // My files
    expect(document.querySelector('[data-side="shared"] [role="tree"]')?.getAttribute('aria-label')).toBe(
      'Shared folders'
    );
    expect(document.querySelector('[data-side="drives"] [role="tree"]')?.getAttribute('aria-label')).toBe('Drives');
    const names = [...document.querySelectorAll('[role="treeitem"][aria-level="1"] .fm-tree-label')].map(
      (e) => e.textContent
    );
    expect(names).toEqual(['My files', 'Photos', 'Den']);
    await vi.waitFor(() =>
      expect(document.querySelector('[data-id="/mnt/user/Photos/2026"]')?.getAttribute('aria-selected')).toBe('true')
    );
    const urls = vi.mocked(api.get).mock.calls.map(([u]) => String(u));
    expect(urls).toHaveLength(1); // only the way to the folder on screen, and without waking
    expect(urls[0]).toContain('no_wake=true');
    expect(urls.some((u) => u.includes('%2Fmnt%2Fden'))).toBe(false); // the sleeping pool is not read
    // the tree's folders take drops like the places do
    const target = /** @type {HTMLElement} */ (document.querySelector('[data-id="/mnt/user/Photos/2026"]'));
    target.dispatchEvent(new Event('dragleave', { bubbles: true, cancelable: true }));
    // clicking a folder opens it in the window
    /** @type {HTMLElement} */ (target.querySelector('.fm-tree-label')).click();
    expect(win.loadPath).toHaveBeenCalledWith('/mnt/user/Photos/2026');
    // drawn again (a pin, a label): the same tree comes back
    const before = document.querySelector('[data-side="shared"] [role="tree"]');
    side.render();
    await vi.waitFor(() => expect(document.querySelector('[data-side="shared"] [role="tree"]')).toBe(before));
    // on Home and in the Bin nothing is marked
    win.atHome = true;
    side.updateActive('/');
    expect(document.querySelector('[role="treeitem"][aria-selected="true"]')).toBeNull();
    win.atHome = false;
    win.currentPath = '/mnt/user/.RecycleBin';
    expect(side.treeHere()).toBe('');
    // a change in an open level reads it again
    vi.mocked(api.get).mockClear();
    KibotoEventBus.emit('fm:refresh', { dirs: ['/mnt/user/Photos/new'] });
    await vi.waitFor(() => expect(api.get).toHaveBeenCalled());
    // turned off: the tree goes at once
    /** @type {any} */ (globalThis).kibotoUser = person({ folder_tree: false });
    KibotoEventBus.emit('fm:folder-tree', { on: false });
    expect(document.querySelector('[role="tree"]')).toBeNull();
    expect(side.folderTrees.size).toBe(0);
    side.destroy();
    KibotoEventBus.emit('fm:folder-tree', { on: false }); // a closed window no longer listens
  });

  it('an older server with no shared folders by name starts from the main pool', async () => {
    /** @type {any} */ (globalThis).kibotoUser = person({ folder_tree: true });
    const { side } = await sidebar();
    side.home = null;
    side.household = null;
    side.pools = undefined;
    side.array = { path: '/mnt/storage' };
    side.render();
    expect(side._treePlaces.shared.map((p) => [p.path, p.name])).toEqual([['/mnt/storage', 'Shared folders']]);
    side.destroy();
  });

  it('is never on a phone', async () => {
    /** @type {any} */ (globalThis).kibotoUser = person({ folder_tree: true });
    document.body.className = 'phone-shell';
    const { side } = await sidebar();
    side.render();
    expect(document.querySelector('.fm-ftree-host')).toBeNull();
    expect(document.querySelector('[data-side="shared"] .fm-tree-item[data-path="/mnt/user/Photos"]')).not.toBeNull();
    side.destroy();
  });

  it("is a switch in Files' Settings, off at first; turning it on tells every window", async () => {
    /** @type {any} */ (globalThis).kibotoUser = person({});
    vi.mocked(api.get).mockResolvedValue({});
    const { openFilesSettings } = await import('../components/fm-settings.js');
    document.body.innerHTML = '';
    await openFilesSettings(null);
    const input = /** @type {HTMLInputElement} */ (document.querySelector('[data-cfg="folder_tree"]'));
    expect(input.checked).toBe(false);
    expect(input.closest('label')?.textContent).toContain('Show folder tree');
    const heard = vi.fn();
    KibotoEventBus.on('fm:folder-tree', heard);
    input.checked = true;
    input.dispatchEvent(new Event('change', { bubbles: true }));
    expect(heard.mock.calls[0][0]).toEqual({ on: true });
    expect(filesChoices().folder_tree).toBe(true);
    KibotoEventBus.off('fm:folder-tree', heard);
  });
});
