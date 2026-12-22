// The Videos app: its home (from this Kiboto's records only), film windows, and the ways in (dock,
// File Explorer's sidebar, opening a video from File Explorer).
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const calls = [];
let answers = {};
vi.mock('../api.js', () => ({
  api: {
    get: async (url) => {
      calls.push(['GET', url]);
      const found = answers[url];
      if (found instanceof Error) throw found;
      return typeof found === 'function' ? found() : found;
    },
    post: async (url, body) => {
      calls.push(['POST', url, body]);
      return {};
    },
    delete: async (url) => {
      calls.push(['DELETE', url]);
      return {};
    },
  },
}));
vi.mock('../components/dock.js', async () => {
  const { toggleWindowMaximize } = await vi.importActual('../components/dock/snap.js');
  return { makeDraggable: vi.fn(), bringToFront: vi.fn(), toggleWindowMaximize };
});
const players = [];
vi.mock('../components/player/player.js', () => ({
  renderMediaPlayer: vi.fn(async (stage, ctx) => {
    const c = { ctx, stage, destroy: vi.fn(), handleKey: vi.fn() };
    stage.innerHTML = '<div class="kbp-player" tabindex="0"></div>';
    ctx.addGalleryNav(stage);
    players.push(c);
    return c;
  }),
}));

const home = await import('../components/videos/videos-home.js');
const app = await import('../components/videos/videos-app.js');
const title = (win) => win.querySelector('.vapp-film-title')?.textContent;
const bodyOf = (win) => /** @type {HTMLElement} */ (win.querySelector('[data-vapp-body]'));
const homeShown = (win) => vi.waitFor(() => expect(bodyOf(win).getAttribute('aria-busy')).toBe('false'));

const film = (name, over = {}) => ({
  path: `/mnt/user/media/Films/${name}`,
  name,
  size: 10,
  mtime: 1,
  poster_url: `/api/videos/poster?path=x&v=1`,
  progress: null,
  ...over,
});

function fakeDock() {
  const d = {
    windows: {},
    register: vi.fn((id, win, icon, title) => (d.windows[id] = { el: win, win, icon, title })),
    restore: vi.fn(),
    minimize: vi.fn(),
    unregister: vi.fn((id) => delete d.windows[id]),
  };
  return d;
}

beforeEach(() => {
  calls.length = 0;
  players.length = 0;
  answers = {};
  document.body.innerHTML = '';
  /** @type {any} */ (window).DockManager = fakeDock();
});
afterEach(() => {
  app.closeAllVideos();
  delete (/** @type {any} */ (window).DockManager);
  delete (/** @type {any} */ (window).getActiveFmInstance);
  delete (/** @type {any} */ (window).openFileManager);
  vi.useRealTimers();
});

