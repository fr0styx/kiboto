import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const ORIGINAL_FETCH = globalThis.fetch;

describe('Milestone 2: Cinema (videos) fast open, SWR & eager media', () => {
  let user;
  let answers;
  let calls;

  beforeEach(async () => {
    vi.resetModules();
    localStorage.clear();
    sessionStorage.clear();
    document.documentElement.className = 'has-auth-session';
    document.body.innerHTML = '';
    user = { id: 'u-vid-1', username: 'alice', scopes: ['*'] };
    answers = {};
    calls = [];
    globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200 }));

    vi.doMock('../route-access.js', async () => {
      const actual = await vi.importActual('../route-access.js');
      return { ...actual, currentUser: () => user };
    });

    vi.doMock('../api.js', async () => {
      const actual = await vi.importActual('../api.js');
      return {
        ...actual,
        api: {
          ...actual.api,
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
        },
      };
    });

    vi.doMock('../components/dock.js', async () => {
      const { toggleWindowMaximize } = await vi.importActual('../components/dock/snap.js');
      return { makeDraggable: vi.fn(), bringToFront: vi.fn(), toggleWindowMaximize };
    });

    const { auth } = await import('../api.js');
    auth.setToken('tok-vid-1', { memory: true });
    localStorage.setItem('kiboto_desktop_owner', 'u-vid-1');
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.doUnmock('../route-access.js');
    vi.doUnmock('../api.js');
    vi.doUnmock('../components/dock.js');
    delete (/** @type {any} */ (window).DockManager);
    globalThis.fetch = ORIGINAL_FETCH;
  });

  function makeHost() {
    const root = document.createElement('div');
    root.innerHTML = `<button data-back hidden></button><h2></h2><input class="s"><button data-set></button>
      <nav><button data-vapp-tab="home"></button><button data-vapp-tab="films"></button><button data-vapp-tab="shows"></button><button data-vapp-tab="clips"></button><button data-vapp-tab="folders"></button></nav>
      <div class="body"></div>`;
    document.body.append(root);
    return {
      root,
      body: /** @type {HTMLElement} */ (root.querySelector('.body')),
      heading: /** @type {HTMLElement} */ (root.querySelector('h2')),
      back: /** @type {HTMLElement} */ (root.querySelector('[data-back]')),
      search: /** @type {HTMLInputElement} */ (root.querySelector('.s')),
      tabs: /** @type {HTMLElement} */ (root.querySelector('nav')),
      settings: /** @type {HTMLElement} */ (root.querySelector('[data-set]')),
      open: vi.fn(),
      files: vi.fn(),
      download: vi.fn(),
    };
  }

  const film = (title, over = {}) => ({
    path: `/mnt/user/media/Films/${title}.mkv`,
    name: `${title}.mkv`,
    kind: 'film',
    title,
    year: 2020,
    seen: 1,
    poster_url: `/api/videos/poster?path=${encodeURIComponent(title)}&v=1`,
    art: 'poster',
    progress: null,
    ...over,
  });

  it('paints SWR cache synchronously on warm open, revalidates in background, skips unchanged repaint, and preserves scroll on diff', async () => {
    const swr = await import('../app-swr.js');
    swr._resetSwrForTesting();
    const homeMod = await import('../components/videos/videos-home.js');

    const cachedHome = {
      up_next: [film('Cached Hero', { backdrop_url: '/api/videos/art?id=1&kind=backdrop&v=1', plot: 'Cached plot' })],
      new_films: [film('Cached Film 1'), film('Cached Film 2')],
      counts: { films: 2, shows: 0, home: 1 },
      indexed: true,
    };
    swr.writeSwr('videos:home', cachedHome);

    let releaseFirst;
    answers['/api/videos/home'] = () => new Promise((r) => (releaseFirst = r));

    const host = makeHost();
    const h = homeMod.createHome(host);

    const p1 = h.home();
    // Painted synchronously BEFORE network resolves
    expect(host.body.getAttribute('aria-busy')).toBe('false');
    expect(host.body.textContent).toContain('Cached Hero');
    expect(host.body.textContent).toContain('Cached Film 1');
    expect(/** @type {HTMLElement} */ (host.tabs.querySelector('[data-vapp-tab="shows"]')).hidden).toBe(true);

    const firstNodeBefore = host.body.firstElementChild;
    host.body.scrollTop = 180;

    // Identical payload skips redundant DOM rebuild
    releaseFirst(structuredClone(cachedHome));
    await p1;
    expect(host.body.firstElementChild).toBe(firstNodeBefore);
    expect(host.body.scrollTop).toBe(180);

    // Changed payload re-paints while preserving scrollTop
    let releaseSecond;
    answers['/api/videos/home'] = () => new Promise((r) => (releaseSecond = r));
    const p2 = h.home();
    host.body.scrollTop = 240;
    const updatedHome = {
      ...cachedHome,
      new_films: [film('Fresh Film 99'), film('Cached Film 1')],
    };
    releaseSecond(updatedHome);
    await p2;
    expect(host.body.textContent).toContain('Fresh Film 99');
    expect(host.body.scrollTop).toBe(240);
    expect(swr.readSwr('videos:home')?.data).toEqual(updatedHome);

    h.destroy();
  });

  it('supports SWR instant paint for section tabs films, shows, and clips', async () => {
    const swr = await import('../app-swr.js');
    swr._resetSwrForTesting();
    const homeMod = await import('../components/videos/videos-home.js');

    swr.writeSwr('videos:section:film', { items: [film('Cached SciFi')] });
    swr.writeSwr('videos:section:show', {
      shows: [{ key: 'harbour', name: 'Harbour Cached', count: 4, watched: 1, art: 'poster', poster_url: '/p.webp' }],
    });
    swr.writeSwr('videos:section:home', {
      items: [{ path: '/mnt/user/Phone/clip.mp4', name: 'clip.mp4', kind: 'home', month: '2024-05' }],
    });

    let relF;
    let relS;
    let relC;
    answers['/api/videos/section?kind=films'] = () => new Promise((r) => (relF = r));
    answers['/api/videos/section?kind=shows'] = () => new Promise((r) => (relS = r));
    answers['/api/videos/section?kind=home'] = () => new Promise((r) => (relC = r));

    const host = makeHost();
    const h = homeMod.createHome(host);

    const pf = h.section('films');
    expect(host.body.getAttribute('aria-busy')).toBe('false');
    expect(host.body.textContent).toContain('Cached SciFi');
    relF({ items: [film('Fresh SciFi')] });
    await pf;
    expect(host.body.textContent).toContain('Fresh SciFi');

    const ps = h.section('shows');
    expect(host.body.getAttribute('aria-busy')).toBe('false');
    expect(host.body.textContent).toContain('Harbour Cached');
    relS({
      shows: [{ key: 'harbour', name: 'Harbour Fresh', count: 5, watched: 2, art: 'poster', poster_url: '/p.webp' }],
    });
    await ps;
    expect(host.body.textContent).toContain('Harbour Fresh');

    const pc = h.section('clips');
    expect(host.body.getAttribute('aria-busy')).toBe('false');
    expect(host.body.textContent).toContain('clip');
    relC({ items: [{ path: '/mnt/user/Phone/fresh.mp4', name: 'fresh.mp4', kind: 'home', month: '2024-06' }] });
    await pc;
    expect(host.body.textContent).toContain('fresh');

    h.destroy();
  });

  it('renders cold structural placeholders without .vapp-card/.vapp-spot/.vapp-shelf or inline styles', async () => {
    const swr = await import('../app-swr.js');
    swr._resetSwrForTesting();
    const homeMod = await import('../components/videos/videos-home.js');

    let release;
    answers['/api/videos/home'] = () => new Promise((r) => (release = r));

    const host = makeHost();
    const h = homeMod.createHome(host);
    const pending = h.home();

    expect(host.body.getAttribute('aria-busy')).toBe('true');
    expect(host.body.querySelector('.vapp-skel')).not.toBeNull();
    expect(host.body.querySelectorAll('.vapp-skel-tile').length).toBeGreaterThan(0);
    expect(host.body.querySelector('.vapp-card')).toBeNull();
    expect(host.body.querySelector('.vapp-spot')).toBeNull();
    expect(host.body.querySelector('.vapp-shelf')).toBeNull();
    expect(host.body.innerHTML).not.toMatch(/\sstyle=/i);

    release({ up_next: [film('Loaded')], counts: { films: 1, shows: 0, home: 0 }, indexed: true });
    await pending;
    expect(host.body.querySelector('.vapp-skel')).toBeNull();
    expect(host.body.querySelector('.vapp-card')).not.toBeNull();
    h.destroy();
  });

  it('keeps cached UI on transient error, clears on 401/403, and shows error without cache', async () => {
    const swr = await import('../app-swr.js');
    swr._resetSwrForTesting();
    const homeMod = await import('../components/videos/videos-home.js');
    const host = makeHost();
    const h = homeMod.createHome(host);

    // 1. No cache + error -> error alert
    answers['/api/videos/home'] = new Error('offline');
    await h.home();
    expect(host.body.querySelector('[role="alert"]')).not.toBeNull();

    // 2. Cached + transient error (503) -> keep cached UI
    swr.writeSwr('videos:home', { up_next: [film('Kept Film')], indexed: true });
    answers['/api/videos/home'] = Object.assign(new Error('Service Unavailable'), { status: 503 });
    await h.home();
    expect(host.body.querySelector('[role="alert"]')).toBeNull();
    expect(host.body.textContent).toContain('Kept Film');
    expect(host.body.getAttribute('aria-busy')).toBe('false');

    // 3. Cached + 401 -> show error alert
    answers['/api/videos/home'] = Object.assign(new Error('Unauthorized'), { status: 401 });
    await h.home();
    expect(host.body.querySelector('[role="alert"]')).not.toBeNull();

    h.destroy();
  });

  it('marks spotlight image and first ~6 visible row images eager with fetchpriority=high, and remaining lazy', async () => {
    const tiles = await import('../components/videos/videos-tiles.js');
    const homeMod = await import('../components/videos/videos-home.js');

    const films = Array.from({ length: 10 }, (_, i) => film(`Film ${i + 1}`));
    const htmlStr = String(
      homeMod.homeHtml({
        up_next: [film('Hero', { backdrop_url: '/api/videos/art?id=99&kind=backdrop&v=1' })],
        new_films: films,
        counts: { films: 10, shows: 0, home: 0 },
        indexed: true,
      })
    );
    const wrap = document.createElement('div');
    wrap.innerHTML = htmlStr;

    const spotImg = wrap.querySelector('.vapp-spot-img');
    expect(spotImg?.getAttribute('fetchpriority')).toBe('high');
    expect(spotImg?.getAttribute('loading')).toBeNull();

    const rowImgs = [...wrap.querySelectorAll('.vapp-img')];
    expect(rowImgs.length).toBe(11);
    const eagerImgs = rowImgs.filter((img) => img.getAttribute('loading') === 'eager');
    const lazyImgs = rowImgs.filter((img) => img.getAttribute('loading') === 'lazy');
    expect(eagerImgs.length).toBe(6);
    expect(eagerImgs.every((img) => img.getAttribute('fetchpriority') === 'high')).toBe(true);
    expect(lazyImgs.length).toBe(5);
    expect(lazyImgs.every((img) => img.getAttribute('decoding') === 'async')).toBe(true);

    // Direct cardHtml eager option check
    const directEager = String(tiles.cardHtml(film('Solo'), '', { eager: true }));
    expect(directEager).toContain('loading="eager"');
    expect(directEager).toContain('fetchpriority="high"');
  });

  it('handles repeated openVideosApp calls without resetting visible content to blank', async () => {
    const swr = await import('../app-swr.js');
    swr._resetSwrForTesting();
    /** @type {any} */ (window).DockManager = {
      windows: {},
      register: vi.fn((id, win) => {
        /** @type {any} */ (window).DockManager.windows[id] = { el: win, win };
      }),
      restore: vi.fn(),
      minimize: vi.fn(),
      unregister: vi.fn(),
    };
    const app = await import('../components/videos/videos-app.js');

    answers['/api/videos/home'] = {
      up_next: [film('Initial Film')],
      counts: { films: 1, shows: 0, home: 0 },
      indexed: true,
    };
    const win = app.openVideosApp();
    await vi.waitFor(() => expect(win.textContent).toContain('Initial Film'));

    let releaseSecond;
    answers['/api/videos/home'] = () => new Promise((r) => (releaseSecond = r));
    app.openVideosApp();
    // Repeated open must not blank visible content or show skeleton while revalidating
    expect(win.textContent).toContain('Initial Film');
    expect(win.querySelector('.vapp-skel')).toBeNull();
    releaseSecond({ up_next: [film('Updated Film')], counts: { films: 1, shows: 0, home: 0 }, indexed: true });
    await vi.waitFor(() => expect(win.textContent).toContain('Updated Film'));

    app.closeAllVideos();
  });

  it('keeps Cinema settings handlers alive after refresh() with unchanged data and invalidates videos SWR on 403', async () => {
    const swr = await import('../app-swr.js');
    swr._resetSwrForTesting();
    const bindSpy = vi.fn(() => ({ destroy: vi.fn() }));
    const settingsPayload = { folders: [{ path: '/mnt/user/Films' }], can_manage: true };
    vi.doMock('../components/videos/videos-settings.js', () => ({
      loadSettings: vi.fn(async () => settingsPayload),
      settingsHtml: vi.fn(() => '<div class="vset-root"><button data-vset-test>Save</button></div>'),
      bindSettings: bindSpy,
    }));

    const homeMod = await import('../components/videos/videos-home.js');
    const host = makeHost();
    const h = homeMod.createHome(host);

    // Open Settings via settings button
    host.settings.click();
    await vi.waitFor(() => expect(bindSpy).toHaveBeenCalledTimes(1));

    // Trigger reload() callback passed into bindSettings with identical data
    const reloadFn = bindSpy.mock.calls[0][0].reload;
    await reloadFn();
    // bindSettings MUST be called again (handlers never left dead after destroy)
    expect(bindSpy).toHaveBeenCalledTimes(2);

    // 403 clears cached videos:home so reopening cannot flash forbidden videos
    swr.writeSwr('videos:home', { up_next: [film('Secret')], counts: { films: 1, shows: 0, home: 0 }, indexed: true });
    answers['/api/videos/home'] = Object.assign(new Error('Forbidden'), { status: 403 });
    await h.home();
    expect(swr.readSwr('videos:home')).toBeNull();
    vi.doUnmock('../components/videos/videos-settings.js');
  });
});