describe('the home markup', () => {
  it('names, progress steps and the rows', () => {
    expect(home.shownName('Alien.1979.mkv')).toBe('Alien.1979');
    expect(home.shownName('.mkv')).toBe('.mkv');
    expect(home.pctStep(0, 100)).toBe(0);
    expect(home.pctStep(1, 100)).toBe(10);
    expect(home.pctStep(56, 100)).toBe(60);
    expect(home.pctStep(500, 100)).toBe(100);
    const out = String(
      home.homeHtml({
        up_next: [
          film('A.mkv', { position: 30, duration: 120, finished: false }),
          film('S01E02.mkv', { kind: 'episode', show: 'Harbour Lights', season: 1, episode: 2, next: true }),
        ],
        new_films: [
          film('B.mp4', {
            kind: 'film',
            title: 'Bright Hill',
            year: 2001,
            progress: { position: 1, duration: 2, finished: true },
          }),
        ],
        lists: [
          { id: 'mine', name: '', family: false, count: 1, can_edit: true, items: [film('C.mkv')] },
          { id: 7, name: 'Friday nights', family: true, count: 30, can_edit: true, items: [film('D.mkv')] },
          { id: 8, name: 'Empty', family: true, count: 0, can_edit: true, items: [] },
        ],
        can_make_lists: true,
        indexed: true,
      })
    );
    expect(out).toContain('Up next');
    expect(out).toContain('data-pct="30"');
    expect(out).toContain('2 min left');
    expect(out).toContain('Harbour Lights');
    expect(out).toContain('Next: S1 E2');
    expect(out).toContain('Bright Hill');
    expect(out).toContain('2001');
    expect(out).toContain('Watched');
    expect(out).toContain('My list');
    expect(out).toContain('Friday nights');
    expect(out).toContain('See all 30');
    expect(out).toContain('data-vapp-go="list:7"');
    expect(out).not.toContain('Empty');
    expect(out).toContain('data-vapp-new-list');
    // films open their page; Up next plays at once
    expect(out).toContain('data-vapp-detail="/mnt/user/media/Films/B.mp4"');
    expect(out).toContain('data-vapp-open="/mnt/user/media/Films/A.mkv"');
    expect(out).toContain('data-vapp-row="up"');
    expect(out).not.toContain('vapp-note');
  });

  it('empty, unindexed, the reasons and lists', () => {
    expect(String(home.homeHtml({ indexed: true }))).toContain('No videos found');
    expect(String(home.homeHtml(null))).toContain('once Kib has looked');
    expect(String(home.homeHtml({ why: 'no_folders', can_manage: true }))).toContain('Add the folders');
    expect(String(home.homeHtml({ why: 'no_folders', can_manage: false }))).toContain('Ask whoever runs this Kiboto');
    expect(String(home.homeHtml({ why: 'reading' }))).toContain('reading your folders now');
    expect(String(home.homeHtml({ why: 'kib_off', can_manage: true }))).toContain('Kib’s settings'); // the gear (setui-b)
    expect(String(home.homeHtml({ why: 'no_videos' }))).toContain('found no videos');
    expect(String(home.homeHtml({ why: 'not_read' }))).toContain('while their drives are awake');
    expect(String(home.homeHtml({ indexed: true }))).toContain('data-vapp-go="settings"');
    const partial = String(home.homeHtml({ up_next: [film('A.mkv')], indexed: false }));
    expect(partial).toContain('vapp-note');
    expect(String(home.listHtml([], 'nothing here'))).toContain('nothing here');
    expect(String(home.listHtml([film('C.webm')], 'x'))).toContain('data-vapp-open');
    expect(home.cardTitle({ kind: 'home', name: 'VID_1.mp4' })).toBe('VID_1');
  });
});

describe('the Videos window', () => {
  it('opens from the records, goes into a folder, searches, and goes back', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    answers['/api/videos/home'] = {
      up_next: [film('A.mkv', { progress: { position: 10, duration: 100 } })],
      new_home: [film('B.mp4')],
      counts: { films: 0, shows: 1, home: 2 },
      indexed: true,
    };
    answers['/api/videos/folder'] = {
      path: '',
      folders: [{ path: '/mnt/user/media/Films', name: 'Films', parent: 'media', count: 2 }],
      items: [],
    };
    answers['/api/videos/folder?path=%2Fmnt%2Fuser%2Fmedia%2FFilms'] = {
      path: '/mnt/user/media/Films',
      folders: [],
      items: [film('A.mkv'), film('B.mp4')],
    };
    answers['/api/videos/search?q=ali'] = {
      groups: { shows: [], films: [film('Alien.mkv', { kind: 'film', title: 'Alien' })], episodes: [], home: [] },
      items: [film('Alien.mkv')],
      spoken: [],
    };
    const win = app.openVideosApp();
    await vi.advanceTimersByTimeAsync(0);
    expect(win.style.display).toBe('flex');
    expect(/** @type {any} */ (window).DockManager.register).toHaveBeenCalledWith('videos', win, '#i-video', 'Cinema');
    // only this Kiboto's records: one request, no folder listing
    expect(calls.map((c) => c[1])).toEqual(['/api/videos/home']);
    const body = bodyOf(win);
    // the banner's Resume and the two tiles play at once
    expect(body.querySelectorAll('[data-vapp-open]').length).toBe(3);
    // a section with nothing in it has no tab
    const tab = (name) => /** @type {HTMLElement} */ (win.querySelector(`[data-vapp-tab="${name}"]`));
    expect(tab('films').hidden).toBe(true);
    expect(tab('shows').hidden).toBe(false);
    expect(tab('home').getAttribute('aria-current')).toBe('page');

    tab('folders').click();
    await vi.advanceTimersByTimeAsync(0);
    expect(win.querySelector('.vapp-heading')?.textContent).toBe('Folders');
    expect(tab('folders').getAttribute('aria-current')).toBe('page');
    expect(/** @type {HTMLElement} */ (win.querySelector('[data-vapp-back]')).hidden).toBe(true);
    /** @type {HTMLElement} */ (body.querySelector('[data-vapp-folder]')).click();
    await vi.advanceTimersByTimeAsync(0);
    expect(win.querySelector('.vapp-heading')?.textContent).toBe('Films');
    expect(/** @type {HTMLElement} */ (win.querySelector('[data-vapp-back]')).hidden).toBe(false);

    // a broken poster becomes a plain card
    const img = document.createElement('img');
    const poster = document.createElement('span');
    poster.className = 'vapp-poster';
    poster.append(img);
    body.append(poster);
    img.dispatchEvent(new Event('error'));
    expect(poster.classList.contains('is-plain')).toBe(true);

    const search = /** @type {HTMLInputElement} */ (win.querySelector('.vapp-search'));
    search.value = 'ali';
    search.dispatchEvent(new Event('input'));
    await vi.advanceTimersByTimeAsync(home.SEARCH_DELAY_MS + 1);
    expect(win.querySelector('.vapp-heading')?.textContent).toContain('ali');
    expect(body.textContent).toContain('Alien');

    search.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await vi.advanceTimersByTimeAsync(0);
    expect(search.value).toBe('');
    expect(win.querySelector('.vapp-heading')?.textContent).toBe('Cinema');

    // Back returns along the trail: folder → Folders
    tab('folders').click();
    await vi.advanceTimersByTimeAsync(0);
    /** @type {HTMLElement} */ (body.querySelector('[data-vapp-folder]')).click();
    await vi.advanceTimersByTimeAsync(0);
    /** @type {HTMLElement} */ (win.querySelector('[data-vapp-back]')).click();
    await vi.advanceTimersByTimeAsync(0);
    expect(win.querySelector('.vapp-heading')?.textContent).toBe('Folders');
    /** @type {HTMLElement} */ (win.querySelector('[data-vapp-back]')).click();
    await vi.advanceTimersByTimeAsync(0);
    expect(win.querySelector('.vapp-heading')?.textContent).toBe('Cinema');
  });

  it('says so when this Kiboto does not answer, and the empty home opens File Explorer', async () => {
    answers['/api/videos/home'] = new Error('down');
    const win = app.openVideosApp();
    await vi.waitFor(() => expect(win.querySelector('[role="alert"]')?.textContent).toContain("couldn't be loaded"));
    answers['/api/videos/home'] = { indexed: false };
    const openFm = vi.fn();
    /** @type {any} */ (window).openFileManager = openFm;
    app.openVideosApp();
    await vi.waitFor(() => expect(win.querySelector('[data-vapp-files]')).toBeTruthy());
    /** @type {HTMLElement} */ (win.querySelector('[data-vapp-files]')).click();
    expect(openFm).toHaveBeenCalledWith(null);
    answers['/api/videos/folder?path=%2Fx'] = new Error('gone');
    answers['/api/videos/search?q=z'] = new Error('gone');
    const search = /** @type {HTMLInputElement} */ (win.querySelector('.vapp-search'));
    search.value = 'z';
    search.dispatchEvent(new Event('input'));
    await vi.waitFor(() => expect(win.querySelector('.vapp-heading')?.textContent).toContain('z'));
    await vi.waitFor(() => expect(win.querySelector('[role="alert"]')).toBeTruthy());
  });

  it('a folder or search that fails, and a stale answer, leave the view alone', async () => {
    let release;
    answers['/api/videos/home'] = () => new Promise((r) => (release = r));
    const body = document.createElement('div');
    const host = {
      body,
      heading: document.createElement('h2'),
      back: document.createElement('button'),
      search: document.createElement('input'),
      open: vi.fn(),
      files: vi.fn(),
    };
    const { api } = await import('../api.js');
    const h = home.createHome(host, (u) => api.get(u));
    const first = h.home();
    answers['/api/videos/folder?path=%2Fx'] = new Error('gone');
    await h.folder('/x');
    expect(body.textContent).toContain("couldn't be loaded");
    release({ recent: [film('Late.mkv')], indexed: true });
    await first;
    expect(body.textContent).not.toContain('Late');
    answers['/api/videos/folder?path=%2Fy'] = { items: [] };
    await h.folder('/y');
    expect(body.textContent).toContain('Kib knows no videos');
    body.insertAdjacentHTML('beforeend', '<button data-vapp-files="/y">x</button>');
    /** @type {HTMLElement} */ (body.querySelector('[data-vapp-files="/y"]')).click();
    expect(host.files).toHaveBeenCalledWith('/y');
    answers['/api/videos/home'] = { indexed: true };
    await h.search('   ');
    expect(h.view).toBe('home');
    h.destroy();
  });

  it('closing and minimising go through the dock', async () => {
    answers['/api/videos/home'] = { indexed: true };
    const win = app.openVideosApp();
    await homeShown(win);
    const dock = /** @type {any} */ (window).DockManager;
    win.style.left = '40px';
    win.style.top = '90px';
    win.style.width = '700px';
    win.style.height = '480px';
    const max = /** @type {HTMLElement} */ (win.querySelector('[data-vappw="max"]'));
    max.click();
    expect(win.dataset.snapped).toBe('maximize');
    max.click();
    expect(win.dataset.snapped).toBe('');
    expect([win.style.left, win.style.width]).toEqual(['40px', '700px']);
    win.dataset.preferredRect = 'not json';
    win.dataset.snapped = 'maximize';
    max.click();
    expect(win.dataset.snapped).toBe('');
    /** @type {HTMLElement} */ (win.querySelector('[data-vappw="min"]')).click();
    expect(dock.minimize).toHaveBeenCalledWith('videos');
    win.dispatchEvent(new MouseEvent('mousedown'));
    // the dock's own Close closes the window
    dock.windows.videos.onClose();
    expect(dock.unregister).toHaveBeenCalledWith('videos');
    expect(document.getElementById(app.HOME_ID)).toBeNull();
  });
});

describe('film windows', () => {
  it('a card plays in a window of its own; a folder becomes next and previous', async () => {
    answers['/api/videos/home'] = { indexed: true };
    answers['/api/videos/folder?path=%2Fmnt%2Fuser%2Fmedia%2FFilms'] = { items: [film('A.mkv'), film('B.mp4')] };
    answers[`/api/fs/preview?path=${encodeURIComponent('/mnt/user/media/Films/A.mkv')}`] = { size: 1 };
    answers[`/api/fs/preview?path=${encodeURIComponent('/mnt/user/media/Films/B.mp4')}`] = { size: 2 };
    const win = app.openVideosApp();
    await homeShown(win);
    const body = bodyOf(win);
    body.insertAdjacentHTML('beforeend', '<button data-vapp-folder="/mnt/user/media/Films">f</button>');
    /** @type {HTMLElement} */ (body.querySelector('[data-vapp-folder]')).click();
    await vi.waitFor(() => expect(body.querySelector('[data-vapp-open]')).toBeTruthy());
    /** @type {HTMLElement} */ (body.querySelector('[data-vapp-open]')).click();
    await vi.waitFor(() => expect(players.length).toBe(1));
    expect(app.openPlayers()).toEqual(['videos-2']);
    const pw = /** @type {HTMLElement} */ (document.getElementById('videos-player-2'));
    expect(title(pw)).toBe('A.mkv');
    expect(players[0].ctx.gallery.map((g) => g.name)).toEqual(['A.mkv', 'B.mp4']);
    expect(players[0].ctx.kind).toBe('video');
    expect(calls).toContainEqual(['POST', '/api/fs/recent', { path: '/mnt/user/media/Films/A.mkv' }]);
    const dock = /** @type {any} */ (window).DockManager;
    expect(dock.windows['videos-2'].transient).toBe(true);

    // PageDown moves to the next film; other keys go to the player
    pw.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', bubbles: true }));
    expect(players[0].handleKey).toHaveBeenCalled();
    pw.dispatchEvent(new KeyboardEvent('keydown', { key: 'PageDown', bubbles: true }));
    await vi.waitFor(() => expect(players.length).toBe(2));
    expect(players[0].destroy).toHaveBeenCalled();
    expect(title(pw)).toBe('B.mp4');
    // the previous button goes back
    /** @type {HTMLElement} */ (pw.querySelector('.quicklook-prev-btn')).click();
    await vi.waitFor(() => expect(players.length).toBe(3));
    expect(title(pw)).toBe('A.mkv');
    players[2].ctx.navigate(1);
    await vi.waitFor(() => expect(players.length).toBe(4));
    players[3].ctx.openIndex(0);
    await vi.waitFor(() => expect(players.length).toBe(5));
    players[4].ctx.openPath('/mnt/user/media/Films/B.mp4', 'B.mp4');
    await vi.waitFor(() => expect(players.length).toBe(6));
    answers[`/api/fs/preview?path=${encodeURIComponent('/mnt/user/media/Other.mkv')}`] = { size: 3 };
    players[5].ctx.openPath('/mnt/user/media/Other.mkv', 'Other.mkv');
    await vi.waitFor(() => expect(players.length).toBe(7));
    expect(title(pw)).toBe('Other.mkv');
    expect(players[players.length - 1].ctx.sizeText(2048)).toContain('KB');
    expect(players[players.length - 1].ctx.stale()).toBe(false);
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    players[players.length - 1].ctx.download();
    expect(click).toHaveBeenCalled();
    click.mockRestore();

    // a second film opens a second window; the same film comes forward instead
    app.openVideo('/mnt/user/media/Films/B.mp4', 'B.mp4');
    app.openVideo('/mnt/user/media/Films/B.mp4', 'B.mp4');
    await vi.waitFor(() => expect(players.length).toBe(8));
    expect(app.openPlayers()).toEqual(['videos-2', 'videos-3']);

    /** @type {HTMLElement} */ (pw.querySelector('[data-vappp="min"]')).click();
    expect(dock.minimize).toHaveBeenCalledWith('videos-2');
    /** @type {HTMLElement} */ (pw.querySelector('[data-vappp="close"]')).click();
    expect(app.openPlayers()).toEqual(['videos-3']);
    expect(document.getElementById('videos-player-2')).toBeNull();
    dock.windows['videos-3'].onClose();
    expect(app.openPlayers()).toEqual([]);
  });

  it('a film that cannot be opened says so', async () => {
    answers[`/api/fs/preview?path=${encodeURIComponent('/mnt/x/broken.mkv')}`] = new Error('Not found');
    const win = app.openVideo('/mnt/x/broken.mkv');
    await vi.waitFor(() => expect(win.querySelector('[role="alert"]')?.textContent).toContain("couldn't be opened"));
    expect(win.querySelector('.vapp-film-title')?.textContent).toBe('broken.mkv');
  });

  it("from File Explorer: the folder's other videos come along", async () => {
    const list = [
      { path: '/m/a.mkv', name: 'a.mkv' },
      { path: '/m/notes.txt', name: 'notes.txt' },
      { path: '/m/sub', name: 'sub', is_dir: true },
      { path: '/m/b.mp4', name: 'b.mp4' },
    ];
    /** @type {any} */ (window).getActiveFmInstance = () => ({ fileList: list });
    app.openFromFiles('/m/b.mp4');
    await vi.waitFor(() => expect(players.length).toBe(1));
    expect(players[0].ctx.gallery.map((g) => g.path)).toEqual(['/m/a.mkv', '/m/b.mp4']);
    expect(players[0].ctx.index).toBe(1);
    app.openFromFiles('/n/c.webm', 'c.webm', []);
    await vi.waitFor(() => expect(players.length).toBe(2));
    expect(players[1].ctx.gallery).toEqual([{ path: '/n/c.webm', name: 'c.webm' }]);
  });
});

describe('the ways in', () => {
  it('File Explorer and search send videos to the Videos app, other files to the viewer', async () => {
    const loader = await import('../file-preview-loader.js');
    expect(loader.opensInVideos('/a/b.mkv', 'b.mkv')).toBe(true);
    expect(loader.opensInVideos('/a/b.mkv', 'b.mkv', { standbySafe: true })).toBe(false);
    expect(loader.opensInVideos('/a/b.ts', 'b.ts')).toBe(false);
    expect(loader.opensInVideos('/a/b.mp3', 'b.mp3')).toBe(false);
    await loader.openFilePreview('/a/b.mkv', 'b.mkv', null, null);
    await vi.waitFor(() => expect(players.length).toBe(1));
    expect(app.openPlayers()).toEqual(['videos-2']);
    const modal = await import('../components/file-preview-modal.js');
    await modal.openFilePreviewModal('/a/c.mp4', 'c.mp4');
    await vi.waitFor(() => expect(players.length).toBe(2));
    expect(app.openPlayers()).toEqual(['videos-2', 'videos-3']);
  });

  it("File Explorer's sidebar has a Videos entry that opens the app", async () => {
    answers['/api/fs/roots'] = { roots: [{ path: '/mnt/user', name: 'user' }] };
    answers['/api/fs/favorites'] = { favorites: [] };
    answers['/api/videos/home'] = { indexed: true };
    const { FmSidebarTree } = await import('../components/file-manager-helpers.js');
    document.body.innerHTML = '<div id="tree"><div class="fm-tree-scroll"></div></div>';
    const fm = { currentPath: '/mnt/user', windowEl: document.body, loadPath: vi.fn() };
    const tree = new FmSidebarTree(fm, document.getElementById('tree'));
    await tree.refresh();
    const entry = /** @type {HTMLElement} */ (document.querySelector('[data-videos-app]'));
    expect(entry.textContent).toContain('Cinema');
    entry.click();
    await vi.waitFor(() => expect(document.getElementById(app.HOME_ID)).toBeTruthy());
    expect(fm.loadPath).not.toHaveBeenCalled();
    tree.destroy?.();
  });

  it('the dock knows Videos and pins it once for people who can read folders', async () => {
    const pinApp = vi.fn();
    const { DockManager } = await import('../components/dock/dock-manager.js');
    const spy = vi.spyOn(DockManager, 'pinApp').mockImplementation(pinApp);
    const { KNOWN_APPS } = await import('../components/dock/apps.js');
    const { KibotoEventBus } = await import('../event-bus.js');
    expect(KNOWN_APPS.videos.getTitle()).toBe('Cinema');
    expect(KNOWN_APPS.videos.icon).toBe('#i-video');
    localStorage.removeItem('kiboto_videos_offered_v1');
    KibotoEventBus.emit('session:user', { username: 'kid', scopes: ['ai:use'] });
    const videoPins = () => pinApp.mock.calls.filter(([id]) => id === 'videos').length; // other apps pin themselves too
    expect(videoPins()).toBe(0);
    KibotoEventBus.emit('session:user', { username: 'a', scopes: ['shares:read'] });
    KibotoEventBus.emit('session:user', { username: 'a', scopes: ['shares:read'] });
    expect(videoPins()).toBe(1);
    answers['/api/videos/home'] = { indexed: true };
    await KNOWN_APPS.videos.launch();
    expect(document.getElementById(app.HOME_ID)).toBeTruthy();
    spy.mockRestore();
    localStorage.removeItem('kiboto_videos_offered_v1');
  });
});

describe('one header row (the Main and VideosPhone boards)', () => {
  const homeData = () => ({
    up_next: [film('A.mkv', { progress: { position: 10, duration: 100 } })],
    counts: { films: 0, shows: 1, home: 2 },
    indexed: true,
    can_manage: true,
    status: { folders: 3, videos: 12, asleep: ['Disk 2'], reading: {} },
  });

  it('holds the tabs, search and the gear; a page opened from a section shows Back and its name instead of the tabs', async () => {
    answers['/api/videos/home'] = homeData();
    answers['/api/videos/folder'] = {
      path: '',
      folders: [{ path: '/mnt/user/media/Films', name: 'Films', parent: 'media', count: 2 }],
      items: [],
    };
    answers['/api/videos/folder?path=%2Fmnt%2Fuser%2Fmedia%2FFilms'] = {
      path: '/mnt/user/media/Films',
      folders: [],
      items: [],
    };
    const win = app.openVideosApp();
    await homeShown(win);
    const top = /** @type {HTMLElement} */ (win.querySelector('.vapp-top'));
    const tabs = /** @type {HTMLElement} */ (win.querySelector('[data-vapp-tabs]'));
    expect(top.contains(tabs)).toBe(true);
    expect(top.querySelector('[data-vapp-find] .vapp-search')).not.toBeNull();
    expect(top.querySelector('[data-vapp-find] use')?.getAttribute('href')).toBe('/zi-sprite.svg#zi-search');
    expect(win.querySelector('.vapp-search')?.getAttribute('placeholder')).toBe('Search films, shows, home videos');
    expect(win.dataset.phoneHead).toBe('1'); // its own header stands in for the title strip on a phone
    expect(tabs.hidden).toBe(false);
    /** @type {HTMLElement} */ (win.querySelector('[data-vapp-tab="folders"]')).click();
    await vi.waitFor(() => expect(bodyOf(win).querySelector('[data-vapp-folder]')).not.toBeNull());
    expect(tabs.hidden).toBe(false); // a section keeps its tabs
    /** @type {HTMLElement} */ (bodyOf(win).querySelector('[data-vapp-folder]')).click();
    await vi.waitFor(() => expect(win.querySelector('.vapp-heading')?.textContent).toBe('Films'));
    expect(tabs.hidden).toBe(true);
    expect(/** @type {HTMLElement} */ (win.querySelector('[data-vapp-back]')).hidden).toBe(false);
    /** @type {HTMLElement} */ (win.querySelector('[data-vapp-back]')).click();
    await vi.waitFor(() => expect(win.querySelector('.vapp-heading')?.textContent).toBe('Folders'));
    expect(tabs.hidden).toBe(false);
  });

  it('on a phone: search opens from its round button, and the library button sits in the row on Home only', async () => {
    answers['/api/videos/home'] = homeData();
    answers['/api/videos/folder'] = { path: '', folders: [], items: [] };
    const win = app.openVideosApp();
    await homeShown(win);
    const find = /** @type {HTMLElement} */ (win.querySelector('[data-vapp-find]'));
    const open = /** @type {HTMLElement} */ (win.querySelector('[data-vapp-find-open]'));
    expect(find.classList.contains('is-open')).toBe(false);
    open.click();
    expect(find.classList.contains('is-open')).toBe(true);
    expect(open.getAttribute('aria-expanded')).toBe('true');
    expect(document.activeElement).toBe(win.querySelector('.vapp-search'));
    open.click();
    expect(find.classList.contains('is-open')).toBe(false);
    expect(open.getAttribute('aria-expanded')).toBe('false');
    // the moon with the sleeping drives, copied up from the library line
    const slot = /** @type {HTMLElement} */ (win.querySelector('[data-vapp-top-status]'));
    const btn = /** @type {HTMLElement} */ (slot.querySelector('[data-vapp-status-open]'));
    expect(btn).not.toBeNull();
    expect(btn.querySelector('use')?.getAttribute('href')).toBe('/zi-sprite.svg#zi-moon');
    expect(btn.querySelector('span[aria-hidden="true"]')?.textContent).toBe('1');
    btn.click();
    await vi.waitFor(() => expect(win.querySelector('.vapp-menu')?.textContent).toContain('Library status'));
    expect(win.querySelector('.vapp-menu')?.textContent).toContain('Disk 2');
    /** @type {HTMLElement} */ (win.querySelector('[data-vapp-tab="folders"]')).click();
    await vi.waitFor(() => expect(win.querySelector('.vapp-heading')?.textContent).toBe('Folders'));
    expect(slot.children).toHaveLength(0);
    // a search keeps its box open while its results show
    answers['/api/videos/search?q=al'] = {
      groups: { shows: [], films: [], episodes: [], home: [] },
      items: [],
      spoken: [],
    };
    const box = /** @type {HTMLInputElement} */ (win.querySelector('.vapp-search'));
    box.value = 'al';
    box.dispatchEvent(new Event('input'));
    await vi.waitFor(() => expect(win.querySelector('.vapp-heading')?.textContent).toContain('al'));
    expect(find.classList.contains('is-open')).toBe(true);
    expect(/** @type {HTMLElement} */ (win.querySelector('[data-vapp-tabs]')).hidden).toBe(false);
  });

  it('a portrait poster in a wide tile is shown whole over a blurred copy, once', async () => {
    answers['/api/videos/home'] = homeData();
    const win = app.openVideosApp();
    await homeShown(win);
    const poster = /** @type {HTMLElement} */ (bodyOf(win).querySelector('[data-vapp-row="up"] .vapp-poster'));
    expect(poster.classList.contains('is-wide')).toBe(true);
    const img = /** @type {HTMLImageElement} */ (poster.querySelector('.vapp-img'));
    Object.defineProperty(img, 'naturalWidth', { value: 342 });
    Object.defineProperty(img, 'naturalHeight', { value: 513 });
    img.dispatchEvent(new Event('load'));
    expect(poster.classList.contains('is-tall-art')).toBe(true);
    const fill = /** @type {HTMLImageElement} */ (poster.querySelector('.vapp-img-fill'));
    expect(fill.getAttribute('src')).toBe(img.getAttribute('src'));
    expect(fill.alt).toBe('');
    img.dispatchEvent(new Event('load'));
    fill.dispatchEvent(new Event('load'));
    expect(poster.querySelectorAll('.vapp-img-fill')).toHaveLength(1);
    // a wide picture stays as it is
    const wide = document.createElement('img');
    Object.defineProperty(wide, 'naturalWidth', { value: 640 });
    Object.defineProperty(wide, 'naturalHeight', { value: 360 });
    const other = document.createElement('span');
    other.className = 'vapp-poster is-wide';
    other.append(wide);
    bodyOf(win).append(other);
    wide.dispatchEvent(new Event('load'));
    expect(other.classList.contains('is-tall-art')).toBe(false);
  });
});
